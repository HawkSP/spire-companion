"""The Necrobinder for the combat simulator (sts_sim): Osty, Doom, Souls, Bound Phylactery and the character's cards.

Rules copied from the decompiled game (MegaCrit.Sts2.Core: Commands/OstyCmd, Models/Monsters/Osty,
Models/Powers/*, Models/Cards/*):
  * Osty is a companion creature with its own HP (s.ext "oh" / max HP "om"). Summon N: if Osty is alive he gains
    N max HP and heals N; if he is dead (or not there yet) he comes back with exactly N max HP / HP.
    Bound Phylactery summons 1 before combat and at the start of every later turn (Phylactery Unbound: 5 at
    combat start, 2 every turn).
  * DieForYouPower: enemy attack damage that gets past your Block hits Osty instead of you; whatever exceeds his
    HP carries over to you (core hook "incoming_attack"). Buffer/Intangible-on-you work after Osty.
  * "Osty deals X damage": Osty is the attacker, so your Strength/Weak/relic attack bonuses do not apply; the
    enemy's Vulnerable does, Calcify adds to every Osty hit. Nothing happens while Osty is dead.
  * Doom (enemy debuff, never decays): at the end of the enemies' turn (after they act) every enemy whose HP is
    at most its Doom dies. Simulated at the start of your next turn. Neurosurge puts Doom on you: you die at the
    end of your turn if your HP is at most your Doom.
  * Soul: 0-cost Exhaust Skill, draw 2 (upgraded 3); Devour Life / Haunt trigger on playing one.
Starter: 4 Strike, 4 Defend, Bodyguard, Unleash, Bound Phylactery, 66 HP.
"""
import sts_sim as S

STARTING_HP = 66
S.STARTER["necrobinder"] = (["CARD.STRIKE_NECROBINDER"] * 4 + ["CARD.DEFEND_NECROBINDER"] * 4
                            + ["CARD.BODYGUARD", "CARD.UNLEASH"])
S.STARTER_RELIC["necrobinder"] = "RELIC.BOUND_PHYLACTERY"
S.CHAR_ORB_SLOTS["necrobinder"] = 0
S.SIM_RELICS.update({"BoundPhylactery", "PhylacteryUnbound"})

# cards tagged CardTag.OstyAttack in the game (Squeeze counts the others)
OSTY_ATTACKS = {"BoneShards", "Fetch", "Flatten", "HighFive", "Poke", "Protector", "Rattle", "RightHandHand",
                "SicEm", "Snap", "Squeeze", "SweepingGaze", "Unleash"}
SOUL = "CARD.SOUL"
MULTI_ONLY = {"Cacophony", "GlimpseBeyond", "LegionOfBone", "Soulbound", "Underworld"}
NOT_GENERATED = {"Eidolon", "Transfigure"}             # CanBeGeneratedInCombat => false
ETH_SYNERGY = {"BansheesCry", "PullFromBelow", "SpiritOfAsh", "Pagestorm", "Eidolon", "Veilpiercer"}
SOUL_MAKERS = {"GraveWarden": 1, "Reave": 1, "CaptureSpirit": 3, "Severance": 3, "Dirge": 2, "GlimpseBeyond": 3,
               "Seance": 1}
DOOM_CARDS = {"BlightStrike", "NegativePulse", "Scourge", "Deathbringer", "EndOfDays", "NoEscape", "Oblivion",
              "Countdown", "ReaperForm"}


# ---------------------------------------------------------------- helpers
def _v(t, k, d=0):
    x = t["v"].get(k)
    return int(x) if x is not None else d


def _ex(e, k):
    return e.x.get(k, 0) if e.x else 0


def _setx(e, k, n):
    """Enemy state: never mutate e.x in place (an empty dict is shared between a fight and its lookahead copies)."""
    d = dict(e.x) if e.x else {}
    if n:
        d[k] = n
    else:
        d.pop(k, None)
    e.x = d


def _osty_alive(s):
    return s.ext.get("oh", 0) > 0


def _summon(s, n):
    """OstyCmd.Summon."""
    n = int(n)
    if n <= 0:
        return
    x = s.ext
    x["nb"] = True
    if x.get("oh", 0) > 0:
        x["om"] = x.get("om", 0) + n
        x["oh"] = x["oh"] + n
    else:
        x["om"] = x["oh"] = n


def _osty_lose(s, n):
    """Osty loses n HP (an attack or a Kill). Necro Mastery: ALL enemies lose that much HP as well."""
    x = s.ext
    hp = x.get("oh", 0)
    lost = min(hp, n)
    if lost <= 0:
        return 0
    x["oh"] = hp - lost
    nm = s.pw.get("NecroMastery", 0)
    if nm:
        for e in s.alive():
            _hp_loss(s, e, lost * nm)
    return lost


def _osty_kill(s):
    _osty_lose(s, s.ext.get("oh", 0))


def _hp_loss(s, e, n):
    """Unblockable HP loss on an enemy (Capture Spirit, Haunt, Necro Mastery)."""
    if e is None or e.hp <= 0 or n <= 0:
        return
    b, e.block = e.block, 0
    s.hit(e, int(n))
    e.block = b


def _vuln_mult(s, e):
    m = 1.75 if "PaperPhrog" in s.rh else 1.5
    if _ex(e, "debil"):                      # Debilitate: Vulnerable is twice as effective
        m = 1 + 2 * (m - 1)
    return m


def _osty_attack(s, targets, base, hits=1):
    """Osty attacks (FromOsty): base + Calcify, x Vulnerable; not your Strength/Weak. Returns False if he is dead."""
    x = s.ext
    if x.get("oh", 0) <= 0:
        return False
    calc = s.pw.get("Calcify", 0)
    for e in targets:
        for _ in range(int(hits)):
            if e is None or e.hp <= 0:
                break
            d = (base + calc) * s.atk_mult
            if e.vuln:
                d *= _vuln_mult(s, e)
            s.hit(e, int(d))
            se = _ex(e, "sicem")
            if se:                           # Sic 'Em: whenever Osty hits this enemy this turn, Summon
                _summon(s, se)
    x["oa"] = x.get("oa", 0) + 1
    if x.get("ds", {}).get("flatten"):       # Flatten costs 0 once Osty has attacked this turn
        for pile in (s.hand, s.draw, s.disc):
            for c in pile:
                if c.t["cls"] == "Flatten":
                    s.free.add(c.uid)
    return True


def _sleight(s, e, n=1):
    """Sleight of Flesh: whenever you apply a debuff to an enemy it takes damage (Unpowered, blockable)."""
    sl = s.pw.get("SleightOfFlesh", 0)
    if sl and e is not None:
        for _ in range(n):
            if e.hp > 0:
                s.raw(e, sl)


def _doom(s, e, n):
    """PowerCmd.Apply<DoomPower> from you (Shroud: gain Block; Sleight of Flesh: damage)."""
    n = int(n)
    if e is None or e.hp <= 0 or n <= 0:
        return
    x = s.ext
    x["nb"] = True
    _setx(e, "doom", _ex(e, "doom") + n)
    x["dt"] = True                           # Death's Door: Doom was applied this turn
    sh = s.pw.get("Shroud", 0)
    if sh:
        s.gain_block(sh, powered=False)
    _sleight(s, e)


def _doom_kill(s, e):
    """DoomPower.DoomKill: the enemy just dies (counted like a kill for the bot)."""
    if e.hp > 0:
        s.dealt += e.hp
        e.hp = 0
        s.kills += 1


def _doom_tgt(s):
    """Where Doom does the most: the enemy closest to being Doomed."""
    a = s.alive()
    return min(a, key=lambda e: (e.hp - _ex(e, "doom"), e.hp)) if a else None


def _souls(s, n, pile="draw", upg=False):
    t = S.tmpl(SOUL, upg)
    s.ext["sc"] = s.ext.get("sc", 0) + int(n)          # Souls made this turn (for the bot)
    for _ in range(int(n)):
        c = s.new(t)
        if pile == "draw":
            s.draw.insert(s.rng.randrange(len(s.draw) + 1), c)
        elif pile == "discard":
            s.disc.append(c)
        elif len(s.hand) < S.HAND_MAX:
            s.hand.append(c)
        else:
            s.disc.append(c)


_MOD = {}


def _variant(t, key, fn):
    """Cached modified copy of a card template (Ethereal / Retain / Replay added to one card)."""
    k = (id(t), key)
    r = _MOD.get(k)
    if r is None:
        r = _MOD[k] = (t, fn(t))             # keeps t alive so its id stays unique
    return r[1]


def _retemplate(s, c, t2):
    """Give one card in hand a new template without touching the shared Card object (lookahead copies share it)."""
    for i, d in enumerate(s.hand):
        if d is c:
            s.hand[i] = S.Card(c.uid, t2)
            return


def _worst(cards, s):
    """The card you'd least like to keep (Statuses/Curses first, then basic cards, then low value)."""
    return min(cards, key=lambda d: (S._junk(s, d), not d.t["cls"].startswith(("Strike", "Defend")),
                                     S._sv(s, d.t)))


def _best(cards, s):
    return max(cards, key=lambda d: (d.t["type"] not in ("Status", "Curse"), S._sv(s, d.t)))


# ---------------------------------------------------------------- cards
def _summon_card(s, c, t, x, z):
    _summon(s, _v(t, "Summon"))


def _pull_aggro(s, c, t, x, z):
    _summon(s, _v(t, "Summon"))
    s.gain_block(_v(t, "Block"))


def _spur(s, c, t, x, z):
    _summon(s, _v(t, "Summon"))
    xs = s.ext
    if xs.get("oh", 0) > 0:
        xs["oh"] = min(xs["om"], xs["oh"] + _v(t, "Heal"))


def _invoke(s, c, t, x, z):
    s.ext["sn"] = s.ext.get("sn", 0) + _v(t, "Summon")      # SummonNextTurnPower
    s.ext["nb"] = True
    s.nextE += _v(t, "Energy")


def _dirge(s, c, t, x, z):
    for _ in range(x):
        _summon(s, _v(t, "Summon"))
    _souls(s, x, "draw", t["upg"])


def _necro_mastery(s, c, t, x, z):
    _summon(s, _v(t, "Summon"))
    s.pw["NecroMastery"] = s.pw.get("NecroMastery", 0) + 1


def _cleanse(s, c, t, x, z):
    _summon(s, _v(t, "Summon"))
    if s.draw:
        w = _worst(s.draw, s)
        s.draw.remove(w)
        s.exhaust(w)


def _unleash(s, c, t, x, z):
    _osty_attack(s, [s.target()], _v(t, "CalculationBase") + s.ext.get("oh", 0))


def _protector(s, c, t, x, z):
    _osty_attack(s, [s.target()], _v(t, "CalculationBase") + s.ext.get("om", 0))


def _osty_hit(s, c, t, x, z):              # Poke, Flatten
    _osty_attack(s, [s.target()], _v(t, "OstyDamage"))


def _snap(s, c, t, x, z):
    _osty_attack(s, [s.target()], _v(t, "OstyDamage"))
    cands = [h for h in S._hand_cards(s) if "Retain" not in h.t["kw"] and h.t["cost"] is not None]
    if cands:
        late = [h for h in cands if (s.cost_of(h) or 0) > s.energy]
        pick = max(late or cands, key=lambda h: S._sv(s, h.t))
        _retemplate(s, pick, _variant(pick.t, "retain", lambda u: dict(u, kw=u["kw"] | {"Retain"})))


def _fetch(s, c, t, x, z):
    if _osty_attack(s, [s.target()], _v(t, "OstyDamage")):
        played = s.ext.get("fp", frozenset())
        if c.uid not in played:              # first time this card is played this turn
            s.ext["fp"] = played | {c.uid}
            s.draw_n(_v(t, "Cards", 1))


def _rattle(s, c, t, x, z):
    _osty_attack(s, [s.target()], _v(t, "OstyDamage"), 1 + s.ext.get("oa", 0))


def _sic_em(s, c, t, x, z):
    tg = s.target()
    _osty_attack(s, [tg], _v(t, "OstyDamage"))
    if tg is not None and tg.hp > 0:
        _setx(tg, "sicem", _ex(tg, "sicem") + _v(t, "SicEmPower", 3))
        _sleight(s, tg)


def _high_five(s, c, t, x, z):
    if _osty_attack(s, s.alive(), _v(t, "OstyDamage")):
        for e in s.alive():
            e.vuln += _v(t, "VulnerablePower", 2)


def _bone_shards(s, c, t, x, z):
    if _osty_attack(s, s.alive(), _v(t, "OstyDamage")):
        s.gain_block(_v(t, "Block"))
        _osty_kill(s)


def _squeeze(s, c, t, x, z):
    n = sum(1 for pile in (s.hand, s.draw, s.disc, s.exh) for d in pile
            if d.t["cls"] in OSTY_ATTACKS and d is not c)
    _osty_attack(s, [s.target()], _v(t, "CalculationBase") + _v(t, "ExtraDamage") * n)


def _sweeping_gaze(s, c, t, x, z):
    _osty_attack(s, [s.rand_enemy()], _v(t, "OstyDamage"))


def _sacrifice(s, c, t, x, z):
    if _osty_alive(s):
        blk = s.ext.get("om", 0) * 3
        _osty_kill(s)
        s.gain_block(blk)


def _blight_strike(s, c, t, x, z):
    tg = s.target()
    if tg is None:
        return
    before = tg.hp + tg.block
    s.attack(tg, _v(t, "Damage"), 1, z)
    _doom(s, tg, before - (max(0, tg.hp) + tg.block))       # Doom equal to the damage dealt (Block included)


def _negative_pulse(s, c, t, x, z):
    s.gain_block(_v(t, "Block"))
    for e in s.alive():
        _doom(s, e, _v(t, "DoomPower"))


def _scourge(s, c, t, x, z):
    _doom(s, _doom_tgt(s), _v(t, "DoomPower"))
    s.draw_n(_v(t, "Cards", 1))


def _deathbringer(s, c, t, x, z):
    for e in s.alive():
        _doom(s, e, _v(t, "DoomPower"))
    for e in s.alive():
        e.weak += _v(t, "WeakPower", 1)


def _end_of_days(s, c, t, x, z):
    for e in s.alive():
        _doom(s, e, _v(t, "DoomPower"))
    for e in s.alive():
        if _ex(e, "doom") >= e.hp:
            _doom_kill(s, e)


def _no_escape(s, c, t, x, z):
    a = s.alive()
    if not a:
        return
    thr = max(1, _v(t, "DoomThreshold", 10))
    gain = lambda e: _v(t, "CalculationBase") + _v(t, "CalculationExtra") * (_ex(e, "doom") // thr)
    tg = min(a, key=lambda e: (e.hp - _ex(e, "doom") - gain(e), e.hp))
    _doom(s, tg, gain(tg))


def _oblivion(s, c, t, x, z):
    tg = _doom_tgt(s)
    if tg is not None:
        _setx(tg, "obl", _ex(tg, "obl") + _v(t, "DoomPower"))
        s.ext["obl_skip"] = True             # not triggered by its own play
        s.ext["nb"] = True
        _sleight(s, tg)


def _times_up(s, c, t, x, z):
    a = s.alive()
    if a:
        tg = max(a, key=lambda e: (min(_ex(e, "doom"), e.hp + e.block), -e.hp))
        s.attack(tg, _ex(tg, "doom"), 1, z)


def _deaths_door(s, c, t, x, z):
    for _ in range(1 + (_v(t, "Repeat", 2) if s.ext.get("dt") else 0)):
        s.gain_block(_v(t, "Block"))


def _grave_warden(s, c, t, x, z):
    s.gain_block(_v(t, "Block"))
    _souls(s, _v(t, "Cards", 1))


def _reave(s, c, t, x, z):
    s.attack(s.target(), _v(t, "Damage"), 1, z)
    _souls(s, _v(t, "Cards", 1), "draw", t["upg"])


def _severance(s, c, t, x, z):
    s.attack(s.target(), _v(t, "Damage"), 1, z)
    _souls(s, 1, "draw")
    _souls(s, 1, "discard")
    _souls(s, 1, "hand")


def _capture_spirit(s, c, t, x, z):
    _hp_loss(s, s.target(), _v(t, "Damage"))
    _souls(s, _v(t, "Cards", 3))


def _glimpse(s, c, t, x, z):
    _souls(s, _v(t, "Cards", 3))


def _seance(s, c, t, x, z):
    for _ in range(_v(t, "Cards", 1)):
        cands = [d for d in s.draw if d.t["cls"] != "Soul"]
        if not cands:
            return
        w = _worst(cands, s)
        s.draw[s.draw.index(w)] = s.new(S.tmpl(SOUL))
        s.ext["sc"] = s.ext.get("sc", 0) + 1


def _soul_storm(s, c, t, x, z):
    n = sum(1 for d in s.exh if d.t["cls"] == "Soul")
    s.attack(s.target(), _v(t, "CalculationBase") + _v(t, "ExtraDamage") * n, 1, z)


def _drain_power(s, c, t, x, z):
    s.attack(s.target(), _v(t, "Damage"), 1, z)
    cards = S.gd()["cards"]
    up = [d for d in s.disc if not d.t["upg"] and d.uid not in s.upg and d.t["type"] not in ("Status", "Curse")
          and d.t["id"] in cards]
    for d in s.rng.sample(up, min(len(up), _v(t, "Cards", 2))):
        s.upg.add(d.uid)


def _graveblast(s, c, t, x, z):
    s.attack(s.target(), _v(t, "Damage"), 1, z)
    if s.disc and len(s.hand) < S.HAND_MAX:
        b = _best(s.disc, s)
        s.disc.remove(b)
        s.hand.append(b)


def _dredge(s, c, t, x, z):
    for _ in range(min(_v(t, "Cards", 3), S.HAND_MAX - len(s.hand))):
        pick = [d for d in s.disc if d.t["type"] not in ("Status", "Curse")]
        if not pick:
            break
        b = _best(pick, s)
        s.disc.remove(b)
        s.hand.append(b)


def _sculpting_strike(s, c, t, x, z):
    s.attack(s.target(), _v(t, "Damage"), 1, z)
    cands = [h for h in S._hand_cards(s) if "Ethereal" not in h.t["kw"]]
    if not cands:
        return
    junk = [h for h in cands if h.t["type"] in ("Status", "Curse")]
    if junk:                                 # Ethereal junk exhausts itself at the end of the turn
        pick = junk[0]
    else:
        now = [h for h in cands if h.t["cost"] is not None and (s.cost_of(h) or 0) <= s.energy]
        if s.ext.get("ds", {}).get("eth_syn") and now:
            pick = max(now, key=lambda h: S._sv(s, h.t))      # it gets played this turn: one more Ethereal play
        else:
            pick = min(now or cands, key=lambda h: S._sv(s, h.t))
    _retemplate(s, pick, _variant(pick.t, "eth", lambda u: dict(u, kw=u["kw"] | {"Ethereal"})))


def _eradicate(s, c, t, x, z):
    s.attack(s.target(), _v(t, "Damage"), x, z)


def _hang(s, c, t, x, z):
    a = s.alive()
    if not a:
        return
    tg = max(a, key=lambda e: (_ex(e, "hang"), -e.hp))
    h = _ex(tg, "hang")
    old = s.atk_mult
    if h:
        s.atk_mult = old * h                 # HangPower: damage from Hang cards x its amount
    s.attack(tg, _v(t, "Damage"), 1, z)
    s.atk_mult = old
    if tg.hp > 0:
        _setx(tg, "hang", h + max(2, h))
        _sleight(s, tg)


def _misery(s, c, t, x, z):
    tg = s.target()
    if tg is None:
        return
    temp = sum(n for e, n in s.shk if e is tg)
    deb = (tg.vuln, tg.weak, tg.poison, _ex(tg, "doom"), _ex(tg, "hang"), _ex(tg, "debil"), _ex(tg, "sicem"),
           _ex(tg, "obl"), min(0, tg.str + temp), temp)
    s.attack(tg, _v(t, "Damage"), 1, z)
    vu, we, po, do, ha, de, si, ob, st, tmp = deb
    for e in s.alive():
        if e is tg:
            continue
        e.vuln += vu
        e.weak += we
        n = 0
        if po:
            e.poison += po
            n += 1
        if do:
            _doom(s, e, do)
        for k, amt in (("hang", ha), ("debil", de), ("sicem", si), ("obl", ob)):
            if amt:
                _setx(e, k, _ex(e, k) + amt)
                n += 1
        if st:
            e.str += st
            n += 1
        if tmp:
            e.str -= tmp
            s.shk.append((e, tmp))
        _sleight(s, e, n)


def _neurosurge(s, c, t, x, z):
    s.energy += _v(t, "Energy", 3)
    s.draw_n(_v(t, "Cards", 2))
    s.pw["Neurosurge"] = s.pw.get("Neurosurge", 0) + _v(t, "NeurosurgePower", 3)
    s.ext["nb"] = True


def _shared_fate(s, c, t, x, z):
    s.str_ -= _v(t, "PlayerStrengthLoss", 2)
    tg = s.target()
    if tg is not None:
        tg.str -= _v(t, "EnemyStrengthLoss", 2)
        _sleight(s, tg)


def _scythe(s, c, t, x, z):
    key = ("scythe", c.uid)
    s.attack(s.target(), 13 + s.ga.get(key, 0), 1, z)      # TheScythe: 13 + every earlier play's increase
    s.ga[key] = s.ga.get(key, 0) + _v(t, "Increase", 5)


def _transfigure(s, c, t, x, z):
    cands = [h for h in S._hand_cards(s) if h.t["cost"] is not None and h.t["type"] in ("Attack", "Skill", "Power")]
    if not cands:
        return
    fits = [h for h in cands if (s.cost_of(h) or 0) + 1 <= s.energy or h.t["cost"] == "X"]
    pick = max(fits or cands, key=lambda h: S._sv(s, h.t) * (2 if h in fits else 1))
    if pick.t["cost"] != "X":
        s.cmod[pick.uid] = s.cmod.get(pick.uid, 0) + _v(t, "Energy", 1)
    _retemplate(s, pick, _variant(pick.t, "replay", lambda u: dict(u, replay=u.get("replay", 0) + 1)))


def _undeath(s, c, t, x, z):
    s.gain_block(_v(t, "Block"))
    s.disc.append(s.new(t))


def _borrowed_time(s, c, t, x, z):
    s.energy += _v(t, "Energy", 4)
    xs = s.ext
    xs["bt"] = xs.get("bt", 0) + _v(t, "ExtraCost", 1)
    xs["nb"] = True
    _bt_refresh(s, all_new=True)


def _debilitate(s, c, t, x, z):
    tg = s.target()
    s.attack(tg, _v(t, "Damage"), 1, z)
    if tg is not None and tg.hp > 0:
        _setx(tg, "debil", _ex(tg, "debil") + _v(t, "DebilitatePower", 2))
        s.ext["nb"] = True
        _sleight(s, tg)


def _death_march(s, c, t, x, z):
    s.attack(s.target(), _v(t, "CalculationBase") + _v(t, "ExtraDamage") * s.ext.get("nb_drawn", 0), 1, z)


def _enfeebling(s, c, t, x, z):
    tg = max(s.alive(), key=lambda e: (e.move() or {}).get("dmg", 0) * max(1, (e.move() or {}).get("hits", 1)),
             default=None)
    if tg is not None:
        n = _v(t, "StrengthLoss", 8)
        tg.str -= n
        s.shk.append((tg, n))                # TemporaryStrengthPower: back at the end of the enemy's turn


def _friendship(s, c, t, x, z):
    s.str_ -= _v(t, "StrengthPower", 2)
    e = _v(t, "Energy", 1)
    s.emax += e
    s.pw["Friendship"] = s.pw.get("Friendship", 0) + e


def _demesne(s, c, t, x, z):
    s.emax += 1
    s.pw["Demesne"] = s.pw.get("Demesne", 0) + _v(t, "Cards", 1)


def _pull_from_below(s, c, t, x, z):
    s.attack(s.target(), _v(t, "Damage"), s.ext.get("eth", 0), z)


def _putrefy(s, c, t, x, z):
    tg = s.target()
    if tg is not None:
        n = _v(t, "Power", 2)
        tg.weak += n
        tg.vuln += n


def _veilpiercer(s, c, t, x, z):
    s.attack(s.target(), _v(t, "Damage"), 1, z)
    s.ext["veil"] = s.ext.get("veil", 0) + 1
    s.ext["nb"] = True
    _veil_refresh(s)


def _eidolon(s, c, t, x, z):
    for d in [d for d in s.exh if "Ethereal" in d.t["kw"] and d.t["cost"] is not None]:
        if not s.alive():
            break
        if d not in s.exh:                   # an earlier auto-play moved it
            continue
        s.exh.remove(d)
        s.resolve(d, 0, True)
        (s.exh if "Exhaust" in d.t["kw"] else s.disc).append(d)
        _after_card(s, d.t, 0)


def _pw(name, var=None, default=1):
    def f(s, c, t, x, z):
        s.pw[name] = s.pw.get(name, 0) + (_v(t, var, default) if var else default)
        s.ext["nb"] = True
    return f


def _noop(s, c, t, x, z):
    pass


S.SPECIAL.update({
    # Osty
    "Bodyguard": _summon_card, "Afterlife": _summon_card, "Reanimate": _summon_card, "LegionOfBone": _summon_card,
    "PullAggro": _pull_aggro, "Spur": _spur, "Invoke": _invoke, "Dirge": _dirge, "NecroMastery": _necro_mastery,
    "Cleanse": _cleanse, "Unleash": _unleash, "Protector": _protector, "Poke": _osty_hit, "Flatten": _osty_hit,
    "RightHandHand": _osty_hit, "Snap": _snap, "Fetch": _fetch, "Rattle": _rattle, "SicEm": _sic_em,
    "HighFive": _high_five, "BoneShards": _bone_shards, "Squeeze": _squeeze, "SweepingGaze": _sweeping_gaze,
    "Sacrifice": _sacrifice, "Calcify": _pw("Calcify", "CalcifyPower", 4),
    # Doom
    "BlightStrike": _blight_strike, "NegativePulse": _negative_pulse, "Scourge": _scourge,
    "Deathbringer": _deathbringer, "EndOfDays": _end_of_days, "NoEscape": _no_escape, "Oblivion": _oblivion,
    "TimesUp": _times_up, "DeathsDoor": _deaths_door, "Countdown": _pw("Countdown", "CountdownPower", 6),
    "ReaperForm": _pw("ReaperForm"), "Shroud": _pw("Shroud", "Block", 3),
    # Souls
    "GraveWarden": _grave_warden, "Reave": _reave, "Severance": _severance, "CaptureSpirit": _capture_spirit,
    "GlimpseBeyond": _glimpse, "Seance": _seance, "SoulStorm": _soul_storm,
    "DevourLife": _pw("DevourLife", "DevourLifePower", 1), "Haunt": _pw("Haunt", "HpLoss", 7),
    # the rest
    "DrainPower": _drain_power, "Graveblast": _graveblast, "Dredge": _dredge, "SculptingStrike": _sculpting_strike,
    "Eradicate": _eradicate, "Hang": _hang, "Misery": _misery, "Neurosurge": _neurosurge,
    "SharedFate": _shared_fate, "TheScythe": _scythe, "Transfigure": _transfigure, "Undeath": _undeath,
    "BorrowedTime": _borrowed_time, "Debilitate": _debilitate, "DeathMarch": _death_march,
    "EnfeeblingTouch": _enfeebling, "Friendship": _friendship, "Demesne": _demesne,
    "PullFromBelow": _pull_from_below, "Putrefy": _putrefy, "Veilpiercer": _veilpiercer, "Eidolon": _eidolon,
    "BansheesCry": lambda s, c, t, x, z: s.generic(c, t, z),      # its cost drop is in _after_card
    "Melancholy": lambda s, c, t, x, z: s.generic(c, t, z),       # its cost drop is in _melancholy
    "CallOfTheVoid": _pw("CallOfTheVoid", "Cards", 1), "SentryMode": _pw("SentryMode", "SentryModePower", 1),
    "DanseMacabre": _pw("DanseMacabre", "DanseMacabrePower", 4), "Lethality": _pw("Lethality", "LethalityPower", 50),
    "Pagestorm": _pw("Pagestorm", "Cards", 1), "SleightOfFlesh": _pw("SleightOfFlesh", "SleightOfFleshPower", 9),
    "SpiritOfAsh": _pw("SpiritOfAsh", "BlockOnExhaust", 4), "Cacophony": _pw("Cacophony", "Damage", 66),
    # no effect in a one-player fight: Soulbound / Underworld only act on other players; Forbidden Grimoire acts
    # after the fight (card removal)
    "Soulbound": _noop, "Underworld": _noop, "ForbiddenGrimoire": _noop,
})


# ---------------------------------------------------------------- card pools
_POOL = []


def _necro_pool():
    """Call of the Void: the character's unlocked non-Basic/Ancient cards (one-player: no multiplayer-only ones)."""
    if not _POOL:
        for k, c in S.gd()["cards"].items():
            if (c["pool"] == "necrobinder" and c["rarity"] in ("Common", "Uncommon", "Rare")
                    and c["class"] not in MULTI_ONLY and c["class"] not in NOT_GENERATED):
                _POOL.append(k)
    return _POOL


def _eth_template(cid):
    t = S.tmpl(cid)
    return t if "Ethereal" in t["kw"] else _variant(t, "eth", lambda u: dict(u, kw=u["kw"] | {"Ethereal"}))


# ---------------------------------------------------------------- per-turn cost effects
def _bt_refresh(s, all_new=False):
    """Borrowed Time: cards cost 1 more this turn (applied to cards as they reach your hand)."""
    x = s.ext
    bt = x.get("bt", 0)
    if not bt:
        return
    done = x.get("bt_u", frozenset())
    new = [h.uid for h in s.hand if h.uid not in done and "potion" not in h.t]
    if new:
        for u in new:
            s.cmod[u] = s.cmod.get(u, 0) + bt
        x["bt_u"] = done | set(new)


def _veil_refresh(s):
    """Veilpiercer: the next Ethereal card you play costs 0."""
    x = s.ext
    if not x.get("veil"):
        return
    mine = x.get("veil_u", frozenset())
    add = {h.uid for h in s.hand if "Ethereal" in h.t["kw"] and h.uid not in s.free}
    if add:
        s.free |= add
        x["veil_u"] = mine | add


def _melancholy(s):
    """Melancholy costs 1 less for every death in the fight."""
    x = s.ext
    d = s.kills - x.get("ks", 0)
    if d > 0:
        x["ks"] = s.kills
        if x.get("ds", {}).get("melancholy"):
            for pile in (s.hand, s.draw, s.disc):
                for c in pile:
                    if c.t["cls"] == "Melancholy":
                        s.cmod[c.uid] = s.cmod.get(c.uid, 0) - d


# ---------------------------------------------------------------- lifecycle hooks
def _densities(s):
    cards = [c.t for c in s.draw + s.hand if "potion" not in c.t]
    n = max(1, len(cards))
    cnt = lambda f: sum(1 for t in cards if f(t))
    per_turn = lambda k: min(2.0, 5.0 * k / n)
    gen = any(t["cls"] == "CallOfTheVoid" for t in cards)          # it can bring any of the cards below
    return {
        "osty_atk": per_turn(cnt(lambda t: t["cls"] in OSTY_ATTACKS)),
        "unleash": per_turn(cnt(lambda t: t["cls"] in ("Unleash",))),
        "maxhp": per_turn(cnt(lambda t: t["cls"] in ("Protector", "Sacrifice"))),
        "soul": per_turn(sum(SOUL_MAKERS.get(t["cls"], 0) for t in cards) + cnt(lambda t: t["cls"] == "Soul")),
        "eth": per_turn(cnt(lambda t: "Ethereal" in t["kw"])),
        "big": per_turn(cnt(lambda t: isinstance(t["cost"], int) and t["cost"] >= 2)),
        "doom": per_turn(cnt(lambda t: t["cls"] in DOOM_CARDS)),
        "debuff": per_turn(cnt(lambda t: t["cls"] in DOOM_CARDS or t["g"].get("weak") or t["g"].get("vuln"))),
        "atk": per_turn(cnt(lambda t: t["type"] == "Attack")),
        "eth_syn": gen or any(t["cls"] in ETH_SYNERGY for t in cards),
        "flatten": gen or any(t["cls"] == "Flatten" for t in cards),
        "melancholy": gen or any(t["cls"] == "Melancholy" for t in cards),
        "banshee": gen or any(t["cls"] == "BansheesCry" for t in cards),
        "rhh": gen or any(t["cls"] == "RightHandHand" for t in cards),
    }


@S.hook("combat_start")
def _combat_start(s):
    rh = s.rh
    unbound = "PhylacteryUnbound" in rh
    nb = unbound or "BoundPhylactery" in rh or any(
        c.t.get("pool") == "necrobinder" or c.t["cls"] in _MINE for c in s.draw + s.hand if "potion" not in c.t)
    if not nb:
        return
    x = s.ext
    x["nb"] = True
    x["ds"] = _densities(s)
    if unbound:
        _summon(s, S.rvar("PhylacteryUnbound", "StartOfCombat", 5))
    elif "BoundPhylactery" in rh:
        _summon(s, S.rvar("BoundPhylactery", "Summon", 1))


@S.hook("start_turn")
def _start_turn(s):
    x = s.ext
    if "nb" not in x:
        return
    if "ds" not in x:
        x["ds"] = _densities(s)
    # --- end of the enemies' turn: Doom kills, Debilitate ticks down, Sic 'Em ends, Debilitate's Weak bonus ends
    for e in s.en:
        if not e.x:
            continue
        if e.x.get("dstr"):
            e.str += e.x["dstr"]
            _setx(e, "dstr", 0)
        if e.hp > 0 and e.x.get("doom", 0) >= e.hp:
            _doom_kill(s, e)
        if e.x.get("debil"):
            _setx(e, "debil", e.x["debil"] - 1)
        if e.x.get("sicem"):
            _setx(e, "sicem", 0)
    # --- your turn starts
    x["oa"] = x["nb_drawn"] = x["atk_t"] = x["sc"] = x["sp"] = 0
    x["dt"] = False
    x["fp"] = frozenset()
    rh, p = s.rh, s.pw
    if "PhylacteryUnbound" in rh:
        _summon(s, S.rvar("PhylacteryUnbound", "StartOfTurn", 2))
    elif "BoundPhylactery" in rh and s.turn > 1:
        _summon(s, S.rvar("BoundPhylactery", "Summon", 1))
    if x.get("sn"):
        _summon(s, x["sn"])
        x["sn"] = 0
    if p.get("Neurosurge"):
        x["pdoom"] = x.get("pdoom", 0) + p["Neurosurge"]
    if p.get("Countdown"):
        _doom(s, s.rand_enemy(), p["Countdown"])
    for _ in range(p.get("SentryMode", 0)):
        if len(s.hand) < S.HAND_MAX:
            s.hand.append(s.new(S.tmpl("CARD.SWEEPING_GAZE")))
    for _ in range(p.get("CallOfTheVoid", 0)):
        pool = _necro_pool()
        if pool and len(s.hand) < S.HAND_MAX:
            c = s.new(_eth_template(s.rng.choice(pool)))
            s.hand.append(c)
            if c.t["cls"] == "BansheesCry" and x.get("eth"):          # counts the Ethereal cards played so far
                s.cmod[c.uid] = s.cmod.get(c.uid, 0) - 2 * x["eth"]
    if p.get("Demesne"):
        x["nb_hd"] = True                       # part of the hand draw (Death March doesn't count it)
        s.draw_n(p["Demesne"])
        x["nb_hd"] = False
    _melancholy(s)
    _veil_refresh(s)


@S.hook("end_turn")
def _end_turn(s):
    x = s.ext
    if "nb" not in x:
        return
    if x.get("bt"):                          # Borrowed Time ends with your turn
        for u in x.get("bt_u", ()):
            s.cmod[u] = s.cmod.get(u, 0) - x["bt"]
        x["bt"] = 0
        x["bt_u"] = frozenset()
    for e in s.en:                           # Oblivion lasts for your turn
        if _ex(e, "obl"):
            _setx(e, "obl", 0)


@S.hook("enemy_turn")
def _enemy_turn(s):
    x = s.ext
    if "nb" not in x:
        return
    pd = x.get("pdoom", 0)
    if pd and 0 < s.hp <= pd:                # your Doom (Neurosurge) kills you at the end of your turn (a Kill: no
        s.hp = 0                             # damage reduction applies; Lizard Tail still saves you)
        if s.lizard:
            s.lizard = False
            s.hp = s.maxhp // 2
    k = 0.6 if "PaperKrane" in s.rh else 0.75
    for e in s.alive():                      # Debilitate: a Weak enemy's attacks are weakened twice as much
        if e.weak and _ex(e, "debil"):
            mv = e.move()
            if mv and mv["dmg"]:
                base = mv["dmg"] + e.str
                k2 = max(0.0, k - (1 - k))   # Weak x0.75 becomes x0.5: shown to the core's x0.75 as less Strength
                delta = int(round(base - base * k2 / k))
                if delta > 0:
                    e.str -= delta
                    _setx(e, "dstr", delta)


@S.hook("incoming_attack")
def _incoming_attack(s, d):
    """DieForYouPower: attack damage past your Block hits Osty first; the rest carries over to you."""
    if s.ext.get("oh", 0) <= 0:
        return d
    return d - _osty_lose(s, d)


@S.hook("draw")
def _on_draw(s, c):
    x = s.ext
    if "nb" not in x:
        return
    if s.in_turn and not x.get("nb_hd"):
        x["nb_drawn"] = x.get("nb_drawn", 0) + 1   # Death March: cards drawn during your turn (not the hand draw)
    p = s.pw
    if p:
        if p.get("Cacophony"):
            n = x.get("cd", 0) + 1
            x["cd"] = n
            if n % 33 == 0:
                s.raw(s.rand_enemy(), p["Cacophony"])
        if p.get("Pagestorm") and "Ethereal" in c.t["kw"]:
            s.draw_n(p["Pagestorm"])
    if x.get("bt"):
        _bt_refresh(s)
    if x.get("veil"):
        _veil_refresh(s)


@S.hook("before_play")
def _before_play(s, c):
    x = s.ext
    if "nb" not in x:
        return 0
    p = s.pw
    if p.get("ReaperForm") or p.get("SleightOfFlesh"):
        x["nb_snap"] = tuple((e.hp + e.block, e.vuln, e.weak) for e in s.en)
    if c.t["type"] == "Attack":
        n = x.get("atk_t", 0)
        x["atk_t"] = n + 1
        if n == 0 and p.get("Lethality"):    # the first Attack each turn deals more damage
            s.atk_mult *= 1 + p["Lethality"] / 100
    return 0


@S.hook("attack_hit")
def _attack_hit(s, e, unblocked):
    if e.x and e.x.get("debil") and e.vuln and e.hp > 0:      # Debilitate doubles Vulnerable's bonus
        m = 1.75 if "PaperPhrog" in s.rh else 1.5
        s.raw(e, unblocked * ((1 + 2 * (m - 1)) / m - 1))


def _after_card(s, t, cost):
    """Effects that react to a card being played (also used for Eidolon's auto-plays)."""
    x = s.ext
    p = s.pw
    snap = x.get("nb_snap")
    if snap is not None:
        x["nb_snap"] = None
        if len(snap) == len(s.en):
            rf, sl = p.get("ReaperForm", 0), p.get("SleightOfFlesh", 0)
            for e, (hb, vu, we) in zip(s.en, snap):
                if e.hp <= 0:
                    continue
                if rf and t["type"] == "Attack":            # Reaper Form: Doom equal to the attack damage
                    dmg = hb - (e.hp + e.block)
                    if dmg > 0:
                        _doom(s, e, dmg * rf)
                if sl:                                       # Sleight of Flesh on newly applied Weak/Vulnerable
                    _sleight(s, e, (e.vuln > vu) + (e.weak > we))
    if t["cls"] == "Soul":
        x["sp"] = x.get("sp", 0) + 1
        if p.get("DevourLife"):
            _summon(s, p["DevourLife"])
        if p.get("Haunt"):
            _hp_loss(s, s.rand_enemy(), p["Haunt"])
    if x.get("obl_skip"):
        x["obl_skip"] = False
    else:
        for e in s.alive():
            ob = _ex(e, "obl")
            if ob:
                _doom(s, e, ob)
    if "Ethereal" in t["kw"]:
        x["eth"] = x.get("eth", 0) + 1
        if p.get("SpiritOfAsh"):
            s.gain_block(p["SpiritOfAsh"], powered=False)
        if x.get("veil"):
            x["veil"] -= 1
            if not x["veil"]:
                s.free -= x.get("veil_u", frozenset())
                x["veil_u"] = frozenset()
        if x.get("ds", {}).get("banshee"):
            for pile in (s.hand, s.draw, s.disc, s.exh):
                for c in pile:
                    if c.t["cls"] == "BansheesCry":
                        s.cmod[c.uid] = s.cmod.get(c.uid, 0) - 2
    if isinstance(cost, int) and cost >= 2 and t["cost"] != "X":
        if p.get("DanseMacabre"):
            s.gain_block(p["DanseMacabre"], powered=False)
        if x.get("ds", {}).get("rhh"):       # Right Hand Hand comes back from the Discard Pile
            for c in [c for c in s.disc if c.t["cls"] == "RightHandHand"]:
                if len(s.hand) < S.HAND_MAX:
                    s.disc.remove(c)
                    s.hand.append(c)


@S.hook("after_play")
def _after_play(s, t, cost):
    x = s.ext
    if "nb" not in x:
        return
    _after_card(s, t, cost)
    _melancholy(s)
    if x.get("bt"):
        _bt_refresh(s)
    if x.get("veil"):
        _veil_refresh(s)


# ---------------------------------------------------------------- the bot's view
@S.hook("value")
def _value(s):
    x = s.ext
    if "nb" not in x:
        return 0.0
    a = s.alive()
    if not a:
        return 0.0
    ds = x.get("ds") or {}
    T = s.t_rem()
    fut = min(1.0, max(0.25, (T - 1) / 2))  # how much of what is left matters later
    v = 0.0
    oh = x.get("oh", 0)
    if oh > 0:
        burn = sum(c.t.get("burn", 0) for c in s.hand)
        absorb = min(max(0, s.incoming() + burn - s.blk), oh)
        v += S.W_BLOCK * 0.92 * absorb      # Osty takes these hits instead of you
        nm = s.pw.get("NecroMastery", 0)
        if nm:
            v += 0.9 * absorb * nm * len(a)
        v += (oh - absorb) * (0.9 + 0.5 * ds.get("unleash", 0)) * fut
        v += 0.25 * x.get("om", 0) * ds.get("maxhp", 0) * fut
    elif ds.get("osty_atk"):
        v -= 2.0 * ds["osty_atk"] * fut     # Osty attacks fizzle while he is dead
    v += 0.9 * x.get("sn", 0)
    for e in a:
        d = _ex(e, "doom")
        if d:
            v += (0.95 * e.hp + S.W_KILL * 0.85) if d >= e.hp else 0.85 * d
    pd = x.get("pdoom", 0)
    if pd:
        v -= 300.0 if s.hp <= pd else 0.3 * pd
    p = s.pw
    if p:
        n = len(a)
        k = T * S.W_POW
        v += k * (p.get("Calcify", 0) * 0.8 * ds.get("osty_atk", 0)
                  + p.get("Countdown", 0) * 0.75
                  + p.get("DanseMacabre", 0) * 0.5 * ds.get("big", 0)
                  + p.get("DevourLife", 0) * 0.8 * ds.get("soul", 0)
                  + p.get("Haunt", 0) * 0.9 * ds.get("soul", 0)
                  + p.get("NecroMastery", 0) * 1.5 * n
                  + p.get("ReaperForm", 0) * 0.8 * 6 * ds.get("atk", 0)
                  + p.get("SleightOfFlesh", 0) * 0.6 * ds.get("debuff", 0)
                  + p.get("SpiritOfAsh", 0) * 0.6 * (ds.get("eth", 0) + p.get("CallOfTheVoid", 0))
                  + p.get("Shroud", 0) * 0.6 * ds.get("doom", 0)
                  + p.get("SentryMode", 0) * 7.0
                  + p.get("CallOfTheVoid", 0) * 3.5
                  + p.get("Demesne", 0) * (1.5 + 2.5)          # a card and an Energy every turn
                  + p.get("Friendship", 0) * 3.5
                  + p.get("Lethality", 0) / 100 * 8
                  + p.get("Pagestorm", 0) * 1.5 * (ds.get("eth", 0) + p.get("CallOfTheVoid", 0))
                  + p.get("Cacophony", 0) / 33 * 5 * 0.5)
        v -= p.get("Neurosurge", 0) * 0.25 * T
    if x.get("veil"):
        v += 2.0 * x["veil"]
    for e in a:
        if e.x:
            ob = e.x.get("obl", 0)
            if ob:
                v += 0.85 * ob * min(3, len(s.hand))          # Oblivion: Doom per card still to play this turn
    sc = x.get("sc", 0)
    if sc:                                   # Souls made this turn: free draws later (worth little on their own when
        p = s.pw                             # Energy is the limit), more with Haunt / Devour Life
        v += sc * fut * (0.5 + 0.8 * p.get("Haunt", 0) + 0.9 * p.get("DevourLife", 0))
    v += 0.6 * x.get("sp", 0)                # Souls played this turn: they leave the deck (Exhaust)
    for c in s.hand:
        t = c.t
        if t["cls"] == "Soul":               # a Soul in hand should be played (draw, then it Exhausts) - not
            v -= 2.0                         # discarded to clog the deck
        elif t.get("replay") and "potion" not in t:     # Replay (Transfigure): its effect once more when played
            v += 0.7 * t["replay"] * S._sv(s, t)
    return v


_MINE = {k for k, f in S.SPECIAL.items() if f.__module__ == __name__} | {
    "BansheesCry", "Melancholy", "Soulbound", "Underworld", "ForbiddenGrimoire"}
