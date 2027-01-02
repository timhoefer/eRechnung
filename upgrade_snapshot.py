"""Private, verified pre-upgrade copies. The caller holds the archive lock.

Keep configuration separate from the restorable data. A restored folder must
never implicitly reactivate the old computer's storage path.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import uuid
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from time import sleep
from typing import IO
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

from invoice_archive import _rename_exclusive, _sync_dir

BACKUP_DIR = "Backups"
_FILES = {"seller.json", "customers.json", "invoice_designs.json", "issuer_preferences.json"}
_TREES = {"issuers", "output", "exports"}
_VERSION = re.compile(r"[0-9][a-zA-Z0-9.+-]{0,62}")
_MARKER = "data/output/.erechnung-archive-id"
_ID = re.compile(r"[0-9a-f]{32}")
_Stamp = tuple[int, int, int, int, int]
_SYNC_DELAYS = (1, 4)


class SnapshotError(Exception):
    """No personal details or filesystem paths in a user-facing error."""


class SnapshotUnstable(SnapshotError):
    """Source metadata changed during the copy or its verification."""


def _require(ok: bool) -> None:
    if not ok:
        raise SnapshotError("Incomplete or inconsistent backup")


@contextmanager
def _checked() -> Iterator[None]:
    try:
        yield
    except (OSError, ValueError, RuntimeError, BadZipFile, EOFError, zlib.error, OverflowError) as exc:
        raise SnapshotError("Backup operation failed") from exc


def _stat(path: Path, directory: bool) -> _Stamp:
    st = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    _require(expected(st.st_mode) and not path.is_junction())
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def _directory(path: Path) -> None:
    # Validate ancestors as well. macOS itself aliases these system roots.
    path = path.absolute()
    for part in (*reversed(path.parents), path):
        if sys.platform == "darwin" and part in (Path("/tmp"), Path("/var")):
            continue
        _stat(part, True)


def _inventory(base: Path, source: Path) -> dict[str, _Stamp]:
    """Capture all descendants, including empty history and pending transactions."""
    items = {"data/": _stat(source, True)}

    def visit(path: Path, name: str, directory: bool) -> None:
        items[name] = _stat(path, directory)
        if directory:
            for child in path.iterdir():
                mode = child.lstat().st_mode
                if child.name == ".erechnung.lock" and stat.S_ISREG(mode):
                    continue
                is_dir = stat.S_ISDIR(mode)
                visit(child, name + child.name + ("/" if is_dir else ""), is_dir)

    for name in sorted(_FILES | _TREES | {"config.json"}):
        path = (base if name == "config.json" else source) / name
        try:
            path.lstat()
        except FileNotFoundError:
            if name == "output":
                raise
            continue
        entry = name if name == "config.json" else "data/" + name
        visit(path, entry + ("/" if name in _TREES else ""), name in _TREES)
    return items


@contextmanager
def _source_reader(base: Path, source: Path, name: str, stamp: _Stamp) -> Iterator[IO[bytes]]:
    file = base / name if name == "config.json" else source / name.removeprefix("data/")
    _directory(file.parent)
    # Check ctime in the final inventory, after all content hashes are pinned
    # and compared. A metadata refresh must not mask a changed file.
    _require(_stat(file, False)[:4] == stamp[:4])
    with file.open("rb") as src:
        _require(os.path.samestat(file.lstat(), os.fstat(src.fileno())))
        yield src


def _copy_digest(src: IO[bytes], dst: IO[bytes] | None = None) -> str:
    digest = hashlib.sha256()
    while chunk := src.read(1024 * 1024):
        if dst is not None:
            dst.write(chunk)
        digest.update(chunk)
    return digest.hexdigest()


def _write_snapshot(path: Path, base: Path, source: Path, version: str,
                    inventory: dict[str, _Stamp], archive_id: str | None,
                    digests: dict[str, str]) -> dict:
    files: dict[str, dict] = {}
    directories = []
    with path.open("xb") as stream:
        with ZipFile(stream, "w", compression=ZIP_DEFLATED, compresslevel=1) as archive:
            for name, stamp in inventory.items():
                if name.endswith("/"):
                    archive.mkdir(name, mode=0o700)
                    directories.append(name)
                    continue
                with (_source_reader(base, source, name, stamp) as src,
                      archive.open(name, "w", force_zip64=True) as dst):
                    checksum = _copy_digest(src, dst)
                # A retry cannot silently adopt new bytes with the same size and mtime.
                _require(digests.setdefault(name, checksum) == checksum)
                files[name] = {"size": stamp[2], "mtime_ns": stamp[3], "sha256": checksum}
            manifest: dict = dict(format=1, version=version, directories=directories, files=files)
            if archive_id is not None:
                manifest["archive_id"] = archive_id
            archive.writestr("manifest.json", json.dumps(manifest, sort_keys=True))
        stream.flush()
        os.fsync(stream.fileno())
    return manifest


def _valid_path(name: str) -> bool:
    if name in {"config.json", "data/"}:
        return True
    parts = name.removesuffix("/").split("/")
    if len(parts) < 2 or parts[0] != "data":
        return False
    if parts[1] in _FILES:
        return len(parts) == 2 and not name.endswith("/")
    if parts[1] not in _TREES or (len(parts) == 2 and not name.endswith("/")):
        return False
    return all(part not in ("", ".", "..") and not part.endswith((" ", "."))
               and not any(char in part for char in "\x00\\:") and not PureWindowsPath(part).is_reserved()
               for part in parts)


def _manifest(archive: ZipFile) -> dict:
    names = archive.namelist()
    _require(len(set(names)) == len(names) and "manifest.json" in names)
    manifest = json.loads(archive.read("manifest.json"))
    _require(isinstance(manifest, dict) and manifest.get("format") == 1
             and isinstance(manifest.get("version"), str) and bool(_VERSION.fullmatch(manifest["version"])))
    folders, files = manifest.get("directories"), manifest.get("files")
    _require(isinstance(folders, list) and all(isinstance(d, str) and d.endswith("/") for d in folders)
             and isinstance(files, dict) and all(not n.endswith("/") for n in files))
    dirs = set(folders)
    _require(len(dirs) == len(folders) and {"data/", "data/output/"} <= dirs
             and set(names) == dirs | files.keys() | {"manifest.json"})
    for member in archive.infolist():
        name = member.filename
        mode = stat.S_IFMT(member.external_attr >> 16)
        _require(member.orig_filename == name and mode in (0, stat.S_IFDIR if member.is_dir() else stat.S_IFREG))
        if name == "manifest.json":
            continue
        parent = name.removesuffix("/").rpartition("/")[0]
        _require(_valid_path(name) and (not parent or parent + "/" in dirs))
        if member.is_dir():
            _require(member.file_size == 0)
        else:
            info = files[name]
            _require(isinstance(info, dict) and member.file_size == info.get("size")
                     and type(info.get("mtime_ns")) is int and isinstance(info.get("sha256"), str))
    if "archive_id" in manifest:
        identity = manifest["archive_id"]
        _require(isinstance(identity, str) and bool(_ID.fullmatch(identity)))
        if _MARKER in files:
            _require(files[_MARKER]["sha256"] == hashlib.sha256(identity.encode("ascii")).hexdigest())
    return manifest


def _read_snapshot(path: Path, stage: Path | None = None, expected_id: str | None = None) -> dict:
    _directory(path.parent)
    initial = _stat(path, False)
    with ZipFile(path) as archive:
        manifest = _manifest(archive)
        if expected_id is not None:
            _require(manifest.get("archive_id") == expected_id)
        if stage:
            for folder in sorted(manifest["directories"]):
                (stage / folder).mkdir(mode=0o700)
        for name, info in manifest["files"].items():
            with archive.open(name) as member:
                if stage is None:
                    digest = _copy_digest(member)
                else:
                    file = stage / name
                    _directory(file.parent)
                    with file.open("xb") as dest:
                        shutil.copyfileobj(member, dest, length=1024 * 1024)
                        dest.flush()
                        os.fsync(dest.fileno())
                    with file.open("rb") as stored:
                        digest = hashlib.file_digest(stored, "sha256").hexdigest()
                    os.utime(file, ns=(info["mtime_ns"], info["mtime_ns"]))
                _require(digest == info["sha256"])
    _require(_stat(path, False) == initial)
    return manifest


def available_snapshots(base: Path) -> list[Path]:
    """Only show local products of create_snapshot. Verify on retrieval."""
    backups = base / BACKUP_DIR
    try:
        _directory(backups)
        choices = [p for p in backups.iterdir()
                   if re.fullmatch(r"eRechnung-[0-9][a-zA-Z0-9.+-]{0,62}-[0-9]{8}-[0-9]{6}Z-[a-f0-9]{8}\.zip", p.name)
                   and stat.S_ISREG(p.lstat().st_mode)]
        return sorted(choices, key=lambda p: p.stat().st_mtime_ns, reverse=True)
    except (OSError, SnapshotError):
        return []


def verify_snapshot(archive: Path) -> dict:
    """Read every file back and verify the complete manifest."""
    with _checked():
        return _read_snapshot(archive)


def _require_same_source(previous: dict[str, _Stamp], current: dict[str, _Stamp]) -> None:
    """Allow only file ctime or directory metadata to settle between attempts."""
    _require(current.keys() == previous.keys())
    for name, stamp in previous.items():
        # Pin every device/inode and, for files, the size and modification time.
        fields = 2 if name.endswith("/") else 4
        _require(current[name][:fields] == stamp[:fields])


def _verify_source(base: Path, source: Path, inventory: dict[str, _Stamp], manifest: dict) -> None:
    # Sync clients can preserve file sizes and modification times, and
    # Windows ctime can be the creation time. Recheck actual content.
    for name, info in manifest["files"].items():
        _require(inventory[name][3] == info["mtime_ns"])
        with _source_reader(base, source, name, inventory[name]) as current:
            _require(_copy_digest(current) == info["sha256"])
    final = _inventory(base, source)
    if final != inventory:
        _require_same_source(inventory, final)
        raise SnapshotUnstable


def matches_snapshot(archive: Path, base: Path, source: Path, version: str, *, archive_id: str) -> bool:
    """Reuse the confirmation backup only if every current file is still covered."""
    try:
        with _checked():
            _directory(base)
            _directory(source)
            inventory = _inventory(base, source)
            stamp = _stat(archive, False)
            manifest = _read_snapshot(archive, expected_id=archive_id)
            files = manifest["files"]
            entries = set(manifest["directories"]) | files.keys()
            if manifest["version"] != version or entries != inventory.keys():
                return False
            _verify_source(base, source, inventory, manifest)
            return _stat(archive, False) == stamp
    except SnapshotError:
        # A missing or unreadable copy requires a fresh verified snapshot.
        return False


def create_snapshot(base: Path, source: Path, version: str, *, archive_id: str | None = None) -> Path:
    """Publish a new verified ZIP. An incomplete backup never looks successful."""
    with _checked():
        _require(isinstance(version, str) and bool(_VERSION.fullmatch(version)))
        if archive_id is not None:
            _require(isinstance(archive_id, str) and bool(_ID.fullmatch(archive_id)))
        _directory(base)
        _directory(source)
        backups = base / BACKUP_DIR
        backups.mkdir(mode=0o700, exist_ok=True)
        _directory(backups)
        destination = _stat(backups, True)[:2]
        inventory = _inventory(base, source)
        digests: dict[str, str] = {}
        delays = iter(_SYNC_DELAYS)
        while True:
            try:
                return _create_once(backups, base, source, version, inventory, archive_id, digests)
            except SnapshotUnstable:
                # Discard the entire staging directory before waiting. Never retry
                # storage errors, missing files, bad checksums or archive switches.
                delay = next(delays, None)
                if delay is None:
                    raise
                sleep(delay)
                _directory(backups)
                _require(_stat(backups, True)[:2] == destination)
                _directory(source)
                current = _inventory(base, source)
                _require_same_source(inventory, current)
                inventory = current


def _create_once(backups: Path, base: Path, source: Path, version: str, inventory: dict[str, _Stamp],
                 archive_id: str | None, digests: dict[str, str]) -> Path:
    timestamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%SZ")
    target = backups / f"eRechnung-{version}-{timestamp}-{uuid.uuid4().hex[:8]}.zip"
    with tempfile.TemporaryDirectory(prefix=".staging-", dir=backups) as tmp:
        archive = Path(tmp) / "backup.tmp"
        manifest = _write_snapshot(archive, base, source, version, inventory, archive_id, digests)
        archive.chmod(0o600)
        staged = _stat(archive, False)
        _require(verify_snapshot(archive) == manifest)
        _verify_source(base, source, inventory, manifest)
        _directory(archive.parent)
        _require(staged == _stat(archive, False))
        _rename_exclusive(archive, target)
        _sync_dir(backups)
    return target


def restore_snapshot(archive: Path, destination: Path, *, expected_id: str | None = None) -> Path:
    """Materialize a fresh recovery folder without overwriting existing files."""
    with _checked():
        _directory(destination.parent)
        _require(not os.path.lexists(destination))
        with tempfile.TemporaryDirectory(prefix=".restore-", dir=destination.parent) as tmp:
            restored = Path(tmp) / "recovery"
            restored.mkdir(mode=0o700)
            manifest = _read_snapshot(archive, restored, expected_id)
            # A first upgrade snapshots the old data before assigning its identity.
            if "archive_id" in manifest and _MARKER not in manifest["files"]:
                with (restored / _MARKER).open("xb") as marker:
                    marker.write(manifest["archive_id"].encode("ascii"))
                    marker.flush()
                    os.fsync(marker.fileno())
            _rename_exclusive(restored, destination)
            _sync_dir(destination.parent)
        return destination / "data"
