# Windows-Installer (Beta)

Die Windows-Beta ist ein separater Desktop-Build für Windows 10/11 (x64).
Sie enthält Python, Pango/WeasyPrint und die XML-Prüfung mit SaxonC.
Auf dem Zielrechner werden weder Python noch MSYS2 benötigt.
Es ist eine x64-App, kein nativer ARM64-Build. Windows 11 auf ARM wird zusätzlich
über dessen x64-Emulation geprüft. 32-Bit-Windows wird nicht unterstützt.

## Download und Installation

**[Windows-Beta 1.5.0 herunterladen (EXE)](https://github.com/timhoefer/eRechnung/releases/download/v1.5.0/eRechnung-1.5.0-windows-x64-beta.1-setup.exe)**

Der gemeinsame [Release 1.5.0](https://github.com/timhoefer/eRechnung/releases/tag/v1.5.0)
enthält neben den stabilen macOS-Downloads den **Windows-Beta-Installer**,
seine SHA-256-Prüfsumme und die Beta-Hinweise.
Für den Download ist keine GitHub-Anmeldung erforderlich. Der Funktionsstand entspricht
der App-Version 1.5.0; der Windows-Installer ist weiterhin eine Beta.

1. `eRechnung-1.5.0-windows-x64-beta.1-setup.exe` herunterladen und öffnen.
2. Setup installiert für das aktuelle Benutzerkonto; Administratorrechte sind nicht erforderlich.
3. „eRechnung Beta“ über das Startmenü starten und einen Datenordner wählen.

Fehlt Microsoft WebView2, installiert Setup die Evergreen Runtime von Microsoft.
Nur dafür ist beim Installieren eine Internetverbindung nötig. Ist sie bereits vorhanden,
ist keine zusätzliche Runtime-Installation erforderlich. Der verwendete Microsoft-Bootstrapper
wird beim Build auf eine gültige Microsoft-Signatur geprüft.

**Der eRechnung-Installer ist noch nicht signiert.** Windows kann deshalb eine Sicherheitswarnung anzeigen.
Die Beta bitte zuerst mit Beispieldaten ausprobieren; vorhandene Daten vor der Nutzung sichern.

Zusätzliche Entwicklungsbuilds gibt es im
[Workflow „Windows Beta“](https://github.com/timhoefer/eRechnung/actions/workflows/windows-beta.yml).
In einem erfolgreichen Lauf das Artefakt **eRechnung-Windows-x64-Beta** herunterladen
und entpacken (GitHub-Anmeldung erforderlich). Diese CI-Artefakte bleiben 30 Tage verfügbar.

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
```

Ergebnis: `dist/windows/`. `requirements.lock` beschreibt bisher die macOS-Umgebung
und wird für Windows nicht verwendet. Die gebauten Pakete enthalten eine Liste der
Python-Versionen und den Quell-Commit; native Lizenztexte liegen in `_internal/licenses/native`.
Die MSYS2-Pakete stammen aus dem aktuellen signierten Paketarchiv, der Build ist daher
nicht bitweise reproduzierbar.

## Automatische Prüfung

Jeder Pull Request und Push auf `main` baut den Windows-Installer und führt die
Python-Tests inklusive echter PDF-/XML-Roundtrips aus. Anschließend wird die
installierte App auf Windows Server 2022/2025 und Windows 11 ARM geprüft,
einschließlich Oberfläche, Upgrade, Neustart und Deinstallation.

Die aufwendige Neuinstallation von Windows 10 und 11 in eigenen VMs kommt hinzu,
wenn sich Installation, Desktop-Integration, Windows-Testwerkzeuge, Abhängigkeiten,
App-Version oder CI-Workflows ändern. Normale Änderungen an Rechnungslogik,
Formular oder Dokumentation benötigen diese beiden VM-Jobs nicht. Maßgeblich ist
der gesamte PR beziehungsweise Push, einschließlich gelöschter oder verschobener
Dateien. Kann der Umfang nicht zuverlässig bestimmt werden, läuft die volle Prüfung.

| System | Umgebung | Wann |
| --- | --- | --- |
| Windows 10 Enterprise 22H2, x64 | Frisch installierte VM auf einem GitHub-Linux-Runner mit KVM | Vollständige Prüfung |
| Windows 11 Enterprise 25H2, x64 | Frisch installierte VM auf einem GitHub-Linux-Runner mit KVM | Vollständige Prüfung |
| Windows 11, ARM64 | GitHub-Runner `windows-11-arm`, App in x64-Emulation | Jeder Lauf |
| Windows Server 2022 und 2025, x64 | GitHub-Runner | Jeder Lauf |

**Vor einem Windows-Release:** Unter **Actions → Windows Beta → Run workflow** den
gewünschten Quellstand wählen und **Run complete Windows 10/11 VM validation**
aktiviert lassen (Standard). Erst nach Erfolg aller Prüfungen genau den getesteten
Installer veröffentlichen. Pushes von Release-Tags (`v*`, einschließlich `v1.5.0`) lösen
zusätzlich immer die vollständige Prüfung aus. Ein manueller Lauf ohne diese
Option ist ein schneller Entwicklungstest und keine vollständige Release-Prüfung.
Auch für einen gemeinsamen Release sind erfolgreiche Windows-10/11-Jobs Pflicht;
übersprungene Jobs reichen dafür nicht aus. Die macOS-Prüfung **Release verification**
ersetzt diese Windows-Prüfung nicht. Der ältere Veröffentlichungsablauf
`publish-windows-1.3.2-beta.yml` ist auf die separate Beta 1.3.2 festgelegt und darf
nicht für 1.5.0 verwendet werden.

Der gemeinsame Abschluss **Windows checks** prüft alle für den jeweiligen Lauf
verlangten Ergebnisse. Fehlgeschlagene, abgebrochene oder unerwartet übersprungene
Tests werden dadurch nicht als Erfolg gewertet. Für Branch-Regeln kann dieser
stabile Check als Pflichtprüfung verwendet werden.

Die Client-VMs verwenden offizielle Microsoft-Evaluierungsabbilder mit festen
SHA-256-Prüfsummen und eine per Digest fixierte [Dockur/QEMU-Umgebung](https://github.com/dockur/windows).
Es werden keine VM-Ports öffentlich freigegeben, keine Aktivierungsschlüssel verwendet
und keine Windows-Abbilder als Artefakt veröffentlicht. Jede VM wird nach dem Test verworfen.
Die ISO-Versionen stehen in `scripts/check_windows_vm.sh`; diese Tests decken nicht
automatisch alle Windows-Editionen und Update-Stände ab.

Für Upgrades verwendet der Workflow die vorherige Beta **1.3.0-beta.1** aus dem
festen Commit `a2b6a69612960564f3b270eead88501dca706a9a`. Deren fertiger Installer
wird zwischengespeichert und bei unverändertem Quellstand und Build-Umgebung
wiederverwendet. Der Schlüssel berücksichtigt Python, installierte Python- und
native Pakete sowie Inno Setup; ein fehlender oder veralteter Cache führt zum
Neubau. Vor jeder Verwendung werden Quellstand und Installer-Prüfsumme kontrolliert.
Der aktuelle App-Installer und die separaten UI-Testwerkzeuge werden weiterhin
bei jedem Lauf neu gebaut. Der erste Lauf und Änderungen an der Prüfinfrastruktur
benötigen deshalb weiterhin die volle Zeit.
Diese Testartefakte sind nicht Teil des Installers. Die alte Beta dient nur zum
Anlegen echter Upgrade-Daten. Ihr bekannter SaxonC-Absturz beim Beenden (Exit 99)
wird protokolliert; beim aktuellen Build sind ein sauberer Exit sowie die native
Ordnerwahl und Dateiauswahl im Explorer Pflicht. Ein separater Regressionstest
prüft die Validator-Bereinigung nach Verwendung in einem Request-Thread.
Die Tests prüfen:

- Kunden neu anlegen ohne vorzeitiges Speichern, Speichern nur bei Änderungen,
  benannte Löschbestätigung und Abbruch, Auswahl nach DE/EN-Wechsel sowie die
  Plus-Icons für neue Kunden und Positionen in der installierten WebView2-Oberfläche.
- Sofortiges Öffnen der Einstellungen bei noch ausstehender Antwort sowie
  Schließen während des Ladens und erneutes Öffnen.
- Installation in einen Pfad mit Leerzeichen/Umlaut; PDF-Text und XSD/Schematron
  für Deutsch und Englisch und beide Rechnungsprofile.
- In beiden Client-VMs: ein echtes Standardkonto ohne Administratorgruppenmitgliedschaft.
  Windows 11 prüft die Installation mit seiner eingebauten WebView2 Runtime.
  Windows 10 prüft zusätzlich absichtlich fehlendes WebView2, fehlgeschlagene Installation
  bei gesperrtem HTTP(S) mit Handlungshinweis sowie erneute Installation nach
  Wiederherstellung des Netzes.
- Die reale WebView2-Oberfläche über Playwright/CDP und native Windows-Dialoge über
  Windows UI Automation: Ordnerwahl abbrechen/auswählen, Stammdaten und fiktiven Kunden speichern,
  ZUGFeRD und XRechnung erzeugen und die ausgewählte Datei im Explorer überprüfen.
- Upgrade vom vorherigen zum aktuellen Installer mit verschiedenen Versionsnummern.
  Bereits vorhandene Konfiguration, Kunden, Rechnungen und Nummernstände werden vor
  dem Start byteweise verglichen. Anschließend prüft die UI den gespeicherten Stand,
  erzeugt die nächste Rechnung und kontrolliert die Nummernfolge nach einem Neustart.
- Deinstallation mit bytegenauem Erhalt sämtlicher gespeicherter Testdaten.

Die UI-Prüfung startet die installierte App mit einem frischen, temporären
`LOCALAPPDATA`-Profil und eigenen fiktiven Daten. Dadurch kann sie das normale
Onboarding und die Persistenz über mehrere Starts prüfen. Die Werkzeuge verweigern
Profile ohne Testmarkierung. Manuelle Tests verwenden weiterhin `ERECHNUNG_TEST_MODE=1`.
`--selftest` und `--gui-selftest` verwenden immer frische temporäre Daten.
Auf den erhöht gestarteten GitHub-Runnern setzt das Testwerkzeug vorübergehend die
WebView2-Debugging-Policy ausschließlich für `eRechnung.exe` und stellt den vorherigen
Wert anschließend wieder her. WebView2 ignoriert dort seit Runtime 150 die
Debugging-Umgebungsvariable. Die Standardkonten in den Client-VMs benötigen diese
Policy nicht; im ausgelieferten Installer wird sie nicht gesetzt.

**Die VM-Vorbereitung ist ausschließlich für die wegwerfbaren CI-VMs bestimmt:**
Sie legt ein Standardkonto an und unterdrückt dessen erstmaligen Windows-Datenschutzdialog;
unter Windows 10 isoliert sie außerdem eine vorhandene
WebView2-Installation und sperrt kurzzeitig ausgehendes HTTP(S). Nicht auf einem Arbeitsrechner ausführen.
Python/MSYS2 werden auf den Zielsystemen nicht separat installiert.

Die Logs enthalten den tatsächlichen Windows-Produktnamen, Build, Prozessorarchitektur
und die SHA-256-Prüfsumme des getesteten Installers. Ein Server-System darf den
Windows-10/11-Client-Test nicht bestehen. Erfolgreiche Tests sind an den grünen Jobs
im jeweiligen [Workflow-Lauf](https://github.com/timhoefer/eRechnung/actions/workflows/windows-beta.yml)
erkennbar; die Logs werden 30 Tage als Artefakte aufbewahrt.

Die automatischen Tests ersetzen keine vollständige Prüfung der Bedienung, etwa
Drucker oder unterschiedliche Bildschirm-Skalierungen. Vor einer
stabilen Windows-Version bleibt außerdem die Signierung des Installers erforderlich.
