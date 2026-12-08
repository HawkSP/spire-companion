"""Checks that need no game install: settings, save and history reading, the learned model, the web pages."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


# ---------- settings ----------
def test_settings_round_trip(tmp_path, monkeypatch):
    import sts_config as CFG
    monkeypatch.setattr(CFG, "FILE", tmp_path / "settings.json")
    CFG._cache.update(mtime=None, data=None)
    assert CFG.load()["depth"] == CFG.DEFAULTS["depth"]
    d = CFG.save({"depth": 99, "precision": 1.7, "threads": -3, "engine": "something", "screening": 0})
    assert d["depth"] == 7                      # clamped
    assert d["precision"] == 2.0                # snapped to the nearest preset
    assert d["threads"] == 0
    assert d["engine"] == "cpython"
    assert d["screening"] is False
    assert json.loads((tmp_path / "settings.json").read_text())["depth"] == 7
    CFG._cache.update(mtime=None, data=None)


def test_old_bot_setting_migrates(tmp_path, monkeypatch):
    import sts_config as CFG
    f = tmp_path / "settings.json"
    f.write_text(json.dumps({"bot": "thorough"}))
    monkeypatch.setattr(CFG, "FILE", f)
    CFG._cache.update(mtime=None, data=None)
    assert CFG.load()["depth"] == CFG.OLD_BOT["thorough"]
    CFG._cache.update(mtime=None, data=None)


def test_every_depth_has_a_name_and_bot_setting():
    import sts_config as CFG
    assert set(CFG.DEPTH_BEAM) == set(CFG.DEPTH_INFO) == set(range(1, 8))


# ---------- paths and the demo save ----------
def test_demo_mode_uses_bundled_files():
    import sts_paths
    assert sts_paths.demo()
    assert sts_paths.find_current_save().resolve().is_relative_to(ROOT / "demo")


def test_demo_save_reads(demo_save):
    p = demo_save["players"][0]
    assert p["character_id"].startswith("CHARACTER.")
    assert len(p["deck"]) >= 10
    assert demo_save.get("ascension") is not None


# ---------- run history ----------
@pytest.fixture(scope="module")
def runs():
    import sts_history as H
    return H.load_all()


def test_history_loads_demo_runs(runs):
    assert len(runs) >= 30


def test_history_summary_and_review(runs):
    import sts_history as H
    rid, run = runs[0]
    s = H.summary(rid, run)
    for k in ("char", "asc", "floor", "result", "deck"):
        assert k in s
    peers = [r for r in runs if H.summary(*r)["char"] == s["char"]]
    rev = H.review(rid, run, peers)
    assert rev and all(r["tone"] in ("good", "warn", "bad", "info") and r["title"] for r in rev)


def test_history_aggregate(runs):
    import sts_history as H
    a = H.aggregate(runs)
    assert a["runs"] > 0
    assert 0 <= a["win_rate"] <= 1


def test_mad_science_card_ids():
    import sts_history as H
    cid = H.card_id({"id": "CARD.MAD_SCIENCE", "props": {"ints": [{"name": "TinkerTimeType", "value": 1},
                                                                    {"name": "TinkerTimeRider", "value": 1}]}})
    assert cid == "CARD.MAD_SCIENCE#ATTACK:" + H.MS_RIDERS[1]
    assert H.card_id({"id": "CARD.ZAP"}) == "CARD.ZAP"


# ---------- learned model ----------
def test_model_trains_on_demo_history():
    import sts_learn as L
    m = L.train("defect")
    assert m is None or (0 <= m["cv"]["auc"] <= 1 and m["n"] > 0)


# ---------- web pages ----------
@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
@pytest.mark.parametrize("name", ["app.js", "pages.js", "icons.js"])
def test_web_scripts_parse(name):
    r = subprocess.run(["node", "--check", str(ROOT / "web" / name)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_python_files_compile():
    import py_compile
    for f in list(ROOT.glob("*.py")) + list((ROOT / "tools").glob("*.py")):
        py_compile.compile(str(f), doraise=True)


# ---------- the local server only answers its own page ----------
@pytest.fixture(scope="module")
def server():
    import threading
    from http.server import ThreadingHTTPServer
    import webapp
    srv = ThreadingHTTPServer(("127.0.0.1", 0), webapp.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()


def _req(port, path, method="GET", headers=None, body=None):
    import http.client
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = {"Host": f"127.0.0.1:{port}"}
    h.update(headers or {})
    c.request(method, path, body=body, headers=h)
    r = c.getresponse()
    return r.status, r.read()


def test_own_page_is_allowed(server):
    assert _req(server, "/")[0] == 200
    assert _req(server, "/", headers={"Host": f"localhost:{server}"})[0] == 200
    js = {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{server}", "Sec-Fetch-Site": "same-origin"}
    assert _req(server, "/api/job/none/stop", "POST", js, b"{}")[0] != 403        # past the check (the app isn't started)


@pytest.mark.parametrize("headers", [
    {"Content-Type": "application/json", "Origin": "https://evil.example"},          # another site's script
    {"Content-Type": "text/plain", "Origin": "null"},                                  # a form or sandboxed page
    {"Content-Type": "text/plain"},                                                     # no JSON
    {"Content-Type": "application/json", "Sec-Fetch-Site": "cross-site"},
])
def test_other_sites_cannot_post(server, headers):
    assert _req(server, "/api/settings", "POST", headers, b'{"depth": 1}')[0] == 403


def test_dns_rebinding_host_is_refused(server):
    assert _req(server, "/", headers={"Host": "attacker.example"})[0] == 403
    assert _req(server, "/api/run", headers={"Host": f"attacker.example:{server}"})[0] == 403


def test_worker_modules_import_without_numpy():
    """PyPy workers have no numpy or OpenCV: modules they load must not import those at the top (import them inside
    the function that needs them). sts_strategy did once, and PyPy quietly fell back to CPython for every route plan."""
    import ast
    worker_side = ["sts_sim.py", "sts_analysis.py", "sts_routes.py", "sts_strategy.py", "sts_events.py", "sts_shop.py",
                   "sts_gamedata.py", "sts_encounters.py", "sts_config.py", "sts_paths.py", "sts_pool.py", "sts_worker.py",
                   "sts_metabot.py", "sts_save_reader.py", "sts_guide.py"] + [p.name for p in ROOT.glob("sts_char_*.py")]
    for name in worker_side:
        tree = ast.parse((ROOT / name).read_text(encoding="utf-8"))
        for node in tree.body:
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                   [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            bad = [m for m in mods if m.split(".")[0] in ("numpy", "cv2", "PIL")]
            assert not bad, f"{name} imports {bad} at the top"


def test_rest_and_plain_events_skip_removal_sims():
    """Removal gains only order removals and price gold: options that do neither don't pay for them."""
    import sts_events as EV
    assert not EV.needs_removals(EV.rest_options(["HEAL", "SMITH", "LIFT"], 20, set()))
    assert EV.needs_removals(EV.rest_options(["HEAL", "COOK"], 20, set()))
    assert EV.needs_removals([{"ops": [("gold", -50)]}])
    assert not EV.needs_removals([{"ops": [("hp", -5), ("maxhp", 3)]}])


def test_fight_batches_are_reused(monkeypatch):
    """The same seeded batch twice is simulated once (a second page of an event, the same deck on the next screen)."""
    import sts_analysis as A
    calls = []

    def fake(fn, jobs):
        calls.extend(jobs)
        return [{"hp_lost": float(j[3]), "by_kind": {}} if fn is A._job_full else float(j[3]) for j in jobs]
    monkeypatch.setattr(A, "MEMO", A._Memo())
    run = A.Runner(lambda *a: None)
    monkeypatch.setattr(run, "_run", fake)
    deck = [("CARD.ZAP", False)]
    jobs = [A.job(deck, {"act": 0, "maxhp": 70}, n, seed=3) for n in (10, 20)]
    assert run.map(jobs) == [10.0, 20.0] and len(calls) == 2
    assert run.map(jobs, fn=A._job_full)[1]["hp_lost"] == 20.0 and len(calls) == 2      # all reused
    assert run.map(jobs[:1] + [A.job(deck, {"act": 0, "maxhp": 70}, 10, seed=4)]) == [10.0, 10.0] and len(calls) == 3
    assert run.map(jobs, cache=False) == [10.0, 20.0] and len(calls) == 5


def test_fur_coat_rooms_come_from_the_save():
    """Fur Coat keeps its 8 marked rooms in the save; they count only in the act they were marked for."""
    import sts_routes as RT
    coat = {"id": "RELIC.FUR_COAT", "props": {
        "bools": [{"name": "FurCoatCoordsSet", "value": True}],
        "int_arrays": [{"name": "FurCoatCoordCols", "value": [4, 0]}, {"name": "FurCoatCoordRows", "value": [12, 6]}],
        "ints": [{"name": "FurCoatActIndex", "value": 2}]}}
    save = {"current_act_index": 2, "players": [{"relics": [{"id": "RELIC.ANCHOR"}, coat]}]}
    assert RT.fur_coat_rooms(save) == {(12, 4), (6, 0)}
    assert RT.fur_coat_rooms(dict(save, current_act_index=1)) == set()
    assert RT.fur_coat_rooms({"current_act_index": 0, "players": [{"relics": []}]}) == set()
    assert RT.one_hp([{"name": "A", "hp": 40, "moves": []}]) == [{"name": "A", "hp": 1, "moves": []}]
