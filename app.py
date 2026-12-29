"""Lokale Web-App zur Erstellung von ZUGFeRD-E-Rechnungen."""
from __future__ import annotations

import codecs
import hashlib
import json
import logging
import os
import re
import secrets
import stat
import sys
import tempfile
import threading
import time
import unicodedata
from collections import Counter, OrderedDict
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlparse

from flask import (
    Flask,
    Response,
    abort,
    flash,
    g,
    has_request_context,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from itsdangerous import BadSignature, URLSafeTimedSerializer

import designer_preview
import document_validation
import invoice_design
import invoice_documents
import invoice_revisions
import issuer_store
import validation_status
from change_confirmation import Confirmations
from countries import BUYER_STATES, COUNTRIES
from desktop_platform import can_browse_folder
from i18n import LANGUAGES, get_ui_lang, localize_rule
from i18n import t as translate
from invoice_archive import (
    ArchiveError,
    archive_created_at,
    archive_documents,
    archive_invoice,
    archive_row_revision,
    archived_number_files,
    belongs_to_issuer,
    copy_new_file,
    correction_snapshot,
    data_lock,
    delete_archive_bundle,
    has_alternate_invoice,
    invoice_stems,
    is_sync_conflict,
    legacy_document_number,
    lower_suffix_alias,
    matches_issuer_identity,
    number_from_stem,
    pending_invoice_number,
    publish_csv,
    recover_archive,
    recover_interrupted_deletion,
    with_history_numbers,
)
from invoice_core import (
    UNITS,
    BankSelectionError,
    account_key,
    datefmt_filter,
    money_filter,
    price_filter,
    qtyfmt_filter,
    render_invoice_preview,
    select_account,
    suggest_invoice_number,
    xrechnung_missing,
)
from invoice_core import safe_name as safe_name
from invoice_core import seller_accounts as seller_accounts
from invoice_identity import REFERENCE_TYPES, InvoiceIdentity, read_invoice_identity
from invoice_journal import (
    JournalConflict,
    csv_source,
    verify_csv_inventory,
    verify_csv_snapshots,
    verify_csv_source,
)
from invoice_journal import (
    journal_record as _journal_record,
)
from invoice_validation import (
    PROFILES,
    ValidatedInputs,
    parse_items,
    read_invoice_header,
    validate_invoice_inputs,
)
from issuer_store import SELLER_FIELDS, valid_seller
from issuer_store import seller_revision as seller_revision
from seller_legal import LEGAL_FIELDS
from version import __version__ as APP_VERSION
from whats_new import ANNOUNCEMENT
from zugferd import (
    TAX_TREATMENTS,
    _dec,
    build_pdf,
    build_xml,
    compute_totals,
    extract_xml_from_pdf,
    loc,
    payment_amounts,
    render_html_pdf,
    validation_ruleset,
)

logger = logging.getLogger("erechnung")

# Als gebündelte .app (PyInstaller) liegen Code/Ressourcen schreibgeschützt im
# Bundle (sys._MEIPASS), Nutzerdaten gehören nach ~/Library/Application Support.
# Im normalen Quell-Start (run.sh / start.command) bleibt alles wie gehabt.
FROZEN = getattr(sys, "frozen", False)
if FROZEN:
    RESOURCE_BASE = Path(sys._MEIPASS)  # type: ignore[attr-defined]  # nur im Bundle
    from desktop_platform import frozen_data_dir
    BASE = frozen_data_dir(sys.platform, Path.home(), os.environ)
else:
    RESOURCE_BASE = Path(__file__).parent
    BASE = Path(__file__).parent


TEST_MODE = os.environ.get("ERECHNUNG_TEST_MODE") == "1"
if TEST_MODE or "--selftest" in sys.argv or "--gui-selftest" in sys.argv:
    # Fontconfig may still memory-map a cache file during Windows interpreter
    # shutdown. Remove what is possible without an atexit traceback.
    _SELFTEST_DIR = tempfile.TemporaryDirectory(
        prefix="erechnung-selftest-", ignore_cleanup_errors=(sys.platform == "win32"))
    BASE = Path(_SELFTEST_DIR.name)
BASE.mkdir(parents=True, exist_ok=True)


def _patch_cffi_dlopen() -> None:
    """WeasyPrint lädt native Libs per Leaf-Name, z. B. cffi.dlopen('libpango-1.0.dylib').
    dlopen durchsucht das App-Bundle aber nicht. Wir mappen darum jeden gesuchten
    Namen, der als Datei im Bundle existiert, auf seinen absoluten Pfad.

    Bewusst OHNE DYLD_*-Variablen gelöst – die werden unter macOS Hardened Runtime
    (für die spätere Notarisierung nötig) ignoriert. Läuft vor dem ersten Import
    von WeasyPrint, da dieser erst in build_pdf() erfolgt."""
    import os as _os

    import cffi

    libdir = Path(sys._MEIPASS)  # type: ignore[attr-defined]
    _dbg = _os.environ.get("ERECHNUNG_DEBUG")

    # WeasyPrint probiert je Lib mehrere Namensvarianten der Reihe nach und nimmt
    # den ersten Treffer. Damit schon der ERSTE Versuch ins Bundle zeigt (und nicht
    # zufällig ein systemweit installiertes Homebrew-Pango erwischt), mappen wir
    # alle Varianten explizit auf die gebündelte Datei.
    _ALIASES = {
        "libgobject-2.0.0.dylib": ("libgobject-2.0-0", "gobject-2.0-0", "gobject-2.0"),
        "libpango-1.0.dylib": ("libpango-1.0-0", "pango-1.0-0", "pango-1.0"),
        "libharfbuzz.0.dylib": ("libharfbuzz-0", "harfbuzz", "harfbuzz-0.0"),
        "libharfbuzz-subset.0.dylib": ("libharfbuzz-subset-0", "harfbuzz-subset", "harfbuzz-subset-0.0"),
        "libfontconfig.1.dylib": ("libfontconfig-1", "fontconfig-1", "fontconfig"),
        "libpangoft2-1.0.dylib": ("libpangoft2-1.0-0", "pangoft2-1.0-0", "pangoft2-1.0"),
    }
    _name_map = {}
    for _file, _variants in _ALIASES.items():
        if (libdir / _file).exists():
            for _v in _variants:
                _name_map[_v] = str(libdir / _file)

    _orig = cffi.FFI.dlopen

    def _dlopen(self, name=None, *args, **kwargs):
        if name:
            if name in _name_map:
                name = _name_map[name]
            else:
                cand = libdir / Path(name).name
                if cand.exists():
                    name = str(cand)
            if _dbg:
                print(f"[patch] dlopen -> {name}", file=sys.stderr)
        return _orig(self, name, *args, **kwargs)

    cffi.FFI.dlopen = _dlopen


if FROZEN and sys.platform == "darwin":
    _patch_cffi_dlopen()
elif FROZEN and sys.platform == "win32":
    from desktop_platform import configure_windows_runtime
    configure_windows_runtime(RESOURCE_BASE, BASE)

CONFIG_FILE = BASE / "config.json"  # Datenordner und lokal gelesene Feature-Hinweise
_SHARED_FILES = (Path("issuer_preferences.json"), Path("customers.json"), Path(invoice_design.FILE_NAME))
_known_config: Path | None = None
_failed_config: Path | None = None


def _load_app_config() -> dict | None:
    global _failed_config
    config = _read_app_config()
    if config is None:
        _failed_config = CONFIG_FILE
    return config


def _read_app_config() -> dict | None:
    """Only a genuinely absent first-run file permits an empty configuration."""
    global _known_config
    try:
        mode = CONFIG_FILE.lstat().st_mode
    except FileNotFoundError:
        return None if _known_config == CONFIG_FILE else {}
    except OSError:
        _known_config = CONFIG_FILE
        return None

    # A missing file after this point can be a transient sync or read failure.
    _known_config = CONFIG_FILE
    if not stat.S_ISREG(mode):
        return None
    try:
        config = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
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


def _save_app_config(config: dict) -> bool:
    global _known_config
    try:
        _write_json(CONFIG_FILE, config)
    except (OSError, ValueError, RecursionError):
        logger.warning("Could not save app configuration", exc_info=True)
        return False
    _known_config = CONFIG_FILE
    return True


def _resolve_data_dir() -> Path | None:
    """Keep the selected archive even while its volume is disconnected."""
    if TEST_MODE:
        return BASE
    config = _load_app_config()
    return _configured_folder(config) if config is not None else None


def _configured_folder(config: dict) -> Path:
    raw = config.get("data_dir", "").strip()
    return Path(raw) if raw else BASE


def _data_dir_ready(directory: Path) -> bool:
    # Do not resolve a legacy relative setting against a possibly different
    # working directory. Reconnect it explicitly using an absolute path.
    try:
        return (directory.is_absolute() and directory.is_dir()
                and (directory / "output").is_dir() and not (directory / "output").is_symlink()
                and os.access(directory, os.R_OK | os.W_OK | os.X_OK)
                and os.access(directory / "output", os.R_OK | os.W_OK | os.X_OK))
    except OSError:
        return False


def _data_root_error(directory: Path) -> str:
    """A usable issuer directory is not necessarily a shared data root."""
    if not _data_dir_ready(directory):
        return "data_dir_unavailable"
    try:
        if issuer_store.is_issuer_subfolder(directory.resolve(strict=True)):
            return "data_dir_err_nested"
    except (OSError, RuntimeError):
        return "data_dir_unavailable"
    return ""


def _linked_move_path(directory: Path, relative: Path) -> bool:
    for part in (*reversed(relative.parents), relative):
        path = directory / part
        if path.is_symlink() or path.is_junction():
            return True
    return False


def _move_directory_ids(paths: Iterable[Path]) -> dict[Path, tuple[int, int]]:
    """Include empty archives and every parent under the data root in a move."""
    identities = {}
    for path in paths:
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode) or path.is_junction():
            raise OSError("Invalid archive directory")
        identities[path] = info.st_dev, info.st_ino
    return identities


def _same_move_directories(expected: dict[Path, tuple[int, int]]) -> bool:
    try:
        return _move_directory_ids(expected) == expected
    except OSError:
        return False


def _move_snapshot(directory: Path, relative: Path) -> tuple[int, int, int, int]:
    if _linked_move_path(directory, relative):
        raise OSError("Linked archive data")
    info = (directory / relative).lstat()
    if not stat.S_ISREG(info.st_mode):
        raise OSError("Not a regular archive file")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _verified_move_files(directory: Path, hashes: dict[Path, str]) -> dict[Path, tuple[int, int, int, int]]:
    if _data_root_error(directory) or set(_move_files(directory)) != hashes.keys():
        raise OSError("Changed archive inventory")
    snapshots = {}
    for relative, expected in hashes.items():
        snapshots[relative] = _move_snapshot(directory, relative)
        if _file_hash(directory / relative) != expected:
            raise OSError("Changed archive file")
    return snapshots


def _same_move_files(directory: Path, snapshots: dict[Path, tuple[int, int, int, int]], *,
                     ignore_receipts: bool = False, histories: set[Path] | None = None) -> bool:
    """Recheck the verified inventory without reading all invoice contents again."""
    try:
        actual: set[Path] = set()
        paths = set(_move_files(directory, history_dirs=actual))
        if histories is not None and histories != actual:
            return False
        if ignore_receipts:
            paths = {p for p in paths if not validation_status.is_receipt(p)}
            snapshots = {p: stamp for p, stamp in snapshots.items() if not validation_status.is_receipt(p)}
        return paths == snapshots.keys() and all(
            _move_snapshot(directory, p) == stamp for p, stamp in snapshots.items()
        )
    except OSError:
        return False


def _drop_identical(src_dir: Path, ref_dir: Path, hashes: dict[Path, str], *,
                    target_hashes: dict[Path, str] | None = None,
                    source_histories: set[Path] | None = None, target_histories: set[Path] | None = None,
                    directories: dict[Path, tuple[int, int]] | None = None) -> bool:
    """False means activation failed verification and no originals were removed."""
    try:
        # A sync client can replace a file or a whole directory during activation.
        # Check both complete inventories before removing even the first original.
        if src_dir.samefile(ref_dir) or (directories is not None and not _same_move_directories(directories)):
            return False
        sources = _verified_move_files(src_dir, hashes)
        targets = _verified_move_files(ref_dir, hashes if target_hashes is None else target_hashes)
        if any(sources[p][:2] == targets[p][:2] for p in sources):
            return False
        if (not _same_move_files(src_dir, sources, histories=source_histories)
                or not _same_move_files(ref_dir, targets, histories=target_histories)):
            return False
        if directories is not None and not _same_move_directories(directories):
            return False
    except OSError:
        return False

    # Once cleanup begins the source may be partial. Never switch back to it.
    try:
        for relative, source in sources.items():
            if (_move_snapshot(src_dir, relative) != source
                    or _move_snapshot(ref_dir, relative) != targets[relative]):
                return True
            (src_dir / relative).unlink()
        (src_dir / "output").rmdir()  # Only removes a now-empty directory.
    except OSError:
        pass  # Leave remaining originals in place. The caller must recheck the target.
    return True


def _issuer_data_files(directory: Path, *, history_dirs: set[Path] | None = None) -> list[Path]:
    """Files of all issuers, including the legacy root; never follow symlinks."""
    def fail_scan(error: OSError) -> None:
        raise error

    profiles = [directory]
    root = directory / "issuers"
    if root.is_dir() and not root.is_symlink():
        profiles.extend(p for p in root.iterdir()
                        if re.fullmatch(r"[a-f0-9]{32}", p.name) and p.is_dir() and not p.is_symlink())
    files: list[Path] = []
    for profile in profiles:
        paths = [profile / "seller.json"]
        out = profile / "output"
        if profile != directory and paths[0].is_file() and (out.is_symlink() or not out.is_dir()):
            raise OSError("Missing issuer archive")
        if out.is_dir() and not out.is_symlink():
            if (out / ".archive-pending").exists():
                raise OSError("Unfinished archive transaction")
            paths.extend(out.iterdir())
            history = out / ".versions"
            if history.is_symlink() or history.is_junction():
                raise OSError("Linked invoice history")
            if history.is_dir():
                for parent, directories, filenames in os.walk(history, onerror=fail_scan, followlinks=False):
                    children = [Path(parent) / name for name in [*directories, *filenames]]
                    if any(p.is_symlink() or p.is_junction() for p in children):
                        raise OSError("Linked invoice history")
                    if history_dirs is not None:
                        folder = Path(parent)
                        if folder == history:
                            history_dirs.update((folder / name).relative_to(directory) for name in directories
                                                if number_from_stem(name))
                        elif folder.parent == history and number_from_stem(folder.name):
                            # A sync can create the version ID before any of its files.
                            history_dirs.update((folder / name).relative_to(directory) for name in directories)
                    paths.extend(Path(parent) / name for name in filenames)
        files.extend(p.relative_to(directory) for p in paths if p.is_file() and not p.is_symlink())
    return files


def _shared_export_files(directory: Path) -> list[Path]:
    """Shared CSV exports belong to the data folder, independently of any issuer."""
    exports = directory / "exports"
    if not exports.is_dir() or exports.is_symlink():
        return []
    return [p.relative_to(directory) for p in exports.iterdir()
            if p.suffix.lower() == ".csv" and p.is_file() and not p.is_symlink()]


# Leave the paths unbound until startup (or a retry) identifies the archive.
DATA_DIR: Path
SELLER_FILE: Path
CUSTOMERS_FILE: Path
OUTPUT_DIR: Path
_pending_move: Path | None = None  # Config whose interrupted move requires explicit reconnection.


def _bind_data_dir(directory: Path) -> None:
    global DATA_DIR, SELLER_FILE, CUSTOMERS_FILE, OUTPUT_DIR, _failed_config
    DATA_DIR = directory
    SELLER_FILE = directory / "seller.json"
    CUSTOMERS_FILE = directory / "customers.json"
    OUTPUT_DIR = directory / "output"
    _failed_config = None


def _initialize_default_archive() -> None:
    """Create output only on first use, including a source checkout with code in BASE."""
    # The process lock file persists across restarts. Older installations may
    # have only a profile or shared files and no lock or explicit folder setting.
    markers = (BASE / ".erechnung.lock", CONFIG_FILE, BASE / "seller.json",
               BASE / "issuers", BASE / "exports", *(BASE / name for name in _SHARED_FILES))
    try:
        if issuer_store.is_issuer_subfolder(BASE.resolve(strict=True)):
            return
        for marker in markers:
            try:
                marker.lstat()  # A dangling link is not evidence of a fresh install.
            except FileNotFoundError:
                continue
            return
        # mkdir is atomic across simultaneous first starts. Only leave the
        # persistent lock once it succeeds, so a failed mkdir can be retried.
        # This also marks an older output-only archive as already initialized.
        (BASE / "output").mkdir(exist_ok=True)
        with data_lock(BASE):
            pass
    except (ArchiveError, OSError, RuntimeError):
        # Leave the configured path bound so the normal recovery page is available.
        logger.warning("Cannot initialize the default archive", exc_info=True)


def _open_configured_archive() -> bool:
    global _pending_move
    config = {} if TEST_MODE else _load_app_config()
    if config is None:
        return False
    directory = _configured_folder(config)
    _pending_move = CONFIG_FILE if "pending_move" in config else None
    if directory == BASE and _pending_move is None:
        _initialize_default_archive()
    _bind_data_dir(directory)
    return True


_archive_initialized = _open_configured_archive()


def _nested_data_root(source: Path, destination: Path) -> bool:
    old, target = source.resolve(), destination.resolve()
    # Also reject profiles from other installations before creating even a lock file.
    return issuer_store.is_issuer_subfolder(target) or (old != target and any(
        target.is_relative_to((old / name).resolve())
        or old.is_relative_to((target / name).resolve())
        for name in ("issuers", "output", "exports")
    ))


def set_data_dir(raw: str):
    try:
        target = BASE if not (raw or "").strip() else Path(raw.strip()).expanduser().resolve()
        if TEST_MODE and target != BASE.resolve():
            return False, "test_data_dir_locked"
        if not _archive_initialized or _load_app_config() is None:
            return False, "config_unreadable"
        if error := _data_root_error(DATA_DIR):
            return False, error
        if _nested_data_root(DATA_DIR, target):
            return False, "data_dir_err_nested"
        target.mkdir(parents=True, exist_ok=True)
        # Keep profiles in place while another process finalizes an invoice.
        # Nonblocking target acquisition also avoids opposing moves deadlocking.
        with DATA_LOCK, data_lock(DATA_DIR), data_lock(target, blocking=False):
            if _pending_move == CONFIG_FILE:
                return False, "data_dir_move_incomplete"
            for profile in issuer_store.issuer_profiles(DATA_DIR):
                directory = issuer_store.issuer_directory(DATA_DIR, profile["id"])
                recover_archive(directory / "output", directory / "seller.json")
            if target.resolve() != DATA_DIR.resolve():
                for profile in issuer_store.issuer_profiles(target):
                    directory = issuer_store.issuer_directory(target, profile["id"])
                    if (directory / "output" / ".archive-pending").exists():
                        return False, "data_dir_err_write"
            return _set_data_dir(str(target))
    except ArchiveError as exc:
        if exc.code == "invalid_archive" and exc.filename:
            if has_request_context():
                g.invalid_archive_file = exc.filename
            return False, "data_dir_err_archive"
        return False, "data_dir_err_write"
    except (OSError, ValueError, RuntimeError):
        return False, "data_dir_err_write"


def _check_shared_paths(directory: Path) -> None:
    # Even files absent from the source become active when opening the target.
    if any((directory / name).is_symlink() for name in (Path("exports"), *_SHARED_FILES)):
        raise OSError("Linked shared data")


def _move_files(directory: Path, *, history_dirs: set[Path] | None = None) -> list[Path]:
    _check_shared_paths(directory)
    return [*_issuer_data_files(directory, history_dirs=history_dirs), *_shared_export_files(directory),
            *(path for path in _SHARED_FILES if (directory / path).is_file())]


def _file_hash(path: Path) -> str:
    if path.is_symlink():
        raise OSError("Linked archive data")
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _move_fingerprint(hashes: dict[Path, str], history_dirs: set[Path]) -> str:
    # Pending validation results may evict disposable receipts during a move.
    files = sorted((p.as_posix(), value) for p, value in hashes.items() if not validation_status.is_receipt(p))
    # File paths already cover populated histories. Keep their fingerprints
    # compatible with interrupted moves from earlier releases.
    populated = {parent for p in hashes for parent in p.parents if parent in history_dirs}
    files.extend((p.as_posix() + "/", "") for p in sorted(history_dirs - populated))
    return hashlib.sha256(json.dumps(files).encode()).hexdigest()


def _may_reconnect_after_move(target: Path) -> bool:
    config = _load_app_config()
    pending = config.get("pending_move") if config else None
    if not isinstance(pending, dict) or not isinstance(pending.get("source"), str):
        return False
    # The user may explicitly choose another backup. Neither participant in
    # the interrupted move can be reopened while its inventory is incomplete.
    if target not in {DATA_DIR.resolve(), Path(pending["source"]).resolve()}:
        return True
    history_dirs: set[Path] = set()
    hashes = {p: _file_hash(target / p) for p in _move_files(target, history_dirs=history_dirs)}
    return _move_fingerprint(hashes, history_dirs) == pending.get("fingerprint")


def _invoice_number_stems(directory: Path) -> dict[str, set[str]]:
    if directory.is_symlink():
        raise OSError("Linked archive")
    # A partial copy without its sidecar can still be the same document.
    # File contents are verified separately.
    return {number: {Path(name).stem for name in names}
            for number, names in archived_number_files(directory, strict=True).items()}


def _move_number_conflict(source: dict[str, set[str]], target: dict[str, set[str]],
                          *, before: dict[str, set[str]] | None = None) -> bool:
    """A duplicate is safe only if all its owners already coexisted in one archive."""
    if before is None:
        before = target
    for number, target_stems in target.items():
        original = source.get(number, set())
        combined = original | target_stems
        if len(combined) > 1 and not (combined <= original or combined <= before.get(number, set())):
            return True
    return False


def _move_history_paths(*inventories: dict[Path, dict[str, set[str]]]) -> dict[Path, set[Path]]:
    """Use each issuer's actual invoice numbers, including lossy and legacy filenames."""
    reservations: dict[Path, set[Path]] = {}
    for inventory in inventories:
        for directory, by_number in inventory.items():
            for number, stems in by_number.items():
                paths = {directory / ".versions" / name for name in invoice_stems(number)}
                for stem in stems:
                    reservations.setdefault(directory / stem, set()).update(paths)
    return reservations


def _move_stem_alias_conflict(target: Path, source: set[Path], existing: set[Path]) -> bool:
    """Reject distinct document stems that resolve to one bundle on the destination volume."""
    incoming: dict[tuple[Path, str], set[str]] = {}

    def stems(paths: set[Path]) -> Iterable[tuple[tuple[Path, str], str, Path]]:
        for path in paths:
            if path.parent.name == "output" and path.suffix.lower() in {".pdf", ".json", ".xml"}:
                directory, name = path.parent, path.stem
            elif path.parent.name == ".versions":
                directory, name = path.parent.parent, path.name
            else:
                continue
            yield (directory, unicodedata.normalize("NFC", name).casefold()), name, path

    for key, name, _ in stems(source):
        incoming.setdefault(key, set()).add(name)
    # Inspect the actual target rather than guessing case sensitivity from
    # the OS. A second check after copying also covers two incoming aliases.
    for inventory in (existing, source):
        for key, name, path in stems(inventory):
            for other in incoming.get(key, ()):
                if name == other:
                    continue
                sibling = path.with_name(other + path.name[len(name):])
                try:
                    if (target / path).samefile(target / sibling):
                        return True
                except FileNotFoundError:
                    continue
    return False


def _move_bundle_conflict(old: Path, target: Path, source: set[Path], existing: set[Path],
                          reservations: dict[Path, set[Path]]) -> bool:
    """Do not combine unrelated documents just because their stems match."""
    if _move_stem_alias_conflict(target, source, existing):
        return True
    groups: dict[Path, set[Path]] = {}
    histories: dict[Path, set[Path]] = {}
    for path in source | existing:
        if ".versions" in path.parts[:-1]:
            index = path.parts.index(".versions")
            history = Path(*path.parts[:index + 2])
            histories.setdefault(history, set()).add(path)
        elif path.parent.name == "output" and path.suffix.lower() in {".pdf", ".json", ".xml"}:
            groups.setdefault(path.with_suffix(""), set()).add(path)
    # Without an active receipt there is no evidence linking two different
    # histories. Moving a complete copy or a subset of it is still safe.
    active_histories = {p for stem in groups for p in reservations.get(stem, ())}
    for path, entries in histories.items():
        if path not in active_histories and not (entries <= source or entries <= existing):
            return True
    for stem, parts in groups.items():
        # Empty history directories reserve a number too, even though no
        # corresponding files appear in the move inventory.
        paths = reservations.get(stem, set())
        at_source = {p for p in paths if (old / p).exists()}
        at_target = {p for p in paths if (target / p).exists()}
        bundle = parts.union(*(histories.get(p, set()) for p in paths))
        # A failed move can leave identical active files beside a conflicting
        # history in the target. Their presence cannot authorize a retry.
        if bundle <= source and at_target <= at_source:
            continue
        if bundle <= existing and not at_source and (not at_target or parts.isdisjoint(source)):
            continue
        # Only a verified receipt can establish that separate parts belong together.
        metadata = [p for p in parts if p.suffix.lower() == ".json"]
        if len(metadata) != 1:
            return True
        sidecar = metadata[0]
        documents = parts - {sidecar}
        issuer = sidecar.parts[1] if sidecar.parts[0] == "issuers" else "default"
        try:
            path = (old if sidecar in source else target) / sidecar
            if path.is_symlink():
                return True
            data = json.loads(path.read_bytes())
            if not isinstance(data, dict):
                return True
            # Receipts use lowercase extensions. A differently spelled name
            # must resolve to the same file, including after a cross-volume copy.
            actual: dict[str, Path] = {}
            for document in documents:
                path = (old if document in source else target) / document
                alias = lower_suffix_alias(path)
                if alias is None or alias.name in actual:
                    return True
                dst = target / document
                if (alias.name != path.name and document in source and dst.exists()
                        and lower_suffix_alias(dst) is None):
                    return True
                actual[alias.name] = path
            if not actual:
                return True
            document_name = next(iter(actual))
            expected = invoice_revisions.receipt_hashes(data, document_name, issuer)
            if any(expected.get(name) != _file_hash(path) for name, path in actual.items()):
                return True
            outputs = [root / stem.parent for root, reserved in ((old, at_source), (target, at_target))
                       if reserved]
            if outputs:
                invoice_revisions.check_merged_history(outputs, document_name, data, issuer)
        except (ArchiveError, FileNotFoundError, ValueError, TypeError):
            return True
    return False


def _set_data_dir(raw: str):
    """Datenordner umstellen: prüfen, vorhandene Daten in den neuen Ordner
    verschieben (ohne zu überschreiben; Original erst nach verifizierter
    Kopie entfernt), Pfad speichern, globale Pfade aktualisieren. -> (ok, key)."""
    global _failed_config
    raw = (raw or "").strip()
    target = BASE if not raw else Path(raw).expanduser().resolve()
    if TEST_MODE and target.resolve() != BASE.resolve():
        return False, "test_data_dir_locked"
    old = DATA_DIR
    # Recheck under the lock before the write probe or any copy.
    if _nested_data_root(old, target):
        return False, "data_dir_err_nested"
    try:
        # Never overwrite a pre-existing file just to check directory access.
        with tempfile.TemporaryFile(dir=target) as probe:
            probe.write(b"ok")
    except OSError:
        return False, "data_dir_err_write"

    moving = target.resolve() != old.resolve()
    if moving:
        # Reject partial merges of the same profile before moving anything.
        # A conflicting copy needs a deliberate choice, not an automatic overwrite.
        try:
            source_histories: set[Path] = set()
            existing_histories: set[Path] = set()
            existing_target = set(_move_files(target, history_dirs=existing_histories))
            files = _move_files(old, history_dirs=source_histories)
            target_histories = source_histories | existing_histories
            hashes = {p: _file_hash(old / p) for p in files}
            # Pre-existing target-only files also become part of the active archive.
            target_hashes = hashes | {p: _file_hash(target / p) for p in existing_target - hashes.keys()}
            exports = {p for p in files if p.parent == Path("exports")}
            archive_dirs = {Path("output"), *(p.parent / "output" for p in files
                                             if p.name == "seller.json" and p.parent.name != "output")}
            # A partial sync can leave an issuer archive without its seller file.
            archive_dirs.update(p.parent for p in files if p.parent.name == "output")
            archive_dirs.update(p.parent.parent for p in source_histories if p.parent.name == ".versions")
            destination_dirs = archive_dirs | source_histories | ({Path("exports")} if exports else set())
            # Check parents too: a target folder must not redirect a copy elsewhere.
            for relative in [*files, *destination_dirs]:
                if _linked_move_path(old, relative) or _linked_move_path(target, relative):
                    return False, "data_dir_err_write"
            for relative in files:
                dst = target / relative
                if dst.exists() and dst.samefile(old / relative):
                    return False, "data_dir_err_write"
                if relative.parent.name == "output" and has_alternate_invoice(dst):
                    return False, "issuer_move_conflict"
                if dst.exists() and (
                    not dst.is_file() or (not validation_status.is_receipt(relative)
                                         and hashes[relative] != _file_hash(dst))
                ):
                    if relative == Path("customers.json"):
                        return False, "data_dir_err_customer_conflict"
                    return False, "data_dir_err_export_conflict" if relative in exports else "issuer_move_conflict"
            source_numbers = {d: _invoice_number_stems(old / d) for d in archive_dirs}
            target_dirs = archive_dirs | {p.parent for p in existing_target if p.parent.name == "output"}
            target_numbers = {d: _invoice_number_stems(target / d) for d in target_dirs}
            if any(_move_number_conflict(numbers, target_numbers[d]) for d, numbers in source_numbers.items()):
                return False, "issuer_move_conflict"
            reservations = _move_history_paths(source_numbers, target_numbers)
            source_inventory = set(files) | source_histories
            target_inventory = existing_target | existing_histories
            if _move_bundle_conflict(old, target, source_inventory, target_inventory, reservations):
                return False, "issuer_move_conflict"
            # Only start copying after every shared and per-issuer file passed.
            for relative in destination_dirs:
                (target / relative).mkdir(parents=True, exist_ok=True)
            # File hashes cannot identify an empty output directory. Capture
            # the directory trees before copying, including profile parents.
            folders = {part for d in destination_dirs for part in (*d.parents, d)}
            source_ids = _move_directory_ids(old / part for part in folders)
            target_ids = _move_directory_ids(target / part for part in folders | existing_histories)
            # The editor's archive may have been replaced between validating
            # the request and taking the source snapshot, even at the same path.
            if has_request_context() and "write_scope" in g:
                if (issuer_store.issuer_scope(old) != g.write_scope
                        or ("output_scope" in request.form and request.form["output_scope"] != _profile_output_scope())):
                    return False, "data_dir_changed"
            if not set(source_ids.values()).isdisjoint(target_ids.values()):
                return False, "data_dir_err_write"
            for relative in files:
                src, dst = old / relative, target / relative
                if not dst.exists() or validation_status.is_receipt(relative):
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    if validation_status.is_receipt(relative):
                        validation_status.copy_receipt(src, dst)
                    else:
                        copy_new_file(src, dst, hashes[relative])
            # A sync client can add a revision or change either tree during
            # the copy. Only switch after a complete, verified second scan.
            if any(_move_number_conflict(source_numbers.get(d, {}), _invoice_number_stems(target / d),
                                         before=numbers) for d, numbers in target_numbers.items()):
                return False, "issuer_move_conflict"
            if _move_bundle_conflict(old, target, source_inventory, target_inventory, reservations):
                return False, "issuer_move_conflict"
            source_snapshot = _verified_move_files(old, hashes)
            target_snapshot = _verified_move_files(target, target_hashes)
            if (not _same_move_files(old, source_snapshot, histories=source_histories)
                    or not _same_move_files(target, target_snapshot, histories=target_histories)):
                return False, "data_dir_err_write"
            if has_request_context():
                # Only this verified destination can receive the open draft.
                profile = issuer_store.issuer_directory(target, current_issuer())
                g.moved_scopes = issuer_store.issuer_scope(target), issuer_store.issuer_scope(profile)
            if not _same_move_directories(source_ids) or not _same_move_directories(target_ids):
                return False, "data_dir_err_write"
        except OSError:
            return False, "data_dir_err_write"

    if not _data_dir_ready(target):
        return False, "data_dir_err_write"
    # Persist the selected path and its recovery marker atomically before
    # deleting any original. Never expose a partial target after restart.
    pending = {"source": str(old), "fingerprint": _move_fingerprint(target_hashes, target_histories)} if moving else None
    if not _activate_data_dir(target, pending_move=pending):
        return False, "data_dir_err_save"
    # Verschieben abschließen: identische Originale im alten Ordner entfernen.
    if moving:
        if (_resolve_data_dir() != target
                or not _drop_identical(old, target, hashes, target_hashes=target_hashes,
                                       source_histories=source_histories, target_histories=target_histories,
                                       directories=source_ids | target_ids)):
            # Roll back only to a complete source, and never overwrite a third
            # party's choice of a different archive.
            try:
                restored = _verified_move_files(old, hashes)
                if (_same_move_files(old, restored, histories=source_histories)
                        and _same_move_directories(source_ids) and _resolve_data_dir() == target
                        and _remember_data_dir(old) and _resolve_data_dir() == old):
                    return False, "data_dir_err_write"
            except OSError:
                pass
            # Block requests against the rejected target if saving failed.
            _bind_data_dir(old)
            _failed_config = CONFIG_FILE
            return False, "data_dir_err_save"
        validation_status.relocate_unsaved(old, target)
        # A partial source is no longer a safe fallback. Keep the durable
        # recovery marker until all non-cache files and directories still
        # match the verified target, including already cleaned-up members.
        if (not _same_move_files(target, target_snapshot, ignore_receipts=True, histories=target_histories)
                or not _same_move_directories(target_ids)
                or _resolve_data_dir() != target or not _remember_data_dir(target)):
            return False, "data_dir_move_incomplete"
    if has_request_context():
        # Rebind paths only. The request belongs to the source directory and
        # must not be interpreted again as a write against the destination.
        _bind_issuer_paths(current_issuer())
    return True, "data_dir_ok"


def _activate_data_dir(target: Path, *, pending_move: dict | None = None) -> bool:
    # Recheck after the copy and cover explicit reconnection without a move.
    _check_shared_paths(target)
    return _remember_data_dir(target, pending_move=pending_move)


def _remember_data_dir(target: Path, *, pending_move: dict | None = None) -> bool:
    global _pending_move
    cfg = _load_app_config()
    if cfg is None or _data_root_error(target):
        return False
    cfg["data_dir"] = "" if target.resolve() == BASE.resolve() else str(target)
    if pending_move is None:
        cfg.pop("pending_move", None)
    else:
        cfg["pending_move"] = pending_move
    if not _save_app_config(cfg):
        return False

    _pending_move = CONFIG_FILE if pending_move is not None else None
    _bind_data_dir(target)
    with _summary_lock:
        _summary_cache.clear()
    return True


def _file_info(p: Path) -> dict:
    try:
        ts = datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
    except OSError:
        ts = "?"
    return {"path": str(p), "modified": ts}


def data_conflicts() -> list:
    """Mögliche Datenkonflikte erkennen (nie automatisch auflösen):
    - abweichende/verwaiste Kopien im App-Ordner, wenn ein eigener Datenordner aktiv ist
    - Dropbox-/Sync-Konfliktkopien im aktiven Datenordner."""
    import filecmp

    out = []
    if DATA_DIR.resolve() != BASE.resolve():
        for name in ("seller.json", "customers.json", "issuer_preferences.json", invoice_design.FILE_NAME):
            s, r = BASE / name, DATA_DIR / name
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

    # Diagnostics are best-effort, unlike a data move. A damaged history
    # must not hide another issuer's settings or prevent other warnings.
    def unavailable(path: Path) -> None:
        out.append({"type": "unavailable", "name": path.name, "a": {"path": str(path)}})

    def on_error(error: OSError) -> None:
        unavailable(Path(error.filename) if error.filename else DATA_DIR)

    for parent, directories, filenames in os.walk(DATA_DIR, onerror=on_error, followlinks=False):
        directory = Path(parent)
        parts = directory.relative_to(DATA_DIR).parts
        if not parts:
            directories[:] = [name for name in directories if name in {"output", "issuers"}]
        elif parts == ("issuers",):
            directories[:] = [name for name in directories if re.fullmatch(r"[a-f0-9]{32}", name)]
        elif ".versions" not in parts:
            child = ".versions" if directory.name == "output" else "output"
            directories[:] = [child] if child in directories else []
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


app = Flask(
    __name__,
    template_folder=str(RESOURCE_BASE / "templates"),
    static_folder=str(RESOURCE_BASE / "static"),
)
# Flash-Messages signieren. Lokal/Single-User: aus Env, sonst pro Start zufällig
# (kein hartkodiertes Secret mehr; Flash überlebt einen Neustart nicht – egal hier).
app.secret_key = os.environ.get("ERECHNUNG_SECRET_KEY") or secrets.token_hex(32)
# Upload-/Form-Größe begrenzen (Schutz vor Speicher-DoS über /validate).
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024  # 25 MB
# Templates bei Änderung neu laden, ohne Server-Neustart (Quell-Start). Vernachlässig-
# barer Aufwand lokal; verhindert „neues CSS auf altem HTML" nach einem git pull.
app.config["TEMPLATES_AUTO_RELOAD"] = True
app.jinja_env.auto_reload = True


@app.after_request
def static_javascript_mimetype(response):
    # Windows registry entries can map .mjs/.js to text/plain. Module scripts
    # require a JavaScript MIME type, regardless of the machine's file mappings.
    filename = (request.view_args or {}).get("filename", "")
    if (request.endpoint == "static" and response.status_code in {200, 206}
            and filename.endswith((".js", ".mjs"))):
        response.mimetype = "text/javascript"
    return response


# Die App ist ein rein lokales Tool (127.0.0.1). Hostnamen, die als „lokal"
# gelten – schützt gegen DNS-Rebinding und Cross-Site-Zugriffe von Webseiten.
DATA_LOCK = threading.RLock()
CHANGE_CONFIRMATIONS = Confirmations()


class ChangeConfirmationRequired(Exception):
    def __init__(self, confirmation: dict):
        self.confirmation = confirmation


def confirm_change(title: str, message: str, before, after, details: list[dict], *, prefix: str = "") -> None:
    """Protect changes to saved data while DATA_LOCK is held.

    All handlers check before their first persistent side effect. The signature
    includes the complete request and current data, not a client 'confirmed' flag.
    """
    if not has_request_context():
        return
    owner = session.setdefault("change_confirmation_owner", secrets.token_urlsafe(24))
    fields = request.form.to_dict(flat=False)
    fields.pop("_change_confirmation", None)
    fields.pop("_change_acknowledged", None)
    payload = [str(DATA_DIR.resolve()), current_issuer(), request.path,
               request.args.to_dict(flat=False), fields, before, after]
    fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    token = request.headers.get("X-Change-Confirmation") or request.form.get("_change_confirmation", "")
    acknowledgement = (translate(get_ui_lang(request))["revision_ack"]
                       if request.endpoint == "archive_revise" else "")
    fresh = CHANGE_CONFIRMATIONS.check(token, owner, fingerprint, prefix=prefix)
    if fresh:
        raise ChangeConfirmationRequired({
            "token": fresh, "title": title, "message": message, "details": details,
            "cancel_url": url_for("change_confirmation_cancel", issuer=None),
            "acknowledgement": acknowledgement,
            "confirm_label": translate(get_ui_lang(request))["revision_start"] if acknowledgement else "",
            "alternative_label": translate(get_ui_lang(request))["issuer_correct_invoice"] if acknowledgement else "",
        })


@app.errorhandler(ChangeConfirmationRequired)
def change_confirmation_required(error):
    ui = translate(get_ui_lang(request))
    if request.headers.get("X-Requested-With") == "fetch":
        response = app.make_response(({
            "ok": False, "message": ui["change_pending"], "confirmation": error.confirmation,
        }, 428))
    else:
        draft_key = f"erechnung:lang:{issuer_scope()}:{current_issuer()}"
        if g.get("revision_ticket"):
            draft_key += ":revision:" + g.revision_ticket
        elif g.get("correction_source"):
            draft_key += ":correction:" + g.correction_source
        response = app.make_response((render_template(
            "confirm_change.html", confirmation=error.confirmation,
            action=request.full_path.rstrip("?"), fields=request.form.lists(),
            back=url_for("index"),
            draft_key=draft_key if request.endpoint == "generate" else "",
        ), 428))
    response.headers["Cache-Control"] = "no-store"
    return response


@app.route("/changes/cancel", methods=["POST"])
def change_confirmation_cancel():
    CHANGE_CONFIRMATIONS.discard(request.form.get("token", ""), session.get("change_confirmation_owner", ""))
    if request.headers.get("X-Requested-With") != "fetch" and "back" in request.form:
        back = request.form["back"]
        parsed = urlparse(back)
        if parsed.scheme or parsed.netloc or parsed.path != "/":
            back = url_for("index", issuer=None)
        return redirect(back, code=303)
    return "", 204


def change_details(before: dict, after: dict) -> list[dict]:
    ui = translate(get_ui_lang(request))
    aliases = {"address_line": "street", "account_name": "account_holder",
               "kind": "account_kind", "bank_kind": "account_kind", "contact": "attn",
               "reference": "buyer_reference", "profile_label": "issuer_profile_label",
               "payment_term_days": "buyer_term_days", "accounts": "sec_payment",
               "unit": "unit", "unit_price": "unit_price", "quantity": "quantity"}

    def display(value):
        if value is None or value == "" or value == []:
            return "—"
        if isinstance(value, bool):
            return ui["change_yes"] if value else ui["change_no"]
        if isinstance(value, list):
            return "\n\n".join(display(v) for v in value)
        if isinstance(value, dict):
            return "\n".join(f"{ui.get(aliases.get(k, k), k)}: {display(v)}" for k, v in value.items() if v)
        return str(value)

    def value(record, key):
        if key == "show_tax_number":
            return record.get(key, True)
        if key == "bank_kind":
            return record.get(key) or ("intl" if record.get("account_number") else "iban")
        return record.get(key, "")

    details = []
    for key in sorted(before.keys() | after.keys()):
        if key.startswith("_") or key == "last_invoice_number":
            continue
        old, new = value(before, key), value(after, key)
        if old == new or (old in (None, "", []) and new in (None, "", [])):
            continue
        label = ui.get(aliases.get(key, key), key)
        if key == "logo":
            old = ui["change_old_logo"] if old else "—"
            new = ui["change_new_logo"] if new else "—"
        if key == "bank_kind":
            old, new = (ui.get("kind_" + str(v), str(v)) for v in (old, new))
        details.append({"label": label, "before": display(old), "after": display(new)})
    return details

LOCAL_HOSTNAMES = {"127.0.0.1", "localhost", "::1"}


def _netloc_is_local(netloc: str | None) -> bool:
    """True, wenn host[:port] auf 127.0.0.1/localhost/::1 zeigt."""
    if not netloc:
        return False
    try:
        host = urlparse("//" + netloc).hostname
    except ValueError:
        return False
    return host in LOCAL_HOSTNAMES


@app.before_request
def _guard_local_only():
    """Zwei Schutzschichten für das localhost-Tool:
    1) Host-Header muss lokal sein  -> blockt DNS-Rebinding.
    2) Bei zustandsändernden Methoden muss Origin/Referer lokal sein -> blockt
       CSRF (eine fremde Webseite kann sonst Formulare an 127.0.0.1 senden und
       z. B. die Bankverbindung in den Stammdaten überschreiben)."""
    if not _netloc_is_local(request.host):
        abort(403)
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("Origin")
        if origin is not None:
            if not _netloc_is_local(urlparse(origin).netloc):
                abort(403)
        else:
            referer = request.headers.get("Referer")
            if referer is not None and not _netloc_is_local(urlparse(referer).netloc):
                abort(403)


ARCHIVE_READ_ENDPOINTS = {
    "export_csv", "download", "download_zip", "view", "archive_preview", "reveal",
    "archive_versions", "archive_version_file", "archive_version_reveal",
}


def _config_recovery(*, changed=False):
    lang = get_ui_lang(request)
    ui = translate(lang)
    message = ui["config_restart" if changed else "config_unreadable"]
    if request.is_json or request.headers.get("X-Requested-With") == "fetch":
        return {"ok": False, "message": message}, 503
    # The normal template context itself reads config.json.
    page = app.jinja_env.get_template("data_recovery.html")
    return page.render(t=ui, lang=lang, path=CONFIG_FILE, title=message,
                       retry=None if changed else url_for("index", issuer=None)), 503


@app.before_request
def _guard_configuration():
    """Do not touch an archive or acquire its lock until its location is known."""
    global _archive_initialized, _failed_config
    if request.endpoint == "static":
        return
    if _archive_initialized:
        if _failed_config != CONFIG_FILE:
            return
        # Open forms still belong to the active archive. Only recheck the
        # folder after a read failure, never on every live preview.
        with DATA_LOCK:
            restored = _resolve_data_dir()
            if restored != DATA_DIR:
                return _config_recovery(changed=restored is not None)
            _failed_config = None
            return
    if request.method == "GET" and request.endpoint == "index":
        with DATA_LOCK:
            if not _archive_initialized:
                _archive_initialized = _open_configured_archive()
            if _archive_initialized:
                return
    return _config_recovery()


def _interrupted_draft(status: int):
    # Do not read an unrelated issuer via the normal template context.
    lang = get_ui_lang(request)
    ui = translate(lang)
    page = app.jinja_env.get_template("revision_error.html")
    return page.render(lang=lang, t=ui, title=ui["draft_folder_title"],
                       message=ui["draft_folder_help"], retry_draft=True), status


def _unavailable_folder(error_key: str = ""):
    if request.endpoint == "index" and "draft_scope" in request.args:
        return _interrupted_draft(503)
    lang = get_ui_lang(request)
    ui = translate(lang)
    if request.is_json or request.headers.get("X-Requested-With") == "fetch":
        return {"ok": False, "message": ui[error_key or "data_dir_unavailable"]}, 503
    # Rendering recovery must not depend on reading the missing issuer again.
    page = app.jinja_env.get_template("data_unavailable.html")
    return page.render(lang=lang, t=ui, folder=str(DATA_DIR), error=ui.get(error_key, ""),
                       can_browse=can_browse_folder(app.config)), 503


@app.errorhandler(issuer_store.ScopeUnavailable)
def _scope_unavailable(error):
    return _unavailable_folder()


@app.before_request
def _guard_data_dir():
    # This runs after the local-only check and before any data lock, issuer
    # lookup, recovery or write. Reconnecting the original volume suffices.
    # setlang only sets a cookie and redirects. The destination checks the
    # folder before resolving the issuer so even an offline draft is retryable.
    if request.endpoint not in {"static", "setlang", "data_dir_browse", "data_dir_reconnect"}:
        if _pending_move == CONFIG_FILE:
            return _unavailable_folder("data_dir_move_incomplete")
        if error := _data_root_error(DATA_DIR):
            return _unavailable_folder("" if error == "data_dir_unavailable" else error)


# Every editor write carries the folder identity captured when the form opened.
# Archive actions and designs have their own scope and revision checks.
EDITOR_WRITES = {
    "settings", "settings_autosave", "customers_autosave", "customers_items_save",
    "customers_save", "customers_delete", "generate", "data_dir_set",
    "issuer_create", "issuer_delete", "issuer_set_default", "issuer_restore",
}


class EditorFolderChanged(OSError):
    """A pending editor write no longer owns the selected folder."""


@app.errorhandler(EditorFolderChanged)
def _stale_editor(error=None):
    if request.endpoint == "index" and "draft_scope" in request.args:
        return _interrupted_draft(409)
    lang = get_ui_lang(request)
    ui = translate(lang)
    message = ui["data_dir_changed"]
    if request.is_json or request.headers.get("X-Requested-With") == "fetch":
        return {"ok": False, "message": message}, 409
    page = app.jinja_env.get_template("revision_error.html")
    return page.render(lang=lang, t=ui, title=ui["data_dir_unavailable"], message=message), 409


def _profile_output_scope() -> str:
    """The selected profile may go offline independently of the shared root."""
    if current_issuer() == "default":
        return issuer_scope()
    try:
        return issuer_store.issuer_scope(seller_file().parent)
    except OSError:
        return ""  # An offline profile has no usable export token.


@app.before_request
def _lock_data_changes():
    # Serialize writes in the threaded local server, including read-modify-write
    # operations. Archive reads hold the same lock until all response bytes have
    # been read, so a ZIP cannot mix files from before and after a replacement.
    # Live previews do not need to wait for invoice generation.
    editor_write = request.method == "POST" and request.endpoint in EDITOR_WRITES
    if editor_write or (request.method == "POST" and request.endpoint in {
        "archive_delete", "archive_revise", "whats_new_seen", "design_save", "design_logo_save",
        "validate", "settings_panel",
    }) or (request.method in {"GET", "HEAD", "POST"} and request.endpoint in ARCHIVE_READ_ENDPOINTS) or (
        # Read each displayed row and its revision from the same snapshot.
        request.method in {"GET", "HEAD"} and request.endpoint in {"settings_panel", "validate", "index"}
    ):
        DATA_LOCK.acquire()
        g.data_locked = True
        if _pending_move == CONFIG_FILE:
            return _unavailable_folder("data_dir_move_incomplete")
        if request.endpoint == "index":
            # Bind every read (including the defaults and archive links) to
            # the same folder. A sync client is not covered by DATA_LOCK.
            try:
                g.editor_scope = issuer_store.issuer_scope(SELLER_FILE.parent)
            except OSError:
                return _unavailable_folder()
            if "draft_scope" in request.args and request.args.getlist("draft_scope") != [g.editor_scope]:
                return _stale_editor()
            if "archive_revision" not in request.args:
                return
        # Hold the shared process lock across the complete read/modify/write operation.
        lock = data_lock(SELLER_FILE.parent)
        try:
            lock.__enter__()
        except OSError:
            return _unavailable_folder()
        g.archive_lock = lock
        if editor_write:
            scopes = request.form.getlist("data_scope") + request.headers.getlist("X-Data-Scope")
            try:
                scope = issuer_scope()
                if set(scopes) != {scope}:
                    return _stale_editor()
                # The approved source stays fixed even during a verified move.
                # Only the export also needs a pinned scope for its response.
                g.write_scope = scope
                if request.endpoint == "generate":
                    # The receipt and any rejected draft belong to this request.
                    # A second stat while rendering either response can fail or
                    # silently rebind links to a different archive.
                    g.editor_scope = scope
            except OSError:
                return _unavailable_folder()


@app.teardown_request
def _unlock_data_changes(error=None):
    lock = g.pop("archive_lock", None)
    if lock is not None:
        lock.__exit__(None, None, None)
    if g.pop("data_locked", False):
        DATA_LOCK.release()


def _write_json(path: Path, data) -> None:
    # Readers always see the complete old or new file, even during autosave.
    if path == CUSTOMERS_FILE:
        _check_customer_folder()
    name = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8",
                                         dir=path.parent, delete=False) as f:
            name = f.name
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        if path == CUSTOMERS_FILE:
            _check_customer_folder()
        os.replace(name, path)
    finally:
        if name and os.path.exists(name):
            os.unlink(name)


# The original issuer stays at the original paths. Additional issuers have their
# own seller.json and output directory; customers remain shared. Never switch
# global paths when selecting an issuer: concurrent tabs must remain independent.
def issuer_directory(issuer: str) -> Path:
    try:
        return issuer_store.issuer_directory(SELLER_FILE.parent, issuer)
    except issuer_store.IssuerError as exc:
        return abort(400 if exc.code == "invalid_issuer" else 404)


def _issuer_deleted(path: Path) -> bool:
    try:
        seller = json.loads(path.read_text(encoding="utf-8"))
        return isinstance(seller, dict) and seller.get("_deleted") is True
    except (OSError, ValueError):
        return False


CORRECTION_ENDPOINTS = {
    "index", "generate", "preview", "preview_html", "preview_pdf",
    "customers_autosave", "customers_items_save", "customers_save", "customers_delete",
}
REVISION_LIFETIME = 4 * 60 * 60


def _revision_serializer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(cast(str, app.secret_key), salt="invoice-revision")


def _bind_issuer_paths(issuer: str) -> None:
    directory = issuer_directory(issuer)
    g.issuer_id = issuer
    g.issuer_seller_file = SELLER_FILE if issuer == "default" else directory / "seller.json"
    g.issuer_output_dir = OUTPUT_DIR if issuer == "default" else directory / "output"


_RECOVERY_PREFIX = "recover."


def _review_pending_export(manifest: dict, record: dict, profile: dict) -> None:
    """Approve this existing receipt only, never the invoice in the open form."""
    receipt = record.get("_archive")
    if (not isinstance(receipt, dict) or not matches_issuer_identity(record, current_issuer())
            or not isinstance(record.get("invoice"), dict) or not isinstance(record.get("buyer"), dict)
            or record["invoice"].get("number") != manifest["number"]
            or receipt.get("sha256") != {k: v for k, v in manifest["sha256"].items() if not k.endswith(".json")}):
        raise ArchiveError("changed_archive", "The interrupted export does not match this issuer.")
    ui = translate(get_ui_lang(request))
    confirm_change(
        ui["recover_title"].format(number=manifest["number"]),
        ui["recover_question"].format(name=record["buyer"].get("name", "")),
        [g.output_scope, manifest, profile], "resume_export", change_details(record["seller"], profile),
        prefix=_RECOVERY_PREFIX,
    )
    g.approved_number = manifest["number"]


def _recover_before_write() -> None:
    if request.endpoint != "generate":
        # A profile retired by sync must first be active again before the
        # interrupted export can be reviewed. Reinstatement publishes nothing.
        if (request.endpoint == "issuer_restore" and _issuer_deleted(seller_file())
                and pending_invoice_number(output_dir(), changed_since=seller_revision(load_seller()))):
            return
        recover_archive(output_dir(), seller_file())
        return
    # A replay after another window completed recovery must never submit the
    # unrelated draft, even if the original journal has disappeared.
    token = request.headers.get("X-Change-Confirmation") or request.form.get("_change_confirmation", "")
    g.recovery_only = "_review_pending" in request.form or token.startswith(_RECOVERY_PREFIX)
    if g.recovery_only and not pending_invoice_number(output_dir(), changed_since=seller_revision(load_seller())):
        g.recovery_gone = True
        return
    recover_archive(output_dir(), seller_file(), review=_review_pending_export, expected_output_scope=g.output_scope)
    # Approval alone is not success. Linking a payload or updating the counter
    # can still fail, in which case the journal must stay available for retry.
    g.recovered_number = g.get("approved_number")
    if g.recovered_number:
        g.pop("archive_records", None)


@app.before_request
def _select_issuer():
    if request.endpoint in {"static", "setlang", "change_confirmation_cancel", "data_dir_reconnect", "data_dir_browse"}:
        return
    # Older clients submit nine multipart fields per line item. Keep the
    # ordinary upload limit and allow larger field counts only for previews.
    if request.endpoint in {"preview_html", "preview_pdf", "preview", "design_preview"}:
        request.max_form_parts = 5000
        # A stale tab must not preview its draft with another folder's issuer.
        # Standalone previews (including the packaged self-test) have no editor.
        if "data_scope" in request.form and request.form["data_scope"] != issuer_scope():
            return _stale_editor()
    values = request.args.getlist("issuer") + request.form.getlist("issuer")
    if len(set(values)) > 1:
        abort(400)
    if values:
        issuer = values[0]
    else:
        profiles = issuer_profiles()
        if not profiles:
            abort(410)
        issuer = default_issuer(profiles)
    g.archive_all = request.args.get("archive") == "all" and request.endpoint in {"validate", "settings_panel"}
    if issuer == "all":
        # An archive filter is never an identity for invoice creation or changes.
        if request.endpoint not in {"validate", "settings_panel", "export_csv"}:
            abort(400)
        if request.form.get("filename") or request.args.get("file"):
            abort(400)  # A single file always needs its actual issuer.
        g.archive_all = True
        issuer = default_issuer()
    _bind_issuer_paths(issuer)
    if request.endpoint == "index":
        g.output_scope = _profile_output_scope()
    if (request.endpoint == "data_dir_set" and issuer != "default"
            and request.headers.get("X-Requested-With") == "fetch"):
        expected = _profile_output_scope()
        if not expected or request.form.getlist("output_scope") != [expected]:
            return _stale_editor()
    if request.endpoint == "generate" and request.method == "POST":
        # A profile can be replaced independently of the shared data folder.
        # Reject a stale form before even recovering a pending transaction.
        g.output_scope = _profile_output_scope()
        if issuer != "default" and (not g.output_scope or request.form.getlist("output_scope") != [g.output_scope]):
            if _issuer_deleted(seller_file()):
                abort(410)
            # Keep an ordinary draft editable while its archive is offline.
            # Never grant a new identity or turn a revision into a new invoice.
            submitted = request.form.getlist("output_scope")
            if (not g.output_scope and len(submitted) == 1 and submitted[0]
                    and not request.form.get("revision_ticket") and not request.form.get("correction_source")):
                g.output_scope = submitted[0]
                return index(submitted_form=request.form), 409
            return _stale_editor()
    # A cancelled confirmation may need a read-only POST if session storage
    # is unavailable. It must not publish a pending invoice on its way back.
    restoring = request.endpoint == "generate" and "_restore_draft" in request.form
    # Bind the original before asking for review, so cancelling a correction
    # or revision takes the user back to that exact editor. Interrupted
    # replacements and deletions still need recovery before reading the source.
    reviewing = (request.endpoint == "generate" and (output_dir() / ".archive-pending").is_dir()
                 and pending_invoice_number(output_dir()) is not None)
    if reviewing:
        if response := _bind_invoice_context(issuer):
            return response
    if (g.get("data_locked") and request.method == "POST"
            and request.endpoint not in ARCHIVE_READ_ENDPOINTS and not restoring):
        try:
            _recover_before_write()
        except (OSError, ValueError) as exc:
            raise ArchiveError("archive_io", str(exc)) from exc
    elif request.endpoint in {"index", "validate", "settings_panel"} and (output_dir() / ".archive-pending").is_dir():
        try:
            with DATA_LOCK, data_lock(SELLER_FILE.parent):
                recover_interrupted_deletion(output_dir())
        except (OSError, ArchiveError):
            flash(translate(get_ui_lang(request))["archive_delete_failed"], "err")
    _guard_archive_action()
    if not reviewing:
        return _bind_invoice_context(issuer)


def _bind_invoice_context(issuer: str):
    # Retired issuers allow archive access and adjustments to an archived original,
    # but no regular invoices or late writes from an old master-data form.
    archive_endpoints = {
        "validate", "settings_panel", "settings_depinfo", "view", "archive_preview",
        "download", "download_zip", "reveal", "export_csv",
        "data_dir_set", "data_dir_browse", "check_updates", "whats_new_seen", "issuer_restore",
        "archive_versions", "archive_version_file", "archive_version_reveal",
    }
    retired = _issuer_deleted(g.issuer_seller_file)
    # Only current-invoice designer previews use the active form context.
    # Samples use today's issuer details and their own invoice data.
    # Keep designer URLs context-free so switching issuers cannot carry a grant
    # in the query string; the form supplies it when it is actually needed.
    moving_editor = request.endpoint == "data_dir_set" and request.headers.get("X-Requested-With") == "fetch"
    invoice_context = moving_editor or request.endpoint in CORRECTION_ENDPOINTS or (
        request.endpoint == "design_preview" and request.form.get("design_sample") not in {"short", "long"}
    )
    source = request.form.get("correction_source", request.args.get("correction_source", ""))
    if (retired and request.endpoint not in archive_endpoints
            or source and invoice_context):
        kind = request.form.get("doc_type", request.args.get("doc_type"))
        original = correction_original(source) if source else None
        if original is None and (moving_editor or request.endpoint == "generate") and request.form.get("correction_revision"):
            raise ArchiveError("revision_conflict", "The correction source is no longer available.")
        if not invoice_context or kind not in REFERENCE_TYPES or original is None:
            abort(410)
        g.correction_source = source
        g.correction_kind = kind
        g.correction_original = original
        # Also validate previews and autosaves carrying a correction context.
        revision = _correction_revision()
        if kind == "381" and _is_cancellation(original):
            return Response(translate(get_ui_lang(request))["cancel_cancellation"], status=422, mimetype="text/plain")
        if moving_editor and request.form.getlist("correction_revision") != [revision]:
            raise ArchiveError("revision_conflict", "Cannot move a stale correction.")
    ticket = request.form.get("revision_ticket", request.args.get("revision_ticket", ""))
    if ticket and invoice_context:
        try:
            grant, issued = _revision_serializer().loads(ticket, max_age=REVISION_LIFETIME, return_timestamp=True)
            # Signing for a verified destination must never restart the four-hour clock.
            expires = grant.setdefault("expires", int(issued.timestamp()) + REVISION_LIFETIME)
            if (retired or source or grant["issuer"] != issuer or grant["scope"] != issuer_scope()
                    or grant["owner"] != session.get("change_confirmation_owner") or int(time.time()) > expires):
                raise ArchiveError("revision_conflict", "The revision session is no longer current.")
            original = invoice_revisions.source_for_grant(output_dir(), grant)
        except (BadSignature, KeyError, TypeError, AttributeError, OSError, ValueError) as exc:
            raise ArchiveError("revision_conflict", "The revision session is no longer current.") from exc
        g.revision_ticket, g.revision_grant, g.revision_original = ticket, grant, original


def current_issuer() -> str:
    return g.get("issuer_id", "default") if has_request_context() else "default"


def seller_file() -> Path:
    return g.get("issuer_seller_file", SELLER_FILE) if has_request_context() else SELLER_FILE


def output_dir() -> Path:
    return g.get("issuer_output_dir", OUTPUT_DIR) if has_request_context() else OUTPUT_DIR


def issuer_output_dir(issuer: str) -> Path:
    directory = issuer_directory(issuer)  # Validate identity and reject linked folders.
    return OUTPUT_DIR if issuer == "default" else directory / "output"


def issuer_scope() -> str:
    """Stable namespace for browser drafts belonging to this data directory."""
    if has_request_context() and "editor_scope" in g:
        return g.editor_scope
    return issuer_store.issuer_scope(SELLER_FILE.parent)


def _archive_action(document: Path, issuer: str, scope: str) -> dict[str, str]:
    revision = g.get("archive_revisions", {}).get(document)
    if revision is None:
        revision = archive_row_revision(document, issuer)
    return {"issuer": issuer, "scope": scope, "archive_revision": revision}


def _guard_archive_action() -> None:
    """Resolve links from an archive snapshot only while that same invoice is current."""
    revision = request.args.get("archive_revision")
    if revision is None:
        return  # Direct routes without a displayed row retain their existing checks.
    if request.endpoint == "index":
        filename = request.args.get("correction_source") or request.args.get("from")
    elif request.endpoint == "export_csv":
        filename = request.args.get("file")
    elif request.endpoint in ARCHIVE_READ_ENDPOINTS:
        filename = (request.view_args or {}).get("filename")
    elif request.method == "POST" and request.endpoint in {"archive_delete", "archive_revise", "settings_panel", "validate"}:
        filename = request.form.get("filename")
    else:
        return
    if (revision and request.args.get("scope") == issuer_scope() and filename and "\0" not in filename
            and Path(filename).name == filename and Path(filename).suffix.lower() in {".pdf", ".xml"}
            and revision == archive_row_revision(output_dir() / filename, current_issuer())):
        return
    ui = translate(get_ui_lang(request))
    message = ui["archive_changed"]
    if request.headers.get("X-Requested-With") == "fetch" or request.endpoint in {"reveal", "archive_version_reveal"}:
        abort(app.make_response(({"ok": False, "message": message}, 409)))
    abort(app.make_response((render_template("revision_error.html", title=ui["archive"], message=message), 409)))


@app.url_defaults
def _issuer_urls(endpoint, values):
    if endpoint != "static":
        # The legacy profile also needs an explicit ID once the startup default
        # can point elsewhere. Otherwise its archive links change issuer.
        values.setdefault("issuer", current_issuer())
        if (endpoint in CORRECTION_ENDPOINTS and has_request_context()
                and g.get("correction_source") and values["issuer"] == current_issuer()):
            values.setdefault("correction_source", g.correction_source)
            values.setdefault("doc_type", g.correction_kind)
        if (endpoint in CORRECTION_ENDPOINTS and has_request_context()
                and g.get("revision_ticket") and values["issuer"] == current_issuer()):
            values.setdefault("revision_ticket", g.revision_ticket)


def issuer_label(seller: dict) -> str:
    return seller.get("profile_label") or seller.get("name") or translate(get_ui_lang(request))["issuer_default"]


def issuer_profiles(*, include_deleted: bool = False) -> list[dict]:
    ui = translate(get_ui_lang(request))
    profiles = issuer_store.issuer_profiles(SELLER_FILE.parent)
    return [{**p, "label": p["label"] or ui["issuer_default" if p["available"] or (p["id"] == "default" and not SELLER_FILE.exists())
                                            else "issuer_unavailable"]}
            for p in profiles if include_deleted or not p["deleted"]]


def default_issuer(profiles: list[dict] | None = None) -> str:
    return issuer_store.default_issuer(SELLER_FILE.parent, issuer_profiles() if profiles is None else profiles)


@app.context_processor
def _issuer_context():
    if not g.get("issuer_id"):
        return {}
    seller = g.get("receipt_seller")
    if seller is None:
        seller = invoice_seller()
    return {"issuer_id": current_issuer(), "issuer_name": issuer_label(seller),
            "issuer_deleted": seller.get("_deleted") is True,
            "correction_source": g.get("correction_source", ""),
            "revision_ticket": g.get("revision_ticket", ""),
            "revision_mode": bool(g.get("revision_ticket"))}


def _create_issuer(seller: dict) -> str:
    issuer = secrets.token_hex(16)
    root = SELLER_FILE.parent / "issuers"
    if root.is_symlink():
        abort(400)
    directory = root / issuer
    output = directory / "output"
    created = []
    try:
        for folder in (directory, output):
            folder.mkdir(parents=folder == directory)
            created.append((folder, folder.lstat()))
        _write_json(directory / "seller.json", seller)
    except OSError:
        # A failed first write must not leave a phantom issuer in the CSV
        # inventory. Only remove our own empty directories, never synced data.
        try:
            if (created and not root.is_symlink()
                    and all(not p.is_symlink() and os.path.samestat(info, p.lstat()) for p, info in created)
                    and set(directory.iterdir()) <= {output}):
                for folder, _ in reversed(created):
                    folder.rmdir()
        except OSError:
            pass
        raise
    return issuer


@app.route("/issuers/create", methods=["POST"])
def issuer_create():
    label = request.form.get("profile_label", "").strip()
    if not label or len(label) > 100:
        abort(400)
    issuer = _create_issuer({"country": "DE", "profile_label": label})
    return redirect(url_for("index", issuer=issuer))


@app.route("/issuers/default", methods=["POST"])
def issuer_set_default():
    if request.form.get("issuer") != current_issuer():
        abort(400)
    try:
        _write_json(SELLER_FILE.parent / "issuer_preferences.json", {"default_issuer": current_issuer()})
    except OSError:
        logger.warning("Could not save default issuer", exc_info=True)
        return {"ok": False}, 503
    return {"ok": True}


@app.route("/issuers/delete", methods=["POST"])
def issuer_delete():
    if request.form.get("issuer") != current_issuer() or request.form.get("confirm") != "delete":
        abort(400)
    t = translate(get_ui_lang(request))
    seller = load_seller()
    profiles = issuer_profiles()
    confirm_change(t["issuer_delete_title"], t["issuer_delete_text"],
                   [seller, profiles], {"retire": current_issuer()},
                   [{"label": t["issuer"], "before": issuer_label(seller), "after": t["issuer_archived"]}])
    try:
        remaining = [p for p in profiles if p["id"] != current_issuer()]
        # Use a fresh identity even when deleting the final profile. Old tabs
        # must not be able to autosave into the new, empty issuer.
        next_issuer = default_issuer(remaining) if remaining else _create_issuer({"country": "DE"})
        # Retire the identity without losing details needed for later corrections.
        _write_json(seller_file(), dict(seller, _deleted=True, profile_label=issuer_label(seller)))
    except OSError:
        logger.warning("Could not delete issuer", exc_info=True)
        return {"ok": False, "message": t["action_failed"]}, 503
    flash(t["issuer_deleted"], "ok")
    return {"ok": True, "next_url": url_for("index", issuer=next_issuer, edit_issuer="1")}


@app.route("/issuers/restore", methods=["POST"])
def issuer_restore():
    if request.form.get("issuer") != current_issuer() or request.form.get("confirm") != "restore":
        abort(400)
    seller = load_seller()
    if seller.get("_deleted") is True:
        try:
            if not seller.get("name"):
                # Early prototypes retained only a label. Recover the latest
                # available snapshot without touching the original invoices.
                originals = sorted(archive_documents(output_dir()), key=lambda p: p.stat().st_mtime, reverse=True)
                for pdf in originals:
                    original = correction_original(pdf.name)
                    if original:
                        seller = {**original["seller"], **seller}
                        break
            # Reinstating an old default must not change the current startup choice.
            _write_json(SELLER_FILE.parent / "issuer_preferences.json", {"default_issuer": default_issuer()})
            seller.pop("_deleted", None)
            # Tabs opened before deletion must still reload before saving edits.
            seller["_revision"] = secrets.token_hex(16)
            save_seller(seller)
        except OSError:
            logger.warning("Could not restore issuer", exc_info=True)
            abort(503, description=translate(get_ui_lang(request))["action_failed"])
    flash(translate(get_ui_lang(request))["issuer_restored"], "ok")
    return redirect(url_for("index", edit_issuer="1"))


@app.template_global()
def asset_version(filename: str) -> str:
    """Cache-Busting-Token aus der mtime der Static-Datei – automatisch, ohne
    manuelles Hochzählen von ?v=. Ändert sich die Datei, ändert sich das Token."""
    try:
        return str(int((RESOURCE_BASE / "static" / filename).stat().st_mtime))
    except OSError:
        return "0"


def _country_sortkey(name: str) -> str:
    """Sortierschlüssel ohne Umlaute/Akzente (Ä→a, é→e …) für saubere A–Z-Reihung."""
    import unicodedata

    s = name.lower().replace("ß", "ss")
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c))


@app.context_processor
def inject_i18n():
    lang = get_ui_lang(request)
    countries = sorted(COUNTRIES, key=lambda c: _country_sortkey(loc(c[1], lang)))
    return {
        "t": {**translate(lang), **({"reveal_finder": "Im Explorer zeigen" if lang == "de" else "Show in Explorer"}
                                   if sys.platform == "win32" else {})},
        "lang": lang,
        "languages": LANGUAGES,
        "loc": loc,
        "countries": countries,
        "is_desktop": bool(app.config.get("DESKTOP")),
        "whats_new": whats_new_context(lang),
    }


def whats_new_context(lang: str) -> dict | None:
    if not ANNOUNCEMENT or not ANNOUNCEMENT["items"]:
        return None
    config = _load_app_config()
    if config is None:
        return None
    seen = config.get("seen_announcements", [])
    return {
        "id": ANNOUNCEMENT["id"],
        "version": APP_VERSION,
        "auto_open": ANNOUNCEMENT.get("auto_open") is True,
        "seen": ANNOUNCEMENT["id"] in seen,
        "items": [{"icon": item["icon"], "title": loc(item["title"], lang),
                   "text": loc(item["text"], lang)} for item in ANNOUNCEMENT["items"]],
    }


@app.route("/whats-new/seen", methods=["POST"])
def whats_new_seen():
    data = request.get_json(silent=True)
    if not ANNOUNCEMENT or not ANNOUNCEMENT["items"]:
        return abort(404)
    if not isinstance(data, dict) or data.get("id") != ANNOUNCEMENT["id"]:
        return abort(400)
    config = _load_app_config()
    if config is None:
        return _config_recovery()
    seen = config.get("seen_announcements", [])
    if ANNOUNCEMENT["id"] not in seen:
        config["seen_announcements"] = [*seen, ANNOUNCEMENT["id"]]
        if not _save_app_config(config):
            return {"ok": False}, 503
    return {"ok": True}


@app.route("/setlang/<code>")
def setlang(code):
    target = request.args.get("next", "")
    parsed = urlparse(target)
    # A form returned after a rejected POST must go back to a GET-capable URL.
    # Accept only this app's invoice form, never an external redirect target.
    if parsed.scheme or parsed.netloc or parsed.path != "/":
        target = request.referrer or url_for("index")
    resp = redirect(target)
    if code in LANGUAGES:
        resp.set_cookie("lang", code, max_age=60 * 60 * 24 * 365)
    return resp


# --- Persistenz ------------------------------------------------------------
class MasterDataError(Exception):
    """Stop data-dependent edits until the unreadable file has been restored."""

    def __init__(self, path: Path):
        super().__init__(path.name)
        self.path = path


@app.errorhandler(MasterDataError)
def master_data_error(error):
    lang = get_ui_lang(request)
    ui = translate(lang)
    if request.headers.get("X-Requested-With") == "fetch" or request.is_json:
        return {"ok": False, "message": f"{ui['data_unreadable']} ({error.path.name})"}, 409
    # The normal template context itself reads the damaged issuer.
    page = app.jinja_env.get_template("data_recovery.html")
    return page.render(t=ui, lang=lang, path=error.path, retry=url_for("index")), 409


def _read_master(path: Path, missing):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return missing
    except (ValueError, OSError) as exc:
        raise MasterDataError(path) from exc


def load_seller() -> dict:
    seller = _read_master(seller_file(), {"country": "DE"})
    if not valid_seller(seller):
        raise MasterDataError(seller_file())
    return seller


def save_seller(data: dict) -> None:
    _write_json(seller_file(), data)


def save_seller_form() -> tuple[dict, int]:
    """Compare and write under DATA_LOCK; an old tab must never overwrite newer data."""
    seller = load_seller()
    expected = request.form.get("seller_revision")
    current_revision = seller_revision(seller)
    updated = apply_seller_form(dict(seller), request.form)
    updated_revision = seller_revision(updated)
    if not expected or (expected != current_revision and updated_revision != current_revision):
        return {"ok": False, "message": translate(get_ui_lang(request))["master_conflict"]}, 409
    # A repeated identical save is harmless, including normalization of old files.
    if updated_revision != current_revision:
        existing_details = any(seller.get(key) for key in (*SELLER_FIELDS, "logo", "accounts")
                               if key not in {"profile_label", "country", "bank_kind"})
        if existing_details:
            details = change_details(seller, updated)
            if details:
                ui = translate(get_ui_lang(request))
                confirm_change(f'{ui["master"]}: {issuer_label(seller)}', ui["change_master_warning"],
                               seller, updated, details)
        save_seller(updated)
    return {"ok": True, "revision": updated_revision,
            "message": translate(get_ui_lang(request))["master_saved"]}, 200


def apply_seller_form(seller: dict, form) -> dict:
    for field in SELLER_FIELDS:
        if field in form:
            value = form.get(field, "").strip()
            # Keep the revision of existing issuers stable when no company details are set.
            if field in LEGAL_FIELDS and not value:
                seller.pop(field, None)
            else:
                seller[field] = value
    # Checkbox "Steuernummer ausblenden": aktiv -> show_tax_number = False.
    seller["show_tax_number"] = form.get("hide_tax_number") is None
    # Logo (Briefkopf) als data-URI – nur echte Bild-URIs akzeptieren, Größe deckeln
    # (~1,5 MB data-URI), damit seller.json nicht unbegrenzt wächst.
    if "logo" in form:
        logo = form.get("logo", "").strip()
        seller["logo"] = logo if logo.startswith("data:image/") and len(logo) <= 1_500_000 else ""
    # Weitere Bankkonten (optional). Das Hauptkonto bleibt in den flachen Feldern
    # (iban/bic/...); zusätzliche Konten landen in seller["accounts"]. Nur anfassen,
    # wenn das Formular die Sektion wirklich enthält -> Teil-Posts wischen nichts weg.
    if form.get("has_accounts_section"):
        kinds = form.getlist("acct_kind")
        holders = form.getlist("acct_account_name")
        banks = form.getlist("acct_bank_name")
        ibans = form.getlist("acct_iban")
        bics = form.getlist("acct_bic")
        accnums = form.getlist("acct_account_number")
        routings = form.getlist("acct_routing")
        swifts = form.getlist("acct_swift")

        def at(lst: list, j: int) -> str:
            return lst[j].strip() if j < len(lst) else ""

        # Jede Konto-Zeile liefert genau einen Eintrag in jeder getlist (alle Felder
        # sind stets im DOM), daher fluchten die Listen über den Zeilenindex.
        extras = []
        n = max(len(kinds), len(ibans), len(accnums))
        for i in range(n):
            if at(kinds, i) == "intl":
                accnum = at(accnums, i)
                if not accnum:  # leere Blöcke überspringen
                    continue
                extras.append({
                    "kind": "intl", "account_name": at(holders, i),
                    "bank_name": at(banks, i), "account_number": accnum,
                    "routing": at(routings, i), "swift": at(swifts, i),
                })
            else:
                iban = at(ibans, i)
                if not iban:  # leere Blöcke überspringen
                    continue
                extras.append({
                    "kind": "iban", "account_name": at(holders, i),
                    "bank_name": at(banks, i), "iban": iban, "bic": at(bics, i),
                })
        seller["accounts"] = extras
    return seller


def load_customers() -> list[dict]:
    customers = _read_master(CUSTOMERS_FILE, [])
    if not isinstance(customers, list) or not all(
            isinstance(c, dict) and isinstance(c.get("name"), str) for c in customers):
        raise MasterDataError(CUSTOMERS_FILE)
    return customers


def previous_customer_name(form) -> str:
    """The selected customer's identity survives errors, confirmation and navigation."""
    return form.get("_customer_identity", form.get("prev_name", "")).strip()


def confirm_customer_changes(customers: list[dict], before: list[dict] | None = None) -> None:
    if has_request_context():
        if before is None:
            before = load_customers()
        details = []
        removed = False
        # Preserve first-match semantics even in older lists with duplicate names.
        by_name: dict[str, dict] = {}
        for customer in customers:
            by_name.setdefault(customer.get("name", "").lower(), customer)
        previous = previous_customer_name(request.form).lower()
        replacement = request.form.get("buyer_name", "").strip().lower()
        for old in before:
            # Use the same identity comparison as prepare_customer_update/delete.
            # casefold() would conflate distinct saved names such as Straße/Strasse.
            name = old.get("name", "").lower()
            new = by_name.get(replacement if name == previous else name, {})
            removed = removed or not new
            for detail in change_details(old, new):
                detail["label"] = f'{old.get("name", "")} · {detail["label"]}'
                details.append(detail)
        if details:
            ui = translate(get_ui_lang(request))
            title = ui["customer"]
            message = ui["change_customer_delete" if removed else "change_customer_warning"]
            if request.endpoint == "customers_delete":
                title = ui["confirm_cust_delete_title"]
                name = request.form.get("buyer_name", "").strip()
                message = ui["confirm_cust_delete_text"].replace("{name}", name)
            confirm_change(title, message, before, customers, details)


class CustomerWriteError(Exception):
    """The editor could not publish the updated customer list."""


@app.errorhandler(CustomerWriteError)
def customer_write_error(error):
    message = translate(get_ui_lang(request))["customer_write_failed"]
    if (request.endpoint in {"customers_autosave", "customers_items_save"}
            or request.headers.get("X-Requested-With") == "fetch"):
        return {"ok": False, "message": message}, 503
    flash(message, "err")
    return index(submitted_form=request.form), 503


def save_customers(customers: list[dict]) -> None:
    confirm_customer_changes(customers)
    try:
        _write_json(CUSTOMERS_FILE, customers)
    except (EditorFolderChanged, issuer_store.ScopeUnavailable):
        raise
    except OSError as exc:
        raise CustomerWriteError from exc


class CustomerNameConflict(Exception):
    """The selected customer cannot take another saved customer's name."""

    message_key = "customer_name_conflict"


class CustomerRenameRequired(CustomerNameConflict):
    """Saving items cannot also rename the selected customer."""

    message_key = "customer_rename_required"


class CustomerSelectionMissing(CustomerNameConflict):
    """Another editor deleted or renamed the selected customer."""

    message_key = "customer_selection_missing"


@app.errorhandler(CustomerNameConflict)
def customer_name_conflict(error):
    message = translate(get_ui_lang(request))[error.message_key]
    errors = [{"field": "buyer_name", "index": 0, "message": message}]
    if (request.endpoint in {"customers_autosave", "customers_items_save"}
            or request.headers.get("X-Requested-With") == "fetch"):
        return {"ok": False, "message": message, "form_errors": errors}, 409
    flash(message, "err")
    return index(submitted_form=request.form, form_errors=errors), 409


def _customer_target(customers: list[dict], name: str, previous_name: str) -> dict | None:
    # A missing selection is never permission to create or switch customers.
    key = (previous_name or name).lower()
    target = next((c for c in customers if c["name"].lower() == key), None)
    if previous_name:
        if target is None:
            raise CustomerSelectionMissing
        if any(c is not target and c["name"].lower() == name.lower() for c in customers):
            raise CustomerNameConflict
    return target


def prepare_customer_update(buyer: dict, previous_name: str = "", *, existing: list[dict] | None = None) -> list[dict]:
    """Kunden anhand des Namens anlegen oder aktualisieren."""
    customers = load_customers() if existing is None else [dict(c) for c in existing]
    if not buyer.get("name"):
        return customers
    target = _customer_target(customers, buyer["name"], previous_name)
    if target is None:
        customers.append(buyer)
    else:
        target.update(buyer)
    return customers


def _check_customer_folder() -> None:
    """Check the editor's original folder again before publishing a customer file."""
    if (has_request_context() and "write_scope" in g
            and issuer_store.issuer_scope(CUSTOMERS_FILE.parent) != g.write_scope):
        raise EditorFolderChanged("Customer data folder changed during save")


def _save_reviewed_customer(buyer: dict, previous: str, before: list[dict]) -> bool:
    """Reapply only the approved edit to the latest file, preserving unrelated sync changes."""
    _check_customer_folder()
    latest = load_customers()
    names = {previous.lower(), buyer["name"].lower()} - {""}

    def affected(records):
        return [c for c in records if c["name"].lower() in names]

    if affected(before) != affected(latest):
        return False
    updated = prepare_customer_update(buyer, previous, existing=latest)
    if updated != latest:
        _write_json(CUSTOMERS_FILE, updated)
    return True


def upsert_customer(buyer: dict, previous_name: str = "") -> None:
    save_customers(prepare_customer_update(buyer, previous_name))


def save_customer_items(name: str, items: list, buyer: dict, previous_name: str = "") -> list:
    """Positionen beim Kunden (per Name) ablegen; Kunde anlegen, falls neu."""
    customers = load_customers()
    target = _customer_target(customers, name, previous_name)
    if previous_name and previous_name.lower() != name.lower():
        raise CustomerRenameRequired
    if target is None:
        customers.append({**buyer, "items": items})
    else:
        target["items"] = items
    save_customers(customers)
    return items


def buyer_from_form(form) -> dict:
    country = form.get("buyer_country", "").strip().upper() or "DE"
    state = form.get("buyer_state", "").strip().upper()
    return {
        "name": form.get("buyer_name", "").strip(),
        "contact": form.get("buyer_contact", "").strip(),
        "address_line": form.get("buyer_address_line", "").strip(),
        "postcode": form.get("buyer_postcode", "").strip(),
        "city": form.get("buyer_city", "").strip(),
        "state": state if any(code == state for code, _ in BUYER_STATES.get(country, [])) else "",
        "country": country,
        "vat_id": form.get("buyer_vat_id", "").strip(),
        "email": form.get("buyer_email", "").strip(),
        "reference": form.get("buyer_reference", "").strip(),
        # Optionales kundenspezifisches Zahlungsziel (überschreibt den Standard;
        # nur fürs Vorbelegen von "Fällig am" – das Datum selbst bleibt maßgeblich).
        "payment_term_days": form.get("buyer_payment_term_days", "").strip(),
    }


# --- Helfer ----------------------------------------------------------------


def load_draft(src: str | None) -> dict | None:
    """Sidecar-JSON einer archivierten Rechnung laden (für „als Vorlage öffnen")."""
    if not src:
        return None
    if Path(src).name != src or Path(src).suffix.lower() not in {".pdf", ".xml"}:
        return None
    document = output_dir() / src
    path = document.with_suffix(".json")
    issuer = current_issuer()
    revision = archive_row_revision(document, issuer)
    if path.is_symlink() or path.parent.is_symlink():
        raise MasterDataError(path)
    if not path.exists():
        return None
    draft = _read_master(path, None)
    if (not isinstance(draft, dict) or not isinstance(draft.get("invoice", {}), dict)
            or not isinstance(draft.get("buyer", {}), dict) or not isinstance(draft.get("items", []), list)
            or any(not isinstance(item, dict) for item in draft.get("items", []))):
        raise MasterDataError(path)
    # Early versions also stored standalone JSON templates. A receipt, on
    # the other hand, always requires the matching archived document.
    if not belongs_to_issuer(draft, issuer) or is_sync_conflict(document):
        raise ArchiveError("revision_conflict", "This template does not belong to this archive.")
    siblings = {document, document.with_suffix(".pdf"), document.with_suffix(".xml")}
    if "_archive" in draft or any(p.exists() or p.is_symlink() for p in siblings):
        invoice_documents.verified_documents(document, draft, issuer)
    if not revision or revision != archive_row_revision(document, issuer):
        raise ArchiveError("revision_conflict", "The template changed during loading.")
    return draft


def correction_original(source: str, *, issuer: str | None = None) -> dict | None:
    """Load a correction source only from the selected issuer's own archive."""
    if Path(source).name != source or Path(source).suffix.lower() not in {".pdf", ".xml"}:
        return None
    identity = issuer if issuer is not None else current_issuer()
    directory = issuer_output_dir(identity) if issuer is not None else output_dir()
    pdf = directory / source
    sidecar = pdf.with_suffix(".json")
    if is_sync_conflict(pdf) or not pdf.is_file() or pdf.is_symlink() or sidecar.is_symlink():
        return None
    try:
        draft = json.loads(sidecar.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None
    return draft if _correction_record(draft, identity) else None


def _correction_record(draft, identity: str) -> bool:
    """Shared eligibility check; actual correction requests always reread their source."""
    return (isinstance(draft, dict) and belongs_to_issuer(draft, identity)
            and isinstance(draft.get("invoice"), dict) and bool(draft["invoice"].get("number"))
            and isinstance(draft.get("seller"), dict) and bool(draft["seller"].get("name"))
            and isinstance(draft.get("buyer"), dict) and isinstance(draft.get("items"), list))


def invoice_seller(seller: dict | None = None) -> dict:
    if has_request_context() and g.get("revision_original"):
        return g.revision_original["seller"]
    if seller is None:
        seller = load_seller()
    if has_request_context() and g.get("correction_original") and not seller.get("name"):
        # Older retired profiles kept only a label. Recover their details from
        # the selected original, while preserving the retired marker and counter.
        return {**g.correction_original["seller"], **seller}
    return seller


def _invoice_identity(form) -> InvoiceIdentity:
    """Use only the archive context verified for this request and issuer."""
    return read_invoice_identity(
        form,
        revision=g.revision_original["invoice"] if g.get("revision_original") else None,
        correction=(g.correction_kind, g.correction_original["invoice"]) if g.get("correction_original") else None,
        sample=request.endpoint == "design_preview" and form.get("design_sample") in {"short", "long"},
    )


def _assigned_design() -> dict:
    return invoice_design.assigned_settings(invoice_design.read(SELLER_FILE.parent), current_issuer())


def _reviewed_design(form, *, exporting: bool) -> dict:
    """Render the checked snapshot. Other issuers' template edits do not affect it."""
    settings = _assigned_design()
    revisions = form.getlist("design_revision")
    # Older forms can only imply the original standard layout, both when
    # previewing and exporting. A reset must not change a legacy preview.
    if not revisions and settings == invoice_design.DEFAULT:
        return settings
    if revisions == [invoice_design.revision(settings)]:
        return settings
    raise invoice_design.DesignError("export_design_conflict" if exporting else "design_conflict", 409)


def _assemble(form, *, inputs: ValidatedInputs | None = None, design_override=None, seller_override=None):
    """Formulardaten -> (data-dict, gerendertes HTML, totals-bundle)."""
    # Only previews tolerate unfinished input. Export uses the validated snapshot.
    if inputs is None:
        items = parse_items(form)
        header, _ = read_invoice_header(form, _invoice_identity(form))
        if header is None:
            return abort(422)
    else:
        if inputs.errors or inputs.header is None:
            raise ValueError("Expected validated invoice inputs")
        items = inputs.items
        header = inputs.header
    seller = invoice_seller() if seller_override is None else seller_override
    inv_lang = form.get("language", "") or get_ui_lang(request)
    inv = {
        **header.invoice_fields(inv_lang),
        "language": inv_lang,
        "note": form.get("note", "").strip() or None,
        "order_reference": form.get("order_reference", "").strip() or None,
        "bank_account": form.get("bank_account", ""),
    }
    # The designer supplies its validated draft, export its checked snapshot.
    # Ordinary previews read the current settings and compare the editor token.
    design = design_override if design_override is not None else _reviewed_design(form, exporting=inputs is not None)
    if design != invoice_design.DEFAULT:
        inv["design"] = design
    buyer = buyer_from_form(form)
    bank = select_account(seller, inv["bank_account"], strict=True)
    if bank:
        inv["bank_account"] = account_key(bank)
    data = {"seller": seller, "buyer": buyer, "invoice": inv, "items": items, "bank": bank}

    try:
        html, (line_total, discount, tax_basis, tax_total, grand_total, treatment) = \
            render_invoice_preview(seller, buyer, inv, items, mode=form.get("_full") or "")
        prepaid, due_amount = payment_amounts(grand_total, inv["prepaid"])
    except ArithmeticError:
        # Valid individual inputs may exceed the supported range in aggregate.
        if inputs is not None:
            raise  # Export restores the submitted form and highlights the field.
        abort(Response(translate(get_ui_lang(request))["input_number_range"], status=422, mimetype="text/plain"))
    totals = {
        "line_total": line_total,
        "discount": discount,
        "tax_basis": tax_basis,
        "tax_total": tax_total,
        "grand_total": grand_total,
        "prepaid": prepaid,
        "due_amount": due_amount,
        "treatment_label": loc(treatment["label"], get_ui_lang(request)),
    }
    return data, html, totals


app.jinja_env.filters.update(price=price_filter, money=money_filter, datefmt=datefmt_filter, qtyfmt=qtyfmt_filter)


def _summary_key(path: Path) -> tuple[int, ...] | None:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        return None
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


_SUMMARY_LIMIT = 2048
_summary_lock = threading.Lock()
_SummaryEntry = tuple[tuple[int, ...], dict | None]
_summary_cache: OrderedDict[Path, _SummaryEntry] = OrderedDict()


def _archive_summary(path: Path, key: tuple[int, ...]) -> dict | None:
    """Read-only display fields. Never use these for publishing or checking a document."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    if _summary_key(path) != key:
        raise OSError("Archive metadata changed during read")
    if not isinstance(raw, dict):
        return None

    def fields(record, names):
        if not isinstance(record, dict):
            return None
        return {name: record[name] for name in names if name in record}

    # Keep neither the logo and design snapshot nor free-text line descriptions.
    items = raw.get("items")
    data: dict[str, Any] = {
        "_document_hashes": invoice_documents.display_hashes(path, raw),
        "invoice": fields(raw.get("invoice"), ("number", "issue_date", "currency", "profile",
                                              "prepaid", "doc_type", "ref_number",
                                              "tax_treatment", "discount", "discount_type")),
        "items": [fields(item, ("quantity", "unit_price", "item_discount", "item_discount_type"))
                  for item in items] if isinstance(items, list) else None,
        "seller": fields(raw.get("seller"), ("name",)),
        "buyer": fields(raw.get("buyer"), ("name", "country")),
    }
    if "_archive" in raw:
        receipt = raw["_archive"]
        data["_archive"] = fields(receipt, ("created_at", "fingerprint", "revision_id", "revised_at"))
        # Older metadata may only contain a timestamp. Distinguish it from
        # billing data that failed an actual receipt check.
        data["_invalid_receipt"] = (data["_document_hashes"] == {} and isinstance(receipt, dict)
                                    and ("fingerprint" in receipt or "sha256" in receipt))
    if "issuer_id" in raw:
        data["issuer_id"] = raw["issuer_id"]
    return data


def _summary_for_scan(path: Path, additions: dict[Path, _SummaryEntry]) -> dict | None:
    key = _summary_key(path)
    if key is None:
        return None
    with _summary_lock:
        cached = _summary_cache.get(path)
        if cached is not None and cached[0] == key:
            _summary_cache.move_to_end(path)
            return cached[1]
    data = _archive_summary(path, key)
    if len(additions) < _SUMMARY_LIMIT:
        additions[path] = (key, data)
    return data


# --- Routen ----------------------------------------------------------------
def _scan_archive(issuer: str | None, additions: dict[Path, _SummaryEntry]) -> list[tuple[Path, dict | None]]:
    """Rescan the directory on each request, reusing unchanged summaries."""
    directory = issuer_output_dir(issuer) if issuer is not None else output_dir()
    cache = g.setdefault("archive_records", {})
    if directory not in cache:
        rows = []
        # Snapshot before reading the displayed data. External sync can
        # replace a file while we validate the inventory or paginate rows.
        revisions = g.setdefault("archive_revisions", {})
        for document in archive_documents(directory):
            revisions[document] = archive_row_revision(document, issuer or current_issuer())
            sidecar = document.with_suffix(".json")
            data = None
            try:
                data = _summary_for_scan(sidecar, additions)
            except FileNotFoundError:
                pass
            except (ValueError, OSError):
                logger.warning("Cannot read archive metadata: %s", sidecar.name)
            rows.append((document, data))
        cache[directory] = rows
    return cache[directory]


def _archives_by_issuer(issuers: Iterable[str | None]) -> dict[str | None, list[tuple[Path, dict | None]]]:
    # Defer eviction until all selected issuers have used their hits. Publishing
    # each directory separately can evict the next directory on every request.
    additions: dict[Path, _SummaryEntry] = {}
    records = {issuer: _scan_archive(issuer, additions) for issuer in issuers}
    with _summary_lock:
        for path, entry in additions.items():
            _summary_cache[path] = entry
            _summary_cache.move_to_end(path)
            if len(_summary_cache) > _SUMMARY_LIMIT:
                _summary_cache.popitem(last=False)
    return records


def archive_records(issuer: str | None = None) -> list[tuple[Path, dict | None]]:
    return _archives_by_issuer([issuer])[issuer]


def _record_number(data: dict | None) -> str:
    invoice = (data or {}).get("invoice")
    number = invoice.get("number") if isinstance(invoice, dict) else None
    return number.strip() if isinstance(number, str) else ""


def _is_cancellation(record: dict | None) -> bool:
    invoice = (record or {}).get("invoice")
    return isinstance(invoice, dict) and invoice.get("doc_type") == "381"


def used_invoice_numbers() -> list[str]:
    """Reserve pending exports too, even though they are hidden from archive_records."""
    pending = pending_invoice_number(output_dir())
    numbers = {number for document, data in archive_records()
               if (number := _record_number(data) or legacy_document_number(document))}
    if pending:
        numbers.add(pending)
    return sorted(with_history_numbers(output_dir(), numbers))


def archived_invoices() -> list[dict]:
    """References and complete adjustment-editor links for the selected issuer."""
    rows = []
    counts: Counter[str] = Counter()
    scope = issuer_scope()
    for document, data in archive_records():
        number = _record_number(data)
        # A conflicting sidecar cannot release the number reserved by the
        # filename. Count both claims once per document, in filename form
        # (TR-1/02 and Invoice_TR-1_02.pdf), before filtering unusable rows.
        counts.update({safe_name(value) for value in (number, legacy_document_number(document)) if value})
        if (not number or data is None or not belongs_to_issuer(data, current_issuer())
                or data.get("_document_hashes") == {}):
            continue
        issue = data["invoice"].get("issue_date")
        if issue and not isinstance(issue, str):
            continue
        row: dict = {"number": number, "date": issue or ""}
        if _is_cancellation(data):
            row["is_cancellation"] = True
        if _correction_record(data, current_issuer()):
            action = _archive_action(document, current_issuer(), scope)
            row.update({kind: url_for("index", correction_source=document.name, doc_type=kind, revision_ticket=None,
                                      **action)
                        for kind in REFERENCE_TYPES if kind != "381" or not row.get("is_cancellation")})
        rows.append(row)
    # A synced duplicate must never silently select the wrong buyer or amount.
    # The archive still lets the user open a specific document by filename.
    return sorted((row for row in rows if counts[safe_name(row["number"])] == 1),
                  key=lambda row: (row["date"], row["number"]), reverse=True)


DEFAULT_TERM_DAYS = 14  # Standard-Zahlungsziel für neue Kunden (pro Kunde änderbar)


def _correction_snapshot(original: dict, scope: str) -> tuple[str, dict[str, str]]:
    try:
        path = output_dir() / g.correction_source
        contents = invoice_documents.verified_documents(path, original, current_issuer())
        return correction_snapshot(path, original, current_issuer(), scope, contents)
    except (OSError, ValueError) as exc:
        raise ArchiveError("revision_conflict", "Cannot read the correction source.") from exc


def _correction_revision() -> str:
    if not g.get("correction_original"):
        return ""
    if "correction_revision" not in g:
        g.correction_revision, g.correction_files = _correction_snapshot(g.correction_original, issuer_scope())
    return g.correction_revision


@app.route("/")
def index(submitted_form=None, master_conflict=False, form_errors=None, correction_conflict=False,
          validation_errors=None, validation_intro=None, design_error=None):
    profile_scope = g.output_scope if "output_scope" in g else _profile_output_scope()
    seller = invoice_seller()
    archive_ready = profile_scope != "" and _data_dir_ready(seller_file().parent)
    numbers = used_invoice_numbers() if archive_ready else []
    profiles = issuer_profiles(include_deleted=True)
    today = date.today()
    defaults: dict[str, str | bool] = {
        "number": suggest_invoice_number(seller, numbers) if archive_ready else "",
        "issue_date": today.isoformat(),
        "due_date": (today + timedelta(days=DEFAULT_TERM_DAYS)).isoformat(),
    }
    draft = load_draft(request.args.get("from"))
    # Both the template above and any verified correction in g must still
    # belong to the archive row that was selected before these reads.
    if request.endpoint == "index" and (request.args.get("from") or g.get("correction_original")):
        _guard_archive_action()
    if g.get("correction_original") or g.get("revision_original"):
        identity = _invoice_identity(defaults)
        draft = g.revision_original if identity.is_revision else g.correction_original
        defaults.update({key: value or "" for key, value in identity.invoice_fields().items()})
        defaults["due_date"] = draft["invoice"].get("due_date") or ""
        if identity.is_revision:
            defaults["issue_date"] = draft["invoice"].get("issue_date") or ""
    # Render saved references expanded immediately, including after a rejected
    # export. Submitted values take precedence so removing a reference stays removed.
    defaults["order_reference"] = (submitted_form.get("order_reference", "") if submitted_form is not None
                                   else (draft or {}).get("invoice", {}).get("order_reference")) or ""
    # Keep old template notes visible and editable when starting a fresh invoice.
    # Explicitly cleared/submitted and archived values always take precedence.
    try:
        design = _assigned_design()
        design_revision = invoice_design.revision(design)
        defaults["closing_note"] = design["closing_note"]
    except invoice_design.DesignError as error:
        # Keep the draft editable even with an unreadable template store.
        design_revision = ""
        design_error = error.code
        defaults["closing_note"] = ""
    if submitted_form is not None:
        defaults["closing_note"] = submitted_form.get("closing_note", "")
    elif draft is not None:
        defaults["closing_note"] = draft.get("invoice", {}).get("closing_note") or ""
    # Erststart: noch kein Datenordner gewählt UND keine Stammdaten -> beim ersten
    # Öffnen aktiv nach dem Speicherort fragen (Vorschlag: sichtbarer Dokumente-Ordner
    # statt des versteckten Application-Support-Standards).
    config = _load_app_config()
    if config is None:
        return _config_recovery()
    first_run = not TEST_MODE and "data_dir" not in config and not SELLER_FILE.exists()
    active_profiles = [p for p in profiles if not p["deleted"]]
    page = render_template(
        "form.html",
        seller=seller,
        seller_revision=seller_revision(seller),
        design_revision=design_revision,
        default_design_revision=invoice_design.revision(invoice_design.DEFAULT),
        design_error=design_error,
        correction_revision=_correction_revision(),
        can_cancel=not _is_cancellation(g.get("correction_original")),
        correction_conflict=correction_conflict,
        archive_ready=archive_ready,
        pending_review=(pending_invoice_number(output_dir(), changed_since=seller_revision(load_seller()))
                        if archive_ready and (output_dir() / ".archive-pending").is_dir() else None),
        issuers=active_profiles,
        retired_issuers=[p for p in profiles if p["deleted"]],
        default_issuer_id=default_issuer(active_profiles),
        issuer_scope=issuer_scope(),
        output_scope=profile_scope,
        treatments=TAX_TREATMENTS,
        buyer_states=BUYER_STATES,
        defaults=defaults,
        customers=load_customers(),
        units=UNITS,
        draft=draft,
        submitted_form=submitted_form.to_dict(flat=False) if submitted_form is not None else None,
        master_conflict=master_conflict,
        form_errors=form_errors or [],
        validation_errors=validation_errors,
        validation_intro=validation_intro,
        used_numbers=numbers,
        ref_invoices=archived_invoices(),
        first_run=first_run,
        show_whats_new=not first_run,
        suggested_data_dir=str(Path.home() / "Documents" /
                               ("eRechnung Beta" if sys.platform == "win32" and app.config.get("DESKTOP") else "eRechnung")),
        can_browse=can_browse_folder(app.config),
    )
    if request.endpoint == "index":
        try:
            if (issuer_store.issuer_scope(SELLER_FILE.parent) != g.editor_scope
                    or _profile_output_scope() != profile_scope):
                return _stale_editor()
        except OSError:
            return _unavailable_folder()
    return page


@app.route("/settings", methods=["POST"])
def settings():
    result, status = save_seller_form()
    # Per fetch (JS): kein Redirect/Reload -> Scrollposition bleibt, Toast statt Banner.
    if request.headers.get("X-Requested-With") == "fetch" or status != 200:
        return result, status
    flash(result["message"], "ok")
    return redirect(url_for("index"))


@app.route("/settings/autosave", methods=["POST"])
def settings_autosave():
    """Stammdaten beim Tippen sichern (ohne Redirect/Flash)."""
    result, status = save_seller_form()
    if status != 200:
        return result, status
    return "", 204, {"X-Seller-Revision": result["revision"]}


@app.route("/customers/autosave", methods=["POST"])
def customers_autosave():
    """Kunden beim Tippen sichern. prev_name erlaubt Umbenennen ohne Duplikat."""
    buyer = buyer_from_form(request.form)
    if not buyer["name"]:
        return ("", 204)
    upsert_customer(buyer, previous_customer_name(request.form))
    return {"name": buyer["name"], "customer": buyer}


@app.route("/customers/items/save", methods=["POST"])
def customers_items_save():
    """Aktuelle Rechnungspositionen beim ausgewählten Kunden speichern (AJAX)."""
    name = request.form.get("buyer_name", "").strip()
    ui = translate(get_ui_lang(request))
    if not name:
        return {"ok": False, "error": "no_name", "message": ui["customer_name_missing"]}, 400
    inputs = validate_invoice_inputs(request.form, items_only=True)
    if inputs.errors:
        return {"ok": False, "error": "invalid_items", "message": ui["input_check_fields"],
                "errors": [dict(error, message=ui[error["key"]]) for error in inputs.errors]}, 422
    items = inputs.items
    if not items:
        return {"ok": False, "error": "no_items", "message": ui["need_item"]}, 400
    saved = save_customer_items(name, items, buyer_from_form(request.form), previous_customer_name(request.form))
    return {"ok": True, "name": name, "items": saved, "customers": load_customers()}


@app.route("/customers/save", methods=["POST"])
def customers_save():
    buyer = buyer_from_form(request.form)
    ui = translate(get_ui_lang(request))
    is_fetch = request.headers.get("X-Requested-With") == "fetch"
    if not buyer["name"]:
        msg = ui["customer_name_missing"]
        if is_fetch:
            return {"ok": False, "message": msg}
        flash(msg, "err")
        return redirect(url_for("index"))
    upsert_customer(buyer, previous_customer_name(request.form))
    msg = ui["customer_saved"].replace("{name}", buyer["name"])
    # Per fetch (JS): kein Redirect/Reload -> Scrollposition bleibt, Toast statt Banner;
    # aktualisierte Kundenliste mitliefern, damit die Combobox frisch bleibt.
    if is_fetch:
        return {"ok": True, "message": msg, "customers": load_customers()}
    flash(msg, "ok")
    return redirect(url_for("index"))


@app.route("/customers/delete", methods=["POST"])
def customers_delete():
    name = request.form.get("buyer_name", "").strip()
    customers = load_customers()
    match = next(
        (c for c in customers if c.get("name", "").strip().lower() == name.lower()),
        None,
    ) if name else None
    ui = translate(get_ui_lang(request))
    is_fetch = request.headers.get("X-Requested-With") == "fetch"
    if match:
        customers.remove(match)
        save_customers(customers)
        msg, ok = ui["customer_deleted"].replace("{name}", match["name"]), True
    else:
        msg, ok = ui["customer_not_found"], False
    # Per fetch (JS): kein Reload -> Scrollposition bleibt, Toast; frische Kundenliste mit.
    if is_fetch:
        return {"ok": ok, "message": msg, "customers": load_customers()}
    flash(msg, "ok" if ok else "err")
    return redirect(url_for("index"))


@app.route("/preview-html", methods=["POST"])
def preview_html():
    """Live-HTML-Vorschau (gleiches Layout wie das PDF), für das Panel rechts."""
    _, html, _ = _assemble(request.form)
    return html


def _design_issuer():
    seller = load_seller()
    return {"id": current_issuer(), "has_logo": bool(seller.get("logo")),
            "logo": seller.get("logo", ""), "revision": seller_revision(seller)}


def _design_response(state):
    profiles = issuer_profiles(include_deleted=True)
    ui = translate(get_ui_lang(request))
    assigned = state["assignments"].get(current_issuer(), "standard")
    templates = [{"id": identity, "name": ui["design_" + identity.split("-")[0]],
                  "description": ui["design_preset_" + identity.split("-")[0]],
                  "settings": settings, "bundled": True, "used_by": []}
                 for identity, settings in invoice_design.BUNDLED.items()]
    # Offer legacy presets only to their issuer. The 1.5.1 footer switch
    # still needs its exact 1.6.0 target when newer layouts are available.
    if assigned in invoice_design.UPGRADED_PRESETS:
        templates.append({"id": assigned, "name": ui["design_" + assigned.split("-")[0]],
                          "description": ui["design_legacy_footer_hint"],
                          "settings": invoice_design.LEGACY_BUNDLED[assigned], "bundled": True,
                          "successor": invoice_design.UPGRADED_PRESETS[assigned], "used_by": []})
    if assigned in ("clear-v1", "clear-v2"):
        templates.append({"id": "clear-v2", "name": ui["design_clear"] + " · 1.6.0",
                          "description": ui["design_legacy_footer_hint"],
                          "settings": invoice_design.LEGACY_BUNDLED["clear-v2"], "bundled": True, "used_by": []})
    for identity, template in state["templates"].items():
        templates.append({**template, "settings": invoice_design.validate_settings(template["settings"]), "id": identity, "used_by": [
            {"id": profile["id"], "label": profile["label"]} for profile in profiles
            if state["assignments"].get(profile["id"]) == identity
        ]})
    return {"templates": templates, "assigned": assigned,
            "issuer": _design_issuer(),
            "assigned_revision": invoice_design.revision(invoice_design.assigned_settings(state, current_issuer())),
            "revision": invoice_design.revision(state), "scope": issuer_scope()}


@app.errorhandler(invoice_design.DesignError)
def _design_error(error):
    if request.endpoint == "generate":
        return index(submitted_form=request.form, design_error=error.code), error.status
    return {"error": translate(get_ui_lang(request))[error.code]}, error.status


@app.route("/designs")
def design_state():
    response = app.json.response(_design_response(invoice_design.read(SELLER_FILE.parent)))
    response.headers["Cache-Control"] = "no-store"
    return response


@app.route("/designs/save", methods=["POST"])
def design_save():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        raise invoice_design.DesignError()
    if payload.get("scope") != issuer_scope():
        raise invoice_design.DesignError("design_conflict", 409)
    state = invoice_design.read(SELLER_FILE.parent)
    updated = invoice_design.changed_state(state, payload, current_issuer())
    try:
        _write_json(SELLER_FILE.parent / invoice_design.FILE_NAME, updated)
    except OSError as exc:
        code = "design_delete_failed" if payload.get("action") == "delete" else "design_save_failed"
        raise invoice_design.DesignError(code, 500) from exc
    result = _design_response(updated)
    # The designer can edit a shared template from a different issuer. Only
    # advance the invoice editor if this operation affected its own design.
    editor = payload.get("editor_issuer")
    if isinstance(editor, str):
        before = invoice_design.assigned_settings(state, editor)
        after = invoice_design.assigned_settings(updated, editor)
        if before != after:
            result["editor_change"] = {"before": invoice_design.revision(before), "after": invoice_design.revision(after)}
    return result


@app.route("/designs/logo", methods=["POST"])
def design_logo_save():
    """Change only the selected issuer's logo, independently of its template."""
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        raise invoice_design.DesignError()
    seller = load_seller()
    if payload.get("scope") != issuer_scope() or payload.get("revision") != seller_revision(seller):
        raise invoice_design.DesignError("design_conflict", 409)
    logo = invoice_design.validate_logo(payload.get("logo"))
    if logo != seller.get("logo", ""):
        updated = seller | {"logo": logo}
        ui = translate(get_ui_lang(request))
        confirm_change(ui["design_logo_issuer"], ui["design_logo_change"], seller, updated, change_details(seller, updated))
        try:
            save_seller(updated)
        except OSError as exc:
            raise invoice_design.DesignError("design_logo_save_failed", 500) from exc
    return {"issuer": _design_issuer()}


@app.route("/designs/preview", methods=["POST"])
def design_preview():
    if request.form.get("design_scope") != issuer_scope():
        raise invoice_design.DesignError("design_conflict", 409)
    try:
        settings = invoice_design.validate_settings(json.loads(request.form.get("design", "")))
    except (ValueError, TypeError) as exc:
        raise invoice_design.DesignError() from exc
    form = request.form.copy()
    # Work on a preview copy, including the archived logo when editing a revision.
    seller = invoice_seller().copy()
    logo = invoice_design.preview_logo(form.get("design_logo", "issuer"))
    placeholder = settings["header"] == "split" and logo is None and not seller.get("logo")
    if placeholder:
        seller["logo"] = invoice_design.preview_logo("wide")
    elif logo is not None:
        seller["logo"] = logo
    if form.get("design_sample") in {"short", "long"}:
        english = form.get("language") == "en"
        for key, value in {
            "number": "2026-001", "buyer_name": "Nordlicht Studio · " + ("Example" if english else "Beispiel"),
            "buyer_address_line": "Musterstraße 12", "buyer_postcode": "10115", "buyer_city": "Berlin",
            "buyer_country": "DE", "buyer_contact": "", "buyer_vat_id": "", "buyer_reference": "",
            "doc_type": "380", "ref_number": "", "ref_date": "", "tax_treatment": "de_19",
            "order_reference": "", "service_start": "", "service_end": "",
            "discount": "0", "prepaid": "0", "note": "", "closing_note": "", "currency": "EUR",
        }.items():
            form[key] = value
        if form.get("design_sample_extra") == "1":
            seller["address_line"] = "An der Alten Musterwerkstatt 123–125, Hinterhaus, 3. Obergeschoss"
            for key, value in {
                "buyer_address_line": "Bürgermeister-Friedrich-Wilhelm-Straße 47, Gebäude B, 2. Obergeschoss",
                "buyer_reference": "PROJECT-2026-0042", "order_reference": "ORDER-2026-0187",
                "ref_number": "2026-042", "ref_date": "2026-11-02",
                "service_start": "2026-11-01", "service_end": "2026-11-30",
            }.items():
                form[key] = value
        count = 32 if form.get("design_sample") == "long" else 3
        form.setlist("description", [("Design and implementation" if english else "Konzeption und Gestaltung") + f" · {i + 1}" for i in range(count)])
        for key, value in {"quantity": "2", "unit": "HUR", "unit_price": "95", "item_start": "", "item_end": "", "item_discount": "0"}.items():
            form.setlist(key, [value] * count)
    form["_full"] = "designer"
    _, html, _ = _assemble(form, design_override=settings, seller_override=seller)
    if request.form.get("design_pdf") == "1":
        return Response(render_html_pdf(html), mimetype="application/pdf")
    if request.form.get("design_pages") == "1":
        response = Response(render_template('designer_pages.html', preview=designer_preview.paginated_preview(html),
                            settings=settings, logo_placeholder=placeholder,
                            preview_id=secrets.token_urlsafe(12), language=form.get('language', 'de'),
                            t=translate(get_ui_lang(request))), mimetype='text/html')
        response.headers['Cache-Control'] = 'no-store'
        return response
    return html


@app.route("/preview", methods=["POST"])
def preview():
    """Volles ZUGFeRD-PDF (mit eingebettetem XML) inline – wird NICHT archiviert.
    Genutzt vom Build-Selbsttest (desktop.py _selftest), der das eingebettete XML
    extrahiert und validiert; daher kein toter Code."""
    data, html, _ = _assemble(request.form)
    if not data["items"]:
        msg = translate(get_ui_lang(request))["need_item"]
        return Response(
            f"<!doctype html><meta charset='utf-8'>"
            f"<body style='font:15px sans-serif;padding:40px;color:#b91c1c'>{msg}</body>",
            status=400,
            mimetype="text/html",
        )
    if data["invoice"]["currency"] is None:
        return Response(translate(get_ui_lang(request))["input_currency_invalid"], status=422, mimetype="text/plain")
    if any(item["unit_price"] is None for item in data["items"]):
        return Response(translate(get_ui_lang(request))["input_number_invalid"], status=422, mimetype="text/plain")
    xml = build_xml(data)
    pdf = build_pdf(html, xml)
    return Response(
        pdf,
        mimetype="application/pdf",
        headers={"Content-Disposition": 'inline; filename="vorschau.pdf"'},
    )


@app.route("/preview-pdf", methods=["POST"])
def preview_pdf():
    """Visuelle PDF-Vorschau (ohne ZUGFeRD-XML-Einbettung) für die ausgeklappte
    Ansicht – zeigt die echten Seitenumbrüche, deutlich schneller als die volle
    Erzeugung (die Seitenumbrüche sind identisch; nur das XML fehlt). Rendert auch
    ohne Positionen das Template (wie die Mini-Vorschau)."""
    try:
        _, html, _ = _assemble(request.form)
        pdf = render_html_pdf(html)  # gemeinsamer Renderpfad mit build_pdf
    except Exception:
        logger.debug("preview_pdf render failed (meist unvollständige Eingabe)", exc_info=True)
        # Unvollständige/fehlerhafte Eingaben (z. B. beim Tippen) -> kein 500,
        # sondern eine schlichte Meldung; der Client zeigt ohnehin „keine Vorschau".
        msg = translate(get_ui_lang(request))["no_preview"]
        return Response(
            f"<!doctype html><meta charset='utf-8'>"
            f"<body style='font:15px sans-serif;padding:40px;color:#888'>{msg}</body>",
            status=400,
            mimetype="text/html",
        )
    return Response(
        pdf,
        mimetype="application/pdf",
        headers={"Content-Disposition": 'inline; filename="vorschau.pdf"'},
    )


@app.errorhandler(BankSelectionError)
def bank_selection_error(error):
    message = translate(get_ui_lang(request))["bank_choose_again"]
    if request.endpoint == "generate":
        flash(message, "err")
        return index(submitted_form=request.form), 422
    return {"ok": False, "message": message}, 422


_PROFILE_NAMES = {"en16931": "ZUGFeRD (EN 16931)", "xrechnung": "XRechnung"}


def _document_xml(raw: bytes, *, is_xml: bool, label: str) -> bytes | None:
    if is_xml:
        return raw
    try:
        return extract_xml_from_pdf(raw)
    except Exception:  # A damaged PDF must fail validation without crashing the request.
        logger.warning("extract_xml_from_pdf failed for %s", label, exc_info=True)
        return None


def _check_reused_document(path: Path, revision: str, generated_xml: bytes,
                           checked: document_validation.DocumentValidation) -> document_validation.DocumentValidation:
    """Only reuse the check if the original invoice contains the very same XML."""
    issuer = current_issuer()
    if (not revision or path.parent.is_symlink() or path.is_symlink() or not path.is_file()
            or archive_row_revision(path, issuer) != revision):
        raise OSError("Archived invoice changed before validation")
    xml = _document_xml(path.read_bytes(), is_xml=path.suffix.lower() == ".xml", label=path.name)
    if xml != generated_xml:
        checked = document_validation.check_xml(xml, expected_profile=checked.expected_profile)
    if archive_row_revision(path, issuer) != revision:
        raise OSError("Archived invoice changed during validation")
    return checked


def _xml_messages(checked: document_validation.DocumentValidation) -> list[str]:
    if checked.missing_xml:
        return [translate(get_ui_lang(request))["validation_missing_xml"]]
    return list(checked.xsd_messages)


def _failed_export(checked: document_validation.DocumentValidation, *, archived_file: str | None = None):
    # Keep the draft and diagnostics together. Large validator reports do
    # not belong in the session cookie or a transient notification.
    lang = get_ui_lang(request)
    ui = translate(lang)
    messages = _xml_messages(checked)
    if checked.profile_mismatch and checked.expected_profile is not None:
        key = "validation_profile_mismatch" if archived_file else "export_profile_mismatch"
        messages.append(ui[key].format(profile=_PROFILE_NAMES[checked.expected_profile]))
    sch = checked.sch or {}
    rules = sch.get("errors", [])
    messages.extend(localize_rule(msg, lang) for msg in rules)
    if sch.get("error"):
        messages.append(sch["error"])
    elif checked.sch and not sch.get("available"):
        messages.append(ui["val_sch_unavailable"])
    field_errors = []
    if not archived_file and any("BR-CL-04" in msg for msg in rules):
        field_errors.append({"field": "currency", "index": 0, "message": ui["input_currency_invalid"]})
    intro = ui["archive_retry_failed"].format(filename=archived_file) if archived_file else None
    return index(submitted_form=request.form, form_errors=field_errors, validation_intro=intro,
                 validation_errors=messages or [ui["input_xml_invalid"]]), 422


@app.route("/generate", methods=["POST"])
def generate():
    from lxml.etree import XMLSyntaxError

    ui = translate(get_ui_lang(request))
    if "_restore_draft" in request.form:
        return index(submitted_form=request.form)
    if g.get("recovery_only") or g.get("recovered_number"):
        # Recovery is a separate action. Keep this draft open for review.
        completed = g.get("recovered_number") and "_review_pending" in request.form
        if request.headers.get("X-Requested-With") == "fetch":
            if completed:
                return {"ok": True, "message": ui["recover_done"].format(number=g.recovered_number),
                        "ref_invoices": archived_invoices(), "used_numbers": used_invoice_numbers()}
            return {"ok": False, "message": ui["recover_gone"]}, 409
        return index(submitted_form=request.form), 200 if completed else 409
    # Keep one snapshot from review through rendering. A retired issuer may
    # supply only a marker, so compare the raw file again at publication.
    if not _data_dir_ready(seller_file().parent):
        return index(submitted_form=request.form), 409
    expected_seller = None if g.get("revision_original") else load_seller()
    verified_seller = invoice_seller(expected_seller)
    master_changed = request.form.get("seller_revision") != seller_revision(verified_seller)
    # _select_issuer reread the source under the same lock as publication. Do
    # not rebind an old draft to a revised original without explicit approval.
    if g.get("correction_original") and request.form.get("correction_revision") != _correction_revision():
        draft = request.form.copy()
        draft.pop("correction_revision", None)
        return index(submitted_form=draft, correction_conflict=True, master_conflict=master_changed), 409
    # Keep conflict detection ahead of input errors: an invalid amount must not
    # silently refresh the issuer revision and conceal an external master edit.
    if master_changed:
        return index(submitted_form=request.form, master_conflict=True), 409
    verified_design = _reviewed_design(request.form, exporting=True)

    def invalid_form(message, errors=None):
        flash(message, "err")
        return index(submitted_form=request.form, form_errors=errors), 422

    identity = _invoice_identity(request.form)
    inputs = validate_invoice_inputs(request.form, identity=identity)
    if inputs.errors:
        return invalid_form(ui["input_check_fields"], [dict(error, message=ui[error["key"]]) for error in inputs.errors])
    try:
        data, html, totals = _assemble(request.form, inputs=inputs, seller_override=verified_seller,
                                       design_override=verified_design)
    except ArithmeticError:
        return invalid_form(ui["input_number_range"],
                            [{"field": "unit_price", "index": 0, "message": ui["input_number_range"]}])
    seller = data["seller"]
    if not data["items"]:
        return invalid_form(ui["need_item"], [{"field": "description", "index": 0, "message": ui["need_item"]}])
    if data["invoice"]["tax_treatment"] in ("eu_reverse", "non_eu") and not data["buyer"].get("vat_id"):
        return invalid_form(ui["need_buyer_vat"], [{"field": "buyer_vat_id", "index": 0, "message": ui["need_buyer_vat"]}])
    if reference_error := identity.reference_error():
        field, key = reference_error
        return invalid_form(ui[key], [{"field": field, "index": 0, "message": ui[key]}])
    inv = data["invoice"]
    requested_profile = inv["profile"]
    is_xr = requested_profile == "xrechnung"
    if is_xr:
        missing = xrechnung_missing(seller, data["buyer"])
        if missing:
            fields = {"xr_seller_phone": "phone", "xr_seller_email": "email",
                      "xr_buyer_email": "buyer_email", "xr_buyer_ref": "buyer_reference"}
            return invalid_form(ui["need_xrechnung"] + " " + ", ".join(ui[k] for k in missing),
                                [{"field": fields[k], "index": 0, "message": ui["input_required"]} for k in missing])

    # Review implicit customer changes before publishing any invoice files.
    previous = previous_customer_name(request.form)
    before = load_customers()
    reuse_only = False
    try:
        customers = prepare_customer_update(data["buyer"], previous, existing=before)
    except CustomerSelectionMissing:
        # A confirmed export may already have renamed this customer. Allow the
        # old form only to retrieve that exact invoice, without a customer write.
        if prepare_customer_update(data["buyer"], existing=before) != before:
            raise
        reuse_only = True
    else:
        confirm_customer_changes(customers, before)

    try:
        xml = build_xml(data)
    except (ValueError, XMLSyntaxError):
        # XML-incompatible characters and schema errors must leave the entire
        # draft editable, without exposing library diagnostics or customer data.
        return invalid_form(ui["input_xml_invalid"])
    # Check the profile before embedding the XML.
    ruleset = validation_ruleset()
    checked = document_validation.check_xml(xml, expected_profile=requested_profile)
    if not checked.ok:
        return _failed_export(checked)

    if is_xr:
        # The standalone XML is the invoice. The PDF is a viewing copy.
        pdf = render_html_pdf(html)
    else:
        pdf = build_pdf(html, xml)
        # The hybrid PDF must contain the exact bytes that passed validation.
        if _document_xml(pdf, is_xml=False, label="export") != xml:
            return index(submitted_form=request.form, validation_errors=[ui["archive_xml_mismatch"]]), 422

    validation_save_failed = False
    customer_save_failed = False
    try:
        archived = archive_invoice(dict(data, issuer_id=current_issuer()), pdf, xml, output_dir(), seller_file(),
                                   lock_directory=SELLER_FILE.parent, expected_seller=expected_seller,
                                   expected_output_scope=g.output_scope,
                                   allow_inactive=bool(g.get("correction_original")),
                                   correction_files=g.get("correction_files"),
                                   revision=g.get("revision_grant"), reuse_only=reuse_only)
    except ArchiveError as exc:
        if exc.code == "retry_missing":
            raise CustomerSelectionMissing from exc
        if exc.code == "cancel_cancellation":
            message = ui[exc.code]
            return invalid_form(message, [{"field": "ref_number", "index": 0, "message": message}])
        raise
    except (OSError, ValueError) as exc:
        logger.exception("Invoice could not be archived")
        raise ArchiveError("archive_io", str(exc)) from exc
    filename = archived["filename"]
    reused = archived["reused"]
    xml_filename = str(Path(filename).with_suffix(".xml")) if is_xr else None
    document = output_dir() / (xml_filename or filename)
    if reused:
        try:
            original = _check_reused_document(document, archived["archive_revision"], xml, checked)
        except OSError:
            flash(ui["archive_changed"], "err")
            return index(submitted_form=request.form), 409
        if not original.ok:
            return _failed_export(original, archived_file=document.name)
    else:
        validation_save_failed = not _remember_validation(document, xml if is_xr else pdf, ruleset, checked)
    # A later profile sync must not change the issuer or hide a committed receipt.
    g.receipt_seller = verified_seller
    # Only update customer data after a successful final archive operation.
    customer_conflict = False
    try:
        if not reuse_only:
            customer_conflict = not _save_reviewed_customer(data["buyer"], previous, before)
    except (OSError, MasterDataError):
        # Publication is already committed. Keep its success, links and number
        # visible; a failed customer update must not invite another invoice.
        logger.warning("Invoice archived, but customer update failed", exc_info=True)
        customer_save_failed = True

    return render_template(
        "result.html",
        action={"issuer": current_issuer(), "scope": issuer_scope(), "archive_revision": archived["archive_revision"]},
        filename=filename,
        xml_filename=xml_filename,
        is_xrechnung=is_xr,
        inv=data["invoice"],
        buyer=data["buyer"],
        totals=totals,
        reused=reused,
        validation_save_failed=validation_save_failed,
        customer_save_failed=customer_save_failed,
        customer_conflict=customer_conflict,
    )


@app.errorhandler(ArchiveError)
def archive_error(error):
    if error.code == "invalid_seller":
        return master_data_error(MasterDataError(seller_file()))
    if error.code == "stale_seller" and request.endpoint == "generate":
        return index(submitted_form=request.form, master_conflict=True), 409
    ui = translate(get_ui_lang(request))
    if error.code == "stale_seller" and request.endpoint == "settings_autosave":
        number = pending_invoice_number(output_dir(), changed_since=seller_revision(load_seller()))
        if number:
            return {"ok": False, "pending_export": True, "message": ui["recover_notice"].format(number=number)}, 409
    if error.code == "revision_conflict" and request.endpoint == "index" and request.args.get("from"):
        return render_template("revision_error.html", title=ui["archive"], message=ui["archive_document_conflict"]), 409
    bundle_conflict = error.code == "revision_conflict" and request.endpoint == "download_zip" and error.filename
    key = {
        "number_conflict": "archive_number_conflict",
        "revision_conflict": "revision_conflict",
        "xml_conflict": "archive_unexpected_xml",
    }.get(error.code, "archive_save_failed")
    message = ui["archive_zip_conflict" if bundle_conflict else key].format(filename=error.filename)
    if request.headers.get("X-Requested-With") == "fetch":
        return {"ok": False, "message": message}, 409
    if error.code == "revision_conflict" and not g.get("revision_original"):
        title = ui["pdf_xml_download" if bundle_conflict else "revision_title"]
        return render_template("revision_error.html", title=title, message=message), 409
    flash(message, "err")
    if request.endpoint == "generate":
        return index(submitted_form=request.form), 409
    return redirect(url_for("index"))


def _archive_file(filename: str) -> Path:
    """Resolve a committed invoice file while the request holds the data lock."""
    path = output_dir() / filename
    if (path.name != filename or path.suffix.lower() not in {".pdf", ".xml"}
            or path.is_symlink() or not path.is_file()):
        abort(404)
    pending = output_dir() / ".archive-pending"
    if (pending.is_symlink() or (pending.exists() and not pending.is_dir())
            or path.stem not in {p.stem for p in archive_documents(output_dir())}):
        message = translate(get_ui_lang(request))["archive_incomplete"]
        if request.endpoint == "reveal":
            abort(app.make_response(({"ok": False, "message": message}, 409)))
        abort(Response(message, status=409, mimetype="text/plain"))
    return path


@app.route("/download/<path:filename>")
def download(filename):
    return _serve(filename, inline=False)


@app.route("/download-zip/<path:filename>")
def download_zip(filename):
    """PDF + zugehörige XRechnung-XML als ZIP (ein Klick -> beide Belege)."""
    import io
    import zipfile

    if Path(filename).suffix.lower() != ".pdf":
        abort(404)
    path = _archive_file(filename)
    data = correction_original(filename)
    if not data or data["invoice"].get("profile") != "xrechnung":
        raise ArchiveError("revision_conflict", "Invalid XRechnung metadata.", filename=path.with_suffix(".json").name)
    contents = invoice_documents.verified_documents(path, data, current_issuer())
    _guard_archive_action()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, raw in contents.items():
            z.writestr(name, raw)
    return Response(
        buf.getvalue(),
        mimetype="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{path.stem}.zip"'},
    )


def reveal_in_finder(path: Path) -> bool:
    """Final step of a desktop request, after all archive operations are complete."""
    absolute = path.absolute()
    if has_request_context():
        # Teardown tolerates an already released lock. Do not block autosaves
        # while Explorer starts or Finder waits for the selected volume.
        _unlock_data_changes()
        if not absolute.is_file() or absolute.is_symlink():
            return False
    return _show_in_file_manager(absolute)


def _show_in_file_manager(path: Path) -> bool:
    """Datei im Finder oder Windows-Explorer markieren (auch für CSV-Exporte)."""
    if sys.platform not in ("darwin", "win32"):
        return False
    import subprocess

    try:
        if sys.platform == "win32":
            from desktop_platform import reveal_windows_file
            reveal_windows_file(Path(path))
        else:
            subprocess.run(["open", "-R", str(path)], timeout=10, check=True)
    except Exception:
        logger.warning("reveal_in_finder failed for %s", path, exc_info=True)
        return False
    return True


@app.route("/reveal/<path:filename>", methods=["POST"])
def reveal(filename):
    """Datei im Finder zeigen. In der Desktop-App ersetzt das den Download –
    die Belege liegen ohnehin schon im output/-Ordner."""
    path = _archive_file(filename)
    _guard_archive_action()
    if not reveal_in_finder(path):
        return {"ok": False, "error": "failed"}
    return {"ok": True}


@app.route("/view/<path:filename>")
def view(filename):
    if Path(filename).suffix.lower() == ".xml":
        return archive_preview(filename)
    return _serve(filename, inline=True)


@app.route("/archive/preview/<path:filename>")
def archive_preview(filename):
    """Original PDF or inert XML text, independent of current invoice templates."""
    path = _archive_file(filename)
    if path.suffix.lower() == ".xml":
        raw = _read_archive_file(path)
        encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        response = app.make_response(render_template("archive_xml.html", filename=path.name,
                                                     xml=raw.decode(encoding, errors="replace")))
        response.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'self'"
        return response
    return _serve(filename, inline=True)


def _archive_delete_message(data: dict, ui: dict) -> str:
    warning = ui["change_archive_warning"]
    try:
        if not data:
            return warning
        record = _journal_record(data)
        total = money_filter(record["gross"], get_ui_lang(request))
    except (ValueError, KeyError, TypeError, AttributeError, ArithmeticError):
        return warning  # Legacy documents can lack usable invoice metadata.
    return (f'{ui["invoice_no"]}: {record["number"]} · {ui["customer"]}: {record["buyer"]} · '
            f'{ui["amount"]}: {record["currency"]} {total} · {ui["issuer"]}: {record["seller"]}\n\n{warning}')


@app.route("/archive/delete", methods=["POST"])
def archive_delete():
    """Delete an archived PDF/XML with its siblings, after explicit confirmation."""
    filename = request.form.get("filename", "")
    path = output_dir() / filename
    # Pfad-Traversal verhindern: nur einfache Dateinamen direkt im Ausgabeordner.
    if (filename and path.name == filename and path.suffix.lower() in {".pdf", ".xml"}
            and not path.is_symlink() and path.is_file()):
        ui = translate(get_ui_lang(request))
        try:
            data, hashes = invoice_revisions.capture_bundle(path.parent, filename, current_issuer(), for_deletion=True)
            # History can be missing on a partially synced device.
            if "revision_id" in data.get("_archive", {}) or invoice_revisions.versions(output_dir(), filename):
                return ui["revision_delete_protected"], 409
            _guard_archive_action()
            confirm_change(ui["confirm_delete_title"], _archive_delete_message(data, ui), hashes, None,
                           [{"label": name, "before": ui["change_exists"], "after": ui["change_deleted"]}
                            for name in hashes])
            delete_archive_bundle(path, hashes)
        except (OSError, ArchiveError) as exc:
            conflict = isinstance(exc, ArchiveError) and exc.code == "revision_conflict"
            message = ui["archive_delete_conflict" if conflict else "archive_delete_failed"]
            if request.headers.get("X-Requested-With") == "fetch":
                return {"ok": False, "message": message}, 409
            flash(message, "err")
            return render_template("validate.html", result=None, depinfo={}, **_settings_context()), 409
        flash(ui["invoice_deleted"], "ok")
    return redirect(url_for("validate"))


@app.route("/archive/revise", methods=["POST"])
def archive_revise():
    source = request.form.get("filename", "")
    # Keep the selected row even if sync replaces it during the ownership scan.
    # Direct requests without a row token must also bind to the initial files.
    document = output_dir() / source
    revision = request.args.get("archive_revision")
    if revision is None and Path(source).name == source and document.suffix in {".pdf", ".xml"} and "\0" not in source:
        revision = archive_row_revision(document, current_issuer())
    try:
        original, hashes = invoice_revisions.snapshot(output_dir(), source, current_issuer())
    except (ArchiveError, OSError, ValueError, KeyError) as exc:
        raise ArchiveError("revision_conflict", "Cannot revise this archive entry.") from exc
    if not revision or revision != archive_row_revision(document, current_issuer()):
        raise ArchiveError("revision_conflict", "The selected archive entry changed.")
    ui = translate(get_ui_lang(request))
    confirm_change(ui["revision_title"] + " · " + original["invoice"]["number"],
                   ui["revision_explain"], hashes, None, [])
    if (request.headers.get("X-Change-Acknowledged") or request.form.get("_change_acknowledged")) != "1":
        destination = url_for("index", correction_source=source, doc_type="384",
                              issuer=current_issuer(), scope=issuer_scope(), archive_revision=revision)
        if request.headers.get("X-Requested-With") == "fetch":
            return {"ok": True, "url": destination}
        return redirect(destination, code=303)
    grant = {"id": secrets.token_hex(16), "source": source, "sha256": hashes,
             "issuer": current_issuer(), "scope": issuer_scope(),
             "owner": session["change_confirmation_owner"]}
    ticket = _revision_serializer().dumps(grant)
    destination = url_for("index", revision_ticket=ticket)
    if request.headers.get("X-Requested-With") == "fetch":
        return {"ok": True, "url": destination}
    return redirect(destination, code=303)


@app.route("/archive/versions/<filename>")
def archive_versions(filename):
    try:
        history = invoice_revisions.linked_versions(output_dir(), filename, current_issuer())
        if not history.records:
            abort(404)
    except (OSError, ValueError, ArchiveError):
        abort(404)
    return render_template("archive_versions.html", filename=filename, versions=history.records,
                           incomplete=history.incomplete,
                           action=_archive_action(output_dir() / filename, current_issuer(), issuer_scope()))


@app.route("/archive/versions/<filename>/<version>/<extension>")
def archive_version_file(filename, version, extension):
    try:
        path, raw = invoice_revisions.read_version_file(output_dir(), filename, version, extension, issuer=current_issuer())
    except (OSError, ValueError, ArchiveError):
        abort(404)
    _guard_archive_action()
    return Response(raw, mimetype="application/pdf" if extension == "pdf" else "application/xml",
                    headers={"Content-Disposition": f'attachment; filename="{path.name}"'})


@app.route("/archive/versions/<filename>/<version>/<extension>/reveal", methods=["POST"])
def archive_version_reveal(filename, version, extension):
    try:
        path, _ = invoice_revisions.read_version_file(output_dir(), filename, version, extension, issuer=current_issuer())
    except (OSError, ValueError, ArchiveError):
        abort(404)
    if not reveal_in_finder(path):
        return {"ok": False}, 503
    return {"ok": True}


def _read_archive_file(path: Path) -> bytes:
    """A sync client can replace a document between the request guard and the read."""
    try:
        if path.suffix.lower() == ".xml":
            data = correction_original(path.name)
            source = csv_source(path, data) if data is not None else None
            if data is not None and source is not None:
                # Path equality can ignore case on Windows. Verify the actual
                # file before using the canonical name from an XRechnung receipt.
                if source.name != path.name and lower_suffix_alias(path) != source:
                    abort(404)
                # The XML is the invoice. An annotated PDF view copy must not
                # prevent downloading the original, independently verified XML.
                if data["invoice"].get("profile") != "xrechnung" and path.with_suffix(".pdf").exists():
                    abort(404)
                raw = invoice_documents.verified_documents(source, data, current_issuer(), include_view_copy=False)[source.name]
            else:
                # Only a genuinely standalone legacy XML may lack metadata.
                # A rejected or unreadable sidecar is not evidence of its absence.
                sidecar = path.with_suffix(".json")
                if data is not None or sidecar.exists() or sidecar.is_symlink() or path.with_suffix(".pdf").exists():
                    abort(404)
                raw = path.read_bytes()
        else:
            raw = path.read_bytes()
    except OSError:
        _guard_archive_action()
        abort(404)
    _guard_archive_action()
    return raw


def _serve(filename, inline):
    path = _archive_file(filename)
    disp = "inline" if inline else "attachment"
    mime = "application/xml" if path.suffix.lower() == ".xml" else "application/pdf"
    return Response(
        _read_archive_file(path),
        mimetype=mime,
        headers={"Content-Disposition": f'{disp}; filename="{filename}"'},
    )


def _version_gt(a: str, b: str) -> bool:
    """Ist Version a neuer als b? Tolerant ggü. Formaten wie '2025.2.0'."""

    def parts(v: str) -> list[int]:
        out = []
        for chunk in str(v).split("."):
            digits = "".join(c for c in chunk if c.isdigit())
            out.append(int(digits) if digits else 0)
        return out

    pa, pb = parts(a), parts(b)
    n = max(len(pa), len(pb))
    pa += [0] * (n - len(pa))
    pb += [0] * (n - len(pb))
    return pa > pb


_deps_lock = threading.Lock()
_deps_cache: tuple[float, dict] | None = None


def drafthorse_version_info() -> dict:
    """Share one check across archive page changes and concurrent requests."""
    global _deps_cache
    with _deps_lock:
        if _deps_cache is None or time.monotonic() >= _deps_cache[0]:
            info = _fetch_drafthorse_version()
            _deps_cache = (time.monotonic() + (30 if info.get("error") else 300), info)
        return _deps_cache[1].copy()


def _fetch_drafthorse_version() -> dict:
    """Installierte drafthorse-Version mit der neuesten auf PyPI vergleichen."""
    import importlib.metadata as meta

    info: dict[str, Any] = {"current": None, "latest": None, "update_available": False, "error": None}
    try:
        info["current"] = meta.version("drafthorse")
    except meta.PackageNotFoundError:
        info["error"] = "not_installed"
        return info

    import json as _json
    import urllib.request as _req

    try:
        with _req.urlopen(
            "https://pypi.org/pypi/drafthorse/json", timeout=4
        ) as resp:
            data = _json.loads(resp.read().decode("utf-8"))
        info["latest"] = data["info"]["version"]
    except Exception:
        info["error"] = "offline"
        return info

    info["update_available"] = _version_gt(info["latest"], info["current"])
    return info


# Repo für den (vom Nutzer ausgelösten) App-Update-Check. Bewusst nur auf Klick –
# kein automatischer Call beim Start, damit das Offline-Prinzip gewahrt bleibt.
GITHUB_REPO = "timhoefer/eRechnung"
GITHUB_RELEASES_URL = f"https://github.com/{GITHUB_REPO}/releases"


@app.route("/check-updates", methods=["POST"])
def check_updates():
    """Neueste GitHub-Release-Version mit der laufenden App-Version vergleichen.
    Nur auf ausdrücklichen Klick – der einzige App-bezogene Netzwerk-Call."""
    import json as _json
    import urllib.request as _req

    info: dict[str, Any] = {
        "current": APP_VERSION, "latest": None, "update_available": False,
        "error": None, "url": GITHUB_RELEASES_URL,
    }
    try:
        req = _req.Request(
            f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest",
            headers={"Accept": "application/vnd.github+json", "User-Agent": "eRechnung"},
        )
        with _req.urlopen(req, timeout=6) as resp:  # noqa: S310 (feste https-URL)
            data = _json.loads(resp.read().decode("utf-8"))
        tag = (data.get("tag_name") or "").lstrip("vV").strip()
        info["latest"] = tag or None
        info["url"] = data.get("html_url") or GITHUB_RELEASES_URL
        if tag:
            info["update_available"] = _version_gt(tag, APP_VERSION)
    except Exception:
        logger.warning("check_updates failed", exc_info=True)
        info["error"] = "offline"
    return info


def _settings_context() -> dict:
    """Gemeinsamer Kontext für die Einstellungen/Archiv (Vollseite + In-Place-Panel)."""
    archive = []
    ruleset = validation_ruleset()
    profiles = issuer_profiles(include_deleted=True)
    all_issuers = g.get("archive_all", False)
    selected = [p for p in profiles if p["available"] and (all_issuers or p["id"] == current_issuer())]
    records = _archives_by_issuer(profile["id"] for profile in selected)
    files = [(profile["id"], p, profile, data)
             for profile in selected for p, data in records[profile["id"]]]
    scope = issuer_store.issuer_scope(DATA_DIR)
    csv_problem = ""
    try:
        verify_csv_inventory(SELLER_FILE.parent, {p["id"] for p in selected},
                             ((identity, p) for identity, p, _, _ in files),
                             None if all_issuers else current_issuer())
    except JournalConflict as exc:
        csv_problem = exc.filename
    for identity, p, profile, d in files:
        # Nummer, Kunde + Rechnungsbetrag aus dem Sidecar (fehlt/defekt: ohne).
        number, buyer_name, amount, currency = None, None, None, "EUR"
        sidecar = p.with_suffix(".json")
        issue_date = None
        exportable = False
        # A conflicting sidecar must not label a document as another buyer's
        # invoice or make it selectable for export or editing.
        # An invalid receipt may be a copy from another issuer with its ID
        # removed. Reject it before deriving dates, filters or pagination.
        metadata_conflict = d is not None and (
            not belongs_to_issuer(d, identity) or d.get("_invalid_receipt", False))
        if metadata_conflict or (d is not None and p.suffix.lower() == ".xml" and not _correction_record(d, identity)):
            d = None
        created_at = archive_created_at(d) if d is not None else None
        problem = d is None and (sidecar.exists() or sidecar.is_symlink())
        profile_kind = None
        has_receipt = False
        if d is not None:
            try:
                has_receipt = isinstance(d.get("_archive"), dict) and bool(d["_archive"].get("fingerprint"))
                inv = d["invoice"]
                profile_kind = inv.get("profile")
                number = _record_number(d)
                buyer_name = (d.get("buyer") or {}).get("name")
                currency = inv.get("currency") or "EUR"
                if inv.get("issue_date"):
                    issue_date = date.fromisoformat(inv["issue_date"])
                # Check the row shape before filtering. Every filtered candidate
                # is verified below, and exports independently reread their sources.
                exportable = isinstance(d.get("items"), list) and all(
                    isinstance(item, dict) and "quantity" in item and "unit_price" in item
                    for item in d["items"])
                problem = not exportable
            except (ValueError, KeyError, AttributeError, TypeError):
                problem = True
                logger.warning("Cannot display archive metadata: %s", sidecar.name)
        if not number:
            # Ohne Sidecar: Nummer aus dem Tool-Namensschema ableiten (wie
            # used_invoice_numbers); fremde Dateien zeigen den Dateinamen.
            number = number_from_stem(p.stem)
        # Only a known XRechnung maps a PDF row to its XML. With missing or
        # conflicting metadata, check the displayed file itself.
        check_xml = profile_kind == "xrechnung" and p.suffix.lower() == ".pdf"
        checked_file = p.with_suffix(".xml") if check_xml else p
        if exportable and d is not None:
            journal_file = csv_source(p, d)
            exportable = journal_file is not None and (
                journal_file == p or (not journal_file.is_symlink() and journal_file.is_file()))
        if not exportable and (problem or number is not None):
            csv_problem = csv_problem or p.name
        # Old files never acquired a reliable archive time. Their invoice date is
        # an explicitly labelled fallback; filesystem mtime is not a creation date.
        sort_date = created_at or (datetime.combine(issue_date, datetime.min.time(), tzinfo=UTC) if issue_date else None)
        display_date = sort_date.date().isoformat() if sort_date else ""
        period_date = issue_date or (created_at.date() if created_at else None)
        archive.append(
            {
                "filename": p.name,
                "action": _archive_action(p, identity, scope),
                "created": display_date,
                "created_time": created_at.strftime("%Y-%m-%d %H:%M") if created_at else "",
                "created_source": "archived" if created_at else "invoice" if issue_date else "unknown",
                "created_sort": sort_date.timestamp() if sort_date else float("-inf"),
                "has_draft": not problem and sidecar.is_file() and not sidecar.is_symlink(),
                "data_error": problem,
                "document_conflict": metadata_conflict,
                "amount_source": d if not problem else None,
                "can_export": exportable,
                "validation": None,
                "profile_kind": profile_kind,
                "validation_file": checked_file.name,
                "issuer_id": identity,
                "issuer_label": profile["label"],
                "issuer_deleted": profile["deleted"],
                "year": period_date.year if period_date else None,
                "quarter": (period_date.month - 1) // 3 + 1 if period_date else None,
                "can_correct": not problem and _correction_record(d, identity),
                "is_cancellation": _is_cancellation(d),
                "can_revise": not problem and has_receipt and not profile["deleted"],
                "has_versions": (p.parent / ".versions" / p.stem).is_dir(),
                "revised": bool(d and "revision_id" in (d.get("_archive") or {})),
                "xml_filename": (checked_file.name if profile_kind == "xrechnung"
                                 and checked_file.is_file() and not checked_file.is_symlink() else None),
                "number": number,
                "buyer": buyer_name,
                "amount": amount,
                "currency": currency,
            }
        )
    years = sorted({date.today().year, *(row["year"] for row in archive if row["year"] is not None)}, reverse=True)
    undated = any(row["year"] is None for row in archive)
    year = request.args.get("year", str(date.today().year))
    if year not in {"all", "unknown"} and not re.fullmatch(r"[1-9][0-9]{3}", year):
        year = str(date.today().year)
    if year not in {"all", "unknown"} and int(year) not in years:
        years = sorted([*years, int(year)], reverse=True)
    archive = [row for row in archive if year == "all" or str(row["year"]) == year
               or (year == "unknown" and row["year"] is None)]
    def number_key(row):
        parts = re.split(r"([0-9]+)", row["number"] or row["filename"])
        return tuple((1, int(p)) if p.isascii() and p.isdigit() else (0, p.casefold()) for p in parts)
    archive.sort(key=lambda row: (row["created_sort"], number_key(row), row["issuer_id"], row["filename"]), reverse=True)
    archive_sort = request.args.get("sort", request.cookies.get("archive_sort", "created"))
    if archive_sort not in {"created", "number", "customer"}:
        archive_sort = "created"
    if archive_sort == "number":
        archive.sort(key=number_key, reverse=True)  # stable: timestamp breaks equal-number ties
    elif archive_sort == "customer":
        archive.sort(key=lambda row: _country_sortkey(str(row["buyer"] or "")))
    # Quarter shortcuts select rows without changing the list's sort order.
    quarters = [{"key": f"{y}-Q{q}", "year": y, "quarter": q}
                for y, q in sorted({(row["year"], row["quarter"]) for row in archive if row["year"] is not None},
                                   key=lambda period: (-period[0], period[1]))]
    filtered_rows = archive
    total = len(archive)
    pages = max(1, (total + 99) // 100)
    page = max(1, min(request.args.get("page", 1, type=int) or 1, pages))
    start = (page - 1) * 100
    archive = filtered_rows[start:start + 100]
    # Select all and quarter selections span every page of the filter. Apply
    # the same document check to each candidate, even when it is off screen.
    for index, row in enumerate(filtered_rows):
        source = row.pop("amount_source")
        document = issuer_output_dir(row["issuer_id"]) / row["filename"]
        if source is not None and not invoice_documents.matches_summary(
            document, source, row["issuer_id"], scan_index=index
        ):
            csv_problem = csv_problem or row["filename"]
            row.update(document_conflict=True, number=number_from_stem(document.stem), buyer=None,
                       can_export=False, can_correct=False,
                       can_revise=False, has_draft=False)
        elif source is not None and source["_document_hashes"] is not None:
            # A matching receipt can contain obsolete inputs. Keep its verified
            # draft available for repair, but never invent a rate or CSV amount.
            try:
                row["amount"] = _journal_record(source)["gross"]
            except (ValueError, ArithmeticError, KeyError, TypeError, AttributeError):
                csv_problem = csv_problem or row["filename"]
                row.update(data_error=True, can_export=False, can_correct=False, can_revise=False)
        if not start <= index < start + 100:
            continue
        if source is not None and not row["document_conflict"] and source["_document_hashes"] is None:
            # Legacy documents already passed the journal comparison above.
            try:
                inv = source["invoice"]
                treatment = TAX_TREATMENTS.get(inv.get("tax_treatment") or "de_19", TAX_TREATMENTS["de_19"])
                *_, row["amount"] = compute_totals(
                    source["items"], cast(Decimal, treatment["rate"]),
                    _dec(inv.get("discount") or "0"), inv.get("discount_type") or "abs",
                )
            except (ValueError, ArithmeticError, KeyError, TypeError, AttributeError):
                csv_problem = csv_problem or row["filename"]
                row.update(data_error=True, can_export=False, can_correct=False, can_revise=False, has_draft=False)
        row["show_history"] = False
        if row["has_versions"] and row["document_conflict"]:
            try:
                history = invoice_revisions.linked_versions(document.parent, document.name, row["issuer_id"])
                row["show_history"] = bool(history.records)
            except (OSError, ValueError, ArchiveError):
                pass
        elif source is not None and (row["can_revise"] or row["revised"]):
            row["show_history"], editable = invoice_revisions.history_actions(document, source, row["issuer_id"])
            row["can_revise"] = row["can_revise"] and editable
        checked_file = document.with_name(row["validation_file"])
        status = validation_status.read(checked_file, ruleset, row["profile_kind"])
        if row.get("document_conflict") and status and status["state"] == "valid":
            status = dict(status, state="file_changed")
        row["validation"] = status
    candidates = [[row["issuer_id"], row["filename"], f'{row["year"]}-Q{row["quarter"]}',
                   row["action"]["archive_revision"]]
                  for row in filtered_rows if row["can_export"]]
    return {
        "archive": archive,
        "archive_total": total,
        "archive_page": page,
        "archive_pages": pages,
        "archive_candidates": candidates,
        "archive_csv_problem": csv_problem,
        "archive_validation_unsaved": any(row["validation"] and not row["validation"]["saved"] for row in archive),
        "archive_quarters": quarters,
        "archive_scope": scope,
        "archive_all": all_issuers,
        "archive_year": year,
        "archive_years": years,
        "archive_undated": undated,
        "archive_sort": archive_sort,
        "archive_issuers": profiles,
        "default_issuer_id": default_issuer(),
        "data_dir": str(DATA_DIR),
        "data_dir_custom": DATA_DIR.resolve() != BASE.resolve(),
        "can_browse": can_browse_folder(app.config),
        "conflicts": data_conflicts(),
        "app_version": APP_VERSION,
    }


@app.after_request
def remember_archive_sort(response):
    sort = request.args.get("sort")
    if (request.endpoint in {"settings_panel", "validate"} and response.status_code == 200
            and sort is not None and sort in {"created", "number", "customer"}):
        response.set_cookie("archive_sort", sort, max_age=365 * 86400, httponly=True, samesite="Lax")
    return response


def _localized_validation():
    """Datei-/Archiv-Prüfung auswerten und Schematron-Texte lokalisieren."""
    result = _validate_request()
    if result:
        lang = get_ui_lang(request)
        sch = result.get("sch")
        if sch and sch.get("available"):
            sch["errors"] = [localize_rule(m, lang) for m in sch["errors"]]
            sch["warnings"] = [localize_rule(m, lang) for m in sch["warnings"]]
    return result


@app.route("/validate", methods=["GET", "POST"])
def validate():
    """Prüfseite (Vollseite, Fallback). Erzeugte Rechnungen prüfen oder Datei hochladen."""
    result = _localized_validation() if request.method == "POST" else None
    return render_template(
        "validate.html", result=result, depinfo=drafthorse_version_info(),
        **_settings_context(),
    )


@app.route("/settings/panel", methods=["GET", "POST"])
def settings_panel():
    """Einstellungen/Archiv als HTML-Fragment für das In-Place-Panel auf der Startseite.
    Die Versionsprüfung (PyPI, langsam) wird separat per /settings/depinfo nachgeladen."""
    result = _localized_validation() if request.method == "POST" else None
    return render_template(
        "settings_panel.html", result=result, lazy_deps=True, inplace=True,
        **_settings_context(),
    )


@app.route("/settings/depinfo")
def settings_depinfo():
    """Nur die Versions-Karte (wird vom Panel asynchron nachgeladen)."""
    return render_template("_deps_card.html", depinfo=drafthorse_version_info())


@app.route("/export/csv", methods=["GET", "POST"])
def export_csv():
    """Rechnungen als Buchungsjournal-CSV (für eigene Buchhaltung/EÜR/USt-VA).
    Optional gefiltert über ?from=YYYY-MM-DD&to=YYYY-MM-DD oder eine Einzelrechnung
    über ?file=<dateiname>. Quelle ist die Sidecar-JSON (nur app-erzeugte Rechnungen)."""
    import csv
    import io

    scope = request.args.get("scope")
    if scope is not None and scope != issuer_store.issuer_scope(DATA_DIR):
        raise JournalConflict("", "scope")
    lang = get_ui_lang(request)
    de = lang != "en"
    frm = (request.args.get("from") or "").strip()
    to = (request.args.get("to") or "").strip()
    try:
        for field, value in (("from", frm), ("to", to)):
            if len(request.args.getlist(field)) > 1 or (value and date.fromisoformat(value).isoformat() != value):
                raise ValueError
        if frm and to and frm > to:
            raise ValueError
    except ValueError:
        return {"ok": False, "message": translate(lang)["csv_invalid_range"]}, 400
    only = request.args.get("file")
    selection = request.method == "POST"
    all_issuers = g.get("archive_all", False)
    journal_issuer = None if all_issuers else current_issuer()

    def journal_profiles():
        try:
            return {p["id"]: p for p in issuer_profiles(include_deleted=True)
                    if p["available"] and (journal_issuer is None or p["id"] == journal_issuer)}
        except OSError as exc:
            raise JournalConflict("issuers", "issuer") from exc

    profiles = journal_profiles()
    # Use the same labels across selections and date ranges. Profile labels
    # are editable, so only a stable issuer ID can distinguish namesakes.
    labels = {p["label"].strip().casefold() for p in profiles.values()}
    # In a mixed export append the ID to every label if any collide. This
    # also disambiguates an existing literal label such as "Acme [default]".
    issuer_labels = {
        identity: (f"{p['label']} [{identity}]" if len(labels) < len(profiles) else p["label"])
        for identity, p in profiles.items()
    }
    inventory = None
    sources = []
    selected_revisions: dict[Path, str] = {}
    if selection:
        if request.is_json:
            payload = request.get_json()
            entries = payload.get("entries") if isinstance(payload, dict) else None
        else:
            try:
                entries = [json.loads(entry) for entry in request.form.getlist("entry")]
            except (ValueError, TypeError):
                return abort(400)
        if not isinstance(entries, list) or only or frm or to or not entries or len(entries) > 10000:
            return abort(400)
        seen = set()
        documents: dict[str, dict[str, Path]] = {}
        for entry in entries:
            # Direct API clients can still request current files by issuer/name.
            # UI checkboxes additionally identify the exact row the user saw.
            if not isinstance(entry, list) or len(entry) not in (2, 3) or not all(isinstance(v, str) for v in entry):
                abort(400)
            identity, filename = entry[:2]
            if (identity not in profiles or (not all_issuers and identity != current_issuer())
                    or Path(filename).name != filename or Path(filename).suffix.lower() not in {".pdf", ".xml"}):
                abort(400)
            path = issuer_output_dir(identity) / filename
            if path.is_symlink() or not path.is_file():
                abort(409)
            if identity not in documents:
                documents[identity] = {p.stem: p for p in archive_documents(issuer_output_dir(identity))}
            canonical = documents[identity].get(path.stem)
            if canonical is None:
                return abort(409)
            if len(entry) == 3:
                revision = entry[2]
                if not revision or revision != archive_row_revision(canonical, identity):
                    raise JournalConflict(filename, "changed")
                selected_revisions[canonical] = revision
            filename = canonical.name
            if (identity, filename) in seen:
                continue
            seen.add((identity, filename))
            sources.append((identity, issuer_output_dir(identity) / filename))
    else:
        identities = profiles if all_issuers else [current_issuer()]
        sources = [(identity, p) for identity in identities for p in archive_documents(issuer_output_dir(identity))
                   if not only or (Path(only).name == only and p.stem == Path(only).stem
                                   and Path(only).suffix.lower() in {".pdf", ".xml"})]

        if not only:
            inventory = verify_csv_inventory(SELLER_FILE.parent, set(profiles), sources, journal_issuer)

    def fnum(value):
        s = f"{value:.2f}"
        return s.replace(".", ",") if de else s

    if only and not sources:
        raise JournalConflict(Path(only).name, "unreadable")
    rows = []
    snapshots: dict[Path, str] = {}
    seen_numbers: set[tuple[str, str]] = set()
    for identity, p in sources:
        sidecar = p.with_suffix(".json")
        if not p.is_file() or p.is_symlink() or not sidecar.is_file() or sidecar.is_symlink():
            if selection or only or number_from_stem(p.stem) is not None:
                raise JournalConflict(p.name, "unreadable")
            continue
        try:
            sidecar_bytes = sidecar.read_bytes()
            d = json.loads(sidecar_bytes)
        except (ValueError, OSError):
            raise JournalConflict(p.name, "unreadable") from None
        if not isinstance(d, dict):
            raise JournalConflict(p.name, "unreadable")
        try:
            record = _journal_record(d)
            snapshots.update(verify_csv_source(p, d, sidecar_bytes, record, identity))
            if p in selected_revisions and selected_revisions[p] != archive_row_revision(p, identity):
                raise JournalConflict(p.name, "changed")
            issue = record["date"]
            treatment = TAX_TREATMENTS[record["tax_treatment"]]
            sign = -1 if record["type"] == "381" else 1
            # Check number and date before filtering: conflicting copies may
            # disagree on the date. Recheck even excluded files at the end.
            number = _record_number(d)
            if not number:
                raise JournalConflict(p.name, "unreadable")
            key = identity, number
            if key in seen_numbers:
                raise JournalConflict(p.name, "duplicate")
            seen_numbers.add(key)
            if (frm and issue < frm) or (to and issue > to):
                continue
            rows.append([
                number, issue, record["buyer"], record["country"],
                loc(treatment["label"], lang), record["category"], str(record["rate"]),
                fnum(sign * record["net"]), fnum(sign * record["vat"]), fnum(sign * record["gross"]),
                fnum(sign * record["prepaid"] if record["prepaid"] else Decimal("0")),
                fnum(sign * record["due"] if record["due"] else Decimal("0")),
                record["currency"], record["type"], record["reference"],
                *([issuer_labels[identity]] if all_issuers else []),
            ])
        except (ValueError, ArithmeticError, AttributeError, TypeError, KeyError):
            raise JournalConflict(p.name, "unreadable") from None
    rows.sort(key=lambda r: (r[1], r[0]))  # nach Datum, dann Nummer

    header = (
        ["Nummer", "Datum", "Kunde", "Land", "Behandlung", "USt-Code",
         "USt-Satz %", "Netto", "USt-Betrag", "Brutto", "Anzahlung", "Zahlbetrag", "Währung", "Belegart", "Originalrechnung"] if de else
        ["Number", "Date", "Customer", "Country", "Treatment", "VAT code",
         "VAT rate %", "Net", "VAT amount", "Gross", "Prepayment", "Amount payable", "Currency", "Document type", "Original invoice"]
    )
    if all_issuers:
        header.append("Aussteller" if de else "Issuer")
    # CSV-Formel-Injection abwehren: Zellen, die mit =,+,-,@ (oder Tab/CR) beginnen,
    # werden in Excel/Calc sonst als Formel ausgewertet -> mit ' als Text entschärfen.
    def csv_safe(v):
        s = "" if v is None else str(v)
        return "'" + s if s[:1] in ("=", "+", "-", "@", "\t", "\r") else s

    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";" if de else ",")
    writer.writerow(header)
    writer.writerows([[c if i in (7, 8, 9, 10, 11) else csv_safe(c)
                       for i, c in enumerate(r)] for r in rows])
    data = ("\ufeff" + buf.getvalue()).encode("utf-8")  # BOM -> Umlaute in Excel
    verify_csv_snapshots(snapshots)
    if inventory is not None:
        # A sync service is outside the app lock. Checksums cover the rows we
        # read, but not a new invoice, an unfinished transaction or a changed
        # issuer label. Recheck the entire scope, including date-filtered rows.
        current = journal_profiles()
        if current != profiles:
            reason = "issuer" if profiles.keys() - current.keys() else "changed"
            raise JournalConflict("seller.json", reason)
        verify_csv_inventory(SELLER_FILE.parent, set(profiles), sources, journal_issuer, previous=inventory)
    if only:
        _guard_archive_action()
        name = f"{Path(only).stem}.csv"
    else:
        base = "rechnungen" if de else "invoices"
        ab, bis = ("_ab_", "_bis_") if de else ("_from_", "_to_")
        rng = ""
        if frm and to:
            rng = f"_{frm}{bis}{to}"
        elif frm:
            rng = f"{ab}{frm}"
        elif to:
            rng = f"{bis}{to}"
        name = f"{base}{'_auswahl' if selection and de else '_selection' if selection else ''}{rng}.csv"
    if app.config.get("DESKTOP") and sys.platform in ("darwin", "win32"):
        # Desktop-App: WKWebView lädt nichts herunter -> CSV in den Datenordner
        # schreiben und im Finder zeigen.
        directory = DATA_DIR / "exports" if all_issuers else output_dir()
        if directory.is_symlink():
            abort(400)
        try:
            if all_issuers:
                directory.mkdir(exist_ok=True)
            elif not directory.is_dir():
                # Sync disconnected the archive after the last inventory check.
                raise JournalConflict("output", "issuer")
            out = publish_csv(directory, name, data)
        except OSError:
            return {"ok": False, "message": translate(lang)["csv_write_failed"]}, 500
        if not reveal_in_finder(out):
            message = translate(get_ui_lang(request))["csv_reveal_failed"].format(path=out)
            return {"ok": True, "name": out.name, "revealed": False, "message": message}
        return {"ok": True, "name": out.name}
    return Response(
        data, mimetype="text/csv",  # Flask ergänzt charset=utf-8 automatisch
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@app.errorhandler(JournalConflict)
def journal_conflict(error):
    lang = get_ui_lang(request)
    ui = translate(lang)
    message = ui["csv_conflict_" + error.reason].format(filename=error.filename)
    if request.is_json or request.headers.get("X-Requested-With") == "fetch" or app.config.get("DESKTOP"):
        return {"ok": False, "message": message}, 409
    if error.reason == "issuer":
        # The normal template context loads the very profile that failed.
        page = app.jinja_env.get_template("revision_error.html")
        return page.render(lang=lang, t=ui, title=ui["archive"], message=message), 409
    flash(message, "err")
    return render_template("validate.html", result=None, depinfo={}, **_settings_context()), 409


@app.route("/data-dir/reconnect", methods=["POST"])
def data_dir_reconnect():
    """Reopen an existing archive explicitly, without copying or deleting anything."""
    with DATA_LOCK:
        if TEST_MODE or (_pending_move != CONFIG_FILE and not _data_root_error(DATA_DIR)):
            return redirect(url_for("index", issuer=None), code=303)
        try:
            target = Path(request.form.get("data_dir", "").strip()).expanduser()
            if not target.is_absolute():
                return _unavailable_folder("data_dir_reconnect_invalid")
            target = target.resolve(strict=True)
            if error := _data_root_error(target):
                return _unavailable_folder("data_dir_reconnect_invalid" if error == "data_dir_unavailable" else error)
            with data_lock(target, blocking=False):
                if _pending_move == CONFIG_FILE and not _may_reconnect_after_move(target):
                    return _unavailable_folder("data_dir_move_incomplete")
                if not _activate_data_dir(target):
                    return _unavailable_folder("data_dir_err_save")
        except (OSError, ValueError, RuntimeError, ArchiveError):
            return _unavailable_folder("data_dir_reconnect_invalid")
    return redirect(url_for("index", issuer=None), code=303)


def _editor_scopes() -> tuple[str, str]:
    scope = issuer_scope()
    return scope, scope if current_issuer() == "default" else _profile_output_scope()


def _moved_editor(scope: str) -> dict:
    """Rebuild links from the copied files. Transfer only the original approval."""
    updates: dict = {"ref_invoices": archived_invoices(), "used_numbers": used_invoice_numbers()}
    if g.get("revision_grant"):
        grant = dict(g.revision_grant, scope=scope)
        invoice_revisions.source_for_grant(output_dir(), grant)
        updates["revision_ticket"] = _revision_serializer().dumps(grant)
        updates["form_url"] = url_for("index", revision_ticket=updates["revision_ticket"])
    elif g.get("correction_source"):
        original = correction_original(g.correction_source)
        if original is None:
            raise ArchiveError("revision_conflict", "Missing correction source after move.")
        revision, files = _correction_snapshot(original, scope)
        if files != g.correction_files:
            raise ArchiveError("revision_conflict", "Correction source changed during move.")
        updates["correction_revision"] = revision
        # A draft carries its own revision for conflict review. A plain reload
        # must still match the archive row selected for this correction.
        updates["form_url"] = url_for("index")
        action = _archive_action(output_dir() / g.correction_source, current_issuer(), scope)
        updates["reload_url"] = url_for("index", **action)
    return updates


@app.route("/data-dir", methods=["POST"])
def data_dir_set():
    original = DATA_DIR
    ok, key = set_data_dir(request.form.get("data_dir", ""))
    if _pending_move == CONFIG_FILE:
        return _unavailable_folder("data_dir_move_incomplete")
    if key == "data_dir_changed":
        return _stale_editor()
    ui = translate(get_ui_lang(request))
    message = ui.get(key, key)
    if key == "data_dir_err_archive":
        message = message.format(filename=g.invalid_archive_file)
    if request.headers.get("X-Requested-With") == "fetch":
        expected = (g.write_scope, request.form.get("output_scope", g.write_scope))
        updates = {}
        try:
            if ok and DATA_DIR != original:
                expected = g.moved_scopes
                if expected != _editor_scopes():
                    return _stale_editor()
                updates = _moved_editor(expected[0])
            # A sync client could have replaced either directory during the scan.
            if expected != _editor_scopes():
                return _stale_editor()
        except OSError:
            return _unavailable_folder()
        return {"ok": ok, "message": message, "issuer_scope": expected[0], "output_scope": expected[1], **updates}
    flash(message, "ok" if ok else "err")
    # Beim Erststart kommt die Auswahl aus dem Willkommens-Dialog -> zurück aufs
    # Formular (nicht in die Einstellungen).
    dest = "index" if request.form.get("origin") == "onboarding" else "validate"
    return redirect(url_for(dest))


@app.route("/data-dir/browse", methods=["POST"])
def data_dir_browse():
    """Nativen Ordner-Dialog öffnen und den gewählten Pfad zurückgeben."""
    import subprocess

    browse = app.config.get("BROWSE_FOLDER")
    if callable(browse):
        try:
            return {"ok": True, "path": browse()}
        except Exception:
            logger.warning("data_dir_browse: native dialog failed", exc_info=True)
            return {"ok": False, "error": "failed"}
    if sys.platform != "darwin":
        return {"ok": False, "error": "unsupported"}
    # Den Dialog über System Events aktiviert öffnen, sonst erscheint er u. U. HINTER
    # dem App-Fenster und wirkt dadurch verzögert.
    script = (
        'tell application "System Events"\n'
        "  activate\n"
        '  set f to choose folder with prompt "Datenordner wählen" '
        "default location (path to home folder)\n"
        "end tell\n"
        "POSIX path of f"
    )
    try:
        r = subprocess.run(
            ["osascript", "-e", script], capture_output=True, text=True, timeout=600
        )
    except Exception:
        logger.warning("data_dir_browse: osascript failed", exc_info=True)
        return {"ok": False, "error": "failed"}
    if r.returncode != 0:  # vom Nutzer abgebrochen
        return {"ok": True, "path": None}
    return {"ok": True, "path": r.stdout.strip() or None}


def _remember_validation(path: Path, raw: bytes, ruleset: str | None,
                         checked: document_validation.DocumentValidation) -> bool:
    if not ruleset or ruleset != validation_ruleset():
        return False  # Rules changed during the check, or their version is unavailable.
    try:
        return validation_status.save(path, raw, ruleset, checked.state, checked.expected_profile)
    except OSError:
        # A disposable receipt must not turn a successful invoice into a failure.
        validation_status.remember_unsaved(path, raw, ruleset, checked.state, checked.expected_profile)
        logger.warning("Could not save validation status for %s", path.name, exc_info=True)
        return False


def _validate_request():
    upload = request.files.get("file")
    filename = request.form.get("filename")
    archive_path = None
    expected_profile = None
    if upload and upload.filename:
        raw = upload.read()
        label = upload.filename
    elif filename:
        path = output_dir() / filename
        if (path.name != filename or path.suffix.lower() not in {".pdf", ".xml"}
                or path.is_symlink() or not path.is_file()):
            return {"label": filename, "ok": False, "xsd_messages": ["Datei nicht gefunden."], "sch": None}
        raw = path.read_bytes()
        label = filename
        archive_path = path
        sidecar = path.with_suffix(".json")
        if sidecar.is_file() and not sidecar.is_symlink():
            try:
                draft = json.loads(sidecar.read_text(encoding="utf-8"))
                profile = (draft.get("invoice") or {}).get("profile")
                if profile in PROFILES:
                    expected_profile = profile
            except (OSError, ValueError, AttributeError, TypeError):
                pass  # Legacy files without usable metadata still allow a file check.
    else:
        return None

    ruleset = validation_ruleset()

    # Archived files have a known container: an XML named .pdf (or vice versa)
    # must not acquire a successful persisted status through content sniffing.
    is_xml = (archive_path.suffix.lower() == ".xml" if archive_path is not None
              else raw.removeprefix(codecs.BOM_UTF8).lstrip().startswith(b"<"))
    xml = _document_xml(raw, is_xml=is_xml, label=label)
    checked = document_validation.check_xml(xml, expected_profile=expected_profile)
    profile_message = None
    if checked.profile_mismatch and expected_profile is not None:
        profile_message = translate(get_ui_lang(request))["validation_profile_mismatch"].format(
            profile=_PROFILE_NAMES[expected_profile])
    result = {
        "label": label,
        "ok": checked.ok,
        "xsd_ok": checked.xsd_ok,
        "xsd_messages": _xml_messages(checked),
        "sch": checked.sch,
        "profile_message": profile_message,
    }
    if archive_path is not None:
        result["save_failed"] = not _remember_validation(archive_path, raw, ruleset, checked)
    return result


if __name__ == "__main__":
    import os

    # Debugger standardmäßig AUS: der Werkzeug-Debugger erlaubt sonst bei jeder
    # Exception Code-Ausführung und leakt Quellcode/Variablen (z. B. Bankdaten).
    # Nur bei Bedarf in der Entwicklung via FLASK_DEBUG=1 einschalten.
    debug = os.environ.get("FLASK_DEBUG") == "1"
    if TEST_MODE:
        print(f"Testmodus: separater Datenordner {BASE}; wird beim Beenden entfernt.")
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 5001 if TEST_MODE else 5000)), debug=debug)
