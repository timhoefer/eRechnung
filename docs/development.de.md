# eRechnung – Entwicklung und Releases

**Deutsch** · [English](development.en.md) · [Zur README](../README.md)

Die vollständigen Schritte zum Einrichten und Bauen findest du unter
[Download und Installation](../README.md#download-und-installation).
Die folgenden Befehle werden im Stammverzeichnis des Repositorys ausgeführt.

## Inhalt

- [Sicherer Entwicklungs-Testmodus](#sicherer-entwicklungs-testmodus)
- [macOS-Build und Signierung](#macos-build-und-signierung)
- [Automatische Prüfungen und Releases](#automatische-prüfungen-und-releases)

## Sicherer Entwicklungs-Testmodus

Für manuelle Tests ausschließlich `ERECHNUNG_TEST_MODE=1 ./run.sh` verwenden.
Die App startet standardmäßig auf Port 5001 mit einem neuen temporären Datenordner
und unabhängigem Nummernlauf. Die produktive Konfiguration wird nicht geladen,
der Datenordner kann nicht umgestellt werden, und beim normalen Beenden werden
die Testdaten entfernt. Nur fiktive Daten verwenden. Es gibt keine zusätzliche
Einstellung für Endnutzer. Automatisierte Tests isolieren bereits den App-Start.

## macOS-Build und Signierung

Die App ist self-contained (Pango-Stack + SaxonC sind eingebettet) und legt ihre Daten unter `~/Library/Application Support/eRechnung` ab. Der Build prüft die nativen Bibliotheken automatisch, auch nach dem Entpacken des ZIPs und dem Kopieren aus dem DMG. Die fertigen Downloads lassen sich erneut prüfen:

```bash
.venv/bin/python scripts/check_macos_release.py --version "$(.venv/bin/python -c 'from version import __version__; print(__version__)')" \
  --archive dist/eRechnung.app.zip --dmg dist/eRechnung.dmg --unsigned
```

Für einen **signierten + notarisierten** Build (wie in den Releases) unterstützt das Skript Code-Signing und Notarisierung über die Umgebungsvariablen `SIGN_IDENTITY` und `NOTARY_PROFILE` (Apple Developer Program nötig; Details im Kopf von [`build_macos.sh`](../build_macos.sh)). Der klassische Start über `run.sh` / `start.command` bleibt unverändert nutzbar.

Das Bundle wird in einem temporären lokalen Ordner gebaut, damit synchronisierte
Projektordner keine zusätzlichen Finder-Metadaten in die Signatur einbringen.
Erst nach erfolgreicher Prüfung werden die Downloads nach `dist/` kopiert.
Das DMG verwendet ein festes Finder-Layout mit App und Programme-Verknüpfung.
Der helle Hintergrund liegt als editierbare Vektordatei in
[`assets/dmg-background.svg`](../assets/dmg-background.svg); [`scripts/build_dmg.py`](../scripts/build_dmg.py)
rendert daraus einen Hintergrund für normale und Retina-Displays. Zum Anpassen
der Symbolpositionen oder Fenstergröße dient die Konfiguration in diesem Skript.
Der Build benötigt dafür keine Finder- oder AppleScript-Automation.

![DMG-Hintergrund; App und Programme-Symbol ergänzt Finder](../assets/dmg-background.svg)

## Automatische Prüfungen und Releases

### Hinweise auf neue Funktionen

`whats_new.py` enthält die kuratierten Highlights für „Neu in eRechnung“ (Deutsch
und Englisch). Die angezeigte Version stammt aus `version.py`. Bei neuen Hinweisen
die `id` und die Texte gemeinsam aktualisieren. Bei reinen Fehlerkorrekturen
die bisherige ID beibehalten und `auto_open` auf `False` setzen. Die Hinweise
bleiben dann nur über die Einstellungen erreichbar. Das gilt auch, wenn das
Feld fehlt. Nur für ausgewählte größere Neuerungen `auto_open: True` setzen.
Die Hinweise zu Prüfungen und Sicherungen in 1.7.0 sind über die Einstellungen
abrufbar. Beim Start hat die Prüfung des Datenordners Vorrang.
`ANNOUNCEMENT = None` deaktiviert den Dialog und den Menüeintrag vollständig.

Die App speichert gelesene IDs in ihrer lokalen `config.json`, unabhängig vom
Browser-Speicher und vom gewählten Rechnungsordner. Die erste Ordnerauswahl hat
Vorrang; über „Neuigkeiten“ in den Einstellungen bleiben die Hinweise erreichbar.

### Dringlichkeit eines Updates

Die App liest nur das neueste stabile GitHub-Release. Für einen normalen Hinweis
genügt der Tag `vX.Y.Z`. Für wichtige oder kritische Korrekturen am Ende der
GitHub-Release-Notizen einen HTML-Kommentar mit einem JSON-Array ergänzen.
Das folgende Beispiel gilt für die fiktiven Versionen 2.0.0 und 2.0.1.

```text
<!-- erechnung-updates-v1
[
  {
    "from": "2.0.0",
    "before": "2.0.2",
    "severity": "critical",
    "de": "Beispielhinweis für die betroffenen Versionen.",
    "en": "Example notice for affected versions."
  }
]
-->
```

- `from` ist die erste betroffene Version, `before` die erste korrigierte Version.
  Beide als X.Y.Z angeben. Die korrigierte Version darf höchstens dem Release entsprechen.
- `important` zeigt einen Hinweis, `critical` zusätzlich eine Warnung vor der
  Weiterarbeit. Je Sprache maximal 600 Zeichen Klartext mit Problem und Handlungsempfehlung.
- Beim nächsten Release die noch relevanten Einträge übernehmen, damit auch Nutzer
  mit übersprungenen Updates gewarnt werden. Der erste passende Eintrag der höchsten
  Dringlichkeit gewinnt. Bis zu 50 Einträge werden gelesen. Ungültige Einträge
  entfallen, ein neueres Release wird trotzdem angezeigt.
- Vor der Veröffentlichung den Kommentar im Entwurf prüfen. Die Hinweise gelten
  nur für Versionen, die diese Prüfung bereits enthalten. Es gibt keine automatische
  Installation oder Änderung an vorhandenen Rechnungen.

### Signierte Update-Pakete vorbereiten

Die lokale Implementierung ist bis zur Einrichtung der Signaturen deaktiviert.
Die Prüfung auf neue Versionen funktioniert unabhängig davon.

1. Vor dem ersten unterstützten Build den öffentlichen Ed25519-Schlüssel (32 Bytes,
   Base64) in `update_packages.PUBLIC_KEY` hinterlegen und die Herkunft unabhängig prüfen.
   Den privaten Schlüssel verschlüsselt außerhalb von Repository und App verwahren.
   Ein Schlüsselwechsel braucht rechtzeitig ein mit dem bisherigen Schlüssel
   signiertes Übergangsrelease.
2. Version, Änderungsprotokoll, Neuigkeiten und beide Sprachen der Update-Hinweise
   prüfen. Im letzten veröffentlichten Release noch relevante kritische Hinweise
   beibehalten. Die betroffenen Versionen und die empfohlene Handlung fachlich prüfen.
3. Die endgültige signierte, notarisierte macOS-App als `eRechnung.app.zip` prüfen.
   Windows erst aufnehmen, wenn der getestete CI-Build App und Installer mit
   Authenticode signiert. `scripts/build_windows.ps1` unterstützt dafür
   `-SigningCertificateThumbprint` und `-TimestampServer`. Standard-Builds bleiben
   unsigniert. Die Prüfung des exakten CI-Artefakts muss bestehen bleiben.
4. Metadaten lokal signieren. Die folgenden Beispiele setzen Umgebungsvariablen
   für die Version und den Pfad zur externen PEM-Datei voraus. Bei einem signierten
   Windows-Build in beiden Befehlen zusätzlich `--windows` mit dem Installer angeben.

```sh
python -m scripts.prepare_update --version "$VERSION" --previous-notes previous.md \
  --notes draft.md --macos dist/eRechnung.app.zip --private-key "$KEY_PATH" --output signed.md
python -m scripts.prepare_update --version "$VERSION" --previous-notes previous.md \
  --notes signed.md --macos dist/eRechnung.app.zip --require-signed
```

5. Den vollständigen Text samt Metadatenkommentaren in den Entwurf übernehmen.
   Nach der letzten Änderung `--require-signed` mit dem tatsächlichen Entwurfstext
   und den heruntergeladenen Dateien wiederholen. Der Workflow **Release verification**
   führt diesen Schritt bisher nicht aus. Die Signatur umfasst Version, Plattformen,
   Dateinamen, Größen und SHA-256-Werte. Die Texte zur Dringlichkeit werden separat
   geprüft. Die Prüfung ersetzt weder die Freigabe noch die nativen Tests.
6. Vor dem ersten Einsatz Updates mit signierten Testinstallationen auf beiden
   Systemen erproben, einschließlich Abbruch, fehlender Rechte und Wiederanlauf.
   Auf dem Mac bleiben bisherige App-Pakete neben der Installation unter
   `.eRechnung-backup-<Version>-<Zufall>/eRechnung.app` erhalten. Für die manuelle
   Wiederherstellung zuerst die App beenden und die gesicherte Version prüfen.
   Ein Ordner mit dem Präfix `.eRechnung-stage-` kann bei einer Unterbrechung
   die neue oder die bisherige App enthalten. Er gilt erst nach erfolgreichem
   Austausch und Umbenennen als Sicherung.

### Prüfungen

Bei Pull Requests und Pushes auf `main` laufen Python-Tests einschließlich echter
PDF-Erzeugung, XSD- und Schematron-Prüfung, JavaScript-Tests, Ruff und mypy. Die
Integrationstests prüfen ZUGFeRD und XRechnung jeweils auf Deutsch und Englisch.
Chromium unter Linux und WebKit unter macOS testen den Editor und die
Archivnavigation mit fiktiven Daten in temporären Ordnern. Der WebKit-Job wählt
mit `-m browser` alle Tests aus, die das Playwright-Fixture `browser` direkt oder
über ein anderes Fixture wie `live_page` verwenden. Tests mit Chromium-spezifischen
Entwicklerwerkzeugen laufen nur unter Chromium.

Fehlende PDF-, SaxonC- oder Browser-Abhängigkeiten führen in der CI zu einem Fehler.
Mit `ERECHNUNG_BROWSER_CHANNEL=chrome` lässt sich ein lokal installiertes Chrome verwenden.
Ohne Browser überspringt pytest die Browser-Tests, sofern
`ERECHNUNG_REQUIRE_BROWSER=1` nicht gesetzt ist.

Ein zusätzlicher Apple-Silicon-Job auf `macos-15` baut die App. Der Build prüft die
Versionsnummer und führt den Selbsttest sowohl im Bundle als auch nach dem
Entpacken des ZIP-Archivs und Kopieren aus dem DMG aus. Diese CI-Builds benötigen keine Apple-Zugangsdaten
und gelten nicht als signierte Veröffentlichungen. Der Selbsttest verwendet
bereits beim Laden der App einen temporären Datenordner.

Für lokale Prüfungen:

```bash
.venv/bin/python -m pip install -r requirements.txt -r requirements-dev.txt -r requirements-browser.txt pypdf==6.12.2
.venv/bin/python -m playwright install chromium webkit
ERECHNUNG_REQUIRE_INTEGRATION=1 ERECHNUNG_REQUIRE_BROWSER=1 .venv/bin/python -m pytest -q
ERECHNUNG_REQUIRE_INTEGRATION=1 ERECHNUNG_REQUIRE_BROWSER=1 ERECHNUNG_BROWSER_ENGINE=webkit .venv/bin/python -m pytest -q -m browser
./build_macos.sh
```

Bei einem Build mit `NOTARY_PROFILE` prüft das Skript den Apple-Zugriff vor dem
Aufräumen und Bauen. Nach Signierung und Notarisierung werden zusätzlich die
Developer-ID-Signatur, das angeheftete Notarisierungsticket und Gatekeeper geprüft,
auch am entpackten ZIP und der aus dem DMG kopierten App. Das DMG selbst wird
ebenfalls signiert, notarisiert und geprüft. Eine fehlende Notarisierung ist ein Fehler.

### Release-Entwurf vorbereiten und prüfen

Aktualisiere Version, Änderungsprotokoll und Release-Notizen und pushe den
Release-Commit auf einen Branch. Baue die Downloads aus genau diesem Commit.
Für eine neue Version kannst du den Entwurf vor dem Git-Tag anlegen.
`--target` bindet ihn an den aktuellen Commit. In den Release-Notizen steht
der DMG-Download vor der ZIP-Alternative.

```bash
TAG="v$(.venv/bin/python -c 'from version import __version__; print(__version__)')"
gh release create "$TAG" --draft --target "$(git rev-parse HEAD)" --notes-file "release-notes/$TAG.md" \
  'dist/eRechnung.dmg#macOS – DMG (empfohlen)' \
  'dist/eRechnung.app.zip#macOS – ZIP (Alternative)'
```

Füge die Windows-Dateien wie unten beschrieben hinzu. Gib unter **Actions →
Release verification → Run workflow** den vorgesehenen Tag und die Windows-Lauf-ID
an. Lass **Nach erfolgreicher Prüfung veröffentlichen** bis zur Abnahme
deaktiviert (`publish=false`). Fehlt der Git-Tag noch, prüft der Ablauf den
Ziel-Commit des Entwurfs. Existiert der Tag bereits, gilt dessen Commit.

Der Ablauf prüft die Versionsangaben, das Änderungsprotokoll, die Signatur,
die Notarisierung und den Selbsttest der hochgeladenen Dateien. Neue Releases
benötigen `eRechnung.dmg` und `eRechnung.app.zip`. Ältere Quellstände ohne
DMG-Build bleiben mit ihrem ZIP allein prüfbar. Apple-Zertifikate und
Apple-Passwörter müssen dafür nicht in GitHub gespeichert werden.

### Windows-Beta im gemeinsamen Release

Ab 1.4.0 gehören die Windows-Dateien zum selben Release-Tag wie die macOS-Downloads.
Windows bleibt **Beta**; App-Name, Installer-Dateiname und eigener Datenordner
behalten die Kennzeichnung. Der gemeinsame Release wird wegen der stabilen
macOS-Version nicht insgesamt als Pre-Release markiert.

Vor der Veröffentlichung zusätzlich:

1. **Windows Beta** auf dem endgültigen Release-Commit mit vollständiger
   Windows-10/11-Prüfung ausführen. Ein erfolgreicher Lauf vor der Versionsänderung
   genügt nicht. Alle Installationsprüfungen einschließlich beider Client-VMs müssen
   erfolgreich sein.
2. Aus genau diesem Lauf das Artefakt **eRechnung-Windows-x64-Beta** verwenden.
   Quell-Commit, App-Version und die SHA-256-Prüfsumme des Installers kontrollieren.
   Keinen älteren Installer umbenennen und keine Upgrade-Baseline oder UI-Testtools hochladen.
3. Den getesteten Installer, seine `.exe.sha256` und `README-Beta.txt` dem gemeinsamen
   Release-Entwurf hinzufügen. Für 1.7.0 heißt der Installer
   `eRechnung-1.7.0-windows-x64-beta.1-setup.exe`. Die Download-Beschriftung und
   Release-Notizen müssen ausdrücklich **Windows Beta** nennen.
4. Bei **Release verification** unter `windows_run_id` die numerische Lauf-ID aus
   der URL `…/actions/runs/<ID>` eintragen. Der Ablauf prüft den Commit, den Build
   und alle fünf Installationstests. Er prüft die SHA-256-Summe des Artefakts
   und des Installers und vergleicht alle drei Windows-Dateien mit dem Entwurf.

Ohne Lauf-ID ist eine reine macOS-Prüfung möglich. Ab 1.4.0 benötigt die
Veröffentlichung die Lauf-ID und die ausdrückliche Auswahl **Nach erfolgreicher
Prüfung veröffentlichen**. Direkt vor der Freigabe müssen die SHA-256-Werte
aller fünf Downloads noch übereinstimmen.
