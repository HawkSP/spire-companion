"""Simulation worker run by PyPy (see sts_pool.py). Reads jobs from stdin, writes results to stdout.

Each message is a 4-byte length + a pickle. A job is (module, function, argument); the reply is (ok, result or error).
The simulator only needs the standard library, so it runs unchanged under PyPy - about twice as fast once warm.
"""
import importlib
import pickle
import struct
import sys
import traceback
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "tools"))


def main():
    inp, out = sys.stdin.buffer, sys.stdout.buffer
    sys.stdout = sys.stderr          # anything the simulator prints must not corrupt the reply stream
    while True:
        head = inp.read(4)
        if len(head) < 4:
            return
        n = struct.unpack("<I", head)[0]
        mod, name, arg = pickle.loads(inp.read(n))
        try:
            res = (True, getattr(importlib.import_module(mod), name)(arg))
        except BaseException as e:
            res = (False, f"{type(e).__name__}: {e}\n{traceback.format_exc()}")
        body = pickle.dumps(res, protocol=4)
        out.write(struct.pack("<I", len(body)) + body)
        out.flush()


if __name__ == "__main__":
    main()
