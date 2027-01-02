# eRechnung – User guide

[Deutsch](user-guide.de.md) · **English** · [Back to README](../README.en.md)

Downloads, prerequisites, installation and app builds are covered together in the
[installation guide](../README.en.md#download-and-installation).

## Contents

- [Updates](#updates)
- [Languages](#languages-german--english)
- [Invoice formats](#generated-files)
- [Buyer reference and purchase order number](#buyer-reference-and-purchase-order-number)
- [Live preview](#live-preview)
- [Invoice design and logo](#invoice-design-and-logo)
- [Multiple invoice issuers](#multiple-invoice-issuers)
- [Update backups](#update-backups)
- [Confirming changes](#confirming-changes)
- [Revising or correcting invoices](#revising-or-correcting-invoices)
- [Archive and CSV selection](#archive-and-csv-selection)
- [Invoice storage and validation status](#invoice-storage-and-validation-status)
- [Tax settings](#tax-settings)
- [Usage and retention notes](#usage-and-retention-notes)

## Updates

The first time you open a version with this feature, choose **Enable automatic checks**
or **Check manually only**. You can change this under **Settings → App version** at
any time. You can also select **Check for updates** there to check immediately.

If you opt in, eRechnung checks GitHub in the background when the app opens.
Automatic checks run at most once every 24 hours, including failed attempts.
You can keep working offline. Previously fetched notices remain available locally.

Select **Update available** at the top of the window to open the release details.

- **Normal** – A blue badge shows the new version.
- **Important** – The badge is amber. The details explain what has changed.
- **Critical** – The dialog opens once at startup. Select **Continue anyway** to
  keep working. Only the red badge remains at the top of the window.

GitHub sees your IP address and the app’s name. Your installed version, invoices,
customer details and company data stay on your device. The app saves your choice
in `update-check.json` next to `config.json`. While automatic checks are enabled,
it also saves the time of the last attempt and any release notices there.
The separate check for drafthorse on PyPI runs only when you request it.

### Updating eRechnung on Windows

Select **Go to downloads** and download the Windows installer for the version
shown. Save your work, close eRechnung and run the installer. Select **Release
notes** for that specific release on GitHub. The Windows app does not download
or install updates itself.

### Optional downloads on macOS

Starting with 1.7.1, you can install updates in the app. Keep the signed `eRechnung.app` in
the Applications folder on your Mac or in your home directory’s Applications
folder. You need write access to the app and that folder.

Open **Settings → App version** and select
**Automatically download available updates**. This option is off by default
and requires automatic checks. Downloads make additional connections to GitHub
and its file servers. The requested file reveals the target platform and new
version. The app caches the package under `update-cache` next to `config.json`.

**Install now** appears once eRechnung has verified the signed package details
and the downloaded file. Save your work in all windows.
Select **Install now**, then **Confirm installation**.
The app backs up your eRechnung data, checks the platform signature and
prepares the update. When prompted, quit the app yourself. On exit, the app
backs up any changes since confirmation. If the backup fails or the active
folder has changed, installation stops. Reopen the app when installation finishes.

Turn off automatic downloads before quitting to cancel a pending installation.
A forced exit requires fresh confirmation.

If several instances of eRechnung are open, only one can queue the verified
package for installation. If the handoff fails when you quit, the app shows
**Installation failed** the next time it opens. Select **Check for updates**
under **Settings → App version**. Confirm the installation again after the
download finishes.

You can still use the release link for manual downloads if the package details
are missing or invalid, or if your installation does not support this feature.

## Languages (German / English)

- The globe in the top right shows the current **app language** (**DE** or **EN**). Click it to choose the other language. The app remembers your choice in a cookie.
- **Light and dark modes** follow your system settings until you select the sun or moon. The desktop app remembers your choice across restarts. In a browser, your preference is stored locally.
- **Invoice language:** choose it separately for each invoice. You can use the German interface and still issue an English invoice. Labels, required notices and tax explanations use the selected language in both PDF and XML.

## Generated files

Choose the format at the top of the invoice form:

- **ZUGFeRD / Factur-X** (default): a **PDF/A-3** with a readable invoice layout and embedded **`factur-x.xml`** (EN 16931 / “COMFORT” profile). This hybrid document contains both the visual invoice and its structured data.
- **XRechnung 3.0**: a standalone **`.xml`** validated against XSD and BR-DE rules, plus a **PDF for viewing**. The XML is the actual invoice; the PDF is a visual copy.

Both formats are validated against the official XSD. You can also check the output
with tools such as the [KoSIT validator](https://github.com/itplr-kosit/validator) or Mustang.

## Choosing the invoice currency

Open **Currency** and search by English or German name, code or symbol. For
example, enter `$` to choose between US dollars (USD), Canadian dollars (CAD)
and other dollar currencies.

When you select a saved customer, you can apply the currency you last used
for them. This suggestion appears only if the currency differs from your selection
and the current issuer’s archive contains an unambiguous match. Drafts,
cancellations and corrections do not change the suggestion.

If you have entered prices, fixed discounts or advance payments, the app asks
you to confirm the change. It does not convert amounts. Check them before export.

## Checking entries before export

Prices and other amounts must be numbers without currency symbols or other text,
for example `1234,56`, `1.234,56` or `1234.56`. A filled line item needs a description.
Service periods require both a start and an end; for a single day, enter the same
date in both fields. Extremely large or small numbers outside the supported range
are rejected.

If entries are missing or invalid, your invoice draft is retained and the relevant
fields are highlighted. This also applies to missing issuer contact details for
XRechnung. Correct the entries and export again. New rows start without old error
hints; removing optional details also clears their hints.

A saved item supplies its quantity, unit and price only when you explicitly choose
it from the suggestion list. Editing the description alone leaves these values
unchanged, including when correcting an invoice.

If a template contains a valid unit code missing from the list, the form and
PDF keep the code on the original line item, for example `KGM`. If the app
doesn't recognize the invoice format, choose ZUGFeRD or XRechnung at the top
of the form before exporting.

PNG/JPEG logos and self-contained SVG logos are embedded locally. External images,
fonts or stylesheets referenced within an SVG are not loaded during PDF export.

## Buyer reference and purchase order number

The **buyer reference (BT-10)** supports routing within the customer's organization,
for example a Leitweg ID for German public authorities. It can be saved with the
customer. The previous “Customer reference / PO no.” field is now clearly labeled
as buyer reference; existing values are retained.

A **purchase order number (BT-13)** identifies a specific order placed by the buyer.
Use **Add purchase order number** in the invoice details to reveal the optional
field. The value is saved with the invoice and appears in its PDF and XML. It is
not saved in the customer record.

When loading a template, correction, cancellation or revision, a saved order number
is retained and the field opens automatically. **Remove** clears and collapses it.
Brand-new invoices start without a purchase order number. Old buyer-reference values
are not moved automatically.

## Live preview

The **Live preview** to the right of the form expands as you enlarge the window.
If there’s less vertical space, the app scales the page down to keep
the buttons and the “Generated locally” note in view. In narrow windows, the
preview appears below the form.

The live preview shows one A4 sheet. To check all pages and the exact page
breaks in the PDF, click **⤢ Open at full size** in the top right of the preview.

## Invoice design and logo

Open **Customize** in the live preview header. The designer edits the layout for
the invoice issuer selected at the top.

1. Choose a starting point under **Templates**: **Original** preserves the previous
   layout, **Clear** combines blue accents and row stripes, **Editorial** uses a
   serif typeface and centered sender details, and **Compact** uses a narrow header,
   tighter spacing and yellow accents. **Clear** and **Compact** use a three-column
   footer with bank details on the right. **Editorial** uses a centered compact
   footer. **Original** has the footer turned off.
2. Choose font, accent color and spacing in **General settings**. **Compact**,
   **Balanced** and **Spacious** also control line spacing in the new page footers.
   The spacing matches the header’s contact rows in proportion to the font size.
   You can adjust the gap to the divider separately. You can also upload, replace
   or remove the issuer’s logo here (PNG, JPG or SVG, up to 512 KB).
   Logo changes are confirmed separately and saved immediately. They do not require
   **Save and use**; discarding design edits does not undo a confirmed logo change.
3. Click a preview section or its button on the left to change its arrangement,
   alignment, lines or table header. **Row stripes** can be enabled independently
   of the table header. **Back to general settings** returns to the overall view.
   Undo and redo apply to unsaved design edits.
   **Label each date** is available in all templates. Only the new version of
   **Clear** enables it by default. To see the option, choose **Side by side**
   or **Right aligned** under **Invoice details** and left-align the text in the
   date column or block. Labels use 8 pt and values use 10 pt. With the option
   enabled, the sender stays in place when you switch arrangements.
   With **Right aligned**, the invoice number lines up with the dates below it.
   With **Side by side**, choose **Bottom** to align the last lines of both
   columns on the same baseline.
4. Under **General settings → Live preview**, check the current draft or examples
   with three or 32 items. **With extra details** adds long addresses and references.
   Preview logos are only for testing; they are neither saved as issuer logos nor
   included in actual invoices. **Open PDF view** also shows the result as a PDF.
5. Choose **Save and use** to apply the design. **Save as a new template** creates an
   independent copy. Before confirming changes to a shared template, you will see
   the issuers affected.

To remove your own template, select it under **Templates** and choose **Delete template**. The confirmation lists affected issuers, who will use the original
layout afterwards. Deletion is immediate and cannot be undone. Included templates
cannot be deleted. The logo remains assigned to the issuer; switching templates
does not replace it.

Set **Page footer** to **Off**, **Four columns**, **Three columns**, **Two columns**
or **Compact**. Even when off, its area remains selectable in the designer
preview. Page numbers appear on multi-page invoices and follow the chosen
alignment for compact footers.
Preview and export use the same page breaks.

Previously assigned templates and your own designs keep their existing footer
even when you change the accent color, for example. The **· 1.5.1** suffix marks
included templates with the earlier footer. **Clear · 1.6.0** already uses the
updated footer and has **Label each date** turned off by default.
If you use the earlier footer, select **Try the new footer** under **Page footer**
to preview the updated layout. For a compact closing with the footer off, select
**Try the new bank details row** under **Closing section**. Changes take effect
when you save. Choose **Save as a new template** to keep your original custom
template for other issuers.

Design changes apply to new exports. Archived PDFs are not restyled. Layout
templates are saved in `invoice_designs.json` in the data folder and move with it.
They are separate from invoice templates for recurring customers and line items.

## Multiple invoice issuers

Use **Add another issuer** at the bottom left of the sender details to create
additional profiles, for example for freelance work and a separate company. Each
profile has its own sender and tax details, logo, bank accounts, invoice numbers
and archive. The profile name only identifies it in the app; the invoice uses the
name saved in the sender details. Customers and their saved line items are shared.
If you rename a saved customer, select **Save customer** to confirm the new name
before saving line items under that name.

Open **Company details** in the sender details to enter the legal form, registered
office, register court, registration number (e.g. `HRB 123456`) and full names of
the managing directors for each issuer. Enter one name per line. Use
**Additional legal information** for details such as board members and the
chair of the supervisory board. Check which details your company needs to provide.

For accounts with an IBAN, the page footer lists the account holder, IBAN, bank
and BIC in that order under **Bank details**. Empty fields and columns are omitted.

- **Compact** keeps the name, address and contact details on one line when space
  allows. Bank details and company information each follow on a separate line.
- **Two columns** shows the issuer’s name, address and contact details on the left,
  followed by the directors, other company information, registration and tax details.
  Bank details in the second column are right-aligned by default. Choose **Left aligned**
  under **Bank details · text alignment** to line them up with the left edge of the
  contact values or dates on the right of the invoice header. Bullets (•) separate
  related details on the same line.
  With **Label each date** enabled, switching to the two-column footer keeps the
  letterhead in place. Long bank names can wrap. For IBANs with 25 or more
  characters excluding spaces, only the bank column moves left if needed to
  fit the IBAN on one line.
  Only this left-aligned layout offers **Label each bank detail**. It replaces
  the shared heading with individual labels to the left of the values. The option
  is off by default.
- **Three columns** aligns the bank details on the right with the left edge of
  the **Qty** heading (**Menge** in German). If unit prices or amounts need wider
  columns, the bank details use the original invoice header grid on every page.
  If you enter company information,
  it appears in the middle, with directors’ names separated by commas below the
  registration and tax details. Contact details then move from the middle column
  to the left, below the address.
- **Four columns** gives directors and registration details their own columns.
  If you leave both the directors and additional legal information blank, the
  second column shows contact details.

If the footer is off, company details appear once at the end of the invoice,
below the sign-off and issuer’s name. In **Two columns**, they span the full width
below the bank details and sign-off. **Compact** separates bank details with
bullets (•). Very long lists of names can span multiple pages.

The XML file contains the registration number in BT-30 and the other details in BT-33.
Labels follow the invoice language. The app keeps your entries in their original
language and omits empty fields.

With only one profile, the interface stays unchanged. Once you add a second, the
sender section header shows a selector for the active issuer. It remains usable
when the section is collapsed. Switching issuers keeps an expanded sender section open.

Existing sender details and invoices automatically become the first profile;
no existing files are moved or rewritten. Additional profiles are stored under
`issuers/<profile-id>/seller.json` and `issuers/<profile-id>/output/` in the shared
data folder. Moving the data folder moves all profiles; conflicting copies of the
same profile at the destination stop the move. Always back up the entire data folder.

If the saved folder is unavailable, eRechnung pauses saving. Reconnect the drive
and click **Try again**. If you moved your archive, select the entire data folder
containing the `output` subfolder and click **Open existing archive**. This opens
the archive without copying or merging files.

The automatic `YYYY-NNN` numbering sequence is independent for each issuer. The
suggested number follows the highest number for the current year in that profile's
saved counter and archive. A new profile starts with `YYYY-001`. If invoices exist
outside this archive, enter the appropriate next number when creating the first
invoice. You can still enter other numbering formats manually. The archive, CSV
export, templates and correction references belong to the selected profile.
Changing sender details later does not change saved original invoices.

For a **new address or a changed name**, edit the existing sender details.
The profile's identity and numbering sequence stay the same; new invoices use
the updated details.

Switching profiles opens a new invoice form. If a customer or line items are
already entered, the app asks before discarding them. Each window keeps its own
issuer. With multiple active profiles, use **Set as default** beneath the profile
name to choose the issuer for the next app launch. Switching manually does not
change the default. The choice is stored in `issuer_preferences.json` in the data
folder and moves with it. With no preference, or if the default is deleted, the
first remaining active profile is selected. You can rename profiles through their
profile name.

**Delete** appears only with at least two active profiles, at the bottom right
next to the button for saving sender details. After confirmation, the profile is
removed from the normal selector, for example when a company closes. Its sender
details and numbering sequence remain available for later cancellations and
corrections, but cannot be edited. Old windows cannot restore the profile by autosaving.

**Reactivate issuer** makes the same profile selectable again, with its previous
details, invoices and numbering sequence. The action is available in the archive
and the **Add another issuer** dialog, including for removed profiles without
invoices. The existing default issuer stays unchanged. Windows opened before
deletion must reload sender details before saving changes. A deliberately new
profile remains independent: matching names or addresses do not trigger automatic merging.

**The archive is retained.** In settings, the archive has its own issuer filter.
Removed profiles are labeled **Archive only**. You can view, download and validate
their invoices and export their accounting data as CSV. Invoices with complete
saved form data offer **Create cancellation** and **Create correction** in their
menu. The issuer and reference to the original are fixed; ordinary and advance
invoices remain blocked for removed profiles. Line item discounts and the original
service periods are copied; the invoice number and issue date are new. Profiles
removed by earlier app versions can recover sender details from the selected
original invoice. The original PDF, XML and saved invoice data, including the
original sender details, remain unchanged. Changing the archive filter does not
affect the current invoice draft or its issuer.

**Protection against outdated sender details:** an open form remembers the version
it loaded. If another window or a completed synchronization has changed the details,
saving is rejected. The app offers **Load current issuer details**, preserving the
invoice draft. This check does not reserve invoice numbers. Export waits for the
sender details to be saved and checked for conflicts.

Concurrent writing on multiple Macs with separate synchronized copies is still
not protected. Local simulations and the outstanding test on two physical Macs
are documented in [Multi-device validation (German)](multi-device-validation.md).

## Update backups

Before updating from **1.6.3 or earlier**, close the app and copy your entire
data folder to another drive. For this first upgrade, the automatic backup runs
on first launch of the new version, before it changes your invoices or resumes
any interrupted operations.

If **Check your data folder** appears, compare the path, issuer and last invoice
number with your records. Confirm only the correct folder. If anything is missing,
wait for sync to finish or reconnect the drive. When moving the archive, include
hidden files such as `output/.erechnung-archive-id`.

On subsequent upgrades, eRechnung backs up your existing data on first launch
of the new version. If **Check for updates** finds a newer version, the app also
creates and verifies a local ZIP before displaying the download link. For an
automatic notification, open the details and choose **Create backup** to reveal
the link. The notification alone creates no additional copy. You can find the
location under **Settings → App version**.

If syncing changes certain file or folder attributes during a backup,
eRechnung automatically makes up to two more attempts. If the error persists,
wait for syncing to finish and choose **Create backup**. Installing an update
directly in the Mac app also requires a verified backup.

- On macOS, backups are stored in `~/Library/Application Support/eRechnung/Backups`.
- On Windows, backups are stored in `%LOCALAPPDATA%\eRechnung Beta\Backups`.

These ZIP files contain unencrypted invoice and customer data. Protect them
like the originals and allow disk space for full copies. Keep making regular
backups on a separate drive in case the original drive fails.

If the original folder is unavailable, try reconnecting it first. **Open backup
as a copy** verifies the selected backup and opens it in a new folder. The original
remains intact. eRechnung ignores the archived storage path and continues using
the copy on restart. Before exporting, check the last invoices and next number
for each issuer against the invoices you actually sent. Changes since the backup
may be missing.

## Confirming changes

Before changing existing sender details, customers or saved line items, or deleting
data, the app shows the affected records and consequences. Typing no longer silently
overwrites existing records: changes remain in the form until explicitly saved.
New records and unchanged values do not require additional confirmation. Customer
changes made during invoice generation are also confirmed first.

When switching customers, the app warns about unsaved changes. Canceling keeps
your input. A confirmation is valid once, for five minutes, and is bound to the
current session, request and reviewed data version. Changed or repeated requests
require a new confirmation. Without JavaScript, a confirmation page is shown.

Confirmation is not proof of a human operator or an access control against programs
with direct file or UI access. Checking and writing use the shared local process
lock. Confirmations are bound to the running app; multiple Macs remain uncoordinated.

## Revising or correcting invoices

In the archive, **Edit and regenerate** opens a choice. With the checkbox left
unchecked, **Create correction** opens a new invoice with a new number and a
reference to the original. Editing under the same number requires confirmation
that the invoice has not yet been sent or booked.

For older invoices, eRechnung identifies the bank account using the issuer
details saved with the original. If the account is missing or the match is
ambiguous, select an account again before exporting. This also applies to
templates and cancellations. If no accounts remain, you can choose
**No bank account**.

Revisions keep the invoice number and original issuer details. Only a successfully
validated export replaces the current version; the previous PDF, XML and saved
invoice data remain in the version history. Download earlier PDF and XML files
through **Version history** in the archive menu, or reveal them in Finder or
Explorer in the desktop app. Revisions do not advance the
number sequence. Invoices with version history cannot be deleted through the app.
The feature requires complete invoice records saved by the app; a standalone
imported PDF is not enough.

You can download the unchanged XRechnung XML separately even if you have
annotated the PDF. Before downloading a ZIP or deleting both files together,
the app checks that the PDF and XML belong to the same invoice. If the app
cannot establish this or a file has changed, it stops the operation. Check
the files in the archive folder. For older XRechnungen without stored
file checksums, the app displays only the verified XML and includes only
that file in the ZIP. The PDF stays in the archive folder.

You can also start a correction in the editor: select the document type and the
original invoice in the reference field. A known number loads the customer, items,
discounts, service periods and original payment deadline. A supply date previously
derived from the issue date is copied explicitly so that the new issue date does
not change it. If the current draft already contains details, the app asks before
replacing them. External invoices can still be entered manually.

## Archive and CSV selection

The archive initially shows the current year. Use the year selector to show an
earlier year or all years. With multiple issuers, **All issuers** includes invoices
from inactive profiles; each invoice identifies its issuer. File actions remain
bound to that issuer. Large archives are displayed in pages of up to 100 invoices.

**Select** shows checkboxes for individual invoices, entire quarters and all
invoices matching the year/issuer filter, including other pages. In selection mode, clicking an invoice row, or pressing Enter
or Space on a focused row, selects it. Action buttons remain independent.
**Export CSV** exports exactly the selection, up to 10,000 invoices per export.
Sorting and page navigation preserve selection mode and selected invoices. Changing the year or
issuer clears the selection. Files without accounting data remain visible but
cannot be selected for CSV export. If the archive is incomplete, a warning
appears before selection. **Select all** includes only available invoices.
You can still export individual intact invoices. Missing documents and missing
or unreadable issuer profiles in the selected archive block full and date-range exports.
Date-range exports require valid dates in YYYY-MM-DD format, earlier date first.

Before every CSV export, saved accounting data is compared with the actual invoice
XML: embedded XML for ZUGFeRD, standalone XML for XRechnung. Differences in amounts,
customer, number, date, currency or document type, as well as missing or unreadable
data, abort the entire export. Changes only to PDF metadata do not block export if
the XML values still match. Successfully revalidating XML does not repair a mismatch
between invoice and accounting data. The CSV comparison is not a new XSD or
Schematron validation and does not change the stored validation status.
For date-range exports, comparison happens before filtering. A mismatch even in an
apparently out-of-range invoice aborts the export, so an outdated saved date cannot
silently exclude an invoice.

No CSV is produced if source files change during export. After changing the data
folder, reload an older archive view before exporting. Changing language keeps
settings open with their archive filters and selected invoices, even while the
archive is loading; in that case, the still-visible view is restored.

The archive is sorted globally by creation time, number or customer before it is
split into pages. Quarter selection appears only in selection mode. Quarters use the
invoice date, falling back to the displayed creation time for older files without
one. An export from **All issuers** includes an extra issuer column. In the macOS
app, these exports are saved in the data folder's `exports` subfolder and revealed
in Finder. If Finder cannot show a saved CSV file, the app displays its location.
You can open the file there without exporting it again.
Moving the data folder includes these CSV files. Conflicting files with
the same name at the destination abort the move without overwriting anything.
Originals are removed only after copying succeeds and the new location is saved.
The app checks invoice numbers for each issuer before and after copying.
Existing copies can move together or already be in the destination folder.
The move stops if it would create a new invoice number conflict. If the app
cannot read the invoice number in a JSON file, it tells you which file to check.

## Invoice storage and validation status

PDF rendering, issuer management and archive storage use separate internal modules.
Preview and generation use the same rendering code. No external agent interface
is enabled.

An invoice is archived only after successful XSD and Schematron validation. If
validation is missing or fails, the app shows the errors and leaves invoice files,
customer data and the invoice number counter unchanged.

If the invoice is successfully archived but saving the customer details then fails,
the success message and download remain available. A separate notice explains that
only the customer details still need saving; the invoice does not need to be issued
again.

A green **✓ XML** badge in the archive means the current file passed technical XML
validation with the current rules. Its tooltip identifies XSD and business-rule
validation, the validation time and the checked file: the XML for XRechnung, or
the PDF containing embedded XML for ZUGFeRD. Changed files or rules get a neutral
revalidation notice; failed checks appear red. Use **⋯ → Check / Check again** to
validate manually at any time. Older invoices without a saved result receive a
status after validation. An ordinary app update without changed rules does not
reset their status. Results are stored separately; invoice files remain unchanged.

Revalidation respects the file format: a PDF must contain embedded XML, while an
XML file is checked directly. It also checks the saved invoice profile. Replacing
an XRechnung with an ordinary EN 16931 file cannot produce a new green badge.
Profile mismatches are reported, and the saved status is bound to the validated
archive profile. Invalid validation timestamps are ignored without blocking the
archive. When moving to a data folder containing identical invoices, the active
folder's validation records are carried over. Different validation timestamps are
not invoice-data conflicts; differing invoice files still block the move.

If a validation result cannot be saved, the app displays a notice. The current
result stays visible throughout the running session, including after a page reload;
an unsaved success does not receive a green badge. The app removes the older status
if possible. If permissions prevent that too, the new result is displayed only
until the app restarts. Revalidate after fixing the storage problem.

An invoice number remains associated with an issuer. An identical repeated request
reuses the original files. Different content with the same number is rejected;
existing older invoices are retained. The archive is not renamed or cleaned up
retroactively.

Files are fully prepared before being made available, with the PDF becoming visible
last. The app resumes an interrupted export on the next write operation.
It checks whether another invoice has taken the number. For new exports it
also checks that the issuer details still match. If it finds a conflict, the
app reports it and leaves the changed files intact.
The lock coordinates processes of this app version on the same
computer. It does not coordinate different Macs through Dropbox or other cloud
synchronization, or make the working archive audit-proof.

## Tax settings

| Selection | EN 16931 code | Use in the app |
| --- | --- | --- |
| Domestic 19% / 7% | `S` | Standard domestic invoice |
| Reverse charge – EU B2B | `AE` | Services to an EU business; customer VAT ID required |
| Reverse charge – non-EU | `AE` | Services to a non-EU business under Section 3a(2) UStG; 0% with explanation |
| Outside scope – non-EU, without VAT ID | `G` | Non-EU customer without a VAT ID; 0% with explanation |
| Small business, Section 19 UStG | `E` | No VAT under Section 19 UStG |

For the 0% options, the corresponding **tax explanation** is automatically included
in PDF and XML.

**One invoice, one tax rate.** Mixed tax rates on a single invoice are not currently
supported. Consult your tax adviser about how to handle such services when needed.

## Usage and retention notes

- Germany's e-invoicing mandate generally concerns **domestic B2B transactions**. The [Federal Ministry of Finance (German)](https://www.bundesfinanzministerium.de/Content/DE/FAQ/e-rechnung.html) explains transition periods and exemptions. The app can also create invoices for customers abroad.
- This is a tool, not tax advice. You and your tax adviser are responsible for choosing the correct tax treatment for each case.
- **Retention / GoBD:** this is an **invoice generator, not an audit-proof archive**. The `output/` folder is a working copy: files can be changed or deleted and there is no audit trail. Keep invoices in an appropriate record-keeping system used for your accounts, such as a GoBD-compliant system or a system managed by your tax adviser. Observe the applicable retention periods under [Section 14b UStG](https://www.gesetze-im-internet.de/ustg_1980/__14b.html) and [Section 147 AO](https://www.gesetze-im-internet.de/ao_1977/__147.html).
