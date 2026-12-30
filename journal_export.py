"""Read and verify a journal independently of the archive display cache and HTTP."""
from __future__ import annotations

import csv
import io
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import invoice_archive
import invoice_documents
import invoice_journal
import issuer_store
from invoice_journal import JournalConflict
from zugferd import TAX_TREATMENTS, loc


class InvalidSelection(ValueError):
    """The request does not describe a supported selection."""


class MissingSelection(Exception):
    """A selected file is no longer available."""


@dataclass(frozen=True)
class Period:
    start: str = ""
    end: str = ""

    @classmethod
    def from_query(cls, starts: list[str], ends: list[str]) -> Period:
        if len(starts) > 1 or len(ends) > 1:
            raise ValueError("Ambiguous period")
        return cls(starts[0].strip() if starts else "", ends[0].strip() if ends else "")

    def __post_init__(self) -> None:
        for value in (self.start, self.end):
            if value and date.fromisoformat(value).isoformat() != value:
                raise ValueError("Expected YYYY-MM-DD")
        if self.start and self.end and self.start > self.end:
            raise ValueError("Reversed period")

    def contains(self, issue: str) -> bool:
        return (not self.start or issue >= self.start) and (not self.end or issue <= self.end)


def _filename(lang: str, period: Period, only: str | None, selection: bool) -> str:
    if only:
        return f"{Path(only).stem}.csv"
    base, selected, start, end = (("invoices", "_selection", "_from_", "_to_") if lang == "en"
                                  else ("rechnungen", "_auswahl", "_ab_", "_bis_"))
    if selection:
        base += selected
    if period.start:
        base += ("_" if period.end else start) + period.start
    if period.end:
        base += end + period.end
    return base + ".csv"


def _issuer_labels(profiles: dict[str, dict]) -> dict[str, str]:
    # Use the same labels across selections and date ranges. If any collide,
    # append IDs to all, including literal names such as "Acme [default]".
    # A leading apostrophe inserted by _csv_safe may already be part of
    # another name. Check both forms, but escape only when writing the row.
    labels = [p["label"] for p in profiles.values()]
    names = {label.strip().casefold() for label in labels}
    cells = {_csv_safe(label).strip().casefold() for label in labels}
    ambiguous = len(names) < len(labels) or len(cells) < len(labels)
    return {
        identity: (f"{p['label']} [{identity}]" if ambiguous else p["label"])
        for identity, p in profiles.items()
    }


def _csv_safe(value: object) -> str:
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _csv_row(record: dict, number: str, sign: int, lang: str, issuer_label: str | None) -> list[str]:
    treatment = TAX_TREATMENTS[record["tax_treatment"]]
    amounts = []
    for key in ("net", "vat", "gross", "prepaid", "due"):
        # Normalize negative zero after rounding, keeping real reversals negative.
        value = f"{sign * record[key]:z.2f}"
        amounts.append(value if lang == "en" else value.replace(".", ","))
    # Escape text at its source. Only computed amounts can start with a literal minus.
    before = [number, record["date"], record["buyer"], record["country"],
              loc(treatment["label"], lang), record["category"], str(record["rate"])]
    after = [record["currency"], record["type"], record["reference"]]
    if issuer_label is not None:
        after.append(issuer_label)
    return [*map(_csv_safe, before), *amounts, *map(_csv_safe, after)]


def _encode(rows: list[tuple[str, str, list[str]]], lang: str, all_issuers: bool) -> bytes:
    de = lang != "en"
    header = (
        ["Nummer", "Datum", "Kunde", "Land", "Behandlung", "USt-Code",
         "USt-Satz %", "Netto", "USt-Betrag", "Brutto", "Anzahlung", "Zahlbetrag", "Währung", "Belegart", "Originalrechnung"] if de else
        ["Number", "Date", "Customer", "Country", "Treatment", "VAT code",
         "VAT rate %", "Net", "VAT amount", "Gross", "Prepayment", "Amount payable", "Currency", "Document type", "Original invoice"]
    )
    if all_issuers:
        header.append("Aussteller" if de else "Issuer")
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";" if de else ",")
    writer.writerow(header)
    # Sort on the original date and number, before spreadsheet escaping.
    rows.sort(key=lambda row: (row[0], row[1]))
    writer.writerows(cells for _, _, cells in rows)
    return buf.getvalue().encode("utf-8-sig")


def _read_record(path: Path, identity: str, snapshots: dict[Path, str],
                 revision: str | None) -> tuple[str, dict, int]:
    """Always read the full sidecar and check its actual document, even for cached rows."""
    try:
        raw = path.with_suffix(".json").read_bytes()
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise JournalConflict(path.name, "unreadable")
        record = invoice_journal.journal_record(data)
        snapshots.update(invoice_journal.verify_csv_source(path, data, raw, record, identity))
        if revision is not None and revision != invoice_archive.archive_row_revision(path, identity):
            raise JournalConflict(path.name, "changed")
        number = invoice_documents.record_number(data)
        if not number:
            raise JournalConflict(path.name, "unreadable")
        return number, record, -1 if invoice_documents.is_cancellation(data) else 1
    except (ValueError, OSError, ArithmeticError, AttributeError, TypeError, KeyError):
        raise JournalConflict(path.name, "unreadable") from None


def _verified_csv(sources: list[tuple[str, Path]], *, period: Period, lang: str,
                  labels: dict[str, str] | None, revisions: dict[Path, str], full: bool) -> bytes:
    rows = []
    snapshots: dict[Path, str] = {}
    seen_numbers: set[tuple[str, str]] = set()
    for identity, path in sources:
        sidecar = path.with_suffix(".json")
        if not path.is_file() or path.is_symlink() or not sidecar.is_file() or sidecar.is_symlink():
            if not full or invoice_archive.number_from_stem(path.stem) is not None:
                raise JournalConflict(path.name, "unreadable")
            continue
        number, record, sign = _read_record(path, identity, snapshots, revisions.get(path))
        # Conflicting copies may disagree on the date. Check before filtering.
        key = identity, number
        if key in seen_numbers:
            raise JournalConflict(path.name, "duplicate")
        seen_numbers.add(key)
        try:
            if period.contains(record["date"]):
                label = labels[identity] if labels is not None else None
                rows.append((record["date"], number, _csv_row(record, number, sign, lang, label)))
        except (ValueError, ArithmeticError, AttributeError, TypeError, KeyError):
            raise JournalConflict(path.name, "unreadable") from None
    data = _encode(rows, lang, labels is not None)
    invoice_journal.verify_csv_snapshots(snapshots)
    return data


def _document_name(name: str) -> bool:
    path = Path(name)
    return path.name == name and path.suffix.lower() in {".pdf", ".xml"}


@dataclass(frozen=True)
class JournalExport:
    root: Path
    issuer: str | None
    profiles: Callable[[], list[dict]]
    output_dir: Callable[[str], Path]

    def _profiles(self) -> dict[str, dict]:
        try:
            return issuer_store.archive_profiles(self.profiles(), self.issuer)
        except OSError as exc:
            raise JournalConflict("issuers", "issuer") from exc

    def _selected_sources(
        self, profiles: dict[str, dict], entries: list,
    ) -> tuple[list[tuple[str, Path]], dict[Path, str]]:
        documents: dict[str, dict[str, Path]] = {}
        sources: dict[tuple[str, str], Path] = {}
        revisions: dict[Path, str] = {}
        for entry in entries:
            if not isinstance(entry, list) or len(entry) not in (2, 3) or not all(isinstance(v, str) for v in entry):
                raise InvalidSelection
            identity, filename = entry[:2]
            if identity not in profiles or not _document_name(filename):
                raise InvalidSelection
            path = self.output_dir(identity) / filename
            if path.is_symlink() or not path.is_file():
                raise MissingSelection
            if identity not in documents:
                documents[identity] = {p.stem: p for p in invoice_archive.archive_documents(self.output_dir(identity))}
            canonical = documents[identity].get(path.stem)
            if canonical is None:
                raise MissingSelection
            # Validate every UI revision before deduplicating PDF/XML pairs.
            # Direct API clients can still request current files by issuer/name.
            if len(entry) == 3:
                revision = entry[2]
                if not revision or revision != invoice_archive.archive_row_revision(canonical, identity):
                    raise JournalConflict(filename, "changed")
                revisions[canonical] = revision
            key = identity, canonical.name
            if key not in sources:
                sources[key] = self.output_dir(identity) / canonical.name
        return [(identity, path) for (identity, _), path in sources.items()], revisions

    def render(self, *, lang: str, period: Period, only: str | None = None,
               entries: list | None = None) -> tuple[str, bytes]:
        """Return filename and bytes only after all inputs have been rechecked."""
        if only and self.issuer is None:
            # One filename can belong to several issuers.
            raise InvalidSelection
        if entries is not None and (only or period.start or period.end or not entries or len(entries) > 10000):
            raise InvalidSelection
        profiles = self._profiles()
        labels = _issuer_labels(profiles) if self.issuer is None else None
        inventory = None
        revisions: dict[Path, str] = {}
        if entries is not None:
            sources, revisions = self._selected_sources(profiles, entries)
        else:
            identities = profiles if self.issuer is None else [self.issuer]
            sources = [(identity, p) for identity in identities
                       for p in invoice_archive.archive_documents(self.output_dir(identity))
                       if not only or (_document_name(only) and p.stem == Path(only).stem)]
            if only and not sources:
                raise JournalConflict(Path(only).name, "unreadable")
            if not only:
                inventory = invoice_journal.verify_csv_inventory(self.root, set(profiles), sources, self.issuer)

        data = _verified_csv(sources, period=period, lang=lang, labels=labels, revisions=revisions,
                             full=inventory is not None)
        if inventory is not None:
            # Sync is outside the app lock. Checksums cannot detect new files,
            # unfinished transactions or changed labels. Recheck the whole scope.
            current = self._profiles()
            if current != profiles:
                reason = "issuer" if profiles.keys() - current.keys() else "changed"
                raise JournalConflict("seller.json", reason)
            invoice_journal.verify_csv_inventory(self.root, set(profiles), sources, self.issuer, previous=inventory)
        return _filename(lang, period, only, entries is not None), data
