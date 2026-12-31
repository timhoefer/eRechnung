"""Transactional local invoice archive.

The PDF is published last, so the archive only lists complete file sets. A durable
pending transaction lets a retry finish after an interrupted write, including the
invoice-number update. Ordinary exports never replace files; explicitly confirmed
revisions preserve the previous version before replacement. Locks coordinate local
processes, not different computers connected through a cloud sync service.
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import uuid
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path

import validation_status
from invoice_core import UNRESOLVED_ACCOUNT_KEY, archived_account_key, invoice_sequence, safe_name
from invoice_design import design_for_comparison
from invoice_identity import REFERENCE_TYPES
from issuer_store import issuer_scope, seller_revision, valid_seller


class ArchiveError(Exception):
    def __init__(self, code: str, message: str, *, filename: str = ""):
        self.code = code
        self.filename = filename
        super().__init__(message)


DATA_LOCK_NAME = ".erechnung.lock"
_UPDATE_LOCK_NAME = ".erechnung-updates.lock"
_mutex = threading.RLock()
_update_mutex = threading.RLock()
_held = threading.local()


def data_lock(directory: Path, *, blocking: bool = True, updates: bool = False):
    """Reentrant in a thread and exclusive across local app processes."""
    return _file_lock(directory, _UPDATE_LOCK_NAME if updates else DATA_LOCK_NAME, blocking=blocking)


def config_lock(config_file: Path):
    """Lock a stable sibling of the atomically replaced settings file.

    Acquire last, after any archive locks. A broken default archive lock must
    not block recovery to another folder, so the two locks are independent.
    """
    return _file_lock(config_file.parent, ".erechnung.config.lock", blocking=False)


@contextmanager
def _file_lock(directory: Path, name: str, *, blocking: bool):
    directory = directory.resolve()
    # An update dispatch must not block invoices, even in the same folder.
    with _update_mutex if name == _UPDATE_LOCK_NAME else _mutex:
        # Windows paths compare equal even on shares with distinct A/a folders.
        info = directory.stat()
        identity = (info.st_dev, info.st_ino) if info.st_ino else str(directory)
        key = identity, name
        held: set[tuple[tuple[int, int] | str, str]] = getattr(_held, "locks", set())
        if key in held:
            yield
            return
        lock_path = directory / name
        if lock_path.is_symlink():
            raise ArchiveError("linked_archive", "The data lock must not be a link.")
        with lock_path.open("a+b") as lock:
            if sys.platform == "win32":
                import msvcrt
                # Windows supports locks beyond EOF. Keep the lock file empty,
                # just like flock: acquiring it must not append bytes to the archive.
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
            _held.locks = held | {key}
            try:
                yield
            finally:
                _held.locks = held
                if sys.platform == "win32":
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(lock, fcntl.LOCK_UN)


def canonical(data) -> bytes:
    return json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False).encode("utf-8")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


_GERMAN_PREFIX = "Rechnung_"
_ENGLISH_PREFIX = "Invoice_"
_INVOICE_SUFFIXES = (".pdf", ".json", ".xml", ".csv")


def invoice_stems(number: str, language: str = "de") -> tuple[str, str]:
    """Preferred filename first. Older English invoices used the German prefix."""
    suffix = safe_name(number)
    de, en = _GERMAN_PREFIX + suffix, _ENGLISH_PREFIX + suffix
    return (en, de) if language == "en" else (de, en)


def number_from_stem(stem: str) -> str | None:
    """Fallback for archived documents without readable invoice metadata."""
    for prefix in (_GERMAN_PREFIX, _ENGLISH_PREFIX):
        if stem.startswith(prefix):
            return stem[len(prefix):]
    return None


def legacy_document_number(document: Path) -> str | None:
    """Without metadata, old duplicate filenames like Invoice_123 (2).pdf reserve 123."""
    number = number_from_stem(document.stem)
    return re.sub(r" \(\d+\)$", "", number) if number else None


def belongs_to_issuer(data: dict, issuer: str) -> bool:
    """Receipts predating issuer profiles belong to the original default archive.

    Only legacy files without a receipt can inherit the enclosing profile.
    """
    implicit_owner = "default" if "_archive" in data else issuer
    return data.get("issuer_id", implicit_owner) == issuer


def matches_issuer_identity(data: dict, issuer: str) -> bool:
    """Verify ownership on the complete record, independently of PDF metadata."""
    if not belongs_to_issuer(data, issuer):
        return False
    if "_archive" not in data:
        return True
    receipt = data["_archive"]
    if not isinstance(receipt, dict):
        return False
    try:
        identity = {k: data[k] for k in ("seller", "buyer", "invoice", "items")}
        identity.update(issuer_id=issuer, seller=seller_details(data["seller"]))
        return digest(canonical(identity)) == receipt.get("fingerprint")
    except (KeyError, TypeError, AttributeError, ValueError, RecursionError):
        return False


def _stem_in_use(directory: Path, stem: str) -> bool:
    for suffix in _INVOICE_SUFFIXES:
        path = directory / (stem + suffix)
        try:
            if path.exists() or path.is_symlink():
                return True
        except OSError as exc:
            # The translated stem can be one byte longer. Its .json may
            # not fit even though .pdf, .xml and .csv still reserve the number.
            if (exc.errno != errno.ENAMETOOLONG and getattr(exc, "winerror", None) != 206
                    or len(os.fsencode(path.name)) <= 255):
                raise
    return False


def has_alternate_invoice(path: Path) -> bool:
    """The other language's filename also reserves this number for this issuer."""
    number = number_from_stem(path.stem)
    if path.suffix not in _INVOICE_SUFFIXES or number is None or safe_name(number) != number:
        return False
    de, en = invoice_stems(number)
    return _stem_in_use(path.parent, en if path.stem == de else de)


def is_sync_conflict(path: Path) -> bool:
    """Use the same sync-copy markers for warnings and archive selection."""
    name = path.name.casefold()
    if not any(marker in name for marker in (
        "conflicted copy", "in konflikt stehende", "in-konflikt", "konfliktkopie",
    )):
        return False
    # A user-assigned number can itself contain a marker. A normal app filename
    # is only a copy if its sidecar actually belongs to another filename. Keep
    # ambiguous records visible so the journal's completeness check can run.
    if number_from_stem(path.stem) is not None and path.stem == safe_name(path.stem):
        try:
            invoice = _read(path.with_suffix(".json")).get("invoice")
        except (OSError, ArchiveError):
            return False
        number = invoice.get("number") if isinstance(invoice, dict) else None
        return bool(isinstance(number, str) and number.strip()
                    and path.stem not in invoice_stems(number.strip()))
    return True


def correction_snapshot(document: Path, original: dict, issuer: str, scope: str,
                        contents: dict[str, bytes]) -> tuple[str, dict[str, str]]:
    """Bind both the form and the eventual publication to the verified original."""
    files = {name: digest(raw) for name, raw in contents.items()}
    revision = digest(canonical([scope, issuer, document.name, original, files]))
    files[document.with_suffix(".json").name] = digest(canonical(original))
    return revision, files


def _check_correction_source(output: Path, files: dict[str, str]) -> None:
    """Recheck the source after rendering and on recovery of interrupted exports."""
    try:
        if not isinstance(files, dict) or len(files) not in (2, 3):
            raise ValueError
        for name, expected in files.items():
            path = output / name
            if path.name != name or path.suffix.lower() not in {".json", ".pdf", ".xml"}:
                raise ValueError
            if path.suffix == ".json":
                if not path.is_file() or digest(canonical(_read(path))) != expected:
                    raise ValueError
            elif not _matches(path, expected):
                raise ValueError
    except (OSError, ValueError, ArchiveError) as exc:
        raise ArchiveError("revision_conflict", "The correction source changed before publication.") from exc


def seller_details(seller: dict) -> dict:
    # Bookkeeping changes must not invalidate another prepared invoice/retry.
    return {key: value for key, value in seller.items() if key != "last_invoice_number"}


def _read(path: Path) -> dict:
    if path.is_symlink():
        raise ArchiveError("linked_archive", "Linked archive files are not supported.")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, RecursionError) as exc:
        raise ArchiveError("invalid_archive", f"Invalid JSON in {path.name}.") from exc
    if not isinstance(value, dict):
        raise ArchiveError("invalid_archive", "Expected an archive JSON object.")
    return value


def _sync_dir(path: Path) -> None:
    if sys.platform != "win32":
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _write(path: Path, content: bytes) -> None:
    created = None
    try:
        with path.open("xb") as stream:
            created = os.fstat(stream.fileno())
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
    except OSError:
        # A failed write can leave a partial invoice. After closing the stream
        # (required on Windows), remove only our original file with our bytes.
        if created is not None:
            with suppress(OSError):
                current = path.lstat()
                if (os.path.samestat(created, current) and current.st_size <= len(content)
                        and content.startswith(path.read_bytes()) and os.path.samestat(created, path.lstat())):
                    path.unlink()
        raise


def _read_seller(path: Path, expected_revision: str | None = None) -> dict:
    try:
        seller = _read(path)
    except (OSError, ArchiveError) as exc:
        raise ArchiveError("invalid_seller", "Cannot read issuer details.") from exc
    if not valid_seller(seller):
        raise ArchiveError("invalid_seller", "Invalid issuer details.")
    if expected_revision is not None and seller_revision(seller) != expected_revision:
        raise ArchiveError("stale_seller", "Issuer details changed. Create and review a fresh draft.")
    return seller


def _remember_number(seller_file: Path, number: str, expected_revision: str) -> None:
    # Sync may have advanced the counter since the pre-publication check.
    seller = _read_seller(seller_file, expected_revision)
    previous = seller.get("last_invoice_number", "")
    # A free-form number or delayed invoice must not displace the YYYY-NNN counter.
    old = invoice_sequence(previous)
    new = invoice_sequence(number)
    if old and (not new or old >= new):
        return
    if number == previous:
        return
    seller["last_invoice_number"] = number
    fd, name = tempfile.mkstemp(prefix=".seller-", dir=seller_file.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(canonical(seller))
            stream.flush()
            os.fsync(stream.fileno())
        if _read_seller(seller_file, expected_revision).get("last_invoice_number", "") != previous:
            raise ArchiveError("stale_seller", "Invoice counter changed during publication.")
        os.replace(temporary, seller_file)
        _sync_dir(seller_file.parent)
    finally:
        temporary.unlink(missing_ok=True)


def lower_suffix_alias(path: Path) -> Path | None:
    """Return the lower-case extension path only if it names the same regular file."""
    alias = path.with_suffix(path.suffix.lower())
    return alias if alias.is_file() and not alias.is_symlink() and alias.samefile(path) else None


def archived_number_files(output: Path, *, strict: bool = False) -> dict[str, list[str]]:
    numbers: dict[str, list[str]] = {}
    sidecars: dict[str, str] = {}
    for path in output.glob("*"):
        if path.suffix.lower() != ".json" or is_sync_conflict(path):
            continue
        try:
            if strict and path.stem in sidecars:
                raise ValueError("Ambiguous invoice metadata")
            invoice = _read(path).get("invoice")
            if not isinstance(invoice, dict):
                raise ValueError("Missing invoice data")
            number = invoice.get("number")
            if not isinstance(number, str) or not number.strip():
                raise ValueError("Missing invoice number")
            # On case-insensitive volumes the receipt's .json path may be
            # spelled .JSON on disk. Only use that alias for the same file.
            owner = path if path.suffix == ".json" else lower_suffix_alias(path) or path
            number = number.strip()
            sidecars[path.stem] = number
            numbers.setdefault(number, []).append(owner.name)
        except (OSError, ValueError, ArchiveError) as exc:
            if strict:
                raise ArchiveError("invalid_archive", f"Cannot check invoice numbers in {path.name}.",
                                   filename=path.name) from exc
    for path in archive_documents(output):
        number = legacy_document_number(path)
        if number is None:
            continue
        # A distinct .JSON reserves its own number, but cannot suppress a
        # different legacy number when the document has no .json sibling.
        if sidecars.get(path.stem) != number and not path.with_suffix(".json").exists():
            numbers.setdefault(number, []).append(path.name)
    return numbers


def archive_documents(output: Path) -> list[Path]:
    """One entry per invoice: PDF if present, otherwise the standalone XML.

    Hide documents in an unfinished transaction until their PDF/sidecar are
    complete, including replacements. Linked files are never archive entries.
    """
    # Snapshot candidates before checking pending transactions: a transaction
    # starting during the scan must not expose its XML before publishing the PDF.
    files = sorted(output.glob("*"), key=lambda p: (p.suffix.lower() != ".pdf", p.name))
    pending = output / ".archive-pending"
    try:
        pending_stems = (
            {p.stem for p in pending.iterdir() if p.suffix.lower() in {".pdf", ".xml", ".json"}}
            if pending.is_dir() and not pending.is_symlink() else set()
        )
    except FileNotFoundError:
        pending_stems = set()  # The transaction completed while listing.
    documents: dict[str, Path] = {}
    for path in files:
        # A format change may leave an obsolete sibling until cleanup.
        # Hide the entire invoice, not just its newly staged filenames.
        if (path.suffix.lower() in {".pdf", ".xml"} and not is_sync_conflict(path)
                and not path.is_symlink() and path.is_file()
                and path.stem not in pending_stems):
            documents.setdefault(path.stem, path)
    return list(documents.values())


def archive_created_at(data: dict) -> datetime | None:
    """Read a persisted creation time without guessing from file timestamps."""
    try:
        created = datetime.fromisoformat(data["_archive"]["created_at"])
        return created.astimezone() if created.tzinfo is not None else None
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError, OSError):
        return None


def pending_invoice_number(output: Path, *, changed_since: str | None = None) -> str | None:
    """Reserve a staged export's number without completing or exposing the invoice."""
    pending = output / ".archive-pending"
    manifest = pending / "manifest.json"
    try:
        if (output.is_symlink() or output.is_junction()
                or pending.is_symlink() or pending.is_junction() or not pending.is_dir()
                or manifest.is_symlink() or not manifest.is_file()):
            return None
        journal = _read(manifest)
        if changed_since is not None and (journal.get("type") or
                                          journal.get("seller_revision", changed_since) == changed_since):
            return None
        number = journal.get("number")
        # A filename can be lossy (A/B -> A_B). Use the journal's exact
        # number only if the corresponding payload is present.
        if isinstance(number, str) and number:
            for stem in invoice_stems(number):
                pdf = pending / (stem + ".pdf")
                if not pdf.is_symlink() and pdf.is_file():
                    return number
    except (OSError, ArchiveError, RecursionError):
        # Concurrent completion or an unreadable journal. Only a write may
        # attempt recovery, with the full publication checks.
        pass
    return None


def with_history_numbers(output: Path, numbers: Iterable[str]) -> set[str]:
    """Include orphaned history in number suggestions, never as active invoices."""
    used = set(numbers)
    history = output / ".versions"
    if not history.is_symlink() and not history.is_junction() and history.is_dir():
        # A filename can be lossy (A/B -> A_B). Prefer the exact active number.
        known = {safe_name(number) for number in used}
        for path in history.glob("*"):
            number = number_from_stem(path.name)
            if number and number not in known and safe_name(number) == number:
                used.add(number)
    return used


def orphan_numbers(output: Path, active_stems: set[str]) -> Iterable[str]:
    """Reserve sidecar-only numbers, without re-reading every visible invoice."""
    for path in output.glob("*"):
        if path.suffix.lower() != ".json" or path.is_symlink() or is_sync_conflict(path):
            continue
        try:
            if path.stem in active_stems and (path.suffix == ".json" or lower_suffix_alias(path)):
                continue
            invoice = _read(path).get("invoice")
            number = invoice.get("number") if isinstance(invoice, dict) else None
            if isinstance(number, str) and number.strip():
                yield number.strip()
        except (OSError, ValueError, ArchiveError, RecursionError):
            continue  # Publication separately performs the strict inventory check.


def archived_numbers(output: Path, *, strict: bool = False) -> set[str]:
    return with_history_numbers(output, archived_number_files(output, strict=strict))


def check_history_reservation(output: Path, number: str, *, revised_stem: str | None = None) -> None:
    """Only a revision may share its own history. Even a partial sync reserves the stem."""
    history = output / ".versions"
    if history.is_symlink() or history.is_junction():
        raise ArchiveError("linked_archive", "Linked invoice history is not supported.")
    for stem in invoice_stems(number):
        if stem == revised_stem:
            continue
        try:
            (history / stem).lstat()
        except FileNotFoundError:
            continue
        raise ArchiveError("number_conflict", "This number already has an invoice history.")


def check_xml_sibling(output: Path, stem: str, names: Iterable[str], *, expected: bool) -> None:
    """A same-stem XML is only allowed if it belongs to the verified XRechnung."""
    xml = output / (stem + ".xml")
    # Check the canonical path on case-insensitive volumes as well as distinct
    # mixed-case extensions on case-sensitive volumes.
    siblings = (name for name in names if name[-4:].lower() == ".xml" and name[:-4] == stem)
    if (not expected and (xml.exists() or xml.is_symlink())) or any(
        not expected or (name != xml.name and not lower_suffix_alias(output / name)) for name in siblings
    ):
        raise ArchiveError("xml_conflict", "Unexpected XML alongside the invoice.", filename=xml.name)


def _matches(path: Path, checksum: str) -> bool:
    return not path.is_symlink() and path.is_file() and digest(path.read_bytes()) == checksum


def archive_bundle_names(stem: str, *, include_validation: bool = True) -> set[str]:
    names = {stem + suffix for suffix in _INVOICE_SUFFIXES}
    if include_validation:
        names.update(validation_status.receipt_path(Path(stem + suffix)).name for suffix in (".pdf", ".xml"))
    return names


def _rename_exclusive(source: Path, target: Path) -> None:
    """Atomically publish a complete file without replacing a concurrent arrival."""
    if sys.platform == "win32":
        source.rename(target)  # On Windows rename always refuses existing files.
        return
    # POSIX rename would overwrite an existing target. Use the no-replace
    # variant of the host OS on volumes where hard links are unavailable.
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin":
        result = libc.renamex_np(os.fsencode(source), os.fsencode(target), 4)  # RENAME_EXCL
    elif sys.platform.startswith("linux") and hasattr(libc, "renameat2"):
        # AT_FDCWD, RENAME_NOREPLACE
        result = libc.renameat2(-100, os.fsencode(source), -100, os.fsencode(target), 1)
    else:
        raise OSError(errno.ENOTSUP, "No exclusive rename available")
    if result:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), target)


def publish_csv(directory: Path, name: str, data: bytes) -> Path:
    """Finish writing on the destination volume before exposing a CSV filename."""
    with tempfile.TemporaryDirectory(prefix=".csv-stage-", dir=directory) as folder:
        staged = Path(folder) / "journal.tmp"
        _write(staged, data)
        target = directory / name
        count = 2
        while True:
            try:
                _rename_exclusive(staged, target)
                return target
            except FileExistsError:
                stem, suffix = Path(name).stem, f" ({count}).csv"
                # The first CSV may already fill the filesystem's name limit.
                # Keep a readable prefix and distinguish similar long numbers.
                if len(os.fsencode(stem + suffix)) > 255:
                    stem = f"{stem[:32]}-{digest(os.fsencode(stem))[:16]}"
                target = directory / (stem + suffix)
                count += 1


def copy_new_file(source: Path, target: Path, checksum: str) -> None:
    """Stage a verified copy on the target volume. Never expose a partial file."""
    fd, name = tempfile.mkstemp(prefix=".erechnung-copy-", dir=target.parent)
    temporary = Path(name)
    try:
        os.close(fd)
        shutil.copy2(source, temporary)
        # Windows FlushFileBuffers requires a handle opened for writing.
        with (temporary.open("r+b") if os.name == "nt" else temporary.open("rb")) as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != checksum:
                raise OSError("Archive copy does not match the source")
            os.fsync(stream.fileno())
        _rename_exclusive(temporary, target)
        _sync_dir(target.parent)
    finally:
        temporary.unlink(missing_ok=True)


def _link_or_copy_checked(source: Path, target: Path, checksum: str, *, publishing: bool = False) -> None:
    """Only newly published invoices may share storage with a journal file."""
    if not publishing:
        # A sync editing a restored file in place must not change its backup.
        copy_new_file(source, target, checksum)
        return
    # Sync can still replace the PDF while we commit its sidecar and XML.
    if not _matches(source, checksum):
        raise ArchiveError("changed_archive", "A pending invoice file changed.")
    try:
        os.link(source, target)
    except FileExistsError:
        raise
    except (OSError, NotImplementedError) as exc:
        # Keep genuine I/O failures recoverable through the pending journal.
        if (isinstance(exc, OSError)
                and exc.errno not in {errno.ENOTSUP, getattr(errno, "EOPNOTSUPP", errno.ENOTSUP),
                                      errno.EPERM, errno.ENOSYS, errno.EXDEV}
                and getattr(exc, "winerror", None) not in {1, 50}):
            raise
        copy_new_file(source, target, checksum)
    if not _matches(target, checksum):
        raise ArchiveError("changed_archive", f"Archive copy conflict: {target.name}.")


def _remove_known(directory: Path, files: dict[str, str], *, require_copy_in: Path | None = None) -> None:
    """Only clean up our own unchanged files, never a sync arrival."""
    if directory.is_symlink() or directory.is_junction():
        return
    for name, checksum in files.items():
        path = directory / name
        with suppress(FileNotFoundError):
            before = path.lstat()
            if not _matches(path, checksum):
                continue
            # Never discard the last backup if the restored file changed
            # during cleanup, even on volumes with coarse modification times.
            if require_copy_in is not None:
                restored = require_copy_in / name
                stamp = validation_status.document_stamp(restored)
                if not _matches(restored, checksum) or validation_status.document_stamp(restored) != stamp:
                    raise ArchiveError("changed_archive", f"Restored archive file changed: {name}.")
            # A sync client may replace a file while we read it.
            after = path.lstat()
            if (os.path.samestat(before, after) and before.st_mtime_ns == after.st_mtime_ns
                    and before.st_size == after.st_size):
                path.unlink()


@contextmanager
def _stage_with_backup(output: Path) -> Iterator[tuple[Path, dict[str, str], dict[str, str]]]:
    """Track only successful writes until a deletion or revision enters the journal."""
    stage = Path(tempfile.mkdtemp(prefix=".archive-stage-", dir=output))
    stage_id = stage.lstat()
    previous = stage / "previous"
    written: dict[str, str] = {}
    backed_up: dict[str, str] = {}
    try:
        previous.mkdir()
        previous_id = previous.lstat()
        try:
            yield stage, written, backed_up
        finally:
            # Once renamed, the journal owns these files. A re-created stage
            # or backup belongs to somebody else, even under the same name.
            with suppress(OSError):
                if os.path.samestat(stage_id, stage.lstat()):
                    _remove_known(stage, written)
                    if os.path.samestat(previous_id, previous.lstat()):
                        _remove_known(previous, backed_up)
                        previous.rmdir()
    finally:
        with suppress(OSError):
            if os.path.samestat(stage_id, stage.lstat()):
                stage.rmdir()


def _deletion_entry(name: str) -> str:
    # Legacy documents and validation receipts can already use the full
    # filesystem name limit. The manifest retains the original name.
    return digest(os.fsencode(name)) + ".displaced"


def _revision_entry(name: str, suffix: str) -> str:
    # Keep every usable legacy name, including a .publish that fits even
    # when .displaced would not. Never stat an overlong component on retry.
    if len(os.fsencode(name + suffix)) > 255:
        name = digest(os.fsencode(name))
    return name + suffix


def _move_to_journal(target: Path, displaced: Path, checksum: str) -> None:
    """Take the exact file out of circulation before authorizing its removal."""
    if not _matches(target, checksum):
        raise ArchiveError("revision_conflict", f"Archive file changed: {target.name}.")
    _rename_exclusive(target, displaced)
    _sync_dir(displaced.parent)
    _sync_dir(target.parent)
    # A sync can replace the file between the read and rename. Restore
    # that arrival without clobbering a second one, keeping both on conflict.
    if not _matches(displaced, checksum):
        _rename_exclusive(displaced, target)
        _sync_dir(target.parent)
        _sync_dir(displaced.parent)
        raise ArchiveError("revision_conflict", f"Archive file changed: {target.name}.")


def _document_versions(output: Path, hashes: dict[str, str]) -> dict[str, tuple[int, ...]]:
    """Detect changes to an earlier file while checking the rest of the bundle."""
    try:
        return {name: validation_status.document_stamp(output / name) for name in hashes}
    except OSError as exc:
        raise ArchiveError("changed_archive", "Archive files unavailable.") from exc


def _check_published_files(output: Path, checksums: dict[str, str]) -> None:
    for name, checksum in checksums.items():
        if not _matches(output / name, checksum):
            raise ArchiveError("changed_archive", f"Archive publication conflict: {name}.")


def _finish_journal(output: Path, manifest: dict, *, restored: dict[str, tuple[int, ...]] | None = None,
                    check_revision: Callable[[], None] | None = None) -> None:
    """Commit first, then remove only unchanged files owned by this transaction.

    All callers have already validated the names in their manifest. An earlier
    completed directory may contain a late sync arrival, even after a restart.
    """
    pending = output / ".archive-pending"
    completed = output / ".archive-completed"
    if pending.is_symlink() or pending.is_junction() or completed.is_symlink() or completed.is_junction():
        raise ArchiveError("linked_archive", "Linked archive journal.")
    if completed.exists():
        completed = output / (".archive-completed-" + uuid.uuid4().hex)
    original = pending.lstat()
    pending.rename(completed)
    _sync_dir(output)

    # Exports and revisions can both be resumed while the staged files exist.
    # Check again after the rename, before discarding the only recovery copy.
    if manifest.get("type") != "deletion":
        try:
            published = _document_versions(output, manifest["sha256"])
            _check_published_files(output, manifest["sha256"])
            if check_revision is not None:
                check_revision()
            if _document_versions(output, manifest["sha256"]) != published:
                raise ArchiveError("changed_archive", "Archive files changed during commit.")
        except (ArchiveError, OSError):
            if os.path.samestat(original, completed.lstat()):
                _rename_exclusive(completed, pending)
                _sync_dir(output)
            raise

    # For rollback of a deletion, retain a changed completed journal for recovery.
    if restored is not None and _document_versions(output, manifest["sha256"]) != restored:
        raise ArchiveError("changed_archive", "Restored archive files changed during commit.")

    # A busy file or a nonempty directory after commit must not turn a
    # successful export into a failed one. Never sweep up unknown files.
    with suppress(OSError):
        if not os.path.samestat(original, completed.lstat()):
            return
        if manifest.get("type") == "deletion":
            backup = completed / "previous"
            if backup.is_symlink() or backup.is_junction():
                return
            _remove_known(completed, {_deletion_entry(name): h for name, h in manifest["sha256"].items()})
            _remove_known(backup, manifest["sha256"], require_copy_in=output if restored is not None else None)
            backup.rmdir()
            _remove_known(completed, {manifest["source"]: digest(b"")})
        else:
            if manifest.get("type") == "revision":
                displaced = {_revision_entry(n, ".displaced"): h for n, h in manifest["previous"].items()}
                # Sync may already have supplied the new target before the
                # pending publication copy was needed on restart.
                copies = {_revision_entry(n, ".publish"): h for n, h in manifest["sha256"].items()}
                _remove_known(completed, displaced | copies)
            _remove_known(completed, manifest["sha256"])
        _remove_known(completed, {"manifest.json": digest(canonical(manifest))})
        completed.rmdir()


def _check_deletion_issuer(manifest: dict, backup: Path, expected_issuer: str) -> None:
    if manifest.get("issuer_id", expected_issuer) != expected_issuer:
        raise ArchiveError("changed_archive", "The interrupted deletion belongs to another issuer.")
    sidecar = Path(manifest["source"]).with_suffix(".json").name
    if sidecar not in manifest["sha256"]:
        return
    try:
        record = _read(backup / sidecar)
    except ArchiveError as exc:
        # Older versions allowed deleting standalone documents even with
        # malformed metadata. Restore those verified bytes like a missing sidecar.
        if "issuer_id" not in manifest and exc.code == "invalid_archive":
            return
        raise
    if not belongs_to_issuer(record, expected_issuer):
        raise ArchiveError("changed_archive", "The interrupted deletion belongs to another issuer.")


def _rollback_deletion(output: Path, manifest: dict, expected_issuer: str) -> None:
    """Replay an interrupted rollback without overwriting externally changed files."""
    backup = output / ".archive-pending" / "previous"
    source, hashes = manifest.get("source"), manifest.get("sha256")
    if (not isinstance(source, str) or Path(source).name != source
            or Path(source).suffix not in {".pdf", ".xml"} or not isinstance(hashes, dict)
            or source not in hashes or not set(hashes) <= archive_bundle_names(Path(source).stem)):
        raise ArchiveError("invalid_archive", "Invalid pending archive deletion.")

    def check_files(*, restored: bool) -> None:
        if backup.is_symlink() or backup.is_junction():
            raise ArchiveError("invalid_archive", "Invalid pending archive deletion.")
        for name, checksum in hashes.items():
            target = output / name
            displaced = backup.parent / _deletion_entry(name)
            # A crash can happen between the exclusive move and its hash check.
            # Keep both versions for recovery if an unapproved file was moved.
            if (not _matches(backup / name, checksum) or target.is_symlink()
                    or displaced.is_symlink() or (displaced.exists() and not _matches(displaced, checksum))
                    or ((restored or target.exists()) and not _matches(target, checksum))):
                raise ArchiveError("changed_archive", f"Archive recovery conflict: {name}.")

    check_files(restored=False)
    _check_deletion_issuer(manifest, backup, expected_issuer)
    for name, checksum in hashes.items():
        if not (output / name).exists():
            _link_or_copy_checked(backup / name, output / name, checksum)
    _sync_dir(output)
    # Sync may have changed another member while we restored this bundle.
    # Keep the journal until every original and its backup are verified.
    restored = _document_versions(output, hashes)
    check_files(restored=True)
    if _document_versions(output, hashes) != restored:
        raise ArchiveError("changed_archive", "Restored archive files changed during verification.")
    _finish_journal(output, manifest, restored=restored)


def delete_archive_bundle(document: Path, hashes: dict[str, str], *, issuer: str = "default") -> None:
    """Delete an approved file set under the caller's lock, or restore it in full."""
    output = document.parent
    pending = output / ".archive-pending"
    if (document.name not in hashes or not set(hashes) <= archive_bundle_names(document.stem)
            or output.is_symlink() or pending.is_symlink() or pending.exists()):
        raise ArchiveError("invalid_archive", "Cannot start archive deletion.")
    manifest = {"type": "deletion", "source": document.name, "sha256": hashes, "issuer_id": issuer}
    with _stage_with_backup(output) as (staging, written, backed_up):
        backup = staging / "previous"
        for name, checksum in hashes.items():
            path = output / name
            if not _matches(path, checksum):
                raise ArchiveError("changed_archive", f"Archive deletion conflict: {name}.")
            # A hard link would let an in-place sync overwrite the approved backup.
            copy_new_file(path, backup / name, checksum)
            backed_up[name] = checksum
        _sync_dir(backup)
        # Keep the entire invoice hidden from archive_documents during deletion.
        _write(staging / document.name, b"")
        written[document.name] = digest(b"")
        _write(staging / "manifest.json", canonical(manifest))
        written["manifest.json"] = digest(canonical(manifest))
        _sync_dir(staging)
        staging.rename(pending)
        _sync_dir(output)
    try:
        for name, checksum in hashes.items():
            _move_to_journal(output / name, pending / _deletion_entry(name), checksum)
        _finish_journal(output, manifest)
    except (OSError, ArchiveError):
        if pending.exists():
            _rollback_deletion(output, manifest, issuer)
        raise


def recover_interrupted_deletion(output: Path, *, expected_issuer: str = "default") -> None:
    """Restore a failed deletion on reopening the archive without publishing pending exports."""
    pending = output / ".archive-pending"
    if output.is_symlink() or pending.is_symlink() or not (pending / "previous").is_dir():
        return
    manifest = _read(pending / "manifest.json")
    if manifest.get("type") == "deletion":
        _rollback_deletion(output, manifest, expected_issuer)


RecoveryReview = Callable[[dict, dict, dict], None]


def recover_archive(output: Path, seller_file: Path, *, expected_issuer: str = "default",
                    review: RecoveryReview | None = None,
                    expected_output_scope: str | None = None) -> None:
    """Finish a previously authorized transaction. Caller holds data_lock."""
    pending = output / ".archive-pending"
    if output.is_symlink() or pending.is_symlink():
        raise ArchiveError("linked_archive", "The archive must not be a link.")
    if not pending.exists():
        return
    # A committed journal is staged with all payloads and its manifest before
    # the atomic rename. An empty leftover directory cannot contain a recovery
    # operation. rmdir only succeeds while it is still empty; never recursively
    # clean a journal that may contain an invoice or newly arriving sync files.
    try:
        pending.rmdir()
    except OSError as exc:
        if exc.errno not in {errno.ENOTEMPTY, errno.EEXIST}:
            raise
    else:
        _sync_dir(output)
        return
    manifest = _read(pending / "manifest.json")
    _check_output_scope(output, expected_output_scope)
    if manifest.get("type") == "deletion":
        _rollback_deletion(output, manifest, expected_issuer)
        return
    if manifest.get("type") == "revision":
        from invoice_revisions import recover_revision
        recover_revision(output, manifest, expected_issuer=expected_issuer)
        return
    _publish_invoice(output, seller_file, manifest, expected_issuer=expected_issuer, review=review,
                     expected_output_scope=expected_output_scope)


def _number_inventory(output: Path, *, include_csv: bool = False) -> dict[str, tuple[int, ...]]:
    """Compare potential number owners without reading every sidecar twice."""
    inventory: dict[str, tuple[int, ...]] = {}
    suffixes = _INVOICE_SUFFIXES if include_csv else (".json", ".pdf", ".xml")
    with os.scandir(output) as files:
        for entry in files:
            if entry.name.lower().endswith(suffixes):
                info = entry.stat(follow_symlinks=False)
                inventory[entry.name] = (info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    return inventory


def _check_output_scope(output: Path, expected: str | None) -> None:
    """A local lock does not stop a sync client from exchanging directories."""
    if expected is not None and (output.is_symlink() or issuer_scope(output.parent) != expected):
        raise ArchiveError("changed_archive", "The issuer's archive was replaced.")


def _check_cancellation_target(output: Path, inventory: dict[str, list[str]], record: dict) -> None:
    """Use the verified invoice itself, including when resuming an older journal."""
    invoice = record.get("invoice")
    if not isinstance(invoice, dict) or invoice.get("doc_type") != "381":
        return
    reference = invoice.get("ref_number")
    if not isinstance(reference, str) or not reference.strip():
        raise ArchiveError("invalid_archive", "Invalid pending cancellation reference.")
    reference = reference.strip()
    for name in inventory.get(reference, []):
        if Path(name).suffix.lower() != ".json":
            continue
        target = _read(output / name)
        original = target.get("invoice")
        if not isinstance(original, dict) or str(original.get("number")).strip() != reference:
            raise ArchiveError("changed_archive", "Reference changed during publication.")
        if original.get("doc_type") == "381" and belongs_to_issuer(target, record.get("issuer_id", "default")):
            raise ArchiveError("cancel_cancellation", "Cannot cancel an existing cancellation.")


def document_hashes(hashes: dict[str, str]) -> dict[str, str]:
    """Only invoice files belong to the receipt, never its own JSON or validation results."""
    return {name: checksum for name, checksum in hashes.items() if name.endswith((".pdf", ".xml"))}


def _check_pending_receipt(record: dict, manifest: dict, issuer: str) -> None:
    # Two profiles may have identical details, and distinct numbers may map
    # to the same filename. Never rely on seller_revision or the stem alone.
    receipt = record.get("_archive")
    invoice = record.get("invoice")
    documents = document_hashes(manifest["sha256"])
    has_xml = any(name.endswith(".xml") for name in documents)
    if (not isinstance(receipt, dict) or not isinstance(record.get("buyer"), dict)
            or not isinstance(invoice, dict) or not isinstance(invoice.get("number"), str)
            or invoice["number"].strip() != manifest["number"]
            or has_xml != (invoice.get("profile") == "xrechnung")
            or receipt.get("sha256") != documents
            or not matches_issuer_identity(record, issuer)):
        raise ArchiveError("changed_archive", "The interrupted export does not match the invoice or issuer.")


def _publish_invoice(output: Path, seller_file: Path, manifest: dict, *, expected_issuer: str,
                     staging: Path | None = None,
                     review: RecoveryReview | None = None,
                     expected_output_scope: str | None = None) -> None:
    """Preflight both new and resumed exports before publishing any files."""
    pending = output / ".archive-pending"
    source = staging or pending
    number, checksums = manifest.get("number"), manifest.get("sha256")
    if not isinstance(number, str) or not isinstance(checksums, dict):
        raise ArchiveError("invalid_archive", "Invalid pending archive transaction.")
    if "seller_revision" in manifest and not isinstance(manifest["seller_revision"], str):
        raise ArchiveError("invalid_archive", "Invalid pending issuer revision.")
    stems = invoice_stems(number)
    for stem in stems:
        if set(checksums) in ({stem + ".pdf", stem + ".json"},
                              {stem + ".pdf", stem + ".json", stem + ".xml"}):
            break
    else:
        raise ArchiveError("invalid_archive", "Invalid pending archive transaction.")
    if has_alternate_invoice(output / (stem + ".pdf")):
        raise ArchiveError("number_conflict", "Another invoice with this number arrived during recovery.")
    check_history_reservation(output, number)
    # Check everything before publishing anything. A changed file is a conflict,
    # even during recovery; never repair it by overwriting the user's version.
    for name, checksum in checksums.items():
        if not _matches(source / name, checksum):
            raise ArchiveError("changed_archive", "A pending invoice file changed.")
        target = output / name
        if (target.exists() or target.is_symlink()) and not _matches(target, checksum):
            raise ArchiveError("changed_archive", f"Archive recovery conflict: {name}.")

    # Read once after verifying the payloads. Keep references out of the
    # manifest so that new and interrupted exports use the same source.
    record = _read(source / (stem + ".json"))
    if staging is None:
        _check_pending_receipt(record, manifest, expected_issuer)

    # A synced invoice may reserve the number under an unrelated filename.
    # Only a resumed export may already own the files verified above.
    def check_owners(*, allow_own: bool) -> None:
        inventory = archived_number_files(output, strict=True)
        owners = inventory.get(number, [])
        if owners and (not allow_own or set(owners).difference(checksums)):
            raise ArchiveError("number_conflict", "Another invoice already uses this number.")
        # A manually entered reference may have become local during rendering.
        # Check it under the publication lock, including after a sync or restart.
        _check_cancellation_target(output, inventory, record)

    def other_files() -> dict[str, tuple[int, ...]]:
        # Our own targets will appear during publication. They are checked
        # separately by checksum, so they need not trigger another JSON scan.
        entries = _number_inventory(output)
        for name in checksums:
            entries.pop(name, None)
        return entries

    inventory = other_files()
    check_owners(allow_own=staging is None)

    def recheck_owners(*, allow_own: bool) -> None:
        nonlocal inventory
        current = other_files()
        if current != inventory:
            check_owners(allow_own=allow_own)
            if current != other_files():
                raise ArchiveError("changed_archive", "Archive changed during publication.")
            inventory = current
        # A pending stem is hidden from the normal document list and a
        # .versions directory never appears in the active-file inventory.
        check_history_reservation(output, number)
        check_xml_sibling(output, stem, current, expected=stem + ".xml" in checksums)
        if has_alternate_invoice(output / (stem + ".pdf")) or (not allow_own and _stem_in_use(output, stem)):
            raise ArchiveError("number_conflict", "Another invoice already uses this number.")
        # On case-sensitive volumes a distinct upper-case sibling must not
        # acquire a second file with the same invoice name.
        for name in current:
            base, _, suffix = name.rpartition(".")
            if base in stems and suffix != suffix.lower() and not lower_suffix_alias(output / name):
                raise ArchiveError("number_conflict", "Ambiguous archive filename.")

    # Bind to the actual profile (including its retired status), not the
    # invoice-specific bank account or historical details of a correction.
    if staging is not None:
        _read_seller(seller_file, manifest["seller_revision"])
        staged_dir = staging.lstat()
        _check_output_scope(output, expected_output_scope)
        staging.rename(pending)
        _sync_dir(output)
        if output.is_symlink() or pending.is_symlink():
            raise ArchiveError("linked_archive", "The archive must not be a link.")
    journal_files = {*checksums, "manifest.json"}

    def check_journal() -> None:
        _check_output_scope(output, expected_output_scope)
        if output.is_symlink() or pending.is_symlink():
            raise ArchiveError("linked_archive", "The archive must not be a link.")
        if _read(pending / "manifest.json") != manifest:
            raise ArchiveError("changed_archive", "The pending invoice manifest changed.")
        if not all(_matches(pending / name, checksum) for name, checksum in checksums.items()):
            raise ArchiveError("changed_archive", "A pending invoice file changed.")
        if set(os.listdir(pending)) != journal_files:
            raise ArchiveError("changed_archive", "The pending journal contains unexpected files.")

    try:
        check_journal()
        # Older journals lack this revision. Still bind the counter update to
        # the profile seen during recovery.
        seller = _read_seller(seller_file)
        revision = seller_revision(seller)
        if manifest.get("seller_revision", revision) != revision:
            if staging is not None or review is None or seller.get("_deleted"):
                raise ArchiveError("stale_seller", "The pending export needs review.")
            # Only an explicit review of this journal and this exact profile
            # may resume an interrupted write. Keep the original payloads.
            review(manifest, record, seller)
        if "correction_files" in manifest:
            _check_correction_source(output, manifest["correction_files"])
        # A sync can complete while the manifest or any payload is being read.
        recheck_owners(allow_own=staging is None)
    except ArchiveError:
        # No files published yet. Reclaim only our own unchanged staging
        # directory, never a resumed transaction or a synced journal.
        if (staging is not None and os.path.samestat(staged_dir, pending.lstat())
                and set(os.listdir(pending)) == journal_files
                and _matches(pending / "manifest.json", digest(canonical(manifest)))
                and all(_matches(pending / name, checksum) for name, checksum in checksums.items())):
            _rename_exclusive(pending, staging)
            _sync_dir(output)
        raise
    # Metadata first even for XRechnung, where the XML is itself the invoice.
    # The PDF remains the final marker for a complete bundle.
    for name in (stem + ".json", stem + ".xml", stem + ".pdf"):
        if name not in checksums:
            continue
        target = output / name
        if name.endswith((".xml", ".pdf")):
            # A number can be taken between the individual links.
            recheck_owners(allow_own=True)
            if "correction_files" in manifest:
                _check_correction_source(output, manifest["correction_files"])
        if target.exists() or target.is_symlink():
            if not _matches(target, checksums[name]):
                raise ArchiveError("changed_archive", f"Archive recovery conflict: {name}.")
        else:
            # Atomic and exclusive: the PDF cannot be observed half-written.
            _read_seller(seller_file, revision)
            _check_output_scope(output, expected_output_scope)
            _link_or_copy_checked(pending / name, target, checksums[name], publishing=True)
            _sync_dir(output)

    # A missing target must never advance the counter or consume the last copy.
    check_journal()
    _check_published_files(output, checksums)
    recheck_owners(allow_own=True)
    _remember_number(seller_file, number, revision)
    recheck_owners(allow_own=True)
    # A sync can replace or remove our files while the counter is written.
    _check_published_files(output, checksums)
    _finish_journal(output, manifest)


def comparison_fingerprint(identity: dict, archived: dict) -> str:
    """Compare using the archived schema without ever changing the stored receipt."""
    invoice = dict(identity["invoice"])
    previous_invoice = archived.get("invoice")
    if isinstance(previous_invoice, dict):
        # An index or number only identifies a bank in the archived seller's
        # account list. Keep the current seller in the fingerprint unchanged.
        old_bank, bank = previous_invoice.get("bank_account"), invoice.get("bank_account")
        if (old_bank != bank and type(old_bank) in (str, int) and str(old_bank).strip()
                and bank != UNRESOLVED_ACCOUNT_KEY
                and archived_account_key(archived, identity["seller"]) == bank):
            invoice["bank_account"] = old_bank
        # 1.4.1 omitted an empty closing note.
        if "closing_note" not in previous_invoice and invoice.get("closing_note") is None:
            invoice.pop("closing_note", None)
        # Older follow-ups had no prepayment marker. Only a complete period
        # prevented their PDF and XML from defaulting to the issue date.
        if ("prepayment_reference" not in previous_invoice and invoice.get("prepayment_reference") is True
                and invoice.get("doc_type") in REFERENCE_TYPES):
            header_period = invoice.get("service_start") and invoice.get("service_end")
            if header_period or any(item.get("item_start") and item.get("item_end") for item in identity["items"]):
                del invoice["prepayment_reference"]
        design, previous = invoice.get("design"), previous_invoice.get("design")
        if isinstance(design, dict) and isinstance(previous, dict):
            invoice["design"] = design_for_comparison(design, previous)
    return digest(canonical(dict(identity, invoice=invoice)))


def archive_row_revision(document: Path, issuer: str) -> str:
    """Detect replaced archive rows without loading the PDF or XML for the list.

    App writes replace files atomically. Use both file identity and timestamps,
    including sidecar changes. Confirmation still verifies full content hashes.
    """
    versions: list[tuple[int, ...] | None] = []
    for suffix in (".pdf", ".xml", ".json"):
        path = document if document.suffix.lower() == suffix else document.with_suffix(suffix)
        try:
            info = path.lstat()
        except FileNotFoundError:
            versions.append(None)
        except OSError:
            return ""
        else:
            versions.append((info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns))
    return digest(json.dumps([issuer, document.stem, versions]).encode())


def published_revision(output: Path, stem: str, issuer: str, payloads: dict[str, bytes]) -> str:
    """Bind the receipt to the published files after the journal links are removed.

    A sync may have replaced a target even before cleanup finished. Keep the
    committed success in that case, but make its links fail closed.
    """
    document = output / (stem + ".pdf")
    revision = archive_row_revision(document, issuer)
    try:
        for name, content in payloads.items():
            path = output / name
            if path.is_symlink() or path.read_bytes() != content:
                return ""
    except OSError:
        return ""
    return revision if revision == archive_row_revision(document, issuer) else ""


def _verified_retry(output: Path, stem: str, identity: dict) -> dict | None:
    """Reuse only a complete, unchanged record of this exact invoice."""
    from invoice_revisions import check_history_owner

    sidecar_path = output / (stem + ".json")
    if not sidecar_path.exists():
        return None
    document = output / (stem + ".pdf")
    revision = archive_row_revision(document, identity["issuer_id"])
    stored = _read(sidecar_path)
    receipt = stored.get("_archive", {})
    if not isinstance(receipt, dict):
        raise ArchiveError("invalid_archive", "Invalid archive receipt.")
    expected_fingerprint = comparison_fingerprint(identity, stored)
    if receipt.get("fingerprint") != expected_fingerprint:
        return None

    hashes = receipt.get("sha256")
    if (not isinstance(hashes, dict) or not isinstance(stored.get("seller"), dict)
            or any(key not in stored for key in ("buyer", "invoice", "items"))):
        raise ArchiveError("invalid_archive", "Invalid archive receipt.")
    expected = {stem + ".pdf"}
    if identity["invoice"]["profile"] == "xrechnung":
        expected.add(stem + ".xml")
    stored_identity = {key: stored[key] for key in ("seller", "buyer", "invoice", "items")}
    stored_identity["issuer_id"] = stored.get("issuer_id", "default")
    stored_identity["seller"] = seller_details(stored_identity["seller"])
    if (set(hashes) != expected or digest(canonical(stored_identity)) != expected_fingerprint
            or not all(_matches(output / name, checksum) for name, checksum in hashes.items())
            or not revision or revision != archive_row_revision(document, identity["issuer_id"])):
        raise ArchiveError("changed_archive", "An archived invoice file changed; no files were overwritten.")
    check_history_owner(output, document.name, stored, identity["issuer_id"], retry=True)
    check_xml_sibling(output, stem, os.listdir(output), expected=stem + ".xml" in expected)
    return {"reused": True, "filename": stem + ".pdf", "archive_revision": revision,
            "files": [str(output / name) for name in [stem + ".json", *sorted(hashes)]]}


def archive_invoice(data: dict, pdf: bytes, xml: bytes, output: Path,
                    seller_file: Path, *, expected_seller: dict | None = None,
                    expected_output_scope: str | None = None,
                    lock_directory: Path | None = None, allow_inactive: bool = False,
                    correction_files: dict[str, str] | None = None,
                    revision: dict | None = None, reuse_only: bool = False) -> dict:
    """Publish already validated invoice files; identical retries reuse originals."""
    _check_output_scope(output, expected_output_scope)
    if revision is not None:
        from invoice_revisions import revise_invoice
        return revise_invoice(data, pdf, xml, output, seller_file, revision, lock_directory,
                              expected_output_scope=expected_output_scope, reuse_only=reuse_only)
    number = data["invoice"]["number"].strip()
    if not number:
        raise ArchiveError("missing_number", "An invoice number is required.")
    sidecar = {key: data[key] for key in ("seller", "buyer", "invoice", "items")}
    sidecar["issuer_id"] = data.get("issuer_id", "default")
    identity = dict(sidecar, seller=seller_details(sidecar["seller"]))
    stems = invoice_stems(number, data["invoice"].get("language", "de"))
    with data_lock(lock_directory or seller_file.parent):
        recover_archive(output, seller_file, expected_issuer=sidecar["issuer_id"],
                        expected_output_scope=expected_output_scope)
        current_seller = _read_seller(seller_file)
        if current_seller.get("_deleted") is True and not allow_inactive:
            raise ArchiveError("issuer_inactive", "This issuer is inactive. Reactivate it in the app before creating invoices.")
        if expected_seller is not None and seller_details(current_seller) != seller_details(expected_seller):
            raise ArchiveError("stale_seller", "Issuer details changed. Create and review a fresh draft.")
        # Issuer creation provisions the archive before writing seller.json.
        # Only a standalone first export may create a new output directory.
        if identity["issuer_id"] != "default" or lock_directory is not None:
            if output.is_symlink() or not output.is_dir():
                raise ArchiveError("archive_io", "Issuer archive unavailable.")
        else:
            output.mkdir(parents=True, exist_ok=True)
        # A sync or folder merge may have populated both names since the last
        # export. Never report success for one of two conflicting originals.
        occupied = [stem for stem in stems if _stem_in_use(output, stem)]
        if len(occupied) == 1:
            retry = _verified_retry(output, occupied[0], identity)
            if retry is not None and archived_number_files(output, strict=True).get(number) == [occupied[0] + ".json"]:
                if correction_files is not None:
                    _check_correction_source(output, correction_files)
                return retry
        if reuse_only:
            raise ArchiveError("retry_missing", "No matching archived invoice.")
        if occupied:
            raise ArchiveError("number_conflict", "The archive already contains this number or filename. Nothing was overwritten.")
        stem = stems[0]
        payloads = {stem + ".pdf": pdf}
        if data["invoice"]["profile"] == "xrechnung":
            payloads[stem + ".xml"] = xml
        sidecar["_archive"] = {"fingerprint": digest(canonical(identity)),
                               "created_at": datetime.now(UTC).isoformat(),
                               "sha256": {name: digest(content) for name, content in payloads.items()}}
        payloads[stem + ".json"] = canonical(sidecar)
        manifest = {"number": number, "seller_revision": seller_revision(current_seller),
                    "sha256": {name: digest(content) for name, content in payloads.items()}}
        if correction_files is not None:
            manifest["correction_files"] = correction_files
        staged = {**payloads, "manifest.json": canonical(manifest)}
        staging = Path(tempfile.mkdtemp(prefix=".archive-stage-", dir=output))
        staged_dir = staging.lstat()
        written = []
        try:
            for name, content in staged.items():
                _write(staging / name, content)
                written.append(name)
            _sync_dir(staging)
            # On an I/O failure after rename the journal stays intact for recovery.
            _publish_invoice(output, seller_file, manifest, expected_issuer=sidecar["issuer_id"], staging=staging,
                             expected_output_scope=expected_output_scope)
        finally:
            # A sync client can recreate the old staging name or add files
            # while we roll back. Never recursively delete those arrivals.
            if staging.exists() and os.path.samestat(staged_dir, staging.lstat()):
                for name in written:
                    path = staging / name
                    if not path.is_symlink() and path.is_file() and path.read_bytes() == staged[name]:
                        path.unlink()
                if not any(staging.iterdir()):
                    staging.rmdir()
        return {"reused": False, "filename": stem + ".pdf",
                "archive_revision": published_revision(output, stem, sidecar["issuer_id"], payloads),
                "files": [str(output / name) for name in payloads]}
