# Run on a clean Windows runner: no Python, MSYS2 or source checkout needed by the app.
param(
    [Parameter(Mandatory=$true)][string]$Installer,
    [ValidateSet('Any', 'Server', 'Windows10', 'Windows11')][string]$ExpectedProduct = 'Any',
    [ValidateSet('Any', 'X64', 'Arm64')][string]$ExpectedArchitecture = 'Any'
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$Installer = (Resolve-Path $Installer).Path
$TempBase = if ($env:RUNNER_TEMP) { $env:RUNNER_TEMP } else { $env:TEMP }
$TestRoot = Join-Path $TempBase ('eRechnung Installer Test ' + [guid]::NewGuid())
$InstallDir = Join-Path $TestRoot 'Programme mit Umlaut ä'
New-Item -ItemType Directory -Force $TestRoot | Out-Null

# Assert the actual OS, rather than treating a Server runner as Windows 10/11.
$OperatingSystem = Get-CimInstance Win32_OperatingSystem
$Processor = Get-CimInstance Win32_Processor | Select-Object -First 1
$Architecture = switch ($Processor.Architecture) { 9 { 'X64' } 12 { 'Arm64' } default { "Unknown-$($Processor.Architecture)" } }
$Build = [int]$OperatingSystem.BuildNumber
$Product = if ($OperatingSystem.ProductType -ne 1) { 'Server' } elseif ($Build -ge 22000) { 'Windows11' } elseif ($Build -ge 10240) { 'Windows10' } else { 'Unsupported' }
$Evidence = [ordered]@{
    caption = $OperatingSystem.Caption
    version = $OperatingSystem.Version
    build = $Build
    product = $Product
    architecture = $Architecture
    applicationArchitecture = 'X64'
    installerSha256 = (Get-FileHash -LiteralPath $Installer -Algorithm SHA256).Hash
}
$Evidence | ConvertTo-Json | Tee-Object -FilePath (Join-Path $TestRoot 'platform.log') | Write-Output
if ($ExpectedProduct -ne 'Any' -and $Product -ne $ExpectedProduct) { throw "Expected $ExpectedProduct, got $Product" }
if ($ExpectedArchitecture -ne 'Any' -and $Architecture -ne $ExpectedArchitecture) { throw "Expected $ExpectedArchitecture, got $Architecture" }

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
