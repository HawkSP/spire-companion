"""Build the Windows release: dist/Spire Companion/Spire Companion.exe and dist/SpireCompanion-<version>-windows.zip.

    pip install -r requirements-dev.txt
    python tools/build_exe.py            # needs the .NET 9 SDK, for the bundled decompiler and the in-game mod

What's inside the zip: the app (Python and its packages, frozen with PyInstaller), the web UI, the demo run, the map
reader's icon outlines, the in-game mod (installed from Settings), and sts-decompile.exe (ILSpy's decompiler engine, self-contained) so players need neither
Python nor .NET. Third-party licences go in licenses/. Nothing from the game is included.
"""
import importlib.metadata as md
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import sts_home  # noqa: E402
import build_mod  # noqa: E402

NAME = "Spire Companion"
BUILD, DIST = ROOT / "build", ROOT / "dist"
DECOMP = BUILD / "decompiler" / "sts-decompile.exe"
ICON = BUILD / "icon.ico"


def run(cmd, **kw):
    print(">", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run([str(c) for c in cmd], check=True, **kw)


def decompiler():
    src = ROOT / "tools" / "decompiler"
    newest = max(p.stat().st_mtime for p in src.glob("*.c*"))
    if DECOMP.exists() and DECOMP.stat().st_mtime > newest:
        return
    run(["dotnet", "publish", src / "SpireDecompiler.csproj", "-c", "Release", "-r", "win-x64", "-o", DECOMP.parent])


def icon():
    from PIL import Image
    ICON.parent.mkdir(parents=True, exist_ok=True)
    Image.open(ROOT / "docs" / "assets" / "logo.png").convert("RGBA").save(
        ICON, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


def version_file():
    v = tuple(int(x) for x in sts_home.VERSION.split(".")) + (0,)
    f = BUILD / "version_info.txt"
    f.write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={v}, prodvers={v}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[StringFileInfo([StringTable('040904B0', [
    StringStruct('FileDescription', 'Spire Companion - a companion app for Slay the Spire 2'),
    StringStruct('FileVersion', '{sts_home.VERSION}'), StringStruct('ProductName', 'Spire Companion'),
    StringStruct('ProductVersion', '{sts_home.VERSION}'), StringStruct('OriginalFilename', 'Spire Companion.exe'),
    StringStruct('LegalCopyright', 'MIT licence. Fan-made, not affiliated with Mega Crit.')])]),
  VarFileInfo([VarStruct('Translation', [1033, 1200])])])
""", encoding="utf-8")
    return f


def licenses(out):
    """Every third-party licence the zip needs: Python, its packages, and the bundled decompiler/.NET runtime."""
    out.mkdir(parents=True, exist_ok=True)
    shutil.copy(ROOT / "LICENSE", out / "Spire Companion.txt")
    shutil.copy(Path(sys.base_prefix) / "LICENSE.txt", out / "Python.txt")
    for dist in ("numpy", "pillow", "opencv-python-headless"):
        d = md.distribution(dist)
        for f in d.files or []:
            n = str(f).replace("\\", "/")
            if n.endswith(("LICENSE.txt", "LICENSE", "LICENSE-3RD-PARTY.txt")) and n.count("/") <= 2:
                shutil.copy(d.locate_file(f), out / f"{dist}-{Path(n).name}".replace(".txt", "") .__add__(".txt"))
    (out / "ICSharpCode.Decompiler and .NET.txt").write_text(
        "sts-decompile.exe bundles ICSharpCode.Decompiler 9.1 (ILSpy's engine, https://github.com/icsharpcode/ILSpy)\n"
        "and the .NET 8 runtime (https://github.com/dotnet/runtime). Both are MIT licensed:\n\n"
        "Copyright 2011-2025 AlphaSierraPapa (ICSharpCode.Decompiler); Copyright (c) .NET Foundation and Contributors (.NET)\n\n"
        + (lambda t: t[t.index("Permission"):])((ROOT / "LICENSE").read_text(encoding="utf-8")), encoding="utf-8")


def pyinstaller():
    sep = ";"
    data = [(ROOT / "web", "web"), (ROOT / "demo", "demo"), (ROOT / "templates", "templates"), (DECOMP.parent, "decompiler"),
            (build_mod.OUT, "mod")]
    # the simulator's source, read by sts_patch to tell which relics take their numbers from the game
    data += [(p, "sources") for p in [ROOT / "sts_sim.py", *sorted(ROOT.glob("sts_char_*.py"))]]
    hidden = ["sts_char_ironclad", "sts_char_silent", "sts_char_necrobinder", "sts_char_regent", "tkinter", "tkinter.filedialog"]
    cmd = [sys.executable, "-m", "PyInstaller", ROOT / "webapp.py", "--name", NAME, "--noconfirm", "--clean", "--windowed",
           "--icon", ICON, "--version-file", version_file(), "--paths", ROOT / "tools", "--paths", ROOT,
           "--distpath", DIST, "--workpath", BUILD / "pyinstaller", "--specpath", BUILD,
           "--exclude-module", "pytest", "--exclude-module", "matplotlib", "--exclude-module", "IPython"]
    for src, dst in data:
        cmd += ["--add-data", f"{src}{sep}{dst}"]
    for h in hidden:
        cmd += ["--hidden-import", h]
    run(cmd, cwd=ROOT)


def package():
    app = DIST / NAME
    licenses(app / "licenses")
    shutil.copy(ROOT / "README.md", app / "README.md")
    (app / "START HERE.txt").write_text(
        "Spire Companion " + sts_home.VERSION + "\n\n"
        "Double-click \"Spire Companion.exe\". It finds Slay the Spire 2 and your saves by itself; if not, use\n"
        "Settings > Folders. Try it without a save:  \"Spire Companion.exe\" --demo\n\n"
        "Windows may say \"Windows protected your PC\" the first time, because the app isn't code-signed.\n"
        "Click \"More info\" > \"Run anyway\". The source code is at https://github.com/HawkSP/spire-companion\n\n"
        "Your settings and caches are kept in %LOCALAPPDATA%\\SpireCompanion, so updating or deleting this folder\n"
        "never loses them. The app only reads your save files; it never changes them.\n", encoding="utf-8")
    z = DIST / f"SpireCompanion-{sts_home.VERSION}-windows.zip"
    z.unlink(missing_ok=True)
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for f in sorted(app.rglob("*")):
            if f.is_file():
                zf.write(f, Path(NAME) / f.relative_to(app))
    print(f"\n{z}  {z.stat().st_size / 1e6:.0f} MB", flush=True)
    return z


if __name__ == "__main__":
    if sys.platform != "win32":
        raise SystemExit("The .exe is built on Windows (GitHub's release workflow does it for you).")
    decompiler()
    build_mod.build()
    icon()
    pyinstaller()
    package()
