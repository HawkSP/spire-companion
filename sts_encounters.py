"""Real enemy data (HP, attacks, buffs, status cards) for every act, from the decompiled game.

Approximation: each monster cycles through its moves in declaration order (the real
game uses a state machine with some random branches). HP and damage numbers are the
non-ascension values straight from the code.

    python sts_encounters.py      # rebuild data/encounters.json and print a summary
"""
import json
import re
import sys
from pathlib import Path

import sts_gamedata as G
import sts_home

CACHE = sts_home.DATA / "encounters.json"
NS = G.NS


ASC = 0                     # ascension level used while parsing (set by build)
ASC_LEVELS = {"SwarmingElites": 1, "WearyTraveler": 2, "Poverty": 3, "TightBelt": 4, "AscendersBane": 5,
              "Inflation": 6, "Scarcity": 7, "ToughEnemies": 8, "DeadlyEnemies": 9, "DoubleBoss": 10}


def _ascension_normal(expr):
    """Value of GetValueIfAscension(level, ascended, normal) at the current ASC."""
    m = re.search(r"GetValueIfAscension\(\s*AscensionLevel\.(\w+)\s*,\s*(-?\d+)m?\s*,\s*(-?\d+)m?\s*\)", expr)
    if not m:
        return None
    on = ASC >= ASC_LEVELS.get(m.group(1), 99)
    return int(m.group(2) if on else m.group(3))


def asc_key(asc):
    """Monster stats only change at A8 (HP) and A9 (damage)."""
    return "9" if asc >= 9 else "8" if asc >= 8 else "0"


def _consts(src):
    """property/const name -> int (non-ascension value)."""
    out = {}
    for m in re.finditer(r"(?:int|decimal)\s+(\w+)\s*(?:=>|=)\s*([^;]+);", src):
        name, expr = m.groups()
        v = _ascension_normal(expr)
        if v is None:
            n = re.fullmatch(r"\s*(-?\d+)m?\s*", expr)
            v = int(n.group(1)) if n else None
        if v is not None:
            out[name] = v
    return out


def _val(expr, consts):
    expr = expr.strip()
    if re.fullmatch(r"-?\d+m?", expr):
        return int(expr.rstrip("m"))
    v = _ascension_normal(expr)
    if v is not None:
        return v
    name = re.sub(r"^(base\.|this\.)", "", expr)
    return consts.get(name, 0)


def _args(s, start):
    """Text inside the parentheses that open at s[start]."""
    depth, i = 0, start
    while i < len(s):
        if s[i] == "(":
            depth += 1
        elif s[i] == ")":
            depth -= 1
            if depth == 0:
                return s[start + 1:i]
        i += 1
    return s[start + 1:]


def _split(s):
    out, depth, cur = [], 0, ""
    for ch in s:
        if ch in "(<[":
            depth += 1
        elif ch in ")>]":
            depth -= 1
        if ch == "," and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    return out + [cur]


def _method(src, name):
    m = re.search(r"(?:async\s+)?Task\s+" + re.escape(name) + r"\s*\([^)]*\)\s*\{", src)
    if not m:
        return ""
    i, depth = m.end() - 1, 0
    for j in range(i, len(src)):
        if src[j] == "{":
            depth += 1
        elif src[j] == "}":
            depth -= 1
            if depth == 0:
                return src[i:j]
    return src[i:]


def parse_monster(src):
    consts = _consts(src)
    hp = None
    m = re.search(r"MinInitialHp\s*=>\s*([^;]+);", src)
    if m:
        hp = _val(m.group(1), consts)
    moves = []
    for m in re.finditer(r"new MoveState\(", src):
        a = _split(_args(src, m.end() - 1))
        if len(a) < 2:
            continue
        mid, method = a[0].strip().strip('"'), a[1].strip()
        dmg, hits, kinds = 0, 0, []
        for intent in a[2:]:
            intent = intent.strip()
            im = re.match(r"new (\w+)Intent\((.*)\)$", intent, re.S)
            if not im:
                continue
            kind, ia = im.group(1), _split(im.group(2)) if im.group(2).strip() else []
            kinds.append(kind)
            if kind == "SingleAttack" and ia:
                dmg, hits = _val(ia[0], consts), 1
            elif kind == "MultiAttack" and len(ia) >= 2:
                dmg, hits = _val(ia[0], consts), _val(ia[1], consts)
            elif kind == "DeathBlow" and ia:
                dmg, hits = _val(ia[0], consts), 1
        body = _method(src, method)
        strength = 0
        for sm in re.finditer(r"PowerCmd\.Apply<StrengthPower>\(([^;]*)\);", body):
            sa = _split(sm.group(1))
            if len(sa) >= 3 and ("base.Creature" in sa[1] or "Creature" == sa[1].strip()):
                strength += _val(sa[2], consts)
        block = 0
        for bm in re.finditer(r"CreatureCmd\.GainBlock\(([^;]*)\);", body):
            ba = _split(bm.group(1))
            if len(ba) >= 2:
                block += _val(ba[1], consts)
        debuffs = sorted(set(re.findall(r"PowerCmd\.Apply<(Weak|Vulnerable|Frail)Power>", body)))
        statuses = re.findall(r"<(Dazed|Slimed|Burn|Wound|Void|Infection|Toxic|Soot|Debris|Wither)>", body)
        moves.append({"id": mid, "dmg": dmg, "hits": hits, "strength": strength, "block": block,
                      "debuffs": debuffs, "statuses": statuses, "intents": kinds})
    return {"hp": hp, "moves": moves}


def encounter_monsters(src):
    body = re.search(r"GenerateMonsters\(\)\s*\{(.*?)\n\t\}", src, re.S)
    body = body.group(1) if body else ""
    names = []
    for m in re.finditer(r"([\w.<>()]+?)\.ToMutable\(\)", body):
        expr = m.group(1)
        mm = re.search(r"Monster<(\w+)>", expr)
        if mm:
            names.append(mm.group(1))
            continue
        var = expr.split(".")[-1]
        am = re.search(re.escape(var) + r"\s*=\s*([^;]+);", body)
        mm = re.search(r"Monster<(\w+)>", am.group(1)) if am else None
        if mm:
            names.append(mm.group(1))
    if not names:
        names = re.findall(r"Monster<(\w+)>", body)[:1]
    return names


def build(src_dir: Path, log=print):
    global ASC
    mdir, edir, adir = (src_dir / f"{NS}.{d}" for d in ("Monsters", "Encounters", "Acts"))
    by_asc = {}
    srcs = {f.stem: f.read_text(encoding="utf-8", errors="replace") for f in mdir.glob("*.cs")}
    for key, lvl in (("0", 0), ("8", 8), ("9", 9)):
        ASC = lvl
        by_asc[key] = {n: parse_monster(src) for n, src in srcs.items()}
    ASC = 0
    monsters = by_asc["0"]
    acts = {}
    for f in adir.glob("*.cs"):
        s = f.read_text(encoding="utf-8", errors="replace")
        idx = re.search(r"Index\s*=>\s*(-?\d+)", s)
        if not idx or int(idx.group(1)) < 0:
            continue
        encs = sorted(set(re.findall(r"Encounter<(\w+)>", s)))
        acts[f.stem] = {"index": int(idx.group(1)), "encounters": encs}
    encounters = {}
    for f in edir.glob("*.cs"):
        s = f.read_text(encoding="utf-8", errors="replace")
        rt = re.search(r"RoomType\s*=>\s*RoomType\.(\w+)", s)
        kind = "boss" if f.stem.endswith("Boss") else "elite" if f.stem.endswith("Elite") else \
            "weak" if f.stem.endswith("Weak") else (rt.group(1).lower() if rt else "monster")
        mons = [m for m in encounter_monsters(s) if m in monsters and monsters[m]["hp"]]
        if mons:
            encounters[f.stem] = {"kind": "normal" if kind == "monster" else kind, "monsters": mons}
    data = {"format": 2, "monsters": monsters, "by_asc": by_asc, "encounters": encounters, "acts": acts}
    CACHE.parent.mkdir(exist_ok=True)
    CACHE.write_text(json.dumps(data, indent=1), encoding="utf-8")
    log(f"Encounters: {len(encounters)} fights, {len(monsters)} monsters, {len(acts)} acts")
    return data


def load(log=print):
    gd = G.load(log)
    try:
        data = json.loads(CACHE.read_text(encoding="utf-8"))
        if data.get("assembly_hash") == gd.get("assembly_hash") and data.get("format") == 2:
            return data
    except (OSError, ValueError):
        pass
    game = G.find_game_dir()
    src = G.decompile(game, G.game_version(game))
    data = build(src, log)
    data["assembly_hash"] = gd.get("assembly_hash")
    CACHE.write_text(json.dumps(data, indent=1), encoding="utf-8")
    return data


def act_fights(data, act_index, kinds=("weak", "normal", "elite", "boss"), asc=0):
    """[(name, kind, [monster dicts])] for one act (both act-1 variants merged) at an ascension level."""
    mons = data.get("by_asc", {}).get(asc_key(asc), data["monsters"])
    out = []
    names = set()
    for a in data["acts"].values():
        if a["index"] == act_index:
            names |= set(a["encounters"])
    for n in sorted(names):
        e = data["encounters"].get(n)
        if e and e["kind"] in kinds:
            out.append((n, e["kind"], [dict(mons[m], name=m) for m in e["monsters"]]))
    return out


if __name__ == "__main__":
    d = load()
    asc = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    for i in range(3):
        print(f"--- Act {i + 1} (ascension {asc})")
        for n, k, ms in act_fights(d, i, asc=asc):
            desc = ", ".join(f"{m['name']} {m['hp']}hp " + "/".join(
                f"{mv['dmg']}x{mv['hits']}" if mv['hits'] > 1 else str(mv['dmg']) for mv in m["moves"]) for m in ms)
            print(f"{k:6} {n:28} {desc}")
