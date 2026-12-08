"""Monte-Carlo route planner: play out every path from where you are to the act boss.

Each simulated run walks one path with your real deck, HP, gold, relics and ascension:
  * hallway fights and elites are the ACTUAL upcoming encounters from your save (the game pre-rolls
    them), fought by the combat simulator; HP carries over between fights
  * after fights: gold (game values, -25% at A3+) and a card reward (game rarity odds, A7 Scarcity);
    the bot takes the card the analysis rates best for this act, or skips weak offers
  * elites and chests give a random relic (combat relics are simulated, others do nothing here)
  * rest sites heal 30% max HP when hurt, otherwise upgrade the card with the best simulated upgrade
  * shops remove your worst card if you can afford it (A6 prices), else buy the best affordable card
  * ? rooms roll like the game (odds from your save; the type rolled resets, the others grow), and an event
    is the NEXT ONE IN YOUR SAVE'S EVENT QUEUE (skipping ones not allowed then); the bot takes the option you
    picked on the Events tab, otherwise the one worth most for that run's HP/gold/deck at that moment
  * if you haven't taken this act's Ancient blessing yet, each run starts with it (your pick, or the best of
    the ones you marked as offered, or the best of 3 random ones from that Ancient's pool)
  * finally the boss (the actual one in your save), with whatever deck/HP/relics the run ended with
Potions: you start with the ones in your save; fights drop more at the game's odds (40% base, +/-10% after
each fight, elites +12.5%) up to your slot count; the bot saves them for elites/bosses unless in danger.
Results: chance to reach and beat the boss, HP left, and what you gained.

    python sts_routes.py          # plan for the current save
"""
import collections
import json
import random
import re
import sys
import time

import sts_analysis as A
import sts_encounters as E
import sts_events as EV
import sts_gamedata as G
import sts_save_reader as R
import sts_sim as S

N_RUNS = 160
MAX_PATHS = 40
ODDS = {False: {"normal": (0.60, 0.37, 0.03), "elite": (0.50, 0.40, 0.10)},     # common, uncommon, rare
        True: {"normal": (0.615, 0.37, 0.0149), "elite": (0.549, 0.40, 0.05)}}  # A7 Scarcity
PRICE = {"Common": 50, "Uncommon": 75, "Rare": 150}
ROOM_SYM = {"monster": "M", "elite": "E", "rest_site": "R", "shop": "$", "treasure": "T", "unknown": "?",
            "boss": "B", "ancient": "A"}


def _enc_class(enc_id):
    """ENCOUNTER.FOGMOG_NORMAL -> FogmogNormal (matched against the decompiled class names)."""
    return enc_id.split(".", 1)[-1]


def _snake(cls):
    return re.sub(r"(?<!^)(?=[A-Z])", "_", cls).upper()


def fur_coat_rooms(save):
    """Fur Coat marks 8 random combats of one act: enemies there have 1 HP. The relic keeps the marked rooms in your
    save (props FurCoatCoordRows/Cols for act FurCoatActIndex). Returns {(row, col)} for the current act, else empty."""
    for r in (save.get("players") or [{}])[0].get("relics") or []:
        if r.get("id") != "RELIC.FUR_COAT":
            continue
        props = r.get("props") or {}
        arr = {x.get("name"): x.get("value") or [] for x in props.get("int_arrays") or []}
        ints = {x.get("name"): x.get("value") for x in props.get("ints") or []}
        if ints.get("FurCoatActIndex") != save.get("current_act_index"):
            return set()
        return set(zip(arr.get("FurCoatCoordRows", []), arr.get("FurCoatCoordCols", [])))
    return set()


def relic_props(save):
    """{relic id: {saved property: value}} for your relics (counters the game keeps in the save: Sword of Stone's
    elites, Winged Boots' uses, Pumpkin Candle's combats left, Girya's lifts, Maw Bank, Silver Crucible, ...)."""
    out = {}
    for r in (save.get("players") or [{}])[0].get("relics") or []:
        d = {}
        for group in (r.get("props") or {}).values():
            for x in group or []:
                if isinstance(x, dict) and "name" in x:
                    d[x["name"]] = x.get("value")
        out[r.get("id")] = d
    return out


def one_hp(monsters):
    """The same encounter with every enemy at 1 HP (a Fur Coat room)."""
    return [dict(m, hp=1) for m in monsters]


def build_context(save, analysis=None):
    gd = G.load(lambda *a: None)
    enc = E.load(lambda *a: None)
    sc = A.save_context(save)
    asc, act = sc["asc"], sc["act"]
    p = save["players"][0]
    rooms = save["acts"][save["current_act_index"]].get("rooms", {})
    by_snake = {_snake(k): k for k in enc["encounters"]}
    mons = enc["by_asc"][E.asc_key(asc)]

    def fight(enc_id):
        cls = by_snake.get(_enc_class(enc_id))
        e = enc["encounters"].get(cls) if cls else None
        if not e:
            return None
        return [dict(mons[m], name=m) for m in e["monsters"]]

    normals = [f for f in (fight(x) for x in rooms.get("normal_encounter_ids", [])[rooms.get("normal_encounters_visited", 0):]) if f]
    elites = [f for f in (fight(x) for x in rooms.get("elite_encounter_ids", [])[rooms.get("elite_encounters_visited", 0):]) if f]
    fl = S.fights_for(act, asc)
    if not normals:
        normals = [m for _, m in fl.get("normal", [])]
    if not elites:
        elites = [m for _, m in fl.get("elite", [])]
    bosses = [f for f in (fight(x) for x in (rooms.get("boss_id"), rooms.get("second_boss_id")) if x) if f]
    if not bosses:
        bosses = [fl["boss"][0][1]]
    cards = analysis["cards"] if analysis else {}
    char = (sc.get("char") or "CHARACTER.DEFECT").split(".")[-1].lower()
    pool = {r: [k for k, c in gd["cards"].items() if c["pool"] == char and c["rarity"] == r]
            for r in ("Common", "Uncommon", "Rare")}
    value = {k: (cards[k].get(f"a{act}", 0) if k in cards else
                 {"Common": 0.5, "Uncommon": 1.5, "Rare": 3.0}.get(gd["cards"][k]["rarity"], 0))
             for r in pool for k in pool[r]}
    upg = {k: v.get("upg", 1.0) for k, v in cards.items()}
    owned = set(sc["relics"])
    relic_pool = [k for k, r in gd["relics"].items() if r.get("rarity") in ("Common", "Uncommon", "Rare")
                  and k not in owned and r["class"] not in ("Circlet", "DeprecatedRelic")]
    pots = [x["id"] for x in sorted(p.get("potions", []), key=lambda x: x.get("slot_index", 0))]
    pot_pool = {r: [k for k, q in gd["potions"].items() if q.get("rarity") == r and S.potion_template(q, k)]
                for r in ("Common", "Uncommon", "Rare")}
    boss_names = [_enc_class(x).replace("_BOSS", "").replace("_", " ").title()
                  for x in (rooms.get("boss_id"), rooms.get("second_boss_id")) if x] or ["act boss"]
    odds = save.get("odds") or {}
    ctx_out = {"boss_names": boss_names, "deck": [(c, u) for c, u in sc["deck"] if c.split("@")[0] in gd["cards"]], "hp": sc["hp"] or sc["maxhp"],
            "potions": pots, "pot_slots": p.get("max_potion_slot_count", 3), "pot_pool": pot_pool,
            "pot_names": {k: q["name"] for k, q in gd["potions"].items()},
            "maxhp": sc["maxhp"], "gold": p.get("gold", 0), "energy": sc["energy"], "slots": sc["slots"],
            "relics": list(sc["relics"]), "asc": asc, "act": act, "normals": normals, "elites": elites,
            "bosses": bosses, "pool": pool, "value": value, "upg": upg, "relic_pool": relic_pool,
            "rarity": {k: c["rarity"] for k, c in gd["cards"].items()},
            "fixed": [k for k, c in gd["cards"].items() if {"Eternal", "Unplayable"} & set(c["keywords"])
                      and c["type"] in ("Curse", "Status")],
            "ctype": {k: c["type"] for k, c in gd["cards"].items()},
            "basic": {k for k, c in gd["cards"].items() if c["rarity"] == "Basic"},
            "uodds": {"monster": max(0.1, odds.get("unknown_map_point_monster_odds_value", 0.1)),
                      "shop": max(0.03, odds.get("unknown_map_point_shop_odds_value", 0.03)),
                      "treasure": max(0.02, odds.get("unknown_map_point_treasure_odds_value", 0.02))},
            "floor0": EV.floor_now(save),
            "grab_bag": {k: list(v) for k, v in ((p.get("relic_grab_bag") or {}).get("relic_id_lists") or {}).items()},
            "pot_odds0": (p.get("odds") or {}).get("potion_reward_odds_value", 0.4),
            "fur": fur_coat_rooms(save),
            "props": relic_props(save),
            "rare_offset": (p.get("odds") or {}).get("card_rarity_odds_value", 0.0),
            "beam": A.current_beam()}
    try:
        ctx_out["ev"] = EV.route_data(save, analysis, ctx_out)
    except Exception as e:            # events are an extra: never break the planner
        ctx_out["ev"] = None
        ctx_out["ev_error"] = str(e)
    return ctx_out


def all_paths(save):
    m = R.parse_map(save)
    if not m:
        return [], {}
    cur, nxt = R.current_and_next(m)
    nodes = m["nodes"]
    paths = []

    def walk(k, acc):
        acc = acc + [k]
        kids = [c for c in nodes[k]["children"] if c in nodes]
        if not kids or len(paths) > 4000:
            paths.append(acc)
            return
        for c in kids:
            walk(c, acc)

    for k in nxt:
        if k in nodes:
            walk(k, [])
    return paths, nodes


# ---------- one simulated run along a path ----------
def _reward(ctx, st, rng, kind):
    odds = ODDS[ctx["asc"] >= 7][kind]
    rare = max(0.0, odds[2] + ctx.get("rare_offset", 0.0))      # your save's rare-card pity offset
    offer = []
    for _ in range(3):
        r = rng.random()
        rar = "Rare" if r < rare else "Common" if r < rare + odds[0] else "Uncommon"
        offer.append(rng.choice(ctx["pool"][rar]))
    best = max(offer, key=lambda k: ctx["value"].get(k, 0))
    if ctx["value"].get(best, 0) > 0.8:
        st["deck"].append(A.added((best, False), st["relics"]))
        st["cards"] += 1


def _upgrade(ctx, st):
    cands = [(ctx["upg"].get(c, 0.5), i) for i, (c, u) in enumerate(st["deck"]) if not u and c not in ctx["fixed"]]
    if cands:
        _, i = max(cands)
        st["deck"][i] = (st["deck"][i][0], True)
        st["upgrades"] += 1


def _relic(ctx, st, rng):
    """A random relic the way the game gives it: roll the rarity (50/33/17), then the NEXT relic of that rarity in
    your save's pre-shuffled relic bag."""
    bag = ctx.get("grab_bag") or {}
    x = rng.random()
    rar = "common" if x < 0.5 else "uncommon" if x < 0.83 else "rare"
    queue = bag.get(rar) or []
    i = st["bag_i"].get(rar, 0)
    while i < len(queue) and queue[i] in st["relics"]:
        i += 1
    if i < len(queue):
        st["bag_i"][rar] = i + 1
        st["relics"].append(queue[i])
        st["relic_n"] += 1
        return
    pool = [r for r in ctx["relic_pool"] if r not in st["relics"]]
    if pool:
        st["relics"].append(rng.choice(pool))
        st["relic_n"] += 1


def _worst_card(ctx, st, no_curses=False):
    rem = [(ctx["value"].get(c, -1.0 if "STRIKE" in c or "DEFEND" in c else 0.0) + (2 if u else 0)
            - (9 if ctx["ctype"].get(c.split("@")[0]) in ("Curse", "Status") else 0), i)
           for i, (c, u) in enumerate(st["deck"]) if c not in ctx["fixed"]
           and not (no_curses and ctx["ctype"].get(c.split("@")[0]) in ("Curse", "Status", "Quest"))]
    return min(rem)[1] if rem else None


def _fight(ctx, st, rng, monsters, kind):
    ts = S.deck_templates(st["deck"])
    usable = [x for x in st["potions"] if x in S._T or _modelled(x)]
    cb = S.Combat(ts, monsters, rng, st["hp"], st["maxhp"], ctx["energy"], ctx["slots"], tuple(st["relics"]), kind,
                  potions=usable)
    won = cb.run()
    for u in cb.used_potions:
        if u in st["potions"]:
            st["potions"].remove(u)
            st["pots_used"] += 1
    if won and kind != "boss":
        r = rng.random()
        if r < st["pot_odds"] + (0.125 if kind == "elite" else 0):
            st["pot_odds"] -= 0.1
            if len(st["potions"]) < st["pot_slots"]:
                x = rng.random()
                rar = "Common" if x < 0.65 else "Uncommon" if x < 0.9 else "Rare"
                if ctx["pot_pool"][rar]:
                    st["potions"].append(rng.choice(ctx["pot_pool"][rar]))
        else:
            st["pot_odds"] += 0.1
    if not won:
        st["hp"] = 0
        return False
    rc = cb.rh
    heal = cb.healed + sum(v for k, v in S.END_HEAL.items() if k in rc)
    if "MeatOnTheBone" in rc and cb.hp * 2 <= st["maxhp"]:
        heal += 12
    if "ChosenCheese" in rc:
        st["maxhp"] += 1
    st["hp"] = min(st["maxhp"], cb.hp + heal)
    return True


_MOD = {}


def _modelled(pid):
    if pid not in _MOD:
        try:
            _MOD[pid] = bool(S.tmpl(pid))
        except Exception:
            _MOD[pid] = False
    return _MOD[pid]


def _choose_option(q, ctx, st, rng):
    ed = ctx["ev"]
    opts = q["options"]
    cases = sorted({o["case"] for o in opts if o.get("case")})
    if cases:                                   # e.g. The Trial: the case is random, you decide after
        case = rng.choice(cases)
        opts = [o for o in opts if o.get("case") == case]
    vals = [(EV.quick_value(o["ops"], st, ctx, ed), o) for o in opts]
    if q.get("choice"):
        forced = [(v, o) for v, o in vals if o["key"] == q["choice"]]
        if forced and forced[0][0] > -1e8:
            return forced[0][1]
    ok = [(v, o) for v, o in vals if v > -1e8]
    return max(ok, key=lambda x: x[0])[1] if ok else None


def _apply_ops(ops, ctx, st, rng):
    """Apply event / blessing effects to a simulated run. False if the run dies."""
    ed = ctx["ev"]
    pool_all = ctx["pool"]["Common"] + ctx["pool"]["Uncommon"] + ctx["pool"]["Rare"]

    def offer(n, rarity=None):
        odds = ODDS[ctx["asc"] >= 7]["normal"]
        out = []
        for _ in range(n):
            r = rarity
            if r is None:
                x = rng.random()
                r = "Common" if x < odds[0] else "Uncommon" if x < odds[0] + odds[1] else "Rare"
            out.append(rng.choice(ctx["pool"][r]))
        return out

    def add(c, up=False):
        st["deck"].append(A.added((c, up), st["relics"]))
        st["cards"] += 1

    for op in ops:
        k = op[0]
        if k == "hp":
            st["hp"] = min(st["maxhp"], st["hp"] + op[1])
            if st["hp"] <= 0:
                return False
        elif k == "maxhp":
            st["maxhp"] += op[1]
            st["hp"] = min(st["maxhp"], st["hp"] + max(0, op[1]))
        elif k == "heal":
            st["hp"] = min(st["maxhp"], st["hp"] + op[1])
        elif k == "heal_full":
            st["hp"] = st["maxhp"]
        elif k == "heal_pct":
            st["hp"] = min(st["maxhp"], st["hp"] + int(st["maxhp"] * op[1]))
        elif k == "gold":
            st["gold"] = max(0, st["gold"] + op[1])
        elif k == "gold_all":
            st["gold"] = 0
        elif k == "card":
            if op[1] in ctx["ctype"] or op[1].startswith("CARD.MAD_SCIENCE#"):
                for _ in range(op[2]):
                    add(op[1])
        elif k == "card_from":
            add(rng.choice([c for c in op[1] if c in ctx["ctype"]] or pool_all))
        elif k in ("card_pick", "card_reward"):
            n_rewards = op[1] if k == "card_reward" else 1
            n_from = 3 if k == "card_reward" else op[2]
            picks = 1 if k == "card_reward" else op[1]
            rar = op[4] if k == "card_pick" else None
            for _ in range(n_rewards):
                o = offer(n_from, rar)
                for _ in range(picks):
                    b = max(o, key=lambda c: ctx["value"].get(c, 0))
                    if ctx["value"].get(b, 0) > 0.8:
                        add(b)
                        o.remove(b)
        elif k == "card_random":
            for c in offer(op[1], op[3]):
                add(c, bool(op[5]))
        elif k == "card_bundle":
            b = max(([*offer(2, "Common"), *offer(1, "Uncommon")] for _ in range(op[1])),
                    key=lambda b: sum(ctx["value"].get(c, 0) for c in b))
            for c in b:
                add(c)
        elif k == "remove":
            for _ in range(min(op[1], 6)):
                if op[2] in ("Strike", "Defend"):
                    idx = [i for i, (c, u) in enumerate(st["deck"]) if c in ctx["basic"] and op[2].upper() in c]
                    w = idx[0] if idx else None
                elif op[2] == "random_nonbasic":
                    idx = [i for i, (c, u) in enumerate(st["deck"]) if c not in ctx["basic"] and c not in ctx["fixed"]]
                    w = rng.choice(idx) if idx else None
                else:
                    w = _worst_card(ctx, st)
                if w is None:
                    break
                st["deck"].pop(w)
                st["removed"] += 1
        elif k in ("transform", "transform_into"):
            n = op[1] if k == "transform" else (6 if op[2] == "worst6" else 1)
            for _ in range(min(n, 10)):
                mode = op[2]
                if mode in ("Strike", "Defend"):
                    idx = [i for i, (c, u) in enumerate(st["deck"]) if c in ctx["basic"] and mode.upper() in c]
                    w = idx[0] if idx else None
                else:      # never a curse: it would only turn into another curse
                    w = _worst_card(ctx, st, no_curses=True)
                if w is None:
                    break
                st["deck"].pop(w)
                if k == "transform":
                    st["deck"].append(A.added((rng.choice(pool_all), bool(op[3])), st["relics"]))
                elif op[1] in ctx["ctype"]:
                    st["deck"].append(A.added((op[1], False), st["relics"]))
        elif k == "upgrade":
            idx = [i for i, (c, u) in enumerate(st["deck"]) if not u and "@" not in c and c not in ctx["fixed"]
                   and ctx["ctype"].get(c) not in ("Curse", "Status", "Quest")]
            if op[2] in ("Strike", "Defend"):
                idx = [i for i in idx if st["deck"][i][0] in ctx["basic"] and op[2].upper() in st["deck"][i][0]]
            if op[2] == "random":
                rng.shuffle(idx)
            elif op[2] != "all":
                idx.sort(key=lambda i: -ctx["upg"].get(st["deck"][i][0], 0.5))
            for i in (idx if op[2] == "all" else idx[:op[1]]):
                st["deck"][i] = (st["deck"][i][0], True)
                st["upgrades"] += 1
        elif k == "downgrade":
            idx = [i for i, (c, u) in enumerate(st["deck"]) if u]
            for i in rng.sample(idx, min(op[1], len(idx))):
                st["deck"][i] = (st["deck"][i][0], False)
        elif k == "duplicate_deck":
            st["deck"] = st["deck"] + st["deck"]
        elif k == "enchant":
            ench, amt, n, target = op[1:5]
            if ench not in S.ENCHANT_MODELLED:
                continue
            want = {"Attack": "Attack", "Skill": "Skill", "Power": "Power"}.get(target)
            cand = [i for i, (c, u) in enumerate(st["deck"]) if "@" not in c
                    and ctx["ctype"].get(c) in ((want,) if want else ("Attack", "Skill", "Power"))]
            if target.startswith("all_"):
                cand = [i for i in cand if st["deck"][i][0] in ctx["basic"] and target[4:].upper() in st["deck"][i][0]]
            elif target == "basic":
                cand = [i for i in cand if st["deck"][i][0] in ctx["basic"]]
            if target == "random":
                rng.shuffle(cand)
            else:
                cand.sort(key=lambda i: -ctx["value"].get(st["deck"][i][0], 0.5 if st["deck"][i][0] in ctx["basic"] else 1.0))
            for i in (cand if target.startswith("all_") else cand[:n]):
                c, u = st["deck"][i]
                st["deck"][i] = (f"{c}@{ench}" + (f":{amt}" if amt else ""), u)
        elif k == "relic":
            for _ in range(op[1]):
                _relic(ctx, st, rng)
        elif k == "relic_id":
            if op[1] not in st["relics"]:
                st["relics"].append(op[1])
                st["relic_n"] += 1
        elif k == "relic_from":
            pool = [r for r in op[1] if r not in st["relics"]]
            if pool:
                st["relics"].append(rng.choice(pool))
                st["relic_n"] += 1
        elif k == "lose_relic":
            extra = st["relics"][1:]
            if extra:
                st["relics"].remove(rng.choice(extra))
                st["relic_n"] -= 1
        elif k in ("potion", "potion_id"):
            n = op[1] if k == "potion" else op[2]
            for _ in range(n):
                if len(st["potions"]) >= st["pot_slots"]:
                    break
                if k == "potion_id":
                    st["potions"].append(op[1])
                else:
                    x = rng.random()
                    rar = op[2] or ("Common" if x < 0.65 else "Uncommon" if x < 0.9 else "Rare")
                    if ctx["pot_pool"].get(rar):
                        st["potions"].append(rng.choice(ctx["pot_pool"][rar]))
        elif k == "potion_slots":
            st["pot_slots"] += op[1]
        elif k == "lose_potion":
            if st["potions"]:
                st["potions"].pop(0)
        elif k == "fight":
            mons, kind = ed["enc_fights"].get(op[1], (None, "normal"))
            if not mons:
                mons, kind = ctx["normals"], "normal"
            m = rng.choice(mons) if isinstance(mons[0], list) else mons
            if not _fight(ctx, st, rng, m, kind):
                return False
    return True


def _event(ctx, st, rng, i):
    ed = ctx.get("ev")
    if not ed or not ed["queue"]:
        return _event_rough(ctx, st, rng)
    q = None
    while st["evi"] < len(ed["queue"]):
        cand = ed["queue"][st["evi"]]
        st["evi"] += 1
        if EV.allowed(cand["allow"], ed["act"], st["gold"], st["hp"], st["maxhp"], len(st["potions"]),
                      ctx["floor0"] + i + 1):
            q = cand
            break
    if q is None:
        return _event_rough(ctx, st, rng)
    o = _choose_option(q, ctx, st, rng)
    if o is None:
        return True
    st["ev_log"].append((q["id"], o["key"]))
    return _apply_ops(o["ops"], ctx, st, rng)


def _event_rough(ctx, st, rng):
    """Fallback when the event queue is unknown: a rough average of StS2 events."""
    r = rng.random()
    if r < 0.25:
        _reward(ctx, st, rng, "normal")
    elif r < 0.45:
        _upgrade(ctx, st)
    elif r < 0.65:
        st["hp"] -= 7
        _relic(ctx, st, rng)
        return st["hp"] > 0
    elif r < 0.80:
        st["hp"] = min(st["maxhp"], st["hp"] + int(st["maxhp"] * 0.15))
    else:
        st["gold"] += 30
    return True


def _ancient(ctx, st, rng):
    ed = ctx.get("ev")
    anc = (ed or {}).get("ancient")
    if not anc or not ed.get("ancient_pending"):
        return True
    opts = anc["options"]
    if anc.get("choice"):
        pick = [o for o in opts if o["key"] == anc["choice"]]
    else:
        offered = [o for o in opts if o["key"] in (anc.get("offered") or [])]
        if not offered:
            offered = rng.sample(opts, min(3, len(opts)))
        pick = [max(offered, key=lambda o: EV.quick_value(o["ops"], st, ctx, ed))]
    if not pick:
        return True
    st["ev_log"].append((anc["id"], pick[0]["key"]))
    return _apply_ops(pick[0]["ops"], ctx, st, rng)


def run_path(ctx, types, seed):
    rng = random.Random(seed)
    st = {"deck": list(ctx["deck"]), "hp": ctx["hp"], "gold": ctx["gold"], "relics": list(ctx["relics"]),
          "cards": 0, "upgrades": 0, "relic_n": 0, "removed": 0, "ni": 0, "ei": 0, "died_at": None,
          "potions": list(ctx["potions"]), "pot_odds": ctx.get("pot_odds0", 0.4), "pots_used": 0, "maxhp": ctx["maxhp"],
          "bag_i": {},
          "pot_slots": ctx["pot_slots"], "evi": 0, "ev_log": [], "uodds": dict(ctx["uodds"])}
    if not _ancient(ctx, st, rng):
        st["died_at"] = 0
        return st, False, 0
    poverty = 0.75 if ctx["asc"] >= 3 else 1.0
    removal_cost = 100 if ctx["asc"] >= 6 else 75
    step = 50 if ctx["asc"] >= 6 else 25

    def hallway(fur=False):
        m = ctx["normals"][st["ni"] % len(ctx["normals"])]
        m = one_hp(m) if fur else m
        st["ni"] += 1
        if not _fight(ctx, st, rng, m, "normal"):
            return False
        st["gold"] += int(rng.randint(10, 20) * poverty)
        _reward(ctx, st, rng, "normal")
        return True

    for i, t in enumerate(types):
        fur = t.endswith("_fur")               # a Fur Coat room: every enemy has 1 HP
        t = t[:-4] if fur else t
        if t == "unknown":                     # the game's ? room roll
            u = st["uodds"]
            r = rng.random()
            t = "event"
            acc = 0.0
            for kind in ("monster", "treasure", "shop"):
                acc += u[kind]
                if r <= acc:
                    t = kind
                    break
            base = {"monster": 0.1, "treasure": 0.02, "shop": 0.03}
            for kind in base:
                u[kind] = base[kind] if kind == t else u[kind] + base[kind]
        if t == "monster":
            ok = hallway(fur)
        elif t == "elite":
            m = ctx["elites"][st["ei"] % len(ctx["elites"])]
            m = one_hp(m) if fur else m
            st["ei"] += 1
            ok = _fight(ctx, st, rng, m, "elite")
            if ok:
                st["gold"] += int(rng.randint(35, 45) * poverty)
                _relic(ctx, st, rng)
                _reward(ctx, st, rng, "elite")
                if "RELIC.BLACK_STAR" in st["relics"]:          # an extra relic from every elite
                    _relic(ctx, st, rng)
                if "RELIC.WHITE_STAR" in st["relics"]:          # an extra (rare) card reward from every elite
                    _reward(ctx, st, rng, "elite")
                if "RELIC.SWORD_OF_STONE" in st["relics"]:      # 5 elites: Sword of Stone becomes Sword of Jade
                    done = int(((ctx.get("props") or {}).get("RELIC.SWORD_OF_STONE") or {}).get("ElitesDefeated") or 0)
                    if done + st["ei"] >= 5:
                        st["relics"][st["relics"].index("RELIC.SWORD_OF_STONE")] = "RELIC.SWORD_OF_JADE"
        elif t == "rest_site":
            ok = True
            if st["hp"] < st["maxhp"] * 0.55:
                st["hp"] = min(st["maxhp"], st["hp"] + int(st["maxhp"] * 0.3)
                               + (15 if "RELIC.REGAL_PILLOW" in st["relics"] else 0))
            else:
                _upgrade(ctx, st)
        elif t == "shop":
            ok = True
            cost = removal_cost + step * st["removed"]
            if st["gold"] >= cost:
                w = _worst_card(ctx, st)
                if w is not None:
                    st["deck"].pop(w)
                    st["gold"] -= cost
                    st["removed"] += 1
            offer = [rng.choice(ctx["pool"][r]) for r in ("Common", "Common", "Uncommon", "Uncommon", "Rare")]
            buy = [k for k in offer if PRICE[ctx["rarity"][k]] <= st["gold"] and ctx["value"].get(k, 0) > 1.5]
            if buy:
                k = max(buy, key=lambda x: ctx["value"].get(x, 0))
                st["deck"].append(A.added((k, False), st["relics"]))
                st["gold"] -= PRICE[ctx["rarity"][k]]
                st["cards"] += 1
        elif t == "treasure":
            ok = True
            _relic(ctx, st, rng)
            st["gold"] += rng.randint(20, 40)
        elif t == "event":
            ok = _event(ctx, st, rng, i)
        else:
            ok = True
        if not ok:
            st["died_at"] = i
            return st, False, 0
    hp_before = st["hp"]
    st["pots_at_boss"] = len(st["potions"])
    for b in ctx["bosses"]:
        if not _fight(ctx, st, rng, b, "boss"):
            st["died_at"] = len(types)
            return st, True, hp_before
    return st, True, hp_before


def _job(args):
    ctx, types, seeds = args
    if ctx.get("beam") is not None:
        S.BOT_BEAM = ctx["beam"]            # the app's combat bot setting (worker processes are single-threaded)
    out = []
    for sd in seeds:
        st, reached, hp_before = run_path(ctx, types, sd)
        out.append((reached, st["died_at"] is None, hp_before, st["hp"], st["relic_n"], st["cards"],
                    st["upgrades"], st["removed"], st["gold"], st["died_at"], st["pots_used"],
                    st.get("pots_at_boss", 0), st["ev_log"]))
    return out


def _event_stats(o, k):
    """Which events runs met on this path and what they chose: [(event id, times met / runs, Counter(choice))]."""
    met = collections.defaultdict(collections.Counter)
    order = {}
    for x in o:
        for j, (eid, key) in enumerate(x[12]):
            met[eid][key] += 1
            order[eid] = min(order.get(eid, 99), j)
    return [(eid, sum(c.values()) / k, c) for eid, c in sorted(met.items(), key=lambda kv: order[kv[0]])]


def plan(save, analysis=None, n=N_RUNS, log=print, stop=lambda: False):
    n = A.scaled(n) if n == N_RUNS else n
    analysis = analysis if analysis is not None else A.load(int(save.get("ascension", 0) or 0))
    ctx = build_context(save, analysis)
    paths, nodes = all_paths(save)
    if not paths:
        return None
    S._init_pools()
    # too many paths: keep the most promising by the quick heuristic, plus the best from each first step
    if len(paths) > MAX_PATHS:
        import sts_guide
        quick = sts_guide.routes(save, ctx["hp"], ctx["maxhp"], ctx["gold"], None, ctx["asc"])
        keep = [tuple(x[1]) for x in quick[0]][:MAX_PATHS] if quick else []
        firsts = {}
        for pth in paths:
            firsts.setdefault(pth[0], pth)
        keep += [tuple(v) for v in firsts.values()]
        paths = [list(x) for x in dict.fromkeys(keep)][:MAX_PATHS + len(firsts)]
    fur = ctx.get("fur") or set()
    types = [[nodes[k]["type"] + ("_fur" if k in fur and nodes[k]["type"] in ("monster", "elite") else "") for k in pth]
             for pth in paths]
    chunk = 40
    jobs = []
    for pi, ts in enumerate(types):
        for c0 in range(0, n, chunk):
            jobs.append((pi, (ctx, ts, list(range(1000 + c0, 1000 + min(n, c0 + chunk))))))
    t0 = time.time()
    res = collections.defaultdict(list)
    with A.Runner(log) as run:
        if run.pool:
            outs = list(run.pool.map(_job, [j for _, j in jobs], chunksize=1))
        else:
            outs = [_job(j) for _, j in jobs]
    for (pi, _), o in zip(jobs, outs):
        res[pi] += o
    rows = []
    for pi, pth in enumerate(paths):
        o = res[pi]
        k = len(o)
        reached = [x for x in o if x[0]]
        wins = [x for x in o if x[1]]
        deaths = collections.Counter(nodes[pth[x[9]]]["type"] if x[9] is not None and x[9] < len(pth) else "boss"
                                     for x in o if not x[1])
        rows.append({
            "path": pth, "ids": [nodes[q]["id"] + ROOM_SYM.get(nodes[q]["type"], "?") for q in pth],
            "counts": collections.Counter(nodes[q]["type"] for q in pth),
            "p_reach": len(reached) / k, "p_win": len(wins) / k,
            "hp_boss": sum(x[2] for x in reached) / max(1, len(reached)),
            "hp_after": sum(x[3] for x in wins) / max(1, len(wins)),
            "relics": sum(x[4] for x in o) / k, "cards": sum(x[5] for x in o) / k,
            "upgrades": sum(x[6] for x in o) / k, "removed": sum(x[7] for x in o) / k,
            "gold": sum(x[8] for x in o) / k, "deaths": dict(deaths),
            "pots_used": sum(x[10] for x in o) / k,
            "pots_boss": sum(x[11] for x in reached) / max(1, len(reached)),
            "events": _event_stats(o, k)})
    # main score: chance to beat the boss; then HP left and power gained for the next act
    for r in rows:
        r["score"] = r["p_win"] * 100 + 0.08 * r["hp_after"] * r["p_win"] + 1.5 * r["relics"] + 0.4 * r["upgrades"]
    rows.sort(key=lambda r: -r["score"])
    log(f"Routes: {len(paths)} paths x {n} runs simulated in {time.time() - t0:.0f}s")
    ev_names, opt_titles = {}, {}
    ed = ctx.get("ev") or {}
    for q in ed.get("queue", []):
        ev_names[q["id"]] = q["name"]
        for o in q["options"]:
            opt_titles[(q["id"], o["key"])] = o["title"]
    if ed.get("ancient"):
        a = ed["ancient"]
        ev_names[a["id"]] = f"{a['name']} (Ancient)"
        for o in a["options"]:
            opt_titles[(a["id"], o["key"])] = o["title"]
    return {"rows": rows, "ctx": {k: ctx[k] for k in ("hp", "maxhp", "gold", "asc", "act", "pot_slots")},
            "ev_names": ev_names, "opt_titles": opt_titles, "ev_ok": bool(ed.get("queue")),
            "ancient_pending": bool(ed.get("ancient_pending")),
            "next_events": [q["name"] for q in ed.get("queue", [])
                            if EV.allowed({k: v for k, v in q["allow"].items() if k in ("act", "never")},
                                          ed.get("act", 0), 9999, 9999, 9999, 9)][:6],
            "potions": [ctx["pot_names"].get(x, x) + ("" if _modelled(x) else " (not modelled)") for x in ctx["potions"]],
            "n": n,
            "has_analysis": analysis is not None, "boss": ctx["boss_names"]}


def report(pl):
    if not pl:
        return "No map found in the save (are you on a map screen?).\n"
    c = pl["ctx"]
    rows = pl["rows"]
    L = [f"ROUTE SIMULATION - act {c['act'] + 1}, ascension {c['asc']}, HP {c['hp']}/{c['maxhp']}, gold {c['gold']}, "
         f"boss: {', '.join(pl['boss'])}",
         f"{len(rows)} paths x {pl['n']} simulated runs each, using your deck, relics and the actual upcoming fights.",
         f"Potions carried: {', '.join(pl.get('potions') or ['none'])} ({c.get('pot_slots', '?')} slots); "
         "saved for elites/boss, used early if in danger.", ""]
    if not pl["has_analysis"]:
        L.append("(No tier-list analysis for this ascension yet: card picks use rarity only. Run it on the Tier lists tab.)")
        L.append("")
    best_first = {}
    for r in rows:
        best_first.setdefault(r["ids"][0], r)
    top = rows[0]
    L.append(f"RECOMMENDED NEXT ROOM: {top['ids'][0]}   (beats the boss in {top['p_win'] * 100:.0f}% of runs)")
    if pl.get("ev_ok"):
        L.append(f"Upcoming events in your save's order: {', '.join(pl['next_events'])}" +
                 (" ..." if len(pl["next_events"]) >= 6 else ""))
        ev_lines = []
        for eid, freq, c in top.get("events", []):
            if freq < 0.05:
                continue
            tot = sum(c.values())
            picks = ", ".join(f"{pl['opt_titles'].get((eid, key), key)} {v / tot * 100:.0f}%" for key, v in c.most_common(2))
            ev_lines.append(f"  {pl['ev_names'].get(eid, eid):28} met in {freq * 100:3.0f}% of runs -> {picks}")
        if ev_lines:
            L.append("Events / blessing on the recommended path (what the runs chose):")
            L += ev_lines
    L.append("Best path from each room you can go to next:")
    for first, r in sorted(best_first.items(), key=lambda x: -x[1]["score"]):
        L.append(f"  {first:6}  win {r['p_win'] * 100:5.1f}%   reach boss {r['p_reach'] * 100:5.1f}%   "
                 f"HP at boss {r['hp_boss']:4.0f}   HP after {r['hp_after']:4.0f}")
    L.append("")
    L.append(f"{'#':>2} {'win%':>5} {'reach%':>6} {'HP@boss':>7} {'HPafter':>7} {'relics':>6} {'cards':>5} "
             f"{'upg':>4} {'gold':>5} {'pots':>9}  rooms / where runs died")
    for i, r in enumerate(rows[:12], 1):
        cn = r["counts"]
        mix = f"{cn['elite']}E {cn['monster']}M {cn['unknown']}? {cn['rest_site']}R {cn['shop']}$ {cn['treasure']}T"
        died = ", ".join(f"{k} {v / pl['n'] * 100:.0f}%" for k, v in sorted(r["deaths"].items(), key=lambda x: -x[1]))
        L.append(f"{i:>2} {r['p_win'] * 100:5.1f} {r['p_reach'] * 100:6.1f} {r['hp_boss']:7.0f} {r['hp_after']:7.0f} "
                 f"{r['relics']:6.1f} {r['cards']:5.1f} {r['upgrades']:4.1f} {r['gold']:5.0f} "
                 f"{r['pots_used']:4.1f}/{r['pots_boss']:3.1f}  {mix}   died: {died or '-'}")
        L.append(f"     {' > '.join(r['ids'])}")
    L.append("")
    L.append("How it works: each run fights the real upcoming encounters with your deck (HP carries over), takes card")
    L.append("rewards the analysis rates well, gets relics from elites/chests, heals or upgrades at rests, removes a card")
    L.append("at shops, drinks potions sensibly, then fights the boss. ? rooms and events are approximated and the bot")
    L.append("plays greedily, so compare paths with each other rather than trusting the absolute %.")
    L.append("pots = potions drunk on the way / potions still held at the boss.")
    L.append("Events: set your own choice for any event (or the Ancient blessing) on the Events tab and the runs will")
    L.append("follow it; otherwise each run picks what's worth most for its own HP, gold and deck at that moment.")
    return "\n".join(L)


if __name__ == "__main__":
    sv = R.load_save(R.find_current_save())
    print(report(plan(sv)))
