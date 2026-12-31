"""Use only ephemeral in-memory signing keys. No real app, installer or key file."""
import base64
import json
import plistlib
from pathlib import Path
from zipfile import ZipFile

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import app_updates as updates
import update_packages as packages
from scripts import prepare_update as cli

VERSION = "9.8.7"
CRITICAL = {"from": "1.2.3", "before": "1.2.5", "severity": "critical",
            "de": "Wichtige Korrektur", "en": "Important fix"}


def _notes(*notices):
    return f"Release\n{updates.MARKER}\n{json.dumps(notices)}\n-->\n"


def _mac(path, version=VERSION):
    with ZipFile(path, "w") as archive:
        archive.writestr("eRechnung.app/Contents/Info.plist", plistlib.dumps({
            "CFBundleIdentifier": "eRechnung", "CFBundleExecutable": "eRechnung",
            "CFBundleShortVersionString": version,
        }))
        archive.writestr("eRechnung.app/Contents/MacOS/eRechnung", b"fixture")


@pytest.fixture
def release(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "__version__", VERSION)
    notes = tmp_path / "notes.md"
    notes.write_text(_notes(CRITICAL), encoding="utf-8")
    return ["--version", VERSION, "--notes", str(notes)]


@pytest.fixture
def files(tmp_path):
    mac = tmp_path / packages.filename("macos", VERSION)
    _mac(mac)
    windows = tmp_path / packages.filename("windows", VERSION)
    windows.write_bytes(b"MZfixture")
    return ["--macos", str(mac), "--windows", str(windows)]


@pytest.fixture
def signer(tmp_path, monkeypatch):
    key = Ed25519PrivateKey.generate()
    pin = base64.b64encode(key.public_key().public_bytes_raw()).decode()
    monkeypatch.setattr(packages, "PUBLIC_KEY", pin)
    path = tmp_path.resolve() / "in-memory-only"
    original = Path.read_bytes

    def provide(encryption):
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, encryption)
        monkeypatch.setattr(Path, "read_bytes", lambda p: pem if p == path else original(p))

    provide(serialization.NoEncryption())
    return ["--private-key", str(path), "--output", str(tmp_path / "signed.md")], provide


def _fails(argv):
    with pytest.raises(SystemExit) as exc:
        cli.main(argv)
    assert exc.value.code == 2


@pytest.mark.parametrize("selection", [slice(2), slice(2, 4), slice(None)])
def test_sign_and_verify_actual_release_parser(release, files, signer, selection):
    signing, _ = signer
    inputs = files[selection]
    original = Path(release[-1]).read_text(encoding="utf-8")
    cli.main(release + inputs + signing + ["--require-signed"])
    signed = Path(signing[-1]).read_text(encoding="utf-8")
    assert signed.startswith(original) and signed.count(updates.PACKAGE_MARKER) == 1
    assert Path(release[-1]).read_text(encoding="utf-8") == original
    result = updates.parse_release({"tag_name": "v" + VERSION, "body": signed})
    assert result["notices"] == [CRITICAL]
    for platform in ("macos", "windows"):
        package = packages.verify(result, "1.2.3", platform)
        assert bool(package) == (f"--{platform}" in inputs)
    cli.main(release[:-1] + [signing[-1], "--require-signed"] + inputs)
    _fails(release + inputs + signing)  # Existing output is never overwritten.
    _fails(release[:-1] + [signing[-1]] + inputs + signing[:-1] + [signing[-1] + ".new"])
    assert Path(signing[-1]).read_text(encoding="utf-8") == signed


def test_encrypted_pem_only_through_private_prompt(release, files, signer, monkeypatch, capsys):
    signing, provide = signer
    provide(serialization.BestAvailableEncryption(b"fixture"))
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: "incorrect-fixture")
    _fails(release + files + signing)
    assert not Path(signing[-1]).exists()
    assert "incorrect-fixture" not in capsys.readouterr().err
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: "fixture")
    cli.main(release + files + signing)


def test_reject_wrong_keys_and_paths(release, files, signer, monkeypatch):
    signing, _ = signer
    for path in ("relative.pem", str(cli.ROOT / "in-repo.pem")):
        _fails(release + files + ["--private-key", path] + signing[2:])
    for pin in ("", base64.b64encode(Ed25519PrivateKey.generate().public_key().public_bytes_raw())):
        monkeypatch.setattr(packages, "PUBLIC_KEY", pin)
        _fails(release + files + signing)
    assert not Path(signing[-1]).exists()


def test_requires_all_signed_assets_and_checks_contents(release, files, signer):
    signing, _ = signer
    cli.main(release + files + signing)
    verify = release[:-1] + [signing[-1]]
    _fails(verify)
    _fails(verify + files[:2])
    _fails(verify + files[2:])
    windows = Path(files[-1])
    windows.write_bytes(b"MZchanged")
    _fails(verify + files)
    windows.write_bytes(b"MZfixture")
    notes = Path(signing[-1])
    text = notes.read_text(encoding="utf-8")
    block = text.partition(updates.PACKAGE_MARKER)[2].partition("-->")[0]
    envelope = json.loads(block)
    for invalid in (dict(envelope, signature="xx"), dict(envelope, payload="xx"),
                    dict(envelope, extra="field"), {}):
        notes.write_text(text.replace(block, json.dumps(invalid)), encoding="utf-8")
        _fails(verify + files)


def test_incomplete_invocations_and_invalid_files(release, files, signer, tmp_path):
    signing, _ = signer
    cli.main(release)
    for extra in (["--require-signed"], files, signing, files + signing[:2], files + signing[2:]):
        _fails(release + extra)
    _fails(["--version", "1.0.0"] + release[2:] + files + signing)
    _fails(["--version", "v" + VERSION] + release[2:] + files + signing)
    renamed = tmp_path / packages.filename("windows", "1.0.0")
    renamed.write_bytes(b"MZfixture")
    _fails(release + ["--windows", str(renamed)] + signing)
    for blob in (b"", b"corrupt"):
        Path(files[-1]).write_bytes(blob)
        _fails(release + files[2:] + signing)
    _mac(Path(files[1]), "1.0.0")
    _fails(release + files[:2] + signing)
    Path(files[1]).write_bytes(b"not-a-zip")
    _fails(release + files[:2] + signing)
    assert not Path(signing[-1]).exists()


@pytest.mark.parametrize("invalid", [
    "", "<!-- erechnung-updates-v2\n[]\n-->", _notes() + _notes(),
    _notes(CRITICAL).split("-->")[0], updates.PACKAGE_MARKER + "\n{}",
    _notes(dict(CRITICAL, severity="normal")), _notes(dict(CRITICAL, en=" ")),
    _notes(dict(CRITICAL, de="a" * 601)), _notes(dict(CRITICAL, fr="Texte")),
    _notes(dict(CRITICAL, before="10.0.0")), _notes(dict(CRITICAL, before="1.2.3")),
    _notes(*([CRITICAL] * 51)), _notes(CRITICAL).replace('"en":', '"en": "dup", "en":'),
])
def test_invalid_metadata_is_never_silently_discarded(release, invalid):
    Path(release[-1]).write_text(invalid, encoding="utf-8")
    _fails(release)


def test_preserves_previous_critical_ranges(release, tmp_path):
    previous = tmp_path / "previous.md"
    previous.write_text(_notes(CRITICAL), encoding="utf-8")
    args = release + ["--previous-notes", str(previous)]
    current = Path(release[-1])
    for invalid in ("Plain text", _notes(dict(CRITICAL, severity="important")),
                    _notes(dict(CRITICAL, before="1.2.4"))):
        current.write_text(invalid, encoding="utf-8")
        _fails(args)
    current.write_text(_notes(dict(CRITICAL, before="1.2.6", de="Neu")), encoding="utf-8")
    cli.main(args)
