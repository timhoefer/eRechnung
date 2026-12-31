"""Data folder settings, availability and read-only conflict diagnostics."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import stat
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import archive_guard
import invoice_design
import issuer_store
import upgrade_snapshot
import validation_status
from invoice_archive import DATA_LOCK_NAME, ArchiveError, data_lock, is_sync_conflict

logger = logging.getLogger(__name__)
SHARED_FILES = (Path("issuer_preferences.json"), Path("customers.json"), Path(invoice_design.FILE_NAME))


@dataclass
class ConfigState:
    """Track transient failures per settings path, independently of the active archive."""

    known: Path | None = None
    failed: Path | None = None
    active_file: Path | None = None
    pending_move: Path | None = None
    _marker: object = None

    def load(self, path: Path) -> dict | None:
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            if self.known != path:
                return {}  # Only on first use can missing settings mean defaults.
            self.failed = path
            return None
        except OSError:
            self.known = self.failed = path
            return None

        # Remember before reading: a sync client could remove the file now.
        self.known = path
        config = _read_config(path, mode)
        if config is None:
            self.failed = path
        # A successful read alone cannot clear a failure. The app must also
        # check the restored path against the archive of any open editors.
        return config

    def bound(self, path: Path, config: dict) -> None:
        self.active_file = path
        self.pending_move = path if "pending_move" in config else None
        self._marker = config.get("pending_move")
        self.failed = None

    def matches(self, path: Path, config: dict, base: Path, current: Path) -> bool:
        """Only compare the selection and transaction, not unrelated settings."""
        if self.active_file != path:
            return True  # No archive was opened from this settings file.
        # Windows Path equality ignores case even on a case-sensitive share.
        # A different spelling needs a fresh binding before further writes.
        return (str(configured_folder(base, config)) == str(current)
                and ("pending_move" in config) == (self.pending_move == path)
                and config.get("pending_move") == self._marker)


def _read_config(config_file: Path, mode: int) -> dict | None:
    if not stat.S_ISREG(mode):
        return None
    try:
        config = json.loads(config_file.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(config, dict):
        return None
    folder = config.get("data_dir", "")
    if not isinstance(folder, str) or "\x00" in folder or (folder and not folder.strip()):
        return None
    try:
        # Escaped, unpaired surrogates survive json.loads but cannot be rendered.
        folder.encode("utf-8")
    except UnicodeEncodeError:
        return None
    seen = config.get("seen_announcements", [])
    if not isinstance(seen, list) or not all(isinstance(item, str) for item in seen):
        return None
    return config


def configured_folder(base: Path, config: dict) -> Path:
    # Saved selections are literal, including any spaces. Resolve only the
    # default, so startup uses the same root as a verified move back to it.
    # A custom (possibly offline or relative) path must not be reinterpreted.
    raw = config.get("data_dir", "")
    return Path(raw) if raw else base.resolve()


def selected_folder(raw: str) -> Path:
    """Keep the picker's exact path. Only tolerate padding around pasted paths."""
    trimmed = raw.strip()
    path = Path(trimmed).expanduser()
    if raw == trimmed:
        return path
    # A picker returns an absolute path, never leading padding. Trimming a
    # trailing space could move data into an entirely different archive.
    if not raw[0].isspace() or not path.is_absolute():
        raise ValueError("Ambiguous data folder name")
    if raw != raw.rstrip():
        literal = Path(raw.lstrip()).expanduser()
        try:
            literal.lstat()
        except FileNotFoundError:
            pass
        else:
            if not literal.samefile(path):
                raise ValueError("Ambiguous data folder name")
    return path


def stable_target(target: Path) -> bool:
    # Reject ambiguous names and aliases introduced since the folder picker.
    return str(target) == str(target).strip() and str(target.resolve()) == str(target)


def is_ready(directory: Path) -> bool:
    # Do not resolve a legacy relative setting against a possibly different
    # working directory. Reconnect it explicitly using an absolute path.
    try:
        return (directory.is_absolute() and directory.is_dir()
                and (directory / "output").is_dir() and not (directory / "output").is_symlink()
                and not (directory / "output").is_junction()
                and os.access(directory, os.R_OK | os.W_OK | os.X_OK)
                and os.access(directory / "output", os.R_OK | os.W_OK | os.X_OK))
    except OSError:
        return False


def root_error(directory: Path) -> str:
    """A usable issuer directory is not necessarily a shared data root."""
    if not is_ready(directory):
        return "data_dir_unavailable"
    try:
        if issuer_store.is_issuer_subfolder(directory.resolve(strict=True)):
            return "data_dir_err_nested"
    except (OSError, RuntimeError):
        return "data_dir_unavailable"
    return ""


def needs_recovery(directory: Path) -> bool:
    """A stale reconnect form must not switch away from a usable or busy archive."""
    if root_error(directory):
        return True
    lock = directory / DATA_LOCK_NAME
    try:
        # lstat also catches dangling links. Never follow one or replace a bad lock.
        if not stat.S_ISREG(lock.lstat().st_mode):
            return True
        # Probe only read/write access. Acquiring the lock would mistake a
        # competing process for a permanent error on some platforms.
        with lock.open("r+b"):
            return False
    except PermissionError as exc:
        # Windows reports sharing and lock violations as permission errors.
        return getattr(exc, "winerror", None) not in (32, 33)
    except OSError:
        # Missing lock files are normal on first use. Transient errors are
        # no grounds for activating a different folder either.
        return False


def has_archive_data(base: Path, *extra_markers: Path) -> bool:
    """Check durable archive entries, including dangling links."""
    for marker in (*extra_markers, base / "seller.json", base / "issuers",
                   base / "exports", *(base / name for name in SHARED_FILES)):
        try:
            marker.lstat()
        except FileNotFoundError:
            continue
        return True
    return False


def initialize_default_archive(base: Path, config_file: Path) -> str | None:
    """Create output only on first use, including a source checkout with code in base."""
    # The process lock file persists across restarts. Older installations may
    # have only a profile or shared files and no lock or explicit folder setting.
    try:
        if (issuer_store.is_issuer_subfolder(base.resolve(strict=True))
                or has_archive_data(base, base / DATA_LOCK_NAME, config_file,
                                    base / archive_guard.INSTALLATION, base / upgrade_snapshot.BACKUP_DIR)):
            return None
        # mkdir is atomic across simultaneous first starts. Only leave the
        # persistent lock once it succeeds, so a failed mkdir can be retried.
        # This also marks an older output-only archive as already initialized.
        try:
            (base / "output").mkdir()
            fresh = issuer_store.issuer_scope(base)
        except FileExistsError:
            fresh = None
        with data_lock(base):
            pass
        return fresh
    except (ArchiveError, OSError, RuntimeError):
        # Leave the configured path bound so the normal recovery page is available.
        logger.warning("Cannot initialize the default archive", exc_info=True)
        return None


def nested(source: Path, destination: Path) -> bool:
    old, target = source.resolve(), destination.resolve()
    # Also reject profiles from other installations before creating even a lock file.
    return issuer_store.is_issuer_subfolder(target) or (old != target and any(
        target.is_relative_to((old / name).resolve())
        or old.is_relative_to((target / name).resolve())
        for name in ("issuers", "output", "exports")
    ))


def check_shared_paths(directory: Path) -> None:
    # Even files absent from the source become active when opening the target.
    if any((directory / name).is_symlink() for name in (Path("exports"), *SHARED_FILES)):
        raise OSError("Linked shared data")


def file_hash(path: Path) -> str:
    if path.is_symlink():
        raise OSError("Linked archive data")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _file_info(p: Path) -> dict:
    try:
        ts = datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
    except OSError:
        ts = "?"
    return {"path": str(p), "modified": ts}


def _leftovers(base: Path, root: Path) -> list[dict]:
    import filecmp

    out = []
    if root.resolve() != base.resolve():
        for name in ("seller.json", "customers.json", "issuer_preferences.json", invoice_design.FILE_NAME):
            s, r = base / name, root / name
            if s.is_file() and r.is_file():
                try:
                    same = filecmp.cmp(s, r, shallow=False)
                except OSError:
                    same = True
                if not same:
                    out.append(
                        {"type": "leftover", "name": name,
                         "a": _file_info(s), "b": _file_info(r)}
                    )
            elif s.is_file() and not r.is_file():
                out.append({"type": "orphan", "name": name, "a": _file_info(s)})

    return out


def _diagnostic_folders(parts: tuple[str, ...], folders: list[str]) -> list[str]:
    if not parts:
        return [name for name in folders if name in {"output", "issuers"}]
    if parts == ("issuers",):
        return [name for name in folders if re.fullmatch(r"[a-f0-9]{32}", name)]
    if ".versions" in parts:
        return folders
    child = ".versions" if parts[-1] == "output" else "output"
    return [child] if child in folders else []


def conflicts(base: Path, root: Path) -> list[dict]:
    """Report leftover, orphaned and sync copies without resolving anything."""
    out = _leftovers(base, root)

    # Diagnostics are best-effort. A damaged history must not hide another
    # issuer's settings or prevent other warnings.
    def unavailable(path: Path) -> None:
        out.append({"type": "unavailable", "name": path.name, "a": {"path": str(path)}})

    def on_error(error: OSError) -> None:
        unavailable(Path(error.filename) if error.filename else root)

    for parent, directories, filenames in os.walk(root, onerror=on_error, followlinks=False):
        directory = Path(parent)
        parts = directory.relative_to(root).parts
        directories[:] = _diagnostic_folders(parts, directories)
        for name in directories.copy():
            path = directory / name
            if path.is_symlink():
                directories.remove(name)
                unavailable(path)
        for name in filenames:
            path = directory / name
            if path.is_symlink():
                if name in {"output", ".versions"} or ".versions" in parts:
                    unavailable(path)
            elif not validation_status.is_receipt(path) and is_sync_conflict(path):
                out.append({"type": "sync", "name": name, "a": _file_info(path)})
    return out
