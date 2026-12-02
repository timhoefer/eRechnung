$ErrorActionPreference = 'Stop'
if (-not (Test-Path C:\OEM\product.txt)) { throw 'Disposable VM fixture required' }
$Share = '\\host.lan\Data'
$Result = 'FAIL'
function Wait-Checkpoint([string]$Path, [int]$Minutes) {
    $Deadline = (Get-Date).AddMinutes($Minutes)
    while (-not (Test-Path $Path)) {
        if (Test-Path C:\Test\result.txt) { throw "Test ended before checkpoint: $Path" }
        if ((Get-Date) -gt $Deadline) { throw "Test did not reach checkpoint: $Path" }
        Start-Sleep 2
    }
}
try {
    Wait-Checkpoint C:\Test\test-started 8
    # Credentials are needed only for the first interactive test-account logon.
    $Logon = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon'
    Remove-ItemProperty $Logon DefaultPassword -ErrorAction SilentlyContinue
    Set-ItemProperty $Logon AutoAdminLogon '0'
    $Product = (Get-Content 'C:\OEM\product.txt' -Raw).Trim()
    if ($Product -eq 'Windows10') {
        Wait-Checkpoint C:\Test\offline.done 20
        Remove-NetFirewallRule -DisplayName 'eRechnung offline test'
        Set-Content C:\Test\network.ready 'HTTP(S) restored'
    }
    $Deadline = (Get-Date).AddMinutes(25)
    while (-not (Test-Path C:\Test\result.txt)) {
        if ((Get-Date) -gt $Deadline) { throw 'Interactive installer tests did not finish' }
        if (Test-Path C:\Test\run.log) { Copy-Item C:\Test\run.log $Share -Force }
        Start-Sleep 5
    }
    $Result = (Get-Content C:\Test\result.txt -Raw).Trim()
} catch {
    ($_ | Out-String) | Set-Content C:\Test\fixture-failure.log
    Get-ScheduledTaskInfo 'eRechnung standard user test' | Format-List * |
        Out-String | Add-Content C:\Test\fixture-failure.log
    Get-Process -Name explorer,LogonUI,UserOOBEBroker,powershell -ErrorAction SilentlyContinue |
        Select-Object Name,Id,SessionId | Format-Table | Out-String |
        Add-Content C:\Test\fixture-failure.log
} finally {
    Remove-NetFirewallRule -DisplayName 'eRechnung offline test' -ErrorAction SilentlyContinue
    $Logon = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon'
    Remove-ItemProperty $Logon DefaultPassword -ErrorAction SilentlyContinue
    Set-ItemProperty $Logon AutoAdminLogon '0'
    Get-ChildItem C:\Test -File -Filter *.log | Copy-Item -Destination $Share -Force
    Get-ChildItem C:\Test -Directory -Filter 'eRechnung Installer Test *' | ForEach-Object {
        Get-ChildItem -LiteralPath $_.FullName -File |
            Where-Object Extension -in '.log', '.png', '.html' |
            Copy-Item -Destination $Share -Force
    }
    # Publish last, after all diagnostic artifacts have been copied.
    Set-Content -Path "$Share\result.txt" -Value $Result -Encoding ASCII
}
