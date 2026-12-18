"""Export an existing verified batch into a new local report without mutating it."""

from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.parse import quote

from .evidence import read_batch
from .export import export
from .report import render
from .snapshot import BASE


def publish(batch: Path, out: Path):
    batch, out = Path(batch).absolute(), Path(out).absolute()
    kind = out.suffix.lower()
    if kind not in (".html", ".json", ".xml"):
        raise ValueError("report --out requires .html, .json or .xml")
    assets = out.with_suffix(".assets")
    if (out.exists() or out.is_symlink() or out.resolve().is_relative_to(batch.resolve())
            or out.resolve().is_relative_to(BASE) or out.resolve().is_relative_to(BASE.parent / "reference")
            or (kind == ".html" and (assets.is_symlink() or assets.exists()))):
        raise ValueError("choose a new report path outside the evidence directory")
    info, rows, missing = read_batch(batch)
    if "replay" in info:
        info["replay"]["missing_evidence"].extend(p for p in missing if p.startswith("minimal/"))
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent, prefix=".report-") as tmp:
        root = Path(tmp)
        # Only include verified W17 screenshots. Never copy arbitrary logs or browser storage.
        if kind == ".xml":
            export(root, rows, info)
            source = root / "junit.xml"
        elif kind == ".json":
            export(root, rows, info, evidence_root=batch)
            source = root / "report.json"
        else:
            data = root / "assets"
            for row in rows:
                for event in row["events"]:
                    name = event["screenshot"]
                    if name not in missing:
                        path = data / name
                        path.parent.mkdir(parents=True, exist_ok=True)
                        path.write_bytes((batch / name).read_bytes())
            export(data, rows, info)
            render(data, rows, info)
            html = data / "report.html"
            source = root / "index.html"
            # Tickets and JSON refer to assets from inside their own directory.
            text = re.sub(r'href="(?!#)', lambda _: 'href="' + quote(assets.name) + "/",
                          html.read_text("utf-8"))
            source.write_text(text, encoding="utf-8")
            html.unlink()
            data.rename(assets)
        source.rename(out)
