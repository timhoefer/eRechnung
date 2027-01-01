# eRechnung

**Deutsch** · [English](README.en.md)

E-Rechnungen erstellen – kostenlos, Open Source und lokal auf deinem Rechner.
eRechnung exportiert **ZUGFeRD / Factur-X** als lesbares PDF mit eingebetteten
XML-Daten und **XRechnung 3.0** als XML mit zusätzlichem PDF als Sichtexemplar.
Du brauchst weder ein Konto noch ein Cloud-Abo.

**Website:** [Deutsch](https://timhoefer.github.io/eRechnung/) · [English](https://timhoefer.github.io/eRechnung/en/)

[Download und Installation](#download-und-installation) · [Funktionen](#funktionen) · [FAQ](#häufige-fragen) · [Dokumentation](#dokumentation) · [Lizenz](#lizenz-und-projektstatus)

## Download und Installation

**Update von 1.7.0 oder älter** · Schließe die App und sichere den gesamten
Datenordner auf einem zweiten Laufwerk. Beim ersten Start prüft eRechnung,
ob eine neue [lokale Sicherung](docs/user-guide.de.md#sicherungen-beim-update) nötig ist.

| Dein Weg | Verfügbarkeit |
| --- | --- |
| [Fertige macOS-App installieren](#macos-download) | Signiertes und notarisiertes DMG für Apple Silicon |
| [Windows-Installer](#windows-download) | Beta 1.7.2 für Windows 10/11 x64 (unsigniert) |
| [macOS-App selbst bauen](#macos-selbst-bauen) | Auf einem Mac mit Apple Silicon |
| [Windows-App selbst bauen](#windows-selbst-bauen) | Experimentelle Beta aus dem Quellcode |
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

Ab **1.7.1** kannst du auf unterstützten Macs [automatische Downloads](docs/user-guide.de.md#updates)
einschalten. Sobald das Update geprüft ist, wählst du **Jetzt installieren** und
anschließend **Installation bestätigen**. Beende die App nach Aufforderung.
Von 1.7.0 oder älter wechselst du manuell.

Alternativ: [App als ZIP](https://github.com/timhoefer/eRechnung/releases/latest/download/eRechnung.app.zip)
herunterladen, entpacken und in den Programme-Ordner ziehen.
Bis einschließlich **v1.2.1** gibt es nur das ZIP; seit **v1.3.0** zusätzlich das DMG.
[Alle Releases und Versionshinweise](https://github.com/timhoefer/eRechnung/releases).

<a id="windows-download"></a>

### 1b. Windows: Beta herunterladen und installieren

**[eRechnung für Windows herunterladen (Beta 1.7.2, EXE)](https://github.com/timhoefer/eRechnung/releases/download/v1.7.2/eRechnung-1.7.2-windows-x64-beta.1-setup.exe)**

Im gemeinsamen Release **1.7.2** bleibt der Windows-Download ausdrücklich **Beta**.

Für **Windows 10 und 11 (x64)**. Windows 11 auf ARM wird über die x64-Emulation
unterstützt; es gibt noch keinen nativen ARM64-Build. Python, PDF-Erzeugung und
XML-Prüfung sind enthalten.

1. Die Setup-Datei herunterladen und öffnen. **Der Installer ist unsigniert**;
   Windows kann deshalb eine Sicherheitswarnung anzeigen.
2. Für dein Benutzerkonto installieren und **eRechnung Beta** aus dem Startmenü starten.
3. Einen Datenordner auswählen und die Beta zunächst mit Beispieldaten ausprobieren.
   Vorhandene Rechnungsdaten vor der Nutzung sichern.

Fehlt Microsoft WebView2, lädt Setup die Microsoft-Runtime nach; dafür ist eine
Internetverbindung erforderlich. Die Beta verwendet einen eigenen Standarddatenordner.
Ein Update ersetzt die vorhandene Beta-Installation; die Deinstallation erhält deine Daten.

[Release-Details und Prüfsumme](https://github.com/timhoefer/eRechnung/releases/tag/v1.7.2)
· [Beta-Anleitung und getestete Systeme](docs/windows-beta.md).

<a id="voraussetzungen"></a>
<a id="start"></a>
<a id="quellcode"></a>

### 2. Selbst aus dem Quellcode bauen oder starten

Die folgenden Anleitungen enthalten jeweils Voraussetzungen, Einrichtung und Start.
Für die fertige macOS-App und den Windows-Installer oben sind diese Schritte **nicht nötig**.
Ein fertiger Linux-Installer und ein nativer Intel-Mac-Build werden derzeit nicht angeboten;
auf diesen Systemen kannst du die lokale Web-App verwenden.

<a id="als-macos-app-bauen-optional"></a>
<a id="macos-selbst-bauen"></a>

<details>
<summary><strong>macOS-App selbst bauen (Apple Silicon)</strong></summary>

**Voraussetzungen:** Mac mit Apple Silicon und macOS 14 oder neuer, Git,
Python 3.12 und [Homebrew](https://brew.sh/).
Die macOS-Mindestversion gilt für den Build-Rechner: `dmgbuild` 2.x benötigt
macOS 14 oder neuer, um das DMG zu erstellen.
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

Die folgende Anleitung verwendet den Quellstand der veröffentlichten Windows-Beta.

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
git clone --branch v1.7.2 https://github.com/timhoefer/eRechnung.git eRechnung-windows-beta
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

[Beta-Details und automatisierte Windows-Tests](docs/windows-beta.md).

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

- **ZUGFeRD / Factur-X und XRechnung 3.0** auf Deutsch oder Englisch erstellen, mit direkter PDF-Vorschau.
- **Fortlaufende Rechnungsnummern** automatisch vorschlagen – getrennt je Aussteller und Kalenderjahr, bei Bedarf manuell anpassbar.
- **Kunden, Stammdaten und Rechnungspositionen** speichern und bestehende Rechnungen als Vorlage wiederverwenden.
- **Mehrere Aussteller** mit eigenen Logos, Gesellschaftsangaben, Bankverbindungen, Nummernfolgen und Archiven verwalten.
- **Stornos, Korrektur- und Voraus-/Anzahlungsrechnungen** erstellen.
- **Positions- und Gesamtrabatte** berücksichtigen und bereits geleistete Anzahlungen abziehen.
- **Steuerliche Einstellungen** für Inlandsrechnungen, Kleinunternehmer und Reverse Charge auswählen.
- **XML technisch prüfen**: XSD und Schematron vor der Ablage, erneute Prüfung im Archiv.
- **Rechnungen im Archiv filtern und sortieren**, ausgewählte Buchungsdaten als CSV exportieren.

## Häufige Fragen

<details>
<summary><strong>Wie funktionieren die fortlaufenden Rechnungsnummern?</strong></summary>

Die App schlägt die nächste Nummer im Format `JJJJ-NNN` vor, zum Beispiel
`2026-001`, `2026-002`. Sie berücksichtigt den gespeicherten Zähler und die höchste
archivierte Nummer des laufenden Kalenderjahres. Jeder Aussteller hat eine eigene
Nummernfolge; im neuen Jahr beginnt sie bei `001`, sofern noch keine Nummer vorliegt.
Der Zähler wird erst nach erfolgreicher Erstellung und Ablage fortgeschrieben.

Wenn du bereits Rechnungen außerhalb der App ausgestellt hast, trage die passende
nächste Nummer selbst ein. Eigene Nummernformate sind manuell möglich; automatisch
fortgeführt wird das Format `JJJJ-NNN`.

</details>

<details>
<summary><strong>Kann ich eine bestehende Rechnung als Vorlage verwenden?</strong></summary>

Ja. Im Archiv öffnest du das Menü **⋯ → als Vorlage**. Die App übernimmt die
gespeicherten Angaben in ein neues Rechnungsformular und schlägt eine neue Nummer
und das aktuelle Datum vor. Das Original bleibt unverändert. Dafür müssen die
Formulardaten zur Rechnung gespeichert sein; eine beliebige PDF-Datei allein reicht
nicht. [Mehr zu Ausstellern, Stornos und Korrekturen](docs/user-guide.de.md#mehrere-rechnungsaussteller).

</details>

<details>
<summary><strong>Was ist der Unterschied zwischen ZUGFeRD und XRechnung?</strong></summary>

**ZUGFeRD / Factur-X** verbindet ein lesbares PDF mit darin eingebetteten XML-Daten.
**XRechnung** ist eine eigenständige XML-Datei; das zusätzlich erzeugte PDF dient
nur als Sichtexemplar. Welches Format du versendest, hängt auch von den Vorgaben
deines Empfängers ab. [Details zu den Formaten](docs/user-guide.de.md#was-erzeugt-wird).

</details>

<details>
<summary><strong>Brauche ich ein Konto, ein Abo oder eine Internetverbindung?</strong></summary>

Nein. Zum Erstellen und technischen Prüfen von Rechnungen arbeitet die installierte
App lokal und offline, ohne Konto oder Abo. Internet wird für Downloads, die
Installation fehlender Abhängigkeiten und die Suche nach Updates benötigt.
Die [Prüfung beim Start](docs/user-guide.de.md#updates) fragt GitHub nur mit
deiner Zustimmung und höchstens einmal in 24 Stunden ab.

</details>

<details>
<summary><strong>Wo liegen meine Daten und wie sichere ich sie?</strong></summary>

Du wählst beim ersten Start einen Datenordner und kannst ihn später in den
Einstellungen ändern. Sichere regelmäßig den **gesamten Datenordner**, am besten bei
geschlossener App: Er enthält neben PDF und XML auch Kunden, Ausstellerprofile,
Nummernstände und gespeicherte Formulardaten. Eine Sicherung nur der PDFs reicht
nicht, um den vollständigen Arbeitsstand wiederherzustellen.

Bei einem Versionswechsel erstellt eRechnung eine geprüfte lokale ZIP-Kopie.
[So prüfst du den Ordner und öffnest bei Bedarf eine Sicherung](docs/user-guide.de.md#sicherungen-beim-update).

Ein synchronisierter Ordner macht die App nicht mehrbenutzerfähig. Gleichzeitiges
Schreiben auf mehreren Rechnern wird derzeit nicht unterstützt.

</details>

<details>
<summary><strong>Kann ich mehrere Umsatzsteuersätze auf einer Rechnung verwenden?</strong></summary>

Derzeit gilt **ein Steuersatz beziehungsweise eine steuerliche Behandlung pro
Rechnung**. Gemischte Steuersätze innerhalb einer Rechnung werden nicht unterstützt.
Die angebotenen Einstellungen stehen in der
[Bedienungsanleitung](docs/user-guide.de.md#steuerliche-behandlungen).

</details>

<details>
<summary><strong>Ersetzt eRechnung eine Buchhaltungssoftware oder ein revisionssicheres Archiv?</strong></summary>

Nein. Die App erstellt Rechnungen und bietet ein lokales Arbeitsarchiv sowie
CSV-Exporte. Die XML-Prüfung kontrolliert Struktur und Geschäftsregeln, nicht die
sachliche oder steuerliche Richtigkeit deiner Angaben. Für Buchhaltung und die
ordnungsgemäße Aufbewahrung deiner Belege brauchst du weiterhin eine passende
Lösung. [Hinweise zur Aufbewahrung](docs/user-guide.de.md#hinweise).

</details>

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

## Rechnungsdesign und Layoutvorlagen

**Anpassen** in der Kopfzeile der Live-Vorschau öffnet den Designer für den
aktuellen Aussteller. Vier mitgelieferte Vorlagen bilden den Ausgangspunkt:
**Original**, **Klar**, **Editorial** und **Kompakt**. Eigene Layoutvorlagen lassen
sich benennen, kopieren, mehreren Ausstellern zuordnen und nach Bestätigung löschen.
Die [Bedienungsanleitung](docs/user-guide.de.md#rechnungsdesign-und-logo) erklärt
Speichern, Vorlagenwechsel, Logo-Verwaltung und Vorschau Schritt für Schritt.

- **Allgemeine Einstellungen:** IBM Plex Sans oder Serif, Akzentfarbe und Abstände.
  Hier liegt auch der Logo-Upload für den gewählten Aussteller. Bestätigte Logoänderungen
  werden sofort gespeichert; Designänderungen erst mit **Speichern und verwenden**.
- **Kopfzeile:** Block rechts, zentriert, kompakte Zeile oder Logo links mit Stammdaten
  rechts. Bei **Logo links, Daten rechts** steht die Empfängeradresse direkt unter
  dem Logo. Fehlt ein Logo, zeigt der Designer einen Platzhalter. Wähle **Ohne Logo
  ausprobieren**, um die Ansicht für den Export zu sehen. Logos bleiben proportional.
  Lange kompakte Zeilen brechen bei 8 pt um. Bei **Verteilt** bleibt der Firmenname
  links, die übrigen Angaben stehen rechts.
- **Rechnungsdetails:** linksbündig, rechts angeordnet oder nebeneinander, mit
  Ausrichtung der Blöcke und Datumsspalte. Bei unterer Ausrichtung teilen sich die
  letzten Textzeilen eine Grundlinie.
- **Positionstabelle:** klassischer grauer Kopf, dezente Linien, helle Akzentfläche
  oder farbiger Kopf. Zeilenstreifen sind für jeden Kopf separat zuschaltbar.
- **Rechnungsbetrag:** helle Fläche, Linie oder Akzentfläche. Die Textfarbe auf
  Akzentflächen wird automatisch für guten Kontrast gewählt.
- **Rechnungsabschluss und Seitenfuß:** Grußformel, Bank- und Kontaktdaten;
  Seitenfuß wahlweise aus, mit zwei bis vier Spalten oder kompakt. Horizontale und
  vertikale Ausrichtung sowie Linienart, Stärke und Abstand sind einstellbar.
  Seitenzahlen erscheinen bei mehrseitigen Rechnungen und folgen im kompakten Fuß
  der Textausrichtung. Das Zahlungskonto entspricht dem der XML.

Die Schriftgrößen sind auf **7, 8, 10 und 14 pt** vereinheitlicht. Schriften werden
mitgeliefert und im PDF eingebettet. Bestehende Vorlagen mit IBM Plex Mono, Geist
Mono oder DM Mono bleiben lesbar und können auf Sans oder Serif umgestellt werden.
Vorschau und Export funktionieren offline. Die Vorschau zeigt dieselben Seiten,
Umbrüche und wiederholten Tabellenköpfe wie das PDF. Ein Klick auf einen Bereich
öffnet seine Optionen; Zurück führt zur Gesamtansicht. Rückgängig und Wiederholen,
Tastaturbedienung und die Hervorhebung zwischen Bereichsauswahl und Vorschau
unterstützen die Bearbeitung.

**Live-Vorschau** liegt in den allgemeinen Einstellungen und scrollt mit ihnen.
Der aktuelle Entwurf oder Beispiele mit drei bzw. 32 Positionen helfen bei der
Prüfung; **Mit Zusatzangaben** ergänzt lange Adressen und Referenzen. Quadratische,
breite und hohe Vorschau-Logos sind rein temporär. Eigene PNG-, JPG- und SVG-Logos
bis 512 KB gehören weiterhin zum Aussteller, ihre Größe und Position zur Vorlage.

Eine optionale Bemerkung unter dem Rechnungsbetrag gehört zur einzelnen Rechnung:
Sie wird unter **Anmerkungen** im Formular eingegeben und in PDF und XML gespeichert.
Vorlagen ändern keine Rechnungsbeträge oder archivierten PDFs. Neue Exporte bewahren
einen Schnappschuss des verwendeten Designs. Layoutvorlagen liegen in
`invoice_designs.json` im Datenordner und ziehen mit diesem um. Gleichzeitige
Änderungen aus einem veralteten Designer überschreiben keinen neueren Stand.

Für einen isolierten lokalen Test mit zwei fiktiven Ausstellern:

```sh
.venv/bin/python scripts/preview_designer.py --multi-issuer
# Alternativ als lokaler Server für einen Browser:
.venv/bin/python scripts/preview_designer.py --browser --multi-issuer
```

Der Start aktiviert immer den Testmodus und verwendet einen frischen temporären
Datenordner. Die Layoutprüfung in `tests/test_designer_layout_matrix.py` deckt
Optionspaare, Schriften, Abstände und Kopf-/Fußzeilen ab. Kurze und lange Beispiele
prüfen Seitenränder, Textkollisionen, große Beträge und vollständige Inhalte.
Frei verschiebbare Elemente, eigene CSS-Regeln und Schrift-Uploads sind nicht Teil
des Designers.
