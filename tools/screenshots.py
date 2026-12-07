"""Make the README screenshots from demo mode.

    python webapp.py --demo --no-open          # in one terminal (serves on 127.0.0.1:48620 or the next free port)
    python tools/screenshots.py 48621          # pre-runs the simulations, then shoots every page

The simulations are run through the API first: the app caches results per save, so when the headless browser opens a
page (with a deep link like #/picker?cards=...&go=1) the result is there instantly.
"""
import json
import subprocess
import sys
import tempfile
import time
import urllib.request as U
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from render_svg import browser  # noqa: E402

OUT = Path(__file__).resolve().parent.parent / "docs" / "screenshots"
PICK = ["CARD.GLACIER", "CARD.COOLHEADED", "CARD.BALL_LIGHTNING"]
EVENT = "EVENT.FIELD_OF_MAN_SIZED_HOLES"
RUN = "1796596292"          # the A9 win in demo/history

# (file, hash route, window height, crop box (l, t, r, b) or None)
SHOTS = [
    ("overview.png", "#/overview", 1180, None),
    ("strategy.png", "#/routes", 1500, (244, 0, 1500, 1180)),
    ("picker.png", "#/picker?cards=" + ",".join(PICK) + "&take=1&go=1", 1450, (244, 0, 1500, 1300)),
    ("events.png", f"#/events?ev={EVENT}&go=1", 1500, (244, 0, 1500, 1250)),
    ("history.png", f"#/history?run={RUN}", 1400, (244, 0, 1500, 1250)),
    ("history_list.png", "#/history", 1100, (244, 0, 1500, 1100)),
    ("settings.png", "#/settings", 1250, (244, 0, 1500, 1180)),
    ("deck.png", "#/deck?go=1", 1300, (244, 0, 1500, 1250)),
]


def api(port, path, body=None):
    url = f"http://127.0.0.1:{port}/api/{path}"
    if body is None:
        return json.load(U.urlopen(url))
    req = U.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    return json.load(U.urlopen(req))


def job(port, kind, params):
    jid = api(port, "job/" + kind, params)["id"]
    while True:
        j = api(port, "job/" + jid)
        if j["status"] != "running":
            return j
        time.sleep(1)


def shoot(port, route, h, out):
    url = f"http://127.0.0.1:{port}/?shot={time.time():.0f}{route}"
    for budget in (9000, 7000, 12000, 8000):
        if out.exists():
            out.unlink()
        subprocess.run([browser(), "--headless=new", "--disable-gpu", "--no-first-run", f"--user-data-dir={tempfile.mkdtemp()}",
                        f"--window-size=1500,{h}", f"--virtual-time-budget={budget}", f"--screenshot={out}", url],
                       capture_output=True, timeout=180)
        # Edge can hand off to another process and return before the PNG is written: wait until the file settles
        size, end = -1, time.time() + 40
        while time.time() < end:
            if out.exists() and out.stat().st_size == size > 0:
                return True
            size = out.stat().st_size if out.exists() else -1
            time.sleep(1)
    return False


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 48620
    only = set(sys.argv[2:])
    OUT.mkdir(parents=True, exist_ok=True)
    if not only:
        for kind, params in (("strategy", {}), ("offer", {"cards": [{"id": c, "upg": False} for c in PICK], "take": 1}),
                             ("event", {"event": EVENT}), ("deck", {}), ("benchmark", {})):
            t = time.time()
            j = job(port, kind, params)
            print(f"{kind:10} {j['status']} {time.time() - t:.0f}s", flush=True)
    for name, route, h, crop in SHOTS:
        if only and name not in only:
            continue
        out = OUT / name
        ok = shoot(port, route, h, out)
        if ok and crop:
            im = Image.open(out)
            im.crop(crop).save(out, optimize=True)
        print(name, "ok" if ok else "FAILED", flush=True)
