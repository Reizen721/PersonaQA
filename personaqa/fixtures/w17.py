"""One new W17 application, loopback listener and clock per attempt."""

from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from threading import Thread

from personaqa.events import new_id
from personaqa.legacy import legacy


_base, _challenge, _holdout = map(legacy, ("fixture", "challenge", "holdout"))
_factories = {}
for keys, factory in (
    (_base.CHOICES, _base.Workshop),
    (_challenge.ITEMS, _challenge.Challenge),
    (_holdout.ITEMS, _holdout.Holdout),
):
    for key in keys:
        if key in _factories:
            raise ValueError(f"duplicate W17 variant: {key}")
        _factories[key] = factory
CASES = tuple(_factories)
_source = b"".join(sha256(Path(m.__file__).read_bytes()).digest()
                   for m in (_base, _challenge, _holdout))


@dataclass(frozen=True, slots=True)
class Site:
    url: str
    advance: Callable[[], None]


class Fixture:
    """The owner retains reset metadata. Actors only receive a Site."""

    def __init__(self, case: str):
        if case not in _factories:
            raise ValueError(f"unknown W17 variant: {case}")
        self._case = case
        self.reset_hash = sha256(_source + case.encode()).hexdigest()
        self.instance_id = None
        self._resources = ExitStack()
        self._active = None

    def start(self) -> Site:
        if self._active is not None:
            raise RuntimeError("fixture already running")
        app = _factories[self._case](self._case)

        def advance():
            with app.lock:
                if self._active is not app:
                    raise RuntimeError("expired W17 clock")
                if app.tick >= 2:
                    raise RuntimeError("W17 deadline reached")
                app.tick += 1

        with ExitStack() as resources:
            resources.callback(app.sessions.clear)
            server = resources.enter_context(_base.server_for(app, port=0))
            # server_for defines a fresh handler class for this instance.
            # Bound idle connections so server_close can join every worker.
            server.RequestHandlerClass.timeout = 2
            server.daemon_threads = False
            site = Site(f"http://127.0.0.1:{server.server_port}", advance)
            thread = Thread(target=server.serve_forever, args=(0.01,),
                            name=f"W17-{server.server_port}", daemon=True)
            thread.start()
            resources.callback(thread.join)
            resources.callback(server.shutdown)
            self.instance_id = new_id()
            self._resources = resources.pop_all()
            self._active = app
        return site

    def close(self):
        if self._active is not None:
            with self._active.lock:
                self._active = None
            self._resources.close()

    def reset(self) -> Site:
        self.close()
        return self.start()

    def __enter__(self) -> Site:
        return self.start()

    def __exit__(self, *_):
        self.close()
