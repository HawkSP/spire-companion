"""Card / relic / potion data extracted from YOUR installed Slay the Spire 2.

- Text comes from the game's localization files inside SlayTheSpire2.pck.
- Numbers, costs, rarities, keywords and upgrades come from the game code
  (sts2.dll), decompiled with ILSpy (`dotnet tool install -g ilspycmd`).

The result is cached in data/gamedata.json together with the game version.
When Steam updates the game, the next run rebuilds it automatically.

    python sts_gamedata.py            # build/refresh the cache and print a summary
    python sts_gamedata.py hyperbeam  # look up cards/relics/potions by name
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "tools"))
from pck import Pck  # noqa: E402

import sts_home  # noqa: E402

CACHE = sts_home.DATA / "gamedata.json"
WORK = sts_home.DATA / "decompiled"           # the decompiled game code (rebuilt after each game update)
NS = "MegaCrit.Sts2.Core.Models"


# --------------------------------------------------------------------------- #
# Locate the game
# --------------------------------------------------------------------------- #
def find_game_dir() -> Path | None:
    """The installed game: your chosen folder first, then every Steam library (see sts_paths.py)."""
    import sts_paths
    return sts_paths.find_game_dir()


def game_version(game: Path) -> dict:
    return json.loads((game / "release_info.json").read_text())


def find_ilspy() -> str | None:
    """The decompiler: the one bundled with the .exe (or built into build/decompiler), else ilspycmd."""
    for p in (sts_home.APP / "decompiler" / "sts-decompile.exe", HERE / "build" / "decompiler" / "sts-decompile.exe"):
        if p.exists():
            return str(p)
    p = shutil.which("ilspycmd")
    if p:
        return p
    for name in ("ilspycmd.exe", "ilspycmd"):
        p = Path.home() / ".dotnet" / "tools" / name
        if p.exists():
            return str(p)
    return None


# --------------------------------------------------------------------------- #
# Text formatting (the game's SmartFormat-style placeholders)
# --------------------------------------------------------------------------- #
def _num(v):
    if v is None:
        return "X"
    return str(int(v)) if float(v).is_integer() else f"{v:g}"


def _split_top(s: str, sep: str) -> list[str]:
    out, depth, cur = [], 0, ""
    for ch in s:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        if ch == sep and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    return out + [cur]


def _placeholder(body: str, vars_: dict, upgraded: bool) -> str:
    name, _, fmt = body.partition(":")
    icons = {"singleStarIcon": "Star", "singleEnergyIcon": "Energy"}
    if name in icons and not fmt:
        return icons[name]
    if name == "InCombat" or (name not in vars_ and name != "IfUpgraded" and "|" in fmt
                              and not fmt.startswith(("plural", "show", "choose", "cond"))):
        # combat-only extra text: we are outside combat, so take the "else" branch
        return format_text(_split_top(fmt, "|")[-1], vars_, upgraded)
    if name == "IfUpgraded":
        v = 1 if upgraded else 0
    elif name.startswith("Calculated") and vars_.get(name) is None:
        v = vars_.get("CalculationBase")  # combat-dependent; show the base value
    else:
        v = vars_.get(name)
    if not fmt or fmt.startswith(("diff", "inverseDiff", "abs")):
        if fmt.startswith("abs") and v is not None:
            v = abs(v)
        return _num(v)
    kind, _, arg = fmt.partition(":")
    if kind.startswith("energyIcons"):
        m = re.match(r"energyIcons\((\d*)\)", kind)
        return " Energy" if m and m.group(1) else f"{_num(v)} Energy"
    if kind.startswith("starIcons"):
        return f"{_num(v)} Stars"
    if kind == "plural":
        opts = _split_top(arg, "|")
        pick = opts[0] if v == 1 else opts[-1]
        pick = re.sub(r"\{(:[^{}]*)?\}", _num(v), pick)
        return format_text(pick, vars_, upgraded)
    if kind == "show":
        opts = _split_top(arg, "|")
        return format_text(opts[0] if v else (opts[1] if len(opts) > 1 else ""), vars_, upgraded)
    if kind.startswith("choose"):
        opts = _split_top(arg, "|")
        return format_text(opts[-1], vars_, upgraded)
    if kind.startswith("cond"):
        m = re.match(r"<0\?(.*)", arg)
        opts = _split_top(m.group(1) if m else arg, "|")
        return format_text(opts[0] if (v or 0) < 0 else opts[-1], vars_, upgraded)
    if kind.startswith("percent"):
        return f"{_num(v)}%"
    return _num(v)


def format_text(s: str, vars_: dict, upgraded: bool = False) -> str:
    """Fill {Var:format} placeholders and strip [gold]..[/gold] style tags."""
    out, i = "", 0
    while i < len(s):
        if s[i] == "{":
            depth, j = 0, i
            while j < len(s):
                depth += {"{": 1, "}": -1}.get(s[j], 0)
                if depth == 0:
                    break
                j += 1
            out += _placeholder(s[i + 1:j], vars_, upgraded)
            i = j + 1
        else:
            out += s[i]
            i += 1
    out = re.sub(r"\[/?[a-zA-Z_]+(=[^\]]*)?\]", "", out)
    return re.sub(r"[ \t]+", " ", out).replace("\n", " ").strip()


# --------------------------------------------------------------------------- #
# Code parsing
# --------------------------------------------------------------------------- #
def snake(name: str) -> str:
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "_", name)
    return s.upper()


def var_names(src_dir: Path) -> tuple[dict, dict]:
    """defaultName per Var class, and DynamicVarSet property -> key."""
    vdir = src_dir / "MegaCrit.Sts2.Core.Localization.DynamicVars"
    defaults = {}
    for f in vdir.glob("*.cs"):
        m = re.search(r'defaultName = "(\w+)"', f.read_text(encoding="utf-8"))
        if m:
            defaults[f.stem] = m.group(1)
    props = dict(re.findall(r'public \S+ (\w+) => \([^)]*\)_vars\["(\w+)"\]',
                            (vdir / "DynamicVarSet.cs").read_text(encoding="utf-8")))
    return defaults, props


def parse_vars(src: str, defaults: dict) -> dict:
    m = re.search(r"CanonicalVars\s*=>(.*?);\s*\n", src, re.S)
    if not m:
        return {}
    out = {}
    for vm in re.finditer(r"new (\w+)(?:<(\w+)>)?\(([^()]*)\)", m.group(1)):
        cls, generic, args = vm.groups()
        if not cls.endswith("Var"):
            continue
        a = [x.strip() for x in args.split(",")] if args.strip() else []
        name = None
        if a and a[0].startswith('"'):
            name = a.pop(0).strip('"')
        elif cls == "PowerVar" and generic:
            name = generic
        else:
            name = defaults.get(cls, cls.removesuffix("Var"))
        num = next((x for x in a if re.fullmatch(r"-?[\d.]+m?", x)), None)
        out[name] = float(num.rstrip("m")) if num else None
    return out


def method_body(src: str, sig: str) -> str:
    i = src.find(sig)
    if i < 0:
        return ""
    j = src.find("{", i)
    depth, k = 0, j
    while k < len(src):
        depth += {"{": 1, "}": -1}.get(src[k], 0)
        if depth == 0:
            break
        k += 1
    return src[j + 1:k]


def parse_upgrade(src: str, props: dict) -> dict:
    body = method_body(src, "void OnUpgrade()")
    up = {"vars": {}, "cost": 0, "add": [], "remove": []}
    for prop, key, amt in re.findall(r'DynamicVars(?:\.(\w+)|\["(\w+)"\])\.UpgradeValueBy\((-?[\d.]+)m?\)', body):
        k = key or props.get(prop, prop)
        up["vars"][k] = up["vars"].get(k, 0) + float(amt)
    for amt in re.findall(r"EnergyCost\.UpgradeBy\((-?\d+)\)", body):
        up["cost"] += int(amt)
    up["add"] = re.findall(r"AddKeyword\(CardKeyword\.(\w+)\)", body)
    up["remove"] = re.findall(r"RemoveKeyword\(CardKeyword\.(\w+)\)", body)
    return up


def refs(src: str) -> list[str]:
    """Game types a model touches: powers, orbs, generated cards, commands."""
    r = set(re.findall(r"<(\w+(?:Power|Orb))>", src))
    r |= {f"Card:{c}" for c in re.findall(r"ModelDb\.Card<(\w+)>", src)}
    r |= {f"{a}.{b}" for a, b in re.findall(r"\b(\w+Cmd)\.(\w+)", src)}
    return sorted(r)


# --------------------------------------------------------------------------- #
# Build
# --------------------------------------------------------------------------- #
def decompile(game: Path, ver: dict) -> Path:
    out = WORK / f"decompiled_{ver.get('main_assembly_hash', ver['version'])}"
    if (out / f"{NS}.Cards").exists():
        return out
    ilspy = find_ilspy()
    if not ilspy:
        raise RuntimeError("ILSpy not found. Install it with:  dotnet tool install -g ilspycmd --version 9.1.0.7988")
    out.mkdir(parents=True, exist_ok=True)
    dll = game / "data_sts2_windows_x86_64" / "sts2.dll"
    subprocess.run([ilspy, "-p", "-o", str(out), str(dll)], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for old in WORK.glob("decompiled_*"):  # keep only the current version
        if old != out:
            shutil.rmtree(old, ignore_errors=True)
    return out


def build(game: Path, log=print) -> dict:
    ver = game_version(game)
    log(f"Building game data for Slay the Spire 2 {ver['version']} (decompiling, ~30s)...")
    src_dir = decompile(game, ver)
    pck = Pck(game / "SlayTheSpire2.pck")
    loc = {n: json.loads(pck.read(f"localization/eng/{n}.json"))
           for n in ("cards", "relics", "potions", "enchantments", "card_keywords")}
    defaults, props = var_names(src_dir)

    # which character pool each card belongs to
    pool_of = {}
    for f in (src_dir / f"{NS}.CardPools").glob("*CardPool.cs"):
        pool = f.stem.removesuffix("CardPool").lower()
        for c in re.findall(r"ModelDb\.Card<(\w+)>", f.read_text(encoding="utf-8")):
            pool_of.setdefault(c, pool)

    cards = {}
    for f in sorted((src_dir / f"{NS}.Cards").glob("*.cs")):
        src = f.read_text(encoding="utf-8")
        m = re.search(r":\s*base\((-?\d+),\s*CardType\.(\w+),\s*CardRarity\.(\w+),\s*TargetType\.(\w+)\)", src)
        if not m:
            continue
        key = snake(f.stem)
        if f"{key}.title" not in loc["cards"]:
            continue
        cost = int(m.group(1))
        kw = re.search(r"CanonicalKeywords\s*=>(.*?);\s*\n", src, re.S)
        star = re.search(r"CanonicalStarCost\s*=>\s*(-?\d+)", src)
        maxup = re.search(r"MaxUpgradeLevel\s*=>\s*(\d+)", src)
        cards[f"CARD.{key}"] = {
            "name": loc["cards"][f"{key}.title"],
            "class": f.stem,
            "pool": pool_of.get(f.stem, "other"),
            "type": m.group(2), "rarity": m.group(3), "target": m.group(4),
            "cost": "X" if "HasEnergyCostX => true" in src else (None if cost < 0 else cost),
            "star_cost": "X" if "HasStarCostX => true" in src else (int(star.group(1)) if star else None),
            "keywords": re.findall(r"CardKeyword\.(\w+)", kw.group(1)) if kw else [],
            "vars": parse_vars(src, defaults),
            "upgrade": parse_upgrade(src, props),
            "max_upgrades": int(maxup.group(1)) if maxup else 1,
            "text": loc["cards"].get(f"{key}.description", ""),
            "refs": refs(method_body(src, "OnPlay(") + method_body(src, "AfterCardPlayed") + src),
        }

    def simple(folder, locd, extra):
        out = {}
        for f in sorted((src_dir / f"{NS}.{folder}").glob("*.cs")):
            src = f.read_text(encoding="utf-8")
            key = snake(f.stem)
            if f"{key}.title" not in locd:
                continue
            d = {"name": locd[f"{key}.title"], "class": f.stem,
                 "vars": parse_vars(src, defaults),
                 "text": locd.get(f"{key}.description", ""), "refs": refs(src)}
            for field, pat in extra.items():
                mm = re.search(pat, src)
                d[field] = mm.group(1) if mm else None
            out[key] = d
        return out

    relics = {f"RELIC.{k}": v for k, v in simple("Relics", loc["relics"], {"rarity": r"RelicRarity\.(\w+)"}).items()}
    potions = {f"POTION.{k}": v for k, v in simple("Potions", loc["potions"], {
        "rarity": r"PotionRarity\.(\w+)", "usage": r"PotionUsage\.(\w+)"}).items()}
    enchants = {f"ENCHANTMENT.{k}": v for k, v in simple("Enchantments", loc["enchantments"], {}).items()}
    keywords = {k.split(".")[0]: format_text(v, {}) for k, v in loc["card_keywords"].items() if k.endswith(".description")}

    data = {"version": ver["version"], "assembly_hash": ver.get("main_assembly_hash"),
            "cards": cards, "relics": relics, "potions": potions,
            "enchantments": enchants, "keywords": keywords}
    CACHE.parent.mkdir(exist_ok=True)
    CACHE.write_text(json.dumps(data, indent=1), encoding="utf-8")
    log(f"Game data ready: {len(cards)} cards, {len(relics)} relics, {len(potions)} potions.")
    return data


_loaded = None


def load(log=print) -> dict | None:
    """Cached game data, rebuilt automatically if the game version changed."""
    global _loaded
    game = find_game_dir()
    cached = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else None
    if game:
        ver = game_version(game)
        if not cached or cached.get("assembly_hash") != ver.get("main_assembly_hash") or cached.get("version") != ver["version"]:
            try:
                previous = cached
                cached = build(game, log)
                try:                          # remember what this game update changed (see sts_patch.py)
                    import sts_patch
                    sts_patch.record(previous, cached)
                except Exception as e:
                    log(f"Couldn't compare with the previous game data ({e}).")
            except Exception as e:  # e.g. ILSpy missing: keep using the old data
                log(f"Could not rebuild game data ({e}).")
                if cached:
                    log(f"Using cached data from {cached['version']}; it may be out of date.")
                    cached["stale"] = True
    _loaded = cached
    return cached


# --------------------------------------------------------------------------- #
# Lookups used by the save reader / guide
# --------------------------------------------------------------------------- #
def card_vars(card: dict, level: int = 0) -> dict:
    v = dict(card["vars"])
    for _ in range(min(level, 99)):
        for k, d in card["upgrade"]["vars"].items():
            if v.get(k) is not None:
                v[k] += d
    return v


def card_cost(card: dict, level: int = 0):
    c = card["cost"]
    if isinstance(c, int) and level:
        c = max(0, c + card["upgrade"]["cost"] * min(level, 1))
    return c


def card_keywords(card: dict, level: int = 0) -> list[str]:
    kws = list(card["keywords"])
    if level:
        kws = [k for k in kws if k not in card["upgrade"]["remove"]] + card["upgrade"]["add"]
    return kws


def card_text(card: dict, level: int = 0) -> str:
    return format_text(card["text"], card_vars(card, level), upgraded=level > 0)


def describe_card(card: dict, level: int = 0) -> str:
    cost = card_cost(card, level)
    cost_s = "unplayable" if cost is None else f"{cost} energy"
    if card.get("star_cost") is not None:
        cost_s += f" + {card['star_cost']} stars"
    kws = card_keywords(card, level)
    kw = f" [{', '.join(kws)}]" if kws else ""
    return f"({cost_s}, {card['rarity'].lower()} {card['type'].lower()}){kw} {card_text(card, level)}"


def describe(model: dict) -> str:
    return format_text(model["text"], model["vars"])


def main():
    data = load()
    if not data:
        sys.exit("Slay the Spire 2 not found and no cached data.")
    if len(sys.argv) > 1:
        q = " ".join(sys.argv[1:]).lower()
        for kind in ("cards", "relics", "potions", "enchantments"):
            for k, v in data[kind].items():
                if q in v["name"].lower():
                    d = describe_card(v) if kind == "cards" else describe(v)
                    print(f"{v['name']} ({k}): {d}")
                    if kind == "cards" and (v["upgrade"]["vars"] or v["upgrade"]["cost"] or v["upgrade"]["add"] or v["upgrade"]["remove"]):
                        print(f"  Upgraded: {describe_card(v, 1)}")
    else:
        print(f"{data['version']}: {len(data['cards'])} cards, {len(data['relics'])} relics, {len(data['potions'])} potions")


if __name__ == "__main__":
    main()
