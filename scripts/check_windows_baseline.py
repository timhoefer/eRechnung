"""Verify a restored upgrade-test installer before executing it on Windows."""
import hashlib
import re
import sys
from pathlib import Path


def baseline_commit(version: str) -> str:
    """Select an older release even while development builds retain the last version."""
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:-rc\.[1-9]\d*)?", version)
    if not match:
        raise ValueError("Invalid eRechnung version")
    release = tuple(map(int, match.groups()))
    if release >= (1, 7, 3):
        return "a218d8b09324338ee046bd835b8bd03b292b66ea"  # v1.7.2
    if release >= (1, 7, 2):
        return "adb2db9f02ef59b03ee887de630da0819d2cd871"  # v1.7.1
    if release >= (1, 7, 1):
        return "e34fce1e2e7f2def129f004b13fe19ef3698f12b"  # v1.7.0
    if release >= (1, 7, 0):
        return "2b49d21a12417d67f54d5cde8cc1b184938373fe"  # v1.6.3
    return "a2b6a69612960564f3b270eead88501dca706a9a"  # v1.3.0


def verify_baseline(directory: Path, source: str) -> str:
    installers = list(directory.glob("*-setup.exe"))
    if len(installers) != 1:
        raise ValueError("Expected exactly one previous-beta installer")
    installer = installers[0]
    checksum = installer.with_suffix(installer.suffix + ".sha256")
    provenance = directory / "source-commit.txt"
    if any(path.is_symlink() or not path.is_file() for path in (installer, checksum, provenance)):
        raise ValueError("Missing or linked baseline files")
    if provenance.read_text(encoding="utf-8-sig").strip() != source:
        raise ValueError("Cached baseline source differs from the pinned commit")
    with installer.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    if checksum.read_text(encoding="utf-8-sig").split() != [digest, installer.name]:
        raise ValueError("Cached baseline installer checksum differs")
    return digest


if __name__ == "__main__":
    print("Verified previous-beta installer: " + verify_baseline(Path(sys.argv[1]), sys.argv[2]))
