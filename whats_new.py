"""Kuratierte Neuerungen. ID nur bei neuen Hinweisen ändern, nicht pro Build.

Die angezeigte Version stammt aus version.py; die ID bleibt bei Patch-Releases
gleich, damit bereits gelesene Hinweise nicht erneut erscheinen. Nur für größere
Feature-Releases auto_open ausdrücklich auf True setzen; sonst bleiben Hinweise
manuell erreichbar. ANNOUNCEMENT = None deaktiviert auch den Menüeintrag.
"""
from typing import Any

ANNOUNCEMENT: dict[str, Any] | None = {
    "id": "optional-update-checks-and-appearance",
    "auto_open": False,
    "items": [
        {
            "icon": "check",
            "title": {"de": "Nach Updates suchen", "en": "Check for updates"},
            "text": {
                "de": "Mit deiner Zustimmung sucht eRechnung beim Start auf GitHub nach Updates, höchstens einmal in 24 Stunden. Unter „Einstellungen → App-Version“ kannst du die Prüfung ausschalten oder selbst starten.",
                "en": "With your permission, eRechnung checks GitHub for updates on startup at most once every 24 hours. Go to Settings → App version to turn off automatic checks or check manually.",
            },
        },
        {
            "icon": "archive",
            "title": {"de": "Updates installieren", "en": "Install updates"},
            "text": {
                "de": "Auf dem Mac kannst du künftige Updates automatisch laden lassen. Die Installation startet nach deiner Bestätigung beim Beenden der App. Für die Windows-Beta lädst du den Installer selbst von der Website.",
                "en": "On Mac, you can turn on automatic downloads for future updates. Once you confirm, installation starts when you quit the app. For Windows Beta, download the installer from the website and run it yourself.",
            },
        },
        {
            "icon": "globe",
            "title": {"de": "Sprache und Darstellung", "en": "Language and appearance"},
            "text": {
                "de": "Über den Globus oben rechts wählst du die App-Sprache. Mit Sonne und Mond wechselst du zwischen Hell- und Dunkelmodus. Die App merkt sich den gewählten Farbmodus.",
                "en": "Use the globe at the top right to choose the app language. Use the sun and moon to switch between light and dark mode. The app remembers your light or dark mode preference.",
            },
        },
    ],
}
