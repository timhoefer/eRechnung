$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if (-not (Test-Path C:\OEM\product.txt)) { throw 'Disposable VM fixture required' }
# Keep the interactive standard-user test independent of guest SMB access.
# The SYSTEM coordinator publishes these local logs and the final result.
Start-Transcript -Path C:\Test\run.log
$Result = 'FAIL'
try {
    $env:RUNNER_TEMP = 'C:\Test'
    New-Item -ItemType Directory -Force $env:RUNNER_TEMP | Out-Null
    Set-Content C:\Test\test-started 'Standard account test started'
    $Product = (Get-Content 'C:\OEM\product.txt' -Raw).Trim()
    $Installer = (Get-ChildItem 'C:\OEM\current\*-setup.exe').FullName
    $Previous = (Get-ChildItem 'C:\OEM\baseline\*-setup.exe').FullName
    $MissingRuntime = $Product -eq 'Windows10'
    & 'C:\OEM\check_windows_installer.ps1' -Installer $Installer -PreviousInstaller $Previous -UiTest C:\OEM\ui-test\WindowsUiTest.exe -MissingRuntime:$MissingRuntime -ExpectedProduct $Product -ExpectedArchitecture X64
    $Result = 'PASS'
} catch {
    Write-Output ($_ | Out-String)
} finally {
    Stop-Transcript
    Set-Content -Path C:\Test\result.txt -Value $Result -Encoding ASCII
}
