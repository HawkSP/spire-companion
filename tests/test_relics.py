"""Relics that change decisions outside combat: their saved counters, and how the route planner, shop and card
advice use them. The fights are a stand-in here (fixed HP losses), so these test the decisions, not the combat sim."""
import copy

import pytest


def _relic(rid, ints=None, bools=None):
    props = {}
    if ints:
        props["ints"] = [{"name": k, "value": v} for k, v in ints.items()]
    if bools:
        props["bools"] = [{"name": k, "value": v} for k, v in bools.items()]
    return {"id": rid, "props": props} if props else {"id": rid}


def test_relic_counters_come_from_the_save():
    import sts_routes as RT
    save = {"players": [{"relics": [_relic("RELIC.SWORD_OF_STONE", ints={"ElitesDefeated": 3}),
                                    _relic("RELIC.MAW_BANK", bools={"HasItemBeenBought": False}),
                                    _relic("RELIC.ANCHOR")]}]}
    props = RT.relic_props(save)
    assert props["RELIC.SWORD_OF_STONE"] == {"ElitesDefeated": 3}
    assert props["RELIC.MAW_BANK"] == {"HasItemBeenBought": False} and props["RELIC.ANCHOR"] == {}


def test_burnt_out_pumpkin_candle_gives_no_energy():
    import sts_analysis as A
    lit = _relic("RELIC.PUMPKIN_CANDLE", ints={"KindleCount": 2})
    out = _relic("RELIC.PUMPKIN_CANDLE", ints={"KindleCount": 0})
    assert not A._spent(lit, {}) and A._spent(out, {})


@pytest.mark.game
def test_eggs_upgrade_the_cards_you_add(gd):
    import sts_analysis as A
    atk = next(k for k, c in gd["cards"].items() if c["type"] == "Attack" and c["rarity"] == "Common")
    skl = next(k for k, c in gd["cards"].items() if c["type"] == "Skill" and c["rarity"] == "Common")
    assert A.added((atk, False), ("RELIC.MOLTEN_EGG",)) == (atk, True)
    assert A.added((skl, False), ("RELIC.MOLTEN_EGG",)) == (skl, False)
    assert A.added((skl, False), ("RELIC.TOXIC_EGG",)) == (skl, True)
    assert A.with_added([(atk, False)], [(atk, False)], ("RELIC.MOLTEN_EGG",)) == [(atk, False), (atk, True)]


def _fake_fights(monkeypatch):
    """Stand-in fights: a hallway fight costs 6 HP, an elite 14, the boss 40; 1-HP enemies cost nothing and Sword
    of Jade takes a third off."""
    import sts_analysis as A
    import sts_strategy as ST

    def fake_map(self, jobs, label="", fn=None, cache=True):
        out = []
        for j in jobs:
            deck, mons, kind, relics, pots, maxhp, energy, slots, seeds, beam = j
            loss = {"normal": 6, "elite": 14, "boss": 40}[kind]
            if all(m.get("hp") == 1 for m in mons):
                loss = 0
            elif "RELIC.SWORD_OF_JADE" in relics:
                loss = loss * 2 // 3
            out.append([(loss, 0)] * len(seeds))
        return out
    monkeypatch.setattr(A.Runner, "map", fake_map)
    return ST


def _with_relics(save, *relics):
    sv = copy.deepcopy(save)
    sv["players"][0]["relics"] = list(sv["players"][0]["relics"]) + list(relics)
    return sv


@pytest.mark.game
def test_route_planner_uses_sword_of_stone_and_winged_boots(gd, demo_save, fast, monkeypatch):
    ST = _fake_fights(monkeypatch)
    base = ST.solve(demo_save, log=lambda *a: None, rollouts=200)
    assert base and not any(o["boots"] for o in base["options"])
    # one elite short of Sword of Jade: the fights after the next elite are played with it, and the plan says so
    sword = ST.solve(_with_relics(demo_save, _relic("RELIC.SWORD_OF_STONE", ints={"ElitesDefeated": 4})),
                     log=lambda *a: None, rollouts=200)
    assert any("Sword of Stone: 1 more elite" in x for x in sword["relic_effects"])
    assert any(f["jade"] for f in sword["fights"])
    assert sword["p_win"] >= base["p_win"] - 1e-9
    # Winged Boots: every room of the next row is on offer, the off-path ones marked as using a charge
    boots = ST.solve(_with_relics(demo_save, _relic("RELIC.WINGED_BOOTS", ints={"TimesUsed": 1})),
                     log=lambda *a: None, rollouts=200)
    assert any("Winged Boots: 2 free moves" in x for x in boots["relic_effects"])
    assert len(boots["options"]) >= len(base["options"])
    used = ST.solve(_with_relics(demo_save, _relic("RELIC.WINGED_BOOTS", ints={"TimesUsed": 3})),
                    log=lambda *a: None, rollouts=200)
    assert not any(o["boots"] for o in used["options"])


@pytest.mark.game
def test_rest_site_relics_change_the_rest_options(gd, demo_save, fast, monkeypatch):
    ST = _fake_fights(monkeypatch)
    sv = copy.deepcopy(demo_save)
    vis = sv["visited_map_coords"][-1]
    for pt in sv["acts"][sv["current_act_index"]]["saved_map"]["points"]:
        if pt["coord"] == vis:
            pt["type"] = "rest_site"
    sv = _with_relics(sv, _relic("RELIC.MEAT_CLEAVER"), _relic("RELIC.PUMPKIN_CANDLE", ints={"KindleCount": 0}),
                      _relic("RELIC.GIRYA", ints={"TimesLifted": 3}))
    res = ST.solve(sv, log=lambda *a: None, rollouts=200,
                   rest_here={"heal": 20, "options": ["HEAL", "SMITH", "COOK", "KINDLE"]})
    keys = {h["key"] for h in res["here"]}
    assert {"HEAL", "SMITH", "COOK", "KINDLE"} <= keys
    effects = " ".join(res["relic_effects"])
    assert "Meat Cleaver" in effects and "Pumpkin Candle" in effects and "Girya" not in effects     # lifted 3 times
