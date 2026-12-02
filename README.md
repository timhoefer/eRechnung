# eRechnung website

Public landing page: https://timhoefer.github.io/eRechnung/
English: https://timhoefer.github.io/eRechnung/en/

This `gh-pages` branch contains the static website. GitHub Pages publishes the
branch root automatically after each push; no build or package installation is needed.

## Editing

- `index.html`: German content.
- `en/index.html`: English content.
- `styles.css`, `theme.js`, `preview.js`, `app.js`: shared styles and behavior.
- `assets/`: app and invoice screenshots with example data, icons and fonts.

Keep both language versions in sync. Paths are relative so the pages also work
under the `/eRechnung/` project path. Canonical, language-alternate and social
image URLs use the public GitHub Pages address.

The theme switch follows the system until changed and saves `erechnung-theme`
locally. The invoice reveal follows scrolling and respects reduced-motion settings.
There are no analytics or external font requests. IBM Plex Sans is distributed
under the license in `assets/fonts/OFL.txt`.

## Preview

Run `python3 -m http.server 51712 --bind 127.0.0.1` from this directory, then open
http://127.0.0.1:51712/ (German) or http://127.0.0.1:51712/en/ (English).

## Updating a release

DMG and ZIP links in both HTML pages use GitHub's `releases/latest/download/`
URLs, so they automatically follow the latest published release. Keep the asset
names `eRechnung.dmg` and `eRechnung.app.zip` unchanged when publishing releases.
The Mac release notes link also opens the latest stable release.

Windows buttons link directly to the separately published Windows beta installer.
For a new Windows beta, update the two installer links in each language page to
the verified release asset; do not use `releases/latest` for prereleases. Keep
the beta label and unsigned-installer instructions aligned with that release.
Manual installation links point to the matching language's README.

Do not commit production invoice data, credentials or local app settings to this branch.
