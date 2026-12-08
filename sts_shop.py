"""Shop advisor: what to buy with the gold you have.

You list what the merchant sells (usually 7 cards, 3 relics, 3 potions and a card removal whose price
goes up each time). Each item is simulated in YOUR deck at your act and ascension:
  * cards / relics / the removal: HP saved per fight x the fights left in your run
  * potions: HP saved in one elite or boss fight (they're used once)
  * relics with no combat effect: estimated from MetaBot win rates, scaled by how MetaBot and the
    simulation agree on the relics both cover
Then every affordable combination is checked (potion slots respected) and the best bundle is
re-simulated as a whole. Prices default to the game's (cards 50/75/150, relics 175/225/275, shop
relics 200, potions 50/75/100; removal 75+25 per use, 100+50 at A6+), but type the real ones.
"""
import difflib
import itertools
import math
import statistics

import sts_analysis as A
import sts_gamedata as G
import sts_metabot as MB
import sts_save_reader as R
import sts_sim as S

N = 400
CARD_PRICE = {"Common": 50, "Uncommon": 75, "Rare": 150}
RELIC_PRICE = {"Common": 175, "Uncommon": 225, "Rare": 275, "Shop": 200}
POTION_PRICE = {"Common": 50, "Uncommon": 75, "Rare": 100}


def removal_price(save):
    asc = int(save.get("ascension", 0) or 0)
    used = (save["players"][0].get("extra_fields") or {}).get("card_shop_removals_used", 0)
    return (100 + 50 * used) if asc >= 6 else (75 + 25 * used)


def default_price(gd, kind, key):
    if kind == "card":
        return CARD_PRICE.get(gd["cards"][key]["rarity"], 75)
    if kind == "relic":
        return RELIC_PRICE.get(gd["relics"][key].get("rarity"), 200)
    if kind == "potion":
        return POTION_PRICE.get(gd["potions"][key].get("rarity"), 75)
    return 0


def catalog(gd, char="defect"):
    """Everything a merchant can sell: (kind, id, display name, rarity)."""
    out = []
    for k, c in gd["cards"].items():
        if c["pool"] in (char, "colorless") and c["rarity"] in ("Common", "Uncommon", "Rare"):
            out.append(("card", k, c["name"], c["rarity"]))
    for k, r in gd["relics"].items():
        if r.get("rarity") in ("Common", "Uncommon", "Rare", "Shop"):
            out.append(("relic", k, r["name"], r["rarity"]))
    for k, p in gd["potions"].items():
        if p.get("rarity") in ("Common", "Uncommon", "Rare"):
            out.append(("potion", k, p["name"], p["rarity"]))
    return sorted(out, key=lambda x: x[2])


def search(cat, text, limit=14):
    t = text.strip().lower().rstrip("+").strip()
    if not t:
        return []
    starts = [x for x in cat if x[2].lower().startswith(t)]
    inside = [x for x in cat if t in x[2].lower() and x not in starts]
    hits = starts + inside
    if len(hits) < 3:
        names = {x[2].lower(): x for x in cat}
        hits += [names[n] for n in difflib.get_close_matches(t, list(names), 5, 0.6) if names[n] not in hits]
    return hits[:limit]


def fights_left(save):
    """Rough number of fights left in the run (this act's remaining rows + 15 per later act)."""
    act = save.get("current_act_index", 0)
    a = save["acts"][act]
    height = (a.get("saved_map") or {}).get("height", 15)
    vis = save.get("visited_map_coords") or []
    row = vis[-1]["row"] if vis else 0
    return max(4.0, 0.55 * max(0, height - row) + 1 + 15 * max(0, 2 - act))


def shops_ahead(save):
    """Merchants you can still visit: on the best route left this act, ? rooms on it, and acts still to come."""
    act = save.get("current_act_index", 0)
    out = {"this_act": 0, "unknown": 0, "later_acts": max(0, 2 - act), "act": act}
    m = R.parse_map(save)
    if not m:
        return out
    cur, nxt = R.current_and_next(m)
    nodes = m["nodes"]
    memo = {}

    def best(k):                       # most shops (then most ? rooms) on any path from k to the boss
        if k not in memo:
            n = nodes[k]
            kids = [best(c) for c in n["children"] if c in nodes]
            b = max(kids, default=(0, 0))
            memo[k] = (b[0] + (n["type"] == "shop"), b[1] + (n["type"] == "unknown"))
        return memo[k]
    b = max((best(k) for k in nxt if k in nodes), default=(0, 0))
    out["this_act"], out["unknown"] = b
    return out


SHOP_ABSORB = 200      # a shop visit usefully takes ~200 gold (a removal + one good item)


def leftover_value(rate, gold_left, outlook):
    """HP-equivalent value of gold you keep. Worth more with shops still ahead; worth nothing after the last one.
    Future shops are discounted: their stock is unknown and fewer fights are left by then (later acts more so)."""
    w_this = outlook["this_act"] + 0.08 * outlook["unknown"]     # each ? room has a small chance of being a shop
    w_later = 1.6 * outlook["later_acts"]                         # you usually pass 1-2 merchants per act
    cap = SHOP_ABSORB * (w_this + w_later)
    if cap <= 0 or gold_left <= 0:
        return 0.0
    disc = (0.65 * w_this + 0.4 * w_later) / (w_this + w_later)
    return rate * disc * cap * (1 - math.exp(-gold_left / cap))


def _mb_slope(gd, analysis):
    """HP/fight per MetaBot win-rate point, fitted on relics both sources cover."""
    mb = MB.adjusted(gd)
    sim = (analysis or {}).get("relics") or {}
    pts = [(mb[k]["delta"], v["sim"]) for k, v in sim.items() if k in mb and mb[k]["conf"] > 0.3]
    if len(pts) < 8:
        return 0.15, mb
    xs, ys = zip(*pts)
    vx = statistics.pvariance(xs)
    if vx <= 0:
        return 0.15, mb
    mx, my = statistics.mean(xs), statistics.mean(ys)
    slope = sum((x - mx) * (y - my) for x, y in pts) / len(pts) / vx
    return max(0.02, slope), mb


def _modelled(pid):
    try:
        return bool(S.tmpl(pid))
    except Exception:
        return False


REMOVAL_CANDIDATES = 4    # the weakest cards in your deck worth simulating a removal of
FULL_PASS = 7             # items re-simulated at full precision after the quick look


def _with_n(job, n, seed=None):
    j = list(A._unpack(job))
    j[3] = n
    if seed is not None:
        j[4] = seed
    return tuple(j)


def evaluate(save, items, gold, removal_cost=None, removal=True, log=print):
    """items: [(kind, id, price, upgraded)] with kind card/relic/potion. Returns a result dict."""
    gd = G.load(lambda *a: None)
    S._init_pools()
    sc = A.save_context(save)
    asc = sc["asc"]
    analysis = A.load(asc)
    ctx = {"act": sc["act"], "maxhp": sc["maxhp"], "asc": asc}
    kw = dict(energy=sc["energy"], slots=sc["slots"], relics=sc["relics"], seed=61, relic_maxhp=False)
    deck = [(c, u) for c, u in sc["deck"] if c.split("@")[0] in gd["cards"]]
    p = save["players"][0]
    pots = [x["id"] for x in p.get("potions", [])]
    sozu = "RELIC.SOZU" in sc["relics"]                    # Sozu: you can't obtain potions at all
    free_slots = 0 if sozu else max(0, p.get("max_potion_slot_count", 3) - len(pots))
    F_raw = fights_left(save)
    F = (1 - 0.96 ** F_raw) / (1 - 0.96)   # later fights count less: the deck keeps improving
    removal_cost = removal_price(save) if removal_cost is None else removal_cost
    slope, mb = _mb_slope(gd, analysis)

    fixed = {c for c, _ in deck if {"Eternal", "Unplayable"} & set(G.card_keywords(gd["cards"][c.split("@")[0]]))}
    # removal: only the few weakest candidates are worth simulating (curses/statuses, then basics, then the lowest-rated)
    card_val = (analysis or {}).get("cards", {})

    def weakness(cu):
        c = gd["cards"][cu[0].split("@")[0]]
        junk = 0 if c["type"] in ("Curse", "Status") else 1 if c["rarity"] == "Basic" else 2
        return (junk, card_val.get(cu[0].split("@")[0], {}).get("sim", 0.0) + (0.5 if cu[1] else 0.0))
    rem_cands = sorted({cu for cu in deck if cu[0] not in fixed}, key=weakness)[:REMOVAL_CANDIDATES]
    n_full = max(100, int(N * A.precision_scale()))
    n_quick = max(60, n_full // 4) if A.screening() else n_full
    jobs = [A.job(deck, ctx, n_quick, **kw)]   # same fights as every item: paired comparison
    plan = []
    for kind, key, price, up in items:
        if kind == "card":
            jobs.append(A.job(A.with_added(deck, [(key, up)], sc["relics"]), ctx, n_quick, **kw))
            plan.append(("card", key, price, up, len(jobs) - 1))
        elif kind == "relic" and gd["relics"][key]["class"] in S.SIM_RELICS:
            r = dict(kw, relics=tuple(sc["relics"]) + (key,), relic_maxhp=True)
            jobs.append(A.job(deck, ctx, n_quick, **r))
            plan.append(("relic", key, price, up, len(jobs) - 1))
        elif kind == "relic":
            plan.append(("relic?", key, price, up, None))
        elif kind == "potion":
            plan.append(("potion", key, price, up, None))
    rem_idx = []
    if removal:
        for cu in rem_cands:
            d = list(deck)
            d.remove(cu)
            jobs.append(A.job(d, ctx, n_quick, **kw))
            rem_idx.append((cu, len(jobs) - 1))
    # potions: one elite/boss fight with vs without
    pot_items = [x for x in plan if x[0] == "potion"]
    pk = dict(kw, kinds=("elite", "boss"))
    pot_base = None
    if pot_items and not sozu:
        jobs.append(A.job(deck, ctx, n_full, **pk))
        pot_base = len(jobs) - 1
        for i, x in enumerate(plan):
            if x[0] == "potion" and _modelled(x[1]):     # unmodelled potions get no simulation (value unknown)
                jobs.append(A.job(deck + [(x[1], False)], ctx, n_full, **pk))
                plan[i] = x[:4] + (len(jobs) - 1,)
    weights = A.act_plan(save)             # cards/relics stay in your deck: this act's remaining fights + next act
    with A.Runner(log) as run:
        out, _ = A.map_acts(run, lambda a: A.at_act(jobs, a), weights,
                            "Shop: quick look at every item" if n_quick < n_full else "Shop items")
        out = list(out)
        screened = set()
        if n_quick < n_full:
            # 2nd pass at full precision, only for items that could make the bundle
            q = [(out[0] - out[j], j) for kind, key, price, up, j in plan if kind in ("card", "relic") and j is not None]
            q += [(out[0] - out[j], j) for cu, j in rem_idx]
            q.sort(reverse=True)
            keep = {j for v, j in q[:FULL_PASS] if v > -1.0} | {j for v, j in q[:2]}
            idx = sorted(keep)
            if idx:
                # only the fights the quick look didn't run (new seed), then combined with the quick ones
                extra = n_full - n_quick
                again = [_with_n(jobs[0], extra, kw["seed"] + 1)] + [_with_n(jobs[j], extra, kw["seed"] + 1) for j in idx]
                out2, _ = A.map_acts(run, lambda a: A.at_act(again, a), weights, "Shop: full precision for the contenders")
                full = lambda q, x: (q * n_quick + x * extra) / n_full
                # rescale the full-precision results onto the quick baseline so both sets compare
                shift = out[0] - full(out[0], out2[0])
                for j, v in zip(idx, out2[1:]):
                    out[j] = full(out[j], v) + shift
                screened = {j for v, j in q} - keep
    base = out[0]
    rows = []
    for kind, key, price, up, j in plan:
        if kind in ("card", "relic"):
            per = base - out[j]
            run_v = per * F
            note = f"{per:+.1f} HP/fight" + (" (quick look)" if j in screened else "")
        elif kind == "relic?":
            d = mb.get(key, {}).get("delta")
            per = (d or 0) * slope
            run_v = per * F
            note = (f"~{per:+.1f} HP/fight (no combat effect: from MetaBot {d:+.1f} pts)" if d is not None
                    else "no combat effect and no MetaBot data: value unknown")
        else:
            ok = j is not None
            per = (out[pot_base] - out[j]) if ok else 0.0
            run_v = per
            note = f"{per:+.1f} HP in one elite/boss fight" if ok else "effect not modelled (value unknown)"
            if sozu:
                per = run_v = 0.0
                note = "Sozu: you can't obtain potions"
        name = (gd["cards"].get(key) or gd["relics"].get(key) or gd["potions"].get(key))["name"] + ("+" if up else "")
        rows.append({"kind": kind.rstrip("?"), "id": key, "name": name, "price": price, "per": per,
                     "value": run_v, "note": note, "up": up})
    best_rem = None
    if rem_idx:
        cu, j = max(rem_idx, key=lambda x: base - out[x[1]])
        per = base - out[j]
        best_rem = {"kind": "removal", "id": cu[0], "name": f"Remove {gd['cards'][cu[0].split('@')[0]]['name']}{'+' if cu[1] else ''}",
                    "price": removal_cost, "per": per, "value": per * F, "note": f"{per:+.1f} HP/fight", "card": cu}
        rows.append(best_rem)
    # value of keeping gold: depends on the merchants still ahead (this act's map, later acts)
    outlook = shops_ahead(save)
    pos = [r for r in rows if r["value"] > 0 and r["price"] > 0]
    rate = (sum(r["value"] for r in pos) / sum(r["price"] for r in pos)) if pos else 0.1   # what gold buys in a shop
    keep = lambda left: leftover_value(rate, left, outlook)
    # Maw Bank: 12 gold every floor until you buy anything - the first purchase costs you that income
    maw = 0.0
    for r in p.get("relics") or []:
        if r.get("id") == "RELIC.MAW_BANK" and not any(x.get("name") == "HasItemBeenBought" and x.get("value")
                                                         for x in (r.get("props") or {}).get("bools") or []):
            vis = save.get("visited_map_coords") or [{}]
            floors = max(0, 16 - int(vis[-1].get("row", 0) or 0)) + 17 * outlook.get("later_acts", 0)
            maw = leftover_value(rate, 12 * floors, outlook)
    # best affordable bundle
    cands = [r for r in rows if r["value"] > 0]
    best = ((), keep(gold))
    for k in range(1, len(cands) + 1):
        for combo in itertools.combinations(cands, k):
            cost = sum(r["price"] for r in combo)
            if cost > gold or sum(1 for r in combo if r["kind"] == "potion") > free_slots:
                continue
            v = sum(r["value"] for r in combo) + keep(gold - cost) - maw
            if v > best[1]:
                best = (combo, v)
    bundle = list(best[0])
    left = gold - sum(r["price"] for r in bundle)
    # positive items the bundle skipped to keep gold: worth it if you'd rather spend than save
    spare = [r for r in sorted(cands, key=lambda r: -r["value"]) if r not in bundle and r["price"] <= left
             and not (r["kind"] == "potion" and sum(1 for b in bundle if b["kind"] == "potion") >= free_slots)]
    proj = None
    if bundle:
        d = list(deck)
        rel = tuple(sc["relics"])
        for r in bundle:
            if r["kind"] == "card":
                d.append(A.added((r["id"], r.get("up", False)), sc["relics"]))
            elif r["kind"] == "removal":
                d.remove(r["card"])
            elif r["kind"] == "relic" and gd["relics"][r["id"]]["class"] in S.SIM_RELICS:
                rel = rel + (r["id"],)
        with A.Runner(log) as run:
            pj = [A.job(d, ctx, n_full, **dict(kw, relics=rel, relic_maxhp=True)), A.job(deck, ctx, n_full, **kw)]
            pr, _ = A.map_acts(run, lambda a: A.at_act(pj, a), weights)
            proj = base - (pr[1] - pr[0])      # same fights for before/after, expressed on the base scale
    return {"rows": rows, "bundle": bundle, "gold": gold, "base": base, "proj": proj, "F": F_raw, "F_eff": F, "maw_bank": maw,
            "weights": [(it[0] + 1, it[1]) for it in weights], "outlook": outlook, "left": left, "left_value": keep(left), "spare": spare, "gold_rate": rate,
            "free_slots": free_slots, "removal_cost": removal_cost, "asc": asc, "act": sc["act"],
            "slope": slope, "has_analysis": analysis is not None}


def gold_outlook(res):
    o, left = res["outlook"], res["left"]
    acts = {1: "act 3", 2: "acts 2 and 3"}.get(o["later_acts"], "")
    lines = []
    if o["this_act"]:
        lines.append(f"Shops still reachable this act: {o['this_act']} on your best route"
                     + (f" (+{o['unknown']} ? rooms that might be one)" if o["unknown"] else "") + ".")
    else:
        lines.append("No more shops on your map this act" + (f" (only {o['unknown']} ? rooms, each a small chance of a shop)"
                                                              if o["unknown"] else "") + ".")
    if o["later_acts"]:
        lines.append(f"Gold carries over: you keep {left} gold for {acts}"
                     + ("" if o["this_act"] else " - the next merchant is probably next act") + ".")
        lines.append(f"Keeping it is worth ~{res['left_value']:.0f} now (future shops have unknown stock and fewer fights "
                     "left, so saved gold counts for less than gold spent well today).")
    elif not o["this_act"]:
        lines.append(f"This is your LAST shop of the run: leftover gold ({left}) is worth nothing - "
                     "buy anything with positive value.")
    if res.get("spare"):
        lines.append("Also positive, if you'd rather spend than save: "
                     + ", ".join(f"{r['name']} ({r['price']}g, {r['value']:+.0f})" for r in res["spare"][:4]) + ".")
    return lines


def report(res):
    L = [f"SHOP ADVICE - act {res['act'] + 1}, ascension {res['asc']}, {res['gold']} gold, "
         f"{res['free_slots']} free potion slot(s), ~{res['F']:.0f} fights left in the run",
         f"Your deck now loses {res['base']:.1f} HP per fight (simulated: "
         + " + ".join(f"act {a} {w * 100:.0f}%" for a, w in res.get("weights", [])) + " of the fights it will face).", ""]
    b = res["bundle"]
    if b:
        cost = sum(r["price"] for r in b)
        L.append(f"BUY: {', '.join(r['name'] for r in b)}   ({cost} gold, {res['gold'] - cost} left)")
        if res["proj"] is not None:
            L.append(f"  -> after shopping the deck loses ~{res['proj']:.1f} HP per fight "
                     f"(now {res['base']:.1f}, {res['base'] - res['proj']:+.1f})")
    else:
        L.append("BUY: nothing - none of these is worth its price for your deck right now (keep the gold).")
    if res["free_slots"] == 0 and any(r["kind"] == "potion" for r in res["rows"]):
        L.append("  (Potions left out of the bundle: your potion slots are full - drink or discard one first.)")
    if "outlook" in res:
        L.append("")
        L += ["  " + x for x in gold_outlook(res)]
    L.append("")
    L.append(f"{'value':>7} {'price':>5} {'val/100g':>8}  item")
    for r in sorted(res["rows"], key=lambda r: -r["value"]):
        vpg = r["value"] / max(1, r["price"]) * 100
        mark = "*" if r in b else " "
        L.append(f"{r['value']:7.1f} {r['price']:5} {vpg:8.1f} {mark} {r['kind']:7} {r['name']:24} {r['note']}")
    L.append("")
    L.append(f"value = HP saved over the rest of the run (cards/relics/removal: per fight x ~{res.get('F_eff', res['F']):.0f} effective")
    L.append("fights - later fights count less as your deck improves; potions: one hard")
    L.append("fight). * = in the recommended bundle. Items aren't fully independent (two block cards help less than")
    L.append("twice one), so the bundle is re-simulated as a whole above. Differences under ~1 HP/fight are noise.")
    if not res["has_analysis"]:
        L.append("(Run the Tier lists analysis for this ascension to improve the MetaBot conversion for non-combat relics.)")
    return "\n".join(L)
