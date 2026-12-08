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
          "shop_removal": 0.025, "hp_after_boss": 0.10}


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

    # ---- 1. HP-loss distributions for each real upcoming fight ----
    usable = [x for x in ctx["potions"] if RT._modelled(x)]
    specs = [("normal", i, mons, ()) for i, mons in enumerate(normals)] + \
            [("elite", i, mons, ()) for i, mons in enumerate(elites)] + \
            [("boss", i, mons, tuple(usable) if i == 0 else ()) for i, mons in enumerate(ctx["bosses"])]
    # Fur Coat: the marked rooms of this act fight the same encounters with every enemy at 1 HP (one chunk is plenty)
    fur = {k for k in (ctx.get("fur") or ()) if k in nodes and nodes[k]["type"] in ("monster", "elite")}
    if fur:
        specs += [("normal_fur", i, RT.one_hp(mons), ()) for i, mons in enumerate(normals)]
        if any(nodes[k]["type"] == "elite" for k in fur):
            specs += [("elite_fur", i, RT.one_hp(mons), ()) for i, mons in enumerate(elites)]
    chunk = 40
    jobs, keys = [], []
    for kind, i, mons, pots in specs:
        for c0 in range(0, n if not kind.endswith("_fur") else chunk, chunk):
            seeds = list(range(7000 + c0, 7000 + min(n, c0 + chunk)))
            jobs.append((ctx["deck"], mons, kind.replace("_fur", ""), ctx["relics"], list(pots),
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
    rest_heal = int(M * 0.3) + (15 if _relic_has(ctx, "RELIC.REGAL_PILLOW") else 0)
    feather = 3 * (len(ctx["deck"]) // 5) if _relic_has(ctx, "RELIC.ETERNAL_FEATHER") else 0   # on entering a rest site
    tent = _relic_has(ctx, "RELIC.MINIATURE_TENT")
    # Book of Five Rings: every 5th card added heals 20 -> ~0.7 cards per reward taken = ~3 HP per card reward
    card_heal = 3 if _relic_has(ctx, "RELIC.BOOK_OF_FIVE_RINGS") else 0
    shovel, girya = _relic_has(ctx, "RELIC.SHOVEL"), _relic_has(ctx, "RELIC.GIRYA")
    mailbox = _relic_has(ctx, "RELIC.TINY_MAILBOX")
    shop_heal = 15 if _relic_has(ctx, "RELIC.MEAL_TICKET") else 0
    q_heal = 5 if _relic_has(ctx, "RELIC.PLANISPHERE") else 0
    juzu = _relic_has(ctx, "RELIC.JUZU_BRACELET")
    card_r = REWARD["card"] * (2 if _relic_has(ctx, "RELIC.PRAYER_WHEEL") else 1)
    gold = ctx["gold"]
    shop_r = REWARD["shop"] + (REWARD["shop_removal"] if gold >= (100 if ctx["asc"] >= 6 else 75) else 0)
    u = ctx["uodds"]
    pu = {"monster": 0 if juzu else u["monster"], "treasure": u["treasure"], "shop": u["shop"]}
    pu["event"] = max(0.0, 1 - sum(pu.values()))

    def shift(V, d):
        return V[np.clip(H + d, 0, M)]

    # ---- boss: value of arriving at the boss with each HP ----
    def boss_vectors():
        Pw = np.ones(M + 1)
        Qw = REWARD["hp_after_boss"] * H / M
        R_ = np.ones(M + 1)
        for i in reversed(range(len(ctx["bosses"]))):
            Pw, Qw = fight(Pw, ("boss", i)), fight(Qw, ("boss", i))
        Pw[0] = Qw[0] = 0.0
        return Pw, Qw, R_

    BP, BQ, BR = boss_vectors()
    # an upgrade also makes this act's remaining fights cheaper: count it as HP you won't lose
    upg_gain = max([ctx["upg"].get(c.split("@")[0], 0.0) for c, u in ctx["deck"] if not u] or [0.0])
    upg_per_fight = upg_gain if upg_gain > 0 else 1.0           # HP per fight (tier-list analysis, else ~1)
    fights_left = 4 + 2 * len(ctx["bosses"])                      # a typical rest-of-act, bosses count double
    smith_hp = int(round(min(15, upg_per_fight * fights_left)))
    memo = {}
    choice = {}            # (node, ni, ei) -> [best child per HP]
    choice_vals = {}       # (node, ni, ei) -> (kids, values per kid per HP)
    rest_choice = {}       # (node, ni, ei) -> [option name per HP]

    def after(node, ni, ei):
        """Value vectors right after resolving `node` (you now pick the next room)."""
        kids = [c for c in nodes[node]["children"] if c in nodes] if node is not None else first
        if not kids:
            return BP, BQ, BR
        best = None
        vals = [enter(c, ni, ei) for c in kids]
        tot = np.stack([p + q for p, q, _ in vals])
        idx = tot.argmax(axis=0)
        choice[(node, ni, ei)] = [kids[i] for i in idx]
        choice_vals[(node, ni, ei)] = (kids, tot)
        P = np.choose(idx, [v[0] for v in vals])
        Q = np.choose(idx, [v[1] for v in vals])
        Rr = np.choose(idx, [v[2] for v in vals])
        return P, Q, Rr

    def fkey(kind, ni, ei, node=None):
        """The fight at a room: the next pre-rolled encounter of its kind, at 1 HP in a Fur Coat room."""
        f = "_fur" if node in fur else ""
        return ("normal" + f, ni % nN) if kind in ("normal", "monster") else ("elite" + f, ei % nE)

    def fight_room(kind, ni, ei, cont, node=None):
        P, Q, Rr = cont
        if card_heal:
            P, Q, Rr = shift(P, card_heal), shift(Q, card_heal), shift(Rr, card_heal)
        key = fkey(kind, ni, ei, node)
        bonus = card_r if kind == "normal" else REWARD["elite"] + card_r
        return fight(P, key), fight(Q + bonus * P, key), fight(Rr, key)

    def enter(node, ni, ei):
        k = (node, ni, ei)
        if k in memo:
            return memo[k]
        t = nodes[node]["type"]
        if t == "monster":
            v = fight_room("normal", ni, ei, after(node, min(ni + 1, 99), ei), node)
        elif t == "elite":
            v = fight_room("elite", ni, ei, after(node, ni, min(ei + 1, 99)), node)
        elif t == "rest_site":
            P, Q, Rr = after(node, ni, ei)
            # every option you have here, valued at each HP: Heal / Smith (/ Dig with Shovel / Lift with Girya)
            hP = shift(P, rest_heal)
            opt = {"Heal": (hP, shift(Q, rest_heal) + (0.02 * hP if mailbox else 0), shift(Rr, rest_heal)),
                   "Smith": (shift(P, smith_hp), shift(Q, smith_hp) + REWARD["smith"] * shift(P, smith_hp), shift(Rr, smith_hp))}
            if shovel:
                opt["Dig"] = (P, Q + REWARD["treasure"] * P, Rr)
            if girya:
                lift = max(3, smith_hp // 2)
                opt["Lift"] = (shift(P, lift), shift(Q, lift) + REWARD["smith"] * shift(P, lift), shift(Rr, lift))
            if tent:                     # Miniature Tent: take every option
                both = rest_heal + smith_hp
                tP = shift(P, both)
                v = (tP, shift(Q, both) + (REWARD["smith"] + (REWARD["treasure"] if shovel else 0)) * tP, shift(Rr, both))
                rest_choice[k] = None
            else:
                names = list(opt)
                tot = np.stack([opt[x][0] + opt[x][1] for x in names])
                idx = tot.argmax(axis=0)
                rest_choice[k] = [names[i] for i in idx]
                v = tuple(np.choose(idx, [opt[x][j] for x in names]) for j in range(3))
            if feather:
                v = tuple(shift(x, feather) for x in v)
        elif t == "shop":
            P, Q, Rr = after(node, ni, ei)
            v = (shift(P, shop_heal), shift(Q + shop_r * P, shop_heal), shift(Rr, shop_heal))
        elif t == "treasure":
            P, Q, Rr = after(node, ni, ei)
            v = (P, Q + REWARD["treasure"] * P, Rr)
        elif t == "unknown":
            P0, Q0, R0 = after(node, ni, ei)
            parts = []
            if pu["monster"]:
                parts.append((pu["monster"], fight_room("normal", ni, ei, after(node, min(ni + 1, 99), ei))))
            parts.append((pu["treasure"], (P0, Q0 + REWARD["treasure"] * P0, R0)))
            parts.append((pu["shop"], (P0, Q0 + shop_r * P0, R0)))
            parts.append((pu["event"], (P0, Q0 + REWARD["event"] * P0, R0)))
            v = tuple(sum(w * x[j] for w, x in parts) for j in range(3))
            if q_heal:
                v = tuple(shift(x, q_heal) for x in v)
        else:
            v = after(node, ni, ei)
        v = (np.where(H > 0, v[0], 0.0), np.where(H > 0, v[1], 0.0), np.where(H > 0, v[2], 0.0))
        memo[k] = v
        return v

    ni0, ei0 = 0, 0
    P, Q, Rr = after(cur, ni0, ei0)
    opts = []
    for c in first:
        p, q, r_ = enter(c, ni0, ei0)
        opts.append({"node": f"{c[0]},{c[1]}", "id": nodes[c]["id"], "type": nodes[c]["type"],
                     "p_win": float(p[hp0]), "value": float(p[hp0] + q[hp0]), "p_reach": float(r_[hp0])})
    opts.sort(key=lambda o: -o["value"])

    # ---- 2b. the rest site you're standing on (the in-game mod asks this) ----
    here = None
    if rest_here and cur is not None and cur in nodes and nodes[cur]["type"] == "rest_site":
        P, Q, Rr = after(cur, ni0, ei0)
        heal_now = int(rest_here.get("heal") or rest_heal)
        have = set(rest_here.get("options") or [])
        cand = {"HEAL": (shift(P, heal_now), shift(Q, heal_now) + (0.02 * shift(P, heal_now) if mailbox else 0)),
                "SMITH": (shift(P, smith_hp), shift(Q, smith_hp) + REWARD["smith"] * shift(P, smith_hp)),
                "DIG": (P, Q + REWARD["treasure"] * P)}
        if girya:
            lift = max(3, smith_hp // 2)
            cand["LIFT"] = (shift(P, lift), shift(Q, lift) + REWARD["smith"] * shift(P, lift))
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
        node, ni, ei, hp = cur, ni0, ei0, hp0
        path = []
        alive = True
        while True:
            ch = choice.get((node, ni, ei))
            if ch is None:
                break
            nxt_node = ch[min(hp, M)]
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
                hp = int(min(M, hp - raw[j] + heal[j]))
                ni, ei = (ni + 1, ei) if t == "monster" else (ni, ei + 1)
            elif t == "rest_site":
                rc = rest_choice.get((node, ni, ei))
                hp = min(M, hp + feather)
                pick = "Heal" if rc is None else rc[hp]
                if pick == "Heal" or rc is None:
                    hp = min(M, hp + rest_heal)
                    heal_n += 1
                else:
                    smith_n += 1
            elif t == "shop":
                hp = min(M, hp + shop_heal)
        if not alive:
            continue
        routes[" > ".join(path)] += 1
        hp_boss.append(hp)
        for i in range(len(ctx["bosses"])):
            raw, heal = dist[("boss", i)]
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
        for (nd, ni, ei), (kids, tot) in choice_vals.items():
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
                              "bands": [{"from": a, "to": b, "go": nodes[k]["id"], "type": nodes[k]["type"]} for a, b, k in bands]})
    rules = _dedupe_rules(rules)
    rest_rules = []
    for (nd, ni, ei), rc in rest_choice.items():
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
        is_fur = kind.endswith("_fur")
        kind = kind.replace("_fur", "")
        mons = (normals if kind == "normal" else elites if kind == "elite" else ctx["bosses"])[i]
        dead = raw >= 10 ** 6
        name = " + ".join(dict.fromkeys(_spaced(x["name"]) for x in mons)) + (" (Fur Coat room, 1 HP)" if is_fur else "")
        fight_stats.append({"kind": kind, "i": i, "name": name, "fur": is_fur,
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
                                          ("Prayer Wheel: extra card rewards", _relic_has(ctx, "RELIC.PRAYER_WHEEL"))) if on],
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
