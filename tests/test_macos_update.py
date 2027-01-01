"""Synthetic files only. No installed apps, real signing identities or network."""
import hashlib
import os
import plistlib
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from zipfile import ZipFile, ZipInfo

import pytest

import macos_update as update


def bundle(folder, version, **changes):
    app = folder / "eRechnung.app"
    binary = app / "Contents/MacOS/eRechnung"
    binary.parent.mkdir(parents=True)
    binary.write_text("test data only")
    binary.chmod(0o700)
    info = {"CFBundleIdentifier": "eRechnung", "CFBundleExecutable": "eRechnung",
            "CFBundleShortVersionString": version, "LSMinimumSystemVersion": "11.0"}
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps(info | changes))
    return app


def test_source_and_test_mode_never_access_an_installation(monkeypatch, tmp_path):
    monkeypatch.setattr(update, "_location", lambda _: pytest.fail("No app access expected"))
    assert not update.supported()
    monkeypatch.setattr(update, "sys", SimpleNamespace(platform="darwin", frozen=True))
    assert not update.supported()
    with pytest.raises(ValueError):
        update.install(tmp_path / "fake.zip", "1.2.3", "x" * 64)


def test_only_standard_writable_locations(tmp_path, monkeypatch):
    home = tmp_path.resolve()
    monkeypatch.setattr(Path, "home", lambda: home)
    target = bundle(home / "Applications", "1.2.3")
    binary = target / "Contents/MacOS/eRechnung"
    assert update._location(binary) == target
    with pytest.raises(ValueError):
        update._location(home / "Volumes" / "eRechnung.app/Contents/MacOS/eRechnung")
    monkeypatch.setattr(os, "access", lambda path, flags: path != target.parent)
    with pytest.raises(ValueError):
        update._location(binary)


@pytest.fixture
def local(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    target = bundle(root / "Applications", "1.2.3")
    archive = root / "eRechnung.app.zip"
    with ZipFile(archive, "w") as stream:
        stream.writestr("eRechnung.app/Contents/Info.plist", b"fixture")
        stream.writestr("__MACOSX/eRechnung.app/Contents/._Info.plist", b"fixture")
    state = SimpleNamespace(archive=archive, target=target, calls=[], changes={}, fail=None,
                            identity=b"Identifier=eRechnung\nTeamIdentifier=ABC123DE45\n")
    state.security = SimpleNamespace(
        kSecCSDefaultFlags=0,
        SecCodeCopySelf=Mock(return_value=(0, object())),
        SecRequirementCreateWithString=Mock(return_value=(0, object())),
        SecCodeCheckValidity=Mock(return_value=0),
    )
    monkeypatch.setitem(sys.modules, "Security", state.security)
    monkeypatch.setattr(update, "__version__", "1.2.3")
    monkeypatch.setattr(update, "_installed", lambda: target)
    monkeypatch.setattr(update, "_pending", None)
    monkeypatch.setattr(update.platform, "mac_ver", lambda: ("14.0.1", (), "arm64"))
    def exchange(old, new):
        # Mimic the bundle exchange only inside the synthetic test install.
        parked = root / "parked.app"
        old.rename(parked)
        new.rename(old)
        parked.rename(new)

    state.swap = Mock(side_effect=exchange)
    monkeypatch.setattr(update, "_swap", state.swap)

    def simulate(command, **opts):
        assert opts["check"] and opts["timeout"] > 0 and not opts.get("shell")
        if "--display" in command:
            assert opts["timeout"] <= 2
        assert command[0] in {"/usr/bin/codesign", "/usr/bin/ditto", "/usr/sbin/spctl"}
        state.calls.append(command)
        if state.fail == len(state.calls):
            raise subprocess.CalledProcessError(1, command)
        if command[0] == "/usr/bin/ditto":
            package, folder = map(Path, command[-2:])
            assert package.parent == folder and package.read_bytes() == archive.read_bytes()
            assert folder.parent == target.parent and folder.name.startswith(".eRechnung-stage-")
            bundle(folder, "1.2.4", **state.changes)
        return subprocess.CompletedProcess(command, 0, stderr=state.identity)

    monkeypatch.setattr(update.subprocess, "run", simulate)
    return state


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def version_of(bundle):
    return plistlib.loads((bundle / "Contents/Info.plist").read_bytes())["CFBundleShortVersionString"]


@pytest.mark.skipif(os.name != "posix", reason="macOS staging leases use flock")
@pytest.mark.parametrize("failure", ["lock", "receipt", "replacement"])
def test_failed_staging_marker_disposes_only_our_own_files(local, monkeypatch, failure):
    import fcntl

    def fail(*args):
        if failure == "replacement":
            marker = Path(args[0].name)
            marker.unlink()
            marker.write_text("unrelated")
        raise OSError("Could not create receipt")

    if failure == "receipt":
        monkeypatch.setattr(update, "_receipt", fail)
    else:
        monkeypatch.setattr(fcntl, "flock", fail)
    with pytest.raises(OSError, match="Could not create receipt"):
        update.install(local.archive, "1.2.4", digest(local.archive))
    assert update._pending is None
    stages = list(local.target.parent.glob(".eRechnung-stage-*"))
    if failure == "replacement":
        assert len(stages) == 1 and (stages[0] / update._MARKER).read_text() == "unrelated"
    else:
        assert not stages
    assert version_of(local.target) == "1.2.3"
    local.swap.assert_not_called()


@pytest.mark.skipif(os.name != "posix", reason="macOS staging leases use flock")
def test_interrupted_preparation_is_never_an_app_backup(local):
    update.install(local.archive, "1.2.4", digest(local.archive))
    stage = update._pending.staged.parent
    update.recover_staging()  # A second launch cannot disturb an active installer.
    assert stage.exists()
    update._pending.lease.close()  # A force quit releases the OS lock.
    update._pending = None
    assert update.supported()
    update.recover_staging()
    update.recover_staging()
    update.finish_install()
    assert version_of(local.target) == "1.2.3"
    assert not list(local.target.parent.glob(".eRechnung-backup-*"))
    assert not stage.exists()
    local.swap.assert_not_called()


@pytest.mark.skipif(os.name != "posix", reason="macOS staging leases use flock")
@pytest.mark.parametrize("change", ["target", "incoming", "renamed", "unmarked", "malformed", "extra",
                                   "link", "changed-plist", "partial-xml", "verify-failed", "exchanged"])
def test_staging_recovery_preserves_uncertain_or_exchanged_bundles(local, change):
    update.install(local.archive, "1.2.4", digest(local.archive))
    pending, update._pending = update._pending, None
    pending.lease.close()
    folder = pending.staged.parent
    marker = folder / update._MARKER
    if change in {"target", "incoming"}:
        path = pending.target if change == "target" else pending.staged
        version = version_of(path)
        path.rename(local.archive.parent / "moved.app")
        bundle(path.parent, version)
    elif change == "renamed":
        folder = folder.rename(folder.with_name(".eRechnung-stage-different"))
    elif change == "unmarked":
        marker.unlink()
    elif change == "malformed":
        marker.write_bytes(b"\xff")
    elif change == "extra":
        (folder / "keep").touch()
    elif change == "link":
        moved = marker.rename(local.archive.parent / "moved")
        marker.symlink_to(moved)
    elif change == "changed-plist":
        (pending.staged / "Contents/Info.plist").write_bytes(b"invalid")
    elif change == "partial-xml":
        (pending.staged / "Contents/Info.plist").write_bytes(b"<plist><dict>")
    elif change == "verify-failed":
        local.fail = len(local.calls) + 2
    elif change == "exchanged":
        local.swap(pending.target, pending.staged)
    update.recover_staging()
    assert (folder / "eRechnung.app").exists()
    assert version_of(local.target) == ("1.2.4" if change == "exchanged" else "1.2.3")


def test_preserve_old_app_if_backup_publication_fails(local):
    update.install(local.archive, "1.2.4", digest(local.archive))
    stage = update._pending.staged
    suffix = stage.parent.name.removeprefix(".eRechnung-stage-")
    existing = stage.parent.with_name(f".eRechnung-backup-1.2.3-{suffix}")
    existing.mkdir()
    update.finish_install()
    assert not (stage.parent / update._MARKER).exists()
    update.recover_staging()
    assert existing.is_dir() and not list(existing.iterdir())
    assert version_of(stage) == "1.2.3"
    assert version_of(local.target) == "1.2.4"


def test_verifies_process_original_and_candidate_then_swaps_only_on_exit(local):
    update.finish_install()
    update.install(local.archive, "1.2.4", digest(local.archive))
    local.swap.assert_not_called()
    with pytest.raises(ValueError, match="already pending"):
        update.install(local.archive, "1.2.4", digest(local.archive))
    local.archive.unlink()
    prepared = len(local.calls)
    update.finish_install()
    update.finish_install()
    local.swap.assert_called_once()
    old, staged = local.swap.call_args.args
    assert old == local.target and staged.name == old.name
    assert not staged.parent.exists()
    backup, = old.parent.glob(".eRechnung-backup-1.2.3-*/eRechnung.app")
    assert version_of(backup) == "1.2.3"
    assert version_of(old) == "1.2.4"
    assert local.calls[0][-1] == f"+{os.getpid()}"
    assert local.calls[prepared - 1] == ("/usr/sbin/spctl", "--assess", "--type", "execute",
                                         "--ignore-cache", str(staged))
    assert local.calls[-1] == ("/usr/sbin/spctl", "--assess", "--type", "execute", str(staged))
    for target in (str(old), str(staged)):
        verify = ("/usr/bin/codesign", "--verify", "--strict", "--deep", target)
        assert verify in local.calls[:prepared] and verify in local.calls[prepared:]
    signed = [cmd for cmd in local.calls if "-R" in cmd]
    assert [cmd[-1] for cmd in signed] == [str(old), str(staged), str(old), str(staged)]
    requirements = {cmd[cmd.index("-R") + 1] for cmd in signed}
    assert len(requirements) == 1
    requirement = requirements.pop()
    assert requirement == (
        '=identifier "eRechnung" and anchor apple generic'
        ' and certificate 1[field.1.2.840.113635.100.6.2.6] exists'
        ' and certificate leaf[field.1.2.840.113635.100.6.1.13] exists'
        ' and certificate leaf[subject.OU] = "ABC123DE45"'
    )
    security = local.security
    security.SecCodeCopySelf.assert_called_once_with(0, None)
    security.SecRequirementCreateWithString.assert_called_once_with(requirement[1:], 0, None)
    security.SecCodeCheckValidity.assert_called_once_with(
        security.SecCodeCopySelf.return_value[1], 0, security.SecRequirementCreateWithString.return_value[1])


@pytest.mark.parametrize(("function", "result"), [
    ("SecCodeCopySelf", (-1, object())),
    ("SecCodeCopySelf", (0, None)),
    ("SecRequirementCreateWithString", (-1, object())),
    ("SecRequirementCreateWithString", (0, None)),
    ("SecCodeCheckValidity", -67050),
    ("SecCodeCheckValidity", 22),
])
def test_process_validation_failure_prevents_staging(local, function, result):
    getattr(local.security, function).return_value = result
    with pytest.raises(ValueError):
        update.install(local.archive, "1.2.4", digest(local.archive))
    if function != "SecCodeCheckValidity":
        local.security.SecCodeCheckValidity.assert_not_called()
    assert len(local.calls) == 1 and "--display" in local.calls[0]
    assert update._pending is None
    assert list(local.target.parent.iterdir()) == [local.target]
    local.swap.assert_not_called()


@pytest.mark.parametrize("release", [False, True])
def test_packaged_identity_selftest_requires_full_rule_for_signed_builds(local, monkeypatch, release):
    import desktop
    import update_packages

    argv = ["eRechnung", "--selftest"]
    if release:
        argv.append("--require-developer-id")
    monkeypatch.setattr(desktop, "sys", SimpleNamespace(platform="darwin", frozen=True, argv=argv))
    monkeypatch.setattr(update_packages, "PUBLIC_KEY", "")
    local.security.SecCodeCheckValidity.return_value = -67050
    with pytest.raises(ValueError, match="signature verification"):
        desktop._selftest()
    compile_rule = local.security.SecRequirementCreateWithString
    if release:
        assert 'certificate leaf[subject.OU] = "ABC123DE45"' in compile_rule.call_args.args[0]
    else:
        compile_rule.assert_called_once_with('identifier "eRechnung"', 0, None)
        assert not local.calls
    local.security.SecCodeCheckValidity.assert_called_once()


@pytest.mark.parametrize("stage", range(1, 13))
def test_every_system_tool_failure_aborts_before_swap(local, stage):
    local.fail = stage
    with pytest.raises(subprocess.CalledProcessError):
        update.install(local.archive, "1.2.4", digest(local.archive))
        update.finish_install()
    update.finish_install()
    assert list(local.target.parent.iterdir()) == [local.target]
    local.swap.assert_not_called()


@pytest.mark.parametrize("changes", [
    {"CFBundleIdentifier": "another.app"}, {"CFBundleShortVersionString": "1.3.0"},
    {"CFBundleExecutable": "other"}, {"LSMinimumSystemVersion": "15.0"},
])
def test_mismatched_download_is_rejected(local, changes):
    local.changes = changes
    with pytest.raises(ValueError):
        update.install(local.archive, "1.2.4", digest(local.archive))
    local.swap.assert_not_called()
    assert list(local.target.parent.iterdir()) == [local.target]


def test_no_unsigned_process_or_unverified_archive(local):
    assert update.supported()
    local.identity = b"TeamIdentifier=not set\n"
    assert not update.supported()
    with pytest.raises(ValueError):
        update.install(local.archive, "1.2.4", digest(local.archive))
    local.identity = b"TeamIdentifier=ABC123DE45\n"
    for version in ("1.2.3", "1.2.0", "1.3.0-beta"):
        with pytest.raises(ValueError):
            update.install(local.archive, version, digest(local.archive))
    with pytest.raises(ValueError, match="signed release"):
        update.install(local.archive, "1.2.4", "0" * 64)
    with pytest.raises(ValueError, match="official"):
        update.install(local.archive.with_name("unrelated.zip"), "1.2.4", digest(local.archive))
    assert all(cmd[0] == "/usr/bin/codesign" for cmd in local.calls)
    local.swap.assert_not_called()


@pytest.mark.parametrize("name", ["other.app/Info.plist", "eRechnung.app/../../outside", "symlink"])
def test_zip_must_stay_inside_staging(local, name):
    with ZipFile(local.archive, "a") as source:
        if name == "symlink":
            entry = ZipInfo("eRechnung.app/Contents/Resources")
            entry.external_attr = (stat.S_IFLNK | 0o777) << 16
            source.writestr(entry, b"../../elsewhere")
        else:
            source.writestr(name, b"invalid")
    with pytest.raises(ValueError, match="ZIP"):
        update.install(local.archive, "1.2.4", digest(local.archive))
    assert all(cmd[0] == "/usr/bin/codesign" for cmd in local.calls)
    local.swap.assert_not_called()


def test_cancel_removes_pending_upgrade_and_prevents_swap(local):
    update.install(local.archive, "1.2.4", digest(local.archive))
    folder = update._pending.staged.parent
    assert folder.is_dir()
    update.cancel_install()
    update.cancel_install()
    update.finish_install()
    assert not folder.exists()
    assert list(local.target.parent.iterdir()) == [local.target]
    local.swap.assert_not_called()


def test_failed_swap_leaves_old_bundle_and_preexisting_backups_alone(local):
    previous = local.target.parent / ".eRechnung-backup-1.2.2-example"
    previous.mkdir()
    local.swap.side_effect = OSError("Volume does not support exchange")
    update.install(local.archive, "1.2.4", digest(local.archive))
    with pytest.raises(OSError):
        update.finish_install()
    assert set(local.target.parent.iterdir()) == {local.target, previous}
    assert plistlib.loads((local.target / "Contents/Info.plist").read_bytes())["CFBundleShortVersionString"] == "1.2.3"


@pytest.mark.parametrize("side", ["target", "staged"])
def test_replaced_bundle_before_shutdown_rejects_even_the_same_version(local, side):
    update.install(local.archive, "1.2.4", digest(local.archive))
    app = getattr(update._pending, side)
    app.rename(local.target.parent / "moved.app")
    bundle(app.parent, "1.2.3" if side == "target" else "1.2.4")
    with pytest.raises(ValueError, match="Bundle changed"):
        update.finish_install()
    local.swap.assert_not_called()
    assert app.is_dir()


@pytest.mark.parametrize("change", ["incoming", "exchanged", "extra"])
def test_cancel_does_not_remove_replacements_backups_or_other_files(local, change):
    update.install(local.archive, "1.2.4", digest(local.archive))
    stage = update._pending.staged
    if change == "exchanged":
        local.swap(local.target, stage)
    elif change == "incoming":
        stage.rename(local.target.parent / "moved.app")
        bundle(stage.parent, "1.2.4")
    else:
        (stage.parent / "unrelated").touch()
    update.cancel_install()
    update.recover_staging()
    assert version_of(stage) == ("1.2.3" if change == "exchanged" else "1.2.4")
    if change == "extra":
        assert (stage.parent / "unrelated").is_file()


@pytest.mark.skipif(os.name != "posix", reason="macOS staging leases use flock")
def test_replaced_marker_is_not_unlinked_on_shutdown(local):
    update.install(local.archive, "1.2.4", digest(local.archive))
    marker = update._pending.staged.parent / update._MARKER
    marker.unlink()
    marker.write_text("unrelated")
    with pytest.raises(ValueError, match="Bundle changed"):
        update.finish_install()
    assert marker.read_text() == "unrelated"
    local.swap.assert_not_called()


def test_replaced_staging_directory_is_never_deleted(local):
    update.install(local.archive, "1.2.4", digest(local.archive))
    folder = update._pending.staged.parent
    folder.rename(folder.with_name("moved"))
    folder.mkdir()
    marker = folder / "unrelated"
    marker.write_text("keep")
    with pytest.raises(ValueError, match="Bundle changed"):
        update.finish_install()
    local.swap.assert_not_called()
    assert marker.read_text() == "keep"


def test_changes_during_final_validation_are_detected(local, monkeypatch):
    update.install(local.archive, "1.2.4", digest(local.archive))
    original = update._run

    def replace_before_swap(*args):
        result = original(*args)
        if args[0] == "/usr/sbin/spctl":
            local.target.rename(local.target.with_name("moved.app"))
            bundle(local.target.parent, "1.2.5")
        return result

    monkeypatch.setattr(update, "_run", replace_before_swap)
    with pytest.raises(ValueError, match="Bundle changed"):
        update.finish_install()
    local.swap.assert_not_called()


@pytest.mark.skipif(sys.platform != "darwin", reason="Darwin renamex_np")
def test_native_exchange_of_two_temporary_directories(tmp_path):
    old, new = tmp_path.resolve() / "first", tmp_path.resolve() / "second"
    old.mkdir()
    new.mkdir()
    (old / "marker").write_text("before")
    (new / "marker").write_text("after")
    update._swap(old, new)
    assert (old / "marker").read_text() == "after"
    assert (new / "marker").read_text() == "before"
