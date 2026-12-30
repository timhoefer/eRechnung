"""Verified moves of shared data and all issuer archives under the caller's locks."""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

import data_directory
import issuer_store
import validation_status
from invoice_archive import copy_new_file, has_alternate_invoice, number_from_stem, recover_archive
from move_conflicts import BundleCheck

FileStamp = tuple[int, int, int, int, int]
DirectoryIds = dict[Path, tuple[int, int]]


class MoveError(Exception):
    """A rejected move with a user-facing translation key."""

    def __init__(self, key: str):
        super().__init__(key)
        self.key = key


def _same_move_root(source: Path, target: Path) -> bool:
    old, new = source.resolve(), target.resolve()
    if old != new:
        return False
    # Windows path equality alone cannot prove a re-selection. On a
    # case-sensitive share a false no-op would switch archives without a copy.
    if str(old) != str(new):
        info = old.stat()
        if not info.st_ino or not os.path.samestat(info, new.stat()):
            raise OSError("Ambiguous archive roots")
    return True


def recover_profiles(source: Path, target: Path) -> None:
    """Finish source transactions but never modify a pending destination."""
    same = _same_move_root(source, target)
    for profile in issuer_store.issuer_profiles(source):
        directory = issuer_store.issuer_directory(source, profile["id"])
        recover_archive(directory / "output", directory / "seller.json", expected_issuer=profile["id"])
    if not same:
        for profile in issuer_store.issuer_profiles(target):
            directory = issuer_store.issuer_directory(target, profile["id"])
            if (directory / "output" / ".archive-pending").exists():
                raise MoveError("data_dir_err_write")


def _linked_path(directory: Path, relative: Path) -> bool:
    for part in (*reversed(relative.parents), relative):
        path = directory / part
        if path.is_symlink() or path.is_junction():
            return True
    return False


def _directory_ids(paths: Iterable[Path]) -> DirectoryIds:
    """Include empty archives and every parent under the data root in a move."""
    identities = {}
    for path in paths:
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode) or path.is_junction():
            raise OSError("Invalid archive directory")
        identities[path] = info.st_dev, info.st_ino
    return identities


def _same_directories(expected: DirectoryIds) -> bool:
    try:
        return _directory_ids(expected) == expected
    except OSError:
        return False


def _file_stamp(directory: Path, relative: Path) -> FileStamp:
    if _linked_path(directory, relative):
        raise OSError("Linked archive data")
    info = (directory / relative).lstat()
    if not stat.S_ISREG(info.st_mode):
        raise OSError("Not a regular archive file")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _history_files(root: Path, history: Path, history_dirs: set[Path]) -> Iterable[Path]:
    def fail_scan(error: OSError) -> None:
        raise error

    if history.is_symlink() or history.is_junction():
        raise OSError("Linked invoice history")
    if not history.is_dir():
        return
    for parent, directories, filenames in os.walk(history, onerror=fail_scan, followlinks=False):
        folder = Path(parent)
        children = [folder / name for name in [*directories, *filenames]]
        # Detect Windows name collisions before a set can discard a reserved
        # number or an empty version directory on a case-sensitive share.
        if len(set(children)) != len(children):
            raise OSError("Ambiguous invoice history names")
        if any(p.is_symlink() or p.is_junction() for p in children):
            raise OSError("Linked invoice history")
        if folder == history:
            history_dirs.update((folder / name).relative_to(root) for name in directories
                                if number_from_stem(name))
        elif folder.parent == history and number_from_stem(folder.name):
            # A sync can create the version ID before any of its files.
            history_dirs.update((folder / name).relative_to(root) for name in directories)
        yield from (folder / name for name in filenames)


def _issuer_data_files(directory: Path, *, history_dirs: set[Path]) -> list[Path]:
    """Files of all issuers, including the legacy root; never follow symlinks."""
    profiles = [directory]
    root = directory / "issuers"
    if root.is_dir() and not root.is_symlink():
        profiles.extend(p for p in root.iterdir()
                        if re.fullmatch(r"[a-f0-9]{32}", p.name) and p.is_dir() and not p.is_symlink())
    files: list[Path] = []
    for profile in profiles:
        paths = [profile / "seller.json"]
        out = profile / "output"
        if paths[0].is_file() and (out.is_symlink() or not out.is_dir()):
            raise OSError("Missing issuer archive")
        if out.is_dir() and not out.is_symlink():
            if (out / ".archive-pending").exists():
                raise OSError("Unfinished archive transaction")
            paths.extend(out.iterdir())
            paths.extend(_history_files(directory, out / ".versions", history_dirs))
        files.extend(p.relative_to(directory) for p in paths if p.is_file() and not p.is_symlink())
    return files


def _shared_export_files(directory: Path) -> list[Path]:
    """Shared CSV exports belong to the data folder, independently of any issuer."""
    exports = directory / "exports"
    if not exports.is_dir() or exports.is_symlink():
        return []
    return [p.relative_to(directory) for p in exports.iterdir()
            if p.suffix.lower() == ".csv" and p.is_file() and not p.is_symlink()]


def _files(directory: Path, *, history_dirs: set[Path], include_finder: bool = False) -> list[Path]:
    data_directory.check_shared_paths(directory)
    paths = [*_issuer_data_files(directory, history_dirs=history_dirs), *_shared_export_files(directory),
             *(path for path in data_directory.SHARED_FILES if (directory / path).is_file())]
    # Windows paths compare case-insensitively even on a case-sensitive share.
    # Never collapse two files into a single entry in a checksum dictionary.
    if len(set(paths)) != len(paths):
        raise OSError("Ambiguous archive file names")
    # Each folder keeps its own Finder settings, including during cleanup.
    return paths if include_finder else [p for p in paths if p.name != ".DS_Store"]


def _fingerprint(hashes: dict[Path, str], history_dirs: set[Path]) -> str:
    # Pending validation results may evict disposable receipts during a move.
    files = sorted((p.as_posix(), value) for p, value in hashes.items() if not validation_status.is_receipt(p))
    # File paths already cover populated histories. Keep their fingerprints
    # compatible with interrupted moves from earlier releases.
    populated = {parent for p in hashes for parent in p.parents if parent in history_dirs}
    files.extend((p.as_posix() + "/", "") for p in sorted(history_dirs - populated))
    return hashlib.sha256(json.dumps(files).encode()).hexdigest()


def _may_be_participant(target: Path, participant: Path) -> bool:
    # resolve() can retain different spellings on case-insensitive volumes.
    try:
        return target == participant.resolve() or target.samefile(participant)
    except FileNotFoundError:
        return False  # The other participant may be offline.
    except (OSError, RuntimeError):
        # Access denied, a replaced parent or a link loop can make identity
        # uncertain. Require a complete matching inventory from the selection.
        return True


def may_reconnect(current: Path, target: Path, config: dict | None) -> bool:
    pending = config.get("pending_move") if config else None
    if not isinstance(pending, dict) or not isinstance(pending.get("source"), str):
        return False
    # The user may explicitly choose another backup. Neither participant in
    # the interrupted move can be reopened while its inventory is incomplete.
    if not _may_be_participant(target, current) and not _may_be_participant(target, Path(pending["source"])):
        return True
    expected = pending.get("fingerprint")
    if Inventory.scan(target).fingerprint() == expected:
        return True
    # Reconstruct the exact legacy inventory only for an older move marker.
    histories: set[Path] = set()
    paths = _files(target, history_dirs=histories, include_finder=True)
    return (any(p.name == ".DS_Store" for p in paths)
            and _fingerprint({p: data_directory.file_hash(target / p) for p in paths}, histories) == expected)


@dataclass(frozen=True)
class Inventory:
    """Expected files and number reservations, including empty history directories."""

    root: Path
    hashes: dict[Path, str]
    histories: set[Path]

    @classmethod
    def scan(cls, root: Path) -> Inventory:
        histories: set[Path] = set()
        hashes = {p: data_directory.file_hash(root / p) for p in _files(root, history_dirs=histories)}
        return cls(root, hashes, histories)

    def fingerprint(self) -> str:
        return _fingerprint(self.hashes, self.histories)

    def verified_files(self) -> dict[Path, FileStamp]:
        histories: set[Path] = set()
        if data_directory.root_error(self.root) or set(_files(self.root, history_dirs=histories)) != self.hashes.keys():
            raise OSError("Changed archive inventory")
        if histories != self.histories:
            raise OSError("Changed archive history")
        stamps = {}
        for path, expected in self.hashes.items():
            stamps[path] = _file_stamp(self.root, path)
            if data_directory.file_hash(self.root / path) != expected:
                raise OSError("Changed archive file")
        return stamps

    def unchanged(self, stamps: dict[Path, FileStamp], *, ignore_receipts: bool = False) -> bool:
        """Recheck a verified inventory without reading all invoice contents again."""
        try:
            histories: set[Path] = set()
            paths = set(_files(self.root, history_dirs=histories))
            if histories != self.histories:
                return False
            if ignore_receipts:
                paths = {p for p in paths if not validation_status.is_receipt(p)}
                stamps = {p: stamp for p, stamp in stamps.items() if not validation_status.is_receipt(p)}
            return paths == stamps.keys() and all(
                _file_stamp(self.root, p) == stamp for p, stamp in stamps.items()
            )
        except OSError:
            return False


def _archive_dirs(source: Inventory) -> set[Path]:
    dirs = {Path("output")}
    for path in source.hashes:
        if path.parent.name == "output":
            # A partial sync can leave an issuer archive without its seller file.
            dirs.add(path.parent)
        elif path.name == "seller.json":
            dirs.add(path.parent / "output")
    dirs.update(p.parent.parent for p in source.histories if p.parent.name == ".versions")
    return dirs


def _check_destination(source: Inventory, target: Path, folders: set[Path]) -> None:
    for path in [*source.hashes, *folders]:
        if _linked_path(source.root, path) or _linked_path(target, path):
            raise OSError("Linked archive data")
    for path, expected in source.hashes.items():
        dst = target / path
        if dst.exists() and dst.samefile(source.root / path):
            raise OSError("Shared archive file")
        if path.parent.name == "output" and has_alternate_invoice(dst):
            raise MoveError("issuer_move_conflict")
        if not dst.exists():
            continue
        if dst.is_file() and (validation_status.is_receipt(path) or expected == data_directory.file_hash(dst)):
            continue
        if path == Path("customers.json"):
            raise MoveError("data_dir_err_customer_conflict")
        if path.parent == Path("exports"):
            raise MoveError("data_dir_err_export_conflict")
        raise MoveError("issuer_move_conflict")


def _copy_missing(source: Inventory, target: Path) -> None:
    for path, expected in source.hashes.items():
        src, dst = source.root / path, target / path
        if not dst.exists() or validation_status.is_receipt(path):
            dst.parent.mkdir(parents=True, exist_ok=True)
            if validation_status.is_receipt(path):
                validation_status.copy_receipt(src, dst)
            else:
                copy_new_file(src, dst, expected)


def _verify_pair(source: Inventory, target: Inventory) -> tuple[dict[Path, FileStamp], dict[Path, FileStamp]]:
    sources = source.verified_files()
    targets = target.verified_files()
    if not source.unchanged(sources) or not target.unchanged(targets):
        raise OSError("Changed archive during verification")
    return sources, targets


@dataclass(frozen=True)
class VerifiedMove:
    """The copies passed verification. Activation must precede cleanup."""

    source: Inventory
    target: Inventory
    source_ids: DirectoryIds
    target_ids: DirectoryIds
    target_stamps: dict[Path, FileStamp]

    def recovery_marker(self) -> dict[str, str]:
        return {"source": str(self.source.root), "fingerprint": self.target.fingerprint()}

    def check_directories(self) -> None:
        if not _same_directories(self.source_ids) or not _same_directories(self.target_ids):
            raise OSError("Changed archive directories")

    def can_restore_source(self) -> bool:
        try:
            return self.source.unchanged(self.source.verified_files()) and _same_directories(self.source_ids)
        except OSError:
            return False

    def target_intact(self) -> bool:
        # Metadata alone cannot prove content on filesystems with coarse timestamps.
        try:
            return (self.target.unchanged(self.target_stamps, ignore_receipts=True)
                    and _same_directories(self.target_ids)
                    and all(data_directory.file_hash(self.target.root / p) == expected
                            for p, expected in self.target.hashes.items() if not validation_status.is_receipt(p)))
        except OSError:
            return False

    def cleanup(self) -> bool:
        """False means verification failed before removing any originals."""
        try:
            if self.source.root.samefile(self.target.root):
                return False
            self.check_directories()
            sources, targets = _verify_pair(self.source, self.target)
            if any(sources[p][:2] == targets[p][:2] for p in sources):
                return False
            self.check_directories()
        except OSError:
            return False

        # Once cleanup begins the source may be partial. Never switch back to it.
        try:
            for path, stamp in sources.items():
                if (_file_stamp(self.source.root, path) != stamp
                        or _file_stamp(self.target.root, path) != targets[path]
                        or data_directory.file_hash(self.target.root / path) != self.source.hashes[path]
                        or data_directory.file_hash(self.source.root / path) != self.source.hashes[path]):
                    return True
                (self.source.root / path).unlink()
            (self.source.root / "output").rmdir()  # Only removes a now-empty directory.
        except OSError:
            pass  # Keep remaining originals. The caller must recheck the target.
        return True


def prepare(old: Path, target: Path, *, check_editor: Callable[[Path], None]) -> VerifiedMove | None:
    """Under both locks, plan and verify the move without deleting any originals."""
    if not data_directory.stable_target(target):
        raise MoveError("data_dir_err_write")
    if data_directory.nested(old, target):
        raise MoveError("data_dir_err_nested")
    with tempfile.TemporaryFile(dir=target) as probe:
        probe.write(b"ok")
    if _same_move_root(old, target):
        return None

    seller = target / "seller.json"
    if seller.is_file() and not (target / "output").is_dir():
        if (old / "seller.json").is_file() and seller.samefile(old / "seller.json"):
            raise MoveError("data_dir_err_write")
        raise MoveError("issuer_move_conflict")
    existing_histories: set[Path] = set()
    existing = set(_files(target, history_dirs=existing_histories))
    source = Inventory.scan(old)
    # Pre-existing target-only files also become part of the active archive.
    extra = {p: data_directory.file_hash(target / p) for p in existing - source.hashes.keys()}
    destination = Inventory(target, source.hashes | extra, source.histories | existing_histories)
    archives = _archive_dirs(source)
    folders = archives | source.histories
    if any(p.parent == Path("exports") for p in source.hashes):
        folders.add(Path("exports"))
    _check_destination(source, target, folders)
    bundles = BundleCheck.inspect(old, target, archives, source.hashes.keys() | source.histories,
                                  existing | existing_histories)
    if bundles.conflicts():
        raise MoveError("issuer_move_conflict")

    # Hashes cannot identify empty archives. Track their parents too.
    for folder in folders:
        (target / folder).mkdir(parents=True, exist_ok=True)
    parents = {part for folder in folders for part in (*folder.parents, folder)}
    source_ids = _directory_ids(old / part for part in parents)
    target_ids = _directory_ids(target / part for part in parents | existing_histories)
    check_editor(old)
    if not set(source_ids.values()).isdisjoint(target_ids.values()):
        raise OSError("Shared archive directories")

    _copy_missing(source, target)
    if bundles.conflicts(after_copy=True):
        raise MoveError("issuer_move_conflict")
    _, stamps = _verify_pair(source, destination)
    return VerifiedMove(source, destination, source_ids, target_ids, stamps)
