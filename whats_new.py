"""Kuratierte Neuerungen. ID nur bei neuen Hinweisen ändern, nicht pro Build.

Die angezeigte Version stammt aus version.py; die ID bleibt bei Patch-Releases
gleich, damit bereits gelesene Hinweise nicht erneut erscheinen. Nur für größere
Feature-Releases auto_open ausdrücklich auf True setzen; sonst bleiben Hinweise
manuell erreichbar. ANNOUNCEMENT = None deaktiviert auch den Menüeintrag.
"""
from typing import Any

ANNOUNCEMENT: dict[str, Any] | None = {
    "id": "invoice-designer",
    "auto_open": True,
    "items": [
        {
            "icon": "invoice",
            "title": {"de": "Rechnungen selbst gestalten", "en": "Design your invoices"},
            "text": {
                "de": "Öffne Anpassen in der Live-Vorschau. Wähle Original, Klar, Editorial oder Kompakt und passe Schrift, Farben, Abstände und einzelne Rechnungsbereiche an.",
                "en": "Open Customize in the live preview. Choose Original, Clear, Editorial or Compact, then adjust fonts, colors, spacing and individual invoice sections.",
            },
        },
        {
            "icon": "archive",
            "title": {"de": "Eigene Vorlagen für jeden Aussteller", "en": "Your own templates for each issuer"},
            "text": {
                "de": "Speichere dein Design als benannte Vorlage und ordne es einem oder mehreren Ausstellern zu. Das Logo verwaltest du in den allgemeinen Einstellungen des Designers; es gehört weiterhin zum Aussteller.",
                "en": "Save your design as a named template and assign it to one or more issuers. Manage the logo in the designer’s general settings; it still belongs to the issuer.",
            },
        },
        {
            "icon": "invoice",
            "title": {"de": "Seitenumbrüche direkt prüfen", "en": "Check page breaks as you design"},
            "text": {
                "de": "Die Vorschau zeigt dieselben Seitenumbrüche wie das PDF. Probiere kurze und lange Beispiele aus, springe per Klick in einen Bereich und nimm Änderungen zurück. Archivierte Rechnungen bleiben unverändert.",
                "en": "The preview shows the same page breaks as the PDF. Try short and long examples, click a section to edit it and undo changes. Archived invoices remain unchanged.",
            },
        },
    ],
}
