$ErrorActionPreference = 'Stop'
if (-not (Test-Path C:\OEM\product.txt)) { throw 'Disposable VM fixture required' }
# Test-account credentials exist only until this first interactive logon.
$Deadline = (Get-Date).AddMinutes(20)
try {
    while (-not (Test-Path C:\Test\offline.done)) {
        if ((Get-Date) -gt $Deadline) { throw 'Offline test did not finish' }
        Start-Sleep 2
    }
    Remove-NetFirewallRule -DisplayName 'eRechnung offline test'
    Set-Content C:\Test\network.ready 'HTTP(S) restored'
} finally {
    Remove-NetFirewallRule -DisplayName 'eRechnung offline test' -ErrorAction SilentlyContinue
    $Logon = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon'
    Remove-ItemProperty $Logon DefaultPassword -ErrorAction SilentlyContinue
    Set-ItemProperty $Logon AutoAdminLogon '0'
}
