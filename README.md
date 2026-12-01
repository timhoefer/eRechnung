# eRechnung

**Deutsch** · [English](README.en.md)

E-Rechnungen erstellen – kostenlos, Open Source und lokal auf deinem Rechner.
eRechnung exportiert **ZUGFeRD / Factur-X** als lesbares PDF mit eingebetteten
XML-Daten und **XRechnung 3.0** als XML mit zusätzlichem PDF als Sichtexemplar.
Du brauchst weder ein Konto noch ein Cloud-Abo.

**Website:** [Deutsch](https://timhoefer.github.io/eRechnung/) · [English](https://timhoefer.github.io/eRechnung/en/)

[Download und Installation](#download-und-installation) · [Funktionen](#funktionen) · [Dokumentation](#dokumentation) · [Lizenz](#lizenz-und-projektstatus)

## Download und Installation

| Dein Weg | Verfügbarkeit |
| --- | --- |
| [Fertige macOS-App installieren](#macos-download) | Signiertes und notarisiertes DMG für Apple Silicon |
| [Windows-Installer](#windows-download) | Noch kein Release; Beta in PR #29 |
| [macOS-App selbst bauen](#macos-selbst-bauen) | Auf einem Mac mit Apple Silicon |
| [Windows-App selbst bauen](#windows-selbst-bauen) | Experimentell, aus dem separaten Beta-Branch |
| [Lokale Web-App starten](#lokale-web-app) | macOS, einschließlich Intel-Macs, und Linux |

<a id="download-macos"></a>
<a id="macos-download"></a>

### 1a. macOS: fertige App herunterladen und installieren

**[eRechnung für Mac herunterladen (DMG)](https://github.com/timhoefer/eRechnung/releases/latest/download/eRechnung.dmg)**

Für **Macs mit Apple Silicon**. Die App und das DMG sind mit einer Developer ID
signiert und von Apple notarisiert. Python, Pango und die XML-Prüfung sind enthalten;
du musst keine Entwicklungswerkzeuge installieren.

1. `eRechnung.dmg` herunterladen und öffnen.
2. eRechnung auf den **Programme-Ordner** im Fenster ziehen.
3. Das Image auswerfen und eRechnung aus **Programme** starten.

Alternativ: [App als ZIP](https://github.com/timhoefer/eRechnung/releases/latest/download/eRechnung.app.zip)
herunterladen, entpacken und in den Programme-Ordner ziehen.
Bis einschließlich **v1.2.1** gibt es nur das ZIP; seit **v1.3.0** zusätzlich das DMG.
[Alle Releases und Versionshinweise](https://github.com/timhoefer/eRechnung/releases).

<a id="windows-download"></a>

### 1b. Windows: Installer noch nicht veröffentlicht

Ein Windows-Installer für Windows 10 und 11 (x64) wird in
[PR #29](https://github.com/timhoefer/eRechnung/pull/29) als Beta entwickelt.
**Es gibt noch keinen veröffentlichten Windows-Download unter Releases.**
Der Beta-Installer ist noch nicht signiert. Informationen zu vorläufigen Test-Builds
stehen in der [Beta-Anleitung](https://github.com/timhoefer/eRechnung/blob/feat/windows-installer-beta/docs/windows-beta.md).

<a id="voraussetzungen"></a>
<a id="start"></a>
<a id="quellcode"></a>

### 2. Selbst aus dem Quellcode bauen oder starten

Die folgenden Anleitungen enthalten jeweils Voraussetzungen, Einrichtung und Start.
Für die fertige macOS-App oben sind diese Schritte **nicht nötig**.
Ein fertiger Linux-Installer und ein nativer Intel-Mac-Build werden derzeit nicht angeboten;
auf diesen Systemen kannst du die lokale Web-App verwenden.

<a id="als-macos-app-bauen-optional"></a>
<a id="macos-selbst-bauen"></a>

<details>
<summary><strong>macOS-App selbst bauen (Apple Silicon)</strong></summary>

**Voraussetzungen:** Mac mit Apple Silicon, Git, Python 3.12 und
[Homebrew](https://brew.sh/). Der Build läuft auf macOS.
Die folgenden Befehle installieren Pango sowie die Python- und Build-Abhängigkeiten:

```bash
brew install python@3.12 pango git
git clone https://github.com/timhoefer/eRechnung.git
cd eRechnung
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt -r requirements-build.txt pypdf==6.12.2
./build_macos.sh
```

**Ergebnis:** `dist/eRechnung.dmg` und `dist/eRechnung.app.zip`.
Das DMG öffnen, eRechnung nach Programme ziehen und dort starten.
Der Build prüft App, ZIP und DMG automatisch; die App enthält ihre Laufzeitabhängigkeiten.

Ohne eigene Apple-Signierung ist der Build nicht Developer-ID-signiert oder notarisiert.
Für die Weitergabe eines signierten Builds unterstützt das Skript `SIGN_IDENTITY`
und `NOTARY_PROFILE`; dafür ist das Apple Developer Program erforderlich.
[Details zur Signierung und Release-Prüfung](docs/development.de.md#macos-build-und-signierung).

</details>

<a id="windows-selbst-bauen"></a>

<details>
<summary><strong>Windows-App selbst bauen (experimentelle Beta)</strong></summary>

Die Windows-Build-Dateien liegen noch **nicht auf `main`**, sondern im Branch von
[PR #29](https://github.com/timhoefer/eRechnung/pull/29).

**Voraussetzungen:** Windows 10/11 x64, Git, Python 3.12 x64,
[MSYS2](https://www.msys2.org/) und [Inno Setup 6](https://jrsoftware.org/isinfo.php).
Die Anleitung verwendet die Standardpfade `C:\msys64\ucrt64` und
`C:\Program Files (x86)\Inno Setup 6`.

Zuerst in der **MSYS2-UCRT64-Shell** Pango installieren:

```sh
pacman -S --needed mingw-w64-ucrt-x86_64-pango
```

Danach in **PowerShell** einen eigenen Checkout und die Build-Umgebung anlegen:

```powershell
git clone --branch feat/windows-installer-beta https://github.com/timhoefer/eRechnung.git eRechnung-windows-beta
cd eRechnung-windows-beta
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-build-windows.txt
$env:PATH = "$PWD\.venv\Scripts;$env:PATH"
.\scripts\build_windows.ps1 -NativeRoot C:\msys64\ucrt64
```

**Ergebnis:** ein `*-setup.exe` unter `dist/windows/`.
Den Installer öffnen und anschließend **eRechnung Beta** aus dem Startmenü starten.
Der Installer ist noch **unsigniert**. Fehlt WebView2, lädt Setup die Microsoft-Runtime
nach; dafür ist eine Internetverbindung erforderlich. Auf dem Zielrechner werden
weder Python noch MSYS2 benötigt.

[Beta-Details und automatisierte Windows-Tests](https://github.com/timhoefer/eRechnung/blob/feat/windows-installer-beta/docs/windows-beta.md).

</details>

<a id="lokale-web-app"></a>

<details>
<summary><strong>Lokale Web-App starten (macOS und Linux)</strong></summary>

**Voraussetzungen:** Git, Python 3.12 mit `venv` und Pango für die PDF-Erzeugung.
Du brauchst keinen eigenen Webserver. Die App läuft auf deinem Rechner und wird im
Browser bedient.

Auf **macOS**, auch mit Intel-Prozessor, mit [Homebrew](https://brew.sh/):

```bash
brew install python@3.12 pango git
```

Auf **Ubuntu 24.04**:

```bash
sudo apt-get update
sudo apt-get install -y git python3.12 python3.12-venv libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0
```

Für andere Linux-Distributionen Python 3.12 und die passenden
[nativen WeasyPrint-Abhängigkeiten](https://doc.courtbouillon.org/weasyprint/stable/first_steps.html#installation)
installieren.

Anschließend auf beiden Systemen:

```bash
git clone https://github.com/timhoefer/eRechnung.git
cd eRechnung
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
./run.sh
```

**Im Browser öffnen:** <http://127.0.0.1:5000>.
Für spätere Starts genügt `./run.sh` im Projektordner; mit `Ctrl+C` im Terminal
beendest du die App. Nach einem Quellcode-Update die Abhängigkeiten erneut mit
`.venv/bin/python -m pip install -r requirements.txt` installieren.

</details>

### Beim ersten Start

Die **Stammdaten des Absenders** ausfüllen und speichern. Die App speichert sie
lokal in `seller.json` und verwendet sie für weitere Rechnungen wieder.
Oberfläche und Rechnungssprache sind unabhängig auf Deutsch oder Englisch einstellbar.

## Funktionen

- **ZUGFeRD / Factur-X und XRechnung 3.0** mit direkter PDF-Vorschau erstellen.
- **Deutsche und englische Rechnungen** ausstellen.
- **Kunden, Stammdaten und Rechnungspositionen** speichern und wiederverwenden.
- **Mehrere Aussteller** mit eigenen Logos, Rechnungsnummern und Archiven verwalten.
- **XML technisch prüfen**: XSD und Schematron vor der Ablage, erneute Prüfung im Archiv.
- **Rechnungen im Archiv filtern und sortieren**, ausgewählte Buchungsdaten als CSV exportieren.

## Dokumentation

- [Bedienungsanleitung](docs/user-guide.de.md): Rechnungsformate, Aussteller, Bestätigungen, Archiv, CSV und steuerliche Einstellungen.
- [Entwicklung und Releases](docs/development.de.md): sicherer Testmodus, automatisierte Prüfungen, macOS-Signierung und Veröffentlichung.
- [Mehrgeräte-Prüfung](docs/multi-device-validation.md): Grenzen beim Arbeiten mit synchronisierten Daten auf mehreren Macs.
- [Änderungsprotokoll](CHANGELOG.md) und [Drittanbieter-Lizenzen](THIRD_PARTY_NOTICES.md).

## Lizenz und Projektstatus

**Apache License 2.0** – siehe [LICENSE](LICENSE). Mitgelieferte Komponenten haben
teilweise eigene Lizenzen; siehe [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

Persönliches Projekt, bereitgestellt **„wie besehen“**, ohne Zusage aktiver Wartung
oder Support. Forks sind willkommen. Es besteht keine Gewähr für Richtigkeit,
Vollständigkeit oder rechtliche bzw. steuerliche Konformität der erzeugten Rechnungen.
Bitte jede Rechnung selbst prüfen und die steuerliche Behandlung bei Bedarf mit
deiner Steuerberatung klären.

Die App ist ein Rechnungs-Generator, **kein revisionssicheres Archiv**.
Hinweise zur Aufbewahrung stehen in der [Bedienungsanleitung](docs/user-guide.de.md#hinweise).
