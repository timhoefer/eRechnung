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
from dataclasses import dataclass
from pathlib import Path
from zipfile import ZipFile

from app_updates import _version
from invoice_archive import _rename_exclusive
from version import __version__

_APP = "eRechnung.app"
_BINARY = "Contents/MacOS/eRechnung"
_CODESIGN = "/usr/bin/codesign"


@dataclass(frozen=True)
class _Pending:
    target: Path
    staged: Path
    version: str
    requirement: str
    original: os.stat_result
    incoming: os.stat_result
    staging_dir: os.stat_result

    def check_current(self) -> None:
        if (_installed() != self.target
                or not os.path.samestat(self.target.lstat(), self.original)
                or not os.path.samestat(self.staged.parent.lstat(), self.staging_dir)
                or not os.path.samestat(self.staged.lstat(), self.incoming)):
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
    try:
        _extract(archive, staging, expected_sha256)
        staged = staging / _APP
        pending = _Pending(target, staged, version, requirement, original, staged.lstat(), folder)
        _verify(staged, version, requirement)
        _run("/usr/sbin/spctl", "--assess", "--type", "execute", "--ignore-cache", str(staged))
        pending.check_current()
        return pending
    except Exception:
        _discard(staging, folder)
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
            _discard(pending.staged.parent, pending.staging_dir)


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
            _swap(pending.target, pending.staged)
        except Exception:
            _discard(pending.staged.parent, pending.staging_dir)
            raise

        # From here the stage contains the previous app. Never discard it,
        # even if publishing its recovery name fails after a successful swap.
        try:
            _publish_backup(pending)
        except OSError:
            logging.getLogger(__name__).warning("Previous app retained under its staging name")
