"""Game-update comparison: what changed, and whether the simulator picks it up by itself."""
import copy

import pytest

import sts_patch as P


def test_diff_basics():
    old = {"version": "1", "cards": {"CARD.A": {"name": "A", "vars": {"Damage": 6}}, "CARD.B": {"name": "B"}}}
    new = {"version": "2", "cards": {"CARD.A": {"name": "A", "vars": {"Damage": 7}}, "CARD.C": {"name": "C"}}}
    d = {c["id"]: c for c in P.diff(old, new)}
    assert d["CARD.A"]["change"] == "changed" and d["CARD.A"]["fields"] == ["vars"]
    assert d["CARD.B"]["change"] == "removed" and d["CARD.C"]["change"] == "new"


def test_record_keeps_history(tmp_path, monkeypatch):
    monkeypatch.setattr(P, "FILE", tmp_path / "patch_changes.json")
    a = {"version": "1", "assembly_hash": "x", "cards": {}}
    b = {"version": "2", "assembly_hash": "y", "cards": {"CARD.N": {"name": "N"}}}
    assert P.record(a, a) is None                   # same game version: nothing to record
    e = P.record(a, b)
    assert e["to"] == "2" and len(e["changes"]) == 1 and P.load_all()[0]["seen"] is False
    P.mark_seen()
    assert P.load_all()[0]["seen"] is True


def test_word_diff():
    parts = P.word_diff("Deal 6 damage.", "Deal 7 damage twice.")
    assert {"t": "6", "op": "del"} in parts and any(p["op"] == "add" and "7" in p["t"] for p in parts)
    assert "".join(p["t"] for p in parts if p["op"] != "del") == "Deal 7 damage twice."


@pytest.mark.game
def test_classify_a_made_up_patch(gd, tmp_path, monkeypatch):
    import sts_sim as S
    S._init_pools()
    old = copy.deepcopy(gd)
    new = copy.deepcopy(gd)
    cards = new["cards"]

    def generic_full():
        for k, c in gd["cards"].items():
            if c["class"] in S.SPECIAL or c["class"] in S.HOOKED_POWERS or c["type"] in ("Status", "Curse"):
                continue
            try:
                if S.coverage(S.tmpl(k, False)) == "full" and c["vars"]:
                    return k
            except Exception:
                continue

    gen = generic_full()
    special = next(k for k, c in gd["cards"].items() if c["class"] in S.SPECIAL)
    gen2 = next(k for k in (k for k, c in gd["cards"].items() if k != gen and c["class"] not in S.SPECIAL
                            and c["class"] not in S.HOOKED_POWERS and c["type"] in ("Attack", "Skill"))
                if S.coverage(S.tmpl(k, False)) == "full")
    removed = next(k for k in gd["cards"] if k not in (gen, gen2, special))

    v = next(iter(cards[gen]["vars"]))
    cards[gen]["vars"][v] = (cards[gen]["vars"][v] or 0) + 1                      # numbers only
    cards[special]["text"] += "\nExhaust your hand."                              # hand-written card, new wording
    cards[gen2]["text"] += "\nSummon a friendly frog."                            # generic card, wording it can't read
    cards["CARD.TEST_NEW_OK"] = dict(copy.deepcopy(gd["cards"][gen]), name="Test New OK")
    cards["CARD.TEST_NEW_ODD"] = dict(copy.deepcopy(gd["cards"][gen]), name="Test New Odd", text="Summon a friendly frog.")
    del cards[removed]
    rel = new["relics"]
    rv = next(k for k, r in rel.items() if r["class"] == "Regalite")             # simulator reads its numbers (rvar)
    hard = next(k for k, r in rel.items() if r["class"] in S.SIM_RELICS and r["class"] not in P._rvar_relics(P._sources())
                and r.get("vars"))
    off = next(k for k, r in rel.items() if r["class"] not in S.SIM_RELICS and r.get("vars"))
    for k in (rv, hard, off):
        n = next(iter(rel[k]["vars"]))
        rel[k]["vars"][n] = (rel[k]["vars"][n] or 0) + 1
    new["version"] = "test-next"

    monkeypatch.setattr(S, "gd", lambda: new)                                     # the simulator sees the new data
    monkeypatch.setattr(S, "_T", {})
    res = P.classify({"from": old["version"], "to": new["version"], "changes": P.diff(old, new)})
    st = {r["id"]: r["status"] for r in res["rows"]}
    assert st[gen] == "auto"
    assert st[special] == "check"
    assert st[gen2] == "check"
    assert st["CARD.TEST_NEW_OK"] == "auto"
    assert st["CARD.TEST_NEW_ODD"] == "not_modelled"
    assert st[removed] == "removed"
    assert st[rv] == "auto" and st[hard] == "check" and st[off] == "info"
    assert res["counts"]["check"] >= 3
    row = next(r for r in res["rows"] if r["id"] == gen)
    assert row["numbers"] and "→" in row["numbers"][0]
