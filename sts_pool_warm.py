"""Warm-up job for the PyPy workers: a few quick fights so the JIT compiles the simulator before you need it."""


def warm(i):
    import sts_sim as S
    S.evaluate(S.starter(), act=i % 3, n=120, seed=900 + i, asc=9)
    return i
