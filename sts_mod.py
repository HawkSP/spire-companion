"""Spire Companion's in-game mod (mod/ in this repo): find the built copy, and install, update or remove it in the
game's mods folder (<game>/mods/SpireCompanion, where the game's own mod loader looks).

The .exe carries the built mod in its mod/ folder; from source, build it first with  python tools/build_mod.py
"""
import json
import shutil
from pathlib import Path

import sts_home

MOD_ID = "SpireCompanion"
FILES = (MOD_ID + ".dll", MOD_ID + ".json")


def bundled():
    """The built mod this copy of the app carries, or None."""
    for d in (sts_home.APP / "mod", sts_home.APP / "build" / "mod" / MOD_ID):
        if all((d / f).is_file() for f in FILES):
            return d
    return None


def target(game_dir=None):
    if game_dir is None:
        import sts_paths
        game_dir = sts_paths.find_game_dir()
    return Path(game_dir) / "mods" / MOD_ID if game_dir else None


def version(d):
    try:
        return json.loads((Path(d) / (MOD_ID + ".json")).read_text(encoding="utf-8")).get("version")
    except Exception:
        return None


def status(game_dir=None):
    src, dst = bundled(), target(game_dir)
    have = version(dst) if dst and (dst / FILES[0]).is_file() else None
    ours = version(src) if src else None
    return {"available": ours, "installed": have, "game_found": dst is not None, "path": str(dst) if dst else None,
            "update": bool(have and ours and have != ours)}


def install(game_dir=None):
    src, dst = bundled(), target(game_dir)
    if not src:
        raise RuntimeError("This copy of Spire Companion doesn't include the mod (from source: python tools/build_mod.py).")
    if not dst:
        raise RuntimeError("Slay the Spire 2 wasn't found. Set its folder in Settings > Folders.")
    dst.mkdir(parents=True, exist_ok=True)
    for f in FILES:
        shutil.copy2(src / f, dst / f)
    return status(game_dir)


def remove(game_dir=None):
    dst = target(game_dir)
    if dst and dst.is_dir():
        if version(dst) is None and any(dst.iterdir()):
            raise RuntimeError(f"{dst} doesn't look like Spire Companion's mod; leaving it alone.")
        for f in FILES + ("spire-companion.link",):
            (dst / f).unlink(missing_ok=True)
        if not any(dst.iterdir()):
            dst.rmdir()
    return status(game_dir)
