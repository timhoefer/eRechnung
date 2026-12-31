"""Kuratierte Neuerungen. ID nur bei neuen Hinweisen ändern, nicht pro Build.

Die angezeigte Version stammt aus version.py; die ID bleibt bei Patch-Releases
gleich, damit bereits gelesene Hinweise nicht erneut erscheinen. Nur für größere
Feature-Releases auto_open ausdrücklich auf True setzen; sonst bleiben Hinweise
manuell erreichbar. ANNOUNCEMENT = None deaktiviert auch den Menüeintrag.
"""
from typing import Any

ANNOUNCEMENT: dict[str, Any] | None = {
    "id": "invoice-checks-and-archive-backup",
    "auto_open": False,
    "items": [
        {
            "icon": "check",
            "title": {"de": "Einheitliche Prüfungen", "en": "Consistent checks"},
            "text": {
                "de": "Formular, Vorschau und Export prüfen Preise, Rabatte und Anzahlungen einheitlich. Fehlt bei einer Position der Einzelpreis, bleibt die Summe vorläufig.",
                "en": "The form, preview and export share checks for prices, discounts and prepayments. If a line item is missing its unit price, the draft marks the total as provisional.",
            },
        },
        {
            "icon": "invoice",
            "title": {"de": "Sicherung beim Update", "en": "Backup on update"},
            "text": {
                "de": "Beim ersten Öffnen deiner bisherigen Daten legt eRechnung eine lokale Sicherung an. Wenn der Archivordner fehlt oder gewechselt hat, prüfe den Speicherort, bevor du weiterarbeitest.",
                "en": "When you first open your existing data, eRechnung creates a local backup. If the archive is missing or has changed, check its location before continuing.",
            },
        },
        {
            "icon": "archive",
            "title": {"de": "Ältere Belege erneut prüfen", "en": "Recheck older invoices"},
            "text": {
                "de": "„Prüfregeln geändert“ bedeutet, dass die letzte Prüfung nach älteren Regeln erfolgte. Du kannst im Archiv erneut prüfen. PDF und XML bleiben dabei unverändert.",
                "en": "If the validation rules have changed since the last check, you can run the check again in the archive. Your PDF and XML files stay unchanged.",
            },
        },
    ],
}
