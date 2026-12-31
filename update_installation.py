"""Observe a confirmed installation across processes. Never restore permission to install."""
from __future__ import annotations

import contextlib
import errno
import re
import sys
from pathlib import Path
from typing import BinaryIO


def _lock(stream: BinaryIO) -> None:
    if sys.platform == "win32":
        import msvcrt

        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _setup_outcome(receipt: Path) -> str:
    def read_result() -> str:
        with receipt.open("rb") as stream:
            return {b"\x00": "completed", b"\x01": "failed"}.get(stream.read(2), "interrupted")

    try:
        return read_result()
    except FileNotFoundError:
        return "interrupted"
    except OSError as exc:
        # The CRT may map both a sharing violation and a denied ACL to
        # EACCES. Probe natively so a permissions error never looks busy.
        if getattr(exc, "winerror", None) == 32:
            return "applying"
        if sys.platform == "win32" and exc.errno == errno.EACCES:
            import _winapi

            share_all = 0x7  # FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE
            try:
                handle = _winapi.CreateFile(str(receipt), _winapi.GENERIC_READ, share_all,
                                            0, _winapi.OPEN_EXISTING, 0, 0)
            except FileNotFoundError:
                return "interrupted"
            except OSError as native:
                if native.winerror == 32:
                    return "applying"
                raise
            _winapi.CloseHandle(handle)
            # The helper released the receipt between the two attempts.
            return read_result()
        raise


def setup_running(base: Path) -> bool:
    """A download opt-out forgets its claim but cannot stop a running Windows setup."""
    folder = base / "update-cache"
    if folder.is_symlink() or folder.is_junction():
        raise OSError("Invalid update folder")
    return any(_setup_outcome(path) == "applying" for path in folder.glob("*.setup")
               if re.fullmatch(r"[a-f0-9]{32}\.setup", path.name) and not path.is_symlink())


class Installation:
    """One local lease per approval. A crash releases it even before staging ends."""

    def __init__(self, base: Path, approval: str) -> None:
        folder = base / "update-cache"
        if not re.fullmatch(r"[a-f0-9]{32}", approval) or folder.is_symlink() or folder.is_junction():
            raise OSError("Invalid update marker")
        self.owner = folder / f"{approval}.owner"
        self.receipt = folder / f"{approval}.setup"
        self._file: BinaryIO | None = None

    def acquire(self) -> None:
        try:
            stream = self.owner.open("xb+")
        except FileExistsError:
            # A crash can leave a marker before install_claim is saved.
            # The caller holds the preference lock. Only the OS lock matters.
            if self.owner.is_symlink() or not self.owner.is_file():
                raise
            stream = self.owner.open("rb+")
        try:
            _lock(stream)
        except Exception:
            # Never unlink the marker of another live process.
            stream.close()
            raise
        self._file = stream

    def close(self) -> None:
        stream, self._file = self._file, None
        if stream is not None:
            stream.close()
            with contextlib.suppress(OSError):
                self.owner.unlink()

    def outcome(self) -> str:
        # The Windows helper opens its receipt with FileShare.None before
        # waiting for the app to quit. Its exclusive handle outlives ours.
        try:
            with self.owner.open("rb+") as stream:
                try:
                    _lock(stream)
                except OSError as exc:
                    if exc.errno in {errno.EACCES, errno.EAGAIN}:
                        return "active"
                    raise
        except FileNotFoundError:
            pass
        return _setup_outcome(self.receipt)

    def cleanup(self) -> None:
        for path in (self.owner, self.receipt):
            with contextlib.suppress(OSError):
                path.unlink()
