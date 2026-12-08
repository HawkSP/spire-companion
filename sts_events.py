"""Events and Ancient blessings: what every option does, simulated on YOUR deck.

Where the data comes from
  * every event, its options and their numbers are read from the game itself (decompiled event code +
    the English text in SlayTheSpire2.pck); Ancients (Neow, Orobas, Nonupeipe, ...) are the act-start
    blessing events, each with its own relic pool
  * option text is turned into effects ("Lose 6 HP", "Upgrade a card", "Obtain a random Relic"...) by a
    parser; events whose text hides the details ("Add X to your Deck", fights, multi-step events) have
    their effects written out below from the event code (SPEC)
  * your save holds the ORDER of the events you will meet in each act (the game pre-rolls them) and
    which Ancient waits at the start of each act

How an option is valued (all in "HP-equivalent" points, the same scale as the Shop advisor)
  * deck changes (cards added/removed/upgraded/transformed/enchanted, combat relics) are simulated
    against this act's enemies at your ascension: HP saved per fight x fights left in the run
  * HP: losses count 1:1 (more when you are low), heals count for the HP you are actually missing,
    max HP 1.4 per point (it also raises your current HP and future heals)
  * gold: what gold is worth to you, measured from what your best card removal saves per gold
  * random relics / potions: average value of the pool (simulated relics, MetaBot for the others)
  * fights inside events are simulated with your current deck and HP
  * a few effects can't be simulated (map changes, delayed rewards); they get a stated estimate

    python sts_events.py                    # next event in your save + the act's Ancient
    python sts_events.py STONE_OF_ALL_TIME  # one event
"""
import collections
import json
import math
import random
import re
import statistics
import sys
from pathlib import Path

import sts_analysis as A
import sts_encounters as E
import sts_gamedata as G
import sts_home
import sts_metabot as MB
import sts_sim as S

HERE = Path(__file__).parent
CACHE = sts_home.DATA / "events.json"
CHOICES = sts_home.DATA / "event_choices.json"
FORMAT = 1
CHUNKS, NC = 4, 250    # 1000 fights per simulated deck, in 4 seeded chunks (paired across decks) to measure the noise
N = CHUNKS * NC
SEEDS = [73 + 101 * k for k in range(CHUNKS)]


def _chunk_jobs(cx, deck, relics=None):
    kw = dict(cx.jobkw, relics=relics if relics is not None else cx.relics)
    return [A.job(deck, cx.ctx, A.scaled(NC), **dict(kw, seed=sd)) for sd in SEEDS]
K_RANDOM = 8           # samples for options with random outcomes: one chunk of fights each, spread over the chunks
MARKUP = re.compile(r"\[/?[a-z_]+(?:=[^\]]*)?\]")
RELIC_RARITY_W = {"Common": 0.5, "Uncommon": 0.33, "Rare": 0.17}
POTION_RARITY_W = {"Common": 0.65, "Uncommon": 0.25, "Rare": 0.10}
CARD_ODDS = (0.60, 0.37, 0.03)          # card reward rarity odds (A7+ uses fewer rares)
CARD_ODDS_A7 = (0.615, 0.37, 0.0149)
NUM = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "all": 99, "ALL": 99}


def clean(s):
    s = MARKUP.sub("", s or "").replace("\n", " ")
    return re.sub(r"\s+", " ", s).strip()


def _n(x):
    return NUM.get(x, None) if not str(x).isdigit() else int(x)


# --------------------------------------------------------------------------- #
# Extraction (cached in data/events.json, rebuilt when the game updates)
# --------------------------------------------------------------------------- #
def _src_dir(gd):
    d = G.WORK / f"decompiled_{gd.get('assembly_hash')}"
    if d.exists():
        return d
    c = sorted(G.WORK.glob("decompiled_*"))
    return c[-1] if c else None


def parse_allow(src, vars_):
    """IsAllowed() -> simple rules the route planner can check against a simulated run."""
    body = G.method_body(src, "bool IsAllowed(")
    if not body:
        return {}
    r = {}
    if re.fullmatch(r"\s*return false;\s*", body):
        return {"never": True}
    neg = {"<": ">=", ">": "<=", "==": "!=", ">=": "<", "<=": ">"}
    for m in list(re.finditer(r"CurrentActIndex\s*(<|>|==|>=|<=)\s*(\d+)\)\s*\{?\s*return false;", body)):
        r.setdefault("act", []).append((neg[m.group(1)], int(m.group(2))))
    body2 = re.sub(r"CurrentActIndex\s*(<|>|==|>=|<=)\s*(\d+)\)\s*\{?\s*return false;", "", body)
    for op, n in re.findall(r"CurrentActIndex\s*(<|>|==|>=|<=)\s*(\d+)", body2):
        r.setdefault("act", []).append((op, int(n)))
    for n in re.findall(r"\.Gold\s*<\s*(\d+)\)\)\s*\{?\s*return false;", body):
        r["gold"] = max(r.get("gold", 0), int(n))
    for n in re.findall(r"\.Gold\s*>=\s*(\d+)", body):
        r["gold"] = max(r.get("gold", 0), int(n))
    for name in re.findall(r"Gold\s*>=\s*base\.DynamicVars(?:\.Gold|\[\"(\w+)\"\])\.BaseValue", body):
        v = vars_.get(name or "Gold")
        if v:
            r["gold"] = max(r.get("gold", 0), int(v))
    for op, n in re.findall(r"CurrentHp\s*(>=|>)\s*(\d+)\b", body):
        r["hp"] = int(n) + (1 if op == ">" else 0)
    if re.search(r"CurrentHp <= \(decimal\)p\.Creature\.MaxHp \* 0\.70m", body):
        r["hp_frac_max"] = 0.70
    m = re.search(r"Potions\.Count\(\)\s*>=\s*(\d+)", body)
    if m:
        r["potions"] = int(m.group(1))
    elif "Potions.Any()" in body:
        r["potions"] = 1
    m = re.search(r"TotalFloor\s*(>=|>)\s*(\d+)", body)
    if m:
        r["floor"] = int(m.group(2)) + (1 if m.group(1) == ">" else 0)
    return r


def build(log=print):
    gd = G.load(log)
    src = _src_dir(gd) if gd else None
    game = G.find_game_dir()
    if not (gd and src and game):
        return None
    pck = G.Pck(game / "SlayTheSpire2.pck")
    loc = json.loads(pck.read("localization/eng/events.json"))
    aloc = json.loads(pck.read("localization/eng/ancients.json"))
    defaults, _ = G.var_names(src)
    relic_by_cls = {r["class"]: k for k, r in gd["relics"].items()}
    events = {}
    for f in sorted((src / "MegaCrit.Sts2.Core.Models.Events").glob("*.cs")):
        if f.stem.startswith("Deprecated"):
            continue
        s = f.read_text(encoding="utf-8")
        key = G.snake(f.stem).upper()
        vars_ = G.parse_vars(s, defaults)
        ancient = "AncientEventModel" in s
        ev = {"id": f"EVENT.{key}", "key": key, "class": f.stem, "ancient": ancient,
              "name": clean(loc.get(f"{key}.title") or aloc.get(f"{key}.title") or f.stem),
              "epithet": clean(aloc.get(f"{key}.epithet", "")), "vars": vars_,
              "allow": parse_allow(s, vars_), "options": []}
        if ancient:
            pool = []
            for c in re.findall(r"<(\w+)>", s):
                if c in relic_by_cls and relic_by_cls[c] not in pool:
                    pool.append(relic_by_cls[c])
            ev["relics"] = pool
        else:
            for k, t in loc.items():
                m = re.fullmatch(rf"{key}\.pages\.(\w+)\.options\.(\w+)\.title", k)
                if not m or m.group(2).endswith("LOCKED") or m.group(2) == "NO_OPTIONS":
                    continue
                ev["options"].append({"page": m.group(1), "key": m.group(2),
                                      "title": clean(G.format_text(t, vars_)),
                                      "text": clean(G.format_text(loc.get(k[:-6] + ".description", ""), vars_))})
        if ev["options"] or ancient:
            events[ev["id"]] = ev
    data = {"format": FORMAT, "version": gd["version"], "assembly_hash": gd.get("assembly_hash"), "events": events}
    CACHE.parent.mkdir(exist_ok=True)
    CACHE.write_text(json.dumps(data, indent=1), encoding="utf-8")
    log(f"Events: {sum(not e['ancient'] for e in events.values())} events, "
        f"{sum(e['ancient'] for e in events.values())} Ancients read from the game.")
    return data


_DATA = None


def load(log=print):
    global _DATA
    if _DATA is not None:
        return _DATA
    gd = G.load(log)
    cached = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else None
    if gd and (not cached or cached.get("format") != FORMAT or cached.get("assembly_hash") != gd.get("assembly_hash")):
        try:
            cached = build(log) or cached
        except Exception as e:
            log(f"Could not read events from the game ({e}).")
    _DATA = cached
    return cached


# --------------------------------------------------------------------------- #
# Effects
# --------------------------------------------------------------------------- #
# ops (tuples):
#   ("hp", n) lose/gain current HP     ("maxhp", n)     ("heal", n)   ("heal_full",)   ("heal_pct", p)
#   ("gold", n)   ("gold_all",)        ("card", id, count)            ("card_pick", pick, of, pool, rarity, type)
#   ("card_random", n, pool, rarity, type, upgraded)                    ("card_reward", n, pool)
#   ("remove", n, mode)  mode: choose / Strike / Defend / random_nonbasic
#   ("transform", n, mode, upgrade)    ("transform_into", id, mode)    ("upgrade", n, mode) choose/random/all/Strike/Defend
#   ("downgrade", n)   ("duplicate_deck",)   ("enchant", ench, amount, n, target)
#   ("relic", n, rarity)  ("relic_id", id)  ("relic_from", [ids], best_of)  ("lose_relic",)
#   ("potion", n, rarity)  ("potion_id", id, n)  ("potion_slots", n)  ("lose_potion",)
#   ("fight", encounter class or "elite")   ("est", value, note)   ("note", text)
class Names:
    def __init__(self, gd):
        self.card, self.relic, self.potion, self.ench = {}, {}, {}, {}
        prio = {"defect": 0, "colorless": 1, "event": 2, "curse": 2}
        for k, c in sorted(gd["cards"].items(), key=lambda kv: prio.get(kv[1]["pool"], 5), reverse=True):
            self.card[c["name"].lower()] = k
        for k, r in gd["relics"].items():
            self.relic[r["name"].lower()] = k
        for k, p in gd["potions"].items():
            self.potion[p["name"].lower()] = k
        for k, e in gd["enchantments"].items():
            self.ench[clean(G.format_text(e.get("name", k.split(".")[-1]), {})).lower()] = k.split(".")[-1]

    def find_card(self, name):
        n = name.lower().strip()
        return self.card.get(n) or (self.card.get(n[:-1]) if n.endswith("s") else None)


def parse_ops(text, names):
    """Option / relic text -> ops. Returns (ops, unparsed text left over)."""
    t = clean(text)
    t = re.sub(r"^Upon pickup, ", "", t)
    ops, rest = [], t

    def eat(pat, fn, flags=0):
        nonlocal rest
        for m in list(re.finditer(pat, rest, flags)):
            r = fn(m)
            if r is not None:
                ops.extend(r if isinstance(r, list) else [r])
        rest = re.sub(pat, " ", rest, flags=flags)

    eat(r"[Ll]ose (\d+) Max HP", lambda m: ("maxhp", -int(m.group(1))))
    eat(r"(?:[Gg]ain (\d+) Max HP|raise your Max HP by (\d+))", lambda m: ("maxhp", int(m.group(1) or m.group(2))))
    eat(r"(?:[Ll]ose (\d+) HP|[Tt]ake (\d+) damage)", lambda m: ("hp", -int(m.group(1) or m.group(2))))
    eat(r"[Hh]eal to full HP", lambda m: ("heal_full",))
    eat(r"[Hh]eal (\d+)% of your HP", lambda m: ("heal_pct", int(m.group(1)) / 100))
    eat(r"[Hh]eal (\d+) HP", lambda m: ("heal", int(m.group(1))))
    eat(r"[Ll]ose ALL of your Gold|lose all Gold", lambda m: ("gold_all",))
    eat(r"(?:[Pp]ay|[Ll]ose) (\d+) Gold", lambda m: ("gold", -int(m.group(1))))
    eat(r"(?:[Gg]ain|[Oo]btain) (\d+) Gold", lambda m: ("gold", int(m.group(1))))
    eat(r"Upgrade 1 of your Strikes and 1 of your Defends",
        lambda m: [("upgrade", 1, "Strike"), ("upgrade", 1, "Defend")])
    eat(r"Transform 1 of your Strikes and 1 of your Defends",
        lambda m: [("transform", 1, "Strike", False), ("transform", 1, "Defend", False)])
    eat(r"Transform ALL Strikes and Defends", lambda m: [("transform", 99, "Strike", False), ("transform", 99, "Defend", False)])
    eat(r"Transform (\d+) cards, then Upgrade them", lambda m: ("transform", int(m.group(1)), "choose", True))
    eat(r"Upgrade ALL (?:of )?your cards", lambda m: ("upgrade", 99, "all"))
    eat(r"[Uu]pgrade (a|an|\d+) random cards?(?: in your Deck)?", lambda m: ("upgrade", _n(m.group(1)), "random"))
    eat(r"[Uu]pgrade (a|an|\d+) cards?(?: in your Deck)?", lambda m: ("upgrade", _n(m.group(1)), "choose"))
    eat(r"Downgrade (a|an|\d+) random cards?", lambda m: ("downgrade", _n(m.group(1))))
    eat(r"(?:[Tt]ransform (a|an|\d+) cards?(?: in your Deck)?|Choose a card to Transform)",
        lambda m: ("transform", _n(m.group(1) or "1"), "choose", False))
    eat(r"[Rr]emove (a|an|\d+) cards? from your Deck", lambda m: ("remove", _n(m.group(1)), "choose"))
    eat(r"[Oo]btain (a|an|\d+) random (Common |Uncommon |Rare )?Relics?(?: after \d+ combats)?",
        lambda m: ("relic", _n(m.group(1)), (m.group(2) or "").strip() or None))
    eat(r"[Pp]rocure (a|an|\d+) random (Common |Uncommon |Rare )?[Pp]otions?",
        lambda m: ("potion", _n(m.group(1)), (m.group(2) or "").strip() or None))
    eat(r"gain (\d+) potion slots? and", lambda m: ("potion_slots", int(m.group(1))))
    eat(r"gain (\d+) potion slots filled with random Potions",
        lambda m: [("potion_slots", int(m.group(1))), ("potion", int(m.group(1)), None)])
    eat(r"(?:[Gg]ain|[Oo]btain) (a|an|\d+) (Colorless )?card rewards?",
        lambda m: ("card_reward", _n(m.group(1)), "colorless" if m.group(2) else "char"))
    eat(r"Choose (\d+) of (\d+) random (Common )?cards to add to your Deck",
        lambda m: ("card_pick", int(m.group(1)), int(m.group(2)), "char", (m.group(3) or "").strip() or None, None))
    eat(r"choose (\d+) of (\d+) (Rare|Colorless) cards to add to your Deck",
        lambda m: ("card_pick", int(m.group(1)), int(m.group(2)),
                   "colorless" if m.group(3) == "Colorless" else "char", m.group(3) if m.group(3) == "Rare" else None, None))
    eat(r"obtain a random (Rare|Uncommon|Common) Card to add to your Deck",
        lambda m: ("card_random", 1, "char", m.group(1), None, False))
    eat(r"obtain (\d+) Common cards, (\d+) Uncommon cards, and (\d+) Rare card",
        lambda m: [("card_random", int(m.group(1)), "char", "Common", None, False),
                   ("card_random", int(m.group(2)), "char", "Uncommon", None, False),
                   ("card_random", int(m.group(3)), "char", "Rare", None, False)])

    def add_card(m):
        cnt = _n(m.group(1) or "1") or 1
        cid = names.find_card(m.group(2))
        return ("card", cid, cnt) if cid else None
    eat(r"[Aa]dd (?:(a|an|\d+) )?(?:additional )?([A-Z][\w'’\-]*(?: [A-Z][\w'’\-]*)*?)s? to your Deck", add_card)

    def receive(m):
        nm = m.group(1).strip()
        cid = names.find_card(nm)
        if cid:
            return ("card", cid, 1)
        rid = names.relic.get(nm.lower())
        return ("relic_id", rid) if rid else None
    eat(r"[Rr]eceive (?:the )?([A-Z][\w'’\-]*(?: [A-Z][\w'’\-]*)*)", receive)

    def obtain(m):
        nm = m.group(1).strip()
        rid = names.relic.get(nm.lower())
        if rid:
            return ("relic_id", rid)
        cid = names.find_card(nm)
        return ("card", cid, 1) if cid else None
    eat(r"[Oo]btain (?:the )?([A-Z][\w'’\-]*(?: [A-Z][\w'’\-]*)*)", obtain)

    def enchant(m):
        n = _n(m.group(1)) or 1
        target = {"card": "any", "cards": "any", "Attack": "Attack", "Skill": "Skill", "Power": "Power"}.get(m.group(2), "any")
        e = names.ench.get(m.group(3).lower())
        return ("enchant", e, int(m.group(4) or 0), n, target) if e else None
    eat(r"Enchant (a|an|\d+) (card|cards|Attack|Skill|Power)s? with ([A-Z][\w'’]*)(?: (\d+))?", enchant)
    rest = re.sub(r"[\s.,]+", " ", rest).strip()
    return ops, rest


# Events whose text hides the details, or that have several steps: effects from the event code.
DOLLS = ["RELIC.BING_BONG", "RELIC.DAUGHTER_OF_THE_WIND", "RELIC.MR_STRUGGLES"]
TRASH_RELICS = ["RELIC.DARKSTONE_PERIAPT", "RELIC.DREAM_CATCHER", "RELIC.HAND_DRILL"]
TRASH_CARDS = ["CARD.CALTROPS", "CARD.CLASH", "CARD.DISTRACTION", "CARD.DUAL_WIELD", "CARD.ENTRENCH",
               "CARD.HELLO_WORLD", "CARD.OUTMANEUVER", "CARD.REBOUND", "CARD.RIP_AND_TEAR", "CARD.STACK"]


def O(key, title, text, ops, **kw):
    return dict(key=key, title=title, text=text, ops=ops, **kw)


SPEC = {
    "ABYSSAL_BATHS": {"options": [
        O("ABSTAIN", "Abstain", "Heal 10 HP.", [("heal", 10)]),
        O("IMMERSE", "Immerse", "Gain 2 Max HP. Take 3 damage. (You can Linger for more, at rising damage.)",
          [("maxhp", 2), ("hp", -3)])]},
    "AMALGAMATOR": {"COMBINE_STRIKES": [("remove", 2, "Strike"), ("card", "CARD.ULTIMATE_STRIKE", 1)],
                    "COMBINE_DEFENDS": [("remove", 2, "Defend"), ("card", "CARD.ULTIMATE_DEFEND", 1)]},
    "BATTLEWORN_DUMMY": {"SETTING_1": [("fight", "BattlewornDummyEventV1Encounter"), ("potion", 1, None)],
                         "SETTING_2": [("fight", "BattlewornDummyEventV2Encounter"), ("upgrade", 2, "random")],
                         "SETTING_3": [("fight", "BattlewornDummyEventV3Encounter"), ("relic", 1, None)]},
    "BUGSLAYER": {"EXTERMINATION": [("card", "CARD.EXTERMINATE", 1)], "SQUASH": [("card", "CARD.SQUASH", 1)]},
    "BYRDONIS_NEST": {"TAKE": [("card", "CARD.BYRDONIS_EGG", 1),
                               ("est", 10, "the egg hatches at a rest site into Byrdpip, a pet that fights with you (estimate)")]},
    "COLORFUL_PHILOSOPHERS": {"DEFECT": [("card_pick", 1, 3, "char", None, None)] * 3,
                              "EQUALITY": [("relic_id", "RELIC.PRISMATIC_SHARD")],
                              **{c: [("card_pick", 1, 3, "other", None, None)] * 3
                                 for c in ("IRONCLAD", "SILENT", "NECROBINDER", "REGENT")}},
    "COLOSSAL_FLOWER": {"options": [
        O("EXTRACT_CURRENT_PRIZE_1", "Extract Nectar now", "Gain 35 Gold.", [("gold", 35)]),
        O("REACH_DEEPER_1", "Reach deeper once, then extract", "Lose 5 HP. Gain 75 Gold.", [("hp", -5), ("gold", 75)]),
        O("REACH_DEEPER_2", "Reach deeper twice, then extract", "Lose 11 HP. Gain 135 Gold.", [("hp", -11), ("gold", 135)]),
        O("POLLINOUS_CORE", "Go to the center", "Lose 18 HP in total. Obtain Pollinous Core.",
          [("hp", -18), ("relic_id", "RELIC.POLLINOUS_CORE")])]},
    "CRYSTAL_SPHERE": {"UNCOVER_FUTURE": [("gold", -75), ("est_fn", "divine", 3)],
                       "PAYMENT_PLAN": [("card", "CARD.DEBT", 1), ("est_fn", "divine", 6)]},
    "DENSE_VEGETATION": {"options": [
        O("TRUDGE_ON", "Trudge On", "Gain 61-99 Gold. Lose 8 HP.", [("hp", -8), ("gold", 80)]),
        O("REST", "Rest", "Heal like a rest site (30% Max HP), then fight some enemies.",
          [("heal_pct", 0.30), ("fight", "DenseVegetationEventEncounter")])]},
    "DOLL_ROOM": {"RANDOM": [("relic_from", DOLLS, 1)],
                  "TAKE_SOME_TIME": [("hp", -5), ("relic_from", DOLLS, 2)],
                  "EXAMINE": [("hp", -15), ("relic_from", DOLLS, 3)]},
    "DROWNING_BEACON": {"BOTTLE": [("potion_id", "POTION.GLOWWATER_POTION", 1)],
                        "CLIMB": [("relic_id", "RELIC.FRESNEL_LENS"), ("maxhp", -13)]},
    "ENDLESS_CONVEYOR": {"options": [
        O("OBSERVE_CHEF", "Observe the Chef", "Upgrade a random card.", [("upgrade", 1, "random")]),
        O("CAVIAR", "Caviar (if it comes by)", "Pay 40 Gold. Gain 4 Max HP.", [("gold", -40), ("maxhp", 4)]),
        O("CLAM_ROLL", "Clam Roll (if it comes by)", "Pay 40 Gold. Heal 10 HP.", [("gold", -40), ("heal", 10)]),
        O("FRIED_EEL", "Fried Eel (if it comes by)", "Pay 40 Gold. Add a random Colorless card.",
          [("gold", -40), ("card_random", 1, "colorless", None, None, False)]),
        O("JELLY_LIVER", "Jelly Liver (if it comes by)", "Pay 40 Gold. Transform a card.",
          [("gold", -40), ("transform", 1, "choose", False)]),
        O("SPICY_SNAPPY", "Spicy Snappy (if it comes by)", "Pay 40 Gold. Upgrade a random card.",
          [("gold", -40), ("upgrade", 1, "random")]),
        O("SUSPICIOUS_CONDIMENT", "Suspicious Condiment (if it comes by)", "Pay 40 Gold. Procure a random Potion.",
          [("gold", -40), ("potion", 1, None)]),
        O("SEAPUNK_SALAD", "Seapunk Salad (if it comes by)", "Pay 40 Gold. Add Feeding Frenzy.",
          [("gold", -40), ("card", "CARD.FEEDING_FRENZY", 1)])]},
    "FIELD_OF_MAN_SIZED_HOLES": {"ENTER_YOUR_HOLE": [("enchant", "PERFECT_FIT", 0, 1, "any")],
                                 "RESIST": [("remove", 2, "choose"), ("card", "CARD.NORMALITY", 1)]},
    "GRAVE_OF_THE_FORGOTTEN": {"ACCEPT": [("relic_id", "RELIC.FORGOTTEN_SOUL")],
                               "CONFRONT": [("card", "CARD.DECAY", 1), ("enchant", "SOULS_POWER", 0, 1, "Exhaust")]},
    "HUNGRY_FOR_MUSHROOMS": {"BIG_MUSHROOM": [("relic_id", "RELIC.BIG_MUSHROOM")],
                             "FRAGRANT_MUSHROOM": [("relic_id", "RELIC.FRAGRANT_MUSHROOM")]},
    "INFESTED_AUTOMATON": {"STUDY": [("card_random", 1, "char", None, "Power", False)],
                           "TOUCH_CORE": [("card_random", 1, "char", None, "zero", False)]},
    "LOST_WISP": {"CLAIM": [("card", "CARD.DECAY", 1), ("relic_id", "RELIC.LOST_WISP")], "SEARCH": [("gold", 60)]},
    "POTION_COURIER": {"GRAB_POTIONS": [("potion_id", "POTION.FOUL_POTION", 3)], "RANSACK": [("potion", 1, "Uncommon")]},
    "PUNCH_OFF": {"NAB": [("card", "CARD.INJURY", 1), ("relic", 1, None)],
                  "I_CAN_TAKE_THEM": [("fight", "PunchOffEventEncounter"), ("gold", 95), ("relic", 1, None),
                                      ("potion", 1, None)]},
    "RANWID_THE_ELDER": {"GOLD": [("gold", -100), ("relic", 1, None)], "POTION": [("lose_potion",), ("relic", 1, None)],
                         "RELIC": [("lose_relic",), ("relic", 2, None)]},
    "REFLECTIONS": {"SHATTER": [("duplicate_deck",), ("card", "CARD.BAD_LUCK", 1)],
                    "TOUCH_A_MIRROR": [("downgrade", 2), ("upgrade", 4, "random")]},
    "RELIC_TRADER": {k: [("lose_relic",), ("relic", 1, None)] for k in ("TOP", "MIDDLE", "BOTTOM")},
    "ROOM_FULL_OF_CHEESE": {"GORGE": [("card_pick", 2, 8, "char", "Common", None)],
                            "SEARCH": [("hp", -14), ("relic_id", "RELIC.CHOSEN_CHEESE")]},
    "ROUND_TEA_PARTY": {"ENJOY_TEA": [("relic_id", "RELIC.ROYAL_POISON"), ("heal_full",)],
                        "PICK_FIGHT": [("hp", -11), ("relic", 1, None)]},
    "SAPPHIRE_SEED": {"PLANT": [("enchant", "SOWN", 1, 1, "any")]},
    "SELF_HELP_BOOK": {"READ_THE_BACK": [("enchant", "SHARP", 2, 1, "Attack")],
                       "READ_PASSAGE": [("enchant", "NIMBLE", 2, 1, "Skill")],
                       "READ_ENTIRE_BOOK": [("enchant", "SWIFT", 2, 1, "Power")]},
    "SLIPPERY_BRIDGE": {"options": [
        O("OVERCOME", "Overcome", "A random non-Basic card shown is removed from your Deck.", [("remove", 1, "random_nonbasic")]),
        O("HOLD_ON_0", "Hold On once, then Overcome", "Lose 3 HP to re-roll which card is lost.",
          [("hp", -3), ("remove", 1, "random_nonbasic")])]},
    "SPIRALING_WHIRLPOOL": {"DRINK": [("heal_pct", 0.33)], "OBSERVE": [("enchant", "SPIRAL", 1, 1, "basic")]},
    "STONE_OF_ALL_TIME": {"LIFT": [("lose_potion",), ("maxhp", 10)],
                          "PUSH": [("hp", -6), ("enchant", "VIGOROUS", 8, 1, "Attack")]},
    "SUNKEN_STATUE": {"GRAB_SWORD": [("relic_id", "RELIC.SWORD_OF_STONE")]},
    "SYMBIOTE": {"APPROACH": [("enchant", "CORRUPTED", 0, 1, "Attack")]},
    "TABLET_OF_TRUTH": {"options": [
        O("SMASH", "Smash", "Heal 20 HP.", [("heal", 20)]),
        O("DECIPHER_1", "Decipher once", "Lose 3 Max HP. Upgrade a random card.", [("maxhp", -3), ("upgrade", 1, "random")]),
        O("DECIPHER_4", "Decipher 4 times", "Lose 12 Max HP. Upgrade 4 random cards.", [("maxhp", -12), ("upgrade", 4, "random")]),
        O("DECIPHER_5", "Decipher to the end", "Lose 15 Max HP. Upgrade ALL of your cards.",
          [("maxhp", -15), ("upgrade", 99, "all")])]},
    "TEA_MASTER": {"BONE_TEA": [("gold", -50), ("relic_id", "RELIC.BONE_TEA")],
                   "EMBER_TEA": [("gold", -150), ("relic_id", "RELIC.EMBER_TEA")],
                   "TEA_OF_DISCOURTESY": [("relic_id", "RELIC.TEA_OF_DISCOURTESY")]},
    "THE_FUTURE_OF_POTIONS": {"options": [
        O("POTION", "Insert a potion", "Lose a potion. Obtain an Upgraded card of a matching rarity and type.",
          [("lose_potion",), ("card_random", 1, "char", "Uncommon", None, True)])]},
    "THE_LANTERN_KEY": {"KEEP_THE_KEY": [("fight", "elite"), ("card", "CARD.LANTERN_KEY", 1),
                                         ("est_fn", "relics", 2, "the key opens War Historian Repy next act "
                                                                 "(2 relics + 2 potions, or History Course)")],
                        "RETURN_THE_KEY": [("gold", 100)]},
    "THE_LEGENDS_WERE_TRUE": {"NAB_THE_MAP": [("card", "CARD.SPOILS_MAP", 1),
                                              ("est_fn", "gold", 600, "Spoils Map marks a 600-gold site next act")]},
    "THIS_OR_THAT": {"PLAIN": [("hp", -6), ("gold", 55)], "ORNATE": [("card", "CARD.CLUMSY", 1), ("relic", 1, None)]},
    "TINKER_TIME": {"options": [
        O(f"{ty}_{r}", f"{nm}, then {r.title()}", f"Mad Science (1 energy): {base} {txt}",
          [("card", f"CARD.MAD_SCIENCE#{ty}:{r}", 1)] + ([("est_fn", "improvement")] if r == "IMPROVEMENT" else []),
          group=ty, group_title=f"{nm} ({kind})")
        for ty, nm, kind, base, riders in (
            ("ATTACK", "Weapon", "an Attack", "Deal 12 damage.", ("SAPPING", "VIOLENCE", "CHOKING")),
            ("SKILL", "Protector", "a Skill", "Gain 8 Block.", ("ENERGIZED", "WISDOM", "CHAOS")),
            ("POWER", "Gadget", "a Power", "", ("EXPERTISE", "CURIOUS", "IMPROVEMENT")))
        for r, txt in ((r, {"SAPPING": "Apply 2 Weak and 2 Vulnerable.", "VIOLENCE": "Hits 3 times.",
                            "CHOKING": "This turn, each card you play makes the enemy lose 6 HP.",
                            "ENERGIZED": "Gain 2 Energy.", "WISDOM": "Draw 3 cards.",
                            "CHAOS": "Add a random card to your hand; it's free this turn.",
                            "EXPERTISE": "Gain 2 Strength and 2 Dexterity.", "CURIOUS": "Powers cost 1 less.",
                            "IMPROVEMENT": "After each fight, Upgrade a random card."}[r]) for r in riders)]},
    "TRASH_HEAP": {"DIVE_IN": [("hp", -8), ("relic_from", TRASH_RELICS, 1)],
                   "GRAB": [("gold", 100), ("card_from", TRASH_CARDS)]},
    "TRIAL": {"options": [
        O("MERCHANT_GUILTY", "If the Merchant is on trial: Guilty", "Add Regret. Obtain 2 random Relics.",
          [("card", "CARD.REGRET", 1), ("relic", 2, None)], case="MERCHANT"),
        O("MERCHANT_INNOCENT", "If the Merchant is on trial: Innocent", "Add Shame. Upgrade 2 cards.",
          [("card", "CARD.SHAME", 1), ("upgrade", 2, "choose")], case="MERCHANT"),
        O("NOBLE_GUILTY", "If the Noble is on trial: Guilty", "Heal 10 HP.", [("heal", 10)], case="NOBLE"),
        O("NOBLE_INNOCENT", "If the Noble is on trial: Innocent", "Add Regret. Gain 300 Gold.",
          [("card", "CARD.REGRET", 1), ("gold", 300)], case="NOBLE"),
        O("NONDESCRIPT_GUILTY", "If a nobody is on trial: Guilty", "Add Doubt. Gain 2 card rewards.",
          [("card", "CARD.DOUBT", 1), ("card_reward", 2, "char")], case="NONDESCRIPT"),
        O("NONDESCRIPT_INNOCENT", "If a nobody is on trial: Innocent", "Add Doubt. Transform 2 cards.",
          [("card", "CARD.DOUBT", 1), ("transform", 2, "choose", False)], case="NONDESCRIPT")]},
    "UNREST_SITE": {"REST": [("heal_full",), ("card", "CARD.POOR_SLEEP", 1)]},
    "WAR_HISTORIAN_REPY": {"UNLOCK_CAGE": [("relic_id", "RELIC.HISTORY_COURSE")],
                           "UNLOCK_CHEST": [("potion", 2, None), ("relic", 2, None)]},
    "WATERLOGGED_SCRIPTORIUM": {"TENTACLE_QUILL": [("gold", -55), ("enchant", "STEADY", 0, 1, "any")],
                                "PRICKLY_SPONGE": [("gold", -99), ("enchant", "STEADY", 0, 2, "any")]},
    "WELCOME_TO_WONGOS": {"BARGAIN_BIN": [("gold", -100), ("relic", 1, "Common")],
                          "FEATURED_ITEM": [("gold", -200), ("relic", 1, "Rare")],
                          "MYSTERY_BOX": [("gold", -300), ("relic", 3, None)],
                          "LEAVE": [("downgrade", 1)]},
    "WOOD_CARVINGS": {"BIRD": [("transform_into", "CARD.PECK", "basic")],
                      "TORUS": [("transform_into", "CARD.TORIC_TOUGHNESS", "basic")],
                      "SNAKE": [("enchant", "SLITHER", 0, 1, "any")]},
}
SKIP_OPTIONS = {("SLIPPERY_BRIDGE", None), ("TRIAL", None)}
FIXED_PAGES = {"INITIAL", "ALL"}

# Relics that change the run outside combat (or only partly in it): rough value in HP-equivalent points.
# Each returns (value, note) from the evaluation context.
RELIC_EST = {
    "BlackStar": lambda c: (c.elites_left * c.relic_ev(), f"an extra relic from each of ~{c.elites_left:.0f} elites left"),
    "LavaRock": lambda c: ((c.relic_ev() if c.act == 0 else 0), "the act 1 boss drops a second relic"),
    "FishingRod": lambda c: (c.normals_left / 3 * c.upg_ev() * 0.6, "an upgrade every 3 normal fights"),
    "StoneHumidifier": lambda c: (c.rests_left * 5 * 1.4 * 0.6, "+5 Max HP at each rest you take"),
    "WarHammer": lambda c: (c.elites_left * 4 * c.upg_ev(random_=True) * 0.6, "4 random upgrades per elite killed"),
    "WingedBoots": lambda c: (8.0, "skip map paths 3 times (estimate)"),
    "FurCoat": lambda c: (min(8, c.F) * c.base_lost * 0.7, "8 future fights where enemies have 1 HP"),
    "DelicateFrond": lambda c: (c.F * c.pot_ev * 0.5, "free potions at the start of every combat"),
    "LordsParasol": lambda c: (c.shops_left * (3 * c.relic_ev() * 0.8 + c.pot_ev - 0.3 * c.good_card()),
                               "you get EVERYTHING in each shop: 3 relics, potions, and 7 cards (most of them dilute your deck)"),
    "SilverCrucible": lambda c: (3 * c.upg_ev() - c.relic_ev() * 0.5, "first 3 card rewards upgraded, first chest empty"),
    "ToyBox": lambda c: (1.5 * c.relic_ev(), "5 wax relics that melt one by one (estimate)"),
    "GoldenCompass": lambda c: (15.0 if c.act <= 1 else 0, "act 2 map becomes one special path (estimate)"),
    "Glitter": lambda c: (c.F / 3 * c.good_card() * 0.08, "card rewards come with Glam (replay once per combat)"),
    "Driftwood": lambda c: (c.F * 0.8 * c.good_card() * 0.08, "reroll each card reward once"),
    "PaelsWing": lambda c: (c.F * 0.4 * c.relic_ev() * 0.3, "trade card rewards for relics"),
    "PaelsLegion": lambda c: (c.F * 2.0, "doubles a card's block every few turns (estimate)"),
    "PaelsEye": lambda c: (c.F * 1.0, "one extra turn per combat after an empty turn (estimate)"),
    "DowsingRod": lambda c: (c.good_card() * 0.7, "Dowsing turns into Abundance after 5 more ? rooms (estimate)"),
    "MeatCleaver": lambda c: (c.rests_left * 3.0, "Cook at rest sites (estimate)"),
    "SealOfGold": lambda c: (-c.F * 15 * c.g, "spends ~15 gold per fight for the energy"),
    "Ectoplasm": lambda c: (-c.F * 17 * c.g, "no more gold income"),
    "Sozu": lambda c: (-c.F * 0.35 * c.pot_ev, "no more potions"),
    "PumpkinCandle": lambda c: (-c.F * 0.3 * c.energy_val, "the energy goes out after 5 combats unless rekindled"),
    "ChosenCheese": lambda c: (c.F * 1.0, "+1 Max HP after every fight"),
    "SwordOfStone": lambda c: (c.relic_ev() * 1.5 * min(1, c.elites_left / 5), "becomes a strong relic after 5 elites"),
    "BoneTea": lambda c: (3 * c.upg_ev() * 0.3, "upgraded starting hand for the next fights"),
    "TeaOfDiscourtesy": lambda c: (-1.5, "2 Dazed in your next fight"),
    "EmberTea": lambda c: (-c.F * 0.5 * c.str_val, "Strength only for the next few fights (simulated as every fight)"),
    "PrismaticShard": lambda c: (c.F * 0.15, "card rewards include other colours"),
    "Kaleidoscope": lambda c: (2 * c.good_card(pool="other"), "2 card rewards from other characters (estimate)"),
    "MassiveScroll": lambda c: (0.0, "multiplayer cards: no use in single player"),
    "DustyTome": lambda c: (c.good_card() * 1.3, "an Ancient card"),
    "SeaGlass": lambda c: (2 * c.good_card(pool="other"), "pick from 15 cards of another character"),
    "ArchaicTooth": lambda c: (c.good_card() * 1.2, "a starter card becomes its Ancient version"),
    "TouchOfOrobas": lambda c: (c.F * 1.0, "Cracked Core becomes its Ancient version"),
    "NeowsBones": lambda c: (2 * c.relic_ev() * 0.8 - 2.0 * c.F * 0.1, "2 random Neow relics and a random curse"),
    "SilkenTress": lambda c: (c.good_card() * 0.3, "first card reward enchanted with Glam"),
    "WongosMysteryTicket": lambda c: (3 * c.relic_ev(), "3 relics after 5 combats"),
    "DreamCatcher": lambda c: (c.rests_left * 0.4 * c.good_card() * 0.5, "a card reward when you rest (later cards matter less)"),
    "DarkstonePeriapt": lambda c: (3.0, "+6 Max HP whenever you get a curse"),
    "HandDrill": lambda c: (c.F * 0.5, "Vulnerable when you break block"),
    "FresnelLens": lambda c: (c.F * 0.3, "future block cards get Nimble 2"),
    "ForgottenSoul": lambda c: (c.F * 0.3, "1 damage per exhausted card"),
    "BingBong": lambda c: (c.F * 0.1, "cards you add come in pairs"),
    "DaughterOfTheWind": lambda c: (c.F * 0.8, "1 Block per attack played"),
    "LostWisp": lambda c: (c.F * 0.7, "8 damage to all enemies per Power played"),
}


def options_for(ev, names):
    """The choices to show for one event: [{key, title, text, ops, note, case}]."""
    spec = SPEC.get(ev["key"], {})
    if "options" in spec:
        out = [dict(o) for o in spec["options"]]
    else:
        out = []
        for o in ev["options"]:
            if o["page"] not in FIXED_PAGES:
                continue
            if ev["key"] == "ENDLESS_CONVEYOR":
                continue
            ops = spec.get(o["key"])
            left = ""
            if ops is None:
                ops, left = parse_ops(o["text"], names)
            out.append({"key": o["key"], "title": o["title"], "text": o["text"], "ops": list(ops),
                        "unparsed": left if re.search(r"[A-Za-z]{3}", left or "") else ""})
    gdn = names
    for o in out:
        o.setdefault("case", None)
        o.setdefault("unparsed", "")
        if re.search(r"\bX\b", o["title"] + " " + o["text"]):
            fill = None
            for op in o["ops"]:
                if op[0] == "relic_id":
                    fill = next((n for n, k in gdn.relic.items() if k == op[1]), None)
                elif op[0] == "card":
                    fill = next((n for n, k in gdn.card.items() if k == op[1]), None)
                elif op[0] == "lose_potion":
                    fill = "a potion"
                elif op[0] == "lose_relic":
                    fill = "a relic"
                elif op[0] == "enchant":
                    fill = op[1].replace("_", " ").title()
                if fill:
                    break
            if fill:
                fill = fill.title() if not fill.startswith("a ") else fill
                o["title"] = re.sub(r"\bX\b", fill, o["title"])
                o["text"] = re.sub(r"\bX\b", fill, o["text"], count=1)
    return out


def relic_ops(rid, gd, names):
    """A relic you pick up: its pickup effects (parsed from its text) + itself."""
    r = gd["relics"][rid]
    text = clean(G.format_text(r["text"], r["vars"]))
    ops = []
    if text.startswith("Upon pickup") or r["class"] in ("NutritiousOyster", "LoomingFruit", "BigMushroom"):
        first = re.split(r"(?<=\.)\s", text)[0] if r["class"] == "BigMushroom" else text
        ops, _ = parse_ops(first, names)
    special = {
        "LargeCapsule": [("relic", 2, None), ("card", "CARD.STRIKE_DEFECT", 1), ("card", "CARD.DEFEND_DEFECT", 1)],
        "NeowsBones": [], "CallingBell": [("card", "CARD.CURSE_OF_THE_BELL", 1), ("relic", 3, None)],
        "NeowsSacrifice": [("potion_id", "POTION.AMBERGRIS", 1), ("card", "CARD.GUILTY", 1)],
        "DistinguishedCape": [("card", "CARD.INJURY", 2), ("card", "CARD.APPARITION", 3)],
        "SereTalon": [("maxhp", -9), ("card", "CARD.WISH", 3)],
        "PaelsTooth": [("remove", 5, "choose"), ("est_fn", "upg", 5, "removed cards come back upgraded, one per fight")],
        "Claws": [("transform_into", "CARD.MAUL", "worst6")],
        "PaelsClaw": [("enchant", "GOOPY", 0, 99, "all_Defend")],
        "PaelsGrowth": [("enchant", "CLONE", 0, 1, "any")],
        "NutritiousSoup": [("enchant", "TEZCATARAS_EMBER", 3, 99, "all_Strike")],
        "BeautifulBracelet": [("enchant", "SWIFT", 2, 4, "random")],
        "TriBoomerang": [("enchant", "INSTINCT", 0, 3, "Attack")],
        "ElectricShrymp": [("enchant", "IMBUED", 0, 1, "Skill")],
        "BiiigHug": [("remove", 4, "choose"), ("est", -4.0, "a Soot is added each time you reshuffle (estimate)")],
        "Astrolabe": [("transform", 3, "choose", True)],
        "PandorasBox": [("transform", 99, "Strike", False), ("transform", 99, "Defend", False)],
        "CursedPearl": [("card", "CARD.GREED", 1), ("gold", 333)],
        "SilkenTress": [("gold_all",)],
        "HeftyTablet": [("card_pick", 1, 3, "char", "Rare", None), ("card", "CARD.INJURY", 1)],
        "LeafyPoultice": [("transform", 1, "Strike", False), ("transform", 1, "Defend", False), ("maxhp", -12)],
        "PrecariousShears": [("remove", 2, "choose"), ("hp", -16)],
        "LostCoffer": [("card_reward", 1, "char"), ("potion", 1, None)],
        "PhialHolster": [("potion_slots", 1), ("potion", 2, None)],
        "AlchemicalCoffer": [("potion_slots", 4), ("potion", 4, None)],
        "ScrollBoxes": [("card_bundle", 2)],
        "Kaleidoscope": [], "MassiveScroll": [], "DustyTome": [], "SeaGlass": [],
        "ArchaicTooth": [], "TouchOfOrobas": [],
        "LeadPaperweight": [("card_pick", 1, 2, "colorless", None, None)],
        "PreservedFog": [("remove", 3, "choose"), ("card", "CARD.FOLLY", 1)],
        "FurCoat": [], "ToyBox": [], "GoldenCompass": [],
        "Storybook": [("card", "CARD.BRIGHTEST_FLAME", 1)],
        "JewelryBox": [("card", "CARD.APOTHEOSIS", 1)],
        "BloodSoakedRose": [("card", "CARD.ENTHRALLED", 1)],
    }
    if r["class"] in special:
        ops = list(special[r["class"]])
    ops = [o for o in ops if o != ("relic_id", rid)]
    return [("relic_id", rid)] + ops


def ancient_options(ev, gd, names, char="defect"):
    out = []
    for rid in ev.get("relics", []):
        r = gd["relics"][rid]
        out.append({"key": rid, "title": r["name"], "text": clean(G.format_text(r["text"], r["vars"])),
                    "ops": relic_ops(rid, gd, names), "case": None, "unparsed": ""})
    return out


# --------------------------------------------------------------------------- #
# Run context
# --------------------------------------------------------------------------- #
GOLD_SCALE = 350   # gold has diminishing returns: the first few hundred buy the best things in shops


def gold_value(g_rate, before, after):
    """HP-equivalent value of going from `before` to `after` gold (concave: rich -> each gold is worth less)."""
    v = lambda x: g_rate * GOLD_SCALE * (1 - math.exp(-max(0, x) / GOLD_SCALE))
    return v(after) - v(before)


DECAY = 0.96   # a fight k fights from now counts 0.96^k: your deck keeps improving, so today's gains fade


def horizon(fights):
    """Fights left -> effective number of fights a deck/relic improvement keeps paying off."""
    return (1 - DECAY ** fights) / (1 - DECAY)


def fights_left(save):
    act = save.get("current_act_index", 0)
    a = save["acts"][act]
    height = (a.get("saved_map") or {}).get("height", 15)
    vis = save.get("visited_map_coords") or []
    row = vis[-1]["row"] if vis else 0
    return max(4.0, 0.55 * max(0, height - row) + 1 + 15 * max(0, 2 - act))


class Ctx:
    """Everything the valuation needs about the run, from the save + tier-list analysis."""

    def __init__(self, save, analysis=None, log=print):
        self.gd = G.load(lambda *a: None)
        S._init_pools()
        self.save = save
        self.names = Names(self.gd)
        sc = A.save_context(save)
        self.sc = sc
        self.asc, self.act = sc["asc"], sc["act"]
        self.analysis = analysis if analysis is not None else A.load(self.asc)
        p = save["players"][0]
        self.p = p
        self.char = (p.get("character_id", "") or "CHARACTER.DEFECT").split(".")[-1].lower()
        self.deck = [(c, u) for c, u in sc["deck"] if c.split("@")[0] in self.gd["cards"]]
        self.relics = tuple(sc["relics"])
        self.maxhp = sc["maxhp"]
        self.hp = sc["hp"] if sc["hp"] is not None else sc["maxhp"]
        self.gold = p.get("gold", 0)
        self.potions = [x["id"] for x in p.get("potions", [])]
        self.free_slots = max(0, p.get("max_potion_slot_count", 3) - len(self.potions))
        self.F_raw = fights_left(save)
        self.F = horizon(self.F_raw)
        rows_left = self.F_raw - 15 * max(0, 2 - self.act)
        self.elites_left = rows_left * 0.12 + 2.5 * max(0, 2 - self.act)
        self.normals_left = self.F_raw * 0.7
        self.rests_left = rows_left * 0.2 + 3 * max(0, 2 - self.act)
        self.shops_left = rows_left * 0.08 + 1.5 * max(0, 2 - self.act)
        self.jobkw = dict(energy=sc["energy"], slots=sc["slots"], relics=self.relics, seed=73, relic_maxhp=False)
        self.ctx = {"act": self.act, "maxhp": self.maxhp, "asc": self.asc}
        cards = (self.analysis or {}).get("cards", {})
        self.card_val = {k: v.get(f"a{self.act}", 0) for k, v in cards.items()}
        self.upg_val = {k: v.get("upg", 0.5) for k, v in cards.items()}
        self.pool = {}
        for rar in ("Common", "Uncommon", "Rare"):
            self.pool[rar] = [k for k, c in self.gd["cards"].items() if c["pool"] == self.char and c["rarity"] == rar]
        self.colorless = [k for k, c in self.gd["cards"].items()
                          if c["pool"] == "colorless" and c["rarity"] in ("Common", "Uncommon", "Rare")]
        self.other = [k for k, c in self.gd["cards"].items()
                      if c["pool"] in ("ironclad", "silent", "necrobinder", "regent") and c["rarity"] in ("Common", "Uncommon", "Rare")]
        self.fixed = {k for k, c in self.gd["cards"].items() if {"Eternal"} & set(c["keywords"])}
        self.mb = {}
        self.slope = 0.15
        try:
            self.mb = MB.adjusted(self.gd)
            sim = (self.analysis or {}).get("relics") or {}
            pts = [(self.mb[k]["delta"], v["sim"]) for k, v in sim.items() if k in self.mb and self.mb[k]["conf"] > 0.3]
            if len(pts) >= 8:
                xs, ys = zip(*pts)
                vx = statistics.pvariance(xs)
                if vx > 0:
                    mx, my = statistics.mean(xs), statistics.mean(ys)
                    self.slope = max(0.02, sum((x - mx) * (y - my) for x, y in pts) / len(pts) / vx)
        except Exception:
            pass
        pv = (self.analysis or {}).get("potions") or {}
        self.pot_val = dict(pv)
        by = collections.defaultdict(list)
        for k, q in self.gd["potions"].items():
            if q.get("rarity") in POTION_RARITY_W and k in pv:
                by[q["rarity"]].append(pv[k])
        self.pot_ev = sum(POTION_RARITY_W[r] * statistics.mean(v) for r, v in by.items()) if by else 2.0
        if "RELIC.SOZU" in self.relics:      # Sozu: you can't obtain potions, so they're worth nothing to you
            self.pot_ev, self.pot_val, self.free_slots = 0.0, {}, 0
        self._relic_ev = {}
        self._pick = {}
        self.g = 0.15            # gold value; refined by measure_removals()
        self.base_lost = 20.0
        self.removal_gain = {}   # (card, upg) -> HP/fight saved by removing it
        self.str_val = 1.0
        self.energy_val = 3.0

    # ---- values of things that are averaged rather than simulated ----
    def relic_value(self, rid):
        """HP-equivalent value of owning a relic for the rest of the run."""
        r = self.gd["relics"].get(rid)
        if not r:
            return 0.0, ""
        sim = ((self.analysis or {}).get("relics") or {}).get(rid)
        if r["class"] in RELIC_EST:
            v, note = RELIC_EST[r["class"]](self)
            base = (sim.get(f"a{self.act}", sim["sim"]) * self.F) if sim else 0.0
            return v + base, note
        if sim:
            return sim.get(f"a{self.act}", sim["sim"]) * self.F, ""
        d = (self.mb.get(rid) or {}).get("delta")
        if d is not None:
            return d * self.slope * self.F, f"from MetaBot win rate ({d:+.1f} pts)"
        return 0.0, "no data"

    def relic_extra(self, rid, effects_modelled):
        """Value of a relic beyond what the deck simulation already shows (combat relics are simulated)."""
        r = self.gd["relics"][rid]
        if r["class"] in RELIC_EST:
            return RELIC_EST[r["class"]](self)
        if r["class"] in S.SIM_RELICS or effects_modelled:
            return 0.0, ""
        d = (self.mb.get(rid) or {}).get("delta")
        if d is not None:
            return d * self.slope * self.F, f"not simulated; from its MetaBot win rate ({d:+.1f} pts)"
        return 0.0, "not simulated and no win-rate data"

    def next_relic(self, rarity):
        """The relic the game will hand out next for this rarity (relic_grab_bag in your save)."""
        lists = ((self.p.get("relic_grab_bag") or {}).get("relic_id_lists") or {})
        owned = set(self.relics)
        for rid in lists.get(rarity.lower(), []):
            if rid not in owned and rid in self.gd["relics"]:
                return rid
        return None

    def relic_ev(self, rarity=None):
        if rarity not in self._relic_ev:
            owned = set(self.relics)
            tot = 0.0
            for rar, w in RELIC_RARITY_W.items():
                if rarity and rar != rarity:
                    continue
                nxt = self.next_relic(rar)
                if nxt:                  # your save already decides the next relic of each rarity
                    v = self.relic_value(nxt)[0]
                else:
                    pool = [k for k, r in self.gd["relics"].items() if r.get("rarity") == rar and k not in owned]
                    vals = [self.relic_value(k)[0] for k in pool]
                    v = statistics.mean(vals) if vals else 0
                tot += (1 if rarity else w) * v
            self._relic_ev[rarity] = max(0.0, tot)
        return self._relic_ev[rarity]

    def upg_ev(self, random_=False):
        vals = sorted((self.upg_val.get(c, 0.5) for c, u in self.deck if not u), reverse=True)
        if not vals:
            return 0.0
        v = statistics.mean(vals) if random_ else statistics.mean(vals[:3])
        return v * self.F * 0.5

    def card_pick_ev(self, pool="char", n_from=3):
        """Expected value of the best of n random cards (what a card reward is worth), whole run."""
        key = (pool, n_from)
        if key not in self._pick:
            rng = random.Random(5)
            vals = []
            for _ in range(400):
                offer = [self.random_card(rng, pool) for _ in range(n_from)]
                dflt = {"Common": 0.5, "Uncommon": 1.5, "Rare": 3.0}
                vals.append(max(0.0, max(self.card_val.get(c, dflt.get(self.gd["cards"][c]["rarity"], 0.5)
                                                            * (0.4 if pool == "other" else 1.0)) for c in offer)))
            v = statistics.mean(vals) * self.F * 0.8
            self._pick[key] = v
        return self._pick[key]

    def good_card(self, pool="char"):
        return self.card_pick_ev(pool)

    def est_fn(self, name, *args):
        if name == "divine":
            n = args[0]
            return n * (12 * self.g + 0.25 * self.good_card() * 0.3 + 0.1 * self.relic_ev()), \
                f"Crystal Sphere: divine {n} times (gold, cards, potions, relics hidden on a grid; estimate)"
        if name == "relics":
            return args[0] * self.relic_ev() * 0.8, args[1]
        if name == "gold":
            return args[0] * self.g * 0.8, args[1]
        if name == "good_card":
            return self.good_card() * 1.2, args[1]
        if name == "improvement":
            n = min(8.0, self.F_raw * 0.6)          # it has to be drawn and played in a fight to work
            return n * self.upg_ev(random_=True) * 0.5, f"~{n:.0f} random upgrades over the fights left (estimate)"
        if name == "upg":
            return args[0] * self.upg_ev() * 0.6, args[1]
        return 0.0, name

    # ---- deck helpers ----
    def removable(self, deck):
        return [cu for cu in deck if cu[0] not in self.fixed]

    def removal_order(self, deck):
        """Cards you'd most like gone first (simulated removal gains; curses first)."""
        def key(cu):
            c = self.gd["cards"].get(cu[0].split("@")[0], {})
            if c.get("type") in ("Curse", "Status"):
                return -100
            if cu in self.removal_gain:
                return -self.removal_gain[cu]
            return self.card_val.get(cu[0], 0.0) + (2 if cu[1] else 0) - (3 if c.get("rarity") == "Basic" else 0)
        return sorted(self.removable(deck), key=key)

    def transform_order(self, deck):
        """Cards worth transforming first. Never curses/statuses: the game transforms a card into one from its own
        pool, so a curse only becomes another curse (CardFactory.GetDefaultTransformationOptions)."""
        return [cu for cu in self.removal_order(deck)
                if self.gd["cards"].get(cu[0].split("@")[0], {}).get("type") not in ("Curse", "Status", "Quest")]

    def transform_card(self, rng):
        """What a transform gives: any Common/Uncommon/Rare card of your character's pool, evenly."""
        return rng.choice(self.pool["Common"] + self.pool["Uncommon"] + self.pool["Rare"])

    def odds(self):
        return CARD_ODDS_A7 if self.asc >= 7 else CARD_ODDS

    def random_card(self, rng, pool="char", rarity=None, type_=None):
        if pool == "colorless":
            cands = self.colorless
        elif pool == "other":
            cands = self.other
        else:
            if rarity is None:
                x = rng.random()
                o = self.odds()
                rarity = "Common" if x < o[0] else "Uncommon" if x < o[0] + o[1] else "Rare"
            cands = self.pool[rarity]
        if type_ == "zero":
            cands = [k for k in cands if self.gd["cards"][k]["cost"] == 0] or cands
        elif type_:
            cands = [k for k in cands if self.gd["cards"][k]["type"] == type_] or cands
        if rarity and pool in ("colorless", "other"):
            cands = [k for k in cands if self.gd["cards"][k]["rarity"] == rarity] or cands
        return rng.choice(cands)

    def pick_best(self, offer):
        best = max(offer, key=lambda k: self.card_val.get(k, {"Common": 0.5, "Uncommon": 1.5, "Rare": 3.0}.get(
            self.gd["cards"][k]["rarity"], 0)))
        return best if self.card_val.get(best, 1.0) > 0.3 else None

    def enchant_target(self, deck, ench, target, used):
        cand = []
        for i, (c, u) in enumerate(deck):
            if i in used or "@" in c:
                continue
            gc = self.gd["cards"].get(c)
            if not gc or gc["type"] in ("Curse", "Status", "Quest"):
                continue
            t = S.tmpl(c, u)
            if target in ("Attack", "Skill", "Power") and gc["type"] != target:
                continue
            if target == "basic" and not (gc["rarity"] == "Basic" and ("Strike" in gc["name"] or "Defend" in gc["name"])):
                continue
            if target == "Exhaust" and "Exhaust" not in t["kw"]:
                continue
            g = t["g"]
            if ench in ("SHARP", "VIGOROUS", "INSTINCT", "CORRUPTED"):
                if "dmg" not in g:
                    continue
                score = g["dmg"] * g.get("hits", 1) * (2 if g.get("aoe") else 1)
            elif ench in ("NIMBLE", "ADROIT", "GOOPY"):
                score = g.get("block", 0) + 1
            elif ench == "SOWN":
                score = (t["cost"] if isinstance(t["cost"], int) else 1) + self.card_val.get(c, 0)
            else:
                score = self.card_val.get(c, 0) + (2 if gc["rarity"] != "Basic" else 0) + (1 if u else 0)
            cand.append((score, i))
        return max(cand)[1] if cand else None


# --------------------------------------------------------------------------- #
# Turning an option into outcomes
# --------------------------------------------------------------------------- #
def realize(ops, cx, rng):
    """Apply ops once (random parts drawn from rng). Returns an outcome dict (no combat simulated yet)."""
    deck = list(cx.deck)
    relics = list(cx.relics)
    hp, mx, gold = cx.hp, cx.maxhp, cx.gold
    out = {"relics_rand": [], "potions": 0, "pot_specific": [], "slots": 0, "est": [], "fights": [],
           "notes": [], "did": [], "lose_potion": False, "lose_relic": False, "random": False, "deck_changed": False,
           "relic_ids": [], "unaffordable": False}

    def card_name(cu):
        c, u = cu
        base = c.split("@")[0]
        n = cx.gd["cards"].get(base, {}).get("name", base)
        if "@" in c:
            n += f" ({c.split('@')[1].split(':')[0].replace('_', ' ').title()})"
        return n + ("+" if u else "")

    for op in ops:
        k = op[0]
        if k == "hp":
            hp = min(mx, hp + op[1])
        elif k == "maxhp":
            mx += op[1]
            hp = min(mx, hp + max(0, op[1])) if op[1] > 0 else min(hp, mx)
        elif k == "heal":
            hp = min(mx, hp + op[1])
        elif k == "heal_full":
            hp = mx
        elif k == "heal_pct":
            hp = min(mx, hp + int(mx * op[1]))
        elif k == "gold":
            gold += op[1]
            if gold < 0:
                out["unaffordable"] = True
        elif k == "gold_all":
            gold = 0
        elif k == "card" and op[1] == "CARD.GUILTY":     # leaves your deck after 5 combats
            out["est"].append((-5 * 1.5 * op[2], "Guilty is a dead card for 5 fights, then leaves"))
        elif k == "card":
            if op[1] in ("CARD.STRIKE_DEFECT", "CARD.DEFEND_DEFECT") and cx.char != "defect":
                kind_ = "STRIKE" if "STRIKE" in op[1] else "DEFEND"               # your character's Strike/Defend
                mine = next((c for c in S.STARTER.get(cx.char, []) if c.startswith("CARD." + kind_ + "_")), op[1])
                op = (op[0], mine) + tuple(op[2:])
            if op[1] in cx.gd["cards"] or op[1].startswith("CARD.MAD_SCIENCE#"):
                deck += [(op[1], False)] * op[2]
                out["deck_changed"] = True
                nm = cx.gd["cards"][op[1]]["name"] if op[1] in cx.gd["cards"] else S.tmpl(op[1])["name"]
                out["did"].append(f"+{nm}" + (f" x{op[2]}" if op[2] > 1 else ""))
        elif k == "card_from":
            out["random"] = True
            c = rng.choice([x for x in op[1] if x in cx.gd["cards"]])
            deck.append((c, False))
            out["deck_changed"] = True
            out["did"].append(f"+{cx.gd['cards'][c]['name']}")
        elif k in ("card_pick", "card_reward"):
            out["random"] = True
            if k == "card_pick":
                pick, of, pool, rar, typ = op[1:6]
            else:
                pick, of, pool, rar, typ = 1, 3, op[2], None, None
            for _ in range(op[1] if k == "card_reward" else 1):
                offer = list({cx.random_card(rng, pool, rar, typ) for _ in range(of)})
                for _ in range(pick):
                    b = cx.pick_best(offer) if offer else None
                    if b:
                        offer.remove(b)
                        deck.append((b, False))
                        out["deck_changed"] = True
                        out["did"].append(f"+{cx.gd['cards'][b]['name']}")
        elif k == "card_bundle":            # Scroll Boxes: n bundles of 2 Commons + 1 Uncommon, take one
            out["random"] = True
            bundles = [[cx.random_card(rng, "char", "Common"), cx.random_card(rng, "char", "Common"),
                        cx.random_card(rng, "char", "Uncommon")] for _ in range(op[1])]
            best = max(bundles, key=lambda b: sum(cx.card_val.get(c, 1.0) for c in b))
            deck += [(c, False) for c in best]
            out["deck_changed"] = True
            out["did"].append("+" + ", ".join(cx.gd["cards"][c]["name"] for c in best))
        elif k == "card_random":
            out["random"] = True
            for _ in range(op[1]):
                c = cx.random_card(rng, op[2], op[3], op[4])
                deck.append((c, bool(op[5])))
                out["deck_changed"] = True
                out["did"].append(f"+{cx.gd['cards'][c]['name']}{'+' if op[5] else ''}")
        elif k == "remove":
            n, mode = op[1], op[2]
            for _ in range(n):
                if mode == "random_nonbasic":
                    out["random"] = True
                    pool = [cu for cu in cx.removable(deck) if cx.gd["cards"].get(cu[0], {}).get("rarity") != "Basic"]
                    cu = rng.choice(pool) if pool else None
                elif mode in ("Strike", "Defend"):
                    pool = [cu for cu in deck if cx.gd["cards"].get(cu[0], {}).get("rarity") == "Basic"
                            and mode in cx.gd["cards"][cu[0].split("@")[0]]["name"]]
                    cu = sorted(pool, key=lambda x: x[1])[0] if pool else None
                else:
                    order = cx.removal_order(deck)
                    cu = order[0] if order else None
                if cu:
                    deck.remove(cu)
                    out["deck_changed"] = True
                    out["did"].append(f"-{card_name(cu)}")
        elif k == "transform":
            n, mode, up = op[1], op[2], op[3]
            for _ in range(n):
                if mode in ("Strike", "Defend"):
                    pool = [cu for cu in deck if cx.gd["cards"].get(cu[0], {}).get("rarity") == "Basic"
                            and mode in cx.gd["cards"][cu[0].split("@")[0]]["name"]]
                    cu = pool[0] if pool else None
                else:
                    order = cx.transform_order(deck)
                    cu = order[0] if order else None
                if not cu:
                    break
                out["random"] = True
                deck.remove(cu)
                c = cx.transform_card(rng)
                deck.append((c, bool(up)))
                out["deck_changed"] = True
                out["did"].append(f"{card_name(cu)}->{cx.gd['cards'][c]['name']}{'+' if up else ''}")
        elif k == "transform_into":
            cid, mode = op[1], op[2]
            n = 6 if mode == "worst6" else 1
            for _ in range(n):
                order = [cu for cu in cx.transform_order(deck) if cu[0] != cid]
                if mode == "basic":
                    order = [cu for cu in order if cx.gd["cards"].get(cu[0], {}).get("rarity") == "Basic"]
                if mode == "worst6":
                    order = [cu for cu in order if cx.gd["cards"].get(cu[0], {}).get("rarity") == "Basic"
                             or cx.gd["cards"].get(cu[0], {}).get("type") in ("Curse", "Status")]
                if not order or cid not in cx.gd["cards"]:
                    break
                deck.remove(order[0])
                deck.append((cid, False))
                out["deck_changed"] = True
                out["did"].append(f"{card_name(order[0])}->{cx.gd['cards'][cid]['name']}")
        elif k == "upgrade":
            n, mode = op[1], op[2]
            idx = [i for i, (c, u) in enumerate(deck) if not u and "@" not in c
                   and cx.gd["cards"].get(c, {}).get("type") not in ("Curse", "Status", "Quest")]
            if mode in ("Strike", "Defend"):
                idx = [i for i in idx if cx.gd["cards"][deck[i][0]]["rarity"] == "Basic" and mode in cx.gd["cards"][deck[i][0]]["name"]]
            if mode == "random":
                out["random"] = True
                rng.shuffle(idx)
            elif mode != "all":
                idx.sort(key=lambda i: -cx.upg_val.get(deck[i][0], 0.5))
            chosen = idx if mode == "all" else idx[:n]
            for i in chosen:
                deck[i] = (deck[i][0], True)
            if chosen:
                out["deck_changed"] = True
                out["did"].append("upgraded " + (f"all {len(chosen)} cards" if mode == "all" else
                                                 ", ".join(card_name((deck[i][0], False)) for i in chosen)))
        elif k == "downgrade":
            idx = [i for i, (c, u) in enumerate(deck) if u]
            rng.shuffle(idx)
            if idx:
                out["random"] = True
            for i in idx[:op[1]]:
                deck[i] = (deck[i][0], False)
                out["deck_changed"] = True
                out["did"].append(f"downgraded {card_name((deck[i][0], False))}")
        elif k == "duplicate_deck":
            deck = deck + deck
            out["deck_changed"] = True
            out["did"].append("deck duplicated")
        elif k == "enchant":
            ench, amt, n, target = op[1:5]
            if ench not in S.ENCHANT_MODELLED:
                out["est"].append((n * 0.15 * cx.F if n < 99 else 0.5 * cx.F,
                                   f"{ench.replace('_', ' ').title()} isn't simulated (estimate)"))
                continue
            used = set()
            if target.startswith("all_"):
                tag = target[4:]
                idx = [i for i, (c, u) in enumerate(deck) if cx.gd["cards"].get(c, {}).get("rarity") == "Basic"
                       and tag in cx.gd["cards"][c.split("@")[0]]["name"]]
            elif target == "random":
                out["random"] = True
                idx = [i for i, (c, u) in enumerate(deck) if "@" not in c
                       and cx.gd["cards"].get(c, {}).get("type") in ("Attack", "Skill", "Power")]
                rng.shuffle(idx)
                idx = idx[:n]
            else:
                idx = []
                for _ in range(n):
                    i = cx.enchant_target(deck, ench, target, used)
                    if i is None:
                        break
                    used.add(i)
                    idx.append(i)
            for i in idx:
                c, u = deck[i]
                deck[i] = (f"{c}@{ench}" + (f":{amt}" if amt else ""), u)
                out["deck_changed"] = True
            if idx:
                out["did"].append(f"{ench.replace('_', ' ').title()} on " +
                                  ", ".join(card_name((deck[i][0].split('@')[0], deck[i][1])) for i in idx[:4]) +
                                  ("..." if len(idx) > 4 else ""))
            else:
                out["notes"].append("no card can take this enchantment")
        elif k == "relic":
            for _ in range(op[1]):
                out["relics_rand"].append(op[2])
        elif k == "relic_id":
            rid = op[1]
            if rid in cx.gd["relics"]:
                out["relic_ids"].append(rid)
                if cx.gd["relics"][rid]["class"] in S.SIM_RELICS:
                    relics.append(rid)
                    out["deck_changed"] = True
        elif k == "relic_from":
            pool = [r for r in op[1] if r in cx.gd["relics"]]
            if pool:
                if op[2] >= len(pool):
                    choice = max(pool, key=lambda r: cx.relic_value(r)[0])
                else:
                    out["random"] = True
                    choice = max(rng.sample(pool, op[2]), key=lambda r: cx.relic_value(r)[0])
                out["relic_ids"].append(choice)
                if cx.gd["relics"][choice]["class"] in S.SIM_RELICS:
                    relics.append(choice)
                    out["deck_changed"] = True
                out["did"].append(f"got {cx.gd['relics'][choice]['name']}")
        elif k == "lose_relic":
            out["lose_relic"] = True
        elif k == "potion":
            out["potions"] += op[1]
        elif k == "potion_id":
            out["pot_specific"] += [op[1]] * op[2]
        elif k == "potion_slots":
            out["slots"] += op[1]
        elif k == "lose_potion":
            out["lose_potion"] = True
            if not cx.potions:
                out["unaffordable"] = True
        elif k == "fight":
            out["fights"].append((op[1], hp))
        elif k == "est":
            out["est"].append((op[1], op[2]))
        elif k == "est_fn":
            out["est"].append(cx.est_fn(*op[1:]))
        elif k == "note":
            out["notes"].append(op[1])
    # cards this option adds land upgraded if an egg covers their type (eggs you hold now or get here)
    have = collections.Counter(cx.deck)
    eggs_deck = []
    for cu in deck:
        if have[cu] > 0:
            have[cu] -= 1
            eggs_deck.append(cu)
        else:
            eggs_deck.append(A.added(cu, relics))
    deck = eggs_deck
    out.update(deck=deck, relics=tuple(relics), hp=hp, maxhp=mx, gold=gold)
    return out


# --------------------------------------------------------------------------- #
# Simulation jobs (run in worker processes)
# --------------------------------------------------------------------------- #
def _fight_job(args):
    deck, monsters, hp, maxhp, energy, slots, relics, kind, n, seed = args
    S._init_pools()
    ts = S.deck_templates(deck)
    lost = deaths = 0
    for i in range(n):
        rng = random.Random(seed * 7919 + i)
        if isinstance(monsters[0], list):
            mons = monsters[i % len(monsters)]
        else:
            mons = monsters
        cb = S.Combat(ts, mons, rng, hp, maxhp, energy, slots, relics, kind)
        won = cb.run()
        if won:
            lost += hp - max(0, cb.hp)
        else:
            lost += hp
            deaths += 1
    return lost / n, deaths / n


def _encounter_monsters(cx, enc_cls):
    enc = E.load(lambda *a: None)
    mons = enc["by_asc"][E.asc_key(cx.asc)]
    e = enc["encounters"].get(enc_cls)
    if e and all(m in mons for m in e["monsters"]):
        return [dict(mons[m], name=m) for m in e["monsters"]], e.get("kind", "normal")
    fl = S.fights_for(cx.act, cx.asc)
    kind = "elite" if enc_cls == "elite" or not fl.get("normal") else "normal"
    return [m for _, m in fl.get(kind, [])][:6], kind


def _hp_value(cx, hp0, hp1, mx0, mx1):
    """HP-equivalent value of going from hp0/mx0 to hp1/mx1 now."""
    v = 0.0
    dh = hp1 - hp0
    if dh < 0:
        frac = max(0, hp1) / max(1, mx1)
        v += dh * (1 + max(0.0, 0.5 - frac) * 2)
    else:
        # healing is worth more the lower you are, mirroring how losses are counted (death risk): from half HP up
        # it is 0.85 per HP, from near zero almost twice that
        frac = max(0, hp0) / max(1, mx0)
        v += dh * (0.85 + max(0.0, 0.5 - frac) * 2)
    v += (mx1 - mx0) * 0.55          # on top of the current HP it already added
    return v


GOLD_RELICS = {"RELIC.SEAL_OF_GOLD", "RELIC.ECTOPLASM"}      # relic extras priced in gold


def needs_removals(opts):
    """Whether any option needs the removal gains: to pick the card a remove/transform takes, or to price gold."""
    for o in opts:
        for op in o["ops"]:
            if op[0] in ("remove", "transform", "transform_into", "gold", "gold_all", "est_fn"):
                return True
            if op[0] == "relic_id" and op[1] in GOLD_RELICS:
                return True
    return False


def measure(cx, runner, removals=True):
    """Base deck (+ every possible removal when an option needs them): gives HP/fight now, removal gains and what gold
    is worth. The removal gains only order removals and set the gold rate, so with screening on they get one chunk of
    fights (paired with the base deck's first chunk) instead of all four."""
    uniq = sorted(set(cx.removable(cx.deck))) if removals else []
    rc = 1 if A.screening() else CHUNKS
    jobs = _chunk_jobs(cx, cx.deck)
    for cu in uniq:
        d = list(cx.deck)
        d.remove(cu)
        jobs += _chunk_jobs(cx, d)[:rc]
    out, _ = A.map_acts(runner, lambda a: jobs, A.act_plan(cx.save))   # this act + next act, real encounters
    cx.base_chunks = out[:CHUNKS]
    cx.base_lost = sum(cx.base_chunks) / CHUNKS
    base_rc = sum(cx.base_chunks[:rc]) / rc
    cx.removal_gain = {cu: base_rc - sum(out[CHUNKS + rc * i:CHUNKS + rc * (i + 1)]) / rc for i, cu in enumerate(uniq)}
    if not uniq:
        return cx.base_lost
    top = sorted(uniq, key=lambda cu: -cx.removal_gain[cu])[:2]
    if rc < CHUNKS:
        # the best of many quick estimates runs high: the two leaders get the other chunks, so the gold rate is fair
        more = []
        for cu in top:
            d = list(cx.deck)
            d.remove(cu)
            more += _chunk_jobs(cx, d)[rc:]
        o2, _ = A.map_acts(runner, lambda a: more, A.act_plan(cx.save))
        per = CHUNKS - rc
        for i, cu in enumerate(top):
            rest = o2[per * i:per * (i + 1)]
            cx.removal_gain[cu] = (cx.removal_gain[cu] * rc + sum(cx.base_chunks[rc:]) - sum(rest)) / CHUNKS
    best = max(cx.removal_gain[cu] for cu in top)
    price = (100 + 50 * (cx.p.get("extra_fields") or {}).get("card_shop_removals_used", 0)) if cx.asc >= 6 else 75
    per_gold = max(max(0.5, best) * cx.F / price, cx.card_pick_ev("char", 5) / 85)
    cx.g = min(0.45, max(0.08, 0.35 * per_gold))
    return cx.base_lost


REST_TITLES = {"HEAL": "Rest", "SMITH": "Smith", "DIG": "Dig", "HATCH": "Hatch", "COOK": "Cook", "LIFT": "Lift",
               "KINDLE": "Kindle", "CLONE": "Clone", "MEND": "Mend"}


def rest_options(option_ids, heal, relics):
    """A rest site's options as event options, so they are valued on the same HP scale as events. `heal` is what Rest
    heals in your game right now (relics included); `relics` are your relic ids. Options the simulator can't value
    (Lift, Kindle, Clone, Mend) are left out."""
    out = []
    for oid in option_ids:
        ops = {"HEAL": [("heal", max(0, int(heal)))] + ([("card_reward", 1, "char")] if "RELIC.DREAM_CATCHER" in relics else [])
                       + ([("maxhp", 5)] if "RELIC.STONE_HUMIDIFIER" in relics else [])
                       + ([("potion", 2, None)] if "RELIC.TINY_MAILBOX" in relics else []),
               "SMITH": [("upgrade", 1, "choose")],
               "DIG": [("relic", 1, None)],
               "HATCH": [("relic_id", "RELIC.BYRDPIP")],
               "COOK": [("remove", 2, "choose"), ("maxhp", 5)]}.get(oid)
        if ops:
            out.append({"key": oid, "title": REST_TITLES.get(oid, oid.title()), "text": "", "ops": ops, "case": None,
                        "unparsed": ""})
    return out


def evaluate(save, event_id=None, option_keys=None, relic_ids=None, log=print, analysis=None, runner=None, custom=None):
    """Simulate every option of an event (or a list of Ancient relics, or `custom` = (event dict, options)).
    Returns a result dict."""
    data = load(log)
    cx = Ctx(save, analysis, log)
    if custom is not None:
        ev, opts = custom
    elif relic_ids is not None:
        ev = {"id": "ANCIENT", "name": "Ancient blessing", "key": "ANCIENT", "ancient": True, "relics": list(relic_ids)}
        opts = ancient_options(ev, cx.gd, cx.names, cx.char)
    else:
        ev = data["events"][event_id]
        opts = ancient_options(ev, cx.gd, cx.names, cx.char) if ev["ancient"] else options_for(ev, cx.names)
    if option_keys:
        opts = [o for o in opts if o["key"] in option_keys]
    own = runner is None
    run = runner or A.Runner(lambda *a: None)
    if own:
        run.__enter__()
    try:
        measure(cx, run, removals=needs_removals(opts))
        plans = []
        jobs = []
        fjobs = []
        for o in opts:
            k = K_RANDOM if any(op[0] in ("card_pick", "card_reward", "card_random", "card_from", "transform", "relic_from",
                                          "card_bundle",
                                          "downgrade") or (op[0] in ("upgrade", "remove") and op[2] in ("random", "random_nonbasic"))
                                or (op[0] == "enchant" and op[4] == "random") for op in o["ops"]) else 1
            samples = [realize(o["ops"], cx, random.Random(1000 + 17 * i)) for i in range(k)]
            sj = []
            for i, smp in enumerate(samples):
                if not smp["deck_changed"]:
                    sj.append(None)
                elif k == 1:                    # one outcome: all chunks, paired with the base deck chunk by chunk
                    sj.append((len(jobs), None))
                    jobs += _chunk_jobs(cx, smp["deck"], smp["relics"])
                else:                           # random outcomes: more outcomes beat more fights per outcome
                    sj.append((len(jobs), i % CHUNKS))
                    jobs.append(_chunk_jobs(cx, smp["deck"], smp["relics"])[i % CHUNKS])
            fj = []
            for enc_cls, hp_at in samples[0]["fights"]:
                mons, kind = _encounter_monsters(cx, enc_cls)
                fjobs.append((cx.deck, mons, max(1, hp_at), samples[0]["maxhp"], cx.sc["energy"], cx.sc["slots"],
                              cx.relics, kind, 150, 5))
                fj.append(len(fjobs) - 1)
            plans.append((o, samples, sj, fj))
        out = A.map_acts(run, lambda a: jobs, A.act_plan(cx.save))[0] if jobs else []
        fout = list(run.pool.map(_fight_job, fjobs)) if (fjobs and run.pool) else [_fight_job(j) for j in fjobs]
    finally:
        if own:
            run.__exit__(None, None, None)
    rows = []
    for o, samples, sj, fj in plans:
        parts = collections.defaultdict(list)
        notes = []
        did = collections.Counter()
        lethal = False
        chunk_d = [[] for _ in range(CHUNKS)]
        for smp, j in zip(samples, sj):
            if j is not None and j[1] is None:
                ds = [cx.base_chunks[k] - out[j[0] + k] for k in range(CHUNKS)]
                for k in range(CHUNKS):
                    chunk_d[k].append(ds[k])
                per = sum(ds) / CHUNKS
            elif j is not None:
                per = cx.base_chunks[j[1]] - out[j[0]]
                chunk_d[j[1]].append(per)
            else:
                per = 0.0
            parts["deck"].append(per * cx.F)
            parts["per"].append(per)
            hp1 = smp["hp"]
            fight_v = 0.0
            for fi in fj:
                loss, pdeath = fout[fi]
                fight_v -= loss * (1 + max(0.0, 0.5 - (hp1 - loss) / max(1, smp["maxhp"])) * 2)
                fight_v -= pdeath * (smp["maxhp"] + 30)
                hp1 = max(1, hp1 - loss)
                if pdeath > 0.25:
                    notes.append(f"the fight kills the bot in {pdeath * 100:.0f}% of tries")
            parts["fight"].append(fight_v)
            if smp["hp"] <= 0:
                lethal = True
            parts["hp"].append(_hp_value(cx, cx.hp, smp["hp"], cx.maxhp, smp["maxhp"]))
            parts["gold"].append(gold_value(cx.g, cx.gold, smp["gold"]))
            rv = sum(cx.relic_ev(r) for r in smp["relics_rand"])
            modelled = any(op[0] != "relic_id" for op in o["ops"])
            for rid in smp["relic_ids"]:
                v, note = cx.relic_extra(rid, modelled and len(smp["relic_ids"]) == 1)
                rv += v
                if note:
                    notes.append(f"{cx.gd['relics'][rid]['name']}: {note}")
            if smp["lose_relic"]:
                rv -= cx.relic_ev() * 0.8
            parts["relic"].append(rv)
            free = cx.free_slots + smp["slots"] - (1 if smp["lose_potion"] else 0) * 0
            pots = [cx.pot_ev] * smp["potions"] + [cx.pot_val.get(p, cx.pot_ev) for p in smp["pot_specific"]]
            pots.sort(reverse=True)
            pv = sum(pots[:max(0, free)]) + 0.3 * sum(pots[max(0, free):])
            if smp["lose_potion"]:
                pv -= min((cx.pot_val.get(p, cx.pot_ev) for p in cx.potions), default=cx.pot_ev)
            pv += smp["slots"] * cx.pot_ev * 1.5
            parts["potion"].append(pv)
            parts["est"].append(sum(v for v, _ in smp["est"]))
            notes += [n for _, n in smp["est"] if n] + smp["notes"]
            for d in smp["did"]:
                did[d] += 1
        mean = {k: statistics.mean(v) for k, v in parts.items()}
        total = sum(v for k, v in mean.items() if k != "per")
        noise = 0.0                       # 2 standard errors of the deck part, from the paired chunks
        cm = [sum(x) / len(x) for x in chunk_d if x]
        if len(cm) >= 2:
            mu = sum(cm) / len(cm)
            noise = 2 * (sum((x - mu) ** 2 for x in cm) / (len(cm) - 1)) ** 0.5 / len(cm) ** 0.5 * cx.F
        unaffordable = any(s["unaffordable"] for s in samples)
        locked = "not enough gold" if unaffordable and any(s["gold"] < 0 for s in samples) else \
                 ("needs a potion" if unaffordable else "")
        if lethal:
            locked = "would kill you"
        rows.append({"key": o["key"], "title": o["title"], "text": o["text"], "case": o.get("case"), "group": o.get("group"),
                     "total": total if not locked else -999, "parts": mean, "per": mean.get("per", 0.0), "noise": noise,
                     "notes": list(dict.fromkeys(notes))[:4], "unparsed": o.get("unparsed", ""),
                     "did": [d for d, _ in did.most_common(3)], "random": len(samples) > 1, "locked": locked})
    steps = []
    groups = {}
    for o, r in zip(opts, rows):
        if o.get("group"):
            groups.setdefault(o["group"], {"title": o.get("group_title", o["group"]), "rows": []})["rows"].append(r)
    for gk, gv in groups.items():
        vals = [r["total"] for r in gv["rows"]]
        pairs = [max(a, b) for i, a in enumerate(vals) for b in vals[i + 1:]]      # the game offers 2 of the 3
        steps.append({"group": gk, "title": gv["title"], "expected": sum(pairs) / len(pairs) if pairs else max(vals),
                      "riders": sorted(((r["title"].split(", then ")[-1], r["total"]) for r in gv["rows"]),
                                       key=lambda x: -x[1])})
    steps.sort(key=lambda x: -x["expected"])
    return {"event": ev, "rows": rows, "steps": steps, "hp": cx.hp, "maxhp": cx.maxhp, "gold": cx.gold, "F": cx.F, "F_raw": cx.F_raw,
            "g": cx.g,
            "base": cx.base_lost, "asc": cx.asc, "act": cx.act, "has_analysis": cx.analysis is not None,
            "relic_ev": cx.relic_ev(), "pot_ev": cx.pot_ev,
            "next_relics": [(r, cx.gd["relics"][x]["name"]) for r in ("Common", "Uncommon", "Rare") if (x := cx.next_relic(r))]}


def report(res):
    ev = res["event"]
    head = "ANCIENT BLESSING" if ev.get("ancient") else "EVENT"
    L = [f"{head}: {ev['name']}" + (f" ({ev['epithet']})" if ev.get("epithet") else "")
         + f"   - act {res['act'] + 1}, A{res['asc']}, HP {res['hp']}/{res['maxhp']}, {res['gold']} gold, "
           f"~{res['F_raw']:.0f} fights left",
         f"Your deck loses {res['base']:.1f} HP per fight now (simulated). 1 gold is worth ~{res['g']:.2f} HP here; "
         f"a random relic ~{res['relic_ev']:.0f}, a potion ~{res['pot_ev']:.1f}."]
    if res.get("next_relics"):
        L.append("Next relics in your save: " + ", ".join(f"{r}: {n}" for r, n in res["next_relics"]))
    L.append("")
    rows = sorted(res["rows"], key=lambda r: -r["total"])
    if res.get("steps"):
        b = res["steps"][0]
        L.append(f"STEP 1 - pick {b['title']}: expected {b['expected']:+.0f} (the next screen offers 2 of its 3 bonuses at random)")
        for st in res["steps"]:
            L.append(f"   {st['title']:22} expected {st['expected']:+5.0f}   bonuses: " +
                     ", ".join(f"{n} {v:+.0f}" for n, v in st["riders"]))
        L.append("STEP 2 - of the two bonuses you're offered, take the one higher in that list.")
        L.append("")
    cases = [r["case"] for r in rows if r["case"]]
    if cases:
        L.append("The case is random once you Accept; best decision for each case:")
        for case in dict.fromkeys(cases):
            best = max((r for r in rows if r["case"] == case), key=lambda r: r["total"])
            L.append(f"  {case.title():12} -> {best['title'].split(': ')[-1]}  ({best['total']:+.0f})")
        L.append("")
    elif rows and rows[0]["total"] > -999:
        b = rows[0]
        L.append(f"BEST: {b['title']}   ({b['total']:+.0f})")
        if len(rows) > 1 and rows[1]["total"] > -999 and b["total"] - rows[1]["total"] < 5:
            L.append(f"  (close call with {rows[1]['title']}: {rows[1]['total']:+.0f}; differences under ~5 are noise)")
        L.append("")
    L.append(f"{'value':>6}  option")
    for r in rows:
        val = f"{r['total']:+6.0f}" if not r["locked"] else "    --"
        L.append(f"{val}  {r['title']}" + (f"   [{r['locked']}]" if r["locked"] else "")
                 + (f"   (+/- {r['noise']:.0f})" if r.get("noise", 0) >= 1 and not r["locked"] else ""))
        L.append(f"        {r['text']}")
        p = r["parts"]
        bits = []
        if abs(p.get("deck", 0)) >= 0.5:
            bits.append(f"deck {r['per']:+.1f} HP/fight = {p['deck']:+.0f}")
        for k, lab in (("hp", "HP"), ("fight", "fight"), ("gold", "gold"), ("relic", "relics"), ("potion", "potions"),
                       ("est", "other")):
            if abs(p.get(k, 0)) >= 0.5:
                bits.append(f"{lab} {p[k]:+.0f}")
        if bits:
            L.append("        = " + ", ".join(bits))
        if r["did"]:
            L.append(f"        {'typical result' if r['random'] else 'does'}: " + "; ".join(r["did"]))
        for n in r["notes"]:
            L.append(f"        note: {n}")
        if r["unparsed"]:
            L.append(f"        (not modelled: {r['unparsed']})")
    L.append("")
    L.append("value = HP-equivalent points over the rest of the run: deck changes are simulated against this act's")
    L.append(f"enemies (HP saved per fight x ~{res['F']:.0f} effective fights: later fights count less as your deck")
    L.append("improves), HP/gold/relics/potions are converted as shown above.")
    L.append("Random outcomes (card picks, transforms, random upgrades) are averaged over several draws.")
    if not res["has_analysis"]:
        L.append("(Run the Tier lists analysis for your ascension for better card picks and relic values.)")
    return "\n".join(L)


# --------------------------------------------------------------------------- #
# The run: upcoming events, the act's Ancient, and saved choices
# --------------------------------------------------------------------------- #
def act_info(save):
    act = save.get("current_act_index", 0)
    rooms = save["acts"][act].get("rooms", {})
    return act, rooms.get("ancient_id"), rooms.get("event_ids", []), rooms.get("events_visited", 0)


def upcoming_events(save, n=None):
    act, _, ids, visited = act_info(save)
    out = ids[visited:] + ids[:visited]
    return out[:n] if n else out


def ancient_pending(save, data=None):
    """True while this act's Ancient blessing hasn't been taken (you're at the start of the act)."""
    data = data or load(lambda *a: None)
    act, anc, _, _ = act_info(save)
    if not data or not anc or anc not in data["events"]:
        return False
    pool = set(data["events"][anc].get("relics", []))
    owned = {r["id"] for r in save["players"][0].get("relics", [])}
    if pool & owned:
        return False
    return not any(v.get("row", 0) >= 1 for v in save.get("visited_map_coords") or [])


def floor_now(save):
    vis = save.get("visited_map_coords") or []
    return 17 * save.get("current_act_index", 0) + (max((v.get("row", 0) for v in vis), default=0))


def next_events(save, data=None):
    """Upcoming events in the order the game will hand them out, with whether each is allowed right now."""
    data = data or load(lambda *a: None)
    act = save.get("current_act_index", 0)
    p = save["players"][0]
    out = []
    for eid in upcoming_events(save):
        ev = data["events"].get(eid) if data else None
        if not ev:
            out.append((eid, None))
            continue
        out.append((eid, allowed(ev["allow"], act, p.get("gold", 0), p.get("current_hp", 0), p.get("max_hp", 1),
                                 len(p.get("potions", [])), floor_now(save))))
    return out


def run_key(save):
    return str(save.get("start_time", ""))


def load_choices(save):
    try:
        d = json.loads(CHOICES.read_text(encoding="utf-8"))
    except Exception:
        d = {}
    if d.get("run") != run_key(save):
        d = {"run": run_key(save), "events": {}, "ancient": {}, "offered": {}}
    d.setdefault("events", {})
    d.setdefault("ancient", {})
    d.setdefault("offered", {})
    return d


def save_choices(d):
    CHOICES.parent.mkdir(exist_ok=True)
    CHOICES.write_text(json.dumps(d, indent=1), encoding="utf-8")


def allowed(rule, act, gold, hp, maxhp, pots, floor=99):
    if rule.get("never"):
        return False
    for op, n in rule.get("act", []):
        if not {"<": act < n, ">": act > n, "==": act == n, ">=": act >= n, "<=": act <= n, "!=": act != n}[op]:
            return False
    if gold < rule.get("gold", 0) or hp < rule.get("hp", 0) or pots < rule.get("potions", 0):
        return False
    if rule.get("hp_frac_max") and hp > maxhp * rule["hp_frac_max"]:
        return False
    if floor < rule.get("floor", 0):
        return False
    return True


# ---- quick valuation for the route planner (no simulation inside a simulation) ----
def route_data(save, analysis, rctx):
    """Event queue, option effects and quick values for sts_routes.run_path."""
    data = load(lambda *a: None)
    if not data:
        return None
    gd = G.load(lambda *a: None)
    names = Names(gd)
    cx = Ctx(save, analysis, lambda *a: None)
    ch = load_choices(save)
    act, anc, _, _ = act_info(save)
    queue = []
    for eid in upcoming_events(save):
        ev = data["events"].get(eid)
        if not ev:
            continue
        queue.append({"id": eid, "name": ev["name"], "allow": ev["allow"],
                      "options": [o for o in options_for(ev, names) if not o.get("unparsed")] or options_for(ev, names),
                      "choice": ch["events"].get(eid)})
    ancient = None
    if anc and anc in data["events"]:
        ev = data["events"][anc]
        ancient = {"id": anc, "name": ev["name"], "options": ancient_options(ev, gd, names),
                   "choice": ch["ancient"].get(str(act)), "offered": ch["offered"].get(str(act))}
    relic_q = {}
    sim = (cx.analysis or {}).get("relics") or {}
    for q in queue + ([ancient] if ancient else []):
        for o in q["options"]:
            others = any(op[0] != "relic_id" for op in o["ops"])
            for op in o["ops"]:
                if op[0] == "relic_id" and op[1] in gd["relics"]:
                    v, _ = cx.relic_extra(op[1], others)
                    if op[1] in sim:
                        v += sim[op[1]].get(f"a{cx.act}", sim[op[1]]["sim"]) * cx.F
                    relic_q[op[1]] = v
    enc_fights = {}
    for q in queue:
        for o in q["options"]:
            for op in o["ops"]:
                if op[0] == "fight" and op[1] not in enc_fights:
                    enc_fights[op[1]] = _encounter_monsters(cx, op[1])
    return {"queue": queue, "ancient": ancient, "ancient_pending": ancient_pending(save, data), "g": cx.g, "relic_ev": cx.relic_ev(), "pot_ev": cx.pot_ev,
            "F": cx.F, "relic_q": relic_q, "enc_fights": enc_fights, "upg_ev": cx.upg_ev() / max(1, cx.F),
            "good_card": cx.good_card() / max(1, cx.F), "act": act}


def quick_value(ops, st, rctx, ed):
    """Fast HP-equivalent value of ops for a simulated run state (route planner)."""
    F = ed["F"]
    hp, mx, gold = st["hp"], st["maxhp"], st["gold"]
    v = 0.0
    for op in ops:
        k = op[0]
        if k == "hp":
            hp2 = hp + op[1]
            if hp2 <= 0:
                return -1e9
            v += op[1] * (1 + max(0.0, 0.5 - hp2 / mx) * 2)
            hp = hp2
        elif k == "maxhp":
            v += op[1] * 1.4
            mx += op[1]
            hp = min(mx, hp + max(0, op[1]))
        elif k in ("heal", "heal_full", "heal_pct"):
            amt = mx if k == "heal_full" else op[1] if k == "heal" else int(mx * op[1])
            gain = min(amt, mx - hp)
            v += gain * 0.85 * (1.5 if hp < mx * 0.4 else 1.0)
            hp += gain
        elif k == "gold":
            if gold + op[1] < 0:
                return -1e9
            v += gold_value(ed["g"], gold, gold + op[1])
            gold += op[1]
        elif k == "gold_all":
            v += gold_value(ed["g"], gold, 0)
            gold = 0
        elif k == "card":
            if rctx["ctype"].get(op[1]) in ("Curse", "Status"):
                v -= 2.0 * F * 0.4 * op[2]
            else:
                v += rctx["value"].get(op[1], 1.0) * F * 0.5 * op[2]
        elif k in ("card_pick", "card_reward", "card_random", "card_from", "card_bundle"):
            n = op[1] if k != "card_from" else 1
            v += n * ed["good_card"] * F * (0.6 if k == "card_pick" else 0.45 if k == "card_reward" else 0.25)
        elif k == "remove":
            v += min(op[1], 3) * 2.0 * F * 0.5
        elif k == "transform":
            v += min(op[1], 3) * 1.5 * F * 0.4
        elif k == "transform_into":
            v += 1.0 * F * 0.3
        elif k == "upgrade":
            v += min(op[1], 8) * ed["upg_ev"] * F * (0.6 if op[2] == "random" else 1.0)
        elif k == "downgrade":
            v -= op[1] * ed["upg_ev"] * F * 0.6
        elif k == "enchant":
            v += min(op[3], 4) * 0.8 * F * 0.3
        elif k in ("relic", "relic_from"):
            v += (op[1] if k == "relic" else 1) * ed["relic_ev"]
        elif k == "relic_id":
            v += ed["relic_q"].get(op[1], ed["relic_ev"] * 0.8)
        elif k == "lose_relic":
            v -= ed["relic_ev"] * 0.8
        elif k in ("potion", "potion_id"):
            v += (op[1] if k == "potion" else op[2]) * ed["pot_ev"] * (1 if len(st["potions"]) < st["pot_slots"] else 0.3)
        elif k == "lose_potion":
            if not st["potions"]:
                return -1e9
            v -= ed["pot_ev"]
        elif k == "fight":
            v -= 12.0
        elif k == "est":
            v += op[1]
        elif k == "est_fn":
            v += ed["relic_ev"] * 0.5 if op[1] == "relics" else 5.0
    return v


def main():
    import sts_save_reader as R
    sv = R.load_save(R.find_current_save())
    data = load()
    act, anc, ids, vis = act_info(sv)
    if len(sys.argv) > 1:
        eid = sys.argv[1] if sys.argv[1].startswith("EVENT.") else "EVENT." + sys.argv[1].upper()
        print(report(evaluate(sv, eid)))
        return
    if anc and ancient_pending(sv, data):
        ev = data["events"][anc]
        print(f"Act {act + 1} Ancient: {ev['name']} - all {len(ev['relics'])} possible blessings ranked:")
        print(report(evaluate(sv, anc)))
        print()
    nxt = [e for e, ok in next_events(sv, data) if ok]
    if nxt:
        print(report(evaluate(sv, nxt[0])))


if __name__ == "__main__":
    main()
