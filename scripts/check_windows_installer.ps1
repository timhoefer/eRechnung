# Run on a clean Windows runner: no Python, MSYS2 or source checkout needed by the app.
param([Parameter(Mandatory=$true)][string]$Installer)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$Installer = (Resolve-Path $Installer).Path
$TempBase = if ($env:RUNNER_TEMP) { $env:RUNNER_TEMP } else { $env:TEMP }
$TestRoot = Join-Path $TempBase ('eRechnung Installer Test ' + [guid]::NewGuid())
$InstallDir = Join-Path $TestRoot 'Programme mit Umlaut ä'
New-Item -ItemType Directory -Force $TestRoot | Out-Null

function Invoke-Checked([string]$File, [string[]]$Arguments, [int]$Seconds = 180) {
    $Process = Start-Process -FilePath $File -ArgumentList $Arguments -WorkingDirectory $TestRoot -PassThru
    if (-not $Process.WaitForExit($Seconds * 1000)) {
        Stop-Process -Id $Process.Id -Force
        throw "Timed out: $File"
    }
    if ($Process.ExitCode -ne 0) { throw "Exit $($Process.ExitCode): $File" }
}

$OldPath = $env:PATH
$OldLocal = $env:LOCALAPPDATA
$OldTestLog = $env:ERECHNUNG_SELFTEST_LOG
try {
    # A clean test profile keeps installer/runtime checks away from existing data.
    # SELFTEST itself always uses a fresh temporary data directory in the app.
    $env:LOCALAPPDATA = Join-Path $TestRoot 'Profile'
    New-Item -ItemType Directory -Force $env:LOCALAPPDATA | Out-Null
    $env:PATH = "$env:SystemRoot\System32;$env:SystemRoot"
    Remove-Item Env:PYTHONPATH, Env:PYTHONHOME, Env:WEASYPRINT_DLL_DIRECTORIES -ErrorAction SilentlyContinue
    $InstallerArguments = @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-', "/DIR=`"$InstallDir`"", "/LOG=`"$TestRoot\install.log`"")
    Invoke-Checked $Installer $InstallerArguments 600
    $Exe = Join-Path $InstallDir 'eRechnung.exe'
    if (-not (Test-Path $Exe)) { throw 'Installed executable is missing' }
    $env:ERECHNUNG_SELFTEST_LOG = Join-Path $TestRoot 'selftest.log'
    Invoke-Checked $Exe @('--selftest')
    $env:ERECHNUNG_SELFTEST_LOG = Join-Path $TestRoot 'gui-selftest.log'
    Invoke-Checked $Exe @('--gui-selftest')
    # Reinstall/upgrade over the same installation, then validate again.
    Invoke-Checked $Installer $InstallerArguments 600
    $env:ERECHNUNG_SELFTEST_LOG = Join-Path $TestRoot 'upgrade-selftest.log'
    Invoke-Checked $Exe @('--selftest')
    $Data = Join-Path $env:LOCALAPPDATA 'eRechnung Beta'
    New-Item -ItemType Directory -Force $Data | Out-Null
    Set-Content -LiteralPath "$Data\keep-test.txt" -Value 'Uninstall must preserve invoice data'
    Invoke-Checked "$InstallDir\unins000.exe" @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART')
    if (Test-Path $Exe) { throw 'Uninstall left the executable behind' }
    if (-not (Test-Path "$Data\keep-test.txt")) { throw 'Uninstall removed user data' }
    Write-Output 'PASS: install, PDF/XML DE/EN, WebView2 UI, upgrade, uninstall and data preservation'
} finally {
    $env:PATH = $OldPath
    $env:LOCALAPPDATA = $OldLocal
    $env:ERECHNUNG_SELFTEST_LOG = $OldTestLog
    Get-ChildItem -LiteralPath $TestRoot -Filter *.log | ForEach-Object {
        Write-Output "Log: $($_.Name)"
        Get-Content -LiteralPath $_.FullName -Tail 80
    }
    Write-Output "Installer test logs: $TestRoot"
}
