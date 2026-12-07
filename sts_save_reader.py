"""Slay the Spire 2 save file -> readable run summary (JSON + text).

Reads the game's current_run.save (plain JSON) without modifying it.

Usage:
    python sts_save_reader.py                  # finds your current run automatically, prints the text
    python sts_save_reader.py path/to/current_run.save -o out_dir
"""
from __future__ import annotations

import argparse
import json
import os
import textwrap
import time
from collections import Counter
from pathlib import Path

MAP_SYMBOLS = {
    "monster": "M", "elite": "E", "rest_site": "R", "unknown": "?",
    "shop": "$", "treasure": "T", "ancient": "A", "boss": "B",
}
TYPE_NAMES = {"monster": "enemy", "rest_site": "rest", "shop": "merchant"}


def find_current_save() -> Path | None:
    """Newest current_run.save: your chosen save folder first, then the usual places (see sts_paths.py)."""
    import sts_paths
    return sts_paths.find_current_save()


def load_save(path: Path) -> dict:
    # The game may be mid-write; retry briefly on a partial file.
    for attempt in range(5):
        try:
            return json.loads(Path(path).read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            if attempt == 4:
                raise
            time.sleep(0.3)


def pretty(id_: str) -> str:
    """'CARD.STRIKE_DEFECT' -> 'Strike Defect'; 'ENCOUNTER.X_BOSS' -> 'X'."""
    name = id_.split(".", 1)[-1]
    if id_.startswith("ENCOUNTER."):
        for suffix in ("_BOSS", "_ELITE"):
            name = name.removesuffix(suffix)
    return name.replace("_", " ").title()


_GD = False


def gamedata():
    """Card/relic/potion data from the installed game (None if unavailable)."""
    global _GD
    if _GD is False:
        try:
            import sts_gamedata
            _GD = sts_gamedata.load(log=lambda *a: None)
        except Exception:
            _GD = None
    return _GD


def lookup(kind: str, id_: str) -> dict | None:
    gd = gamedata()
    return gd[kind].get(id_) if gd else None


def model_info(kind: str, id_: str) -> dict:
    """{'name', 'description'} for a relic / potion id."""
    m = lookup(kind, id_)
    if not m:
        return {"id": id_, "name": pretty(id_), "description": None}
    import sts_gamedata as G
    return {"id": id_, "name": m["name"], "description": G.describe(m),
            **({"rarity": m["rarity"]} if m.get("rarity") else {})}


def card_info(c: dict) -> dict:
    lvl = c.get("current_upgrade_level", 0)
    d = {"name": card_name(c), "id": c["id"], "upgrades": lvl,
         "enchantment": c.get("enchantment"), "floor_added": c.get("floor_added_to_deck")}
    m = lookup("cards", c["id"])
    if m:
        import sts_gamedata as G
        d.update({"cost": G.card_cost(m, lvl), "type": m["type"], "rarity": m["rarity"],
                  "keywords": G.card_keywords(m, lvl), "description": G.card_text(m, lvl)})
        if m.get("star_cost") is not None:
            d["star_cost"] = m["star_cost"]
        e = c.get("enchantment")
        if e:
            em = lookup("enchantments", e["id"])
            if em:
                d["enchantment_description"] = G.format_text(em["text"], {**em["vars"], "Amount": e.get("amount")})
    return d


def card_name(c: dict) -> str:
    m = lookup("cards", c["id"])
    s = m["name"] if m else pretty(c["id"])
    lvl = c.get("current_upgrade_level", 0)
    if lvl:
        s += "+" if lvl == 1 else f"+{lvl}"
    if c.get("enchantment"):
        e = c["enchantment"]
        s += f" [{pretty(e['id'])}{' ' + str(e['amount']) if e.get('amount') not in (None, 1) else ''}]"
    return s


# --------------------------------------------------------------------------- #
# Map
# --------------------------------------------------------------------------- #
def parse_map(save: dict):
    """Current act's map as {(row, col): node} plus ids, or None if not stored."""
    act = save["acts"][save["current_act_index"]]
    sm = act.get("saved_map")
    if not sm:
        return None
    nodes = {}
    for p in sm["points"]:
        r, c = p["coord"]["row"], p["coord"]["col"]
        nodes[(r, c)] = {"row": r, "col": c, "type": p["type"],
                         "children": [(ch["row"], ch["col"]) for ch in p.get("children", [])]}
    for r in {k[0] for k in nodes}:
        for i, k in enumerate(sorted(k for k in nodes if k[0] == r)):
            nodes[k]["id"] = f"{r}-{i + 1}"
    start = sm["start"]
    start_children = [(ch["row"], ch["col"]) for ch in start.get("children", [])]
    visited = [(v["row"], v["col"]) for v in save.get("visited_map_coords", [])]
    return {
        "nodes": nodes,
        "height": max(k[0] for k in nodes),
        "width": sm.get("width", 7),
        "start_type": start["type"],
        "start_children": start_children,
        "visited": visited,
    }


def current_and_next(m):
    """Current coord (None = at start) and the coords you can move to."""
    on_map = [v for v in m["visited"] if v in m["nodes"]]
    if not on_map:
        return None, m["start_children"]
    cur = on_map[-1]
    nxt = m["nodes"][cur]["children"]
    return cur, nxt


def render_map(m) -> list[str]:
    """Grid drawing, boss at top. [X] = visited, <X> = you are here."""
    nodes, W = m["nodes"], m["width"]
    cur, _ = current_and_next(m)
    visited = set(m["visited"])
    lines = ["BOSS", ""]
    for r in range(m["height"], 0, -1):
        cells = ["   "] * W
        for (rr, c), n in nodes.items():
            if rr != r:
                continue
            s = MAP_SYMBOLS.get(n["type"], "?")
            cells[c] = f"<{s}>" if (rr, c) == cur else f"[{s}]" if (rr, c) in visited else f" {s} "
        lines.append(f"{r:>2} " + "".join(cells).rstrip())
        if r > 1:
            conn = [" "] * (W * 3)
            for (rr, c), n in nodes.items():
                if rr != r - 1:
                    continue
                for (cr, cc) in n["children"]:
                    d = cc - c
                    pos = c * 3 + 1 + d
                    ch = "|" if d == 0 else ("/" if d > 0 else "\\")
                    if 0 <= pos < len(conn):
                        conn[pos] = ch if conn[pos] in (" ", ch) else "X"
            lines.append("   " + "".join(conn).rstrip())
    lines.append("   " + "".join(f" {c} " for c in range(W)))
    lines.append("")
    here = " (you are here)" if cur is None else ""
    lines.append(f"START ({TYPE_NAMES.get(m['start_type'], m['start_type'])}){here}")
    return lines


# --------------------------------------------------------------------------- #
# Summary
# --------------------------------------------------------------------------- #
def summarize(save: dict, source: str = "") -> dict:
    act = save["acts"][save["current_act_index"]]
    rooms = act.get("rooms", {})
    m = parse_map(save)
    players = []
    for p in save["players"]:
        deck = p.get("deck", [])
        players.append({
            "character": pretty(p["character_id"]),
            "hp": p.get("current_hp"),
            "max_hp": p.get("max_hp"),
            "gold": p.get("gold"),
            "max_energy": p.get("max_energy"),
            "orb_slots": p.get("base_orb_slot_count"),
            "potion_slots": p.get("max_potion_slot_count"),
            "potions": [model_info("potions", x["id"]) for x in sorted(p.get("potions", []), key=lambda x: x.get("slot_index", 0))],
            "relics": [model_info("relics", r["id"]) for r in p.get("relics", [])],
            "deck_size": len(deck),
            "deck": [card_info(c) for c in deck],
            "stats": p.get("extra_fields", {}),
        })

    out = {
        "source": source,
        "ascension": save.get("ascension"),
        "act": save["current_act_index"] + 1,
        "act_name": pretty(act["id"]),
        "acts": [pretty(a["id"]) for a in save["acts"]],
        "boss": pretty(rooms["boss_id"]) if rooms.get("boss_id") else None,
        "second_boss": pretty(rooms["second_boss_id"]) if rooms.get("second_boss_id") else None,
        "seed": save.get("rng", {}).get("seed"),
        "run_time_minutes": round(save.get("run_time", 0) / 60),
        "players": players,
        "map": None,
    }
    hist = save.get("map_point_history", [])
    if hist and hist[-1]:
        last = hist[-1][-1]
        out["last_room"] = {"type": TYPE_NAMES.get(last.get("map_point_type"), last.get("map_point_type")),
                            "encounter": next((pretty(r["model_id"]) for r in last.get("rooms", []) if r.get("model_id")), None)}
    if m:
        cur, nxt = current_and_next(m)
        rows = []
        for r in range(1, m["height"] + 1):
            rows.append({"row": r, "nodes": [{
                "id": n["id"],
                "type": TYPE_NAMES.get(n["type"], n["type"]),
                "col": c,
                "next": [m["nodes"][ch]["id"] for ch in sorted(n["children"]) if ch in m["nodes"]] or ["BOSS"],
                "visited": (r, c) in m["visited"],
            } for (rr, c), n in sorted(m["nodes"].items()) if rr == r]})
        out["map"] = {
            "current": m["nodes"][cur]["id"] if cur else "START",
            "can_go_to": [f"{m['nodes'][k]['id']} {TYPE_NAMES.get(m['nodes'][k]['type'], m['nodes'][k]['type'])}"
                          for k in sorted(nxt) if k in m["nodes"]] or ["BOSS"],
            "notes": f"Row 1 is the act's first floor; row {m['height']} leads to the boss. "
                     "'next' lists the nodes in the row above that a node connects to. 'col' is the 0-6 map column.",
            "rows": rows,
        }
    return out


def to_text(save: dict, summary: dict | None = None) -> str:
    s = summary or summarize(save)
    L = []
    for i, p in enumerate(s["players"]):
        head = f"{p['character']}" + (f" (player {i + 1})" if len(s["players"]) > 1 else "")
        L.append(f"{head} - Ascension {s['ascension']} - Act {s['act']} ({s['act_name']}) - {s['run_time_minutes']} min")
        L.append(f"HP {p['hp']}/{p['max_hp']}   Gold {p['gold']}   Energy {p['max_energy']}   Orb slots {p['orb_slots']}")
        wrap = lambda t, ind="      ": textwrap.wrap(t, 110, subsequent_indent=ind)
        empty = max(0, (p["potion_slots"] or 0) - len(p["potions"]))
        L.append(f"Potions ({len(p['potions'])}/{p['potion_slots']}):" + ("" if p["potions"] else " none"))
        for x in p["potions"]:
            L += wrap(f"  - {x['name']}" + (f": {x['description']}" if x["description"] else ""))
        if p["potions"] and empty:
            L.append(f"  - ({empty} empty slot{'s' if empty > 1 else ''})")
        L.append(f"Relics ({len(p['relics'])}):")
        for r in p["relics"]:
            L += wrap(f"  - {r['name']}" + (f": {r['description']}" if r["description"] else ""))
        L.append(f"Deck ({p['deck_size']} cards):")
        groups = {}
        for c in p["deck"]:
            groups.setdefault(c["name"], []).append(c)
        order = {"Attack": 0, "Skill": 1, "Power": 2}
        for name, cs in sorted(groups.items(), key=lambda kv: (order.get(kv[1][0].get("type"), 3), kv[0])):
            c = cs[0]
            n = f"{name} x{len(cs)}" if len(cs) > 1 else name
            if c.get("description") is None:
                L.append(f"  - {n}")
                continue
            cost = "-" if c["cost"] is None else c["cost"]
            if c.get("star_cost") is not None:
                cost = f"{cost}+{c['star_cost']}*"
            kw = f" [{', '.join(c['keywords'])}]" if c["keywords"] else ""
            ench = f" Enchantment: {c['enchantment_description']}" if c.get("enchantment_description") else ""
            L += wrap(f"  - {n} ({cost}, {c['type'].lower()}){kw}: {c['description']}{ench}")
        L.append("")
    boss = s["boss"] + (f" + {s['second_boss']}" if s.get("second_boss") else "") if s["boss"] else "unknown"
    L.append(f"Act boss: {boss}")
    if s.get("last_room"):
        lr = s["last_room"]
        L.append(f"Last room: {lr['type']}" + (f" ({lr['encounter']})" if lr["encounter"] else ""))
    m = parse_map(save)
    if m:
        L.append(f"Position: {s['map']['current']}   Can go to: {', '.join(s['map']['can_go_to'])}")
        L.append("")
        L += render_map(m)
        L.append("")
        L.append("Legend: M=enemy, E=elite, R=rest, ?=unknown, $=merchant, T=treasure, "
                 "[X]=visited, <X>=you are here")
        L.append("")
        L.append(f"Paths (row-index; row 1 reachable from start, row {m['height']} leads to boss):")
        types = {n["id"]: n["type"] for row in s["map"]["rows"] for n in row["nodes"]}
        for row in s["map"]["rows"]:
            for n in row["nodes"]:
                nxt = ", ".join(f"{x} {types[x]}" if x in types else x for x in n["next"])
                L.append(f"  {n['id']:<5} {n['type']:<9} -> {nxt}")
    else:
        L.append("(This save has no map for the current act.)")
    return "\n".join(L) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("save", nargs="?", help="path to current_run.save (default: find it automatically)")
    ap.add_argument("-o", "--out-dir", help="write run.txt and run.json here instead of printing")
    args = ap.parse_args()
    path = Path(args.save) if args.save else find_current_save()
    if not path or not path.exists():
        raise SystemExit("No current run found. Start or continue a run in Slay the Spire 2 first.")
    save = load_save(path)
    summary = summarize(save, path.name)
    text = to_text(save, summary)
    if args.out_dir:
        od = Path(args.out_dir)
        od.mkdir(parents=True, exist_ok=True)
        (od / "run.txt").write_text(text, encoding="utf-8")
        (od / "run.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print(f"Wrote {od / 'run.txt'} and {od / 'run.json'}")
    else:
        print(text)


if __name__ == "__main__":
    main()
