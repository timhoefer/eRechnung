"""Recognize an archive across restarts without relying on its mount path.

The local installation remembers which archive it accepted. The portable half
lives in output so the existing verified data move also transfers it. No user
or machine identifiers are needed. Call prepare under both app and data locks.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import stat
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

import issuer_store
import upgrade_snapshot
from invoice_archive import _sync_dir, _write

INSTALLATION = ".erechnung-installation.json"
MARKER = ".erechnung-archive-id"
_ID = re.compile(r"[0-9a-f]{32}")
_MASTER = ("seller.json", "customers.json", "invoice_designs.json", "issuer_preferences.json")


class ArchiveMismatch(Exception):
    """The selected folder does not prove continuity with the last open one."""


def _read(path: Path) -> bytes | None:
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(mode):
        raise ArchiveMismatch
    return path.read_bytes()


def _marker(folder: Path) -> str | None:
    raw = _read(folder / "output" / MARKER)
    if raw is None:
        return None
    value = raw.decode("ascii")
    if not _ID.fullmatch(value):
        raise ArchiveMismatch
    return value


def _state(base: Path) -> dict | None:
    raw = _read(base / INSTALLATION)
    if raw is None:
        return None
    state = json.loads(raw)
    if not (isinstance(state, dict) and isinstance(state.get("id"), str)
            and _ID.fullmatch(state["id"]) and isinstance(state.get("version"), str)
            and isinstance(state.get("required"), list)
            and all(isinstance(name, str) and (name in _MASTER or _ID.fullmatch(name))
                    for name in state["required"])):
        raise ArchiveMismatch
    return state


def output_empty(directory: Path, *, allow_marker: bool = False) -> bool:
    """Finder settings alone do not turn a fresh installation into an archive."""
    for entry in directory.iterdir():
        if entry.name == ".DS_Store" or (allow_marker and entry.name == MARKER):
            if stat.S_ISREG(entry.lstat().st_mode):
                continue
        return False
    return True


def _masters(folder: Path) -> list[str]:
    present = []
    for name in _MASTER:
        try:
            mode = (folder / name).lstat().st_mode
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(mode):
            raise ArchiveMismatch
        present.append(name)
    # Additional profiles are retired in place. Disappearance is never a
    # normal side effect of deleting an issuer through the interface.
    profiles = folder / "issuers"
    try:
        mode = profiles.lstat().st_mode
    except FileNotFoundError:
        return present
    if not stat.S_ISDIR(mode) or profiles.is_junction():
        raise ArchiveMismatch
    for child in sorted(profiles.iterdir()):
        if not _ID.fullmatch(child.name):
            continue
        if (not stat.S_ISDIR(child.lstat().st_mode) or child.is_junction()
                or not stat.S_ISREG((child / "seller.json").lstat().st_mode)
                or not stat.S_ISDIR((child / "output").lstat().st_mode)
                or (child / "output").is_junction()):
            raise ArchiveMismatch
        present.append(child.name)
    return present


@dataclass(frozen=True)
class Review:
    scope: str
    name: str
    number: str
    empty: bool


def _review(folder: Path, marker: str | None) -> Review:
    """Bind the one-time choice to the actual profile shown on the page."""
    all_profiles = issuer_store.issuer_profiles(folder)
    profiles = [p for p in all_profiles if not p["deleted"]]
    if not profiles:
        raise ArchiveMismatch
    selected = issuer_store.default_issuer(folder, profiles)
    preferences = _read(folder / "issuer_preferences.json")
    if preferences is not None:
        preference = json.loads(preferences)
        # A retired default can still be saved in preferences. Match the
        # editor's fallback only if the retired profile is actually present.
        if not isinstance(preference, dict):
            raise ArchiveMismatch
        preferred = preference.get("default_issuer", selected)
        if preferred != selected and not any(p["id"] == preferred and p["deleted"] for p in all_profiles):
            raise ArchiveMismatch
    profile = issuer_store.issuer_directory(folder, selected)
    raw = _read(profile / "seller.json")
    seller = json.loads(raw) if raw is not None else {}
    if not issuer_store.valid_seller(seller):
        raise ArchiveMismatch
    scope = issuer_store.issuer_scope(folder)
    fingerprint = hashlib.sha256(scope.encode() + selected.encode() + (marker or "").encode() + (raw or b"")).hexdigest()
    return Review(fingerprint, seller.get("name") or seller.get("profile_label") or "",
                  seller.get("last_invoice_number", ""), raw is None)


@dataclass
class ArchiveGuard:
    local: Path
    version: str
    fresh: str | None = None
    needs_review: bool = False
    active: str | None = None

    def check(self, folder: Path) -> None:
        """Also reject an archive exchanged while the application is open."""
        state = _state(self.local)
        if self.active and (not state or self.active != state["id"] or self.version != state["version"]):
            raise ArchiveMismatch
        if state and (_marker(folder) != state["id"]
                      or not set(state["required"]).issubset(_masters(folder))):
            raise ArchiveMismatch

    def remember_files(self, folder: Path, write_json: Callable) -> None:
        """New profiles become mandatory as soon as the first save succeeds."""
        if not self.active:
            return
        self.check(folder)
        state = _state(self.local)
        if not state or state["id"] != self.active:
            raise ArchiveMismatch
        masters = _masters(folder)
        if state["required"] != masters:
            if not set(state["required"]).issubset(masters):
                raise ArchiveMismatch
            write_json(self.local / INSTALLATION, dict(state, required=masters))

    def prepare(self, folder: Path, write_json: Callable, approved: str = "") -> Review | None:
        self.check(folder)
        if self.active:
            return None
        state = _state(self.local)
        marker = _marker(folder)
        masters = _masters(folder)
        scope = issuer_store.issuer_scope(folder)
        fresh = (self.fresh == scope and not state and not marker and not masters
                 and not os.path.lexists(folder / "issuers") and not os.path.lexists(folder / "exports")
                 and output_empty(folder / "output"))
        review = None
        if not state and not fresh:
            review = _review(folder, marker)
            # Old versions had no portable identity. Do not silently adopt a
            # different issuer on an external drive or a leftover empty output.
            if (self.needs_review or marker or review.empty) and approved != review.scope:
                return review
        backup = not fresh and (not state or state["version"] != self.version)
        self._enroll(folder, write_json, state, marker, masters, scope, backup=backup, review=review)
        return None

    def empty(self, folder: Path) -> bool:
        """Only onboarding on a truly blank profile may adopt another ID."""
        self.check(folder)
        return (bool(self.active) and not _masters(folder) and not os.path.lexists(folder / "exports")
                and output_empty(folder / "output", allow_marker=True))

    def can_reconnect(self, folder: Path) -> bool:
        try:
            self.check(folder)
            return not self.active and _state(self.local) is None
        except (ArchiveMismatch, ValueError, OSError):
            return True

    def restore_copy(self, selected: Path, destination: Path) -> Path:
        state = _state(self.local)
        return upgrade_snapshot.restore_snapshot(
            selected, destination, expected_id=state["id"] if state else self.active)

    def select(self, folder: Path, write_json: Callable, activate: Callable,
               *, blank: Path | None = None, restored: bool = False) -> None:
        """Open an explicitly selected existing folder, never merge it."""
        state = _state(self.local)
        marker = _marker(folder)
        masters = _masters(folder)
        if restored:
            # Only a newly verified copy may predate later required files.
            if not marker or (state and marker != state["id"]):
                raise ArchiveMismatch
        elif blank is None or not self.empty(blank) or not masters:
            raise ArchiveMismatch
        review = None if restored else _review(folder, marker)
        if review and review.empty:
            raise ArchiveMismatch
        self._enroll(folder, write_json, state, marker, masters, issuer_store.issuer_scope(folder),
                     backup=not restored, review=review, activate=activate)
        if blank and state and state["id"] != self.active:
            # Release only the unused onboarding marker. Leaving this behind
            # would prevent a verified move back to the default folder.
            with suppress(OSError, ArchiveMismatch, ValueError):
                if (_marker(blank) == state["id"] and not _masters(blank)
                        and output_empty(blank / "output", allow_marker=True)):
                    (blank / "output" / MARKER).unlink()

    def _enroll(self, folder: Path, write_json: Callable, state: dict | None, marker: str | None,
                masters: list[str], scope: str, *, backup: bool, review: Review | None,
                activate: Callable | None = None) -> None:
        identity = marker or secrets.token_hex(16)
        if backup:
            upgrade_snapshot.create_snapshot(self.local, folder, self.version, archive_id=identity)
        # A sync can replace the reviewed seller without renaming any file.
        if (scope != issuer_store.issuer_scope(folder) or state != _state(self.local)
                or marker != _marker(folder) or masters != _masters(folder)
                or (review is not None and review != _review(folder, marker))):
            raise ArchiveMismatch
        if marker is None:
            path = folder / "output" / MARKER
            _write(path, identity.encode("ascii"))
            _sync_dir(path.parent)
        expected = {"id": identity, "version": self.version, "required": masters}
        if activate is not None and not activate(folder):
            raise ArchiveMismatch
        if expected != state:
            write_json(self.local / INSTALLATION, expected)
        self.active = identity
        self.fresh = None
        self.check(folder)
