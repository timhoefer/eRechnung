$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$Share = '\\host.lan\Data'
for ($Attempt = 0; $Attempt -lt 60 -and -not (Test-Path $Share); $Attempt++) { Start-Sleep 2 }
if (-not (Test-Path $Share)) { throw 'VM result share is not available' }
Start-Transcript -Path "$Share\run.log"
$Result = 'FAIL'
try {
    $env:RUNNER_TEMP = 'C:\Test'
    New-Item -ItemType Directory -Force $env:RUNNER_TEMP | Out-Null
    $Product = (Get-Content 'C:\OEM\product.txt' -Raw).Trim()
    $Installer = (Get-ChildItem 'C:\OEM\*-setup.exe').FullName
    & 'C:\OEM\check_windows_installer.ps1' -Installer $Installer -ExpectedProduct $Product -ExpectedArchitecture X64
    $Result = 'PASS'
} catch {
    Write-Output ($_ | Out-String)
} finally {
    Get-ChildItem 'C:\Test\eRechnung Installer Test *\*.log' -ErrorAction SilentlyContinue |
        Copy-Item -Destination $Share
    Stop-Transcript
    # Write last: the host must not read partially copied logs as a finished test.
    Set-Content -Path "$Share\result.txt" -Value $Result -Encoding ASCII
}
