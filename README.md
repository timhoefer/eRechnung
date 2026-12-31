# eRechnung website

Public landing page: https://timhoefer.github.io/eRechnung/
English: https://timhoefer.github.io/eRechnung/en/

This `gh-pages` branch contains the static website. GitHub Pages publishes the
branch root automatically after each push; no build or package installation is needed.

## Editing

- `index.html`: German content.
- `en/index.html`: English content.
- `security.html` and `en/security.html`: download signatures and app privacy.
  Keep the anchors `#code-signing-policy` and `#privacy` identical across languages.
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
The release notes links identify the shared release explicitly; update their
version labels and URLs in both languages when a new release is published.

Windows buttons link directly to the verified Windows beta installer. From 1.4.0,
macOS and Windows share one release page, with Windows still explicitly marked
beta in its own section. For a new Windows beta, update the two installer links
in each language page to the verified release asset. Keep the beta label and
unsigned-installer instructions aligned with that release. Publish the release
and verify its public downloads before deploying these links.
Manual installation links point to the matching language's README.

Check both security pages against the actual release files and network behaviour.
Link to the “Code signing policy” from the release notes as well. Only credit
SignPath as the signing service after verifying the first signed Windows release.
Follow the [Foundation's policy](https://signpath.org/terms) for the attribution,
project roles and privacy link. Keep unsigned historical downloads clearly labelled.

Do not commit production invoice data, credentials or local app settings to this branch.
