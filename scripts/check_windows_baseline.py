"""Verify a restored upgrade-test installer before executing it on Windows."""
import hashlib
import sys
from pathlib import Path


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
