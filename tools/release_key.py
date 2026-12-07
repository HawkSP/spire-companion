"""Release signing for the auto-updater.

    python tools/release_key.py new                 # once: make your signing key (keep it safe, never commit it)
    python tools/release_key.py sign dist/SpireCompanion-0.9.1-windows.zip    # writes ...zip.sig next to it
    python tools/release_key.py verify dist/SpireCompanion-0.9.1-windows.zip  # check a zip + .sig like the app does

The private key stays on your PC (default ~/.spire-companion/release-signing-key.pem, protected by a passphrase).
Its public half goes into sts_update.TRUSTED_KEYS, so builds made after that trust releases you sign. Upload the
.sig next to the zip on the GitHub release: without it the app won't install the update automatically.
If the key is ever lost, make a new one and ship a release that trusts both (sign it with the old key if you still can).
"""
import argparse
import base64
import getpass
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import sts_update as U  # noqa: E402

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

DEFAULT = Path.home() / ".spire-companion" / "release-signing-key.pem"


def public_b64(key):
    raw = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(raw).decode()


def trust(pub):
    """Add a public key to sts_update.TRUSTED_KEYS (the app's built-in list)."""
    f = ROOT / "sts_update.py"
    s = f.read_text(encoding="utf-8")
    if pub in s:
        return False
    s2 = re.sub(r"TRUSTED_KEYS = \[\n", lambda m: m.group(0) + f'    "{pub}",\n', s, count=1)
    if s2 == s:
        raise SystemExit("couldn't find TRUSTED_KEYS in sts_update.py")
    f.write_text(s2, encoding="utf-8")
    return True


def load(path):
    data = Path(path).read_bytes()
    pw = None
    if b"ENCRYPTED" in data:
        pw = getpass.getpass("Passphrase for the release key: ").encode()
    return serialization.load_pem_private_key(data, password=pw)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("new")
    n.add_argument("--out", default=str(DEFAULT))
    n.add_argument("--no-passphrase", action="store_true", help="store the key unencrypted (not recommended)")
    s = sub.add_parser("sign")
    s.add_argument("zip")
    s.add_argument("--key", default=str(DEFAULT))
    v = sub.add_parser("verify")
    v.add_argument("zip")
    a = ap.parse_args()

    if a.cmd == "new":
        out = Path(a.out)
        if out.exists():
            raise SystemExit(f"{out} already exists; refusing to overwrite a signing key")
        if a.no_passphrase:
            enc = serialization.NoEncryption()
        else:
            pw = getpass.getpass("Choose a passphrase for the release key: ")
            if len(pw) < 8 or pw != getpass.getpass("Again: "):
                raise SystemExit("passphrases must match and be at least 8 characters")
            enc = serialization.BestAvailableEncryption(pw.encode())
        key = Ed25519PrivateKey.generate()
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, enc))
        pub = public_b64(key)
        trust(pub)
        print(f"Private key: {out}\n  Back it up somewhere safe and never commit or upload it.")
        print(f"Public key:  {pub}\n  Added to sts_update.TRUSTED_KEYS; commit that change so new builds trust it.")
    elif a.cmd == "sign":
        z = Path(a.zip)
        key = load(a.key)
        if public_b64(key) not in U.TRUSTED_KEYS:
            print("warning: this key isn't in sts_update.TRUSTED_KEYS, so the app won't accept its signatures")
        sig = Path(str(z) + ".sig")
        sig.write_text(U.sign(z, key), encoding="utf-8")
        print(f"{sig}\n  Upload it to the GitHub release next to {z.name}.")
    else:
        z = Path(a.zip)
        U.verify(z, Path(str(z) + ".sig").read_text(encoding="utf-8"))
        print(f"OK: {z.name} is signed by a trusted release key")


if __name__ == "__main__":
    main()
