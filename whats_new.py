"""Kuratierte Neuerungen. ID nur bei neuen Hinweisen ändern, nicht pro Build.

Die angezeigte Version stammt aus version.py; die ID bleibt bei Patch-Releases
gleich, damit bereits gelesene Hinweise nicht erneut erscheinen. Nur für größere
Feature-Releases auto_open ausdrücklich auf True setzen; sonst bleiben Hinweise
manuell erreichbar. ANNOUNCEMENT = None deaktiviert auch den Menüeintrag.
"""
from typing import Any

ANNOUNCEMENT: dict[str, Any] | None = {
    "id": "invoice-corrections-and-order-reference",
    "auto_open": True,
    "items": [
        {
            "icon": "archive",
            "title": {"de": "Korrekturen direkt aus dem Archiv", "en": "Create corrections from the archive"},
            "text": {
                "de": "Starte über das Rechnungsmenü eine Korrektur. Kundendaten, Positionen und Leistungszeiträume werden übernommen – mit neuer Rechnungsnummer und Bezug zum Original.",
                "en": "Start a correction from an invoice’s menu. Customer details, line items and service periods are prefilled, with a new invoice number and a reference to the original.",
            },
        },
        {
            "icon": "invoice",
            "title": {"de": "Tippfehler vor dem Versand beheben", "en": "Fix typos before sending"},
            "text": {
                "de": "Bestätige im Archiv, dass die Rechnung noch nicht versendet oder verbucht wurde. Dann kannst du sie mit derselben Nummer neu erzeugen. Die vorherige Fassung bleibt im Versionsverlauf erhalten.",
                "en": "Confirm in the archive that the invoice has not been sent or booked. You can then regenerate it with the same number. The previous version stays in the version history.",
            },
        },
        {
            "icon": "invoice",
            "title": {"de": "Bestellnummer separat ergänzen", "en": "Add a separate purchase order number"},
            "text": {
                "de": "Ergänze bei Bedarf eine Bestellnummer (BT-13) direkt im Formular. Sie bleibt von der Käuferreferenz (BT-10) getrennt und wird bei Korrekturen übernommen.",
                "en": "Add a purchase order number (BT-13) directly in the form when needed. It stays separate from the buyer reference (BT-10) and is carried over to corrections.",
            },
        },
    ],
}
