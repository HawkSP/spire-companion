"""The Silent for the combat simulator (sts_sim): Poison, Shivs, discard / Sly, Weak, retain and her powers.

Rules copied from the decompiled game (MegaCrit.Sts2.Core.Models.Cards / .Powers):
  * Poison ticks at the start of the enemy's turn (core enemy_turn) for its amount, then drops by 1; Accelerant
    makes it trigger min(amount, 1 + Accelerant) times. Poison is unblockable and ignores Vulnerable/Strength.
  * Sly: a Sly card discarded by a card effect (not the end-of-turn discard) is played for free right after the
    discard (CardCmd.DiscardAndDraw). Hand Trick gives single-turn Sly, Master Planner gives Sly to played Skills.
  * Shivs: 0-cost Exhaust attacks (4 / 6 dmg). Accuracy adds damage, Phantom Blades gives them Retain and +dmg to
    the first Shiv each turn, Fan of Knives makes them hit ALL enemies, Inky (Blade of Ink) applies 1 Weak.
  * Afterimage / Serpent Form / Strangle trigger on cards whose play started after they were applied.
  * Generated cards go to the discard pile when the hand is full.
Bot choices (which card to discard, which Skill gets Sly, what Nightmare copies) are made by simple policies.
"""
import sts_sim as S

S.STARTER["silent"] = (["CARD.STRIKE_SILENT"] * 5 + ["CARD.DEFEND_SILENT"] * 5
                       + ["CARD.NEUTRALIZE", "CARD.SURVIVOR"])
S.STARTER_RELIC["silent"] = "RELIC.RING_OF_THE_SNAKE"      # +2 cards on turn 1 (core turn_draw)
S.CHAR_ORB_SLOTS["silent"] = 0

HAND_MAX = S.HAND_MAX
_VAR = {}


# ---------- small helpers ----------
def _v(t, key, default=0):
    x = t["v"].get(key)
    return int(x) if x else default


def _variant(t, add_kw=(), **extra):
    """A copy of a template with extra keywords / fields (cached; never mutate a shared template)."""
    key = (t["id"], t["upg"], frozenset(add_kw), tuple(sorted(extra.items())), id(t))
    v = _VAR.get(key)
    if v is None:
        v = dict(t, kw=t["kw"] | set(add_kw), **extra)
        if extra.get("inky"):
            v["name"] = t["name"] + " (Inky)"
        _VAR[key] = v
    return v


def _on(s):
    if not s.ext.get("sil"):
        s.ext["sil"] = True


def _lamp(s, c):
    """Unsettling Lamp: the first card that applies a debuff doubles it (same rule as Combat.generic)."""
    if c is None:
        return 1
    if s.lamp is None or s.lamp == c.uid > 0:
        if c.uid > 0:
            s.lamp = c.uid
            return 2
    return 1


def _poison(s, e, n, c=None):
    if e is None or e.hp <= 0 or n <= 0:
        return
    if "SneckoSkull" in s.rh:
        n += S.rvar("SneckoSkull", "PoisonPower", 1)
    e.poison += n * _lamp(s, c)


def _weak(s, e, n, c=None):
    if e is not None and e.hp > 0 and n > 0:
        e.weak += n * _lamp(s, c)


def _unblockable(s, e, d):
    if e is None or e.hp <= 0 or d <= 0:
        return
    b, e.block = e.block, 0
    s.raw(e, d)
    if e.hp > 0:
        e.block = b


def _poison_tick(s, e, times):
    for _ in range(times):
        if e.hp <= 0 or e.poison <= 0:
            return
        _unblockable(s, e, e.poison)
        if e.hp > 0:
            e.poison -= 1


def _ex(e, key, add):
    """Add to a per-enemy counter (copy-on-write: enemy.x dicts are shared between lookahead copies)."""
    x = dict(e.x) if e.x else {}
    x[key] = x.get(key, 0) + add
    if not x[key]:
        del x[key]
    e.x = x


def _cards(s):
    return [h for h in s.hand if "potion" not in h.t]


def _sv(s, t):
    return S._sv(s, t)


def _is_sly(s, c):
    if "Sly" in c.t["kw"]:
        return True
    x = s.ext
    return c.uid in x.get("sly", ()) or c.uid in x.get("sly1", ())


def _add(s, t):
    """Create a card in hand (discard pile if the hand is full)."""
    c = s.new(t)
    (s.hand if len(s.hand) < HAND_MAX else s.disc).append(c)
    return c


def _shiv_t(s, upg=False, inky=False):
    t = S.tmpl("CARD.SHIV", upg)
    kw = ("Retain",) if s.pw.get("PhantomBlades") else ()
    if kw or inky:
        t = _variant(t, kw, **({"inky": True} if inky else {}))
    return t


def _shivs(s, n, upg=False, inky=False):
    t = _shiv_t(s, upg, inky)
    for _ in range(int(n)):
        _add(s, t)


# ---------- discard / Sly ----------
def _discard_order(s, exclude=None):
    """Hand cards in the order the bot discards them: Sly cards first (a free play, best first), then dead cards
    (Statuses / Curses / unplayables), then the least useful card (cards it can't afford this turn count less)."""
    inc, a = s.incoming() - s.blk, len(s.alive())

    def key(h):
        t = h.t
        if _is_sly(s, h):
            return (0, -s.static_value(t, inc, a))
        if t["cost"] is None or t["type"] in ("Status", "Curse"):
            return (1, 0.0)
        sv = s.static_value(t, inc, a)
        k = s.cost_of(h)
        if k is not None and k > s.energy:
            sv *= 0.5
        if "Retain" in t["kw"]:
            sv += 3
        return (2, sv)
    return sorted((h for h in s.hand if "potion" not in h.t and h is not exclude), key=key)


def _discard(s, cards, draw=0):
    """CardCmd.DiscardAndDraw: move cards to the discard pile (discard relics/hooks fire), draw, then play the
    Sly ones for free."""
    cards = [c for c in cards if c in s.hand]
    if not cards:
        if draw:
            s.draw_n(draw)
        return
    for c in cards:
        s.hand.remove(c)
        s.disc.append(c)
    sly = [c for c in cards if _is_sly(s, c)]
    S._discarded(s, len(cards))
    if draw:
        s.draw_n(draw)
    for c in sly:
        _autoplay(s, c)


def _discard_n(s, n):
    _discard(s, _discard_order(s)[:int(n)])


def _autoplay(s, c, pile=None):
    """Play a card for free from wherever it is (Sly discard, Knife Trap)."""
    if not s.alive() or c.t["cost"] is None:
        return
    for p in ((pile,) if pile is not None else (s.disc, s.draw, s.exh)):
        if c in p:
            p.remove(c)
            break
    else:
        return
    s.hand.append(c)
    had = c.uid in s.free
    s.free.add(c.uid)
    if c.t["cost"] == "X":                     # X is the current Energy; nothing is spent
        e0 = s.energy
        s.play(c)
        s.energy += e0
        s.spent -= e0
    else:
        s.play(c)
    if not had:
        s.free.discard(c.uid)


# ---------- cards ----------
def _shiv(s, c, t, x, z):
    p = s.pw                                   # (no _on: Ninja Scroll gives any character Shivs)
    d = t["v"]["Damage"] + p.get("Accuracy", 0)
    if p.get("PhantomBlades") and not s.ext.get("shiv_n"):
        d += p["PhantomBlades"]
    tg = s.alive() if p.get("FanOfKnives") else [s.target()]
    for e in tg:
        s.attack(e, d, 1, z)
    if t.get("inky"):
        for e in tg:
            _weak(s, e, 1, c)


def _shiv_maker(var, upg_shivs=False, block=False, dmg=False, inky=False):
    def f(s, c, t, x, z):
        _on(s)
        if dmg:
            s.attack(s.target(), t["v"]["Damage"], 1, z)
        if block:
            s.gain_block(t["v"]["Block"])
        _shivs(s, _v(t, var, 1), upg_shivs and t["upg"], inky)
    return f


def _power(name, var=None, n=1, single=False, after=None):
    def f(s, c, t, x, z):
        _on(s)
        amt = _v(t, var, n) if var else n
        s.pw[name] = amt if single else s.pw.get(name, 0) + amt
        if after:
            after(s, c, t)
    return f


def _phantom_retain(s, c, t):
    """Phantom Blades: every Shiv in combat gains Retain (replace the Card objects, never mutate shared ones)."""
    for pile in (s.hand, s.draw, s.disc):
        for i, h in enumerate(pile):
            if h.t["cls"] == "Shiv" and "Retain" not in h.t["kw"]:
                pile[i] = S.Card(h.uid, _variant(h.t, ("Retain",)))


def _fan_of_knives(s, c, t, x, z):
    _on(s)
    s.pw["FanOfKnives"] = 1
    _shivs(s, _v(t, "Shivs", 4))


def _poison_card(s, c, t, x, z):
    _on(s)
    _poison(s, s.target(), _v(t, "PoisonPower"), c)


def _poisoned_stab(s, c, t, x, z):
    _on(s)
    e = s.target()
    s.attack(e, t["v"]["Damage"], 1, z)
    _poison(s, e, _v(t, "PoisonPower"), c)


def _bouncing_flask(s, c, t, x, z):
    _on(s)
    for _ in range(_v(t, "Repeat", 3)):
        _poison(s, s.rand_enemy(), _v(t, "PoisonPower"), c)


def _bubble(s, c, t, x, z):
    _on(s)
    pois = [e for e in s.alive() if e.poison]
    if pois:
        _poison(s, min(pois, key=lambda e: e.hp), _v(t, "PoisonPower"), c)


def _haze(s, c, t, x, z):
    _on(s)
    m = _lamp(s, c)
    for e in s.alive():
        _poison(s, e, _v(t, "PoisonPower") * m)
        _weak(s, e, _v(t, "WeakPower") * m)


def _outbreak(s, c, t, x, z):
    _on(s)
    m = _lamp(s, c)
    for e in s.alive():
        _poison(s, e, _v(t, "PoisonPower") * m)
    acc = s.pw.get("Accelerant", 0)
    for e in s.alive():
        _poison_tick(s, e, min(e.poison, 1 + acc))


def _mirage(s, c, t, x, z):
    _on(s)
    s.gain_block(sum(e.poison for e in s.alive()))


def _piercing_wail(s, c, t, x, z):
    _on(s)
    n = _v(t, "StrengthLoss", 6) * _lamp(s, c)
    for e in s.alive():
        e.str -= n
        _ex(e, "wail", n)


def _malaise(s, c, t, x, z):
    _on(s)
    n = x + (1 if t["upg"] else 0)
    e = s.target()
    if e and n > 0:
        m = _lamp(s, c)
        e.str -= n * m
        e.weak += n * m


def _expose(s, c, t, x, z):
    _on(s)
    e = s.target()
    if e:
        e.block = 0
        e.vuln += _v(t, "Power", 2) * _lamp(s, c)


def _survivor(s, c, t, x, z):
    _on(s)
    s.gain_block(t["v"]["Block"])
    _discard_n(s, 1)


def _dagger_throw(s, c, t, x, z):
    _on(s)
    s.attack(s.target(), t["v"]["Damage"], 1, z)
    s.draw_n(1)
    _discard_n(s, 1)


def _prepared(s, c, t, x, z):
    _on(s)
    n = _v(t, "Cards", 1)
    s.draw_n(n)
    _discard_n(s, n)


def _acrobatics(s, c, t, x, z):
    _on(s)
    s.draw_n(_v(t, "Cards", 3))
    _discard_n(s, 1)


def _hidden_daggers(s, c, t, x, z):
    _on(s)
    _discard_n(s, _v(t, "Cards", 2))
    _shivs(s, _v(t, "Shivs", 2), upg=t["upg"])


def _calculated_gamble(s, c, t, x, z):
    _on(s)
    h = _cards(s)
    _discard(s, h, draw=len(h))


def _storm_of_steel(s, c, t, x, z):
    _on(s)
    h = _cards(s)
    _discard(s, h)
    _shivs(s, len(h), upg=t["upg"])


def _shadow_step(s, c, t, x, z):
    _on(s)
    _discard(s, _cards(s))
    s.pw["ShadowStep"] = s.pw.get("ShadowStep", 0) + 1


def _dodge_and_roll(s, c, t, x, z):
    _on(s)
    b = s.blk
    s.gain_block(t["v"]["Block"])
    s.next_block += max(0, s.blk - b)


def _blur(s, c, t, x, z):
    _on(s)
    s.gain_block(t["v"]["Block"])
    s.pw["Blur"] = s.pw.get("Blur", 0) + _v(t, "Blur", 1)


def _predator(s, c, t, x, z):
    _on(s)
    s.attack(s.target(), t["v"]["Damage"], 1, z)
    s.next_draw += 2


def _pounce(s, c, t, x, z):
    _on(s)
    s.attack(s.target(), t["v"]["Damage"], 1, z)
    s.pw["FreeSkill"] = s.pw.get("FreeSkill", 0) + 1
    _free_skills(s)


def _free_skills(s):
    """FreeSkillPower: Skills in your hand cost 0 until one is played (tracked so we can take it back)."""
    fs = set(s.ext.get("fs", ()))
    for h in s.hand:
        if h.t["type"] == "Skill" and h.uid not in s.free:
            s.free.add(h.uid)
            fs.add(h.uid)
    s.ext["fs"] = frozenset(fs)


def _finisher(s, c, t, x, z):
    _on(s)
    n = s.ext.get("atk_n", 0)
    if n:
        s.attack(s.target(), t["v"]["Damage"], n, z)


def _flechettes(s, c, t, x, z):
    _on(s)
    n = sum(1 for h in s.hand if h.t["type"] == "Skill" and "potion" not in h.t)
    if n:
        s.attack(s.target(), t["v"]["Damage"], n, z)


def _precise_cut(s, c, t, x, z):
    _on(s)
    d = _v(t, "CalculationBase", 13) - _v(t, "ExtraDamage", 2) * len(_cards(s))
    s.attack(s.target(), max(0, d), 1, z)


def _memento_mori(s, c, t, x, z):
    _on(s)
    d = _v(t, "CalculationBase", 9) + _v(t, "ExtraDamage", 4) * s.ext.get("disc_n", 0)
    s.attack(s.target(), d, 1, z)


def _murder(s, c, t, x, z):
    _on(s)
    d = _v(t, "CalculationBase", 1) + _v(t, "ExtraDamage", 1) * s.ext.get("drawn", 0)
    s.attack(s.target(), d, 1, z)


def _echoing_slash(s, c, t, x, z):
    _on(s)
    n = 1
    while n > 0 and s.alive():
        n -= 1
        k = s.kills
        for e in s.alive():
            s.attack(e, t["v"]["Damage"], 1, z)
        n += s.kills - k


def _skewer(s, c, t, x, z):
    _on(s)
    if x > 0:
        s.attack(s.target(), t["v"]["Damage"], x, z)


def _escape_plan(s, c, t, x, z):
    _on(s)
    n = len(s.hand)
    s.draw_n(1)
    if len(s.hand) > n and s.hand[n].t["type"] == "Skill":
        s.gain_block(t["v"]["Block"])


def _expertise(s, c, t, x, z):
    _on(s)
    n = len(s.hand)
    s.draw_n(_v(t, "Cards", 2))
    s.ext["ret1"] = tuple(s.ext.get("ret1", ())) + tuple(h.uid for h in s.hand[n:])


def _hand_trick(s, c, t, x, z):
    _on(s)
    s.gain_block(t["v"]["Block"])
    opts = [h for h in s.hand if h.t["type"] == "Skill" and "potion" not in h.t and not _is_sly(s, h)]
    if opts:
        best = max(opts, key=lambda h: ((h.t["cost"] if isinstance(h.t["cost"], int) else 1), _sv(s, h.t)))
        s.ext["sly1"] = frozenset(s.ext.get("sly1", ())) | {best.uid}


def _up_my_sleeve(s, c, t, x, z):
    _on(s)
    _shivs(s, _v(t, "Cards", 3))
    s.cmod[c.uid] = s.cmod.get(c.uid, 0) - 1


def _bullet_time(s, c, t, x, z):
    _on(s)
    for h in s.hand:
        if h.t["cost"] != "X" and "potion" not in h.t:
            s.free.add(h.uid)
    s.pw["NoDraw"] = 1


def _knife_trap(s, c, t, x, z):
    _on(s)
    for h in [h for h in s.exh if h.t["cls"] == "Shiv"]:
        if not s.alive():
            break
        if t["upg"] and not h.t["upg"]:
            up = S.Card(h.uid, _shiv_t(s, True, bool(h.t.get("inky"))))
            s.exh[s.exh.index(h)] = up
            h = up
        _autoplay(s, h, s.exh)


def _nightmare(s, c, t, x, z):
    _on(s)
    opts = _cards(s)
    if opts:
        best = max(opts, key=lambda h: _night_worth(s, h.t))
        s.ext["night"] = tuple(s.ext.get("night", ())) + (best.t,) * 3


def _night_worth(s, t):
    """What an extra copy in next turn's hand is worth: free cards fully, paid ones compete for the Energy."""
    k = t["cost"]
    if k is None or t["type"] in ("Status", "Curse"):
        return 0.0
    k = 1 if k == "X" else k
    return _sv(s, t) * (0.8 if k == 0 else 0.3 / k)


def _abrasive(s, c, t, x, z):
    _on(s)
    s.dex += _v(t, "DexterityPower", 1)
    s.thorns += _v(t, "ThornsPower", 4)


def _wraith_form(s, c, t, x, z):
    _on(s)
    s.intangible += _v(t, "IntangiblePower", 2)
    s.pw["WraithForm"] = s.pw.get("WraithForm", 0) + _v(t, "WraithFormPower", 1)


def _plain(s, c, t, x, z):
    """Cards whose whole combat effect is the generic one (The Hunt's extra reward is out of combat,
    Grand Finale's play restriction is a hook)."""
    _on(s)
    s.generic(c, t, z)


def _noop(s, c, t, x, z):
    pass


SILENT_SPECIAL = {
    "Shiv": _shiv,
    # Shivs
    "BladeDance": _shiv_maker("Cards"), "CloakAndDagger": _shiv_maker("Cards", block=True),
    "LeadingStrike": _shiv_maker("Shivs", dmg=True), "BladeOfInk": _shiv_maker("Cards", inky=True),
    "BladeSymphony": _shiv_maker("Cards"), "UpMySleeve": _up_my_sleeve, "HiddenDaggers": _hidden_daggers,
    "StormOfSteel": _storm_of_steel, "KnifeTrap": _knife_trap, "FanOfKnives": _fan_of_knives,
    "Accuracy": _power("Accuracy", "AccuracyPower", 4),
    "PhantomBlades": _power("PhantomBlades", "PhantomBladesPower", 9, after=_phantom_retain),
    "InfiniteBlades": _power("InfiniteBlades", None, 1),
    # Poison
    "DeadlyPoison": _poison_card, "Snakebite": _poison_card, "PoisonedStab": _poisoned_stab,
    "BouncingFlask": _bouncing_flask, "BubbleBubble": _bubble, "Haze": _haze, "Outbreak": _outbreak,
    "Mirage": _mirage, "Accelerant": _power("Accelerant", "Accelerant", 1),
    "NoxiousFumes": _power("NoxiousFumes", "PoisonPerTurn", 2), "Envenom": _power("Envenom", "EnvenomPower", 1),
    "CorrosiveWave": _power("CorrosiveWave", "CorrosiveWave", 2),
    # discard / Sly
    "Survivor": _survivor, "DaggerThrow": _dagger_throw, "Prepared": _prepared, "Acrobatics": _acrobatics,
    "CalculatedGamble": _calculated_gamble, "ShadowStep": _shadow_step, "HandTrick": _hand_trick,
    "MasterPlanner": _power("MasterPlanner", single=True), "ToolsOfTheTrade": _power("ToolsOfTheTrade", None, 1),
    "MementoMori": _memento_mori,
    # debuffs
    "PiercingWail": _piercing_wail, "Malaise": _malaise, "Expose": _expose,
    "Tracking": _power("Tracking", None, 50),
    # attacks
    "Finisher": _finisher, "Flechettes": _flechettes, "PreciseCut": _precise_cut, "Murder": _murder,
    "EchoingSlash": _echoing_slash, "Skewer": _skewer, "Predator": _predator, "Pounce": _pounce,
    "Pinpoint": _plain, "GrandFinale": _plain, "TheHunt": _plain,
    # block / draw / tempo
    "DodgeAndRoll": _dodge_and_roll, "Blur": _blur, "EscapePlan": _escape_plan, "Expertise": _expertise,
    "BulletTime": _bullet_time, "Burst": _power("Burst", "Skills", 1), "Nightmare": _nightmare,
    "Shadowmeld": _power("Shadowmeld", "Power", 1), "WellLaidPlans": _power("WellLaidPlans", single=True),
    "Afterimage": _power("Afterimage", "AfterimagePower", 1),
    "SerpentForm": _power("SerpentForm", "SerpentFormPower", 4), "Speedster": _power("Speedster", "SpeedsterPower", 2),
    "Abrasive": _abrasive, "WraithForm": _wraith_form,
    "Flanking": _noop,         # multiplayer-only: other players' attacks; does nothing solo
}
S.SPECIAL.update(SILENT_SPECIAL)

_POISON_CLS = {"DeadlyPoison", "Snakebite", "PoisonedStab", "BouncingFlask", "BubbleBubble", "Haze", "Outbreak",
               "NoxiousFumes", "Envenom", "CorrosiveWave"}
_DRAWS = {"Acrobatics": 3, "Prepared": 1, "DaggerThrow": 1, "EscapePlan": 1, "Expertise": 2,
          "CalculatedGamble": 4, "ToolsOfTheTrade": 3, "Predator": 0}
_SHIV_MAKERS = {"BladeDance": 3, "CloakAndDagger": 1, "LeadingStrike": 2, "BladeOfInk": 2, "UpMySleeve": 3,
                "HiddenDaggers": 2, "StormOfSteel": 4, "FanOfKnives": 4, "InfiniteBlades": 3, "BladeSymphony": 2}


# ---------- hooks ----------
@S.hook("combat_start")
def _combat_start(s):
    cards = [c for c in s.draw + s.hand + s.disc if "potion" not in c.t]
    sil = any(c.t.get("pool") == "silent" for c in cards)
    if not sil:
        return
    n = max(1, len(cards))
    per = 5.0 / n                                   # share of the deck seen per turn
    shiv = sum(_SHIV_MAKERS.get(c.t["cls"], 0) for c in cards) * per
    pois = sum(1 for c in cards if c.t["cls"] in _POISON_CLS) * per
    atk = sum(1 for c in cards if c.t["type"] == "Attack") * per
    drw = sum(_DRAWS.get(c.t["cls"], c.t["g"].get("draw", 0)) for c in cards) * per
    x = s.ext
    x["sil"] = True
    x["sd"] = (shiv, pois, atk, drw)
    x["gf_on"] = any(c.t["cls"] == "GrandFinale" for c in cards)
    x["pin_on"] = any(c.t["cls"] == "Pinpoint" for c in cards)


def _gf(s):
    """Grand Finale is only playable with an empty draw pile: block it with a +99 cost otherwise."""
    x = s.ext
    blocked = x.get("gf", frozenset())
    want = frozenset(h.uid for h in s.hand if h.t["cls"] == "GrandFinale") if s.draw else frozenset()
    if want == blocked:
        return
    for u in blocked - want:
        s.cmod[u] = s.cmod.get(u, 0) - 99
    for u in want - blocked:
        s.cmod[u] = s.cmod.get(u, 0) + 99
    x["gf"] = want


@S.hook("before_play")
def _before_play(s, c):
    x = s.ext
    if not x.get("sil"):
        return 0
    p = s.pw
    strangle = tuple((i, e.x["strangle"]) for i, e in enumerate(s.en) if e.x and e.x.get("strangle") and e.hp > 0)
    x["snap"] = x.get("snap", ()) + ((s.blk, p.get("Afterimage", 0), p.get("SerpentForm", 0), strangle),)
    extra = 0
    typ = c.t["type"]
    if typ == "Skill":
        if p.get("Burst"):
            p["Burst"] -= 1
            extra = 1
        if p.get("FreeSkill"):
            p["FreeSkill"] -= 1
            if not p["FreeSkill"]:
                for u in x.get("fs", ()):
                    s.free.discard(u)
                x["fs"] = frozenset()
        if p.get("MasterPlanner"):
            x["sly"] = frozenset(x.get("sly", ())) | {c.uid}
    elif typ == "Attack" and p.get("DoubleDamage"):
        s.atk_mult *= 2
    return extra


@S.hook("after_play")
def _after_play(s, t, cost):
    x = s.ext
    if not x.get("sil"):
        return
    snap = x.get("snap")
    if snap:
        blk0, ai, serp, strangle = snap[-1]
        snap = snap[:-1]
        for i, n in strangle:
            _unblockable(s, s.en[i], n)
        if serp:
            s.raw(s.rand_enemy(), serp)
        m = 2 ** s.pw.get("Shadowmeld", 0)
        if m > 1 and s.blk > blk0:
            s.blk += (s.blk - blk0) * (m - 1)
        if ai:
            s.blk += ai * m
        if snap:                                        # nested play (Sly / Knife Trap): parent mustn't count it
            pb = snap[-1]
            snap = snap[:-1] + ((pb[0] + s.blk - blk0,) + pb[1:],)
        x["snap"] = snap
    typ = t["type"]
    if typ == "Attack":
        x["atk_n"] = x.get("atk_n", 0) + 1
        if t["cls"] == "Shiv":
            x["shiv_n"] = x.get("shiv_n", 0) + 1
    elif typ == "Skill" and x.get("pin_on"):
        pin = []
        for pile in (s.hand, s.draw, s.disc):
            for h in pile:
                if h.t["cls"] == "Pinpoint":
                    s.cmod[h.uid] = s.cmod.get(h.uid, 0) - 1
                    pin.append(h.uid)
        x["pin"] = tuple(x.get("pin", ())) + tuple(pin)
    if x.get("gf_on"):
        _gf(s)


@S.hook("draw")
def _draw(s, c):
    x = s.ext
    if not x.get("sil"):
        return
    x["drawn"] = x.get("drawn", 0) + 1
    p = s.pw
    if p:
        if p.get("CorrosiveWave"):
            for e in s.alive():
                _poison(s, e, p["CorrosiveWave"])
        if p.get("Speedster") and s.in_turn and not x.get("hd"):
            for e in s.alive():
                s.raw(e, p["Speedster"])
        if p.get("FreeSkill") and c.t["type"] == "Skill" and c.uid not in s.free:
            s.free.add(c.uid)
            x["fs"] = frozenset(x.get("fs", ())) | {c.uid}
    if x.get("gf_on"):
        _gf(s)


@S.hook("discard")
def _on_discard(s, n):
    if s.ext.get("sil"):
        s.ext["disc_n"] = s.ext.get("disc_n", 0) + n


@S.hook("attack_hit")
def _attack_hit(s, e, unblocked):
    n = s.pw.get("Envenom")
    if n and e.hp > 0:
        _poison(s, e, n)


def _pre_draw_add(s, ts):
    """Cards added before the hand draw (Infinite Blades, Nightmare): they get the hand slots first."""
    for t in ts:
        c = s.new(t)
        if len(s.hand) >= HAND_MAX:
            s.draw.append(s.hand.pop())              # the last card drawn goes back on top of the draw pile
        s.hand.append(c)


@S.hook("start_turn")
def _start_turn(s):
    x = s.ext
    if not x.get("sil"):
        return
    rest = x.get("restore")
    if rest:                                           # single-turn Retain is over
        back = dict(rest)
        for pile in (s.hand, s.draw, s.disc):
            for i, h in enumerate(pile):
                if h.uid in back:
                    pile[i] = S.Card(h.uid, back[h.uid])
        x["restore"] = ()
    for e in s.en:
        if e.x and e.x.get("wail"):                    # Piercing Wail's Strength comes back
            e.str += e.x["wail"]
            _ex(e, "wail", -e.x["wail"])
    p = s.pw
    if p:
        if p.get("Blur"):
            p["Blur"] -= 1
        if p.get("ShadowStep"):
            p["DoubleDamage"] = p.get("DoubleDamage", 0) + p.pop("ShadowStep")
        if p.get("WraithForm"):
            s.dex -= p["WraithForm"]
        if p.get("NoxiousFumes"):
            for e in s.alive():
                _poison(s, e, p["NoxiousFumes"])
        if p.get("InfiniteBlades"):
            _pre_draw_add(s, [_shiv_t(s)] * p["InfiniteBlades"])
    if x.get("night"):
        _pre_draw_add(s, x["night"])
        x["night"] = ()
    if p.get("ToolsOfTheTrade"):
        x["hd"] = True
        s.draw_n(p["ToolsOfTheTrade"])
        x["hd"] = False
        _discard_n(s, p["ToolsOfTheTrade"])
    if p.get("FreeSkill"):
        _free_skills(s)
    if x.get("gf_on"):
        _gf(s)


@S.hook("end_turn")
def _end_turn(s):
    x = s.ext
    if not x.get("sil"):
        return
    p = s.pw
    if p.get("WellLaidPlans"):
        s.retain_turn = True
    r1 = x.get("ret1")
    if r1:                                             # Expertise: these cards Retain this turn
        rest = []
        for i, h in enumerate(s.hand):
            if h.uid in r1 and "Retain" not in h.t["kw"] and "potion" not in h.t:
                rest.append((h.uid, h.t))
                s.hand[i] = S.Card(h.uid, _variant(h.t, ("Retain",)))
        x["restore"] = tuple(rest)
        x["ret1"] = ()
    for k in ("Burst", "CorrosiveWave", "NoDraw", "Shadowmeld"):
        p.pop(k, None)
    if p.get("DoubleDamage"):
        p["DoubleDamage"] -= 1
    for e in s.en:
        if e.x and e.x.get("strangle"):
            _ex(e, "strangle", -e.x["strangle"])
    for u in x.get("pin", ()):
        s.cmod[u] = s.cmod.get(u, 0) + 1
    x["pin"] = ()
    x["sly1"] = frozenset()
    x["disc_n"] = x["atk_n"] = x["shiv_n"] = 0


@S.hook("enemy_turn")
def _enemy_turn(s):
    acc = s.pw.get("Accelerant")
    if not acc:
        return
    for e in s.alive():                                # extra triggers; the core tick does the last one
        if e.poison > 1:
            e.block = 0                                # (the core clears it right after anyway)
            _poison_tick(s, e, min(e.poison, 1 + acc) - 1)


def _strangle(s, c, t, x, z):
    _on(s)
    e = s.target()
    s.attack(e, t["v"]["Damage"], 1, z)
    if e is not None and e.hp > 0:
        _ex(e, "strangle", _v(t, "StranglePower", 2))


S.SPECIAL["Strangle"] = _strangle


@S.hook("value")
def _value(s):
    x = s.ext
    if not x.get("sil"):
        return 0.0
    a = s.alive()
    if not a:
        return 0.0
    T = s.t_rem()
    p = s.pw
    n = len(a)
    acc = 1 + p.get("Accelerant", 0)
    H = T + 1.0
    v = 0.0
    for e in a:
        if e.poison:                                   # poison = damage over the next turns (capped by HP)
            k = min(e.poison, int(acc * H))
            v += 0.85 * min(k * e.poison - k * (k - 1) / 2, e.hp)
        if e.x and e.x.get("strangle"):
            v += 1.5 * e.x["strangle"]
    if x.get("night"):
        v += sum(_night_worth(s, t) for t in x["night"])
    shiv, pois, atk, drw = x.get("sd", (0.0, 0.0, 1.0, 0.5))
    tg = s.target()
    if tg is not None and tg.vuln:                     # Vulnerable: the next turns' attacks hit 50% harder
        v += 3.0 * atk * min(tg.vuln, T)
    for e in a:
        if e.weak > 1:                                 # Weak beyond this turn (this turn is in incoming())
            mv = e.moves
            avg = sum(m["dmg"] * max(1, m["hits"]) for m in mv) / len(mv) if mv else 0
            v += 0.12 * avg * min(e.weak - 1, T)
    if s.intangible:
        v += S.W_BLOCK * max(0, s.incoming() - s.blk) * 0.9 + 12 * (s.intangible - 1)
    if not p:
        return v
    TP = T * S.W_POW
    v += TP * (p.get("Accelerant", 0) * 2.0 * min(1.5, pois)
               + p.get("Accuracy", 0) * (0.3 + shiv)
               + p.get("Afterimage", 0) * 2.2
               + p.get("Envenom", 0) * 1.5 * (atk + shiv)
               + p.get("FanOfKnives", 0) * (n - 1) * 3.0 * (0.5 + shiv)
               + p.get("InfiniteBlades", 0) * 0.9 * (4 + p.get("Accuracy", 0) + s.str_)
               + p.get("PhantomBlades", 0) * 0.9 * min(1.0, 0.3 + shiv)
               + p.get("SerpentForm", 0) * 3.6
               + p.get("Speedster", 0) * n * 0.9 * drw
               + p.get("Tracking", 0) / 100 * 6
               + p.get("ToolsOfTheTrade", 0) * 2.0
               + p.get("WellLaidPlans", 0) * 1.5 + p.get("MasterPlanner", 0) * 1.5
               - p.get("WraithForm", 0) * 0.6 * T)
    if p.get("NoxiousFumes"):
        v += 0.6 * p["NoxiousFumes"] * n * T * (T + 1) / 2
    if p.get("CorrosiveWave"):
        rem = sum(_DRAWS.get(h.t["cls"], h.t["g"].get("draw", 0)) for h in s.hand if "potion" not in h.t)
        v += p["CorrosiveWave"] * n * 1.0 * rem      # draws still in hand this turn
    if p.get("Blur"):
        v += 0.5 * min(max(0, s.blk - s.incoming()), 20)
    if p.get("Burst") and any(h.t["type"] == "Skill" for h in s.hand):
        v += 4.0 * p["Burst"]
    if p.get("FreeSkill"):
        v += 3.0
    if p.get("ShadowStep"):
        v += 8.0 * p["ShadowStep"]
    return v
