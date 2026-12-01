# DESTRUCTIVE FIXTURE: only in the freshly created, disposable Windows CI VM.
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if (-not (Test-Path C:\OEM\product.txt) -or -not (Test-Path '\\host.lan\Data\source.log')) {
    throw 'Refusing runtime removal outside the disposable CI VM'
}
Start-Transcript '\\host.lan\Data\prepare.log'
try {
    New-Item -ItemType Directory -Force C:\Test | Out-Null
    & icacls C:\Test /grant '*S-1-5-32-545:(OI)(CI)M' | Out-Null
    if ($LASTEXITCODE) { throw 'Could not grant test directory access' }
    $Product = (Get-Content 'C:\OEM\product.txt' -Raw).Trim()
    # Windows 11 includes a protected OS runtime. Exercise that normal install
    # path; the Windows 10 fixture covers the absent-runtime/offline paths.
    if ($Product -eq 'Windows10') {
        # Prevent background Edge update jobs from racing the deliberate absence test.
        Get-ScheduledTask | Where-Object TaskName -like '*EdgeUpdate*' | Disable-ScheduledTask | Out-Null
        Get-Service -Name edgeupdate,edgeupdatem -ErrorAction SilentlyContinue | ForEach-Object {
            Stop-Service $_.Name -Force -ErrorAction SilentlyContinue
            Set-Service $_.Name -StartupType Manual
        }
        Get-Process msedgewebview2 -ErrorAction SilentlyContinue | Stop-Process -Force
        $Index = 0
        foreach ($Runtime in @("${env:ProgramFiles(x86)}\Microsoft\EdgeWebView", "$env:ProgramFiles\Microsoft\EdgeWebView", "$env:LOCALAPPDATA\Microsoft\EdgeWebView")) {
            if (Test-Path $Runtime) {
                # Move-Item can recurse through loaded runtime files. Rename the
                # directory atomically on the same volume, after stopping consumers.
                # Windows 11 widgets may briefly respawn a WebView2 process.
                $Quarantine = "C:\Test\quarantined-runtime-$Index"
                for ($Attempt = 0; $Attempt -lt 20; $Attempt++) {
                    Get-Process msedgewebview2 -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
                    try {
                        [System.IO.Directory]::Move($Runtime, $Quarantine)
                        break
                    } catch {
                        if ($Attempt -eq 19) { throw }
                        Start-Sleep -Milliseconds 500
                    }
                }
                $Index++
            }
            if (Test-Path $Runtime) { throw "Runtime remains installed: $Runtime" }
        }
        $Id = '{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}'
        foreach ($Base in @('HKLM:\SOFTWARE\WOW6432Node', 'HKLM:\SOFTWARE', 'HKCU:\SOFTWARE')) {
            foreach ($Subkey in @('Clients', 'ClientState', 'ClientStateMedium')) {
                $Key = "$Base\Microsoft\EdgeUpdate\$Subkey\$Id"
                if (Test-Path $Key) { Remove-Item $Key -Recurse -Force }
            }
        }
        New-NetFirewallRule -DisplayName 'eRechnung offline test' -Direction Outbound -Action Block -Protocol TCP -RemotePort 80,443 | Out-Null
    }
    # Actual standard account with interactive logon, so native UI is testable.
    # A disposable test desktop must not stop at the new-user privacy wizard.
    # This fixture policy is never part of the application or its installer.
    $Oobe = 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\OOBE'
    New-Item -Path $Oobe -Force | Out-Null
    New-ItemProperty -Path $Oobe -Name DisablePrivacyExperience -PropertyType DWord -Value 1 -Force | Out-Null
    $User = 'eRechnungTest'
    $Password = [guid]::NewGuid().ToString('N') + 'aA!7'
    New-LocalUser -Name $User -Password (ConvertTo-SecureString $Password -AsPlainText -Force) -PasswordNeverExpires | Out-Null
    Add-LocalGroupMember -SID 'S-1-5-32-545' -Member $User
    $Action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument '-NoLogo -NoProfile -ExecutionPolicy Bypass -File C:\OEM\run-tests.ps1'
    $Trigger = New-ScheduledTaskTrigger -AtLogOn -User $User
    $Principal = New-ScheduledTaskPrincipal -UserId $User -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask 'eRechnung standard user test' -Action $Action -Trigger $Trigger -Principal $Principal | Out-Null
    $Action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument '-NoLogo -NoProfile -ExecutionPolicy Bypass -File C:\OEM\network-coordinator.ps1'
    Register-ScheduledTask 'eRechnung network fixture' -Action $Action -Trigger (New-ScheduledTaskTrigger -AtStartup) -User SYSTEM -RunLevel Highest | Out-Null
    $Logon = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon'
    Set-ItemProperty $Logon AutoAdminLogon '1'
    Set-ItemProperty $Logon DefaultUserName $User
    Set-ItemProperty $Logon DefaultDomainName $env:COMPUTERNAME
    Set-ItemProperty $Logon DefaultPassword $Password
    Set-ItemProperty $Logon AutoLogonCount 2 -Type DWord
    Stop-Transcript
    Restart-Computer -Force
} catch {
    Write-Output ($_ | Out-String)
    Stop-Transcript
    Set-Content '\\host.lan\Data\result.txt' 'FAIL'
    throw
}
