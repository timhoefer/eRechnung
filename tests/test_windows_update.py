"""Use fake registration, signatures, processes and a non-executable payload."""
import hashlib
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

import windows_update as updater

VERSION = "9.0.1"
PAYLOAD = b"fictional installer"
DIGEST = hashlib.sha256(PAYLOAD).hexdigest()


@pytest.fixture
def installer(tmp_path, monkeypatch):
    profile = tmp_path / "Example & [Test] $user"
    installed = profile / "Programs" / "eRechnung Beta"
    installed.mkdir(parents=True)
    exe = installed / "eRechnung.exe"
    uninstaller = installed / "unins001.exe"
    exe.touch()
    uninstaller.touch()
    setup = tmp_path / f"eRechnung-{VERSION}-windows-x64-beta.1-setup.exe"
    setup.write_bytes(PAYLOAD)
    interpreter = tmp_path / "PowerShell" / "powershell.exe"
    interpreter.parent.mkdir()
    interpreter.touch()

    registry = SimpleNamespace(
        HKEY_CURRENT_USER="HKCU", KEY_READ=1, KEY_WOW64_64KEY=2, OpenKey=MagicMock(),
        QueryValueEx=lambda _, name: ({"DisplayVersion": f"{updater.__version__}-beta.1",
                                      "UninstallString": f'"{uninstaller}"'}[name], 1),
    )
    win = SimpleNamespace(shell32=SimpleNamespace(IsUserAnAdmin=Mock(return_value=0)),
                          kernel32=SimpleNamespace(GetDriveTypeW=Mock(return_value=3)))
    processes = SimpleNamespace(
        run=Mock(return_value=subprocess.CompletedProcess([], 0, stdout=b"verified\r\n")),
        Popen=Mock(), CREATE_NO_WINDOW=0x08000000, TimeoutExpired=subprocess.TimeoutExpired,
    )
    # Leave the actual process, test mode and system installation untouched.
    monkeypatch.setattr(updater, "subprocess", processes)
    monkeypatch.setattr(updater, "ctypes", SimpleNamespace(windll=win))
    monkeypatch.setattr(updater, "os", SimpleNamespace(environ={"LOCALAPPDATA": str(profile)}, getpid=lambda: 123))
    monkeypatch.setattr(updater, "sys", SimpleNamespace(platform="win32", frozen=True, executable=str(exe), argv=[]))
    monkeypatch.setitem(sys.modules, "winreg", registry)
    monkeypatch.setattr(updater, "_pending", None)
    monkeypatch.setattr(updater, "_powershell", lambda: interpreter)
    return setup


def test_only_registered_unelevated_desktop_install_is_supported(installer):
    assert updater.supported()
    sys.modules["winreg"].OpenKey.assert_called_once_with("HKCU", updater._UNINSTALL, 0, 3)
    updater.sys.frozen = False
    assert not updater.supported()
    updater.sys.frozen = True
    updater.sys.argv = ["--gui-selftest"]
    assert not updater.supported()
    updater.sys.argv = []
    updater.os.environ["ERECHNUNG_TEST_MODE"] = "1"
    assert not updater.supported()
    updater.os.environ.pop("ERECHNUNG_TEST_MODE")
    updater.ctypes.windll.shell32.IsUserAnAdmin.return_value = 1
    assert not updater.supported()
    updater.ctypes.windll.shell32.IsUserAnAdmin.return_value = 0
    updater.sys.executable = str(installer.parent / "eRechnung.exe")
    Path(updater.sys.executable).touch()  # A portable copy outside the registered install.
    assert not updater.supported()
    with pytest.raises(OSError):
        updater.install(installer, VERSION, DIGEST)
    updater.subprocess.run.assert_not_called()
    updater.subprocess.Popen.assert_not_called()


@pytest.mark.parametrize(("version", "digest"), [
    ("1.0.0", DIGEST), ("bad version", DIGEST), ("9.0.2", DIGEST), (VERSION, "0" * 64),
])
def test_unauthorized_release_is_never_queued(installer, version, digest):
    with pytest.raises(OSError):
        updater.install(installer, version, digest)
    updater.finish_install()
    updater.subprocess.run.assert_not_called()
    updater.subprocess.Popen.assert_not_called()


@pytest.mark.parametrize("error", ["unsigned", "empty", "timeout"])
def test_signature_validation_fails_closed(installer, error):
    verify = updater.subprocess.run
    if error == "timeout":
        verify.side_effect = subprocess.TimeoutExpired("powershell", 30)
    else:
        verify.return_value = subprocess.CompletedProcess([], 1 if error == "unsigned" else 0, stdout=b"")
    with pytest.raises(OSError):
        updater.install(installer, VERSION, DIGEST)
    assert not Path(verify.call_args.kwargs["env"]["ERECHNUNG_SETUP"]).exists()
    updater.finish_install()
    updater.subprocess.Popen.assert_not_called()


@pytest.mark.parametrize("tamper", ["file", "registration"])
def test_rechecks_approved_artifact_and_install_at_shutdown(installer, tamper):
    updater.install(installer, VERSION, DIGEST)
    staged = Path(updater.subprocess.run.call_args.kwargs["env"]["ERECHNUNG_SETUP"])
    if tamper == "file":
        staged.write_bytes(b"changed")
    else:
        sys.modules["winreg"].OpenKey.side_effect = FileNotFoundError()
    with pytest.raises(OSError):
        updater.finish_install()
    assert not staged.exists()
    updater.subprocess.Popen.assert_not_called()


def test_cancel_removes_stage_and_revokes_handoff(installer):
    updater.install(installer, VERSION, DIGEST)
    staged = Path(updater.subprocess.run.call_args.kwargs["env"]["ERECHNUNG_SETUP"])
    assert staged.is_file()
    updater.cancel_install()
    updater.cancel_install()
    updater.finish_install()
    assert not staged.parent.exists()
    assert installer.read_bytes() == PAYLOAD
    updater.subprocess.Popen.assert_not_called()


def test_missing_backup_after_final_digest_prevents_handoff(installer):
    updater.install(installer, VERSION, DIGEST)
    staged = Path(updater.subprocess.run.call_args.kwargs["env"]["ERECHNUNG_SETUP"])
    check = Mock(side_effect=OSError("backup missing"))
    with pytest.raises(OSError, match="backup missing"):
        updater.finish_install(before_commit=check)
    check.assert_called_once()
    updater.subprocess.Popen.assert_not_called()
    assert not staged.exists()


def test_verified_update_only_handed_off_once_after_close(installer):
    updater.finish_install()
    updater.install(installer, VERSION, DIGEST)
    updater.subprocess.Popen.assert_not_called()
    with pytest.raises(OSError):
        updater.install(installer, VERSION, DIGEST)
    installer.unlink()  # Original temporary download is no longer needed.
    updater.finish_install()
    updater.finish_install()
    updater.subprocess.Popen.assert_called_once()
    check, handoff = updater.subprocess.run.call_args, updater.subprocess.Popen.call_args
    env = handoff.kwargs["env"]
    assert env["ERECHNUNG_PARENT"] == "123"
    assert env["ERECHNUNG_SHA256"] == DIGEST
    assert env["ERECHNUNG_TARGET"] == str(Path(updater.sys.executable).parent)
    assert env["ERECHNUNG_SETUP"] == check.kwargs["env"]["ERECHNUNG_SETUP"]
    assert Path(env["ERECHNUNG_SETUP"]).read_bytes() == PAYLOAD
    for call in (check, handoff):
        command = call.args[0]
        assert command[:5] == [str(updater._powershell()), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command"]
        assert env["ERECHNUNG_SETUP"] not in command[-1]
        assert "Get-AuthenticodeSignature -LiteralPath" in command[-1]
        assert not call.kwargs.get("shell")
    assert "Process]::Start" not in check.args[0][-1]
    script = handoff.args[0][-1]
    assert script.index("WaitForExit(60000)") < script.index("Get-FileHash") < script.index("Process]::Start")
    assert "UseShellExecute = $false" in script
    assert "/NOCLOSEAPPLICATIONS" in script and "/NORESTARTAPPLICATIONS" in script
    assert "/NORESTART " in script and "/CURRENTUSER " in script


@pytest.mark.parametrize("failed", ["early_exit", "timeout"])
def test_helper_must_acknowledge_before_app_exits(installer, tmp_path, failed):
    receipt = tmp_path / "handoff.setup"
    updater.install(installer, VERSION, DIGEST, receipt=receipt)
    staged = Path(updater.subprocess.run.call_args.kwargs["env"]["ERECHNUNG_SETUP"])
    helper = updater.subprocess.Popen.return_value
    helper.poll.return_value = 1 if failed == "early_exit" else None
    helper.wait.side_effect = subprocess.TimeoutExpired("powershell", 0.05)
    with pytest.raises(OSError, match="Update helper"):
        updater.finish_install()
    assert helper.terminate.called == (failed == "timeout")
    assert not staged.exists()
