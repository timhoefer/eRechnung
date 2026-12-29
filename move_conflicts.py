"""Check whether combining two invoice archives would change document ownership."""
from __future__ import annotations

import json
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import data_directory
import invoice_revisions
from invoice_archive import (
    ArchiveError,
    archived_number_files,
    invoice_stems,
    lower_suffix_alias,
)

_NumberOwners = dict[str, set[str]]
_NumberIndex = dict[Path, _NumberOwners]
_PathGroups = dict[Path, set[Path]]


def _invoice_number_stems(directory: Path) -> _NumberOwners:
    if directory.is_symlink():
        raise OSError("Linked archive")
    # A partial copy without its sidecar can still be the same document.
    # File contents are verified separately.
    return {number: {Path(name).stem for name in names}
            for number, names in archived_number_files(directory, strict=True).items()}


def _number_conflict(source: _NumberOwners, target: _NumberOwners, before: _NumberOwners) -> bool:
    """A duplicate is safe only if all its owners already coexisted in one archive."""
    for number, target_stems in target.items():
        original = source.get(number, set())
        combined = original | target_stems
        if len(combined) > 1 and not (combined <= original or combined <= before.get(number, set())):
            return True
    return False


def _history_paths(*inventories: _NumberIndex) -> _PathGroups:
    """Use each issuer's actual invoice numbers, including lossy and legacy filenames."""
    reservations: _PathGroups = {}
    for inventory in inventories:
        for directory, by_number in inventory.items():
            for number, stems in by_number.items():
                paths = {directory / ".versions" / name for name in invoice_stems(number)}
                for stem in stems:
                    reservations.setdefault(directory / stem, set()).update(paths)
    return reservations


def _document_part(path: Path) -> bool:
    return path.parent.name == "output" and path.suffix.lower() in {".pdf", ".json", ".xml"}


def _stems(paths: set[Path]) -> Iterable[tuple[tuple[Path, str], str, Path]]:
    for path in paths:
        if _document_part(path):
            directory, name = path.parent, path.stem
        elif path.parent.name == ".versions":
            directory, name = path.parent.parent, path.name
        else:
            continue
        yield (directory, unicodedata.normalize("NFC", name).casefold()), name, path


def stem_alias_conflict(target: Path, source: set[Path], existing: set[Path]) -> bool:
    """Reject distinct document stems that resolve to one bundle on the destination volume."""
    incoming: dict[tuple[Path, str], set[str]] = {}
    for key, name, _ in _stems(source):
        incoming.setdefault(key, set()).add(name)
    # Inspect the actual target rather than guessing case sensitivity from
    # the OS. A second check after copying also covers two incoming aliases.
    for inventory in (existing, source):
        for key, name, path in _stems(inventory):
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


def _group_parts(paths: set[Path]) -> tuple[_PathGroups, _PathGroups]:
    groups: _PathGroups = {}
    histories: _PathGroups = {}
    for path in paths:
        if ".versions" in path.parts[:-1]:
            index = path.parts.index(".versions")
            history = Path(*path.parts[:index + 2])
            histories.setdefault(history, set()).add(path)
        elif _document_part(path):
            groups.setdefault(path.with_suffix(""), set()).add(path)
    return groups, histories


@dataclass(frozen=True)
class BundleCheck:
    """Keep the original ownership evidence for both checks of a data move."""

    source: Path
    target: Path
    source_inventory: set[Path]
    target_inventory: set[Path]
    source_numbers: _NumberIndex
    target_numbers: _NumberIndex
    reservations: _PathGroups

    @classmethod
    def inspect(cls, source: Path, target: Path, archive_dirs: set[Path],
                source_inventory: set[Path], target_inventory: set[Path]) -> BundleCheck:
        source_numbers = {d: _invoice_number_stems(source / d) for d in archive_dirs}
        target_dirs = archive_dirs | {p.parent for p in target_inventory if p.parent.name == "output"}
        target_numbers = {d: _invoice_number_stems(target / d) for d in target_dirs}
        return cls(source, target, source_inventory, target_inventory, source_numbers, target_numbers,
                   _history_paths(source_numbers, target_numbers))

    def conflicts(self, *, after_copy: bool = False) -> bool:
        for directory, before in self.target_numbers.items():
            current = _invoice_number_stems(self.target / directory) if after_copy else before
            if _number_conflict(self.source_numbers.get(directory, {}), current, before):
                return True
        if stem_alias_conflict(self.target, self.source_inventory, self.target_inventory):
            return True

        groups, histories = _group_parts(self.source_inventory | self.target_inventory)
        # Without an active receipt there is no evidence linking two different
        # histories. Moving a complete copy or a subset of it is still safe.
        active = {p for stem in groups for p in self.reservations.get(stem, ())}
        for path, entries in histories.items():
            if path not in active and not (entries <= self.source_inventory or entries <= self.target_inventory):
                return True
        return any(self._bundle_conflict(stem, parts, histories) for stem, parts in groups.items())

    def _bundle_conflict(self, stem: Path, parts: set[Path], histories: _PathGroups) -> bool:
        # Empty history directories reserve a number too, even though no
        # corresponding files appear in the move inventory.
        paths = self.reservations.get(stem, set())
        at_source = {p for p in paths if (self.source / p).exists()}
        at_target = {p for p in paths if (self.target / p).exists()}
        bundle = parts.union(*(histories.get(p, set()) for p in paths))
        # A failed move can leave identical active files beside a conflicting
        # history in the target. Their presence cannot authorize a retry.
        if bundle <= self.source_inventory and at_target <= at_source:
            return False
        if bundle <= self.target_inventory and not at_source and (not at_target or parts.isdisjoint(self.source_inventory)):
            return False
        outputs = [root / stem.parent for root, reserved in ((self.source, at_source), (self.target, at_target))
                   if reserved]
        return self._receipt_conflict(parts, outputs)

    def _original(self, relative: Path) -> Path:
        return (self.source if relative in self.source_inventory else self.target) / relative

    def _documents(self, documents: set[Path]) -> dict[str, Path] | None:
        # Receipts use lowercase extensions. A differently spelled name must
        # resolve to the same file, including after a cross-volume copy.
        actual: dict[str, Path] = {}
        for document in documents:
            path = self._original(document)
            alias = lower_suffix_alias(path)
            if alias is None or alias.name in actual:
                return None
            dst = self.target / document
            if (alias.name != path.name and document in self.source_inventory and dst.exists()
                    and lower_suffix_alias(dst) is None):
                return None
            actual[alias.name] = path
        return actual

    def _receipt_conflict(self, parts: set[Path], outputs: list[Path]) -> bool:
        """Only a verified receipt can establish that separate parts belong together."""
        metadata = [p for p in parts if p.suffix.lower() == ".json"]
        if len(metadata) != 1:
            return True
        sidecar = metadata[0]
        issuer = sidecar.parts[1] if sidecar.parts[0] == "issuers" else "default"
        try:
            path = self._original(sidecar)
            if path.is_symlink():
                return True
            data = json.loads(path.read_bytes())
            if not isinstance(data, dict):
                return True
            actual = self._documents(parts - {sidecar})
            if not actual:
                return True
            document_name = next(iter(actual))
            expected = invoice_revisions.receipt_hashes(data, document_name, issuer)
            if any(expected.get(name) != data_directory.file_hash(path) for name, path in actual.items()):
                return True
            if outputs:
                invoice_revisions.check_merged_history(outputs, document_name, data, issuer)
        except (ArchiveError, FileNotFoundError, ValueError, TypeError):
            return True
        return False
