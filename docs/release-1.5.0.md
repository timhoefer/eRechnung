# Freigabestand 1.5.0

Stand: 7. Dezember 2026. **Vorbereitet, nicht zur Veröffentlichung freigegeben.**
Der Nutzer übernimmt Praxistest und gestalterische Abnahme. Erst nach seiner
Abnahme dürfen Merge, Release-Tag und Veröffentlichung erfolgen.

## Versionsnummer, Release-Texte und Dokumentation

- [x] `version.py` auf 1.5.0 gesetzt; Anzeige und macOS-Paket lesen dieselbe Quelle.
- [x] [Änderungsprotokoll](../CHANGELOG.md) und [Release-Texte DE/EN](../release-notes/v1.5.0.md) vorbereitet.
- [x] Neuigkeiten in der App auf den Designer umgestellt, mit eigener einmalig angezeigter Hinweis-ID.
- [x] README, Bedienungsanleitungen und Entwicklungshinweise auf den aktuellen Designer abgestimmt; Windows bleibt Beta.
- [x] 39 vorhandene Tests für Neuigkeiten und Release-Prüfungen bestanden; Ruff und `git diff --check` ohne Befund.
- [x] Native Test-App aus aktuellem Quellstand gestartet; neue Hinweise mit Version 1.5.0 sichtbar, Designer geöffnet.

Download-Links in diesem Release-Zweig zeigen bereits auf die geplanten Dateien
unter `v1.5.0`. Sie werden erst mit der späteren Veröffentlichung nutzbar.

## VoiceOver

**Offen – kein bestandener VoiceOver-Test.**

Der erneute Versuch verwendete eine frische native Test-App mit WKWebView und zwei
fiktiven Ausstellern, gestartet über `scripts/preview_designer.py --multi-issuer`.
Produktive Rechnungsdaten wurden nicht verwendet. VoiceOver wurde über die
macOS-Bedienungshilfen eingeschaltet; der laufende VoiceOver-Prozess wurde bestätigt.
Die Fernsteuerung konnte jedoch den Beschriftungsbereich und die tatsächlichen
Ansagen nicht zuverlässig erfassen. Der Zugriff auf VoiceOver endete wiederholt
mit Zeitüberschreitungen; beim Beschriftungsprozess brach die Verbindung ab.

Die auslesbaren Beschriftungen, Tab-Auswahlzustände und Schaltflächen im nativen
Designer sind lediglich eine Prüfung der Bedienungshilfen-Schnittstelle. Sie
belegen weder die gesprochenen Ansagen noch eine erfolgreiche VoiceOver-Navigation.
Die vorhandenen Tastaturtests ersetzen diesen Nachweis ebenfalls nicht.

Abschließend war VoiceOver wieder **aus**. Die vorübergehend deaktivierte Option
„Willkommensfenster anzeigen, wenn VoiceOver startet“ wurde auf ihren ursprünglichen
Zustand **ein** zurückgesetzt und kontrolliert.

Für die Abnahme fehlen beobachtete VoiceOver-Ansagen und Bedienung für:

- Designer öffnen, Tabs und Aussteller wechseln; Auswahlzustände verständlich ansagen.
- Bereiche öffnen/zurück, Schrift und Farbe ändern, Rückgängig/Wiederholen.
- Vorschau-Einstellungen, Logo-Upload und Dateidialog abbrechen.
- Eigene Vorlage speichern, erneut öffnen und Löschbestätigung abbrechen; Fokus zurückgeben.
- Ungespeicherte Änderungen abbrechen/verwerfen, Designer schließen und zum Auslöser zurückkehren.

## Vor einer Veröffentlichung noch erforderlich

- [ ] VoiceOver-Test erfolgreich nachholen; keinen Erfolg aus dem vorliegenden Versuch ableiten.
- [ ] Praxistest und gestalterische Abnahme durch den Nutzer, einschließlich Klar/Kompakt/Editorial.
- [ ] Vollständige CI des finalen Release-Commits einschließlich PDF/XML- und Browser-Prüfungen erfolgreich.
- [ ] macOS-Dateien aus genau diesem Stand erstellen, signieren, notarisieren und beide Downloads prüfen.
- [ ] Windows-Beta aus genau diesem Stand mit vollständigen Windows-10/11-VM-Prüfungen einschließlich Upgrade testen; Version und Prüfsumme abgleichen.
- [ ] Erst nach ausdrücklicher Abnahme Release veröffentlichen; keine älteren Pakete umbenennen.

Der Release-Entwurf enthält keine Aussage, dass diese noch offenen Prüfungen
bereits bestanden oder die Download-Dateien bereits erstellt wurden.
