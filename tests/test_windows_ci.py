"""Windows fast/full selection must never silently omit required release checks."""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.check_windows_baseline import baseline_commit, verify_baseline
from scripts.windows_ci_scope import changed_files, check_results, full_vm_reason


@pytest.mark.parametrize("version", ["1.7.3-rc.1", "1.7.3", "1.10.0", "2.0.0"])
def test_release_candidates_and_releases_upgrade_from_172(version):
    assert baseline_commit(version) == "a218d8b09324338ee046bd835b8bd03b292b66ea"


@pytest.mark.parametrize("version", ["1.7.2-rc.1", "1.7.2"])
def test_172_still_upgrades_from_171(version):
    assert baseline_commit(version) == "adb2db9f02ef59b03ee887de630da0819d2cd871"


@pytest.mark.parametrize("version", ["1.7.1-rc.1", "1.7.1"])
def test_171_still_upgrades_from_170(version):
    assert baseline_commit(version) == "e34fce1e2e7f2def129f004b13fe19ef3698f12b"


@pytest.mark.parametrize("version", ["1.7.0-rc.1", "1.7.0"])
def test_170_still_upgrades_from_163(version):
    assert baseline_commit(version) == "2b49d21a12417d67f54d5cde8cc1b184938373fe"


def test_development_installer_still_upgrades_from_older_version():
    assert baseline_commit("1.6.3") == "a2b6a69612960564f3b270eead88501dca706a9a"
    with pytest.raises(ValueError):
        baseline_commit("1.7.0-rc.")


@pytest.mark.parametrize("paths", [
    ["app.py", "static/app.js", "templates/form.html"],
    ["invoice_core.py", "zugferd.py", "tests/test_xml.py"],
    ["docs/windows-beta.md"], [],
])
def test_app_changes_keep_regular_windows_checks_without_client_vms(paths):
    assert full_vm_reason("pull_request", {}, "refs/pull/44/merge", paths) is None
    assert full_vm_reason("push", {}, "refs/heads/main", paths) is None


@pytest.mark.parametrize("path", [
    "packaging/windows-beta.iss", "scripts/build_windows.ps1",
    "scripts/windows-vm/run-tests.ps1", "scripts/windows_ci_scope.py",
    "scripts/check_windows_baseline.py", "desktop.py", "desktop_platform.py", "windows_startup.py",
    "eRechnung-windows.spec", "requirements-build-windows.txt", "requirements.txt",
    "windows_update.py", "update_packages.py", "scripts/prepare_update.py",
    "requirements-test-windows.txt", "version.py", "assets/icon.icns", "static/startup.gif",
    ".github/workflows/windows-beta.yml", "tests/test_windows_ci.py",
])
def test_packaging_and_release_changes_require_both_client_vms(path):
    assert full_vm_reason("pull_request", {}, "refs/pull/44/merge", ["app.py", path])


@pytest.mark.parametrize("path", ["data_directory.py", "data_move.py", "move_conflicts.py"])
def test_data_directory_changes_alone_require_both_client_vms(path):
    assert full_vm_reason("pull_request", {}, "refs/pull/44/merge", [path])
    assert full_vm_reason("push", {}, "refs/heads/main", [path])


@pytest.mark.parametrize("tag", ["v1.4.0", "v1.3.3-windows-beta.1"])
def test_manual_validation_defaults_to_full_and_release_tags_cannot_be_quick(tag):
    assert full_vm_reason("workflow_dispatch", {}, "refs/heads/main", None)
    for selected in [False, "false"]:
        event = {"inputs": {"full_vm": selected}}
        assert full_vm_reason("workflow_dispatch", event, "refs/heads/main", None) is None
        assert full_vm_reason("workflow_dispatch", event, f"refs/tags/{tag}", None)
    assert full_vm_reason("push", {}, f"refs/tags/{tag}", [])
    assert full_vm_reason("pull_request", {}, "refs/pull/44/merge", None)
    assert full_vm_reason("unexpected-event", {}, "refs/heads/main", [])


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def commit():
    git("add", ".")
    git("-c", "user.name=CI Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "Test")
    return git("rev-parse", "HEAD")


def test_complete_pr_and_push_diffs_include_renamed_installer(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    git("init", "-q")
    Path("packaging").mkdir()
    Path("packaging/windows-beta.iss").write_text("old installer")
    base = commit()
    Path("packaging/windows-beta.iss").rename("renamed file.txt")
    commit()
    Path("app.py").write_text("# Later UI-only commit")
    head = commit()
    pr = {"pull_request": {"base": {"sha": base}, "head": {"sha": head}}}
    for event_name, event in [("pull_request", pr), ("push", {"before": base, "after": head})]:
        paths = changed_files(event_name, event)
        assert set(paths) == {"packaging/windows-beta.iss", "renamed file.txt", "app.py"}
        assert full_vm_reason(event_name, event, "refs/heads/main", paths)
    assert changed_files("push", {"before": "0" * 40, "after": head}) is None
    assert changed_files("push", {"before": "a" * 40, "after": head}) is None


def results(full):
    return {"scope": {"result": "success", "outputs": {"full_vm": str(full).lower()}},
            "build": {"result": "success"}, "installed-app": {"result": "success"},
            "client-vm": {"result": "success" if full else "skipped"}}


@pytest.mark.parametrize("full", [False, True])
def test_final_gate_accepts_only_the_selected_successful_checks(full):
    assert check_results(results(full)) is full
    for job in ["scope", "build", "installed-app", "client-vm"]:
        for outcome in ["failure", "cancelled"]:
            needs = results(full)
            needs[job]["result"] = outcome
            with pytest.raises(ValueError):
                check_results(needs)
    needs = results(True)
    needs["client-vm"]["result"] = "skipped"
    with pytest.raises(ValueError):
        check_results(needs)
    needs = results(False)
    needs["scope"]["outputs"] = {}
    with pytest.raises(ValueError):
        check_results(needs)


def test_scope_cli_writes_an_explicit_output_and_summary(tmp_path, monkeypatch):
    event, output, summary = [tmp_path / name for name in ("event.json", "output", "summary")]
    event.write_text(json.dumps({"inputs": {"full_vm": False}}))
    for name, value in {"GITHUB_EVENT_PATH": event, "GITHUB_OUTPUT": output,
                        "GITHUB_STEP_SUMMARY": summary, "GITHUB_EVENT_NAME": "workflow_dispatch",
                        "GITHUB_REF": "refs/heads/main"}.items():
        monkeypatch.setenv(name, str(value))
    script = Path(__file__).resolve().parents[1] / "scripts/windows_ci_scope.py"
    subprocess.run([sys.executable, str(script)], check=True)
    assert output.read_text() == "full_vm=false\n"
    assert "client VMs skipped" in summary.read_text()


def baseline(tmp_path):
    installer = tmp_path / "previous-setup.exe"
    installer.write_bytes(b"Fictional installer: never executed")
    digest = hashlib.sha256(installer.read_bytes()).hexdigest()
    installer.with_suffix(".exe.sha256").write_text(f"{digest}  {installer.name}\r\n")
    (tmp_path / "source-commit.txt").write_text("a" * 40, encoding="utf-8-sig")
    return installer, digest


def test_unchanged_cached_baseline_is_accepted(tmp_path):
    _, digest = baseline(tmp_path)
    assert verify_baseline(tmp_path, "a" * 40) == digest


@pytest.mark.parametrize("corruption", ["bytes", "source", "checksum-name", "missing", "extra"])
def test_changed_or_incomplete_cached_baseline_is_rejected(tmp_path, corruption):
    installer, digest = baseline(tmp_path)
    if corruption == "bytes":
        installer.write_bytes(b"Changed")
    elif corruption == "source":
        (tmp_path / "source-commit.txt").write_text("b" * 40)
    elif corruption == "checksum-name":
        installer.with_suffix(".exe.sha256").write_text(f"{digest} ../another.exe")
    elif corruption == "missing":
        installer.unlink()
    else:
        (tmp_path / "another-setup.exe").write_bytes(b"Extra")
    with pytest.raises(ValueError):
        verify_baseline(tmp_path, "a" * 40)
