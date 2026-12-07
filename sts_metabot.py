"""Win-rate / pick-rate stats for StS2 cards and relics from MetaBot.GG.

Uses MetaBot's public read-only MCP endpoint (https://metabot.gg/en/ai): no key,
~60 requests/min per IP. We stay at ~45/min, honour 429 Retry-After, and cache to
data/metabot.json so a full refresh happens at most every few days.

Data from MetaBot.GG (https://metabot.gg/en/slay-the-spire-2); every entry keeps
its metabot.gg page link for attribution.

    python sts_metabot.py            # refresh stale entries (Defect + colorless first)
    python sts_metabot.py --all      # refetch everything
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

import sts_home

ENDPOINT = "https://metabot.gg/api/mcp"
HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(str(sts_home.DATA), "metabot.json")
MAX_AGE = 3 * 24 * 3600
DELAY = 1.35                       # seconds between requests (~45/min)
ATTRIBUTION = "Win/pick rates: MetaBot.GG (https://metabot.gg/en/slay-the-spire-2)"
CHAR_POOLS = ["defect", "ironclad", "silent", "necrobinder", "regent"]
SKIP_POOLS = {"token", "status", "quest"}


def _call(tool, args, _id=[0]):
    _id[0] += 1
    body = json.dumps({"jsonrpc": "2.0", "id": _id[0], "method": "tools/call",
                       "params": {"name": tool, "arguments": args}}).encode()
    req = urllib.request.Request(ENDPOINT, data=body, headers={
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "User-Agent": "sts2-helper/1.0 (personal offline tool)"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read().decode("utf-8", "replace")
            break
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(float(e.headers.get("Retry-After") or 30))
                continue
            if e.code >= 500:
                time.sleep(10 * (attempt + 1))
                continue
            raise
        except urllib.error.URLError:
            time.sleep(5 * (attempt + 1))
    else:
        raise RuntimeError("MetaBot unreachable")
    for line in raw.splitlines():
        if line.startswith("data: "):
            raw = line[6:]
            break
    res = json.loads(raw).get("result") or {}
    return res.get("structuredContent") or {}


def _pct(s):
    m = re.search(r"([\d.]+)", s or "")
    return float(m.group(1)) / 100 if m else None


def lookup(name):
    sc = _call("lookup_game_entity", {"game": "slay-the-spire-2", "name": name})
    if sc.get("kind") != "entity":
        return None
    st = {s["label"]: s["value"] for s in sc.get("stats", [])}
    return {"title": sc.get("title"), "subtitle": sc.get("subtitle", ""),
            "tier": st.get("Tier"), "win_rate": _pct(st.get("Win rate")),
            "pick_rate": _pct(st.get("Pick rate")),
            "url": (sc.get("cta") or {}).get("url")}


def _slug(model_id):
    return model_id.split(".", 1)[1].lower()


def targets(gd):
    """(kind, id, name) for every card/relic MetaBot can know about, Defect first."""
    order = {p: i for i, p in enumerate(["defect", "colorless"] + CHAR_POOLS[1:])}
    cards = [(c["pool"], k, c["name"]) for k, c in gd["cards"].items()
             if c["pool"] not in SKIP_POOLS and c["rarity"] != "Basic"]
    cards.sort(key=lambda x: order.get(x[0], 9))
    out = [("card", k, n) for _, k, n in cards]
    out += [("relic", k, r["name"]) for k, r in gd["relics"].items()]
    return out


def load():
    try:
        with open(CACHE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"entries": {}, "fetched": 0}


def save(db):
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    tmp = CACHE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(db, f, indent=1)
    os.replace(tmp, CACHE)


def refresh(gd, force=False, log=print, stop=lambda: False):
    """Fetch missing/stale entries. Saves every 20 so it can be interrupted."""
    db = load()
    now = time.time()
    todo = [t for t in targets(gd)
            if force or now - db["entries"].get(t[1], {}).get("t", 0) > MAX_AGE]
    log(f"MetaBot: {len(todo)} entries to fetch (~{len(todo) * DELAY / 60:.0f} min)")
    fails = 0
    for i, (kind, mid, name) in enumerate(todo):
        if stop():
            break
        try:
            r = lookup(name)
            fails = 0
        except Exception as e:                      # network trouble: skip, give up after 5 in a row
            fails += 1
            log(f"MetaBot: {name}: {e}")
            if fails >= 5:
                log("MetaBot: stopped, will resume next time")
                break
            time.sleep(DELAY)
            continue
        ok = r and r["url"] and r["url"].rstrip("/").endswith("/" + _slug(mid)) \
            and f"/{kind}/" in r["url"]
        db["entries"][mid] = dict(r, t=now, kind=kind) if ok else {"t": now, "kind": kind, "missing": True}
        if i % 20 == 19:
            db["fetched"] = now
            save(db)
            log(f"MetaBot: {i + 1}/{len(todo)}")
        time.sleep(DELAY)
    db["fetched"] = now
    save(db)
    return db


def stats(db=None):
    """id -> entry with win_rate / pick_rate / tier / url (missing entries dropped)."""
    db = db or load()
    return {k: v for k, v in db["entries"].items() if not v.get("missing") and v.get("win_rate") is not None}


def class_baselines(gd, st):
    """Average card win rate per pool, weighted by pick rate (the 'typical deck' WR)."""
    out = {}
    for pool in CHAR_POOLS + ["colorless"]:
        xs = [(st[k]["win_rate"], st[k]["pick_rate"] or 0.001) for k, c in gd["cards"].items()
              if c["pool"] == pool and k in st]
        if xs:
            out[pool] = sum(w * p for w, p in xs) / sum(p for _, p in xs)
    return out


def adjusted(gd, st=None, prior_n=40.0):
    """Shrunk win-rate delta vs the card's class average.

    MetaBot gives no per-card sample size, so pick rate stands in for it: a card picked
    0.5% of the time has few runs behind it and is pulled hard toward its class average.
    Returns id -> {"wr", "delta", "conf"} (delta in win-rate points, conf 0..1).
    """
    st = st if st is not None else stats()
    base = class_baselines(gd, st)
    allwr = sum(base.values()) / len(base) if base else 0.2
    out = {}
    for k, e in st.items():
        c = gd["cards"].get(k) or gd["relics"].get(k) or {}
        b = base.get(c.get("pool"), allwr)
        n = (e.get("pick_rate") or 0) * 4000          # rough runs-behind-it proxy
        w = n / (n + prior_n)
        wr = b + w * (e["win_rate"] - b)
        out[k] = {"wr": e["win_rate"], "delta": (wr - b) * 100, "conf": w,
                  "tier": e.get("tier"), "pick": e.get("pick_rate"), "url": e.get("url")}
    return out


if __name__ == "__main__":
    sys.path.insert(0, HERE)
    import sts_gamedata as G
    gd = G.load(print)
    refresh(gd, force="--all" in sys.argv)
    print(ATTRIBUTION)
