"""Install a manifest-authorized Windows Beta update after a normal app exit.

The signed release manifest pins the exact artifact. Windows must independently
trust its embedded signature. Nothing on disk is treated as consent to install.
"""
import ctypes
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path

from version import __version__

_UNINSTALL = (r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
              r"\{92F74B3F-F581-4457-8F4D-19824E37BB2F}_is1")
_lock = threading.Lock()
_pending: tuple[Path, str, Path | None] | None = None


def _powershell() -> Path:
    # Do not resolve the interpreter via the process PATH or a download folder.
    directory = ctypes.create_unicode_buffer(32768)
    size = ctypes.windll.kernel32.GetSystemDirectoryW(directory, len(directory))
    if not 0 < size < len(directory):
        raise OSError("Windows system directory unavailable")
    return Path(directory.value) / "WindowsPowerShell" / "v1.0" / "powershell.exe"


def _registered(exe: Path) -> bool:
    import winreg

    if ctypes.windll.shell32.IsUserAnAdmin():
        return False
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _UNINSTALL, 0,
                        winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
        version = winreg.QueryValueEx(key, "DisplayVersion")[0]
        command = winreg.QueryValueEx(key, "UninstallString")[0]
    if version != f"{__version__}-beta.1" or not isinstance(command, str):
        return False
    match = re.fullmatch(r'"([^"]+)"', command)
    if not match:
        return False
    uninstaller = Path(match[1])
    return (re.fullmatch(r"unins[0-9]+\.exe", uninstaller.name, re.IGNORECASE) is not None
            and uninstaller.parent == exe.parent and uninstaller.is_file() and exe.is_file()
            and not uninstaller.is_symlink() and not exe.is_symlink()
            and ctypes.windll.kernel32.GetDriveTypeW(exe.anchor) == 3)  # DRIVE_FIXED


def supported() -> bool:
    if (sys.platform != "win32" or not getattr(sys, "frozen", False)
            or os.environ.get("ERECHNUNG_TEST_MODE")
            or {"--selftest", "--gui-selftest"}.intersection(sys.argv)):
        return False
    exe = Path(sys.executable)
    try:
        return (exe.name.casefold() == "erechnung.exe" and exe.is_absolute()
                and _registered(exe) and _powershell().is_file())
    except OSError:
        return False


# Only constant commands are supplied to Windows PowerShell. All paths are
# passed separately, including those containing spaces or PowerShell syntax.
_POWERSHELL = r"""
$ErrorActionPreference = 'Stop'
$env:PSModulePath = "$PSHOME\Modules"
$path = $env:ERECHNUNG_SETUP
function Assert-InstallerSignature {
    $signature = Get-AuthenticodeSignature -LiteralPath $path
    if ($signature.Status -ne 'Valid' -or $signature.SignatureType -ne 'Authenticode' -or
        $null -eq $signature.SignerCertificate) { throw 'Untrusted installer' }
}
"""

_VERIFY = _POWERSHELL + "\nAssert-InstallerSignature\n[Console]::WriteLine('verified')"

_ON_EXIT = _POWERSHELL + r"""
$receipt = $null
try {
    if ($env:ERECHNUNG_RECEIPT) {
        $receipt = [IO.File]::Open($env:ERECHNUNG_RECEIPT, 'CreateNew', 'Write', 'None')
    }
    try { $app = [Diagnostics.Process]::GetProcessById([int]$env:ERECHNUNG_PARENT) }
    catch [ArgumentException] { $app = $null }
    if ($app -and !$app.WaitForExit(60000)) { throw 'App is still running' }
    # Deny replacement or writes between the checks and process creation.
    $file = [IO.File]::Open($path, 'Open', 'Read', 'Read')
    try {
        if ((Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -ne $env:ERECHNUNG_SHA256) {
            throw 'Installer changed'
        }
        Assert-InstallerSignature
        $info = [Diagnostics.ProcessStartInfo]::new()
        $info.FileName = $path
        $info.UseShellExecute = $false
        $info.Arguments = '/SP- /SILENT /CURRENTUSER /NORESTART /NOCLOSEAPPLICATIONS /NORESTARTAPPLICATIONS /DIR="' + $env:ERECHNUNG_TARGET + '"'
        $setup = [Diagnostics.Process]::Start($info)
        $setup.WaitForExit()
        if ($setup.ExitCode -ne 0) { throw 'Setup did not complete' }
    } finally { $file.Dispose() }
} catch {
    if ($receipt) {
        try { $receipt.WriteByte(1) } finally { $receipt.Dispose(); $receipt = $null }
    }
    Add-Type -AssemblyName System.Windows.Forms
    $msg = 'Update failed. Please download the new version manually.'
    if ([Globalization.CultureInfo]::CurrentUICulture.TwoLetterISOLanguageName -eq 'de') {
        $msg = 'Update fehlgeschlagen. Bitte lade die neue Version manuell herunter.'
    }
    [Windows.Forms.MessageBox]::Show($msg, 'eRechnung Beta')
} finally {
    if ($receipt) {
        try { $receipt.WriteByte(0) } finally { $receipt.Dispose() }
    }
    [IO.File]::Delete($path)
    [IO.Directory]::Delete([IO.Path]::GetDirectoryName($path))
}
"""


def _command(script: str) -> list[str]:
    return [str(_powershell()), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script]


def _check_digest(path: Path, expected: str) -> None:
    if path.is_symlink() or not path.is_file():
        raise OSError("Invalid installer path")
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise OSError("Installer does not match the signed release")


def _discard(path: Path) -> None:
    path.unlink(missing_ok=True)
    path.parent.rmdir()


def install(archive: Path, version: str, expected_sha256: str, *, receipt: Path | None = None) -> None:
    """Queue only after the user confirms an already verified release."""
    global _pending
    with _lock:
        if _pending is not None or not supported():
            raise OSError("Windows update unavailable")
        if (not re.fullmatch(r"[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}", version)
                or tuple(map(int, version.split("."))) <= tuple(map(int, __version__.split(".")))
                or archive.name != f"eRechnung-{version}-windows-x64-beta.1-setup.exe"
                or archive.is_symlink() or not archive.is_file()):
            raise OSError("Unexpected Windows release")
        # A temporary download may disappear as soon as the request ends. Use
        # a private local directory, even when TEMP points at a network share.
        local = Path(os.environ.get("LOCALAPPDATA", ""))
        if not local.is_absolute() or ctypes.windll.kernel32.GetDriveTypeW(local.anchor) != 3:
            raise OSError("Local user directory unavailable")
        staged = Path(tempfile.mkdtemp(prefix="eRechnung-update-", dir=local)) / archive.name
        try:
            shutil.copyfile(archive, staged)
            _check_digest(staged, expected_sha256)
            command = _command(_VERIFY)
            result = subprocess.run(command, cwd=Path(command[0]).parent, capture_output=True,
                                    env=dict(os.environ, ERECHNUNG_SETUP=str(staged)),
                                    timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
            if result.returncode or result.stdout.strip() != b"verified":
                raise OSError("Windows did not trust the installer signature")
            _pending = staged, expected_sha256, receipt
        except subprocess.TimeoutExpired as exc:
            _discard(staged)
            raise OSError("Windows signature check timed out") from exc
        except Exception:
            _discard(staged)
            raise


def cancel_install() -> None:
    """Revoke a queued handoff even if cleanup of the staged file fails."""
    global _pending
    with _lock:
        if _pending is not None:
            staged, _, _ = _pending
            _pending = None
            _discard(staged)


def finish_install(*, before_commit: Callable[[], None] | None = None) -> None:
    """Called after the user closes the WebView, never on a forced shutdown."""
    global _pending
    with _lock:
        if _pending is None:
            return
        staged, digest, receipt = _pending
        _pending = None
        try:
            if not supported():
                raise OSError("Windows installation changed")
            _check_digest(staged, digest)
            if before_commit is not None:
                before_commit()
            command = _command(_ON_EXIT)
            env = dict(os.environ, ERECHNUNG_SETUP=str(staged), ERECHNUNG_SHA256=digest,
                       ERECHNUNG_TARGET=str(Path(sys.executable).parent), ERECHNUNG_PARENT=str(os.getpid()))
            env["ERECHNUNG_RECEIPT"] = str(receipt) if receipt is not None else ""
            helper = subprocess.Popen(command, cwd=Path(command[0]).parent, env=env,
                                      creationflags=subprocess.CREATE_NO_WINDOW)
            if receipt is not None:
                # The child waits for this process before it may launch Setup.
                # Bridge the ownership gap without waiting for Setup itself.
                for _ in range(100):
                    if helper.poll() is not None:
                        raise OSError("Update helper exited before handoff")
                    if receipt.exists():
                        break
                    try:
                        helper.wait(timeout=0.05)
                    except subprocess.TimeoutExpired:
                        continue
                    raise OSError("Update helper exited before handoff")
                else:
                    helper.terminate()
                    raise OSError("Update helper did not start")
        except Exception:
            _discard(staged)
            raise
