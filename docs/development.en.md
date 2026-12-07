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
and English. Update the `id` and short descriptions together. The displayed version comes
automatically from `version.py`.
Set `auto_open: True` **only for selected major feature releases**. For smaller
features and fixes, keep it `False`; omitting the field also makes the dialog
manual-only. A new ID or version alone does not open it automatically. The invoice
designer highlights in 1.5.0 appear automatically once. `ANNOUNCEMENT = None`
disables both the dialog and menu entry entirely.

Read announcement IDs are stored in the app's local `config.json`, independently
of browser storage and the selected invoice folder. Initial folder selection takes
priority; announcements remain available through “What's new” in settings.

### Checks

Pull requests and pushes to `main` run Python tests, including actual PDF generation
and XSD and Schematron validation, plus JavaScript tests, Ruff and mypy. Integration
tests cover ZUGFeRD and XRechnung in both German and English. Missing PDF or SaxonC
dependencies are errors in CI. Chromium tests also exercise the real editor and
archive navigation using only temporary, fictional data. Missing browser
dependencies fail CI. Locally, `ERECHNUNG_BROWSER_CHANNEL=chrome` uses an installed
Chrome; without the optional browser installation, browser tests are skipped
unless `ERECHNUNG_REQUIRE_BROWSER=1` is set.

An additional Apple Silicon job on `macos-15` builds the app. It checks the version
and runs the self-test in the bundle, after ZIP extraction, and after copying from
the DMG. These CI builds require no Apple credentials and are not signed releases.
The self-test uses a temporary data folder from the moment the app is loaded.

For local checks:

```bash
.venv/bin/python -m pip install -r requirements.txt -r requirements-dev.txt -r requirements-browser.txt pypdf==6.12.2
.venv/bin/python -m playwright install chromium
ERECHNUNG_REQUIRE_INTEGRATION=1 ERECHNUNG_REQUIRE_BROWSER=1 .venv/bin/python -m pytest -q
./build_macos.sh
```

When building with `NOTARY_PROFILE`, the script checks Apple access before cleaning
and building. After signing and notarization, it also verifies the Developer ID
signature, stapled notarization ticket and Gatekeeper assessment, including for
the extracted ZIP and app copied from the DMG. The DMG itself is also signed,
notarized and checked. Missing notarization is an error.

The manually triggered **Release verification** GitHub workflow checks already
uploaded release files, including drafts: tag, source version, changelog, app
version, signature, notarization and self-test. Enter the tag under
**Actions → Release verification → Run workflow**. The optional publish-after-checks
setting publishes the draft only after every check passes. Both download checksums
are compared again before publishing. New releases must include `eRechnung.dmg`
and `eRechnung.app.zip`. Older source versions without a DMG build can still be
verified with only their ZIP. Release notes put the DMG download before the ZIP
alternative. Without the publish option, the workflow only verifies.
Apple certificates and passwords do not need to be stored in GitHub for this check.

To prepare a draft release, upload both files after updating the version and release notes:

```bash
TAG="v$(.venv/bin/python -c 'from version import __version__; print(__version__)')"
gh release create "$TAG" --verify-tag --draft --notes-file release-notes.md \
  'dist/eRechnung.dmg#macOS – DMG (recommended)' \
  'dist/eRechnung.app.zip#macOS – ZIP (alternative)'
```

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
   release draft. For 1.5.0 the installer is named
   `eRechnung-1.5.0-windows-x64-beta.1-setup.exe`. Download labels and release notes
   must explicitly say **Windows Beta**.

**Release verification** automatically checks the macOS files. Windows run results
and the uploaded Windows files' match with the tested artifact must also be verified
before enabling the publish option. The old Windows publishing workflow pinned to
1.3.2 is not used for this release.
