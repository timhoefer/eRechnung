# Security Policy

Tim Höfer actively maintains eRechnung as an independent personal project.
Support, response times and future maintenance are not guaranteed.

## Reporting a vulnerability

Please report security issues **privately**, not via public issues:

- Preferred: GitHub → **Security → Report a vulnerability** (private advisory).

Include the affected version or commit, steps to reproduce the issue and
its impact. Use fictional examples. Leave out real invoices, customer records,
bank details and backup files.

## Code signing policy

The [1.7.2 release](https://github.com/timhoefer/eRechnung/releases/tag/v1.7.2)
includes a signed and notarized macOS app and disk image. The Windows beta
installer for that release is **unsigned**.

Starting with 1.7.1, supported macOS installations can verify future updates
using a built-in Ed25519 public key. Before exchanging the apps, eRechnung
checks the signed package metadata, the ZIP digest, the app version, the
Developer ID team and the Gatekeeper assessment.

To update on Windows, download the installer from the
[project website](https://timhoefer.github.io/eRechnung/en/#download),
close eRechnung and run the installer manually. Windows may show a warning.

## Local processing and network requests

Invoice creation and XML validation work offline. The local web server binds
to `127.0.0.1`. Version checks do not send invoice, customer, bank or company
data. The services receiving the requests can see the caller's IP address.

- In **1.7.0**, checking for app updates contacts GitHub on request. Opening
  settings, the archive or the validation page may automatically query PyPI
  for the latest version of the drafthorse library.
- Starting with **1.7.1**, the PyPI check requires a click. Automatic
  GitHub checks require opt-in and run at most once every 24 hours. Manual
  checks remain available. On supported macOS installations, automatic downloads require a
  separate opt-in. The requested file reveals the target platform and
  version to GitHub and its download servers. Installation requires confirmation.
- On Windows, the installer may contact Microsoft to install the WebView2
  runtime if it is missing.

See the [update settings](docs/user-guide.en.md#updates) for details.

## Scope notes

- The app is intended to run **only on the local machine**. Do not expose it on a
  network or the internet — it has no authentication.
- Built-in protections: Host-header allowlist + Origin/Referer checks (CSRF /
  DNS-rebinding), input validation, a hardened XML parser, and an upload size limit.
- The Werkzeug debugger is **off** by default (only `FLASK_DEBUG=1` enables it) and
  must never be enabled on a shared machine.

## Data at rest

The app stores invoice data **unencrypted** in the configured data folder.
Protect local [update backups](docs/user-guide.en.md#update-backups) as well.
The ZIP archives contain unencrypted copies of sensitive data.

- `seller.json`, `customers.json` — your master data and saved customers.
- `output/` — invoice PDFs, separate XML files for XRechnung, saved revisions
  and JSON sidecars used for template reuse and archive previews.
- `issuers/<profile-id>/` — the profile and invoice files for each additional
  issuer.

These files contain **plaintext personal and banking data** (e.g. IBAN/BIC, tax
numbers, customer names and addresses). JSON sidecars may include fields
hidden in the PDF, such as a tax number.

Protect this folder like any financial document folder:

- Enable full-disk encryption (macOS **FileVault**).
- Do not share the data/`output` folder via unprotected links or public locations.
- If you sync it (e.g. Dropbox), be aware the data then also lives with that provider.

## No warranty

The software is provided without warranty of any kind (see `LICENSE`). It generates
tax-relevant documents — always verify generated invoices yourself.

## Confirmation of destructive changes

The app requires an operation-bound confirmation before deleting or changing
existing saved records. Confirmations are single-use, expire, and are invalidated
by cancellation or a changed request/state. This is an accidental-change safeguard,
not human authentication: software controlling the app can confirm the dialog.
It does not cover direct file access or separate command-line tools. No agent
connection, additional network listener, or per-agent authorization is enabled.
