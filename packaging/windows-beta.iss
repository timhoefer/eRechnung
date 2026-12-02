#ifndef AppVersion
  #error AppVersion must be supplied by build_windows.ps1
#endif
#ifndef RepoDir
  #error RepoDir must be supplied by build_windows.ps1
#endif

[Setup]
AppId={{92F74B3F-F581-4457-8F4D-19824E37BB2F}
AppName=eRechnung Beta
AppVersion={#AppVersion}-beta.1
AppPublisher=Tim Höfer
AppPublisherURL=https://github.com/timhoefer/eRechnung
DefaultDirName={localappdata}\Programs\eRechnung Beta
DefaultGroupName=eRechnung Beta
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
DisableProgramGroupPage=yes
UninstallDisplayIcon={app}\eRechnung.exe
SetupIconFile={#RepoDir}\build\windows\icon.ico
OutputDir={#RepoDir}\dist\windows
OutputBaseFilename=eRechnung-{#AppVersion}-windows-x64-beta.1-setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
LicenseFile={#RepoDir}\LICENSE
InfoBeforeFile={#RepoDir}\packaging\windows-beta-info.txt
CloseApplications=yes
SetupLogging=yes

[Languages]
Name: "german"; MessagesFile: "compiler:Languages\German.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Files]
Source: "{#RepoDir}\dist\eRechnung-Beta\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#RepoDir}\build\windows\MicrosoftEdgeWebview2Setup.exe"; Flags: dontcopy

[Icons]
Name: "{group}\eRechnung Beta"; Filename: "{app}\eRechnung.exe"

[Run]
Filename: "{app}\eRechnung.exe"; Description: "eRechnung Beta"; Flags: nowait postinstall skipifsilent

[Code]
function HasWebView2: Boolean;
var
  Version: String;
  Key: String;
begin
  Key := 'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';
  Result := (RegQueryStringValue(HKLM32, Key, 'pv', Version) and
             (Version <> '') and (Version <> '0.0.0.0')) or
            (RegQueryStringValue(HKCU, Key, 'pv', Version) and
             (Version <> '') and (Version <> '0.0.0.0'));
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ExitCode: Integer;
begin
  Result := '';
  if HasWebView2 then
  begin
    Log('WebView2 already installed; skipping bootstrapper.');
    exit;
  end;
  Log('WebView2 missing; starting Microsoft bootstrapper.');
  ExtractTemporaryFile('MicrosoftEdgeWebview2Setup.exe');
  if not Exec(ExpandConstant('{tmp}\MicrosoftEdgeWebview2Setup.exe'),
              '/silent /install', '', SW_HIDE, ewWaitUntilTerminated, ExitCode) or
     not HasWebView2 then
  begin
    if ActiveLanguage = 'german' then
      Result := 'Microsoft WebView2 konnte nicht installiert werden. Bitte die Internetverbindung prüfen oder die WebView2 Evergreen Runtime von Microsoft installieren und Setup erneut starten.'
    else
      Result := 'Microsoft WebView2 could not be installed. Check your internet connection or install the WebView2 Evergreen Runtime from Microsoft, then run Setup again.';
    Log(Result);
  end;
  if Result = '' then Log('WebView2 installation verified.');
end;
