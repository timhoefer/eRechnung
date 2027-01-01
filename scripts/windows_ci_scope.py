"""Select Windows client-VM coverage and check the resulting workflow jobs."""
from __future__ import annotations

import fnmatch
import json
import os
import re
import subprocess
import sys
from pathlib import Path

FULL_VM_PATHS = (
    ".github/workflows/*", "packaging/*", "scripts/*windows*",
    "desktop.py", "desktop_platform.py", "windows_startup.py", "eRechnung-windows.spec",
    "data_directory.py", "data_move.py", "move_conflicts.py",
    "windows_update.py", "update_packages.py", "scripts/prepare_update.py",
    "assets/icon.icns", "static/startup.gif", "version.py", "requirements*.txt", "requirements.lock",
    "tests/test_windows*", "tests/test_schematron_shutdown.py",
)


def changed_files(event_name: str, event: dict) -> list[str] | None:
    """Use the whole PR diff, or the whole push; missing history means full checks.

    Disabling rename detection includes both sides of a moved/deleted installer
    file. NUL separation keeps spaces and unusual filenames unambiguous.
    """
    if event_name == "pull_request":
        pull = event.get("pull_request", {})
        base, head = pull.get("base", {}).get("sha"), pull.get("head", {}).get("sha")
        separator = "..."
    elif event_name == "push":
        base, head = event.get("before"), event.get("after")
        separator = ".."
    else:
        return None
    if not all(isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{40}", sha)
               and sha != "0" * 40 for sha in (base, head)):
        return None
    try:
        result = subprocess.run(
            ["git", "diff", "--name-only", "--no-renames", "-z", f"{base}{separator}{head}", "--"],
            check=True, capture_output=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return [os.fsdecode(name) for name in result.stdout.split(b"\0") if name]


def full_vm_reason(event_name: str, event: dict, ref: str, paths: list[str] | None) -> str | None:
    if ref.startswith("refs/tags/"):
        return "Release tag: require both Windows client VMs."
    if event_name == "workflow_dispatch":
        if str(event.get("inputs", {}).get("full_vm", "true")).lower() == "false":
            return None
        return "Full Windows validation requested manually."
    if event_name not in {"pull_request", "push"} or paths is None:
        return "Change scope could not be established: require full validation."
    if any(fnmatch.fnmatchcase(path, pattern) for path in paths for pattern in FULL_VM_PATHS):
        return "Installer, desktop, dependencies, version or Windows checks changed."
    return None


def check_results(needs: dict) -> bool:
    """A skipped VM job is acceptable only after an explicit quick-run decision."""
    full_vm = needs.get("scope", {}).get("outputs", {}).get("full_vm")
    if full_vm not in {"true", "false"}:
        raise ValueError("Missing Windows test-scope decision")
    expected = {"scope": "success", "build": "success", "installed-app": "success",
                "client-vm": "success" if full_vm == "true" else "skipped"}
    failed = [name for name, result in expected.items() if needs.get(name, {}).get("result") != result]
    if failed:
        raise ValueError("Required Windows checks did not pass: " + ", ".join(failed))
    return full_vm == "true"


def main() -> None:
    if sys.argv[1:] == ["--check-results"]:
        full = check_results(json.loads(os.environ["WINDOWS_JOB_RESULTS"]))
        summary = ("All Windows checks passed, including Windows 10/11 client VMs."
                   if full else "Quick Windows checks passed. Run full validation before a Windows release.")
    else:
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
        name, ref = os.environ["GITHUB_EVENT_NAME"], os.environ["GITHUB_REF"]
        reason = full_vm_reason(name, event, ref, changed_files(name, event))
        with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
            print(f"full_vm={str(reason is not None).lower()}", file=output)
        summary = reason or "Quick run: build, PDF/XML and hosted-runner installation tests; client VMs skipped."
    print(summary)
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a") as output:
        print("### Windows validation\n\n" + summary, file=output)


if __name__ == "__main__":
    main()
