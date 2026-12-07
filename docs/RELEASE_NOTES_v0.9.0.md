# Spire Companion v0.9.0 - first public beta

A companion app for Slay the Spire 2: every card, route, event and shop simulated with *your* deck while you play.

## Highlights
- **Route strategy:** the best next room, your chance to beat the boss, HP switch points and when to heal or upgrade
  at each rest site. It updates by itself as you move.
- **Combat engine with a depth setting:** a bot that plans each turn (depth 1-7) and plays all five characters:
  Defect, Ironclad, Silent, Necrobinder and Regent (every single-player card), plus 170 relics and every combat potion.
- **Card picker:** single picks and multi-picks (Room Full of Cheese) tested in your deck, with the noise shown and a
  straight "skip" or "too close to call" when that's the answer.
- **Events & Ancient blessings:** your save's upcoming events in order, every option played out, two-step events planned.
- **Shop planner:** the best bundle you can afford, removals, and what saving gold for later shops is worth.
- **Run history:** every finished run reviewed floor by floor, plus a model of what wins *your* runs.
- **Settings:** depth, precision, CPU threads, PyPy, screening, custom save and game folders, and an engine benchmark.
- **Game updates:** after a Slay the Spire 2 patch, the app rebuilds its card data from your game and shows what
  changed. New numbers are used automatically; cards and relics that now work differently are marked "patched".
- **Updates:** the Windows app checks GitHub for new releases and installs them with one click, only after checking
  each download's signature. Turn the check off in Settings → Updates.
- **Demo mode:** `run_gui.bat --demo` or `./start.sh --demo` to explore with a sample run.

## Install
**Windows:** download `SpireCompanion-0.9.0-windows.zip` below, unzip it and run `Spire Companion.exe`. Nothing else
to install. Windows SmartScreen may warn because the app isn't code-signed: **More info → Run anyway**.
`SHA256SUMS.txt` has the zip's checksum.

**Linux / Steam Deck / macOS:** from source with `./start.sh` (Python 3.11+ and, once,
`dotnet tool install -g ilspycmd --version 9.1.0.7988`). See the README.

## Notes
- Fan-made, not affiliated with Mega Crit. No game code or game files are included; card data and art are read from your own install. The README
  screenshots and the map reader's twelve small icon outlines (`templates/`) do show the game's art.
- Tested on Windows 11 with Slay the Spire 2 v0.111.1. Linux, Steam Deck and macOS paths are supported but less tested,
  so please report any issues.
