"""Statistical analysis: simulated card values, synergies, best deck, potion values, tier lists,
and live deck advice for the current save. Defect is simulated card-by-card; other characters
get MetaBot-only tier lists.

    python sts_analysis.py [--asc N]  # full Defect analysis (~8 min on all cores); default = your save's ascension
    python sts_analysis.py --deck     # simulated advice for the current run
"""
import concurrent.futures as CF
import json
import os
import statistics
import sys
import time

import sts_gamedata as G
import sts_home
import sts_metabot as MB
import sts_pool
import sts_sim as S

SIM_VERSION = 7   # 7: turn-planning bot, 17 more relics; 6: colorless cards modelled, real upcoming encounters, enchantments, retuned bot
HERE = os.path.dirname(os.path.abspath(__file__))
N_CARD, N_PAIR, N_DECK, N_POTION, N_LIVE, N_RELIC = 600, 500, 400, 600, 400, 600
# deck simulation with screening: everything gets a quick look, then full precision only for what the Deck page
# shows up top (best adds and upgrades, the best cuts and your most needed cards); the rest keep the quick numbers
LIVE_FULL = {"add": 8, "upgrade": 5, "cut": 3, "key": 6}
CORE_RELICS = {"CrackedCore", "InfusedCore", "PollinousCore"}
OUT_OF_COMBAT_DOWNSIDE = {"Ectoplasm", "Sozu", "SealOfGold", "PumpkinCandle", "BloodSoakedRose", "WhisperingEarring",
                          "PrismaticGem", "BigMushroom", "RoyalPoison"}


CHARACTERS = ("defect", "ironclad", "silent", "necrobinder", "regent")
CHAR_HP = {"defect": 75, "ironclad": 80, "silent": 70, "necrobinder": 66, "regent": 75}   # starting max HP


def out_path(asc, char="defect"):
    return os.path.join(str(sts_home.DATA), f"analysis_{char}_a{asc}.json")


def save_character():
    """'defect', 'ironclad', ... for the run in progress (defect if none)."""
    try:
        p = R.find_current_save()
        if p:
            c = R.load_save(p)["players"][0].get("character_id") or ""
            c = c.split(".")[-1].lower()
            return c if c in CHARACTERS else "defect"
    except Exception:
        pass
    return "defect"


def character_of(save):
    """'defect', 'ironclad', ... for a loaded save."""
    c = ((save.get("players") or [{}])[0].get("character_id") or "").split(".")[-1].lower()
    return c if c in CHARACTERS else "defect"


def save_ascension():
    """Ascension of the run in progress (None if no run)."""
    try:
        import sts_save_reader as R
        p = R.find_current_save()
        return int(R.load_save(p).get("ascension", 0)) if p else None
    except Exception:
        return None


ASC_NOTES = {
    1: "Swarming Elites: ~60% more elites on each map",
    2: "Weary Traveler: Ancients heal only 80% of missing HP",
    3: "Poverty: 25% less gold from fights",
    4: "Tight Belt: one fewer potion slot",
    5: "Ascender's Bane: unremovable curse in your deck",
    6: "Inflation: card removal costs 100 (+50 each time) instead of 75 (+25)",
    7: "Scarcity: fewer rare and upgraded card rewards",
    8: "Tough Enemies: enemies have more HP",
    9: "Deadly Enemies: enemies hit harder",
    10: "Double Boss: two bosses at the end of act 3",
}


def asc_notes(asc):
    return [f"A{k} {v}" for k, v in ASC_NOTES.items() if k <= asc]


def _rm(deck, cid, n=1):
    d = list(deck)
    for _ in range(n):
        d.remove((cid, False))
    return d


def _basics(char):
    """The character's Strike and Defend ids (from its starter deck)."""
    ids = S.STARTER.get(char, [])
    strike = next((c for c in ids if "STRIKE" in c), None)
    defend = next((c for c in ids if "DEFEND" in c), None)
    return strike, defend


def contexts(asc=0, char="defect"):
    """Three representative decks to measure cards in: the starter (act 1), an act-2 deck and an act-3 deck.
    Defect's are hand-built; other characters get their most-picked cards on MetaBot (rarity order without it)."""
    if char != "defect":
        return _generic_contexts(asc, char)
    st = S.starter()
    a2 = _rm(st, "CARD.STRIKE_DEFECT", 2) + [(c, False) for c in (
        "CARD.BALL_LIGHTNING", "CARD.COLD_SNAP", "CARD.COOLHEADED", "CARD.GLACIER",
        "CARD.CHARGE_BATTERY", "CARD.COMPILE_DRIVER")]
    a3 = _rm(_rm(st, "CARD.STRIKE_DEFECT", 3), "CARD.DEFEND_DEFECT") + \
        [(c, True) for c in ("CARD.BALL_LIGHTNING", "CARD.COLD_SNAP", "CARD.GLACIER")] + \
        [(c, False) for c in ("CARD.COOLHEADED", "CARD.DEFRAGMENT", "CARD.LOOP", "CARD.SKIM",
                              "CARD.CHARGE_BATTERY", "CARD.HOLOGRAM", "CARD.CAPACITOR", "CARD.SWEEPING_BEAM")]
    bane = [("CARD.ASCENDERS_BANE", False)] if asc >= 5 else []
    return [
        {"name": "Act 1, starter deck", "act": 0, "maxhp": 75, "deck": st + bane, "w": 0.3, "asc": asc},
        {"name": "Act 2, orb deck", "act": 1, "maxhp": 80, "deck": a2 + bane, "w": 0.4, "asc": asc},
        {"name": "Act 3, focus engine", "act": 2, "maxhp": 85, "deck": a3 + bane, "w": 0.3, "asc": asc},
    ]


def _generic_contexts(asc, char):
    gd = G.load(lambda *a: None)
    st = S.starter(char)
    strike, defend = _basics(char)
    try:
        mb = MB.adjusted(gd)
    except Exception:
        mb = {}
    pool = [k for k, c in gd["cards"].items() if c["pool"] == char and c["rarity"] in ("Common", "Uncommon", "Rare")
            and S.tmpl(k).get("cover") == "full"]
    rank = {"Common": 0, "Uncommon": 1, "Rare": 2}
    # most-played first (MetaBot's confidence comes from pick rate), then the best win-rate delta, then rarity
    pool.sort(key=lambda k: (-round(mb[k]["conf"], 1) if k in mb else 0, -(mb[k]["delta"] if k in mb else 0),
                             rank[gd["cards"][k]["rarity"]], k))
    commons = [k for k in pool if gd["cards"][k]["rarity"] != "Rare"]
    a2 = _rm(st, strike, 2) + [(c, False) for c in commons[:6]] if strike else st + [(c, False) for c in commons[:6]]
    a3 = st
    if strike:
        a3 = _rm(a3, strike, 3)
    if defend:
        a3 = _rm(a3, defend)
    a3 = a3 + [(c, True) for c in pool[:3]] + [(c, False) for c in pool[3:11]]
    bane = [("CARD.ASCENDERS_BANE", False)] if asc >= 5 else []
    hp = CHAR_HP.get(char, 75)
    return [
        {"name": "Act 1, starter deck", "act": 0, "maxhp": hp, "deck": st + bane, "w": 0.3, "asc": asc},
        {"name": "Act 2, typical deck", "act": 1, "maxhp": hp + 5, "deck": a2 + bane, "w": 0.4, "asc": asc},
        {"name": "Act 3, built deck", "act": 2, "maxhp": hp + 10, "deck": a3 + bane, "w": 0.3, "asc": asc},
    ]


# ---------- parallel evaluation ----------
import threading as _threading

import sts_config as CFG

JOB_BEAM = None     # combat bot override for new jobs (None = the Settings depth, sts_config)
_tl = _threading.local()   # a per-thread override (the full analysis uses the fast bot without affecting other jobs)


def current_beam():
    b = getattr(_tl, "beam", None)
    if b is not None:
        return b
    return JOB_BEAM if JOB_BEAM is not None else CFG.beam()


def precision_scale():
    """Settings > Precision: multiplies how many fights each option gets."""
    return CFG.precision()


def scaled(n, minimum=40):
    return max(minimum, int(round(n * CFG.precision())))


def screening():
    return CFG.screening()


def _unpack(args):
    args = tuple(args) + (0, True)[len(args) - 9:] if len(args) < 11 else tuple(args)   # tolerate older callers
    args = args + (None, None)[len(args) - 11:] if len(args) < 13 else args
    args = args + (None,) if len(args) < 14 else args
    return args[:14]


def _job(args):
    deck, act, maxhp, n, seed, energy, slots, relics, kinds, asc, rmh, fights, mix, beam = _unpack(args)
    return S.evaluate(deck, act=act, n=n, seed=seed, maxhp=maxhp, energy=energy, slots=slots,
                      relics=relics, kinds=kinds, asc=asc, relic_maxhp=rmh, fights=fights, mix=mix, beam=beam)["hp_lost"]


def _job_full(args):
    """Like _job, but the whole result (HP lost per fight kind, win rate, turns)."""
    deck, act, maxhp, n, seed, energy, slots, relics, kinds, asc, rmh, fights, mix, beam = _unpack(args)
    return S.evaluate(deck, act=act, n=n, seed=seed, maxhp=maxhp, energy=energy, slots=slots,
                      relics=relics, kinds=kinds, asc=asc, relic_maxhp=rmh, fights=fights, mix=mix, beam=beam)


NEXT_ACT_FIGHTS = 15 * 0.6   # next act's fights, discounted: your deck changes before then and later fights count less


def _snake(cls):
    import re as _re
    return _re.sub(r"(?<!^)(?=[A-Z])", "_", cls).upper()


def save_fights(save, act):
    """(fights, kind mix) for an act, from the encounters your save has pre-rolled for it.

    fights: {kind: [(name, monsters)]} - the next upcoming hallway fights, elites and the actual boss(es);
    mix: how many of each kind you still face (bosses counted double: they decide the act)."""
    import sts_encounters as E
    asc = int(save.get("ascension", 0) or 0)
    enc = E.load(lambda *a: None)
    mons = enc["by_asc"][E.asc_key(asc)]
    by_snake = {_snake(k): k for k in enc["encounters"]}
    rooms = save["acts"][act].get("rooms", {}) if act < len(save["acts"]) else {}

    def fight(eid):
        cls = by_snake.get((eid or "").split(".", 1)[-1])
        e = enc["encounters"].get(cls) if cls else None
        if not e or not all(m in mons for m in e["monsters"]):
            return None
        return (cls, [dict(mons[m], name=m) for m in e["monsters"]])
    current = act == save.get("current_act_index", 0)
    nv = rooms.get("normal_encounters_visited", 0) if current else 0
    ev = rooms.get("elite_encounters_visited", 0) if current else 0
    nids = rooms.get("normal_encounter_ids", [])[nv:]
    eids = rooms.get("elite_encounter_ids", [])[ev:]
    if current:
        a = save["acts"][act]
        height = (a.get("saved_map") or {}).get("height", 15)
        vis = save.get("visited_map_coords") or []
        rows_left = max(0, height - (vis[-1]["row"] if vis else 0))
        n_norm, n_elite = round(0.45 * rows_left), round((0.15 if asc >= 1 else 0.1) * rows_left)
    else:
        n_norm, n_elite = 7, 4 if asc >= 1 else 3
    weak = [f for f in (fight(x) for x in nids[:max(0, 3 - nv)] if "_WEAK" in x) if f]
    normal = [f for f in (fight(x) for x in nids if "_WEAK" not in x) if f][:max(3, n_norm)]
    elite = [f for f in (fight(x) for x in eids) if f][:max(2, n_elite)]
    boss = [f for f in (fight(x) for x in (rooms.get("boss_id"), rooms.get("second_boss_id")) if x) if f]
    base = S.fights_for(act, asc)
    fl = {"weak": weak, "normal": normal or base.get("normal", []), "elite": elite or base.get("elite", []),
          "boss": boss or base.get("boss", [])[:1]}
    fl = {k: v for k, v in fl.items() if v}
    mix = [("weak", len(weak)), ("normal", max(1, n_norm) if current else n_norm), ("elite", n_elite),
           ("boss", 2 * max(1, len(boss)) if not current or rows_left <= 16 else 2)]
    return fl, mix


def act_plan(save):
    """[(act, weight, fights, mix)]: what a deck change is scored against - this act's remaining fights and the next
    act, each with your save's actual upcoming encounters (and boss) in realistic proportions."""
    plan = []
    for a, w in act_weights(save):
        try:
            fl, mix = save_fights(save, a)
        except Exception:
            fl, mix = None, None
        plan.append((a, w, fl, mix))
    return plan


def act_weights(save):
    """[(act index, weight)] a card/relic in your deck is valued over: this act's remaining fights + the next act.

    A card stays in your deck, and its worth shows mostly in later, harder fights (bosses especially), so scoring it
    against the current act's enemies only undervalues scaling cards like Echo Form and Ice Lance."""
    act = min(2, save.get("current_act_index", 0))
    a = save["acts"][act]
    height = (a.get("saved_map") or {}).get("height", 15)
    vis = save.get("visited_map_coords") or []
    row = vis[-1]["row"] if vis else 0
    w = [(act, max(1.0, 0.55 * max(0, height - row) + 1))]
    if act < 2:
        w.append((act + 1, NEXT_ACT_FIGHTS))
    tot = sum(x for _, x in w)
    return [(a_, x / tot) for a_, x in w]


def at_act(jobs, act, fights=None, mix=None):
    """The same simulation jobs against another act's enemies (act is field 1, fights/mix fields 11-12)."""
    out = []
    for j in jobs:
        j = _unpack(j)
        out.append((j[0], act) + tuple(j[2:11]) + (fights, mix, j[13]))
    return out


def map_acts(run, build, weights, label="", fn=None):
    """build(act) -> a job list (same order for every act). Runs every act's jobs in one parallel batch and returns,
    per job, the act-weighted HP lost per fight (plus the per-act values)."""
    jobs, spans = [], []
    for item in weights:
        act, w = item[0], item[1]
        js = build(act)
        if len(item) == 4:                    # an act_plan: the run's real fights for that act
            js = at_act(js, act, item[2], item[3])
        spans.append((len(jobs), len(js), act, w))
        jobs += js
    out = run.map(jobs, label, fn=fn) if fn else run.map(jobs, label)
    n = spans[0][1]
    combined = [sum(w * out[s0 + i] for s0, _, _, w in spans) for i in range(n)]
    per_act = {act: out[s0:s0 + ln] for s0, ln, act, _ in spans}
    return combined, per_act


class _Memo:
    """Results of fight batches already simulated this session, keyed on the exact job (deck, act, fights, seed, depth,
    ...). The simulator is seeded, so the same job gives the same answer: a second page of an event, the same deck at
    the next screen, or a re-ask reuses them instead of fighting again."""
    MAX = 6000

    def __init__(self):
        import collections
        import hashlib
        import threading
        self.d = collections.OrderedDict()
        self.lock = threading.Lock()
        self.hits = self.misses = 0
        self._h = hashlib.blake2b

    def key(self, job):
        return self._h(repr(_unpack(job)).encode(), digest_size=16).digest()

    def get(self, k):
        with self.lock:
            r = self.d.get(k)
            if r is not None:
                self.d.move_to_end(k)
            return r

    def put(self, k, r):
        with self.lock:
            self.d[k] = r
            self.d.move_to_end(k)
            while len(self.d) > self.MAX:
                self.d.popitem(last=False)


MEMO = _Memo()


class Runner:
    def __init__(self, log=print, workers=None):
        self.log = log
        self.workers = workers or CFG.threads()
        self.pool = None

    def __enter__(self):
        # PyPy workers when installed (about 2x faster, kept warm between runs), else a CPython process pool
        self.pool = sts_pool.Pool(self.workers, self.log)
        return self

    def __exit__(self, *a):
        if self.pool:
            self.pool.shutdown(wait=True)

    def map(self, jobs, label="", fn=None, cache=True):
        fn = fn or _job
        t0 = time.time()
        memo = cache and fn in (_job, _job_full)
        if memo:                                   # fight batches: reuse any already simulated this session
            jobs = list(jobs)
            keys = [MEMO.key(j) for j in jobs]
            full = [MEMO.get(k) for k in keys]
            todo = [i for i, r in enumerate(full) if r is None]
            res = self._run(_job_full, [jobs[i] for i in todo])
            for i, r in zip(todo, res):
                full[i] = r
                MEMO.put(keys[i], r)
            MEMO.hits += len(jobs) - len(todo)
            MEMO.misses += len(todo)
            out = [dict(r, by_kind=dict(r.get("by_kind") or {})) if fn is _job_full else r["hp_lost"] for r in full]
            if label:
                reused = f" ({len(jobs) - len(todo)} reused)" if len(todo) < len(jobs) else ""
                self.log(f"{label}: {len(todo)} decks simulated in {time.time() - t0:.0f}s{reused}")
            return out
        out = self._run(fn, jobs)
        if label:
            self.log(f"{label}: {len(jobs)} decks simulated in {time.time() - t0:.0f}s")
        return out

    def _run(self, fn, jobs):
        if not jobs:
            return []
        if self.pool:
            try:
                return list(self.pool.map(fn, jobs, chunksize=1))
            except Exception as e:  # pool could not start: go serial
                self.log(f"(parallel failed: {e}; running serially)")
                self.pool = None
        return [fn(j) for j in jobs]


def job(deck, ctx, n, seed=7, energy=3, slots=3, relics=("RELIC.CRACKED_CORE",), kinds=None, relic_maxhp=True,
        fights=None, mix=None):
    return (deck, ctx["act"], ctx["maxhp"], n, seed, energy, slots, tuple(relics), kinds, ctx.get("asc", 0),
            relic_maxhp, fights or ctx.get("fights"), mix or ctx.get("mix"), current_beam())


def sim_relics(gd):
    """Relic ids the simulator models (excluding the Cracked Core reference)."""
    return sorted(k for k, r in gd["relics"].items() if r["class"] in S.SIM_RELICS and r["class"] != "CrackedCore")


# ---------- candidates ----------
def defect_candidates(gd, char="defect"):
    out = []
    for k, c in gd["cards"].items():
        if c["pool"] == char and c["rarity"] in ("Common", "Uncommon", "Rare", "Ancient"):
            out.append(k)
        elif c["pool"] == "colorless" and c["rarity"] in ("Common", "Uncommon", "Rare") and \
                c["type"] in ("Attack", "Skill", "Power"):
            out.append(k)
    return sorted(out, key=lambda k: (gd["cards"][k]["pool"] != char, gd["cards"][k]["name"]))


# ---------- analysis ----------
def analyse(asc=None, log=print, stop=lambda: False, char=None):
    """The full tier-list analysis: hundreds of thousands of fights, so it uses the fast bot."""
    old, _tl.beam = getattr(_tl, "beam", None), 0
    try:
        return _analyse(asc, log, stop, char or save_character())
    finally:
        _tl.beam = old


def _analyse(asc=None, log=print, stop=lambda: False, char="defect"):
    if asc is None:
        asc = save_ascension() or 0
    gd = G.load(log)
    S._init_pools()
    cands = defect_candidates(gd, char)
    ctxs = contexts(asc, char)
    starter_relic = S.STARTER_RELIC.get(char, "RELIC.CRACKED_CORE")
    for c in ctxs:                      # every job in this analysis uses the character's relic and orb slots
        c["relics"], c["slots"] = (starter_relic,), S.CHAR_ORB_SLOTS.get(char, 0)
    _job0 = globals()["job"]

    def job(deck, ctx, n, **kw):        # noqa: F811 - the character's starter relic / orb slots by default
        kw.setdefault("relics", ctx.get("relics", (starter_relic,)))
        kw.setdefault("slots", ctx.get("slots", 3))
        return _job0(deck, ctx, n, **kw)
    log(f"Analysing {char.title()} at ascension {asc}")
    t0 = time.time()
    with Runner(log) as run:
        # 1. every card in every context
        vals = {k: {} for k in cands}
        bases = []
        for ci, ctx in enumerate(ctxs):
            jobs = [job(ctx["deck"], ctx, N_CARD)] + [job(ctx["deck"] + [(k, False)], ctx, N_CARD) for k in cands]
            out = run.map(jobs, f"Every card in '{ctx['name']}'")
            bases.append(out[0])
            for k, v in zip(cands, out[1:]):
                vals[k][f"a{ci}"] = out[0] - v
            if stop():
                return None
        # 2. upgrade value (act 2 context)
        ctx = ctxs[1]
        out = run.map([job(ctx["deck"] + [(k, True)], ctx, N_CARD) for k in cands], "Upgraded versions")
        for k, v in zip(cands, out):
            vals[k]["upg"] = (bases[1] - v) - vals[k]["a1"]
        for k in cands:
            vals[k]["sim"] = sum(vals[k][f"a{i}"] * c["w"] for i, c in enumerate(ctxs))
        # 3. pair synergies among the strongest Defect cards (act 2 context)
        top = sorted((k for k in cands if gd["cards"][k]["pool"] == char), key=lambda k: -vals[k]["sim"])[:22]
        powers = [k for k in cands if gd["cards"][k]["pool"] == char and gd["cards"][k]["type"] == "Power"
                  and k not in top]
        top += sorted(powers, key=lambda k: -vals[k]["sim"])[:6]
        pairs = [(a, b) for i, a in enumerate(top) for b in top[i + 1:]]
        jobs = [job(ctx["deck"] + [(k, False)], ctx, N_PAIR, seed=11) for k in top]
        jobs += [job(ctx["deck"] + [(a, False), (b, False)], ctx, N_PAIR, seed=11) for a, b in pairs]
        jobs.append(job(ctx["deck"], ctx, N_PAIR, seed=11))
        if stop():
            return None
        out = run.map(jobs, "Card pairs")
        base_p = out[-1]
        single = {k: base_p - v for k, v in zip(top, out[:len(top)])}
        syn = []
        for (a, b), v in zip(pairs, out[len(top):-1]):
            both = base_p - v
            syn.append({"a": a, "b": b, "both": both, "syn": both - single[a] - single[b]})
        syn.sort(key=lambda x: -x["syn"])
        # 4. greedy best-deck search from the starter (acts 1+2 fights)
        pool = sorted(cands, key=lambda k: -vals[k]["sim"])[:36]
        deck = S.starter(char)
        dctx = [ctxs[0], ctxs[1]]
        history = []

        def score_many(decks, label):
            js = [job(d, c, N_DECK, seed=23) for d in decks for c in dctx]
            o = run.map(js, label)
            return [(o[2 * i] + o[2 * i + 1]) / 2 for i in range(len(decks))]

        cur = score_many([deck], "")[0]
        history.append(("start", None, cur))
        for step in range(12):
            if stop():
                return None
            options = [("add", k, deck + [(k, False)]) for k in pool]
            for c in sorted({c for c, u in deck if not u}):
                d = list(deck)
                d[d.index((c, False))] = (c, True)
                options.append(("upgrade", c, d))
            for c in [x for x in _basics(char) if x]:
                if (c, False) in deck:
                    options.append(("remove", c, _rm(deck, c)))
            sc = score_many([o[2] for o in options], f"Best-deck search step {step + 1}")
            i = min(range(len(sc)), key=lambda j: sc[j])
            if sc[i] >= cur - 0.3:
                break
            act, k, deck = options[i]
            cur = sc[i]
            history.append((act, k, cur))
        best_deck = {"deck": deck, "history": history}
        # 5. potions (elite + boss fights, act 2 orb deck)
        pots = []
        for k, p in gd["potions"].items():
            t = S.potion_template(p, k)
            if t:
                pots.append((k, t))
        jobs = [job(ctx["deck"], ctx, N_POTION, seed=31, kinds=("elite", "boss"))]
        jobs += [job(ctx["deck"] + [(t["id"], False)], ctx, N_POTION, seed=31, kinds=("elite", "boss")) for _, t in pots]
        out = run.map(jobs, "Potions")
        potions = {k: out[0] - v for (k, _), v in zip(pots, out[1:])}
        # 6. every simulated relic in every context (vs. just Cracked Core)
        rids = sim_relics(gd)
        relics = {k: {} for k in rids}
        for ci, c in enumerate(ctxs):
            if stop():
                return None
            rs = [((k,) if char == "defect" and gd["relics"][k]["class"] in CORE_RELICS else (starter_relic, k)) for k in rids]
            jobs = [job(c["deck"], c, N_RELIC, seed=37)] + [job(c["deck"], c, N_RELIC, seed=37, relics=r) for r in rs]
            out = run.map(jobs, f"Relics in '{c['name']}'")
            for k, v in zip(rids, out[1:]):
                relics[k][f"a{ci}"] = out[0] - v
        for k in rids:
            relics[k]["sim"] = sum(relics[k][f"a{i}"] * c["w"] for i, c in enumerate(ctxs))
    mb = MB.adjusted(gd)
    data = {"version": gd.get("version"), "assembly_hash": gd.get("assembly_hash"), "sim_version": SIM_VERSION,
            "time": time.time(), "secs": time.time() - t0, "contexts": [c["name"] for c in ctxs],
            "bases": bases, "cards": vals, "potion_ids": [k for k, _ in pots], "synergy": syn[:60], "anti": syn[-15:], "best_deck": best_deck,
            "potions": potions, "relics": relics, "asc": asc, "char": char, "metabot_fetched": MB.load().get("fetched")}
    data["tiers"] = tiers(gd, data, mb)
    os.makedirs(os.path.dirname(out_path(asc, char)), exist_ok=True)
    with open(out_path(asc, char), "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    log(f"Analysis done in {data['secs'] / 60:.1f} min")
    return data


def load(asc=None, char=None):
    if asc is None:
        asc = save_ascension() or 0
    char = char or save_character()
    try:
        with open(out_path(asc, char), encoding="utf-8") as f:
            d = json.load(f)
        if d:                                   # older simulator: still shown, flagged so you can re-run it
            d["sim_outdated"] = d.get("sim_version") != SIM_VERSION
        return d
    except (OSError, ValueError):
        return None


# ---------- scoring & tiers ----------
TIER_CUTS = [("S", 0.08), ("A", 0.25), ("B", 0.50), ("C", 0.75), ("D", 0.90), ("F", 1.01)]


def _z(xs):
    vals = [v for v in xs.values() if v is not None]
    if len(vals) < 3:
        return {k: 0.0 for k in xs}
    med = statistics.median(vals)
    q = statistics.quantiles(vals, n=4)
    spread = max(1e-6, (q[2] - q[0]) / 1.35)
    return {k: (None if v is None else (v - med) / spread) for k, v in xs.items()}


def _tier_of(rank_frac):
    for t, cut in TIER_CUTS:
        if rank_frac < cut:
            return t
    return "F"


def tiers(gd, data, mb=None):
    """Combine simulation (70%) with MetaBot adjusted win-rate delta (30% x confidence)."""
    mb = mb if mb is not None else MB.adjusted(gd)
    out = {}
    char = data.get("char", "defect")
    for pool in (char, "colorless"):
        ks = [k for k in data["cards"] if gd["cards"][k]["pool"] == pool]
        zs = _z({k: data["cards"][k]["sim"] for k in ks})
        zm = _z({k: (mb[k]["delta"] if k in mb else None) for k in ks})
        sc, cov = {}, {}
        for k in ks:
            cov[k] = S.tmpl(k).get("cover", "full")
            ws = {"full": 0.7, "partial": 0.4}.get(cov[k], 0.0)
            w = 0.3 * (mb[k]["conf"] if k in mb else 0)
            sc[k] = (ws * zs[k] + w * (zm[k] or 0)) / (ws + w) if ws + w else -3.0
            if cov[k] == "multiplayer":
                sc[k] = -9.0                        # does nothing in a solo run
        order = sorted(ks, key=lambda k: -sc[k])
        out[pool] = [{"id": k, "score": sc[k], "tier": _tier_of(i / len(order)), "cover": cov[k]}
                     for i, k in enumerate(order)]
    # relics: simulation (combat relics) + MetaBot; non-combat relics MetaBot only
    simr = data.get("relics", {})
    rk = [k for k in gd["relics"] if k in simr or k in mb]
    zs = _z({k: simr[k]["sim"] for k in rk if k in simr})
    zm = _z({k: (mb[k]["delta"] if k in mb else None) for k in rk})
    sc = {}
    for k in rk:
        ws = 0.7 if k in simr else 0.0
        w = 0.3 * (mb[k]["conf"] if k in mb else 0) if ws else (1.0 if k in mb else 0)
        sc[k] = (ws * zs.get(k, 0) + w * (zm.get(k) or 0)) / (ws + w) if ws + w else -3.0
    order = sorted(rk, key=lambda k: -sc[k])
    out["relics"] = [{"id": k, "score": sc[k], "tier": _tier_of(i / len(order)), "sim": k in simr}
                     for i, k in enumerate(order)]
    for pool in [c for c in CHARACTERS if c != char]:
        ks = {k: v["delta"] for k, v in mb.items() if k in gd["cards"] and gd["cards"][k]["pool"] == pool}
        order = sorted(ks, key=lambda k: -ks[k])
        out[pool] = [{"id": k, "score": ks[k], "tier": _tier_of(i / len(order))} for i, k in enumerate(order)]
    pots = data.get("potions", {})
    order = sorted(pots, key=lambda k: -pots[k])
    out["potions"] = [{"id": k, "score": pots[k], "tier": _tier_of(i / len(order))} for i, k in enumerate(order)]
    return out


def _name(gd, k, upg=False):
    base, _, ench = k.partition("@")
    for sec in ("cards", "relics", "potions"):
        if base in gd[sec]:
            e = f" ({ench.split(':')[0].replace('_', ' ').title()})" if ench and not ench.startswith("GA") else ""
            return gd[sec][base]["name"] + ("+" if upg else "") + e
    return k


def report(data, gd=None, mb=None):
    gd = gd or G.load(lambda *a: None)
    mb = mb if mb is not None else MB.adjusted(gd)
    data = dict(data, tiers=tiers(gd, data, mb))            # re-tier with the latest MetaBot numbers
    st = MB.stats()
    L = []
    age = (time.time() - data["time"]) / 3600
    asc = data.get("asc", 0)
    L.append(f"DEFECT ANALYSIS AT ASCENSION {asc}  (game {data['version']}, simulated {age:.0f}h ago, "
             f"{data['secs'] / 60:.1f} min of CPU)")
    if asc:
        L.append("Ascension in effect: " + "; ".join(asc_notes(asc)))
        L.append("Simulated: A1 extra elites, A5 Ascender's Bane in every deck, A8 enemy HP, A9 enemy damage"
                 + (" (A10 second boss not simulated)" if asc >= 10 else "") + ".")
    L.append("Sim value = HP saved per fight by adding the card (real act enemies, same random seeds, "
             f"{N_CARD} fights per deck per context).")
    L.append("Contexts: " + "; ".join(f"{c} (base loses {b:.0f} HP/fight)" for c, b in zip(data["contexts"], data["bases"])))
    L.append("A1/A2/A3 = HP saved per fight in each context, upg = extra HP saved by upgrading it (act 2).")
    L.append("Tier = 70% simulation + 30% MetaBot win rate (shrunk by sample size). " + MB.ATTRIBUTION)
    L.append("")
    syn_best = {}
    for s in data["synergy"]:
        for a, b in ((s["a"], s["b"]), (s["b"], s["a"])):
            if s["syn"] > 1.5 and a not in syn_best:
                syn_best[a] = (b, s["syn"])
    for pool, title in (("defect", "DEFECT CARD TIER LIST"), ("colorless", "COLORLESS CARDS (for a Defect deck)")):
        L.append(f"=== {title} ===")
        L.append(f"{'tier':4} {'card':20} {'rarity':9} {'A1':>5} {'A2':>5} {'A3':>5} {'upg':>5}  {'MetaBot':16}  best partner")
        for e in data["tiers"][pool]:
            k = e["id"]
            v = data["cards"][k]
            c = gd["cards"][k]
            m = st.get(k)
            mbs = f"{m['win_rate'] * 100:.0f}% WR {m['pick_rate'] * 100:.1f}% pk" if m else "-"
            sp = syn_best.get(k)
            sps = f"{_name(gd, sp[0])} (+{sp[1]:.1f})" if sp else ""
            flag = {"partial": "~", "none": "?", "multiplayer": "x"}.get(e.get("cover"), " ")
            L.append(f"{e['tier']:3}{flag} {c['name'][:20]:20} {c['rarity'][:9]:9} {v['a0']:5.1f} {v['a1']:5.1f} "
                     f"{v['a2']:5.1f} {v['upg']:5.1f}  {mbs:16}  {sps}")
        L.append("  ~ partly simulated, ? not simulated (MetaBot only), x multiplayer-only (no effect solo)")
        L.append("")
    L.append("=== BEST SYNERGIES (extra HP saved together beyond the two cards apart, act 2) ===")
    for s in data["synergy"][:20]:
        L.append(f"  {_name(gd, s['a'])} + {_name(gd, s['b'])}: +{s['syn']:.1f} synergy (together {s['both']:+.1f})")
    L.append("Worst pairs (anti-synergy):")
    for s in data["anti"][-6:]:
        L.append(f"  {_name(gd, s['a'])} + {_name(gd, s['b'])}: {s['syn']:.1f}")
    L.append("")
    L.append("=== SIMULATED BEST DECK (greedy search from the starter, acts 1-2 fights) ===")
    for act, k, sc in data["best_deck"]["history"]:
        L.append(f"  {act:8} {_name(gd, k) if k else '':22} -> {sc:.1f} HP lost/fight")
    from collections import Counter
    cnt = Counter(_name(gd, c, u) for c, u in data["best_deck"]["deck"])
    L.append("  Final: " + ", ".join(f"{n} x{c}" if c > 1 else n for n, c in sorted(cnt.items())))
    L.append("")
    L.append("=== POTIONS (HP saved in an elite/boss fight, simulated where the effect is simple) ===")
    for e in data["tiers"]["potions"]:
        L.append(f"  {e['tier']}  {_name(gd, e['id']):24} {e['score']:+.1f}")
    sim_p = set(data["potions"])
    L.append("  Not simulated (complex effects): " + ", ".join(sorted(p["name"] for k, p in gd["potions"].items()
                                                                       if k not in sim_p and p.get("rarity") not in (None, "None"))))
    L.append("")
    L.append("=== RELIC TIER LIST (combat relics simulated in your Defect decks + MetaBot; others MetaBot only) ===")
    L.append(f"{'tier':4} {'relic':26} {'A1':>5} {'A2':>5} {'A3':>5}  {'MetaBot':8}  what it does")
    simr = data.get("relics", {})
    for e in data["tiers"]["relics"]:
        k = e["id"]
        m = st.get(k)
        r = gd["relics"][k]
        mbs = f"{m['win_rate'] * 100:.0f}% WR" if m else "-"
        v = simr.get(k)
        nums = f"{v['a0']:5.1f} {v['a1']:5.1f} {v['a2']:5.1f}" if v else "    (not combat)  "
        desc = G.describe(r).replace("\n", " ")[:60]
        flag = "?" if not v else "~" if r["class"] in OUT_OF_COMBAT_DOWNSIDE else " "
        L.append(f"{e['tier']:3}{flag} {r['name'][:26]:26} {nums}  {mbs:8}  {desc}")
    L.append("  A1/A2/A3 = HP saved per fight vs. Cracked Core alone; ? = not a combat effect, MetaBot only;")
    L.append("  ~ = has a downside outside combat (no gold/potions, a curse, Vakuu's turn...) the simulation can't see")
    L.append("")
    for pool in ("ironclad", "silent", "necrobinder", "regent"):
        ts = data["tiers"].get(pool) or []
        if not ts:
            continue
        L.append(f"=== {pool.upper()} (MetaBot only, top 15) ===")
        L.append("  " + ", ".join(f"{e['tier']} {_name(gd, e['id'])}" for e in ts[:15]))
    L.append("")
    L.append("Caveats: the bot plays greedily one card at a time, enemies cycle their moves in order. About 140")
    L.append("combat relics are simulated (Cracked Core in every test deck); pickup/map/shop relics use MetaBot only.")
    L.append("MetaBot win rates are biased toward cards found late in good runs (curses show ~50% WR) and are")
    L.append("all-ascension, which is why they only count for 30%.")
    return "\n".join(L)


# ---------- live advice for the current run ----------
def card_key(c):
    """A saved card -> simulator id: enchantments ("CARD.X@SHARP:2") and saved values (Genetic Algorithm's block)."""
    cid = c["id"]
    ench = c.get("enchantment")
    if isinstance(ench, dict) and ench.get("id"):
        name = ench["id"].split(".", 1)[-1]
        amt = int(ench.get("amount") or 0)
        cid += f"@{name}" + (f":{amt}" if amt else "")
    elif cid == "CARD.MAD_SCIENCE":                   # Tinker Time's card: its type and bonus are saved as numbers
        import sts_history
        cid = sts_history.card_id(c)
    elif cid == "CARD.GENETIC_ALGORITHM":
        ints = {x.get("name"): x.get("value") for x in ((c.get("props") or {}).get("ints") or [])}
        if ints.get("CurrentBlock"):
            cid += f"@GA:{int(ints['CurrentBlock'])}"
    return cid


ONE_COMBAT_RELICS = {"RELIC.BONE_TEA", "RELIC.TEA_OF_DISCOURTESY"}    # only affect the next combat after pickup


EGGS = {"RELIC.MOLTEN_EGG": "Attack", "RELIC.TOXIC_EGG": "Skill", "RELIC.FROZEN_EGG": "Power"}


def added(cu, relics):
    """A card as it lands in your deck: Molten / Toxic / Frozen Egg upgrade the Attacks / Skills / Powers you add."""
    c, u = cu
    if u or not relics:
        return cu
    types = {t for r, t in EGGS.items() if r in relics}
    if types and (S.gd()["cards"].get(c.split("@")[0]) or {}).get("type") in types:
        return c, True
    return cu


def with_added(deck, cards, relics):
    """deck + cards, each card as the eggs would add it."""
    return list(deck) + [added(cu, relics) for cu in cards]


def _spent(relic, save):
    """A one-combat relic stays in the save's relic list after its combat: ignore it once a fight has happened.
    A burnt-out Pumpkin Candle (no combats left until you Kindle it) gives no energy either."""
    if relic.get("id") == "RELIC.PUMPKIN_CANDLE":
        left = [x.get("value") for x in (relic.get("props") or {}).get("ints") or [] if x.get("name") == "KindleCount"]
        return bool(left) and (left[0] or 0) <= 0
    if relic.get("id") not in ONE_COMBAT_RELICS:
        return False
    got = relic.get("floor_added_to_deck") or 0
    floor = 0
    for act in save.get("map_point_history") or []:
        for pt in act:
            floor += 1
            if floor > got and pt.get("map_point_type") in ("monster", "elite", "boss"):
                return True
    return False


def save_context(save):
    p = save["players"][0]
    deck = [(card_key(c), (c.get("current_upgrade_level") or 0) > 0) for c in p["deck"]]
    act = min(2, save.get("current_act_index", 0))
    relics = tuple(r["id"] for r in p.get("relics", []) if not _spent(r, save))
    return {"deck": deck, "act": act, "maxhp": p.get("max_hp", 75), "hp": p.get("current_hp"),
            "energy": p.get("max_energy", 3), "slots": p.get("base_orb_slot_count", 3), "relics": relics,
            "char": p.get("character_id", ""), "asc": int(save.get("ascension", 0) or 0)}


def live_advice(save, log=print, analysis=None, stop=lambda: False):
    gd = G.load(log)
    S._init_pools()
    sc = save_context(save)
    known = [(c, u) for c, u in sc["deck"] if c.split("@")[0] in gd["cards"]]
    ctx = {"act": sc["act"], "maxhp": sc["maxhp"], "name": f"act {sc['act'] + 1}", "asc": sc["asc"]}
    kw = dict(energy=sc["energy"], slots=sc["slots"], relics=sc["relics"], seed=41, relic_maxhp=False)
    uniq = sorted(set(known))
    fixed = {c for c, _ in uniq if {"Eternal", "Unplayable"} & set(G.card_keywords(gd["cards"][c.split("@")[0]]))}
    char = character_of(save)
    cands = defect_candidates(gd, char)
    if analysis:
        tiers = analysis.get("tiers") or {}
        rank = {e["id"]: i for i, e in enumerate(tiers.get(char, []) + tiers.get("colorless", []))}
        cands = sorted(cands, key=lambda k: rank.get(k, 999))[:45]
    owned = {c for c, _ in known}
    adds = [k for k in cands if k not in owned] + [k for k in cands if k in owned][:8]
    variants = [("base", None, known)]
    for cu in uniq:
        if cu[0] in fixed:
            continue
        d = list(known)
        d.remove(cu)
        variants.append(("remove", cu, d))
    for c, u in uniq:
        if not u and c not in fixed:
            d = list(known)
            d[d.index((c, False))] = (c, True)
            variants.append(("upgrade", (c, False), d))
    for k in adds:
        variants.append(("add", (k, False), with_added(known, [(k, False)], sc["relics"])))
    owned_rel = [r for r in sc["relics"] if r in gd["relics"] and gd["relics"][r]["class"] in S.SIM_RELICS]
    weights = act_plan(save)             # this act's remaining fights + the next act (your real encounters)

    # every option as (deck, relics): the variants, then your deck without each relic you own
    specs = [(v[2], tuple(sc["relics"])) for v in variants] + \
            [(known, tuple(x for x in sc["relics"] if x != r)) for r in owned_rel]
    n_full = scaled(N_LIVE)
    n_quick = max(40, n_full // 4) if screening() else n_full

    def sims(run, idx, n, seed, label):
        """Act-weighted HP lost per fight for specs[idx], n fights each, all paired on the same seed."""
        def build(act):
            c = dict(ctx, act=act)
            return [job(specs[i][0], c, n, **dict(kw, relics=specs[i][1], seed=seed)) for i in idx]
        return map_acts(run, build, weights, label)[0]

    with Runner(log) as run:
        # pass 1: a quick look at everything (or the whole job, with screening off)
        out = sims(run, range(len(specs)), n_quick, 41,
                   "Quick look at every option" if n_quick < n_full else "Your deck: removals, upgrades, additions, relics")
        if stop():
            return None
        if n_quick < n_full:
            # pass 2: the rest of the fights, only for the options the page shows up top. Same seeds for the base deck,
            # so the comparison stays paired; the quick numbers are kept for everything else.
            quick = [(i, kind, out[0] - out[i]) for i, (kind, _, _) in enumerate(variants) if i]
            top = lambda kind, k, rev=True: [i for i, _, g in sorted((q for q in quick if q[1] == kind),
                                                                     key=lambda q: -q[2] if rev else q[2])[:k]]
            full = sorted({0} | set(top("add", LIVE_FULL["add"])) | set(top("upgrade", LIVE_FULL["upgrade"]))
                          | set(top("remove", LIVE_FULL["cut"])) | set(top("remove", LIVE_FULL["key"], rev=False)))
            more = sims(run, full, n_full - n_quick, 42, "Full precision for the front-runners")
            if stop():
                return None
            for i, v in zip(full, more):
                out[i] = (out[i] * n_quick + v * (n_full - n_quick)) / n_full
        relic_out = out[len(variants):]
        out = out[:len(variants)]
        base = out[0]
        res = [(kind, card, base - v) for (kind, card, _), v in zip(variants[1:], out[1:])]
        # projected deck: drop removals that help, add the best 3 picks one at a time
        rem = sorted([r for r in res if r[0] == "remove" and r[2] > 0.5], key=lambda r: -r[2])
        add = sorted([r for r in res if r[0] == "add"], key=lambda r: -r[2])
        proj = list(known)
        steps = []
        for kind, card, gain in rem[:3]:
            if card in proj:
                proj.remove(card)
                steps.append(f"remove {_name(gd, card[0], card[1])}")
        for kind, card, gain in add[:3]:
            proj.append(card)
            steps.append(f"add {_name(gd, card[0])}")
        p_out = base
        if steps:
            specs.append((proj, tuple(sc["relics"])))
            p_out = sims(run, [len(specs) - 1], n_quick, 41, "Projected deck")[0]
            if n_quick < n_full:
                p_out = (p_out * n_quick + sims(run, [len(specs) - 1], n_full - n_quick, 42, "Projected deck")[0]
                         * (n_full - n_quick)) / n_full
    rel_worth = [(r, v - base) for r, v in zip(owned_rel, relic_out)]
    return {"base": base, "results": res, "proj": proj, "proj_score": p_out, "steps": steps, "ctx": sc,
            "relics": rel_worth, "weights": [(it[0] + 1, it[1]) for it in weights]}


def fight_costs(save, n=160, calib=0.6):
    """Expected HP lost per fight kind (weak/normal/elite/boss) for the current deck, relics, act and
    ascension. Single process (~1-3 s). calib scales the greedy bot's losses toward a decent human's."""
    gd = G.load(lambda *a: None)
    S._init_pools()
    sc = save_context(save)
    deck = [(c, u) for c, u in sc["deck"] if c.split("@")[0] in gd["cards"]]
    out = {}
    for kind in ("weak", "normal", "elite", "boss"):
        r = S.evaluate(deck, act=sc["act"], n=n, seed=53, maxhp=sc["maxhp"], energy=sc["energy"], slots=sc["slots"],
                       relics=sc["relics"], kinds=(kind,), asc=sc["asc"], relic_maxhp=False)
        out[kind] = min(r["hp_lost"], sc["maxhp"] + 30) * calib
    return out


OFFER_CHUNKS, OFFER_N = 4, 250     # 1000 paired fights per option per act, in 4 chunks to measure the noise


def sim_variants(save, adds, log=print, label="Offered cards"):
    """Each entry of adds (a list of cards [(id, upgraded)] added together) simulated in your deck against this
    act's remaining fights AND the next act (weighted by fights left), 1000 paired fights per act. Returns per
    entry: weighted HP saved per fight, its noise (2 standard errors), and per-act / elite / boss gains."""
    gd = G.load(log)
    S._init_pools()
    sc = save_context(save)
    known = [(c, u) for c, u in sc["deck"] if c.split("@")[0] in gd["cards"]]
    kw = dict(energy=sc["energy"], slots=sc["slots"], relics=sc["relics"], relic_maxhp=False)
    plan = act_plan(save)                 # your real upcoming encounters, this act + next act
    weights = [(it[0], it[1]) for it in plan]
    variants = [known] + [with_added(known, a, sc["relics"]) for a in adds]
    jobs, keys = [], []
    for act, w, fl, mix in plan:
        ctx = {"act": act, "maxhp": sc["maxhp"], "asc": sc["asc"], "fights": fl, "mix": mix}
        for vi, d in enumerate(variants):
            for k in range(OFFER_CHUNKS):
                jobs.append(job(d, ctx, scaled(OFFER_N), seed=4300 + k, **kw))
                keys.append((act, vi, k))
    with Runner(log) as run:
        out = run.map(jobs, label, fn=_job_full)
    res = {key: o for key, o in zip(keys, out)}
    rows = []
    for vi, add in enumerate(adds, start=1):
        per_chunk = [sum(w * (res[(act, 0, k)]["hp_lost"] - res[(act, vi, k)]["hp_lost"]) for act, w in weights)
                     for k in range(OFFER_CHUNKS)]
        gain = sum(per_chunk) / OFFER_CHUNKS
        sd = (sum((x - gain) ** 2 for x in per_chunk) / (OFFER_CHUNKS - 1)) ** 0.5
        acts = []
        for act, w in weights:
            g = sum(res[(act, 0, k)]["hp_lost"] - res[(act, vi, k)]["hp_lost"] for k in range(OFFER_CHUNKS)) / OFFER_CHUNKS
            kinds = {}
            for kind in ("elite", "boss"):
                vals = [res[(act, 0, k)]["by_kind"].get(kind, 0) - res[(act, vi, k)]["by_kind"].get(kind, 0)
                        for k in range(OFFER_CHUNKS) if kind in res[(act, vi, k)]["by_kind"]]
                if vals:
                    kinds[kind] = sum(vals) / len(vals)
            acts.append({"act": act + 1, "weight": w, "gain": g, **kinds})
        rows.append({"cards": list(add), "gain": gain, "noise": 2 * sd / OFFER_CHUNKS ** 0.5, "acts": acts})
    return {"rows": rows, "weights": [(a + 1, w) for a, w in weights]}


def sim_offer_detail(save, cards, log=print):
    """Each offered card [(id, upgraded)] on its own (see sim_variants)."""
    d = sim_variants(save, [[c] for c in cards], log)
    for r in d["rows"]:
        r["card"] = r["cards"][0]
    return d


def sim_offer_combos(save, cards, take, singles, log=print, max_combos=15):
    """Offers where you take several cards (e.g. Room Full of Cheese: 2 of 8). Every combination of `take` cards
    among the most promising singles is simulated TOGETHER, so cards that work well (or badly) together are
    caught. singles: {card: gain} from sim_offer_detail. Returns rows like sim_variants, plus 'sum_of_singles'."""
    import itertools
    from math import comb
    ranked = sorted(cards, key=lambda c: -singles.get(c, 0))
    k = len(ranked)
    while k > take and comb(k, take) > max_combos:
        k -= 1
    pool = ranked[:max(k, take)]
    combos = [list(c) for c in itertools.combinations(pool, take)]
    if not combos:
        return {"rows": [], "weights": [], "pool": pool}
    d = sim_variants(save, combos, log, label=f"Best {take} together")
    for r in d["rows"]:
        r["sum_of_singles"] = sum(singles.get(c, 0) for c in r["cards"])
    d["rows"].sort(key=lambda r: -r["gain"])
    d["pool"] = pool
    return d


def offer_verdict(rows):
    """Honest pick: take / close call / skip, using the measured noise."""
    if not rows:
        return {"kind": "none", "text": ""}
    rs = sorted(rows, key=lambda r: -r["gain"])
    b = rs[0]
    margin = max(0.5, b["noise"])
    if b["gain"] <= margin:
        if b["gain"] < -margin or all(r["gain"] <= 0 for r in rs):
            return {"kind": "skip", "pick": None, "text": "Skip - none of these makes your deck better."}
        return {"kind": "close", "pick": b, "text": f"Too close to call - {b['name'] if 'name' in b else ''} is slightly ahead, "
                                                    "but the difference is within the noise; skipping is fine too."}
    tie = [r for r in rs[1:] if b["gain"] - r["gain"] <= max(b["noise"], r["noise"]) and r["gain"] > margin]
    return {"kind": "take", "pick": b, "ties": tie,
            "text": "Take it" + (" (about as good: " + ", ".join(r.get("name", "") for r in tie) + ")" if tie else "")}


def sim_offer(save, cards, log=print):
    """HP saved per fight by adding each offered card [(id, upgraded)] (this act + next act, weighted)."""
    d = sim_offer_detail(save, cards, log)
    return [(r["card"], r["gain"]) for r in d["rows"]]


def live_report(adv, gd=None):
    gd = gd or G.load(lambda *a: None)
    sc = adv["ctx"]
    wt = " + ".join(f"act {a} {w * 100:.0f}%" for a, w in adv.get("weights", [])) or f"act {sc['act'] + 1}"
    L = [f"SIMULATED ADVICE FOR YOUR DECK ({wt} enemies at ascension {sc['asc']}, {sc['maxhp']} max HP, "
         f"{sc['energy']} energy, {sc['slots']} orb slots, your relics; {N_LIVE} fights per variant)",
         f"Your deck as it is loses {adv['base']:.1f} HP per fight on average (deaths count as max HP + 30).", ""]
    res = adv["results"]

    def block(kind, title, n, fmt):
        rows = sorted([r for r in res if r[0] == kind], key=lambda r: -r[2])[:n]
        L.append(title)
        for _, card, gain in rows:
            L.append(fmt(card, gain))
        L.append("")
    block("add", "Best cards to add (HP saved per fight):", 15,
          lambda c, g: f"  {g:+6.1f}  {_name(gd, c[0])}")
    block("upgrade", "Best upgrades:", 8, lambda c, g: f"  {g:+6.1f}  {_name(gd, c[0])}")
    rows = sorted([r for r in res if r[0] == "remove"], key=lambda r: -r[2])
    L.append("Removing each card (positive = the deck is better without it):")
    for _, card, gain in rows:
        L.append(f"  {gain:+6.1f}  {_name(gd, card[0], card[1])}")
    L.append("")
    if adv.get("relics"):
        L.append("What each of your relics is worth (HP saved per fight; combat effects only):")
        for r, w in sorted(adv["relics"], key=lambda x: -x[1]):
            L.append(f"  {w:+6.1f}  {_name(gd, r)}")
        others = [r for r in sc["relics"] if r in gd["relics"] and gd["relics"][r]["class"] not in S.SIM_RELICS]
        if others:
            L.append("  (not combat effects: " + ", ".join(_name(gd, r) for r in others) + ")")
        L.append("")
    if adv["steps"]:
        L.append("Projected deck: " + ", ".join(adv["steps"]))
        L.append(f"  -> {adv['proj_score']:.1f} HP lost per fight (now {adv['base']:.1f}, "
                 f"{adv['base'] - adv['proj_score']:+.1f})")
    L.append("Differences under ~1.5 HP are within simulation noise.")
    return "\n".join(L)


if __name__ == "__main__":
    if "--deck" in sys.argv:
        import sts_save_reader as R
        sv = R.load_save(R.find_current_save())
        print(live_report(live_advice(sv, analysis=load())))
    else:
        a = int(sys.argv[sys.argv.index("--asc") + 1]) if "--asc" in sys.argv else None
        d = analyse(a)
        print(report(d))
