# Windows-Installer (Beta)

Die Windows-Beta ist ein separater Desktop-Build für Windows 10/11 (x64).
Sie enthält Python, Pango/WeasyPrint und die XML-Prüfung mit SaxonC.
Auf dem Zielrechner werden weder Python noch MSYS2 benötigt.
ARM64 und 32-Bit-Windows gehören noch nicht zum getesteten Umfang.

## Download und Installation

Im [Workflow „Windows Beta“](https://github.com/timhoefer/eRechnung/actions/workflows/windows-beta.yml)
einen erfolgreichen Lauf öffnen und das Artefakt **eRechnung-Windows-x64-Beta** herunterladen
(GitHub-Anmeldung erforderlich). Es enthält den Setup-Installer, eine SHA-256-Prüfsumme
und die Beta-Hinweise. Die Artefakte bleiben 30 Tage verfügbar.
Es wird noch kein stabiler Release veröffentlicht.

1. Artefakt entpacken und `eRechnung-…-windows-x64-beta.1-setup.exe` öffnen.
2. Setup installiert für das aktuelle Benutzerkonto; Administratorrechte sind nicht erforderlich.
3. „eRechnung Beta“ über das Startmenü starten und einen Datenordner wählen.

Fehlt Microsoft WebView2, installiert Setup die Evergreen Runtime von Microsoft.
Nur dafür ist beim Installieren eine Internetverbindung nötig. Ist sie bereits vorhanden,
ist keine zusätzliche Runtime-Installation erforderlich. Der verwendete Microsoft-Bootstrapper
wird beim Build auf eine gültige Microsoft-Signatur geprüft.

**Der eRechnung-Installer ist noch nicht signiert.** Windows kann deshalb eine Sicherheitswarnung anzeigen.
Die Beta bitte zuerst mit Beispieldaten ausprobieren; vorhandene Daten vor der Nutzung sichern.

## Daten und Deinstallation

- Programm: `%LOCALAPPDATA%\Programs\eRechnung Beta`
- Konfiguration und Standarddaten: `%LOCALAPPDATA%\eRechnung Beta`
- Ein eigener Datenordner lässt sich wie auf dem Mac auswählen.
- „Im Explorer zeigen“ öffnet archivierte Rechnungen und CSV-Exporte im Dateimanager.
- Eine erneute Installation aktualisiert dieselbe Beta-Installation.
- Die Deinstallation entfernt weder Rechnungsdaten noch die gemeinsam verwendete WebView2 Runtime.

## Selbst bauen

Auf Windows mit Python 3.12 x64, [MSYS2](https://www.msys2.org/) und
[Inno Setup 6](https://jrsoftware.org/isinfo.php):

```sh
# In der MSYS2-UCRT64-Shell
pacman -S --needed mingw-w64-ucrt-x86_64-pango
```

```powershell
# PowerShell im Repository, mit aktivierter virtueller Python-Umgebung
python -m pip install -r requirements.txt -r requirements-build-windows.txt
./scripts/build_windows.ps1 -NativeRoot C:\msys64\ucrt64
./scripts/check_windows_installer.ps1 -Installer (Get-ChildItem dist/windows/*-setup.exe).FullName
```

Ergebnis: `dist/windows/`. `requirements.lock` beschreibt bisher die macOS-Umgebung
und wird für Windows nicht verwendet. Die gebauten Pakete enthalten eine Liste der
Python-Versionen und den Quell-Commit; native Lizenztexte liegen in `_internal/licenses/native`.
Die MSYS2-Pakete stammen aus dem aktuellen signierten Paketarchiv, der Build ist daher
nicht bitweise reproduzierbar.

## Automatische Prüfung

Der Workflow führt die Python-Tests inklusive PDF-/XML-Roundtrips auf Windows aus.
Frische Runner auf Windows Server 2022 und 2025 ohne die MSYS2-Build-Installation prüfen den fertigen Installer:
Installation in einen Pfad mit Leerzeichen/Umlaut, PDF-Text und XSD/Schematron für Deutsch
und Englisch, Start der echten WebView2-Oberfläche, erneute Installation und Deinstallation
mit Erhalt einer Testdatei im Datenordner. `--selftest` und `--gui-selftest` verwenden immer
frische temporäre Daten statt vorhandener Rechnungen.

Vor einer stabilen Windows-Version bleiben manuelle Tests auf echten Windows-10/11-Rechnern
und die Signierung des Installers erforderlich. Die Runtime-Nachinstallation bei fehlendem
WebView2 sollte dabei auch auf einem entsprechend vorbereiteten Rechner geprüft werden.
