# Windows-Installer (Beta)

Die Windows-Beta ist ein separater Desktop-Build für Windows 10/11 (x64).
Sie enthält Python, Pango/WeasyPrint und die XML-Prüfung mit SaxonC.
Auf dem Zielrechner werden weder Python noch MSYS2 benötigt.
Es ist eine x64-App, kein nativer ARM64-Build. Windows 11 auf ARM wird zusätzlich
über dessen x64-Emulation geprüft. 32-Bit-Windows wird nicht unterstützt.

## Download und Installation

**[Windows-Beta 1.6.3 herunterladen (EXE)](https://github.com/timhoefer/eRechnung/releases/download/v1.6.3/eRechnung-1.6.3-windows-x64-beta.1-setup.exe)**

Der gemeinsame [Release 1.6.3](https://github.com/timhoefer/eRechnung/releases/tag/v1.6.3)
enthält neben den stabilen macOS-Downloads den **Windows-Beta-Installer**,
seine SHA-256-Prüfsumme und die Beta-Hinweise.
Für den Download ist keine GitHub-Anmeldung erforderlich. Der Funktionsstand entspricht
der App-Version 1.6.3. Der Windows-Installer ist weiterhin eine Beta.

1. `eRechnung-1.6.3-windows-x64-beta.1-setup.exe` herunterladen und öffnen.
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
wenn sich Installation, Desktop-Integration, Datenordnerverwaltung, Windows-Testwerkzeuge,
Abhängigkeiten, App-Version oder CI-Workflows ändern. Normale Änderungen an Rechnungslogik,
Formular oder Dokumentation benötigen diese beiden VM-Jobs nicht. Maßgeblich ist
der gesamte PR beziehungsweise Push, einschließlich gelöschter oder verschobener
Dateien. Kann der Umfang nicht zuverlässig bestimmt werden, läuft die volle Prüfung.

| System | Umgebung | Wann |
| --- | --- | --- |
| Windows 10 Enterprise 22H2, x64 | Frisch installierte VM auf einem GitHub-Linux-Runner mit KVM | Vollständige Prüfung |
| Windows 11 Enterprise 25H2, x64 | Frisch installierte VM auf einem GitHub-Linux-Runner mit KVM | Vollständige Prüfung |
| Windows 11, ARM64 | GitHub-Runner `windows-11-arm`, App in x64-Emulation | Jeder Lauf |
| Windows Server 2022 und 2025, x64 | GitHub-Runner | Jeder Lauf |

Vor einem Release unter **Actions → Windows Beta → Run workflow** den endgültigen
Release-Commit wählen und **Run complete Windows 10/11 VM validation** aktiviert
lassen. Auch Pushes von Release-Tags (`v*`) lösen die vollständige Prüfung aus.
Für den Release müssen der Build und alle fünf Installationstests erfolgreich
sein. Ein manueller Lauf ohne die beiden Client-VMs reicht dafür nicht aus.

Den geprüften Installer, seine SHA-256-Datei und `README-Beta.txt` aus demselben
Lauf zum gemeinsamen Release-Entwurf hinzufügen. Bei **Release verification**
die Lauf-ID als `windows_run_id` angeben. Der Ablauf prüft den Quellstand und die
Testergebnisse und vergleicht alle drei Windows-Dateien mit dem Entwurf.
Der ältere Ablauf `publish-windows-1.3.2-beta.yml` gilt ausschließlich für die
separate Beta 1.3.2.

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

Ab **1.7.0-rc.1** testet der Workflow den Wechsel von **1.6.3-beta.1** aus dem
festen Commit `2b49d21a12417d67f54d5cde8cc1b184938373fe`. Solange der
Entwicklungsstand noch die Versionsnummer 1.6.3 trägt, startet der Test mit
**1.3.0-beta.1** aus `a2b6a69612960564f3b270eead88501dca706a9a`.
Bei unverändertem Quellstand und gleicher Build-Umgebung verwendet der Workflow
den zwischengespeicherten Installer der Ausgangsversion. Der Schlüssel erfasst
Python, installierte Python- und native Pakete sowie Inno Setup. Fehlende oder
veraltete Pakete werden neu gebaut. Vor jeder Verwendung werden Quellstand und
Installer-Prüfsumme kontrolliert.
Der aktuelle App-Installer und die separaten UI-Testwerkzeuge werden weiterhin
bei jedem Lauf neu gebaut. Der erste Lauf und Änderungen an der Prüfinfrastruktur
benötigen deshalb weiterhin die volle Zeit.
Diese Testartefakte sind nicht Teil des Installers. Die Ausgangsversion legt
Testdaten über die App an. Nur bei 1.3.0 wird der bekannte SaxonC-Absturz beim
Beenden (Exit 99) toleriert und protokolliert. Beim aktuellen Build sind ein sauberer Exit sowie die native
Ordnerwahl und Dateiauswahl im Explorer Pflicht. Ein separater Regressionstest
prüft die Validator-Bereinigung nach Verwendung in einem Request-Thread.
Zu den Tests gehören folgende Abläufe.

- Beim ersten Start nach dem Wechsel gleicht der Test die ZIP-Sicherung im lokalen
  Ordner `Backups` mit den Prüfsummen aus der alten Version ab. Archivkennung,
  Versionsnummer und Dateiinhalte müssen stimmen. Die Sicherung muss nach
  Neustart und Deinstallation unverändert erhalten bleiben.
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
