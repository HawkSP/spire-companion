"""The updater's safety rules: only newer versions, only signed zips, only from a trusted key, nothing outside its folder."""
import base64
import json
import zipfile

import pytest

cryptography = pytest.importorskip("cryptography")
from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

import sts_home  # noqa: E402
import sts_update as U  # noqa: E402


def pub(key):
    return base64.b64encode(key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()


@pytest.fixture
def key():
    return Ed25519PrivateKey.generate()


def make_zip(path, files=None):
    files = files or {"Spire Companion/Spire Companion.exe": b"exe", "Spire Companion/_internal/x.txt": b"x"}
    with zipfile.ZipFile(path, "w") as z:
        for n, b in files.items():
            z.writestr(n, b)
    return path


def test_versions():
    assert U.newer("0.9.1", "0.9.0") and U.newer("v1.0.0", "0.9.9") and U.newer("0.10.0", "0.9.9")
    assert not U.newer("0.9.0", "0.9.0") and not U.newer("0.8.9", "0.9.0") and not U.newer("junk", "0.9.0")


def test_good_signature(tmp_path, key):
    z = make_zip(tmp_path / "SpireCompanion-9.9.9-windows.zip")
    assert U.verify(z, U.sign(z, key), keys=[pub(key)])


def test_tampered_zip_is_refused(tmp_path, key):
    z = make_zip(tmp_path / "SpireCompanion-9.9.9-windows.zip")
    sig = U.sign(z, key)
    with open(z, "ab") as f:
        f.write(b"evil")
    with pytest.raises(ValueError, match="doesn't match"):
        U.verify(z, sig, keys=[pub(key)])


def test_wrong_key_is_refused(tmp_path, key):
    z = make_zip(tmp_path / "SpireCompanion-9.9.9-windows.zip")
    other = Ed25519PrivateKey.generate()
    with pytest.raises(ValueError, match="trusted"):
        U.verify(z, U.sign(z, other), keys=[pub(key)])


def test_signature_for_another_file_is_refused(tmp_path, key):
    a = make_zip(tmp_path / "SpireCompanion-9.9.8-windows.zip")
    sig = U.sign(a, key)
    b = tmp_path / "SpireCompanion-9.9.9-windows.zip"
    b.write_bytes(a.read_bytes())                   # same bytes, other name (e.g. an old release passed off as new)
    with pytest.raises(ValueError, match="is for"):
        U.verify(b, sig, keys=[pub(key)])


def test_forged_signature_text_is_refused(tmp_path, key):
    z = make_zip(tmp_path / "SpireCompanion-9.9.9-windows.zip")
    sig = U.sign(z, key).replace("signature: ", "signature: AAAA")
    with pytest.raises(Exception):
        U.verify(z, sig, keys=[pub(key)])


def test_no_keys_means_no_install(tmp_path, key):
    z = make_zip(tmp_path / "SpireCompanion-9.9.9-windows.zip")
    with pytest.raises(ValueError, match="no release key"):
        U.verify(z, U.sign(z, key), keys=[])


def test_zip_slip_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(U, "UPDATES", tmp_path / "updates")
    z = make_zip(tmp_path / "bad.zip", {"Spire Companion/Spire Companion.exe": b"x", "../../evil.txt": b"x"})
    with pytest.raises(ValueError, match="unsafe path"):
        U.stage(z)
    assert not (tmp_path / "evil.txt").exists()


def test_zip_without_the_app_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(U, "UPDATES", tmp_path / "updates")
    z = make_zip(tmp_path / "odd.zip", {"readme.txt": b"x"})
    with pytest.raises(ValueError, match="doesn't contain"):
        U.stage(z)


def release(tag, draft=False, sig=True, zip_ok=True):
    name = f"SpireCompanion-{tag.lstrip('v')}-windows.zip" if zip_ok else "something-else.zip"
    assets = [{"name": name, "browser_download_url": f"https://github.com/o/r/releases/download/{tag}/{name}", "size": 10}]
    if sig:
        assets.append({"name": name + ".sig", "browser_download_url": f"https://github.com/o/r/releases/download/{tag}/{name}.sig"})
    return {"tag_name": tag, "draft": draft, "assets": assets, "html_url": f"https://github.com/o/r/releases/tag/{tag}", "body": "notes"}


def test_pick_release():
    rels = [release("v0.9.1"), release("v0.9.3", draft=True), release("v0.9.2"), release("v0.9.9", zip_ok=False), release("junk")]
    r = U.pick_release(rels)
    assert r["version"] == "0.9.2" and r["sig"].endswith(".sig")
    assert U.pick_release([]) is None


def test_feed_end_to_end(tmp_path, key, monkeypatch):
    """check() + download() against a local feed: verify and unpack a newer signed release."""
    v = ".".join(str(x) for x in (U.parse_version(sts_home.VERSION)[0] + 1, 0, 0))
    feed = tmp_path / "feed"
    feed.mkdir()
    z = make_zip(feed / f"SpireCompanion-{v}-windows.zip")
    (feed / (z.name + ".sig")).write_text(U.sign(z, key), encoding="utf-8")
    (feed / "releases.json").write_text(json.dumps([{"tag_name": "v" + v, "draft": False, "body": "", "html_url": "",
        "assets": [{"name": z.name, "browser_download_url": z.as_uri(), "size": z.stat().st_size},
                   {"name": z.name + ".sig", "browser_download_url": (feed / (z.name + ".sig")).as_uri()}]}]), encoding="utf-8")
    monkeypatch.setenv("STS2_UPDATE_FEED", str(feed))
    monkeypatch.setattr(U, "TRUSTED_KEYS", [pub(key)])
    monkeypatch.setattr(U, "UPDATES", tmp_path / "updates")
    monkeypatch.setattr(sts_home, "FROZEN", True)
    res = U.check()
    assert res["available"] and res["version"] == v and res["can_install"], res
    staged = U.download(res["_release"], log=lambda *a: None)
    assert (staged / U.EXE).exists()
    # the same feed with a zip that was changed after signing: refused
    with open(z, "ab") as f:
        f.write(b"!")
    with pytest.raises(ValueError):
        U.download(res["_release"], log=lambda *a: None)


def test_reopen_options_are_restricted():
    assert U._quote("--demo") == "--demo"
    for bad in ("& del *", "--demo & calc", "C:\\x.exe", '"x"'):
        with pytest.raises(ValueError):
            U._quote(bad)
