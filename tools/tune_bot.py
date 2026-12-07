"""Tune the simulator bot's decision weights: pick the ones that lose the least HP over a mix of decks.

    python tools/tune_bot.py 9            # the old grid search over W_BLOCK / W_ORB / W_POW
    python tools/tune_bot.py 9 --cem      # cross-entropy method over 6 weights (recommended)

--cem: a population of weight vectors is drawn from a Gaussian, each plays the same fights (common random numbers,
so differences are the weights, not luck) with real decks - standard ones, your current run and your finished
runs' decks - the best quarter refits the Gaussian, and so on for a few generations. The winner is then checked
against the current weights on fresh seeds it never saw; only a clear improvement is worth adopting.
"""
import concurrent.futures as CF
import itertools
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import sts_analysis as A
import sts_sim as S

NAMES = ["W_BLOCK", "W_ORB", "W_POW", "W_KILL", "W_POT", "W_HP"]


def run(args):
    wb, wo, wp, deck, act, hp, relics, asc = args
    S.W_BLOCK, S.W_ORB, S.W_POW = wb, wo, wp
    return S.evaluate(deck, act=act, n=600, maxhp=hp, seed=99, relics=relics, asc=asc, relic_maxhp=False)["hp_lost"]


def run_vec(args):
    """One weight vector over every deck: mean HP lost per fight."""
    w, decks, n, seed, beam = args
    for k, v in zip(NAMES, w):
        setattr(S, k, float(v))
    tot = 0.0
    for deck, act, hp, relics, asc in decks:
        tot += S.evaluate(deck, act=act, n=n, maxhp=hp, seed=seed, relics=relics, asc=asc, relic_maxhp=False,
                          beam=beam)["hp_lost"]
    return tot / len(decks)


def decks_for(asc):
    ctx = A.contexts(asc)
    core = ("RELIC.CRACKED_CORE",)
    decks = [(c["deck"], c["act"], c["maxhp"], core, asc) for c in ctx]
    for extra in ("CARD.LOOP", "CARD.DEFRAGMENT", "CARD.ECHO_FORM"):
        decks.append((ctx[1]["deck"] + [(extra, False)], 1, 80, core, asc))
    try:                                   # your current run's deck and relics
        import sts_save_reader as R
        sv = R.load_save(R.find_current_save())
        sc = A.save_context(sv)
        decks.append(([(c, u) for c, u in sc["deck"] if c.split("@")[0] in S.gd()["cards"]], sc["act"], sc["maxhp"],
                      sc["relics"], sc["asc"]))
    except Exception:
        pass
    try:                                   # decks from your finished runs that got far (built-up decks)
        import sts_history as H
        got = 0
        for rid, run in H.load_all():
            p = run["players"][0]
            if not p["character"].endswith("DEFECT") or len(run.get("map_point_history") or []) < 2:
                continue
            deck = [(A.card_key(c), bool(c.get("current_upgrade_level"))) for c in p["deck"]]
            deck = [(c, u) for c, u in deck if c.split("@")[0] in S.gd()["cards"]]
            act = min(2, len(run["map_point_history"]) - 1)
            decks.append((deck, act, 80, tuple(r["id"] for r in p["relics"]), run.get("ascension", 0)))
            got += 1
            if got >= 4:
                break
    except Exception:
        pass
    return decks


def cem(asc, gens=7, pop=14, n=100, beam=4):
    decks = decks_for(asc)
    cur = np.array([getattr(S, k) for k in NAMES], float)
    mu, sd = cur.copy(), np.maximum(cur * 0.25, 0.1)
    lo = np.array([1.0, 0.2, 0.2, 0.0, 0.0, 0.0])
    rng = np.random.default_rng(5)
    best = (None, 1e9)
    with CF.ProcessPoolExecutor() as ex:
        for g in range(gens):
            cand = [mu] + [np.maximum(lo, rng.normal(mu, sd)) for _ in range(pop - 1)]
            scores = list(ex.map(run_vec, [(c, decks, n, 300 + g, beam) for c in cand]))
            order = np.argsort(scores)
            elite = np.array([cand[i] for i in order[:max(3, pop // 4)]])
            mu, sd = elite.mean(0), np.maximum(elite.std(0), 0.03 * np.abs(elite.mean(0)) + 0.02)
            if scores[order[0]] < best[1]:
                best = (cand[order[0]], scores[order[0]])
            print(f"gen {g + 1}: best {scores[order[0]]:.3f}  mean {np.mean(scores):.3f}  mu " +
                  " ".join(f"{k}={v:.2f}" for k, v in zip(NAMES, mu)), flush=True)
        # validation on fresh seeds: current vs CEM mean vs best seen
        cands = {"current": cur, "cem_mean": mu, "best_seen": best[0]}
        val = {}
        for name, w in cands.items():
            val[name] = list(ex.map(run_vec, [(w, decks, n, 9000 + k, beam) for k in range(6)]))
    print("\nVALIDATION (fresh seeds, HP lost per fight, lower is better):")
    base = np.array(val["current"])
    for name, v in val.items():
        v = np.array(v)
        d = v - base
        print(f"  {name:10} {v.mean():.3f}  vs current {d.mean():+.3f} ± {2 * d.std(ddof=1) / len(d) ** 0.5:.3f}   " +
              " ".join(f"{k}={x:.2f}" for k, x in zip(NAMES, cands[name])))


if __name__ == "__main__":
    asc = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 9
    if "--cem" in sys.argv:
        cem(asc)
        sys.exit()
    ctx = A.contexts(asc)
    core = ("RELIC.CRACKED_CORE",)
    decks = [(c["deck"], c["act"], c["maxhp"], core) for c in ctx]
    grid = list(itertools.product([2.8, 3.5, 4.2, 5.0], [0.7, 1.0, 1.3], [0.55, 0.75, 0.95]))
    jobs = [(wb, wo, wp, d, a, h, r, asc) for wb, wo, wp in grid for d, a, h, r in decks]
    with CF.ProcessPoolExecutor() as ex:
        out = list(ex.map(run, jobs, chunksize=2))
    k = len(decks)
    res = sorted((sum(out[i * k:(i + 1) * k]) / k, g) for i, g in enumerate(grid))
    for r, g in res[:8]:
        print(f"{r:6.2f}  W_BLOCK={g[0]} W_ORB={g[1]} W_POW={g[2]}")
