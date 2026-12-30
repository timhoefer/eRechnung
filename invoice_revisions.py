"""Versioned replacement of explicitly confirmed, unissued invoices.

Old bytes are durably published in the history before any current file changes.
Recovery accepts only the captured old or newly validated bytes at each target.
"""
from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple, NoReturn

from invoice_archive import (
    ArchiveError,
    _check_output_scope,
    _finish_journal,
    _matches,
    _move_to_journal,
    _number_inventory,
    _read,
    _remove_known,
    _rename_exclusive,
    _revision_entry,
    _stage_with_backup,
    _sync_dir,
    _write,
    archive_bundle_names,
    archive_created_at,
    archive_row_revision,
    archived_number_files,
    belongs_to_issuer,
    canonical,
    check_history_reservation,
    check_xml_sibling,
    comparison_fingerprint,
    data_lock,
    digest,
    document_hashes,
    has_alternate_invoice,
    invoice_stems,
    matches_issuer_identity,
    published_revision,
    recover_archive,
    seller_details,
)
from invoice_journal import JournalConflict, csv_source, journal_record, verify_document


def _fail() -> NoReturn:
    raise ArchiveError("revision_conflict", "The invoice changed or its saved files are incomplete.")


def _stem(source: str) -> str:
    if not isinstance(source, str) or Path(source).name != source or Path(source).suffix not in {".pdf", ".xml"}:
        _fail()
    return Path(source).stem


def _history_folder(output: Path, source: str) -> Path:
    path = output / ".versions" / _stem(source)
    if any(p.is_symlink() or p.is_junction() for p in (output, path.parent, path)):
        _fail()
    return path


def _history(output: Path, source: str, version: str) -> Path:
    if not isinstance(version, str) or not re.fullmatch(r"[a-f0-9]{32}", version):
        _fail()
    path = _history_folder(output, source) / version
    if path.is_symlink() or path.is_junction():
        _fail()
    return path


def _verify_files(directory: Path, hashes: dict) -> None:
    if not hashes or not all(isinstance(h, str) and _matches(directory / n, h) for n, h in hashes.items()):
        _fail()


def receipt_hashes(data: dict, source: str, issuer: str) -> dict[str, str]:
    """Validate the saved billing data before trusting its document checksums."""
    stem = _stem(source)
    inv, receipt = data.get("invoice", {}), data.get("_archive", {})
    if (not isinstance(inv, dict)
            or not isinstance(receipt, dict) or not isinstance(inv.get("number"), str)
            or inv.get("profile") not in ("en16931", "xrechnung")
            or stem not in invoice_stems(inv["number"])):
        _fail()
    expected = {stem + ".pdf"} | ({stem + ".xml"} if inv["profile"] == "xrechnung" else set())
    hashes = receipt.get("sha256")
    if (not isinstance(hashes, dict) or set(hashes) != expected or source not in expected
            or not all(isinstance(value, str) for value in hashes.values())):
        _fail()
    if not matches_issuer_identity(data, issuer):
        _fail()
    return hashes


def _read_sidecar(path: Path) -> tuple[dict, str]:
    """Bind the returned data to the hash of the very same read."""
    if path.is_symlink() or not path.is_file():
        _fail()
    raw = path.read_bytes()
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError:
        _fail()
    if not isinstance(data, dict):
        _fail()
    return data, digest(raw)


def _linked_record(outputs: list[Path], source: str, current: dict, issuer: str, version: str, *,
                   stale_checksum: str | None = None, verify_files: bool = False) -> tuple[dict, dict]:
    """Verify one link without reading unrelated backups or following a gap."""
    directories = [_history(output, source, version) for output in outputs]

    def locate(name: str) -> Path:
        # A move can reunite individual files of one backup. Duplicate
        # files have already been compared by the move's inventory check.
        for directory in directories:
            path = directory / name
            if path.is_symlink():
                _fail()
            if path.is_file():
                return path
        _fail()

    record = _read(locate("version.json"))
    stem = _stem(source)
    number = current["invoice"]["number"]
    created = archive_created_at(current)
    if (created is None or record.get("id") != version or record.get("number") != number
            or _stem(record.get("source", "")) != stem or not isinstance(record.get("saved_at"), str)):
        _fail()
    sidecar = stem + ".json"
    previous, checksum = _read_sidecar(locate(sidecar))
    expected = receipt_hashes(previous, record["source"], issuer)
    # A desktop single-invoice CSV belongs to the saved version, never to
    # the document receipt. Even read-only history must verify its contents.
    hashes = record.get("sha256")
    bundle = {**expected, sidecar: checksum}
    csv = stem + ".csv"
    if isinstance(hashes, dict) and csv in hashes:
        bundle[csv] = digest(locate(csv).read_bytes())
    if (previous["invoice"]["number"] != number or archive_created_at(previous) != created
            or hashes != bundle):
        _fail()
    if stale_checksum is not None:
        if checksum != stale_checksum:
            _fail()
    elif record["saved_at"] != current["_archive"].get("revised_at"):
        _fail()
    # Do not advertise missing documents. The bytes are checked at download
    # or before writing, without re-reading every PDF on the archive page.
    for name, checksum in expected.items():
        path = locate(name)
        if verify_files and not _matches(path, checksum):
            _fail()
    return record, previous


def _history_inventory(outputs: list[Path], source: str, number: str) -> dict:
    """Track competing reservations and files that can change while hashing older PDFs."""
    inventory = {}
    for output in outputs:
        check_history_reservation(output, number, revised_stem=_stem(source))
        directory = _history_folder(output, source)
        if not directory.is_dir():
            _fail()
        for path in directory.iterdir():
            if path.is_dir() or path.is_symlink() or path.is_junction():
                inventory[output, path.name] = _number_inventory(_history(output, source, path.name), include_csv=True)
    return inventory


def check_merged_history(outputs: list[Path], source: str, data: dict, issuer: str) -> None:
    """Verify every contributing history before writing or reuniting a split archive."""
    receipt_hashes(data, source, issuer)
    number = data["invoice"]["number"]
    inventory = _history_inventory(outputs, source, number)
    locations: dict[str, list[Path]] = {}
    for output, name in inventory:
        locations.setdefault(name, []).append(output)
    if not locations:
        _fail()
    # Follow the chain from the active receipt. Consume each version once,
    # stopping if the remaining directories cannot be reached without a gap.
    while locations:
        version = data["_archive"].get("revision_id")
        if not isinstance(version, str) or version not in locations:
            _fail()
        _, data = _linked_record(locations.pop(version), source, data, issuer, version, verify_files=True)
    if inventory != _history_inventory(outputs, source, number):
        _fail()


def check_history_owner(output: Path, source: str, data: dict, issuer: str, *, retry: bool = False) -> None:
    """Only exempt a reserved stem when the exact predecessor is present."""
    stem = _stem(source)
    # An identical retry is read-only. It can reuse a verified invoice if
    # the whole history is offline, but must never adopt a different history.
    if "revision_id" in data["_archive"] and (not retry or (output / ".versions" / stem).is_dir()):
        check_merged_history([output], source, data, issuer)
    else:
        check_history_reservation(output, data["invoice"]["number"])


def history_actions(document: Path, summary: dict, issuer: str) -> tuple[bool, bool]:
    """Return history and edit visibility using only a previously checked row summary."""
    output = document.parent
    receipt = summary.get("_archive")
    invoice = summary.get("invoice")
    if not isinstance(receipt, dict) or not isinstance(invoice, dict) or not isinstance(invoice.get("number"), str):
        return False, False
    revised = "revision_id" in receipt
    try:
        if revised:
            _linked_record([output], document.name, summary, issuer, receipt["revision_id"])
    except (ArchiveError, OSError):
        return False, False
    try:
        check_history_reservation(output, invoice["number"], revised_stem=document.stem if revised else None)
    except (ArchiveError, OSError):
        return revised, False
    return revised, True


def capture_bundle(output: Path, source: str, issuer: str, *, for_deletion: bool) -> tuple[dict, dict[str, str]]:
    """Only group documents that the invoice receipt identifies as belonging together."""
    stem = _stem(source)
    if output.is_symlink():
        _fail()
    document = output / source
    revision = archive_row_revision(document, issuer) if for_deletion else None
    data: dict = {}
    captured: dict[str, str] = {}
    source_bytes = None
    # Validation receipts may be refreshed during editing.
    for name in sorted(archive_bundle_names(stem, include_validation=for_deletion)):
        path = output / name
        if path.is_symlink() or (path.exists() and not path.is_file()):
            _fail()
        if path.is_file():
            if name == stem + ".json":
                data, captured[name] = _read_sidecar(path)
            elif name == source:
                source_bytes = path.read_bytes()
                captured[name] = digest(source_bytes)
            else:
                captured[name] = digest(path.read_bytes())
    documents = document_hashes(captured)
    if source_bytes is None or not belongs_to_issuer(data, issuer):
        _fail()
    if for_deletion and "_archive" not in data:
        # A filename cannot establish ownership of a second document. When
        # metadata exists, verify it against the exact bytes bound to the prompt.
        if len(documents) != 1:
            _fail()
        if stem + ".json" in captured:
            try:
                if csv_source(document, data) != document:
                    _fail()
                verify_document(document, source_bytes, journal_record(data))
            except (ValueError, KeyError, TypeError, AttributeError, ArithmeticError, JournalConflict):
                _fail()
    else:
        expected = receipt_hashes(data, source, issuer)
        # A standalone XRechnung can be deleted without its optional PDF view.
        if for_deletion and set(documents) == {stem + ".xml"}:
            expected = {source: expected[source]}
        if documents != expected:
            _fail()
    # Direct deletion requests can arrive without a displayed row revision.
    if for_deletion and (not revision or revision != archive_row_revision(document, issuer)):
        _fail()
    return data, captured


def snapshot(output: Path, source: str, issuer: str) -> tuple[dict, dict]:
    """Capture a complete modern archive record, never guess from a loose PDF."""
    data, captured = capture_bundle(output, source, issuer, for_deletion=False)
    if archive_created_at(data) is None:
        _fail()
    check_history_owner(output, source, data, issuer)
    _check_owner(output, _stem(source), data["invoice"]["number"])
    return data, captured


def source_for_grant(output: Path, grant: dict) -> dict:
    """Read the exact approved original, also after a successful retry."""
    stem = _stem(grant["source"])
    sidecar = stem + ".json"
    original, checksum = _read_sidecar(output / sidecar)
    directory = output
    if original.get("_archive", {}).get("revision_id") == grant["id"]:
        directory = _history(output, grant["source"], grant["id"])
        original, checksum = _read_sidecar(directory / sidecar)
    if checksum != grant["sha256"].get(sidecar):
        _fail()
    _verify_files(directory, {name: h for name, h in grant["sha256"].items() if name != sidecar})
    # New sibling files arriving while editing also invalidate the approval.
    if directory == output:
        actual = {n for n in archive_bundle_names(stem, include_validation=False)
                  if (output / n).exists() or (output / n).is_symlink()}
        if actual != set(grant["sha256"]):
            _fail()
    return original


def _check_owner(output: Path, stem: str, number: str, *, missing_sidecar: bool = False) -> None:
    """An interrupted revision owns exactly its own sidecar, even across a format change."""
    # Between the two exclusive renames the original sidecar is in the
    # journal. Recovery verifies its checksum before allowing this gap.
    expected = [] if missing_sidecar else [stem + ".json"]
    if (has_alternate_invoice(output / (stem + ".pdf"))
            or archived_number_files(output, strict=True).get(number, []) != expected):
        _fail()


def _displace(target: Path, checksum: str) -> None:
    """Capture the exact file we remove. Never replace a concurrent arrival."""
    displaced = target.parent / ".archive-pending" / _revision_entry(target.name, ".displaced")
    if target.exists() or target.is_symlink():
        # Sync may have restored the original during a crash. Only retire
        # our verified scratch duplicate, never overwrite a new arrival.
        if displaced.exists():
            if not _matches(target, checksum):
                _fail()
            _remove_known(displaced.parent, {displaced.name: checksum})
        _move_to_journal(target, displaced, checksum)
    elif not _matches(displaced, checksum):
        _fail()


def _check_revision_history(output: Path, source: str, original: dict, staged: dict,
                            record: dict, *, backup_pending: bool) -> None:
    """Include the newly saved backup as soon as it has left the journal."""
    issuer = original.get("issuer_id", "default")
    stem = _stem(source)
    if not backup_pending:
        history = _history(output, source, record["id"])
        if _read(history / "version.json") != record:
            _fail()
        check_merged_history([output], stem + ".pdf", staged, issuer)
    elif "revision_id" in original["_archive"]:
        check_merged_history([output], source, original, issuer)
    else:
        # mkdir may have completed just before an interrupted first rename.
        check_history_reservation(output, record["number"], revised_stem=stem)
        folder = _history_folder(output, source)
        if folder.exists() and any(folder.iterdir()):
            _fail()


def recover_revision(output: Path, manifest: dict, *, expected_issuer: str) -> None:
    pending = output / ".archive-pending"
    source, version = manifest.get("source", ""), manifest.get("id", "")
    stem = _stem(source)
    history = _history(output, source, version)
    old, new = manifest.get("previous"), manifest.get("sha256")
    if (not isinstance(old, dict) or not isinstance(new, dict)
            or not set(old) <= archive_bundle_names(stem, include_validation=False)
            or not {stem + ".json", source} <= set(old)
            or set(new) not in ({stem + ".json", stem + ".pdf"},
                                {stem + ".json", stem + ".pdf", stem + ".xml"})):
        _fail()
    _verify_files(pending, new)
    previous = history if history.exists() else pending / "previous"
    if previous.is_symlink():
        _fail()
    _verify_files(previous, old)
    record = _read(previous / "version.json")
    number = record.get("number")
    staged = _read(pending / (stem + ".json"))
    invoice = staged.get("invoice")
    if (record != manifest.get("record") or record.get("sha256") != old
            or not isinstance(number, str) or stem not in invoice_stems(number)
            or not isinstance(invoice, dict) or invoice.get("number") != number):
        _fail()
    original = _read(previous / (stem + ".json"))
    if (receipt_hashes(original, source, expected_issuer) != document_hashes(old)
            or receipt_hashes(staged, stem + ".pdf", expected_issuer) != document_hashes(new)
            or staged["_archive"].get("revision_id") != version):
        _fail()
    # Complete preflight before changing anything, including after a crash.
    missing_sidecar = False
    for name in old.keys() | new.keys():
        path = output / name
        displaced = pending / _revision_entry(name, ".displaced")
        if path.is_symlink() or displaced.is_symlink():
            _fail()
        if displaced.exists() and (name not in old or not _matches(displaced, old[name])):
            _fail()
        if path.exists():
            if not ((name in old and _matches(path, old[name])) or (name in new and _matches(path, new[name]))):
                _fail()
        elif name in old and name in new:
            if not displaced.exists():
                _fail()
            if name.endswith(".json"):
                missing_sidecar = True

    def other_files() -> dict[str, tuple[int, ...]]:
        # Our own targets change during publication and are verified by hash.
        inventory = _number_inventory(output, include_csv=True)
        for name in old.keys() | new.keys():
            inventory.pop(name, None)
        return inventory

    before: dict[str, tuple[int, ...]] | None = None

    def recheck_owner(*, missing: bool = False, complete: bool = False, backup_pending: bool = False) -> None:
        # Avoid rereading every archived JSON unless another invoice changed.
        nonlocal before
        # Check the active directory last. A sync may have added a sibling
        # while we were reading older documents in the history.
        _check_revision_history(output, source, original, staged, record, backup_pending=backup_pending)
        current = other_files()
        # During a format switch the old XML is displaced only after the PDF.
        xml = stem + ".xml"
        check_xml_sibling(output, stem, current, expected=xml in new or (not complete and xml in old))
        # A stale CSV lives only in the backup after a revision. Never
        # displace a different CSV that arrived during publication.
        csv = output / (stem + ".csv")
        if (csv.exists() or csv.is_symlink()) and (
                complete or csv.name not in old or not _matches(csv, old[csv.name])):
            _fail()
        if before != current:
            _check_owner(output, stem, number, missing_sidecar=missing)
            if current != other_files():
                _fail()
            before = current

    recheck_owner(missing=missing_sidecar, backup_pending=previous != history)
    if previous != history:
        # Never recreate a disconnected output directory through its children.
        history.parent.parent.mkdir(exist_ok=True)
        history.parent.mkdir(exist_ok=True)
        _sync_dir(output)
        _sync_dir(history.parent.parent)
        _sync_dir(history.parent)
        previous.rename(history)
        _sync_dir(history.parent)
        _sync_dir(pending)
    for name in sorted(new, key=lambda n: n.endswith(".pdf")):
        target = output / name
        if _matches(target, new[name]):
            continue
        if target.exists() and (name not in old or not _matches(target, old[name])):
            _fail()
        temporary = pending / _revision_entry(name, ".publish")
        if temporary.is_symlink() or (temporary.exists() and not temporary.is_file()):
            _fail()
        if temporary.exists():
            if not _matches(temporary, new[name]):
                # Only this disposable publication copy may be incomplete after
                # a failed write. Its staged source and the original backup have
                # already been verified above; never repair either of those.
                if not (pending / name).read_bytes().startswith(temporary.read_bytes()):
                    _fail()
                temporary.unlink()
        if not temporary.exists():
            _write(temporary, (pending / name).read_bytes())
        if not _matches(temporary, new[name]):
            _fail()
        if name.endswith(".pdf"):
            recheck_owner()
        if name in old:
            _displace(target, old[name])
            if name.endswith(".pdf"):
                # A sync can finish while the old PDF is being moved. On a
                # conflict put back only our own original, never a new arrival.
                try:
                    recheck_owner()
                except (OSError, ArchiveError):
                    displaced = pending / _revision_entry(name, ".displaced")
                    if _matches(displaced, old[name]) and not target.exists() and not target.is_symlink():
                        _rename_exclusive(displaced, target)
                        _sync_dir(output)
                        _sync_dir(pending)
                    raise
        _rename_exclusive(temporary, target)
        _sync_dir(output)
        _sync_dir(pending)
    for name in old.keys() - new.keys():
        target = output / name
        if target.exists() or target.is_symlink():
            _displace(target, old[name])
            if target.exists() or target.is_symlink():
                _fail()
    _verify_files(output, new)
    # Check history and sibling files at commit, while recovery is still possible.
    _finish_journal(output, manifest, check_revision=lambda: recheck_owner(complete=True))


def revise_invoice(data: dict, pdf: bytes, xml: bytes, output: Path, seller_file: Path,
                   grant: dict, lock_directory: Path | None = None, *, expected_output_scope: str | None = None,
                   reuse_only: bool = False) -> dict:
    with data_lock(lock_directory or seller_file.parent):
        recover_archive(output, seller_file, expected_issuer=data.get("issuer_id", "default"),
                        expected_output_scope=expected_output_scope)
        if _read(seller_file).get("_deleted"):
            _fail()
        original = source_for_grant(output, grant)
        stem = _stem(grant["source"])
        sidecar = {key: data[key] for key in ("seller", "buyer", "invoice", "items")}
        sidecar["issuer_id"] = data.get("issuer_id", "default")
        if data["invoice"]["number"] != original["invoice"]["number"]:
            _fail()
        identity = dict(sidecar, seller=seller_details(sidecar["seller"]))
        document = output / (stem + ".pdf")
        revision = archive_row_revision(document, sidecar["issuer_id"])
        current = _read(output / (stem + ".json"))
        expected_fingerprint = comparison_fingerprint(identity, current.get("invoice"))
        retry = current.get("_archive", {}).get("revision_id") == grant["id"]
        # The document version must cover both the fingerprint and the verified files.
        verified, hashes = snapshot(output, document.name if retry else grant["source"], sidecar["issuer_id"])
        if (not revision or revision != archive_row_revision(document, sidecar["issuer_id"])
                or current != verified or (not retry and hashes != grant["sha256"])):
            _fail()
        if current["_archive"].get("fingerprint") == expected_fingerprint:
            return {"reused": True, "filename": document.name, "archive_revision": revision}
        if reuse_only:
            raise ArchiveError("retry_missing", "No matching archived invoice.")
        if retry:
            _fail()
        payloads = {stem + ".pdf": pdf}
        if data["invoice"]["profile"] == "xrechnung":
            payloads[stem + ".xml"] = xml
        stamp = datetime.now(UTC).isoformat()
        sidecar["_archive"] = {
            "fingerprint": digest(canonical(identity)), "created_at": original["_archive"]["created_at"],
            "revised_at": stamp, "revision_id": grant["id"],
            "sha256": {n: digest(raw) for n, raw in payloads.items()},
        }
        payloads[stem + ".json"] = canonical(sidecar)
        record = {"id": grant["id"], "source": grant["source"], "saved_at": stamp,
                  "number": data["invoice"]["number"], "sha256": hashes,
                  "declaration": "not_sent_or_booked"}
        with _stage_with_backup(output) as (stage, written, backed_up):
            for name, checksum in hashes.items():
                raw = (output / name).read_bytes()
                if digest(raw) != checksum:
                    _fail()  # Never commit a journal with an unusable backup.
                _write(stage / "previous" / name, raw)
                backed_up[name] = checksum
            _write(stage / "previous" / "version.json", canonical(record))
            backed_up["version.json"] = digest(canonical(record))
            _sync_dir(stage / "previous")
            for name, raw in payloads.items():
                _write(stage / name, raw)
                written[name] = digest(raw)
            manifest = canonical({
                "type": "revision", "id": grant["id"], "source": grant["source"],
                "previous": hashes, "record": record,
                "sha256": written,
            })
            _write(stage / "manifest.json", manifest)
            written["manifest.json"] = digest(manifest)
            _sync_dir(stage)
            _check_output_scope(output, expected_output_scope)
            stage.rename(output / ".archive-pending")
            _sync_dir(output)
        recover_archive(output, seller_file, expected_issuer=sidecar["issuer_id"],
                        expected_output_scope=expected_output_scope)
        return {"reused": False, "filename": stem + ".pdf",
                "archive_revision": published_revision(output, stem, sidecar["issuer_id"], payloads)}


def versions(output: Path, source: str) -> list[dict]:
    parent = _history_folder(output, source)
    if not parent.is_dir():
        return []
    result = []
    for path in parent.iterdir():
        if not path.is_dir() or path.is_symlink() or not re.fullmatch(r"[a-f0-9]{32}", path.name):
            continue
        record = _read(path / "version.json")
        if (record.get("id") != path.name or _stem(record.get("source", "")) != _stem(source)
                or not isinstance(record.get("saved_at"), str) or not isinstance(record.get("sha256"), dict)):
            _fail()
        result.append(record)
    return sorted(result, key=lambda r: r["saved_at"], reverse=True)


class VersionHistory(NamedTuple):
    records: list[dict]
    incomplete: bool


def linked_versions(output: Path, source: str, issuer: str) -> VersionHistory:
    """Return the verified prefix only. Never jump over a missing or invalid link."""
    stem = _stem(source)
    sidecar = stem + ".json"
    current, current_checksum = _read_sidecar(output / sidecar)
    active_hash = receipt_hashes(current, source, issuer)[source]
    version = current["_archive"].get("revision_id")
    stale_checksum = None
    if not _matches(output / source, active_hash):
        # A stale sidecar can identify an exact backup, independently of the
        # mismatched document. A newly published sidecar can also precede its
        # PDF during recovery, while the verified predecessor is still active.
        history = versions(output, source)
        backups = [r for r in history if r["sha256"].get(sidecar) == current_checksum]
        if len(backups) == 1:
            version = backups[0]["id"]
            stale_checksum = current_checksum
        elif not any(r["id"] == version and _matches(output / source, r["sha256"].get(source, ""))
                     for r in history):
            _fail()
    chain: dict[str, dict] = {}
    while version is not None:
        try:
            record, previous = _linked_record([output], source, current, issuer, version, stale_checksum=stale_checksum)
            if version in chain:
                _fail()
        except (OSError, ArchiveError):
            return VersionHistory(list(chain.values()), incomplete=True)
        chain[version] = record
        current = previous
        stale_checksum = None
        version = current["_archive"].get("revision_id")
    return VersionHistory(list(chain.values()), incomplete=False)


def read_version_file(output: Path, source: str, version: str, extension: str, *,
                      issuer: str | None = None) -> tuple[Path, bytes]:
    """Return the exact bytes verified against the history record."""
    directory = _history(output, source, version)
    if issuer is None:
        # Low-level recovery can inspect the backup even between two renames.
        record = _read(directory / "version.json")
    else:
        history = linked_versions(output, source, issuer)
        record = next((r for r in history.records if r["id"] == version), {})
    name = _stem(source) + "." + extension
    hashes = record.get("sha256")
    if (extension not in {"pdf", "xml"} or record.get("id") != version
            or _stem(record.get("source", "")) != _stem(source)
            or not isinstance(hashes, dict) or name not in hashes):
        _fail()
    path = directory / name
    if path.is_symlink() or not path.is_file():
        _fail()
    raw = path.read_bytes()
    if digest(raw) != hashes[name]:
        _fail()
    return path, raw


def version_file(output: Path, source: str, version: str, extension: str) -> Path:
    return read_version_file(output, source, version, extension)[0]
