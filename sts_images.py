"""Game art for the app (card portraits, relic/potion icons, room icons, bosses, events, characters).

Images are read from YOUR installed game (SlayTheSpire2.pck), decoded once and cached as small WebP files in
data/img/. Nothing is downloaded or shipped with this tool. Godot stores them as .ctex textures: either an
embedded WebP/PNG, or GPU-compressed blocks (BC1/BC3/BC7) that Pillow decodes.
"""
import io
import struct
import sys
import threading
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE / "tools"))
from pck import Pck  # noqa: E402

import sts_gamedata as G  # noqa: E402

import sts_home  # noqa: E402

CACHE = sts_home.DATA / "img"
# kind -> (candidate paths with {n} = name, max size)
KINDS = {
    "card": (["images/packed/card_portraits/{pool}/{n}.png", "images/packed/card_portraits/{pool}/beta/{n}.png",
              "images/packed/card_portraits/colorless/{n}.png", "images/packed/card_portraits/event/{n}.png",
              "images/packed/card_portraits/curse/{n}.png", "images/packed/card_portraits/status/{n}.png",
              "images/packed/card_portraits/token/{n}.png", "images/packed/card_portraits/quest/{n}.png",
              "images/packed/card_portraits/ancient/{n}.png"], (320, 244)),
    "relic": (["images/relics/{n}.png", "images/relics/beta/{n}.png"], (128, 128)),
    "potion": (["images/potions/large/{n}.png"], (128, 128)),
    "event": (["images/events/{n}.png"], (640, 400)),
    "room": (["images/ui/run_history/{n}.png"], (96, 96)),
    "boss": (["images/ui/run_history/{n}_boss.png"], (160, 160)),
    "ancient": (["images/ui/run_history/{n}.png", "images/packed/map/ancients/ancient_node_{n}.png"], (160, 160)),
    "char": (["images/packed/character_select/char_select_{n}.png"], (480, 640)),
    "charicon": (["images/ui/top_panel/character_icon_{n}.png"], (96, 96)),
    "enchant": (["images/enchantments/{n}.png"], (96, 96)),
    "power": (["images/powers/{n}.png"], (96, 96)),
}
BCN = {17: 1, 18: 2, 19: 3, 22: 7}   # Godot Image formats DXT1/DXT3/DXT5/BPTC -> Pillow bcn decoder number

_lock = threading.Lock()
_pck = None
_imports = None
_pools = None


def _open():
    global _pck, _imports, _pools
    if _pck is None:
        game = G.find_game_dir()
        if not game:
            raise FileNotFoundError("game not found")
        _pck = Pck(game / "SlayTheSpire2.pck")
        _imports = {f[:-7] for f in _pck.files if f.endswith(".import")}
        gd = G.load(lambda *a: None) or {"cards": {}}
        _pools = {k.split(".", 1)[1].lower(): c.get("pool", "defect") for k, c in gd["cards"].items()}
    return _pck


def decode_ctex(d):
    from PIL import Image
    i = d.find(b"RIFF", 0, 96)
    if i >= 0:
        size = struct.unpack("<I", d[i + 4:i + 8])[0] + 8
        return Image.open(io.BytesIO(d[i:i + size]))
    i = d.find(b"\x89PNG", 0, 96)
    if i >= 0:
        return Image.open(io.BytesIO(d[i:]))
    w, h = struct.unpack("<HH", d[40:44])
    fmt = struct.unpack("<I", d[48:52])[0]
    if fmt in BCN:
        n = BCN[fmt]
        size = ((w + 3) // 4) * ((h + 3) // 4) * (8 if n == 1 else 16)
        return Image.frombytes("RGBA", (w, h), d[52:52 + size], "bcn", n)
    if fmt == 5:   # RGBA8
        return Image.frombytes("RGBA", (w, h), d[52:52 + w * h * 4])
    if fmt == 4:   # RGB8
        return Image.frombytes("RGB", (w, h), d[52:52 + w * h * 3])
    raise ValueError(f"texture format {fmt} not supported")


def _remap(path):
    txt = _pck.read(path + ".import").decode("utf-8", "replace")
    for line in txt.splitlines():
        if line.startswith("path=") or line.startswith('path.'):
            return line.split("=", 1)[1].strip().strip('"').removeprefix("res://")
    return None


def get(kind, name):
    """Path of the cached WebP for (kind, name), extracting it on first use. None if the game has none."""
    if kind not in KINDS:
        return None
    name = "".join(ch for ch in name.lower() if ch.isalnum() or ch in "_-")
    out = CACHE / kind / f"{name}.webp"
    miss = CACHE / kind / f"{name}.none"
    if out.exists():
        return out
    if miss.exists():
        return None
    with _lock:
        if out.exists():
            return out
        try:
            _open()
        except Exception:
            return None
        pats, maxsize = KINDS[kind]
        pool = (_pools or {}).get(name, "defect")
        src = None
        for pat in pats:
            pth = pat.format(n=name, pool=pool)
            if pth in _imports:
                src = pth
                break
        out.parent.mkdir(parents=True, exist_ok=True)
        if not src:
            miss.write_text("")
            return None
        try:
            ctex = _remap(src)
            img = decode_ctex(_pck.read(ctex))
            img = img.convert("RGBA")
            img.thumbnail(maxsize)
            img.save(out, "WEBP", quality=88, method=4)
            return out
        except Exception:
            miss.write_text("")
            return None


if __name__ == "__main__":
    for k, n in [("relic", "cracked_core"), ("card", "glacier"), ("potion", "fire_potion"), ("room", "elite"),
                 ("boss", "ceremonial_beast"), ("event", "brain_leech"), ("char", "defect"), ("ancient", "neow")]:
        print(k, n, get(k, n))
