"""Where the simulations run: the normal CPython process pool, or (opt-in) long-lived PyPy worker processes.

Measured on an i9-9900K (identical results either way): PyPy's JIT is ~2x faster on repeated work like the route
sim and event options, but only ~10% faster once warm on the varied decks of the deck sim and the full analysis,
and its first run is slower while it compiles. So CPython is the default; PyPy (installed in data/pypy) is opt-in.
PyPy workers stay alive for the whole session to keep their compiled code, and any PyPy failure falls back to
CPython automatically.

    set STS_ENGINE=pypy         # use PyPy workers (python webapp.py / run_gui.bat inherit it)
"""
import concurrent.futures as CF
import os
import pickle
import queue
import struct
import subprocess
import sys
import threading
from pathlib import Path

HERE = Path(__file__).parent
PYPY = HERE / "data" / "pypy" / "pypy.exe"
WORKER = HERE / "sts_worker.py"

_lock = threading.Lock()
_pool = None
_broken = False
_broken_reason = ""  # why PyPy stopped this session (shown in Settings)
_cpy = None          # the CPython worker pool, kept alive between simulations (no start-up cost, warm caches)


def _engine_setting():
    env = os.environ.get("STS_ENGINE", "").lower()
    if env:
        return env
    try:
        import sts_config
        return sts_config.engine()
    except Exception:
        return "cpython"


def pypy_available():
    if getattr(sys, "frozen", False):                # the .exe has no PyPy
        return False
    return PYPY.exists() and _engine_setting() == "pypy" and not _broken


def engine():
    return "PyPy" if pypy_available() else "CPython"


def engine_note():
    """Why PyPy is not in use although it is selected and installed ('' if it is fine)."""
    return _broken_reason if _broken and PYPY.exists() and _engine_setting() == "pypy" else ""


def _module_of(fn):
    mod = fn.__module__
    if mod == "__main__":                      # e.g. `python sts_routes.py`: the worker imports it by file name
        mod = Path(sys.modules["__main__"].__file__).stem
    return mod


class _Worker:
    def __init__(self):
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.p = subprocess.Popen([str(PYPY), "-u", str(WORKER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, cwd=str(HERE), creationflags=flags)

    def call(self, mod, name, arg):
        body = pickle.dumps((mod, name, arg), protocol=4)
        self.p.stdin.write(struct.pack("<I", len(body)) + body)
        self.p.stdin.flush()
        head = self.p.stdout.read(4)
        if len(head) < 4:
            raise RuntimeError("PyPy worker stopped")
        ok, res = pickle.loads(self.p.stdout.read(struct.unpack("<I", head)[0]))
        if not ok:
            raise RuntimeError(res)
        return res

    def close(self):
        try:
            self.p.stdin.close()
            self.p.wait(timeout=3)
        except Exception:
            self.p.kill()


class PyPyPool:
    """Same .map(fn, items) as a ProcessPoolExecutor, but on long-lived PyPy processes."""

    def __init__(self, workers):
        self.workers = [_Worker() for _ in range(workers)]
        self.busy = threading.Lock()

    def map(self, fn, items, chunksize=1):
        items = list(items)
        mod, name = _module_of(fn), fn.__name__
        out = [None] * len(items)
        todo = queue.Queue()
        for i, x in enumerate(items):
            todo.put((i, x))
        errors = []

        def run(w):
            while not errors:
                try:
                    i, x = todo.get_nowait()
                except queue.Empty:
                    return
                try:
                    out[i] = w.call(mod, name, x)
                except Exception as e:
                    errors.append(e)
        with self.busy:                         # one batch at a time per worker set
            ts = [threading.Thread(target=run, args=(w,), daemon=True) for w in self.workers]
            for t in ts:
                t.start()
            for t in ts:
                t.join()
        if errors:
            raise errors[0]
        return out

    def close(self):
        for w in self.workers:
            w.close()


class Pool:
    """What sts_analysis.Runner hands out as .pool: PyPy when possible, CPython otherwise (or after a failure)."""

    def __init__(self, workers, log=print):
        self.n = workers
        self.log = log
        self._cpy = None

    def _cpython(self):
        global _cpy
        with _lock:
            if _cpy is None or _cpy[0] != self.n:
                if _cpy is not None:
                    _cpy[1].shutdown(wait=False, cancel_futures=True)
                _cpy = (self.n, CF.ProcessPoolExecutor(self.n))
            return _cpy[1]

    def map(self, fn, items, chunksize=1):
        global _broken, _broken_reason
        items = list(items)
        if pypy_available():
            try:
                return get_pypy(self.n).map(fn, items)
            except Exception as e:
                _broken = True
                _broken_reason = (str(e).splitlines() or [type(e).__name__])[0][:160]
                self.log(f"(PyPy stopped: {_broken_reason}. Using CPython until the app restarts.)")
                shutdown()
        try:
            return list(self._cpython().map(fn, items, chunksize=chunksize))
        except CF.process.BrokenProcessPool:          # a worker died: start a fresh pool once
            global _cpy
            with _lock:
                _cpy = None
            return list(self._cpython().map(fn, items, chunksize=chunksize))

    def shutdown(self, wait=True):
        pass                                          # the pool stays alive for the next simulation


def _shutdown_cpython():
    """Close the kept-alive CPython pool when the program ends (else Windows reports handle errors at exit)."""
    global _cpy
    with _lock:
        if _cpy is not None:
            try:
                _cpy[1].shutdown(wait=True, cancel_futures=True)
            except Exception:
                pass
            _cpy = None


import atexit  # noqa: E402
atexit.register(_shutdown_cpython)


def get_pypy(workers):
    global _pool
    with _lock:
        if _pool is None or len(_pool.workers) != workers:
            if _pool is not None:
                _pool.close()
            _pool = PyPyPool(workers)
        return _pool


def warm_up(workers=None):
    """Start the PyPy workers and let their JIT compile the simulator (a few seconds, in the background)."""
    if not pypy_available():
        return
    if not workers:
        try:
            import sts_config                          # the Threads setting: the same pool the simulations will use
            workers = sts_config.threads()
        except Exception:
            workers = max(1, (os.cpu_count() or 2) - 1)
    n = workers
    try:
        get_pypy(n).map(_warm_fn(), [i for i in range(n * 2)])
    except Exception:
        pass


def _warm_fn():
    import sts_pool_warm
    return sts_pool_warm.warm


def shutdown():
    global _pool
    _shutdown_cpython()
    with _lock:
        if _pool is not None:
            _pool.close()
            _pool = None
