"""Build Spire Companion's in-game mod into build/mod/SpireCompanion (needs the .NET 9 SDK).

    python tools/build_mod.py            # build
    python tools/build_mod.py install    # build, then copy it into the game's mods folder
    python tools/build_mod.py remove     # take it out of the game again

The mod doesn't compile against the game's own files (it finds the game's classes by name when it runs), so this works
on any PC, including GitHub's release machine. After installing: start the game, accept its mods warning once, and
restart the game.
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import sts_mod  # noqa: E402

PROJECT = ROOT / "mod" / "SpireCompanion.csproj"
OUT = ROOT / "build" / "mod" / sts_mod.MOD_ID


def build():
    cmd = ["dotnet", "build", str(PROJECT), "-c", "Release", "-o", str(OUT), "-nologo", "-v", "q"]
    print(">", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True)
    for extra in OUT.iterdir():                        # just the two files the game loads
        if extra.name not in sts_mod.FILES:
            extra.unlink()
    print(f"built {OUT} (v{sts_mod.version(OUT)})")
    return OUT


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "build"
    if what == "remove":
        print(json.dumps(sts_mod.remove(), indent=1))
        sys.exit()
    build()
    if what == "install":
        print(json.dumps(sts_mod.install(), indent=1))
        print("Start Slay the Spire 2, accept the mods warning once, then restart the game.")
