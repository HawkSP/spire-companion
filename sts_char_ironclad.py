"""The Ironclad for the combat simulator (sts_sim): starter deck/relic, card specials, powers and bot valuation.

Rules come from the decompiled game (MegaCrit.Sts2.Core.Models.Cards / .Powers); every number is read from the card's
own vars (t["v"]), so upgrades follow the game data.

Modelled mechanics
  * Exhaust: Feel No Pain (Unpowered block per exhaust), Dark Embrace (draw per exhaust; Ethereal ones are drawn after
    the turn ends -> next turn), Drum of Battle (energy when exhausted), Midnight (-1 cost per exhaust this combat),
    Evil Eye (doubles if you exhausted a card this turn), Ashen Strike / Pact's End (Exhaust pile size), Howl from
    Beyond (replayed at the end of your turn while in the Exhaust pile, then back to the discard pile).
    "Exhaust 1 card" choices take Statuses/Curses first (and Howl / Drum, which want to be exhausted), then the card
    worth least right now; "at random" ones really are random.
  * HP loss: self-damage is Unblockable HP loss (s.lose_hp). Rupture gives Strength per HP-loss event on your turn
    (for a card's own HP cost the Strength arrives after that card finishes, as in the game), Inferno hits ALL enemies
    per HP-loss event on your turn, Spite / Tear Asunder count HP-loss events, Crimson Mantle / Inferno lose 1 HP per
    copy played at the start of each turn.
  * Strength: Demon Form, Setup Strike (Strength this turn), Fight Me, Dominate, Brand, Expect a Fight.
  * Vulnerable: Cruelty (+25%/+50% to the Vulnerable multiplier), Vicious (draw per Vulnerable application), Bully,
    Dismantle, Molten Fist (doubles it), Thunderclap (ALL enemies), Colossus (half damage from Vulnerable enemies).
  * Block: Barricade (block kept between turns), Juggernaut (damage per block gain), Unmovable (first card's block each
    turn doubled), Flame Barrier (4/6 damage back per hit this enemy turn), Rage, Second Wind, Body Slam, Stone Armor.
  * Card flow: Havoc / Cascade (auto-play the top of the draw pile), Hellraiser (Strikes auto-play when drawn),
    Stampede (an Attack in hand auto-plays at end of turn), Juggling (copy of the 3rd Attack each turn), One-Two Punch,
    Unrelenting (next Attack free), Stomp (cheaper per Attack this turn), Aggression, Headbutt, Pillage, Battle Trance
    (no more draws this turn), Armaments (real upgrades, cost included), Primal Force, Stoke, Infernal Blade, Thrash,
    Rampage, Anger, Feed (max HP on kill).
Starter relic Burning Blood (heal 6 after a won fight) is the core simulator's END_HEAL.
"""
import sts_sim as S

S.STARTER["ironclad"] = ["CARD.STRIKE_IRONCLAD"] * 5 + ["CARD.DEFEND_IRONCLAD"] * 4 + ["CARD.BASH"]
S.STARTER_RELIC["ironclad"] = "RELIC.BURNING_BLOOD"
S.CHAR_ORB_SLOTS["ironclad"] = 0

for _k in ("gain_block", "draw", "before_play"):          # hook points this module needs (declared in sts_sim too)
    S.HOOKS.setdefault(_k, [])

# powers this module owns (pw keys); used to skip work when none is active
IC_POWERS = frozenset("""Aggression Barricade CrimsonMantle Cruelty DarkEmbrace DemonForm FeelNoPain Hellraiser
Juggernaut Juggling Inferno OneTwoPunch Pyre Rage Rupture Stampede Tank Unmovable FreeAttack Vicious Colossus NoDraw
FlameBarrier""".split())
EXHAUSTERS = {"BurningPact": 1, "TrueGrit": 1, "Brand": 1, "Cinder": 1, "Thrash": 0.5, "SecondWind": 2,
              "FiendFire": 3.5, "Stoke": 3.5, "Havoc": 1}
SELF_DAMAGE = {"Bloodletting", "Hemokinesis", "Offering", "BloodWall", "Breakthrough", "Brand"}
VULN_CARDS = {"Bash", "Taunt", "Tremble", "Uppercut", "Thunderclap", "Dominate", "MoltenFist"}
_POOLS = {}


def _v(t, k, d=0):
    x = t["v"].get(k)
    return int(x) if x not in (None, 0) else d


def _dmg(t):
    """Base damage: the template's parsed damage (includes enchantments like Sharp) else the Damage var."""
    return t["g"].get("dmg") or _v(t, "Damage")


def _pool(kind):
    """Ironclad cards the game can generate in combat (no multiplayer-only cards, no Feed / Not Yet)."""
    p = _POOLS.get(kind)
    if p is None:
        bad = {"Feed", "NotYet", "Blaze", "DemonicShield", "Midnight", "Outrage", "Tank"}
        p = [k for k, c in S.gd()["cards"].items() if c["pool"] == "ironclad"
             and c["rarity"] in ("Common", "Uncommon", "Rare") and c["class"] not in bad
             and (kind == "any" or c["type"] == kind)]
        _POOLS[kind] = p
    return p


# ---------- helpers ----------
def _self_dmg(s, n):
    """A card's own HP cost (Unblockable, Unpowered). Rupture's Strength for it lands after the card finishes."""
    x = s.ext
    x["ic_hold"] = 1
    s.lose_hp(n)
    x["ic_hold"] = 0


def _debuff_mult(s, c):
    """Unsettling Lamp: the first debuffing card each combat applies twice as much (same rule as Combat.generic)."""
    if s.lamp is None or (c.uid > 0 and s.lamp == c.uid):
        if c.uid > 0:
            s.lamp = c.uid
            return 2
    return 1


def _vuln(s, e, n):
    if e is None or e.hp <= 0 or n <= 0:
        return
    e.vuln += n
    d = s.pw.get("Vicious")
    if d:
        s.draw_n(d)


def _junk_key(s, h, inc, a):
    t = h.t
    if t["type"] in ("Status", "Curse") or t["cost"] is None:
        return (0, 0.0)
    if t["cls"] in ("HowlFromBeyond", "DrumOfBattle"):      # these want to be exhausted
        return (0, 1.0)
    sv = s.static_value(t, inc, a)
    return (1, sv + (0.0 if t["rarity"] == "Basic" else 4.0))


def _exhaust_choice(s, n=1, pred=None):
    """Exhaust n cards of your choice from hand (the worst ones)."""
    for _ in range(n):
        cards = [h for h in S._hand_cards(s) if pred is None or pred(h)]
        if not cards:
            return
        inc, a = s.incoming() - s.blk, len(s.alive())
        h = min(cards, key=lambda h: _junk_key(s, h, inc, a))
        s.hand.remove(h)
        s.exhaust(h)


def _exhaust_random(s, pred=None):
    cards = [h for h in S._hand_cards(s) if pred is None or pred(h)]
    if not cards:
        return None
    h = s.rng.choice(cards)
    s.hand.remove(h)
    s.exhaust(h)
    return h


def _autoplay(s, c, exhaust=False):
    """Play a card that is in no pile for free (Havoc, Cascade, Hellraiser, Stampede, Howl from Beyond).
    X-cost cards use your current energy as X without spending it (game: CardCmd.AutoPlay captures X)."""
    t = c.t
    if t["cost"] is None or "potion" in t or not s.alive():     # Unplayable: straight to its result pile
        if exhaust and "potion" not in t:
            s.exhaust(c)
        else:
            s.disc.append(c)
        return
    s.hand.append(c)
    was_free = c.uid in s.free
    s.free.add(c.uid)
    e0 = s.energy if t["cost"] == "X" else None
    s.play(c)
    if not was_free:
        s.free.discard(c.uid)
    if e0 is not None:
        s.energy += e0
        s.spent -= e0
    if exhaust:
        for i in range(len(s.disc) - 1, -1, -1):
            if s.disc[i].uid == c.uid:
                s.exhaust(s.disc.pop(i))
                break


def _top_of_draw(s):
    if not s.draw and s.disc:                  # ShuffleIfNecessary
        s.draw, s.disc = s.disc, []
        s.rng.shuffle(s.draw)
    return s.draw.pop() if s.draw else None    # the sim draws from the end of the list


def _upgraded(h):
    t = h.t
    if t.get("upg") or "potion" in t or t["type"] in ("Status", "Curse"):
        return None
    try:
        return S.Card(h.uid, S.tmpl(t["id"], True))
    except Exception:
        return None


def _upgrade_in_hand(s, h):
    """Upgrade a card in hand for the rest of the combat (a new Card object: the original may be shared with the
    bot's what-if copies)."""
    n = _upgraded(h)
    if n is not None and h in s.hand:
        s.hand[s.hand.index(h)] = n
    return n


def _sync_free(s):
    """Unrelenting's FreeAttack: every Attack in hand costs 0 until the next Attack is played."""
    if not s.pw.get("FreeAttack"):
        return
    add = [h.uid for h in s.hand if "potion" not in h.t and h.t["type"] == "Attack" and h.t["cost"] != "X"
           and h.uid not in s.free]
    if add:
        s.free.update(add)
        s.ext["ic_fa"] = s.ext.get("ic_fa", frozenset()) | frozenset(add)


def _clear_free(s):
    fa = s.ext.pop("ic_fa", None)
    if fa:
        s.free.difference_update(fa)


def _add_pw(s, name, n):
    s.pw[name] = s.pw.get(name, 0) + n


def _card_damage(s, t):
    """A card's damage number as Thrash reads it (DynamicVars Damage / CalculatedDamage with no target)."""
    v = t["v"]
    if "CalculationBase" in v and "ExtraDamage" in v:
        cls, base, ex = t["cls"], _v(t, "CalculationBase"), _v(t, "ExtraDamage")
        if cls == "BodySlam":
            return s.blk * ex
        if cls == "PerfectedStrike":
            return base + ex * _strikes(s)
        if cls == "AshenStrike":
            return base + ex * len(s.exh)
        return base
    return _dmg(t) or _v(t, "OstyDamage")


def _strikes(s):
    n = 1        # Perfected Strike itself (it is in the play pile, not in a list)
    for pile in (s.hand, s.draw, s.disc, s.exh):
        for h in pile:
            if "Strike" in h.t.get("cls", ""):
                n += 1
    return n


# ---------- card specials: fn(s, c, t, x, zero) ----------
def _anger(s, c, t, x, z):
    s.attack(s.target(), _dmg(t), 1, z)
    s.disc.append(s.new(t))


def _armaments(s, c, t, x, z):
    s.gain_block(_v(t, "Block"))
    cards = [h for h in S._hand_cards(s) if h.uid not in s.upg]
    if t["upg"]:
        for h in cards:
            _upgrade_in_hand(s, h)
        return
    inc, a = s.incoming() - s.blk, len(s.alive())
    best, bv = None, -1e9
    for h in cards:
        n = _upgraded(h)
        if n is None:
            continue
        gain = s.static_value(n.t, inc, a) - s.static_value(h.t, inc, a)
        if isinstance(h.t["cost"], int) and isinstance(n.t["cost"], int):
            gain += 3.0 * (h.t["cost"] - n.t["cost"])
        if gain > bv:
            best, bv = h, gain
    if best is not None:
        _upgrade_in_hand(s, best)


def _self_then_generic(s, c, t, x, z):
    """Lose HP, then the card's generic effects (Bloodletting, Offering, Blood Wall, Breakthrough, Hemokinesis)."""
    _self_dmg(s, _v(t, "HpLoss"))
    s.generic(c, t, z)


def _body_slam(s, c, t, x, z):
    s.attack(s.target(), s.blk * _v(t, "ExtraDamage", 1) + _v(t, "CalculationBase"), 1, z)


def _cinder(s, c, t, x, z):
    s.attack(s.target(), _dmg(t), 1, z)
    _exhaust_random(s)


def _havoc(s, c, t, x, z):
    d = _top_of_draw(s)
    if d is not None:
        _autoplay(s, d, exhaust=True)


def _cascade(s, c, t, x, z):
    n = x + (1 if t["upg"] else 0)
    cards = []
    for _ in range(n):                          # all are taken off the pile first, then played in order
        d = _top_of_draw(s)
        if d is None:
            break
        cards.append(d)
    for d in cards:
        if s.hp <= 0:
            s.disc.append(d)
            continue
        _autoplay(s, d)


def _headbutt(s, c, t, x, z):
    s.attack(s.target(), _dmg(t), 1, z)
    pick = [d for d in s.disc if "potion" not in d.t]
    if pick:
        inc, a = s.incoming() - s.blk, len(s.alive())
        best = max(pick, key=lambda d: (d.t["type"] not in ("Status", "Curse"), s.static_value(d.t, inc, a)))
        s.disc.remove(best)
        s.draw.append(best)                     # top of the draw pile


def _molten_fist(s, c, t, x, z):
    e = s.target()
    s.attack(e, _dmg(t), 1, z)
    if e is not None and e.hp > 0 and e.vuln > 0:
        _vuln(s, e, e.vuln)


def _perfected(s, c, t, x, z):
    s.attack(s.target(), _v(t, "CalculationBase", 6) + _v(t, "ExtraDamage", 2) * _strikes(s), 1, z)


def _setup_strike(s, c, t, x, z):
    s.attack(s.target(), _dmg(t), 1, z)
    n = _v(t, "StrengthPower", 3)
    s.gain_str(n, tmp=True)
    s.ext["ic_tmp"] = s.ext.get("ic_tmp", 0) + n


def _random_hits(s, c, t, x, z):
    """Sword Boomerang: Damage to a random enemy Repeat times."""
    for _ in range(_v(t, "Repeat", 1)):
        s.attack(s.rand_enemy(), _dmg(t), 1, z)


def _aoe_repeat(s, c, t, x, z):
    """Conflagration: Damage to ALL enemies Repeat times."""
    for e in s.alive():
        s.attack(e, _dmg(t), _v(t, "Repeat", 1), z)


def _thunderclap(s, c, t, x, z):
    for e in s.alive():
        s.attack(e, _dmg(t), 1, z)
    n = _v(t, "VulnerablePower", 1) * _debuff_mult(s, c)
    for e in s.alive():
        _vuln(s, e, n)


def _true_grit(s, c, t, x, z):
    s.gain_block(_v(t, "Block"))
    if t["upg"]:
        _exhaust_choice(s)
    else:
        _exhaust_random(s)


def _uppercut(s, c, t, x, z):
    e = s.target()
    s.attack(e, _dmg(t), 1, z)
    if e is not None and e.hp > 0:
        n = _v(t, "Power", 1) * _debuff_mult(s, c)
        e.weak += n
        _vuln(s, e, n)


def _power(name, var=None, default=1):
    def f(s, c, t, x, z):
        _add_pw(s, name, _v(t, var, default) if var else default)
    return f


def _barricade(s, c, t, x, z):
    s.pw["Barricade"] = 1


def _hellraiser(s, c, t, x, z):
    s.pw["Hellraiser"] = 1


def _tank(s, c, t, x, z):
    s.pw["Tank"] = 1


def _self_power(name, var):
    """Crimson Mantle / Inferno: the power stacks its amount, and each copy played adds 1 HP lost per turn."""
    def f(s, c, t, x, z):
        _add_pw(s, name, _v(t, var))
        k = "ic_self_" + name
        s.ext[k] = s.ext.get(k, 0) + 1
    return f


def _brand(s, c, t, x, z):
    _self_dmg(s, _v(t, "HpLoss", 1))
    _exhaust_choice(s)
    s.gain_str(_v(t, "StrengthPower", 1))


def _dominate(s, c, t, x, z):
    e = s.target()
    if e is None:
        return
    _vuln(s, e, _v(t, "VulnerablePower", 1) * _debuff_mult(s, c))
    s.gain_str(e.vuln * _v(t, "StrengthPerVulnerable", 1))


def _feed(s, c, t, x, z):
    e = s.target()
    k = s.kills
    s.attack(e, _dmg(t), 1, z)
    if s.kills > k and e is not None and e.hp <= 0:
        n = _v(t, "MaxHp", 3)
        s.maxhp += n
        s.hp += n
        s.ext["ic_maxhp"] = s.ext.get("ic_maxhp", 0) + n


def _fiend_fire(s, c, t, x, z):
    cards = S._hand_cards(s)
    for h in cards:
        s.hand.remove(h)
        s.exhaust(h)
    if cards:
        s.attack(s.target(), _dmg(t), len(cards), z)


def _mangle(s, c, t, x, z):
    e = s.target()
    s.attack(e, _dmg(t), 1, z)
    if e is not None and e.hp > 0:
        n = _v(t, "StrengthLoss", 10)
        e.str -= n
        s.shk.append((e, n))                    # given back after the enemy's turn (core Dark Shackles rule)


def _not_yet(s, c, t, x, z):
    s.hp = min(s.maxhp, s.hp + _v(t, "Heal", 10))


def _pacts_end(s, c, t, x, z):
    if len(s.exh) >= _v(t, "Cards", 3):
        for e in s.alive():
            s.attack(e, _dmg(t), 1, z)


def _primal_force(s, c, t, x, z):
    rock = S.tmpl("CARD.GIANT_ROCK", t["upg"])
    for i, h in enumerate(s.hand):
        if "potion" not in h.t and h.t["type"] == "Attack":
            s.hand[i] = s.new(rock)


def _pyre(s, c, t, x, z):
    n = _v(t, "Energy", 1)
    s.emax += n                                 # PyrePower raises max energy
    _add_pw(s, "Pyre", n)


def _stoke(s, c, t, x, z):
    cards = S._hand_cards(s)
    for h in cards:
        s.hand.remove(h)
        s.exhaust(h)
    pool = _pool("any")
    for _ in range(len(cards)):
        if len(s.hand) >= S.HAND_MAX:
            break
        s.hand.append(s.new(S.tmpl(s.rng.choice(pool), t["upg"])))


def _tear_asunder(s, c, t, x, z):
    s.attack(s.target(), _dmg(t), 1 + s.ext.get("ic_hits", 0), z)


def _thrash(s, c, t, x, z):
    key = ("thrash", c.uid)
    s.attack(s.target(), _dmg(t) + s.ga.get(key, 0), 2, z)
    h = _exhaust_random(s, lambda h: h.t["type"] == "Attack")
    if h is not None:
        s.ga[key] = s.ga.get(key, 0) + _card_damage(s, h.t)


def _ashen(s, c, t, x, z):
    s.attack(s.target(), _v(t, "CalculationBase", 6) + _v(t, "ExtraDamage", 3) * len(s.exh), 1, z)


def _battle_trance(s, c, t, x, z):
    s.draw_n(_v(t, "Cards", 3))
    s.pw["NoDraw"] = 1


def _bully(s, c, t, x, z):
    e = s.target()
    s.attack(e, _v(t, "CalculationBase", 4) + _v(t, "ExtraDamage", 2) * (e.vuln if e else 0), 1, z)


def _burning_pact(s, c, t, x, z):
    _exhaust_choice(s)
    s.draw_n(_v(t, "Cards", 2))


def _colossus(s, c, t, x, z):
    s.gain_block(_v(t, "Block"))
    _add_pw(s, "Colossus", _v(t, "Colossus", 1))


def _dismantle(s, c, t, x, z):
    e = s.target()
    s.attack(e, _dmg(t), 2 if e is not None and e.vuln else 1, z)


def _evil_eye(s, c, t, x, z):
    for _ in range(2 if s.ext.get("ic_exh_turn") == s.turn else 1):
        s.gain_block(_v(t, "Block"))


def _expect_fight(s, c, t, x, z):
    s.gain_block(_v(t, "CalculationBase", 15) + _v(t, "CalculationExtra", 5) * max(0, s.str_))


def _fight_me(s, c, t, x, z):
    e = s.target()
    s.attack(e, _dmg(t), _v(t, "Repeat", 2), z)
    s.gain_str(_v(t, "StrengthPower", 3))
    if e is not None and e.hp > 0:
        e.str += _v(t, "EnemyStrength", 1)


def _flame_barrier(s, c, t, x, z):
    s.gain_block(_v(t, "Block"))
    n = _v(t, "DamageBack", 4)
    s.thorns += n                               # damage back per hit, removed after the enemy turn
    s.ext["ic_fb"] = s.ext.get("ic_fb", 0) + n


def _infernal_blade(s, c, t, x, z):
    if len(s.hand) < S.HAND_MAX:
        n = s.new(S.tmpl(s.rng.choice(_pool("Attack"))))
        s.hand.append(n)
        s.free.add(n.uid)


def _pillage(s, c, t, x, z):
    s.attack(s.target(), _dmg(t), 1, z)
    for _ in range(S.HAND_MAX):
        before = len(s.hand)
        if before >= S.HAND_MAX:
            break
        s.draw_n(1)
        if len(s.hand) <= before or s.hand[-1].t["type"] != "Attack":
            break


def _rampage(s, c, t, x, z):
    key = ("rampage", c.uid)
    s.attack(s.target(), _dmg(t) + s.ga.get(key, 0), 1, z)
    s.ga[key] = s.ga.get(key, 0) + _v(t, "Increase", 5)


def _second_wind(s, c, t, x, z):
    for h in [h for h in S._hand_cards(s) if h.t["type"] != "Attack"]:
        s.hand.remove(h)
        s.exhaust(h)
        s.gain_block(_v(t, "Block", 5))


def _spite(s, c, t, x, z):
    s.attack(s.target(), _dmg(t), _v(t, "Repeat", 2) if s.lost_turn > 0 else 1, z)


def _single(s, c, t, x, z):
    """Midnight: one hit (its cost drops by 1 per card exhausted this combat, see the exhaust hook)."""
    s.attack(s.target(), _dmg(t), 1, z)


def _aoe(s, c, t, x, z):
    for e in s.alive():
        s.attack(e, _dmg(t), 1, z)


def _stone_armor(s, c, t, x, z):
    s.plating += _v(t, "PlatingPower", 4)


def _unrelenting(s, c, t, x, z):
    s.attack(s.target(), _dmg(t), 1, z)
    _add_pw(s, "FreeAttack", 1)
    _sync_free(s)


def _whirlwind(s, c, t, x, z):
    if x > 0:
        for e in s.alive():
            s.attack(e, _dmg(t), x, z)


S.SPECIAL.update({
    "Anger": _anger, "Outrage": _anger, "Armaments": _armaments, "BloodWall": _self_then_generic,
    "BodySlam": _body_slam, "Breakthrough": _self_then_generic, "Cinder": _cinder, "Havoc": _havoc,
    "Headbutt": _headbutt, "MoltenFist": _molten_fist, "PerfectedStrike": _perfected, "SetupStrike": _setup_strike,
    "SwordBoomerang": _random_hits, "Thunderclap": _thunderclap, "TrueGrit": _true_grit,
    "Aggression": _power("Aggression"), "Barricade": _barricade, "Brand": _brand, "Cascade": _cascade,
    "Conflagration": _aoe_repeat, "CrimsonMantle": _self_power("CrimsonMantle", "CrimsonMantlePower"),
    "DarkEmbrace": _power("DarkEmbrace"), "DemonForm": _power("DemonForm", "StrengthPower", 3),
    "Dominate": _dominate, "Feed": _feed, "FiendFire": _fiend_fire, "Hellraiser": _hellraiser,
    "Juggernaut": _power("Juggernaut", "JuggernautPower", 6), "Mangle": _mangle, "Midnight": _single,
    "NotYet": _not_yet,
    "Offering": _self_then_generic, "OneTwoPunch": _power("OneTwoPunch", "Attacks", 1), "PactsEnd": _pacts_end,
    "PrimalForce": _primal_force, "Pyre": _pyre, "Stoke": _stoke, "Tank": _tank, "TearAsunder": _tear_asunder,
    "Thrash": _thrash, "Unmovable": _power("Unmovable"), "AshenStrike": _ashen, "BattleTrance": _battle_trance,
    "Bloodletting": _self_then_generic, "Bully": _bully, "BurningPact": _burning_pact, "Colossus": _colossus,
    "Cruelty": _power("Cruelty", "CrueltyPower", 25), "Dismantle": _dismantle,
    "DrumOfBattle": lambda s, c, t, x, z: s.draw_n(_v(t, "Cards", 2)), "EvilEye": _evil_eye,
    "ExpectAFight": _expect_fight, "FeelNoPain": _power("FeelNoPain", "Power", 3), "FightMe": _fight_me,
    "FlameBarrier": _flame_barrier, "Hemokinesis": _self_then_generic, "HowlFromBeyond": _aoe,
    "InfernalBlade": _infernal_blade, "Inferno": _self_power("Inferno", "InfernoPower"),
    "Juggling": _power("Juggling"), "Pillage": _pillage, "Rage": _power("Rage", "Power", 3), "Rampage": _rampage,
    "Rupture": _power("Rupture", "StrengthPower", 1), "SecondWind": _second_wind, "Spite": _spite,
    "Stampede": _power("Stampede", "Power", 1), "Stomp": _aoe, "StoneArmor": _stone_armor,
    "Unrelenting": _unrelenting, "Uppercut": _uppercut, "Vicious": _power("Vicious", "Cards", 1),
    "Whirlwind": _whirlwind,
})


# ---------- hooks ----------
@S.hook("combat_start")
def _combat_start(s):
    cards = [c for c in s.draw + s.hand if "potion" not in c.t]
    n = max(1, len(cards))
    exh = blk = hpl = vul = stk = atk = 0.0
    has = set()
    for c in cards:
        t = c.t
        cls = t["cls"]
        has.add(cls)
        if "Exhaust" in t["kw"] or "Ethereal" in t["kw"] or t["type"] in ("Status", "Curse"):
            exh += 1
        exh += EXHAUSTERS.get(cls, 0)
        if "block" in t["g"] or cls in ("BodySlam", "ExpectAFight", "EvilEye", "SecondWind", "Colossus"):
            blk += 1
        if cls in SELF_DAMAGE:
            hpl += 1
        if t["g"].get("vuln") or cls in VULN_CARDS:
            vul += 1
        if "Strike" in cls:
            stk += 1
        if t["type"] == "Attack":
            atk += 1
    f = 5.0 / n
    s.ext["ic_ds"] = (exh * f + 0.2, blk * f, hpl * f, min(1.0, vul * f), stk * f, atk * f)
    if "Midnight" in has:
        s.ext["ic_mid"] = 1
    if "Stomp" in has:
        s.ext["ic_stomp"] = 1
    if "HowlFromBeyond" in has:
        s.ext["ic_howl"] = 1


@S.hook("start_turn")
def _start_turn(s):
    x, p = s.ext, s.pw
    if x:
        adj = x.pop("ic_eadj", None)            # Colossus / Tank: enemies' Strength back to normal
        if adj:
            for i, k in adj:
                s.en[i].str += k
        fb = x.pop("ic_fb", 0)                  # Flame Barrier ends with the enemy turn
        if fb:
            s.thorns -= fb
        x["ic_atk"] = 0
        x.pop("ic_hr", None)
        if x.get("ic_fa"):
            x["ic_fa"] = frozenset()            # s.free was cleared by the core
    if not p:
        return
    if p.get("Colossus"):
        p["Colossus"] -= 1
        if p["Colossus"] <= 0:
            del p["Colossus"]
    de = x.pop("ic_de", 0) if x else 0          # Dark Embrace draws for last turn's Ethereal exhausts
    if de:
        s.draw_n(de)
    n = p.get("DemonForm")
    if n:
        s.gain_str(n)
    n = p.get("CrimsonMantle")                  # AfterPlayerTurnStart: lose HP (1 per copy played), gain block
    if n:
        s.lose_hp(x.get("ic_self_CrimsonMantle", 1))
        s.gain_block(n, powered=False)
    if p.get("Inferno"):
        s.lose_hp(x.get("ic_self_Inferno", 1))
    if p.get("FreeAttack"):
        _sync_free(s)


@S.hook("end_turn")
def _end_turn(s):
    p, x = s.pw, s.ext
    if p:
        for _ in range(p.get("Stampede", 0)):
            atk = [h for h in S._hand_cards(s) if h.t["type"] == "Attack" and h.t["cost"] is not None]
            if not atk or not s.alive():
                break
            h = s.rng.choice(atk)
            s.hand.remove(h)
            _autoplay(s, h)
        for k in ("Rage", "NoDraw", "OneTwoPunch"):
            p.pop(k, None)
    if x:
        if x.get("ic_howl"):
            for h in [h for h in s.exh if h.t["cls"] == "HowlFromBeyond"]:
                if not s.alive():
                    break
                s.exh.remove(h)
                _autoplay(s, h)
        adj = x.pop("ic_stompadj", None)        # Stomp's discount lasts this turn
        if adj:
            for uid in adj:
                s.cmod[uid] = s.cmod.get(uid, 0) + 1
        x.pop("ic_tmp", None)                   # (the core takes the temporary Strength itself away: tmp_str)


@S.hook("enemy_turn")
def _enemy_turn(s):
    p = s.pw
    if not p:
        return
    n = p.get("Aggression")                     # start of your next turn, before the draw
    if n:
        atk = [d for d in s.disc if d.t["type"] == "Attack"]
        s.rng.shuffle(atk)
        for d in atk[:n]:
            s.disc.remove(d)
            u = _upgraded(d)
            s.hand.append(u if u is not None else d)
    col, tank = p.get("Colossus"), p.get("Tank")
    if col or tank:                             # damage multipliers on the enemies' attacks, as Strength changes
        adj = []
        for i, e in enumerate(s.en):
            if e.hp <= 0:
                continue
            mv = e.move()
            if not mv or not mv["dmg"]:
                continue
            m = (0.5 if col and e.vuln else 1.0) * (1.5 if tank else 1.0)
            if m == 1.0:
                continue
            d = mv["dmg"] + e.str
            k = d - int(d * m)
            e.str -= k
            adj.append((i, k))
        if adj:
            s.ext["ic_eadj"] = tuple(adj)


@S.hook("after_play")
def _after_play(s, t, cost):
    x = s.ext
    if x:
        pend = x.get("ic_rpend")
        if pend:
            x["ic_rpend"] = 0
            s.gain_str(pend)
    p = s.pw
    if not p:
        return
    if t["type"] == "Attack" and p.get("Rage"):
        s.gain_block(p["Rage"], powered=False)
    if p.get("Vicious") and t["cls"] not in S.SPECIAL and t.get("g", {}).get("vuln") and s.alive():
        s.draw_n(p["Vicious"])
    if p.get("FreeAttack"):
        _sync_free(s)


@S.hook("before_play")
def _before_play(s, c):
    t = c.t
    if t["type"] != "Attack":
        return 0
    x, p = s.ext, s.pw
    n = x.get("ic_atk", 0) + 1
    x["ic_atk"] = n
    extra = 0
    if p:
        fa = p.get("FreeAttack")
        if fa:
            if fa <= 1:
                del p["FreeAttack"]
                _clear_free(s)
            else:
                p["FreeAttack"] = fa - 1
        j = p.get("Juggling")
        if j and n == 3:
            for _ in range(j):
                if len(s.hand) < S.HAND_MAX:
                    s.hand.append(s.new(t))
        o = p.get("OneTwoPunch")
        if o:
            if o <= 1:
                del p["OneTwoPunch"]
            else:
                p["OneTwoPunch"] = o - 1
            extra = 1
    if x.get("ic_stomp"):
        adj = []
        for pile in (s.hand, s.draw, s.disc):
            for h in pile:
                if h.t.get("cls") == "Stomp":
                    s.cmod[h.uid] = s.cmod.get(h.uid, 0) - 1
                    adj.append(h.uid)
        if adj:
            x["ic_stompadj"] = x.get("ic_stompadj", ()) + tuple(adj)
    return extra


@S.hook("exhaust")
def _on_exhaust(s, c):
    x = s.ext
    if not s.eside:
        x["ic_exh_turn"] = s.turn
    if c.t.get("cls") == "DrumOfBattle":
        s.energy += _v(c.t, "Energy", 2)
    if x.get("ic_mid"):
        for pile in (s.hand, s.draw, s.disc):
            for h in pile:
                if h.t.get("cls") == "Midnight":
                    s.cmod[h.uid] = s.cmod.get(h.uid, 0) - 1
    p = s.pw
    if not p:
        return
    n = p.get("FeelNoPain")
    if n:
        s.gain_block(n, powered=False)
    n = p.get("DarkEmbrace")
    if n:
        if s.in_turn:
            s.draw_n(n)
        else:                                   # Ethereal at end of turn: drawn after the turn is over
            x["ic_de"] = x.get("ic_de", 0) + n


@S.hook("lose_hp")
def _on_lose_hp(s, d):
    x = s.ext
    x["ic_hits"] = x.get("ic_hits", 0) + 1     # Tear Asunder: times you lost HP this combat
    if s.eside:
        return
    p = s.pw
    if not p:
        return
    r = p.get("Rupture")
    if r:
        if x.get("ic_hold"):
            x["ic_rpend"] = x.get("ic_rpend", 0) + r
        else:
            s.gain_str(r)
    n = p.get("Inferno")
    if n:
        for e in s.alive():
            s.raw(e, n)


@S.hook("draw")
def _on_draw(s, c):
    p = s.pw
    if not p:
        return
    t = c.t
    if p.get("FreeAttack") and t["type"] == "Attack":
        _sync_free(s)
    if p.get("Hellraiser") and "Strike" in t.get("cls", "") and c in s.hand and s.alive():
        k = s.ext.get("ic_hr", 0)
        if k < 30:                              # safety cap against draw loops
            s.ext["ic_hr"] = k + 1
            s.hand.remove(c)
            _autoplay(s, c)


@S.hook("gain_block")
def _on_block(s, b, powered):
    p = s.pw
    if not p:
        return
    u = p.get("Unmovable")
    if u and powered and not s.eside:
        x = s.ext
        st = x.get("ic_unm")
        if not st or st[0] != s.turn:
            st = (s.turn, frozenset())
        if s.played in st[1] or len(st[1]) < u:
            x["ic_unm"] = (s.turn, st[1] | {s.played})
            s.blk += b
    n = p.get("Juggernaut")
    if n:
        e = s.rand_enemy()
        if e is not None:
            s.raw(e, n)


@S.hook("value")
def _value(s):
    """Worth of Ironclad state the core valuation does not see (powers that pay off later, temporary effects)."""
    p, x = s.pw, s.ext
    if not x or "ic_ds" not in x:
        return 0.0
    a = len(s.alive())
    if not a:
        return 0.0
    v = 0.0
    T = s.t_rem()
    Tw = T * S.W_POW
    fut = max(0.0, T - 1.0)
    exd, blkd, hpd, vd, sd, atkd = x["ic_ds"]
    tmp = x.get("ic_tmp")
    if tmp:                                     # Setup Strike's Strength is gone at end of turn
        atk_hand = sum(1 for h in s.hand if "potion" not in h.t and h.t["type"] == "Attack")
        v += tmp * (min(atk_hand, 3) * 1.0 - 1.2 * Tw)
    if x.get("ic_maxhp"):
        v += S.W_HP * x["ic_maxhp"]
    if x.get("ic_howl"):
        for h in s.exh:
            if h.t["cls"] == "HowlFromBeyond":
                v += 0.9 * _dmg(h.t) * a
    if s.ga:
        for k, g in s.ga.items():
            if k[0] in ("rampage", "thrash"):
                v += 0.3 * g
    if not p or not (IC_POWERS & p.keys()):
        return v
    g = p.get
    hp_ev = hpd + (1 if g("Inferno") else 0) + (1 if g("CrimsonMantle") else 0)
    v += g("DemonForm", 0) * 1.2 * S.W_POW * T * fut / 2
    v += g("Rupture", 0) * hp_ev * 1.2 * S.W_POW * T * fut / 2
    v += Tw * (g("FeelNoPain", 0) * exd * 0.8 + g("DarkEmbrace", 0) * exd * 1.5
               + g("Juggernaut", 0) * (blkd + 0.5) * 0.8 + g("Cruelty", 0) / 100 * 6 * vd
               + g("Vicious", 0) * 1.5 * vd + g("Aggression", 0) * 3.0 * min(1.0, atkd)
               + g("Juggling", 0) * 1.5 * min(1.0, atkd / 3) ** 3 * min(1.0, s.emax / 4)    # needs 3 Attacks a turn
               + g("Stampede", 0) * 5.0 * min(1.0, atkd)
               + (sd * 3.0 if g("Hellraiser") else 0) + g("Pyre", 0) * 3.0 + g("Unmovable", 0) * 4.0
               + (1.0 if g("Barricade") else 0))
    n = g("Inferno")
    if n:
        v += Tw * n * a * (1 + hp_ev) * 0.8 - S.W_HP * x.get("ic_self_Inferno", 1) * fut * 0.8
    n = g("CrimsonMantle")
    if n:
        v += Tw * n * 0.6 - S.W_HP * x.get("ic_self_CrimsonMantle", 1) * fut * 0.8
    if g("Rage") or g("OneTwoPunch") or x.get("ic_fb") or g("Barricade") or g("Colossus") or g("Tank"):
        inc = s.incoming()
        atk = [h for h in s.hand if "potion" not in h.t and h.t["type"] == "Attack"]
        if g("Rage"):
            v += g("Rage") * min(len(atk), 3) * 0.8
        if g("OneTwoPunch") and atk:
            ia = s.incoming() - s.blk
            v += 0.7 * max(s.static_value(h.t, ia, a) for h in atk)
        fb = x.get("ic_fb", 0)
        if fb:                                  # temporary thorns: undo the core's permanent valuation
            hits = sum(max(1, e.move()["hits"]) for e in s.alive() if e.move() and e.move()["dmg"])
            v += fb * (hits - 0.5 * a * Tw)
        if g("Barricade"):
            v += 0.5 * max(0, s.blk - inc)
        if g("Colossus") or g("Tank"):
            mod = 0
            for e in s.alive():
                mv = e.move()
                if mv and mv["dmg"]:
                    m = (0.5 if g("Colossus") and e.vuln else 1.0) * (1.5 if g("Tank") else 1.0)
                    d = mv["dmg"] + e.str
                    d2 = int(d * m)
                    w = 0.75 if e.weak else 1.0
                    mod += (int(d2 * w) - int(d * w)) * (1.5 if s.vuln else 1.0) * max(1, mv["hits"])
            if mod:
                f = s.fval()
                cover = s.blk + sum(max(0, 2 + f) for o in s.orbs if o[0] == "F") \
                    - sum(h.t.get("burn", 0) for h in s.hand)
                v -= S.W_BLOCK * (max(0, inc + mod - cover) - max(0, inc - cover))
            if g("Tank"):
                v -= 0.3 * inc * Tw
    if g("FreeAttack"):
        v += 2.0 * g("FreeAttack")
    if g("NoDraw"):
        v -= 1.0
    return v
