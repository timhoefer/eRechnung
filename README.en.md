# eRechnung

[Deutsch](README.md) · **English**

Create e-invoices – free, open source and locally on your computer.
eRechnung exports **ZUGFeRD / Factur-X** as a readable PDF with embedded XML data,
and **XRechnung 3.0** as XML with an additional PDF for viewing.
No account or cloud subscription required.

**Website:** [English](https://timhoefer.github.io/eRechnung/en/) · [Deutsch](https://timhoefer.github.io/eRechnung/)

[Download and installation](#download-and-installation) · [Features](#features) · [FAQ](#frequently-asked-questions) · [Documentation](#documentation) · [License](#license-and-project-status)

## Download and installation

| Your option | Availability |
| --- | --- |
| [Install the ready-made macOS app](#macos-download) | Signed and notarized DMG for Apple Silicon |
| [Windows installer](#windows-download) | Beta 1.4.0 for Windows 10/11 x64 (unsigned) |
| [Build the macOS app](#build-macos) | On a Mac with Apple Silicon |
| [Build the Windows app](#build-windows) | Experimental beta from source |
| [Run the local web app](#local-web-app) | macOS, including Intel Macs, and Linux |

<a id="macos-download"></a>

### 1a. macOS: download and install the app

**[Download eRechnung for Mac (DMG)](https://github.com/timhoefer/eRechnung/releases/latest/download/eRechnung.dmg)**

For **Macs with Apple Silicon**. The app and DMG are Developer ID signed and
notarized by Apple. Python, Pango and XML validation are included;
no development tools need to be installed.

1. Download and open `eRechnung.dmg`.
2. Drag eRechnung onto the **Applications folder** in the window.
3. Eject the disk image and launch eRechnung from **Applications**.

Alternatively, [download the app as a ZIP](https://github.com/timhoefer/eRechnung/releases/latest/download/eRechnung.app.zip),
extract it and move it to Applications.
Releases up to and including **v1.2.1** provide only the ZIP; **v1.3.0** adds the DMG.
[All releases and release notes](https://github.com/timhoefer/eRechnung/releases).

<a id="windows-download"></a>

### 1b. Windows: download and install the beta

**[Download eRechnung for Windows (Beta 1.4.0, EXE)](https://github.com/timhoefer/eRechnung/releases/download/v1.4.0/eRechnung-1.4.0-windows-x64-beta.1-setup.exe)**

The Windows download remains explicitly **beta** within the shared **1.4.0** release.

For **Windows 10 and 11 (x64)**. Windows 11 on ARM is supported through x64 emulation;
there is no native ARM64 build yet. Python, PDF generation and XML validation are included.

1. Download and open the setup file. **The installer is unsigned**;
   Windows may display a security warning.
2. Install for your user account and launch **eRechnung Beta** from the Start menu.
3. Select a data folder and try the beta with sample data first.
   Back up existing invoice data before using it with this beta.

If Microsoft WebView2 is missing, Setup downloads Microsoft's runtime, which requires
an internet connection. The beta uses its own default data folder.
An update replaces the existing beta installation; uninstalling preserves your data.

[Release details and checksum](https://github.com/timhoefer/eRechnung/releases/tag/v1.4.0)
· [Beta guide and tested systems (German)](docs/windows-beta.md).

### 2. Build or run from source

Each guide below includes prerequisites, setup and launch instructions.
These steps are **not needed** for the ready-made macOS app or Windows installer above.
A Linux installer and a native Intel Mac build are not currently provided;
you can use the local web app on those systems.

<a id="build-macos"></a>

<details>
<summary><strong>Build the macOS app (Apple Silicon)</strong></summary>

**Prerequisites:** a Mac with Apple Silicon running macOS 14 or newer, Git,
Python 3.12 and [Homebrew](https://brew.sh/).
The minimum macOS version applies to the build machine: `dmgbuild` 2.x requires
macOS 14 or newer to create the DMG.
These commands install Pango and the Python runtime and build dependencies:

```bash
brew install python@3.12 pango git
git clone https://github.com/timhoefer/eRechnung.git
cd eRechnung
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt -r requirements-build.txt pypdf==6.12.2
./build_macos.sh
```

**Output:** `dist/eRechnung.dmg` and `dist/eRechnung.app.zip`.
Open the DMG, drag eRechnung to Applications and launch it there.
The build automatically checks the app, ZIP and DMG; the app bundles its runtime dependencies.

Without your own Apple signing credentials, the build is not Developer ID signed
or notarized. To distribute a signed build, the script supports `SIGN_IDENTITY`
and `NOTARY_PROFILE`; this requires membership in the Apple Developer Program.
[Signing and release verification details](docs/development.en.md#macos-build-and-signing).

</details>

<a id="build-windows"></a>

<details>
<summary><strong>Build the Windows app (experimental beta)</strong></summary>

The following instructions use the source revision of the published Windows beta.

**Prerequisites:** Windows 10/11 x64, Git, Python 3.12 x64,
[MSYS2](https://www.msys2.org/) and [Inno Setup 6](https://jrsoftware.org/isinfo.php).
These instructions use the default paths `C:\msys64\ucrt64` and
`C:\Program Files (x86)\Inno Setup 6`.

First, install Pango in the **MSYS2 UCRT64 shell**:

```sh
pacman -S --needed mingw-w64-ucrt-x86_64-pango
```

Then create a separate checkout and build environment in **PowerShell**:

```powershell
git clone --branch v1.4.0 https://github.com/timhoefer/eRechnung.git eRechnung-windows-beta
cd eRechnung-windows-beta
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-build-windows.txt
$env:PATH = "$PWD\.venv\Scripts;$env:PATH"
.\scripts\build_windows.ps1 -NativeRoot C:\msys64\ucrt64
```

**Output:** a `*-setup.exe` file in `dist/windows/`.
Open the installer, then launch **eRechnung Beta** from the Start menu.
The installer is still **unsigned**. If WebView2 is missing, Setup downloads
Microsoft's runtime, which requires an internet connection. Python and MSYS2
are not needed on the computer where you install the finished app.

[Beta details and automated Windows tests (German)](docs/windows-beta.md).

</details>

<a id="local-web-app"></a>

<details>
<summary><strong>Run the local web app (macOS and Linux)</strong></summary>

**Prerequisites:** Git, Python 3.12 with `venv`, and Pango for PDF generation.
No separate web server is required. The app runs on your computer and you use it
through your browser.

On **macOS**, including Intel Macs, using [Homebrew](https://brew.sh/):

```bash
brew install python@3.12 pango git
```

On **Ubuntu 24.04**:

```bash
sudo apt-get update
sudo apt-get install -y git python3.12 python3.12-venv libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0
```

For other Linux distributions, install Python 3.12 and the appropriate
[native WeasyPrint dependencies](https://doc.courtbouillon.org/weasyprint/stable/first_steps.html#installation).

Then, on either system:

```bash
git clone https://github.com/timhoefer/eRechnung.git
cd eRechnung
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
./run.sh
```

**Open in your browser:** <http://127.0.0.1:5000>.
For subsequent launches, run `./run.sh` from the project directory; press `Ctrl+C`
in the terminal to stop the app. After updating the source code, reinstall dependencies
with `.venv/bin/python -m pip install -r requirements.txt`.

</details>

### First launch

Fill in and save your **sender details**. The app stores them locally in
`seller.json` and reuses them for future invoices.
The interface language and invoice language can each be set to German or English independently.

## Features

- Create **ZUGFeRD / Factur-X and XRechnung 3.0** in German or English, with an immediate PDF preview.
- Get automatic suggestions for **sequential invoice numbers**, separately for each issuer and calendar year, with manual adjustments when needed.
- Save **customers, sender details and invoice line items**, and reuse existing invoices as templates.
- Manage **multiple issuers**, each with their own logos, bank accounts, numbering sequences and archives.
- Create **cancellations, corrected invoices and advance/prepayment invoices**.
- Apply **line item and overall discounts** and deduct prepayments already received.
- Choose **tax settings** for domestic invoices, the German small-business VAT exemption and reverse charge.
- **Validate XML technically**: XSD and Schematron before archiving, with revalidation available in the archive.
- **Filter and sort archived invoices** and export selected accounting data as CSV.

## Frequently asked questions

<details>
<summary><strong>How does sequential invoice numbering work?</strong></summary>

The app suggests the next number in `YYYY-NNN` format, for example
`2026-001`, `2026-002`. It considers the saved counter and the highest archived
number for the current calendar year. Each issuer has a separate sequence; a new
year starts at `001` if no number exists yet. The counter advances only after the
invoice has been successfully generated and archived.

If you have already issued invoices outside the app, enter the appropriate next
number yourself. Custom numbering formats can be entered manually; automatic
numbering follows the `YYYY-NNN` format.

</details>

<details>
<summary><strong>Can I use an existing invoice as a template?</strong></summary>

Yes. Open **⋯ → as template** in the archive. The app copies the saved details into
a new invoice form and suggests a new number and the current date. The original
remains unchanged. This requires saved form data for the invoice; an arbitrary PDF
file alone is not enough.
[More about issuers, cancellations and corrections](docs/user-guide.en.md#multiple-invoice-issuers).

</details>

<details>
<summary><strong>What is the difference between ZUGFeRD and XRechnung?</strong></summary>

**ZUGFeRD / Factur-X** combines a readable PDF with embedded XML data.
**XRechnung** is a standalone XML file; the additional PDF is only a visual copy.
Which format you send also depends on your recipient's requirements.
[Details about the formats](docs/user-guide.en.md#generated-files).

</details>

<details>
<summary><strong>Do I need an account, a subscription or an internet connection?</strong></summary>

No. The installed app creates and technically validates invoices locally and offline,
without an account or subscription. Internet access is needed for downloads,
installing missing dependencies and checking for updates.

</details>

<details>
<summary><strong>Where is my data stored, and how do I back it up?</strong></summary>

You choose a data folder on first launch and can change it later in settings.
Regularly back up the **entire data folder**, preferably with the app closed.
Besides PDF and XML files, it contains customers, issuer profiles, invoice number
counters and saved form data. Backing up only the PDFs is not enough to restore
your complete working data.

A synchronized folder does not make the app a multi-user system. Writing from
multiple computers at the same time is not currently supported.

</details>

<details>
<summary><strong>Can I use multiple VAT rates on one invoice?</strong></summary>

Currently, each invoice uses **one VAT rate or tax treatment**. Mixed rates within
a single invoice are not supported. The available settings are listed in the
[user guide](docs/user-guide.en.md#tax-settings).

</details>

<details>
<summary><strong>Does eRechnung replace accounting software or an audit-proof archive?</strong></summary>

No. The app creates invoices and provides a local working archive and CSV exports.
XML validation checks structure and business rules, not the factual accuracy or
tax treatment of your entries. You still need an appropriate solution for your
bookkeeping and compliant invoice retention.
[Retention notes](docs/user-guide.en.md#usage-and-retention-notes).

</details>

## Documentation

- [User guide](docs/user-guide.en.md): invoice formats, issuers, confirmations, archive, CSV and tax settings.
- [Development and releases](docs/development.en.md): safe test mode, automated checks, macOS signing and publishing.
- [Multi-device validation (German)](docs/multi-device-validation.md): limitations when using synchronized data on multiple Macs.
- [Changelog (German)](CHANGELOG.md) and [third-party licenses](THIRD_PARTY_NOTICES.md).

## License and project status

**Apache License 2.0** – see [LICENSE](LICENSE). Some bundled components have their
own licenses; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

This is a personal project, provided **as is**, with no commitment to ongoing
maintenance or support. Forks are welcome. There is no warranty of accuracy,
completeness, or legal or tax compliance of generated invoices. Please review
every invoice yourself and consult your tax adviser about tax treatment when needed.

The app is an invoice generator, **not an audit-proof archive**.
See the [user guide](docs/user-guide.en.md#usage-and-retention-notes) for retention notes.

## Invoice designer and reusable templates

**Customize**, in the live preview header, opens the invoice designer for the
current issuer. It offers modular header, invoice details, table, total and closing
layouts, address alignment, proportional logo sizes, accent colors, spacing and
bundled IBM Plex Sans and Serif fonts. Existing Mono templates remain readable
and can switch typefaces in the designer. Square, wide and tall preview logos
are for testing only; exported invoices always use the saved issuer logo.
The preview fills the right side down to the bottom action bar. The collapsible
**Live preview** panel belongs to **General settings** on the left and scrolls
with them. It contains preview content, extra details and the PDF view, and is
hidden while editing an individual section. Selecting a section in the
sidebar or on the invoice opens its options and automatically focuses it in the
preview. The back arrow returns to the overall view. The close button remains
in the top-right corner.
Logo alignment can be left, centered or right independently of the header layout.
The compact header fits a single line using a readable font size of at least 7 pt.
If the content does not fit, the company name moves above the other details;
very long details can wrap further without being clipped.

The **Header** can show a return-address line above the customer address, using
the issuer's saved name and address. **Page footer** is a separate section with
an enable checkbox and three-column, two-column and compact styles. Company
details, the selected payment account and contact details appear on every PDF page,
including single-page invoices;
page numbers appear only on multi-page invoices. The payment account matches the
XML, and a hidden tax number remains hidden.
Header, invoice details and page footer each offer **None**, **Line above**,
**Line below** and **Lines above and below**. Invoice details also offer line
width and thickness. Older templates retain their previous line placement.
There is no fixed divider under the logo.

In the **Right block** header, sender text can be left or right aligned independently
of its placement. Right-placed invoice details offer both alignments too; left-aligned
details start at the same column edge as the company name and address above.
**Side by side** groups the invoice number, purchase order and references on the left,
with the invoice date, due date and date of supply on the right. The date column
can also be left aligned to the sender's details column or right aligned.

**With extra details** adds sample purchase order, buyer reference, invoice reference
and supply period to both the three-item and 32-item previews. **Current draft**
always displays its own data. Sample choices do not change the invoice or template.

The **Invoice closing** section offers a custom **sign-off** per template, such as
“Kind regards”. Leave it empty for the default in the invoice language. The issuer
name follows automatically. The limit is 120 characters; HTML is plain text.
The optional **note below the invoice total** belongs to the individual invoice
and is entered under **Notes** in the invoice form. It appears before the payment
terms in PDF and XML, with a limit of 500 characters and six lines. Notes in older
templates are prefilled visibly in the form and can be edited or cleared there.

Edits remain local until **Save and use**. Templates can be shared between issuers,
copied or edited; changing a shared template requires confirmation for the listed
issuers. The immutable original layout is always available. New exports archive
a snapshot of the design and note; editing a template leaves existing documents
unchanged. Templates are stored in `invoice_designs.json` and move with the data folder.
To remove a custom template, select it under **Templates** and choose **Delete template**.
The confirmation lists the affected issuers, who will use the original layout afterwards.
Deletion takes effect immediately and cannot be undone. Included templates cannot be
deleted, and archived invoices remain unchanged.

Click invoice sections in the preview to edit them. Preview the current draft or
short/long samples on individual pages with the same page breaks, table headers
and footers as the PDF. Sections remain clickable on every page. **Open PDF view**
opens the normal PDF viewer. All fonts and the preview renderer work offline.
PDFs reserve space for the actual footer height and keep totals, notes and payment
details together where possible. When space is tight, bounded spacing adjustments,
9 pt metadata and a standard-size logo prevent unnecessary pages on short invoices
and help the first line items stay on the first page.
If long letterheads and added dividers still leave too little room, the entire
item table uses a consistent 9 pt size and tighter row spacing.

Layout tests cover every pair of offered options, plus all combinations of font,
spacing and header and of font, footer visibility and footer style. Short and long
multi-page examples check margins, text collisions, large amounts, complete content
and the closing section; browser tests check the same variants in the live preview.

For an isolated test with fictional data, run:

```sh
.venv/bin/python scripts/preview_designer.py
# Or run a local browser preview:
.venv/bin/python scripts/preview_designer.py --browser
```
