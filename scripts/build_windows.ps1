# Run with Windows x64 Python 3.12, MSYS2 UCRT64 Pango and Inno Setup 6.
# Optional release signing: pass -SigningCertificateThumbprint <40 hex digits>
# for a code-signing certificate in Cert:\CurrentUser\My and -TimestampServer
# <URL from the certificate provider>. Never pass a private key to this script.
# Default CI artifacts stay unsigned and cannot be installed by the in-app updater.
param(
    [string]$NativeRoot = 'C:\msys64\ucrt64',
    [string]$Iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    [string]$SigningCertificateThumbprint,
    [string]$TimestampServer
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$SigningCertificate = $null
if ($SigningCertificateThumbprint -or $TimestampServer) {
    if ($SigningCertificateThumbprint -notmatch '^[0-9a-f]{40}$' -or -not $TimestampServer) {
        throw 'Release signing requires both a certificate thumbprint and a timestamp server'
    }
    $SigningCertificate = Get-Item -LiteralPath "Cert:\CurrentUser\My\$SigningCertificateThumbprint"
    if (-not $SigningCertificate.HasPrivateKey) { throw 'Code-signing private key unavailable' }
}

function Set-ReleaseSignature([string]$Path) {
    if (-not $SigningCertificate) { return }
    $null = Set-AuthenticodeSignature -LiteralPath $Path -Certificate $SigningCertificate -HashAlgorithm SHA256 -TimestampServer $TimestampServer
    $Signed = Get-AuthenticodeSignature -LiteralPath $Path
    if ($Signed.Status -ne 'Valid' -or $Signed.SignatureType -ne 'Authenticode' -or
        $Signed.SignerCertificate.Thumbprint -ne $SigningCertificateThumbprint -or -not $Signed.TimeStamperCertificate) {
        throw "Missing or invalid release signature or timestamp: $Path"
    }
}

$RepoDir = Split-Path $PSScriptRoot -Parent
Push-Location $RepoDir
try {
    if (-not (Test-Path "$NativeRoot\bin\libpango-1.0-0.dll")) { throw 'MSYS2 UCRT64 Pango is missing' }
    if (-not (Test-Path $Iscc)) { throw 'Inno Setup 6 is missing' }
    New-Item -ItemType Directory -Force build/windows | Out-Null
    $Version = (& python -c 'from version import __version__; print(__version__)').Trim()
    if ($LASTEXITCODE -ne 0) { throw 'Could not read app version' }
    & python -c 'from PIL import Image; im=Image.open("assets/icon.icns"); im.save("build/windows/icon.ico", sizes=[(16,16),(32,32),(48,48),(64,64),(128,128),(256,256)])'
    if ($LASTEXITCODE -ne 0) { throw 'Icon conversion failed' }

    # Official Evergreen bootstrapper. Verify the Microsoft Authenticode signature
    # before embedding any downloaded executable in our installer.
    $Bootstrapper = Join-Path $RepoDir 'build/windows/MicrosoftEdgeWebview2Setup.exe'
    Invoke-WebRequest 'https://go.microsoft.com/fwlink/p/?LinkId=2124703' -OutFile $Bootstrapper
    $Signature = Get-AuthenticodeSignature $Bootstrapper
    if ($Signature.Status -ne 'Valid' -or $Signature.SignerCertificate.Subject -notmatch 'O=Microsoft Corporation(?:,|$)') {
        throw 'WebView2 bootstrapper signature is not valid Microsoft code'
    }

    $env:ERECHNUNG_NATIVE_DIR = $NativeRoot
    $env:WEASYPRINT_DLL_DIRECTORIES = Join-Path $NativeRoot "bin"
    & python -m PyInstaller --clean --noconfirm eRechnung-windows.spec
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed' }
    Set-ReleaseSignature (Join-Path $RepoDir 'dist/eRechnung-Beta/eRechnung.exe')
    Copy-Item packaging/windows-beta-info.txt dist/eRechnung-Beta/README-Beta.txt
    if (Test-Path native-packages.txt) { Copy-Item native-packages.txt dist/eRechnung-Beta/native-packages.txt }
    # Retain dependency versions and the exact source commit with the artifact.
    & python -m pip freeze | Set-Content -Encoding utf8 dist/eRechnung-Beta/build-dependencies.txt
    if ($LASTEXITCODE -ne 0) { throw 'Dependency inventory failed' }
    & git rev-parse HEAD | Set-Content -Encoding utf8 dist/eRechnung-Beta/source-commit.txt
    & $Iscc "/DAppVersion=$Version" "/DRepoDir=$RepoDir" packaging/windows-beta.iss
    if ($LASTEXITCODE -ne 0) { throw 'Inno Setup failed' }
    Set-ReleaseSignature (Join-Path $RepoDir "dist/windows/eRechnung-$Version-windows-x64-beta.1-setup.exe")
    Copy-Item packaging/windows-beta-info.txt dist/windows/README-Beta.txt
    Get-ChildItem dist/windows/*-setup.exe | ForEach-Object {
        $Hash = (Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
        "$Hash  $($_.Name)" | Set-Content -Encoding ascii "$($_.FullName).sha256"
    }
} finally {
    Pop-Location
}
