"""Kuratierte Neuerungen. ID nur bei neuen Hinweisen ändern, nicht pro Build.

Die angezeigte Version stammt aus version.py; die ID bleibt bei Patch-Releases
gleich, damit bereits gelesene Hinweise nicht erneut erscheinen. Nur für größere
Feature-Releases auto_open ausdrücklich auf True setzen; sonst bleiben Hinweise
manuell erreichbar. ANNOUNCEMENT = None deaktiviert auch den Menüeintrag.
"""
from typing import Any

ANNOUNCEMENT: dict[str, Any] | None = {
    "id": "invoice-currency-search",
    "auto_open": False,
    "items": [
        {
            "icon": "globe",
            "title": {"de": "Währung suchen", "en": "Find a currency"},
            "text": {
                "de": "Suche nach Name, Kürzel oder Symbol, etwa „Euro“, „EUR“ oder „€“. Bei „$“ wählst du die gewünschte Dollarwährung aus.",
                "en": "Search by name, code or symbol, such as Euro, EUR or €. Enter $ to choose among several dollar currencies.",
            },
        },
        {
            "icon": "archive",
            "title": {"de": "Letzte Währung übernehmen", "en": "Use the last currency"},
            "text": {
                "de": "Hast du für einen gespeicherten Kunden zuletzt eine andere Währung verwendet, kannst du sie im Kundenbereich übernehmen.",
                "en": "If you last invoiced a saved customer in a different currency, you can apply it in the customer section.",
            },
        },
        {
            "icon": "check",
            "title": {"de": "Währungswechsel bestätigen", "en": "Confirm a currency change"},
            "text": {
                "de": "Bei vorhandenen Preisen, festen Rabatten oder Anzahlungen fragt eRechnung vor dem Wechsel nach. Die App rechnet Beträge nicht um.",
                "en": "If you have entered prices, fixed discounts or advance payments, eRechnung asks before changing the currency. It does not convert amounts.",
            },
        },
    ],
}
