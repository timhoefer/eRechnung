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
und Englisch). Bei neuen Hinweisen die `id` und die kurzen Texte gemeinsam
aktualisieren. Die angezeigte Version stammt automatisch aus `version.py`. **Nur bei ausgewählten größeren Feature-Releases**
`auto_open: True` setzen. Bei kleineren Neuerungen und Fehlerkorrekturen bleibt es
`False`; ohne dieses Feld öffnet sich der Dialog ebenfalls nur manuell. Eine neue
ID oder Versionsnummer allein löst keine automatische Anzeige aus. Die Hinweise
zum Rechnungsdesigner in 1.5.0 erscheinen einmalig automatisch. `ANNOUNCEMENT = None` deaktiviert
den Dialog und den Menüeintrag vollständig.

Die App speichert gelesene IDs in ihrer lokalen `config.json`, unabhängig vom
Browser-Speicher und vom gewählten Rechnungsordner. Die erste Ordnerauswahl hat
Vorrang; über „Neuigkeiten“ in den Einstellungen bleiben die Hinweise erreichbar.

### Prüfungen

Bei Pull Requests und Pushes auf `main` laufen Python-Tests einschließlich echter
PDF-Erzeugung, XSD- und Schematron-Prüfung, JavaScript-Tests, Ruff und mypy. Die
Integrationstests prüfen ZUGFeRD und XRechnung jeweils auf Deutsch und Englisch.
Chromium-Tests bedienen zusätzlich den echten Editor und die Archivnavigation
mit ausschließlich temporären, fiktiven Daten. Fehlende PDF-/SaxonC- oder
Browser-Abhängigkeiten sind in CI ein Fehler. Lokal kann ein installiertes Chrome
mit `ERECHNUNG_BROWSER_CHANNEL=chrome` verwendet werden; ohne die optionale
Browser-Installation werden diese Tests übersprungen, sofern
`ERECHNUNG_REQUIRE_BROWSER=1` nicht gesetzt ist.

Ein zusätzlicher Apple-Silicon-Job auf `macos-15` baut die App. Der Build prüft die
Versionsnummer und führt den Selbsttest sowohl im Bundle als auch nach dem
Entpacken des ZIP-Archivs und Kopieren aus dem DMG aus. Diese CI-Builds benötigen keine Apple-Zugangsdaten
und gelten nicht als signierte Veröffentlichungen. Der Selbsttest verwendet
bereits beim Laden der App einen temporären Datenordner.

Für lokale Prüfungen:

```bash
.venv/bin/python -m pip install -r requirements.txt -r requirements-dev.txt -r requirements-browser.txt pypdf==6.12.2
.venv/bin/python -m playwright install chromium
ERECHNUNG_REQUIRE_INTEGRATION=1 ERECHNUNG_REQUIRE_BROWSER=1 .venv/bin/python -m pytest -q
./build_macos.sh
```

Bei einem Build mit `NOTARY_PROFILE` prüft das Skript den Apple-Zugriff vor dem
Aufräumen und Bauen. Nach Signierung und Notarisierung werden zusätzlich die
Developer-ID-Signatur, das angeheftete Notarisierungsticket und Gatekeeper geprüft,
auch am entpackten ZIP und der aus dem DMG kopierten App. Das DMG selbst wird
ebenfalls signiert, notarisiert und geprüft. Eine fehlende Notarisierung ist ein Fehler.

Der manuell startbare GitHub-Ablauf **Release verification** prüft bereits
hochgeladene Release-Dateien (auch aus einem Entwurf): Tag, Quellcode-Version,
Änderungsprotokoll, App-Version, Signatur, Notarisierung und Selbsttest. Dazu unter
**Actions → Release verification → Run workflow** den Tag angeben. Mit der optionalen
Auswahl **Nach erfolgreicher Prüfung veröffentlichen** wird der Entwurf erst nach
allen Prüfungen veröffentlicht; vor der Veröffentlichung werden die Prüfsummen
beider Downloads erneut verglichen. Neue Releases müssen `eRechnung.dmg` und
`eRechnung.app.zip` enthalten. Ältere Quellstände ohne DMG-Build bleiben mit ihrem
ZIP allein prüfbar. In den Release-Notizen steht der DMG-Download vor der ZIP-Alternative.
Ohne diese Auswahl wird nur geprüft.
Apple-Zertifikate oder Apple-Passwörter müssen dafür nicht in GitHub gespeichert werden.

Zum Vorbereiten eines Release-Entwurfs beide Dateien hochladen (Version und
Release-Notizen zuvor aktualisieren):

```bash
TAG="v$(.venv/bin/python -c 'from version import __version__; print(__version__)')"
gh release create "$TAG" --verify-tag --draft --notes-file release-notes.md \
  'dist/eRechnung.dmg#macOS – DMG (empfohlen)' \
  'dist/eRechnung.app.zip#macOS – ZIP (Alternative)'
```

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
   Release-Entwurf hinzufügen. Für 1.5.0 heißt der Installer
   `eRechnung-1.5.0-windows-x64-beta.1-setup.exe`. Die Download-Beschriftung und
   Release-Notizen müssen ausdrücklich **Windows Beta** nennen.

**Release verification** prüft automatisch die macOS-Dateien. Die Windows-Laufergebnisse
und die Übereinstimmung der hochgeladenen Windows-Dateien mit dem geprüften Artefakt
müssen zusätzlich geprüft sein, bevor die Veröffentlichungsoption aktiviert wird.
Der auf 1.3.2 festgelegte alte Windows-Veröffentlichungsablauf wird dafür nicht verwendet.
