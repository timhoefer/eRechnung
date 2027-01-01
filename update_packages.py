"""Opt-in desktop downloads. Only an explicit install request may use an adapter."""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import secrets
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from http.client import HTTPSConnection
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

import app_updates as updates
from update_installation import Installation

# Public Ed25519 verification key for macOS updates starting with 1.7.1.
# Never accept a key from release notes, an environment variable or writable user data.
PUBLIC_KEY = "8FcmmDMspLrE6Q6TwTbwwXkbd4EQSdowNNQI7w3DQvE="
MAX_PACKAGE = 512 * 1024 * 1024
ASSET_HOSTS = {"release-assets.githubusercontent.com", "objects.githubusercontent.com"}
CHUNK = 256 * 1024
logger = logging.getLogger(__name__)


def verifier():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    return Ed25519PublicKey.from_public_bytes(base64.b64decode(PUBLIC_KEY, validate=True))


def filename(platform: str, version: str) -> str:
    if not updates._version(version):
        raise ValueError("Invalid version")
    if platform == "macos":
        return "eRechnung.app.zip"
    if platform == "windows":
        return f"eRechnung-{version}-windows-x64-beta.1-setup.exe"
    raise ValueError("Unsupported platform")


@dataclass(frozen=True)
class Package:
    version: str
    platform: str
    name: str
    size: int
    sha256: str
    # Equal bytes alone can't restore a revoked approval, even across app instances.
    approval: str = ""


def verify(release: dict, installed: str, platform: str, *, approval: str = "") -> Package | None:
    """Authenticate the exact payload bytes. Never use a URL supplied in metadata."""
    from cryptography.exceptions import InvalidSignature

    try:
        block = release.get("packages")
        if not isinstance(block, str) or not updates._bounded_envelope(block):
            return None
        envelope = json.loads(block)
        payload = base64.b64decode(envelope["payload"], validate=True)
        verifier().verify(base64.b64decode(envelope["signature"], validate=True), payload)
        manifest = json.loads(payload)
        version = manifest["version"]
        current = updates._version(installed)
        if (manifest["app"] != updates.REPO or manifest["schema"] != "erechnung-packages-v1"
                or not current or updates._version(version) <= current or release["tag"] != "v" + version):
            return None
        info = manifest["files"][platform]
        if (info["name"] != filename(platform, version) or type(info["size"]) is not int
                or not 0 < info["size"] <= MAX_PACKAGE or not re.fullmatch(r"[a-f0-9]{64}", info["sha256"])):
            return None
        return Package(version, platform, info["name"], info["size"], info["sha256"], approval)
    except (InvalidSignature, ValueError, TypeError, KeyError, RecursionError):
        return None


def _check_file(path: Path, package: Package) -> None:
    if path.is_symlink() or not path.is_file() or path.stat().st_size != package.size:
        raise ValueError("Missing or incomplete package")
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != package.sha256:
            raise ValueError("Package checksum mismatch")


def _approval_lock(base: Path):
    # Keep the offline release preparation tool independent of the invoice app.
    from invoice_archive import data_lock

    return data_lock(base, updates=True)


def _fetch(job: _Job, destination: Path, approved: Callable[[], bool]) -> None:
    package, cancelled = job.package, job.cancelled
    preferences = job.base / "update-check.json"
    host = "github.com"
    target = f"/{updates.REPO}/releases/download/v{package.version}/{package.name}"
    context = updates.tls_context()
    deadline = time.monotonic() + 600
    for attempt in range(2):
        if cancelled.is_set():
            raise InterruptedError()
        conn = HTTPSConnection(host, timeout=15, context=context)
        try:
            if not approved() or cancelled.is_set():
                raise InterruptedError()
            # As for metadata checks, DNS, TCP and TLS must not block an
            # opt-out. Recheck approval after connecting, also on redirects.
            conn.auto_open = False  # request() must never reconnect under the lock.
            conn.connect()
            with _approval_lock(job.base):
                if not approved() or cancelled.is_set():
                    raise InterruptedError()
                checked = preferences.stat()
                conn.request("GET", target, headers={"User-Agent": "eRechnung"})
            response = conn.getresponse()
            if response.status in {301, 302, 303, 307, 308} and attempt == 0:
                redirect = urlsplit(response.getheader("Location", ""))
                if redirect.scheme != "https" or redirect.netloc not in ASSET_HOSTS or not redirect.path.startswith("/"):
                    raise ValueError("Unexpected asset host")
                host = redirect.netloc
                target = redirect.path + ("?" + redirect.query if redirect.query else "")
                continue
            if (response.status != 200 or response.getheader("Content-Encoding") not in (None, "identity")
                    or response.getheader("Content-Length", str(package.size)) != str(package.size)):
                raise OSError("Unexpected package response")
            remaining = package.size
            digest = hashlib.sha256()
            with destination.open("xb") as output:
                while True:
                    if cancelled.is_set() or time.monotonic() > deadline:
                        raise InterruptedError()
                    # Other instances replace the state file atomically. Check
                    # before each read, re-verifying only if the file changed.
                    current = preferences.stat()
                    if not os.path.samestat(checked, current) or current.st_mtime_ns != checked.st_mtime_ns:
                        if not approved():
                            raise InterruptedError()
                        checked = current
                    chunk = response.read(min(CHUNK, remaining + 1))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    if remaining < 0:
                        raise ValueError("Oversized package")
                    output.write(chunk)
                    digest.update(chunk)
            if remaining or digest.hexdigest() != package.sha256:
                raise ValueError("Corrupt package")
            return
        finally:
            conn.close()


class _ProtectedArchive(Protocol):
    def check_current(self) -> None: ...
    def check_snapshot(self) -> None: ...


_ArchiveGuard = Callable[[], AbstractContextManager[_ProtectedArchive | None]]


@dataclass
class _Job:
    package: Package
    base: Path
    identity: str = field(default_factory=lambda: secrets.token_hex(16))
    state: str = "downloading"
    cancelled: threading.Event = field(default_factory=threading.Event)
    archive: Path | None = None
    archive_changed: bool = False
    worker: threading.Thread | None = None
    cancel_install: Callable[[], None] | None = None
    record_failure: Callable[[], None] | None = None
    protect_archive: _ArchiveGuard | None = None
    installation: Installation | None = None

    def release(self) -> None:
        if self.installation is not None:
            self.installation.close()

    @property
    def cache(self) -> Path:
        return self.base / "update-cache" / "package"

    def has_cache(self) -> bool:
        return (not self.cache.parent.is_symlink() and not self.cache.parent.is_junction()
                and not self.cache.is_symlink() and self.cache.is_file())


class Downloads:
    """One active job per desktop process. No network or hashing under the mutex."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        # A revoked job may still be inside a native verification call. The
        # next handoff must wait until the old one has released the adapter.
        self._stage_lock = threading.Lock()
        self.job: _Job | None = None

    def sync(self, base: Path, package: Package | None, *, fetch: bool, current: Callable[[], Package | None]) -> None:
        with self.lock:
            # A delayed reader must neither start an obsolete job nor revoke a
            # newer one. Recheck the stored consent before touching the queue.
            if current() != package:
                return
            old = self.job
            if old and old.package == package and (old.state not in {"failed", "install_failed"} or not fetch):
                return
            if old:
                old.cancelled.set()
                old.release()
                self.job = None
                if old.cancel_install:
                    try:
                        old.cancel_install()
                    except OSError:
                        # Both adapters revoke their pending handoff before
                        # attempting to clean up its temporary files.
                        logger.warning("Could not clean up cancelled update")
            if package is None:
                return
            # One bounded cache per installation. A cached file always needs a new check.
            job = _Job(package, base)
            if not fetch and not job.cache.is_file():
                return
            self.job = job
            try:
                job.worker = threading.Thread(target=self._download, args=(job, fetch, current), daemon=True)
                job.worker.start()
            except (OSError, RuntimeError, MemoryError):
                job.worker = None
                job.state = "failed"
                logger.warning("Could not start update download")

    @contextmanager
    def preparing(self, package: Package, identity: str, archive: Path | None) -> Iterator[bool]:
        """Reserve the local click before copying data, without claiming the shared cache."""
        with self.lock:
            job = self.job
            if (job is None or job.identity != identity or job.package != package or job.state != "ready"
                    or job.cancelled.is_set() or not job.has_cache()):
                job = None
            else:
                job.state = "preparing"
                job.archive = archive
        try:
            yield job is not None
        finally:
            # Snapshot errors, a lost claim or a revoked release must never restore a replaced job.
            with self.lock:
                if job and self.job is job and job.state == "preparing":
                    job.state = "ready"
                    job.archive = None
                    job.archive_changed = False

    def invalidate_archive(self, selected: Path, *, identity: str | None = None) -> bool:
        """A committed move invalidates even a later return to the original folder."""
        with self.lock:
            job = self.job
            # A delayed reader may only retire the job it actually observed.
            if not job or job.archive is None or (identity is not None and identity != job.identity):
                return False
            if str(selected) != str(job.archive):
                job.archive_changed = True
            return job.archive_changed

    def status(self, package: Package | None) -> tuple[str, str | None]:
        with self.lock:
            if self.job and self.job.package == package and not self.job.cancelled.is_set():
                if self.job.archive_changed and self.job.state in {"installing", "queued"}:
                    return "folder_changed", None
                if self.job.state == "ready" and not self.job.has_cache():
                    return "unavailable", None
                return self.job.state, self.job.identity
            return "unavailable", None

    def _download(self, job: _Job, fetch: bool, current: Callable[[], Package | None]) -> None:
        folder = job.cache.parent
        try:
            folder.mkdir(mode=0o700, exist_ok=True)
            if folder.is_symlink() or folder.is_junction():
                raise OSError("Unsafe update folder")
            try:
                _check_file(job.cache, job.package)
            except (OSError, ValueError):
                if not fetch:
                    raise
                with tempfile.TemporaryDirectory(dir=folder) as temp:
                    path = Path(temp) / job.package.name
                    _fetch(job, path, lambda: current() == job.package)
                    with _approval_lock(job.base), self.lock:
                        if current() != job.package or job.cancelled.is_set():
                            raise InterruptedError() from None
                        os.replace(path, job.cache)
            state = "ready"
        except Exception:
            # Do not log redirect tokens, package data or local paths.
            state = "failed"
        with self.lock:
            job.state = state

    def install(self, package: Package, identity: str, adapter: Any, approved: Callable[[], bool],
                claim: Callable[[], None], record_failure: Callable[[], None],
                protect_archive: _ArchiveGuard) -> bool:
        with self.lock:
            job = self.job
            if (not job or job.identity != identity or job.package != package or job.state != "preparing"
                    or job.archive_changed or not approved()):
                return False
            if not job.has_cache():
                return False
            installation = Installation(job.base, job.package.approval)
            installation.acquire()
            try:
                claim()
            except Exception:
                installation.close()
                raise
            job.installation = installation
            job.record_failure = record_failure
            job.protect_archive = protect_archive
            job.state = "installing"
            try:
                job.worker = threading.Thread(target=self._install, args=(job, adapter, approved), daemon=False)
                job.worker.start()
                return True
            except (OSError, RuntimeError, MemoryError):
                job.worker = None
                job.state = "install_failed"
        # Persist only our own claim, outside the queue lock.
        self._fail_install(job)
        raise OSError("Could not start update installation")

    def _install(self, job: _Job, adapter: Any, approved: Callable[[], bool]) -> None:
        try:
            if job.cache.parent.is_symlink() or job.cache.parent.is_junction():
                raise OSError("Unsafe update folder")
            _check_file(job.cache, job.package)
            with tempfile.TemporaryDirectory(dir=job.cache.parent, ignore_cleanup_errors=True) as temp:
                path = Path(temp) / job.package.name
                # Serialize the approval read and move with publication in
                # every instance, in the same lock order as _download.
                with _approval_lock(job.base), self.lock:
                    if job.cancelled.is_set() or not approved():
                        raise InterruptedError()
                    os.replace(job.cache, path)
                _check_file(path, job.package)
                with self._stage_lock:
                    if job.cancelled.is_set() or not approved():
                        raise ValueError("Approval or release changed")
                    if job.package.platform == "windows" and job.installation is not None:
                        adapter.install(path, job.package.version, job.package.sha256, receipt=job.installation.receipt)
                    else:
                        adapter.install(path, job.package.version, job.package.sha256)
                    with self.lock:
                        if not job.cancelled.is_set() and approved():
                            job.cancel_install = adapter.cancel_install
                            job.state = "queued"
                            return
                    adapter.cancel_install()
                    raise InterruptedError()
        except Exception:
            logger.warning("Update installation failed")
            self._fail_install(job)

    def _fail_install(self, job: _Job) -> None:
        with self.lock:
            job.state = "install_failed"
        # Persist outside self.lock to preserve the approval-lock order.
        if job.record_failure is not None and not job.cancelled.is_set():
            try:
                job.record_failure()
            except Exception:
                logger.warning("Could not save update installation failure")
        job.release()

    def finish(self, adapter: Any, approved: Callable[[], Package | None]) -> None:
        """Only complete a still-approved job after the desktop server has stopped."""
        with self.lock:
            job = self.job
            if not job or job.state not in {"installing", "queued"}:
                if job:
                    job.cancelled.set()
                return
        if job.worker:
            job.worker.join()
        if job.state != "queued":
            return
        # A concurrent opt-out must either win or complete after handoff.
        # Acquire only after joining workers that may themselves need the lock.
        handed_off = finished = False
        try:
            if job.package != approved() or job.cancelled.is_set():
                return
            if job.archive_changed:
                raise OSError("Selected data folder changed after confirmation")
            if job.protect_archive is None:
                raise RuntimeError("Missing update archive guard")
            # Late writes have now drained. Protect them without holding the
            # approval lock, then recheck consent while the folder stays locked.
            with job.protect_archive() as archive, _approval_lock(job.base):
                if job.package != approved() or job.cancelled.is_set():
                    return
                if archive is not None:
                    archive.check_current()

                def before_commit() -> None:
                    # The desktop locks cannot exclude an external sync while
                    # the OS checks the staged program. Validate again at commit.
                    if archive is not None:
                        archive.check_snapshot()
                    if job.package != approved() or job.cancelled.is_set():
                        raise InterruptedError("Update approval expired")

                handed_off = True
                adapter.finish_install(before_commit=before_commit)
                finished = True
        except Exception:
            # A failed preflight (including lock acquisition) must be visible
            # after restart too. A revoked approval above is a normal return.
            if not finished:
                self._fail_install(job)
            raise
        finally:
            job.release()
            if not handed_off:
                adapter.cancel_install()
