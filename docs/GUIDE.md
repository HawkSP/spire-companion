# Spire Companion - the in-depth guide

Everything the app does, how each simulation works, and what it reads from your save. Start with the [README](../README.md).

## Spire Companion (the app)

`run_gui.bat` opens **Spire Companion** in its own window (Microsoft Edge "app mode": no tabs or address
bar). It is a local web interface served by `webapp.py` on `127.0.0.1`; nothing new to install and nothing
leaves your computer except a MetaBot refresh you start yourself. It closes when you close the window.

- **Pages** (sidebar, or keys 1-8): Overview (live run, interactive act map, boss, relics, potions, guide),
  Deck (card grid + deck simulation), Card Picker (type up to 12 offered cards, get the pick; set "You can take"
  2 or 3 for events like Room Full of Cheese and the best combination is simulated together), Routes,
  Events & Blessings, Shop, Run History, Tier Lists, Map Reader.
- **Typing**: every item field autocompletes from your game's cards/relics/potions (a few letters, arrows,
  Enter; add `+` for upgraded). **Ctrl K** (or `/`) searches anything, including card text ("frost").
- **JSON**: the JSON button (or `J`) shows the current page's data as JSON with Copy, Download and Copy text.
- **Art**: card portraits, relic/potion icons, room icons, bosses, events and characters are read from your
  installed game (`sts_images.py`) and cached as small WebP files in `data/img/`.

## Pages in detail

- **Current run**: reads the game's save, `%APPDATA%\SlayTheSpire2\steam\<id>\profile1\saves\current_run.save`
  (read only, never changed). Refreshes automatically as you move between rooms.
  - *Run*: character, HP, gold, potions, relics and full deck, each with its description and exact numbers,
    the act boss, and the map with where you are and where you can go.
  - *Guide*: deck math, archetypes, upgrade/removal priorities, best cards to look for, and scored routes
    to the boss. Type the cards you're offered into **Offered cards** to rank them for your deck
    (rules-based right away, then simulated in your actual deck a few seconds later).
  - *Routes*: plays every path from your map position to the boss hundreds of times with your deck, HP, gold
    and relics against the actual upcoming fights/elites/boss stored in your save (card rewards, relics, rests,
    shops, ? rooms and your potions included) and recommends the next room by chance to beat the boss. Runs automatically when
    you move on the map, or press **Simulate routes**. ? rooms roll like the game (odds from your save) and an
    event is the next one in your save's event queue; each run takes your Events-tab choice or the option worth
    most for that run at that moment. If this act's Ancient blessing is still waiting, every run starts with it.
    The report lists which events the recommended path meets and what the runs chose.
  - *Deck sim*: **Simulate my deck** plays your exact deck against this act's real enemies thousands
    of times and lists the best cards to add, the best upgrades, what to remove, and a projected deck.
- **Events**: the game pre-rolls the order of each act's events; this tab lists them (with "needs 150g",
  "floor 7+" and similar conditions read from the game code) and **Simulate this event** plays every option
  out with your deck, HP and gold: deck changes (cards added/removed/upgraded/transformed/enchanted, combat
  relics) are simulated against this act's enemies, HP/max HP/gold/relics/potions are converted to the same
  "HP-equivalent" scale, fights inside events are simulated too. Multi-step events are offered as whole
  strategies (e.g. Colossal Flower "reach deeper twice, then extract"). **Ancient blessing**: select the 3
  relics the act's Ancient (Neow, Orobas, Nonupeipe...) offers you and press **Rank blessings** (or select
  none to rank its whole pool). Set **Your choice** for any event or the blessing and the route simulation
  follows it. Effects that can't be simulated (map changes, delayed rewards) get a stated estimate.
- **Shop**: search and add what the merchant sells (cards, relics, potions, with prices; defaults are the
  game's), enter your gold (or "Fill from my save", which also reads the removal price: 100 +50 per removal
  at A6+). **Best buys** simulates every item in your deck and picks the best affordable bundle, respecting
  free potion slots, then re-simulates that bundle.
- **Tier lists**: **Run full analysis** (~10 min on all cores) simulates every Defect card in three act
  contexts, every upgrade, ~400 card pairs (synergies), a best-deck search from the starter and the potions,
  then combines that with MetaBot win rates into tier lists. Also relic tiers and MetaBot-only tier lists
  for the other characters.
- **Screenshot**: reads a screenshot of the full act map (types and paths only).

## Simulation (`sts_sim.py`, `sts_encounters.py`, `sts_analysis.py`)

- Orb, Focus, Vulnerable/Weak/Frail and evoke rules are copied from the decompiled game; every Defect card
  is implemented (83 fully, a few partly; multiplayer-only cards do nothing solo). Other characters' cards
  run through a generic damage/block/draw/energy reader.
- Enemies are the real monsters of each act (HP, attacks, Strength gains, status cards, debuffs) from the
  game code, cycling their moves in order.
- The player is a greedy bot that looks one card ahead (its weights were tuned with `tools/tune_bot.py`
  to lose as little HP as possible), so absolute HP numbers are pessimistic; comparisons
  use the same random seeds for every deck, so the *differences* are what matter (noise is about +/-1.5 HP).
- About 140 combat relics are simulated (start-of-combat block/strength/focus/orbs, per-turn energy and draw,
  on-play counters like Shuriken/Kunai/Pen Nib, damage-taken effects like Tungsten Rod, healing after combat,
  max-HP relics...). Pickup effects ("Upon pickup, ...") are read from the relic text and applied to your deck;
  map/shop relics use MetaBot data or a stated estimate.
- Enchantments are simulated on the enchanted card (Sharp, Nimble, Spiral, Glam, Steady/Retain, Imbued, Swift,
  Sown, Vigorous, Corrupted, Instinct, Tezcatara's Ember, Goopy, Inky, Soul's Power).
- **Ascension** comes from your save (or the spin box on the Tier lists tab): A1 adds elites, A5 puts
  Ascender's Bane in every test deck, A8/A9 use the game's own higher enemy HP and damage values.
  The guide lists what each level changes for your decisions, and the route planner walks every path
  with your HP using the simulated HP cost of a fight/elite/boss for *your* deck at your ascension.

## Your deck is valued over this act AND the next

Cards and relics stay in your deck, and scaling cards (Echo Form, Ice Lance...) pay off mostly in later, harder
fights and bosses. So the Card Picker, deck simulation, Shop and Events score every deck change against this
act's remaining fights plus the next act (weighted by how many fights are left in each; `act_weights` in
`sts_analysis.py`). The Card Picker uses 1000 paired fights per option per act, shows the measured noise (±),
per-act and boss gains, and says "too close to call" when the difference is within the noise. The "Tier ...
overall" badge is the general tier list (standard Defect decks) and can disagree with your deck.

## What the simulations read from your save

- **Your real upcoming fights**: every act's hallway fights, elites and boss are pre-rolled in the save; deck,
  card-pick, shop and event simulations use the next ones (and the actual boss) for this act and the next,
  weighted by how many of each you still face (bosses count double).
- **Your relic bag**: the save fixes which relic comes next in each rarity, so "obtain a random relic" is valued
  (and played out in the route sim) as the actual next relic. Shown as "next relics" on the Events page.
- **Odds**: the route sim starts from your save's potion-drop odds and rare-card offset.
- **Your cards as they are**: enchantments on cards and saved card values (Genetic Algorithm's block, and the
  type and bonus of Tinker Time's Mad Science card).
- **Coverage**: all Defect cards, 57 colorless cards and ~160 relics are fully simulated (Rocket Punch partly; multiplayer-
  only cards do nothing solo). Tinker Time's custom card is built from the event code for all 9 type/bonus
  combinations, and the Events page shows its two-step choice.
- **Precision**: event and blessing options use 1000 paired fights per option in seeded chunks and show the
  measured noise (±). The bot's weights are retuned at A9 on standard decks plus your current deck
  (`python tools/tune_bot.py 9`).

## Characters (`sts_char_*.py`)

Every character plugs into the combat engine as its own module, registering its starter deck and relic, card
handlers, powers and lifecycle hooks (`@sts_sim.hook("start_turn")` and friends). All single-player cards are simulated:

- **Defect** - Orbs (Lightning, Frost, Dark, Plasma, Glass), Focus, Evoke, orb slots, Cracked Core.
- **Ironclad** - Exhaust synergies (Feel No Pain, Dark Embrace, Corruption...), self-damage, Strength scaling,
  Barricade, Juggernaut, Burning Blood.
- **Silent** - Poison (Accelerant extra ticks, Outbreak, Noxious Fumes, Envenom), Shivs (Accuracy, Phantom Blades,
  Infinite Blades, Fan of Knives), discard and Sly (played for free when discarded by an effect), Ring of the Snake.
- **Necrobinder** - Osty (summoned by Bound Phylactery, gains max HP when re-summoned, absorbs attack damage that gets
  past your Block, attacks with his own stats), Doom (kills at the end of the enemies' turn), Souls, Reaper Form.
- **Regent** - Stars (a second resource that carries over between turns; Star costs block unaffordable cards),
  Forge and the Sovereign Blade, Divine Right / Divine Destiny.

Tier lists can be built for any character (Tier Lists > character > Run full analysis): its own sample decks are
chosen from its most-played cards on MetaBot.

## Settings (`sts_config.py`, `sts_paths.py`)

- **Engine depth 1-7** (see Combat bot), **Precision**, **Screening**, **CPU threads**, **CPython / PyPy**.
- **Benchmark** plays the same fights at every depth on your current deck.
- **Folders**: your save folder and game folder, with a native folder picker. Also `STS2_SAVE_DIR` / `STS2_GAME_DIR`.
- **Demo mode**: `python webapp.py --demo` uses `demo/` (a sample run + 40 finished runs) instead of your saves.
- Simulation results are cached per save, settings and inputs: repeating one is instant.

## Route strategy (`sts_strategy.py`)

The Routes page's **Strategy** view (and the **Next move** card on Overview, which updates by itself as you move)
works out the best move from every room at every HP, not one fixed path:

1. Your deck plays each of your save's ACTUAL upcoming fights (hallway fights and elites in order, the boss) ~160
   times, giving each fight's distribution of HP lost and healed.
2. The map is solved backwards from the boss (expectimax / backward induction - the right tool for a random map;
   A* assumes you know each step's cost in advance). For every room x fights done x elites done x HP it finds the
   chance to beat the boss and the best decision: which room next, and at rest sites Heal / Smith (/ Dig with
   Shovel / Lift with Girya). Relics, card rewards, upgrades and shops picked up on the way count as extra value.
3. That strategy is played forward 3000 times: the gold flow on the map shows how often it walks each room, and
   the "It depends on your HP" rules show where the best move switches ("after 11-4: HP 36-39 go 12-3, else 12-2").

Out-of-combat relics it counts: Regal Pillow, Eternal Feather, Meal Ticket, Planisphere, Juzu Bracelet, Book of
Five Rings, Prayer Wheel, Miniature Tent, Shovel, Girya, Tiny Mailbox. Not counted: cards/relics gained making
later fights easier (the **Every path** view simulates whole runs with that), events beyond a small bonus.

## Combat bot

Every simulation plays your fights with a bot. **Settings > Engine depth** (1-7) sets how
far ahead it thinks:
- **1 Instinct**: plays the card whose immediate result looks best.
- **2-4** (default 4, *Strategic*): for its 2/3/4 best first plays it plays out the rest of the turn and keeps the
  best sequence, following that plan until a draw changes the hand. Depth 4 on built-up decks: 7-11% less HP lost
  than depth 1, ~2.5x slower.
- **5-7**: re-plan after every card with 4/6/8 options: 10-16% less HP lost than depth 1, ~5x slower and up.
**Settings > Benchmark** measures every depth on your own deck and PC. **Precision** scales the fights per option,
**Screening** gives every option a quick look first and full precision only to the contenders, and results are
cached per save. The full Tier List analysis always uses depth 1. Its weights are tuned with a cross-entropy optimiser on real decks
(`python tools/tune_bot.py 9 --cem`), checked on fresh seeds before adopting.

## Learned from your runs (`sts_learn.py`)

A logistic regression (numpy, L2 strength picked by cross-validation) learns from every floor of your finished
runs what predicts clearing the act: HP %, deck size, upgrades, relics, elites so far, removals, ascension, how far
into the act... It is checked on whole runs it didn't see and only shown on Overview ("Your history says") when it
beats guessing your average. Run History > Your habits shows what it learned. It retrains when a run finishes.

## Run History (`sts_history.py`)

The game writes one file per finished run to `%APPDATA%\SlayTheSpire2\<platform>\<id>\profile1\saves\history\`
with the whole run floor by floor: every card, relic and potion reward offered and what you took, event options
chosen, Ancient blessings, shop purchases, rest-site choices, upgrades, removals, transforms, enchantments,
potions drunk, and HP and gold after each floor. The **Run History** page reads them (read-only; new runs appear
as soon as the game writes them):

- **Runs**: every run with its result, ascension, floor, what ended it, deck size and time; win rate by
  ascension, how often you clear each act, and what ends your runs. Filter by character and ascension.
- **A run**: click one for its HP curve, a written review (close calls, where your HP went, deck size and
  upgrades against your winning runs, take rate, curses, removals, rest-site use, potions, gold, and your record
  against what killed you) and every floor with the cards/relics/potions offered (taken ones highlighted).
  **Copy review** gives the whole run as text.
- **Your habits**: take rate, Smith share, upgrades and cards per 10 floors, removals per shop and elites per
  act - for wins, runs that reached act 3, and runs that died earlier. All rates, so short runs aren't judged
  by their length.
- **Cards / Relics**: how often each was offered and taken, and how often the run then cleared that act,
  compared with all your rewards in the same act (so cards taken late aren't flattered by appearing in long
  runs). Small samples swing a lot; the table shows how many times each was taken.
- **Fights**: every encounter by average HP lost, worst fight, turns, and how many runs it ended.

## Simulation engine (`sts_pool.py`)

Simulations run on all CPU cores with the normal Python (CPython). PyPy is installed in `data/pypy` as an
opt-in second engine: set `STS_ENGINE=pypy` before starting the app. It gives identical results; measured on
this PC it is ~2x faster on the route sim and event options but only ~10% faster (once warmed up) on the deck
simulation and the full analysis, and its first run is slower while its compiler warms up. Its workers stay
alive for the session, and any PyPy failure falls back to the normal engine automatically. A GPU doesn't suit
this simulator: every fight branches through hundreds of card/relic/enemy rules, which GPUs run poorly.

## Win rates: MetaBot.GG (`sts_metabot.py`)

Card and relic win/pick rates come from [MetaBot.GG](https://metabot.gg/en/slay-the-spire-2) through its
public read-only endpoint (no key, rate-limited, attribution required), cached in `data/metabot.json` and
refreshed every 3 days. Their win rates are skewed toward cards found late in winning runs (curses show ~50%),
so they are shrunk by sample size and count for 30% of a tier; the simulation counts for 70%.
MetaBot has no potion stats.

## Card data: always matches your game version

`sts_gamedata.py` extracts cards, relics, potions and enchantments from your installed game:
text from `SlayTheSpire2.pck`, numbers/costs/upgrades from `sts2.dll` (decompiled with ILSpy).
It is cached in `data/gamedata.json` and rebuilt automatically (~30 s) after a Steam update.

Needs ILSpy once:  `dotnet tool install -g ilspycmd --version 9.1.0.7988`

## The guide is a heuristic

There is no provably perfect deck, because draws, fights and relics are random. Scores combine value per energy
(a Strike = 1.0), synergy (what each card gives/wants: Orbs, Focus, Strength, Exhaust, Poison...),
and what your deck lacks (AoE, draw, block, scaling). Every score lists its reasons.

## Command line

```
python webapp.py                                   # the app (--browser: in your browser, --no-open: just serve)
python sts_save_reader.py                          # current run as text (-o out/ for run.txt + run.json)
python sts_guide.py                                # guide for the current run
python sts_guide.py --rank "Glacier, Defragment"   # rank offered cards
python sts_gamedata.py hyperbeam                   # look up a card/relic/potion
python sts_analysis.py --asc 9                     # full Defect analysis + tier lists at ascension 9
python sts_analysis.py --deck                      # simulated advice for the current run
python sts_routes.py                               # route simulation for the current run (potions, events, blessing)
python sts_events.py                               # Ancient blessings + the next event, every option simulated
python sts_events.py SUNKEN_TREASURY               # one event's options simulated for your run
python sts_strategy.py                             # route strategy for the current run (best move per room and HP)
python sts_learn.py                                # train + show what predicts clearing an act in your runs
python tools/tune_bot.py 9 --cem                   # tune the combat bot's weights (cross-entropy method)
python sts_history.py                              # list your finished runs
python sts_history.py latest                       # review your last run (or give a run id)
python sts_metabot.py                              # refresh MetaBot stats
python sts_encounters.py 9                         # list every act's enemies at ascension 9
python sts_map_reader.py my_map.png --debug        # read a map screenshot
```
