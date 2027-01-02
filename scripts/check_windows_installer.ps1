# Run on a clean Windows runner: no Python, MSYS2 or source checkout needed by the app.
param(
    [Parameter(Mandatory=$true)][string]$Installer,
    [Parameter(Mandatory=$true)][string]$PreviousInstaller,
    [Parameter(Mandatory=$true)][string]$UiTest,
    [switch]$MissingRuntime,
    [ValidateSet('Any', 'Server', 'Windows10', 'Windows11')][string]$ExpectedProduct = 'Any',
    [ValidateSet('Any', 'X64', 'Arm64')][string]$ExpectedArchitecture = 'Any'
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$Installer = (Resolve-Path $Installer).Path
$PreviousInstaller = (Resolve-Path $PreviousInstaller).Path
$UiTest = (Resolve-Path $UiTest).Path
$TempBase = if ($env:RUNNER_TEMP) { $env:RUNNER_TEMP } else { $env:TEMP }
$TestRoot = Join-Path $TempBase ('eRechnung Installer Test ' + [guid]::NewGuid())
$InstallDir = Join-Path $TestRoot 'Programme mit Umlaut ä'
New-Item -ItemType Directory -Force $TestRoot | Out-Null
Set-Content -LiteralPath "$TestRoot\fixture.marker" -Value 'Fictional automated installer test data only'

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
    previousInstallerSha256 = (Get-FileHash -LiteralPath $PreviousInstaller -Algorithm SHA256).Hash
    user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    administratorGroup = [bool]([Security.Principal.WindowsIdentity]::GetCurrent().Groups.Value -contains 'S-1-5-32-544')
}
$Evidence | ConvertTo-Json | Tee-Object -FilePath (Join-Path $TestRoot 'platform.log') | Write-Output
if ($ExpectedProduct -ne 'Any' -and $Product -ne $ExpectedProduct) { throw "Expected $ExpectedProduct, got $Product" }
if ($ExpectedArchitecture -ne 'Any' -and $Architecture -ne $ExpectedArchitecture) { throw "Expected $ExpectedArchitecture, got $Architecture" }
if ($Evidence.installerSha256 -eq $Evidence.previousInstallerSha256) { throw 'Upgrade requires two different installers' }
if (($MissingRuntime -or (($ExpectedProduct -in 'Windows10', 'Windows11') -and $env:GITHUB_ACTIONS -ne 'true')) -and $Evidence.administratorGroup) { throw 'Client VM tests must run as a standard user, not an administrator' }

function Invoke-Checked([string]$File, [string[]]$Arguments, [int]$Seconds = 180) {
    $LogBase = Join-Path $TestRoot ((Split-Path $File -Leaf) + '-' + [guid]::NewGuid().ToString('N'))
    $Process = Start-Process -FilePath $File -ArgumentList $Arguments -WorkingDirectory $TestRoot -PassThru -RedirectStandardOutput "$LogBase-out.log" -RedirectStandardError "$LogBase-err.log"
    # PowerShell 5.1 can lose ExitCode unless the process handle is retained.
    $null = $Process.Handle
    if (-not $Process.WaitForExit($Seconds * 1000)) {
        & taskkill /PID $Process.Id /T /F | Out-Null
        throw "Timed out: $File"
    }
    $Process.WaitForExit()
    Get-Content "$LogBase-out.log", "$LogBase-err.log" | Write-Output
    if ($Process.ExitCode -ne 0) { throw "Exit $($Process.ExitCode): $File" }
}

function Has-WebView2 {
    $Key = 'Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}'
    foreach ($Path in @("HKLM:\SOFTWARE\WOW6432Node\$Key", "HKCU:\SOFTWARE\$Key")) {
        $Value = Get-ItemPropertyValue -Path $Path -Name pv -ErrorAction SilentlyContinue
        if ($Value -and $Value -ne '0.0.0.0') { return $true }
    }
    return $false
}

function Installed-Version {
    return (Get-ItemPropertyValue 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{92F74B3F-F581-4457-8F4D-19824E37BB2F}_is1' -Name DisplayVersion)
}

function Uninstall-App {
    # Inno Setup may choose unins001.exe after a rapid reinstall. Follow the
    # actual registered uninstaller instead of assuming a fixed filename.
    $Key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{92F74B3F-F581-4457-8F4D-19824E37BB2F}_is1'
    $Command = Get-ItemPropertyValue $Key -Name UninstallString
    $Match = [regex]::Match($Command, '^"([^"\r\n]+)"$')
    if (-not $Match.Success) { throw "Unexpected uninstall command: $Command" }
    $Uninstaller = $Match.Groups[1].Value
    if ((Split-Path $Uninstaller -Parent) -ne $InstallDir -or (Split-Path $Uninstaller -Leaf) -notmatch '^unins[0-9]+\.exe$') {
        throw 'Refusing uninstaller outside the test installation'
    }
    Write-Output "Registered uninstaller: $Uninstaller"
    Invoke-Checked $Uninstaller @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART')
    $Deadline = (Get-Date).AddSeconds(30)
    while ((Test-Path "$InstallDir\eRechnung.exe") -or (Test-Path $Key)) {
        if ((Get-Date) -gt $Deadline) { throw 'Uninstall did not remove the app and its registration' }
        Start-Sleep -Milliseconds 250
    }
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
    if ($MissingRuntime) {
        if (Has-WebView2) { throw 'VM fixture did not remove WebView2' }
        # A SYSTEM task in the disposable VM blocks HTTP(S), then restores it only
        # after this negative test has completed. No registry mocks in the installer.
        $Offline = Start-Process $Installer -ArgumentList ($InstallerArguments + '/LANG=english') -PassThru
        $null = $Offline.Handle
        if (-not $Offline.WaitForExit(600000)) {
            & taskkill /PID $Offline.Id /T /F | Out-Null
            throw 'Offline installer did not return a useful failure within ten minutes'
        }
        $Offline.WaitForExit()
        if ($null -eq $Offline.ExitCode) { throw 'Offline installer exit status unavailable' }
        if ($Offline.ExitCode -eq 0 -or (Test-Path "$InstallDir\eRechnung.exe") -or (Has-WebView2)) { throw 'Offline setup must fail before installing the app' }
        $Log = Get-Content "$TestRoot\install.log" -Raw
        if ($Log -notmatch 'WebView2 missing; starting Microsoft bootstrapper' -or $Log -notmatch 'Check your internet connection') { throw 'Missing actionable offline error in setup log' }
        Copy-Item "$TestRoot\install.log" "$TestRoot\offline-install.log"
        Set-Content C:\Test\offline.done 'Restore network for online retry'
        $Deadline = (Get-Date).AddSeconds(90)
        while (-not (Test-Path C:\Test\network.ready)) {
            if ((Get-Date) -gt $Deadline) { throw 'Network was not restored' }
            Start-Sleep 1
        }
        Invoke-Checked $Installer $InstallerArguments 900
        $Log = Get-Content "$TestRoot\install.log" -Raw
        if ($Log -notmatch 'WebView2 missing; starting Microsoft bootstrapper' -or $Log -notmatch 'WebView2 installation verified') { throw 'Online retry did not exercise and verify WebView2 installation' }
        if (-not (Has-WebView2)) { throw 'Runtime missing after online installation' }
        Invoke-Checked "$InstallDir\eRechnung.exe" @('--gui-selftest')
        Uninstall-App
        Write-Output 'PASS: standard user, absent WebView2, offline failure, online recovery and real WebView2 startup'
    }
    if (-not $MissingRuntime) {
        Invoke-Checked $Installer $InstallerArguments 600
        Invoke-Checked "$InstallDir\eRechnung.exe" @('--gui-selftest')
        Uninstall-App
        Write-Output 'PASS: fresh current-version installation and real WebView2 startup'
    }
    # Install the pinned previous beta, seed real files using its UI, then upgrade.
    Invoke-Checked $PreviousInstaller $InstallerArguments 600
    $PreviousVersion = Installed-Version
    $Exe = Join-Path $InstallDir 'eRechnung.exe'
    if (-not (Test-Path $Exe)) { throw 'Installed executable is missing' }
    Invoke-Checked $UiTest @('seed', "`"$Exe`"", "`"$TestRoot`"", $PreviousVersion) 600
    $env:ERECHNUNG_SELFTEST_LOG = Join-Path $TestRoot 'selftest.log'
    Invoke-Checked $Exe @('--selftest')
    $env:ERECHNUNG_SELFTEST_LOG = Join-Path $TestRoot 'gui-selftest.log'
    Invoke-Checked $Exe @('--gui-selftest')
    Invoke-Checked $Installer $InstallerArguments 600
    $CurrentVersion = Installed-Version
    $CurrentRelease = [version](($CurrentVersion -split '-')[0])
    if ($CurrentRelease -le [version](($PreviousVersion -split '-')[0])) { throw "Not a version upgrade: $PreviousVersion -> $CurrentVersion" }
    if ($CurrentRelease -ge [version]'1.7.3') {
        if ($PreviousVersion -ne '1.7.2-beta.1') { throw "Expected an upgrade from 1.7.2-beta.1, got $PreviousVersion" }
    } elseif ($CurrentRelease -ge [version]'1.7.2') {
        if ($PreviousVersion -ne '1.7.1-beta.1') { throw "Expected an upgrade from 1.7.1-beta.1, got $PreviousVersion" }
    } elseif ($CurrentRelease -ge [version]'1.7.1') {
        if ($PreviousVersion -ne '1.7.0-beta.1') { throw "Expected an upgrade from 1.7.0-beta.1, got $PreviousVersion" }
    } elseif ($CurrentRelease -eq [version]'1.7.0' -and $PreviousVersion -ne '1.6.3-beta.1') {
        throw "Expected an upgrade from 1.6.3-beta.1, got $PreviousVersion"
    }
    Write-Output "Upgrade: $PreviousVersion -> $CurrentVersion"
    Invoke-Checked $UiTest @('upgrade', "`"$Exe`"", "`"$TestRoot`"", $CurrentVersion) 600
    $env:ERECHNUNG_SELFTEST_LOG = Join-Path $TestRoot 'upgrade-selftest.log'
    Invoke-Checked $Exe @('--selftest')
    Uninstall-App
    if (Test-Path $Exe) { throw 'Uninstall left the executable behind' }
    Invoke-Checked $UiTest @('preserved', "`"$Exe`"", "`"$TestRoot`"", $CurrentVersion)
    Write-Output 'PASS: installation, PDF/XML DE/EN, native UI workflow, version upgrade, restart and uninstall data preservation'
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
