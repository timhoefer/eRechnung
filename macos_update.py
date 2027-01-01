"""Install a manifest-verified eRechnung.app.zip without privilege escalation.

The caller verifies the exact signed archive in its private download directory.
Only after the WebView and server have closed do we swap the two intact
bundles. The old version remains in a private directory for manual recovery.
"""
from __future__ import annotations

import ctypes
import hashlib
import logging
import os
import platform
import plistlib
import posixpath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import BinaryIO
from zipfile import ZipFile

from app_updates import _version
from invoice_archive import _rename_exclusive
from version import __version__

_APP = "eRechnung.app"
_BINARY = "Contents/MacOS/eRechnung"
_CODESIGN = "/usr/bin/codesign"
_MARKER = ".erechnung-pending-v1"


@dataclass(frozen=True)
class _Pending:
    target: Path
    staged: Path
    version: str
    requirement: str
    original: os.stat_result
    incoming: os.stat_result
    staging_dir: os.stat_result
    lease: BinaryIO | None = None

    def check_current(self) -> None:
        if (_installed() != self.target
                or not os.path.samestat(self.target.lstat(), self.original)
                or not os.path.samestat(self.staged.parent.lstat(), self.staging_dir)
                or not os.path.samestat(self.staged.lstat(), self.incoming)
                or (self.lease is not None and not os.path.samestat(
                    (self.staged.parent / _MARKER).lstat(), os.fstat(self.lease.fileno())))):
            raise ValueError("Bundle changed during installation")


_lock = threading.Lock()
_pending: _Pending | None = None


def _run(*command: str, timeout: int = 120) -> bytes:
    return subprocess.run(command, check=True, timeout=timeout, stdin=subprocess.DEVNULL,
                          capture_output=True, env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"}).stderr


def _installed() -> Path:
    if (sys.platform != "darwin" or not getattr(sys, "frozen", False)
            or os.environ.get("ERECHNUNG_TEST_MODE") or os.geteuid() == 0
            or {"--selftest", "--gui-selftest"}.intersection(sys.argv)):
        raise ValueError("Not a production macOS app")
    return _location(Path(sys.executable))


def _location(exe: Path) -> Path:
    # Disallow translocated apps, disk images, build products and linked paths.
    for folder in (Path("/Applications"), Path.home() / "Applications"):
        target = folder / _APP
        if exe == target / _BINARY and exe.resolve(strict=True) == exe:
            if all(os.access(path, os.W_OK | os.X_OK) for path in (folder, target)):
                return target
    raise ValueError("No writable installation")


def _requirement() -> str:
    # Apple's Developer ID Application requirement (TN3127). Take the Team ID
    # from the running process, never the download, archive metadata or settings.
    process = f"+{os.getpid()}"
    # This local lookup also runs before the first window is shown.
    details = _run(_CODESIGN, "--display", "--verbose=4", process, timeout=2)
    teams = re.findall(rb"^TeamIdentifier=([A-Z0-9]{10})$", details, re.MULTILINE)
    if len(teams) != 1:
        raise ValueError("Missing or ambiguous signing team")
    return (
        'identifier "eRechnung" and anchor apple generic'
        ' and certificate 1[field.1.2.840.113635.100.6.2.6] exists'
        ' and certificate leaf[field.1.2.840.113635.100.6.1.13] exists'
        f' and certificate leaf[subject.OU] = "{teams[0].decode("ascii")}"'
    )


def _verify_process(requirement: str) -> None:
    """Check the running code directly. codesign -R can return EINVAL for +pid."""
    import Security

    flags = Security.kSecCSDefaultFlags
    status, code = Security.SecCodeCopySelf(flags, None)
    if status != 0 or code is None:
        raise ValueError(f"Cannot identify running app ({status})")
    status, rule = Security.SecRequirementCreateWithString(requirement, flags, None)
    # A null requirement would silently omit the identity check.
    if status != 0 or rule is None:
        raise ValueError(f"Cannot compile signing requirement ({status})")
    status = Security.SecCodeCheckValidity(code, flags, rule)
    if status != 0:
        raise ValueError(f"Running app failed signature verification ({status})")


def selftest_identity(*, developer_id: bool) -> None:
    """Exercise the packaged bridge even in ad-hoc CI builds without a team."""
    _verify_process(_requirement() if developer_id else 'identifier "eRechnung"')


def supported() -> bool:
    """Check eligibility without extracting anything or running Gatekeeper."""
    try:
        _installed()
        _requirement()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        return False
    return True


def _verify(bundle: Path, version: str, requirement: str) -> None:
    binary, plist = bundle / _BINARY, bundle / "Contents/Info.plist"
    if (any(p.resolve(strict=True) != p or not p.is_file() for p in (binary, plist))
            or not os.access(binary, os.X_OK)):
        raise ValueError("Invalid bundle structure")
    info = plistlib.loads(plist.read_bytes())
    if (not isinstance(info, dict) or info.get("CFBundleIdentifier") != "eRechnung"
            or info.get("CFBundleExecutable") != "eRechnung"
            or info.get("CFBundleShortVersionString") != version):
        raise ValueError("Unexpected app identity or version")
    minimum = info.get("LSMinimumSystemVersion", "0")
    if not isinstance(minimum, str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+){0,2}", minimum):
        raise ValueError("Invalid minimum macOS version")
    if tuple(map(int, minimum.split("."))) > tuple(map(int, platform.mac_ver()[0].split("."))):
        raise ValueError("A newer macOS version is required")
    # Check all nested code, then apply our identifier to the main app only.
    _run(_CODESIGN, "--verify", "--strict", "--deep", str(bundle))
    # Only the codesign CLI needs '=' to distinguish a literal from a file path.
    _run(_CODESIGN, "--verify", "--architecture", "arm64", "-R", "=" + requirement, str(bundle))


def _extract(archive: Path, folder: Path, expected_sha256: str) -> None:
    # Re-check the copy used by ditto, inside the private staging directory.
    package = folder / archive.name
    shutil.copyfile(archive, package)
    with package.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected_sha256:
            raise ValueError("Archive does not match the signed release")
    # ditto --sequesterRsrc puts AppleDouble metadata in __MACOSX. PyInstaller
    # uses relative symlinks inside the bundle for frameworks and resources.
    with ZipFile(package) as source:
        for entry in source.infolist():
            name = entry.filename
            if (not name.startswith((_APP + "/", "__MACOSX/"))
                    or ".." in name.split("/") or "\\" in name or name != entry.orig_filename):
                raise ValueError("Unexpected ZIP path")
            if stat.S_ISLNK(entry.external_attr >> 16):
                if entry.file_size > 4096:
                    raise ValueError("Unexpected ZIP link")
                link = source.read(entry).decode("utf-8")
                dest = posixpath.normpath(posixpath.join(posixpath.dirname(name), link))
                if not dest.startswith(_APP + "/"):
                    raise ValueError("ZIP link outside the app")
    _run("/usr/bin/ditto", "-x", "-k", str(package), str(folder))
    package.unlink()


def _swap(current: Path, staged: Path) -> None:
    # Darwin renamex_np(2). No move/delete fallback if the volume lacks support.
    rename = ctypes.CDLL(None, use_errno=True).renamex_np
    rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    rename_swap, nofollow_any = 0x02, 0x10
    if rename(os.fsencode(current), os.fsencode(staged), rename_swap | nofollow_any):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def _discard(folder: Path, original: os.stat_result) -> None:
    # The staging directory can have been moved or replaced while the app was open.
    try:
        if folder.resolve(strict=True) == folder and os.path.samestat(folder.lstat(), original):
            shutil.rmtree(folder, ignore_errors=True)
    except (OSError, RuntimeError):
        pass


def _discard_candidate(pending: _Pending) -> None:
    """Once prepared, either path may have been reused, even for the old app."""
    folder = pending.staged.parent
    try:
        contents = set(folder.iterdir())
        marker = folder / _MARKER
        if (marker in contents and pending.lease is not None
                and os.path.samestat(marker.lstat(), os.fstat(pending.lease.fileno()))):
            contents.remove(marker)
        if contents == {pending.staged} and os.path.samestat(pending.staged.lstat(), pending.incoming):
            _discard(folder, pending.staging_dir)
    except (OSError, RuntimeError):
        pass


def _receipt(pending: _Pending) -> bytes:
    identities = (pending.staging_dir, pending.original, pending.incoming)
    ids = " ".join(f"{info.st_dev}:{info.st_ino}" for info in identities)
    return f"{pending.version} {__version__} {pending.staged.parent.name} {ids}".encode()


def _mark_prepared(pending: _Pending) -> _Pending:
    """Keep the marker locked until cancellation, handoff or process death."""
    if os.name != "posix":  # Windows CI exercises the simulated bundle swap.
        return pending
    import fcntl

    marker = pending.staged.parent / _MARKER
    lease = marker.open("xb")
    try:
        fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        lease.write(_receipt(pending))
        lease.flush()
        return replace(pending, lease=lease)
    except Exception:
        # A failed lock or write must not leave an empty marker blocking
        # the caller's cleanup. Preserve any replacement at the same path.
        try:
            if os.path.samestat(marker.lstat(), os.fstat(lease.fileno())):
                marker.unlink()
        except OSError:
            pass
        finally:
            lease.close()
        raise


def _recover_stage(target: Path, folder: Path) -> None:
    import fcntl

    info = folder.lstat()
    marker = folder / _MARKER
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077
            or not stat.S_ISREG(marker.lstat().st_mode)):
        return
    with os.fdopen(os.open(marker, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        receipt = stream.read(512)
        version = receipt.partition(b" ")[0].decode("ascii")
        if not _version(__version__) or _version(version) <= _version(__version__):
            return
        staged = folder / _APP
        pending = _Pending(target, staged, version, _requirement(), target.lstat(), staged.lstat(), info, stream)
        if receipt != _receipt(pending):
            return
        _verify(staged, version, pending.requirement)
        pending.check_current()
        _discard_candidate(pending)


def recover_staging() -> None:
    """Discard only known, verified, abandoned candidates. Never resume an install."""
    if os.name != "posix":
        return
    try:
        target = _installed()
        for folder in target.parent.glob(".eRechnung-stage-*"):
            try:
                _recover_stage(target, folder)
            except Exception:
                # Even a partially written plist or a busy lease must not affect startup.
                continue
    except (OSError, ValueError, RuntimeError):
        return


def _prepare(archive: Path, version: str, expected_sha256: str) -> _Pending:
    target = _installed()
    if not _version(__version__) or _version(version) <= _version(__version__):
        raise ValueError("Expected a newer stable version")
    if archive.name != _APP + ".zip" or not stat.S_ISREG(archive.lstat().st_mode):
        raise ValueError("Expected the official app archive")
    original = target.lstat()
    requirement = _requirement()
    _verify_process(requirement)
    _verify(target, __version__, requirement)
    staging = Path(tempfile.mkdtemp(prefix=".eRechnung-stage-", dir=target.parent))
    folder = staging.lstat()
    pending = None
    try:
        _extract(archive, staging, expected_sha256)
        staged = staging / _APP
        pending = _Pending(target, staged, version, requirement, original, staged.lstat(), folder)
        _verify(staged, version, requirement)
        _run("/usr/sbin/spctl", "--assess", "--type", "execute", "--ignore-cache", str(staged))
        pending.check_current()
        return _mark_prepared(pending)
    except Exception:
        if pending is None:
            _discard(staging, folder)
        else:
            _discard_candidate(pending)
        raise


def install(archive: Path, version: str, expected_sha256: str) -> None:
    """Stage an explicitly approved update. A later launch cannot inherit consent."""
    global _pending
    with _lock:
        if _pending is not None:
            raise ValueError("An update is already pending")
        _pending = _prepare(archive, version, expected_sha256)


def cancel_install() -> None:
    """Discard a pending upgrade when the caller can no longer approve it."""
    global _pending
    with _lock:
        pending, _pending = _pending, None
        if pending is not None:
            try:
                _discard_candidate(pending)
            finally:
                if pending.lease is not None:
                    pending.lease.close()


def _publish_backup(pending: _Pending) -> None:
    """Only the old, verified bundle may be advertised as a rollback copy."""
    folder = pending.staged.parent
    if (not os.path.samestat(folder.lstat(), pending.staging_dir)
            or not os.path.samestat(pending.staged.lstat(), pending.original)):
        raise OSError("Backup directory changed after exchange")
    suffix = folder.name.removeprefix(".eRechnung-stage-")
    _rename_exclusive(folder, folder.with_name(f".eRechnung-backup-{__version__}-{suffix}"))


def finish_install(*, before_commit: Callable[[], None] | None = None) -> None:
    """Called after normal shutdown. Never change resources under the running UI."""
    global _pending
    with _lock:
        pending, _pending = _pending, None
        if pending is None:
            return
        try:
            pending.check_current()
            _verify(pending.target, __version__, pending.requirement)
            _verify(pending.staged, pending.version, pending.requirement)
            # Allow Gatekeeper to reuse its initial assessment of unchanged code.
            _run("/usr/sbin/spctl", "--assess", "--type", "execute", str(pending.staged))
            if before_commit is not None:
                before_commit()
            pending.check_current()
            # Remove the cleanup permission *before* the stage can contain the
            # old app, even if the process dies immediately after the swap.
            if pending.lease is not None:
                (pending.staged.parent / _MARKER).unlink()
            _swap(pending.target, pending.staged)
        except Exception:
            _discard_candidate(pending)
            raise
        finally:
            if pending.lease is not None:
                pending.lease.close()

        # From here the stage contains the previous app. Never discard it,
        # even if publishing its recovery name fails after a successful swap.
        try:
            _publish_backup(pending)
        except OSError:
            logging.getLogger(__name__).warning("Previous app retained under its staging name")
