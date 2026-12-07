"""Where your saves and the game are.

Your own choice comes first - set in the app (Settings > Folders), in data/settings.json ("save_dir", "game_dir"),
or with the environment variables STS2_SAVE_DIR / STS2_GAME_DIR. Otherwise the usual places are searched:

  saves   Windows  %APPDATA%\\SlayTheSpire2
          Linux    ~/.local/share/SlayTheSpire2, and Steam Play/Proton prefixes
                   (~/.steam/steam/steamapps/compatdata/*/pfx/drive_c/users/steamuser/AppData/Roaming/SlayTheSpire2)
          macOS    ~/Library/Application Support/SlayTheSpire2
  game    every Steam library (libraryfolders.vdf) on Windows, Linux and macOS

save_dir may point at the SlayTheSpire2 folder, a profile or saves folder, or a current_run.save file itself.
"""
import json
import os
import re
import sys
from pathlib import Path

import sts_home

HERE = Path(__file__).parent
SETTINGS = sts_home.DATA / "settings.json"
DEMO = HERE / "demo"           # sample run + run history: `python webapp.py --demo` (sets STS2_DEMO=1)


def demo():
    return os.environ.get("STS2_DEMO") == "1" and DEMO.exists()
HOME = Path.home()


def _setting(key):
    env = os.environ.get({"save_dir": "STS2_SAVE_DIR", "game_dir": "STS2_GAME_DIR"}[key])
    if env:
        return env
    try:
        return (json.loads(SETTINGS.read_text(encoding="utf-8")).get(key) or "").strip() or None
    except Exception:
        return None


# --------------------------------------------------------------------------- saves
def default_save_roots():
    roots = []
    if os.environ.get("APPDATA"):
        roots.append(Path(os.environ["APPDATA"]) / "SlayTheSpire2")
    roots += [HOME / ".local" / "share" / "SlayTheSpire2",
              HOME / "Library" / "Application Support" / "SlayTheSpire2"]
    for steam in (HOME / ".steam" / "steam", HOME / ".local" / "share" / "Steam"):
        compat = steam / "steamapps" / "compatdata"
        if compat.exists():
            roots += list(compat.glob("*/pfx/drive_c/users/steamuser/AppData/Roaming/SlayTheSpire2"))
    return roots


def save_roots():
    custom = _setting("save_dir")
    roots = [Path(custom).expanduser()] if custom else []
    return roots + [r for r in default_save_roots() if r.exists() and r not in roots]


# <platform>/<account>/profileN/saves, and <platform>/<account>/modded/profileN/saves while any game mod is loaded
_SAVE_GLOBS = ("current_run.save", "saves/current_run.save", "*/saves/current_run.save", "profile*/saves/current_run.save",
               "*/profile*/saves/current_run.save", "*/*/profile*/saves/current_run.save",
               "*/*/modded/profile*/saves/current_run.save")


def find_current_save():
    """The newest current_run.save (your chosen folder first)."""
    if demo():
        return DEMO / "current_run.save"
    custom = _setting("save_dir")
    if custom and Path(custom).expanduser().is_file():
        return Path(custom).expanduser()
    for root in save_roots():
        found = [p for g in _SAVE_GLOBS for p in root.glob(g)]
        if found:
            return max(found, key=lambda p: p.stat().st_mtime)
    return None


def history_dirs():
    """Every saves/history folder (finished runs) under the save roots."""
    if demo():
        return [DEMO / "history"]
    out = set()
    custom = _setting("save_dir")
    if custom and Path(custom).expanduser().is_file():
        out.add(Path(custom).expanduser().parent / "history")
    for root in save_roots():
        if root.name == "history":
            out.add(root)
        for g in ("history", "saves/history", "*/saves/history", "profile*/saves/history", "*/profile*/saves/history",
                  "*/*/profile*/saves/history", "*/*/modded/profile*/saves/history"):
            out |= set(root.glob(g))
    return sorted(d for d in out if d.is_dir())


# --------------------------------------------------------------------------- game
def _steam_libraries():
    steams = []
    if sys.platform == "win32":
        for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
            if base:
                steams.append(Path(base) / "Steam")
    steams += [HOME / ".steam" / "steam", HOME / ".local" / "share" / "Steam",
               HOME / "Library" / "Application Support" / "Steam"]
    libs = []
    for st in steams:
        if not st.exists():
            continue
        libs.append(st)
        vdf = st / "steamapps" / "libraryfolders.vdf"
        if vdf.exists():
            libs += [Path(m.replace("\\\\", "\\")) for m in re.findall(r'"path"\s+"([^"]+)"', vdf.read_text(errors="ignore"))]
    return libs


def _has_pck(d):
    if (d / "SlayTheSpire2.pck").exists():
        return d
    for sub in d.glob("**/SlayTheSpire2.pck"):          # e.g. a macOS .app bundle
        return sub.parent
    return None


def find_game_dir():
    custom = _setting("game_dir")
    if custom:
        d = _has_pck(Path(custom).expanduser())
        if d:
            return d
    for lib in _steam_libraries():
        d = lib / "steamapps" / "common" / "Slay the Spire 2"
        if d.exists():
            found = _has_pck(d)
            if found:
                return found
    return None


def describe():
    """What was found, for the Settings page."""
    sv = find_current_save()
    hd = history_dirs()
    gm = find_game_dir()
    return {"save_dir": _setting("save_dir") or "", "game_dir": _setting("game_dir") or "",
            "save": str(sv) if sv else None, "history_dirs": [str(d) for d in hd],
            "runs": sum(len(list(d.glob("*.run"))) for d in hd), "game": str(gm) if gm else None,
            "searched": [str(r) for r in save_roots()] or [str(r) for r in default_save_roots()], "demo": demo()}
