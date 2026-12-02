@echo off
rem Run after first interactive logon, so WebView2 has a real desktop session.
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File C:\OEM\prepare-tests.ps1
exit /b %errorlevel%
