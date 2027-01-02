# eRechnung – Bedienungsanleitung

**Deutsch** · [English](user-guide.en.md) · [Zur README](../README.md)

Download, Voraussetzungen, Installation und App-Build stehen zusammen in der
[Installationsanleitung](../README.md#download-und-installation).

## Inhalt

- [Updates](#updates)
- [Sprache](#sprache-deutsch--englisch)
- [Rechnungsformate](#was-erzeugt-wird)
- [Käuferreferenz und Bestellnummer](#käuferreferenz-und-bestellnummer)
- [Live-Vorschau](#live-vorschau)
- [Rechnungsdesign und Logo](#rechnungsdesign-und-logo)
- [Mehrere Rechnungsaussteller](#mehrere-rechnungsaussteller)
- [Sicherungen beim Update](#sicherungen-beim-update)
- [Änderungen bestätigen](#änderungen-bestätigen)
- [Rechnungen überarbeiten oder korrigieren](#rechnungen-überarbeiten-oder-korrigieren)
- [Archiv und CSV-Auswahl](#archiv-und-csv-auswahl)
- [Rechnungsablage und Prüfstatus](#rechnungsablage-und-prüfstatus)
- [Steuerliche Behandlungen](#steuerliche-behandlungen)
- [Hinweise zur Nutzung und Aufbewahrung](#hinweise)

## Updates

Beim ersten Start mit dieser Funktion wählst du **Automatische Prüfung aktivieren**
oder **Nur manuell prüfen**. Du kannst die Auswahl unter **Einstellungen → App-Version**
jederzeit ändern. Dort kannst du auch sofort **Nach Updates suchen**.

Mit deiner Zustimmung prüft eRechnung beim Öffnen im Hintergrund, ob eine neuere
Version verfügbar ist. Die App fragt GitHub höchstens einmal in 24 Stunden automatisch
ab. Auch ein fehlgeschlagener Versuch zählt. Du kannst offline weiterarbeiten.
Bereits abgerufene Hinweise bleiben lokal verfügbar.

Ein Klick auf **Update verfügbar** oben im Fenster öffnet die Details zur Version.

- **Normal** – Ein blauer Hinweis zeigt die neue Version an.
- **Wichtig** – Der Hinweis ist gelb. Die Details erklären, was sich ändert.
- **Kritisch** – Die Details öffnen sich einmal beim Start. Mit **Trotzdem fortfahren**
  kannst du weiterarbeiten. Danach bleibt nur der rote Hinweis oben sichtbar.

GitHub sieht bei der Anfrage deine IP-Adresse und den Namen der App. eRechnung übermittelt weder die
installierte Version noch Rechnungs-, Kunden- oder Unternehmensdaten. Sie speichert
deine Wahl in `update-check.json` neben `config.json`. Bei aktivierter Prüfung
speichert sie dort auch den Zeitpunkt des letzten Versuchs und die Versionshinweise.
Die separate Versionsabfrage für drafthorse bei PyPI startet nur auf Klick.

### eRechnung unter Windows aktualisieren

Wähle **Zur Downloadseite** und lade den Windows-Installer für die angezeigte
Version herunter. Speichere deine Arbeit, beende eRechnung und starte den
Installer. Unter **Versionshinweise** findest du das genaue Release auf GitHub.
Die Windows-App lädt und installiert keine Updates selbst.

### Optionaler Download auf dem Mac

Ab 1.7.1 kannst du Updates direkt in der App installieren. Dafür muss die signierte
App als `eRechnung.app` im Programme-Ordner des Macs oder deines Benutzerkontos
liegen. Du brauchst Schreibrechte für die App und den Ordner.

Unter **Einstellungen → App-Version** kannst du dann
**Verfügbare Updates automatisch herunterladen** aktivieren. Diese
Option ist zunächst aus. Sie setzt die automatische Prüfung voraus. Der Download
braucht zusätzliche Verbindungen zu GitHub und dessen Dateiservern. Die angefragte
Datei verrät die Zielplattform und die neue Version. Die Datei liegt lokal im
Ordner `update-cache` neben `config.json`.

Die Schaltfläche **Jetzt installieren** erscheint erst nach Prüfung der signierten
Paketangaben und der heruntergeladenen Datei. Speichere deine Arbeit in allen
Fenstern. Wähle **Jetzt installieren** und anschließend **Installation bestätigen**. Die App sichert deine eRechnung-Daten,
prüft die Systemsignatur und bereitet das Update vor. Beende eRechnung nach dem
Hinweis selbst. Beim Beenden sichert die App zwischenzeitliche Änderungen erneut.
Wenn die Sicherung fehlschlägt oder der Datenordner gewechselt wurde, bricht sie
die Installation ab. Öffne eRechnung nach der Installation erneut.

Um eine vorgemerkte Installation zu verwerfen, schalte automatische Downloads
vor dem Beenden aus. Nach einem erzwungenen Abbruch ist eine neue Bestätigung
erforderlich.

Wenn mehrere Instanzen von eRechnung geöffnet sind, kann nur eine davon das
geprüfte Paket zur Installation vormerken. Scheitert die Übergabe beim Beenden,
siehst du beim nächsten Start **Installation fehlgeschlagen**. Wähle dann unter
**Einstellungen → App-Version** die Option **Nach Updates suchen**. Bestätige
die Installation erneut, sobald der Download abgeschlossen ist.

Bei ungültigen oder fehlenden Paketangaben bleibt der Link zum Release verfügbar.
Auch auf nicht unterstützten Systemen kannst du Updates wie gewohnt manuell laden.

## Sprache (Deutsch / Englisch)

- Oben rechts zeigt das Globussymbol die aktuelle **App-Sprache** an (**DE** oder **EN**). Klicke darauf und wähle die andere Sprache. Die App merkt sich deine Wahl in einem Cookie.
- **Hell- und Dunkelmodus** folgen zunächst deiner Systemeinstellung. Mit Sonne und Mond wählst du den Modus selbst. Die Desktop-App merkt sich deine Wahl auch nach einem Neustart. Im Browser wird sie lokal gespeichert.
- **Rechnungssprache:** pro Rechnung im Dropdown wählbar — so kannst du bei deutscher Oberfläche trotzdem eine **englische Rechnung** an ausländische Kunden senden. Beschriftungen, Pflichthinweise und der steuerliche Begründungstext erscheinen dann in der gewählten Sprache (in PDF *und* XML).

## Was erzeugt wird

Das Format wählst du pro Rechnung oben im Kopf:

- **ZUGFeRD / Factur-X** (Standard): ein **PDF/A-3** mit lesbarem Rechnungslayout und eingebettetem **`factur-x.xml`** (Profil EN 16931 / „COMFORT") — ein Hybrid-Dokument, das zugleich Sicht- und Datenbeleg ist.
- **XRechnung 3.0**: eine eigenständige, einreichbare **`.xml`** (XSD- und BR-DE-valide) plus ein **PDF als Sichtexemplar**. Hier ist die XML die eigentliche Rechnung; das PDF dient nur der menschlichen Ansicht.

Beide werden gegen die offizielle XSD validiert; das Ergebnis lässt sich zusätzlich mit Validatoren wie dem [KoSIT-Validator] oder Mustang prüfen.

## Rechnungswährung auswählen

Öffne **Währung** und suche nach dem deutschen oder englischen Namen, dem Kürzel
oder einem Symbol. Bei `$` kannst du zum Beispiel USD für US-Dollar oder CAD für
kanadische Dollar wählen.

Wählst du einen gespeicherten Kunden aus, kannst du seine zuletzt verwendete
Währung per Klick übernehmen. Der Vorschlag erscheint nur bei einer abweichenden
Währung und einer eindeutigen Zuordnung im Archiv des aktuellen Ausstellers.
Entwürfe, Stornos und Korrekturen ändern den Vorschlag nicht.

Bei vorhandenen Preisen, festen Rabatten oder Anzahlungen fragt die App vor dem
Wechsel nach. Sie rechnet die Beträge nicht um. Prüfe sie vor dem Export.

## Eingaben vor dem Export prüfen

Preise und andere Beträge müssen Zahlen ohne Währungszeichen oder sonstigen Text
sein, zum Beispiel `1234,56`, `1.234,56` oder `1234.56`. Eine bereits ausgefüllte
Position benötigt eine Beschreibung. Leistungszeiträume brauchen Anfang und Ende;
für einen einzelnen Tag trägst du dasselbe Datum in beide Felder ein. Extrem große
oder kleine Zahlen außerhalb des unterstützten Bereichs werden abgewiesen.

Fehlen Angaben oder sind Eingaben ungültig, bleibt der Rechnungsentwurf erhalten.
Die betroffenen Felder werden markiert, auch bei fehlenden XRechnung-Kontaktdaten
des Ausstellers. Nach der Korrektur kannst du erneut exportieren. Neue Positionen
starten ohne alte Fehlerhinweise; beim Entfernen optionaler Angaben werden auch
deren Hinweise gelöscht.

Eine gespeicherte Position übernimmt Menge, Einheit und Preis erst, wenn du sie
aus der Vorschlagsliste auswählst. Das bloße Ändern der Beschreibung lässt diese
Werte unverändert, auch bei einer Rechnungskorrektur.

Enthält eine Vorlage einen gültigen Einheitencode, der in der Auswahlliste fehlt,
bleibt er an der jeweiligen Position erhalten. Formular und PDF zeigen dann
den Code an, etwa `KGM`. Bei einem unbekannten Rechnungsformat wählst du oben
im Formular ausdrücklich ZUGFeRD oder XRechnung.

PNG-/JPEG-Logos und eigenständige SVG-Logos werden lokal eingebettet. Externe Bilder,
Schriften oder Stylesheets innerhalb eines SVG werden beim PDF-Export nicht geladen.

## Käuferreferenz und Bestellnummer

Die **Käuferreferenz (BT-10)** dient der internen Zuordnung beim Kunden, bei
öffentlichen Auftraggebern beispielsweise als Leitweg-ID. Sie kann mit dem Kunden
gespeichert werden. Das bisherige Feld „Kundenreferenz / Bestellnr.“ wird dafür
eindeutig als Käuferreferenz bezeichnet; vorhandene Werte bleiben erhalten.

Eine **Bestellnummer (BT-13)** bezieht sich auf eine konkrete Bestellung des Kunden.
Blende das optionale Feld über **Bestellnummer hinzufügen** bei den Rechnungsangaben
ein. Die Nummer wird mit dieser Rechnung gespeichert und in PDF und XML ausgegeben.
Sie wird nicht in die Kundenstammdaten übernommen.

Beim Laden einer Vorlage, Korrektur, eines Stornos oder einer Überarbeitung wird
eine gespeicherte Bestellnummer übernommen und das Feld automatisch eingeblendet.
**Entfernen** leert das Feld und klappt es ein. Ganz neue Rechnungen starten ohne
Bestellnummer. Alte Werte aus der Käuferreferenz werden nicht automatisch verschoben.

## Live-Vorschau

In großen Fenstern wächst die **Live-Vorschau** rechts neben dem Formular mit.
Bei geringer Fensterhöhe verkleinert die App das Blatt, damit die Schaltflächen
und der Hinweis „Lokal erzeugt“ sichtbar bleiben. In schmalen Fenstern findest
du die Vorschau unter dem Formular.

Die Live-Vorschau zeigt ein A4-Blatt. Um alle Seiten und die genauen
Seitenumbrüche im PDF zu prüfen, klicke oben rechts in der Vorschau auf
**⤢ In Originalgröße öffnen**.

## Rechnungsdesign und Logo

Öffne **Anpassen** in der Kopfzeile der Live-Vorschau. Der Designer bearbeitet das
Layout für den oben ausgewählten Rechnungsaussteller.

1. Wähle unter **Vorlagen** einen Ausgangspunkt: **Original** bewahrt das bisherige
   Layout, **Klar** kombiniert blaue Akzente und Zeilenstreifen, **Editorial** nutzt
   Serifenschrift und einen zentrierten Absender, **Kompakt** eine schmale Kopfzeile,
   engere Abstände und gelbe Akzente. **Klar** und **Kompakt** haben eine
   dreispaltige Fußzeile mit der Bankverbindung rechts. **Editorial** verwendet
   die zentrierte kompakte Fußzeile. Bei **Original** ist die Fußzeile aus.
2. In den **Allgemeinen Einstellungen** wählst du Schrift, Akzentfarbe und Abstände.
   **Kompakt**, **Ausgewogen** und **Großzügig** steuern auch den Zeilenabstand
   der neuen Seitenfußzeilen. Er richtet sich proportional zur Schriftgröße nach
   den Kontaktzeilen im Briefkopf. Den Abstand zur Trennlinie wählst du separat.
   Hier kannst du auch das Logo des Ausstellers hochladen, ersetzen oder entfernen
   (PNG, JPG oder SVG, bis 512 KB). Logoänderungen werden separat bestätigt und sofort
   gespeichert. **Speichern und verwenden** ist dafür nicht erforderlich; das
   Verwerfen von Designänderungen nimmt eine bestätigte Logoänderung nicht zurück.
3. Klicke einen Bereich in der Vorschau oder seine Schaltfläche links an. Dort
   änderst du etwa Anordnung, Ausrichtung, Linien oder Tabellenkopf. **Zeilenstreifen**
   lassen sich unabhängig vom Tabellenkopf einschalten. **Zurück zu allgemeinen
   Einstellungen** führt zur Gesamtansicht. Rückgängig und Wiederholen beziehen sich
   auf die noch nicht gespeicherten Designänderungen.
   **Datumsangaben einzeln beschriften** ist in allen Vorlagen verfügbar und
   nur in der neuen Fassung von **Klar** voreingestellt. Um die Option zu sehen,
   wähle unter **Rechnungsdetails** die Anordnung **Nebeneinander** oder
   **Rechtsbündig** und richte den Text in der Datumsspalte oder im Block
   linksbündig aus.
   Die Beschriftungen erscheinen in 8 pt, die Werte in 10 pt. Bei aktivierter
   Option bleibt der Absender beim Wechsel der Anordnung an derselben Stelle.
   Bei **Rechtsbündig** beginnt die Rechnungsnummer bündig mit den Datumswerten
   darunter. Bei **Nebeneinander** richtet **Unten** die letzten
   Zeilen beider Spalten auf derselben Grundlinie aus.
4. Unter **Allgemeine Einstellungen → Live-Vorschau** prüfst du den aktuellen Entwurf
   oder Beispiele mit drei bzw. 32 Positionen. **Mit Zusatzangaben** ergänzt lange
   Adressen und Referenzen. Vorschau-Logos dienen nur zum Ausprobieren; sie werden
   weder als Logo gespeichert noch in echte Rechnungen übernommen. **PDF-Ansicht
   öffnen** zeigt das Ergebnis zusätzlich als PDF.
5. Mit **Speichern und verwenden** übernimmst du das Design. **Als neue Vorlage
   speichern** erstellt eine unabhängige Kopie. Bei Änderungen einer gemeinsam
   genutzten Vorlage werden die betroffenen Aussteller vor der Bestätigung genannt.

Unter **Vorlagen** kannst du eigene Vorlagen über **Vorlage löschen** entfernen.
Die Bestätigung nennt die betroffenen Aussteller; sie erhalten danach das
Original-Layout. Das Löschen ist sofort wirksam und nicht rückgängig zu machen.
Mitgelieferte Vorlagen lassen sich nicht löschen. Das Logo bleibt dem Aussteller
zugeordnet und wird durch einen Vorlagenwechsel nicht ausgetauscht.

Die Seitenfußzeile lässt sich auf **Aus**, **Vier Spalten**, **Drei Spalten**,
**Zwei Spalten** oder **Kompakt** setzen. Auch ausgeschaltet bleibt ihr Bereich in
der Designer-Vorschau anwählbar. Bei mehreren Seiten erscheint die Seitenzählung.
Im kompakten Fuß folgt sie der gewählten Ausrichtung. Vorschau und Export
verwenden dieselben Seitenumbrüche.

Bereits zugeordnete Vorlagen und eigene Designs behalten ihre bisherige Fußzeile,
auch wenn du etwa die Farbe änderst. Der Zusatz **· 1.5.1** kennzeichnet
mitgelieferte Vorlagen mit der früheren Fußzeile. **Klar · 1.6.0** verwendet
bereits die neue Fußzeile. **Datumsangaben einzeln beschriften** ist dort
standardmäßig ausgeschaltet.
Wenn du die frühere Fußzeile verwendest, kannst du unter **Seitenfußzeile**
**Neue Fußzeile ausprobieren** aktivieren. Für den kompakten Abschluss
ohne Seitenfuß findest du **Neue Bankzeile ausprobieren** unter **Rechnungsabschluss**.
Erst beim Speichern übernimmst du die Änderung. Mit **Als neue Vorlage speichern**
behältst du die bisherige eigene Vorlage auch für andere Aussteller.

Das Design gilt für neue Exporte. Archivierte PDFs werden nicht nachträglich
umgestaltet. Layoutvorlagen werden im Datenordner in `invoice_designs.json`
gespeichert und beim Wechsel des Datenordners mitgenommen. Sie sind von den
Rechnungsvorlagen für wiederkehrende Kunden und Positionen getrennt.

## Mehrere Rechnungsaussteller

Über **Weitere Stammdaten anlegen** unten links in den Stammdaten kannst du weitere Profile
anlegen, etwa für deine freiberufliche Tätigkeit und eine Gesellschaft. Jedes Profil
hat eigene Stammdaten, Steuerangaben, Logo, Bankverbindungen, Rechnungsnummern und
ein eigenes Archiv. Der Profilname dient nur zur Unterscheidung in der App; auf der
Rechnung steht der in den Stammdaten hinterlegte Name. Die Kundenliste und deren
gespeicherte Positionen werden gemeinsam genutzt. Wenn du einen gespeicherten
Kunden umbenennst, bestätige den neuen Namen zuerst mit **Kunde speichern**.
Danach kannst du die Positionen unter dem neuen Namen speichern.

Unter **Stammdaten → Gesellschaftsangaben** kannst du für jeden Aussteller
Rechtsform, Sitz, Registergericht, Registernummer (z. B. `HRB 123456`) und die
vollständigen Namen der Geschäftsführung eintragen. Verwende für jede Person
eine eigene Zeile. Unter **Weitere rechtliche Angaben** ist Platz für Vorstand
und Aufsichtsratsvorsitz. Prüfe selbst, welche Angaben für deine Gesellschaft
erforderlich sind.

Im Seitenfuß stehen unter **Bankverbindung** bei einem IBAN-Konto der Reihe nach
Kontoinhaber, IBAN, Bank und BIC. Leere Felder und Spalten entfallen.

- **Kompakt** fasst Name, Anschrift und Kontaktdaten in einer Zeile zusammen,
  soweit der Platz reicht. Bankverbindung und Gesellschaftsangaben folgen jeweils
  in einer eigenen Zeile.
- **Zwei Spalten** zeigt Name, Anschrift, Kontaktdaten, Geschäftsführung sowie
  weitere Gesellschafts-, Register- und Steuerangaben linksbündig. Die Bankverbindung
  steht in der zweiten Spalte standardmäßig rechtsbündig. Wählst du unter
  **Bankverbindung · Textausrichtung** die Option **Linksbündig**, beginnen die
  Bankdaten an derselben Kante wie die linksbündigen Kontaktwerte oder Datumsangaben
  rechts im Briefkopf. Punkte (•) trennen zusammengehörige Angaben in einer Zeile.
  Wenn **Datumsangaben einzeln beschriften** aktiv ist, bleibt der Briefkopf beim
  Wechsel zur zweispaltigen Fußzeile an seiner Position. Lange Banknamen können
  umbrechen. Bei IBANs ab 25 Zeichen ohne Leerzeichen rückt bei Bedarf nur die
  Bankspalte nach links, damit die IBAN in eine Zeile passt.
  Nur bei dieser linksbündigen Anordnung kannst du **Bankdaten einzeln beschriften**
  aktivieren. Dann stehen die Beschriftungen links vor den Werten und die gemeinsame
  Überschrift entfällt. Standardmäßig ist diese Option aus.
- Bei **Drei Spalten** steht die Bankverbindung in der rechten Spalte. Ihre
  linke Kante ist bündig mit der Tabellenüberschrift **Menge** (auf Englisch
  **Qty**). Brauchen Einzelpreise oder Beträge breitere Spalten, folgt die
  Bankverbindung auf allen Seiten dem bisherigen Raster des Briefkopfs.
  Sind Gesellschaftsangaben vorhanden, stehen sie in der Mitte. Die Namen der
  Geschäftsführer folgen dort durch Kommas getrennt unter den Register- und
  Steuerangaben. Die Kontaktdaten stehen dann links unter der Anschrift,
  sonst in der Mitte.
- **Vier Spalten** gibt Geschäftsführung und Registerangaben je eine eigene Spalte.
  Sind **Geschäftsführung** und **Weitere rechtliche Angaben** leer, stehen in der
  zweiten Spalte die Kontaktdaten.

Ist der Seitenfuß ausgeschaltet, stehen die Gesellschaftsangaben einmal am
Rechnungsende unter der Grußformel und dem Namen des Ausstellers. Bei **Zwei Spalten**
nutzen sie die gesamte Breite unter den Bankdaten und der Grußformel.
**Kompakt** trennt die einzelnen Bankangaben mit Punkten (•).
Sehr lange Namenslisten können sich über mehrere Seiten erstrecken.

In der XML-Datei steht die Registernummer in BT-30, die übrigen Angaben in
BT-33. Die Beschriftungen folgen der Rechnungssprache. Deine Eingaben
bleiben in der Sprache, in der du sie erfasst hast. Leere Felder entfallen.

Solange nur ein Profil vorhanden ist, bleibt die Oberfläche wie gewohnt. Ab dem
zweiten Profil zeigt die Kopfzeile der Stammdaten den aktiven Rechnungsaussteller
als Auswahl. Sie bleibt auch bei eingeklappten Stammdaten bedienbar. Beim Wechsel
bleibt eine geöffnete Stammdatenansicht geöffnet.

Die vorhandenen Stammdaten und Rechnungen bilden automatisch das erste Profil;
bestehende Dateien werden dafür weder verschoben noch umgeschrieben. Weitere
Profile liegen unter `issuers/<Profil-ID>/seller.json` und
`issuers/<Profil-ID>/output/` im gemeinsamen Datenordner. Ein Datenordnerwechsel
nimmt alle Profile mit; abweichende Kopien desselben Profils im Ziel stoppen den
Umzug. Sichere immer den vollständigen Datenordner.

Ist der gespeicherte Ordner nicht erreichbar, sperrt eRechnung das Speichern.
Verbinde das Laufwerk wieder und klicke auf **Erneut versuchen**. Wenn du das
Archiv verschoben hast, wähle den vollständigen Datenordner mit dem Unterordner
`output` und klicke auf **Vorhandenes Archiv öffnen**. Dabei werden keine Dateien
kopiert oder zusammengeführt.

Die automatische Nummernfolge `JJJJ-NNN` läuft pro Aussteller unabhängig. Der
Vorschlag folgt der höchsten Nummer des laufenden Jahres aus gespeichertem Zähler
und Archiv dieses Profils. Bei einem neuen Profil beginnt er mit `JJJJ-001`;
existieren Rechnungen außerhalb dieses Archivs, trage beim ersten Erstellen die
passende nächste Nummer ein. Abweichende Nummernformate bleiben manuell
eingebbar. Archiv, CSV-Export, Vorlagen und Bezüge für Korrekturen beziehen sich
jeweils auf das ausgewählte Profil. Gespeicherte Originalrechnungen bleiben bei
späteren Änderungen an den Stammdaten unverändert.

Bei einer **neuen Anschrift oder einem geänderten Namen** die vorhandenen
Stammdaten bearbeiten. Die Identität des Profils und seine Nummernfolge ändern
sich dabei nicht; neue Belege verwenden die aktualisierten Angaben.

Ein Profilwechsel öffnet ein neues Rechnungsformular. Bei bereits eingetragenem
Kunden oder Positionen fragt die App vor dem Verwerfen nach. Jedes Fenster behält
seinen eigenen Aussteller. Bei mehreren aktiven Profilen kannst du unter dem
Profilnamen **Als Standard verwenden** wählen. Dieses Profil wird beim nächsten
App-Start ausgewählt; ein manueller Profilwechsel verändert den Standard nicht.
Die Auswahl liegt in `issuer_preferences.json` im Datenordner und wird beim Umzug
mitgenommen. Ohne Auswahl oder nach dem Löschen des Standards wird das erste
noch aktive Profil geöffnet. Profile lassen sich über ihren Profilnamen umbenennen.

**Löschen** erscheint erst ab zwei aktiven Profilen und steht unten rechts neben
**Stammdaten speichern**. Nach Bestätigung wird das Profil aus der normalen Auswahl
entfernt, etwa nach Stilllegung einer Firma. Seine Stammdaten und Nummernfolge
bleiben für spätere Stornos und Korrekturen erhalten und sind nicht mehr bearbeitbar.
Alte Fenster können das Profil nicht durch automatisches Speichern wiederherstellen.

**Aussteller reaktivieren** macht dasselbe Profil wieder auswählbar, mit seinen
bisherigen Stammdaten, Rechnungen und seiner Nummernfolge. Die Aktion steht im
Archiv und im Dialog **Weitere Stammdaten anlegen** zur Verfügung, auch für
entfernte Profile ohne Belege. Der bisherige Standardaussteller bleibt bestehen.
Fenster aus der Zeit vor dem Löschen müssen ihre Stammdaten neu laden, bevor sie
Änderungen speichern können. Ein bewusst neu angelegtes Profil bleibt unabhängig;
gleiche Namen oder Adressen führen nicht zu einer automatischen Zusammenlegung.

**Das Archiv bleibt erhalten.** In den Einstellungen hat das Archiv eine eigene
Aussteller-Auswahl. Entfernte Profile sind dort als
**Nur Archiv** gekennzeichnet. Ihre Rechnungen lassen sich ansehen, herunterladen,
prüfen und als CSV exportieren. Im Menü einer Rechnung mit vollständig gespeicherten
Formulardaten stehen **Storno erstellen** und **Korrektur erstellen** zur Verfügung.
Der Aussteller und der Originalbezug sind fest hinterlegt; normale Rechnungen und
Vorausrechnungen bleiben gesperrt. Positionsrabatte und die ursprünglichen
Leistungszeiträume werden übernommen; Rechnungsnummer und Ausstellungsdatum sind neu.
Bereits früher entfernte Profile können die Absenderdaten aus der ausgewählten
Originalrechnung übernehmen. PDF, XML und
gespeicherte Rechnungsdaten einschließlich der damaligen Absenderangaben bleiben
unverändert. Ein Wechsel des Archivs lässt den aktuellen Rechnungsentwurf und seinen
Aussteller unangetastet.

**Schutz vor veralteten Stammdaten:** Ein geöffnetes Formular merkt sich den
geladenen Stand. Hat ein anderes Fenster oder eine bereits eingetroffene
Synchronisation die Stammdaten inzwischen geändert, wird das Speichern abgewiesen.
Die App zeigt einen Hinweis und bietet **Aktuelle Stammdaten laden** an; der
Rechnungsentwurf bleibt dabei erhalten. Die Prüfung reserviert keine Rechnungsnummern.
Der Export wartet auf das Speichern und die Konfliktprüfung der Stammdaten.

Paralleles Schreiben auf mehreren Macs mit getrennten synchronisierten Kopien ist
weiterhin nicht abgesichert. Die lokalen Simulationen und der noch ausstehende Test
mit zwei echten Macs sind in [Mehrgeräte-Prüfung](multi-device-validation.md)
beschrieben.

## Sicherungen beim Update

Vor einem Update von **1.6.3 oder älter** schließe die App und kopiere den
vollständigen Datenordner auf ein zweites Laufwerk. Die automatische Sicherung
greift bei diesem ersten Wechsel erst beim Start der neuen Version, bevor diese
Rechnungsdaten bearbeitet oder unterbrochene Vorgänge fortsetzt.

Wenn **Datenordner prüfen** erscheint, vergleiche Pfad, Absender und letzte
Rechnungsnummer mit deinem bisherigen Bestand. Bestätige nur den richtigen
Ordner. Fehlt etwas, warte auf die Synchronisierung oder verbinde dein Laufwerk.
Kopiere beim Umzug auch versteckte Dateien wie `output/.erechnung-archive-id` mit.

Bei späteren Versionswechseln sichert eRechnung den vorhandenen Datenbestand beim
ersten Öffnen in der neuen Version. Wenn **Nach Updates suchen** eine neuere
Version findet, wird schon vor Anzeige des Downloadlinks eine geprüfte lokale
ZIP-Datei erstellt. Bei einem automatischen Hinweis öffnest du die Details und
wählst **Sicherung erstellen**, um den Downloadlink anzuzeigen. Der Hinweis allein
legt keine zusätzliche Kopie an. Den Speicherort siehst du unter **Einstellungen → App-Version**.

Wenn die Synchronisierung bestimmte Datei- oder Ordnerattribute ändert,
startet eRechnung automatisch bis zu zwei weitere Sicherungsversuche.
Bleibt der Fehler bestehen, warte, bis die Synchronisierung abgeschlossen
ist, und wähle **Sicherung erstellen**. Auch für die Installation direkt in
der Mac-App brauchst du eine geprüfte Sicherung.

- Unter macOS liegen die Kopien in `~/Library/Application Support/eRechnung/Backups`.
- Unter Windows liegen sie in `%LOCALAPPDATA%\eRechnung Beta\Backups`.

Die ZIP-Dateien enthalten vertrauliche Rechnungs- und Kundendaten im Klartext.
Schütze sie wie die Originale. Plane Platz für vollständige Kopien ein. Eine
Sicherung auf demselben Laufwerk schützt bei einem Defekt des Laufwerks nur
eingeschränkt. Sichere deinen Datenordner weiterhin regelmäßig separat.

Ist das Original nicht verfügbar, versuche zuerst, es wieder zu verbinden.
Bei **Sicherung als Kopie öffnen** prüft eRechnung die gewählte Sicherung und
öffnet sie in einem neuen Ordner. Das Original bleibt erhalten. Der alte
Speicherpfad aus der gesicherten Konfiguration wird nicht übernommen. Die
Kopie bleibt nach dem Neustart aktiv. Vergleiche vor dem nächsten Export
die letzten Belege und die nächste Nummer pro Absender mit den tatsächlich
versandten Rechnungen. Änderungen seit der Sicherung können fehlen.

## Änderungen bestätigen

Die App zeigt vor Änderungen bestehender Stammdaten, Kunden und gespeicherter
Positionen sowie vor Löschungen die betroffenen Daten und Folgen. Bestehende
Datensätze werden beim Tippen nicht mehr still überschrieben: Änderungen bleiben
bis zum ausdrücklichen Speichern im Formular. Neue Datensätze und unveränderte
Werte benötigen keine zusätzliche Bestätigung. Auch Kundenänderungen während der
Rechnungserzeugung werden vorher bestätigt.

Beim Kundenwechsel warnt die App vor ungespeicherten Änderungen. Abbrechen erhält
die Eingaben. Die Bestätigung gilt einmalig für fünf Minuten, für die aktuelle
Sitzung, Anfrage und den geprüften Datenstand. Geänderte oder wiederholte Anfragen
benötigen eine neue Bestätigung. Ohne JavaScript erscheint eine Bestätigungsseite.

Diese Bestätigung ist kein Nachweis eines menschlichen Bedieners und keine
Zugriffskontrolle gegen Programme mit direktem Datei- oder Bedienzugriff. Die
Prüfung und Schreiben verwenden die gemeinsame lokale Prozesssperre. Bestätigungen
sind an die laufende App gebunden; mehrere Macs bleiben unkoordiniert.

## Rechnungen überarbeiten oder korrigieren

Im Archiv öffnet **Bearbeiten und neu erzeugen** eine Auswahl: Ohne Häkchen führt
**Korrektur erstellen** zu einer neuen Rechnung mit neuer Nummer und Bezug auf das
Original. Nur wenn du bestätigst, dass die Rechnung noch nicht versendet oder
verbucht wurde, kannst du sie unter derselben Nummer überarbeiten.

Bei älteren Rechnungen ordnet eRechnung das Bankkonto anhand der damals
gespeicherten Ausstellerdaten zu. Fehlt das Konto oder ist die Zuordnung
unklar, wähle es vor dem Export erneut aus. Das gilt auch für Vorlagen und
Stornos. Ist kein Konto mehr hinterlegt, kannst du **Ohne Bankkonto** wählen.

Bei der Überarbeitung bleiben Nummer und Ausstellerdaten erhalten. Erst der
erfolgreich geprüfte Export ersetzt die aktuelle Fassung; die bisherigen PDF-,
XML- und Rechnungsdaten bleiben im Versionsverlauf gespeichert. Frühere PDF- und
XML-Dateien kannst du über **Versionsverlauf** im Archivmenü herunterladen oder
in der Desktop-App im Finder beziehungsweise Explorer anzeigen. Die
Nummernfolge wird dabei nicht erhöht. Rechnungen mit Versionsverlauf lassen sich
nicht über die App löschen. Die Funktion benötigt vollständige, von der App
gespeicherte Rechnungsdaten; einzelne importierte PDFs reichen nicht aus.

Bei einer XRechnung kannst du die unveränderte XML einzeln herunterladen,
auch wenn du im PDF Anmerkungen ergänzt hast. Für den ZIP-Download und das
gemeinsame Löschen prüft die App, ob PDF und XML zu derselben Rechnung gehören.
Fehlt dieser Nachweis oder wurde eine Datei verändert, stoppt die App den
Vorgang. Prüfe dann die Dateien im Archivordner. Bei älteren XRechnungen
ohne gespeicherten Dateinachweis zeigt die App nur das geprüfte XML an
und stellt auch im ZIP ausschließlich diese Datei bereit. Die PDF bleibt
im Archivordner erhalten.

Eine Korrektur lässt sich auch im Editor beginnen: Wähle die Belegart und die
Originalrechnung im Bezugsfeld. Eine bekannte Nummer lädt Kunde, Positionen,
Rabatte, Leistungszeiträume und ursprüngliche Fälligkeit. Ein zuvor nur aus dem
Rechnungsdatum abgeleitetes Leistungsdatum wird ausdrücklich übernommen, damit es
sich durch das neue Rechnungsdatum nicht ändert. Bei einem bereits ausgefüllten
Entwurf fragt die App vor dem Ersetzen. Externe Rechnungen bleiben manuell erfassbar.

## Archiv und CSV-Auswahl

Das Archiv zeigt zunächst das aktuelle Jahr. Über die Jahresauswahl lassen sich
ältere Jahre oder alle Jahre anzeigen. Bei mehreren Ausstellern führt **Alle
Aussteller** auch die Belege deaktivierter Profile zusammen; jede Rechnung zeigt
ihren Aussteller. Dateiaktionen bleiben an diesen Aussteller gebunden. Große
Archive werden in Seiten mit jeweils bis zu 100 Rechnungen angezeigt.

**Auswählen** blendet Checkboxen für einzelne Rechnungen, ganze Quartale und alle
Belege im gewählten Jahr-/Ausstellerfilter ein, auch auf anderen Seiten. Im Auswahlmodus markiert ein Klick auf die Rechnungszeile
(oder Enter/Leertaste auf der fokussierten Zeile) den Beleg; die Aktionsbuttons
bleiben separat bedienbar. **CSV exportieren** exportiert genau diese Auswahl
mit bis zu 10.000 Belegen pro Export. Beim
Sortieren und beim Seitenwechsel bleiben Auswahlmodus und markierte Rechnungen erhalten. Beim Wechsel
von Jahr oder Aussteller wird die Auswahl geleert. Ohne
Buchungsdaten bleibt eine Datei sichtbar, kann aber nicht als CSV ausgewählt werden.
Bei einem unvollständigen Archiv warnt die App vor der Auswahl. Auch **Alle
auswählen** erfasst nur verfügbare Rechnungen. Einzelne intakte Rechnungen
können weiterhin exportiert werden. Der Gesamt- und Zeitraumexport wird
abgebrochen, wenn im gewählten Archiv Rechnungen oder Ausstellerprofile fehlen
oder die App ein Profil nicht lesen kann.
Der Zeitraumexport erwartet gültige Daten im Format JJJJ-MM-TT, beginnend
mit dem früheren Datum.

Vor jedem CSV-Export werden die gespeicherten Buchungsdaten mit der tatsächlichen
Rechnungs-XML abgeglichen: bei ZUGFeRD mit dem eingebetteten XML, bei XRechnung
mit der eigenständigen XML. Abweichende Beträge, Kunde, Nummer, Datum, Währung
oder Belegart sowie fehlende oder unlesbare Daten brechen den gesamten Export
ab. Reine PDF-Metadatenänderungen verhindern den Export nicht, wenn die XML-Werte
weiterhin übereinstimmen. Eine erneute erfolgreiche XML-Prüfung repariert keine
Abweichung zwischen Rechnung und Buchungsdaten. Der CSV-Abgleich selbst ist keine
neue XSD-/Schematron-Prüfung und ändert den gespeicherten Prüfstatus nicht.
Beim Export per Datumsbereich erfolgt der Abgleich vor dem Filtern. Widersprüche
auch bei scheinbar außerhalb liegenden Belegen brechen den Export ab, damit ein
veraltetes gespeichertes Datum keine Rechnung unbemerkt ausschließt.

Ändern sich die Quelldateien während des Exports, wird keine CSV ausgegeben.
Nach einem Datenordnerwechsel muss eine ältere Archivansicht vor dem Export neu
geladen werden. Beim Sprachwechsel bleiben die Einstellungen mit ihren
Archivfiltern und ausgewählten Rechnungen geöffnet, auch wenn das Archiv gerade
nachlädt. In diesem Fall wird die noch sichtbare Ansicht wiederhergestellt.

Die Liste wird vor der Aufteilung auf Seiten insgesamt nach Erstellung, Nummer
oder Kunde sortiert. Die Quartalsauswahl erscheint nur im Auswahlmodus. Quartale richten
sich nach dem Rechnungsdatum; fehlt es bei einer älteren Datei, wird der angezeigte
Erstellungszeitpunkt verwendet. Ein Export aus der Ansicht **Alle Aussteller** enthält
eine zusätzliche Aussteller-Spalte. In der macOS-App werden solche Exporte im
Unterordner `exports` des Datenordners gespeichert und im Finder angezeigt.
Kann der Finder die gespeicherte CSV-Datei nicht anzeigen, nennt die App ihren
Speicherort. Du musst den Export in diesem Fall nicht wiederholen.
Beim Wechsel des Datenordners werden diese CSV-Dateien mitgenommen. Abweichende
gleichnamige CSV-Dateien im Zielordner brechen den Umzug ab; keine Datei wird
überschrieben. Die Originale werden erst nach erfolgreichem Kopieren und Speichern
des neuen Speicherorts entfernt. Vor und nach dem Kopieren prüft die App die
Rechnungsnummern jedes Ausstellers. Vorhandene Altkopien dürfen zusammen
umziehen oder bereits im Zielordner liegen. Entsteht durch den Umzug eine neue
Doppelbelegung, stoppt er. Kann die App die Nummer in einer
JSON-Datei nicht lesen, nennt sie dir die betroffene Datei.

## Rechnungsablage und Prüfstatus

PDF-Darstellung, Ausstellerverwaltung und Archivablage liegen in eigenständigen
internen Modulen. Vorschau und Erzeugung der App verwenden dieselbe Darstellung.
Es wird keine externe Agentenschnittstelle aktiviert.

Ein Beleg wird nur nach erfolgreicher XSD- und Schematron-Prüfung archiviert.
Fehlt die Prüfung oder schlägt sie fehl, zeigt die App die Fehler; Belegdateien,
Kundendaten und Rechnungsnummernstand bleiben unverändert.

Ist die Rechnung bereits erfolgreich archiviert, aber das anschließende Speichern
der Kundendaten scheitert, bleiben Erfolgsmeldung und Download verfügbar. Ein
separater Hinweis erklärt, dass nur die Kundendaten noch gespeichert werden müssen;
die Rechnung muss dafür nicht erneut ausgestellt werden.

Das Archiv zeigt einen grünen **✓ XML**-Chip, wenn die technische XML-Prüfung für die aktuelle
Datei mit den aktuellen Prüfregeln bestanden wurde. Der Tooltip nennt die Prüfung
gegen XSD und Geschäftsregeln sowie den
Prüfzeitpunkt und die geprüfte Datei (bei XRechnung die XML, sonst das PDF mit
eingebettetem XML). Geänderte Dateien oder Prüfregeln erhalten einen neutralen
Hinweis auf eine nötige Neuprüfung; fehlgeschlagene Prüfungen erscheinen rot.
Über **⋯ → Prüfen / Erneut prüfen** ist die manuelle Prüfung jederzeit möglich.
Altbelege ohne gespeichertes Prüfergebnis erhalten erst nach einer Prüfung einen
Status. Ein gewöhnliches App-Update ohne geänderte Prüfregeln setzt ihn nicht zurück.
Prüfergebnisse werden separat gespeichert; die Belegdateien bleiben unverändert.
Die erneute Archivprüfung berücksichtigt das Dateiformat: Eine PDF-Datei muss
das XML eingebettet enthalten, eine XML-Datei wird direkt geprüft. Auch das
hinterlegte Rechnungsprofil wird berücksichtigt: Eine XRechnung darf nicht durch
eine normale EN-16931-Datei ersetzt werden und danach wieder einen grünen Haken
erhalten. Profilabweichungen werden angezeigt; der gespeicherte Status ist an das
geprüfte Archivprofil gebunden. Beschädigte Prüfzeitpunkte werden ignoriert und
blockieren das Archiv nicht. Beim Umzug
in einen Datenordner mit identischen Belegen werden die separaten Prüfergebnisse
des aktiven Ordners übernommen; unterschiedliche Prüfzeitpunkte sind kein
Rechnungsdatenkonflikt. Abweichende Belege blockieren den Umzug weiterhin.

Kann ein Prüfergebnis nicht gespeichert werden, zeigt die App einen Hinweis.
Das aktuelle Ergebnis bleibt während der laufenden Sitzung auch nach Neuladen
sichtbar; ein nicht gespeicherter Erfolg erhält keinen grünen Haken. Die App
entfernt nach Möglichkeit den älteren Status. Ist auch das wegen fehlender
Schreibrechte unmöglich, gilt die Anzeige des neuen Ergebnisses nur bis zum
App-Neustart. Nach Beheben des Speicherproblems bitte erneut prüfen.

Die Nummer gehört weiterhin zu einem Aussteller. Eine identische Wiederholung
verwendet die ursprünglichen Dateien. Abweichende Inhalte mit derselben Nummer
werden abgewiesen; vorhandene Altbelege bleiben bestehen. Das Archiv wird nicht
umbenannt oder nachträglich bereinigt.

Die App stellt alle Dateien fertig, bevor sie das PDF als letzte Datei anzeigt.
Beim nächsten Schreibzugriff nimmt sie einen unterbrochenen Export wieder auf.
Dabei prüft sie, ob die Rechnungsnummer inzwischen anderweitig vergeben wurde.
Bei neuen Exporten prüft sie auch, ob die Ausstellerdaten noch übereinstimmen.
Bei Konflikten meldet die App die Änderung und lässt die Dateien unverändert.
Die Sperre koordiniert Prozesse dieser App-Version auf demselben Rechner. Sie
koordiniert keine unterschiedlichen Macs über Dropbox oder andere Cloud-Synchronisation
und macht das Arbeitsarchiv nicht revisionssicher.

## Steuerliche Behandlungen

| Auswahl | EN-16931-Code | Verwendung |
|---|---|---|
| Inland 19 % / 7 % | `S` | Normale Inlandsrechnung |
| Reverse Charge – EU B2B | `AE` | Leistung an EU-Unternehmen (USt-IdNr des Kunden nötig) |
| Reverse Charge – Drittland | `AE` | Dienstleistung an Nicht-EU-Unternehmer (§ 3a Abs. 2 UStG), 0 % mit Begründung |
| Nicht steuerbar – Drittland (ohne USt-IdNr) | `G` | Drittland-Kunde ohne USt-IdNr, 0 % mit Begründung |
| Kleinunternehmer § 19 | `E` | Keine USt nach § 19 UStG |

Bei den 0-%-Varianten wird der gesetzlich erforderliche **Begründungstext** automatisch in PDF und XML eingetragen.

**Eine Rechnung = ein Steuersatz.** Gemischte Steuersätze auf einer Rechnung werden derzeit nicht unterstützt. Kläre die passende Abbildung solcher Leistungen bei Bedarf mit deiner Steuerberatung.

## Hinweise

- Die deutsche E-Rechnungspflicht betrifft grundsätzlich **inländische B2B-Umsätze**. Übergangsfristen und Ausnahmen erläutert das [Bundesfinanzministerium](https://www.bundesfinanzministerium.de/Content/DE/FAQ/e-rechnung.html). Auch Rechnungen an ausländische Kunden lassen sich mit der App erzeugen.
- Dies ist ein Werkzeug, keine Steuerberatung. Die korrekte steuerliche Einordnung im Einzelfall liegt bei dir bzw. deinem Steuerberater.
- **Aufbewahrung / GoBD:** Dies ist ein **Rechnungs-Generator, kein revisionssicheres Archiv.** Der `output/`-Ordner ist eine Arbeitskopie — Dateien sind dort änder- und löschbar, es gibt kein Änderungsprotokoll. Bewahre deine Rechnungen **revisionssicher** dort auf, wo deine Buchhaltung liegt (z. B. DATEV/Steuerberater oder ein GoBD-konformes System). Beachte die jeweils geltenden Aufbewahrungsfristen nach [§ 14b UStG](https://www.gesetze-im-internet.de/ustg_1980/__14b.html) und [§ 147 AO](https://www.gesetze-im-internet.de/ao_1977/__147.html).

[KoSIT-Validator]: https://github.com/itplr-kosit/validator
