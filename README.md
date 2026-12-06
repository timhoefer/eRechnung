# eRechnung

**Deutsch** · [English](README.en.md)

E-Rechnungen erstellen – kostenlos, Open Source und lokal auf deinem Rechner.
eRechnung exportiert **ZUGFeRD / Factur-X** als lesbares PDF mit eingebetteten
XML-Daten und **XRechnung 3.0** als XML mit zusätzlichem PDF als Sichtexemplar.
Du brauchst weder ein Konto noch ein Cloud-Abo.

**Website:** [Deutsch](https://timhoefer.github.io/eRechnung/) · [English](https://timhoefer.github.io/eRechnung/en/)

[Download und Installation](#download-und-installation) · [Funktionen](#funktionen) · [FAQ](#häufige-fragen) · [Dokumentation](#dokumentation) · [Lizenz](#lizenz-und-projektstatus)

## Download und Installation

| Dein Weg | Verfügbarkeit |
| --- | --- |
| [Fertige macOS-App installieren](#macos-download) | Signiertes und notarisiertes DMG für Apple Silicon |
| [Windows-Installer](#windows-download) | Beta 1.4.0 für Windows 10/11 x64 (unsigniert) |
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

Alternativ: [App als ZIP](https://github.com/timhoefer/eRechnung/releases/latest/download/eRechnung.app.zip)
herunterladen, entpacken und in den Programme-Ordner ziehen.
Bis einschließlich **v1.2.1** gibt es nur das ZIP; seit **v1.3.0** zusätzlich das DMG.
[Alle Releases und Versionshinweise](https://github.com/timhoefer/eRechnung/releases).

<a id="windows-download"></a>

### 1b. Windows: Beta herunterladen und installieren

**[eRechnung für Windows herunterladen (Beta 1.4.0, EXE)](https://github.com/timhoefer/eRechnung/releases/download/v1.4.0/eRechnung-1.4.0-windows-x64-beta.1-setup.exe)**

Im gemeinsamen Release **1.4.0** bleibt der Windows-Download ausdrücklich **Beta**.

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

[Release-Details und Prüfsumme](https://github.com/timhoefer/eRechnung/releases/tag/v1.4.0)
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
git clone --branch v1.4.0 https://github.com/timhoefer/eRechnung.git eRechnung-windows-beta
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
- **Mehrere Aussteller** mit eigenen Logos, Bankverbindungen, Nummernfolgen und Archiven verwalten.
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

</details>

<details>
<summary><strong>Wo liegen meine Daten und wie sichere ich sie?</strong></summary>

Du wählst beim ersten Start einen Datenordner und kannst ihn später in den
Einstellungen ändern. Sichere regelmäßig den **gesamten Datenordner**, am besten bei
geschlossener App: Er enthält neben PDF und XML auch Kunden, Ausstellerprofile,
Nummernstände und gespeicherte Formulardaten. Eine Sicherung nur der PDFs reicht
nicht, um den vollständigen Arbeitsstand wiederherzustellen.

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

**Anpassen** in der Kopfzeile der Live-Vorschau öffnet den Rechnungsdesigner für den
aktuellen Aussteller. Für Kopfzeile, Rechnungsdetails, Positionstabelle, Rechnungsbetrag und
Rechnungsabschluss stehen jeweils drei Anordnungen bereit. Dazu kommen Akzentfarbe,
Abstände und die mitgelieferten Open-Source-Schriften IBM Plex Sans und IBM Plex
Serif. Beide funktionieren offline und werden im PDF eingebettet. Bestehende
Vorlagen mit IBM Plex Mono, Geist Mono oder DM Mono behalten ihre Schrift;
im Designer lässt sie sich auf Sans oder Serif umstellen.

Mit `.venv/bin/python scripts/preview_designer.py --browser --multi-issuer`
startet eine isolierte Vorschau mit zwei Beispielausstellern und jeweils einer
eigenen, benannten Vorlage: Designstudio (Klar) und Digital GmbH (Kompakt).
**Anpassen** öffnen und oben links im Designer den **Aussteller**
wechseln. Die jeweilige Vorlage wird geladen, das Rechnungsformular im Hintergrund
bleibt unverändert. Ungespeicherte Designänderungen sind durch die Rückfrage beim
Wechsel geschützt. Für weitere Aussteller verwendet die Vorschau Beispieldaten.
Unter **Vorlagen** sind die gespeicherten Vorlagen
und ihre Verwendung sichtbar. Die Beispieldaten liegen nur im temporären
Testordner; vorhandene Aussteller und Rechnungen bleiben unberührt.

Vorschau und neue PDF-Exporte verwenden vier feste Schriftgrößen: **7 pt** für
Seitenfuß und Seitenzähler, **8 pt** für Nebenangaben, Labels und die kompakte
Kopfzeile, **10 pt** für Haupttext und die Beschriftung des Rechnungsbetrags sowie
**14 pt** für Rechnungsüberschrift und Endbetrag. Kompakte Varianten ändern nur
Abstände und Zeilenhöhen; lange Angaben brechen um, ohne kleiner zu werden.
Archivierte PDFs bleiben unverändert.

Das Gestaltungsprinzip ist eine Auswahl abgestimmter Varianten: Größen,
Proportionen und Abstände bleiben in einem festen Rahmen. Neue Varianten müssen
auch mit langen Angaben, allen angebotenen Schriften und auf Folgeseiten funktionieren.
Bei der Kopfzeile **Block rechts** lässt sich die Kundenadresse neben dem Absender
vertikal **oben**, **mittig** oder **unten** ausrichten. In den gestapelten
Kopfzeilen bleibt die Adresse im Dokumentfluss.
Die **kompakte Zeile** verwendet eine kleinere, auf die verfügbare Breite
abgestimmte Schrift (mindestens 7 pt). Passt der Inhalt nicht in eine Zeile,
steht der Firmenname darüber; die übrigen Angaben folgen darunter und dürfen
bei sehr langen Inhalten weiter umbrechen. Es werden keine Angaben abgeschnitten.

Unter **Kopfzeile → Logo-Größe** stehen Klein, Standard und Groß zur Wahl.
Logos behalten ihr Seitenverhältnis; sie werden weder gestreckt noch zugeschnitten.
**Logo-Ausrichtung** platziert das Logo unabhängig von der Kopfzeilen-Anordnung
**links**, **mittig** oder **rechts** innerhalb derselben Seitenränder.
**Logo in der Vorschau** bietet quadratische, breite und hohe Platzhalter zum
Ausprobieren (1:1, 4:1 und 1:2). Diese gelten nur für die Designer-Vorschau samt
PDF-Seitenprüfung und werden weder als Ausstellerlogo noch in der Vorlage gespeichert.
Eigene Logos werden unter **Stammdaten** hochgeladen: PNG, JPG oder SVG, maximal
512 KB. SVGs werden im PDF als Vektoren gerendert.

Unter **Kopfzeile** lässt sich eine Absenderzeile über der Kundenadresse einblenden.
Sie übernimmt den Namen und die Anschrift automatisch aus den Stammdaten.
Für **Kopfzeile**, **Rechnungsdetails** und **Seitenfußzeile** lässt sich jeweils
**Keine**, **Linie oben**, **Linie unten** oder **Linie oben und unten** wählen.
Bei den Rechnungsdetails sind zusätzlich Breite und Strichstärke einstellbar.
Ältere Vorlagen behalten ihre bisherige Linienposition. Unter dem Logo gibt es
keine feste Trennlinie.
Beim Kopfzeilenstil **Block rechts** lässt sich der Absendertext unabhängig
von seiner Position links- oder rechtsbündig setzen. Auch rechts angeordnete
Rechnungsdetails bieten beide Textausrichtungen. Linksbündig beginnen sie an
derselben Spaltenkante wie Firmenname und Adresse darüber.
**Nebeneinander** gruppiert Rechnungsnummer, Bestellnummer und Referenzen links;
Rechnungsdatum, Fälligkeit und Leistungsdatum stehen rechts. Die Datumsspalte lässt
sich ebenfalls links an der Stammdatenkante oder rechtsbündig ausrichten.

Die **Seitenfußzeile** ist ein eigener Bereich mit Ein-/Ausschalter und den Stilen
**Drei Spalten**, **Zwei Spalten** und **Kompakt**. Firmenangaben, das gewählte
Zahlungskonto und Kontaktdaten werden automatisch übernommen. Die Fußzeile
erscheint auf jeder PDF-Seite, auch bei einer einseitigen Rechnung; Seitenzahlen
werden nur bei mehreren Seiten angezeigt. Das gewählte Konto bleibt identisch
mit dem Zahlungskonto der XML. Eine ausgeblendete Steuernummer bleibt ausgeblendet.

Im Bereich **Rechnungsabschluss** lässt sich die **Grußformel** pro Vorlage
anpassen, etwa auf „Kind regards“. Ohne eigene Eingabe gilt die Standardformel
in der Rechnungssprache; der Ausstellername folgt automatisch. Bis zu 120 Zeichen
sind möglich, HTML wird als Text behandelt.
Die optionale **Bemerkung unter dem Rechnungsbetrag** steht im Rechnungsformular
unter **Anmerkungen**. Sie gehört zur einzelnen Rechnung und erscheint vor den
Zahlungsbedingungen in PDF und XML. Es sind bis zu 500 Zeichen und sechs Zeilen
möglich. Alte Vorlagenbemerkungen werden im Formular sichtbar vorbelegt und
können dort geändert oder gelöscht werden.
Die Live-Vorschau im Designer zeigt einzelne Seiten mit denselben Umbrüchen,
Tabellenköpfen und Fußzeilen wie das PDF. Die Bereiche bleiben auf jeder Seite anklickbar.
Der Vorschaurenderer wird mitgeliefert und funktioniert vollständig offline.
Der PDF-Export reserviert den Platz für die tatsächliche Höhe der Fußzeile.
Rechnungsbetrag, Bemerkung und Zahlungsabschluss bleiben nach Möglichkeit zusammen.
Bei Platzmangel werden Abstände und Metadaten behutsam verdichtet und ein großes
Logo auf Standardgröße begrenzt, damit kurze Rechnungen keine unnötige Folgeseite
bekommen und mehrseitige Rechnungen bereits auf der ersten Seite Positionen zeigen.
Reicht das bei langen Kopfzeilen und zusätzlichen Linien noch nicht aus, wird die
Positionstabelle einheitlich auf 9 pt und engere Zeilenabstände angepasst.

Der **Rechnungsbetrag** kann mit dezenter Fläche, nur einer Linie oder einer
Akzentfläche hervorgehoben werden. Die Schriftfarbe auf der Akzentfläche passt sich
für guten Kontrast automatisch an. Bei Anzahlungen gilt der Stil für den Restbetrag.

Die Vorschau nutzt rechts die volle Höhe bis zur unteren Aktionsleiste. Der
einklappbare Bereich **Live-Vorschau** gehört zu den **Allgemeinen Einstellungen**
links und scrollt mit ihnen. Er enthält Vorschauinhalt, Zusatzangaben und PDF-Ansicht
und ist beim Bearbeiten eines einzelnen Bereichs ausgeblendet. Ein Klick auf einen Rechnungsbereich oder
seine Auswahl in der Seitenleiste öffnet dessen Optionen und fokussiert ihn
automatisch. Der Zurück-Pfeil wechselt zurück zur Gesamtansicht. Als Inhalt
lassen sich der aktuelle Entwurf oder Beispiele mit drei bzw. 32 Positionen
verwenden. **Mit Zusatzangaben** ergänzt beide Beispiele um Bestellnummer,
Referenz, Rechnungsbezug und Leistungszeitraum. Beim aktuellen Entwurf werden
stets dessen eigene Angaben angezeigt. **PDF-Ansicht öffnen** öffnet zusätzlich
die normale PDF-Ansicht.
Diese Vorschauen legen keine Rechnungen an und ändern keinen Nummernlauf.

Erst **Speichern und verwenden** übernimmt die Änderungen. Eine benannte Vorlage
kann von mehreren Ausstellern verwendet werden. Bei Änderungen an einer gemeinsam
genutzten Vorlage werden die betroffenen Aussteller angezeigt und eine Bestätigung
verlangt. **Als neue Vorlage speichern** erstellt eine unabhängige Kopie. Über
**Zum Original-Layout** lässt sich jederzeit das unveränderliche ursprüngliche
Layout auswählen und mit **Für diesen Aussteller verwenden** wieder zuordnen.
Eigene gespeicherte Vorlagen bleiben dabei erhalten. Änderungen am Original
werden immer als eigene Vorlage gespeichert; das Original ist nicht überschreibbar.
Eine eigene Vorlage lässt sich unter **Vorlagen** auswählen und über **Vorlage löschen**
entfernen. Vor der Bestätigung werden die betroffenen Aussteller genannt; sie verwenden
danach das Original-Layout. Das Löschen erfolgt sofort und ist nicht rückgängig zu machen.
Mitgelieferte Vorlagen lassen sich nicht löschen. Archivierte Rechnungen bleiben unverändert.
Schließen oder Escape bietet bei ungespeicherten Änderungen das Verwerfen an.

Das zugeordnete Design gilt für künftig erzeugte Rechnungen. Bereits archivierte
PDFs bleiben unverändert; neue Belege speichern ihre Designwerte zusätzlich in den
Buchungsdaten. Layoutvorlagen liegen in `invoice_designs.json` im Datenordner und
ziehen mit diesem um. Gleichzeitige Änderungen aus einem veralteten Designer werden
abgewiesen, statt neuere Werte zu überschreiben. Die Gestaltung verändert keine
Rechnungsbeträge. Ein zusätzlicher Bemerkungstext wird auch als Rechnungshinweis
in der XML gespeichert.

Für einen isolierten lokalen Test mit zwei fiktiven Ausstellern:

```sh
.venv/bin/python scripts/preview_designer.py
# Alternativ als lokaler Server für einen Browser:
.venv/bin/python scripts/preview_designer.py --browser
```

Der Start aktiviert immer den Testmodus und verwendet einen frischen temporären
Datenordner. Ein eigenes Logo wird weiterhin in den Stammdaten des Ausstellers
hinterlegt. Frei verschiebbare Elemente, eigene CSS-Regeln und Schrift-Uploads
sind nicht Teil des Designers.

Die Layoutprüfung in `tests/test_designer_layout_matrix.py` deckt jedes Paar
angebotener Optionen sowie die Kombinationen aus Schrift, Abständen und Kopfzeile
und aus Schrift, Fußzeilenanzeige und Fußzeilenstil ab. Kurze und lange mehrseitige
Beispiele prüfen Seitenränder, Textkollisionen, große Beträge, vollständige Inhalte
und den Rechnungsabschluss; Browserprüfungen kontrollieren dieselben Varianten
in der durchgehenden Vorschau.
