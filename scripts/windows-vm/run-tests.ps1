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
    Get-ChildItem C:\Test -Directory -Filter 'eRechnung Installer Test *' | ForEach-Object {
        Get-ChildItem -LiteralPath $_.FullName -File |
            Where-Object Extension -in '.log', '.png', '.html' |
            Copy-Item -Destination $Share
    }
    Stop-Transcript
    # Write last: the host must not read partially copied logs as a finished test.
    Set-Content -Path "$Share\result.txt" -Value $Result -Encoding ASCII
}
