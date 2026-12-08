"""Route STRATEGY: the best move from every room, at every HP - not just one fixed path.

The map is random (fights, ? rooms), so a shortest-path search like A* (which assumes you know what each step
costs) is the wrong tool. This solves it exactly for the model instead, by expectimax / backward induction:

  1. Your deck plays each ACTUAL upcoming fight (your save pre-rolls them: hallway fights in order, elites in
     order, the boss) a few hundred times with the combat bot -> a distribution of HP lost (and healed) for each.
  2. Working back from the boss, every room x hallway fights done x elites done x HP gets a value:
         P(win)  = chance to beat the act boss from there, playing the best strategy
         Q       = future value collected on the way (relics, card rewards, upgrades, shops), counted only
                   in runs that go on to beat the boss
     and the best decision there: which room to go to next, and Heal or Smith at rest sites - per HP.
  3. The strategy is played forward thousands of times to get the route you'll most likely take, how often
     each room is visited, and the HP thresholds where the best choice flips ("if HP < 38 go to the rest site").

Model limits (said in the report): potions are counted for the boss fight only; card rewards/relics picked up on
the way are a value bonus, not a stronger deck in later fights (the Monte Carlo route simulation covers that);
events are a small fixed bonus; ? room odds are your save's current ones.
"""
import random
import time
from collections import Counter, defaultdict


import sts_analysis as A
import sts_routes as RT
import sts_save_reader as R
import sts_sim as S

N_FIGHTS = 160          # fights per upcoming encounter
MAX_NORMALS, MAX_ELITES = 8, 4

# Future value of things picked up on the way, in "boss wins" (a relic ~ +6% chance of winning later acts, ...)
REWARD = {"card": 0.012, "elite": 0.06, "treasure": 0.05, "smith": 0.02, "event": 0.012, "shop": 0.015,
          "shop_removal": 0.025, "hp_after_boss": 0.10,
          "sword": 0.08}          # Sword of Stone -> Jade: +3 Strength every combat for the rest of the run


def _fight_job(args):
    """(deck, monsters, kind, relics, potions, maxhp, energy, slots, seeds, beam) -> [(damage taken, healed)]"""
    deck, monsters, kind, relics, potions, maxhp, energy, slots, seeds, beam = args
    if beam is not None:
        S.BOT_BEAM = beam
    S._init_pools()
    ts = S.deck_templates(deck)
    out = []
    for sd in seeds:
        rng = random.Random(sd)
        cb = S.Combat(ts, monsters, rng, maxhp, maxhp, energy, slots, tuple(relics), kind, potions=potions)
        won = cb.run()
        if not won:
            out.append((10 ** 6, 0))
            continue
        rc = cb.rh
        heal = cb.healed + sum(v for k, v in S.END_HEAL.items() if k in rc)
        out.append((maxhp - cb.hp, heal))
    return out


def _relic_has(ctx, rid):
    return rid in ctx["relics"]


def solve(save, log=print, n=None, rollouts=3000, rest_here=None):
    """rest_here (from the in-game mod, standing at a rest site): {"heal": HP that Rest heals, "options": [ids],
    "extra": {option id: HP-equivalent of an option the planner doesn't model, on the same scale as Smith}}. Adds
    res["here"]: each option's chance to beat the boss and value, if you take it now and play on well."""
    import numpy as np            # here, not at the top: _fight_job also runs in PyPy workers, which have no numpy
    t0 = time.time()
    n = n or A.scaled(N_FIGHTS)
    ctx = RT.build_context(save)
    m = R.parse_map(save)
    if not m:
        return None
    nodes = m["nodes"]
    cur, nxt = R.current_and_next(m)
    first = [k for k in nxt if k in nodes] or [k for k in m["start_children"] if k in nodes]
    if not first:
        return None
    M = int(ctx["maxhp"])
    H = np.arange(M + 1)
    hp0 = int(min(M, ctx["hp"]))
    beam = A.current_beam()
    normals = ctx["normals"][:MAX_NORMALS] or ctx["normals"]
    elites = ctx["elites"][:MAX_ELITES] or ctx["elites"]

    # ---- relics that change the map, rest sites, shops and rewards (counters come from your save) ----
    props = ctx.get("props") or {}
    has = lambda rid: _relic_has(ctx, rid)
    # Fur Coat: the marked rooms of this act fight the same encounters with every enemy at 1 HP
    fur = {k for k in (ctx.get("fur") or ()) if k in nodes and nodes[k]["type"] in ("monster", "elite")}
    # Sword of Stone: becomes Sword of Jade (+3 Strength every combat) after 5 elites. The planner tracks the elites
    # each route clears, so fights after the 5th (the boss too) are played with Jade - a route can aim for it.
    sword_need = 5 - int((props.get("RELIC.SWORD_OF_STONE") or {}).get("ElitesDefeated") or 0) if has("RELIC.SWORD_OF_STONE") else 99
    elites_on_map = sum(1 for k in nodes if nodes[k]["type"] == "elite")
    jade_possible = 0 < sword_need <= min(elites_on_map, MAX_ELITES)
    jade_relics = tuple("RELIC.SWORD_OF_JADE" if r == "RELIC.SWORD_OF_STONE" else r for r in ctx["relics"])
    # Winged Boots: go to ANY room of the next row, 3 times (uses left are a planner state, like HP)
    boots0 = max(0, 3 - int((props.get("RELIC.WINGED_BOOTS") or {}).get("TimesUsed") or 0)) if has("RELIC.WINGED_BOOTS") else 0
    row_nodes = defaultdict(list)
    for k in nodes:
        row_nodes[k[0]].append(k)

    # ---- 1. HP-loss distributions for each real upcoming fight ----
    usable = [x for x in ctx["potions"] if RT._modelled(x)]
    specs = [("normal", i, mons, (), ctx["relics"]) for i, mons in enumerate(normals)] + \
            [("elite", i, mons, (), ctx["relics"]) for i, mons in enumerate(elites)] + \
            [("boss", i, mons, tuple(usable) if i == 0 else (), ctx["relics"]) for i, mons in enumerate(ctx["bosses"])]
    if fur:                       # one chunk is plenty for 1-HP enemies
        specs += [("normal_fur", i, RT.one_hp(mons), (), ctx["relics"]) for i, mons in enumerate(normals)]
        if any(nodes[k]["type"] == "elite" for k in fur):
            specs += [("elite_fur", i, RT.one_hp(mons), (), ctx["relics"]) for i, mons in enumerate(elites)]
    if jade_possible:             # the same fights once the Sword has turned to Jade (fewer fights: a 2nd opinion)
        specs += [("normal_jade", i, mons, (), jade_relics) for i, mons in enumerate(normals)]
        specs += [("elite_jade", i, mons, (), jade_relics) for i, mons in enumerate(elites)]
        specs += [("boss_jade", i, mons, tuple(usable) if i == 0 else (), jade_relics) for i, mons in enumerate(ctx["bosses"])]
    chunk = 40
    jobs, keys = [], []
    for kind, i, mons, pots, rel in specs:
        for c0 in range(0, chunk if kind.endswith("_fur") else max(chunk, n // 2) if "_jade" in kind and kind != "boss_jade" else n, chunk):
            seeds = list(range(7000 + c0, 7000 + min(n, c0 + chunk)))
            jobs.append((ctx["deck"], mons, kind.split("_")[0], rel, list(pots),
                         M, ctx["energy"], ctx["slots"], seeds, beam))
            keys.append((kind, i))
    with A.Runner(log) as run:
        outs = run.map(jobs, "Strategy: simulating your upcoming fights", fn=_fight_job)
    samples = defaultdict(list)
    for k, o in zip(keys, outs):
        samples[k] += o
    dist = {k: (np.array([x[0] for x in v], float), np.array([x[1] for x in v], float)) for k, v in samples.items()}
    log(f"Strategy: {len(jobs) * chunk} fights simulated in {time.time() - t0:.0f}s; solving the map…")

    def fight(V, key):
        """Expected value vector before a fight, given the value vector V after it (index = HP)."""
        raw, heal = dist[key]
        new = np.clip(H[:, None] - raw[None, :] + heal[None, :], 0, M).astype(int)
        alive = H[:, None] > raw[None, :]
        return np.where(alive, V[new], 0.0).mean(axis=1)

    nN, nE = len(normals), len(elites)
    stone = has("RELIC.STONE_HUMIDIFIER")                 # Rest also raises max HP by 5 (counted as 5 more HP)
    rest_heal = int(M * 0.3) + (15 if has("RELIC.REGAL_PILLOW") else 0) + (5 if stone else 0)
    feather = 3 * (len(ctx["deck"]) // 5) if has("RELIC.ETERNAL_FEATHER") else 0   # on entering a rest site
    # Venerable Tea Set (+2) / its fake (+1): energy at the start of the next combat after a rest site ~ 2 HP each
    tea_hp = 2 * (2 * has("RELIC.VENERABLE_TEA_SET") + has("RELIC.FAKE_VENERABLE_TEA_SET"))
    tent = has("RELIC.MINIATURE_TENT")
    # Book of Five Rings: every 5th card added heals 20 -> ~0.7 cards per reward taken = ~3 HP per card reward
    card_heal = 3 if has("RELIC.BOOK_OF_FIVE_RINGS") else 0
    shovel = has("RELIC.SHOVEL")
    girya = has("RELIC.GIRYA") and int((props.get("RELIC.GIRYA") or {}).get("TimesLifted") or 0) < 3
    cleaver = has("RELIC.MEAT_CLEAVER")
    candle = "RELIC.PUMPKIN_CANDLE" in props        # you own it (lit or burnt out): Kindle is on offer at rest sites
    dream = has("RELIC.DREAM_CATCHER")
    mailbox = has("RELIC.TINY_MAILBOX") and not has("RELIC.SOZU")      # Sozu: no potions, so the mailbox is empty
    shop_heal = 15 if has("RELIC.MEAL_TICKET") else 0
    q_heal = 5 if has("RELIC.PLANISPHERE") else 0
    juzu = has("RELIC.JUZU_BRACELET")
    cheese = 1 if has("RELIC.CHOSEN_CHEESE") else 0       # +1 max HP after every combat
    card_r = REWARD["card"] * (2 if has("RELIC.PRAYER_WHEEL") else 1)
    normal_r = card_r + (REWARD["smith"] * 0.6 / 3 if has("RELIC.FISHING_ROD") else 0)   # Fishing Rod: an upgrade / 3 fights
    elite_r = REWARD["elite"] + card_r + (REWARD["treasure"] if has("RELIC.BLACK_STAR") else 0) \
        + (1.5 * REWARD["card"] if has("RELIC.WHITE_STAR") else 0) + (4 * REWARD["smith"] * 0.6 if has("RELIC.WAR_HAMMER") else 0)
    gold = ctx["gold"]
    shop_r = REWARD["shop"] + (REWARD["shop_removal"] if gold >= (100 if ctx["asc"] >= 6 else 75) else 0)
    if has("RELIC.LORDS_PARASOL"):                         # everything the merchant sells, free
        shop_r = 3 * REWARD["treasure"] + 3 * REWARD["card"] + REWARD["shop_removal"]
    else:
        shop_r *= (1.6 if has("RELIC.MEMBERSHIP_CARD") else 1.0) * (1.25 if has("RELIC.THE_COURIER") else 1.0)
    if has("RELIC.MAW_BANK") and not (props.get("RELIC.MAW_BANK") or {}).get("HasItemBeenBought"):
        shop_r *= 0.6                                      # buying anything ends the bank's 12 gold a floor
    treasure_r = REWARD["treasure"]
    if has("RELIC.SILVER_CRUCIBLE") and int((props.get("RELIC.SILVER_CRUCIBLE") or {}).get("TreasureRoomsEntered") or 0) == 0:
        treasure_r = 0.0                                   # the first chest you open is empty
    u = ctx["uodds"]
    pu = {"monster": 0 if juzu else u["monster"], "treasure": u["treasure"], "shop": u["shop"]}
    pu["event"] = max(0.0, 1 - sum(pu.values()))

    def shift(V, d):
        return V[np.clip(H + d, 0, M)]

    def jade(ei):
        return jade_possible and ei >= sword_need

    # ---- boss: value of arriving at the boss with each HP (with or without Sword of Jade by then) ----
    def boss_vectors(j):
        Pw = np.ones(M + 1)
        Qw = REWARD["hp_after_boss"] * H / M + (2 * REWARD["treasure"] if has("RELIC.LAVA_ROCK") and ctx["act"] == 0 else 0)
        R_ = np.ones(M + 1)
        for i in reversed(range(len(ctx["bosses"]))):
            key = ("boss_jade" if j else "boss", i)
            Pw, Qw = fight(Pw, key), fight(Qw, key)
        Pw[0] = Qw[0] = 0.0
        return Pw, Qw, R_

    BOSS = {False: boss_vectors(False)}
    if jade_possible:
        BOSS[True] = boss_vectors(True)
    # an upgrade also makes this act's remaining fights cheaper: count it as HP you won't lose
    upg_gain = max([ctx["upg"].get(c.split("@")[0], 0.0) for c, u in ctx["deck"] if not u] or [0.0])
    upg_per_fight = upg_gain if upg_gain > 0 else 1.0           # HP per fight (tier-list analysis, else ~1)
    fights_left = 4 + 2 * len(ctx["bosses"])                      # a typical rest-of-act, bosses count double
    smith_hp = int(round(min(15, upg_per_fight * fights_left)))
    kindle_hp = 15                     # Kindle: +1 energy for 5 more combats ~ 3 HP a combat
    memo = {}
    choice = {}            # (node, ni, ei, boots) -> [best child per HP]
    choice_vals = {}       # (node, ni, ei, boots) -> (kids, values per kid per HP)
    rest_choice = {}       # (node, ni, ei, boots) -> [option name per HP]

    def kids_of(node, b):
        """Rooms you can go to next: the paths, or (Winged Boots, uses left) any room of the next row."""
        if node is None:
            return [(c, b) for c in first]
        kids = [c for c in nodes[node]["children"] if c in nodes]
        if b > 0 and kids:
            kids = [(c, b) for c in kids] + [(c, b - 1) for c in row_nodes.get(node[0] + 1, []) if c not in kids]
            return kids
        return [(c, b) for c in kids]

    def after(node, ni, ei, b=0):
        """Value vectors right after resolving `node` (you now pick the next room)."""
        kids = kids_of(node, b)
        if not kids:
            return BOSS[jade(ei)]
        vals = [enter(c, ni, ei, bb) for c, bb in kids]
        tot = np.stack([p + q for p, q, _ in vals])
        idx = tot.argmax(axis=0)
        choice[(node, ni, ei, b)] = [kids[i] for i in idx]
        choice_vals[(node, ni, ei, b)] = (kids, tot)
        P = np.choose(idx, [v[0] for v in vals])
        Q = np.choose(idx, [v[1] for v in vals])
        Rr = np.choose(idx, [v[2] for v in vals])
        return P, Q, Rr

    def fkey(kind, ni, ei, node=None):
        """The fight at a room: the next pre-rolled encounter of its kind - at 1 HP in a Fur Coat room, with Sword
        of Jade once enough elites are down."""
        base, i = ("normal", ni % nN) if kind in ("normal", "monster") else ("elite", ei % nE)
        if node in fur:
            return base + "_fur", i
        if jade(ei) and (base + "_jade", i) in dist:
            return base + "_jade", i
        return base, i

    def fight_room(kind, ni, ei, cont, node=None):
        P, Q, Rr = cont
        heal = card_heal + cheese
        if heal:
            P, Q, Rr = shift(P, heal), shift(Q, heal), shift(Rr, heal)
        key = fkey(kind, ni, ei, node)
        bonus = normal_r if kind == "normal" else elite_r
        if kind == "elite" and jade_possible and ei + 1 == sword_need:
            bonus += REWARD["sword"]                     # this elite completes the Sword: Jade for the rest of the run
        return fight(P, key), fight(Q + bonus * P, key), fight(Rr, key)

    def rest_options(P, Q, Rr, heal=None):
        """Every option at a rest site as (P, Q, R) vectors: Heal / Smith / Dig / Lift / Cook / Kindle."""
        h = rest_heal if heal is None else heal
        hP = shift(P, h)
        opt = {"Heal": (hP, shift(Q, h) + (0.02 * hP if mailbox else 0) + (card_r * hP if dream else 0), shift(Rr, h)),
               "Smith": (shift(P, smith_hp), shift(Q, smith_hp) + REWARD["smith"] * shift(P, smith_hp), shift(Rr, smith_hp))}
        if shovel:
            opt["Dig"] = (P, Q + REWARD["treasure"] * P, Rr)
        if girya:
            lift = max(3, smith_hp // 2)
            opt["Lift"] = (shift(P, lift), shift(Q, lift) + REWARD["smith"] * shift(P, lift), shift(Rr, lift))
        if cleaver:                  # Cook: remove 2 cards, +5 max HP
            cP = shift(P, 5)
            opt["Cook"] = (cP, shift(Q, 5) + 2 * REWARD["shop_removal"] * cP, shift(Rr, 5))
        if candle:
            opt["Kindle"] = (shift(P, kindle_hp), shift(Q, kindle_hp), shift(Rr, kindle_hp))
        return opt

    def enter(node, ni, ei, b=0):
        k = (node, ni, ei, b)
        if k in memo:
            return memo[k]
        t = nodes[node]["type"]
        if t == "monster":
            v = fight_room("normal", ni, ei, after(node, min(ni + 1, 99), ei, b), node)
        elif t == "elite":
            v = fight_room("elite", ni, ei, after(node, ni, min(ei + 1, 99), b), node)
        elif t == "rest_site":
            P, Q, Rr = after(node, ni, ei, b)
            opt = rest_options(P, Q, Rr)
            if tent:                     # Miniature Tent: take every option (the HP and the rewards add up)
                both = rest_heal + smith_hp + (5 if cleaver else 0) + (kindle_hp if candle else 0) + \
                    (max(3, smith_hp // 2) if girya else 0)
                tP = shift(P, both)
                extra = REWARD["smith"] + (REWARD["treasure"] if shovel else 0) + (0.02 if mailbox else 0) + \
                    (card_r if dream else 0) + (2 * REWARD["shop_removal"] if cleaver else 0) + (REWARD["smith"] if girya else 0)
                v = (tP, shift(Q, both) + extra * tP, shift(Rr, both))
                rest_choice[k] = None
            else:
                names = list(opt)
                tot = np.stack([opt[x][0] + opt[x][1] for x in names])
                idx = tot.argmax(axis=0)
                rest_choice[k] = [names[i] for i in idx]
                v = tuple(np.choose(idx, [opt[x][j] for x in names]) for j in range(3))
            if feather or tea_hp:
                v = tuple(shift(x, feather + tea_hp) for x in v)
        elif t == "shop":
            P, Q, Rr = after(node, ni, ei, b)
            v = (shift(P, shop_heal), shift(Q + shop_r * P, shop_heal), shift(Rr, shop_heal))
        elif t == "treasure":
            P, Q, Rr = after(node, ni, ei, b)
            v = (P, Q + treasure_r * P, Rr)
        elif t == "unknown":
            P0, Q0, R0 = after(node, ni, ei, b)
            parts = []
            if pu["monster"]:
                parts.append((pu["monster"], fight_room("normal", ni, ei, after(node, min(ni + 1, 99), ei, b))))
            parts.append((pu["treasure"], (P0, Q0 + treasure_r * P0, R0)))
            parts.append((pu["shop"], (P0, Q0 + shop_r * P0, R0)))
            parts.append((pu["event"], (P0, Q0 + REWARD["event"] * P0, R0)))
            v = tuple(sum(w * x[j] for w, x in parts) for j in range(3))
            if q_heal:
                v = tuple(shift(x, q_heal) for x in v)
        else:
            v = after(node, ni, ei, b)
        v = (np.where(H > 0, v[0], 0.0), np.where(H > 0, v[1], 0.0), np.where(H > 0, v[2], 0.0))
        memo[k] = v
        return v

    ni0, ei0, b0 = 0, 0, boots0
    P, Q, Rr = after(cur, ni0, ei0, b0)
    opts = []
    for c, bb in kids_of(cur, b0):
        p, q, r_ = enter(c, ni0, ei0, bb)
        opts.append({"node": f"{c[0]},{c[1]}", "id": nodes[c]["id"], "type": nodes[c]["type"],
                     "p_win": float(p[hp0]), "value": float(p[hp0] + q[hp0]), "p_reach": float(r_[hp0]),
                     "fur": c in fur, "boots": bb < b0})
    opts.sort(key=lambda o: -o["value"])

    # ---- 2b. the rest site you're standing on (the in-game mod asks this) ----
    here = None
    if rest_here and cur is not None and cur in nodes and nodes[cur]["type"] == "rest_site":
        P, Q, Rr = after(cur, ni0, ei0, b0)
        heal_now = int(rest_here.get("heal") or rest_heal) + (5 if stone and rest_here.get("heal") else 0)
        have = set(rest_here.get("options") or [])
        cand = {k.upper(): v[:2] for k, v in rest_options(P, Q, Rr, heal_now).items()}
        cand.setdefault("DIG", (P, Q + REWARD["treasure"] * P))
        for oid, ratio in (rest_here.get("extra") or {}).items():
            d = int(round(smith_hp * max(-3.0, min(3.0, ratio))))  # valued against Smith: d HP saved over the act
            cand[oid] = (shift(P, d), shift(Q, d))
        here = sorted(({"key": k, "p_win": float(v[0][hp0]), "value": float(v[0][hp0] + v[1][hp0])}
                       for k, v in cand.items() if k in have), key=lambda x: -x["value"])

    # ---- 3. play the strategy forward ----
    rng = np.random.default_rng(11)
    edge_n, node_n, node_hp = Counter(), Counter(), defaultdict(list)
    wins, deaths, hp_boss, heal_n, smith_n = 0, Counter(), [], 0, 0
    routes = Counter()
    for _ in range(rollouts):
        node, ni, ei, b, hp = cur, ni0, ei0, b0, hp0
        path = []
        alive = True
        while True:
            ch = choice.get((node, ni, ei, b))
            if ch is None:
                break
            nxt_node, b = ch[min(hp, M)]
            edge_n[(node, nxt_node)] += 1
            node = nxt_node
            path.append(nodes[node]["id"])
            node_n[node] += 1
            node_hp[node].append(hp)
            t = nodes[node]["type"]
            if t == "unknown":
                r = rng.random()
                t = "monster" if r < pu["monster"] else "treasure" if r < pu["monster"] + pu["treasure"] else \
                    "shop" if r < pu["monster"] + pu["treasure"] + pu["shop"] else "event"
                hp = min(M, hp + q_heal)
            if t in ("monster", "elite"):
                key = fkey(t, ni, ei, node if nodes[node]["type"] == t else None)   # a ? room's fight isn't marked
                raw, heal = dist[key]
                j = rng.integers(len(raw))
                if raw[j] >= hp:
                    deaths[nodes[node]["id"]] += 1
                    alive = False
                    break
                hp = int(min(M, hp - raw[j] + heal[j] + card_heal + cheese))
                ni, ei = (ni + 1, ei) if t == "monster" else (ni, ei + 1)
            elif t == "rest_site":
                rc = rest_choice.get((node, ni, ei, b))
                pick = "Heal" if rc is None else rc[hp]
                if pick == "Heal" or rc is None:
                    hp = min(M, hp + rest_heal)
                    heal_n += 1
                else:
                    smith_n += 1
                    hp = min(M, hp + (5 if pick == "Cook" else 0))
                hp = min(M, hp + feather + tea_hp)
            elif t == "shop":
                hp = min(M, hp + shop_heal)
        if not alive:
            continue
        routes[" > ".join(path)] += 1
        hp_boss.append(hp)
        for i in range(len(ctx["bosses"])):
            raw, heal = dist[("boss_jade" if jade(ei) else "boss", i)]
            j = rng.integers(len(raw))
            if raw[j] >= hp:
                deaths["boss"] += 1
                alive = False
                break
            hp = int(min(M, hp - raw[j] + heal[j]))
        wins += alive

    # contingencies: where the best move depends on HP, along the likely route
    rules = []
    key_nodes = [k for k, _ in node_n.most_common(40)]
    for node in [cur] + key_nodes:
        for (nd, ni, ei, _b), (kids, tot) in choice_vals.items():
            if nd != node:
                continue
            seen_hp = node_hp.get(node) or [hp0]
            lo, hi = max(1, int(np.percentile(seen_hp, 5)) - 10), min(M, int(np.percentile(seen_hp, 95)) + 10)
            # the move that's best over the HP you'll typically have; switch only where another is clearly better
            pref = int(tot[:, lo:hi + 1].sum(axis=1).argmax())
            bands = []
            for h in range(lo, hi + 1):
                j = int(tot[:, h].argmax())
                kid = kids[j] if tot[j, h] - tot[pref, h] > 0.005 else kids[pref]
                if bands and bands[-1][2] == kid:
                    bands[-1][1] = h
                else:
                    bands.append([h, h, kid])
            if len(bands) > 1:
                rules.append({"at": nodes[node]["id"] if node is not None else "start", "freq": node_n.get(node, rollouts) / rollouts,
                              "fights_done": ni, "elites_done": ei,
                              "bands": [{"from": a, "to": b, "go": nodes[k[0]]["id"], "type": nodes[k[0]]["type"]} for a, b, k in bands]})
    rules = _dedupe_rules(rules)
    rest_rules = []
    for (nd, ni, ei, _b), rc in rest_choice.items():
        if rc is None or not node_n.get(nd):
            continue
        heal_below = next((h for h in range(M, 0, -1) if rc[h] == "Heal"), 0)
        other = Counter(x for x in rc[heal_below + 1:] if x != "Heal").most_common(1)
        rest_rules.append({"at": nodes[nd]["id"], "freq": node_n[nd] / rollouts, "heal_below": heal_below + 1,
                           "otherwise": other[0][0] if other else "Smith",
                           "fights_done": ni, "elites_done": ei})
    rest_rules = _dedupe_rest(rest_rules)

    fight_stats = []
    for (kind, i), (raw, heal) in sorted(dist.items()):
        is_fur, is_jade = kind.endswith("_fur"), kind.endswith("_jade")
        kind = kind.split("_")[0]
        mons = (normals if kind == "normal" else elites if kind == "elite" else ctx["bosses"])[i]
        dead = raw >= 10 ** 6
        tag = " (Fur Coat room, 1 HP)" if is_fur else " (with Sword of Jade)" if is_jade else ""
        name = " + ".join(dict.fromkeys(_spaced(x["name"]) for x in mons)) + tag
        fight_stats.append({"kind": kind, "i": i, "name": name, "fur": is_fur, "jade": is_jade,
                            "avg_loss": float(np.mean(np.where(dead, M, raw - heal))), "p90": float(np.percentile(np.where(dead, M, raw), 90)),
                            "p_death_full": float(dead.mean())})
    return {
        "hp": hp0, "maxhp": M, "act": ctx["act"] + 1, "asc": ctx["asc"], "boss": ctx["boss_names"],
        "options": opts, "best": opts[0] if opts else None, "here": here,
        "p_win": float(P[hp0]), "p_reach": float(Rr[hp0]),
        "sim_win": wins / rollouts, "deaths": [{"at": k, "share": v / rollouts} for k, v in deaths.most_common(8)],
        "hp_at_boss": float(np.mean(hp_boss)) if hp_boss else 0.0,
        "routes": [{"path": k, "share": v / rollouts} for k, v in routes.most_common(5)],
        "flow": {"nodes": {f"{k[0]},{k[1]}": v / rollouts for k, v in node_n.items()},
                 "edges": [{"a": f"{a[0]},{a[1]}" if a is not None else None, "b": f"{b[0]},{b[1]}", "share": v / rollouts}
                           for (a, b), v in edge_n.items()],
                 "avg_hp": {f"{k[0]},{k[1]}": float(np.mean(v)) for k, v in node_hp.items()}},
        "rules": rules[:8], "rest_rules": rest_rules[:6], "rests": {"heal": heal_n / rollouts, "smith": smith_n / rollouts},
        "fights": fight_stats, "rest_heal": rest_heal, "smith_hp": smith_hp, "uodds": pu, "n": n, "secs": time.time() - t0,
        "relic_effects": [x for x, on in (("Regal Pillow: +15 heal at rests", _relic_has(ctx, "RELIC.REGAL_PILLOW")),
                                          ("Meal Ticket: heal 15 at shops", bool(shop_heal)),
                                          ("Planisphere: heal 5 in ? rooms", bool(q_heal)),
                                          ("Juzu Bracelet: no fights in ? rooms", juzu),
                                          ("Eternal Feather: heal on entering rest sites", bool(feather)),
                                          ("Miniature Tent: heal and upgrade at rests", tent),
                                          ("Shovel: dig for a relic at rests", shovel), ("Girya: lift at rests", girya),
                                          ("Book of Five Rings: heal 20 every 5th card", bool(card_heal)),
                                          ("Tiny Mailbox: 2 potions when you heal at a rest", mailbox),
                                          ("Prayer Wheel: extra card rewards", _relic_has(ctx, "RELIC.PRAYER_WHEEL")),
                                          (f"Fur Coat: {len(fur)} marked fights with 1-HP enemies", bool(fur)),
                                          (f"Sword of Stone: {sword_need} more elite{'s' if sword_need != 1 else ''} for Sword of Jade "
                                           "(fights after that are simulated with it)", jade_possible),
                                          (f"Winged Boots: {boots0} free move{'s' if boots0 != 1 else ''} to any room of the next row", bool(boots0)),
                                          ("Stone Humidifier: +5 max HP when you Rest", stone),
                                          ("Dream Catcher: a card when you Rest", dream),
                                          ("Meat Cleaver: Cook at rests", cleaver), ("Pumpkin Candle: Kindle at rests", candle),
                                          ("Venerable Tea Set: energy after rest sites", bool(tea_hp)),
                                          ("Chosen Cheese: +1 max HP per fight", bool(cheese)),
                                          ("Fishing Rod: an upgrade every 3 fights", _relic_has(ctx, "RELIC.FISHING_ROD")),
                                          ("Black Star / White Star / War Hammer: more from elites",
                                           any(_relic_has(ctx, r) for r in ("RELIC.BLACK_STAR", "RELIC.WHITE_STAR", "RELIC.WAR_HAMMER"))),
                                          ("Shop relics: Membership Card / The Courier / Lord's Parasol / Maw Bank",
                                           any(_relic_has(ctx, r) for r in ("RELIC.MEMBERSHIP_CARD", "RELIC.THE_COURIER",
                                                                            "RELIC.LORDS_PARASOL", "RELIC.MAW_BANK"))),
                                          ("Silver Crucible: your next chest is empty", treasure_r == 0)) if on],
        "potions_for_boss": [ctx["pot_names"].get(x, x) for x in usable],
    }


def _spaced(cls):
    import re
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", cls)


def _dedupe_rules(rules):
    """One rule per room: the most common (fights done, elites done) situation."""
    best = {}
    for r in sorted(rules, key=lambda r: -r["freq"]):
        best.setdefault(r["at"], r)
    return sorted(best.values(), key=lambda r: -r["freq"])


def _dedupe_rest(rules):
    best = {}
    for r in sorted(rules, key=lambda r: -r["freq"]):
        best.setdefault(r["at"], r)
    return sorted(best.values(), key=lambda r: -r["freq"])


TYPE_NAME = {"monster": "fight", "elite": "elite", "rest_site": "rest site", "shop": "shop", "treasure": "treasure",
             "unknown": "? room"}


def report(res):
    if not res:
        return "No map yet."
    L = [f"ROUTE STRATEGY - act {res['act']}, A{res['asc']}, HP {res['hp']}/{res['maxhp']}, boss: {', '.join(res['boss'])}",
         f"Chance to beat the boss with the best strategy: {res['p_win'] * 100:.0f}% "
         f"(reach it alive {res['p_reach'] * 100:.0f}%; average HP arriving {res['hp_at_boss']:.0f})", ""]
    b = res["best"]
    L.append(f"NEXT ROOM: {b['id']} ({TYPE_NAME.get(b['type'], b['type'])}) - {b['p_win'] * 100:.0f}% boss win")
    for o in res["options"][1:]:
        L.append(f"   or {o['id']} ({TYPE_NAME.get(o['type'], o['type'])}): {o['p_win'] * 100:.0f}% boss win")
    if res["rules"]:
        L += ["", "DEPENDS ON YOUR HP:"]
        for r in res["rules"]:
            L.append(f"  after {r['at']}: " + "; ".join(f"HP {x['from']}-{x['to']} -> {x['go']} ({TYPE_NAME.get(x['type'], x['type'])})"
                                                       for x in r["bands"]))
    if res["rest_rules"]:
        L += ["", "REST SITES:"]
        for r in res["rest_rules"]:
            L.append(f"  {r['at']}: heal if HP is below {r['heal_below']}, otherwise {r['otherwise'].lower()}" if r["heal_below"] > 1
                     else f"  {r['at']}: upgrade")
    if res["routes"]:
        L += ["", "MOST LIKELY ROUTES:"]
        for r in res["routes"]:
            L.append(f"  {r['share'] * 100:4.0f}%  {r['path']}")
    L.append(f"  (an upgrade is counted as ~{res['smith_hp']} HP saved over the rest of the act, plus later value)")
    L += ["", "UPCOMING FIGHTS (your deck, from full HP):"]
    for f in res["fights"]:
        L.append(f"  {f['kind']:6} {f['name'][:36]:36} avg -{f['avg_loss']:.0f} HP, bad case -{f['p90']:.0f}")
    return "\n".join(L)


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    sv = R.load_save(R.find_current_save())
    print(report(solve(sv)))
