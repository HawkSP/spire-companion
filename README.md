<div align="center">

<img src="docs/assets/banner.png" alt="Spire Companion - the analytics engine for Slay the Spire 2" width="100%">

<h3>Every card, route, event and shop, simulated with <i>your</i> deck while you play.</h3>

<p>
<img alt="Python" src="https://img.shields.io/badge/python-3.11%2B-6366f1?style=for-the-badge&logo=python&logoColor=white">
<img alt="Platforms" src="https://img.shields.io/badge/Windows%20%7C%20Linux%20%7C%20Steam%20Deck%20%7C%20macOS-22d3ee?style=for-the-badge">
<img alt="Runs locally" src="https://img.shields.io/badge/100%25-local-34d399?style=for-the-badge">
<img alt="License" src="https://img.shields.io/badge/license-MIT-a78bfa?style=for-the-badge">
</p>

<a href="#-quick-start"><b>Quick start</b></a> ·
<a href="#-features"><b>Features</b></a> ·
<a href="#-how-it-works"><b>How it works</b></a> ·
<a href="#%EF%B8%8F-engine-settings"><b>Engine settings</b></a> ·
<a href="#-faq"><b>FAQ</b></a> ·
<a href="docs/GUIDE.md"><b>Full guide</b></a>

</div>

<br>

<img src="docs/screenshots/overview.png" alt="Overview: live run, next move with boss-win chance, strategy map" width="100%">

**Spire Companion** reads your Slay the Spire 2 save while you play and helps with the choices that decide a run:
*which card to take, which path, what to buy, which event option, whether to heal or upgrade.* Instead of a tier list
written for someone else's deck, it **plays your deck, relics and HP against the fights your save has already rolled**,
thousands of times over.

- 🎯 **Built around your run.** Your deck, upgrades, enchantments, relics, potions, gold, ascension and the fights actually coming up.
- 🧠 **A real combat engine.** A bot that plans each turn, with a depth setting you control. Every character's cards and 170 relics are modelled from the game's own code.
- 🗺️ **A plan for the whole act.** The best move from every room at any HP, not just one fixed path.
- 📈 **It learns from you.** Every finished run is reviewed floor by floor, and a small model learns what *your* winning runs have in common.
- 🔒 **Fully local.** It reads the game from your own install, uploads nothing and needs no account.

---

## ✨ Features

<table>
<tr>
<td width="50%" valign="top">

### 🗺️ Route strategy
Your deck plays each fight your save has lined up, then the planner works backwards from the boss to find the best move from every room at every HP. You get the next room, your chance to beat the boss, **switch points** ("after 11-4, below 38 HP, take the rest site") and when to heal or upgrade at each campfire.

</td>
<td width="50%"><img src="docs/screenshots/strategy.png" alt="Route strategy"></td>
</tr>
<tr>
<td width="50%"><img src="docs/screenshots/picker.png" alt="Card picker"></td>
<td width="50%" valign="top">

### 🃏 Card picker
Type in the cards you're offered (a few letters each, `+` for upgraded). Each one is tested *in your deck* over the rest of this act and the next, with its noise, its effect on each act and on the boss, and a straight verdict, including **skip**. When HP saved per fight can't separate the best cards, your chance to beat this act's boss with each one breaks the tie. When an event lets you take more than one (Room Full of Cheese: 2 of 8), the best **combinations** are tested together, so synergy and overlap show up.

**In the game, too:** with the small in-game mod (Settings → In-game advice → Install), the game's own screens show the advice without typing anything: each card's value and the best pick on card rewards, what to buy in shops, the best option in events and Ancient blessings, and each next room's chance to beat the boss on the map.

</td>
</tr>
<tr>
<td width="50%" valign="top">

### ✨ Events & Ancient blessings
Your save decides each act's events in advance, so you can see them in order, along with the game's own conditions. Every option is played out (cards added, removed, transformed or enchanted, relics, HP, gold, even fights inside events) and scored on one HP-equivalent scale. Multi-step events like Tinker Time get a two-step plan.

</td>
<td width="50%"><img src="docs/screenshots/events.png" alt="Event simulation"></td>
</tr>
<tr>
<td width="50%"><img src="docs/screenshots/history.png" alt="Run history review"></td>
<td width="50%" valign="top">

### 📜 Run history & learning
Every run the game recorded, reviewed floor by floor: your HP over time, every reward offered and taken, close calls, what killed you, and what **your wins do differently**. A model trained on your own runs gives a second opinion on your chance to clear the act you're in.

</td>
</tr>
<tr>
<td width="50%" valign="top">

### ⚙️ Engine settings
Pick a search depth from 1 to 7, plus precision, CPU threads, Python engine and screening. The **benchmark** plays the same fights at every depth with your deck, so you can see the strength and speed trade-off on your own PC.

</td>
<td width="50%"><img src="docs/screenshots/settings.png" alt="Engine settings and benchmark"></td>
</tr>
</table>

**Also:** 🛒 shop planner (best affordable bundle, and what keeping gold for later merchants is worth) ·
🧩 deck simulation (key cards, best adds, upgrades and cuts) · 🏆 simulated + [MetaBot](https://metabot.gg/en/slay-the-spire-2) tier lists ·
🖼️ map reader (screenshot → map) · 🩹 game-update tracker (after a Slay the Spire 2 patch: what changed, what the
simulator picked up by itself, and a "patched" mark on anything it may not follow yet) · `{ }` every page exportable as JSON · 🔗 deep links (`#/picker?cards=CARD.GLACIER,CARD.CHILL&go=1`).

---

## 🚀 Quick start

### Windows: download and run

1. Download **`SpireCompanion-<version>-windows.zip`** from the [latest release](../../releases/latest).
2. Unzip it anywhere and double-click **`Spire Companion.exe`**. Nothing else to install: Python and the game-code
   decompiler are inside. The first start reads your game's card data (about 30 seconds).
3. Windows may say *"Windows protected your PC"*, because the app isn't code-signed (certificates cost money; this is a free
   fan tool). Click **More info → Run anyway**. Each release lists the zip's SHA-256 checksum if you want to verify it.

**Just looking?** Run `"Spire Companion.exe" --demo` for the bundled sample run and history, no save needed.

Your settings and caches live in `%LOCALAPPDATA%\SpireCompanion`, so updating or deleting the app folder never loses them.

### From source (Linux, Steam Deck, macOS, or to hack on it)

> **You need:** [Python 3.11+](https://www.python.org/downloads/), plus the free [.NET SDK](https://dotnet.microsoft.com/download)
> and ILSpy once (`dotnet tool install -g ilspycmd --version 9.1.0.7988`) so the app can read card numbers from *your* copy
> of the game. It rebuilds them by itself after every game update.

```bash
./start.sh             # Linux / Steam Deck / macOS
run_gui.bat            # Windows (sets up a Python environment on the first run)
./start.sh --demo      # the sample run, no save needed
```

Start or continue a run and the app fills in by itself. If your saves or the game are somewhere unusual, go to **Settings → Folders → Browse**.

---

## 🔬 How it works

```mermaid
flowchart LR
    G["Your game install<br/>SlayTheSpire2.pck + sts2.dll"] -->|text, art, numbers| D["Game data<br/>cards · relics · potions · enemies · events"]
    S["Your save<br/>deck · relics · HP · gold<br/>pre-rolled fights, events, relic bag"] --> E
    D --> E["Combat engine<br/>turn-planning bot, depth 1-7"]
    E --> C["Card picker · Shop · Events · Deck sim"]
    E --> R["Route strategy<br/>expectimax over map × HP"]
    H["Your run history"] --> L["Learned model<br/>logistic regression, cross-validated"]
    C --> UI["Spire Companion"]
    R --> UI
    L --> UI
```

<details>
<summary><b>The combat engine</b></summary>

- Cards, relics, potions, enchantments, enemies and events come from **your installed game**: text and art from `SlayTheSpire2.pck`, numbers and upgrades from `sts2.dll`, decompiled locally with ILSpy.
- Orbs and Focus, Strength/Dexterity, Weak/Vulnerable/Frail, Poison, Shivs, Exhaust, Osty and Doom, Stars and Forge follow the decompiled game rules. Each character plugs in as its own module (`sts_char_*.py`).
- The bot plays like a careful human: at depth 4 it plans the rest of the turn for its four best opening cards and keeps the best sequence; depths 5-7 re-plan after every card. Its weights were tuned with a **cross-entropy optimiser** on real decks and only kept after they beat the old weights on fresh seeds.
- Every comparison is **paired** (the same seeds with and without the option) and shows its noise (±), so "too close to call" is a real answer.
</details>

<details>
<summary><b>Route strategy (expectimax)</b></summary>

Shortest-path search like A* needs every step's cost up front, but the Spire's fights and ? rooms are random. So instead:
1. Your deck plays each **actual** upcoming fight (your save already decides the hallway fights, elites and boss) about 160 times, giving an HP-loss distribution for each fight.
2. **Backward induction** from the boss, over every room, fights done, elites done and HP, gives the chance to beat the boss and the best decision (next room; Heal, Smith, Dig or Lift) at every HP.
3. The plan is then played forward 3000 times to draw the gold flow lines on the map and find the HP switch points.

Out-of-combat relics count (Regal Pillow, Meal Ticket, Planisphere, Juzu Bracelet, Book of Five Rings, Eternal Feather, Prayer Wheel, Miniature Tent, Shovel, Girya, Tiny Mailbox, Stone Humidifier, Dream Catcher, Meat Cleaver, Pumpkin Candle, Venerable Tea Set, Chosen Cheese, Fishing Rod, Black Star, White Star, War Hammer, Membership Card, The Courier, Lord's Parasol, Maw Bank, Silver Crucible, Lava Rock). Relics with counters are read from your save: **Fur Coat**'s marked rooms are fought with 1-HP enemies, **Sword of Stone** is tracked elite by elite, so once a route clears enough elites its later fights (the boss too) are simulated with Sword of Jade and the planner can aim for it, and **Winged Boots** lets it consider every room of the next row while charges last. Girya stops offering Lift after 3 lifts, and a burnt-out Pumpkin Candle gives no energy until you Kindle it. Molten, Toxic and Frozen Egg upgrade the cards you add, in every simulation that adds one; Sozu makes potions worthless in shops and events; Maw Bank's lost income counts against your first purchase. The **Every path** view simulates whole runs instead, so card rewards and relics make later fights easier and events come in your save's order.
</details>

<details>
<summary><b>Learning from your runs</b></summary>

The game writes one file per finished run with every floor: rewards offered and taken, events, shops, rest choices, HP and gold. Spire Companion reviews each run and fits a **regularised logistic regression** (numpy; L2 strength picked by cross-validation, folds grouped by run) that predicts act clears from your situation. The app only shows it when it beats guessing your average on runs it hasn't seen.
</details>

📖 Everything in depth: **[the full guide](docs/GUIDE.md)**.

---

## ⚙️ Engine settings

| Depth | Name | What the bot does | Strength* | Time* |
|:-:|---|---|:-:|:-:|
| 1 | Instinct | plays the card that looks best right now | baseline | 1× |
| 2-3 | Aware · Tactical | plans the rest of the turn for its 2-3 best first plays | | |
| **4** | **Strategic** (default) | plans for its 4 best first plays, follows the plan until a draw changes the hand | **7-11% less HP lost** | ~2.5× |
| 5-7 | Deep → Abyss | re-plans after every card with 4 / 6 / 8 options | 10-16% less HP lost | 5×+ |

<sub>*Measured on built-up A9 decks. **Settings → Benchmark** measures it on your deck and PC.</sub>

Also in **Settings**: **Precision** (×0.4 / ×1 / ×2 / ×4 fights per option), **CPU threads**, **CPython / PyPy**, and **Screening** (a quick look at every option first, then full precision only for the front-runners, which makes shops about twice as fast). Repeat simulations on the same save are cached.

---

## 🧙 Characters

| | Cards fully simulated | Mechanics |
|---|:-:|---|
| **Defect** | 87 / 87 | Orbs, Focus, Evoke, Dualcast, Cracked Core |
| **Ironclad** | 86 / 86 | Exhaust, self-damage, Strength scaling, Barricade, Burning Blood |
| **Silent** | 86 / 86 | Poison (Accelerant, Outbreak), Shivs, discard & Sly, Ring of the Snake |
| **Necrobinder** | 89 / 89 | Osty (summon, tanks hits, attacks), Doom, Souls, Bound Phylactery |
| **Regent** | 86 / 86 | Stars, Forge & Sovereign Blade, Divine Right |

<sub>Single-player cards (multiplayer-only cards excluded), plus 57 colorless cards, 170 relics and every potion with a combat effect. Each mechanic is checked against the decompiled game and stress-tested over thousands of random decks.</sub>

---

## ❓ FAQ

<details><summary><b>"Game not found" / "No run in progress"</b></summary>

**Settings → Folders → Browse** to your Slay the Spire 2 install folder (the one with `SlayTheSpire2.pck`) or your save folder. Searched by default: `%APPDATA%\SlayTheSpire2` (Windows), `~/.local/share/SlayTheSpire2` and Proton prefixes (Linux, Steam Deck), `~/Library/Application Support/SlayTheSpire2` (macOS), and every Steam library. Environment variables `STS2_SAVE_DIR` / `STS2_GAME_DIR` work too.
</details>

<details><summary><b>Simulations are slow</b></summary>

Lower **Depth** (3 is still much stronger than 1) or **Precision**, keep **Screening** on, and give it more **threads**. Repeating a simulation on the same save is instant.
</details>

<details><summary><b>Does it change my save, or go online?</b></summary>

Saves are opened read-only, never changed. It goes online for two things only:
- **Update check** (on by default, Settings → Updates): one request to GitHub's release list a few seconds after start-up.
  Nothing is downloaded until you press **Install**, and an update is only installed if its signature matches the
  release key built into the app (see `sts_update.py`). Your settings and caches are kept.
- **MetaBot refresh**: only when you press it.
</details>

<details><summary><b>The in-game advice (the mod)</b></summary>

**Settings → In-game advice → Install** copies a small mod into the game's `mods` folder. Start the game, accept its mods warning the first time, and restart it. From then on:
- **Card rewards:** how much each card helps your deck (HP saved per fight) under the card, and which one to take. When that's too close to call, your chance to beat this act's boss (from the route planner, with each card in your deck) breaks the tie, if it differs by a point or more.
- **Shops:** a tag under each price with its value, ★ on the best bundle you can afford, and one line naming it. Buying something from that bundle keeps the advice (the bundle was tested as a whole); buying anything else updates it, with the old tags left up meanwhile. Leaving and reopening the shop shows the same advice at once.
- **"Choose a card to remove" and Smith's upgrade menu:** ★ on the card to pick. In a shop it's the removal the shop's simulation chose; elsewhere it comes from the deck advice below.
- **Events and Ancient blessings:** the value of each option on the current page (HP-equivalent over the rest of the run), ★ on the best.
- **Map:** under each room you can go to next, your chance to beat this act's boss if you go there, ★ on the best (when it's clearly better).
- **Rest sites:** under each option (Rest, Smith, and relic options like Dig, Hatch, Cook or Lift) your chance to beat this act's boss if you take it now, from your HP and the fights ahead, ★ on the best. Hatch and Cook are valued against Smith with the event simulator; options it can't value say "not simulated". With Miniature Tent, every option worth taking gets ★.
- **Your deck:** each card gets a small label with its tier and how well it fits the rest of your deck, marked ▲ Upgrade or ✕ Remove for the best candidates. Hover a card for the reasons. These are instant rules of thumb; once you've run Deck in the app for this save, its simulated numbers are added.

Each one takes as long as the same simulation in the app (Settings → Precision and Depth), from a few seconds to a couple of minutes; a line on screen shows progress. Spire Companion has to be running; the mod finds it through `%LOCALAPPDATA%\SpireCompanion\link.json`, which holds a random key that changes every launch, and talks to it only on your own PC.

- It uses the game's own mod loader (no Overwolf, nothing injected), only reads the game and changes nothing. Its manifest says it doesn't affect gameplay, so co-op partners don't need it.
- While any mod is loaded, the game keeps separate "modded" saves (it copies your saves over the first time). Spire Companion reads whichever you played last. **Remove** in the same panel takes the mod out again.
- If Windows won't let the app write to the game's folder, copy `SpireCompanion.dll` and `SpireCompanion.json` from the app's `_internal\mod` folder into `<game>\mods\SpireCompanion` by hand.
- After a game update, if one of these screens has changed, the mod switches off its advice there and says so in the game's log, rather than crashing the game.
</details>

<details><summary><b>How accurate is it?</b></summary>

It plays with a bot, so compare options with each other rather than trusting absolute percentages. Every number shows its noise, and the [guide](docs/GUIDE.md) lists what isn't modelled.
</details>

---

## 🧰 Command line

```bash
python webapp.py [--demo] [--browser] [--no-open]   # the app
python sts_strategy.py           # route strategy for your current run
python sts_routes.py             # whole-run route simulation
python sts_events.py             # Ancient blessings + next event, every option simulated
python sts_analysis.py --asc 9   # full tier-list analysis at ascension 9
python sts_history.py latest     # review your last run
python sts_learn.py              # what predicts clearing an act in your runs
python tools/tune_bot.py 9 --cem # tune the bot's weights (cross-entropy method)
```

<details><summary><b>Project layout</b></summary>

| | |
|---|---|
| `webapp.py`, `web/` | the app: a local web UI in its own window |
| `sts_sim.py`, `sts_char_*.py` | combat engine + bot; one module per character |
| `sts_strategy.py` · `sts_routes.py` | route strategy (expectimax) · whole-run Monte Carlo |
| `sts_analysis.py` · `sts_events.py` · `sts_shop.py` | deck, card and tier-list sims · events · shop |
| `sts_history.py` · `sts_learn.py` | run history review · learned model |
| `sts_gamedata.py` · `sts_encounters.py` · `sts_images.py` | read cards, enemies and art from your game |
| `sts_paths.py` · `sts_config.py` | where things are · engine settings |
| `demo/` | sample run and history for `--demo` |
</details>

---

## ⚖️ Legal

Spire Companion is a fan-made tool, **not affiliated with or endorsed by Mega Crit**. *Slay the Spire 2* and its assets are
© Mega Crit. This repository contains **no game code or game files**: card text, numbers and art are read from your own
installation at runtime and stay on your PC. Two things in it do show the game's art: the screenshots in `docs/screenshots/`,
and `templates/`, twelve small grayscale outlines (41×41 px) of the map icons that the map reader matches screenshots against. Win and pick rates: [MetaBot.GG](https://metabot.gg/en/slay-the-spire-2).

Code released under the [MIT License](LICENSE).

<div align="center"><br><img src="docs/assets/logo.png" width="72" alt=""><br><sub>Made for the climb.</sub></div>
