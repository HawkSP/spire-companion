"""What predicts clearing an act - learned from YOUR run history (machine learning, numpy only).

Every act you entered in a finished run is one example: the situation after the act's Ancient (ascension, act,
HP %, max HP, deck size, upgrades, relics, gold, elites so far, cards removed so far, deck "junk") and whether you
went on to beat that act's boss. A logistic regression with L2 regularisation (fitted by Newton's method) learns
how each of those moves your odds; 5-fold cross-validation says how much better than a guess it is.

It answers two things:
  - your chance to clear the act you're in, from where you are now (Overview / Run History), and
  - which of those factors matter most in YOUR runs (Run History > Your habits).

It only sees what the history files record, and a few hundred acts is not much data: treat it as a second
opinion next to the simulations, not as gospel. It retrains by itself when a new run is finished.
"""
import json
import math
from pathlib import Path

import numpy as np

import sts_history as H
import sts_home

HERE = Path(__file__).parent
MODEL_FILE = sts_home.DATA / "act_model.json"

FEATURES = [
    ("asc", "Ascension"), ("act2", "Act 2"), ("act3", "Act 3"), ("hp_frac", "HP %"),
    ("maxhp", "Max HP"), ("deck", "Cards in deck"), ("upgrades", "Upgraded cards"), ("relics", "Relics"),
    ("gold", "Gold"), ("elites", "Elites fought so far"), ("removed", "Cards removed so far"),
    ("junk", "Strikes, Defends and curses in deck"), ("progress", "How far into the act"),
]
L2 = 1.0
BASIC = ("STRIKE", "DEFEND")


def _is_junk(cid):
    k = (cid or "").split(".", 1)[-1]
    return k.startswith(BASIC) or H._is_curse(cid)


def _starting_deck(run, pid):
    """The deck before floor 1: final cards from floor 1 + floor-1 cards removed/transformed later - floor-1 gains."""
    p = (run.get("players") or [{}])[0]
    deck = [H.card_id(c) for c in p.get("deck") or [] if c.get("floor_added_to_deck") == 1]
    first = None
    for act in run.get("map_point_history") or []:
        for pt in act:
            st = H._stats(pt, pid)
            if first is None:
                first = st
            for c in st.get("cards_removed") or []:
                if c.get("floor_added_to_deck") == 1:
                    deck.append(c.get("id"))
            for t in st.get("cards_transformed") or []:
                if t["original_card"].get("floor_added_to_deck") == 1:
                    deck.append(t["original_card"]["id"])
                if t["final_card"].get("floor_added_to_deck") == 1 and t["final_card"]["id"] in deck:
                    deck.remove(t["final_card"]["id"])
    for c in (first or {}).get("cards_gained") or []:
        if H.card_id(c) in deck:
            deck.remove(H.card_id(c))
    return deck


def act_states(run):
    """[(run act, features, cleared)] after every floor of every act a finished run entered."""
    if run.get("was_abandoned"):
        return []
    outc = H.act_outcomes(run)
    if not outc:
        return []
    p = (run.get("players") or [{}])[0]
    pid = p.get("id", 1)
    deck = _starting_deck(run, pid)        # rebuild the deck floor by floor
    upgrades = relics = elites = removed = 0
    out = []
    for ai, act in enumerate(run.get("map_point_history") or []):
        for j, pt in enumerate(act):
            st = H._stats(pt, pid)
            gained = [H.card_id(c) for c in st.get("cards_gained") or []]
            rem = [c.get("id") for c in st.get("cards_removed") or []]
            for c in gained:
                deck.append(c)
            for c in rem:
                if c in deck:
                    deck.remove(c)
            for t in st.get("cards_transformed") or []:
                a, b = t["original_card"]["id"], t["final_card"]["id"]
                if a in deck:
                    deck.remove(a)
                deck.append(b)
            removed += sum(1 for c in rem if c not in gained)
            upgrades += len(st.get("upgraded_cards") or []) - len(st.get("downgraded_cards") or [])
            upgrades += sum(1 for c in st.get("cards_gained") or [] if c.get("current_upgrade_level"))
            relics += sum(1 for c in st.get("relic_choices") or [] if c.get("was_picked"))
            relics -= len(st.get("relics_removed") or [])
            if pt["map_point_type"] == "elite":
                elites += 1
            hp, mx = st.get("current_hp", 0), max(1, st.get("max_hp", 1))
            if hp <= 0 or j == len(act) - 1:          # dead, or the boss is resolved: the outcome is known
                continue
            f = {"asc": run.get("ascension", 0), "act2": int(ai == 1), "act3": int(ai >= 2), "hp_frac": hp / mx,
                 "maxhp": mx, "deck": len(deck), "upgrades": upgrades, "relics": relics + 1,
                 "gold": st.get("current_gold", 0), "elites": elites, "removed": removed,
                 "junk": sum(1 for c in deck if _is_junk(c)), "progress": j / max(1, len(act) - 1)}
            if ai + 1 in outc:
                out.append((ai + 1, f, outc[ai + 1]))
    return out


def dataset(char="defect"):
    X, y, meta = [], [], []
    for rid, run in H.load_all():
        if H.char_key((run.get("players") or [{}])[0].get("character")) != char:
            continue
        for act, f, ok in act_states(run):
            X.append([f[k] for k, _ in FEATURES])
            y.append(1.0 if ok else 0.0)
            meta.append((rid, act))
    return np.array(X, float), np.array(y, float), meta


def _fit(X, y, l2=L2, iters=30):
    """Logistic regression, L2-penalised (not on the intercept), Newton-Raphson."""
    n, d = X.shape
    Xb = np.hstack([np.ones((n, 1)), X])
    w = np.zeros(d + 1)
    reg = np.full(d + 1, l2)
    reg[0] = 0.0
    for _ in range(iters):
        z = Xb @ w
        p = 1 / (1 + np.exp(-np.clip(z, -30, 30)))
        g = Xb.T @ (p - y) + reg * w
        Hm = (Xb * (p * (1 - p))[:, None]).T @ Xb + np.diag(reg)
        step = np.linalg.solve(Hm, g)
        w -= step
        if np.abs(step).max() < 1e-8:
            break
    return w


def _pred(w, X):
    return 1 / (1 + np.exp(-np.clip(np.hstack([np.ones((len(X), 1)), X]) @ w, -30, 30)))


def _auc(y, p):
    pos, neg = p[y == 1], p[y == 0]
    if not len(pos) or not len(neg):
        return None
    ranks = np.argsort(np.argsort(np.concatenate([pos, neg]))) + 1
    return float((ranks[:len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg)))


def _logloss(y, p):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


def train(char="defect", folds=5, seed=3):
    X, y, meta = dataset(char)
    if len(y) < 25 or y.min() == y.max():
        return None
    mu, sd = X.mean(0), X.std(0)
    sd[sd == 0] = 1
    Z = (X - mu) / sd
    # cross-validation: how well it predicts acts it didn't see, vs. always guessing your average
    # grouped by run, so floors of one run never sit on both sides of a split
    rng = np.random.default_rng(seed)
    runs = sorted({m[0] for m in meta})
    rng.shuffle(runs)
    fold_of = {r: i % folds for i, r in enumerate(runs)}
    fid = np.array([fold_of[m[0]] for m in meta])

    def cv(l2):
        p = np.zeros(len(y))
        for k in range(folds):
            te, tr = fid == k, fid != k
            p[te] = _pred(_fit(Z[tr], y[tr], l2), Z[te])
        return p
    # regularisation strength chosen by cross-validated log-loss (stronger = more cautious predictions)
    tried = {l2: cv(l2) for l2 in (1, 10, 100, 300, 1000, 3000)}
    best_l2 = min(tried, key=lambda l2: _logloss(y, tried[l2]))
    cv_p = tried[best_l2]
    base = np.full(len(y), y.mean())
    w = _fit(Z, y, best_l2)
    coef = [{"key": k, "name": nm, "weight": float(w[i + 1]), "mean": float(mu[i]), "sd": float(sd[i])}
            for i, (k, nm) in enumerate(FEATURES)]
    model = {"char": char, "n": int(len(y)), "acts": len({m for m in meta}), "runs": len({m[0] for m in meta}), "clear_rate": float(y.mean()),
             "intercept": float(w[0]), "coef": coef, "l2": best_l2,
             "cv": {"auc": _auc(y, cv_p), "logloss": _logloss(y, cv_p), "base_logloss": _logloss(y, base),
                    "brier": float(np.mean((cv_p - y) ** 2)), "base_brier": float(np.mean((base - y) ** 2))},
             "files": len(H.run_files()), "features": [k for k, _ in FEATURES]}
    MODEL_FILE.parent.mkdir(exist_ok=True)
    MODEL_FILE.write_text(json.dumps(model, indent=1), encoding="utf-8")
    return model


def model(char="defect"):
    """The trained model, retrained when the number of finished runs changed."""
    try:
        m = json.loads(MODEL_FILE.read_text(encoding="utf-8"))
        if m.get("char") == char and m.get("files") == len(H.run_files()) and m.get("features") == [k for k, _ in FEATURES]                 and [c["name"] for c in m["coef"]] == [n for _, n in FEATURES]:
            return m
    except Exception:
        pass
    return train(char)


def predict(m, f):
    """Chance to clear the act + each factor's push (in log-odds), for a feature dict f."""
    z = m["intercept"]
    parts = []
    for c in m["coef"]:
        x = (f.get(c["key"], c["mean"]) - c["mean"]) / c["sd"]
        parts.append({"name": c["name"], "value": f.get(c["key"]), "push": c["weight"] * x})
        z += c["weight"] * x
    return 1 / (1 + math.exp(-z)), sorted(parts, key=lambda x: -abs(x["push"]))


def live_features(save):
    """The same features for the run in progress (state now, within the current act)."""
    import sts_analysis as A
    p = save["players"][0]
    deck = p.get("deck") or []
    act = save.get("current_act_index", 0)
    hist = save.get("map_point_history") or []
    elites = sum(1 for a in hist for pt in a if pt.get("map_point_type") == "elite")
    in_act = len(hist[act]) if act < len(hist) else 0
    height = ((save["acts"][act].get("saved_map") or {}).get("height") or 15) + 2
    removed = sum(len((s.get("cards_removed") or [])) for a in hist for pt in a for s in pt.get("player_stats") or [])
    return {"asc": save.get("ascension", 0), "act2": int(act == 1), "act3": int(act >= 2),
            "hp_frac": p.get("current_hp", 0) / max(1, p.get("max_hp", 1)), "maxhp": p.get("max_hp", 0),
            "deck": len(deck), "upgrades": sum(1 for c in deck if c.get("current_upgrade_level")),
            "relics": len(p.get("relics") or []), "gold": p.get("gold", 0), "elites": elites, "removed": removed,
            "junk": sum(1 for c in deck if _is_junk(c.get("id"))), "progress": max(0, in_act - 1) / height}


def report(m):
    if not m:
        return "Not enough finished runs to learn from yet."
    cv = m["cv"]
    useful = cv["logloss"] < cv["base_logloss"]
    L = [f"LEARNED FROM YOUR RUNS: {m['n']} floor states in {m['acts']} acts of {m['runs']} finished {m['char'].title()} runs",
         f"Cross-validated: AUC {cv['auc']:.2f} (0.5 = guessing), log-loss {cv['logloss']:.3f} vs {cv['base_logloss']:.3f} for always guessing your average",
         ("Better than guessing - usable as a second opinion." if useful else "NOT better than guessing your average yet - shown for insight only."),
         "", "What moves your odds of clearing an act (per 1 standard deviation, in log-odds):"]
    for c in sorted(m["coef"], key=lambda c: -abs(c["weight"])):
        L.append(f"  {c['name']:38} {c['weight']:+.2f}   (typical {c['mean']:.1f} ± {c['sd']:.1f})")
    return "\n".join(L)


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    print(report(train()))
