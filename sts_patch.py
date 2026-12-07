"""What changed in the last Slay the Spire 2 update, and whether the simulator picks it up by itself.

When the game updates, sts_gamedata rebuilds its data from your new install and calls record(old, new): every card,
relic, potion and enchantment that was added, removed or changed is saved to patch_changes.json (data only, so this
runs anywhere). classify() then sorts each change:

    auto          picked up by itself: numbers the simulator reads from the game, or wording its generic card rules
                  still fully understand
    check         may be simulated wrongly until Spire Companion is updated: a hand-written card whose wording or code
                  changed, a relic whose numbers are written into the simulator, ...
    not_modelled  new, and the simulator doesn't model it (yet)
    info          changed, but the simulator doesn't use it in fights anyway (e.g. a non-combat relic)
    removed       gone from the game
"""
import difflib
import json
import re
import time

import sts_home

FILE = sts_home.DATA / "patch_changes.json"
KINDS = ("cards", "relics", "potions", "enchantments")
NUMBERS = {"vars", "upgrade", "cost", "star_cost", "max_upgrades", "rarity"}    # changes that are only numbers/labels
BEHAVIOUR = {"text", "refs", "keywords", "type", "target", "usage", "class", "pool"}
KEEP = 6                                                                          # game updates remembered


# ---------- record (runs when game data is rebuilt) ----------
def diff(old, new):
    """[{kind, id, name, change: new|removed|changed, fields: [...], before, after}] between two game-data dicts."""
    out = []
    for kind in KINDS:
        a, b = old.get(kind) or {}, new.get(kind) or {}
        for k in sorted(set(a) | set(b)):
            x, y = a.get(k), b.get(k)
            if x == y:
                continue
            name = (y or x).get("name", k)
            if x is None:
                out.append({"kind": kind, "id": k, "name": name, "change": "new", "fields": [], "before": None, "after": y})
            elif y is None:
                out.append({"kind": kind, "id": k, "name": name, "change": "removed", "fields": [], "before": x, "after": None})
            else:
                fields = sorted(f for f in set(x) | set(y) if x.get(f) != y.get(f))
                out.append({"kind": kind, "id": k, "name": name, "change": "changed", "fields": fields, "before": x, "after": y})
    return out


def record(old, new):
    """Save what changed between the previous and the new game data (call after a rebuild)."""
    if not old or not new or (old.get("version"), old.get("assembly_hash")) == (new.get("version"), new.get("assembly_hash")):
        return None
    entry = {"from": old.get("version"), "to": new.get("version"), "time": time.time(), "seen": False,
             "changes": diff(old, new)}
    hist = load_all()
    hist = [h for h in hist if (h.get("from"), h.get("to")) != (entry["from"], entry["to"])]
    hist.insert(0, entry)
    FILE.parent.mkdir(parents=True, exist_ok=True)
    FILE.write_text(json.dumps(hist[:KEEP], indent=1), encoding="utf-8")
    return entry


def load_all():
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except Exception:
        return []


def mark_seen():
    hist = load_all()
    if hist:
        hist[0]["seen"] = True
        FILE.write_text(json.dumps(hist, indent=1), encoding="utf-8")


# ---------- classify (needs the simulator) ----------
def _sources():
    """The simulator's source text (the .exe ships a copy in sources/), to see which relics read their numbers."""
    base = sts_home.APP / "sources" if sts_home.FROZEN else sts_home.APP
    return "\n".join(p.read_text(encoding="utf-8", errors="replace")
                     for p in [base / "sts_sim.py", *sorted(base.glob("sts_char_*.py"))] if p.exists())


def _rvar_relics(src):
    return set(re.findall(r'rvar\("(\w+)"', src))


def _card_status(c, S):
    """auto / check / partial for a card as it is now."""
    cls = c["after"]["class"]
    hand_written = cls in S.SPECIAL or cls in S.HOOKED_POWERS
    if c["change"] == "changed" and not (set(c["fields"]) & BEHAVIOUR):
        return "auto", "New numbers; the simulator reads them from the game."
    try:
        t = S.tmpl(c["id"], False)
        cover = S.coverage(t)
    except Exception:
        cover = "none"
    if c["change"] == "new":
        if hand_written or cover == "full":
            return "auto", "New, and fully covered by the simulator's card rules."
        if cover == "multiplayer":
            return "info", "New multiplayer card (not simulated)."
        return "not_modelled", "New: the simulator only partly models it." if cover == "partial" else "New: not modelled yet."
    what = ", ".join({"text": "wording", "refs": "game code", "keywords": "keywords", "type": "type", "target": "target",
                      "usage": "use", "class": "code", "pool": "character"}.get(f, f) for f in c["fields"] if f in BEHAVIOUR)
    if hand_written:
        return "check", f"Its {what} changed and the simulator plays it with hand-written rules, which may now be out of date."
    if cover == "full":
        return "auto", f"Its {what} changed; the simulator's card rules still cover all of it."
    return "check", f"Its {what} changed and the simulator now only partly understands it."


def _relic_status(c, S, rvars):
    cls = (c["after"] or c["before"])["class"]
    modelled = cls in S.SIM_RELICS
    if c["change"] == "new":
        return ("auto", "New, and already in the simulator.") if modelled else ("not_modelled", "New: not simulated yet.")
    if not modelled:
        return "info", "The simulator doesn't use this relic in fights."
    if not (set(c["fields"]) & BEHAVIOUR):
        if cls in rvars:
            return "auto", "New numbers; the simulator reads them from the game."
        return "check", "New numbers, but the simulator has this relic's old numbers written in."
    return "check", "Its wording or code changed; the simulator's version may be out of date."


def _potion_status(c, S):
    p = c["after"]
    try:
        ops = S._pfx(p["class"], p.get("vars") or {})
    except Exception:
        ops = None
    if not ops:
        return ("not_modelled" if c["change"] == "new" else "info"), "The simulator doesn't use this potion's effect."
    if c["change"] == "new":
        return "auto", "New, and its effect is simulated."
    if not (set(c["fields"]) & BEHAVIOUR):
        return "auto", "New numbers; the simulator reads them from the game."
    return "check", "Its wording or code changed; the simulator's version may be out of date."


def _text(item, kind, G):
    if not item:
        return ""
    try:
        return G.card_text(item) if kind == "cards" else G.describe(item)
    except Exception:
        return item.get("text", "")


def word_diff(a, b):
    """[{t, op: same|del|add}] word by word, for showing old vs new text."""
    aw, bw = re.findall(r"\S+|\s+", a or ""), re.findall(r"\S+|\s+", b or "")
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(a=aw, b=bw, autojunk=False).get_opcodes():
        if op == "equal":
            out.append({"t": "".join(aw[i1:i2]), "op": "same"})
        else:
            if i2 > i1:
                out.append({"t": "".join(aw[i1:i2]), "op": "del"})
            if j2 > j1:
                out.append({"t": "".join(bw[j1:j2]), "op": "add"})
    return out


def classify(entry):
    """The latest (or given) game update's changes, each with a status and a plain-English note."""
    import sts_gamedata as G
    import sts_sim as S
    S._init_pools()
    rvars = _rvar_relics(_sources())
    rows = []
    for c in entry.get("changes", []):
        k = c["kind"]
        if c["change"] == "removed":
            st, why = "removed", "Removed from the game."
        elif k == "cards":
            st, why = _card_status(c, S)
        elif k == "relics":
            st, why = _relic_status(c, S, rvars)
        elif k == "potions":
            st, why = _potion_status(c, S)
        else:
            st, why = ("info", "Enchantment changed.")
        before, after = _text(c["before"], k, G), _text(c["after"], k, G)
        rows.append({"kind": k, "id": c["id"], "name": c["name"], "change": c["change"], "status": st, "why": why,
                     "fields": c["fields"], "text": word_diff(before, after) if c["change"] == "changed" else
                     [{"t": after or before, "op": "same"}], "numbers": _numbers(c)})
    order = {"check": 0, "not_modelled": 1, "auto": 2, "info": 3, "removed": 4}
    rows.sort(key=lambda r: (order[r["status"]], KINDS.index(r["kind"]), r["name"]))
    counts = {s: sum(1 for r in rows if r["status"] == s) for s in order}
    return {"from": entry.get("from"), "to": entry.get("to"), "time": entry.get("time"), "seen": entry.get("seen", False),
            "rows": rows, "counts": counts}


def _numbers(c):
    """'Damage 6 -> 7', 'cost 1 -> 0' for changed numbers."""
    if c["change"] != "changed":
        return []
    a, b, out = c["before"], c["after"], []
    for name in sorted(set(a.get("vars") or {}) | set(b.get("vars") or {})):
        x, y = (a.get("vars") or {}).get(name), (b.get("vars") or {}).get(name)
        if x != y:
            out.append(f"{re.sub(r'Power$', '', name)} {_n(x)} → {_n(y)}")
    if a.get("cost") != b.get("cost"):
        out.append(f"cost {_n(a.get('cost'))} → {_n(b.get('cost'))}")
    ua, ub = (a.get("upgrade") or {}).get("vars") or {}, (b.get("upgrade") or {}).get("vars") or {}
    for name in sorted(set(ua) | set(ub)):
        if ua.get(name) != ub.get(name):
            out.append(f"upgrade {re.sub(r'Power$', '', name)} +{_n(ua.get(name, 0))} → +{_n(ub.get(name, 0))}")
    return out


def _n(x):
    return "–" if x is None else int(x) if isinstance(x, float) and x.is_integer() else x


def flagged():
    """Ids from the latest game update that may be simulated wrongly ({id: note})."""
    hist = load_all()
    if not hist:
        return {}
    try:
        res = classify(hist[0])
    except Exception:
        return {}
    return {r["id"]: r["why"] for r in res["rows"] if r["status"] in ("check", "not_modelled")}
