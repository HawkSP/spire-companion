"""Where the app's own files live.

    APP   read-only files that ship with the app (web/, demo/, templates/): the source folder, or the unpacked
          bundle when running as Spire Companion.exe
    DATA  everything the app writes on your PC: settings, caches built from your game, the app window's browser
          profile. data/ next to the source; %LOCALAPPDATA%\\SpireCompanion for the .exe (so updates never touch it).
          STS2_DATA_DIR overrides both.
"""
import os
import sys
from pathlib import Path

VERSION = "0.9.0"                      # the app's version: the .exe, release zips and the update check use this
UPDATE_REPO = "HawkSP/spire-companion"   # "owner/name" on GitHub: where the app looks for new releases ("" = never)
FROZEN = bool(getattr(sys, "frozen", False))
APP = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
if os.environ.get("STS2_DATA_DIR"):
    DATA = Path(os.environ["STS2_DATA_DIR"])
elif FROZEN:
    DATA = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "SpireCompanion"
else:
    DATA = APP / "data"
DATA.mkdir(parents=True, exist_ok=True)
