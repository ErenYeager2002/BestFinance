"""One reentrant lifecycle lock per runtime, shared by Hub and publishers."""
from contextlib import contextmanager
from pathlib import Path
import threading

_guard = threading.Lock()
_locks = {}
_held = threading.local()


@contextmanager
def runtime_file_lock(runtime_dir: Path):
    from qwenpaw.agents.skill_system.store import _file_write_lock

    path = str(runtime_dir.resolve() / '.lifecycle.lock')
    with _guard:
        lock = _locks.setdefault(path, threading.RLock())
    with lock:
        held = getattr(_held, 'paths', None)
        if held is None:
            held = _held.paths = set()
        if path in held:
            yield
            return
        with _file_write_lock(Path(path)):
            held.add(path)
            try:
                yield
            finally:
                held.remove(path)
