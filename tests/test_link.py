"""The in-game mod's link: the token check, merging the mod's live deck into the save, and a full card ranking."""
import json
import threading
import time
import types

import pytest

import sts_link as LINK


def _save():
    return {"current_act_index": 0, "ascension": 0, "players": [{
        "character_id": "CHARACTER.DEFECT", "current_hp": 70, "max_hp": 75, "gold": 99,
        "deck": [{"id": "CARD.ZAP", "floor_added_to_deck": 1, "current_upgrade_level": 1},
                 {"id": "CARD.STRIKE_DEFECT", "floor_added_to_deck": 1},
                 {"id": "CARD.GLACIER", "floor_added_to_deck": 5, "enchantment": {"id": "ENCHANTMENT.X", "amount": 2}}],
        "relics": [{"id": "RELIC.CRACKED_CORE", "floor_added_to_deck": 1}]}]}


def test_merge_live_follows_the_game_and_keeps_save_details():
    sv = _save()
    live = LINK.clean_live({"deck": [{"id": "CARD.ZAP", "upg": 1}, {"id": "CARD.GLACIER", "upg": 1}, {"id": "CARD.COOLHEADED"}],
                            "relics": ["RELIC.CRACKED_CORE", "RELIC.ANCHOR"], "hp": 41, "max_hp": 80, "gold": 12})
    m = LINK.merge_live(sv, live)
    p = m["players"][0]
    assert [c["id"] for c in p["deck"]] == ["CARD.ZAP", "CARD.GLACIER", "CARD.COOLHEADED"]     # Strike removed, card added
    glacier = p["deck"][1]
    assert glacier["enchantment"]["id"] == "ENCHANTMENT.X" and glacier["current_upgrade_level"] == 1   # upgraded since
    assert [r["id"] for r in p["relics"]] == ["RELIC.CRACKED_CORE", "RELIC.ANCHOR"]
    assert (p["current_hp"], p["max_hp"], p["gold"]) == (41, 80, 12)
    assert sv["players"][0]["current_hp"] == 70 and len(sv["players"][0]["deck"]) == 3            # the save itself untouched
    assert LINK.merge_live(sv, None) is sv


def test_clean_live_drops_what_it_does_not_expect():
    live = LINK.clean_live({"deck": [{"id": "CARD.ZAP", "upg": 999}, {"id": "../etc"}, {"id": 5}], "relics": ["RELIC.A", "x"],
                            "hp": "lots", "gold": -5, "character": "CHARACTER.DEFECT", "extra": 1})
    assert live == {"deck": [{"id": "CARD.ZAP", "upg": 99}], "relics": ["RELIC.A"], "character": "CHARACTER.DEFECT"}


def test_link_file_is_written_and_removed(tmp_path, monkeypatch):
    f = tmp_path / "link.json"
    monkeypatch.setenv("STS2_LINK_FILE", str(f))
    LINK.publish(4242)
    d = json.loads(f.read_text())
    assert d["port"] == 4242 and d["token"] == LINK.TOKEN
    LINK.withdraw()
    assert not f.exists()


def test_demo_mode_leaves_the_real_link_alone(tmp_path, monkeypatch):
    monkeypatch.delenv("STS2_LINK_FILE", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("STS2_DEMO", "1")
    assert LINK.publish(4242) is None and not (tmp_path / "SpireCompanion").exists()


# ---------- the server refuses the mod's endpoints without the token ----------
@pytest.fixture(scope="module")
def server():
    from http.server import ThreadingHTTPServer
    import webapp
    srv = ThreadingHTTPServer(("127.0.0.1", 0), webapp.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()


def _req(port, path, method="GET", headers=None, body=None):
    import http.client
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = {"Host": f"127.0.0.1:{port}", "Content-Type": "application/json"}
    h.update(headers or {})
    c.request(method, path, body=body, headers=h)
    r = c.getresponse()
    return r.status, r.read()


@pytest.mark.parametrize("token", [None, "", "wrong"])
def test_link_needs_the_token(server, token):
    h = {} if token is None else {LINK.HEADER: token}
    assert _req(server, "/api/link/hello", headers=h)[0] == 403
    assert _req(server, "/api/link/offer", "POST", h, b"{}")[0] == 403


def test_link_with_the_token_gets_past_the_check(server):
    h = {LINK.HEADER: LINK.TOKEN}
    assert _req(server, "/api/link/hello", headers=h)[0] != 403
    assert _req(server, "/api/link/hello", headers=dict(h, Host="attacker.example"))[0] == 403    # Host still checked


# ---------- the whole round trip, as the mod does it ----------
@pytest.mark.game
def test_mod_round_trip(gd, demo_save, fast, monkeypatch):
    import webapp
    monkeypatch.setattr(webapp, "ST", types.SimpleNamespace(gd=gd, save=demo_save, version=1, last_seen=0))
    p = demo_save["players"][0]
    live = {"character": p["character_id"], "deck": [{"id": c["id"], "upg": c.get("current_upgrade_level", 0)} for c in p["deck"]],
            "relics": [r["id"] for r in p["relics"]], "hp": p["current_hp"], "max_hp": p["max_hp"], "gold": p["gold"]}
    offered = [{"id": "CARD.BALL_LIGHTNING", "upg": 0}, {"id": "CARD.COOLHEADED", "upg": 0}, {"id": "CARD.HOLOGRAM", "upg": 1}]
    code, r = webapp.link_ask({"mod": "test", "cards": offered, "live": live})
    assert code == 200 and "job" in r
    t = time.time()
    while True:
        code, j = webapp.link_job(r["job"])
        if j["status"] != "running" or time.time() - t > 300:
            break
        time.sleep(0.3)
    assert j["status"] == "done", j
    assert {(x["id"], x["upg"]) for x in j["rows"]} == {(c["id"], c["upg"]) for c in offered}
    assert j["verdict"] in ("take", "close", "skip") and all(isinstance(x["sim"], float) for x in j["rows"])
    assert LINK.status()["connected"] and LINK.status()["mod"] == "test"


# ---------- installing the mod into the game's mods folder ----------
def test_mod_install_and_remove(tmp_path, monkeypatch):
    import sts_mod
    built = tmp_path / "built"
    built.mkdir()
    (built / "SpireCompanion.dll").write_bytes(b"MZ")
    (built / "SpireCompanion.json").write_text('{"id": "SpireCompanion", "version": "9.9.9"}')
    monkeypatch.setattr(sts_mod, "bundled", lambda: built)
    game = tmp_path / "game"
    game.mkdir()
    assert sts_mod.status(game) == {"available": "9.9.9", "installed": None, "game_found": True,
                                    "path": str(game / "mods" / "SpireCompanion"), "update": False}
    assert sts_mod.install(game)["installed"] == "9.9.9"
    (built / "SpireCompanion.json").write_text('{"id": "SpireCompanion", "version": "9.9.10"}')
    assert sts_mod.status(game)["update"] is True
    assert sts_mod.remove(game)["installed"] is None and not (game / "mods" / "SpireCompanion").exists()


def test_mod_remove_leaves_other_folders_alone(tmp_path):
    import sts_mod
    other = tmp_path / "mods" / "SpireCompanion"
    other.mkdir(parents=True)
    (other / "something_else.txt").write_text("not ours")
    with pytest.raises(RuntimeError):
        sts_mod.remove(tmp_path)
    assert (other / "something_else.txt").exists()


def test_clean_shop_keeps_only_real_items():
    items = LINK.clean_shop([{"kind": "card", "id": "CARD.ZAP", "price": 50, "upg": 1}, {"kind": "relic", "id": "RELIC.ANCHOR", "price": 150},
                             {"kind": "relic", "id": "CARD.ZAP", "price": 1}, {"kind": "weapon", "id": "WEAPON.X", "price": 1},
                             {"kind": "potion", "id": "POTION.FIRE_POTION", "price": -3}, {"kind": "potion", "id": "POTION.X"}])
    assert items == [{"kind": "card", "id": "CARD.ZAP", "price": 50, "upg": True},
                     {"kind": "relic", "id": "RELIC.ANCHOR", "price": 150, "upg": False}]


def test_map_answer_waits_for_the_save_to_catch_up(monkeypatch):
    import webapp
    res = {"options": [{"node": "3,6", "type": "monster", "p_win": 0.8, "value": 1.2}], "p_win": 0.8}
    monkeypatch.setitem(webapp.JOBS, "m1", {"kind": "strategy", "status": "done", "error": None, "log": [], "result": res,
                                            "params": {"travelable": [[4, 2]]}})
    assert webapp.link_job("m1")[1]["status"] == "stale"                 # the game is a room ahead of the save
    webapp.JOBS["m1"]["params"] = {"travelable": [[3, 6], [3, 5]]}
    out = webapp.link_job("m1")[1]
    assert out["status"] == "done" and out["best"] == [3, 6] and out["rows"][0]["p_win"] == 0.8


@pytest.mark.game
def test_deck_view_info(gd, demo_save, monkeypatch):
    import webapp
    monkeypatch.setattr(webapp, "ST", types.SimpleNamespace(gd=gd, save=demo_save, version=1, last_seen=0))
    code, r = webapp.link_ask({"kind": "deck", "mod": "test", "live": {}})
    assert code == 200 and "job" in r
    t = time.time()
    while webapp.link_job(r["job"])[1]["status"] == "running" and time.time() - t < 30:
        time.sleep(0.05)
    j = webapp.link_job(r["job"])[1]
    assert j["status"] == "done", j
    rows = j["rows"]
    assert sorted(x["fit"] for x in rows) == list(range(1, j["size"] + 1))          # every card ranked once
    assert any(x["upgrade"] == 1 for x in rows) and all(x["upg"] == 0 for x in rows if x["upgrade"])
    assert any(x["tier"] for x in rows)


@pytest.mark.game
def test_rest_site_follows_your_hp(gd, demo_save, fast, monkeypatch):
    """Standing at a rest site: values for each option, and the route plan's pick changes with your HP."""
    import copy
    import webapp
    sv = copy.deepcopy(demo_save)
    vis = sv["visited_map_coords"][-1]
    for pt in sv["acts"][sv["current_act_index"]]["saved_map"]["points"]:
        if pt["coord"] == vis:
            pt["type"] = "rest_site"
    monkeypatch.setattr(webapp, "ST", types.SimpleNamespace(gd=gd, save=sv, version=1, last_seen=0))
    p = sv["players"][0]
    rel = [r["id"] for r in p["relics"] if r["id"] != "RELIC.MINIATURE_TENT"]
    out = {}
    for hp in (p["max_hp"] - 2, p["max_hp"] // 5):
        code, r = webapp.link_ask({"kind": "rest", "mod": "t", "options": ["HEAL", "SMITH", "LIFT"], "heal": p["max_hp"] * 3 // 10,
                                   "live": {"hp": hp, "max_hp": p["max_hp"], "relics": rel}})
        t = time.time()
        while webapp.link_job(r["job"])[1]["status"] == "running" and time.time() - t < 300:
            time.sleep(0.2)
        j = webapp.link_job(r["job"])[1]
        assert j["status"] == "done", j
        assert {x["key"] for x in j["rows"]} == {"HEAL", "SMITH"}              # Lift isn't simulated: no made-up number
        assert j["plan"] and j["any_number"] is False
        out[hp] = j
    hi, lo = out[p["max_hp"] - 2], out[p["max_hp"] // 5]
    assert hi["best"] == "SMITH"                                                # nearly full: healing is worthless
    heal = lambda j: next(x["value"] for x in j["rows"] if x["key"] == "HEAL")
    assert heal(lo) > heal(hi)                                                  # and worth more the lower you are


def test_boss_tiebreak_needs_a_clear_point(monkeypatch):
    """Close on HP saved: the route planner's boss win chance decides, but only by a point or more."""
    import webapp
    wins = {"CARD.A": 0.70, "CARD.B": 0.66, None: 0.60}
    monkeypatch.setattr(webapp.STRAT, "solve", lambda s, log=None: {"p_win": wins[
        next((c["id"] for c in s["players"][0]["deck"] if c["id"] in wins), None)]})
    sv = {"players": [{"deck": [{"id": "CARD.ZAP"}]}]}
    rows = [{"id": "CARD.B", "upg": False, "name": "B", "sim": 1.0, "noise": 0.8},
            {"id": "CARD.A", "upg": False, "name": "A", "sim": 0.7, "noise": 0.8}]
    tb = webapp.boss_tiebreak(sv, rows, {"kind": "close", "pick": rows[0]}, lambda *a: None)
    assert tb["pick"] == "A" and {r["name"] for r in tb["rows"]} == {"A", "B", "Skip"}
    wins["CARD.A"] = 0.665                                                     # half a point: not enough
    tb = webapp.boss_tiebreak(sv, rows, {"kind": "close", "pick": rows[0]}, lambda *a: None)
    assert tb["pick"] is None
    assert sv["players"][0]["deck"] == [{"id": "CARD.ZAP"}]                    # the save itself untouched
