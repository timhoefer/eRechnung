"""Offline release preflight. Use python -m scripts.prepare_update --help.

Only the package manifest is signed. The release text and priority notices are
editable. Run the separate native release checks before signing any packages.
"""
import argparse
import base64
import getpass
import hashlib
import json
import plistlib
import re
import warnings
from pathlib import Path
from xml.parsers.expat import ExpatError
from zipfile import BadZipFile, ZipFile

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key

import app_updates as updates
import update_packages as packages
from version import __version__

ROOT = Path(__file__).resolve().parents[1]


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return result


def _release(notes: str, version: str) -> dict:
    if not notes.strip() or len(notes.encode()) > updates.MAX_BYTES:
        raise ValueError("Empty or oversized release notes")
    # The app deliberately ignores broken optional metadata. Fail the release
    # check instead of silently publishing downgraded notices or no packages.
    markers = re.findall(r"<!--\s*erechnung-(?:updates|packages)\S*", notes, re.I)
    expected = [m for m in (updates.MARKER, updates.PACKAGE_MARKER) if m in notes]
    if sorted(markers) != sorted(expected):
        raise ValueError("Invalid or duplicate release marker")
    release = updates.parse_release({"tag_name": "v" + version, "body": notes})
    if updates.MARKER in notes:
        block, end, _ = notes.partition(updates.MARKER)[2].partition("-->")
        notices = json.loads(block, object_pairs_hook=_unique)
        if not end or notices != release["notices"]:
            raise ValueError("Invalid notice. Check version ranges, priority, de/en text and field names")
    if updates.PACKAGE_MARKER in notes and "packages" not in release:
        raise ValueError("Invalid package metadata")
    return release


def _check_critical(previous: dict, current: dict) -> None:
    for old in previous["notices"]:
        if old["severity"] == "critical" and not any(
            item["severity"] == "critical"
            and updates._version(item["from"]) <= updates._version(old["from"])
            and updates._version(item["before"]) >= updates._version(old["before"])
            for item in current["notices"]
        ):
            raise ValueError(f"Missing critical coverage for {old['from']} to {old['before']}")


def _check_mac(archive: Path, version: str) -> None:
    plist = "eRechnung.app/Contents/Info.plist"
    binary = "eRechnung.app/Contents/MacOS/eRechnung"
    with ZipFile(archive) as source:
        names = source.namelist()
        if (names.count(plist) != 1 or names.count(binary) != 1
                or source.getinfo(plist).file_size > 1024 * 1024 or not source.getinfo(binary).file_size):
            raise ValueError("Invalid macOS app bundle")
        info = plistlib.loads(source.read(plist))
        if (not isinstance(info, dict) or info.get("CFBundleIdentifier") != "eRechnung"
                or info.get("CFBundleExecutable") != "eRechnung"
                or info.get("CFBundleShortVersionString") != version):
            raise ValueError("Unexpected macOS app identity or version")


def _file(platform: str, path: Path, version: str) -> dict:
    if (path.name != packages.filename(platform, version)
            or path.is_symlink() or not path.is_file()):
        raise ValueError(f"Expected {packages.filename(platform, version)}")
    size = path.stat().st_size
    if not 0 < size <= packages.MAX_PACKAGE:
        raise ValueError(f"Invalid {platform} package size")
    if platform == "macos":
        _check_mac(path, version)
    with path.open("rb") as stream:
        if platform == "windows" and stream.read(2) != b"MZ":
            raise ValueError("Expected Windows executable")
        stream.seek(0)
        sha256 = hashlib.file_digest(stream, "sha256").hexdigest()
    return {"name": path.name, "size": size, "sha256": sha256}


def _sign(manifest: dict, path: Path) -> str:
    if not path.is_absolute() or path.is_relative_to(ROOT) or path.resolve().is_relative_to(ROOT):
        raise ValueError("Use an absolute private key path outside the repository")
    public = packages.verifier()
    try:
        pem = path.read_bytes()
        try:
            key = load_pem_private_key(pem, password=None)
        except TypeError:  # Encrypted PEM. Never fall back to an echoed prompt.
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                password = getpass.getpass("Signing key passphrase: ").encode()
            key = load_pem_private_key(pem, password=password)
    except (OSError, EOFError, ValueError, TypeError, UnsupportedAlgorithm, getpass.GetPassWarning):
        raise ValueError("Unable to load Ed25519 PEM key") from None
    if (not isinstance(key, Ed25519PrivateKey)
            or key.public_key().public_bytes_raw() != public.public_bytes_raw()):
        raise ValueError("Signing key does not match the pinned public key")
    payload = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    return json.dumps({"payload": base64.b64encode(payload).decode("ascii"),
                       "signature": base64.b64encode(key.sign(payload)).decode("ascii")})


def _verify(release: dict, expected: dict) -> None:
    for platform, attrs in expected["files"].items():
        # Use the actual in-app verifier. An earlier installed version makes
        # the target eligible without tying verification to a prior checkout.
        package = packages.verify(release, "0.0.0", platform)
        if package != packages.Package(expected["version"], platform, **attrs):
            raise ValueError(f"Invalid signature, metadata or {platform} file")
    envelope = json.loads(release["packages"], object_pairs_hook=_unique)
    payload = base64.b64decode(envelope["payload"], validate=True)
    if (set(envelope) != {"payload", "signature"}
            or json.loads(payload, object_pairs_hook=_unique) != expected):
        raise ValueError("Unexpected manifest fields or missing local files")


def _prepare(args: argparse.Namespace) -> None:
    if args.version != __version__ or updates._version(args.version) <= (0, 0, 0):
        raise ValueError("Expected the stable release version from version.py")
    if bool(args.private_key) != bool(args.output):
        raise ValueError("Supply both --private-key and --output to sign")
    notes = args.notes.read_text(encoding="utf-8")
    release = _release(notes, args.version)
    if args.previous_notes:
        previous = _release(args.previous_notes.read_text(encoding="utf-8"), args.version)
        _check_critical(previous, release)

    files = {platform: _file(platform, path, args.version)
             for platform, path in (("macos", args.macos), ("windows", args.windows)) if path}
    if not files:
        if args.require_signed or args.private_key or "packages" in release:
            raise ValueError("Supply all packages to sign or verify")
        print("Release notices checked. No signed packages.")
        return
    manifest = {"app": updates.REPO, "schema": "erechnung-packages-v1",
                "version": args.version, "files": files}
    if args.private_key:
        if "packages" in release:
            raise ValueError("Release notes already contain a package manifest")
        block = _sign(manifest, args.private_key)
        notes += f"\n\n{updates.PACKAGE_MARKER}\n{block}\n-->\n"
        release = _release(notes, args.version)
    _verify(release, manifest)
    if args.output:
        with args.output.open("x", encoding="utf-8", newline="\n") as output:
            output.write(notes)
    print("Release notices and signed manifest verified for " + ", ".join(files))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True, help="Stable X.Y.Z matching version.py")
    parser.add_argument("--notes", required=True, type=Path, help="Release notes in Markdown")
    parser.add_argument("--previous-notes", type=Path, help="Check previous critical notice ranges")
    parser.add_argument("--macos", type=Path, help="Final eRechnung.app.zip")
    parser.add_argument("--windows", type=Path, help="Final versioned Windows beta installer")
    parser.add_argument("--require-signed", action="store_true", help="Reject notes without a signed manifest")
    parser.add_argument("--private-key", type=Path, help="Sign with an external Ed25519 PEM key")
    parser.add_argument("--output", type=Path, help="New notes file with verified package metadata")
    try:
        _prepare(parser.parse_args(argv))
    except (OSError, ValueError, RecursionError, RuntimeError, BadZipFile, plistlib.InvalidFileException, ExpatError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
