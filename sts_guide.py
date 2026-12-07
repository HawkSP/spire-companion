"""Rules-based run guide for Slay the Spire 2.

Uses your save (deck, relics, HP, map) and card data extracted from your
installed game (sts_gamedata) to produce:

  - deck stats (energy curve, damage/block per energy, draw, AoE, scaling)
  - archetypes your deck is building toward and which cards feed each other
  - upgrade and removal priorities
  - the best cards to look for, and a ranking for any cards you're offered
  - every route to the boss from where you are, scored for your HP

It is a heuristic: there is no provably perfect deck, since draws, fights and
relics are random. Each score lists its reasons so you can judge it.

    python sts_guide.py                         # guide for your current run
    python sts_guide.py --rank "Glacier, Defragment, Skim"   # rank offered cards
"""
from __future__ import annotations

import argparse
import difflib
import re
from collections import Counter, defaultdict

import sts_gamedata as G
import sts_save_reader as S

N = r"(?:\d+|x|an?|one|two|three)"

# concept: (word that shows a card cares about it, pattern for producing it)
CONCEPTS = {
    "Strength":   (r"strength", rf"gain {N} strength"),
    "Dexterity":  (r"dexterity", rf"gain {N} dexterity"),
    "Focus":      (r"focus", rf"gain {N} focus"),
    "Orbs":       (r"\borbs?\b|evoke", rf"channel {N} \w+"),
    "Lightning":  (r"lightning", rf"channel {N} lightning"),
    "Frost":      (r"frost", rf"channel {N} frost"),
    "Dark":       (r"\bdark\b", rf"channel {N} dark"),
    "Plasma":     (r"plasma", rf"channel {N} plasma"),
    "Glass":      (r"\bglass\b", rf"channel {N} glass"),
    "Block":      (r"your block|block is not removed|equal to .*block|block .*(?:next|retain)", rf"gain {N} block"),
    "Exhaust":    (r"exhaust pile|whenever .*exhaust|exhausted", r"\bexhaust (?:\d+|a|all|your|x|the)"),
    "Poison":     (r"poison", rf"apply {N} poison"),
    "Weak":       (r"\bweak\b", rf"apply {N} weak"),
    "Vulnerable": (r"vulnerable", rf"apply {N} vulnerable"),
    "Shivs":      (r"\bshivs?\b", r"add .*shivs?|shivs? into"),
    "Discard":    (r"whenever .*discard|discarded|\bsly\b", rf"discard {N}|discard (?:a|your|any)"),
    "Draw":       (r"whenever you draw", rf"draw {N} cards?"),
    "Energy":     (r"unspent energy|x energy|energy spent", rf"gain {N} energy|gain energy"),
    "Powers":     (r"whenever you play a power|powers? (?:in|you)", None),
    "Attacks":    (r"whenever you play an attack|attacks? (?:played|this turn)", None),
    "Skills":     (r"whenever you play a skill|skills? (?:played|this turn)", None),
    "Self-damage": (r"lose hp|lost hp|whenever you lose", rf"lose {N} hp"),
    "Status":     (r"\bstatus", r"add .*(?:dazed|burn|wound|slimed|void)"),
    "Doom":       (r"\bdoom\b", rf"apply {N} doom"),
    "Summon":     (r"\bosty\b|summon", rf"summon {N}"),
    "Souls":      (r"\bsouls?\b", r"add .*souls?|souls? into"),
    "Stars":      (r"\bstars?\b", rf"gain {N} stars?"),
    "Forge":      (r"forge|sovereign blade", rf"forge {N}"),
    "Upgrades":   (r"upgraded", r"\bupgrade (?:a|\d|all|x)"),
}
# producing these is mostly a bonus to the whole deck, not a two-way synergy
GENERIC = {"Draw", "Energy", "Block"}
# a buff that makes every card of a family stronger: buff -> (family, weight per card)
BOOSTS = {"Focus": ("Orbs", 0.45), "Strength": ("Attacks", 0.2), "Dexterity": ("BlockCards", 0.35),
          "Vulnerable": ("Attacks", 0.08)}


def tag(text: str, ctype: str | None = None, cost=None, keywords=()) -> tuple[set, set]:
    """(gives, wants) concept sets for a card/relic description."""
    t = text.lower()
    gives, wants = set(), set()
    for c, (want, give) in CONCEPTS.items():
        rest = t
        if give and re.search(give, t):
            gives.add(c)
            rest = re.sub(give, " ", t)
        rest = re.sub(rf"lose {N} \w+", " ", rest)  # "lose 3 Focus" is a cost, not a payoff
        if want and re.search(want, rest):
            wants.add(c)
    if ctype == "Power":
        gives.add("Powers")
    if ctype == "Attack":
        gives.add("Attacks")
    if ctype == "Skill":
        gives.add("Skills")
    if "Exhaust" in keywords:
        gives.add("Exhaust")
    if {"Lightning", "Frost", "Dark", "Plasma", "Glass"} & gives:
        gives.add("Orbs")
    if "Focus" in gives:
        wants.discard("Focus")
    if gives & {"Lightning", "Frost", "Dark", "Plasma", "Glass", "Orbs"}:
        wants.discard("Orbs") if "evoke" not in t and "orbs" not in t else None
    return gives, wants


# --------------------------------------------------------------------------- #
# Card value
# --------------------------------------------------------------------------- #
RARITY_PRIOR = {"Basic": -2.0, "Common": 0.0, "Uncommon": 0.6, "Rare": 1.2, "Ancient": 1.2}


def card_stats(card: dict, level: int = 0) -> dict:
    v = G.card_vars(card, level)
    text = G.card_text(card, level).lower()
    cost = G.card_cost(card, level)
    hits = (v.get("Repeat") or 1) if re.search(r"\btimes?\b", text) else (2 if "twice" in text else 1)
    dmg = (v.get("Damage") or v.get("CalculationBase") or v.get("OstyDamage") or 0) * hits
    aoe = card["target"] in ("AllEnemies",) or "all enemies" in text
    block = (v.get("Block") or 0) + (v.get("CalculatedBlock") or 0)
    draw = v.get("Cards") or 0 if re.search(r"draw", text) else 0
    energy = v.get("Energy") or 0 if re.search(r"gain .*energy", text) else 0
    debuff = sum(v.get(k) or 0 for k in ("VulnerablePower", "WeakPower", "PoisonPower", "DoomPower"))
    orbs = sum(int(n) if n.isdigit() else 1 for n in re.findall(r"channel (\d+|an?|x) ", text))
    return {"cost": cost, "damage": dmg, "aoe": aoe, "block": block, "draw": draw,
            "energy": energy, "debuff": debuff, "hits": hits, "orbs": orbs}


def efficiency(card: dict, level: int = 0) -> float:
    """Immediate value per energy, where a plain Strike (6 dmg for 1) = 1.0."""
    s = card_stats(card, level)
    if s["cost"] is None:
        return -3.0  # unplayable
    raw = (s["damage"] * (1.6 if s["aoe"] else 1.0) + s["block"] * 0.9
           + s["draw"] * 3 + s["energy"] * 4 + s["debuff"] * 2 + s["orbs"] * 4.5)
    if card["type"] == "Power":
        raw = max(raw, 9)  # powers pay off over the whole fight
    cost = 1.5 if s["cost"] == "X" else max(float(s["cost"]), 0.75)
    kws = G.card_keywords(card, level)
    if "Exhaust" in kws and card["type"] != "Power":
        raw *= 0.85
    if "Ethereal" in kws:
        raw *= 0.9
    if "Retain" in kws or "Innate" in kws:
        raw *= 1.1
    return round(raw / cost / 6.0, 2)


# --------------------------------------------------------------------------- #
# Deck model
# --------------------------------------------------------------------------- #
class Deck:
    def __init__(self, gd, player: dict):
        self.gd = gd
        self.player = player
        self.cards = []  # (card model, level, save entry)
        for c in player.get("deck", []):
            m = gd["cards"].get(c["id"])
            if m:
                self.cards.append((m, c.get("current_upgrade_level", 0), c))
        self.relics = [gd["relics"][r["id"]] for r in player.get("relics", []) if r["id"] in gd["relics"]]
        self.gives, self.wants = Counter(), Counter()
        self.givers, self.wanters = defaultdict(list), defaultdict(list)
        for m, lvl, _ in self.cards:
            g, w = tag(G.card_text(m, lvl), m["type"], G.card_cost(m, lvl), G.card_keywords(m, lvl))
            for c in g:
                self.gives[c] += 1
                self.givers[c].append(m["name"])
            for c in w:
                self.wants[c] += 1
                self.wanters[c].append(m["name"])
        for r in self.relics:
            g, w = tag(G.describe(r))
            for c in g:
                self.gives[c] += 1
                self.givers[c].append(f"{r['name']} (relic)")
            for c in w:
                self.wants[c] += 1
                self.wanters[c].append(f"{r['name']} (relic)")

    # ---- stats
    def stats(self) -> dict:
        n = len(self.cards)
        playable = [(m, l) for m, l, _ in self.cards if G.card_cost(m, l) is not None]
        costs = [G.card_cost(m, l) for m, l in playable if isinstance(G.card_cost(m, l), int)]
        st = [card_stats(m, l) for m, l in playable]
        types = Counter(m["type"] for m, _, _ in self.cards)
        return {
            "size": n,
            "types": dict(types),
            "avg_cost": round(sum(costs) / max(len(costs), 1), 2),
            "energy_per_turn": self.player.get("max_energy", 3),
            "draw_cards": sum(s["draw"] for s in st),
            "energy_cards": sum(1 for s in st if s["energy"]),
            "aoe_attacks": sum(1 for s in st if s["aoe"] and s["damage"]),
            "damage_per_energy": round(sum(s["damage"] for s in st) / max(sum(costs), 1), 1),
            "block_per_energy": round(sum(s["block"] for s in st) / max(sum(costs), 1), 1),
            "block_cards": sum(1 for s in st if s["block"]),
            "unplayable": n - len(playable),
            "turns_to_cycle": round(n / 5, 1),
        }

    def archetypes(self) -> list[tuple[str, float]]:
        out = []
        for c in set(self.gives) | set(self.wants):
            if c in GENERIC | {"Attacks", "Skills"}:
                continue
            g, w = self.gives[c], self.wants[c]
            if g and w:
                out.append((c, g + 1.5 * w))
            elif g >= 3 and c != "Powers":
                out.append((c, g * 0.5))
        return sorted(out, key=lambda x: -x[1])

    def needs(self) -> dict:
        s = self.stats()
        scaling = sum(self.gives[c] for c in ("Strength", "Focus", "Poison", "Doom", "Forge", "Dexterity")) \
            + s["types"].get("Power", 0)
        return {
            "AoE": s["aoe_attacks"] < 2,
            "Draw": s["draw_cards"] < 3,
            "Block": s["block_cards"] < max(4, s["size"] * 0.25),
            "Scaling": scaling < 3,
            "Energy": s["energy_cards"] < 1 and s["avg_cost"] >= 1.4,
        }

    # ---- scoring a card for this deck
    def score(self, card: dict, level: int = 0) -> tuple[float, list[str]]:
        reasons = []
        eff = efficiency(card, level)
        score = eff * 2 + RARITY_PRIOR.get(card["rarity"], 0)
        reasons.append(f"value {eff:.2f}x Strike per energy")
        g, w = tag(G.card_text(card, level), card["type"], G.card_cost(card, level), G.card_keywords(card, level))
        syn = 0.0
        for c in w:
            if c in GENERIC:
                continue
            have = self.gives[c]
            if have:
                syn += min(have, 5) * 0.6
                reasons.append(f"uses your {c} ({', '.join(sorted(set(self.givers[c]))[:3])})")
        for c in g:
            if c in GENERIC | {"Attacks", "Skills"}:
                continue
            want = self.wants[c]
            if want:
                syn += min(want, 4) * 0.8
                reasons.append(f"feeds {', '.join(sorted(set(self.wanters[c]))[:3])} ({c})")
        st = card_stats(card, level)
        fam = {"Orbs": self.gives["Orbs"], "Attacks": self.gives["Attacks"], "BlockCards": self.stats()["block_cards"]}
        for buff, (family, w) in BOOSTS.items():
            if buff in g and fam.get(family):
                syn += min(fam[family], 10) * w
                reasons.append(f"boosts your {fam[family]} {family.replace('BlockCards', 'block cards').lower()}")
        if self.gives["Focus"] and "Orbs" in g:
            syn += min(self.gives["Focus"], 3) * 0.4
            reasons.append("scales with your Focus")
        score += syn
        owned = sum(1 for m, _, _ in self.cards if m is card)
        if owned:
            reasons.append(f"you have {owned}")
        need = self.needs()
        if need["AoE"] and st["aoe"] and st["damage"]:
            score += 1.5
            reasons.append("deck lacks AoE")
        if need["Draw"] and "Draw" in g:
            score += 1.0
            reasons.append("deck lacks draw")
        if need["Block"] and st["block"]:
            score += 0.8
            reasons.append("deck lacks block")
        if need["Scaling"] and card["type"] == "Power":
            score += 1.2
            reasons.append("deck lacks scaling")
        if need["Energy"] and "Energy" in g:
            score += 1.0
            reasons.append("deck is energy-hungry")
        size = len(self.cards)
        if size > 25 and syn < 1:
            score -= (size - 25) * 0.15
            reasons.append(f"deck is big ({size}); off-plan cards dilute it")
        return round(score, 2), reasons

    def upgrade_priority(self):
        out = []
        for m, lvl, _ in self.cards:
            if lvl >= m.get("max_upgrades", 1) or m["type"] in ("Curse", "Status"):
                continue
            up = m["upgrade"]
            if not (up["vars"] or up["cost"] or up["add"] or up["remove"]):
                continue
            gain = efficiency(m, lvl + 1) - efficiency(m, lvl)
            why = []
            if up["cost"] < 0:
                gain += 0.8
                why.append(f"cost {G.card_cost(m, lvl)}->{G.card_cost(m, lvl + 1)}")
            for k in up["remove"]:
                gain += 0.6
                why.append(f"loses {k}")
            for k in up["add"]:
                gain += 0.5
                why.append(f"gains {k}")
            for k, d in up["vars"].items():
                why.append(f"{k} {'+' if d > 0 else ''}{G._num(d)}")
            if m["type"] == "Power" or m["rarity"] == "Rare":
                gain *= 1.3
            out.append((round(gain, 2), m["name"], ", ".join(why)))
        best = {}
        for g, n, w in out:
            if n not in best or g > best[n][0]:
                best[n] = (g, n, w)
        return sorted(best.values(), key=lambda x: -x[0])

    def removal_priority(self):
        out = []
        for m, lvl, _ in self.cards:
            kws = G.card_keywords(m, lvl)
            if "Eternal" in kws:
                continue
            if m["type"] in ("Curse", "Status"):
                out.append((99, m["name"], "curse"))
            elif m["rarity"] == "Basic":
                sc, why = self.score(m, lvl)
                if not any(w.startswith(("uses your", "feeds", "boosts", "scales")) for w in why):
                    out.append((50 - sc, m["name"], "starter card with no synergy"))
        seen, res = set(), []
        for s in sorted(out, key=lambda x: -x[0]):
            if s[1] not in seen:
                seen.add(s[1])
                res.append(s)
        return res

    def candidates(self, character: str):
        pool = character.lower()
        for k, m in self.gd["cards"].items():
            if m["pool"] == pool and m["rarity"] in ("Common", "Uncommon", "Rare"):
                yield k, m


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #
# Rough HP cost of one fight (a decent deck) when no simulation of your deck is available yet,
# by act; multiplied up for ascension 8 (more enemy HP) and 9 (more enemy damage).
DEFAULT_COST = {"weak": (6, 10, 14), "normal": (10, 15, 20), "elite": (24, 30, 38), "boss": (40, 50, 60)}


def fight_costs_default(act, asc):
    m = (1.08 if asc >= 8 else 1.0) * (1.12 if asc >= 9 else 1.0)
    a = min(max(act, 0), 2)
    return {k: v[a] * m for k, v in DEFAULT_COST.items()}


def routes(save: dict, hp: int, max_hp: int, gold: int, costs=None, asc=0):
    """Score every path to the boss by walking it with your HP.

    costs: expected HP lost per fight kind (from simulating your deck); defaults by act/ascension.
    Fights cost HP, rest sites heal 30% of max HP when you are below ~60% (else upgrade),
    elites give relics, shops matter if you can afford a removal. Paths that would leave you
    near 0 HP before the boss are penalised hard.
    """
    m = S.parse_map(save)
    if not m:
        return []
    cur, nxt = S.current_and_next(m)
    nodes = m["nodes"]
    paths = []

    def walk(k, acc):
        acc = acc + [k]
        kids = [c for c in nodes[k]["children"] if c in nodes]
        if not kids:
            paths.append(acc)
            return
        for c in kids:
            walk(c, acc)

    for k in nxt:
        if k in nodes:
            walk(k, [])
    act = save.get("current_act_index", 0)
    c = costs or fight_costs_default(act, asc)
    removal = 100 if asc >= 6 else 75
    scored = []
    for p in paths:
        cnt = Counter(nodes[k]["type"] for k in p)
        h, low, lost, value, grow = hp, hp, 0.0, 0.0, 1.0
        for k in p:
            t = nodes[k]["type"]
            if t in ("monster", "elite", "unknown"):
                d = (c["elite"] if t == "elite" else c["normal"] * (0.45 if t == "unknown" else 1.0)) * grow
                grow *= 0.95                         # the deck improves with each card reward
                h -= d
                lost += d
                value += 6.0 if t == "elite" else 1.5 if t == "monster" else 1.8
            elif t == "rest_site":
                if h < max_hp * 0.6:
                    h = min(max_hp, h + max_hp * 0.3)
                else:
                    value += 2.0                     # upgrade instead
            elif t == "treasure":
                value += 3.0
            elif t == "shop":
                value += 2.5 if gold >= removal else 0.8
            low = min(low, h)
        boss_margin = h - c["boss"]
        danger = 0.6 * max(0.0, -low)                # HP you would need from potions/events/luck
        if low < max_hp * 0.2:
            danger += 6
        danger += 0.3 * max(0.0, -boss_margin)
        score = value - 0.12 * lost - danger
        scored.append((round(score, 1), p, cnt, round(low), round(h)))
    scored.sort(key=lambda x: -x[0])
    uniq, seen = [], set()
    for row in scored:
        sig = tuple(row[1][:3])
        if sig in seen:
            continue
        seen.add(sig)
        uniq.append(row)
    return uniq, len(paths), nodes, c


# --------------------------------------------------------------------------- #
# Report
# --------------------------------------------------------------------------- #
def find_cards(gd, names: list[str], pool: str | None = None):
    by_name = {}
    for k, m in gd["cards"].items():
        by_name.setdefault(m["name"].lower(), []).append((k, m))
    out = []
    for raw in names:
        n = raw.strip().lower()
        up = n.endswith("+")
        n = n.rstrip("+").strip()
        if not n:
            continue
        hit = by_name.get(n)
        if not hit:
            close = difflib.get_close_matches(n, list(by_name), 1, 0.6)
            hit = by_name[close[0]] if close else None
        if not hit:
            out.append((raw.strip(), None, 0))
            continue
        hit.sort(key=lambda km: km[1]["pool"] != pool)
        out.append((raw.strip(), hit[0][1], 1 if up else 0))
    return out


def rank_offer(save: dict, names: list[str], gd=None) -> str:
    gd = gd or G.load(log=lambda *a: None)
    p = save["players"][0]
    deck = Deck(gd, p)
    pool = S.pretty(p["character_id"]).lower()
    rows = []
    for raw, m, lvl in find_cards(gd, names, pool):
        if m is None:
            rows.append((-99, f"  ? {raw}: not found"))
            continue
        sc, why = deck.score(m, lvl)
        rows.append((sc, f"  {sc:>5.1f}  {m['name']}{'+' if lvl else ''}  {G.describe_card(m, lvl)}\n"
                         f"         why: {'; '.join(why)}"))
    rows.sort(key=lambda r: -r[0])
    best = rows[0][0] if rows else 0
    tail = "\n  Tip: if every score is low (< 3), skipping keeps your deck lean." if best < 3 else ""
    return "Offered cards, best first:\n" + "\n".join(r[1] for r in rows) + tail + "\n"


ASC_GUIDE = {
    1: "more elites on the map (8 instead of 5): you can't dodge them all, so your deck must beat elites by act 2",
    3: "25% less gold: a shop visit buys less, prioritise one removal or one key relic",
    4: "one fewer potion slot: use potions freely in hallway fights rather than hoarding",
    5: "Ascender's Bane is in your deck and can't be removed: deck thinning matters more",
    6: "card removal costs 100 gold (+50 each time)",
    7: "fewer rares and upgraded rewards: take strong commons/uncommons, don't wait for rares",
    8: "enemies have more HP: front-loaded damage and AoE gain value, slow scaling loses some",
    9: "enemies hit harder: block, Frost and Weak gain value; elites at low HP are much riskier",
    10: "two bosses at the end of act 3: keep HP and potions for the double boss",
}


def guide(save: dict, gd=None, costs=None) -> str:
    gd = gd or G.load(log=lambda *a: None)
    if not gd:
        return "Game data unavailable (Slay the Spire 2 install not found).\n"
    p = save["players"][0]
    deck = Deck(gd, p)
    char = S.pretty(p["character_id"])
    st = deck.stats()
    asc = int(save.get("ascension", 0) or 0)
    L = [f"RUN GUIDE - {char}, Ascension {asc}, Act {save['current_act_index'] + 1}, HP {p['current_hp']}/{p['max_hp']}, "
         f"Gold {p['gold']}  (game data {gd['version']}{', OUT OF DATE' if gd.get('stale') else ''})",
         "Heuristic scores, not guarantees: each line shows its reasons.", ""]
    if asc:
        L.append(f"ASCENSION {asc} - what changes for your decisions")
        L += [f"  A{k}: {v}" for k, v in ASC_GUIDE.items() if k <= asc]
        L.append("")

    L.append("DECK MATH")
    t = st["types"]
    L.append(f"  {st['size']} cards ({t.get('Attack', 0)} attacks, {t.get('Skill', 0)} skills, "
             f"{t.get('Power', 0)} powers, {st['unplayable']} unplayable). Avg cost {st['avg_cost']} "
             f"vs {st['energy_per_turn']} energy/turn; you see the whole deck every ~{st['turns_to_cycle']} turns.")
    L.append(f"  Damage {st['damage_per_energy']}/energy, Block {st['block_per_energy']}/energy, "
             f"{st['draw_cards']} extra draw, {st['aoe_attacks']} AoE attacks, {st['block_cards']} block cards.")
    needs = [k for k, v in deck.needs().items() if v]
    L.append(f"  Missing: {', '.join(needs) if needs else 'nothing major'}")
    L.append("")

    L.append("ARCHETYPES (what your cards and relics build toward)")
    arch = deck.archetypes()[:5]
    if not arch:
        L.append("  None yet: take cards that create a plan (scaling powers, orb/poison/strength engines).")
    for c, w in arch:
        L.append(f"  {c:<11} makers: {', '.join(sorted(set(deck.givers[c])))}")
        if deck.wanters[c]:
            L.append(f"  {'':<11} payoffs: {', '.join(sorted(set(deck.wanters[c])))}")
    L.append("")

    L.append("UPGRADE FIRST (rest sites)")
    for g, n, why in deck.upgrade_priority()[:5]:
        L.append(f"  {n:<18} +{g:.2f}  ({why})")
    L.append("")

    L.append("REMOVE FIRST (shops / events)")
    rem = deck.removal_priority()[:4]
    L += [f"  {n:<18} {why}" for _, n, why in rem] or ["  nothing obvious"]
    L.append("")

    L.append(f"BEST CARDS TO LOOK FOR ({char} pool, scored for this deck)")
    scored = []
    for k, m in deck.candidates(char):
        sc, why = deck.score(m)
        scored.append((sc, m, why))
    scored.sort(key=lambda x: -x[0])
    for rarity in ("Common", "Uncommon", "Rare"):
        top = [x for x in scored if x[1]["rarity"] == rarity][:4]
        L.append(f"  {rarity}:")
        for sc, m, why in top:
            L.append(f"    {sc:>5.1f}  {m['name']:<18} {G.describe_card(m)}")
            L.append(f"           why: {'; '.join(why[:4])}")
    L.append("")

    r = routes(save, p["current_hp"], p["max_hp"], p["gold"], costs, asc)
    if r:
        best, total, nodes, c = r
        src = "simulated for YOUR deck" if costs else "default estimate (Deck sim refines this)"
        L.append(f"ROUTES TO THE BOSS ({total} possible from here; top 3 for {p['current_hp']}/{p['max_hp']} HP, "
                 f"{p['gold']} gold)")
        L.append(f"  Expected HP lost per fight at A{asc} ({src}): hallway {c['normal']:.0f}, "
                 f"elite {c['elite']:.0f}, boss {c['boss']:.0f}")
        for sc, path, cnt, low, end in best[:3]:
            ids = " > ".join(nodes[k]["id"] + S.MAP_SYMBOLS.get(nodes[k]["type"], "?") for k in path)
            L.append(f"  score {sc:>5}: {cnt['elite']} elite, {cnt['rest_site']} rest, {cnt['unknown']} unknown, "
                     f"{cnt['shop']} shop, {cnt['treasure']} treasure, {cnt['monster']} fights"
                     + (f"  -> lowest HP ~{low}, reach boss with ~{end}" if low > 0 else
                        f"  -> short by ~{-low} HP on the way (needs potions/healing)"))
            L.append(f"             {ids}")
        L.append("  (Each path is walked with your HP: fights cost the expected HP above, rests heal 30% when you're"
                 " below 60%, elites are worth a relic; paths that drop you near 0 are penalised.)")
        L.append("  Quick estimate only: the Routes tab plays every path out hundreds of times (cards, relics, boss).")
    try:                                  # what the next ? rooms hold (the game pre-rolls the event order)
        import sts_events as EV
        data = EV.load(lambda *a: None)
        if data:
            L.append("")
            L.append("EVENTS")
            act, anc, _, _ = EV.act_info(save)
            if anc in data["events"] and EV.ancient_pending(save, data):
                L.append(f"  Ancient blessing waiting: {data['events'][anc]['name']} - mark the 3 offers on the Events tab"
                         " and press 'Rank blessings'.")
            nxt = [data["events"][e]["name"] for e, ok in EV.next_events(save, data) if ok][:4]
            if nxt:
                L.append(f"  Your next ? events will be: {', '.join(nxt)} (in that order, if a ? room rolls an event).")
                L.append("  The Events tab simulates every option of each with your deck.")
    except Exception:
        pass
    return "\n".join(L) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("save", nargs="?")
    ap.add_argument("--rank", help="comma-separated card names you are offered")
    a = ap.parse_args()
    path = a.save or S.find_current_save()
    if not path:
        raise SystemExit("No current run found.")
    save = S.load_save(path)
    print(rank_offer(save, a.rank.split(",")) if a.rank else guide(save))


if __name__ == "__main__":
    main()
