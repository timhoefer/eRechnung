# eRechnung – Development and releases

[Deutsch](development.de.md) · **English** · [Back to README](../README.en.md)

Complete setup and build instructions are in
[Download and installation](../README.en.md#download-and-installation).
Run the commands below from the repository root.

## Contents

- [Safe development test mode](#safe-development-test-mode)
- [macOS build and signing](#macos-build-and-signing)
- [Automated checks and releases](#automated-checks-and-releases)

## Safe development test mode

For manual tests, always use `ERECHNUNG_TEST_MODE=1 ./run.sh`.
The app defaults to port 5001 with a fresh temporary data folder and independent
invoice numbering. Production configuration is not loaded, the data folder cannot
be changed, and test data is removed on normal exit. Use fictional data only.
This is not an additional end-user setting. Automated tests already isolate app startup.

## macOS build and signing

The app bundles the Pango stack and SaxonC and stores its data under
`~/Library/Application Support/eRechnung` by default. The build automatically
checks native libraries, including after extracting the ZIP and copying the app
from the DMG. To check the finished downloads again:

```bash
.venv/bin/python scripts/check_macos_release.py --version "$(.venv/bin/python -c 'from version import __version__; print(__version__)')" \
  --archive dist/eRechnung.app.zip --dmg dist/eRechnung.dmg --unsigned
```

For a **signed and notarized** build, as provided in releases, the script supports
code signing and notarization through `SIGN_IDENTITY` and `NOTARY_PROFILE`.
This requires membership in the Apple Developer Program; see the header of
[`build_macos.sh`](../build_macos.sh) for details. The existing `run.sh` and
`start.command` launch methods remain available.

The bundle is built in a temporary local folder so synchronized project folders
cannot add Finder metadata to the signature. Downloads are copied to `dist/` only
after verification succeeds. The DMG has a fixed Finder layout with the app and an
Applications shortcut. Its light background is an editable vector file,
[`assets/dmg-background.svg`](../assets/dmg-background.svg).
[`scripts/build_dmg.py`](../scripts/build_dmg.py) renders it for standard and Retina
displays. Edit that script's configuration to change icon positions or window size.
The build does not require Finder or AppleScript automation.

![DMG background; Finder adds the app and Applications icons](../assets/dmg-background.svg)

## Automated checks and releases

### New-feature announcements

`whats_new.py` contains the curated “What's new in eRechnung” highlights in German
and English. The app displays the version from `version.py`. Update the `id` and
the text together when adding new highlights. For bug-fix releases, keep the
existing ID and set `auto_open` to `False`. The highlights then remain available
only from Settings. Omitting the field has the same effect. Set `auto_open: True`
only for selected major features. The 1.7.0 highlights on validation and
backups are available from Settings. Checking the data folder takes priority
on startup. Setting
`ANNOUNCEMENT = None` disables the dialog and menu entry entirely.

Read announcement IDs are stored in the app's local `config.json`, independently
of browser storage and the selected invoice folder. Initial folder selection takes
priority; announcements remain available through “What's new” in settings.

### Update priority

The app reads only the latest stable GitHub release. The tag `vX.Y.Z` is enough
for a normal notification. For important or critical fixes, append an HTML
comment containing a JSON array to the GitHub release notes. The following
example covers the fictional versions 2.0.0 and 2.0.1.

```text
<!-- erechnung-updates-v1
[
  {
    "from": "2.0.0",
    "before": "2.0.2",
    "severity": "critical",
    "de": "Beispielhinweis für die betroffenen Versionen.",
    "en": "Example notice for affected versions."
  }
]
-->
```

- `from` is the first affected version, `before` the first fixed version. Use X.Y.Z
  for both. The fixed version must be no later than the release.
- `important` displays an amber badge. `critical` adds a warning dialog. Include both
  languages, each with up to 600 plain text characters explaining the issue and
  recommended action.
- Carry forward relevant entries in later releases for users who skip updates.
  The first matching entry of the highest priority wins. The app reads up to
  50 entries and ignores invalid ones. A newer release still triggers a notice.
- Review the comment in the draft before publishing. Only app versions that
  already include this feature can display notices. The app never installs an
  update automatically or changes existing invoices during the check.

### Preparing signed desktop updates

Downloads stay disabled until signing is configured. Update notices work independently.

1. Before distributing an enabled build, independently verify and pin the Ed25519
   public key (32 bytes, Base64) in `update_packages.PUBLIC_KEY`. Keep the encrypted
   private key outside the repository and the app. Plan a transition release signed
   with the existing key before rotating it.
2. Check the version, changelog, feature announcements and both languages of the
   notices. Review affected versions, recommended actions and previous critical warnings.
3. Validate the final signed, notarized macOS bundle in `eRechnung.app.zip`.
   Only include Windows once the tested CI build signs both the app and installer
   with Authenticode. `scripts/build_windows.ps1` supports
   `-SigningCertificateThumbprint` and `-TimestampServer`. The current CI artifacts
   are unsigned. Keep the existing exact artifact checks.
4. Sign locally, using environment variables for the version and external PEM path.
   For a signed Windows build, supply `--windows` and the installer in both commands.

```sh
python -m scripts.prepare_update --version "$VERSION" --previous-notes previous.md \
  --notes draft.md --macos dist/eRechnung.app.zip --private-key "$KEY_PATH" --output signed.md
python -m scripts.prepare_update --version "$VERSION" --previous-notes previous.md \
  --notes signed.md --macos dist/eRechnung.app.zip --require-signed
```

5. Copy the full text including metadata comments into the draft. After the final
   edit, repeat the `--require-signed` check with the actual draft text and downloaded
   assets. **Release verification** does not currently run this check. The signature covers
   the version, platforms, filenames, sizes and SHA-256 digests. The CLI separately
   checks notices. Native checks and release approval remain necessary.
6. Before rollout, exercise signed test installations on both platforms, including
   cancellation, insufficient permissions and recovery. macOS retains the previous
   bundle in `.eRechnung-backup-<version>-<random>/eRechnung.app` next to the app.
   For manual recovery, quit the app and verify the backup before restoring it.
   An interruption can leave either version in a `.eRechnung-stage-` directory.
   Treat it as a backup only after the exchange and rename have succeeded.

### Checks

Pull requests and pushes to `main` run Python tests, including actual PDF generation
and XSD and Schematron validation, plus JavaScript tests, Ruff and mypy. Integration
tests cover ZUGFeRD and XRechnung in both German and English. Missing PDF or SaxonC
dependencies are errors in CI. Chromium on Linux and WebKit on macOS exercise
the editor and archive navigation using fictional data in temporary folders.
The WebKit job selects tests with `-m browser`, including those using the Playwright
`browser` fixture indirectly through fixtures such as `live_page`. Tests that rely
on Chromium DevTools commands run only on Chromium.

Missing browser dependencies fail CI. Locally, `ERECHNUNG_BROWSER_CHANNEL=chrome`
uses an installed Chrome. Browser tests are skipped when the browser is missing
unless `ERECHNUNG_REQUIRE_BROWSER=1` is set.

An additional Apple Silicon job on `macos-15` builds the app. It checks the version
and runs the self-test in the bundle, after ZIP extraction, and after copying from
the DMG. These CI builds require no Apple credentials and are not signed releases.
The self-test uses a temporary data folder from the moment the app is loaded.

For local checks:

```bash
.venv/bin/python -m pip install -r requirements.txt -r requirements-dev.txt -r requirements-browser.txt pypdf==6.12.2
.venv/bin/python -m playwright install chromium webkit
ERECHNUNG_REQUIRE_INTEGRATION=1 ERECHNUNG_REQUIRE_BROWSER=1 .venv/bin/python -m pytest -q
ERECHNUNG_REQUIRE_INTEGRATION=1 ERECHNUNG_REQUIRE_BROWSER=1 ERECHNUNG_BROWSER_ENGINE=webkit .venv/bin/python -m pytest -q -m browser
./build_macos.sh
```

When building with `NOTARY_PROFILE`, the script checks Apple access before cleaning
and building. After signing and notarization, it also verifies the Developer ID
signature, stapled notarization ticket and Gatekeeper assessment, including for
the extracted ZIP and app copied from the DMG. The DMG itself is also signed,
notarized and checked. Missing notarization is an error.

### Prepare and verify a release draft

Update the version, changelog and release notes, then push the release commit
to a branch. Build the downloads from that exact commit. For a new version,
you can create the draft before creating the Git tag. The `--target` option
pins the draft to the current commit. List the DMG download before the ZIP
alternative in the release notes.

```bash
TAG="v$(.venv/bin/python -c 'from version import __version__; print(__version__)')"
gh release create "$TAG" --draft --target "$(git rev-parse HEAD)" --notes-file "release-notes/$TAG.md" \
  'dist/eRechnung.dmg#macOS – DMG (recommended)' \
  'dist/eRechnung.app.zip#macOS – ZIP (alternative)'
```

Add the Windows files as described below. Under **Actions → Release verification
→ Run workflow**, enter the intended tag and the Windows run ID. Leave the
publish-after-checks option disabled (`publish=false`) until the release is
approved. If the Git tag does not yet exist, the workflow checks the draft’s
target commit. If the tag already exists, the workflow checks the tagged commit.

The workflow checks version numbers, the changelog, signatures, notarization
and self-tests for the uploaded files. New releases must include `eRechnung.dmg`
and `eRechnung.app.zip`. Older source versions without a DMG build can still be
verified with only their ZIP. Apple certificates and passwords do not need to
be stored in GitHub for this check.

### Windows beta in the shared release

From 1.4.0, Windows files use the same release tag as the macOS downloads.
Windows remains **beta**; the app name, installer filename and separate data folder
retain that designation. The shared release is not marked as a pre-release because
the macOS version is stable.

Before publishing, also:

1. Run **Windows Beta** on the final release commit with full Windows 10/11
   validation enabled. A successful run before changing the version is insufficient.
   All installation checks, including both client VMs, must succeed.
2. Use **eRechnung-Windows-x64-Beta** from that exact run. Verify the source commit,
   app version and installer SHA-256 checksum. Do not rename an older installer or
   upload the upgrade baseline or UI test tools.
3. Add the tested installer, its `.exe.sha256` and `README-Beta.txt` to the shared
   release draft. For 1.7.0 the installer is named
   `eRechnung-1.7.0-windows-x64-beta.1-setup.exe`. Download labels and release notes
   must explicitly say **Windows Beta**.
4. In **Release verification**, enter the numeric ID from the run URL
   `…/actions/runs/<ID>` in `windows_run_id`. The workflow checks the commit,
   build and all five installation tests. It verifies the SHA-256 hashes of the
   artifact and installer and compares all three Windows files with the draft.

Leave the run ID blank for a macOS-only check. From 1.4.0, publishing requires
the run ID and explicit selection of the publish-after-checks option. The SHA-256
hashes of all five downloads must still match immediately before publication.
