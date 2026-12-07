"""Slay the Spire 2 map screenshot -> readable map (JSON + text).

Usage:
    python sts_map_reader.py map.png              # writes map.json and map.txt next to the image
    python sts_map_reader.py map.png -o out_dir   # writes into out_dir
    python sts_map_reader.py map.png --debug      # also writes an annotated image

Pipeline:
  1. Estimate the parchment background (large median blur) and build a
     "difference from background" map. Icons and dashed paths stand out on it.
  2. Find icon-sized blobs on the parchment and classify each one by shape,
     template-matching it against exemplars in ./templates.
  3. Group nodes into rows by y position and snap them to the 7-column grid.
  4. Check every plausible pair of nodes in adjacent rows for a dashed line
     between them.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
TEMPLATE_DIR = HERE / "templates"

# Reference scale: the example screenshots are 1131 px wide and a normal
# enemy icon is ~25 px tall there. Everything below is tuned at that scale.
REF_ICON = 25.0
MIN_SCORE = 0.75

TYPES = {
    "enemy": "M",
    "elite": "E",
    "rest": "R",
    "unknown": "?",
    "merchant": "$",
    "treasure": "T",
}


@dataclass
class Node:
    x: float
    y: float
    w: int
    h: int
    type: str = "?"
    score: float = 0.0
    row: int = 0
    col: int = 0
    id: str = ""
    children: list = field(default_factory=list)


# --------------------------------------------------------------------------- #
# Image preparation
# --------------------------------------------------------------------------- #
def diff_maps(img: np.ndarray):
    """Return (distance-from-background map, darkness map, background image)."""
    bg = cv2.medianBlur(img, 61)
    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB).astype(np.float32)
    labbg = cv2.cvtColor(bg, cv2.COLOR_BGR2LAB).astype(np.float32)
    dist = np.linalg.norm(lab - labbg, axis=2)
    dark = labbg[..., 0] - lab[..., 0]
    return dist, dark, bg


def parchment_mask(bg: np.ndarray) -> np.ndarray:
    """Bright map area (excludes the dark UI frame around the scroll)."""
    L = cv2.cvtColor(bg, cv2.COLOR_BGR2LAB)[..., 0]
    m = (L > 90).astype(np.uint8)
    n, lbl, st, _ = cv2.connectedComponentsWithStats(m)
    if n > 1:
        k = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
        m = (lbl == k).astype(np.uint8)
    # fill holes (icons, boss art) and pull away from the ragged edges
    cnts, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    full = np.zeros_like(m)
    cv2.drawContours(full, cnts, -1, 1, -1)
    return cv2.erode(full, np.ones((31, 31), np.uint8))


def find_blobs(dist: np.ndarray, thr: float = 16.0):
    fg = (dist > thr).astype(np.uint8) * 255
    m = cv2.morphologyEx(fg, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)))
    n, lbl, st, cen = cv2.connectedComponentsWithStats(m)
    return [(st[k], cen[k]) for k in range(1, n)]


def estimate_scale(img: np.ndarray) -> float:
    """Factor that brings the screenshot to the reference icon size."""
    dist, _, bg = diff_maps(img)
    pm = parchment_mask(bg)
    hs = []
    for (x, y, w, h, a), (cx, cy) in find_blobs(dist):
        if pm[int(cy), int(cx)] and 10 <= h <= 120 and 0.6 < w / h < 1.6 and a > 60:
            hs.append(min(w, h))
    if len(hs) < 10:
        return 1.0
    return REF_ICON / float(np.median(hs))


# --------------------------------------------------------------------------- #
# Classification
# --------------------------------------------------------------------------- #
def patch(dist: np.ndarray, cx: float, cy: float, half: int) -> np.ndarray:
    H, W = dist.shape
    x0, y0 = int(round(cx)) - half, int(round(cy)) - half
    out = np.zeros((2 * half + 1, 2 * half + 1), np.float32)
    sx0, sy0 = max(x0, 0), max(y0, 0)
    sx1, sy1 = min(x0 + 2 * half + 1, W), min(y0 + 2 * half + 1, H)
    out[sy0 - y0:sy1 - y0, sx0 - x0:sx1 - x0] = dist[sy0:sy1, sx0:sx1]
    return np.clip(out, 0, 60) / 60.0


def load_templates():
    temps = []
    for p in sorted(TEMPLATE_DIR.glob("*.png")):
        t = cv2.imread(str(p), cv2.IMREAD_GRAYSCALE).astype(np.float32) / 255.0
        temps.append((p.stem.split("_")[0], t))
    if not temps:
        raise FileNotFoundError(f"No templates found in {TEMPLATE_DIR}")
    return temps


def classify(dist, cx, cy, temps):
    """Best (type, score) over all templates and a few scales."""
    best = ("?", -1.0)
    big = patch(dist, cx, cy, 34)
    for name, t in temps:
        for s in (0.85, 1.0, 1.15, 1.3):
            ts = cv2.resize(t, None, fx=s, fy=s, interpolation=cv2.INTER_LINEAR)
            if ts.shape[0] >= big.shape[0] - 4:
                continue
            r = cv2.matchTemplate(big, ts, cv2.TM_CCOEFF_NORMED)
            # only allow small shifts around the blob centre
            c = r.shape[0] // 2
            v = float(r[c - 5:c + 6, c - 5:c + 6].max())
            if v > best[1]:
                best = (name, v)
    return best


# --------------------------------------------------------------------------- #
# Rows / columns
# --------------------------------------------------------------------------- #
def assign_rows(nodes):
    """Cluster by y. Rows are ~90px apart with up to ~±25px jitter."""
    ys = sorted(n.y for n in nodes)
    rows = [[ys[0]]]
    for y in ys[1:]:
        if y - rows[-1][-1] > 38:
            rows.append([y])
        else:
            rows[-1].append(y)
    centres = [np.mean(r) for r in rows]
    for n in nodes:
        k = int(np.argmin([abs(n.y - c) for c in centres]))
        n.row = len(centres) - k  # row 1 = bottom (first floor)
    return len(centres)


def assign_cols(nodes, ncols=7):
    """Fit x = x0 + col*step on the 7-column grid; snap each node."""
    xs = np.array([n.x for n in nodes])
    best = None
    for step in np.arange(75, 110, 0.5):
        for x0 in np.arange(xs.min() - step, xs.min() + 1, 1.0):
            c = np.clip(np.round((xs - x0) / step), 0, ncols - 1)
            err = np.abs(xs - (x0 + c * step)).sum()
            if best is None or err < best[0]:
                best = (err, x0, step)
    _, x0, step = best
    for n in nodes:
        n.col = int(np.clip(round((n.x - x0) / step), 0, ncols - 1))
    return x0, step


# --------------------------------------------------------------------------- #
# Paths
# --------------------------------------------------------------------------- #
def line_score(dark, a: Node, b: Node, pad=17, thr=7.0):
    """Fraction of the segment between two icons covered by dark dashes."""
    p, q = np.array([a.x, a.y]), np.array([b.x, b.y])
    L = np.linalg.norm(q - p)
    if L < 2 * pad + 10:
        return 0.0
    u = (q - p) / L
    perp = np.array([-u[1], u[0]])
    H, W = dark.shape
    hits, total = 0, 0
    for t in np.arange(pad, L - pad, 2.0):
        c = p + u * t
        v = -1e9
        for o in (-2, -1, 0, 1, 2):
            x, y = (c + perp * o).round().astype(int)
            if 0 <= x < W and 0 <= y < H:
                v = max(v, dark[y, x])
        total += 1
        hits += v > thr
    return hits / max(total, 1)


def find_edges(dark, nodes, nrows):
    byrow = {r: [n for n in nodes if n.row == r] for r in range(1, nrows + 1)}
    for r in range(1, nrows):
        for a in byrow[r]:
            cands = []
            for b in byrow[r + 1]:
                if abs(b.col - a.col) > 1 and abs(b.x - a.x) > 140:
                    continue
                s = line_score(dark, a, b)
                cands.append((s, b))
            for s, b in cands:
                if s >= 0.25:  # real paths score >= ~0.38, non-paths <= ~0.12
                    a.children.append(b)
            if not a.children and cands:  # every node leads somewhere
                a.children.append(max(cands, key=lambda c: c[0])[1])
    # every node above row 1 must have a parent
    for r in range(2, nrows + 1):
        for b in byrow[r]:
            if not any(b in a.children for a in byrow[r - 1]) and byrow[r - 1]:
                a = max(byrow[r - 1], key=lambda a: line_score(dark, a, b))
                a.children.append(b)


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def read_map(path: str, debug_out: str | None = None):
    img0 = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)  # handles non-ASCII paths
    if img0 is None:
        raise ValueError(f"Could not read image: {path}")
    nodes, nrows, vis = read_map_image(img0)
    if debug_out:
        cv2.imwrite(debug_out, vis)
    return nodes, nrows


def read_map_image(img0: np.ndarray):
    """Read a map from a BGR image. Returns (nodes, nrows, annotated debug image)."""
    scale = estimate_scale(img0)
    img = cv2.resize(img0, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if abs(scale - 1) > 0.05 else img0

    dist, dark, bg = diff_maps(img)
    pm = parchment_mask(bg)
    temps = load_templates()

    nodes, big = [], []
    for (x, y, w, h, a), (cx, cy) in find_blobs(dist):
        if not pm[int(cy), int(cx)]:
            continue
        if 16 <= w <= 46 and 16 <= h <= 46 and 0.5 < w / h < 2.0 and a > 120:
            t, s = classify(dist, cx, cy, temps)
            # real icons score >= ~0.84; boss art and the player pin <= ~0.65
            if s >= MIN_SCORE:
                nodes.append(Node(cx, cy, w, h, t, s))
        elif w > 70 and h > 70:
            big.append((cy, cx, w, h))

    # Drop boss artwork: nothing sits above the final row of rest sites.
    rests = [n.y for n in nodes if n.type == "rest"]
    if rests:
        top = min(rests)
        nodes = [n for n in nodes if n.y > top - 40]
    # Drop anything below the start (player pin, decorations).
    start = max(big, default=None)
    if start:
        nodes = [n for n in nodes if n.y < start[0] - start[3] / 2]

    if len(nodes) < 5:
        raise ValueError("No map found in this image. Use a screenshot showing the whole act map.")
    nrows = assign_rows(nodes)
    assign_cols(nodes)
    for r in range(1, nrows + 1):
        for i, n in enumerate(sorted((n for n in nodes if n.row == r), key=lambda n: n.x)):
            n.id = f"{r}-{i + 1}"
    find_edges(dark, nodes, nrows)

    return nodes, nrows, draw_debug(img, nodes)


def to_json(nodes, nrows, source):
    rows = []
    for r in range(1, nrows + 1):
        rn = sorted((n for n in nodes if n.row == r), key=lambda n: n.x)
        rows.append({
            "row": r,
            "nodes": [{
                "id": n.id,
                "type": n.type,
                "col": n.col,
                "next": [c.id for c in sorted(n.children, key=lambda c: c.x)],
                "confidence": round(n.score, 2),
                "pixel": [int(n.x), int(n.y)],
            } for n in rn],
        })
    return {
        "source": source,
        "legend": {v: k for k, v in TYPES.items()},
        "notes": "Row 1 is the first floor (bottom of the map); you can enter any row-1 node "
                 f"from the start. After row {nrows} comes the boss. 'next' lists the nodes in "
                 "the row above that a node connects to. 'col' is the 0-6 map column.",
        "rows": rows,
    }


def to_text(nodes, nrows):
    """Grid drawing (boss at top) followed by an explicit adjacency list."""
    grid_w = 7
    lines = ["BOSS", ""]
    for r in range(nrows, 0, -1):
        rn = [n for n in nodes if n.row == r]
        cells = [" "] * grid_w
        for n in rn:
            cells[n.col] = TYPES.get(n.type, "?")
        lines.append(f"{r:>2} " + "".join(f" {c} " for c in cells).rstrip())
        if r > 1:
            conn = [" "] * (grid_w * 3)
            for a in (n for n in nodes if n.row == r - 1):
                for b in a.children:
                    d = b.col - a.col
                    pos = a.col * 3 + 1 + d
                    ch = "|" if d == 0 else ("/" if d > 0 else "\\")
                    if 0 <= pos < len(conn):
                        conn[pos] = ch if conn[pos] in (" ", ch) else "X"
            lines.append("   " + "".join(conn).rstrip())
    lines += ["   " + "".join(f" {c} " for c in "0123456"), "", "START", ""]
    lines.append("Legend: " + ", ".join(f"{v}={k}" for k, v in TYPES.items()))
    lines.append("")
    lines.append(f"Paths (row-index, rows 1..{nrows} from bottom; row 1 reachable from start, row {nrows} leads to boss):")
    for r in range(1, nrows + 1):
        for n in sorted((n for n in nodes if n.row == r), key=lambda n: n.x):
            nxt = ", ".join(f"{c.id} {c.type}" for c in sorted(n.children, key=lambda c: c.x))
            lines.append(f"  {n.id:<5} {n.type:<9} -> {nxt if nxt else 'BOSS'}")
    return "\n".join(lines) + "\n"


def draw_debug(img, nodes):
    vis = img.copy()
    colours = {"enemy": (60, 60, 60), "elite": (160, 0, 160), "rest": (0, 0, 220),
               "unknown": (0, 160, 220), "merchant": (0, 150, 0), "treasure": (200, 120, 0)}
    for a in nodes:
        for b in a.children:
            cv2.line(vis, (int(a.x), int(a.y)), (int(b.x), int(b.y)), (0, 0, 255), 2)
    for n in nodes:
        c = colours.get(n.type, (255, 255, 255))
        cv2.circle(vis, (int(n.x), int(n.y)), 18, c, 2)
        cv2.putText(vis, f"{n.id} {TYPES[n.type]}", (int(n.x) + 18, int(n.y) - 8), 0, 0.45, c, 1, cv2.LINE_AA)
    return vis


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("images", nargs="+")
    ap.add_argument("-o", "--out-dir")
    ap.add_argument("--debug", action="store_true", help="also write <name>_debug.png")
    args = ap.parse_args()
    for path in args.images:
        p = Path(path)
        od = Path(args.out_dir) if args.out_dir else p.parent
        od.mkdir(parents=True, exist_ok=True)
        dbg = str(od / f"{p.stem}_debug.png") if args.debug else None
        nodes, nrows = read_map(str(p), dbg)
        (od / f"{p.stem}.json").write_text(json.dumps(to_json(nodes, nrows, p.name), indent=2))
        (od / f"{p.stem}.txt").write_text(to_text(nodes, nrows))
        print(f"{p.name}: {len(nodes)} nodes in {nrows} rows -> {od / (p.stem + '.json')}, {p.stem}.txt")


if __name__ == "__main__":
    main()
