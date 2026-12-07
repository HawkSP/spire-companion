"""Updates for the Windows .exe: check GitHub for a newer release, download it, VERIFY ITS SIGNATURE, install, restart.

Why signatures: an updater installs whatever it downloads, so it is the most dangerous part of any app. Every release
zip comes with a .sig file made on the maintainer's own PC with a private key that never goes near GitHub
(tools/release_key.py). The app only installs a zip whose signature checks out against a public key built into it
(TRUSTED_KEYS below). Someone who got into the GitHub account could upload a zip, but not a valid signature for it.

The rules, in order:
  - nothing happens unless "Check for updates" is on (Settings) and the app knows its GitHub repository (sts_home)
  - only a newer version than this one is offered, never a downgrade
  - the user presses Install; nothing installs by itself
  - the .sig must name this exact zip, match its SHA-256, and be signed by a trusted key; otherwise nothing is installed
  - the zip must unpack inside its own folder (no "../" tricks) and contain Spire Companion.exe
  - the app folder is only overwritten after the app has exited, by a small script that then reopens the new version;
    your settings and caches (%LOCALAPPDATA%\\SpireCompanion) are never touched
Running from source there is no install: the app just links to the release page.
"""
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

import sts_home

# Ed25519 public keys allowed to sign releases (base64 of the 32 raw bytes). Empty = automatic install is off and the
# app only says a new version exists. Add yours with:  python tools/release_key.py new
TRUSTED_KEYS = [
    "Cd82i7uYYgpInFEfv02IyTU8nNE9SoMgdgNmDbIu4B8=",
]

API = "https://api.github.com/repos/{repo}/releases?per_page=15"
ALLOWED_HOSTS = ("github.com", "api.github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com")
MAX_ZIP = 600 * 1024 * 1024
EXE = "Spire Companion.exe"
SIG_HEADER = "spire-companion-signature v1"
UPDATES = sts_home.DATA / "updates"


# ---------- versions ----------
def parse_version(v):
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", str(v).strip())
    return tuple(int(x) for x in m.groups()) if m else None


def newer(v, than=None):
    a, b = parse_version(v), parse_version(than or sts_home.VERSION)
    return bool(a and b and a > b)


# ---------- signatures ----------
def sig_message(name, sha256):
    return f"{SIG_HEADER}\n{name}\n{sha256}\n".encode()


def sign(zip_path, private_key):
    """The .sig text for a release zip (private_key: cryptography Ed25519PrivateKey)."""
    p = Path(zip_path)
    digest = sha256_file(p)
    sig = private_key.sign(sig_message(p.name, digest))
    return f"{SIG_HEADER}\nfile: {p.name}\nsha256: {digest}\nsignature: {base64.b64encode(sig).decode()}\n"


def parse_sig(text):
    lines = text.strip().splitlines()
    if not lines or lines[0].strip() != SIG_HEADER:
        raise ValueError("not a Spire Companion signature file")
    kv = dict(line.split(":", 1) for line in lines[1:] if ":" in line)
    kv = {k.strip(): v.strip() for k, v in kv.items()}
    return kv["file"], kv["sha256"].lower(), base64.b64decode(kv["signature"])


def verify(zip_path, sig_text, keys=None):
    """Raises ValueError unless sig_text is a valid signature of exactly this zip by a trusted key."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    keys = TRUSTED_KEYS if keys is None else keys
    if not keys:
        raise ValueError("this build has no release key, so it can't verify updates")
    p = Path(zip_path)
    name, digest, sig = parse_sig(sig_text)
    if name != p.name:
        raise ValueError(f"the signature is for {name}, not {p.name}")
    if sha256_file(p) != digest:
        raise ValueError("the download doesn't match its signature (SHA-256 differs)")
    for k in keys:
        try:
            Ed25519PublicKey.from_public_bytes(base64.b64decode(k)).verify(sig, sig_message(name, digest))
            return True
        except InvalidSignature:
            continue
    raise ValueError("the signature isn't from a trusted release key")


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# ---------- GitHub ----------
def _feed():
    """Test-only: STS2_UPDATE_FEED=<folder with releases.json and the files> stands in for GitHub. Signatures are
    still required, so this can't be used to install anything unsigned."""
    f = os.environ.get("STS2_UPDATE_FEED")
    return Path(f).resolve() if f else None


def _get(url, timeout=15):
    feed = _feed()
    if feed and url.startswith("file:"):
        p = Path(urllib.request.url2pathname(urllib.request.urlparse(url).path)).resolve()
        if not str(p).startswith(str(feed)):
            raise ValueError(f"refusing to read {p}")
        return open(p, "rb")
    host = urllib.request.urlparse(url).hostname or ""
    if not url.startswith("https://") or host not in ALLOWED_HOSTS:
        raise ValueError(f"refusing to download from {url}")
    req = urllib.request.Request(url, headers={"User-Agent": f"SpireCompanion/{sts_home.VERSION}",
                                               "Accept": "application/vnd.github+json"})
    return urllib.request.urlopen(req, timeout=timeout)


def pick_release(releases):
    """The newest published (non-draft) release that has a Windows zip, as {version, zip, sig, notes, url, size}."""
    best = None
    for r in releases:
        if r.get("draft"):
            continue
        v = parse_version(r.get("tag_name", ""))
        if not v:
            continue
        assets = {a.get("name", ""): a for a in r.get("assets") or []}
        zips = [a for n, a in assets.items() if re.fullmatch(r"SpireCompanion-[\d.]+-windows\.zip", n)]
        if not zips:
            continue
        z = zips[0]
        sig = assets.get(z["name"] + ".sig")
        cand = {"version": ".".join(map(str, v)), "zip": z["browser_download_url"], "zip_name": z["name"],
                "size": z.get("size", 0), "sig": sig["browser_download_url"] if sig else None,
                "notes": (r.get("body") or "")[:4000], "url": r.get("html_url", ""), "prerelease": bool(r.get("prerelease"))}
        if not best or parse_version(cand["version"]) > parse_version(best["version"]):
            best = cand
    return best


def check(repo=None):
    """{available, version, url, notes, can_install, reason} for the newest release (network: one GitHub API call)."""
    repo = repo or sts_home.UPDATE_REPO
    out = {"current": sts_home.VERSION, "checked": time.time(), "available": False}
    feed = _feed()
    if not repo and not feed:
        return dict(out, error="no repository configured")
    try:
        if feed:
            rel = pick_release(json.loads((feed / "releases.json").read_text(encoding="utf-8")))
        else:
            with _get(API.format(repo=repo)) as r:
                rel = pick_release(json.load(r))
    except Exception as e:
        return dict(out, error=f"couldn't reach GitHub ({type(e).__name__})")
    if not rel or not newer(rel["version"]):
        return out
    can, why = can_install(rel)
    return dict(out, available=True, can_install=can, reason=why, **{k: rel[k] for k in ("version", "url", "notes", "size", "prerelease")},
                _release=rel)


def can_install(rel):
    if not sts_home.FROZEN:
        return False, "Running from source: update with git, or download the new version."
    if not TRUSTED_KEYS:
        return False, "This build can't verify updates, so download the new version from GitHub."
    if not rel.get("sig"):
        return False, "This release has no signature, so it can't be installed automatically."
    return True, ""


# ---------- download, verify, stage ----------
def download(rel, log=print, stop=lambda: False):
    """Download the zip and its .sig into the updates folder, verify, unpack. Returns the staged app folder."""
    UPDATES.mkdir(parents=True, exist_ok=True)
    zpath = UPDATES / rel["zip_name"]
    with _get(rel["sig"]) as r:
        sig_text = r.read(65536).decode("utf-8", "replace")
    with _get(rel["zip"], timeout=60) as r, open(zpath, "wb") as f:
        headers = getattr(r, "headers", None)
        total, got = int((headers.get("Content-Length") if headers else 0) or rel.get("size") or 0), 0
        while True:
            if stop():
                raise RuntimeError("stopped")
            block = r.read(1 << 20)
            if not block:
                break
            got += len(block)
            if got > MAX_ZIP:
                raise ValueError("the download is far bigger than a release should be")
            f.write(block)
            if total:
                log(f"Downloading {got / 1e6:.0f} of {total / 1e6:.0f} MB")
    log("Checking the signature")
    verify(zpath, sig_text)
    log("Unpacking")
    return stage(zpath)


def stage(zpath):
    """Unpack a verified zip into updates/staged/ (refusing any path that escapes it). Returns the app folder in it."""
    dest = UPDATES / "staged"
    shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True)
    root = dest.resolve()
    with zipfile.ZipFile(zpath) as zf:
        for m in zf.infolist():
            target = (dest / m.filename).resolve()
            if not str(target).startswith(str(root) + os.sep):
                raise ValueError(f"unsafe path in the update: {m.filename}")
        zf.extractall(dest)
    apps = [p.parent for p in dest.rglob(EXE)]
    if len(apps) != 1:
        raise ValueError("the update doesn't contain the app")
    return apps[0]


# ---------- install ----------
def app_dir():
    """The folder this .exe runs from, if it really is a Spire Companion install."""
    if not sts_home.FROZEN:
        return None
    d = Path(sys.executable).resolve().parent
    if (d / EXE).exists() and (d / "_internal").is_dir() and len(d.parts) > 2:
        return d
    return None


def install_and_restart(staged, args=None):
    """Write and start the script that waits for this app to exit, copies the new version over it and reopens it
    with the same options (args, e.g. --demo). The caller then shuts the app down."""
    target = app_dir()
    if not target:
        raise ValueError("can't find this app's folder to update")
    staged = Path(staged).resolve()
    if not (staged / EXE).exists():
        raise ValueError("the staged update is incomplete")
    log = UPDATES / "install.log"
    script = UPDATES / "apply_update.cmd"
    script.write_text(
        "@echo off\r\n"
        "rem Spire Companion update: wait for the app to close, copy the new files over it, reopen it.\r\n"
        f'set "PID={os.getpid()}"\r\n'
        ":wait\r\n"
        'tasklist /FI "PID eq %PID%" 2>nul | find "%PID%" >nul && (ping -n 2 127.0.0.1 >nul & goto wait)\r\n'
        "ping -n 2 127.0.0.1 >nul\r\n"
        f'robocopy "{staged}" "{target}" /E /R:60 /W:1 /NFL /NDL /NJH /NJS /NP > "{log}"\r\n'
        f'if errorlevel 8 (echo copy failed >> "{log}") else (echo ok >> "{log}")\r\n'
        f'start "" "{target / EXE}" {" ".join(_quote(a) for a in (args or []))}\r\n', encoding="utf-8")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(["cmd.exe", "/c", str(script)], creationflags=flags, close_fds=True, cwd=str(UPDATES))


def _quote(a):
    """Only plain options (like --demo) are passed on to the reopened app."""
    a = str(a)
    if not re.fullmatch(r"--[a-z][a-z-]*", a):
        raise ValueError(f"unexpected argument {a!r}")
    return a


def cleanup():
    """After a successful update: remove the downloaded zip and the staged copy (call on start-up)."""
    if UPDATES.exists():
        for p in UPDATES.glob("SpireCompanion-*.zip"):
            p.unlink(missing_ok=True)
        shutil.rmtree(UPDATES / "staged", ignore_errors=True)
