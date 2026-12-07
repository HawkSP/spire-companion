"""Monte-Carlo combat simulator for the Defect (other characters' cards run on a generic
damage/block/draw/energy interpreter).

Rules copied from the decompiled game (v0.111.1):
  * orbs: Lightning 3 / evoke 8 (random enemy), Frost 2 block / evoke 5, Dark +6 per turn,
    evoke = stored value to lowest-HP enemy (Focus does not touch the evoke), Plasma 1 energy
    at turn start / evoke 2, Glass 4 to ALL (drops by 1 each trigger) / evoke 2x passive.
  * Focus adds to every passive/evoke except Plasma, floored at 0. Orb damage ignores
    Vulnerable and Strength. Passives fire at end of your turn (Plasma at start).
  * Channel with full slots evokes the oldest orb ("rightmost"), Dualcast & co. evoke it.
  * Vulnerable x1.5, Weak x0.75, Frail x0.75 block. Starter: 4 Strike, 4 Defend, Zap,
    Dualcast, Cracked Core (1 Lightning at combat start), 3 orb slots, 75 HP.
Enemies are the real monsters of each act (sts_encounters) cycling their moves in order.
The player is a greedy one-card-lookahead bot, so absolute numbers are pessimistic;
what matters is the *difference* between decks under the same random seeds.
"""
import math
import random
import sys
import re
import time

import sts_encounters as E
import sts_gamedata as G

ORB = {"Lightning": "L", "Frost": "F", "Dark": "D", "Plasma": "P", "Glass": "G"}
STATUS_IDS = {"Dazed": "CARD.DAZED", "Burn": "CARD.BURN", "Void": "CARD.VOID", "Slimed": "CARD.SLIMED",
              "Wound": "CARD.WOUND", "Infection": "CARD.INFECTION", "Toxic": "CARD.TOXIC",
              "Soot": "CARD.SOOT", "Debris": "CARD.DEBRIS", "Wither": "CARD.WITHER"}
STARTER = {"defect": ["CARD.STRIKE_DEFECT"] * 4 + ["CARD.DEFEND_DEFECT"] * 4 + ["CARD.ZAP", "CARD.DUALCAST"]}
STARTER_RELIC = {"defect": "RELIC.CRACKED_CORE"}        # character modules add theirs
CHAR_ORB_SLOTS = {"defect": 3}                           # starting orb slots (others: 0)

# Character modules (sts_char_<name>.py, loaded at the end of this file) plug in here. Each can add card specials
# (SPECIAL), powers it implements (HOOKED_POWERS), text patterns its generic effects cover (KNOWN), its starter
# (STARTER / STARTER_RELIC) and lifecycle hooks: fn(combat, ...) registered with @hook("name").
#   combat_start(s)  start_turn(s)  end_turn(s)  enemy_turn(s)  after_play(s, t, cost)  exhaust(s, card)
#   discard(s, n)  lose_hp(s, amount)  value(s) -> float   (extra worth of a state, for the bot)
# Per-combat character state lives in s.ext (a dict copied by clone(); keep its values immutable or copy them, and
# PREFIX your keys with your character - every module's hooks run in every fight, so plain names collide),
# per-enemy state in enemy.x (same rule).
HOOKS = {k: [] for k in ("combat_start", "start_turn", "end_turn", "enemy_turn", "after_play", "exhaust", "discard",
                         "lose_hp", "value",
                         "before_play", "draw", "attack_hit", "incoming_attack", "gain_block")}
#   gain_block(s, amount, powered)   (after Block was gained; amount > 0)
#   before_play(s, card) -> int|None (extra plays; runs right before the card resolves)   draw(s, card)
#   attack_hit(s, enemy, unblocked)   (each hit of an attack from a card that took HP)
#   incoming_attack(s, dmg) -> dmg   (an enemy attack's damage left after your Block; return what still hits you)


def hook(name):
    def deco(fn):
        HOOKS[name].append(fn)
        return fn
    return deco
HAND_MAX = 10
BOT_BEAM = 4      # combat bot: 0 = one-card lookahead; k > 0 = plan the rest of the turn for the k best first cards and
                  # follow that plan until a draw changes the hand; -k = re-plan after every card (slowest, best)
W_BLOCK, W_ORB, W_POW = 4.01, 0.81, 0.83  # bot weights: cross-entropy tuned on real decks (tools/tune_bot.py --cem),
W_KILL, W_POT, W_HP = 6.29, 0.36, 1.42     # validated on fresh seeds: -0.24 +/- 0.12 HP/fight vs the old hand-picked ones
TURN_CAP = 30
GA_BLOCK = 12          # Genetic Algorithm grows across a run; use a typical mid-run value

_GD = None
_ENC = None
_T = {}


def gd():
    global _GD
    if _GD is None:
        _GD = G.load(lambda *a: None)
    return _GD


def enc():
    global _ENC
    if _ENC is None:
        _ENC = E.load(lambda *a: None)
    return _ENC


def _n(s):
    return 1 if s in ("a", "an") else int(s)


ENCHANT_MODELLED = {"SHARP", "NIMBLE", "ADROIT", "INSTINCT", "CORRUPTED", "VIGOROUS", "SOWN", "SWIFT", "SPIRAL",
                    "GLAM", "STEADY", "ROYALLY_APPROVED", "IMBUED", "TEZCATARAS_EMBER", "GOOPY", "INKY",
                    "SOULS_POWER"}


def enchant_template(base, ench, amt):
    """Apply an enchantment to a card template (game text in gamedata enchantments)."""
    t = dict(base, g=dict(base["g"]), kw=set(base["kw"]))
    g = t["g"]
    amt = amt or 1
    if ench == "SHARP" and "dmg" in g:
        g["dmg"] += amt
    elif ench in ("NIMBLE", "ADROIT"):
        g["block"] = g.get("block", 0) + amt
    elif ench == "INSTINCT" and "dmg" in g:
        g["dmg"] *= 2
    elif ench == "CORRUPTED" and "dmg" in g:
        g["dmg"] = int(g["dmg"] * 1.5)
        t["selfdmg"] = 2
    elif ench == "VIGOROUS":
        t["first"] = {"dmg": amt}
    elif ench == "SOWN":
        t["first"] = {"energy": amt}
    elif ench == "SWIFT":
        t["first"] = {"draw": amt}
    elif ench == "SPIRAL":
        t["replay"] = amt
    elif ench == "GLAM":
        t["glam"] = amt
    elif ench == "STEADY":
        t["kw"].add("Retain")
    elif ench == "ROYALLY_APPROVED":
        t["kw"] |= {"Retain", "Innate"}
    elif ench == "IMBUED":
        t["imbued"] = True
    elif ench == "TEZCATARAS_EMBER":
        t["cost"] = 0
        if "dmg" in g:
            g["dmg"] += 3
        t["kw"].add("Eternal")
    elif ench == "GOOPY":
        g["block"] = g.get("block", 0) + 2
        t["kw"].add("Exhaust")
    elif ench == "INKY":
        g["weak"] = g.get("weak", 0) + 1
    elif ench == "SOULS_POWER":
        t["kw"].discard("Exhaust")
    elif ench == "GA":                       # not an enchantment: Genetic Algorithm's saved block
        t["ga_block"] = amt
        return t
    t["ench"] = ench
    return t


MS_TYPE = {"ATTACK": "Attack", "SKILL": "Skill", "POWER": "Power"}
MS_NAME = {"ATTACK": "Weapon", "SKILL": "Protector", "POWER": "Gadget"}
MS_TEXT = {"SAPPING": "Apply 2 Weak and 2 Vulnerable.", "VIOLENCE": "Hits 3 times.",
           "CHOKING": "Whenever you play a card this turn, the enemy loses 6 HP.", "ENERGIZED": "Gain 2 Energy.",
           "WISDOM": "Draw 3 cards.", "CHAOS": "Add a random card into your Hand. It's free to play this turn.",
           "EXPERTISE": "Gain 2 Strength. Gain 2 Dexterity.", "CURIOUS": "Powers cost 1 Energy less.",
           "IMPROVEMENT": "At the end of combat, Upgrade a random card."}


def mad_science_template(cid, upg):
    """Tinker Time's custom card (game: MadScience.cs): costs 1; Attack deals 12, Skill gains 8 Block, Power applies
    its rider; plus the chosen rider. Upgraded: Innate."""
    typ, _, rider = cid.split("#", 1)[1].partition(":")
    ty = MS_TYPE[typ]
    g = {"ch": [], "st": []}
    base = ""
    if ty == "Attack":
        g.update(dmg=12, hits=3 if rider == "VIOLENCE" else 1, aoe=False, rand=False)
        base = "Deal 12 damage."
        if rider == "SAPPING":
            g["weak"] = g["vuln"] = 2
    elif ty == "Skill":
        g["block"] = 8
        base = "Gain 8 Block."
        if rider == "ENERGIZED":
            g["energy"] = 2
        elif rider == "WISDOM":
            g["draw"] = 3
    elif rider == "EXPERTISE":
        g["str"] = g["dex"] = 2
    return {"id": cid, "name": f"Mad Science ({MS_NAME[typ]}: {rider.title()})" + ("+" if upg else ""),
            "cls": "MadScience", "type": ty, "cost": 1, "kw": {"Innate"} if upg else set(), "v": {},
            "text": (base + " " + MS_TEXT.get(rider, "")).strip(), "target": "AnyEnemy" if ty == "Attack" else "Self",
            "rarity": "Event", "pool": "event", "upg": bool(upg), "g": g, "cover": "full", "rider": rider}


def tmpl(cid, upg=False):
    key = (cid, bool(upg))
    t = _T.get(key)
    if t:
        return t
    if cid.startswith("CARD.MAD_SCIENCE#"):
        t = _T[key] = mad_science_template(cid, upg)
        return t
    if "@" in cid:
        base_id, ench = cid.split("@", 1)
        name, _, amt = ench.partition(":")
        t = enchant_template(tmpl(base_id, upg), name, int(amt) if amt else 0)
        t["id"] = cid
        if name != "GA":
            t["name"] = f"{t['name']} ({name.replace('_', ' ').title()})"
        _T[key] = t
        return t
    if cid.startswith("POTION."):
        t = potion_template(gd()["potions"][cid], cid)
        if t is None:
            raise KeyError(f"{cid}: effect not modelled")
        _T[key] = t
        return t
    c = gd()["cards"][cid]
    lvl = 1 if upg else 0
    v = {k: (int(x) if float(x).is_integer() else x) for k, x in ((k, x or 0) for k, x in G.card_vars(c, lvl).items())}
    kw = set(G.card_keywords(c, lvl))
    tx = G.card_text(c, lvl).replace("\n", " ")
    t = {"id": cid, "name": c["name"] + ("+" if upg else ""), "cls": c["class"], "type": c["type"],
         "cost": G.card_cost(c, lvl), "kw": kw, "v": v, "text": tx, "target": c["target"],
         "rarity": c["rarity"], "pool": c["pool"], "upg": bool(upg)}
    if "Unplayable" in kw:
        t["cost"] = None
    g = {}
    if v.get("Damage"):
        m = re.search(r"damage (\d+) times", tx)
        g["dmg"] = v["Damage"]
        g["hits"] = int(m.group(1)) if m else 2 if "damage twice" in tx else 1
        g["aoe"] = t["target"] == "AllEnemies" or "to ALL enemies" in tx
        g["rand"] = t["target"] == "RandomEnemy"
    if v.get("Block") and "Block" in tx:
        g["block"] = v["Block"]
    if v.get("Cards") and re.search(r"[Dd]raw \d+ (additional )?cards?", tx) and t["type"] != "Power":
        g["draw"] = int(v["Cards"])
    if v.get("Energy"):
        if re.search(r"[Nn]ext turn, gain", tx):
            g["nextE"] = v["Energy"]
        elif re.search(r"[Gg]ain \d+ Energy", tx):
            g["energy"] = v["Energy"]
    if v.get("VulnerablePower"):
        g["vuln"] = int(v["VulnerablePower"])
    if v.get("WeakPower"):
        g["weak"] = int(v["WeakPower"])
    for p, k in (("StrengthPower", "str"), ("DexterityPower", "dex")):
        if v.get(p) and re.search(r"Gain \d+ " + k.replace("str", "Strength").replace("dex", "Dexterity"), tx):
            g[k] = v[p]
    if v.get("FocusPower"):
        if re.search(r"Lose \d+ Focus this turn", tx):
            g["tfocus"] = -v["FocusPower"]
        elif "Focus this turn" in tx:
            g["tfocus"] = v["FocusPower"]
        else:
            g["focus"] = v["FocusPower"]
    g["ch"] = [(ORB[o], _n(n)) for n, o in re.findall(r"Channel (\d+|an?) (Lightning|Frost|Dark|Plasma|Glass)\b", tx)]
    g["st"] = [(STATUS_IDS[s], _n(n), p) for n, s, p in
               re.findall(r"Add (a|an|\d+) (Dazed|Burn|Void|Slimed|Wound)s? into your (Discard|Draw) Pile", tx)]
    if re.search(r"At the end of your turn, if this is in your Hand, (take|lose) (\d+)", tx):
        t["burn"] = int(re.search(r"(take|lose) (\d+)", tx).group(2))
    t["g"] = g
    t["cover"] = coverage(t)
    if t["cover"] == "multiplayer":
        t["g"] = {"ch": [], "st": []}
    _T[key] = t
    return t


HOOKED_POWERS = {"Loop", "Storm", "Thunder", "Hailstorm", "Coolant", "MachineLearning", "EchoForm", "Buffer",
                 "CreativeAi", "Spinner", "Smokestack", "Iteration", "Feral", "OneForAll", "TrashToTreasure",
                 "Subroutine", "SignalBoost", "ConsumingShadow", "BiasedCognition", "Defragment", "Capacitor",
                 "BulkUp"}
KNOWN = [r"Deal \d+ damage( to ALL enemies| to a random enemy)?( \d+ times| twice)?",
         r"(ALL players )?[Gg]ain \d+ (Block|Energy)", r"Draw \d+ cards?", r"Next turn, gain \d+ Energy",
         r"Apply \d+ (Vulnerable|Weak)", r"Gain \d+ (Strength|Dexterity|Focus)( this turn)?",
         r"Lose \d+ Focus this turn", r"Channel (\d+|an?) (Lightning|Frost|Dark|Plasma|Glass)",
         r"Add (a|an|\d+) \w+s? into your (Discard|Draw) Pile", r"If the enemy intends to attack, apply \d+ Weak",
         r"Gain \d+ (Strength|Dexterity)\. Gain \d+ (Strength|Dexterity)"]


def coverage(t):
    """How much of the card the simulator models: full / partial / none / multiplayer."""
    tx = t["text"]
    if re.search(r"another player|Another player|Choose another player|other players gain", tx):
        return "multiplayer"
    if t["cls"] in SPECIAL or t["cls"] in HOOKED_POWERS:
        return "full"
    if t["type"] in ("Status", "Curse"):
        return "full"
    sents = [x.strip() for x in re.split(r"(?<=\.)\s+", tx) if x.strip().strip(".")]
    if not sents:
        return "none"
    ok = sum(1 for x in sents if any(re.fullmatch(p + r"\.?", x) for p in KNOWN))
    return "full" if ok == len(sents) else "partial" if ok else "none"


ENERGY_RELICS = ("BlessedAntler", "BloodSoakedRose", "Ectoplasm", "PhilosophersStone", "PrismaticGem",
                 "PumpkinCandle", "Sozu", "SpikedGauntlets", "VelvetChoker", "WhisperingEarring")
MAXHP_RELICS = {"Strawberry": 7, "Pear": 10, "Mango": 14, "LoomingFruit": 31, "NutritiousOyster": 11,
                "BigMushroom": 20, "LeesWaffle": 7, "FakeMango": 3}
END_HEAL = {"BurningBlood": 6, "BlackBlood": 12}
SIM_RELICS = set("""Anchor FakeAnchor DiamondDiadem BagOfMarbles RedMask TwistedFunnel PhilosophersStone FestivePopper
BronzeScales Gorget Akabeko DataDisk OddlySmoothStone Vajra SwordOfJade EmberTea SlingOfCourage RunicCapacitor
BloodVial FakeBloodVial Pantograph RoyalPoison CrackedCore InfusedCore SymbioticVirus BlessedAntler StoneCracker
JeweledMask PowerCell VexingPuzzlebox OrangeDough Toolbox ChoicesParadox BigHat NinjaScroll RadiantPearl PetrifiedToad
SturdyClamp IceCream PaelsTears ArtOfWar Bellows Sai HornCleat CaptainsWheel SparklingRouge Brimstone MercuryHourglass
MrStruggles EmotionChip ToastyMittens Crossbow HistoryCourse CloakClasp ScreamingFlagon StoneCalendar RippleBasin
Orichalcum FakeOrichalcum ParryingShield Pocketwatch GoldPlatedCables RunicPyramid RingingTriangle PaperKrane PaperPhrog
TheBoot RedSkull HandDrill GremlinHorn Vambrace TungstenRod BeatingRemnant CentennialPuzzle SelfFormingClay LizardTail
Metronome TheAbacus SneckoEye Fiddle CharonsAshes ForgottenSoul JossPaper BurningSticks BrilliantScarf SpikedGauntlets
VelvetChoker ChemicalX ThrowingAxe StrikeDummy FakeStrikeDummy MiniatureCannon PenNib Shuriken Kunai OrnamentalFan
Kusarigama Nunchaku DaughterOfTheWind MusicBox LetterOpener TuningFork GamePiece MummifiedHand Permafrost LostWisp
IronClub IntimidatingHelmet IvoryTile RainbowRing RazorTooth UnceasingTop Lantern VeryHotCocoa BoomingConch Bread
HappyFlower FakeHappyFlower Candelabra Chandelier PaelsFlesh SealOfGold BagOfPreparation RingOfTheSnake BigMushroom
RingOfTheDrake PaelsBlood Pendulum PollinousCore MeatOnTheBone
SneckoSkull FuneraryMask Regalite ReptileTrinket Tingsha ToughBandages Bookmark DemonTongue GamblingChip HelicalDart
RuinedHelmet UnsettlingLamp BeltBuckle GhostSeed MysticLighter BoneTea TeaOfDiscourtesy""".split()) \
    | set(ENERGY_RELICS) | set(MAXHP_RELICS) | set(END_HEAL)
_RCLS = {}
_RV = {}


def relic_classes(relics):
    key = tuple(relics)
    r = _RCLS.get(key)
    if r is None:
        rel = gd()["relics"]
        r = frozenset(rel[x]["class"] if x in rel else x for x in relics)
        _RCLS[key] = r
    return r


def rvar(cls, key, default):
    """A relic's own number from the game data (looked up by relic class; default if the game has no such var)."""
    k = (cls, key)
    v = _RV.get(k)
    if v is None:
        v = default
        for r in gd()["relics"].values():
            if r["class"] == cls:
                x = (r.get("vars") or {}).get(key)
                if x is not None:
                    v = int(x)
                break
        _RV[k] = v
    return v


class Card:
    __slots__ = ("uid", "t")

    def __init__(self, uid, t):
        self.uid, self.t = uid, t


PYPY = sys.implementation.name == "pypy"


class LookaheadRNG:
    """Small fast generator for the bot's what-if copies of a fight (seeding a Mersenne Twister there cost more than
    the lookahead itself, especially under PyPy). Same methods the simulator uses on random.Random."""
    __slots__ = ("s",)

    def __init__(self, seed):
        self.s = int(seed * 9007199254740992) | 1

    def random(self):
        self.s = (self.s * 6364136223846793005 + 1442695040888963407) & 0xFFFFFFFFFFFFFFFF
        return (self.s >> 11) * (1.0 / 9007199254740992.0)

    def randrange(self, a, b=None):
        if b is None:
            a, b = 0, a
        return a + int(self.random() * (b - a))

    def randint(self, a, b):
        return self.randrange(a, b + 1)

    def choice(self, seq):
        return seq[int(self.random() * len(seq))]

    def shuffle(self, x):
        for i in range(len(x) - 1, 0, -1):
            j = int(self.random() * (i + 1))
            x[i], x[j] = x[j], x[i]

    def sample(self, pop, k):
        pool = list(pop)
        self.shuffle(pool)
        return pool[:k]

    def uniform(self, a, b):
        return a + (b - a) * self.random()


class Enemy:
    __slots__ = ("name", "hp", "maxhp", "block", "str", "vuln", "weak", "moves", "mi", "poison", "demise", "x")

    def copy(self):
        e = Enemy.__new__(Enemy)
        e.name, e.hp, e.maxhp, e.block, e.str, e.vuln = self.name, self.hp, self.maxhp, self.block, self.str, self.vuln
        e.weak, e.moves, e.mi, e.poison, e.demise = self.weak, self.moves, self.mi, self.poison, self.demise
        e.x = dict(self.x)          # never shared: the bot's lookahead copies must not write into the real enemy
        return e

    def move(self):
        return self.moves[self.mi % len(self.moves)] if self.moves else None


def make_enemy(m, rng):
    e = Enemy()
    e.name, e.hp, e.maxhp = m["name"], m["hp"], m["hp"]
    e.block = e.str = e.vuln = e.weak = e.poison = e.demise = 0
    e.moves = [mv for mv in m["moves"]] or [{"dmg": 6, "hits": 1, "strength": 0, "block": 0,
                                             "debuffs": [], "statuses": []}]
    e.mi = 0
    e.x = {}
    return e


POWER_KEYS = {"Loop": "Loop", "Storm": "StormPower", "Thunder": "ThunderPower", "Hailstorm": "HailstormPower",
              "Coolant": "CoolantPower", "MachineLearning": "Cards", "EchoForm": "EchoForm",
              "Buffer": "BufferPower", "CreativeAi": "CreativeAi", "Spinner": "SpinnerPower",
              "Smokestack": "SmokestackPower", "Iteration": "IterationPower", "Feral": "FeralPower",
              "OneForAll": "OneForAllPower", "LightningRod": "LightningRodPower"}


class Combat:
    # fixed attribute slots: much faster to copy for the bot's lookahead (and lets PyPy's JIT optimise the object)
    __slots__ = ('T_turn', '_ench_seen', 'atk_bonus', 'atk_mult', 'atk_total', 'atk_turn', 'beetle', 'blk', 'cards_total', 'channels', 'clarity', 'claw', 'cmod', 'created', 'dealt', 'dex', 'disc', 'draw', 'ds', 'dup', 'emax', 'en', 'energy', 'exh', 'exhausted', 'feral_used', 'first_power', 'focus', 'frail', 'free', 'ga', 'gambit', 'giant', 'hand', 'healed', 'hp', 'hp_lost_once', 'in_turn', 'intangible', 'it_used', 'kills', 'kind', 'last_attack', 'lch', 'light_bonus', 'lizard', 'lost_prev', 'lost_turn', 'maxhp', 'metronome', 'music_used', 'nextE', 'next_block', 'next_draw', 'no_attack_turn', 'noblock', 'npf', 'orbs', 'plating', 'played', 'pot_bar', 'pw', 'radiance', 'relics', 'rh', 'ring_turn', 'ritual', 'rng', 'shackle', 'skl_total', 'skl_turn', 'slots', 'spent', 'sticks_used', 'str_', 'tfocus', 'thorns', 'tmp_dex', 'tmp_str', 'turn', 'types_turn', 'uidc', 'unspent', 'upg', 'used_potions', 'vambrace_used', 'vigor', 'vuln', 'weak', 'ret', 'retain_turn', 'bombs', 'drawn_n', 'nost_used', 'shk', '_plan',
                 'eside', 'dt_used', 'reg_used', 'helm_used', 'lamp', 'bmk', 'belt', 'ext')     # relic state (see __init__)

    def __init__(self, deck, monsters, rng, hp, maxhp, energy=3, slots=3, relics=(), kind="normal", potions=()):
        _blank_fields(self)          # every slot exists from the start (so lookahead copies are plain assignments)
        self._ench_seen = set()
        self.ret, self.bombs, self.shk = [], [], []          # return-to-hand cards, The Bomb timers, Dark Shackles
        self.retain_turn = self.nost_used = False
        self.drawn_n = 0
        self._plan = None
        self.ext = {}
        self.rng = rng
        self.hp, self.maxhp = hp, maxhp
        self.blk = 0
        self.emax, self.energy = energy, 0
        self.focus = self.tfocus = self.str_ = self.dex = 0
        self.weak = self.vuln = self.frail = 0
        self.pw = {}
        self.orbs = []
        self.slots = slots
        self.uidc = 0
        self.draw = [self.new(t) for t in deck]
        rng.shuffle(self.draw)
        innate = [c for c in self.draw if "Innate" in c.t["kw"]]
        for c in innate:
            self.draw.remove(c)
        self.draw = self.draw + innate               # draw from the end
        self.hand, self.disc, self.exh = [], [], []
        for pid in potions:
            try:
                self.hand.append(self.new(tmpl(pid)))
            except Exception:
                pass
        self.en = [make_enemy(m, rng) for m in monsters]
        self.turn = 0
        self.played = self.spent = 0
        self.lch = 0
        self.cmod, self.free, self.ga = {}, set(), {}
        self.claw = 0
        self.nextE = 0
        self.npf = False
        self.feral_used = self.it_used = False
        self.dealt = self.kills = 0
        self.created = 0
        self.relics = set(relics)
        n = max(1, len(deck))
        dens = lambda k: min(1.0, 5.0 * k / n)
        self.ds = {
            "zero_atk": sum(1 for t in deck if t["type"] == "Attack" and t["cost"] == 0) * 5.0 / n,
            "frost": dens(sum(1 for t in deck if any(o == "F" for o, _ in t["g"]["ch"]) or t["cls"] in ("Chill", "Hibernate"))),
            "light": dens(sum(1 for t in deck if any(o == "L" for o, _ in t["g"]["ch"]) or t["cls"] in ("Tempest", "Voltaic"))),
            "status": dens(sum(1 for t in deck if t["g"]["st"] or t["type"] == "Status")),
            "powers": sum(1 for t in deck if t["type"] == "Power"),
        }
        self.gambit = False
        self.atk_bonus, self.atk_mult = 0, 1
        self.kind = kind
        self.rh = relic_classes(relics)
        self.light_bonus = 1 if "InfusedCore" in self.rh else 0
        self.thorns = self.plating = self.vigor = 0
        self.atk_turn = self.skl_turn = self.atk_total = self.skl_total = self.cards_total = 0
        self.types_turn = set()
        self.lost_turn = self.lost_prev = 0
        self.hp_lost_once = self.first_power = self.vambrace_used = self.ring_turn = False
        self.music_used = False
        self.last_attack = None
        self.next_draw = self.next_block = 0
        self.healed = 0
        self.channels = 0
        self.metronome = False
        self.exhausted = 0
        self.sticks_used = False
        self.upg = set()
        self.lizard = "LizardTail" in self.rh
        self.in_turn = False
        self.unspent = 0
        self.no_attack_turn = False
        self.tmp_str = self.tmp_dex = self.clarity = self.shackle = self.beetle = self.intangible = 0
        self.dup = self.giant = self.ritual = self.radiance = 0
        self.used_potions = []
        self.pot_bar = 3.0
        self.T_turn = 4.0
        self.noblock = 0
        # relic state; all immutable values so lookahead copies can share them
        self.eside = False                           # enemies are acting (not "your turn")
        self.dt_used = "DemonTongue" not in self.rh  # Demon Tongue: once per turn
        self.reg_used = "Regalite" not in self.rh    # Regalite: once per turn
        self.helm_used = "RuinedHelmet" not in self.rh   # Ruined Helmet: once per combat
        self.lamp = None if "UnsettlingLamp" in self.rh else -1   # None armed / uid of the card / -1 spent
        self.bmk = ()                                # Bookmark: uids whose cost is lowered until played
        self.belt = False                            # Belt Buckle's Dexterity is applied

    # ---------- utilities ----------
    def new(self, t):
        self.uidc += 1
        if not self.reg_used and self.turn and not self.eside:   # Regalite: first card created each turn
            self.reg_used = True
            self.gain_block(rvar("Regalite", "Block", 4), powered=False)
        if t["type"] == "Status" and self.turn and not self.eside:  # Rocket Punch: you created a Status
            for pile in (self.hand, self.draw, self.disc):
                for c in pile:
                    if c.t["cls"] == "RocketPunch":
                        self.cmod[c.uid] = self.cmod.get(c.uid, 0) - 1
        return Card(self.uidc, t)

    def gain_str(self, n, tmp=False):
        """Gain Strength (Ruined Helmet doubles the first gain of the combat)."""
        if n > 0 and not self.helm_used:
            self.helm_used = True
            n *= 2
        self.str_ += n
        if tmp:
            self.tmp_str += n

    def clone(self):
        c = Combat.__new__(Combat)
        _copy_fields(self, c)
        c.rng = LookaheadRNG(self.rng.random())    # what-if copies: cheap generator; the real fight's dice are unchanged
        c._ench_seen = set(self._ench_seen)
        c.ret, c.bombs, c.shk = list(self.ret), [list(b) for b in self.bombs], list(self.shk)
        c.pw = dict(self.pw)
        c.orbs = [list(o) for o in self.orbs]
        c.draw, c.hand, c.disc, c.exh = list(self.draw), list(self.hand), list(self.disc), list(self.exh)
        c.en = [e.copy() for e in self.en]
        c.cmod, c.free, c.ga = dict(self.cmod), set(self.free), dict(self.ga)
        c.types_turn, c.upg = set(self.types_turn), set(self.upg)
        c.ext = dict(self.ext)
        return c

    def alive(self):
        return [e for e in self.en if e.hp > 0]

    def fval(self):
        return self.focus + self.tfocus

    def target(self):
        a = self.alive()
        return min(a, key=lambda e: e.hp) if a else None

    # ---------- damage / block ----------
    def hit(self, e, d):
        if d <= 0 or e.hp <= 0:
            return
        if "HandDrill" in self.rh and e.block and d >= e.block:
            e.vuln += 2
        if e.block:
            b = min(e.block, d)
            e.block -= b
            d -= b
        d = min(d, e.hp)
        e.hp -= d
        self.dealt += d
        if e.hp <= 0:
            self.kills += 1
            if "GremlinHorn" in self.rh and self.in_turn:
                self.energy += 1
                self.draw_n(1)

    def attack(self, e, base, hits=1, zero_cost=False):
        bonus = (self.pw.get("OneForAll", 0) if zero_cost else 0) + self.atk_bonus
        if "RedSkull" in self.rh and self.hp * 2 <= self.maxhp:
            bonus += 3
        for _ in range(int(hits)):
            if e is None or e.hp <= 0:
                return
            d = (base + self.str_ + bonus) * self.atk_mult
            if e.vuln:
                d *= (1.75 if "PaperPhrog" in self.rh else 1.5) + self.pw.get("Cruelty", 0) / 100   # Cruelty (Ironclad)
            if self.weak:
                d *= 0.75
            if e.weak and self.pw.get("Tracking"):       # Tracking (Silent): Weak enemies take more attack damage
                d *= 1 + self.pw["Tracking"] / 100
            if "TheBoot" in self.rh and 0 < d < 5:
                d = 5
            hp0 = e.hp
            self.hit(e, int(d))
            if HOOKS["attack_hit"] and e.hp < hp0:
                for h in HOOKS["attack_hit"]:
                    h(self, e, hp0 - e.hp)

    def raw(self, e, d):
        if e is not None:
            self.hit(e, int(d))

    def gain_block(self, b, powered=True):
        if powered and self.noblock:
            return
        if powered:
            b = (b + self.dex) * (0.75 if self.frail else 1)
            if "Vambrace" in self.rh and not self.vambrace_used and b > 0:
                self.vambrace_used = True
                b *= 2
        self.blk += max(0, int(b))
        if HOOKS["gain_block"] and int(b) > 0:
            for h in HOOKS["gain_block"]:
                h(self, int(b), powered)

    def take(self, d):
        if self.vuln:
            d = int(d * 1.5)
        if self.intangible:
            d = min(d, 1)
        b = min(self.blk, d)
        self.blk -= b
        d -= b
        if d > 0 and self.eside and HOOKS["incoming_attack"]:     # an enemy attack got past Block
            for h in HOOKS["incoming_attack"]:
                d = h(self, d)
        if d > 0 and self.gambit:
            self.hp = 0
            return
        if d > 0 and self.pw.get("Buffer"):
            self.pw["Buffer"] -= 1
            return
        self.lose_hp(d)

    def lose_hp(self, d):
        if d <= 0:
            return
        if "TungstenRod" in self.rh:
            d -= 1
        if "BeatingRemnant" in self.rh:
            d = min(d, max(0, 20 - self.lost_turn))
        if d <= 0:
            return
        self.hp -= d
        self.lost_turn += d
        for h in HOOKS["lose_hp"]:
            h(self, d)
        if not self.hp_lost_once:
            self.hp_lost_once = True
            if "CentennialPuzzle" in self.rh:
                self.draw_n(3)
        if "SelfFormingClay" in self.rh:
            self.next_block += 3
        if self.hp <= 0:
            fairy = next((c for c in self.hand if c.t.get("pkind") == "passive"), None)
            if fairy:
                self.hand.remove(fairy)
                self.used_potions.append(fairy.t["id"])
                self.hp = self.maxhp * 30 // 100
        if self.hp <= 0 and self.pw.get("Fairy"):
            self.pw["Fairy"] = 0
            self.hp = self.maxhp * 30 // 100
        if self.hp <= 0 and self.lizard:
            self.lizard = False
            self.hp = self.maxhp // 2
        if not self.dt_used and not self.eside and self.hp > 0:     # Demon Tongue: first HP loss on your turn
            self.dt_used = True
            self.hp = min(self.maxhp, self.hp + d)

    # ---------- orbs ----------
    def channel(self, o):
        if self.slots <= 0:
            return
        if len(self.orbs) >= self.slots:
            self.evoke_next()
        self.orbs.append([o, 6 if o == "D" else 4 if o == "G" else 0])
        if o == "L":
            self.lch += 1
        self.channels += 1
        if "Metronome" in self.rh and not self.metronome and self.channels >= 7:
            self.metronome = True
            for e in self.alive():
                self.raw(e, 30)

    def passive(self, o, tgt=None):
        k, f = o[0], self.fval()
        if k == "L":
            self.raw(tgt or self.rand_enemy(), max(0, 3 + f + self.light_bonus))
        elif k == "F":
            self.gain_block(max(0, 2 + f), powered=False)
        elif k == "D":
            o[1] += max(0, 6 + f)
        elif k == "P":
            self.energy += 1
        elif k == "G":
            pv = max(0, o[1] + f)
            if pv > 0:
                o[1] = max(0, o[1] - 1)
                for e in self.alive():
                    self.raw(e, pv)

    def evoke(self, o):
        k, f = o[0], self.fval()
        if k == "L":
            tgt = self.rand_enemy()
            self.raw(tgt, max(0, 8 + f + self.light_bonus))
            if self.pw.get("Thunder") and tgt is not None:
                self.raw(tgt, self.pw["Thunder"])
        elif k == "F":
            self.gain_block(max(0, 5 + f), powered=False)
        elif k == "D":
            self.raw(self.target(), o[1])
        elif k == "P":
            self.energy += 2
        elif k == "G":
            ev = 2 * max(0, o[1] + f)
            for e in self.alive():
                self.raw(e, ev)

    def evoke_next(self, dequeue=True):
        if self.orbs:
            o = self.orbs.pop(0) if dequeue else self.orbs[0]
            self.evoke(o)

    def rand_enemy(self):
        a = self.alive()
        return self.rng.choice(a) if a else None

    # ---------- cards ----------
    def draw_n(self, n):
        if self.in_turn and ("Fiddle" in self.rh or self.pw.get("NoDraw")):    # NoDraw: Bullet Time
            return
        for _ in range(int(n)):
            if len(self.hand) >= HAND_MAX:
                return
            if not self.draw:
                if not self.disc:
                    return
                self.draw = self.disc
                self.disc = []
                self.rng.shuffle(self.draw)
                for _ in range(self.pw.get("Stratagem", 0)):       # pick the best card of the new pile
                    if self.draw and len(self.hand) < HAND_MAX - 1:
                        b = max(self.draw, key=lambda d: self.static_value(d.t, 1, len(self.alive())))
                        self.draw.remove(b)
                        self.hand.append(b)
                if "TheAbacus" in self.rh:
                    self.gain_block(6, powered=False)
            c = self.draw.pop()
            self.hand.append(c)
            for h in HOOKS["draw"]:
                h(self, c)
            if self.pw.get("Automation"):
                self.drawn_n += 1
                if self.drawn_n % 10 == 0:
                    self.energy += self.pw["Automation"]
            if "SneckoEye" in self.rh and isinstance(c.t["cost"], int):
                self.cmod[c.uid] = self.rng.randint(0, 3) - c.t["cost"]
            if c.t["type"] == "Status":
                if c.t["cls"] == "Void":
                    self.energy = max(0, self.energy - 1)
                if self.pw.get("Iteration") and not self.it_used:
                    self.it_used = True
                    self.draw_n(self.pw["Iteration"])

    def add_status(self, sid, n=1, pile="Discard"):
        for _ in range(n):
            c = self.new(tmpl(sid))
            (self.disc if pile == "Discard" else self.draw).insert(
                self.rng.randrange(len(self.draw) + 1) if pile != "Discard" else len(self.disc), c)
            self.created += 1
            if self.pw.get("Smokestack"):
                for e in self.alive():
                    self.raw(e, self.pw["Smokestack"])
            for _ in range(self.pw.get("TrashToTreasure", 0)):
                self.channel(self.rng.choice("LFDP"))
            for pile_ in (self.hand, self.draw, self.disc):
                for x in pile_:
                    if x.t["cls"] == "RocketPunch":
                        self.cmod[x.uid] = self.cmod.get(x.uid, 0) - 1

    def exhaust(self, c):
        self.exh.append(c)
        self.exhausted += 1
        for h in HOOKS["exhaust"]:
            h(self, c)
        if not self.in_turn:
            return
        if "CharonsAshes" in self.rh:
            for e in self.alive():
                self.raw(e, 3)
        if "ForgottenSoul" in self.rh:
            self.raw(self.rand_enemy(), 1)
        if "JossPaper" in self.rh and self.exhausted % 5 == 0:
            self.draw_n(1)
        if "BurningSticks" in self.rh and not self.sticks_used and c.t["type"] == "Skill":
            self.sticks_used = True
            self.hand.append(self.new(c.t))

    def cost_of(self, c):
        t = c.t
        if t["cost"] is None:
            return None
        if c.uid in self.free or t["cost"] == "X":
            return 0
        if t["type"] == "Power" and self.npf:
            return 0
        if "BrilliantScarf" in self.rh and self.played == 4:
            return 0
        extra = 1 if t["type"] == "Power" and "SpikedGauntlets" in self.rh else 0
        if t["type"] == "Power" and self.pw.get("Curious"):
            extra -= self.pw["Curious"]
        return max(0, t["cost"] + extra + self.cmod.get(c.uid, 0))

    def playable(self):
        if "VelvetChoker" in self.rh and self.played >= 6:
            return []
        out = []
        cp = HOOKS.get("can_play")                   # can_play(s, card) -> False vetoes (e.g. Regent's Star costs)
        for c in self.hand:
            if "potion" in c.t:
                continue
            k = self.cost_of(c)
            if k is not None and k <= self.energy and not (cp and not all(h(self, c) for h in cp)):
                out.append(c)
        return out

    def play(self, c):
        t = c.t
        if "potion" in t:
            self.hand.remove(c)
            self.used_potions.append(t["id"])
            self.use_potion(t)
            return
        x = 0
        cost = self.cost_of(c)
        if t["cost"] == "X":
            x = self.energy
            self.energy = 0
            self.spent += x
            if "ChemicalX" in self.rh:
                x += 2
        else:
            self.energy -= cost
        if t["type"] == "Power" and self.npf and c.uid not in self.free:
            self.npf = False
        self.hand.remove(c)
        if self.bmk and c.uid in self.bmk:           # Bookmark's discount lasts until the card is played
            self.cmod[c.uid] = self.cmod.get(c.uid, 0) + self.bmk.count(c.uid)
            self.bmk = tuple(u for u in self.bmk if u != c.uid)
        reps = 1 + self.dup
        self.dup = 0
        if self.played < self.pw.get("EchoForm", 0):
            reps += 1
        if t["type"] == "Power" and self.pw.get("SignalBoost"):
            self.pw["SignalBoost"] -= 1
            reps += 1
        zero = cost == 0 and t["cost"] != "X"
        if "ThrowingAxe" in self.rh and self.cards_total == 0:
            reps += 1
        reps += t.get("replay", 0)
        first = None
        if "ench" in t:
            seen = self._ench_seen
            if t.get("glam") and ("g", c.uid) not in seen:
                seen.add(("g", c.uid))
                reps += t["glam"]
            if t.get("first") and ("f", c.uid) not in seen:
                seen.add(("f", c.uid))
                first = t["first"]
            if t.get("selfdmg"):
                self.lose_hp(t["selfdmg"])
        self.atk_bonus, self.atk_mult = 0, 1
        if t["type"] == "Attack":
            self.atk_total += 1
            if "StrikeDummy" in self.rh and "Strike" in t["name"]:
                self.atk_bonus += 3
            if "FakeStrikeDummy" in self.rh and "Strike" in t["name"]:
                self.atk_bonus += 1
            if "MiniatureCannon" in self.rh and (t["upg"] or c.uid in self.upg):
                self.atk_bonus += 3
            if "MysticLighter" in self.rh and "ench" in t:
                self.atk_bonus += rvar("MysticLighter", "Damage", 9)
            self.atk_bonus += self.vigor + (first or {}).get("dmg", 0)
            self.vigor = 0
            if "PenNib" in self.rh and self.atk_total % 10 == 0:
                self.atk_mult = 2
            if self.giant:
                self.giant = 0
                self.atk_mult *= 3
        if c.uid in self.upg and not t["upg"] and t["id"] in gd()["cards"]:
            c = Card(c.uid, tmpl(t["id"], True))
        self.played += 1
        self.cards_total += 1
        if self.lamp is not None and self.lamp > 0:  # Unsettling Lamp already used (by an auto-played card)
            self.lamp = -1
        for h in HOOKS["before_play"]:
            reps += h(self, c) or 0
        for _ in range(reps):
            self.resolve(c, x, zero)
        if self.lamp == c.uid:                       # its doubling covers every repeat of that one play
            self.lamp = -1
        self.atk_bonus, self.atk_mult = 0, 1
        p = self.pw
        if p:
            if p.get("Strangle") and t["cls"] != "MadScience":
                e = self.target()
                if e:
                    self.raw(e, p["Strangle"])
            if p.get("Fasten") and "Defend" in t["name"] and "block" in t["g"]:
                self.gain_block(p["Fasten"])
            if p.get("Panache") and self.played % 5 == 0:
                for e in self.alive():
                    self.raw(e, p["Panache"])
            if p.get("Calamity") and t["type"] == "Attack":
                for _ in range(p["Calamity"]):
                    _add_card(self, _rand(self, "_attacks"))
        if first:
            self.energy += first.get("energy", 0)
            if first.get("draw"):
                self.draw_n(first["draw"])
        self.after_play(c.t, cost)
        if "RazorTooth" in self.rh and t["type"] in ("Attack", "Skill"):
            self.upg.add(c.uid)
        if t["cls"] == "RocketPunch":
            self.cmod.pop(c.uid, None)
        if cost and t["cost"] != "X":
            self.spent += cost
        if t["type"] == "Power":
            for _ in range(self.pw.get("Storm", 0)):
                self.channel("L")
            self.energy += self.pw.get("Subroutine", 0)
            return
        if t["type"] == "Attack" and zero and self.pw.get("Feral") and not self.feral_used:
            self.feral_used = True
            self.hand.append(c)
            return
        if "Exhaust" in t["kw"]:
            self.exhaust(c)
        elif t.get("dest") == "hand" and len(self.hand) < HAND_MAX:   # card goes back to your hand (Particle Wall)
            self.hand.append(c)
        elif t.get("dest") == "top":                  # card goes on top of the draw pile (Shining Strike)
            self.draw.append(c)
        elif self.pw.get("Nostalgia") and not self.nost_used and t["type"] in ("Attack", "Skill"):
            self.nost_used = True
            self.draw.append(c)                       # on top of the draw pile
        else:
            self.disc.append(c)
        if "UnceasingTop" in self.rh and not self.hand and self.in_turn:
            self.draw_n(1)

    def after_play(self, t, cost):
        for h in HOOKS["after_play"]:
            h(self, t, cost)
        rh = self.rh
        if not rh:
            return
        typ = t["type"]
        if typ == "Attack":
            self.atk_turn += 1
            if self.atk_turn % 3 == 0:
                if "Shuriken" in rh:
                    self.gain_str(1)
                if "Kunai" in rh:
                    self.dex += 1
                if "OrnamentalFan" in rh:
                    self.gain_block(4, powered=False)
                if "Kusarigama" in rh:
                    self.raw(self.rand_enemy(), 6)
            if "Nunchaku" in rh and self.atk_total % 10 == 0:
                self.energy += 1
            if "DaughterOfTheWind" in rh:
                self.gain_block(1, powered=False)
            if "MusicBox" in rh and not self.music_used and "Ethereal" not in t["kw"]:
                self.music_used = True
                self.hand.append(self.new(dict(t, kw=t["kw"] | {"Ethereal"})))
            self.last_attack = t
        elif typ == "Skill":
            self.skl_turn += 1
            self.skl_total += 1
            if "LetterOpener" in rh and self.skl_turn % 3 == 0:
                for e in self.alive():
                    self.raw(e, 5)
            if "TuningFork" in rh and self.skl_total % 10 == 0:
                self.gain_block(7, powered=False)
        elif typ == "Power":
            if "GamePiece" in rh:
                self.draw_n(1)
            if "MummifiedHand" in rh:
                cards = [h for h in self.hand if "potion" not in h.t]
                if cards:
                    self.free.add(self.rng.choice(cards).uid)
            if "Permafrost" in rh and not self.first_power:
                self.gain_block(7, powered=False)
            if "LostWisp" in rh:
                for e in self.alive():
                    self.raw(e, 8)
            self.first_power = True
        if "IronClub" in rh and self.cards_total % 4 == 0:
            self.draw_n(1)
        if isinstance(cost, int) and t["cost"] != "X":
            if "IntimidatingHelmet" in rh and cost >= 2:
                self.gain_block(4, powered=False)
            if "IvoryTile" in rh and cost >= 3:
                self.energy += 1
        if "RainbowRing" in rh and not self.ring_turn:
            self.types_turn.add(typ)
            if {"Attack", "Skill", "Power"} <= self.types_turn:
                self.ring_turn = True
                self.gain_str(1)
                self.dex += 1
        if "HelicalDart" in rh and t["cls"] == "Shiv":     # Dexterity this turn per Shiv played
            n = rvar("HelicalDart", "DexterityPower", 1)
            self.dex += n
            self.tmp_dex += n

    def resolve(self, c, x, zero):
        t = c.t
        fn = SPECIAL.get(t["cls"])
        if fn:
            fn(self, c, t, x, zero)
        else:
            self.generic(c, t, zero)

    def use_potion(self, t):
        tg = self.target()
        for op in t["potion"]:
            k, n = op[0], op[1] if len(op) > 1 else 0
            if k == "block":
                self.gain_block(n, powered=False)
            elif k == "next_block":
                self.next_block += n
            elif k == "energy":
                self.energy += n
            elif k == "draw":
                self.draw_n(n)
            elif k == "forge_hand":
                for h in self.hand:
                    if "potion" not in h.t:
                        self.upg.add(h.uid)
            elif k == "snecko":
                for c in self.hand:
                    if isinstance(c.t["cost"], int) and "potion" not in c.t:
                        self.cmod[c.uid] = self.rng.randint(0, 3) - c.t["cost"]
            elif k == "reshuffle":
                self.draw += [c for c in self.hand + self.disc if "potion" not in c.t]
                self.hand = [c for c in self.hand if "potion" in c.t]
                self.disc = []
                self.rng.shuffle(self.draw)
                self.draw_n(n)
            elif k == "exhaust_hand":
                for c in [c for c in self.hand if "potion" not in c.t]:
                    self.hand.remove(c)
                    self.exhaust(c)
            elif k == "clarity":
                self.clarity += n
            elif k == "dmg":
                self.raw(tg, n)
            elif k == "dmg_all":
                for e in self.alive():
                    self.raw(e, n)
            elif k == "self_dmg":
                self.take(n)
            elif k == "str":
                self.gain_str(n)
            elif k == "tmp_str":
                self.gain_str(n, tmp=True)
            elif k == "dex":
                self.dex += n
            elif k == "tmp_dex":
                self.dex += n
                self.tmp_dex += n
            elif k == "focus":
                self.focus += n
            elif k == "slots":
                self.slots = min(10, self.slots + n)
            elif k == "dark_fill":
                for _ in range(self.slots):
                    self.channel("D")
            elif k == "vuln" and tg:
                tg.vuln += n
            elif k == "weak" and tg:
                tg.weak += n
            elif k == "vuln_all":
                for e in self.alive():
                    e.vuln += n
            elif k == "weak_all":
                for e in self.alive():
                    e.weak += n
            elif k == "poison" and tg:
                tg.poison += n + (rvar("SneckoSkull", "PoisonPower", 1) if "SneckoSkull" in self.rh else 0)
            elif k == "demise" and tg:
                tg.demise += n
            elif k == "shackle":
                for e in self.alive():
                    e.str -= n
                self.shackle += n
            elif k == "beetle":
                self.beetle += n
            elif k == "intangible":
                self.intangible += n
            elif k == "plating":
                self.plating += n
            elif k == "thorns":
                self.thorns += n
            elif k == "regen":
                self.healed += n * (n + 1) // 2
            elif k == "buffer":
                self.pw["Buffer"] = self.pw.get("Buffer", 0) + n
            elif k == "fairy":
                self.pw["Fairy"] = 1
            elif k == "heal":
                self.healed += self.maxhp * n // 100
            elif k == "triple_block":
                self.blk *= 3
            elif k == "dup":
                self.dup += 1
            elif k == "giant":
                self.giant += 1
            elif k == "ritual":
                self.ritual += n
            elif k == "radiance":
                self.radiance += n
            elif k == "chaos":
                for _ in range(n):
                    if not self.draw and self.disc:
                        self.draw, self.disc = self.disc, []
                        self.rng.shuffle(self.draw)
                    if self.draw:
                        c = self.draw.pop()
                        if c.t["cost"] is not None:
                            self.resolve(c, self.energy, False)
                        (self.exh if "Exhaust" in c.t["kw"] else self.disc).append(c)
            elif k == "memories":
                pick = [d for d in self.disc if d.t["type"] not in ("Status", "Curse")]
                if pick:
                    best = max(pick, key=lambda d: d.t["cost"] if isinstance(d.t["cost"], int) else 1)
                    self.disc.remove(best)
                    self.hand.append(best)
                    self.free.add(best.uid)
            elif k in ("gen", "gen_free3", "add_up", "shivs"):
                self.potion_cards(k, n, op)
        if "ReptileTrinket" in self.rh:                  # Strength this turn after each potion
            self.gain_str(rvar("ReptileTrinket", "StrengthPower", 3), tmp=True)
        if "BeltBuckle" in self.rh and not self.belt and not any("potion" in h.t for h in self.hand):
            self.belt = True                             # last potion used: Belt Buckle's Dexterity comes on
            self.dex += rvar("BeltBuckle", "DexterityPower", 2)

    def potion_cards(self, k, n, op):
        inc = self.incoming() - self.blk
        a = len(self.alive())
        def best_of(pool, m=3):
            opts = [self.rng.choice(pool) for _ in range(m)]
            return max(opts, key=lambda x: self.static_value(tmpl(x), inc, a))
        made = []
        if k == "gen":
            pool = POWER_POOL.get(n) or []
            if pool:
                made.append((best_of(pool), False))
        elif k == "gen_free3":
            for pool in ("_attacks", "_skills", "_powers_d"):
                if POWER_POOL.get(pool):
                    made.append((self.rng.choice(POWER_POOL[pool]), False))
        elif k == "add_up":
            pool = POWER_POOL.get(op[1]) or []
            made += [(self.rng.choice(pool), True) for _ in range(op[2])] if pool else []
        elif k == "shivs":
            made += [("CARD.SHIV", True)] * n
        for cid, up in made:
            if len(self.hand) >= HAND_MAX:
                break
            try:
                c = self.new(tmpl(cid, up))
            except Exception:
                continue
            self.hand.append(c)
            if k != "add_up":
                self.free.add(c.uid)

    def generic(self, c, t, zero=False, skip=()):
        g = t["g"]
        if "dmg" in g and "dmg" not in skip:
            if g["aoe"]:
                for e in self.alive():
                    self.attack(e, g["dmg"], g["hits"], zero)
            elif g["rand"]:
                for _ in range(g["hits"]):
                    self.attack(self.rand_enemy(), g["dmg"], 1, zero)
            else:
                self.attack(self.target(), g["dmg"], g["hits"], zero)
        tg = self.target()
        if tg and (g.get("vuln") or g.get("weak")):
            m = 1
            if self.lamp is None or self.lamp == c.uid > 0:      # Unsettling Lamp: first debuffing card doubles
                if c.uid > 0:
                    self.lamp = c.uid
                    m = 2
            if g.get("vuln"):
                tg.vuln += g["vuln"] * m
            if g.get("weak"):
                tg.weak += g["weak"] * m
        if "block" in g:
            self.gain_block(g["block"])
        if g.get("str"):
            self.gain_str(g["str"])
        self.dex += g.get("dex", 0)
        self.focus += g.get("focus", 0)
        self.tfocus += g.get("tfocus", 0)
        self.energy += g.get("energy", 0)
        self.nextE += g.get("nextE", 0)
        for o, n in g["ch"]:
            for _ in range(n):
                self.channel(o)
        for sid, n, pile in g["st"]:
            self.add_status(sid, n, pile)
        if "draw" in g and "draw" not in skip:
            self.draw_n(g["draw"])
        if t["type"] == "Power" and t["cls"] not in SPECIAL:
            key = POWER_KEYS.get(t["cls"])
            amt = t["v"].get(key, 1) if key else 1
            if t["cls"] not in ("Defragment", "BiasedCognition", "BulkUp"):
                self.pw[t["cls"]] = self.pw.get(t["cls"], 0) + (amt or 1)

    # ---------- turn flow ----------
    def incoming(self):
        tot = 0
        for e in self.alive():
            mv = e.move()
            if mv and mv["dmg"]:
                d = mv["dmg"] + e.str
                if e.weak:
                    d *= 0.6 if "PaperKrane" in self.rh else 0.75
                if self.vuln:
                    d *= 1.5
                tot += int(d) * max(1, mv["hits"])
        return tot

    def combat_start(self):
        rh = self.rh
        if "Anchor" in rh:
            self.blk += 10
        if "FakeAnchor" in rh:
            self.blk += 4
        if "DiamondDiadem" in rh:
            self.blk += 20
        for e in self.en:
            e.vuln += 1 if "BagOfMarbles" in rh else 0
            e.weak += 1 if "RedMask" in rh else 0
            if "TwistedFunnel" in rh:
                e.poison += 4 + (rvar("SneckoSkull", "PoisonPower", 1) if "SneckoSkull" in rh else 0)
            e.str += 1 if "PhilosophersStone" in rh else 0
        if "FestivePopper" in rh:
            for e in self.alive():
                self.raw(e, 9)
        self.thorns += 3 if "BronzeScales" in rh else 0
        self.plating += 4 if "Gorget" in rh else 0
        self.vigor += 8 if "Akabeko" in rh else 0
        self.focus += 1 if "DataDisk" in rh else 0
        self.dex += 1 if "OddlySmoothStone" in rh else 0
        for k, n in (("Vajra", 1), ("SwordOfJade", 3), ("EmberTea", 2)):
            if k in rh:
                self.gain_str(n)
        if "SlingOfCourage" in rh and self.kind == "elite":
            self.gain_str(2)
        self.slots = min(10, self.slots + (3 if "RunicCapacitor" in rh else 0))
        self.healed += (2 if "BloodVial" in rh else 0) + (1 if "FakeBloodVial" in rh else 0)
        if "Pantograph" in rh and self.kind == "boss":
            self.healed += 25
        if "RoyalPoison" in rh:
            self.lose_hp(4)
        if "CrackedCore" in rh:
            self.channel("L")
        if "InfusedCore" in rh:
            for _ in range(3):
                self.channel("L")
        if "SymbioticVirus" in rh:
            self.channel("D")
        if "BlessedAntler" in rh:
            self.add_status("CARD.DAZED", 3, "Draw")
            self.created -= 3
        if "TeaOfDiscourtesy" in rh:                 # (one combat only: drop the relic once it is used up)
            n = rvar("TeaOfDiscourtesy", "DazedCount", 2)
            self.add_status("CARD.DAZED", n, "Draw")
            self.created -= n
        if "FuneraryMask" in rh:                     # Souls shuffled into the draw pile before the first draw
            for _ in range(rvar("FuneraryMask", "Cards", 3)):
                self.draw.insert(self.rng.randrange(len(self.draw) + 1), self.new(tmpl("CARD.SOUL")))
        if "GhostSeed" in rh:                        # basic Strikes and Defends are Ethereal
            for pile in (self.draw, self.hand):
                for c in pile:
                    t = c.t
                    if (t["rarity"] == "Basic" and t["cls"].startswith(("Strike", "Defend"))
                            and "Ethereal" not in t["kw"]):
                        c.t = dict(t, kw=t["kw"] | {"Ethereal"})
        if "StoneCracker" in rh:
            for c in self.rng.sample(self.draw, min(2, len(self.draw))):
                self.upg.add(c.uid)
        if "JeweledMask" in rh:
            pw = [c for c in self.draw if c.t["type"] == "Power"]
            if pw:
                c = self.rng.choice(pw)
                self.draw.remove(c)
                self.cmod[c.uid] = -99
                self.hand.append(c)
        if "PowerCell" in rh:
            for c in [c for c in self.draw if c.t["cost"] == 0][:2]:
                self.draw.remove(c)
                self.hand.append(c)
        pool = POWER_POOL.get("_any_defect") or []
        cpool = POWER_POOL.get("_colorless") or []
        gifts = []
        if "VexingPuzzlebox" in rh and pool:
            gifts.append((self.rng.choice(pool), True))
        if "OrangeDough" in rh and cpool:
            gifts += [(self.rng.choice(cpool), False), (self.rng.choice(cpool), False)]
        if "Toolbox" in rh and cpool:
            gifts.append((self.rng.choice(cpool), False))
        if "ChoicesParadox" in rh and pool:
            gifts.append((self.rng.choice(pool), False))
        if "BigHat" in rh and pool:
            gifts += [(self.rng.choice(pool), False), (self.rng.choice(pool), False)]
        if "NinjaScroll" in rh:
            gifts += [("CARD.SHIV", False)] * 3
        if "RadiantPearl" in rh:
            gifts.append(("CARD.LUMINESCE", False))
        if "PetrifiedToad" in rh:
            gifts.append(("POTION.POTION_SHAPED_ROCK", False))
        for cid, free in gifts:
            try:
                c = self.new(tmpl(cid))
            except Exception:
                continue
            self.hand.append(c)
            if free:
                self.free.add(c.uid)
        for c in [c for c in self.draw if c.t.get("imbued")]:   # Imbued: auto-played at combat start
            self.resolve(c, 0, True)
        if "BeltBuckle" in rh and not any("potion" in h.t for h in self.hand):
            self.belt = True
            self.dex += rvar("BeltBuckle", "DexterityPower", 2)
        for h in HOOKS["combat_start"]:
            h(self)

    def start_turn(self):
        self.turn += 1
        if self.plating and self.turn > 1:      # STS2 Plating: Block at the end of your turn, -1 at the start of each later turn
            self.plating -= 1
        rh = self.rh
        self.dt_used = "DemonTongue" not in rh       # once-per-turn relics re-arm
        self.reg_used = "Regalite" not in rh
        keep = self.blk if self.pw.get("Blur") else 0     # Blur (Silent): Block is not removed this time
        if "SturdyClamp" in rh:
            keep = min(self.blk, 10)
        if "DiamondDiadem" in rh and self.turn == 2:
            keep = self.blk
        if self.pw.get("Barricade"):                  # Barricade (Ironclad): Block is not removed
            keep = self.blk
        self.blk = keep
        self.tfocus = 0
        carry = self.energy if "IceCream" in rh else 0
        bonus = 2 if "PaelsTears" in rh and self.unspent else 0
        if "ArtOfWar" in rh and self.turn > 1 and self.no_attack_turn:
            bonus += 1
        self.energy = self.emax + self.nextE + carry + bonus + self.turn_energy()
        self.nextE = 0
        self.played = self.spent = 0
        self.atk_turn = self.skl_turn = 0
        self.types_turn = set()
        self.ring_turn = self.music_used = False
        self.lost_prev, self.lost_turn = self.lost_turn, 0
        self.feral_used = self.it_used = False
        self.free.clear()
        if self.turn == 1:
            self.combat_start()
        if self.next_block:
            self.gain_block(self.next_block, powered=False)
            self.next_block = 0
        if rh:
            self.turn_relics()
        if self.pw.get("BiasedCognition") and self.turn > 1:
            self.focus -= self.pw["BiasedCognition"]
        if self.pw.get("LightningRod"):
            self.channel("L")
            self.pw["LightningRod"] -= 1
        for _ in range(self.pw.get("Spinner", 0)):
            self.channel("G")
        for _ in range(self.pw.get("CreativeAi", 0)):
            self.add_random_power(free=False)
        if self.pw.get("Coolant"):
            self.gain_block(self.pw["Coolant"] * len({o[0] for o in self.orbs}), powered=False)
        for o in list(self.orbs):
            if o[0] == "P":
                self.passive(o)
        if self.orbs:
            for _ in range(self.pw.get("Loop", 0)):
                self.passive(self.orbs[0])
        if self.turn > 1:
            if self.clarity:
                self.clarity -= 1
                self.next_draw += 1
            if self.radiance:
                self.radiance -= 1
                self.energy += 1
            if self.ritual:
                self.gain_str(self.ritual)
        self.draw_n(5 + self.pw.get("MachineLearning", 0) + self.turn_draw())
        self.next_draw = 0
        self.retain_turn = self.nost_used = False
        self.pw.pop("Strangle", None)
        if self.ret:                                   # Bolas / Thrumming Hatchet come back
            for uid in self.ret:
                for pile in (self.disc, self.draw):
                    c = next((d for d in pile if d.uid == uid), None)
                    if c and len(self.hand) < HAND_MAX:
                        pile.remove(c)
                        self.hand.append(c)
                        break
            self.ret = []
        p = self.pw
        if p:
            if p.get("PrepTime"):
                self.vigor += p["PrepTime"]
            if p.get("RollingBoulder"):
                for e in self.alive():
                    self.raw(e, p["RollingBoulder"])
                p["RollingBoulder"] += p.get("RollingBoulderInc", 5)
            for _ in range(p.get("Mayhem", 0)):
                if self.draw:
                    _autoplay(self, self.draw[-1], self.draw)
            for _ in range(p.get("Entropy", 0)):
                _transform_worst(self)
        if self.turn == 1 and "GamblingChip" in rh:
            _gambling_chip(self)
        if self.turn == 1 and "Bellows" in rh:
            self.upg |= {c.uid for c in self.hand}
        if self.turn == 1 and "BoneTea" in rh:        # (one combat only: drop the relic once it is used up)
            self.upg |= {c.uid for c in self.hand if "potion" not in c.t}
        self.in_turn = True
        self.T_turn = self._t_rem()          # fixed for the turn: damage must not shrink future value
        for h in HOOKS["start_turn"]:
            h(self)

    def turn_energy(self):
        rh, t = self.rh, self.turn
        e = sum(1 for k in ENERGY_RELICS if k in rh)
        if t == 1:
            e += (1 if "Lantern" in rh else 0) + (4 if "VeryHotCocoa" in rh else 0)
            e += 1 if "BoomingConch" in rh and self.kind == "elite" else 0
            e += -2 if "Bread" in rh else 0
        elif "Bread" in rh:
            e += 1
        if "HappyFlower" in rh and t % 3 == 0:
            e += 1
        if "FakeHappyFlower" in rh and t % 5 == 0:
            e += 1
        if "Candelabra" in rh and t == 2:
            e += 2
        if "Chandelier" in rh and t == 3:
            e += 3
        if "PaelsFlesh" in rh and t >= 3:
            e += 1
        if "SealOfGold" in rh:
            e += 1
        return e

    def turn_draw(self):
        rh, t = self.rh, self.turn
        d = self.next_draw
        if t == 1:
            d += (2 if "BagOfPreparation" in rh else 0) + (2 if "RingOfTheSnake" in rh else 0)
            d += 2 if "BoomingConch" in rh and self.kind == "elite" else 0
            d -= 2 if "BigMushroom" in rh else 0
        if "RingOfTheDrake" in rh and t <= 3:
            d += 2
        d += (1 if "PaelsBlood" in rh else 0) + (2 if "SneckoEye" in rh else 0) + (2 if "Fiddle" in rh else 0)
        if "Pendulum" in rh and t % 3 == 0:
            d += 1
        if "PollinousCore" in rh and t % 4 == 0:
            d += 2
        return d

    def turn_relics(self):
        rh, t = self.rh, self.turn
        if "Sai" in rh:
            self.gain_block(7, powered=False)
        if "HornCleat" in rh and t == 2:
            self.gain_block(14, powered=False)
        if "CaptainsWheel" in rh and t == 3:
            self.gain_block(18, powered=False)
        if "SparklingRouge" in rh and t == 3:
            self.gain_str(1)
            self.dex += 1
        if "Brimstone" in rh:
            self.gain_str(2)
            for e in self.alive():
                e.str += 1
        if "MercuryHourglass" in rh:
            for e in self.alive():
                self.raw(e, 3)
        if "MrStruggles" in rh:
            for e in self.alive():
                self.raw(e, t)
        if "EmotionChip" in rh and self.lost_prev:
            for o in list(self.orbs):
                self.passive(o)
        if "ToastyMittens" in rh and self.hand:
            worst = min(self.hand, key=lambda d: (d.t["type"] not in ("Status", "Curse"), d.t["rarity"] != "Basic"))
            self.hand.remove(worst)
            self.exh.append(worst)
            self.gain_str(1)
        if "Crossbow" in rh:
            atk = POWER_POOL.get("_attacks") or []
            if atk and len(self.hand) < HAND_MAX:
                c = self.new(tmpl(self.rng.choice(atk)))
                self.hand.append(c)
                self.free.add(c.uid)
        if "HistoryCourse" in rh and self.last_attack is not None:
            self.resolve(Card(-1, self.last_attack), 0, False)

    def end_relics(self):
        rh = self.rh
        if not rh:
            return
        if "CloakClasp" in rh:
            self.gain_block(len(self.hand), powered=False)
        if "ScreamingFlagon" in rh and not self.hand:
            for e in self.alive():
                self.raw(e, 20)
        if "StoneCalendar" in rh and self.turn == 7:
            for e in self.alive():
                self.raw(e, 52)
        if "RippleBasin" in rh and self.atk_turn == 0:
            self.gain_block(4, powered=False)
        if "Orichalcum" in rh and self.blk == 0:
            self.gain_block(6, powered=False)
        if "FakeOrichalcum" in rh and self.blk == 0:
            self.gain_block(3, powered=False)
        if "ParryingShield" in rh and self.blk >= 10:
            self.raw(self.rand_enemy(), 6)
        if "Pocketwatch" in rh and self.played <= 3:
            self.next_draw += 3
        if "GoldPlatedCables" in rh and self.orbs:
            self.passive(self.orbs[0])

    def end_turn(self):
        for h in HOOKS["end_turn"]:
            h(self)
        self.in_turn = False
        self.no_attack_turn = self.atk_turn == 0
        self.unspent = self.energy
        if self.plating:
            self.gain_block(self.plating, powered=False)
        self.end_relics()
        if self.bombs:
            for b in self.bombs:
                b[0] -= 1
                if b[0] <= 0:
                    for e in self.alive():
                        self.raw(e, b[1])
            self.bombs = [b for b in self.bombs if b[0] > 0]
        for c in self.hand:
            if c.t.get("burn"):
                self.take(c.t["burn"])
        for o in list(self.orbs):
            if o[0] != "P":
                self.passive(o)
        if self.pw.get("Hailstorm") and any(o[0] == "F" for o in self.orbs):
            for e in self.alive():
                self.raw(e, self.pw["Hailstorm"])
        for _ in range(self.pw.get("ConsumingShadow", 0)):
            self.evoke_next()
        self.str_ -= self.tmp_str
        self.dex -= self.tmp_dex
        self.tmp_str = self.tmp_dex = 0
        keep = []
        for c in self.hand:
            if "potion" in c.t:
                keep.append(c)
            elif "Ethereal" in c.t["kw"]:
                self.exhaust(c)
            elif ("RunicPyramid" in self.rh or ("RingingTriangle" in self.rh and self.turn == 1)
                  or "Retain" in c.t["kw"] or self.retain_turn):
                keep.append(c)
            else:
                self.disc.append(c)
        self.hand = keep
        if "Bookmark" in self.rh and keep:          # a random Retained card costs 1 less until played
            opts = [c for c in keep if "potion" not in c.t and isinstance(c.t["cost"], int)
                    and c.t["cost"] + self.cmod.get(c.uid, 0) > 0]
            if opts:
                c = self.rng.choice(opts)
                self.cmod[c.uid] = self.cmod.get(c.uid, 0) - 1
                self.bmk = self.bmk + (c.uid,)
        self.weak = max(0, self.weak - 1)
        self.frail = max(0, self.frail - 1)
        self.vuln = max(0, self.vuln - 1)
        self.noblock = max(0, self.noblock - 1)

    def enemy_turn(self):
        for h in HOOKS["enemy_turn"]:
            h(self)
        self.eside = True                  # not "your turn": Demon Tongue / Regalite don't react to the enemies
        for e in self.alive():
            e.block = 0
            if e.poison:
                self.raw(e, e.poison)
                e.poison -= 1
                if e.hp <= 0:
                    continue
            if e.demise:
                self.raw(e, e.demise)
                if e.hp <= 0:
                    continue
            mv = e.move()
            if mv:
                if mv["dmg"]:
                    d = mv["dmg"] + e.str
                    if e.weak:
                        d *= 0.6 if "PaperKrane" in self.rh else 0.75
                    if self.beetle:
                        d *= 0.7
                    for _ in range(max(1, mv["hits"])):
                        self.take(int(d))
                        if self.thorns:
                            self.raw(e, self.thorns)
                e.str += mv.get("strength", 0)
                e.block += mv.get("block", 0)
                for db in mv.get("debuffs", []):
                    if db == "Weak":
                        self.weak += 2
                    elif db == "Vulnerable":
                        self.vuln += 2
                    elif db == "Frail":
                        self.frail += 2
                for s in mv.get("statuses", []):
                    self.add_status(STATUS_IDS[s], 1)
            e.mi += 1
            e.vuln = max(0, e.vuln - 1)
            e.weak = max(0, e.weak - 1)
        if self.shk:
            for e, n in self.shk:
                e.str += n
            self.shk = []
        if self.shackle:
            for e in self.en:
                e.str += self.shackle
            self.shackle = 0
        self.beetle = max(0, self.beetle - 1)
        self.intangible = max(0, self.intangible - 1)
        self.eside = False

    def add_random_power(self, free):
        pool = POWER_POOL.get("defect") or []
        if not pool or len(self.hand) >= HAND_MAX:
            return
        c = self.new(tmpl(self.rng.choice(pool)))
        self.hand.append(c)
        if free:
            self.free.add(c.uid)

    # ---------- the bot ----------
    def t_rem(self):
        return self.T_turn

    def _t_rem(self):
        hp = sum(e.hp for e in self.alive())
        rate = max(10.0, self.dealt / max(1, self.turn))
        return max(1.0, min(8.0, hp / rate))

    def value(self):
        a = self.alive()
        if not a:
            return 1e6 - self.turn
        f = self.fval()
        v = self.dealt + W_KILL * self.kills
        frost = sum(max(0, 2 + f) for o in self.orbs if o[0] == "F")
        burn = sum(c.t.get("burn", 0) for c in self.hand)
        inc = self.incoming()
        v -= W_BLOCK * max(0, inc + burn - self.blk - frost)
        v += 0.05 * max(0, self.blk + frost - inc)
        T = self.t_rem()
        fut = min(T - 1, 2.0) * W_ORB        # later turns this orb will probably still be there
        for o in self.orbs:
            k = o[0]
            if k == "L":
                v += (0.9 + fut) * max(0, 3 + f) + 0.35 * max(0, 8 + f)
            elif k == "F":
                v += fut * 0.8 * max(0, 2 + f) + 0.3 * max(0, 5 + f)
            elif k == "G":
                v += (0.9 + fut * 0.7) * max(0, o[1] + f) * len(a) + 0.3 * 2 * max(0, o[1] + f) * len(a)
            elif k == "D":
                v += 0.45 * o[1] + (0.5 + fut) * max(0, 6 + f) * 0.6
            elif k == "P":
                v += 2.5 + fut * 2.0
        if self.pw.get("Hailstorm") and any(o[0] == "F" for o in self.orbs):
            v += self.pw["Hailstorm"] * len(a)
        no = max(1.5, len(self.orbs))
        T = T * W_POW
        v += T * (self.focus * no * 0.9 + self.str_ * 1.2 + self.dex * 1.2 + (self.slots - 3) * 1.2
                  + self.plating * 0.7 + self.thorns * 0.5 * len(a))
        p = self.pw
        ds = self.ds
        if p:
            loop = 1.5
            if self.orbs:
                k0, o0 = self.orbs[0][0], self.orbs[0]
                loop = {"L": 3 + f, "F": 0.8 * (2 + f), "D": 0.5 * (6 + f), "P": 2.5, "G": (o0[1] + f) * len(a)}[k0]
            frost_on = 1.0 if any(o[0] == "F" for o in self.orbs) else 0.7 * ds["frost"]
            v += T * (p.get("Loop", 0) * max(0, loop)
                      + p.get("Thunder", 0) * 0.5 * (0.3 + 0.5 * ds["light"])
                      + p.get("Hailstorm", 0) * len(a) * frost_on
                      + p.get("Coolant", 0) * 0.8 * max(1, len({o[0] for o in self.orbs}))
                      + p.get("MachineLearning", 0) * 2.5 + p.get("EchoForm", 0) * 5
                      + p.get("ConsumingShadow", 0) * 4 + p.get("CreativeAi", 0) * 2.5
                      + p.get("Spinner", 0) * max(0, 4 + f) * len(a) * 0.6
                      + p.get("Smokestack", 0) * len(a) * (0.2 + ds["status"])
                      + p.get("Iteration", 0) * 0.5 * ds["status"]
                      + p.get("Feral", 0) * 4 * min(1.0, ds["zero_atk"])
                      + p.get("OneForAll", 0) * ds["zero_atk"]
                      + p.get("TrashToTreasure", 0) * 3 * (0.2 + ds["status"])
                      - p.get("BiasedCognition", 0) * 0.5 * no)
            v += T * (p.get("PrepTime", 0) * 0.9 + p.get("RollingBoulder", 0) * 0.8 * len(a) + p.get("Mayhem", 0) * 4
                      + p.get("Automation", 0) * 1.0 + p.get("Calamity", 0) * 3 + p.get("Panache", 0) * 0.15 * len(a)
                      + p.get("Fasten", 0) * 0.6 + p.get("Nostalgia", 0) * 1.5 + p.get("Entropy", 0) * 1.0
                      + p.get("Stratagem", 0) * 1.0 + p.get("Curious", 0) * 1.2)
            v += p.get("Strangle", 0) * 1.5
            left = sum(1 for c in self.draw + self.disc + self.hand if c.t["type"] == "Power")
            v += left * (p.get("Storm", 0) * 4 + p.get("Subroutine", 0) * 1.5)
        v += p.get("Buffer", 0) * 8 + p.get("Fairy", 0) * 20 + p.get("LightningRod", 0) * 3.5 + p.get("SignalBoost", 0) * 4
        v += 2.5 * self.nextE + (4 if self.npf else 0) + 0.6 * self.next_block
        for b in self.bombs:
            v += b[1] * len(a) * 0.7 / b[0]
        v += W_POT * self.potential(inc, len(a)) + 0.3 * self.energy
        v -= 2.0 * self.created + W_HP * (self.maxhp - self.hp)
        for h in HOOKS["value"]:
            v += h(self)
        return v

    def static_value(self, t, inc_open, n_alive):
        g = t["g"]
        v = 0.0
        if "dmg" in g:
            v += g["dmg"] * g["hits"] * (n_alive if g["aoe"] else 1)
        if "block" in g:
            v += g["block"] * (1.3 if inc_open > 0 else 0.1)
        v += 4.0 * sum(n for _, n in g["ch"]) + 1.5 * g.get("draw", 0) + 2.0 * g.get("energy", 0)
        v += 6.0 * g.get("focus", 0) + 2.0 * g.get("tfocus", 0) + 2.0 * g.get("nextE", 0)
        if t["type"] == "Power":
            v += 6.0
        elif v == 0 and t["cost"] is not None:
            v = 4.0
        return v

    def potential(self, inc=None, n_alive=None):
        """Value still sitting in hand that this turn's energy can pay for."""
        a = n_alive if n_alive is not None else len(self.alive())
        inc_open = (self.incoming() if inc is None else inc) - self.blk
        cards = []
        for c in self.hand:
            k = self.cost_of(c)
            if k is None or "potion" in c.t:
                continue
            sv = self.static_value(c.t, inc_open, a)
            if c.t["cost"] == "X":
                sv *= max(0, self.energy)
                k = 0
            cards.append((sv / max(k, 0.5), k, sv))
        cards.sort(reverse=True)
        e, tot = self.energy, 0.0
        for _, k, sv in cards:
            if k <= e:
                e -= k
                tot += sv
        return tot

    def choose(self):
        if BOT_BEAM < 0:
            return self.choose_plan(-BOT_BEAM)
        if BOT_BEAM:
            p = self._plan
            if p:                        # follow this turn's plan while the hand is exactly what it expected
                uid, hand = p[0]
                if frozenset(h.uid for h in self.hand) == hand:
                    c = next((h for h in self.playable() if h.uid == uid), None)
                    if c is not None:
                        del p[0]
                        return c
                self._plan = None
            return self.choose_plan(BOT_BEAM)
        return self.choose_greedy()

    def _tries(self):
        """[(one-card gain, card, state after playing it)] for every distinct playable card."""
        cands = self.playable()
        if not cands:
            return [], 0.0
        base = self.value()
        out, seen = [], set()
        for c in cands:
            key = (c.t["id"], c.t["upg"], self.cost_of(c))
            if key in seen:
                continue
            seen.add(key)
            s = self.clone()
            cc = next(h for h in s.hand if h.uid == c.uid)
            s.play(cc)
            d = s.value() - base
            if "potion" in c.t:
                d -= self.pot_bar
            out.append((d, c, s))
        return out, base

    def choose_greedy(self):
        """Play the card whose immediate result looks best (one-card lookahead)."""
        tries, _ = self._tries()
        best, bv = None, 0.05
        for d, c, _s in tries:
            if d > bv:
                best, bv = c, d
        return best

    def choose_plan(self, beam):
        """Turn planning: for the `beam` most promising first cards, play out the rest of the turn greedily
        and keep the first card of the best whole-turn sequence. Catches orderings a one-card look misses
        (draw before you spend, Focus before you channel, set up before a big hit)."""
        tries, base = self._tries()
        if not tries:
            return None
        if len(tries) == 1:
            d, c, _s = tries[0]
            return c if d > 0.05 else None
        tries.sort(key=lambda x: -x[0])
        best, bv, plan = None, base + 0.05, None
        for d, c, s in tries[:beam]:
            pots = 1 if "potion" in c.t else 0
            seq = []
            for _ in range(10):
                if not s.alive():
                    break
                hand = frozenset(h.uid for h in s.hand)
                n = s.choose_greedy()
                if n is None:
                    break
                pots += "potion" in n.t
                seq.append((n.uid, hand))
                s.play(n)
            v = s.value() - pots * self.pot_bar
            if v > bv:
                best, bv, plan = c, v, seq
        self._plan = plan
        return best

    def potion_policy(self, phase):
        """Drink potions like a careful player: buffs/attacks/card potions on turn 1 of elites and bosses,
        defensive ones when a big hit is coming, healing when low, anything when in real danger."""
        pots = [c for c in self.hand if "potion" in c.t and c.t["pkind"] != "passive"]
        if not pots or not self.alive():
            return
        hard = self.kind in ("elite", "boss")
        open_dmg = self.incoming() - self.blk
        danger = open_dmg >= self.hp * 0.5 or self.hp - open_dmg <= self.maxhp * 0.2
        for c in pots:
            if c not in self.hand:            # an earlier potion's effect moved it (safety net)
                continue
            k = c.t["pkind"]
            ops = {o[0] for o in c.t["potion"]}
            use = False
            if k == "heal":
                use = self.hp < self.maxhp * 0.4
            elif danger and phase == "end":
                use = k in ("defend", "buff") or ("dmg" in ops or "dmg_all" in ops)
            elif hard and self.turn == 1 and phase == "start":
                use = k in ("buff", "attack", "cards") and not ({"tmp_str", "giant", "tmp_dex"} & ops)
            elif phase == "start" and hard:
                if "tmp_str" in ops or "giant" in ops:
                    use = sum(1 for h in self.hand if h.t["type"] == "Attack") >= 2
            elif phase == "end" and hard and k == "defend":
                use = open_dmg >= max(12, self.hp * 0.3)
            if phase == "end" and "tmp_dex" in ops:
                use = use or (danger and any(h.t["g"].get("block") for h in self.hand if "potion" not in h.t))
            if use:
                self.play(c)
                if not self.alive():
                    return

    def run(self):
        while self.turn < TURN_CAP:
            self.start_turn()
            self.potion_policy("start")
            for _ in range(40):
                if not self.alive():
                    break
                c = self.choose()
                if c is None:
                    self.potion_policy("end")
                    c = self.choose()
                    if c is None:
                        break
                self.play(c)
            if not self.alive():
                return True
            self.end_turn()
            if not self.alive():
                return True
            self.enemy_turn()
            if self.hp <= 0:
                return False
        return False


# Potion effects as ops for Combat.use_potion. Values come from the game's own potion vars.

_src = "def _copy_fields(s, c):\n" + "".join(f"    c.{k} = s.{k}\n" for k in Combat.__slots__)
_src += "def _blank_fields(c):\n" + "".join(f"    c.{k} = None\n" for k in Combat.__slots__)
exec(_src)          # straight-line copy/init functions: the fastest way to handle a slots object in CPython and PyPy

def _pfx(c, v):
    d = lambda k, x=0: int(v.get(k) or x)
    return {
        "BlockPotion": [("block", d("Block"))], "ShipInABottle": [("block", d("Block")), ("next_block", d("Block"))],
        "EnergyPotion": [("energy", d("Energy"))], "CureAll": [("energy", d("Energy")), ("draw", d("Cards"))],
        "SwiftPotion": [("draw", d("Cards"))], "SneckoOil": [("draw", d("Cards")), ("snecko", 0)],
        "BottledPotential": [("reshuffle", d("Cards"))], "GlowwaterPotion": [("exhaust_hand", 0), ("draw", d("Cards"))],
        "Clarity": [("draw", d("Cards")), ("clarity", d("ClarityPower"))],
        "FirePotion": [("dmg", d("Damage"))], "PotionShapedRock": [("dmg", d("Damage"))],
        "ExplosiveAmpoule": [("dmg_all", d("Damage"))], "FoulPotion": [("dmg_all", d("Damage")), ("self_dmg", d("Damage"))],
        "StrengthPotion": [("str", d("StrengthPower"))], "FlexPotion": [("tmp_str", d("StrengthPower"))],
        "DexterityPotion": [("dex", d("DexterityPower"))], "SpeedPotion": [("tmp_dex", d("DexterityPower"))],
        "FyshOil": [("str", d("StrengthPower")), ("dex", d("DexterityPower"))],
        "FocusPotion": [("focus", d("FocusPower"))], "PotionOfCapacity": [("slots", d("Repeat", 2))],
        "EssenceOfDarkness": [("dark_fill", 0)], "VulnerablePotion": [("vuln", d("VulnerablePower"))],
        "WeakPotion": [("weak", d("WeakPower"))],
        "PotionOfBinding": [("vuln_all", d("VulnerablePower")), ("weak_all", d("WeakPower"))],
        "PoisonPotion": [("poison", d("PoisonPower"))], "PowderedDemise": [("demise", d("Demise"))],
        "ShacklingPotion": [("shackle", d("StrengthPower"))], "BeetleJuice": [("beetle", d("Repeat", 4))],
        "GhostInAJar": [("intangible", d("IntangiblePower", 1))], "HeartOfIron": [("plating", d("PlatingPower"))],
        "LiquidBronze": [("thorns", d("ThornsPower"))], "RegenPotion": [("regen", d("RegenPower"))],
        "LuckyTonic": [("buffer", d("BufferPower", 1))], "FairyInABottle": [("fairy", 30)],
        "BloodPotion": [("heal", d("HealPercent"))], "Ambergris": [("heal", d("HealPercent"))],
        "Fortifier": [("triple_block", 0)], "Duplicator": [("dup", 1)], "GigantificationPotion": [("giant", 1)],
        "MazalethsGift": [("ritual", d("RitualPower", 1))],
        "RadiantTincture": [("energy", d("Energy")), ("radiance", d("RadiancePower", 3))],
        "DistilledChaos": [("chaos", d("Repeat", 3))], "LiquidMemories": [("memories", 0)],
        "AttackPotion": [("gen", "_attacks")], "SkillPotion": [("gen", "_skills")], "PowerPotion": [("gen", "_powers_d")],
        "ColorlessPotion": [("gen", "_colorless")], "OrobicAcid": [("gen_free3", 0)],
        "BlessingOfTheForge": [("forge_hand", 0)],
        "CosmicConcoction": [("add_up", "_colorless", d("Cards", 3))], "CunningPotion": [("shivs", d("Cards", 3))],
    }.get(c)


POT_KIND = {}
for _k in ("str", "dex", "focus", "slots", "dark_fill", "plating", "thorns", "ritual", "radiance", "clarity",
           "buffer", "regen", "beetle"):
    POT_KIND[_k] = "buff"
for _k in ("block", "next_block", "intangible", "triple_block", "weak", "weak_all", "shackle", "tmp_dex"):
    POT_KIND[_k] = "defend"
for _k in ("dmg", "dmg_all", "poison", "demise", "vuln", "vuln_all", "giant", "tmp_str"):
    POT_KIND[_k] = "attack"
for _k in ("energy", "draw", "gen", "gen_free3", "add_up", "shivs", "chaos", "memories", "reshuffle", "snecko",
           "exhaust_hand", "dup", "forge_hand"):
    POT_KIND[_k] = "cards"
POT_KIND["heal"] = "heal"
POT_KIND["fairy"] = "passive"


def potion_template(p, key=None):
    """A potion as a free pseudo-card the bot can play once (None if its effect isn't modelled)."""
    ops = _pfx(p["class"], p.get("vars") or {})
    if not ops:
        return None
    key = key or next(k for k, x in gd()["potions"].items() if x is p)
    target = "AllEnemies" if any(o[0] in ("dmg_all",) for o in ops) else "AnyEnemy"
    return {"id": key, "name": p["name"], "cls": "Potion:" + p["class"], "type": "Skill",
            "cost": 0, "kw": {"Innate"}, "v": {}, "text": G.describe(p).replace("\n", " "), "target": target,
            "rarity": p.get("rarity"), "pool": "potion", "upg": False, "g": {"ch": [], "st": []},
            "potion": ops, "cover": "full", "pkind": POT_KIND.get(ops[0][0], "buff")}


# ---------- special cards ----------
def _evoke_times(s, n):
    for i in range(n):
        s.evoke_next(dequeue=(i == n - 1))


def _barrage(s, c, t, x, z):
    s.attack(s.target(), t["v"]["Damage"], len(s.orbs), z)


def _claw(s, c, t, x, z):
    s.attack(s.target(), t["v"]["Damage"] + s.claw, 1, z)
    s.claw += t["v"].get("Increase", 2)


def _compile(s, c, t, x, z):
    s.attack(s.target(), t["v"]["Damage"], 1, z)
    s.draw_n(len({o[0] for o in s.orbs}))


def _hologram(s, c, t, x, z):
    s.gain_block(t["v"]["Block"])
    pick = [d for d in s.disc if d.t["type"] not in ("Status", "Curse")]
    if pick and len(s.hand) < HAND_MAX:
        best = max(pick, key=lambda d: (d.t["rarity"] != "Basic", (d.t["cost"] if isinstance(d.t["cost"], int) else 1)))
        s.disc.remove(best)
        s.hand.append(best)


def _lightning_rod(s, c, t, x, z):
    s.gain_block(t["v"]["Block"])
    s.pw["LightningRod"] = s.pw.get("LightningRod", 0) + int(t["v"].get("LightningRodPower", 2))


def _momentum(s, c, t, x, z):
    s.attack(s.target(), t["v"]["Damage"], 1, z)
    s.cmod[c.uid] = -99


def _uproar(s, c, t, x, z):
    s.attack(s.target(), t["v"]["Damage"], 2, z)
    atk = [d for d in s.draw if d.t["type"] == "Attack"]
    if atk:
        d = s.rng.choice(atk)
        s.draw.remove(d)
        s.resolve(d, 0, False)
        (s.exh if "Exhaust" in d.t["kw"] else s.disc).append(d)


def _adaptive(s, c, t, x, z):
    s.attack(s.target(), t["v"]["Damage"], 1, z)
    n = s.new(t)
    s.cmod[n.uid] = -99
    s.disc.append(n)


def _all_for_one(s, c, t, x, z):
    s.attack(s.target(), t["v"]["Damage"], 1, z)
    for d in list(s.disc):
        if s.cost_of(d) == 0 and len(s.hand) < HAND_MAX:
            s.disc.remove(d)
            s.hand.append(d)


def _power(name, var=None, default=1):
    def f(s, c, t, x, z):
        s.pw[name] = s.pw.get(name, 0) + int(t["v"].get(var, default) if var else default)
    return f


def _consuming(s, c, t, x, z):
    for _ in range(int(t["v"].get("Repeat", 2))):
        s.channel("D")
    s.pw["ConsumingShadow"] = s.pw.get("ConsumingShadow", 0) + 1


def _flak(s, c, t, x, z):
    n = 0
    for pile in (s.hand, s.draw, s.disc):
        st = [d for d in pile if d.t["type"] == "Status"]
        for d in st:
            pile.remove(d)
            s.exh.append(d)
        n += len(st)
    for _ in range(n):
        s.attack(s.rand_enemy(), t["v"]["Damage"], 1, z)


def _genetic(s, c, t, x, z):
    s.gain_block(t.get("ga_block", GA_BLOCK))     # your card's real block from the save when known


def _helix(s, c, t, x, z):
    s.attack(s.target(), t["v"]["Damage"], s.spent, z)


def _modded(s, c, t, x, z):
    s.slots = min(10, s.slots + int(t["v"].get("Repeat", 1)))
    s.draw_n(int(t["v"].get("Cards", 1)))
    s.cmod[c.uid] = s.cmod.get(c.uid, 0) + 1


def _hand_cards(s, but=None):
    """The cards in hand - potions sit in the hand list too, and card effects must never move or change them."""
    return [h for h in s.hand if "potion" not in h.t and h is not but]


def _reboot(s, c, t, x, z):
    s.draw += _hand_cards(s) + s.disc
    s.hand, s.disc = [h for h in s.hand if "potion" in h.t], []
    s.rng.shuffle(s.draw)
    s.draw_n(int(t["v"].get("Cards", 4)))


def _shatter(s, c, t, x, z):
    for e in s.alive():
        s.attack(e, t["v"]["Damage"], 1, z)
    for _ in range(len(s.orbs)):
        s.evoke_next(False)
        s.evoke_next()


def _voltaic(s, c, t, x, z):
    for _ in range(s.lch):
        s.channel("L")


def _bulk_up(s, c, t, x, z):
    s.slots = max(0, s.slots - 1)
    s.orbs = s.orbs[:s.slots]
    s.generic(c, t, z)


def _capacitor(s, c, t, x, z):
    s.slots = min(10, s.slots + int(t["v"].get("Repeat", 2)))


def _chaos(s, c, t, x, z):
    for _ in range(int(t["v"].get("Repeat", 1))):
        s.channel(s.rng.choice("LFDPG"))


def _chill(s, c, t, x, z):
    for _ in s.alive():
        s.channel("F")


def _compact(s, c, t, x, z):
    s.gain_block(t["v"]["Block"])
    fuel = tmpl("CARD.FUEL")
    s.hand = [s.new(fuel) if h.t["type"] == "Status" else h for h in s.hand]


def _darkness(s, c, t, x, z):
    s.channel("D")
    for o in s.orbs:
        if o[0] == "D":
            for _ in range(2 if t["upg"] else 1):
                s.passive(o)


def _double_energy(s, c, t, x, z):
    s.energy *= 2


def _ftl(s, c, t, x, z):
    s.attack(s.target(), t["v"]["Damage"], 1, z)
    if s.played - 1 < t["v"].get("PlayMax", 3):
        s.draw_n(1)


def _scavenge(s, c, t, x, z):
    if _hand_cards(s):
        worst = min(_hand_cards(s), key=lambda d: (d.t["type"] not in ("Status", "Curse"), d.t["rarity"] != "Basic"))
        s.hand.remove(worst)
        s.exh.append(worst)
    s.nextE += t["v"].get("Energy", 2)


def _scrape(s, c, t, x, z):
    s.attack(s.target(), t["v"]["Damage"], 1, z)
    before = len(s.hand)
    s.draw_n(int(t["v"].get("Cards", 4)))
    drawn = s.hand[before:]
    n = 0
    for d in drawn:
        if s.cost_of(d) != 0:
            s.hand.remove(d)
            s.disc.append(d)
            n += 1
    _discarded(s, n)


def _discarded(s, n):
    """Relics (Tingsha, Tough Bandages) and character hooks that react to cards discarded during your turn."""
    for h in HOOKS["discard"]:
        h(s, n)
    rh = s.rh
    for _ in range(n):
        if "Tingsha" in rh:
            s.raw(s.rand_enemy(), rvar("Tingsha", "Damage", 3))
        if "ToughBandages" in rh:
            s.gain_block(rvar("ToughBandages", "Block", 3), powered=False)


def _gambling_chip(s):
    """Gambling Chip (turn 1): discard any number of cards, draw that many. Policy: throw away the dead cards
    (Statuses, Curses, unplayables) and any card worse than an average draw from the pile; Ethereal ones are
    kept, since they exhaust themselves at end of turn instead of coming back."""
    pile = [d for d in s.draw + s.disc if "potion" not in d.t]
    if not pile:
        return
    inc, a = s.incoming() - s.blk, len(s.alive())
    avg = sum(s.static_value(d.t, inc, a) for d in pile) / len(pile)
    out = [h for h in s.hand if "potion" not in h.t and "Ethereal" not in h.t["kw"]
           and (h.t["cost"] is None or h.t["type"] in ("Status", "Curse") or s.static_value(h.t, inc, a) < 0.5 * avg)]
    for h in out:
        s.hand.remove(h)
        s.disc.append(h)
    s.draw_n(len(out))
    _discarded(s, len(out))


def _sunder(s, c, t, x, z):
    tg = s.target()
    k = s.kills
    s.attack(tg, t["v"]["Damage"], 1, z)
    if s.kills > k:
        s.energy += int(t["v"].get("Energy", 3))


def _synchronize(s, c, t, x, z):
    s.tfocus += t["v"].get("CalculationExtra", 1) * len({o[0] for o in s.orbs})


def _synthesis(s, c, t, x, z):
    s.attack(s.target(), t["v"]["Damage"], 1, z)
    s.npf = True


def _tempest(s, c, t, x, z):
    for _ in range(x + (1 if t["upg"] else 0)):
        s.channel("L")


def _multicast(s, c, t, x, z):
    _evoke_times(s, x + (1 if t["upg"] else 0))


def _dualcast(s, c, t, x, z):
    if s.orbs:
        _evoke_times(s, 2)


def _quadcast(s, c, t, x, z):
    if s.orbs:
        _evoke_times(s, int(t["v"].get("Repeat", 4)))


def _tesla(s, c, t, x, z):
    tg = s.target()
    s.attack(tg, t["v"]["Damage"], 1, z)
    for o in s.orbs:
        if o[0] == "L":
            for _ in range(2 if t["upg"] else 1):
                s.passive(o, tg if tg and tg.hp > 0 else None)


def _white_noise(s, c, t, x, z):
    s.add_random_power(free=True)


def _biased(s, c, t, x, z):
    s.focus += t["v"].get("FocusPower", 5)
    s.pw["BiasedCognition"] = s.pw.get("BiasedCognition", 0) + 1


def _noop(s, c, t, x, z):
    pass


def _restless(s, c, t, x, z):
    if not s.hand:
        s.draw_n(t["v"].get("Cards", 2))
        s.energy += t["v"].get("Energy", 2)


def _panic(s, c, t, x, z):
    s.gain_block(t["v"].get("Block", 30))
    s.noblock = 2


def _gambit(s, c, t, x, z):
    s.gain_block(t["v"].get("Block", 50))
    s.gambit = True


SPECIAL = {
    "Barrage": _barrage, "Claw": _claw, "CompileDriver": _compile, "Hologram": _hologram,
    "LightningRod": _lightning_rod, "MomentumStrike": _momentum, "Uproar": _uproar,
    "AdaptiveStrike": _adaptive, "AllForOne": _all_for_one, "Buffer": _power("Buffer", "BufferPower"),
    "ConsumingShadow": _consuming, "Coolant": _power("Coolant", "CoolantPower"),
    "CreativeAi": _power("CreativeAi"), "EchoForm": _power("EchoForm"), "FlakCannon": _flak,
    "GeneticAlgorithm": _genetic, "HelixDrill": _helix, "ImitationLearning": _noop,
    "MachineLearning": _power("MachineLearning", "Cards"), "Modded": _modded,
    "OneForAll": _power("OneForAll", "OneForAllPower", 3), "Reboot": _reboot, "Shatter": _shatter,
    "SignalBoost": _power("SignalBoost"), "Spinner": _power("Spinner"),
    "TrashToTreasure": _power("TrashToTreasure"), "Voltaic": _voltaic, "BulkUp": _bulk_up,
    "Capacitor": _capacitor, "Chaos": _chaos, "Chill": _chill, "Compact": _compact,
    "Darkness": _darkness, "DoubleEnergy": _double_energy, "Ftl": _ftl, "FTL": _ftl,
    "Feral": _power("Feral"), "Hailstorm": _power("Hailstorm", "HailstormPower", 6),
    "Ignition": _noop, "Iteration": _power("Iteration", "IterationPower", 2),
    "Loop": _power("Loop", "Loop"), "Scavenge": _scavenge, "Scrape": _scrape,
    "Smokestack": _power("Smokestack", "SmokestackPower", 5), "Storm": _power("Storm", "StormPower"),
    "Subroutine": _power("Subroutine"), "Sunder": _sunder, "Synchronize": _synchronize,
    "Synthesis": _synthesis, "Tempest": _tempest, "TeslaCoil": _tesla,
    "Thunder": _power("Thunder", "ThunderPower", 8), "WhiteNoise": _white_noise,
    "MultiCast": _multicast, "Dualcast": _dualcast, "Quadcast": _quadcast,
    "BiasedCognition": _biased, "Restlessness": _restless, "PanicButton": _panic, "TheGambit": _gambit,
}

POWER_POOL = {}




# ---------- colorless cards (shops, rewards, events) ----------
def _rand(s, key):
    pool = POWER_POOL.get(key) or []
    return s.rng.choice(pool) if pool else None


def _add_card(s, cid, free=False):
    if cid and len(s.hand) < HAND_MAX:
        try:
            c = s.new(tmpl(cid))
        except KeyError:
            return None
        s.hand.append(c)
        if free:
            s.free.add(c.uid)
        if s.belt and "potion" in c.t:            # Belt Buckle: holding a potion again removes the Dexterity
            s.belt = False
            s.dex -= rvar("BeltBuckle", "DexterityPower", 2)
        return c


def _sv(s, t):
    return s.static_value(t, s.incoming() - s.blk, len(s.alive()))


def _autoplay(s, c, pile):
    """Play a card from a pile for free (Mayhem, Catastrophe, Beat Down)."""
    pile.remove(c)
    if c.t["cost"] is None or "potion" in c.t:
        s.disc.append(c)
        return
    s.resolve(c, 0, True)
    (s.exh if "Exhaust" in c.t["kw"] else s.disc).append(c)


def _junk(s, c):
    t = c.t
    return 0 if t["type"] in ("Status", "Curse") else 1 if t["rarity"] == "Basic" else 2


def _transform_worst(s):
    if not _hand_cards(s):
        return
    c = min(_hand_cards(s), key=lambda d: (_junk(s, d), _sv(s, d.t)))
    new = _rand(s, "_any_defect")
    if new:            # a new Card object: the bot's lookahead copies share Card objects with the real fight
        s.hand[s.hand.index(c)] = Card(c.uid, tmpl(new))


def _generic_then(extra):
    def f(s, c, t, x, z):
        s.generic(c, t, z)
        extra(s, c, t)
    return f


def _alchemize(s, c, t, x, z):
    _add_card(s, _rand(s, "_pots"))


def _anointed(s, c, t, x, z):
    for d in [d for d in s.draw if d.t["rarity"] == "Rare"]:
        if len(s.hand) >= HAND_MAX:
            break
        s.draw.remove(d)
        s.hand.append(d)


def _beat_down(s, c, t, x, z):
    for _ in range(int(t["v"].get("Cards", 3))):
        atk = [d for d in s.disc if d.t["type"] == "Attack" and d is not c]
        if not atk or not s.alive():
            break
        _autoplay(s, s.rng.choice(atk), s.disc)


def _catastrophe(s, c, t, x, z):
    for _ in range(int(t["v"].get("Cards", 2))):
        if not s.draw or not s.alive():
            break
        _autoplay(s, s.rng.choice(s.draw), s.draw)


def _dark_shackles(s, c, t, x, z):
    e = s.target()
    if e:
        n = int(t["v"].get("StrengthLoss", 9))
        e.str -= n
        s.shk.append((e, n))


def _pick_add(s, pool, n=3):
    opts = [p for p in (_rand(s, pool) for _ in range(n)) if p]
    if opts:
        best = max(opts, key=lambda k: _sv(s, tmpl(k)))
        _add_card(s, best, free=True)


def _discovery(s, c, t, x, z):
    _pick_add(s, "_any_defect")


def _splash(s, c, t, x, z):
    _pick_add(s, "_other_attacks")


def _jack(s, c, t, x, z):
    for _ in range(int(t["v"].get("Cards", 1))):
        _add_card(s, _rand(s, "_colorless"))


def _fisticuffs(s, c, t, x, z):
    before = s.dealt
    s.attack(s.target(), t["v"]["Damage"], 1, z)
    s.gain_block(max(0, s.dealt - before), powered=False)


def _gold_axe(s, c, t, x, z):
    s.attack(s.target(), s.cards_total, 1, z)


def _mind_blast(s, c, t, x, z):
    s.attack(s.target(), len(s.draw), 1, z)


def _hidden_gem(s, c, t, x, z):
    cands = [d for d in s.draw if not d.t.get("replay") and d.t["cost"] is not None and "potion" not in d.t]
    if cands:
        d = max(cands, key=lambda d: _sv(s, d.t))
        s.draw[s.draw.index(d)] = Card(d.uid, dict(d.t, replay=int(t["v"].get("Replay", 2))))   # never edit a shared Card


def _impatience(s, c, t, x, z):
    if not any(h.t["type"] == "Attack" for h in s.hand):
        s.draw_n(int(t["v"].get("Cards", 2)))


def _jackpot(s, c, t, x, z):
    s.attack(s.target(), t["v"]["Damage"], 1, z)
    for _ in range(int(t["v"].get("Cards", 3))):
        _add_card(s, _rand(s, "_zero"))


def _omnislice(s, c, t, x, z):
    e = s.target()
    if not e:
        return
    hp0 = e.hp
    s.attack(e, t["v"]["Damage"], 1, z)
    dealt = max(0, hp0 - max(0, e.hp))
    for o in s.alive():
        if o is not e:
            s.raw(o, dealt)


def _prolong(s, c, t, x, z):
    s.next_block += s.blk


def _purity(s, c, t, x, z):
    # thin the deck for this fight: curses/statuses first, then basic Strikes (never your real cards or Defends)
    junk = sorted([h for h in _hand_cards(s, c) if (_junk(s, h) == 0 or (_junk(s, h) == 1 and h.t["type"] == "Attack"))],
                  key=lambda h: _junk(s, h))
    for h in junk[:int(t["v"].get("Cards", 3))]:
        s.hand.remove(h)
        s.exhaust(h)


def _rend(s, c, t, x, z):
    e = s.target()
    if not e:
        return
    debuffs = sum(1 for v in (e.vuln, e.weak, e.poison, e.demise) if v) + (1 if e.str < 0 else 0)
    s.attack(e, t["v"].get("CalculationBase", 10) + t["v"].get("ExtraDamage", 5) * debuffs, 1, z)


def _scrawl(s, c, t, x, z):
    s.draw_n(HAND_MAX - len(s.hand))


def _fetch(kind):
    def f(s, c, t, x, z):
        cands = [d for d in s.draw if d.t["type"] == kind]
        if cands and len(s.hand) < HAND_MAX:
            d = max(cands, key=lambda d: _sv(s, d.t))
            s.draw.remove(d)
            s.hand.append(d)
    return f


def _seeker(s, c, t, x, z):
    s.attack(s.target(), t["v"]["Damage"], 1, z)
    if s.draw and len(s.hand) < HAND_MAX:
        opts = s.rng.sample(s.draw, min(int(t["v"].get("Cards", 3)), len(s.draw)))
        d = max(opts, key=lambda d: _sv(s, d.t))
        s.draw.remove(d)
        s.hand.append(d)


def _shockwave(s, c, t, x, z):
    n = int(t["v"].get("Power", 3))
    for e in s.alive():
        e.weak += n
        e.vuln += n


def _the_ball(s, c, t, x, z):
    key = ("ball", c.uid)
    s.attack(s.target(), t["v"]["Damage"] + s.ga.get(key, 0), 1, z)
    s.ga[key] = s.ga.get(key, 0) + t["v"].get("Increase", 10)


def _the_bomb(s, c, t, x, z):
    s.bombs.append([int(t["v"].get("Turns", 3)), int(t["v"].get("BombDamage", 40))])


def _thinking(s, c, t, x, z):
    s.draw_n(int(t["v"].get("Cards", 2)))
    rest = _hand_cards(s, c)
    if rest:
        w = min(rest, key=lambda h: (_junk(s, h) != 0, _sv(s, h.t)))
        s.hand.remove(w)
        s.draw.append(w)


def _volley(s, c, t, x, z):
    for _ in range(x):
        s.attack(s.rand_enemy(), t["v"]["Damage"], 1, z)


def _pw_set(name, var, default):
    def f(s, c, t, x, z):
        s.pw[name] = s.pw.get(name, 0) + int(t["v"].get(var, default) if var else default)
    return f


def _rolling(s, c, t, x, z):
    s.pw["RollingBoulder"] = s.pw.get("RollingBoulder", 0) + int(t["v"].get("RollingBoulderPower", 5))
    s.pw["RollingBoulderInc"] = int(t["v"].get("IncrementAmount", 5))


def _eternal_armor(s, c, t, x, z):
    s.plating += int(t["v"].get("PlatingPower", 9))


def _ret(s, c, t):
    s.ret.append(c.uid)


def _retain_hand(s, c, t):
    s.retain_turn = True


def _mad_science(s, c, t, x, z):
    s.generic(c, t, z)
    r = t.get("rider")
    if r == "CHOKING":
        s.pw["Strangle"] = s.pw.get("Strangle", 0) + 6
    elif r == "CHAOS":
        _add_card(s, _rand(s, "_any_defect"), free=True)
    elif r == "CURIOUS":
        s.pw["Curious"] = s.pw.get("Curious", 0) + 1
    elif r == "IMPROVEMENT":
        s.pw["Improvement"] = 1          # works after the fight (a permanent upgrade): valued by the event advisor


def _rocket_punch(s, c, t, x, z):
    s.generic(c, t, z)
    s.cmod.pop(c.uid, None)              # its discount lasts "until played"


SPECIAL.update({
    "RocketPunch": _rocket_punch,
    "MadScience": _mad_science,
    "Alchemize": _alchemize, "Anointed": _anointed, "BeatDown": _beat_down, "Catastrophe": _catastrophe,
    "DarkShackles": _dark_shackles, "Discovery": _discovery, "Splash": _splash, "JackOfAllTrades": _jack,
    "Fisticuffs": _fisticuffs, "GoldAxe": _gold_axe, "MindBlast": _mind_blast, "HiddenGem": _hidden_gem,
    "Impatience": _impatience, "Jackpot": _jackpot, "Omnislice": _omnislice, "Prolong": _prolong,
    "Purity": _purity, "Rend": _rend, "Scrawl": _scrawl, "SecretTechnique": _fetch("Skill"),
    "SecretWeapon": _fetch("Attack"), "SeekerStrike": _seeker, "Shockwave": _shockwave, "TheBall": _the_ball,
    "TheBomb": _the_bomb, "ThinkingAhead": _thinking, "Volley": _volley,
    "HuddleUp": lambda s, c, t, x, z: s.draw_n(int(t["v"].get("Cards", 2))),
    "Bolas": _generic_then(_ret), "ThrummingHatchet": _generic_then(_ret),
    "Equilibrium": _generic_then(_retain_hand), "Salvo": _generic_then(_retain_hand),
    "HandOfGreed": _generic_then(lambda s, c, t: None), "Knockdown": _generic_then(lambda s, c, t: None),
    "Hibernate": _generic_then(lambda s, c, t: None),
    "Automation": _pw_set("Automation", "Energy", 1), "Calamity": _pw_set("Calamity", None, 1),
    "Entropy": _pw_set("Entropy", "Cards", 1), "Fasten": _pw_set("Fasten", "ExtraBlock", 4),
    "Mayhem": _pw_set("Mayhem", None, 1), "Nostalgia": _pw_set("Nostalgia", None, 1),
    "Panache": _pw_set("Panache", "PanacheDamage", 10), "PrepTime": _pw_set("PrepTime", "PrepTimePower", 4),
    "Stratagem": _pw_set("Stratagem", None, 1), "RollingBoulder": _rolling, "EternalArmor": _eternal_armor,
})

def _init_pools():
    if POWER_POOL:
        return
    for k, c in gd()["cards"].items():
        if c["type"] == "Power" and c["rarity"] in ("Common", "Uncommon", "Rare"):
            POWER_POOL.setdefault(c["pool"], []).append(k)
        if c["rarity"] in ("Common", "Uncommon", "Rare") and c["type"] in ("Attack", "Skill", "Power"):
            if c["pool"] == "defect":
                POWER_POOL.setdefault("_any_defect", []).append(k)
                if c["type"] == "Attack":
                    POWER_POOL.setdefault("_attacks", []).append(k)
                elif c["type"] == "Skill":
                    POWER_POOL.setdefault("_skills", []).append(k)
                else:
                    POWER_POOL.setdefault("_powers_d", []).append(k)
            elif c["pool"] == "colorless":
                POWER_POOL.setdefault("_colorless", []).append(k)
            elif c["type"] == "Attack" and c["pool"] in ("ironclad", "silent", "necrobinder", "regent"):
                POWER_POOL.setdefault("_other_attacks", []).append(k)
            if c["pool"] in ("defect", "colorless") and c["cost"] == 0 and c["type"] in ("Attack", "Skill"):
                POWER_POOL.setdefault("_zero", []).append(k)
    for k, q in gd()["potions"].items():
        if _pfx(q["class"], q.get("vars") or {}):
            POWER_POOL.setdefault("_pots", []).append(k)


# ---------- evaluation ----------
KIND_MIX = [("weak", 3), ("normal", 9), ("elite", 4), ("boss", 4)]     # 20-trial cycle
KIND_MIX_A1 = [("weak", 3), ("normal", 9), ("elite", 6), ("boss", 4)]  # A1+: 60% more elites on the map

_FIGHTS = {}


def fights_for(act, asc=0):
    key = (act, E.asc_key(asc))
    if key in _FIGHTS:
        return _FIGHTS[key]
    fs = E.act_fights(enc(), act, asc=asc)
    out = {}
    for name, kind, mons in fs:
        out.setdefault(kind, []).append((name, mons))
    if "weak" not in out:
        out["weak"] = out.get("normal", [])
    _FIGHTS[key] = out
    return out


def deck_templates(deck):
    """deck: list of (card_id, upgraded) -> templates (anything the simulator can't model is left out)."""
    out = []
    for cid, up in deck:
        try:
            out.append(tmpl(cid, up))
        except KeyError:
            continue
    return out


def evaluate(deck, act=0, n=200, seed=1, maxhp=75, energy=3, slots=3, relics=("RELIC.CRACKED_CORE",),
             kinds=None, asc=0, relic_maxhp=True, fights=None, mix=None, beam=None):
    global BOT_BEAM
    if beam is None:
        return _evaluate(deck, act, n, seed, maxhp, energy, slots, relics, kinds, asc, relic_maxhp, fights, mix)
    old, BOT_BEAM = BOT_BEAM, beam
    try:
        return _evaluate(deck, act, n, seed, maxhp, energy, slots, relics, kinds, asc, relic_maxhp, fights, mix)
    finally:
        BOT_BEAM = old


def _evaluate(deck, act=0, n=200, seed=1, maxhp=75, energy=3, slots=3, relics=("RELIC.CRACKED_CORE",),
              kinds=None, asc=0, relic_maxhp=True, fights=None, mix=None):
    """Mean HP lost per fight over n fights, net of relic healing (deaths count as max HP + 30).

    beam: combat bot planning (None = BOT_BEAM; 0 = one-card lookahead, k = plan the turn for the k best cards).

    asc: ascension level (A1+ more elites, A8+ tougher enemies, A9+ deadlier enemies).
    relic_maxhp: add max-HP relics' bonus (off for a real save, whose max HP already includes them).
    Same seeds => paired comparisons between decks/relic sets.
    """
    _t0 = time.perf_counter()
    _init_pools()
    fl = fights or fights_for(act, asc)             # fights: your save's actual upcoming encounters, when known
    mix = [(k, w) for k, w in (mix or (KIND_MIX_A1 if asc >= 1 else KIND_MIX))
           if w > 0 and fl.get(k) and (kinds is None or k in kinds)]
    cycle = [k for k, w in mix for _ in range(w)]
    ts = deck_templates(deck)
    rc = relic_classes(relics)
    hp0 = maxhp + (sum(v for k, v in MAXHP_RELICS.items() if k in rc) if relic_maxhp else 0)
    end_heal = sum(v for k, v in END_HEAL.items() if k in rc)
    lost = wins = turns = 0
    by = {}
    for i in range(n):
        rng = random.Random(seed * 1000003 + i)
        kind = cycle[i % len(cycle)]
        name, mons = fl[kind][rng.randrange(len(fl[kind]))]
        cb = Combat(ts, mons, rng, hp0, hp0, energy, slots, relics, kind)
        won = cb.run()
        if won:
            hl = hp0 - max(cb.hp, 0) - cb.healed - end_heal
            if "MeatOnTheBone" in rc and cb.hp * 2 <= hp0:
                hl -= 12
        else:
            hl = maxhp + 30
        lost += hl
        wins += won
        turns += cb.turn
        b = by.setdefault(kind, [0, 0])
        b[0] += hl
        b[1] += 1
    return {"secs": time.perf_counter() - _t0, "hp_lost": lost / n, "win": wins / n, "turns": turns / n,
            "by_kind": {k: v[0] / v[1] for k, v in by.items()}}


def starter(char="defect"):
    return [(c, False) for c in STARTER[char]]


CHARACTER_MODULES = ("sts_char_ironclad", "sts_char_silent", "sts_char_necrobinder", "sts_char_regent")


def _load_characters():
    """Import every character module: the known ones (the .exe has no .py files to look for), plus any new
    sts_char_*.py next to this file."""
    import importlib
    import pathlib
    names = set(CHARACTER_MODULES) | {f.stem for f in pathlib.Path(__file__).parent.glob("sts_char_*.py")}
    for name in sorted(names):
        importlib.import_module(name)


_load_characters()


if __name__ == "__main__":
    import sys
    import time
    t0 = time.time()
    base = evaluate(starter(), act=0, n=200)
    print("starter act1:", base, f"{time.time() - t0:.1f}s")
    for extra in sys.argv[1:] or ["CARD.GLACIER", "CARD.DEFRAGMENT", "CARD.BALL_LIGHTNING", "CARD.SKIM"]:
        r = evaluate(starter() + [(extra, False)], act=0, n=200)
        print(f"+{extra}: {r['hp_lost']:.1f} (delta {base['hp_lost'] - r['hp_lost']:+.1f}) win {r['win']:.2f}")
