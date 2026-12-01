$ErrorActionPreference = 'Stop'
if (-not (Test-Path C:\OEM\product.txt)) { throw 'Disposable VM fixture required' }
# Test-account credentials exist only until this first interactive logon.
$Deadline = (Get-Date).AddMinutes(20)
try {
    $Product = (Get-Content 'C:\OEM\product.txt' -Raw).Trim()
    $Ready = if ($Product -eq 'Windows10') { 'C:\Test\offline.done' } else { 'C:\Test\test-started' }
    while (-not (Test-Path $Ready)) {
        if ((Get-Date) -gt $Deadline) { throw 'Test account did not reach the network/cleanup checkpoint' }
        Start-Sleep 2
    }
    if ($Product -eq 'Windows10') {
        Remove-NetFirewallRule -DisplayName 'eRechnung offline test'
        Set-Content C:\Test\network.ready 'HTTP(S) restored'
    }
} finally {
    Remove-NetFirewallRule -DisplayName 'eRechnung offline test' -ErrorAction SilentlyContinue
    $Logon = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon'
    Remove-ItemProperty $Logon DefaultPassword -ErrorAction SilentlyContinue
    Set-ItemProperty $Logon AutoAdminLogon '0'
}
