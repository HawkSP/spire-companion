"""The Regent for the combat simulator (sts_sim): Stars, Forge / Sovereign Blade, Divine Right and the Regent cards.

Rules copied from the decompiled game (MegaCrit.Sts2.Core: Models.Cards / Powers / Relics, Commands.ForgeCmd,
Entities.Players.PlayerCombatState):
  * Stars: a second resource that persists between turns (never reset). A card's Star cost (CanonicalStarCost,
    game data "star_cost") must be affordable to play it and is spent as the card is played; X-Star cards
    (Stardust) spend every Star. Auto-played cards spend nothing. Void Form makes the Star cost 0 too.
  * Forge N: if you have no Sovereign Blade outside the Exhaust pile, one is created into your hand (a generated
    card); then EVERY Sovereign Blade (exhausted ones too) gets +N damage for the rest of the combat.
  * Sovereign Blade: 2 energy (1 upgraded), Retain, 10 damage + all Forge. Seeking Edge -> ALL enemies, Sword Sage ->
    Replay, Parry -> also gain block, Conqueror -> double damage to that enemy this turn.
  * Divine Right (starter): gain 3 Stars at the start of each combat (Divine Destiny: 7).
  * "lose N Strength this turn" on enemies (Crush Under, Dying Star, Monarch's Gaze) lasts through the enemies' turn.
State: s.ext["rg_*"] (immutable values), enemy.x["rg_*"] (replaced, never mutated in place), powers in s.pw,
Sovereign Blade damage per card uid in s.ga[("blade", uid)].
"""
import sts_sim as S

STARTER_HP = 75                     # Regent.StartingHp
BLADE = "CARD.SOVEREIGN_BLADE"
MINION = {"strike": "CARD.MINION_STRIKE", "sacrifice": "CARD.MINION_SACRIFICE", "dive": "CARD.MINION_DIVE_BOMB"}
REGENT_RELICS = {"DivineRight", "DivineDestiny", "FencingManual", "GalacticDust", "LunarPastry", "MiniRegent"}

S.STARTER["regent"] = ["CARD.STRIKE_REGENT"] * 4 + ["CARD.DEFEND_REGENT"] * 4 + ["CARD.FALLING_STAR", "CARD.VENERATE"]
S.STARTER_RELIC["regent"] = "RELIC.DIVINE_RIGHT"
S.CHAR_ORB_SLOTS["regent"] = 0
S.SIM_RELICS.update(REGENT_RELICS)
S.HOOKS.setdefault("can_play", [])


# ---------------------------------------------------------------- helpers
def _v(t, k, d=0):
    x = t["v"].get(k)
    return int(x) if x else d


_SC = {}


def star_cost(t):
    """A card's Star cost from the game data (int, "X" or None)."""
    tid = t["id"]
    try:
        return _SC[tid]
    except KeyError:
        pass
    c = S.gd()["cards"].get(tid.split("@", 1)[0])
    sc = c.get("star_cost") if c else None
    _SC[tid] = sc
    return sc


def stars(s):
    return s.ext.get("rg_st", 0)


def gain_stars(s, n):
    n = int(n)
    if n <= 0:
        return
    ext = s.ext
    ext["rg"] = True
    ext["rg_st"] = ext.get("rg_st", 0) + n
    ext["rg_sg"] = ext.get("rg_sg", 0) + n            # gained this turn (Radiate)
    bh = s.pw.get("BlackHole")
    if bh:
        for e in s.alive():
            s.raw(e, bh)


def _spend_stars(s, n):
    if n <= 0:
        return
    ext = s.ext
    ext["rg_st"] = max(0, ext.get("rg_st", 0) - n)
    ext["rg_bhp"] = True                               # Black Hole fires after this card
    p = s.pw
    if p.get("ChildOfTheStars"):
        s.gain_block(p["ChildOfTheStars"] * n, powered=False)
    rh = s.rh
    if "GalacticDust" in rh:
        need = S.rvar("GalacticDust", "Stars", 10)
        gd = ext.get("rg_gd", 0) + n
        if gd >= need:
            s.gain_block(gd // need * S.rvar("GalacticDust", "Block", 10), powered=False)
            gd %= need
        ext["rg_gd"] = gd
    if "MiniRegent" in rh and ext.get("rg_mr") != s.turn:
        ext["rg_mr"] = s.turn
        s.gain_str(S.rvar("MiniRegent", "StrengthPower", 1))


def _ex(e, k, v):
    """Set enemy.x[k] without touching a dict another lookahead copy may share."""
    x = dict(e.x) if e.x else {}
    x[k] = v
    e.x = x


def _str_down(s, e, n):
    """Enemy loses n Strength until the end of its own turn (TemporaryStrengthPower)."""
    if n and e is not None and e.hp > 0:
        e.str -= n
        _ex(e, "rg_tsd", e.x.get("rg_tsd", 0) + n)


def _created(s):
    """A card was generated for combat (Arsenal, Pillar of Creation, Supermassive)."""
    ext = s.ext
    ext["rg_gen"] = ext.get("rg_gen", 0) + 1
    p = s.pw
    if p.get("Arsenal"):
        s.gain_str(p["Arsenal"])
    if p.get("PillarOfCreation"):
        s.gain_block(p["PillarOfCreation"], powered=False)


def _gen(s, t, pile="hand"):
    c = s.new(t)
    if pile == "hand" and len(s.hand) < S.HAND_MAX:
        s.hand.append(c)
    elif pile == "top":
        s.draw.append(c)
    else:
        s.disc.append(c)
    _created(s)
    return c


def _colorless(s):
    if not S.POWER_POOL:
        S._init_pools()
    return S.POWER_POOL.get("_colorless") or []


def _gen_colorless(s, n, upg=False, distinct=True):
    pool = _colorless(s)
    if not pool:
        return
    picks = s.rng.sample(pool, min(n, len(pool))) if distinct else [s.rng.choice(pool) for _ in range(n)]
    for cid in picks:
        try:
            _gen(s, S.tmpl(cid, upg))
        except KeyError:
            continue


def _blades(s, exhausted=True):
    piles = (s.hand, s.draw, s.disc, s.exh) if exhausted else (s.hand, s.draw, s.disc)
    return [c for p in piles for c in p if c.t["cls"] == "SovereignBlade"]


def blade_damage(s, c):
    return s.ga.get(("blade", c.uid), c.t["v"].get("Damage", 10))


def forge(s, n):
    """ForgeCmd.Forge: create a Sovereign Blade in hand if none is alive, then +n damage to every blade."""
    n = int(n)
    ext = s.ext
    ext["rg"] = True
    if not _blades(s, exhausted=False):
        _gen(s, S.tmpl(BLADE))
    for c in _blades(s):
        k = ("blade", c.uid)
        s.ga[k] = s.ga.get(k, c.t["v"].get("Damage", 10)) + n
    ext["rg_fg"] = ext.get("rg_fg", 0) + n
    ext["rg_bl"] = True


def _transform(s, pile, c, t):
    """Replace a card in a pile by a new card with the same uid (Card objects are shared with lookahead copies)."""
    i = next(i for i, d in enumerate(pile) if d is c)
    pile[i] = S.Card(c.uid, t)
    s.cmod.pop(c.uid, None)


def _bank(s, v):
    """Value the bot cannot see in the state (e.g. better cards in the draw pile), kept for the rest of the fight."""
    s.ext["rg_bank"] = s.ext.get("rg_bank", 0.0) + v


def _worst(s, cards):
    return min(cards, key=lambda d: (S._junk(s, d), S._sv(s, d.t)))


def _put_back(s, n, but=None):
    """Put n cards from hand on top of the draw pile: a good card you cannot afford now, else your weakest card."""
    for _ in range(int(n)):
        cands = [h for h in S._hand_cards(s, but) if "Retain" not in h.t["kw"]] or S._hand_cards(s, but)
        if not cands:
            return
        e = s.energy

        def key(h):
            junk = h.t["type"] in ("Status", "Curse")
            k = s.cost_of(h)
            sv = S._sv(s, h.t)
            if not junk and (k is None or k > e or not _affordable(s, h)):
                return 0, -sv
            return (2, 0) if junk else (1, sv)
        d = min(cands, key=key)
        s.hand.remove(d)
        s.draw.append(d)


def _affordable(s, c):
    sc = star_cost(c.t)
    return not isinstance(sc, int) or sc <= 0 or _void_free(s) or stars(s) >= sc


def _void_free(s):
    vf = s.pw.get("VoidForm")
    return bool(vf) and s.ext.get("rg_vf", 0) < vf


def _attack1(s, t, z, dmg=None, hits=1):
    s.attack(s.target(), t["v"]["Damage"] if dmg is None else dmg, hits, z)


def _aoe(s, t, z, dmg=None, hits=1):
    for e in s.alive():
        s.attack(e, t["v"]["Damage"] if dmg is None else dmg, hits, z)


def _pw_add(name, var=None, default=1):
    def f(s, c, t, x, z):
        s.ext["rg"] = True
        s.pw[name] = s.pw.get(name, 0) + (_v(t, var, default) if var else default)
    return f


def _then(*fns):
    """generic effects (damage / block / ...) first, then the extra parts."""
    def f(s, c, t, x, z):
        s.ext["rg"] = True
        s.generic(c, t, z)
        for fn in fns:
            fn(s, c, t)
    return f


def _stars_var(s, c, t):
    gain_stars(s, _v(t, "Stars"))


def _forge_var(s, c, t):
    forge(s, _v(t, "Forge"))


# ---------------------------------------------------------------- card effects
def _sovereign_blade(s, c, t, x, z):
    p = s.pw
    dmg = blade_damage(s, c)
    for _ in range(1 + p.get("SwordSage", 0)):             # Sword Sage: Replay
        for e in (s.alive() if p.get("SeekingEdge") else [s.target()]):
            if e is None or e.hp <= 0:
                continue
            if e.x and e.x.get("rg_conq"):                  # Conqueror: double damage to that enemy
                m = s.atk_mult
                s.atk_mult = m * 2
                s.attack(e, dmg, 1, z)
                s.atk_mult = m
            else:
                s.attack(e, dmg, 1, z)
        if p.get("Parry"):
            s.gain_block(p["Parry"])


def _venerate(s, c, t, x, z):
    gain_stars(s, _v(t, "Stars"))


def _glow(s, c, t, x, z):
    gain_stars(s, _v(t, "Stars"))
    s.draw_n(_v(t, "Cards"))
    s.next_draw += _v(t, "Cards")


def _guiding_star(s, c, t, x, z):
    _attack1(s, t, z)
    s.next_draw += _v(t, "Cards")


def _plot(s, c, t, x, z):
    s.next_draw += _v(t, "Cards")


def _hidden_cache(s, c, t, x, z):
    gain_stars(s, _v(t, "Stars"))
    s.pw["StarNext"] = s.pw.get("StarNext", 0) + _v(t, "StarNextTurnPower")


def _convergence(s, c, t, x, z):
    s.ext["rg"] = True
    s.retain_turn = True
    s.nextE += _v(t, "Energy")
    s.pw["StarNext"] = s.pw.get("StarNext", 0) + _v(t, "Stars")


def _big_bang(s, c, t, x, z):
    s.draw_n(_v(t, "Cards"))
    gain_stars(s, _v(t, "Stars"))
    s.energy += _v(t, "Energy")
    forge(s, _v(t, "Forge"))


def _knockout(s, c, t, x, z):
    e = s.target()
    if e is None:
        return
    s.attack(e, t["v"]["Damage"], 1, z)
    if e.hp <= 0:
        gain_stars(s, _v(t, "Stars"))


def _radiate(s, c, t, x, z):
    _aoe(s, t, z, hits=s.ext.get("rg_sg", 0))


def _stardust(s, c, t, x, z):
    px = s.ext.get("rg_x")
    n = px[1] if px and px[0] == c.uid else stars(s)      # auto-played: X = the Stars you have, none spent
    for _ in range(n):
        s.attack(s.rand_enemy(), t["v"]["Damage"], 1, z)


def _crescent_spear(s, c, t, x, z):
    n = sum(1 for p in (s.hand, s.draw, s.disc, s.exh) for d in p
            if "potion" not in d.t and star_cost(d.t) is not None)
    n += 1 if star_cost(t) is not None and c not in s.hand else 0      # itself (being played)
    _attack1(s, t, z, _v(t, "CalculationBase", 8) + _v(t, "ExtraDamage", 2) * n)


def _supermassive(s, c, t, x, z):
    _attack1(s, t, z, _v(t, "CalculationBase", 5) + _v(t, "ExtraDamage", 3) * s.ext.get("rg_gen", 0))


def _lunar_blast(s, c, t, x, z):
    _attack1(s, t, z, hits=s.ext.get("rg_sk", 0))


def _beat_into_shape(s, c, t, x, z):
    e = s.target()
    if e is None:
        return
    h = e.x.get("rg_h") if e.x else None
    prior = h[1] if h and h[0] == s.turn else 0
    s.attack(e, t["v"]["Damage"], 1, z)
    forge(s, _v(t, "CalculationBase", 5) + _v(t, "CalculationExtra", 5) * prior)


def _heavenly_drill(s, c, t, x, z):
    n = x * 2 if x >= _v(t, "Energy", 4) else x
    _attack1(s, t, z, hits=n)


def _kingly_punch(s, c, t, x, z):
    _attack1(s, t, z, t["v"]["Damage"] + s.ga.get(("kp", c.uid), 0))


def _temp_str_all(var):
    def f(s, c, t, x, z):
        s.ext["rg"] = True
        s.generic(c, t, z)
        for e in s.alive():
            _str_down(s, e, _v(t, var))
    return f


def _meteor_shower(s, c, t, x, z):
    _aoe(s, t, z)
    for e in s.alive():
        e.weak += _v(t, "WeakPower")
        e.vuln += _v(t, "VulnerablePower")


def _debris(s, c, t):
    _gen(s, S.tmpl("CARD.DEBRIS"))


def _crash_landing(s, c, t, x, z):
    s.generic(c, t, z)
    for _ in range(S.HAND_MAX - len(s.hand)):
        _gen(s, S.tmpl("CARD.DEBRIS"))


def _resonance(s, c, t, x, z):
    s.gain_str(_v(t, "StrengthPower", 1))
    for e in s.alive():
        e.str -= 1


def _vigor(s, c, t):
    s.vigor += _v(t, "VigorPower")


def _terraforming(s, c, t, x, z):
    s.vigor += _v(t, "VigorPower")


def _glitter(s, c, t):
    b = (_v(t, "BlockNextTurn") + s.dex) * (0.75 if s.frail else 1)    # Hook.ModifyBlock at play time
    s.next_block += max(0, int(b))


def _reflect(s, c, t):
    s.pw["Reflect"] = s.pw.get("Reflect", 0) + 1


def _dest(where):
    def f(s, c, t):
        t["dest"] = where
    return f


def _cosmic(s, c, t):
    if s.disc:
        d = max(s.disc, key=lambda d: S._sv(s, d.t))
        s.disc.remove(d)
        s.draw.append(d)
        _bank(s, 0.3 * S._sv(s, d.t))


def _photon_cut(s, c, t, x, z):
    _attack1(s, t, z)
    s.draw_n(_v(t, "Cards"))
    _put_back(s, _v(t, "PutBack", 1))


def _glimmer(s, c, t, x, z):
    s.draw_n(_v(t, "Cards"))
    _put_back(s, _v(t, "PutBack", 1))


def _spoils(s, c, t, x, z):
    forge(s, _v(t, "Forge"))
    s.draw_n(_v(t, "Cards"))


def _refine(s, c, t, x, z):
    forge(s, _v(t, "Forge"))
    s.nextE += _v(t, "Energy")


def _the_smith(s, c, t, x, z):
    forge(s, _v(t, "Forge"))


def _conqueror(s, c, t, x, z):
    forge(s, _v(t, "Forge"))
    e = s.target()
    if e is not None:
        _ex(e, "rg_conq", e.x.get("rg_conq", 0) + 1)


def _summon_forth(s, c, t, x, z):
    for pile in (s.draw, s.disc, s.exh):
        for b in [d for d in pile if d.t["cls"] == "SovereignBlade"]:
            if len(s.hand) < S.HAND_MAX:
                pile.remove(b)
                s.hand.append(b)
    forge(s, _v(t, "Forge"))


def _seeking_edge(s, c, t, x, z):
    s.pw["SeekingEdge"] = 1
    forge(s, _v(t, "Forge"))


def _neutron_aegis(s, c, t, x, z):
    s.plating += _v(t, "PlatingPower")


def _void_form(s, c, t, x, z):
    ext = s.ext
    ext["rg"] = True
    s.pw["VoidForm"] = s.pw.get("VoidForm", 0) + _v(t, "VoidFormPower", 2)
    ext["rg_vf"] = 10 ** 6                       # no free cards on the turn it is played (which ends now)
    _unfree(s)
    ext["rg_end"] = True                         # "End your turn."


def _monologue(s, c, t, x, z):
    ext = s.ext
    ext["rg"] = True
    s.pw["Monologue"] = s.pw.get("Monologue", 0) + _v(t, "Power", 1)
    ext["rg_mono_self"] = True                   # its own play does not count


def _begone(s, c, t, x, z):
    hand = S._hand_cards(s)
    if hand:
        _transform(s, s.hand, _worst(s, hand), S.tmpl(MINION["strike"], t["upg"]))


def _guards(s, c, t, x, z):
    for h in S._hand_cards(s):
        tt = h.t
        if tt["type"] in ("Status", "Curse") or (tt["rarity"] == "Basic" and tt["cls"].startswith(("Strike", "Defend"))):
            _transform(s, s.hand, h, S.tmpl(MINION["sacrifice"], t["upg"]))


def _charge(s, c, t, x, z):
    for _ in range(_v(t, "Cards", 2)):
        cands = [d for d in s.draw if d.t["cls"] != "MinionDiveBomb" and "potion" not in d.t]
        if not cands:
            return
        w = _worst(s, cands)
        nt = S.tmpl(MINION["dive"], t["upg"])
        _bank(s, 0.5 * max(0.0, S._sv(s, nt) - S._sv(s, w.t)))      # better cards to draw later
        _transform(s, s.draw, w, nt)


def _bundle(s, c, t, x, z):
    _gen_colorless(s, _v(t, "Cards", 3))


def _manifest(s, c, t):
    _gen_colorless(s, 1, upg=t["upg"])


def _quasar(s, c, t, x, z):
    pool = _colorless(s)
    if not pool:
        return
    opts = s.rng.sample(pool, min(3, len(pool)))
    try:
        best = max((S.tmpl(k, t["upg"]) for k in opts), key=lambda tt: S._sv(s, tt))
    except KeyError:
        return
    _gen(s, best)


def _heirloom(s, c, t, x, z):
    _attack1(s, t, z)
    opts = [h for h in S._hand_cards(s) if h.t.get("pool") in ("colorless", "token")]
    if opts:
        src = max(opts, key=lambda h: S._sv(s, h.t) + (blade_damage(s, h) if h.t["cls"] == "SovereignBlade" else 0))
        for _ in range(_v(t, "Repeat", 1)):
            n = _gen(s, src.t)
            if src.t["cls"] == "SovereignBlade":
                s.ga[("blade", n.uid)] = blade_damage(s, src)


def _decisions(s, c, t, x, z):
    s.draw_n(_v(t, "Cards", 3))
    sk = [h for h in S._hand_cards(s) if h.t["type"] == "Skill" and h.t["cost"] is not None]
    if not sk:
        return
    d = max(sk, key=lambda h: S._sv(s, h.t))
    s.hand.remove(d)
    for _ in range(_v(t, "Repeat", 3)):
        if not s.alive():
            break
        s.resolve(d, 0, True)
    if "Exhaust" in d.t["kw"]:
        s.exhaust(d)
    else:
        s.disc.append(d)


def _noop(s, c, t, x, z):
    s.ext["rg"] = True


SPECIAL = {
    "SovereignBlade": _sovereign_blade,
    # Stars
    "Venerate": _venerate, "GatherLight": _then(_stars_var), "SolarStrike": _then(_stars_var),
    "ShiningStrike": _then(_stars_var, _dest("top")), "Glow": _glow, "HiddenCache": _hidden_cache,
    "Convergence": _convergence, "RoyalGamble": _venerate, "BigBang": _big_bang, "KnockoutBlow": _knockout,
    "Radiate": _radiate, "Stardust": _stardust, "CrescentSpear": _crescent_spear,
    "Genesis": _pw_add("Genesis", "StarsPerTurn", 2), "BlackHole": _pw_add("BlackHole", "BlackHolePower", 3),
    "ChildOfTheStars": _pw_add("ChildOfTheStars", "BlockForStars", 2),
    "TheSealedThrone": _pw_add("TheSealedThrone", None, 1),
    # Forge
    "WroughtInWar": _then(_forge_var), "Bulwark": _then(_forge_var), "RefineBlade": _refine,
    "SpoilsOfBattle": _spoils, "TheSmith": _the_smith, "Conqueror": _conqueror, "SummonForth": _summon_forth,
    "SeekingEdge": _seeking_edge, "BeatIntoShape": _beat_into_shape,
    "Furnace": _pw_add("Furnace", "Forge", 5), "Parry": _pw_add("Parry", "ParryPower", 10),
    "SwordSage": _pw_add("SwordSage", "SwordSagePower", 1), "HammerTime": _pw_add("HammerTime", None, 1),
    # other attacks / skills
    "GuidingStar": _guiding_star, "Plot": _plot, "Supermassive": _supermassive, "LunarBlast": _lunar_blast,
    "HeavenlyDrill": _heavenly_drill, "KinglyPunch": _kingly_punch, "KinglyKick": _then(),
    "CrushUnder": _temp_str_all("StrengthLoss"), "DyingStar": _temp_str_all("StrengthLoss"),
    "MeteorShower": _meteor_shower, "CollisionCourse": _then(_debris), "CrashLanding": _crash_landing,
    "Resonance": _resonance, "Patter": _then(_vigor), "Terraforming": _terraforming,
    "Glitterstream": _then(_glitter), "Reflect": _then(_reflect), "ParticleWall": _then(_dest("hand")),
    "CosmicIndifference": _then(_cosmic), "PhotonCut": _photon_cut, "Glimmer": _glimmer,
    "NeutronAegis": _neutron_aegis, "VoidForm": _void_form, "Monologue": _monologue,
    "Begone": _begone, "Guards": _guards, "Charge": _charge, "BundleOfJoy": _bundle,
    "ManifestAuthority": _then(_manifest), "Quasar": _quasar, "HeirloomHammer": _heirloom,
    "DecisionsDecisions": _decisions, "MakeItSo": _then(), "IAmInvincible": _then(), "Bombardment": _then(),
    # powers
    "Arsenal": _pw_add("Arsenal", "ArsenalPower", 1), "PillarOfCreation": _pw_add("PillarOfCreation", "Block", 2),
    "MonarchsGaze": _pw_add("MonarchsGaze", "StrengthLoss", 1), "Orbit": _pw_add("Orbit", "Energy", 1),
    "PaleBlueDot": _pw_add("PaleBlueDot", "Cards", 1), "SpectrumShift": _pw_add("SpectrumShift", "Cards", 1),
    "Tyranny": _pw_add("Tyranny", None, 1), "ForegoneConclusion": _pw_add("ForegoneConclusion", "Cards", 2),
    "Royalties": _pw_add("Royalties", "Gold", 30),
}
S.SPECIAL.update(SPECIAL)
S.HOOKED_POWERS.update({"Genesis", "BlackHole", "ChildOfTheStars", "TheSealedThrone", "Furnace", "Parry", "SwordSage",
                        "SeekingEdge", "HammerTime", "Arsenal", "PillarOfCreation", "MonarchsGaze", "Orbit",
                        "PaleBlueDot", "SpectrumShift", "Tyranny", "VoidForm", "Royalties", "NeutronAegis"})


# ---------------------------------------------------------------- Void Form's free cards
def _free_hand(s, cards):
    ids = set(s.ext.get("rg_vfids", ()))
    for c in cards:
        if c.uid not in s.free:
            s.free.add(c.uid)
            ids.add(c.uid)
    s.ext["rg_vfids"] = tuple(ids)


def _unfree(s):
    for u in s.ext.get("rg_vfids", ()):
        s.free.discard(u)
    s.ext["rg_vfids"] = ()


# ---------------------------------------------------------------- hooks
@S.hook("can_play")
def _can_play(s, c):
    ext = s.ext
    if ext.get("rg_end"):                        # Void Form ended the turn
        return False
    sc = star_cost(c.t)
    if not isinstance(sc, int) or sc <= 0:
        return True
    return ext.get("rg_st", 0) >= sc or _void_free(s)


@S.hook("before_play")
def _before_play(s, c):
    ext = s.ext
    t = c.t
    sc = star_cost(t)
    if sc is None and not ext.get("rg"):
        return 0
    ext["rg"] = True
    p = s.pw
    free = _void_free(s)
    if sc == "X":
        n = ext.get("rg_st", 0)
        ext["rg_x"] = (c.uid, n)
        _spend_stars(s, n)
    elif sc and not free:
        _spend_stars(s, sc)
    if p.get("TheSealedThrone"):                 # BeforeCardPlayed
        gain_stars(s, p["TheSealedThrone"])
    if p.get("VoidForm"):
        ext["rg_vf"] = ext.get("rg_vf", 0) + 1
        if ext["rg_vf"] >= p["VoidForm"]:
            _unfree(s)
    return 0


@S.hook("after_play")
def _after_play(s, t, cost):
    ext = s.ext
    if not ext.get("rg"):
        return
    p = s.pw
    if ext.pop("rg_bhp", False) and p.get("BlackHole"):         # a card that spent Stars
        for e in s.alive():
            s.raw(e, p["BlackHole"])
    ext.pop("rg_x", None)
    if t["type"] == "Skill":
        n = ext["rg_sk"] = ext.get("rg_sk", 0) + 1
        if n % 3 == 0:                                           # Make It So comes back
            for pile in (s.draw, s.disc, s.exh):
                for d in [d for d in pile if d.t["cls"] == "MakeItSo"]:
                    if len(s.hand) < S.HAND_MAX:
                        pile.remove(d)
                        s.hand.append(d)
    if p.get("Monologue"):
        if ext.pop("rg_mono_self", False) and t["cls"] == "Monologue":
            pass
        else:
            s.gain_str(p["Monologue"], tmp=True)
    if p.get("Orbit") and t["cls"] != "Orbit":          # (the energy paid for Orbit itself came before it)
        sp0 = ext.get("rg_sp", 0)
        paid = s.spent - sp0 if t["cost"] == "X" else (cost or 0)
        ext["rg_sp"] = s.spent + (0 if t["cost"] == "X" else (cost or 0))
        if paid > 0:
            tot = ext.get("rg_orb", 0) + paid
            trig = tot // 4 - ext.get("rg_orbt", 0)
            if trig > 0:
                s.energy += p["Orbit"] * trig
                ext["rg_orbt"] = ext.get("rg_orbt", 0) + trig
            ext["rg_orb"] = tot
    elif t["cost"] != "X":
        ext["rg_sp"] = s.spent + (cost or 0)
    if p.get("PaleBlueDot") and s.played >= 5 and ext.get("rg_pbd") != s.turn:
        ext["rg_pbd"] = s.turn
        s.next_draw += p["PaleBlueDot"]
    if p.get("VoidForm") and _void_free(s):                     # cards drawn by this one are free too
        _free_hand(s, S._hand_cards(s))


@S.hook("draw")
def _draw(s, c):
    ext = s.ext
    if not ext.get("rg"):
        return
    cls = c.t["cls"]
    if cls == "KinglyKick":
        s.cmod[c.uid] = s.cmod.get(c.uid, 0) - 1
    elif cls == "KinglyPunch":
        k = ("kp", c.uid)
        s.ga[k] = s.ga.get(k, 0) + _v(c.t, "Increase", 4)


@S.hook("attack_hit")
def _attack_hit(s, e, unblocked):
    ext = s.ext
    if not ext.get("rg"):
        return
    mg = s.pw.get("MonarchsGaze")
    if mg:
        _str_down(s, e, mg)
    if ext.get("rg_bis"):
        h = e.x.get("rg_h") if e.x else None
        _ex(e, "rg_h", (s.turn, (h[1] if h and h[0] == s.turn else 0) + 1))


@S.hook("combat_start")
def _combat_start(s):
    rh = s.rh
    cards = [c for c in s.draw + s.hand if "potion" not in c.t]
    if not (REGENT_RELICS & rh or any(c.t.get("pool") == "regent" or c.t["cls"] == "SovereignBlade" for c in cards)):
        return
    ext = s.ext
    ext["rg"] = True
    _prep()
    n = max(1, len(s.alive()))
    vals, cap = [], 3
    for c in cards:
        sc = star_cost(c.t)
        if isinstance(sc, int) and sc > 0:
            vals.append(_sink_value(c.t, n) / sc)
            cap = max(cap, sc + 2)
        elif sc == "X":
            vals.append(_v(c.t, "Damage", 5) * 0.8)
    ext["rg_sw"] = min(5.0, max(1.0, 0.45 * sum(vals) / len(vals))) if vals else 0.3
    ext["rg_cap"] = cap
    cls = {c.t["cls"] for c in cards}
    ext["rg_bis"] = "BeatIntoShape" in cls
    ext["rg_fs"] = "FencingManual" in rh or any(c.t["v"].get("Forge") for c in cards)   # the deck can Forge
    if "DivineRight" in rh:
        gain_stars(s, S.rvar("DivineRight", "Stars", 3))
    if "DivineDestiny" in rh:
        gain_stars(s, S.rvar("DivineDestiny", "Stars", 7))
    if "FencingManual" in rh:
        forge(s, S.rvar("FencingManual", "Forge", 10))


_SINK_EXTRA = {"TheSmith": lambda t, n: 0.8 * _v(t, "Forge"), "NeutronAegis": lambda t, n: 2.5 * _v(t, "PlatingPower"),
               "DecisionsDecisions": lambda t, n: 18, "Resonance": lambda t, n: 8 + 2 * n, "Quasar": lambda t, n: 7,
               "Reflect": lambda t, n: 6, "DyingStar": lambda t, n: 0.8 * _v(t, "StrengthLoss") * n,
               "TheSealedThrone": lambda t, n: 15, "ParticleWall": lambda t, n: _v(t, "Block"),
               "MeteorShower": lambda t, n: 2.5 * (n - 1) * (_v(t, "WeakPower") + _v(t, "VulnerablePower")),
               "GuidingStar": lambda t, n: 1.5 * _v(t, "Cards")}


def _sink_value(t, n):
    """Rough worth of a Star-cost card's effect, minus what its energy cost would buy elsewhere."""
    g = t["g"]
    val = 0.0
    if "dmg" in g:
        val += g["dmg"] * g["hits"] * (n if g["aoe"] else 1)
    val += 0.8 * g.get("block", 0) + 2.5 * g.get("energy", 0) + 1.5 * g.get("draw", 0) + 2.5 * g.get("nextE", 0)
    val += 2.5 * (g.get("weak", 0) + g.get("vuln", 0))
    f = _SINK_EXTRA.get(t["cls"])
    if f:
        val += f(t, n)
    e = t["cost"] if isinstance(t["cost"], int) else 0
    return max(0.5, val - 3.5 * e)


_PREPPED = []


def _prep():
    """Card result locations (play() puts a card with t["dest"] back in hand / on top of the draw pile)."""
    if _PREPPED:
        return
    for cid, dest in (("CARD.PARTICLE_WALL", "hand"), ("CARD.SHINING_STRIKE", "top")):
        for u in (False, True):
            try:
                S.tmpl(cid, u)["dest"] = dest
            except KeyError:
                pass
    _PREPPED.append(True)


@S.hook("start_turn")
def _start_turn(s):
    ext = s.ext
    if not ext.get("rg"):
        return
    ext["rg_sk"] = 0
    ext["rg_sp"] = 0
    ext["rg_end"] = False
    ext["rg_vf"] = 0
    ext["rg_vfids"] = ()
    for e in s.en:                               # the enemies' turn is over: temporary effects on them end
        if e.x:
            if e.x.get("rg_tsd"):
                e.str += e.x["rg_tsd"]
                _ex(e, "rg_tsd", 0)
            if e.x.get("rg_conq"):
                _ex(e, "rg_conq", e.x["rg_conq"] - 1)
    p = s.pw
    if p.get("Reflect"):
        for i, d in ext.get("rg_refl", ()):
            s.raw(s.en[i], d)
        ext["rg_refl"] = ()
        p["Reflect"] -= 1
    if p.get("StarNext"):
        gain_stars(s, p.pop("StarNext"))
    if p.get("Genesis"):
        gain_stars(s, p["Genesis"])
    if p.get("Furnace"):
        forge(s, p["Furnace"])
    for c in [c for c in s.exh if c.t["cls"] == "Bombardment"]:     # plays itself from the Exhaust pile
        if s.alive():
            s.resolve(c, 0, True)
    if p.get("ForegoneConclusion"):
        n = p.pop("ForegoneConclusion")
        for _ in range(n):                       # (in the game these are taken before the hand draw)
            if not s.draw and s.disc:
                s.draw, s.disc = s.disc, []
                s.rng.shuffle(s.draw)
            if not s.draw or len(s.hand) >= S.HAND_MAX:
                break
            d = max(s.draw, key=lambda d: S._sv(s, d.t))
            s.draw.remove(d)
            s.hand.append(d)
    if p.get("SpectrumShift"):
        _gen_colorless(s, p["SpectrumShift"])
    if p.get("Tyranny"):
        s.draw_n(p["Tyranny"])
        for _ in range(p["Tyranny"]):
            opts = [h for h in S._hand_cards(s) if h.t["cls"] != "SovereignBlade"]
            if not opts:
                break
            w = _worst(s, opts)
            s.hand.remove(w)
            s.exhaust(w)
    if p.get("VoidForm"):
        _free_hand(s, S._hand_cards(s))


@S.hook("end_turn")
def _end_turn(s):
    ext = s.ext
    if not ext.get("rg"):
        return
    if s.draw and s.draw[-1].t["cls"] == "IAmInvincible" and s.alive():     # plays itself from the draw pile top
        c = s.draw.pop()
        s.resolve(c, 0, True)
        s.disc.append(c)
    s.pw.pop("Monologue", None)
    if "LunarPastry" in s.rh:
        gain_stars(s, S.rvar("LunarPastry", "Stars", 1))
    ext["rg_sg"] = 0
    ext["rg_end"] = False


@S.hook("enemy_turn")
def _enemy_turn(s):
    """Reflect: work out the attack damage your Block will soak (dealt back at the start of your next turn)."""
    if not s.pw.get("Reflect"):
        return
    blk, out = s.blk, []
    for i, e in enumerate(s.en):
        if e.hp <= 0 or e.poison + e.demise >= e.hp:
            continue
        mv = e.move()
        if not mv or not mv["dmg"]:
            continue
        d = mv["dmg"] + e.str
        if e.weak:
            d *= 0.6 if "PaperKrane" in s.rh else 0.75
        if s.beetle:
            d *= 0.7
        d = int(d)
        if s.vuln:
            d = int(d * 1.5)
        if s.intangible:
            d = min(d, 1)
        tot = 0
        for _ in range(max(1, mv["hits"])):
            b = min(blk, max(0, d))
            blk -= b
            tot += b
        if tot:
            out.append((i, tot))
    s.ext["rg_refl"] = tuple(out)


@S.hook("value")
def _value(s):
    ext = s.ext
    if not ext.get("rg"):
        return 0.0
    a = len(s.alive())
    T = s.t_rem()
    p = s.pw
    sw = ext.get("rg_sw", 0.3)
    st = ext.get("rg_st", 0)
    cap = ext.get("rg_cap", 6)
    v = sw * min(1.0, 0.3 + 0.3 * T) * (min(st, cap) + 0.3 * max(0, st - cap))
    fg = ext.get("rg_fg", 0)
    bd = 10 + fg
    if fg:
        v += 0.7 * fg * min(2.0, 0.4 + 0.35 * T)
    v += 1.5 * s.next_draw + 0.9 * s.vigor + ext.get("rg_bank", 0.0)
    if p:
        Tp = T * S.W_POW
        v += sw * p.get("StarNext", 0) + 1.2 * p.get("ForegoneConclusion", 0) + 2.0 * p.get("Monologue", 0)
        v += 3.0 * min(1, p.get("Royalties", 0))
        bl = 1.0 if ext.get("rg_bl") or ext.get("rg_fs") else 0.0          # Sovereign Blade powers need a blade
        ty = p.get("Tyranny", 0)
        if ty:                                                              # draws 1, but eats a card every turn
            ty *= 1.5 - 20.0 / max(1, len(s.draw) + len(s.disc) + len(s.hand))
        v += Tp * (p.get("Genesis", 0) * sw + p.get("Furnace", 0) * 0.6 + p.get("BlackHole", 0) * a * 1.2
                   + p.get("ChildOfTheStars", 0) * 1.2
                   + bl * (p.get("Parry", 0) * 0.4 + p.get("SeekingEdge", 0) * (a - 1) * bd * 0.3
                           + p.get("SwordSage", 0) * bd * 0.35)
                   + p.get("Arsenal", 0) * 1.0 + p.get("PillarOfCreation", 0) * 0.5
                   + p.get("MonarchsGaze", 0) * a * 1.0 + p.get("Orbit", 0) * 1.8 + p.get("PaleBlueDot", 0) * 0.8
                   + p.get("SpectrumShift", 0) * 4 + ty + p.get("VoidForm", 0) * 3.0
                   + p.get("TheSealedThrone", 0) * 2.5 * sw)
        if p.get("Reflect"):
            v += 0.7 * min(s.blk, s.incoming())
    if fg and any(e.x and e.x.get("rg_conq") for e in s.en):
        v += 0.5 * bd
    if ext.get("rg_end"):                        # the turn is over: nothing left in hand can be played
        v -= S.W_POT * s.potential()
    return v
