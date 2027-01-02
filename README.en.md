# eRechnung

[Deutsch](README.md) · **English**

Create e-invoices – free, open source and locally on your computer.
eRechnung exports **ZUGFeRD / Factur-X** as a readable PDF with embedded XML data,
and **XRechnung 3.0** as XML with an additional PDF for viewing.
No account or cloud subscription required.

**Website:** [English](https://timhoefer.github.io/eRechnung/en/) · [Deutsch](https://timhoefer.github.io/eRechnung/)

[Download and installation](#download-and-installation) · [Features](#features) · [FAQ](#frequently-asked-questions) · [Documentation](#documentation) · [License](#license-and-project-status)

## Download and installation

**Updating from 1.7.0 or earlier** · Close the app and copy your entire data
folder to a separate drive. When you first open the new version, eRechnung
checks whether you need a new [local backup](docs/user-guide.en.md#update-backups).

| Your option | Availability |
| --- | --- |
| [Install the ready-made macOS app](#macos-download) | Signed and notarized DMG for Apple Silicon |
| [Windows installer](#windows-download) | Beta 1.7.3 for Windows 10/11 x64 (unsigned) |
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

Starting with **1.7.1**, you can enable [automatic downloads](docs/user-guide.en.md#updates)
on supported Macs. Once the app verifies the update, choose **Install now** and
then **Confirm installation**. Quit the app when prompted. If you have 1.7.0 or earlier, update manually.

Alternatively, [download the app as a ZIP](https://github.com/timhoefer/eRechnung/releases/latest/download/eRechnung.app.zip),
extract it and move it to Applications.
Releases up to and including **v1.2.1** provide only the ZIP; **v1.3.0** adds the DMG.
[All releases and release notes](https://github.com/timhoefer/eRechnung/releases).

<a id="windows-download"></a>

### 1b. Windows: download and install the beta

**[Download eRechnung for Windows (Beta 1.7.3, EXE)](https://github.com/timhoefer/eRechnung/releases/download/v1.7.3/eRechnung-1.7.3-windows-x64-beta.1-setup.exe)**

The Windows download remains explicitly **beta** within the shared **1.7.3** release.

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

[Release details and checksum](https://github.com/timhoefer/eRechnung/releases/tag/v1.7.3)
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
git clone --branch v1.7.3 https://github.com/timhoefer/eRechnung.git eRechnung-windows-beta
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
- Manage **multiple issuers**, each with their own logos, company details, bank accounts, numbering sequences and archives.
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
The optional [startup check](docs/user-guide.en.md#updates) contacts GitHub only
if you opt in, at most once every 24 hours.

</details>

<details>
<summary><strong>Where is my data stored, and how do I back it up?</strong></summary>

You choose a data folder on first launch and can change it later in settings.
Regularly back up the **entire data folder**, preferably with the app closed.
Besides PDF and XML files, it contains customers, issuer profiles, invoice number
counters and saved form data. Backing up only the PDFs is not enough to restore
your complete working data.

When you change versions, eRechnung creates and verifies a local ZIP backup.
[How to check the folder and open a backup](docs/user-guide.en.md#update-backups).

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

**Customize** in the live preview header opens the designer for the current issuer.
Four included templates provide a starting point: **Original**, **Clear**,
**Editorial** and **Compact**. Name, copy and share your own layout templates between
issuers, or delete them after confirmation. The [user guide](docs/user-guide.en.md#invoice-design-and-logo)
explains saving, switching templates, managing logos and checking the preview.

- **General settings:** IBM Plex Sans or Serif, accent color and spacing, plus logo
  upload for the selected issuer. Confirmed logo changes are saved immediately;
  design edits are applied with **Save and use**.
- **Header:** right block, centered, compact line or logo left with sender details
  right. With **Logo left, details right**, the recipient address sits directly
  below the logo. If no logo is on file, the designer shows a placeholder. Choose
  **Try without a logo** to see how the invoice will export. Logos retain their
  proportions. Long compact headers wrap at 8 pt. **Justified** keeps the company
  name on the left and the remaining details on the right.
- **Invoice details:** left aligned, placed right or side by side, with block and
  date-column alignment. Bottom-aligned columns share their final text baseline.
- **Item table:** classic gray header, subtle lines, light accent fill or colored
  header. Row stripes can be enabled independently for every header style.
- **Invoice total:** light fill, line or accent fill. Text on accent fills
  automatically uses a contrasting color.
- **Closing and page footer:** sign-off, bank and contact details; page footer off,
  two to four columns or compact. Horizontal and vertical alignment and line
  style, weight and spacing are configurable. Multi-page invoices show page numbers,
  following the text alignment in compact footers. The payment account matches the XML.

Typography uses **7, 8, 10 and 14 pt**. Bundled fonts are embedded in PDFs.
Existing templates using IBM Plex Mono, Geist Mono or DM Mono remain readable and
can switch to Sans or Serif. Preview and export work offline. The preview shows the
same pages, breaks and repeated table headers as the PDF. Click a section to edit
it and use Back to return to the overall view. Undo, redo, keyboard navigation and
linked highlighting between section buttons and preview support editing.

**Live preview** belongs to General settings and scrolls with them. Use the current
draft or examples with three or 32 items; **With extra details** adds long addresses
and references. Square, wide and tall preview logos are temporary only. Your own
PNG, JPG or SVG logo, up to 512 KB, still belongs to the issuer; its size and position
belong to the template.

An optional note below the invoice total belongs to the individual invoice. Enter
it under **Notes** in the form; it is saved in PDF and XML. Templates do not change
invoice amounts or archived PDFs. New exports preserve a snapshot of their design.
Layout templates live in `invoice_designs.json` and move with the data folder.
Concurrent edits from an outdated designer cannot overwrite a newer saved state.

For an isolated test with two fictional issuers:

```sh
.venv/bin/python scripts/preview_designer.py --multi-issuer
# Or run a local browser preview:
.venv/bin/python scripts/preview_designer.py --browser --multi-issuer
```

The script always enables test mode and uses a fresh temporary data folder.
`tests/test_designer_layout_matrix.py` covers pairs of offered options, fonts,
spacing and header/footer layouts. Short and long examples check margins, text
collisions, large amounts and complete content. Freely draggable elements, custom
CSS and font uploads are outside the designer’s scope.
