"""Engine settings (data/settings.json) - the app's Settings menu edits these.

    depth       how far ahead the combat bot thinks (1-7):
                  1  one-card lookahead (fastest)
                  2-4 plan the rest of the turn for the 2/3/4 best first cards, follow the plan until a draw
                  5-7 plan for the 4/6/8 best first cards and re-plan after every card (slowest, strongest)
    precision   how many fights each option gets (x0.4 quick ... x4 maximum); noise shrinks with sqrt(fights)
    threads     CPU worker processes (0 = all cores but one)
    engine      "cpython" or "pypy" (if data/pypy is installed)
    screening   quick look at every option first, full precision only for the contenders (shop, card picks)
    save_dir / game_dir   where your saves / the game are, if not found automatically (see sts_paths.py)
    check_updates         look for a new release on GitHub a few seconds after start-up (see sts_update.py)
"""
import json
import os
from pathlib import Path

import sts_home

FILE = sts_home.DATA / "settings.json"
DEFAULTS = {"depth": 4, "precision": 1.0, "threads": 0, "engine": "cpython", "screening": True, "check_updates": True,
            "save_dir": "", "game_dir": ""}
DEPTH_BEAM = {1: 0, 2: 2, 3: 3, 4: 4, 5: -4, 6: -6, 7: -8}     # sts_sim.BOT_BEAM (negative = re-plan every card)
DEPTH_INFO = {1: ("Instinct", "Plays the card that looks best right now."),
              2: ("Aware", "Picks its 2 best opening cards and plans the rest of the turn for each."),
              3: ("Tactical", "Picks its 3 best opening cards and plans the rest of the turn for each."),
              4: ("Strategic", "Picks its 4 best opening cards, plans the rest of the turn for each, and sticks to the plan unless a draw changes the hand."),
              5: ("Deep", "Re-plans after every card, weighing 4 options each time."),
              6: ("Deeper", "Re-plans after every card, weighing 6 options each time."),
              7: ("Abyss", "Re-plans after every card, weighing 8 options each time. The slowest and strongest.")}
PRECISION = {0.4: "Quick", 1.0: "Standard", 2.0: "High", 4.0: "Maximum"}
OLD_BOT = {"fast": 1, "smart": 4, "thorough": 5}

_cache = {"mtime": None, "data": None}


def load():
    try:
        mt = FILE.stat().st_mtime
    except OSError:
        mt = None
    if _cache["data"] is not None and _cache["mtime"] == mt:
        return dict(_cache["data"])
    d = dict(DEFAULTS)
    try:
        raw = json.loads(FILE.read_text(encoding="utf-8"))
        if "bot" in raw and "depth" not in raw:            # settings from before depth existed
            raw["depth"] = OLD_BOT.get(raw["bot"], 4)
        d.update({k: raw[k] for k in DEFAULTS if k in raw})
        d.update({k: v for k, v in raw.items() if k not in DEFAULTS})      # keep anything else
    except Exception:
        pass
    _cache.update(mtime=mt, data=d)
    return dict(d)


def save(new):
    d = load()
    for k, v in new.items():
        if k == "depth":
            d[k] = max(1, min(7, int(v)))
        elif k == "precision":
            d[k] = min(PRECISION, key=lambda p: abs(p - float(v)))
        elif k == "threads":
            d[k] = max(0, min(os.cpu_count() or 1, int(v)))
        elif k == "engine":
            d[k] = "pypy" if v == "pypy" else "cpython"
        elif k in ("screening", "check_updates"):
            d[k] = bool(v)
        elif k in ("save_dir", "game_dir"):
            d[k] = str(v or "").strip()
    d.pop("bot", None)
    FILE.parent.mkdir(exist_ok=True)
    FILE.write_text(json.dumps(d, indent=1), encoding="utf-8")
    _cache.update(mtime=None, data=None)
    return load()


def beam():
    return DEPTH_BEAM.get(int(load()["depth"]), 4)


def precision():
    return float(load()["precision"])


def threads():
    t = int(load()["threads"])
    return t if t > 0 else max(1, (os.cpu_count() or 2) - 1)


def engine():
    return load()["engine"]


def screening():
    return bool(load()["screening"])
