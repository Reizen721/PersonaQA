"""Prepare a local project or an anonymous, pinned GitHub source archive."""

from contextlib import contextmanager
from hashlib import sha256
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address, ip_network
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import socket
import stat
import threading
from urllib.parse import urlencode, unquote, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import BadZipFile, ZipFile


class ProjectSetupError(RuntimeError):
    pass


MAX_DOWNLOAD = 100 * 1024 * 1024
MAX_UNPACKED = 500 * 1024 * 1024
MAX_FILES = 25_000
GITHUB = re.compile(r"https://github\.com/([A-Za-z0-9-]{1,39})/([A-Za-z0-9_.-]{1,100})/?", re.I)
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
STATIC_DIRS = ("dist", "build", "out", "frontend/dist", "frontend/build", "web/dist", "public", ".")
STATIC_EXTENSIONS = {".html", ".htm", ".css", ".js", ".mjs", ".json", ".webmanifest", ".txt",
                     ".xml", ".png", ".jpg", ".jpeg", ".gif", ".ico", ".svg", ".webp", ".avif",
                     ".woff", ".woff2", ".ttf", ".otf", ".eot", ".wasm", ".mp4", ".webm", ".mp3",
                     ".ogg", ".wav", ".pdf", ".map", ".csv"}
PRIVATE_DIRS = {".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv"}
WINDOWS_RESERVED = re.compile(r"(?i)^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)")
DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", re.I)
PRIVATE_TLDS = {"local", "localhost", "lan", "internal", "intranet", "home", "corp", "test", "invalid", "example", "onion"}
BENCHMARK_NET = ip_network("198.18.0.0/15")


def bounded_text(value, maximum, label, *, empty=False):
    if not isinstance(value, str) or not (empty or value.strip()) or len(value) > maximum:
        raise ValueError(f"无效的{label}。")
    if any(ord(character) < 32 for character in value):
        raise ValueError(f"{label}不能包含控制字符。")
    return value.strip()


def github_parts(value):
    match = GITHUB.fullmatch(value)
    if not match:
        raise ValueError("请输入公开 GitHub 仓库地址 https://github.com/owner/repo。")
    owner, repo = match.groups()
    if repo.lower().endswith(".git"):
        repo = repo[:-4]
    if repo in ("", ".", "..") or owner.startswith("-") or owner.endswith("-"):
        raise ValueError("无效的 GitHub 仓库地址。")
    return owner, repo


def local_url(value):
    value = bounded_text(value, 2048, "本地应用地址")
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError as exc:
        raise ValueError("无效的本地应用地址。") from exc
    if (parts.scheme not in ("http", "https") or parts.hostname not in LOCAL_HOSTS or
            parts.username is not None or parts.password is not None or parts.query or parts.fragment or port == 0 or
            "\\" in value or any(c.isspace() for c in value)):
        raise ValueError("请输入 localhost、127.0.0.1 或 [::1] 的 HTTP(S) 应用地址，地址不应含凭据、查询串或片段。")
    host = "[::1]" if parts.hostname == "::1" else parts.hostname
    netloc = host + (f":{port}" if port is not None else "")
    return urlunsplit((parts.scheme, netloc, parts.path or "/", "", ""))


def local_directory(value):
    value = bounded_text(value, 4096, "本地项目目录")
    path = Path(value)
    if not path.is_absolute() or value.startswith(("\\\\", "//")):
        raise ValueError("请选择本机项目的完整目录路径。")
    try:
        path = path.resolve(strict=True)
    except OSError as exc:
        raise ValueError("本地项目目录不存在或无法访问。") from exc
    if not path.is_dir() or path == path.parent:
        raise ValueError("请选择有效的项目文件夹。")
    return path


def relative_directory(value):
    value = bounded_text(value, 512, "静态目录", empty=True).replace("\\", "/")
    path = PurePosixPath(value or ".")
    if path.is_absolute() or any(part == ".." or ":" in part for part in path.parts):
        raise ValueError("静态目录必须位于所选项目内。")
    return path.as_posix()


def check_path(value):
    value = bounded_text(value, 2048, "检查页面路径")
    if (not value.startswith("/") or value.startswith("//") or "\\" in unquote(value)
            or any(c in value for c in ("?", "#")) or any(c.isspace() for c in value)):
        raise ValueError("检查路径必须是本应用页面路径，例如 /about.html。")
    return value


def integer(value, minimum, maximum, label):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{label}必须在 {minimum}–{maximum} 范围内。")
    return value


def validate_asset_hosts(value):
    if not isinstance(value, list) or len(value) > 12:
        raise ValueError("最多允许填写 12 个外部静态资源域名。")
    hosts = []
    for item in value:
        host = bounded_text(item, 253, "静态资源域名").lower().rstrip(".")
        labels = host.split(".")
        if (len(labels) < 2 or not all(DNS_LABEL.fullmatch(label) for label in labels) or
                labels[-1] in PRIVATE_TLDS or not any(character.isalpha() for character in labels[-1])):
            raise ValueError("请填写公开 DNS 域名，例如 cdn.jsdelivr.net，不含协议、端口、IP 地址或通配符。")
        if host not in hosts:
            hosts.append(host)
    return hosts


def public_asset_addresses(hosts):
    """Resolve authorized public names before launch; pin the browser DNS result."""
    chosen = {}
    for host in hosts:
        try:
            addresses = {ip_address(record[4][0]) for record in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
        except (OSError, ValueError) as exc:
            raise ProjectSetupError(f"无法解析外部资源域名 {host}。") from exc
        # Some local TUN proxies synthesize 198.18/15 DNS responses for public
        # domains. Verify this special case with a trusted public DoH resolver;
        # never accept or pin the synthetic address itself.
        if addresses and any(address in BENCHMARK_NET for address in addresses) and all(
                address.is_global or address in BENCHMARK_NET for address in addresses):
            addresses = public_dns_addresses(host)
        if not addresses or any(not address.is_global for address in addresses):
            raise ProjectSetupError(f"外部资源域名 {host} 解析到了非公网地址。")
        chosen[host] = sorted(addresses, key=lambda address: (address.version, str(address)))[0]
    return chosen


def public_dns_addresses(host):
    addresses = set()
    for kind in ("A", "AAAA"):
        url = "https://dns.google/resolve?" + urlencode({"name": host, "type": kind})
        try:
            with download_request(url, "dns.google", accept="application/dns-json") as response:
                answer = json.loads(response.read(65536))
            if answer.get("Status") != 0:
                raise ValueError("DNS lookup failed")
            addresses.update(ip_address(record["data"]) for record in answer.get("Answer", []) if record["type"] in (1, 28))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise ProjectSetupError(f"无法通过公开 DNS 确认资源域名 {host}。") from exc
    return addresses


def validate_project_spec(spec):
    if not isinstance(spec, dict):
        raise ValueError("项目测试参数无效。")
    source = spec.get("source")
    if source == "local":
        target = str(local_directory(spec.get("target")))
    elif source == "github":
        owner, repo = github_parts(bounded_text(spec.get("target"), 256, "GitHub 地址"))
        target = f"https://github.com/{owner}/{repo}"
    else:
        raise ValueError("请选择本地项目或公开 GitHub 仓库。")
    mode = spec.get("serve_mode", "auto")
    if mode not in ("auto", "static", "url"):
        raise ValueError("无效的项目运行方式。")
    static_path = relative_directory(spec.get("static_path", "")) if mode == "static" else "."
    app_url = local_url(spec.get("app_url")) if mode == "url" else ""
    max_pages = integer(spec.get("max_pages", 8), 1, 20, "最多页面数")
    raw_checks = spec.get("checks", [])
    if not isinstance(raw_checks, list) or len(raw_checks) > 20:
        raise ValueError("最多支持 20 条页面文字检查。")
    checks = []
    for check in raw_checks:
        if not isinstance(check, dict) or set(check) != {"path", "text"}:
            raise ValueError("每条检查需要页面路径及预期显示的文字。")
        checks.append({"path": check_path(check["path"]), "text": bounded_text(check["text"], 300, "预期显示文字")})
    mandatory = {c["path"] for c in checks}
    mandatory.add(urlsplit(app_url).path if app_url else "/")
    if len(mandatory) > max_pages:
        raise ValueError("入口及检查页面数量超过最多页面数。")
    strategy = spec.get("strategy", "script")
    if strategy not in ("script", "ai"):
        raise ValueError("无效的项目测试策略。")
    clean = {"kind": "project", "source": source, "target": target, "serve_mode": mode,
             "static_path": static_path, "app_url": app_url, "max_pages": max_pages,
             "checks": checks, "strategy": strategy, "asset_hosts": validate_asset_hosts(spec.get("asset_hosts", []))}
    if strategy == "ai":
        if spec.get("provider") != "configured" or spec.get("online_consent") is not True:
            raise ValueError("AI 导航需要配置模型并确认本次在线调用。")
        clean.update(provider="configured", online_consent=True,
                     max_calls=integer(spec.get("max_calls", 4), 1, 20, "模型调用次数"),
                     max_output_tokens=integer(spec.get("max_output_tokens", 512), 128, 8192, "模型输出上限"),
                     allow_unknown_cost=spec.get("allow_unknown_cost") is True)
        if spec.get("max_micros") is not None:
            clean["max_micros"] = integer(spec["max_micros"], 1, 100_000_000, "费用微美元上限")
    return clean


def download_request(url, expected_host, *, accept=None):
    headers = {"User-Agent": "PersonaQA-project-preview/1.0"}
    if accept:
        headers["Accept"] = accept
    class Redirect(HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            target = urlsplit(newurl)
            if target.scheme != "https" or target.hostname != expected_host or target.username or target.password:
                raise ProjectSetupError("外部 HTTPS 请求发生未获准的跳转。")
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    response = build_opener(Redirect()).open(Request(url, headers=headers), timeout=45)
    final = urlsplit(response.geturl())
    if final.scheme != "https" or final.hostname != expected_host:
        response.close()
        raise ProjectSetupError("外部 HTTPS 请求发生未获准的跳转。")
    return response


def public_revision(owner, repo):
    url = f"https://api.github.com/repos/{owner}/{repo}/commits/HEAD"
    try:
        # The SHA media type avoids downloading an arbitrary-size commit patch.
        with download_request(url, "api.github.com", accept="application/vnd.github.sha") as response:
            revision = response.read(128).decode("ascii").strip()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ProjectSetupError("无法获取公开仓库的默认分支提交。请检查仓库是否公开，以及 GitHub 网络或限流。") from exc
    if not isinstance(revision, str) or not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ProjectSetupError("GitHub 未返回有效的提交标识。")
    return revision


def safe_archive_parts(name):
    path = PurePosixPath(name)
    if (path.is_absolute() or not path.parts or any(part in ("", ".", "..") or
            any(character in part for character in '<>:"\\|?*') or part.endswith((" ", ".")) or
            WINDOWS_RESERVED.match(part) for part in path.parts)):
        raise ProjectSetupError("公开仓库 ZIP 中存在不安全的文件路径。")
    return path.parts


def extract_github_archive(archive, destination):
    destination.mkdir(parents=True, exist_ok=False)
    with ZipFile(archive) as bundle:
        entries = bundle.infolist()
        if len(entries) > MAX_FILES or sum(info.file_size for info in entries) > MAX_UNPACKED:
            raise ProjectSetupError("仓库超过本地预览版的解压文件数量或体积上限。")
        root_name = None
        seen = set()
        for info in entries:
            parts = safe_archive_parts(info.filename)
            if root_name is None:
                root_name = parts[0]
            if parts[0] != root_name or stat.S_ISLNK(info.external_attr >> 16):
                raise ProjectSetupError("公开仓库 ZIP 包含符号链接或异常顶层目录。")
            if len(parts) == 1:
                if not info.is_dir():
                    raise ProjectSetupError("公开仓库 ZIP 顶层结构异常。")
                continue
            key = "/".join(parts[1:]).casefold()
            if key in seen:
                raise ProjectSetupError("仓库包含 Windows 上冲突的文件路径。")
            seen.add(key)
            path = destination.joinpath(*parts[1:])
            if info.is_dir():
                path.mkdir(parents=True, exist_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                with bundle.open(info) as source, path.open("xb") as target:
                    shutil.copyfileobj(source, target)
        if not seen:
            raise ProjectSetupError("公开仓库没有可测试的源文件。")


def download_github(target, destination):
    owner, repo = github_parts(target)
    revision = public_revision(owner, repo)
    archive = destination.with_name(destination.name + ".zip")
    archive.parent.mkdir(parents=True, exist_ok=True)
    digest = sha256()
    size = 0
    try:
        with download_request(f"https://codeload.github.com/{owner}/{repo}/zip/{revision}", "codeload.github.com") as response:
            with archive.open("xb") as stream:
                for block in iter(lambda: response.read(1024 * 1024), b""):
                    size += len(block)
                    if size > MAX_DOWNLOAD:
                        raise ProjectSetupError("公开仓库 ZIP 超过 100 MB 下载上限。")
                    digest.update(block)
                    stream.write(block)
        extract_github_archive(archive, destination)
    except (OSError, BadZipFile) as exc:
        raise ProjectSetupError("无法下载或解压 GitHub 公开仓库。") from exc
    return destination, {"kind": "github", "repository": target, "revision": revision,
                         "archive_sha256": digest.hexdigest(), "archive_bytes": size}


def prepare_source(spec, checkout):
    if spec["source"] == "github":
        return download_github(spec["target"], checkout)
    path = local_directory(spec["target"])
    return path, {"kind": "local", "directory": str(path), "revision": None}


def static_directory(source, spec):
    choices = (spec["static_path"],) if spec["serve_mode"] == "static" else STATIC_DIRS
    for relative in choices:
        path = (source / relative).resolve()
        if path.is_relative_to(source.resolve()) and path.is_dir():
            for filename in ("index.html", "index.htm"):
                index = path / filename
                if index.is_file() and index.resolve().is_relative_to(path):
                    return path
    if spec["serve_mode"] == "static":
        raise ProjectSetupError("指定静态目录未找到 index.html 或 index.htm。")
    raise ProjectSetupError("没有检测到已构建的静态网站。请先按项目说明启动应用，再选择已运行的本地地址。")


def public_static_file(root, path, blocked=()):
    requested = unquote(urlsplit(path).path)
    if "\\" in requested or "\0" in requested:
        return None
    parts = PurePosixPath(requested.lstrip("/")).parts
    if any(part == ".." or part.startswith(".") or part.lower() in PRIVATE_DIRS or ":" in part for part in parts):
        return None
    try:
        candidate = root.joinpath(*parts).resolve()
        if not candidate.is_relative_to(root) or any(candidate.is_relative_to(item) for item in blocked):
            return None
        if candidate.is_dir():
            candidate = next((candidate / name for name in ("index.html", "index.htm") if (candidate / name).is_file()), candidate)
        resolved = candidate.resolve()
        if (not resolved.is_relative_to(root) or not resolved.is_file() or
                any(resolved.is_relative_to(item) for item in blocked) or resolved.suffix.lower() not in STATIC_EXTENSIONS or
                any(part.startswith(".") or part.lower() in PRIVATE_DIRS for part in resolved.relative_to(root).parts)):
            return None
    except (OSError, ValueError):
        return None
    return resolved


@contextmanager
def serve_static(directory, blocked=()):
    root = directory.resolve()
    blocked = tuple(path.resolve() for path in blocked)

    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def send_head(self):
            if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
                self.send_error(HTTPStatus.FORBIDDEN)
                return None
            file = public_static_file(root, self.path, blocked)
            if file is None:
                self.send_error(HTTPStatus.NOT_FOUND)
                return None
            address = urlsplit(self.path)
            if not address.path.endswith("/") and file.name in ("index.html", "index.htm") and not address.path.endswith(file.name):
                self.send_response(HTTPStatus.MOVED_PERMANENTLY)
                self.send_header("Location", urlunsplit(("", "", address.path + "/", address.query, "")))
                self.send_header("Content-Length", "0")
                self.end_headers()
                return None
            try:
                stream = file.open("rb")
            except OSError:
                self.send_error(HTTPStatus.NOT_FOUND)
                return None
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", self.guess_type(str(file)))
            self.send_header("Content-Length", str(file.stat().st_size))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return stream

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/"
        finally:
            server.shutdown()
            thread.join(timeout=5)
