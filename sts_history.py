"""Your run history: every finished run the game recorded, read from its history files (read-only).

Slay the Spire 2 writes one JSON file per finished run to
    %APPDATA%/SlayTheSpire2/<platform>/<id>/profile<N>/saves/history/<start time>.run
with the whole run floor by floor: every card, relic and potion reward offered and what you took, events and
the option chosen, shop purchases, rest-site choices, upgrades/removals/transforms, potions used, and HP and gold
after each floor. This module turns those files into:

    summaries()      one line per run (result, ascension, floor, killer, deck size, time ...)
    detail(id)       one run floor by floor, with an HP curve and a written review
    aggregate(runs)  your stats across runs: win rate by ascension, what kills you, the fights that hurt most,
                     and how the cards/relics you take relate to clearing the act

How picks are judged (aggregate): for every reward, the outcome is "did that run clear the act it was in?"
(beat the act boss; the last act = won). A card's number is how much more often you cleared the act after taking
it than you did after all rewards in the same act - so a card picked late isn't flattered just by appearing in
longer runs. Small samples are noisy: the page shows how many times each was taken.

    python sts_history.py              # list your runs
    python sts_history.py <id|latest>  # review one run
"""
import json
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).parent
MARKUP = re.compile(r"\[/?[a-z_]+(?:=[^\]]*)?\]")
COMBAT = ("monster", "elite", "boss")

_cache = {}          # path -> (mtime, run)
_loc = {}            # localization table -> {key: text}


# --------------------------------------------------------------------------- #
# Finding and reading the files
# --------------------------------------------------------------------------- #
def history_dirs():
    import sts_paths
    return sts_paths.history_dirs()


def run_files():
    """Every finished run once. The game copies the whole history into a "modded" folder the first time a mod is
    loaded, so the same run can be in two places: keep the newer copy."""
    best = {}
    for d in history_dirs():
        prof = d.parent.parent.name
        for f in d.glob("*.run"):
            k = (prof, f.name)
            if k not in best or f.stat().st_mtime > best[k][0].stat().st_mtime:
                best[k] = (f, prof)
    return list(best.values())


def _read(path):
    mt = path.stat().st_mtime
    hit = _cache.get(path)
    if hit and hit[0] == mt:
        return hit[1]
    run = json.loads(path.read_text(encoding="utf-8"))
    _cache[path] = (mt, run)
    return run


def load_all():
    runs = []
    for f, prof in run_files():
        try:
            r = _read(f)
        except Exception:
            continue                      # half-written or unreadable: skip it
        runs.append((f"{prof}-{f.stem}" if prof.startswith("profile") and prof != "profile1" else f.stem, r))
    runs.sort(key=lambda x: -(x[1].get("start_time") or 0))
    return runs


def find(run_id):
    runs = load_all()
    if run_id in ("latest", "", None):
        return runs[0] if runs else (None, None)
    return next(((i, r) for i, r in runs if i == run_id), (None, None))


# --------------------------------------------------------------------------- #
# Names: from the game's own localization (the same text the game shows)
# --------------------------------------------------------------------------- #
def loc(table):
    if table not in _loc:
        t = {}
        try:
            import sts_gamedata as G
            sys.path.insert(0, str(HERE / "tools"))
            from pck import Pck
            g = G.find_game_dir()
            if g:
                t = json.loads(Pck(g / "SlayTheSpire2.pck").read(f"localization/eng/{table}.json"))
        except Exception:
            t = {}
        _loc[table] = t
    return _loc[table]


def clean(s):
    return re.sub(r"\s+", " ", MARKUP.sub("", s or "")).strip()


def pretty(i):
    return (i or "").split(".", 1)[-1].replace("_", " ").title()


def name_of(i):
    """Game name of a card / relic / potion id (falls back to a tidied id)."""
    gd = _gd()
    for k in ("cards", "relics", "potions"):
        x = (gd.get(k) or {}).get(i) if gd else None
        if x and x.get("name"):
            return x["name"]
    return pretty(i)


MS_TYPES = {1: "ATTACK", 2: "SKILL", 3: "POWER"}
MS_RIDERS = {1: "SAPPING", 2: "VIOLENCE", 3: "CHOKING", 4: "ENERGIZED", 5: "WISDOM", 6: "CHAOS", 7: "EXPERTISE",
             8: "CURIOUS", 9: "IMPROVEMENT"}


def card_id(c):
    """A saved card's id; Tinker Time's Mad Science becomes 'CARD.MAD_SCIENCE#ATTACK:VIOLENCE' (game enums
    CardType / TinkerTime.RiderEffect) so the simulator and the app know what it does."""
    cid = c.get("id")
    if cid == "CARD.MAD_SCIENCE":
        ints = {x.get("name"): x.get("value") for x in ((c.get("props") or {}).get("ints") or [])}
        ty, rd = MS_TYPES.get(ints.get("TinkerTimeType")), MS_RIDERS.get(ints.get("TinkerTimeRider"))
        if ty and rd:
            return f"{cid}#{ty}:{rd}"
    return cid


def short(i):
    return (i or "").split(".", 1)[-1]


def encounter_name(eid):
    k = short(eid)
    return clean(loc("encounters").get(f"{k}.title")) or pretty(re.sub(r"_(BOSS|ELITE|NORMAL|WEAK)$", "", k))


def event_name(eid):
    k = short(eid)
    for table in ("events", "ancients"):
        t = loc(table).get(f"{k}.title")
        if t:
            return clean(t)
    return pretty(eid)


def title_of(t):
    """A {'key','table'} title from the history file, as the game shows it."""
    if not t:
        return ""
    key, table = t.get("key", ""), t.get("table", "")
    s = loc(table).get(key) if table else None
    return clean(s) if s else pretty(key.split(".")[0])


def choice_text(t):
    """An event option: 'BRAIN_LEECH.pages.INITIAL.options.SHARE_KNOWLEDGE.title' -> 'Share Knowledge'."""
    key = (t or {}).get("key", "")
    s = loc((t or {}).get("table") or "events").get(key)
    if s:
        return clean(s)
    parts = key.split(".")
    return pretty(parts[-2] if len(parts) >= 2 and parts[-1] == "title" else parts[-1])


def char_key(c):
    return short(c).lower()


def char_name(c):
    return clean(loc("characters").get(f"{short(c)}.title")) or pretty(c)


# --------------------------------------------------------------------------- #
# One run, floor by floor
# --------------------------------------------------------------------------- #
def _stats(pt, pid):
    ps = pt.get("player_stats") or [{}]
    return next((s for s in ps if s.get("player_id") == pid), ps[0])


def room_icon(pt):
    """Image for a map point: the game's own run-history icons (/img/room/..., /img/boss/...)."""
    t = pt["map_point_type"]
    rooms = pt.get("rooms") or [{}]
    r0 = rooms[-1] if t == "unknown" else rooms[0]
    if t == "boss":
        return "/img/boss/" + short(r0.get("model_id")).lower().removesuffix("_boss")
    if t == "ancient":
        return "/img/room/" + short(rooms[0].get("model_id")).lower()
    if t == "unknown":
        rt = r0.get("room_type")
        return "/img/room/" + (f"unknown_{rt}" if rt in ("monster", "elite", "shop", "treasure") else "event")
    return "/img/room/" + t


_fl_cache = {}


def floors(run):
    """Every floor of a run as a flat list, with what happened and what you chose."""
    hit = _fl_cache.get(id(run))
    if hit and hit[0] is run:
        return hit[1]
    out = _floors(run)
    _fl_cache[id(run)] = (run, out)
    return out


def _floors(run):
    pid = (run.get("players") or [{}])[0].get("id", 1)
    out, n = [], 0
    prev_hp = None
    for ai, act in enumerate(run.get("map_point_history") or []):
        for pt in act:
            n += 1
            st = _stats(pt, pid)
            rooms = pt.get("rooms") or []
            fight = next((r for r in rooms if r.get("room_type") in COMBAT), None)
            ev = next((r for r in rooms if r.get("room_type") in ("event",)), None)
            t = pt["map_point_type"]
            if fight:
                title = encounter_name(fight.get("model_id"))
            elif ev and ev.get("model_id"):
                title = event_name(ev["model_id"])
            else:
                title = {"rest_site": "Rest site", "shop": "Merchant", "treasure": "Treasure", "unknown": "Unknown"}.get(t, pretty(t))
            hp, mx = st.get("current_hp", 0), st.get("max_hp", 0)
            dmg, heal = st.get("damage_taken", 0), st.get("hp_healed", 0)
            before = prev_hp if prev_hp is not None else hp + dmg - heal
            gained = [card_id(c) for c in st.get("cards_gained") or []]
            removed = [c.get("id") for c in st.get("cards_removed") or []]
            stolen_back = [c for c in removed if c in gained]       # Thieving Hopper: stolen, then won back
            for c in stolen_back:
                gained.remove(c)
                removed.remove(c)
            picked = [c["card"]["id"] for c in st.get("card_choices") or [] if c.get("was_picked")]
            f = {
                "floor": n, "act": ai + 1, "type": t, "icon": room_icon(pt), "title": title,
                "kind": (fight or {}).get("room_type") or t,
                "encounter": (fight or {}).get("model_id"), "event": (ev or {}).get("model_id"),
                "monsters": [pretty(m) for m in (fight or {}).get("monster_ids") or []],
                "turns": (fight or {}).get("turns_taken", 0),
                "hp": hp, "max_hp": mx, "hp_before": before, "dmg": dmg, "heal": heal,
                "max_hp_change": st.get("max_hp_gained", 0) - st.get("max_hp_lost", 0),
                "gold": st.get("current_gold", 0), "gold_gained": st.get("gold_gained", 0),
                "gold_spent": st.get("gold_spent", 0), "gold_lost": st.get("gold_lost", 0) + st.get("gold_stolen", 0),
                "cards": [{"id": c["card"]["id"], "upg": bool(c["card"].get("current_upgrade_level")),
                           "picked": bool(c.get("was_picked"))} for c in st.get("card_choices") or []],
                "relics": [{"id": c["choice"], "picked": bool(c.get("was_picked"))} for c in st.get("relic_choices") or []],
                "potions": [{"id": c["choice"], "picked": bool(c.get("was_picked"))} for c in st.get("potion_choices") or []],
                "ancient": [{"id": c.get("TextKey"), "name": title_of(c.get("title")), "picked": bool(c.get("was_chosen"))}
                            for c in st.get("ancient_choice") or []],
                "choices": [choice_text(c.get("title")) for c in st.get("event_choices") or []] if t != "ancient" else [],
                "rest": [x.title() for x in st.get("rest_site_choices") or []],
                "gained": [c for c in gained if c not in picked] if t != "ancient" else gained,
                "removed": removed, "stolen_back": stolen_back,
                "upgraded": st.get("upgraded_cards") or [],
                "downgraded": st.get("downgraded_cards") or [],
                "transformed": [{"from": x["original_card"]["id"], "to": x["final_card"]["id"]} for x in st.get("cards_transformed") or []],
                "enchanted": [{"card": x["card"]["id"], "ench": pretty(x.get("enchantment"))} for x in st.get("cards_enchanted") or []],
                "bought_relics": st.get("bought_relics") or [], "bought_potions": st.get("bought_potions") or [],
                "bought_cards": st.get("bought_colorless") or [],
                "relics_lost": st.get("relics_removed") or [],
                "potion_used": st.get("potion_used") or [], "potion_discarded": st.get("potion_discarded") or [],
            }
            if t == "shop":                  # the merchant's stock, not a reward: kept apart from card rewards
                f["stock"], f["cards"] = f["cards"], []
                bought = set(f["gained"]) | set(f["bought_cards"])
                for c in f["stock"]:
                    c["picked"] = c["picked"] or c["id"] in bought
            else:
                f["stock"] = []
            out.append(f)
            prev_hp = hp
    return out


def outcome(run):
    if run.get("win"):
        return "win"
    return "abandoned" if run.get("was_abandoned") else "loss"


def summary(rid, run):
    p = (run.get("players") or [{}])[0]
    fl = floors(run)
    last = fl[-1] if fl else {}
    deck = p.get("deck") or []
    killer = run.get("killed_by_encounter")
    killer = None if not killer or killer.startswith("NONE") else killer
    kev = run.get("killed_by_event")
    kev = None if not kev or kev.startswith("NONE") else kev
    bosses = [f for f in fl if f["kind"] == "boss"]
    return {
        "id": rid, "start": run.get("start_time"), "seconds": run.get("run_time", 0), "seed": run.get("seed"),
        "char": char_key(p.get("character")), "character": char_name(p.get("character")),
        "asc": run.get("ascension", 0), "result": outcome(run), "win": bool(run.get("win")),
        "mode": run.get("game_mode"), "build": run.get("build_id"),
        "floor": len(fl), "act": last.get("act", 1), "acts": [pretty(a) for a in run.get("acts") or []],
        "hp": last.get("hp", 0), "max_hp": last.get("max_hp", 0), "gold": last.get("gold", 0),
        "deck": len(deck), "upgrades": sum(1 for c in deck if c.get("current_upgrade_level")),
        "curses": sum(1 for c in deck if _is_curse(c.get("id"))), "relics": len(p.get("relics") or []),
        "killed_by": encounter_name(killer) if killer else (event_name(kev) if kev else None),
        "killed_by_id": killer or kev,
        "killer_img": ("/img/boss/" + short(killer).lower().removesuffix("_boss")) if killer and killer.endswith("_BOSS")
        else ("/img/room/" + ("elite" if killer and killer.endswith("_ELITE") else "event" if kev else "monster")) if (killer or kev) else None,
        "bosses": [{"act": b["act"], "name": b["title"], "img": b["icon"], "dmg": b["dmg"]} for b in bosses],
    }


CURSES = {"ASCENDERS_BANE", "INJURY", "CLUMSY", "DECAY", "DOUBT", "NORMALITY", "PAIN", "PARASITE", "REGRET",
          "SHAME", "WRITHE", "NECRONOMICURSE", "CURSE_OF_THE_BELL", "GUILTY", "FOLLY", "SPORE_MIND", "POOR_SLEEP",
          "BAD_LUCK", "DEBT", "GREED", "ENTHRALLED", "SLOTH", "LAZY"}


def _is_curse(cid):
    k = short(cid)
    if k in CURSES:
        return True
    try:
        gd = _gd()
        c = gd["cards"].get(cid) if gd else None
        return bool(c and c.get("rarity") == "Curse")
    except Exception:
        return False


_GD = None


def _gd():
    global _GD
    if _GD is None:
        try:
            import sts_gamedata as G
            _GD = G.load(lambda *a: None) or {}
        except Exception:
            _GD = {}
    return _GD


def summaries():
    return [summary(i, r) for i, r in load_all()]


# --------------------------------------------------------------------------- #
# Across runs
# --------------------------------------------------------------------------- #
def act_outcomes(run):
    """{act: cleared?} for every act the run entered (unknown for abandoned runs)."""
    if run.get("was_abandoned"):
        return {}
    acts = [a for a in run.get("map_point_history") or [] if a]
    res = {}
    for i in range(len(acts)):
        last = i == len(acts) - 1
        res[i + 1] = (not last) or bool(run.get("win"))
    return res


def aggregate(runs):
    """Stats across (rid, run) pairs. Abandoned runs count as runs but not in win rate or pick outcomes."""
    S = [summary(i, r) for i, r in runs]
    done = [s for s in S if s["result"] != "abandoned"]
    wins = [s for s in done if s["win"]]
    by_asc = defaultdict(lambda: {"runs": 0, "wins": 0, "floors": [], "abandoned": 0})
    for s in S:
        b = by_asc[s["asc"]]
        if s["result"] == "abandoned":
            b["abandoned"] += 1
            continue
        b["runs"] += 1
        b["wins"] += s["win"]
        b["floors"].append(s["floor"])
    asc_rows = [{"asc": a, "runs": b["runs"], "wins": b["wins"], "abandoned": b["abandoned"],
                 "win_rate": b["wins"] / b["runs"] if b["runs"] else None,
                 "avg_floor": sum(b["floors"]) / len(b["floors"]) if b["floors"] else None,
                 "best_floor": max(b["floors"]) if b["floors"] else None} for a, b in sorted(by_asc.items())]

    killers = Counter()
    kinfo = {}
    for s in done:
        if not s["win"] and s["killed_by_id"]:
            killers[s["killed_by_id"]] += 1
            kinfo[s["killed_by_id"]] = (s["killed_by"], s["killer_img"])
    killer_rows = [{"id": k, "name": kinfo[k][0], "img": kinfo[k][1], "deaths": n} for k, n in killers.most_common()]

    enc = defaultdict(lambda: {"n": 0, "dmg": 0, "max": 0, "turns": 0, "deaths": 0, "kind": "", "name": "", "img": ""})
    act_entered, act_cleared = Counter(), Counter()
    cards = defaultdict(lambda: {"offered": 0, "picked": 0, "cleared": 0, "base": 0.0, "n_out": 0})
    relics = defaultdict(lambda: {"offered": 0, "picked": 0, "cleared": 0, "base": 0.0, "n_out": 0})
    events_rows = []
    habits = defaultdict(list)
    for (rid, run), s in zip(runs, S):
        fl = floors(run)
        outc = act_outcomes(run)
        for a, ok in outc.items():
            act_entered[a] += 1
            act_cleared[a] += ok
        died_on = fl[-1]["floor"] if fl and s["result"] == "loss" else None
        for f in fl:
            if f["encounter"]:
                e = enc[f["encounter"]]
                e["n"] += 1
                e["dmg"] += f["dmg"]
                e["max"] = max(e["max"], f["dmg"])
                e["turns"] += f["turns"]
                e["kind"], e["name"] = f["kind"], f["title"]
                e["img"] = f["icon"] if f["kind"] == "boss" else "/img/room/" + ("elite" if f["kind"] == "elite" else "monster")
                e["deaths"] += f["floor"] == died_on
        # pick outcomes need a known result
        if not outc:
            continue
        for f in fl:
            if f["cards"]:
                events_rows.append((f["act"], outc.get(f["act"], False), f, rid))
        # habits as rates, so a run that ended early isn't judged by its length
        rests = [f for f in fl if f["rest"]]
        shops = [f for f in fl if f["type"] == "shop"]
        key = "wins" if s["win"] else "deep" if s["act"] >= 3 else "early"
        habits["take_rate"].append((key, _take_rate(fl)))
        habits["smith_share"].append((key, sum("Smith" in f["rest"] for f in rests) / len(rests) if rests else None))
        habits["elites_per_act"].append((key, sum(f["kind"] == "elite" for f in fl) / max(1, s["act"])))
        habits["upgrades_per_10"].append((key, sum(len(f["upgraded"]) for f in fl) * 10 / max(1, len(fl))))
        habits["removals_per_shop"].append((key, sum(len(f["removed"]) for f in shops) / len(shops) if shops else None))
        habits["cards_per_10"].append((key, sum(sum(c["picked"] for c in f["cards"]) + len(f["gained"]) for f in fl[1:]) * 10 / max(1, len(fl))))
    # baseline per act: how often you cleared the act after a card reward in it
    base = defaultdict(list)
    for a, ok, f, rid in events_rows:
        base[a].append(ok)
    base_rate = {a: sum(v) / len(v) for a, v in base.items() if v}
    skip = {"offered": 0, "picked": 0, "cleared": 0, "base": 0.0, "n_out": 0}
    for a, ok, f, rid in events_rows:
        took = [c for c in f["cards"] if c["picked"]]
        for c in f["cards"]:
            k = c["id"]
            cards[k]["offered"] += 1
            if c["picked"]:
                cards[k]["picked"] += 1
                cards[k]["cleared"] += ok
                cards[k]["base"] += base_rate.get(a, 0)
                cards[k]["n_out"] += 1
        skip["offered"] += 1
        if not took:
            skip["picked"] += 1
            skip["cleared"] += ok
            skip["base"] += base_rate.get(a, 0)
            skip["n_out"] += 1
    rbase = defaultdict(list)
    rel_events = []
    for (rid, run), s in zip(runs, S):
        outc = act_outcomes(run)
        if not outc:
            continue
        for f in floors(run):
            for c in f["relics"]:
                rel_events.append((f["act"], outc.get(f["act"], False), c))
                rbase[f["act"]].append(outc.get(f["act"], False))
    rbase_rate = {a: sum(v) / len(v) for a, v in rbase.items() if v}
    for a, ok, c in rel_events:
        r = relics[c["id"]]
        r["offered"] += 1
        if c["picked"]:
            r["picked"] += 1
            r["cleared"] += ok
            r["base"] += rbase_rate.get(a, 0)
            r["n_out"] += 1

    def rows(d, min_n=1):
        out = []
        for k, v in d.items():
            if v["n_out"] < min_n and v["offered"] < 1:
                continue
            clear = v["cleared"] / v["n_out"] if v["n_out"] else None
            exp = v["base"] / v["n_out"] if v["n_out"] else None
            out.append({"id": k, "offered": v["offered"], "picked": v["picked"],
                        "pick_rate": v["picked"] / v["offered"] if v["offered"] else None,
                        "clear": clear, "expected": exp, "lift": (clear - exp) if clear is not None else None})
        return sorted(out, key=lambda x: (-x["picked"], -x["offered"]))

    enc_rows = [{"id": k, "name": v["name"], "kind": v["kind"], "img": v["img"], "fights": v["n"],
                 "avg_dmg": v["dmg"] / v["n"], "max_dmg": v["max"], "avg_turns": v["turns"] / v["n"], "deaths": v["deaths"]}
                for k, v in enc.items() if v["n"]]
    enc_rows.sort(key=lambda x: -x["avg_dmg"])

    def split(key):
        out = {}
        for g in ("wins", "deep", "early"):
            xs = [v for k, v in habits[key] if k == g and v is not None]
            out[g] = sum(xs) / len(xs) if xs else None
            out[g + "_n"] = len(xs)
        return out

    total_secs = sum(s["seconds"] for s in S)
    return {
        "runs": len(S), "finished": len(done), "wins": len(wins), "abandoned": len(S) - len(done),
        "win_rate": len(wins) / len(done) if done else None,
        "avg_floor": sum(s["floor"] for s in done) / len(done) if done else None,
        "hours": total_secs / 3600,
        "by_asc": asc_rows, "killers": killer_rows, "encounters": enc_rows,
        "act_clear": [{"act": a, "entered": act_entered[a], "cleared": act_cleared[a],
                       "rate": act_cleared[a] / act_entered[a] if act_entered[a] else None} for a in sorted(act_entered)],
        "cards": rows(cards), "relics": rows(relics),
        "skip": rows({"SKIP": skip})[0] if skip["offered"] else None,
        "habits": {k: split(k) for k in ("take_rate", "smith_share", "upgrades_per_10", "cards_per_10", "removals_per_shop",
                                          "elites_per_act")},
        "streak": _streak(S),
    }


def _take_rate(fl):
    offers = [f for f in fl if f["cards"]]
    return sum(any(c["picked"] for c in f["cards"]) for f in offers) / len(offers) if offers else None


def _streak(S):
    cur = best = 0
    for s in sorted([s for s in S if s["result"] != "abandoned"], key=lambda s: s["start"] or 0):
        cur = cur + 1 if s["win"] else 0
        best = max(best, cur)
    return best


# --------------------------------------------------------------------------- #
# The review of one run
# --------------------------------------------------------------------------- #
def _fmt_time(sec):
    h, m = divmod(int(sec) // 60, 60)
    return f"{h}:{m:02d}:{int(sec) % 60:02d}" if h else f"{m}:{int(sec) % 60:02d}"


def review(rid, run, peers):
    """A written review: [{tone: good|warn|bad|info, title, text}], judged against your other runs (peers:
    same character, finished, any ascension within 2 of this one)."""
    s = summary(rid, run)
    fl = floors(run)
    out = []
    fights = [f for f in fl if f["encounter"]]
    wins = [summary(i, r) for i, r in peers if r.get("win") and i != rid]
    win_runs = [(i, r) for i, r in peers if r.get("win") and i != rid]

    def avg(xs):
        xs = [x for x in xs if x is not None]
        return sum(xs) / len(xs) if xs else None

    # headline
    if s["win"]:
        out.append({"tone": "good", "title": f"Won at Ascension {s['asc']}",
                    "text": f"{s['floor']} floors in {_fmt_time(s['seconds'])}, finishing on {s['hp']}/{s['max_hp']} HP "
                            f"with {s['deck']} cards and {s['relics']} relics."})
    elif s["result"] == "abandoned":
        out.append({"tone": "info", "title": "Abandoned", "text": f"Left on floor {s['floor']} (act {s['act']})."})
    else:
        last = fl[-1] if fl else {}
        out.append({"tone": "bad", "title": f"Died on floor {s['floor']} to {s['killed_by'] or 'an event'}",
                    "text": f"Act {s['act']}{' boss' if last.get('kind') == 'boss' else ' elite' if last.get('kind') == 'elite' else ''}. "
                            f"You went in with {last.get('hp_before', '?')}/{last.get('max_hp', '?')} HP"
                            f"{' and lasted ' + str(last.get('turns')) + ' turns' if last.get('turns') else ''}."})
        k = s["killed_by_id"]
        if k:
            n_f = n_d = dmg = 0
            for i, r in peers:
                for f in floors(r):
                    if f["encounter"] == k:
                        n_f += 1
                        dmg += f["dmg"]
                if not r.get("win") and r.get("killed_by_encounter") == k:
                    n_d += 1
            if n_f > 1:
                out.append({"tone": "warn", "title": f"{s['killed_by']} is a problem fight for you",
                            "text": f"Across your runs you've fought it {n_f} times, lost {dmg / n_f:.0f} HP on average, "
                                    f"and it has ended {n_d} run{'s' if n_d != 1 else ''}."})
        pots = [x.get("id") for x in (run.get("players") or [{}])[0].get("potions") or []]
        if pots:
            out.append({"tone": "bad", "title": f"Died holding {len(pots)} potion{'s' if len(pots) > 1 else ''}",
                        "text": ", ".join(name_of(p) for p in pots) + " - drinking them in the last fight might have changed it."})
        if s["gold"] >= 150:
            out.append({"tone": "warn", "title": f"Died with {s['gold']} gold unspent",
                        "text": "Gold left at the end is wasted - a removal, relic or potion at the last shop would have helped."})

    # close calls + biggest hits
    close = [f for f in fights if f["max_hp"] and f["hp"] > 0 and f["hp"] / f["max_hp"] <= 0.15 and f is not fl[-1]]
    for f in close[:2]:
        out.append({"tone": "warn", "title": f"Close call: {f['title']} (floor {f['floor']})",
                    "text": f"You finished on {f['hp']}/{f['max_hp']} HP after losing {f['dmg']}. You'd come in on {f['hp_before']}."})
    big = sorted(fights, key=lambda f: -f["dmg"])[:3]
    if big:
        out.append({"tone": "info", "title": "Where your HP went",
                    "text": "; ".join(f"{f['title']} −{f['dmg']} (act {f['act']} {f['kind'].replace('monster', 'fight')})" for f in big)
                            + f". Elites cost {sum(f['dmg'] for f in fights if f['kind'] == 'elite')} HP in total and bosses "
                              f"{sum(f['dmg'] for f in fights if f['kind'] == 'boss')}; hallway fights {sum(f['dmg'] for f in fights if f['kind'] == 'monster')}."})

    # deck shape vs your wins
    wd, wu = avg(w["deck"] for w in wins), avg(w["upgrades"] for w in wins)
    if wd is not None:
        diff = s["deck"] - wd
        tone = "good" if abs(diff) <= 3 else "warn" if diff > 3 else "info"
        out.append({"tone": tone, "title": f"Deck size {s['deck']} (your wins average {wd:.0f})",
                    "text": "About the size your winning decks are." if abs(diff) <= 3 else
                            f"{diff:.0f} cards bigger than your winning decks - your best cards show up less often." if diff > 0 else
                            "Leaner than your winning decks."})
    if wu is not None:
        diff = s["upgrades"] - wu
        out.append({"tone": "good" if diff >= -2 else "warn", "title": f"{s['upgrades']} upgraded cards (your wins average {wu:.0f})",
                    "text": "Plenty of upgrades." if diff >= 2 else "Close to your winning runs." if diff >= -2 else
                            "Well below your winning runs - more Smiths at rest sites (when HP allows) and upgrade events add up."})
    tr = _take_rate(fl)
    wtr = avg(_take_rate(floors(r)) for i, r in win_runs)
    offers = [f for f in fl if f["cards"]]
    if tr is not None:
        took = sum(any(c["picked"] for c in f["cards"]) for f in offers)
        out.append({"tone": "info" if wtr is None or abs(tr - wtr) < .15 else "warn" if tr > wtr else "good",
                    "title": f"Took a card from {took} of {len(offers)} card rewards",
                    "text": f"{tr * 100:.0f}% take rate" + (f" (your wins: {wtr * 100:.0f}%)." if wtr is not None else ".") +
                            (" Skipping more keeps the deck focused." if wtr is not None and tr > wtr + .15 else "")})
    if s["curses"]:
        cs = [name_of(c["id"]) for c in (run.get("players") or [{}])[0].get("deck") or [] if _is_curse(c.get("id"))]
        out.append({"tone": "warn" if s["curses"] >= 2 else "info", "title": f"{s['curses']} curse{'s' if s['curses'] > 1 else ''} in the final deck",
                    "text": ", ".join(cs) + "."})
    rem = sum(len(f["removed"]) for f in fl)
    trans = sum(len(f["transformed"]) for f in fl)
    out.append({"tone": "good" if rem + trans >= 3 else "info", "title": f"{rem} removal{'s' if rem != 1 else ''}, {trans} transform{'s' if trans != 1 else ''}",
                "text": "Strikes and Defends out means your good cards come up more." if rem + trans >= 3 else
                        "Few removals - a removal at each shop is usually worth it on top of what you buy."})

    # rest sites
    rests = [f for f in fl if f["rest"]]
    if rests:
        heals = [f for f in rests if "Heal" in f["rest"]]
        smiths = [f for f in rests if "Smith" in f["rest"]]
        high = [f for f in heals if f["max_hp"] and f["hp_before"] / f["max_hp"] >= 0.8]
        txt = f"Healed {len(heals)}, upgraded {len(smiths)}" + (f", other {len(rests) - len(heals) - len(smiths)}" if len(rests) > len(heals) + len(smiths) else "") + "."
        if high:
            txt += " Rested at high HP on floor " + ", ".join(f"{f['floor']} ({f['hp_before']}/{f['max_hp']})" for f in high) + \
                   " - a Smith there would have been free value unless a boss or elite was next."
        out.append({"tone": "warn" if high else "info", "title": "Rest sites", "text": txt})

    # elites
    el = [f for f in fights if f["kind"] == "elite"]
    if el:
        per = Counter(f["act"] for f in el)
        out.append({"tone": "info", "title": f"{len(el)} elites fought",
                    "text": ", ".join(f"act {a}: {n}" for a, n in sorted(per.items())) +
                            f". They cost {sum(f['dmg'] for f in el) / len(el):.0f} HP each on average."})

    # potions
    used = sum(len(f["potion_used"]) for f in fl)
    boss_no_pot = [f for f in fights if f["kind"] == "boss" and not f["potion_used"]]
    out.append({"tone": "info", "title": f"{used} potion{'s' if used != 1 else ''} used",
                "text": ("Bosses fought without a potion: " + ", ".join(f["title"] for f in boss_no_pot) + "." if boss_no_pot else
                         "You used potions in every boss fight.")})

    # gold
    spent = sum(f["gold_spent"] for f in fl)
    shops = [f for f in fl if f["type"] == "shop"]
    out.append({"tone": "info", "title": f"{spent} gold spent at {len(shops)} shop{'s' if len(shops) != 1 else ''}",
                "text": f"Earned {sum(f['gold_gained'] for f in fl)} in total; finished with {s['gold']}."})
    return out


def acts_summary(fl):
    out = []
    for a in sorted({f["act"] for f in fl}):
        xs = [f for f in fl if f["act"] == a]
        out.append({"act": a, "floors": len(xs), "dmg": sum(f["dmg"] for f in xs), "heal": sum(f["heal"] for f in xs),
                    "elites": sum(f["kind"] == "elite" for f in xs), "cards_added": sum(sum(c["picked"] for c in f["cards"]) + len(f["gained"]) for f in xs),
                    "gold_spent": sum(f["gold_spent"] for f in xs), "upgrades": sum(len(f["upgraded"]) for f in xs),
                    "start_hp": xs[0]["hp_before"], "end_hp": xs[-1]["hp"], "max_hp": xs[-1]["max_hp"]})
    return out


def detail(run_id):
    rid, run = find(run_id)
    if not run:
        return None
    s = summary(rid, run)
    fl = floors(run)
    p = (run.get("players") or [{}])[0]
    peers = [(i, r) for i, r in load_all()
             if char_key((r.get("players") or [{}])[0].get("character")) == s["char"] and not r.get("was_abandoned")
             and abs((r.get("ascension") or 0) - s["asc"]) <= 2]
    return {"summary": s, "floors": fl, "acts": acts_summary(fl), "review": review(rid, run, peers),
            "deck": [{"id": card_id(c), "upg": bool(c.get("current_upgrade_level")), "floor": c.get("floor_added_to_deck"),
                      "ench": pretty((c.get("enchantment") or {}).get("id")) if c.get("enchantment") else None} for c in p.get("deck") or []],
            "relics": [{"id": r.get("id"), "floor": r.get("floor_added_to_deck")} for r in p.get("relics") or []],
            "potions": [x.get("id") for x in p.get("potions") or []],
            "badges": [{"id": b.get("id"), "name": clean(loc("badges").get(f"{b.get('id')}.title")) or pretty(b.get("id")),
                        "rarity": b.get("rarity")} for b in p.get("badges") or []],
            "peers": len(peers)}


def to_text(d):
    s = d["summary"]
    L = [f"{s['character']} A{s['asc']} - {s['result'].upper()} - floor {s['floor']} - {_fmt_time(s['seconds'])} - seed {s['seed']}", ""]
    for r in d["review"]:
        L.append(f"[{r['tone']}] {r['title']}: {r['text']}")
    L.append("")
    for f in d["floors"]:
        line = f"F{f['floor']:>2} {f['type']:9} {f['title'][:30]:30} HP {f['hp']}/{f['max_hp']}"
        if f["dmg"]:
            line += f"  -{f['dmg']}"
        extra = []
        if f["cards"]:
            extra.append("cards: " + ", ".join(("*" if c["picked"] else "") + name_of(c["id"]) for c in f["cards"]))
        if f["choices"]:
            extra.append("chose: " + " > ".join(f["choices"]))
        if f["ancient"]:
            extra.append("ancient: " + ", ".join(("*" if c["picked"] else "") + c["name"] for c in f["ancient"]))
        if f["rest"]:
            extra.append("rest: " + ", ".join(f["rest"]))
        if f["relics"]:
            extra.append("relics: " + ", ".join(("*" if c["picked"] else "") + name_of(c["id"]) for c in f["relics"]))
        L.append(line + ("   " + " | ".join(extra) if extra else ""))
    return "\n".join(L)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    a = sys.argv[1:]
    if a:
        d = detail(a[0])
        print(to_text(d) if d else "no such run")
        return
    for s in summaries()[:40]:
        print(f"{s['id']}  {s['character']:10} A{s['asc']:<2} {s['result']:9} floor {s['floor']:>2}  {s['killed_by'] or '':24} deck {s['deck']}")


if __name__ == "__main__":
    main()
