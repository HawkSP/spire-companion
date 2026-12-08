"""Spire Companion: the app.

A local web interface in its own window (Microsoft Edge "app mode", so no browser tabs or address bar),
talking to this Python process over http://127.0.0.1. Nothing leaves your computer except the MetaBot
refresh you start yourself. Every page's data is JSON (GET /api/...), shown in the app's JSON panel.

    python webapp.py            # opens the window
    python webapp.py --browser  # open in your normal browser instead
    python webapp.py --no-open  # just serve (prints the address)
    python webapp.py --demo     # explore with the bundled sample run and history (demo/) instead of your saves
"""
import base64
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

HERE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))   # the unpacked bundle inside the .exe
WEB = HERE / "web"
sys.path.insert(0, str(HERE / "tools"))

import sts_analysis as A  # noqa: E402
import sts_events as EV  # noqa: E402
import sts_gamedata as G  # noqa: E402
import sts_guide  # noqa: E402
import sts_history as H  # noqa: E402
import sts_learn as LEARN  # noqa: E402
import sts_images as IMG  # noqa: E402
import sts_metabot as MB  # noqa: E402
import sts_pool  # noqa: E402
import sts_routes  # noqa: E402
import sts_save_reader as R  # noqa: E402
import sts_shop as SH  # noqa: E402
import sts_strategy as STRAT  # noqa: E402
import sts_config as CFG  # noqa: E402
import sts_sim as S  # noqa: E402
import sts_home  # noqa: E402
import sts_update as UP  # noqa: E402
import sts_patch  # noqa: E402
import sts_link as LINK  # noqa: E402
import sts_mod  # noqa: E402

VERSION = sts_home.VERSION
MARKUP = re.compile(r"\[/?[a-z_]+(?:=[^\]]*)?\]")


def clean(s):
    return re.sub(r"[ \t]+", " ", MARKUP.sub("", s or "")).strip()


def jsonable(o):
    if isinstance(o, dict):
        return {(k if isinstance(k, str) else "|".join(map(str, k)) if isinstance(k, tuple) else str(k)): jsonable(v)
                for k, v in o.items()}
    if isinstance(o, (list, tuple, set, frozenset)):
        return [jsonable(x) for x in o]
    if isinstance(o, float):
        return round(o, 3)
    if isinstance(o, (str, int, bool)) or o is None:
        return o
    return str(o)


# --------------------------------------------------------------------------- #
# State: game data + the save, watched for changes
# --------------------------------------------------------------------------- #
class State:
    def __init__(self):
        self.lock = threading.RLock()
        self.gd = None
        self.gd_msg = "Loading game data…"
        self.save = None
        self.path = None
        self.mtime = None
        self.version = 0
        self.last_seen = time.time()
        self.heartbeats = 0
        self.update = None              # the latest sts_update.check() result
        self.pending_update = None      # a verified, unpacked update waiting for the app to close
        threading.Thread(target=self._boot, daemon=True).start()

    def _boot(self):
        try:
            self.gd = G.load(lambda m: setattr(self, "gd_msg", m))
            R._GD = self.gd
            H._GD = self.gd
            self.gd_msg = f"Game data {self.gd['version']}" if self.gd else "Game not found"
            S._init_pools()
            EV.load(lambda *a: None)
            threading.Thread(target=self._warm_images, daemon=True).start()
            threading.Thread(target=sts_pool.warm_up, daemon=True).start()     # no-op unless the PyPy engine is on
        except Exception as e:
            self.gd_msg = f"Game data failed: {e}"
        while True:
            try:
                self.refresh()
            except Exception:
                pass
            time.sleep(1.5)

    def _warm_images(self):
        """Extract the game art the pages use most, in the background, so pages open instantly."""
        gd = self.gd
        todo = [("room", n) for n in ("monster", "elite", "event", "rest_site", "shop", "treasure", "ancient")]
        todo += [("card", key_of(k)) for k, c in gd["cards"].items() if c["pool"] in ("defect", "colorless")]
        todo += [("relic", key_of(k)) for k in gd["relics"]] + [("potion", key_of(k)) for k in gd["potions"]]
        for kind, name in todo:
            try:
                IMG.get(kind, name)
            except Exception:
                pass
            time.sleep(0.01)

    def refresh(self):
        with self.lock:
            path = self.path if self.path and self.path.exists() else R.find_current_save()
            if not path:
                if self.save is not None:
                    self.save, self.path, self.mtime = None, None, None
                    self.version += 1
                return
            mt = path.stat().st_mtime
            if path != self.path or mt != self.mtime:
                self.save = R.load_save(path)
                self.path, self.mtime = path, mt
                self.version += 1


ST = None          # created in main(): simulation worker processes import this module too


# --------------------------------------------------------------------------- #
# Items (cards / relics / potions) as the UI sees them
# --------------------------------------------------------------------------- #
def key_of(i):
    return i.split(".", 1)[1].lower() if "." in i else i.lower()


def card_info(cid, upg=False, ench=None):
    gd = ST.gd
    base = cid.split("@")[0]
    c = gd["cards"].get(base)
    if not c:
        try:                                   # synthetic cards (e.g. Tinker Time's Mad Science)
            t = S.tmpl(base, upg) if base.startswith("CARD.MAD_SCIENCE#") else None
        except Exception:
            t = None
        name = t["name"] if t else R.pretty(base) + ("+" if upg else "")
        return {"id": base, "name": name, "kind": "card", "upg": bool(upg), "type": t["type"] if t else "Event",
                "rarity": "Event", "cost": t["cost"] if t else None, "text": t["text"] if t else "", "ench": ench,
                "img": f"/img/card/{key_of(base.split('#')[0])}" + (f"_{base.split('#')[1].split(':')[0].lower()}" if "#" in base else "")}
    lvl = 1 if upg else 0
    return {"id": base, "kind": "card", "name": c["name"] + ("+" if upg else ""), "upg": bool(upg),
            "type": c["type"], "rarity": c["rarity"], "pool": c["pool"], "cost": G.card_cost(c, lvl),
            "keywords": G.card_keywords(c, lvl), "text": clean(G.card_text(c, lvl)),
            "ench": ench, "img": f"/img/card/{key_of(base)}", "patch": patch_flags().get(base)}


def relic_info(rid):
    r = ST.gd["relics"].get(rid)
    if not r:
        return {"id": rid, "name": R.pretty(rid), "kind": "relic", "img": None}
    return {"id": rid, "kind": "relic", "name": r["name"], "rarity": r.get("rarity"),
            "text": clean(G.format_text(r["text"], r["vars"])), "img": f"/img/relic/{key_of(rid)}",
            "sim": r["class"] in S.SIM_RELICS, "patch": patch_flags().get(rid)}


_PATCH = {"key": None, "res": None, "flags": {}}


def patch_report():
    """The latest game update's changes, classified (cached until patch_changes.json or the game data changes)."""
    try:
        key = (sts_patch.FILE.stat().st_mtime, ST.gd and ST.gd.get("version"))
    except OSError:
        return None
    if _PATCH["key"] != key:
        hist = sts_patch.load_all()
        res = sts_patch.classify(hist[0]) if hist and ST.gd else None
        flags = {r["id"]: r["why"] for r in res["rows"] if r["status"] in ("check", "not_modelled")} if res else {}
        _PATCH.update(key=key, res=res, flags=flags)
    return _PATCH["res"]


def patch_flags():
    try:
        patch_report()
    except Exception:
        return {}
    return _PATCH["flags"]


def patch_summary():
    r = patch_report() if ST and ST.gd else None
    if not r:
        return None
    return {"from": r["from"], "to": r["to"], "seen": r["seen"], "counts": r["counts"], "time": r["time"]}


def potion_info(pid):
    p = ST.gd["potions"].get(pid)
    if not p:
        return {"id": pid, "name": R.pretty(pid), "kind": "potion", "img": None}
    return {"id": pid, "kind": "potion", "name": p["name"], "rarity": p.get("rarity"),
            "text": clean(G.format_text(p["text"], p["vars"])), "img": f"/img/potion/{key_of(pid)}"}


def item_info(i, upg=False):
    if i.startswith("CARD."):
        return card_info(i, upg)
    if i.startswith("RELIC."):
        return relic_info(i)
    if i.startswith("POTION."):
        return potion_info(i)
    return {"id": i, "name": R.pretty(i)}


def char_of(save):
    return (save["players"][0].get("character_id") or "CHARACTER.DEFECT").split(".")[-1].lower()


_CATALOG = None


def catalog():
    global _CATALOG
    if _CATALOG is None and ST.gd:
        gd = ST.gd
        out = []
        for k, c in gd["cards"].items():
            if c["rarity"] in ("Basic", "Common", "Uncommon", "Rare", "Ancient", "Event", "Curse") and c["pool"] != "token":
                ci = card_info(k)
                ci["upg_text"] = clean(G.card_text(c, 1))
                out.append(ci)
        out += [relic_info(k) for k in gd["relics"] if gd["relics"][k].get("rarity") not in (None, "None")
                and "Deprecated" not in gd["relics"][k]["class"]]
        out += [potion_info(k) for k in gd["potions"] if "Deprecated" not in gd["potions"][k]["class"]]
        _CATALOG = out
    return _CATALOG or []


# --------------------------------------------------------------------------- #
# Pages
# --------------------------------------------------------------------------- #
ROOM = {"monster": "monster", "elite": "elite", "unknown": "event", "rest_site": "rest_site", "shop": "shop",
        "treasure": "treasure", "boss": "boss", "ancient": "ancient"}


def boss_key(enc_id):
    return (enc_id or "").split(".", 1)[-1].lower().removesuffix("_boss")


def run_payload():
    sv, gd = ST.save, ST.gd
    if not gd:
        return {"ready": False, "message": ST.gd_msg}
    if not sv:
        return {"ready": True, "found": False, "version": ST.version,
                "message": "No run in progress. Start a run in Slay the Spire 2 and this page fills in by itself."}
    summ = R.summarize(sv, ST.path.name if ST.path else "")
    p = sv["players"][0]
    pl = summ["players"][0]
    act = sv.get("current_act_index", 0)
    rooms = sv["acts"][act].get("rooms", {})
    deck = []
    for c in p["deck"]:
        ench = c.get("enchantment")
        ench = (ench.get("id") if isinstance(ench, dict) else ench) if ench else None
        ci = card_info(H.card_id(c), (c.get("current_upgrade_level") or 0) > 0, R.pretty(ench) if ench else None)
        deck.append(ci)
    m = R.parse_map(sv)
    mp = None
    if m:
        cur, nxt = R.current_and_next(m)
        nodes = []
        for k, n in m["nodes"].items():
            nodes.append({"key": f"{k[0]},{k[1]}", "id": n["id"], "row": n["row"], "col": n["col"],
                          "type": n["type"], "icon": ROOM.get(n["type"], "event"),
                          "children": [f"{a},{b}" for a, b in n["children"]],
                          "visited": k in m["visited"], "current": k == cur, "next": k in nxt})
        mp = {"nodes": nodes, "height": m["height"], "width": m["width"], "start_type": m["start_type"],
              "start_children": [f"{a},{b}" for a, b in m["start_children"]]}
    anc = rooms.get("ancient_id")
    ev = EV.load(lambda *a: None)
    return {
        "ready": True, "found": True, "version": ST.version, "save_path": str(ST.path),
        "character": pl["character"], "char": char_of(sv), "hp": pl["hp"], "max_hp": pl["max_hp"],
        "gold": pl["gold"], "energy": pl["max_energy"], "orb_slots": pl["orb_slots"],
        "potion_slots": pl["potion_slots"], "asc": summ["ascension"], "act": summ["act"], "act_name": summ["act_name"],
        "seed": summ.get("seed"), "minutes": summ.get("run_time_minutes"),
        "floor": EV.floor_now(sv) + 1,
        "boss": {"name": summ["boss"], "img": f"/img/boss/{boss_key(rooms.get('boss_id'))}"},
        "second_boss": {"name": summ["second_boss"], "img": f"/img/boss/{boss_key(rooms.get('second_boss_id'))}"}
        if summ.get("second_boss") else None,
        "ancient": {"id": anc, "name": ev["events"][anc]["name"] if ev and anc in ev["events"] else R.pretty(anc or ""),
                    "img": f"/img/ancient/{key_of(anc)}" if anc else None,
                    "pending": EV.ancient_pending(sv, ev) if ev else False} if anc else None,
        "deck": deck, "relics": [relic_info(r["id"]) for r in p.get("relics", [])],
        "potions": [potion_info(x["id"]) for x in sorted(p.get("potions", []), key=lambda x: x.get("slot_index", 0))],
        "removal_price": SH.removal_price(sv), "map": mp, "last_room": summ.get("last_room"),
        "text": R.to_text(sv, summ),
    }


def guide_payload():
    sv = ST.save
    if not (sv and ST.gd):
        return {"sections": [], "text": ""}
    text = sts_guide.guide(sv, ST.gd)
    sections, cur = [], None
    for line in text.splitlines():
        m = re.match(r"^([A-Z][A-Z0-9]+(?: [A-Z0-9]+)*)(?=$| \(| -)(.*)$", line)
        if m and len(m.group(1)) >= 4:
            cur = {"title": m.group(1).title(), "sub": m.group(2).strip(" -()"), "lines": []}
            sections.append(cur)
        elif cur is not None and line.strip():
            cur["lines"].append(line.rstrip())
        elif cur is None and line.strip():
            cur = {"title": "Overview", "lines": [line]}
            sections.append(cur)
    return {"sections": sections, "text": text}


def events_payload():
    sv = ST.save
    data = EV.load(lambda *a: None)
    if not (sv and data and ST.gd):
        return {"ready": False}
    gd = ST.gd
    names = EV.Names(gd)
    ch = EV.load_choices(sv)
    act, anc, _, _ = EV.act_info(sv)
    out = {"ready": True, "act": act, "choices": ch, "queue": [], "ancient": None,
           "all": sorted(({"id": k, "name": e["name"], "img": f"/img/event/{e['key'].lower()}"}
                          for k, e in data["events"].items() if not e["ancient"]), key=lambda x: x["name"])}
    if anc in data["events"]:
        e = data["events"][anc]
        out["ancient"] = {"id": anc, "name": e["name"], "epithet": e.get("epithet"),
                          "img": f"/img/ancient/{e['key'].lower()}", "pending": EV.ancient_pending(sv, data),
                          "pool": [relic_info(r) for r in e["relics"]],
                          "offered": ch["offered"].get(str(act)) or [], "choice": ch["ancient"].get(str(act))}
    p = sv["players"][0]
    n = 0
    for eid, ok in EV.next_events(sv, data):
        e = data["events"].get(eid)
        if not e:
            continue
        if not EV.allowed({k: v for k, v in e["allow"].items() if k in ("act", "never")}, act, 9999, 9999, 9999, 9):
            continue
        n += 1
        rule = e["allow"]
        why = "now" if ok else (f"needs {rule['gold']} gold" if rule.get("gold", 0) > p.get("gold", 0) else
                                "needs a potion" if rule.get("potions", 0) > len(p.get("potions", [])) else
                                f"needs {rule['hp']} HP" if rule.get("hp", 0) > p.get("current_hp", 0) else
                                "if HP is 70% or less" if rule.get("hp_frac_max") else
                                f"floor {rule['floor']}+" if rule.get("floor") else "later")
        opts = EV.options_for(e, names)
        out["queue"].append({"n": n, "id": eid, "name": e["name"], "img": f"/img/event/{e['key'].lower()}",
                             "ok": bool(ok), "when": why, "choice": ch["events"].get(eid),
                             "options": [{"key": o["key"], "title": o["title"], "text": o["text"], "case": o.get("case")}
                                         for o in opts]})
    return out


def event_options(eid):
    data = EV.load(lambda *a: None)
    e = data["events"].get(eid)
    if not e:
        return []
    return [{"key": o["key"], "title": o["title"], "text": o["text"], "case": o.get("case")}
            for o in EV.options_for(e, EV.Names(ST.gd))]


def tiers_payload(asc, char=None):
    gd = ST.gd
    char = char or (char_of(ST.save) if ST.save else "defect")
    data = A.load(asc, char)
    mb = MB.load()
    base = {"asc": asc, "char": char, "characters": list(A.CHARACTERS), "attribution": MB.ATTRIBUTION, "metabot_fetched": mb.get("fetched"),
            "metabot_count": len(MB.stats())}
    if not data:
        return dict(base, missing=True)
    t = data.get("tiers") or A.tiers(gd, data)
    sections = {}
    for sec, rows in t.items():
        items = []
        for r in rows:
            info = item_info(r["id"])
            info.update(tier=r["tier"], score=round(r["score"], 3), cover=r.get("cover"), simulated=r.get("sim"))
            items.append(info)
        sections[sec] = items
    syn = [{"a": card_info(x["a"]), "b": card_info(x["b"]), "both": x["both"], "syn": x["syn"]}
           for x in (data.get("synergy") or [])[:24]]
    bd = data.get("best_deck") or {}
    best = {"deck": [card_info(c, u) for c, u in bd.get("deck", [])],
            "history": [{"step": h[0], "card": card_info(h[1]) if h[1] else None, "hp": h[2]} for h in bd.get("history", [])]}
    stale = data.get("assembly_hash") != gd.get("assembly_hash") or bool(data.get("sim_outdated"))
    return dict(base, missing=False, time=data["time"], secs=data.get("secs"), stale=stale, sections=sections,
                synergy=syn, best_deck=best, contexts=data.get("contexts"), report=A.report(data, gd))


# --------------------------------------------------------------------------- #
# Jobs (simulations run in the background; the UI polls them)
# --------------------------------------------------------------------------- #
JOBS = {}
RUNNING = {}
STOPS = {}


RESULT_CACHE = {}          # (kind, params, save version, engine settings) -> result: same question, same answer
CACHEABLE = {"offer", "shop", "event", "blessings", "deck", "routes", "strategy", "rest"}


def _cache_key(kind, params):
    if kind not in CACHEABLE:
        return None
    st = CFG.load()
    return (kind, json.dumps(params, sort_keys=True), ST.version, st["depth"], st["precision"], st["screening"])


def start_job(kind, fn, label, params=None):
    key = _cache_key(kind, params or {})
    if key and key in RESULT_CACHE:
        jid = uuid.uuid4().hex[:10]
        JOBS[jid] = {"id": jid, "kind": kind, "label": label, "status": "done", "log": ["(same simulation as before - instant)"],
                     "result": RESULT_CACHE[key], "error": None, "started": time.time(), "ended": time.time()}
        return jid
    jid = RUNNING.get(kind)
    if jid and JOBS[jid]["status"] == "running":
        return jid
    jid = uuid.uuid4().hex[:10]
    job = {"id": jid, "kind": kind, "label": label, "status": "running", "log": [], "result": None,
           "error": None, "started": time.time(), "ended": None, "params": params}
    JOBS[jid] = job
    RUNNING[kind] = jid
    stop = threading.Event()
    STOPS[jid] = stop

    def work():
        try:
            res = fn(lambda m: job["log"].append(str(m)) if len(job["log"]) < 400 else None, stop.is_set)
            job["result"] = jsonable(res)
            job["status"] = "done"
            if key:
                if len(RESULT_CACHE) > 60:
                    RESULT_CACHE.clear()
                RESULT_CACHE[key] = job["result"]
        except Exception as e:
            job["error"] = f"{type(e).__name__}: {e}"
            job["trace"] = traceback.format_exc()
            job["status"] = "error"
        job["ended"] = time.time()

    threading.Thread(target=work, daemon=True).start()
    return jid


def need_save():
    if not ST.save:
        raise RuntimeError("No run loaded - start or continue a run in the game.")
    if not ST.gd:
        raise RuntimeError("Game data is still loading.")
    return ST.save


def live_save(params):
    """The save, with the in-game mod's live deck, relics, HP and gold laid over it when the request came from the game."""
    live = params.get("live")
    return LINK.merge_live(need_save(), LINK.clean_live(live)) if live else need_save()


def job_deck(params):
    def fn(log, stop):
        sv = need_save()
        adv = A.live_advice(sv, log, analysis=A.load(int(sv.get("ascension", 0) or 0), char_of(sv)), stop=stop)
        if adv is None:
            return None
        res = adv["results"]

        def rows(kind, n=None):
            r = sorted([x for x in res if x[0] == kind], key=lambda x: -x[2])
            return [dict(card_info(c[0], c[1]), gain=round(g, 2)) for _, c, g in (r[:n] if n else r)]
        key = sorted([x for x in res if x[0] == "remove"], key=lambda x: x[2])
        return {"base": adv["base"], "adds": rows("add", 18), "upgrades": rows("upgrade", 10), "removes": rows("remove"),
                "key_cards": [dict(card_info(c[0], c[1]), worth=round(-g, 2)) for _, c, g in key if g < 0][:10],
                "weights": adv.get("weights"),
                "relics": [dict(relic_info(r), gain=round(w, 2)) for r, w in sorted(adv["relics"], key=lambda x: -x[1])],
                "steps": adv["steps"], "proj": adv["proj_score"], "text": A.live_report(adv, ST.gd)}
    return fn


TIEBREAK_MARGIN = 0.01        # a point of boss win chance: smaller differences are noise


def boss_tiebreak(sv, rows, verdict, log):
    """When HP saved per fight can't separate the best cards (a close call, or cards "about as good"), ask the route
    planner instead: your chance to beat this act's boss with each of them in your deck, and with none (skip)."""
    best = rows[0]
    if verdict["kind"] == "close":
        cands = [r for r in rows if best["sim"] - r["sim"] <= max(best["noise"], r["noise"], 0.5)][:3]
        with_skip = True
    else:
        names = {verdict["pick"]["name"], *(t["name"] for t in verdict.get("ties", []))}
        cands = [r for r in rows if r["name"] in names][:3]
        with_skip = False
    if not cands or (len(cands) < 2 and not with_skip):
        return None

    def p_win(card):
        pl = dict(sv["players"][0])
        deck = list(pl.get("deck") or [])
        if card:
            deck.append({"id": card["id"], "floor_added_to_deck": 0, **({"current_upgrade_level": 1} if card["upg"] else {})})
        pl["deck"] = deck
        s2 = dict(sv, players=[pl] + list(sv["players"][1:]))
        res = STRAT.solve(s2, log=lambda *a: None)
        return res["p_win"] if res else None

    out = []
    for i, c in enumerate(cands + ([None] if with_skip else [])):
        log(f"Close call: boss win chance {'with ' + c['name'] if c else 'if you skip'} ({i + 1}/{len(cands) + with_skip})…")
        pw = p_win(c)
        if pw is None:
            return None                       # no map to plan on (e.g. between acts): no tiebreak
        out.append({"id": c["id"] if c else None, "upg": bool(c["upg"]) if c else False,
                    "name": c["name"] if c else "Skip", "p_win": round(pw, 4)})
    ranked = sorted(out, key=lambda x: -x["p_win"])
    margin = ranked[0]["p_win"] - ranked[1]["p_win"] if len(ranked) > 1 else 0
    pick = ranked[0]["name"] if margin >= TIEBREAK_MARGIN else None
    return {"rows": out, "pick": pick, "margin": round(margin, 4),
            "text": (f"Boss win chance breaks the tie: {pick} ({ranked[0]['p_win'] * 100:.0f}% vs "
                     f"{ranked[1]['p_win'] * 100:.0f}% for {ranked[1]['name']})." if pick else
                     "Boss win chance doesn't separate them either (within a point).")}


def job_offer(params):
    cards = [(c["id"], bool(c.get("upg"))) for c in params.get("cards", []) if c.get("id", "").startswith("CARD.")]
    cards = list(dict.fromkeys(cards))[:12]
    take = max(1, min(3, int(params.get("take") or 1), len(cards)))

    def fn(log, stop):
        sv = live_save(params)                         # from the in-game mod: your deck as it is right now
        p = sv["players"][0]
        deck = sts_guide.Deck(ST.gd, p)
        rules = {}
        for cid, up in cards:
            sc, why = deck.score(ST.gd["cards"][cid], 1 if up else 0)
            rules[(cid, up)] = (sc, why)
        det = A.sim_offer_detail(sv, cards, log)
        out = []
        for r in det["rows"]:
            cid, up = r["card"]
            sc, why = rules[(cid, up)]
            info = card_info(cid, up)
            out.append(dict(info, sim=round(r["gain"], 2), noise=round(r["noise"], 2), acts=r["acts"],
                            rules=round(sc, 2), why=why[:5]))
        out.sort(key=lambda r: -r["sim"])
        v = A.offer_verdict([dict(r, gain=r["sim"]) for r in out])
        res = {"rows": out, "weights": det["weights"], "verdict": v["kind"], "take": take,
               "pick": v["pick"]["name"] if v.get("pick") else None,
               "ties": [t["name"] for t in v.get("ties", [])], "verdict_text": v["text"]}
        if take == 1 and (v["kind"] == "close" or v.get("ties")):
            tb = boss_tiebreak(sv, out, v, log)
            if tb:
                res["tiebreak"] = tb
        if take > 1:
            singles = {r["card"]: r["gain"] for r in det["rows"]}
            log(f"Now simulating the best {take} cards together…")
            cd = A.sim_offer_combos(sv, cards, take, singles, log)
            combos = []
            for r in cd["rows"]:
                combos.append({"cards": [card_info(c, u) for c, u in r["cards"]], "sim": round(r["gain"], 2),
                               "noise": round(r["noise"], 2), "acts": r["acts"],
                               "together": round(r["gain"] - r["sum_of_singles"], 2)})
            res["combos"] = combos
            res["combo_pool"] = len(cd.get("pool", []))
            if combos:
                b0 = combos[0]
                close = [c for c in combos[1:] if b0["sim"] - c["sim"] <= max(b0["noise"], c["noise"])]
                res["combo_verdict"] = "take" if b0["sim"] > max(0.5, b0["noise"]) else "close" if b0["sim"] > 0 else "least_bad"
                res["combo_close"] = len(close)
        return res
    return fn


def job_routes(params):
    def fn(log, stop):
        sv = need_save()
        pl = sts_routes.plan(sv, log=log)
        if not pl:
            return None
        rows = []
        for r in pl["rows"][:15]:
            rows.append({"path": [f"{a},{b}" for a, b in r["path"]], "ids": r["ids"], "p_win": r["p_win"],
                         "p_reach": r["p_reach"], "hp_boss": r["hp_boss"], "hp_after": r["hp_after"],
                         "relics": r["relics"], "cards": r["cards"], "upgrades": r["upgrades"], "gold": r["gold"],
                         "pots_used": r["pots_used"], "pots_boss": r["pots_boss"], "deaths": r["deaths"],
                         "counts": dict(r["counts"]), "score": r["score"],
                         "events": [{"id": e, "name": pl["ev_names"].get(e, e), "freq": f,
                                     "picks": [{"key": k, "title": pl["opt_titles"].get((e, k), k), "share": v / max(1, sum(c.values()))}
                                               for k, v in c.most_common(3)]} for e, f, c in r.get("events", [])]})
        return {"ctx": pl["ctx"], "boss": pl["boss"], "potions": pl["potions"], "n": pl["n"], "rows": rows,
                "next_events": pl.get("next_events", []), "has_analysis": pl["has_analysis"],
                "text": sts_routes.report(pl)}
    return fn


_STRAT_CACHE = {}


def job_strategy(params):
    def fn(log, stop):
        sv = need_save()
        key = (ST.version, A.current_beam(), A.precision_scale())
        if key in _STRAT_CACHE:                 # same save, same bot: nothing to recompute
            return _STRAT_CACHE[key]
        res = STRAT.solve(sv, log=log)
        if not res:
            return None
        res["text"] = STRAT.report(res)
        res["save_version"] = ST.version
        _STRAT_CACHE.clear()
        _STRAT_CACHE[key] = res
        return res
    return fn


# --------------------------------------------------------------------------- #
# Settings (data/settings.json)
# --------------------------------------------------------------------------- #
def settings_payload():
    import sts_paths
    st = CFG.load()
    return {"settings": {k: st[k] for k in CFG.DEFAULTS}, "engine": sts_pool.engine(), "engine_note": sts_pool.engine_note(), "frozen": sts_home.FROZEN,
            "data_dir": str(sts_home.DATA), "version": sts_home.VERSION, "update": update_public(),
            "update_repo": sts_home.UPDATE_REPO, "update_signed": bool(UP.TRUSTED_KEYS), "link": LINK.status(), "mod": mod_status(),
            "pypy_installed": sts_pool.PYPY.exists(), "cpus": os.cpu_count() or 1, "threads_auto": CFG.threads(),
            "depths": [{"depth": d, "name": n, "text": t, "beam": CFG.DEPTH_BEAM[d]} for d, (n, t) in CFG.DEPTH_INFO.items()],
            "precisions": [{"value": v, "name": n} for v, n in CFG.PRECISION.items()],
            "paths": sts_paths.describe(), "benchmark": _BENCH.get("last")}


def update_public():
    u = ST.update
    return {k: v for k, v in u.items() if not k.startswith("_")} if u else None


def check_updates_later(delay=6):
    """A few seconds after start-up (so it never slows the app down): one GitHub API call, if the setting is on."""
    def run():
        time.sleep(delay)
        if CFG.load().get("check_updates", True) and (sts_home.UPDATE_REPO or os.environ.get("STS2_UPDATE_FEED")):
            ST.update = UP.check()
    threading.Thread(target=run, daemon=True).start()


def job_update(params):
    def fn(log, stop):
        u = ST.update
        if not u or not u.get("available") or not u.get("can_install"):
            raise RuntimeError((u or {}).get("reason") or "No update to install.")
        if ST.gd is None:                      # the decompiler may still be running from this folder
            raise RuntimeError("The app is still reading your game. Try again in a minute.")
        staged = UP.download(u["_release"], log, stop)
        ST.pending_update = staged             # main() closes the app and hands over to the install script
        return {"ok": True, "version": u["version"]}
    return fn


def save_settings(new):
    CFG.save(new)
    _STRAT_CACHE.clear()
    if "save_dir" in new or "game_dir" in new:
        ST.path = None                       # look for the save again (State.refresh)
    return settings_payload()


def browse_folder(title):
    """A native folder picker on this PC (tkinter in a separate process, so it never blocks the server)."""
    import tempfile
    fd, tmp = tempfile.mkstemp(suffix=".txt")
    os.close(fd)
    cmd = [sys.executable, "--pick-folder", title, tmp] if sts_home.FROZEN else           [sys.executable, str(Path(__file__).resolve()), "--pick-folder", title, tmp]
    try:
        subprocess.run(cmd, timeout=600)
        return Path(tmp).read_text(encoding="utf-8").strip()
    except Exception:
        return ""
    finally:
        Path(tmp).unlink(missing_ok=True)


def pick_folder(title, out):
    """Runs in its own process (see browse_folder): a native folder dialog, the answer written to a file."""
    import tkinter as tk
    from tkinter import filedialog
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    Path(out).write_text(filedialog.askdirectory(title=title) or "", encoding="utf-8")


_BENCH = {}


def job_benchmark(params):
    """Every search depth on your own deck: HP lost per fight (strength) and fights per second (speed)."""
    def fn(log, stop):
        sv = ST.save
        if sv:
            sc = A.save_context(sv)
            deck, rel, mx, act, asc = sc["deck"], sc["relics"], sc["maxhp"], sc["act"], sc["asc"]
            label = "your current deck"
        else:
            deck, rel, mx, act, asc = S.starter(), ("RELIC.CRACKED_CORE",), 75, 0, 0
            label = "the Defect starter deck"
        n = int(params.get("n") or 60)
        rows = []
        jobs = []
        for d in CFG.DEPTH_BEAM:
            for k in range(4):
                jobs.append((deck, act, mx, n, 7000 + k, sc["energy"] if sv else 3, sc["slots"] if sv else 3,
                             tuple(rel), None, asc, False, None, None, CFG.DEPTH_BEAM[d]))
        t0 = time.time()
        with A.Runner(log) as run:
            out = run.map(jobs, "Benchmark: every depth on " + label, fn=A._job_full, cache=False)
        per = len(jobs) // len(CFG.DEPTH_BEAM)
        for i, d in enumerate(CFG.DEPTH_BEAM):
            chunk = out[i * per:(i + 1) * per]
            hp = sum(r["hp_lost"] for r in chunk) / per
            secs = sum(r.get("secs", 0) for r in chunk)
            rows.append({"depth": d, "name": CFG.DEPTH_INFO[d][0], "hp_lost": hp,
                         "fights_per_sec": (per * n) / secs if secs else None, "secs": secs})
        base = rows[0]
        for r in rows:
            r["vs_depth1"] = (r["hp_lost"] - base["hp_lost"]) / base["hp_lost"] if base["hp_lost"] else 0
            r["speed_vs_depth1"] = (r["fights_per_sec"] / base["fights_per_sec"]) if base["fights_per_sec"] and r["fights_per_sec"] else None
        res = {"rows": rows, "deck": label, "fights": per * n, "secs": time.time() - t0, "time": time.time()}
        _BENCH["last"] = res
        return res
    return fn


def job_shop(params):
    items = [(x["kind"], x["id"], int(x.get("price") or 0), bool(x.get("upg"))) for x in params.get("items", [])]

    def fn(log, stop):
        sv = live_save(params)
        res = SH.evaluate(sv, items, int(params.get("gold", 0)), params.get("removal_cost"),
                          bool(params.get("removal", True)), log=log)
        bundle_ids = {(r["kind"], r["id"]) for r in res["bundle"]}
        rows = []
        for r in sorted(res["rows"], key=lambda r: -r["value"]):
            info = item_info(r["id"], r.get("up", False)) if r["kind"] != "removal" else card_info(r["id"])
            rows.append(dict(info, kind=r["kind"], name=r["name"], price=r["price"], per=r["per"], value=r["value"],
                             note=r["note"], buy=(r["kind"], r["id"]) in bundle_ids))
        cost = sum(r["price"] for r in res["bundle"])
        return {"rows": rows, "bundle": [r["name"] for r in res["bundle"]], "cost": cost, "gold": res["gold"],
                "left": res["gold"] - cost, "base": res["base"], "proj": res["proj"], "fights": res["F"],
                "free_slots": res["free_slots"], "removal_cost": res["removal_cost"],
                "outlook": res.get("outlook"), "left_value": res.get("left_value"), "outlook_lines": SH.gold_outlook(res),
                "spare": [{"name": r["name"], "price": r["price"], "value": r["value"]} for r in res.get("spare", [])],
                "text": SH.report(res)}
    return fn


def _shape_event(res):
    ev = res["event"]
    rows = []
    for r in sorted(res["rows"], key=lambda r: -r["total"]):
        rid = r["key"] if str(r["key"]).startswith("RELIC.") else None
        rows.append(dict(r, relic=relic_info(rid) if rid else None))
    img = None
    if ev.get("key") and ev["key"] != "ANCIENT":
        img = f"/img/{'ancient' if ev.get('ancient') else 'event'}/{ev['key'].lower()}"
    return {"event": {"id": ev.get("id"), "name": ev["name"], "epithet": ev.get("epithet"), "ancient": ev.get("ancient"),
                      "img": img},
            "rows": rows, "steps": res.get("steps") or [], "hp": res["hp"], "maxhp": res["maxhp"], "gold": res["gold"],
            "fights": res["F_raw"],
            "eff_fights": res["F"], "gold_value": res["g"], "base": res["base"], "relic_ev": res["relic_ev"],
            "pot_ev": res["pot_ev"], "next_relics": res.get("next_relics") or [], "text": EV.report(res)}


def job_event(params):
    eid = params["event"]
    keys = params.get("options") or None          # from the game: only the options on screen

    def fn(log, stop):
        sv = live_save(params)
        return _shape_event(EV.evaluate(sv, eid, option_keys=keys, log=log))
    return fn


def job_blessings(params):
    def fn(log, stop):
        sv = live_save(params)
        data = EV.load(lambda *a: None)
        act, anc, _, _ = EV.act_info(sv)
        ids = params.get("relics") or None
        if ids:
            res = EV.evaluate(sv, relic_ids=ids, log=log)
            res["event"] = dict(data["events"][anc])
        else:
            res = EV.evaluate(sv, anc, log=log)
        return _shape_event(res)
    return fn


def job_analysis(params):
    asc = int(params.get("asc", 0))
    char = params.get("char") if params.get("char") in A.CHARACTERS else None

    def fn(log, stop):
        if not ST.gd:
            raise RuntimeError("Game data is still loading.")
        d = A.analyse(asc, log=log, stop=stop, char=char)
        return {"asc": asc, "char": char, "done": d is not None}
    return fn


def job_metabot(params):
    def fn(log, stop):
        MB.refresh(ST.gd, bool(params.get("force")), log=log, stop=stop)
        return {"count": len(MB.stats())}
    return fn


def job_map(params):
    raw = base64.b64decode(params["image"].split(",", 1)[-1])

    def fn(log, stop):
        import cv2
        import numpy as np
        import sts_map_reader as MR
        img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError("That file isn't an image.")
        nodes, nrows, vis = MR.read_map_image(img)
        ok, png = cv2.imencode(".jpg", vis, [cv2.IMWRITE_JPEG_QUALITY, 82])
        return {"summary": f"{len(nodes)} rooms in {nrows} rows", "text": MR.to_text(nodes, nrows),
                "map": MR.to_json(nodes, nrows, params.get("name", "screenshot")),
                "debug": "data:image/jpeg;base64," + base64.b64encode(png.tobytes()).decode()}
    return fn


JOB_KINDS = {"deck": (job_deck, "Simulating your deck"), "offer": (job_offer, "Ranking the offered cards"),
             "routes": (job_routes, "Simulating every route"), "shop": (job_shop, "Simulating the shop"),
             "event": (job_event, "Simulating the event"), "blessings": (job_blessings, "Ranking the blessings"),
             "analysis": (job_analysis, "Full analysis"), "metabot": (job_metabot, "Refreshing MetaBot"),
             "map": (job_map, "Reading the map"), "strategy": (job_strategy, "Working out the route strategy"),
             "benchmark": (job_benchmark, "Benchmarking the engine"), "update": (job_update, "Updating Spire Companion")}


# --------------------------------------------------------------------------- #
# Run history (the game's own record of every finished run)
# --------------------------------------------------------------------------- #
def _hist_filter(runs, q):
    ch, asc, res = q.get("char") or "all", q.get("asc") or "all", q.get("result") or "all"
    out = []
    for rid, r in runs:
        s = H.summary(rid, r)
        if ch != "all" and s["char"] != ch:
            continue
        if asc != "all" and str(s["asc"]) != asc:
            continue
        if res == "win" and not s["win"] or res == "loss" and s["result"] != "loss":
            continue
        out.append((rid, r))
    return out


def _short_dir(d):
    """The history folder for display/export, without your account id."""
    parts = Path(d).parts
    return "%APPDATA%/SlayTheSpire2/.../" + "/".join(parts[-3:]) if len(parts) > 3 else str(d)


def history_payload(q):
    runs = H.load_all()
    if not runs:
        return {"found": False, "dirs": [_short_dir(d) for d in H.history_dirs()],
                "message": "No finished runs yet. The game saves each run to its history folder when the run ends, "
                           "so they'll show up here after your first win, death or abandon."}
    chars = {}
    for rid, r in runs:
        s = H.summary(rid, r)
        c = chars.setdefault(s["char"], {"key": s["char"], "name": s["character"], "runs": 0, "ascs": set()})
        c["runs"] += 1
        c["ascs"].add(s["asc"])
    sel = _hist_filter(runs, q)
    # pick outcomes and stats: judged on the chosen character/ascension, whatever the result filter
    agg = H.aggregate(_hist_filter(runs, dict(q, result="all")))
    for row in agg["cards"]:
        row["item"] = card_info(row["id"])
    for row in agg["relics"]:
        row["item"] = item_info(row["id"])
    return {"found": True, "dirs": [_short_dir(d) for d in H.history_dirs()],
            "chars": sorted(({**c, "ascs": sorted(c["ascs"])} for c in chars.values()), key=lambda c: -c["runs"]),
            "runs": [H.summary(i, r) for i, r in sel], "agg": agg}


def insight_payload(char=None):
    """The model learned from your finished runs, and (with a run in progress) what it says about this act."""
    sv = ST.save
    char = char or (char_of(sv) if sv else "defect")
    m = LEARN.model(char)
    if not m:
        return {"ready": False, "message": "Not enough finished runs with this character to learn from yet."}
    cv = m["cv"]
    out = {"ready": True, "n": m["n"], "acts": m["acts"], "runs": m["runs"], "auc": cv["auc"],
           "useful": cv["logloss"] < cv["base_logloss"], "logloss": cv["logloss"], "base_logloss": cv["base_logloss"],
           "clear_rate": m["clear_rate"],
           "factors": sorted(({"name": c["name"], "weight": c["weight"], "typical": c["mean"], "sd": c["sd"]} for c in m["coef"]
                              if c["key"] not in ("act2", "act3")), key=lambda c: -abs(c["weight"])),
           "text": LEARN.report(m)}
    if sv and char_of(sv) == char:
        p, parts = LEARN.predict(m, LEARN.live_features(sv))
        out["live"] = {"p": p, "act": sv.get("current_act_index", 0) + 1,
                       "parts": [x for x in parts if x["name"] not in ("Act 2", "Act 3")][:5]}
    return out


def _ci(cid, upg=False):
    return card_info(cid, upg)


def history_run_payload(rid):
    import copy
    d = H.detail(rid)
    if not d:
        return None
    text = H.to_text(d)
    d = copy.deepcopy(d)                  # the floors are cached in sts_history: decorate a copy
    for f in d["floors"]:
        f["cards"] = [{**_ci(c["id"], c["upg"]), "picked": c["picked"]} for c in f["cards"]]
        f["stock"] = [{**_ci(c["id"], c["upg"]), "picked": c["picked"]} for c in f["stock"]]
        f["relics"] = [{**item_info(c["id"]), "picked": c["picked"]} for c in f["relics"]]
        f["potions"] = [{**item_info(c["id"]), "picked": c["picked"]} for c in f["potions"]]
        for k in ("gained", "removed", "upgraded", "downgraded", "stolen_back", "bought_cards"):
            f[k] = [_ci(c, k == "upgraded") for c in f[k]]
        for k in ("bought_relics", "bought_potions", "relics_lost", "potion_used", "potion_discarded"):
            f[k] = [item_info(c) for c in f[k]]
        f["transformed"] = [{"from": _ci(t["from"]), "to": _ci(t["to"])} for t in f["transformed"]]
        f["enchanted"] = [{"card": _ci(t["card"]), "ench": t["ench"]} for t in f["enchanted"]]
        for a in f["ancient"]:
            rid_ = "RELIC." + (a["id"] or "")
            if rid_ in ST.gd["relics"]:
                a.update({k: v for k, v in relic_info(rid_).items() if k in ("img", "text", "rarity", "id")})
    d["deck"] = [card_info(c["id"], c["upg"], c["ench"]) | {"floor": c["floor"]} for c in d["deck"]]
    d["relics"] = [relic_info(r["id"]) | {"floor": r["floor"]} for r in d["relics"]]
    d["potions"] = [item_info(p) for p in d["potions"]]
    d["text"] = text
    return d


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
CT = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8",
      ".svg": "image/svg+xml", ".webp": "image/webp", ".png": "image/png", ".ico": "image/x-icon",
      ".json": "application/json"}


class Handler(BaseHTTPRequestHandler):
    server_version = "SpireCompanion/" + VERSION

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json", cache=None):
        if isinstance(body, (dict, list)) or body is None:
            body = json.dumps(jsonable(body)).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache or "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _forbidden(self, post=False):
        """Only this app's own page may use it. Other websites open in your browser can reach 127.0.0.1 too, so:
        the Host must be this server (stops DNS-rebinding pages from reading the API), and a POST must come from this
        app's page as JSON (a cross-site form or script can't send that without a preflight this server never allows)."""
        port = self.server.server_address[1]
        own = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if (self.headers.get("Host") or "").lower() not in own:
            return "unexpected Host header"
        if urlparse(self.path).path.startswith("/api/link/") and not LINK.authorised(self.headers):
            return "missing or wrong link token"
        if post:
            origin = (self.headers.get("Origin") or "").lower()
            if origin and origin not in {"http://" + h for h in own}:
                return "request from another site"
            if self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
                return "request from another site"
            if not (self.headers.get("Content-Type") or "").startswith("application/json"):
                return "expected JSON"
        return None

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def do_GET(self):
        bad = self._forbidden()
        if bad:
            return self._send(403, {"error": bad})
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        p = u.path
        try:
            if p.startswith("/api/"):
                ST.last_seen = time.time()
                return self._api_get(p[5:], q)
            if p.startswith("/img/"):
                parts = p.split("/")
                f = IMG.get(parts[2], unquote(parts[3])) if len(parts) >= 4 else None
                if not f:
                    return self._send(404, b"", "text/plain", "max-age=3600")
                return self._send(200, f.read_bytes(), "image/webp", "max-age=86400")
            f = (WEB / (p.lstrip("/") or "index.html")).resolve()
            if not str(f).startswith(str(WEB.resolve())) or not f.is_file():
                f = WEB / "index.html"
            return self._send(200, f.read_bytes(), CT.get(f.suffix, "application/octet-stream"))
        except Exception as e:
            return self._send(500, {"error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()})

    def _api_get(self, ep, q):
        if ep == "status":
            ST.heartbeats += 1
            jobs = [{k: j[k] for k in ("id", "kind", "label", "status", "started")} | {"last": j["log"][-1] if j["log"] else ""}
                    for j in JOBS.values() if j["status"] == "running"]
            return self._send(200, {"ready": ST.gd is not None, "message": ST.gd_msg, "version": ST.version,
                                    "found": ST.save is not None, "jobs": jobs, "app": VERSION,
                                    "demo": os.environ.get("STS2_DEMO") == "1",
                                    "engine": sts_pool.engine(), "update": update_public(), "patch": patch_summary()})
        if ep == "run":
            return self._send(200, run_payload())
        if ep == "guide":
            return self._send(200, guide_payload())
        if ep == "catalog":
            return self._send(200, {"items": catalog()}, cache="max-age=600")
        if ep == "events":
            return self._send(200, events_payload())
        if ep == "event_options":
            return self._send(200, {"options": event_options(q.get("id", ""))})
        if ep == "tiers":
            sv = ST.save
            asc = int(q.get("asc") or (sv.get("ascension", 0) if sv else 0))
            return self._send(200, tiers_payload(asc, q.get("char")))
        if ep == "settings":
            return self._send(200, settings_payload())
        if ep == "insight":
            return self._send(200, insight_payload(q.get("char")))
        if ep == "history":
            return self._send(200, history_payload(q))
        if ep == "patch":
            r = patch_report()
            if not r:
                return self._send(200, {"found": False})
            rows = [dict(x, item=item_info(x["id"]) if x["status"] != "removed" else {"id": x["id"], "name": x["name"]}) for x in r["rows"]]
            return self._send(200, dict(r, found=True, rows=rows, history=[{"from": h.get("from"), "to": h.get("to"), "time": h.get("time")}
                                                                         for h in sts_patch.load_all()]))
        if ep == "history_run":
            d = history_run_payload(q.get("id", "latest"))
            return self._send(200 if d else 404, d or {"error": "no such run"})
        if ep == "link/hello":
            return self._send(200, {"app": VERSION, "ready": ST.gd is not None, "found": ST.save is not None})
        if ep.startswith("link/job/"):
            return self._send(*link_job(ep[9:]))
        if ep.startswith("job/"):
            j = JOBS.get(ep[4:])
            if not j:
                return self._send(404, {"error": "no such job"})
            return self._send(200, {k: v for k, v in j.items() if k != "trace"} | {"log": j["log"][-12:]})
        return self._send(404, {"error": "unknown endpoint"})

    def do_POST(self):
        bad = self._forbidden(post=True)
        if bad:
            return self._send(403, {"error": bad})
        u = urlparse(self.path)
        ep = u.path[5:] if u.path.startswith("/api/") else ""
        try:
            body = self._body()
            ST.last_seen = time.time()
            if ep.startswith("job/") and ep.endswith("/stop"):
                ev = STOPS.get(ep.split("/")[1])
                if ev:
                    ev.set()
                return self._send(200, {"ok": True})
            if ep.startswith("job/"):
                kind = ep[4:]
                if kind not in JOB_KINDS:
                    return self._send(404, {"error": "unknown job"})
                fn, label = JOB_KINDS[kind]
                return self._send(200, {"id": start_job(kind, fn(body), body.get("label") or label, body)})
            if ep in ("mod/install", "mod/remove"):
                try:
                    if ep == "mod/remove":
                        LINK.withdraw()
                        res = sts_mod.remove()
                    else:
                        res = sts_mod.install()
                        LINK.publish(self.server.server_address[1])    # the link copy in the mod's folder
                    return self._send(200, res)
                except PermissionError:
                    return self._send(500, {"error": "Windows didn't allow writing to the game's folder. Run Spire Companion as "
                                                     "administrator once, or copy the mod in by hand (see the README)."})
                except RuntimeError as e:
                    return self._send(500, {"error": str(e)})
            if ep in ("link/ask", "link/offer"):
                return self._send(*link_ask(body))
            if ep == "settings":
                return self._send(200, save_settings(body))
            if ep == "patch/seen":
                sts_patch.mark_seen()
                return self._send(200, {"ok": True})
            if ep == "update/check":
                ST.update = UP.check() if sts_home.UPDATE_REPO or os.environ.get("STS2_UPDATE_FEED") else {"available": False, "current": sts_home.VERSION,
                                                                     "error": "no repository configured"}
                return self._send(200, update_public())
            if ep == "browse":
                return self._send(200, {"path": browse_folder(body.get("title") or "Choose a folder")})
            if ep == "choice":
                sv = need_save()
                ch = EV.load_choices(sv)
                act = str(sv.get("current_act_index", 0))
                if "event" in body:
                    if body.get("option"):
                        ch["events"][body["event"]] = body["option"]
                    else:
                        ch["events"].pop(body["event"], None)
                if "ancient" in body:
                    if body["ancient"]:
                        ch["ancient"][act] = body["ancient"]
                    else:
                        ch["ancient"].pop(act, None)
                if "offered" in body:
                    ch["offered"][act] = body["offered"][:3]
                EV.save_choices(ch)
                return self._send(200, {"ok": True, "choices": ch})
            return self._send(404, {"error": "unknown endpoint"})
        except Exception as e:
            return self._send(500, {"error": f"{type(e).__name__}: {e}"})


# --------------------------------------------------------------------------- #
# The in-game mod (sts_link.py, mod/)
# --------------------------------------------------------------------------- #
def mod_status():
    try:
        return sts_mod.status()
    except Exception as e:
        return {"game_found": False, "error": str(e)}


def card_tiers(char, asc):
    """{card id: tier letter} for a character: the app's tier list (simulation + MetaBot) where it has been worked
    out, MetaBot's win rates alone otherwise."""
    gd = ST.gd
    data = A.load(asc, char)
    if data:
        t = data.get("tiers") or A.tiers(gd, data)
        return {r["id"]: r["tier"] for sec in t.values() for r in sec if str(r["id"]).startswith("CARD.")}
    mb = MB.adjusted(gd)
    out = {}
    for pool in (char, "colorless"):
        ks = sorted((k for k, c in gd["cards"].items() if c["pool"] == pool and k in mb and mb[k]["conf"] > 0),
                    key=lambda k: -mb[k]["delta"])
        out.update({k: A._tier_of(i / len(ks)) for i, k in enumerate(ks)})
    return out


def job_deckinfo(params):
    """The deck view in the game: for each card, its tier, how well it fits the rest of the deck (rules, instant),
    and whether to upgrade or remove it. Uses the deck simulation's numbers too if it has been run for this save."""
    def fn(log, stop):
        sv = live_save(params)
        p = sv["players"][0]
        gd = ST.gd
        deck = sts_guide.Deck(gd, p)
        tiers = card_tiers(char_of(sv), int(sv.get("ascension", 0) or 0))
        names = {}
        fit = {}
        for c in p["deck"]:
            cid, lvl = c["id"].split("@")[0], int(c.get("current_upgrade_level") or 0)
            card = gd["cards"].get(cid)
            if not card or (cid, lvl) in fit:
                continue
            sc, why = deck.score(card, lvl)
            fit[(cid, lvl)] = (sc, [w for w in why if not w.startswith(("value ", "you have"))][:3])
            names[card["name"]] = cid
        order = sorted(fit, key=lambda k: -fit[k][0])
        rank = {k: i + 1 for i, k in enumerate(order)}
        ups = {names.get(n): (i + 1, w) for i, (g, n, w) in enumerate(deck.upgrade_priority()[:3]) if names.get(n)}
        rems = {names.get(n): (i + 1, w) for i, (s_, n, w) in enumerate(deck.removal_priority()[:2]) if names.get(n)}
        sim = RESULT_CACHE.get(_cache_key("deck", {}))           # the Deck page's simulation for this save, if run
        sim_up, sim_rm = {}, {}
        if sim:
            sim_up = {(x["id"], bool(x.get("upg"))): x["gain"] for x in sim.get("upgrades", [])[:3]}
            sim_rm = {x["id"]: x["gain"] for x in sim.get("removes", []) if x["gain"] > 0.3}
        rows = []
        for (cid, lvl), (sc, why) in fit.items():
            up = ups.get(cid) if lvl == 0 else None
            rm = rems.get(cid)
            rows.append({"id": cid, "upg": lvl, "tier": tiers.get(cid), "fit": rank[(cid, lvl)], "fit_why": why,
                         "upgrade": up[0] if up else None, "upgrade_why": up[1] if up else "",
                         "remove": rm[0] if rm else None, "remove_why": rm[1] if rm else "",
                         "sim_upgrade": sim_up.get((cid, False)) if lvl == 0 else None, "sim_remove": sim_rm.get(cid)})
        return {"rows": rows, "size": len(fit), "simulated": bool(sim)}
    return fn


JOB_KINDS["deckinfo"] = (job_deckinfo, "Reading your deck")


def job_rest(params):
    """A rest site in the game: value each option (Rest, Smith, Dig, Hatch, Cook...) for your run right now."""
    ids = params["rest"]

    def fn(log, stop):
        sv = live_save(params)
        relics = {r.get("id") for r in sv["players"][0].get("relics") or []}
        # 1. every option on the event simulator's HP scale (gives Hatch and Cook a value next to Smith)
        opts = EV.rest_options(ids, params.get("heal", 0), relics)
        if not opts:
            return None
        ev = {"id": "REST_SITE", "key": "REST_SITE", "name": "Rest site", "epithet": "", "ancient": False}
        res = _shape_event(EV.evaluate(sv, custom=(ev, opts), log=log))
        # 2. the route planner decides with your HP and the fights ahead (death risk): it has the last word
        val = {r["key"]: r["total"] for r in res["rows"]}
        smith = val.get("SMITH")
        extra = {k: v / smith for k, v in val.items() if k in ("HATCH", "COOK") and smith and smith > 1}
        try:
            log("Checking with the route plan: your HP and the fights ahead…")
            st = STRAT.solve(sv, log=log, rest_here={"heal": params.get("heal"), "options": ids, "extra": extra})
            res["here"] = (st or {}).get("here")
        except Exception as e:
            log(f"route plan unavailable: {e}")
            res["here"] = None
        return res
    return fn


JOB_KINDS["rest"] = (job_rest, "Weighing the rest site")

_LINK_LABEL = {"rest": "Weighing the rest site in the game", "deckinfo": "Reading your deck in the game", "offer": "Ranking the cards on screen in the game", "shop": "Simulating the shop on screen in the game",
               "event": "Simulating the event on screen in the game", "blessings": "Ranking the blessings on screen in the game",
               "strategy": "Working out the route strategy"}


def link_ask(body):
    """The in-game mod opened a screen we can help with (card reward, shop, event, Ancient, map): start the matching
    simulation with what the game shows right now. Returns the job id; the mod polls link_job."""
    LINK.seen(body)
    if not ST.gd:
        return 200, {"error": "Spire Companion is still reading the game data."}
    if not ST.save:
        return 200, {"error": "Spire Companion hasn't found your run's save yet."}
    kind = body.get("kind") or "offer"
    live = LINK.clean_live(body.get("live"))
    if kind == "offer":
        cards = LINK.clean_cards(body.get("cards"), 12)
        if not cards:
            return 400, {"error": "no cards"}
        params = {"cards": cards, "take": 1, "live": live}
    elif kind == "shop":
        items = LINK.clean_shop(body.get("items"))
        rc = body.get("removal_cost")
        params = {"items": items, "gold": live.get("gold", ST.save["players"][0].get("gold", 0)),
                  "removal_cost": int(rc) if isinstance(rc, (int, float)) and 0 <= rc < 10000 else None,
                  "removal": isinstance(rc, (int, float)), "live": live}
        if not items and params["removal_cost"] is None:
            return 200, {"error": "nothing left to buy"}
    elif kind == "event":
        eid = str(body.get("event") or "")
        if eid not in EV.load(lambda *a: None)["events"]:
            return 200, {"error": "Spire Companion doesn't know this event yet."}
        keys = [str(k)[:60] for k in (body.get("options") or [])[:12]]
        params = {"event": eid, "options": keys, "live": live}
    elif kind == "blessings":
        relics = [str(r) for r in (body.get("relics") or [])[:8] if str(r).startswith("RELIC.") and len(str(r)) < 80]
        if not relics:
            return 200, {"error": "no blessings on screen"}
        params = {"relics": relics, "live": live}
    elif kind == "rest":
        ids = [str(x)[:20].upper() for x in (body.get("options") or [])[:10] if str(x)]
        heal = body.get("heal")
        params = {"rest": ids, "heal": int(heal) if isinstance(heal, (int, float)) and 0 <= heal < 1000 else 0, "live": live}
    elif kind == "deck":
        kind = "deckinfo"
        params = {"live": live}
    elif kind == "map":
        kind = "strategy"                          # works from the save: where you are and what's ahead
        params = {"travelable": [[int(c.get("row", -1)), int(c.get("col", -1))] for c in (body.get("travelable") or [])[:12]
                                 if isinstance(c, dict)]}
    else:
        return 400, {"error": "unknown kind"}
    params["from"] = "game"
    running = RUNNING.get(kind)
    if running and JOBS[running]["status"] == "running" and JOBS[running].get("params") != params and kind != "strategy":
        STOPS[running].set()                     # a reroll, a purchase, a new page: the old question no longer matters
        RUNNING.pop(kind, None)
    fn, _ = JOB_KINDS[kind]
    return 200, {"job": start_job(kind, fn(params), _LINK_LABEL[kind], params), "kind": kind}


def link_job(jid):
    j = JOBS.get(jid)
    if not j:
        return 404, {"error": "no such job"}
    out = {"status": j["status"], "error": j["error"], "progress": j["log"][-1] if j["log"] else "", "kind": j["kind"]}
    r = j.get("result")
    if j["status"] != "done":
        return 200, out
    if not r:
        out.update(status="error", error="no result (is a run in progress?)")
        return 200, out
    k = j["kind"]
    if k == "offer":
        out.update(verdict=r["verdict"], pick=r.get("pick"), ties=r.get("ties") or [], text=r.get("verdict_text"),
                   rows=[{"id": x["id"], "upg": 1 if x["upg"] else 0, "name": x["name"], "sim": x["sim"], "noise": x["noise"]}
                         for x in r["rows"]], tiebreak=r.get("tiebreak"))
    elif k == "shop":
        out.update(rows=[{"kind": x["kind"], "id": x["id"], "upg": 1 if x.get("upg") else 0, "name": x["name"],
                          "price": x["price"], "value": round(x["value"], 1), "buy": x["buy"]} for x in r["rows"]],
                   bundle=r["bundle"], cost=r["cost"], left=r["left"], gold=r["gold"])
    elif k in ("event", "blessings", "rest"):
        rows = [{"key": x["key"], "title": x["title"], "value": round(x["total"], 1), "noise": round(x.get("noise") or 0, 1),
                 "locked": x.get("locked")} for x in r["rows"]]
        best = next((x for x in rows if not x["locked"]), None)
        out.update(rows=rows, best=best["key"] if best else None)
        if k == "rest":
            sv = live_save(j.get("params") or {})
            relics = {x.get("id") for x in sv["players"][0].get("relics") or []}
            out["any_number"] = "RELIC.MINIATURE_TENT" in relics          # take every option that's worth something
            here = r.get("here") or []
            out["plan"] = [{"key": h["key"], "p_win": round(h["p_win"], 3)} for h in here]
            if here and not out["any_number"]:
                out["best"] = here[0]["key"]                              # the route planner's pick wins
    elif k == "deckinfo":
        out.update(r)
    elif k == "strategy":
        want = {f"{a},{b}" for a, b in (j.get("params") or {}).get("travelable", [])}
        opts = [o for o in r.get("options", []) if not want or o["node"] in want]
        if want and not opts:
            out.update(status="stale")             # the save hasn't caught up with the map yet: ask again shortly
            return 200, out
        rows = []
        for o in opts:
            row, col = (int(x) for x in o["node"].split(","))
            rows.append({"row": row, "col": col, "type": o["type"], "p_win": round(o["p_win"], 3), "value": round(o["value"], 3)})
        out.update(rows=rows, best=[rows[0]["row"], rows[0]["col"]] if rows else None, p_win=r.get("p_win"))
    return 200, out


# --------------------------------------------------------------------------- #
# Window
# --------------------------------------------------------------------------- #
def free_port(pref=48620):
    for port in [pref] + list(range(pref + 1, pref + 40)):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return 0


def find_edge():
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if base:
            p = Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if p.exists():
                return str(p)
    return shutil.which("msedge")


def open_window(url, browser=False):
    edge = None if browser else find_edge()
    if edge:
        prof = sts_home.DATA / "app_window"
        prof.mkdir(parents=True, exist_ok=True)
        return subprocess.Popen([edge, f"--app={url}", f"--user-data-dir={prof}", "--window-size=1480,940",
                                 "--no-first-run", "--no-default-browser-check", "--disable-features=Translate"])
    webbrowser.open(url)
    return None


def main():
    global ST
    if "--demo" in sys.argv:
        os.environ["STS2_DEMO"] = "1"           # bundled sample run + history (demo/); workers inherit it
    ST = State()
    args = set(sys.argv[1:])
    port = free_port()
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"Spire Companion running at {url}")
    LINK.publish(srv.server_address[1])            # for the in-game mod
    proc = None if "--no-open" in args else open_window(url, "--browser" in args)
    UP.cleanup()                               # leftovers of a finished update
    check_updates_later()
    # stay alive while the window is open; quit when it's closed (the app window is its own Edge process;
    # in a normal browser tab we go by the page's heartbeats, which browsers slow down for hidden tabs)
    t0 = time.time()
    while True:
        time.sleep(2)
        if ST.pending_update:                  # a verified update is unpacked: hand over to the install script and close
            time.sleep(1.5)                    # let the page show "restarting"
            try:
                UP.install_and_restart(ST.pending_update, [a for a in sys.argv[1:] if a in ("--demo", "--no-open", "--browser")])
            except Exception as e:
                print("update failed:", e)
                ST.pending_update = None
                continue
            if proc is not None and proc.poll() is None:
                proc.terminate()               # our own app window; the new version opens a fresh one
            break
        if "--no-open" in args:
            continue
        if proc is not None:
            if proc.poll() is None:
                continue
            if time.time() - t0 > 15:          # the window was open and has been closed
                break
        idle = time.time() - ST.last_seen
        if ST.heartbeats and idle > 150:
            break
        if not ST.heartbeats and time.time() - t0 > 180:
            break
    LINK.withdraw()
    srv.shutdown()
    for ev in STOPS.values():
        ev.set()
    sts_pool.shutdown()                        # close the simulation workers with the window


def _frozen_logging():
    """The windowed .exe has no console: keep a log in the data folder instead (useful for bug reports)."""
    if sys.stdout is None or sys.stderr is None:
        f = open(sts_home.DATA / "app.log", "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or f
        sys.stderr = sys.stderr or f


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()           # the .exe's simulation workers start here and never reach main()
    if len(sys.argv) >= 4 and sys.argv[1] == "--pick-folder":
        pick_folder(sys.argv[2], sys.argv[3])
        sys.exit(0)
    _frozen_logging()
    main()
