"""Render the docs' SVG art to PNG with a headless Edge/Chrome (for the README and GitHub's social preview).

    python tools/render_svg.py docs/assets/banner.svg docs/assets/banner.png 1600 560
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def browser():
    for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
              shutil.which("msedge"), shutil.which("google-chrome"), shutil.which("chromium"), shutil.which("chrome")):
        if p and Path(p).exists():
            return p
    raise SystemExit("Edge or Chrome is needed to render SVG")


def render(svg, png, w, h):
    svg, png = Path(svg).resolve(), Path(png).resolve()
    if png.exists():
        png.unlink()
    for _ in range(3):
        subprocess.run([browser(), "--headless=new", "--disable-gpu", "--no-first-run", "--default-background-color=00000000",
                        f"--user-data-dir={tempfile.mkdtemp()}", f"--window-size={w},{h}", f"--screenshot={png}", svg.as_uri()],
                       capture_output=True, timeout=120)
        if png.exists():
            return png
    raise SystemExit(f"render failed: {svg}")


if __name__ == "__main__":
    a = sys.argv[1:]
    print(render(a[0], a[1], int(a[2]), int(a[3])))
