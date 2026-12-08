"""The link between Spire Companion and its in-game mod (mod/ in this repo).

While the app runs it writes link.json with its port and a random token to %LOCALAPPDATA%\\SpireCompanion (the same
place for the .exe and for a source checkout), plus a copy in the installed mod's own folder
(<game>/mods/SpireCompanion/spire-companion.link), which the game can always read, even on PCs where something stops
it reading AppData. The mod reads one of them, then calls
/api/link/... with the token in an X-Spire-Link header. Without the token those endpoints refuse, so another program
or a web page can't drive them. The token is new every launch and the file is removed on exit.

The mod sends what it sees in the game (the cards offered, your deck, relics, HP, gold). merge_live() lays that over
the last save file, which still supplies everything the mod doesn't send (act, ascension, map, card enchantments...).
"""
import copy
import hmac
import json
import os
import secrets
import time
from pathlib import Path

import sts_home

TOKEN = secrets.token_urlsafe(24)
HEADER = "X-Spire-Link"
SEEN = {"time": None, "mod": None, "game": None}         # the last call from the mod


def link_file():
    if os.environ.get("STS2_LINK_FILE"):
        return Path(os.environ["STS2_LINK_FILE"])
    base = os.environ.get("LOCALAPPDATA")
    return (Path(base) / "SpireCompanion" if base else sts_home.DATA) / "link.json"


MOD_LINK = "spire-companion.link"                         # in the mod's folder (not .json: the game reads those as mods)


def link_files():
    """Where the link goes: AppData, plus the installed mod's folder (only a real install, never in tests)."""
    out = [link_file()]
    if not os.environ.get("STS2_LINK_FILE"):
        try:
            import sts_mod
            d = sts_mod.target()
            if d and (d / sts_mod.FILES[0]).is_file():
                out.append(d / MOD_LINK)
        except Exception:
            pass
    return out


def publish(port):
    """Tell the mod where this app is. Not in demo mode, so a demo window never takes the link from the real app."""
    if os.environ.get("STS2_DEMO") == "1" and not os.environ.get("STS2_LINK_FILE"):
        return None
    text = json.dumps({"port": port, "token": TOKEN, "pid": os.getpid(), "app": sts_home.VERSION, "time": time.time()})
    written = None
    for f in link_files():
        try:
            f.parent.mkdir(parents=True, exist_ok=True)
            tmp = f.with_name(f.name + ".tmp")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, f)
            written = written or f
        except OSError as e:
            print(f"couldn't write the mod link to {f}: {e}")
    return written


def withdraw():
    """Remove the link files if they are still ours (a newer copy of the app may have replaced them)."""
    for f in link_files():
        try:
            if json.loads(f.read_text(encoding="utf-8")).get("token") == TOKEN:
                f.unlink()
        except Exception:
            pass


def authorised(headers):
    return hmac.compare_digest((headers.get(HEADER) or "").encode(), TOKEN.encode())


def seen(body):
    SEEN.update(time=time.time(), mod=str(body.get("mod") or "")[:20] or None, game=str(body.get("game") or "")[:20] or None)


def status():
    t = SEEN["time"]
    return {"connected": bool(t and time.time() - t < 600), "last": t, "mod": SEEN["mod"], "game": SEEN["game"]}


# ---------- what the mod sends ----------
def clean_cards(items, limit):
    out = []
    for c in (items or [])[:limit]:
        cid = str(c.get("id") or "")
        if cid.startswith("CARD.") and len(cid) < 80:
            out.append({"id": cid, "upg": max(0, min(int(c.get("upg") or 0), 99))})
    return out


SHOP_KINDS = ("card", "relic", "potion")


def clean_shop(items):
    out = []
    for x in (items or [])[:24]:
        kind, iid = str(x.get("kind") or ""), str(x.get("id") or "")
        price = x.get("price")
        if kind in SHOP_KINDS and iid.startswith(kind.upper() + ".") and len(iid) < 80 and isinstance(price, (int, float)) \
                and 0 <= price < 10000:
            out.append({"kind": kind, "id": iid, "price": int(price), "upg": bool(x.get("upg"))})
    return out


def clean_live(live):
    """Only the fields we use, checked (it's still input from outside)."""
    live = live or {}
    out = {"deck": clean_cards(live.get("deck"), 200),
           "relics": [str(r) for r in (live.get("relics") or [])[:60] if str(r).startswith("RELIC.") and len(str(r)) < 80]}
    ch = str(live.get("character") or "")
    if ch.startswith("CHARACTER.") and len(ch) < 60:
        out["character"] = ch
    for k in ("hp", "max_hp", "gold"):
        if isinstance(live.get(k), (int, float)) and 0 <= live[k] < 100000:
            out[k] = int(live[k])
    return out


def merge_live(save, live):
    """The save with the mod's live deck, relics, HP and gold. Cards that are in both keep the save's details
    (enchantments, floor added); new ones are added plainly; ones no longer in the deck are dropped."""
    if not live:
        return save
    sv = dict(save)
    sv["players"] = list(save["players"])
    p = copy.deepcopy(save["players"][0])
    if live.get("deck"):
        pool = list(p.get("deck") or [])
        deck = []
        for c in live["deck"]:
            lvl = c["upg"]
            hit = next((x for x in pool if x.get("id") == c["id"] and (x.get("current_upgrade_level") or 0) == lvl), None) \
                or next((x for x in pool if x.get("id") == c["id"]), None)
            if hit is not None:
                pool.remove(hit)
                hit = dict(hit)
            else:
                hit = {"id": c["id"], "floor_added_to_deck": 0}
            if lvl:
                hit["current_upgrade_level"] = lvl
            else:
                hit.pop("current_upgrade_level", None)
            deck.append(hit)
        p["deck"] = deck
    if live.get("relics"):
        pool = list(p.get("relics") or [])
        rel = []
        for rid in live["relics"]:
            hit = next((x for x in pool if x.get("id") == rid), None)
            if hit is not None:
                pool.remove(hit)
            rel.append(hit or {"id": rid, "floor_added_to_deck": 0})
        p["relics"] = rel
    for k, sk in (("hp", "current_hp"), ("max_hp", "max_hp"), ("gold", "gold"), ("character", "character_id")):
        if k in live:
            p[sk] = live[k]
    sv["players"][0] = p
    return sv
