# Contributing to Spire Companion

Thanks for helping the climb! A few ground rules keep the project healthy.

## Never commit game assets
Card text, numbers, art, encounters and events are read from each player's **own installation** at runtime and
cached in `data/` (git-ignored). Please don't add extracted files, decompiled code or screenshots of unreleased content.

## Getting set up
```bash
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt   # Windows  (.venv/bin/pip on Linux/macOS)
python webapp.py --demo                         # the app with the bundled sample run
```
You'll need the game installed and ILSpy (`dotnet tool install -g ilspycmd --version 9.1.0.7988`) once.

**Building the Windows release:** `pip install -r requirements-dev.txt`, then `python tools/build_exe.py` (needs the
.NET 9 SDK for the bundled decompiler in `tools/decompiler/` and the in-game mod in `mod/`). It writes
`dist/SpireCompanion-<version>-windows.zip`.

**The in-game mod** (`mod/`, C#): `python tools/build_mod.py install` builds it and copies it into your game's `mods`
folder (`remove` takes it out). It finds the game's classes by name instead of compiling against the game's DLL, so it
builds without the game; check the names still exist after a game update (the game's log says if the mod turned
itself off). The app side is `sts_link.py` (the token-protected `/api/link/...` endpoints) and `sts_mod.py` (install).
Pushing a tag like `v0.9.0` makes GitHub build the same zip and attach it to a draft release; the version lives in
`sts_home.py` and must match the tag.

**Signing releases (maintainers):** the app only auto-installs updates signed with the release key, which lives on the
maintainer's PC and never on GitHub.
1. Once: `python tools/release_key.py new` makes the key (with a passphrase) and adds its public half to
   `sts_update.TRUSTED_KEYS`. Commit that change. Back the private key up; it can't be recovered.
2. Each release: download the zip from the draft release (or build it), then
   `python tools/release_key.py sign SpireCompanion-<version>-windows.zip` and upload the `.sig` it writes to the draft.
3. `python tools/release_key.py verify ...` checks it exactly like the app will. Then publish the draft.

A release without a `.sig` still shows up in the app as "available", with a link to download it by hand.

## Where things live
- **A card, power or relic is wrong?** Character cards: `sts_char_<character>.py` (register `SPECIAL`, hooks, `KNOWN`
  patterns). Shared rules and relics: `sts_sim.py`. Always check the decompiled game code and use the game's own vars.
- **The app:** `webapp.py` (JSON API + jobs) and `web/` (vanilla JS, no build step, no CDNs).
- **New simulation tool:** follow `sts_shop.py` / `sts_strategy.py`: build jobs with `sts_analysis.job`, run them with
  `sts_analysis.Runner`, compare options on paired seeds and report the noise.

## Before opening a PR
- Run the tests: `pip install -r requirements-dev.txt`, then `python -m pytest`. With the game installed this includes
  the combat tests (every character's cards at three bot depths, an event, the shop and the deck advice), which take
  a minute or two. GitHub runs the rest automatically on every push and pull request; it skips the combat tests
  because the game isn't installed there.
- Run the app in `--demo` mode and click through the pages you touched.
- For simulator changes, run a stress test (random decks across all three acts, 0 errors) and compare a few decks'
  HP lost per fight before/after - say in the PR what moved and why.
- Keep it fast: the bot runs millions of times. Profile with `cProfile` if you touch `Combat`.

## Reporting a wrong recommendation
Open an issue with the page's JSON (the **JSON** button, top-right) and what you expected. That JSON contains your
deck and the simulation results, which is usually all we need to reproduce it.
