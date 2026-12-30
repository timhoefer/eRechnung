function fmt(n) {
  const locale = window.UI_LANG === "en" ? "en-US" : "de-DE";
  // BigInt totals are cents. Converting to Number can lose the last cent.
  if (typeof n === "bigint") {
    const decimal = window.UI_LANG === "en" ? "." : ",";
    return (n / 100n).toLocaleString(locale) + decimal + String(n % 100n).padStart(2, "0");
  }
  return n.toLocaleString(locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}
function num(v) {
  return InvoiceCalc.num(v);
}

// .item-extra einer Position robust finden (liegt außerhalb von .position-head,
// daher NICHT über nextElementSibling – das wäre der Löschbutton).
function itemExtraOf(row) {
  const pos = row.closest(".position");
  return pos ? pos.querySelector(".item-extra") : null;
}

// Feste Formular-/Totals-Elemente einmalig auflösen (recalc läuft pro Tastendruck).
// Diese Knoten sind statisch in form.html und werden nie neu gerendert; nur die
// Positionszeilen (#items .item) sind dynamisch und werden weiter pro Aufruf gelesen.
let _recalcEls = null;
function recalcEls() {
  if (_recalcEls) return _recalcEls;
  const q = (s) => document.querySelector(s);
  _recalcEls = {
    provisional: q("#totals-provisional"),
    incompleteItems: q("#totals-incomplete-items"),
    currency: q('[name="currency"]'), invalidCurrency: q("#totals-invalid-currency"),
    invalidDiscount: q("#totals-invalid-discount"),
    invalidPrepaid: q("#totals-invalid-prepaid"),
    taxSel: q("#tax_treatment"), docType: q("#doc_type"), discount: q("#discount"),
    discountType: q('[name="discount_type"]'), prepaid: q("#prepaid"),
    subRow: q("#t-sub-row"), discRow: q("#t-disc-row"),
    tSub: q("#t-sub"), tDisc: q("#t-disc"),
    tNet: q("#t-net"), tTax: q("#t-tax"), tGrand: q("#t-grand"),
    prepaidRow: q("#t-prepaid-row"), dueRow: q("#t-due-row"),
    tPrepaid: q("#t-prepaid"), tDue: q("#t-due"), taxLabel: q("#t-tax-label"),
  };
  return _recalcEls;
}

// A select with no matching option is omitted from FormData. Preserve its
// place even among multiple rows and let the server reject unresolved modes.
function checkDiscountMode(select, amount, index = 0) {
  if (!select || !amount) return true;
  let unresolved = select.querySelector('option[value="invalid"]');
  if (!unresolved && select.selectedIndex !== -1) return true;
  const message = window.MSG_DISCOUNT_TYPE_REQUIRED;
  if (select.selectedIndex === -1) {
    if (!unresolved) {
      unresolved = new Option("?", "invalid");
      unresolved.hidden = true;
      select.add(unresolved);
    }
    select.value = "invalid";
    syncUnitDisplay(select);
  }
  if (select.value === "invalid" && InvoiceCalc.parseNumber(amount.value) !== 0) {
    if (!amount.validity.customError) {
      amount.setCustomValidity(message);
      showInvoiceInputErrors([{field: select.name, index, message}], false);
    }
    return false;
  }
  if (select.value === "invalid") {
    select.value = "pct";
    syncUnitDisplay(select);
  }
  unresolved.remove();
  if (amount.validationMessage === message) amount.setCustomValidity("");
  clearInvoiceInputError(select);
  return true;
}

// Read the visible row independently of the field names used for submission.
// A missing name is handled by alignItemFields without stopping live totals.
const itemControls = {description: ".combo-input", quantity: ".qty", unit: ".unit", unit_price: ".price"};
function readCustomerItem(row) {
  const values = {};
  for (const name of InvoiceItems.customerFields) {
    const control = row.querySelector(itemControls[name]);
    if (!control) return null;
    values[name] = control.value;
  }
  return values;
}

// Like read_adjustments on the server, empty optional amounts mean zero.
// Check the input before the calculation replaces unusable amounts with zero.
function invalidAdjustment(value) {
  const parsed = InvoiceCalc.parseNumber(value);
  return parsed === null || parsed < 0;
}

function updateTotalsHint(el, {incompleteItems, discountModeReady}) {
  if (!el.provisional) return;
  const invalidDiscount = invalidAdjustment(el.discount?.value);
  const invalidPrepaid = invalidAdjustment(el.prepaid?.value);
  const invalidCurrency = InvoiceCalc.currencyCode(el.currency?.value) === null;
  const invalidOption = !discountModeReady || el.taxSel?.value === "" || el.docType?.value === "";
  el.incompleteItems.hidden = !incompleteItems;
  el.invalidDiscount.hidden = !invalidDiscount;
  el.invalidPrepaid.hidden = !invalidPrepaid;
  el.invalidCurrency.hidden = !invalidCurrency;
  el.provisional.hidden = !(incompleteItems || invalidDiscount || invalidPrepaid || invalidOption || invalidCurrency);
}

function recalc() {
  const el = recalcEls();
  const opt = el.taxSel && el.taxSel.options[el.taxSel.selectedIndex];
  const rate = num(opt ? opt.dataset.rate : 0);
  const rows = document.querySelectorAll("#items .item");
  const items = [];
  const discountModeReady = checkDiscountMode(el.discountType, el.discount);
  let incompleteItems = false;
  let hasLinePeriod = false;
  rows.forEach((row, index) => {
    const extra = itemExtraOf(row);
    const dInp = extra && extra.querySelector(".disc-input");
    const dType = extra && extra.querySelector(".disc-type");
    const modeReady = checkDiscountMode(dType, dInp, index);
    const values = readCustomerItem(row);
    if (values) {
      values.item_discount = dInp ? dInp.value : 0;
      values.item_discount_type = dType ? dType.value : "pct";
      if (!hasLinePeriod && values.description.trim() && extra?.querySelector('[name="item_start"]')?.value
          && extra.querySelector('[name="item_end"]')?.value) hasLinePeriod = true;
    }
    const line = InvoiceItems.forPreview(values, modeReady);
    if (line.provisional) incompleteItems = true;
    items.push(line.item);
  });
  updateTotalsHint(el, {incompleteItems, discountModeReady});
  updatePeriodHint(hasLinePeriod);
  const t = InvoiceCalc.totalsCents({
    items: items,
    rate: rate,
    discount: el.discount ? el.discount.value : 0,
    discountType: el.discountType?.value === "abs" ? "abs" : "pct",
    prepaid: el.prepaid ? el.prepaid.value : 0,
  });
  rows.forEach((row, i) => {
    row.querySelector(".line-sum").textContent = items[i].qty ? fmt(t.lines[i]) : "—";
  });

  if (t.discount > 0) {
    if (el.subRow) el.subRow.hidden = false;
    if (el.discRow) el.discRow.hidden = false;
    if (el.tSub) el.tSub.textContent = fmt(t.net);
    if (el.tDisc) el.tDisc.textContent = "− " + fmt(t.discount);
  } else {
    if (el.subRow) el.subRow.hidden = true;
    if (el.discRow) el.discRow.hidden = true;
  }
  if (el.tNet) el.tNet.textContent = fmt(t.basis);
  if (el.tTax) el.tTax.textContent = fmt(t.tax);
  if (el.tGrand) el.tGrand.textContent = fmt(t.grand);
  // Anzahlung abziehen -> Zahlbetrag (nur wenn > 0).
  if (t.prepaid > 0) {
    if (el.prepaidRow) { el.prepaidRow.hidden = false; if (el.tPrepaid) el.tPrepaid.textContent = "− " + fmt(t.prepaid); }
    if (el.dueRow) { el.dueRow.hidden = false; if (el.tDue) el.tDue.textContent = fmt(t.due); }
  } else {
    if (el.prepaidRow) el.prepaidRow.hidden = true;
    if (el.dueRow) el.dueRow.hidden = true;
  }
  const vatLabel = window.VAT_LABEL || "USt";
  if (el.taxLabel) el.taxLabel.textContent = rate > 0 ? vatLabel + " " + rate + " %" : vatLabel;
}

// Passt die gewählte Behandlung zum Land des Rechnungsempfängers?
// Kleinunternehmer hängt am Verkäuferstatus und ist immer zulässig.
function isTreatmentCompatible(treatment, country) {
  if (treatment === "kleinunternehmer") return true;
  // Einzige Quelle für die Land→Behandlung-Regel ist deriveTreatment.
  const want = deriveTreatment(country);
  if (treatment === want) return true;
  // Zulässige Alternativen zum Standardvorschlag:
  if (want === "de_19") return treatment === "de_7"; // ermäßigter Inlandssatz
  if (want === "non_eu") return treatment === "non_eu_g"; // Drittland ohne USt-IdNr
  return false;
}
// Erklärungs-/Warnbox unter dem Dropdown aktualisieren.
function showNote() {
  const sel = document.querySelector("#tax_treatment");
  if (!sel) return;
  // A previous submit error belongs to the old buyer/treatment. A remaining
  // VAT requirement is checked again on submit, including whitespace-only IDs.
  document.querySelector('[name="buyer_vat_id"]')?.setCustomValidity("");
  const opt = sel.querySelector("option:checked");
  const explain = document.querySelector("#tax-explain");
  const warn = document.querySelector("#tax-warn");
  const cc = document.querySelector("[name='buyer_country']");
  const country = cc ? cc.value : "DE";
  const ok = isTreatmentCompatible(sel.value, country);
  // Erklärung der GEWÄHLTEN Behandlung immer zeigen (auch bei Mismatch);
  // die Warnung erscheint zusätzlich darüber.
  if (explain) {
    explain.textContent = opt?.dataset.explain || "";
    explain.hidden = !opt?.dataset.explain;
  }
  if (warn) {
    if (!sel.value || ok) {
      warn.hidden = true;
    } else {
      const wantOpt = sel.querySelector('option[value="' + deriveTreatment(country) + '"]');
      const wantLabel = wantOpt ? wantOpt.textContent.trim() : "";
      const tmpl = window.MSG_TAX_MISMATCH || "{suggested}";
      warn.textContent = tmpl.replace("{suggested}", wantLabel);
      warn.hidden = false;
    }
  }
}

// EU-Mitgliedstaaten (ISO-3166-1 alpha-2) für die automatische Steuer-Vorauswahl.
const EU_COUNTRIES = new Set([
  "AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "FR", "GR", "HU",
  "IE", "IT", "LV", "LT", "LU", "MT", "NL", "PL", "PT", "RO", "SK", "SI",
  "ES", "SE",
]);
// Empfängerland -> passende steuerliche Behandlung (Default, vom Nutzer überschreibbar).
function deriveTreatment(country) {
  country = (country || "DE").toUpperCase();
  if (country === "DE") return "de_19";
  if (EU_COUNTRIES.has(country)) return "eu_reverse";
  return "non_eu";
}
// Steuerliche Behandlung passend zum Kundenland vorauswählen.
function autoSelectTreatment(keepCompatible = false) {
  const sel = document.querySelector("#tax_treatment");
  // An unknown saved treatment needs an explicit choice, even after a buyer change.
  if (!sel || !sel.value) return;
  const country = document.querySelector("[name='buyer_country']")?.value || "DE";
  // Re-selecting a customer must not override a valid non-default rate.
  if (sel.value !== "kleinunternehmer" && !(keepCompatible && isTreatmentCompatible(sel.value, country))) {
    const want = deriveTreatment(country);
    if (sel.value !== want && [...sel.options].some((o) => o.value === want)) {
      sel.value = want;
    }
  }
  // Immer aktualisieren – auch wenn die Behandlung gleich bleibt, kann sich
  // die Mismatch-Warnung durch ein geändertes Kundenland ändern.
  showNote();
}


function currentProfile() {
  const el = document.getElementById("profile");
  return el ? el.value : "en16931";
}
// Format-Tabs, Hinweis, Pflichtfelder und Labels an das gewählte Format anpassen.
function applyProfile() {
  const profile = currentProfile();
  const xr = profile === "xrechnung";
  const known = xr || profile === "en16931";
  // Titel-Schalter beschriften (ggf. nach Wiederherstellung).
  const trigger = document.getElementById("format-trigger");
  const error = document.getElementById("format-error");
  if (!trigger || !error) return;
  error.hidden = known;
  trigger.querySelector(".fmt-name").textContent = known ? (xr ? "XRechnung" : "ZUGFeRD") : error.dataset.prompt;
  if (known) {
    trigger.removeAttribute("aria-invalid");
    trigger.removeAttribute("aria-describedby");
  } else {
    trigger.setAttribute("aria-invalid", "true");
    trigger.setAttribute("aria-describedby", error.id);
  }
  const hint = document.getElementById("profile-hint");
  if (hint) hint.hidden = !xr;
  // Pflichtfelder (native required) + Markierung
  document.querySelectorAll("[data-xr-required]").forEach((inp) => {
    inp.required = xr;
    const m = inp.closest("label") && inp.closest("label").querySelector(".req-mark");
    if (m) m.hidden = !xr;
  });
  // Nur Markierung (kein native required – z. B. Stammdaten)
  document.querySelectorAll("[data-xr-mark]").forEach((inp) => {
    const m = inp.closest("label") && inp.closest("label").querySelector(".req-mark");
    if (m) m.hidden = !xr;
  });
  // Label-Texte umschalten (z. B. Kundenreferenz <-> Leitweg-ID)
  document.querySelectorAll(".lbl[data-xr]").forEach((s) => {
    s.textContent = xr ? s.dataset.xr : s.dataset.zug;
  });
  // Erzeugen-Button beschriften
  const gen = document.getElementById("generate-btn");
  if (gen && gen.dataset.xr) gen.textContent = known ? (xr ? gen.dataset.xr : gen.dataset.zug) : gen.dataset.check;
  // Hinweis unter der Vorschau: XRechnung = XML + PDF (kein eingebettetes XML).
  const note = document.querySelector(".preview-note");
  if (note && note.dataset.xr) note.textContent = known ? (xr ? note.dataset.xr : note.dataset.zug) : "";
}

// Format-Dropdown im Titel (gestylt wie die Combobox).
function positionFormatMenu() {
  const t = document.getElementById("format-trigger");
  const m = document.getElementById("format-menu");
  if (!t || !m) return;
  const r = t.getBoundingClientRect();
  m.style.left = r.left + "px";
  m.style.top = r.bottom + 6 + "px";
  // Breite an den Inhalt anpassen (sprachunabhängig), min. Triggerbreite.
  // Die Obergrenze (max-width) kommt aus dem CSS (vw), damit nichts abschneidet.
  m.style.width = "max-content";
  m.style.minWidth = r.width + "px";
}
function openFormatMenu() {
  const m = document.getElementById("format-menu");
  const t = document.getElementById("format-trigger");
  if (!m || !t) return;
  positionFormatMenu();
  m.querySelectorAll(".combo-opt").forEach((o) =>
    o.classList.toggle("active", o.dataset.profile === currentProfile())
  );
  m.hidden = false;
  t.setAttribute("aria-expanded", "true");
}
function closeFormatMenu() {
  const m = document.getElementById("format-menu");
  const t = document.getElementById("format-trigger");
  if (m) m.hidden = true;
  if (t) t.setAttribute("aria-expanded", "false");
}
function chooseFormat(profile) {
  const el = document.getElementById("profile");
  if (el) el.value = profile;
  closeFormatMenu();
  applyProfile();
  schedulePreview();
}

// Hinweis, wenn USt-IdNr. UND Steuernummer gesetzt sind (Steuernummer dann optional).
function updateTaxnrHint() {
  const form = document.getElementById("settings-form");
  const hint = document.getElementById("taxnr-hint");
  if (!form || !hint) return;
  const vat = form.querySelector("[name='vat_id']");
  const tax = form.querySelector("[name='tax_number']");
  hint.hidden = !(vat && tax && vat.value.trim() && tax.value.trim());
}

// Pflichtangaben der Stammdaten prüfen: grüner Haken vs. Warnung + Feldmarkierung.
// USt-IdNr. ist Pflicht (EN16931 BR-CO-26); Steuernummer ist optional.
const MASTER_REQUIRED = ["name", "address_line", "postcode", "city", "vat_id"];
function markField(el, bad) {
  const label = el && el.closest("label");
  if (label) label.classList.toggle("field-error", !!bad);
}
function validateMasterData() {
  const form = document.getElementById("settings-form");
  if (!form) return;
  let complete = true;
  MASTER_REQUIRED.forEach((n) => {
    const el = form.querySelector(`[name="${n}"]`);
    const ok = el && el.value.trim();
    markField(el, !ok);
    if (!ok) complete = false;
  });
  // Zahlungskonto: je nach Kontotyp ist die IBAN oder die Kontonummer Pflicht; das
  // jeweils andere (ausgeblendete) Feld nie rot markieren.
  const intl = (form.querySelector('[name="bank_kind"]') || {}).value === "intl";
  const keyEl = form.querySelector(`[name="${intl ? "account_number" : "iban"}"]`);
  const keyOk = keyEl && keyEl.value.trim();
  markField(keyEl, !keyOk);
  markField(form.querySelector(`[name="${intl ? "iban" : "account_number"}"]`), false);
  if (!keyOk) complete = false;
  const check = document.querySelector(".ok-check");
  const warn = document.querySelector(".warn-badge");
  if (check) check.hidden = !complete;
  if (warn) warn.hidden = complete;
}

function refreshClearedDateValidity(input) {
  // WebKit can keep a cleared optional date :invalid and block submission.
  // Refresh only stale validation state, never an actual field error.
  if (!input.value && input.validity?.valid && input.matches(":invalid")) {
    input.setCustomValidity("");
  }
}

function setDateValue(input, value) {
  input.value = value;
  refreshClearedDateValidity(input);
}

// A period on a described line also replaces the invoice-date fallback.
function updatePeriodHint(hasLinePeriod) {
  const hint = document.getElementById("period-hint");
  if (!hint) return;
  const prepayment = document.querySelector("#doc_type")?.value === "386";
  const message = prepayment ? window.MSG_PERIOD_HINT_PREPAY : window.MSG_PERIOD_HINT;
  if (message && hint.textContent !== message) hint.textContent = message;
  const s = document.querySelector('#invoice-form [name="service_start"]');
  const en = document.querySelector('#invoice-form [name="service_end"]');
  hint.hidden = !prepayment && (hasLinePeriod || !!(s?.value && en?.value));
}

// Inactive values may be restored in the editor, but are never invoice fields.
function toggleRefFields(typeChanged = false) {
  const sel = document.querySelector("#doc_type");
  if (!sel) return;
  const show = sel.value === "381" || sel.value === "384";  // Bezug nur bei Storno/Korrektur
  document.querySelectorAll(".ref-field").forEach((el) => {
    el.hidden = !show;
  });
  document.querySelectorAll(".ref-field input").forEach(input => { input.disabled = !show; });
  const refNo = document.querySelector("[name='ref_number']");
  if (refNo) refNo.required = show;
  if (show && refNo && referencesByNumber.get(refNo.value.trim())?.is_cancellation) {
    // Drop a stale suggestion on restore, but never refill a deliberately blank draft date.
    if (typeChanged || sel.value === "381") fillRefDate(refNo);
  }
  if (referenceDropdown.input) {
    if (show && refNo && refNo === document.activeElement) openRefMenu(refNo);
    else closeRefMenu();
  }
  const due = document.querySelector('#invoice-form [name="due_date"]');
  if (due) {
    due.disabled = sel.value === "381";
    due.closest("label").hidden = due.disabled;
  }
}

// Bezugs-Datum automatisch füllen, wenn die gewählte/getippte Nummer zu einer
// im Tool erzeugten Rechnung gehört. Externe Nummern (nicht in der Liste) lassen
// das Datum unangetastet -> manuell ausfüllbar.
function referenceIndex() {
  const rows = Array.isArray(window.REF_INVOICES) ? window.REF_INVOICES : [];
  return new Map(rows.map(r => [r.number, r]));
}
let referencesByNumber = referenceIndex();
function refreshArchiveReferences(data) {
  window.REF_INVOICES = data.ref_invoices;
  referencesByNumber = referenceIndex();
  window.USED_NUMBERS = data.used_numbers;
  checkInvoiceNumber();
}
function canReference(reference, kind) {
  return kind !== "381" || !reference.is_cancellation;
}
function fillRefDate(input, selected = false) {
  const dateEl = document.querySelector("[name='ref_date']");
  // Keep the source of a suggested date in drafts across language changes
  // and rejected submissions. A manually edited date belongs to the user.
  const source = document.querySelector("[name='_auto_ref_number']");
  if (!dateEl || !source || dateEl.readOnly) return;
  const number = input.value.trim();
  const reference = referencesByNumber.get(number);
  const blocked = reference && !canReference(reference, document.getElementById("doc_type")?.value);
  if (source.value && (source.value !== number || blocked)) {
    setDateValue(dateEl, "");
    source.value = "";
  }
  if (!blocked && reference?.date && (selected || !dateEl.value)) {
    dateEl.value = reference.date;
    source.value = number;
  }
}

// Bundesländer/Staaten je Land: [Code, Anzeigename]. Code wandert ins XML (BT-54).
const STATES = window.BUYER_STATES;

// Staat-Feld nur bei relevanten Ländern zeigen und passende Auswahl befüllen.
function updateStateField(desired) {
  const country = document.querySelector("#buyer_country");
  const field = document.querySelector("#buyer-state-field");
  const sel = document.querySelector("#buyer_state");
  if (!country || !field || !sel) return;
  const list = STATES[country.value];
  if (!list) {
    sel.value = "";
    field.hidden = true;
    return;
  }
  const keep = desired != null ? desired : sel.value;
  sel.innerHTML =
    '<option value=""></option>' +
    list.map(([code, name]) => `<option value="${code}">${name}</option>`).join("");
  sel.value = keep || "";
  field.hidden = false;
}

function addRow() {
  const container = document.querySelector("#items");
  const template = document.getElementById("position-template");
  const cloneRow = template.content.firstElementChild.cloneNode(true);
  container.appendChild(cloneRow);
  syncAllUnitDisplays(cloneRow);
  const clone = cloneRow.querySelector(".item");
  showExtras(clone, false); // neue Position startet ohne Zusatzfelder
  updateDiscTypeLabels(cloneRow);
}

// Inhalt einer Position leeren (für die letzte/einzige Position statt Entfernen).
function clearPosition(positionRow) {
  clearInvoiceInputErrors(positionRow);
  const item = positionRow.querySelector(".item");
  if (!item) return;
  const desc = item.querySelector('[name="description"]');
  if (desc) desc.value = "";
  const qty = item.querySelector(".qty");
  if (qty) qty.value = "1";
  const unit = item.querySelector(".unit");
  if (unit) { unit.selectedIndex = 0; syncUnitDisplay(unit); }
  const price = item.querySelector(".price");
  if (price) price.value = "0";
  const sum = item.querySelector(".line-sum");
  if (sum) sum.textContent = fmt(0);
  showExtras(item, false); // Zusatzfelder einklappen + leeren
}

// Leistungszeitraum einer Position ein-/ausblenden; beim Entfernen Datumsfelder leeren.
// Optionale Zusatzfelder (Leistungszeitraum + Rabatt + Rabattgrund) einer Zeile
// gemeinsam ein-/ausblenden; beim Entfernen alle Werte zurücksetzen.
function showExtras(el, show) {
  // .item-extra robust über die Positionszeile finden (liegt außerhalb der Box).
  const row = el.closest(".position-row");
  const extra = row && row.querySelector(".item-extra");
  if (!extra) return;
  const addBtn = extra.querySelector(".add-extras");
  const fields = extra.querySelector(".extra-row");
  if (!addBtn || !fields) return;
  addBtn.hidden = show;
  fields.hidden = !show;
  if (!show) {
    clearInvoiceInputErrors(fields);
    fields.querySelectorAll('input[type="date"]').forEach(input => setDateValue(input, ""));
    const inp = fields.querySelector(".disc-input");
    if (inp) inp.value = "0";
    const sel = fields.querySelector(".disc-type");
    if (sel) { sel.selectedIndex = 0; syncUnitDisplay(sel); }
    const reason = fields.querySelector(".disc-reason");
    if (reason) reason.value = "";
  }
}

// Beim Laden/Wiederherstellen: Zusatzfelder zeigen, wenn irgendein Wert gesetzt ist.
function syncItemExtras() {
  document.querySelectorAll("#items .item").forEach((row) => {
    const extra = itemExtraOf(row);
    if (!extra) return;
    const hasPeriod = [...extra.querySelectorAll('input[type="date"]')].some((i) => i.value);
    const dInp = extra.querySelector(".disc-input");
    const hasDisc = dInp && InvoiceCalc.parseNumber(dInp.value) !== 0;
    const reason = extra.querySelector(".disc-reason");
    const hasReason = reason && reason.value.trim();
    showExtras(row, !!(hasPeriod || hasDisc || hasReason));
  });
}

// Beschriftung der „Betrag“-Option am Währungssymbol ausrichten.
function currencySymbol(code) {
  return { EUR: "€", USD: "$", GBP: "£", CHF: "CHF", JPY: "¥" }[code] || code || "?";
}
function updateDiscTypeLabels(scope = document) {
  const sym = currencySymbol(InvoiceCalc.currencyCode(recalcEls().currency?.value));
  // €-Option am Währungssymbol ausrichten und Button-Label neu setzen.
  scope.querySelectorAll('.disc-type option[value="abs"]').forEach((o) => {
    o.text = sym;
  });
  scope.querySelectorAll(".disc-type").forEach(syncUnitDisplay);
}

// Formularzustand sichern/wiederherstellen (z. B. beim Sprachwechsel).
function alignItemFields({target: form, formData}) {
  const rows = form.querySelectorAll("#items .position-row");
  let needsReview = !!form.querySelector("#review-items:required:not(:checked)");
  for (const name of InvoiceItems.fields) {
    if (formData.getAll(name).length >= rows.length) continue;
    const cells = Array.from(rows, row => {
      const field = row.querySelector(`[name="${name}"]`);
      if (!field) return null;
      const omitted = field.matches(":disabled") ||
        (field.tagName === "SELECT" && !field.querySelector("option:checked:enabled"));
      return {value: field.value, omitted};
    });
    const column = InvoiceItems.repairColumn(name, cells);
    if (column.needsReview) needsReview = true;
    formData.delete(name);
    for (const value of column.values) formData.append(name, value);
  }
  if (needsReview) formData.append("_review_items", "1");
}
document.getElementById("invoice-form")?.addEventListener("formdata", alignItemFields);

function snapshotForm(form) {
  const data = {};
  new FormData(form).forEach((v, k) => {
    (data[k] = data[k] || []).push(v);
  });
  return data;
}
const inactiveDraftFields = '.ref-field input:disabled, [name="due_date"]:disabled';
function snapshotCustomerDraft(form) {
  const draft = {...snapshotForm(form), _customer_identity: [lastSavedCustomerName]};
  if (document.getElementById("export-design-conflict")?.hidden === false) draft._review_design = ["1"];
  for (const input of form.querySelectorAll(inactiveDraftFields)) draft[input.name] = [input.value];
  return draft;
}
function appendInactiveDraft({target, formData}) {
  // Only the local export POST can return these as editor metadata on failure.
  // A successful submission leaves no draft behind for the next invoice.
  for (const input of target.querySelectorAll(inactiveDraftFields)) {
    formData.set("_draft_" + input.name, input.value);
  }
}
function revealInvoiceExtras(form) {
  if (!form) return;
  const orderReference = form.querySelector('[name="order_reference"]');
  if (orderReference) setOrderReferenceVisible(!!orderReference.value.trim());
  for (const [field, detail] of [["discount", "discount_reason"], ["prepaid", "prepaid_ref"]]) {
    const row = document.getElementById(field + "-row");
    const add = document.getElementById("add-" + field);
    if (!row || !add) continue;
    const amount = form.querySelector(`[name="${field}"]`);
    const note = form.querySelector(`[name="${detail}"]`);
    if ((amount && InvoiceCalc.parseNumber(amount.value) !== 0) || (note && note.value.trim())) {
      row.hidden = false;
      add.hidden = true;
    }
  }
}
function restoreItemFields(form, {rows, needsReview}) {
  const review = document.getElementById("review-items");
  if (review && needsReview) {
    review.closest(".callout").hidden = false;
    review.required = true;
  }
  const existing = form.querySelectorAll("#items .item").length;
  for (let i = existing; i < rows.length; i++) addRow();
  for (const name of InvoiceItems.fields) {
    const els = form.querySelectorAll(`[name="${name}"]`);
    for (let i = 0; i < rows.length && i < els.length; i++) {
      if (name === "unit") restoreItemUnit(els[i], rows[i].unit);
      else els[i].value = rows[i][name];
    }
  }
}
function restoreForm(form, data) {
  if (!form || !data) return;
  if (data.issuer && data.issuer[0] !== window.ISSUER_ID) return;
  // A secondary archive can change while the shared folder and draft key stay
  // the same. Keep the draft's original scope so the server can reject it.
  const output = form.querySelector('[name="output_scope"]');
  if (output) output.value = data.output_scope?.[0] ?? "";
  if (data._customer_identity) setCustomerIdentity(data._customer_identity[0]);
  restoreItemFields(form, InvoiceItems.fromDraft(data));
  Object.keys(data).forEach((name) => {
    if (["issuer", "data_scope", "output_scope", "seller_revision", "design_revision", "correction_source", "correction_revision", "revision_ticket", "_customer_identity", "_review_items"].includes(name) || InvoiceItems.fields.includes(name)) return;
    if (window.REVISION_TICKET && ["number", "doc_type", "ref_number", "ref_date"].includes(name)) return;
    if (window.CORRECTION_SOURCE && (["ref_number", "ref_date"].includes(name)
      || (name === "doc_type" && !["381", "384"].includes(data[name][0])))) return;
    const el = form.querySelector(`[name="${name}"]`);
    if (el && name === "bank_account") restoreBankSelection(el, data[name][0]);
    else if (el?.type === "date") setDateValue(el, data[name][0]);
    else if (el) el.value = name === "discount_type" ? InvoiceItems.discountMode(data[name][0]) : data[name][0];
  });
  revealInvoiceExtras(form);
}

let lastSavedCustomerName = "";
function setCustomerIdentity(name) {
  lastSavedCustomerName = name || "";
  const field = document.querySelector('#invoice-form [name="_customer_identity"]');
  if (field) field.value = lastSavedCustomerName;
}

// A single buyer-to-form mapping for saved customers and archived drafts.
const BUYER_FIELDS = ["name", "contact", "address_line", "postcode", "city", "state",
  "country", "vat_id", "email", "reference", "payment_term_days"];
function fillBuyerFields(scope, buyer) {
  for (const name of BUYER_FIELDS) {
    const el = scope.querySelector(`[name="buyer_${name}"]`);
    if (el) {
      if (el.getAttribute?.("aria-invalid") === "true") clearInvoiceInputError(el);
      el.value = buyer[name] ?? "";
    }
  }
  const country = scope.querySelector('[name="buyer_country"]');
  if (country && !country.value) country.value = "DE";
  updateStateField(buyer.state);
}
function fillCustomer(idx) {
  const c = (window.CUSTOMERS || [])[idx];
  if (!c) return;
  fillBuyerFields(document, c);
  setCustomerIdentity(c.name);
  // Zahlungsziel: eigenes des Kunden, sonst Default 14 Tage – Feld ist immer
  // befüllt, "Fällig am" wird daraus vorbelegt (pro Rechnung manuell änderbar).
  const termEl = document.querySelector('[name="buyer_payment_term_days"]');
  const days = paymentTermDays(c.payment_term_days) ?? 14;
  if (termEl) termEl.value = days;
  applyCustomerTerm(days);
  updateCustomerActions();
}

// Parse the entire HTML number, including e.g. 1e2, also for saved customers.
function paymentTermDays(value) {
  const text = String(value ?? "").trim();
  if (!/^(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/.test(text)) return null;
  const days = Number(text);
  return Number.isSafeInteger(days) && days >= 0 ? days : null;
}

function applyCustomerTerm(days) {
  // Selecting, clearing or deleting a customer must not change an archived deadline.
  if (!window.CORRECTION_SOURCE && !window.REVISION_TICKET) setDueDateFromTerm(days);
}

// "Fällig am" aus Rechnungsdatum + Zahlungsziel (Tage) berechnen.
function setDueDateFromTerm(days) {
  const issue = document.querySelector('[name="issue_date"]');
  const due = document.querySelector('[name="due_date"]');
  if (!issue || !due || !issue.value) return;
  // Durchgängig UTC: lokales Datum + toISOString() würde westlich von UTC bzw. bei
  // Sommerzeit-Differenzen einen Tag verrutschen (10.06.+30 -> 09.07. statt 10.07.).
  const d = new Date(issue.value + "T00:00:00Z");
  if (isNaN(d)) return;
  d.setUTCDate(d.getUTCDate() + days);
  const inRange = Number.isFinite(d.getTime()) && d.getUTCFullYear() <= 9999;
  setDateValue(due, inRange ? d.toISOString().slice(0, 10) : "");
  schedulePreview();
}

// Archivierte Rechnung als Vorlage laden: Inhalt übernehmen, Nummer/Datum bleiben frisch.
function applyDraft() {
  const d = window.DRAFT;
  if (!d) return;
  const form = document.getElementById("invoice-form");
  if (!form) return;
  fillBuyerFields(form, d.buyer || {});
  // An archived buyer need not have an entry in the current customer list.
  setCustomerIdentity(currentCustomer()?.name);

  const inv = d.invoice || {};
  const items = d.items || [];
  const set = (n, v) => {
    const el = form.querySelector(`[name="${n}"]`);
    if (el && v != null && v !== "") el.value = v;
  };
  set("currency", inv.currency);
  set("note", inv.note);
  const closingNote = form.querySelector('[name="closing_note"]');
  if (closingNote) closingNote.value = inv.closing_note || "";
  set("language", inv.language);
  if (inv.tax_treatment !== undefined) {
    form.querySelector("#tax_treatment").value = inv.tax_treatment ?? "";
  }
  if (inv.profile !== undefined) form.querySelector("#profile").value = inv.profile ?? "";
  const orderReference = form.querySelector('[name="order_reference"]');
  if (orderReference) {
    orderReference.value = inv.order_reference || "";
    setOrderReferenceVisible(!!orderReference.value.trim());
  }
  if (window.CORRECTION_SOURCE || window.REVISION_TICKET) {
    const due = form.querySelector('[name="due_date"]');
    if (due) setDateValue(due, inv.due_date || "");
    // Only a new correction needs to pin the original implicit supply date.
    // Revisions keep an implicit date implicit and avoid creating a period.
    const pinIssueDate = window.CORRECTION_SOURCE && inv.doc_type !== "386"
      && inv.prepayment_reference !== true && !items.some((item) => item.item_end);
    const fallbackDate = inv.service_date || (pinIssueDate ? inv.issue_date : null);
    set("service_start", inv.service_start || (!inv.service_end ? fallbackDate : null));
    set("service_end", inv.service_end || fallbackDate);
  } else {
    // Templates start with a new issue date. Apply the saved term, including zero days.
    const days = paymentTermDays(d.buyer?.payment_term_days);
    if (days !== null) setDueDateFromTerm(days);
  }
  const bank = form.querySelector('[name="bank_account"]');
  if (bank) restoreBankSelection(bank, inv.bank_account);
  // Gesamtrabatt wiederherstellen und ggf. ausklappen.
  set("discount", inv.discount);
  set("discount_reason", inv.discount_reason);
  const dt = form.querySelector('[name="discount_type"]');
  // Legacy archived totals used a fixed amount, unlike old submitted forms.
  if (dt) {
    dt.value = InvoiceItems.discountMode(inv.discount_type, num(inv.discount) ? "abs" : "pct");
    syncUnitDisplay(dt);
  }
  // Anzahlung wiederherstellen und ggf. ausklappen.
  set("prepaid", inv.prepaid);
  set("prepaid_ref", inv.prepaid_ref);
  revealInvoiceExtras(form);

  if (items.length) {
    const keepPeriods = !!(window.CORRECTION_SOURCE || window.REVISION_TICKET);
    restoreItemFields(form, InvoiceItems.fromArchive(items, {keepPeriods}));
  }
}

function currentCustomer() {
  const el = document.querySelector('[name="buyer_name"]');
  const name = el && el.value.trim().toLowerCase();
  if (!name) return null;
  return (window.CUSTOMERS || []).find(
    (c) => (c.name || "").trim().toLowerCase() === name
  ) || null;
}

// Pool gespeicherter Positionen: bei gewähltem Kunden dessen Positionen,
// sonst die aller Kunden (nach Beschreibung dedupliziert).
function savedItemsPool() {
  const c = currentCustomer();
  const customers = window.CUSTOMERS || [];
  let src = [];
  if (c) src = c.items || [];
  else customers.forEach((x) => (x.items || []).forEach((it) => src.push(it)));
  const seen = new Set();
  const pool = [];
  src.forEach((it) => {
    const desc = (it.description || "").trim();
    if (!desc) return;
    const key = desc.toLowerCase();
    if (seen.has(key)) return;
    seen.add(key);
    pool.push(it);
  });
  return pool;
}

// ---- Eigene Positions-Combobox (gestyltes Dropdown statt <datalist>) -------
// Shared mechanics only: each dropdown keeps its contents and selection behavior.
class ComboDropdown {
  constructor(minWidth, menuClass = "") {
    this.minWidth = minWidth;
    this.menuClass = menuClass;
    this.menu = null;
    this.input = null;
    this.trigger = null;
    this.index = -1;
  }
  get isOpen() { return !!this.menu && !this.menu.hidden; }
  open(input, options, choose, trigger = input, index = -1) {
    if (!this.menu) {
      this.menu = document.createElement("div");
      this.menu.className = "combo-menu";
      if (this.menuClass) this.menu.classList.add(this.menuClass);
      this.menu.hidden = true;
      document.body.appendChild(this.menu);
    }
    this.input = input;
    this.trigger = trigger;
    this.index = index;
    this.options = options;
    this.choose = choose;
    this.menu.innerHTML = "";
    options.forEach(({label, detail}, i) => {
      const opt = document.createElement("div");
      opt.className = "combo-opt";
      opt.dataset.index = i;
      const text = document.createElement("span");
      text.className = "combo-opt-desc";
      text.textContent = label || "";
      opt.appendChild(text);
      if (detail) {
        const sub = document.createElement("span");
        sub.className = "combo-opt-price";
        sub.textContent = detail;
        opt.appendChild(sub);
      }
      if (i === index) opt.classList.add("active");
      opt.addEventListener("mousedown", ev => {
        ev.preventDefault(); // Keep focus on the input/trigger.
        choose(i);
      });
      this.menu.appendChild(opt);
    });
    this.menu.hidden = !options.length;
    if (trigger) trigger.setAttribute("aria-expanded", String(!!options.length));
    if (options.length) this.position(true);
  }
  close() {
    if (this.menu) this.menu.hidden = true;
    if (this.trigger) this.trigger.setAttribute("aria-expanded", "false");
    this.input = this.trigger = null;
    this.index = -1;
  }
  position(revealActive = false) {
    if (!this.isOpen || !this.trigger) return;
    const r = this.trigger.getBoundingClientRect();
    const {clientWidth, clientHeight} = document.documentElement;
    const gap = 3, margin = 4;
    const width = Math.min(Math.max(r.width, this.minWidth), clientWidth - 2 * margin);
    const style = this.menu.style;
    style.width = width + "px";
    style.left = Math.max(margin, Math.min(r.left, clientWidth - width - margin)) + "px";

    // Measure at the final width. Prefer opening below when the menu fits.
    const above = r.top - gap - margin;
    const below = clientHeight - r.bottom - gap - margin;
    style.setProperty("--menu-space", Math.max(0, above, below) + "px");
    const height = this.menu.getBoundingClientRect().height;
    const upwards = height > below && above > below;
    style.top = (upwards ? r.top - gap - height : r.bottom + gap) + "px";
    // Resizing can reflow labels or shrink the list. Never fight manual scrolling.
    if (revealActive) this.menu.querySelector(".active")?.scrollIntoView({block: "nearest"});
  }
  highlight(delta) {
    if (!this.isOpen) return;
    const opts = this.menu.querySelectorAll(".combo-opt");
    if (!opts.length) return;
    this.index = (this.index + delta + opts.length) % opts.length;
    opts.forEach((opt, i) => opt.classList.toggle("active", i === this.index));
    opts[this.index].scrollIntoView({block: "nearest"});
  }
  keydown(event, open, select = false) {
    const activate = event.key === "Enter" || (select && event.key === " ");
    if (!this.isOpen) {
      if (event.key === "ArrowDown" || (select && activate)) {
        open();
        event.preventDefault();
      }
    } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      this.highlight(event.key === "ArrowDown" ? 1 : -1);
      event.preventDefault();
    } else if (activate) {
      if (this.index >= 0 && this.options[this.index]) {
        this.choose(this.index);
        event.preventDefault();
      } else if (select) event.preventDefault();
    } else if (event.key === "Escape" || event.key === "Tab") this.close();
  }
}
const itemDropdown = new ComboDropdown(220);
const customerDropdown = new ComboDropdown(240);
const referenceDropdown = new ComboDropdown(240, "reference-menu");
const unitDropdown = new ComboDropdown(140);

function closeComboMenu() { itemDropdown.close(); }
// Wird bei Kundenwechsel / nach dem Speichern aufgerufen.
function refreshSavedItems() { closeComboMenu(); }
function openComboMenu(input) {
  const q = input.value.trim().toLowerCase();
  const pool = savedItemsPool().filter(
    it => !q || (it.description || "").toLowerCase().includes(q)
  );
  itemDropdown.open(input, pool.map(it => ({label: it.description, detail: it.unit_price})),
    i => chooseComboItem(input, pool[i]));
}

function chooseComboItem(input, it) {
  const row = input.closest(".item");
  if (!row) return;
  input.value = it.description || "";
  clearInvoiceInputError(input);
  if (it.quantity) clearInvoiceInputError(row.querySelector(".qty"));
  if (it.unit_price) clearInvoiceInputError(row.querySelector(".price"));
  if (it.quantity) row.querySelector(".qty").value = InvoiceItems.quantityInputValue(it.quantity);
  const u = row.querySelector(".unit");
  if (u && it.unit != null) {
    restoreItemUnit(u, it.unit);
    if (it.unit) clearInvoiceInputError(u);
  }
  syncUnitDisplay(u);
  if (it.unit_price) row.querySelector(".price").value = it.unit_price;
  closeComboMenu();
  recalc();
  schedulePreview();
}

// ---- Kunden-Combobox ----------------------------------------------------
function closeCustMenu() { customerDropdown.close(); }
function openCustMenu(input) {
  const q = input.value.trim().toLowerCase();
  const pool = (window.CUSTOMERS || []).map((c, i) => ({c, i}))
    .filter(({c}) => !q || (c.name || "").toLowerCase().includes(q));
  customerDropdown.open(input, pool.map(({c}) => ({
    label: c.name, detail: [c.city, c.vat_id].filter(Boolean).join(" · "),
  })), i => chooseCust(pool[i].i));
}
function selectedSavedCustomer() {
  return (window.CUSTOMERS || []).find(c =>
    c.name.toLowerCase() === lastSavedCustomerName.toLowerCase()) || null;
}
function customerActionPending() {
  return customerSavePending || customerSwitchPending || customerDeletionPending;
}
function updateCustomerActions() {
  const form = document.getElementById("invoice-form");
  if (!form) return;
  const name = form.querySelector('[name="buyer_name"]')?.value.trim();
  const changed = customerHasUnsavedChanges(true);
  const busy = customerActionPending();
  const save = document.getElementById("cust-save-btn");
  const remove = document.getElementById("cust-delete-btn");
  const create = document.getElementById("cust-new-btn");
  const saveItems = document.getElementById("save-items");
  if (saveItems) saveItems.disabled = busy;
  if (save) save.disabled = busy || !name || !changed;
  if (remove) remove.disabled = busy || !selectedSavedCustomer();
  if (create) create.disabled = busy;
  if (!changed) showPendingChange("customer", false);
}
function customerHasUnsavedChanges(includeName = false) {
  const form = document.getElementById("invoice-form");
  if (!form) return false;
  const saved = selectedSavedCustomer() || {};
  return [...form.querySelectorAll('[name^="buyer_"]')].some(el => {
    // The name input also filters the customer picker. Choosing a result is
    // intentional replacement of that search text, not a customer rename.
    if (el.name === "buyer_name" && !includeName) return false;
    const key = el.name.slice(6);
    let value = saved[key] || "";
    if (key === "country") value ||= "DE";
    if (key === "payment_term_days") {
      value = paymentTermDays(saved[key]) ?? 14;
      if (paymentTermDays(el.value) === value) return false;
    }
    return el.value.trim() !== String(value).trim();
  });
}
function confirmCustomerSwitch() {
  const dialog = document.getElementById("customer-switch-dialog");
  return new Promise(resolve => {
    dialog.returnValue = "cancel";
    dialog.addEventListener("close", () => resolve(dialog.returnValue === "discard"), {once: true});
    dialog.showModal();
  });
}
async function chooseCust(idx) {
  if (customerActionPending()) return;
  const isNew = idx === null;
  const target = isNew ? null : (window.CUSTOMERS || [])[idx];
  if (!isNew && !target) return;
  closeCustMenu();
  customerSwitchPending = true;
  updateCustomerActions();
  let switched = false;
  try {
    clearTimeout(customerSaveTimer);
    // Finish in-flight saves and suppress queued ones before comparing fields.
    await pendingCustomerSave;
    if (window.ChangeConfirmation || isNew) {
      if (customerHasUnsavedChanges(isNew) && !(await confirmCustomerSwitch())) return;
    }
    const sameCustomer = !isNew && target.name.toLowerCase() === lastSavedCustomerName.toLowerCase();
    if (isNew) {
      const form = document.getElementById("invoice-form");
      form.querySelectorAll('[name^="buyer_"]').forEach(el => {
        if (el.getAttribute?.("aria-invalid") === "true") clearInvoiceInputError(el);
        el.value = "";
        el.setCustomValidity("");
      });
      form.querySelector('[name="buyer_country"]').value = "DE";
      form.querySelector('[name="buyer_payment_term_days"]').value = "14";
      setCustomerIdentity("");
      updateStateField();
      applyCustomerTerm(14);
      form.querySelector('[name="buyer_name"]').focus();
      closeCustMenu();
    } else {
      const index = window.CUSTOMERS.findIndex(c => c.name === target.name);
      if (index < 0) return;
      fillCustomer(index);
    }
    showPendingChange("customer", false);
    autoSelectTreatment(sameCustomer || !!window.CORRECTION_SOURCE || !!window.REVISION_TICKET);
    refreshSavedItems();
    recalc();
    schedulePreview();
    switched = true;
  } finally {
    customerSwitchPending = false;
    updateCustomerActions();
    if (!switched) scheduleCustomerSave();
  }
}
// ---- Bezugs-Combobox (Storno/Korrektur) ----------------------------------
function closeRefMenu() { referenceDropdown.close(); }
function openRefMenu(input) {
  if (input.readOnly) return;
  const q = input.value.trim().toLowerCase();
  const kind = document.getElementById("doc_type")?.value;
  const pool = Array.from(referencesByNumber.values()).filter(
    r => canReference(r, kind) && (!q || (r.number || "").toLowerCase().includes(q))
  );
  referenceDropdown.open(input, pool.map(r => ({label: r.number, detail: r.date})),
    i => chooseRef(pool[i]));
}
let referenceLoadPending = false;
let dataDirectoryPending = false;
// These actions all drain the same save queue. Two concurrent drains would
// keep seeing each other's writes and enqueue new saves indefinitely.
function editorActionPending() {
  // Once handed to the browser a POST no longer drains the save queue.
  // A stopped navigation need not report an error to the old page, so keep
  // navigation available while still preventing any second export.
  return dataDirectoryPending || referenceLoadPending || issuerDeletionPending || issuerSwitchPending || languageSwitchPending ||
    invoiceSubmitState === "saving";
}
function loadReference(r) {
  const kind = document.getElementById("doc_type")?.value;
  const destination = r && r[kind];
  if (!destination || window.CORRECTION_SOURCE || window.REVISION_TICKET) return;
  return loadArchiveInvoice(() => window.location.assign(destination), true);
}
async function loadArchiveInvoice(navigate, loadingReference = false) {
  if (editorActionPending() || customerActionPending()) return;
  referenceLoadPending = true;
  try {
    if (invoiceHasContent(loadingReference)) {
      const dialog = document.getElementById(loadingReference ? "reference-load-dialog" : "archive-load-dialog");
      const accepted = await new Promise(resolve => {
        dialog.returnValue = "cancel";
        dialog.addEventListener("close", () => resolve(dialog.returnValue === "load"), {once: true});
        dialog.showModal();
      });
      if (!accepted) return;
    }
    // Opening an archive record must not rewrite untouched issuer data.
    // Drain queued writes and include edits still waiting for the debounce.
    const saved = loadingReference || sellerSaveTimer !== undefined ? flushSellerSaves() : pendingSellerSave;
    if (!await saved || sellerConflict) return;
    await pendingCustomerSave;
    await navigate();
  } catch (error) {
    changeError(error);
  } finally {
    referenceLoadPending = false;
  }
}
function chooseRef(r) {
  const kind = document.getElementById("doc_type")?.value;
  if (r[kind] && !window.CORRECTION_SOURCE && !window.REVISION_TICKET) {
    closeRefMenu();
    return loadReference(r);
  }
  if (referenceDropdown.input) {
    referenceDropdown.input.value = r.number || "";
    fillRefDate(referenceDropdown.input, true);
    schedulePreview();
  }
  closeRefMenu();
  return loadReference(r);
}
// ---- Eigenes Einheiten-Dropdown -----------------------------------------
// The native select remains the value holder for forms and exports.
function closeUnitMenu() { unitDropdown.close(); }

// A valid archived code (e.g. KGM) may be absent from the editor's short list.
// Keep it in this row so FormData never shifts subsequent units to earlier rows.
function restoreItemUnit(select, code) {
  select.value = code;
  if (select.selectedIndex === -1) {
    select.querySelector("option[hidden]")?.remove();
    const saved = new Option(code || "—", code, false, true);
    saved.hidden = true;
    select.add(saved);
  }
}
// Sichtbares Label aus der aktuellen Auswahl des versteckten <select> übernehmen.
function syncUnitDisplay(select) {
  if (!select) return;
  const opt = select.options[select.selectedIndex];
  const span = select.parentElement.querySelector(".unitsel-label");
  if (!span || !opt) return;
  let text = opt.text;
  const qtyunit = select.closest(".qtyunit");
  if (qtyunit) {
    const qty = qtyunit.querySelector(".qty");
    if (qty) {
      // Pauschal = Festbetrag: Menge fest auf 1, nicht editierbar ("2 pauschal" ist sinnlos).
      const lump = select.value === "LS";
      if (lump && qty.value !== "1") {
        qty.value = "1";
        clearInvoiceInputError(qty);
        recalc();
        schedulePreview();
      }
      qty.readOnly = lump;
      // Plural anzeigen, wenn es eine Mengen-Einheit ist und die Menge > 1 ist.
      if (opt.dataset.plural && num(qty.value) > 1) text = opt.dataset.plural;
    }
  }
  span.textContent = text;
}
function syncAllUnitDisplays(scope) {
  (scope || document).querySelectorAll(".unitsel select.unit").forEach(syncUnitDisplay);
}
function openUnitMenu(select) {
  const btn = select.parentElement.querySelector(".unitsel-btn");
  const options = [...select.options].filter(o => !o.hidden);
  unitDropdown.open(select, options.map(o => ({label: o.text})),
    i => chooseUnit(select, options[i].index), btn, options.indexOf(select.selectedOptions[0]));
}
function chooseUnit(select, i) {
  select.selectedIndex = i;
  syncUnitDisplay(select);
  closeUnitMenu();
  select.dispatchEvent(new Event("change", { bubbles: true })); // löst Vorschau-Update aus
}
async function saveCustomerItems() {
  if (customerActionPending()) return;
  const review = document.getElementById("review-items");
  if (review && !review.reportValidity()) return;
  const form = document.getElementById("invoice-form");
  const status = document.querySelector("#items-status");
  const name = (form.querySelector('[name="buyer_name"]').value || "").trim();
  if (!name) {
    if (status) status.textContent = window.MSG_NEED_NAME_ITEMS || "";
    return;
  }
  const fd = new URLSearchParams();
  fd.append("data_scope", window.ISSUER_SCOPE);
  // Positionen zeilenweise (ausgerichtet, leere Beschreibungen filtert der Server).
  for (const row of form.querySelectorAll("#items .item")) {
    const item = readCustomerItem(row);
    if (!item) return flashError(window.MSG_ACTION_FAILED);
    for (const [field, value] of Object.entries(item)) fd.append(field, value);
  }
  // Käuferdaten mitsenden, falls der Kunde neu angelegt werden muss.
  form.querySelectorAll('[name^="buyer_"]').forEach((el) => fd.append(el.name, el.value));
  clearTimeout(customerSaveTimer);
  customerSavePending = true;
  updateCustomerActions();
  try {
    await pendingCustomerSave;
    fd.append("prev_name", lastSavedCustomerName);
    const response = await changeFetch(window.CUSTOMER_ITEMS_SAVE_URL, { method: "POST", body: fd });
    const data = await response.json();
    if (!response.ok || !data.ok) {
      showCustomerInputErrors(data, fd);
      // Rows and values may have changed while waiting for the response.
      const current = new FormData(form);
      const errors = (data.errors || []).filter(({field, index = 0}) =>
        current.getAll(field)[index] === fd.getAll(field)[index]);
      if (errors.length) showInvoiceInputErrors(errors);
      if (status) status.textContent = data.message || window.MSG_ACTION_FAILED;
      flashError(data.message);
      return;
    }
    window.CUSTOMERS = data.customers;
    setCustomerIdentity(data.name);
    refreshSavedItems();
    if (status) status.textContent = (window.MSG_ITEMS_SAVED || "") + " (" + data.items.length + ")";
  } catch (error) {
    if (status && error.name !== "AbortError") status.textContent = window.MSG_ACTION_FAILED;
    changeError(error);
  } finally {
    customerSavePending = false;
    updateCustomerActions();
  }
}

let previewTimer;
let settingsOpen = false; // true, solange das Einstellungen-Panel offen ist
// Vorschau-Anfragen: laufende abbrechen (neueste gewinnt, Server rendert Veraltetes
// nicht zu Ende) + identische Eingaben nicht erneut rendern.
let _previewAbort = null;
let _lastMini = null;
let _miniCurrent = false;
let _resumeOnInteraction = false;
let languageHandoff = false;
let _drawerAbort = null;
let _drawerPages = null;
const A4_W = 794; // 210 mm bei 96 dpi – logische Breite der Mini-Vorschau
const A4_H = 1123; // 297 mm bei 96 dpi – A4-Höhe (eine Seite)
function fitPreviewColumn(col, wrap) {
  // Das gestapelte Layout nutzt wie bisher die volle Formularbreite.
  const style = getComputedStyle(col);
  if (style.position !== "sticky") return Infinity;

  // Vom ursprünglichen Layout-Start aus messen. Die Sticky-Position ändert
  // sich beim Scrollen, die Größe des Blatts soll dabei konstant bleiben.
  const layout = col.parentElement;
  const controls = col.getBoundingClientRect().height - wrap.getBoundingClientRect().height;
  const room = document.documentElement.clientHeight - layout.offsetTop - 2 * parseFloat(style.marginTop);
  const height = Math.max(120, room - controls);
  const borders = col.clientWidth - wrap.clientWidth;
  const width = Math.floor(height * A4_W / A4_H) + borders + "px";
  if (layout.style.getPropertyValue("--preview-width") !== width) {
    layout.style.setProperty("--preview-width", width);
  }
  return height;
}

function scaleMiniPreview() {
  const frame = document.getElementById("preview-frame");
  const inner = frame && frame.parentElement;
  const wrap = inner && inner.parentElement;
  if (!frame || !inner || !wrap) return;
  const available = previewColEl ? fitPreviewColumn(previewColEl, wrap) : Infinity;
  const wrapW = wrap.clientWidth;
  if (wrapW <= 0) return;
  const pageWidth = Math.min(wrapW, available * A4_W / A4_H);
  const scale = pageWidth / A4_W;
  const height = A4_H * scale;
  // Archiv-PDFs selbst auf die Blattbreite einpassen lassen. Nur die
  // HTML-Vorschau skalieren, für XML die volle Spaltenbreite nutzen.
  const type = frame.dataset.previewType;
  const width = type === "xml" ? wrapW : pageWidth;
  frame.style.width = (type ? width : A4_W) + "px";
  frame.style.height = (type ? height : A4_H) + "px";
  frame.style.transform = type ? "none" : "scale(" + scale + ")";
  inner.style.width = width + "px";
  inner.style.height = height + "px";
}
function cancelLivePreview() {
  if (previewTimer !== undefined) clearTimeout(previewTimer);
  _previewAbort?.abort();
}
function previewPaused() {
  return invoiceSubmitState === "saving" || languageSwitchPending;
}
function miniPreviewData(form) {
  const data = new URLSearchParams(new FormData(form));
  data.append("_full", "mini");
  return data;
}
function reuseMiniPreview(key) {
  if (key !== _lastMini?.key) return false;
  _miniCurrent = true;
  setPreviewHead(window.MSG_LIVE_PREVIEW);
  checkMiniPages();
  return true;
}
function previewHandedOff() {
  if (settingsOpen) return;
  // Blurring a field on submit may have queued the already displayed draft.
  // Conversely, saving a design during autosave can change the key without input.
  const form = document.getElementById("invoice-form");
  if (form && _lastMini && reuseMiniPreview(miniPreviewData(form).toString())) return;
  // Even a browser with the Navigation API can silently cancel the request.
  // Resume only its preview on the next interaction, never the submitted POST.
  _miniCurrent = false;
  setMiniHint("");
  _resumeOnInteraction = true;
  if (document.getElementById("preview-label")?.textContent === window.MSG_LIVE_PREVIEW) {
    setPreviewHead(window.MSG_PREVIEW_PAUSED);
  }
}
for (const type of ["pointerdown", "keydown", "focus"]) {
  window.addEventListener(type, event => {
    // Let an intentional submit supersede the pending redirect before any new fetch.
    if (languageHandoff && (event.target?.closest?.("#generate-btn") ||
        (event.key === "Enter" && event.target?.form?.id === "invoice-form"))) return;
    if (_resumeOnInteraction) updatePreview(true);
  });
}
// force=true erzwingt ein Rendern trotz unveränderter Eingabe (z. B. nachdem sich
// die Stammdaten geändert haben – die stecken nicht im invoice-form-FormData).
function updatePreview(force) {
  if (settingsOpen || previewPaused()) return;
  _resumeOnInteraction = false;
  const form = document.getElementById("invoice-form");
  const frame = document.getElementById("preview-frame");
  if (!form || !frame || !window.PREVIEW_URL) return;
  const data = miniPreviewData(form);
  // Cancel B even if we can reuse the displayed A for a quick A → B → A edit.
  cancelLivePreview();
  const key = data.toString();
  if (!force && reuseMiniPreview(key)) return;
  if (force) _lastMini = null; // the issuer can change outside the form
  _miniCurrent = false;
  const ctrl = new AbortController();
  _previewAbort = ctrl;
  fetch(window.PREVIEW_URL, { method: "POST", body: data, signal: ctrl.signal })
    .then(async (r) => {
      if (!r.ok) throw r;
      const html = await r.text();
      // Stale-Guard wie im Drawer: war die Antwort schon gepuffert, ist abort() ein
      // No-op – ohne den Check könnte eine überholte Antwort die neuere überschreiben.
      if (ctrl.signal.aborted || settingsOpen) return;
      languageHandoff = false;
      _lastMini = {key, revision: r.headers?.get("X-Preview-Revision")};
      _miniCurrent = true;
      setPreviewHead(window.MSG_LIVE_PREVIEW);
      frame.srcdoc = html;
    })
    .catch(() => {
      if (ctrl.signal.aborted || settingsOpen) return;
      _miniCurrent = false;
      setMiniHint("");
      const message = frame.srcdoc ? window.MSG_PREVIEW_STALE : window.MSG_NO_PREVIEW;
      setPreviewHead(message);
      announce(message);
    });
  // Der ausgeklappte Drawer zeigt das echte PDF und wird NICHT live aktualisiert
  // (PDF-Rendern ist zu langsam für jede Eingabe) -> nur beim Öffnen, s. openPreviewDrawer.
}
function setMiniHint(message) {
  const hint = document.getElementById("preview-pages-hint");
  if (!hint) return;
  hint.textContent = message ? " " + message : "";
  hint.hidden = !message;
}
// HTML overflow only suggests checking the PDF. Either response may arrive
// first, so match their content revisions even when fonts finish loading late.
function checkMiniPages() {
  const frame = document.getElementById("preview-frame");
  if (!frame) return;
  const measure = () => {
    if (settingsOpen || frame.dataset.previewType || !_miniCurrent) {
      setMiniHint("");
      return;
    }
    if (_drawerPages && _drawerPages.revision === _lastMini?.revision) {
      const pages = _drawerPages.pages;
      setMiniHint(pages > 1 ? window.MSG_PREVIEW_MULTIPAGE.replace("{pages}", pages) : "");
      return;
    }
    try {
      const doc = frame.contentDocument;
      const b = doc && doc.body;
      if (!b) return;
      // Eine PDF-Seite fasst nur den Inhaltsbereich (Blatthöhe minus oberer/unterer
      // Rand) – nicht die volle Blatthöhe. Daher die Inhalt-Unterkante gegen
      // (clientHeight − paddingBottom) prüfen; sonst gelten Rechnungen, die nur in den
      // unteren Rand ragen (= im PDF schon Seite 2), fälschlich als einseitig.
      // scrollHeight taugt nicht: overflow:hidden + fixe Höhe deckeln es bei clientHeight.
      const pb = parseFloat(doc.defaultView.getComputedStyle(b).paddingBottom) || 0;
      const last = b.lastElementChild;
      const contentBottom = last ? last.offsetTop + last.offsetHeight : b.scrollHeight;
      const overflow = contentBottom > b.clientHeight - pb + 4;
      setMiniHint(overflow ? window.MSG_PREVIEW_OVERFLOW : "");
    } catch (e) {}
  };
  measure();
  // #R6: nach dem Laden der Schriften IM iframe erneut messen – vorher kann der Text
  // noch umfließen und die Überlauf-Messung verfälschen.
  try {
    const doc = frame.contentDocument;
    if (doc && doc.fonts && doc.fonts.ready) doc.fonts.ready.then(measure).catch(() => {});
  } catch (e) {}
}
// Ausgeklappte Ansicht: echtes (visuelles) PDF mit korrekten Seitenumbrüchen.
function updateDrawerPreview() {
  const drawer = document.getElementById("preview-drawer");
  const frame = document.getElementById("drawer-frame");
  const form = document.getElementById("invoice-form");
  if (!drawer || drawer.hidden || !frame || !form || !window.PREVIEW_PDF_URL) return;
  const data = new URLSearchParams(new FormData(form));
  // #R4: laufende Drawer-Anfrage abbrechen, sonst kann eine langsamere ältere Antwort
  // nach einer neueren landen und ein veraltetes PDF zeigen.
  if (_drawerAbort) _drawerAbort.abort();
  const ctrl = new AbortController();
  _drawerAbort = ctrl;
  fetch(window.PREVIEW_PDF_URL, { method: "POST", body: data, signal: ctrl.signal })
    .then(async (r) => {
      if (!r.ok) throw r;
      const blob = await r.blob();
      if (ctrl.signal.aborted || drawer.hidden) return; // überholt oder inzwischen zu
      if (frame._objUrl) URL.revokeObjectURL(frame._objUrl);
      frame._objUrl = URL.createObjectURL(blob);
      frame.removeAttribute("srcdoc");
      frame.src = frame._objUrl;
      const revision = r.headers.get("X-Preview-Revision");
      const pages = Number(r.headers.get("X-Preview-Pages"));
      if (revision && Number.isSafeInteger(pages) && pages > 0) {
        _drawerPages = {revision, pages};
        checkMiniPages();
      }
    })
    .catch((err) => {
      if (ctrl.signal.aborted || drawer.hidden || err?.name === "AbortError") return;
      frame.removeAttribute("src");
      frame.srcdoc =
        "<!doctype html><meta charset='utf-8'><body style='font:14px sans-serif;padding:40px;color:#888'>" +
        (window.MSG_NO_PREVIEW || "") + "</body>";
    });
}
function schedulePreview(force) {
  cancelLivePreview(); // invalidate immediately, also during the debounce
  _miniCurrent = false;
  setMiniHint("");
  if (force) _lastMini = null;
  if (previewPaused()) return;
  // 250 ms: spürbar schneller als 350; überholte Anfragen werden ohnehin abgebrochen.
  previewTimer = setTimeout(() => updatePreview(force), 250);
}

function openPreviewDrawer() {
  const drawer = document.getElementById("preview-drawer");
  if (!drawer) return;
  drawer.hidden = false;
  document.body.classList.add("drawer-open");
  const frame = document.getElementById("drawer-frame");
  if (frame && settingsOpen && lastPreviewUrl) {
    if (_drawerAbort) _drawerAbort.abort();
    frame.removeAttribute("srcdoc");
    frame.src = lastPreviewUrl;
    return;
  }
  if (frame) {
    frame.removeAttribute("src");
    frame.srcdoc =
      "<!doctype html><meta charset='utf-8'><body style='font:14px sans-serif;padding:40px;color:#888'>" +
      (window.MSG_PREVIEW_LOADING || "") + "</body>";
  }
  updateDrawerPreview();
}
function closePreviewDrawer() {
  const drawer = document.getElementById("preview-drawer");
  if (!drawer) return;
  drawer.hidden = true;
  document.body.classList.remove("drawer-open");
  if (_drawerAbort) { _drawerAbort.abort(); _drawerAbort = null; } // laufenden PDF-Fetch stoppen
  // Blob-URL des PDFs freigeben (sonst bleibt es bis zum nächsten Öffnen im Speicher).
  const frame = document.getElementById("drawer-frame");
  if (frame && frame._objUrl) {
    frame.removeAttribute("src");
    URL.revokeObjectURL(frame._objUrl);
    frame._objUrl = null;
  }
}

function changeFetch(url, options, interactive = true) {
  return window.ChangeConfirmation ? window.ChangeConfirmation.fetch(url, options, interactive) : fetch(url, options);
}
function changeError(error) {
  if (error.name !== "AbortError") flashError();
}
function showPendingChange(kind, pending) {
  const notice = document.getElementById(kind + "-change-pending");
  if (notice) notice.hidden = !pending;
}
let sellerSaveTimer;
let pendingSellerSave = Promise.resolve(true);
let issuerDeletionPending = false;
let sellerConflict = false;
function showSellerConflict(message) {
  sellerConflict = true;
  const notice = document.getElementById("master-conflict");
  if (notice) notice.hidden = false;
  const details = document.getElementById("master-data");
  if (details) details.open = true;
  if (notice) notice.scrollIntoView({block: "center"});
  if (message) flashError(message);
}
function autosaveSeller(interactive = false) {
  if (window.ISSUER_RETIRED || window.REVISION_TICKET) return Promise.resolve(true);
  if (issuerDeletionPending || sellerConflict) return Promise.resolve(false);
  const form = document.getElementById("settings-form");
  if (!form || !window.SELLER_AUTOSAVE_URL) return Promise.resolve(true);
  // Nach dem Speichern Vorschau auffrischen (Stammdaten fließen ins PDF ein, stehen
  // aber nicht im invoice-form -> force, sonst greift die Dedup-Sperre).
  const body = new FormData(form);
  pendingSellerSave = pendingSellerSave.then(() => {
    if (sellerConflict) return false;
    const revision = form.querySelector('[name="seller_revision"]');
    // Queued edits use the revision returned by the previous completed save.
    body.set("seller_revision", revision.value);
    return changeFetch(window.SELLER_AUTOSAVE_URL, { method: "POST", body }, interactive)
      .then(async (r) => {
        showPendingChange("master", r.status === 428);
        if (r.status === 428) return false;
        if (r.status === 409) {
          const data = await r.json();
          // A pending export only blocks saves until it has been reviewed.
          // Preserve the actual profile revision for the next save attempt.
          const recovery = document.getElementById("export-recovery");
          if (data.pending_export && recovery) {
            recovery.querySelector("p").textContent = data.message;
            recovery.hidden = false;
            if (interactive) recovery.scrollIntoView({block: "center"});
            return false;
          }
          showSellerConflict(data.message);
          return false;
        }
        if (!r.ok) throw new Error("save failed");
        const savedRevision = r.headers.get("X-Seller-Revision");
        if (savedRevision !== revision.value) {
          _lastMini = null;
          _miniCurrent = false;
        }
        revision.value = savedRevision;
        updatePreview(true);
        const select = document.getElementById("issuer-select");
        const label = body.get("profile_label") || body.get("name");
        const option = select && [...select.options].find((o) => o.value === window.ISSUER_ID);
        if (option && label) option.textContent = label;
        return true;
      })
      .catch((error) => {
        if (error.name === "AbortError") showPendingChange("master", true);
        changeError(error);
        return false;
      });
  });
  return pendingSellerSave;
}
function scheduleSellerSave() {
  if (issuerDeletionPending || sellerConflict) return;
  clearTimeout(sellerSaveTimer);
  sellerSaveTimer = setTimeout(autosaveSeller, 700);
}

async function flushSellerSaves({waitForCustomer = false} = {}) {
  const form = document.getElementById("settings-form");
  const state = () => {
    const fields = form ? snapshotForm(form) : {};
    delete fields.seller_revision;
    return JSON.stringify(fields);
  };
  // Edits remain possible while saving. Drain queued writes and capture edits
  // still waiting for their debounce before allowing navigation or export.
  for (;;) {
    clearTimeout(sellerSaveTimer);
    const before = state();
    const saving = autosaveSeller(true);
    const queued = pendingSellerSave;
    if (!(await saving)) return false;
    if (waitForCustomer) {
      // Customer writes can start while the seller request is still in flight.
      // Recheck the seller snapshot after both queues have settled.
      let customer;
      do {
        customer = pendingCustomerSave;
        await customer;
      } while (customer !== pendingCustomerSave);
    }
    if (queued === pendingSellerSave && before === state()) return true;
  }
}

let customerSaveTimer;
let customerSavePending = false;
let customerDeletionPending = false;
let customerToDelete = "";
let customerSwitchPending = false;
let pendingCustomerSave = Promise.resolve();
function showCustomerInputErrors(data, body, focus = true) {
  if (!data?.form_errors?.length) return false;
  const input = document.querySelector('[name="buyer_name"]');
  // A delayed response must not mark a name the user has already changed.
  if (input?.value.trim() === (body.get("buyer_name") || "").trim()
      && lastSavedCustomerName === body.get("prev_name")) {
    showInvoiceInputErrors(data.form_errors, focus);
  }
  return true;
}
function customerFields(form) {
  // There is no reason to include the (potentially very long) invoice here.
  const fields = new FormData();
  fields.append("data_scope", window.ISSUER_SCOPE);
  form.querySelectorAll('[name^="buyer_"]').forEach(el => fields.append(el.name, el.value));
  return fields;
}
function autosaveCustomer() {
  if (customerActionPending()) return pendingCustomerSave;
  // Keep a new customer as a draft until the user explicitly saves it. Otherwise
  // the first typing pause creates a partial record and later input looks like
  // an overwrite of an existing customer, requiring change confirmation.
  if (!selectedSavedCustomer()) return;
  const form = document.getElementById("invoice-form");
  if (!form || !window.CUSTOMER_AUTOSAVE_URL) return;
  const nameEl = form.querySelector('[name="buyer_name"]');
  if (!nameEl || !nameEl.value.trim()) return;
  const fd = customerFields(form);
  fd.append("prev_name", lastSavedCustomerName);
  pendingCustomerSave = pendingCustomerSave.then(() => {
    if (customerActionPending()) return null;
    return changeFetch(window.CUSTOMER_AUTOSAVE_URL, { method: "POST", body: fd }, false)
    .then(async (r) => {
      showPendingChange("customer", r.status === 428);
      const data = await r.json();
      if (r.status >= 400 && r.status !== 428 && !data.form_errors?.length) flashError(data.message);
      return data;
    })
    .then((d) => {
      if (showCustomerInputErrors(d, fd, false)) return;
      if (d && d.name) {
        setCustomerIdentity(d.name);
        if (d.customer) {
          const list = window.CUSTOMERS || (window.CUSTOMERS = []);
          const oldName = fd.get("prev_name") || d.name;
          const saved = list.find(c => c.name.toLowerCase() === oldName.toLowerCase())
            || list.find(c => c.name.toLowerCase() === d.name.toLowerCase());
          if (saved) Object.assign(saved, d.customer);
          else list.push(d.customer);
        }
      }
    })
    .catch(() => {})
    .finally(updateCustomerActions);
  });
  return pendingCustomerSave;
}
function scheduleCustomerSave() {
  updateCustomerActions();
  if (customerActionPending()) return;
  clearTimeout(customerSaveTimer);
  customerSaveTimer = setTimeout(autosaveCustomer, 700);
}

document.addEventListener("input", (e) => {
  if (e.target.closest("#settings-form")) {
    scheduleSellerSave();
    if (e.target.name === "vat_id" || e.target.name === "tax_number") updateTaxnrHint();
    // Bank-/Kontofelder ändern -> Auswähler live nachziehen.
    if (["iban", "bic", "bank_name", "account_name", "account_number", "bank_kind", "routing", "swift"].includes(e.target.name)
        || (e.target.name || "").startsWith("acct_")) syncBankSelector();
    validateMasterData();
    return;
  }
  if (e.target.form?.id !== "invoice-form") return;
  if (e.target.type === "date") refreshClearedDateValidity(e.target);
  if (e.target.name === "currency") updateDiscTypeLabels();
  // The change handler first selects the tax treatment for the new country.
  if (e.target.id !== "buyer_country") {
    recalc();
    schedulePreview();
  }
  // A correction keeps its original deadline unless the payment term is edited.
  if (e.target.name === "buyer_payment_term_days"
      || (e.target.name === "issue_date" && !window.CORRECTION_SOURCE && !window.REVISION_TICKET)) {
    const days = paymentTermDays(document.querySelector('[name="buyer_payment_term_days"]')?.value);
    if (days !== null) setDueDateFromTerm(days);
  }
  if (e.target.classList.contains("qty")) {
    const qu = e.target.closest(".qtyunit");
    if (qu) syncUnitDisplay(qu.querySelector(".unit")); // Plural/Singular nachziehen
  }
  if (e.target.name && e.target.name.startsWith("buyer_")) scheduleCustomerSave();
  if (e.target.name === "ref_date") document.querySelector("[name='_auto_ref_number']").value = "";
  if (e.target.classList.contains("ref-name")) { fillRefDate(e.target); openRefMenu(e.target); }
  if (e.target.matches('#items [name="description"]')) openComboMenu(e.target);
  if (e.target.classList.contains("cust-name")) openCustMenu(e.target);
});
document.addEventListener("change", (e) => {
  if (e.target.name === "ref_number" || e.target.id === "doc_type") {
    const input = document.querySelector('[name="ref_number"]');
    const reference = referencesByNumber.get(input?.value.trim());
    if (reference) { closeRefMenu(); loadReference(reference); }
  }
  // Bankkonto über das Custom-Menü gewählt (chooseUnit feuert "change") -> Vorschau.
  if (e.target.id === "bank-account-select") schedulePreview();
  // Kontotyp umgeschaltet -> passende Feldgruppe (data-kind) zeigen, Auswähler + Save.
  if (e.target.classList.contains("acct-kind")) {
    const head = e.target.closest(".acct-head");
    if (head) head.dataset.kind = e.target.value === "intl" ? "intl" : "iban";
    syncBankSelector();
    if (e.target.closest("#settings-form")) { scheduleSellerSave(); validateMasterData(); }
  }
});
document.addEventListener("focusin", (e) => {
  if (e.target.matches('#items [name="description"]')) openComboMenu(e.target);
  if (e.target.classList.contains("cust-name")) openCustMenu(e.target);
  if (e.target.classList.contains("ref-name")) openRefMenu(e.target);
});
document.addEventListener("keydown", (e) => {
  if (e.target.matches('#items [name="description"]'))
    itemDropdown.keydown(e, () => openComboMenu(e.target));
  if (e.target.classList?.contains("cust-name"))
    customerDropdown.keydown(e, () => openCustMenu(e.target));
  if (e.target.classList?.contains("ref-name"))
    referenceDropdown.keydown(e, () => openRefMenu(e.target));
  if (e.target.closest(".unitsel-btn")) {
    const select = e.target.closest(".unitsel").querySelector("select.unit");
    if (select) unitDropdown.keydown(e, () => openUnitMenu(select), true);
  }
});
document.addEventListener("mousedown", (e) => {
  const inMenu = e.target.closest(".combo-menu");
  const combo = e.target.closest(".combo");
  if (!combo && !inMenu) closeComboMenu();
  if (!e.target.closest(".unitsel") && !inMenu) closeUnitMenu();
  const inCustCombo = combo && combo.querySelector(".cust-name");
  if (!inCustCombo && !inMenu) closeCustMenu();
  const inRefCombo = combo && combo.querySelector(".ref-name");
  if (!inRefCombo && !inMenu) closeRefMenu();
  if (!e.target.closest("#format-trigger") && !e.target.closest("#format-menu")) closeFormatMenu();
});
// Tastaturbedienung des Format-Menüs (ZUGFeRD/XRechnung) im Titel.
document.addEventListener("keydown", (e) => {
  const trigger = document.getElementById("format-trigger");
  if (!trigger || e.target !== trigger) return;
  const m = document.getElementById("format-menu");
  if (!m || m.hidden) {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { openFormatMenu(); e.preventDefault(); }
    return; // Enter/Leertaste öffnen über die native Button-Aktivierung (Klick-Handler)
  }
  const opts = [...m.querySelectorAll(".combo-opt")];
  let i = opts.findIndex((o) => o.classList.contains("active"));
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    i = (i + (e.key === "ArrowDown" ? 1 : -1) + opts.length) % opts.length;
    opts.forEach((o, j) => o.classList.toggle("active", j === i));
    e.preventDefault();
  } else if (e.key === "Enter" || e.key === " ") {
    if (opts[i]) chooseFormat(opts[i].dataset.profile);
    e.preventDefault(); // verhindert, dass die native Button-Aktivierung das Menü gleich wieder togglet
  } else if (e.key === "Escape") {
    closeFormatMenu();
  }
});
function repositionMenus(event) {
  const revealActive = event.type === "resize";
  [itemDropdown, customerDropdown, referenceDropdown, unitDropdown].forEach(menu => menu.position(revealActive));
  const fm = document.getElementById("format-menu");
  if (fm && !fm.hidden) positionFormatMenu();
}
window.addEventListener("scroll", repositionMenus, true);
window.addEventListener("resize", repositionMenus);
document.addEventListener("change", (e) => {
  if (e.target.form?.id !== "invoice-form" && e.target.form?.id !== "settings-form") return;
  if (e.target.id === "tax_treatment") showNote();
  if (e.target.id === "doc_type") toggleRefFields(true);
  if (e.target.classList.contains("disc-type") || e.target.name === "unit") recalc();
  if (e.target.id === "buyer_country") {
    // WA and NT can refer to different states across countries.
    updateStateField("");
    autoSelectTreatment();
    recalc();
  }
  if (e.target.name?.startsWith("buyer_")) updateCustomerActions();
  schedulePreview();
});
document.addEventListener("click", (e) => {
  const langLink = e.target.closest(".langswitch a");
  if (langLink) {
    e.preventDefault();
    if (!window.ISSUER_SCOPE) return switchLanguage(langLink.href);
    // Bind the redirect to the live editor, including a verified folder move.
    const language = new URL(langLink.href);
    const next = new URL(window.FORM_URL, language);
    next.searchParams.set("draft_scope", window.ISSUER_SCOPE);
    language.searchParams.set("next", next.pathname + next.search);
    return switchLanguage(language.href);
  }
  if (e.target.closest("#format-trigger")) {
    const m = document.getElementById("format-menu");
    if (m && m.hidden) openFormatMenu();
    else closeFormatMenu();
    return;
  }
  const fmtOpt = e.target.closest("#format-menu .combo-opt");
  if (fmtOpt) {
    chooseFormat(fmtOpt.dataset.profile);
    return;
  }
  if (e.target.closest("#cust-new-btn")) {
    chooseCust(null);
    return;
  }
  // "Kunde speichern" ohne Seiten-Reload: Scrollposition bleibt, Bestätigung als
  // Toast; die Combobox-Datenbasis (window.CUSTOMERS) wird aus der Antwort erneuert.
  if (e.target.id === "cust-save-btn") {
    e.preventDefault();
    if (customerActionPending() || e.target.disabled) return;
    clearTimeout(customerSaveTimer);
    const form = document.getElementById("invoice-form");
    const btn = e.target;
    customerSavePending = true;
    updateCustomerActions();
    const body = customerFields(form);
    return pendingCustomerSave.then(() => {
      body.append("prev_name", lastSavedCustomerName);
      return changeFetch(btn.getAttribute("formaction"), {
        method: "POST", body, headers: { "X-Requested-With": "fetch" },
      });
    })
      .then((r) => r.json())
      .then((d) => {
        if (d.ok) {
          showPendingChange("customer", false);
          if (d.customers) window.CUSTOMERS = d.customers;
          setCustomerIdentity((body.get("buyer_name") || "").trim());
          const name = form.querySelector('[name="buyer_name"]');
          if (name.getAttribute?.("aria-invalid") === "true" && name.value.trim() === lastSavedCustomerName) {
            const status = document.getElementById("items-status");
            if (status && status.textContent === document.getElementById("invoice-input-error-buyer_name-0")?.textContent) {
              status.textContent = "";
            }
            clearInvoiceInputError(name);
          }
          flashOk(d.message);
        } else if (!showCustomerInputErrors(d, body)) {
          flashError(d.message);
        }
      })
      .catch(changeError)
      .finally(() => {
        customerSavePending = false;
        updateCustomerActions();
      });
  }
  if (e.target.id === "cust-delete-btn") {
    if (customerActionPending()) return;
    const saved = selectedSavedCustomer();
    if (!saved) return;
    customerToDelete = saved.name;
    if (window.ChangeConfirmation) {
      return document.getElementById("cust-delete-confirm").click();
    }
    const m = document.getElementById("cust-delete-modal");
    const message = document.getElementById("cust-del-message");
    if (message) message.textContent = message.dataset.template.replace("{name}", customerToDelete);
    if (m) m.hidden = false;
    return;
  }
  if (e.target.id === "cust-delete-cancel" || e.target.id === "cust-delete-modal") {
    const m = document.getElementById("cust-delete-modal");
    if (m) m.hidden = true;
    customerToDelete = "";
    return;
  }
  // Kunde löschen ohne Reload: fetch -> Toast, Felder leeren, Liste aktualisieren.
  if (e.target.id === "cust-delete-confirm") {
    if (customerActionPending() || !customerToDelete) return;
    customerDeletionPending = true;
    updateCustomerActions();
    clearTimeout(customerSaveTimer);
    const form = document.getElementById("invoice-form");
    const fd = new FormData();
    fd.append("data_scope", window.ISSUER_SCOPE);
    fd.append("buyer_name", customerToDelete);
    e.target.disabled = true;
    return pendingCustomerSave.then(() => changeFetch(e.target.dataset.url, {
      method: "POST", body: fd, headers: { "X-Requested-With": "fetch" },
    }))
      .then((r) => r.json())
      .then((d) => {
        const m = document.getElementById("cust-delete-modal");
        if (m) m.hidden = true;
        if (d.ok) {
          if (d.customers) window.CUSTOMERS = d.customers;
          form.querySelectorAll('[name^="buyer_"]').forEach((el) => { el.value = ""; });
          const cc = form.querySelector('[name="buyer_country"]'); if (cc) cc.value = "DE";
          const term = form.querySelector('[name="buyer_payment_term_days"]'); if (term) term.value = "14";
          setCustomerIdentity("");
          showPendingChange("customer", false);
          updateStateField();
          applyCustomerTerm(14);
          autoSelectTreatment();
          recalc();
          refreshSavedItems();
          flashOk(d.message);
          schedulePreview();
        } else { flashError(d.message); }
      })
      .catch(changeError)
      .finally(() => {
        customerDeletionPending = false;
        customerToDelete = "";
        e.target.disabled = false;
        updateCustomerActions();
      });
  }
  // Erststart: Datenordner per nativem Dialog wählen.
  if (e.target.id === "onboard-browse") {
    browseDataDir(e.target, document.getElementById("onboard-dir-input"));
    return;
  }
  // Weiteres Bankkonto hinzufügen (Vorlage klonen) bzw. entfernen.
  if (e.target.id === "add-account") {
    const tpl = document.getElementById("acct-template");
    const wrap = document.getElementById("extra-accounts");
    if (tpl && wrap) {
      wrap.appendChild(tpl.content.cloneNode(true));
      const first = wrap.lastElementChild && wrap.lastElementChild.querySelector("input");
      if (first) first.focus();
    }
    return;
  }
  const accRemove = e.target.closest(".acct-remove");
  if (accRemove) {
    const block = accRemove.closest(".extra-account");
    if (block) { block.remove(); scheduleSellerSave(); syncBankSelector(); } // entfernen + speichern
    return;
  }
  const unitTrigger = e.target.closest(".unitsel-btn, .unitsel .combo-caret");
  if (unitTrigger) {
    const sel = unitTrigger.closest(".unitsel").querySelector("select.unit");
    if (sel) {
      if (unitDropdown.input === sel && unitDropdown.menu && !unitDropdown.menu.hidden) closeUnitMenu();
      else openUnitMenu(sel);
    }
    return;
  }
  const caret = e.target.closest(".combo-caret");
  if (caret) {
    const input = caret.parentElement.querySelector(".combo-input");
    if (input && input.classList.contains("cust-name")) {
      if (customerDropdown.input === input && customerDropdown.menu && !customerDropdown.menu.hidden) closeCustMenu();
      else {
        input.focus();
        openCustMenu(input);
      }
    } else if (input && input.classList.contains("ref-name")) {
      if (referenceDropdown.input === input && referenceDropdown.menu && !referenceDropdown.menu.hidden) closeRefMenu();
      else {
        input.focus();
        openRefMenu(input);
      }
    } else if (input) {
      if (itemDropdown.input === input && itemDropdown.menu && !itemDropdown.menu.hidden) closeComboMenu();
      else {
        input.focus();
        openComboMenu(input);
      }
    }
    return;
  }
  if (e.target.closest("#add-row")) {
    addRow();
    schedulePreview();
  }
  if (e.target.id === "save-items") saveCustomerItems();
  const addX = e.target.closest(".add-extras");
  if (addX) {
    const extra = addX.closest(".item-extra");
    if (extra) showExtras(extra.previousElementSibling, true);
    schedulePreview();
  }
  const delX = e.target.closest(".del-extras");
  if (delX) {
    const extra = delX.closest(".item-extra");
    if (extra) showExtras(extra.previousElementSibling, false);
    recalc();
    schedulePreview();
  }
  if (e.target.closest(".del")) {
    const rows = document.querySelectorAll("#items .position-row");
    const row = e.target.closest(".position-row");
    if (rows.length > 1 && row) {
      // Mehrere Positionen: entfernen – mit Undo (Node behält Werte/Extras und
      // wird beim Rückgängig an alter Stelle wieder eingesetzt).
      const parent = row.parentNode;
      const nextSibling = row.nextElementSibling;
      row.remove();
      recalc();
      schedulePreview();
      announce(window.MSG_ITEM_DELETED || "");
      flashUndo(window.MSG_ITEM_DELETED, () => {
        // Falls #items zwischenzeitlich umgebaut wurde (z. B. Kunde geladen),
        // sind parent/nextSibling evtl. veraltet -> robust wieder einsetzen.
        const container = parent && parent.isConnected ? parent : document.getElementById("items");
        if (!container) return;
        if (nextSibling && nextSibling.parentNode === container) container.insertBefore(row, nextSibling);
        else container.appendChild(row);
        recalc();
        schedulePreview();
      });
    } else if (row) {
      clearPosition(row); // einzige Position: nur Inhalt leeren
      recalc();
      schedulePreview();
    }
  }
});

// Export only after the current master data was saved and checked for conflicts.
let invoiceSubmitState = "idle";
function resetInvoiceSubmission() {
  if (invoiceSubmitState !== "submitted") return;
  invoiceSubmitState = "idle";
  const button = document.getElementById("generate-btn");
  if (button) button.disabled = false;
}
window.addEventListener("pageshow", (event) => {
  // Back navigation may restore the disabled button and JS state from bfcache.
  if (!event.persisted) return;
  languageHandoff = false;
  resetInvoiceSubmission();
  updatePreview(true);
});
let lastNavigationSignal = null;
window.navigation?.addEventListener("navigate", (event) => {
  lastNavigationSignal = event.signal;
  if (!languageSwitchPending) languageHandoff = false;
  const exporting = event.sourceElement?.id === "invoice-form" && event.formData;
  if (!languageSwitchPending && !exporting) return;
  event.signal.addEventListener("abort", () => {
    // The POST was interrupted even if another navigation has already taken over.
    // Unlock the form without replaying it. Only the preview follows the latest navigation.
    if (lastNavigationSignal === event.signal) languageHandoff = false;
    if (exporting) resetInvoiceSubmission();
    // Stop also cancels fetches started in this handler. Wait until the next frame.
    requestAnimationFrame(() => {
      if (lastNavigationSignal === event.signal && invoiceSubmitState === "idle") updatePreview(true);
    });
  }, {once: true});
});
// Keep both forms in place. A pending export can prevent autosave, so a
// full-page confirmation could discard unsubmitted seller and invoice edits.
async function reviewInterruptedExport(form, button) {
  if (invoiceSubmitState !== "idle" || editorActionPending()) return;
  // The pending document lives on disk. Send only the editor context,
  // independent of the number of items in the current draft.
  const body = new URLSearchParams({_review_pending: "1"});
  for (const name of ["issuer", "data_scope", "output_scope", "correction_source", "doc_type",
                      "correction_revision", "revision_ticket"]) {
    const field = form.elements.namedItem(name);
    if (field) body.set(name, field.value);
  }
  button.disabled = true;
  invoiceSubmitState = "saving";
  try {
    clearTimeout(sellerSaveTimer);
    await pendingSellerSave;
    const response = await changeFetch(form.action, {method: "POST", body});
    const result = await response.json();
    if (!response.ok || !result.ok) {
      flashError(result.message);
      return;
    }
    refreshArchiveReferences(result);
    const recovery = document.getElementById("export-recovery");
    recovery.hidden = true;
    document.getElementById("export-recovered")?.remove();
    const notice = document.createElement("div");
    notice.className = "callout";
    recovery.after(notice);
    notice.id = "export-recovered";
    notice.setAttribute("role", "status");
    notice.textContent = result.message;
  } catch (error) {
    changeError(error);
  } finally {
    invoiceSubmitState = "idle";
    button.disabled = false;
    updatePreview(true);
  }
}
document.addEventListener("submit", async (e) => {
  const form = e.target;
  if (form.id !== "invoice-form") return;
  if (e.submitter?.name === "_review_pending" && window.ChangeConfirmation) {
    e.preventDefault();
    await reviewInterruptedExport(form, e.submitter);
    return;
  }
  if (e.submitter && e.submitter.hasAttribute("formaction")) return; // nur der Erzeugen-Button
  e.preventDefault();
  if (invoiceSubmitState !== "idle" || editorActionPending() || customerActionPending()) return;
  if (sellerConflict) { showSellerConflict(); return; }
  const treatment = document.querySelector("#tax_treatment");
  const vat = form.querySelector('[name="buyer_vat_id"]');
  if (treatment && (treatment.value === "eu_reverse" || treatment.value === "non_eu") && vat && !vat.value.trim()) {
    vat.setCustomValidity(window.MSG_NEED_BUYER_VAT || "VAT ID required");
    // A quick focus change can cancel WebKit's deferred validation scroll.
    const field = vat.closest("label") || vat;
    field.scrollIntoView({block: "nearest", inline: "nearest"});
    vat.reportValidity();
    vat.focus();
    return;
  }
  invoiceSubmitState = "saving";
  // WebKit can reject a preview fetch as a network error during navigation.
  // Stop it before flushing saves, including the refresh triggered by autosave.
  cancelLivePreview();
  // WebKit can also reject autosave while the previous language redirect is pending.
  if (languageHandoff) {
    languageHandoff = false;
    window.stop();
  }
  const button = e.submitter;
  if (button) button.disabled = true;
  clearTimeout(sellerSaveTimer);
  try {
    // The editor stays usable while saving. A changed invoice needs a new click.
    // A rename and a switch to an existing customer can look identical.
    const snapshot = () => JSON.stringify([lastSavedCustomerName, invoiceFieldValues({forExport: true})]);
    const invoice = snapshot();
    if (!(await flushSellerSaves({waitForCustomer: true}))) return;
    if (sellerConflict || issuerDeletionPending || customerActionPending() || invoice !== snapshot()) {
      flashError(window.MSG_EXPORT_CHANGED);
      return;
    }
    if (!form.reportValidity()) return;
    const revision = document.getElementById("settings-form")?.querySelector('[name="seller_revision"]');
    const expected = form.querySelector('[name="seller_revision"]');
    if (revision && expected) expected.value = revision.value;
    // A previous language navigation can still be waiting for its redirect.
    // This POST carries its own draft and supersedes both saved views.
    try { window.InvoiceDraft.clear(languageDraftKey()); }
    catch { /* Export uses the form itself, even without browser storage. */ }
    form.addEventListener("formdata", appendInactiveDraft, {once: true});
    // Both snapshots are now final. /generate reviews the customer itself.
    // Cancel only existing timers. A stopped navigation can leave this page
    // editable without notifying us, so later input must still schedule saves.
    clearTimeout(sellerSaveTimer);
    clearTimeout(customerSaveTimer);
    form.submit();
    invoiceSubmitState = "submitted";
    previewHandedOff();
  } finally {
    if (invoiceSubmitState === "saving") {
      invoiceSubmitState = "idle";
      if (button) button.disabled = false;
      updatePreview(true);
    }
  }
});
document.addEventListener("input", (e) => {
  if (e.target.name === "buyer_vat_id") e.target.setCustomValidity("");
});

// Server-Flashes (nach Redirects, z. B. Generate-Fehler) als Toasts zeigen –
// es gibt keine Banner mehr. Mehrere Meldungen nacheinander (gestaffelt).
(window.FLASHES || []).forEach(([cat, msg], i) => {
  setTimeout(() => (cat === "err" ? flashError(msg) : flashOk(msg)), i * 4200);
});

// "Stammdaten speichern" ohne Seiten-Reload: Scrollposition bleibt, Toast statt
// Banner; danach Vorschau auffrischen (Stammdaten fließen ins PDF ein).
const settingsFormEl = document.getElementById("settings-form");
const masterReload = document.getElementById("master-reload");
function reloadMasterData() {
  let target;
  try { target = saveNavigationDraft(); }
  catch (error) { return changeError(error); }
  // Changing only the fragment would keep the stale master data on screen.
  if (window.location.pathname + window.location.search === window.FORM_URL) {
    window.history.replaceState(window.history.state, "", target);
    window.location.reload();
  } else {
    window.location.assign(window.FORM_URL + target);
  }
}
if (masterReload) masterReload.addEventListener("click", reloadMasterData);
if (settingsFormEl) {
  settingsFormEl.addEventListener("submit", (e) => {
    e.preventDefault();
    clearTimeout(sellerSaveTimer);
    autosaveSeller(true).then((ok) => { if (ok) flashOk(window.MSG_MASTER_SAVED); });
  });
}

// A profile change starts a fresh invoice. Wait for pending master-data saves,
// and never quietly discard a filled invoice form.
const issuerCreateDialog = document.getElementById("issuer-create-dialog");
if (issuerCreateDialog) {
  document.getElementById("issuer-add-button").addEventListener("click", () => issuerCreateDialog.showModal());
  document.getElementById("issuer-create-cancel").addEventListener("click", () => issuerCreateDialog.close());
}
async function setDefaultIssuer(button) {
  if (button.disabled || issuerDeletionPending) return false;
  button.disabled = true;
  const body = new FormData();
  body.append("issuer", window.ISSUER_ID);
  try {
    const response = await fetch(button.dataset.url, {
      method: "POST", body, headers: {"X-Data-Scope": window.ISSUER_SCOPE, "X-Requested-With": "fetch"},
    });
    const data = await response.json();
    if (!response.ok || !data.ok) throw new Error("default issuer save failed");
    button.querySelector(".issuer-default-label").textContent = button.dataset.savedLabel;
    button.querySelector(".issuer-default-check").removeAttribute("hidden");
    return true;
  } catch {
    button.disabled = false;
    flashError();
    return false;
  }
}
const issuerDefaultButton = document.getElementById("issuer-default-button");
if (issuerDefaultButton) issuerDefaultButton.addEventListener("click", () => setDefaultIssuer(issuerDefaultButton));

const issuerDeleteDialog = document.getElementById("issuer-delete-dialog");
if (issuerDeleteDialog) {
  document.getElementById("issuer-delete-button").addEventListener("click", () => {
    if (window.ChangeConfirmation) {
      deleteIssuer(document.getElementById("issuer-delete-form"));
      return;
    }
    const form = document.getElementById("settings-form");
    const label = form.querySelector('[name="profile_label"]')?.value.trim()
      || form.querySelector('[name="name"]')?.value.trim();
    if (label) document.getElementById("issuer-delete-name").textContent = label;
    issuerDeleteDialog.showModal();
  });
  document.getElementById("issuer-delete-cancel").addEventListener("click", () => issuerDeleteDialog.close());
  document.getElementById("issuer-delete-form").addEventListener("submit", (event) => {
    event.preventDefault();
    deleteIssuer(event.currentTarget);
  });
}

async function deleteIssuer(form) {
  const button = document.getElementById("issuer-delete-confirm");
  if (!button || issuerDeletionPending) return false;
  issuerDeletionPending = true;
  button.disabled = true;
  clearTimeout(sellerSaveTimer);
  let deleted = false;
  try {
    // Drain already queued writes before deletion and suppress any new autosave.
    await pendingSellerSave;
    const response = await changeFetch(form.action, {method: "POST", body: new FormData(form)});
    const data = await response.json();
    if (!response.ok || !data.ok) {
      document.getElementById("issuer-delete-dialog").close();
      flashError(data.message);
      return false;
    }
    window.location.assign(data.next_url);
    deleted = true;
    return true;
  } catch (error) {
    document.getElementById("issuer-delete-dialog").close();
    changeError(error);
    return false;
  } finally {
    if (!deleted) {
      issuerDeletionPending = false;
      button.disabled = false;
      scheduleSellerSave();
    }
  }
}

function invoiceFieldValues({forExport = false} = {}) {
  const form = document.getElementById("invoice-form");
  if (!form) return [];
  // Include repeating items and optional inputs. The hidden format selector is
  // user-editable, unlike issuer IDs, revision tokens and other bookkeeping.
  return [...form.querySelectorAll('input[name]:not([type=hidden]), select[name], textarea[name], #profile')]
    .map(el => {
      // Editing the default account alone doesn't create an invoice draft.
      // Export, however, must compare the exact payment details at click time.
      if (!forExport && el.name === "bank_account" && el.selectedIndex <= 0) return [el.name, ""];
      if (forExport && el.name === "bank_account") {
        // The selection key normalizes payment fields. PDF and XML keep their
        // spelling, and the PDF falls back to the issuer name for the payee.
        const account = collectAccounts().find(a => a.key === el.value);
        if (account) {
          const payee = account.holder || settingsFormEl.querySelector('[name="name"]')?.value.trim() || "";
          return [el.name, el.value, account.paymentFields, payee];
        }
      }
      return [el.name, el.type === "checkbox" ? el.checked : el.value];
    });
}
function invoiceHasContent(loadingReference = false) {
  const fields = invoiceFieldValues();
  return fields.length !== initialInvoiceFields.length || fields.some(([name, value], i) => {
    // Choosing an archived reference is itself a change to these three fields.
    if (loadingReference && ["doc_type", "ref_number", "ref_date"].includes(name)) return false;
    return name !== initialInvoiceFields[i][0] || value !== initialInvoiceFields[i][1];
  });
}
function confirmIssuerSwitch() {
  const dialog = document.getElementById("issuer-switch-dialog");
  return new Promise((resolve) => {
    dialog.returnValue = "";
    dialog.addEventListener("close", () => resolve(dialog.returnValue === "switch"), {once: true});
    dialog.showModal();
  });
}
let issuerSwitchPending = false;
async function switchIssuer(form) {
  const select = document.getElementById("issuer-select");
  const target = select && select.value;
  // Also reset ignored changes so the selector always names the loaded form.
  if (select) select.value = window.ISSUER_ID;
  if (editorActionPending()) return;
  if (form.id === "issuer-switch-form" && target === window.ISSUER_ID) return;
  issuerSwitchPending = true;
  if (select) select.disabled = true;
  let submitted = false;
  try {
    if (invoiceHasContent() && !(await confirmIssuerSwitch())) return;
    clearTimeout(sellerSaveTimer);
    if (await flushSellerSaves()) {
      // Native form submission omits disabled controls, including this select.
      if (select) select.disabled = false;
      if (form.id === "issuer-switch-form") select.value = target;
      form.submit();
      submitted = true;
    }
  } finally {
    if (select) {
      select.disabled = false;
      if (!submitted) select.value = window.ISSUER_ID;
    }
    issuerSwitchPending = false;
  }
}
for (const id of ["issuer-switch-form", "issuer-create-form"]) {
  const form = document.getElementById(id);
  if (!form) continue;
  if (id === "issuer-switch-form") {
    document.getElementById("issuer-select").addEventListener("change", () => form.requestSubmit());
    document.getElementById("issuer-switch-submit").hidden = true;
  }
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const editIssuer = form.querySelector('[name="edit_issuer"]');
    if (editIssuer) editIssuer.value = document.getElementById("master-data").open ? "1" : "0";
    switchIssuer(form);
  });
}

function languageDraftKey() {
  const key = "erechnung:lang:" + (window.ISSUER_SCOPE || "legacy") + ":" + (window.ISSUER_ID || "default");
  if (window.REVISION_TICKET) return key + ":revision:" + window.REVISION_TICKET;
  return window.CORRECTION_SOURCE ? key + ":correction:" + window.CORRECTION_SOURCE : key;
}

function saveNavigationDraft() {
  const form = document.getElementById("invoice-form");
  return window.InvoiceDraft.save(languageDraftKey(), form && snapshotCustomerDraft(form));
}

let languageSwitchPending = false;
document.addEventListener("submit", async (event) => {
  if (!event.target.matches?.(".archive-revise-form")) return;
  event.preventDefault();
  const button = event.submitter;
  if (button?.disabled) return;
  if (button) button.disabled = true;
  try {
    await loadArchiveInvoice(async () => {
      const response = await changeFetch(event.target.action, {method: "POST", body: new FormData(event.target)}, true);
      const data = await response.json();
      if (!response.ok || !data.url) throw new Error(data.message || window.MSG_ACTION_FAILED);
      window.location.assign(data.url);
    });
  } finally {
    if (button) button.disabled = false;
  }
});

async function switchLanguage(url) {
  if (editorActionPending() || customerActionPending()) return;
  languageSwitchPending = true;
  cancelLivePreview();
  let navigating = false;
  try {
    // Existing master-data edits are only saved after explicit confirmation.
    // Cancelling or a failed save leaves the current form open with all edits.
    if (!(await flushSellerSaves())) return;
    const target = saveNavigationDraft();
    if (settingsOpen) {
      const pane = document.getElementById("settings-pane");
      const archiveForm = pane.querySelector("#archive-issuer-form");
      const panelUrl = new URL(archiveForm?.action || settingsPanelUrl || window.SETTINGS_PANEL_URL, window.location.href);
      if (archiveForm) {
        panelUrl.search = new URLSearchParams(new FormData(archiveForm)).toString();
        // Loading locks the filters at the currently visible archive values.
        // FormData omits disabled controls; retain them for language restoration.
        for (const select of archiveForm.querySelectorAll("select:disabled")) {
          panelUrl.searchParams.set(select.name, select.value);
        }
      }
      sessionStorage.setItem(languageDraftKey() + ":settings", JSON.stringify({
        url: panelUrl.href, selection: window.ArchiveSelection?.capture(pane),
      }));
    }
    window.location.assign(url + target);
    languageHandoff = true;
    navigating = true;
    previewHandedOff();
  } catch (error) {
    changeError(error);
  } finally {
    languageSwitchPending = false;
    if (!navigating) updatePreview(true);
  }
}

// Restoration from either the creation dialog or archive keeps the same identity.
// Like any issuer switch, it waits for saves and asks before discarding a draft.
document.addEventListener("submit", (event) => {
  if (!event.target.matches(".issuer-restore-form")) return;
  event.preventDefault();
  return switchIssuer(event.target);
});

// Konto-Auswähler VOR den Restore-Pfaden aufbauen, damit restoreForm (Sprachwechsel)
// und applyDraft die gespeicherte Konto-Auswahl in existierende Optionen schreiben.
syncBankSelector();

// Capture the defaults before restoring an unsaved draft or a failed export.
const initialInvoiceFields = invoiceFieldValues();
let restoredFromLang = false;
(function restoreAfterLangSwitch() {
  let raw;
  try { raw = window.InvoiceDraft.take(languageDraftKey()); }
  catch { /* A submitted draft can still be restored without browser storage. */ }
  if (!window.SUBMITTED_FORM && !raw) return;
  try {
    const parsed = {...(window.SUBMITTED_FORM || JSON.parse(raw))};
    // Both a rejected export and a cancelled confirmation can return a POST.
    // Only restore these inputs, with explicitly submitted fields taking priority.
    for (const name of ["due_date", "ref_number", "ref_date", "_auto_ref_number"]) {
      const draft = parsed["_draft_" + name];
      if (draft && !parsed[name]) parsed[name] = draft;
    }
    const form = document.getElementById("invoice-form");
    // A language switch or an unrelated validation error can also reload
    // the editor with a newly assigned design. Make that visible on retry.
    const design = form.querySelector('[name="design_revision"]');
    if (parsed._review_design || (design && (parsed.design_revision?.[0] ?? design.dataset.default) !== design.value)) {
      document.getElementById("export-design-conflict").hidden = false;
    }
    // An unchecked acknowledgement is absent from FormData. Never silently
    // adopt the new revision from a language-switch GET for an older draft.
    const revision = form.querySelector('input[type="hidden"][name="correction_revision"]');
    if (revision && parsed.correction_revision?.[0] !== revision.value) {
      revision.replaceWith(document.getElementById("correction-conflict-template").content.cloneNode(true));
    }
    restoreForm(form, parsed);
    if (!parsed._customer_identity) setCustomerIdentity(currentCustomer()?.name);
    updateStateField((parsed.buyer_state || [])[0]); // Staat-Auswahl nach Sprachwechsel wiederherstellen
    restoredFromLang = true;
  } catch (e) {
    /* ignorieren */
  }
})();

if (!restoredFromLang) applyDraft();
// Even a plain GET can restore a local draft via its URL fragment. Keep the
// inputs in FormData but block editing and export until restoration finishes.
document.getElementById("invoice-form")?.removeAttribute("inert");
document.getElementById("generate-btn")?.removeAttribute("inert");
// Without a matching option FormData omits the field, which is indistinguishable
// from an old client using defaults. Keep an explicit empty first option across
// retries and language switches. Native required blocks it until a valid choice.
for (const select of document.querySelectorAll("#tax_treatment, #doc_type")) {
  if (select.selectedIndex !== -1) continue;
  const prompt = new Option("—", "");
  prompt.hidden = true;
  select.prepend(prompt);
  select.selectedIndex = 0;
  if (!window.FORM_ERRORS.some(error => error.field === select.name)) {
    showInvoiceInputErrors([{field: select.name, message: window.MSG_INVALID_OPTION}], false);
  }
}
updateCustomerActions();
// Nach restoreForm (Sprachwechsel) kann der Bank-Select-Wert gesetzt worden sein,
// ohne dass das sichtbare Trigger-Label folgte -> einmal nachziehen.
syncUnitDisplay(document.getElementById("bank-account-select"));

const previewFrameEl = document.getElementById("preview-frame");
if (previewFrameEl) previewFrameEl.addEventListener("load", function () { scaleMiniPreview(); checkMiniPages(); });
window.addEventListener("resize", scaleMiniPreview);
// Zeilenumbrüche in Titeln, Buttons und Hinweis können den Platz für A4
// ändern. Änderungen erst im nächsten Frame anwenden (WebKit-Resize-Schleife).
const previewColEl = previewFrameEl && previewFrameEl.closest(".preview-col");
if (previewColEl && window.ResizeObserver) {
  const previewSizeObserver = new ResizeObserver(() => requestAnimationFrame(scaleMiniPreview));
  previewSizeObserver.observe(document.querySelector("header"));
  for (const element of previewColEl.querySelectorAll(".preview-head, .preview-actions, .preview-note")) {
    previewSizeObserver.observe(element);
  }
}
// Nach dem Laden der Schriften erneut skalieren (Layout kann sich noch verschieben).
if (document.fonts && document.fonts.ready) document.fonts.ready.then(scaleMiniPreview);

const previewExpandBtn = document.getElementById("preview-expand");
if (previewExpandBtn) previewExpandBtn.addEventListener("click", openPreviewDrawer);
const drawerCloseBtn = document.getElementById("drawer-close");
if (drawerCloseBtn) drawerCloseBtn.addEventListener("click", closePreviewDrawer);
const previewDrawer = document.getElementById("preview-drawer");
if (previewDrawer)
  previewDrawer.addEventListener("click", (e) => {
    if (e.target === previewDrawer) closePreviewDrawer();
  });
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    const d = document.getElementById("preview-drawer");
    if (d && !d.hidden) closePreviewDrawer();
    const m = document.getElementById("cust-delete-modal");
    if (m && !m.hidden) m.hidden = true;
    closeFormatMenu();
    closeRowMenus();
  }
});

// Archiv-Overflow-Menüs (⋯): Klick außerhalb oder Escape schließt.
function closeRowMenus(except) {
  document.querySelectorAll("details.row-menu[open]").forEach((d) => {
    if (d !== except) d.removeAttribute("open");
  });
}
document.addEventListener("click", (e) => {
  closeRowMenus(e.target.closest("details.row-menu"));
});

showNote();
applyProfile();
updateTaxnrHint();
validateMasterData();
toggleRefFields();
updateStateField();
syncItemExtras();
syncAllUnitDisplays();
updateDiscTypeLabels();
refreshSavedItems();
recalc();
updatePreview();

// === Einstellungen-/Archiv-Panel (In-Place auf der Startseite) ==============
let lastPreviewUrl = null;

// Screenreader-Ansage (Live-Region).
function announce(msg) {
  const el = document.getElementById("a11y-live");
  if (el && msg) el.textContent = msg;
}

// Kurz sichtbare Fehlermeldung (macht still scheiternde AJAX-Aktionen sichtbar).
let _toastTimer;
function normalizeBankNumber(value) {
  return value.replace(/\s+/g, "").toUpperCase();
}

// Keep the versioned key in sync with invoice_core.account_key. A local
// account number alone can be shared by banks with different routing codes.
function collectAccounts() {
  const form = document.getElementById("settings-form");
  if (!form) return [];
  const accounts = [];
  function add(box, prefix) {
    const field = name => box.querySelector('[name="' + prefix + name + '"]')?.value.trim() || "";
    const kind = field(prefix ? "kind" : "bank_kind") || "iban";
    const intl = kind === "intl";
    const paymentFields = [field(intl ? "account_number" : "iban"),
      intl ? field("routing") : "", field(intl ? "swift" : "bic")];
    const [number, routing, code] = paymentFields.map(normalizeBankNumber);
    if (!number) return;
    const bank = field("bank_name"), holder = field("account_name");
    const key = "bank:v1:" + JSON.stringify([kind, number, routing, code, bank, holder]);
    accounts.push({key, paymentFields, number, bank, routing, code, holder, box});
  }
  add(form, "");
  form.querySelectorAll(".extra-account").forEach(box => add(box, "acct_"));
  return accounts;
}

function restoreBankSelection(select, stored) {
  if (stored == null || stored === "") return;
  const key = String(stored);
  const options = Array.from(select.options);
  // Match select_account's legacy default for issuers without an account.
  if (!options.length && key === "0") return;
  const legacy = options.filter(o => o.dataset?.number === normalizeBankNumber(key));
  if (options.some(o => o.value === key)) select.value = key;
  else if (legacy.length === 1) select.value = legacy[0].value;
  else if (!legacy.length && /^(?:0|[1-9]\d{0,8})$/.test(key) && options[Number(key)]) {
    // Historical indices were written without leading zeroes.
    select.selectedIndex = Number(key);
  } else {
    // Preserve an unresolved choice across language changes and failed exports.
    // An empty value is only safe when there is no default bank to fall back to.
    if (!options.length) select.add(new Option(select.dataset.none, ""));
    const prompt = document.createElement("option");
    prompt.textContent = select.dataset.choose;
    prompt.value = "bank:v1:unresolved";
    select.prepend(prompt);
    select.selectedIndex = 0;
    document.getElementById("bank-select-wrap").hidden = false;
  }
  syncUnitDisplay(select);
}

// Nativen Ordner-Dialog öffnen und den gewählten Pfad ins Eingabefeld schreiben –
// genutzt vom Erststart-Dialog und vom Datenordner-Feld in den Einstellungen.
function browseDataDir(btn, input) {
  btn.disabled = true;
  fetch(window.DATA_DIR_BROWSE_URL, { method: "POST" })
    .then((r) => r.json())
    .then((d) => { if (d.ok && d.path && input) input.value = d.path; })
    .catch(() => flashError())
    .finally(() => { btn.disabled = false; });
}

function acctDisplay(a) {
  const tail = "…" + a.number.slice(-4);
  return a.bank ? a.bank + " · " + tail : tail;
}

function syncBankSelector() {
  const wrap = document.getElementById("bank-select-wrap");
  const sel = document.getElementById("bank-account-select");
  if (!wrap || !sel) return;
  const accts = collectAccounts();
  const prev = sel.value;
  const source = sel.options[sel.selectedIndex]?.accountSource;
  sel.innerHTML = "";
  wrap.hidden = accts.length < 2;
  for (const a of accts) {
    const o = document.createElement("option");
    o.value = a.key;
    o.dataset.number = a.number;
    o.accountSource = a.box;
    const label = acctDisplay(a);
    const duplicate = accts.some(other => other !== a && acctDisplay(other) === label);
    o.textContent = duplicate ? [label, a.routing, a.code, a.holder].filter(Boolean).join(" · ") : label;
    sel.appendChild(o);
  }
  // Keep the selected row while editing its bank details. Removing the row
  // requires a fresh choice instead of silently switching payment accounts.
  const current = accts.find(a => a.key === prev) || accts.find(a => a.box === source);
  restoreBankSelection(sel, current?.key || prev || accts[0]?.key);
}

// Toast-Element (einmalig) anlegen oder wiederverwenden – Basis für beide Toasts.
function makeToast(id, className, role) {
  let el = document.getElementById(id);
  if (!el) {
    el = document.createElement("div");
    el.id = id;
    el.className = className;
    el.setAttribute("role", role);
    document.body.appendChild(el);
  }
  return el;
}

function flashError(msg) {
  const el = makeToast("toast", "toast", "alert");
  el.className = "toast"; // ggf. Erfolgs-Stil vom letzten flashOk zurücksetzen
  el.textContent = msg || window.MSG_ACTION_FAILED || "Fehler";
  el.hidden = false;
  clearTimeout(_toastTimer);
  _toastTimer = setTimeout(() => { el.hidden = true; }, 4000);
}

// Erfolgs-Toast (grün) – gleiche Mechanik wie flashError, andere Optik.
function flashOk(msg) {
  const el = makeToast("toast", "toast", "status");
  el.className = "toast toast-ok";
  el.textContent = msg || "";
  el.hidden = false;
  clearTimeout(_toastTimer);
  _toastTimer = setTimeout(() => { el.hidden = true; }, 4000);
}

// Toast mit „Rückgängig"-Aktion (z. B. nach dem Löschen einer Position).
let _undoTimer;
function flashUndo(msg, onUndo) {
  const el = makeToast("undo-toast", "toast toast-undo", "status");
  el.textContent = "";
  const span = document.createElement("span");
  span.textContent = msg || "";
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "toast-undo-btn";
  btn.textContent = window.MSG_UNDO || "Rückgängig";
  el.append(span, btn);
  el.hidden = false;
  const dismiss = () => { el.hidden = true; };
  clearTimeout(_undoTimer);
  _undoTimer = setTimeout(dismiss, 6000);
  btn.onclick = () => { clearTimeout(_undoTimer); dismiss(); if (onUndo) onUndo(); };
}

function setPreviewHead(label) {
  const head = document.getElementById("preview-label");
  if (head && label) head.textContent = label;
}

// Original-PDF direkt laden: Layout, Seitenumbrüche und Daten bleiben erhalten.
// Beim Zeilenwechsel verwirft der Browser die vorherige iframe-Navigation.
function showInvoicePreview(url, label, type = "pdf") {
  const frame = document.getElementById("preview-frame");
  if (!frame) return;
  frame.dataset.previewType = type;
  frame.removeAttribute("srcdoc");
  frame.src = url + (type === "pdf" ? "#toolbar=0&navpanes=0&view=FitH" : "");
  scaleMiniPreview();
  checkMiniPages();
  setPreviewHead(label);
}

// Eine Archiv-Zeile in der Vorschau zeigen (für Hover UND Fokus).
function previewRow(row) {
  const key = row.dataset.previewUrl || row.dataset.viewUrl;
  if (!key || key === lastPreviewUrl) return;
  lastPreviewUrl = key;
  const fileCell = row.querySelector(".arch-id");
  const label = fileCell ? fileCell.textContent.trim() : "";
  if (row.dataset.previewUrl) showInvoicePreview(row.dataset.previewUrl, label, row.dataset.previewType);
  else showNoPreview(label);
}

function clearArchivePreview() {
  const drawer = document.getElementById("drawer-frame");
  if (lastPreviewUrl && drawer?.getAttribute("src") === lastPreviewUrl) {
    closePreviewDrawer();
    drawer.removeAttribute("src");
  }
  lastPreviewUrl = null;
  showNoPreview(window.MSG_LIVE_PREVIEW);
}

// Platzhalter, falls ein Archiv-Eintrag keine Vorschau-URL enthält.
function showNoPreview(label) {
  const frame = document.getElementById("preview-frame");
  if (!frame) return;
  delete frame.dataset.previewType;
  const msg = (window.MSG_NO_PREVIEW || "Keine Vorschau vorhanden").replace(/[<>&]/g, "");
  frame.removeAttribute("src");
  frame.srcdoc =
    '<!doctype html><meta charset="utf-8">' +
    '<body style="margin:0;height:100vh;display:flex;align-items:center;' +
    'justify-content:center;font:14px -apple-system,BlinkMacSystemFont,sans-serif;' +
    'color:#9aa0a6;background:#fff">' + msg + "</body>";
  scaleMiniPreview();
  setPreviewHead(label);
}

// Zurück in die Live-HTML-Vorschau.
function restoreLivePreview() {
  const frame = document.getElementById("preview-frame");
  if (frame) {
    frame.removeAttribute("src");
    delete frame.dataset.previewType;
    frame.srcdoc = "";
  }
  setPreviewHead(window.MSG_LIVE_PREVIEW);
  scaleMiniPreview();
  schedulePreview(true); // Stammdaten könnten sich geändert haben -> Dedup umgehen
}

// Replacing the archive panel also replaces its dependency card. Reuse an
// in-flight check or recent result, but allow retry after a failed request.
let dependencyCheck;
let dependencyExpires = 0;
async function loadDepsAsync() {
  const slot = document.getElementById("deps-card");
  if (!slot || !window.SETTINGS_DEPINFO_URL) return;
  if (!dependencyCheck || Date.now() >= dependencyExpires) {
    dependencyExpires = Date.now() + 5 * 60 * 1000;
    dependencyCheck = fetch(window.SETTINGS_DEPINFO_URL)
      .then(response => response.ok ? response.text() : Promise.reject(response))
      .catch(() => { dependencyCheck = null; });
  }
  const html = await dependencyCheck;
  if (!slot.isConnected) return;
  if (html) slot.innerHTML = html;
  else slot.textContent = window.MSG_ACTION_FAILED;
}

let settingsPanelUrl;
let settingsPanelLoadId = 0;
async function loadSettingsPanel(url = settingsPanelUrl || window.SETTINGS_PANEL_URL, options, keepSelection = false, initialSelection = null) {
  const pane = document.getElementById("settings-pane");
  if (!pane || !url) return false;
  const loadId = ++settingsPanelLoadId;
  try {
    const response = await fetch(url, options);
    if (!response.ok) throw new Error("archive load failed");
    const html = await response.text();
    if (loadId !== settingsPanelLoadId) return false;
    const selection = keepSelection ? window.ArchiveSelection?.capture(pane) : initialSelection;
    settingsPanelUrl = url;
    pane.innerHTML = html;
    window.ArchiveSelection?.init(pane, selection);
    loadDepsAsync();
    return true;
  } catch (error) {
    if (loadId === settingsPanelLoadId) flashError();
    return false;
  } finally {
    if (loadId === settingsPanelLoadId) pane.ariaBusy = "false";
  }
}

async function switchArchive(form) {
  if (form.ariaBusy === "true") return;
  const url = new URL(form.action, window.location.href);
  url.search = new URLSearchParams(new FormData(form)).toString();
  const selects = form.querySelectorAll("select");
  const keepSelection = window.ArchiveSelection?.isSortChange(form);
  form.ariaBusy = "true";
  // Until loading succeeds, the label must still describe the visible invoices.
  // Lock both controls so a second change cannot submit the rolled-back issuer.
  selects.forEach(select => {
    select.value = [...select.options].find(option => option.defaultSelected).value;
    select.disabled = true;
  });
  try {
    if (await loadSettingsPanel(url.toString(), undefined, keepSelection)) {
      clearArchivePreview();
    }
  } finally {
    selects.forEach(select => { select.disabled = false; });
    form.ariaBusy = "false";
  }
}

function moveRevisionTicket(ticket) {
  // The URL-safe ticket also occurs in the server-rendered customer actions
  // and preview URLs, which do not all submit the invoice form.
  const replace = url => url.replace(window.REVISION_TICKET, ticket);
  for (const key of ["PREVIEW_URL", "PREVIEW_PDF_URL", "CUSTOMER_AUTOSAVE_URL", "CUSTOMER_ITEMS_SAVE_URL"]) {
    window[key] = replace(window[key]);
  }
  const invoice = document.getElementById("invoice-form");
  invoice.action = replace(invoice.action);
  invoice.elements.revision_ticket.value = ticket;
  const save = document.getElementById("cust-save-btn");
  const remove = document.getElementById("cust-delete-confirm");
  save.formAction = replace(save.formAction);
  remove.dataset.url = replace(remove.dataset.url);
  document.querySelectorAll(".langswitch a").forEach(link => { link.href = replace(link.href); });
  window.REVISION_TICKET = ticket;
}

async function saveDataDirectory(form) {
  // An export or language switch must not leave with the pre-move credentials.
  if (editorActionPending()) return;
  dataDirectoryPending = true;
  try {
    // The settings pane may have been refreshed after another tab reconnected.
    // Both the original editor and this form must belong to the folder being moved.
    // The archive filter may show a different issuer from the open invoice.
    const url = new URL(form.action);
    url.searchParams.set("issuer", window.ISSUER_ID);
    const body = new FormData(form);
    const output = document.querySelector('#invoice-form [name="output_scope"]');
    if (output) body.set("output_scope", output.value);
    if (window.REVISION_TICKET) body.set("revision_ticket", window.REVISION_TICKET);
    const correction = document.querySelector('#invoice-form [name="correction_revision"]');
    if (window.CORRECTION_SOURCE) {
      body.set("correction_source", window.CORRECTION_SOURCE);
      body.set("doc_type", document.getElementById("doc_type").value);
      body.set("correction_revision", correction.value);
    }
    const response = await fetch(url, {
      method: "POST", body,
      headers: {"X-Requested-With": "fetch", "X-Data-Scope": window.ISSUER_SCOPE},
    });
    const data = await response.json();
    if (!response.ok || !data.ok) { flashError(data.message); return; }
    // Saving the current path must not rebind a draft to a replaced archive.
    if (data.issuer_scope !== window.ISSUER_SCOPE) {
      if (!data.issuer_scope || (output && !data.output_scope) ||
          (window.REVISION_TICKET && !data.revision_ticket) ||
          (window.CORRECTION_SOURCE && !data.correction_revision)) { flashError(); return; }
      if (window.REVISION_TICKET) moveRevisionTicket(data.revision_ticket);
      // Changing only the value leaves an outstanding review checkbox unchecked.
      if (window.CORRECTION_SOURCE) correction.value = data.correction_revision;
      if (data.form_url) {
        window.FORM_URL = data.form_url;
        window.history.replaceState(window.history.state, "", data.reload_url || window.FORM_URL);
      }
      refreshArchiveReferences(data);
      window.ISSUER_SCOPE = data.issuer_scope;
      if (output) output.value = data.output_scope;
      document.querySelectorAll('input[name="data_scope"]').forEach(field => {
        field.value = data.issuer_scope;
      });
    }
    flashOk(data.message);
  } catch (error) {
    flashError();
    return;
  } finally {
    dataDirectoryPending = false;
  }
  await loadSettingsPanel();
}

function openSettings(initialSelection = null) {
  const pane = document.getElementById("settings-pane");
  const content = document.getElementById("form-content");
  const btn = document.getElementById("settings-toggle");
  if (!pane || !content) return;
  settingsOpen = true;
  if (_previewAbort) _previewAbort.abort();
  checkMiniPages();
  // Switch immediately, even when a large or synced archive is slow to read.
  // Never expose the previous panel's actions while fresh data is loading.
  pane.innerHTML = document.getElementById("settings-loading").innerHTML;
  pane.ariaBusy = "true";
  pane.hidden = false;
  content.hidden = true;
  if (btn) {
    btn.textContent = btn.dataset.close;
    btn.classList.add("active");
    btn.setAttribute("aria-expanded", "true");
  }
  pane.focus({ preventScroll: true });
  window.scrollTo(0, 0);
  const loading = loadSettingsPanel(undefined, undefined, false, initialSelection);
  const loadId = settingsPanelLoadId;
  return loading.then((loaded) => {
    if (!settingsOpen || loadId !== settingsPanelLoadId) return;
    if (!loaded) { closeSettings(); return; }
    announce(window.MSG_SETTINGS_OPENED);
  });
}

function closeSettings() {
  const pane = document.getElementById("settings-pane");
  const content = document.getElementById("form-content");
  const btn = document.getElementById("settings-toggle");
  settingsOpen = false;
  ++settingsPanelLoadId; // Ignore responses from requests made before closing.
  lastPreviewUrl = null;
  if (pane) {
    pane.hidden = true;
    pane.ariaBusy = "false";
  }
  if (content) content.hidden = false;
  if (btn) {
    btn.textContent = btn.dataset.open;
    btn.classList.remove("active");
    btn.setAttribute("aria-expanded", "false");
    btn.focus(); // Fokus zurück auf den Auslöser
  }
  announce(window.MSG_SETTINGS_CLOSED);
  restoreLivePreview();
}

async function revealArchiveFile(button) {
  if (button.disabled) return;
  button.disabled = true;
  try {
    const response = await fetch(button.dataset.url, { method: "POST" });
    const data = await response.json();
    if (!response.ok || !data.ok) flashError(data.message);
  } catch (_) {
    flashError();
  } finally {
    button.disabled = false;
  }
}

(function wireSettingsPane() {
  const pane = document.getElementById("settings-pane");
  const toggle = document.getElementById("settings-toggle");
  if (!pane || !toggle) return;
  toggle.addEventListener("click", () => (settingsOpen ? closeSettings() : openSettings()));
  pane.addEventListener("change", (e) => {
    if (["archive-issuer-select", "archive-sort-select", "archive-year-select"].includes(e.target.id)) e.target.form.requestSubmit();
  });

  // Archiv-Zeile in der Vorschau zeigen – bei Hover UND bei Tastaturfokus.
  pane.addEventListener("mouseover", (e) => {
    const row = e.target.closest(".arch-row");
    if (row) previewRow(row);
  });
  pane.addEventListener("focusin", (e) => {
    const row = e.target.closest(".arch-row");
    if (row) previewRow(row);
  });
  // Enter/Leertaste auf einer fokussierten Zeile öffnet das PDF.
  pane.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" && e.key !== " ") return;
    const row = e.target.closest(".arch-row");
    if (row && e.target === row && row.dataset.viewUrl) {
      e.preventDefault();
      window.open(row.dataset.viewUrl, "_blank");
    }
  });

  pane.addEventListener("click", (e) => {
    const pageLink = e.target.closest("[data-archive-page]");
    if (pageLink) {
      e.preventDefault();
      loadSettingsPanel(pageLink.href, undefined, true).then(loaded => {
        if (loaded) {
          clearArchivePreview();
          pane.querySelector(".archive-card")?.scrollIntoView({block: "start"});
        }
      });
      return;
    }
    const dismissResult = e.target.closest("[data-dismiss-result]");
    if (dismissResult) {
      dismissResult.closest(".validation-result").remove();
      return;
    }
    // Aktion im Overflow-Menü (⋯) gewählt -> Menü schließen, Aktion läuft weiter.
    if (e.target.closest(".row-menu-list")) {
      const menu = e.target.closest("details.row-menu");
      if (menu) menu.removeAttribute("open");
      const link = e.target.closest("a[data-load-invoice], a[data-archive-history]");
      if (link && !e.ctrlKey && !e.metaKey && !e.shiftKey && !e.altKey) {
        e.preventDefault();
        menu?.querySelector("summary")?.focus();
        loadArchiveInvoice(() => window.location.assign(link.href));
        return;
      }
    }
    // Nach Updates suchen (nur auf Klick -> einziger App-Netzwerk-Call).
    const upd = e.target.closest("#check-updates-btn");
    if (upd) {
      e.preventDefault();
      const out = pane.querySelector("#update-result");
      upd.disabled = true;
      if (out) { out.hidden = false; out.textContent = window.MSG_UPDATE_CHECKING || "…"; }
      fetch("/check-updates", { method: "POST" })
        .then((r) => r.json())
        .then((d) => {
          if (!out) return;
          if (d.error) {
            out.textContent = window.MSG_UPDATE_OFFLINE || "Offline.";
          } else if (d.update_available) {
            out.innerHTML = "";
            const strong = document.createElement("strong");
            strong.textContent = (window.MSG_UPDATE_AVAILABLE || "Update verfügbar:") + " " + d.latest + " ";
            const a = document.createElement("a");
            a.href = d.url; a.target = "_blank"; a.className = "link";
            a.textContent = window.MSG_UPDATE_OPEN || "Releases öffnen";
            out.appendChild(strong); out.appendChild(a);
          } else {
            out.textContent = "✓ " + (window.MSG_UPDATE_UPTODATE || "Aktuell.");
          }
        })
        .catch(() => { if (out) out.textContent = window.MSG_UPDATE_OFFLINE || "Offline."; })
        .finally(() => { upd.disabled = false; });
      return;
    }
    // Löschen (mit Bestätigung) -> danach Panel neu laden.
    const del = e.target.closest(".js-delete");
    if (del) {
      e.preventDefault();
      const fn = del.dataset.filename;
      if (!window.ChangeConfirmation && !confirm(fn + "\n\n" + (window.MSG_CONFIRM_DELETE || ""))) return;
      const fd = new FormData();
      fd.append("filename", fn);
      del.disabled = true;
      changeFetch(del.dataset.url, { method: "POST", body: fd })
        .then(async response => {
          if (response.ok) {
            // A different invoice may have gained focus during the request.
            const row = del.closest(".arch-row");
            if (row?.dataset.previewUrl === lastPreviewUrl) clearArchivePreview();
            if (row) {
              window.ArchiveSelection?.removeEntry(row);
              row.remove();
            }
            if (settingsOpen) await loadSettingsPanel();
            return;
          }
          const data = await response.json().catch(() => ({}));
          flashError(data.message);
        })
        .catch(changeError)
        .finally(() => { del.disabled = false; });
      return;
    }
    // Im Finder zeigen (Desktop-App): die Datei liegt schon im output/-Ordner.
    const reveal = e.target.closest(".reveal-btn");
    if (reveal) {
      e.preventDefault();
      revealArchiveFile(reveal);
      return;
    }
    // Datenordner durchsuchen (nativer Dialog).
    const browse = e.target.closest("#dd-browse");
    if (browse) {
      browseDataDir(browse, pane.querySelector("#data-dir-input"));
      return;
    }
    // Klick auf die Zeile (nicht auf Links/Buttons) -> PDF im Tab öffnen.
    if (e.target.closest("a, button, input, label, summary, details")) return;
    const row = e.target.closest(".arch-row");
    if (row && row.dataset.viewUrl) window.open(row.dataset.viewUrl, "_blank");
  });

  // Formulare im Panel ohne Seitenwechsel abschicken.
  pane.addEventListener("submit", (e) => {
    const form = e.target;
    if (form.matches(".issuer-restore-form, .archive-revise-form")) return; // handled by document guards
    e.preventDefault();
    if (form.id === "archive-issuer-form") {
      switchArchive(form);
    } else if (form.classList.contains("datadir-form")) {
      saveDataDirectory(form);
    } else { // Datei prüfen / Archiv-Rechnung prüfen -> Panel mit Ergebnis ersetzen
      loadSettingsPanel(form.action, { method: "POST", body: new FormData(form) });
    }
  });
})();

async function restoreSettingsAfterLanguage() {
  const key = languageDraftKey() + ":settings";
  try {
    const raw = sessionStorage.getItem(key);
    if (!raw) return;
    sessionStorage.removeItem(key);
    const saved = JSON.parse(raw);
    const url = new URL(saved.url, window.location.href);
    // Restore only this app's settings, once, in the same tab and data scope.
    if (url.origin !== window.location.origin || url.pathname !== "/settings/panel") return;
    settingsPanelUrl = url.href;
    await openSettings(saved.selection);
  } catch { /* A stale view must not prevent using the invoice form. */ }
}
restoreSettingsAfterLanguage();

// === Hinweis bei bereits vergebener Rechnungsnummer (blockiert NICHT) ========
// Doppelte Nummern bleiben erlaubt (z. B. Korrekturrechnungen) – wir weisen nur hin.
function checkInvoiceNumber() {
  const input = document.getElementById("invoice-number");
  const warn = document.getElementById("number-warning");
  if (!input || !warn) return;
  if (window.REVISION_TICKET) { warn.hidden = true; return; }
  const val = input.value.trim();
  const used = Array.isArray(window.USED_NUMBERS) ? window.USED_NUMBERS : [];
  if (used.includes(val)) {  // bereits vergeben (Duplikat)
    warn.textContent = window.MSG_NUMBER_IN_USE || "";
    warn.hidden = false;
    return;
  }
  // Lücke im Nummernkreis (Format YYYY-NNN): höhere Sequenz als bisher + 1.
  const m = val.match(/^(\d{4})-(\d+)$/);
  if (m) {
    const year = m[1];
    const seq = parseInt(m[2], 10);
    let maxSeq = 0;
    used.forEach((u) => {
      const mm = u.match(/^(\d{4})-(\d+)$/);
      if (mm && mm[1] === year) maxSeq = Math.max(maxSeq, parseInt(mm[2], 10));
    });
    if (maxSeq > 0 && seq > maxSeq + 1) {
      const last = year + "-" + String(maxSeq).padStart(3, "0");
      warn.textContent = (window.MSG_NUMBER_GAP || "").replace("%s", last);
      warn.hidden = false;
      return;
    }
  }
  warn.hidden = true;
}
(function initInvoiceNumberCheck() {
  const input = document.getElementById("invoice-number");
  if (!input) return;
  input.addEventListener("input", checkInvoiceNumber);
  checkInvoiceNumber();
})();

function setOrderReferenceVisible(visible) {
  const row = document.getElementById("order-reference-row");
  const add = document.getElementById("add-order-reference");
  if (!row || !add) return;
  row.hidden = !visible;
  add.hidden = visible;
  add.setAttribute("aria-expanded", String(visible));
}
function initOrderReference() {
  const add = document.getElementById("add-order-reference");
  const del = document.getElementById("del-order-reference");
  const input = document.getElementById("order-reference");
  if (!add || !del || !input) return;
  add.addEventListener("click", () => {
    setOrderReferenceVisible(true);
    input.focus();
  });
  del.addEventListener("click", () => {
    input.value = "";
    setOrderReferenceVisible(false);
    add.focus();
    schedulePreview();
  });
}
initOrderReference();

// === Gesamtrabatt ein-/ausklappen (analog zu den Positions-Zusatzfeldern) ====
(function initOverallDiscount() {
  const add = document.getElementById("add-discount");
  const row = document.getElementById("discount-row");
  const del = document.getElementById("del-discount");
  if (!add || !row) return;
  add.addEventListener("click", () => {
    row.hidden = false;
    add.hidden = true;
    const inp = document.getElementById("discount");
    if (inp) inp.focus();
  });
  if (del) {
    del.addEventListener("click", () => {
      clearInvoiceInputErrors(row);
      row.hidden = true;
      add.hidden = false;
      const inp = document.getElementById("discount");
      if (inp) inp.value = "0";
      const reason = row.querySelector('[name="discount_reason"]');
      if (reason) reason.value = "";
      const dt = row.querySelector('[name="discount_type"]');
      if (dt) { dt.selectedIndex = 0; syncUnitDisplay(dt); }
      recalc();
      schedulePreview();
    });
  }
})();

// === Anzahlung ein-/ausklappen (analog Gesamtrabatt) =========================
(function initOverallPrepaid() {
  const add = document.getElementById("add-prepaid");
  const row = document.getElementById("prepaid-row");
  const del = document.getElementById("del-prepaid");
  if (!add || !row) return;
  add.addEventListener("click", () => {
    row.hidden = false;
    add.hidden = true;
    const inp = document.getElementById("prepaid");
    if (inp) inp.focus();
  });
  if (del) {
    del.addEventListener("click", () => {
      clearInvoiceInputErrors(row);
      row.hidden = true;
      add.hidden = false;
      const inp = document.getElementById("prepaid");
      if (inp) inp.value = "0";
      const ref = row.querySelector('[name="prepaid_ref"]');
      if (ref) ref.value = "";
      recalc();
      schedulePreview();
    });
  }
})();

// The picker button takes focus, while its hidden select keeps the form state.
function invoiceErrorControls(input) {
  const picker = input.tagName === "SELECT" && input.closest(".unitsel")?.querySelector(".unitsel-btn");
  return picker ? [picker, input] : [input];
}
function clearInvoiceInputError(input) {
  for (const control of invoiceErrorControls(input)) {
    const ids = (control.getAttribute("aria-describedby") || "").split(/\s+/);
    const retained = ids.filter(id => id && !id.startsWith("invoice-input-error-"));
    ids.filter(id => id.startsWith("invoice-input-error-")).forEach(id => document.getElementById(id)?.remove());
    if (retained.length) control.setAttribute("aria-describedby", retained.join(" "));
    else control.removeAttribute("aria-describedby");
    control.removeAttribute("aria-invalid");
  }
  const label = input.closest("label");
  if (label && !label.querySelector?.('[aria-invalid="true"]')) label.classList.remove("export-field-error");
}
function clearInvoiceInputErrors(scope) {
  scope.querySelectorAll('[name][aria-invalid="true"]').forEach(clearInvoiceInputError);
}
// Export errors are attached after every draft/extra-field restoration has run.
// Use visible, persistent hints instead of native validity state that can become
// stale when a related field (e.g. the other end of a period) is edited.
function showInvoiceInputErrors(errors, focus = true) {
  let first = null;
  errors.forEach((error) => {
    // applyProfile displays the error at the visible control for the hidden field.
    if (error.field === "profile") {
      first ||= document.getElementById("format-trigger");
      return;
    }
    const input = document.querySelectorAll(`[name="${error.field}"]`)[error.index || 0];
    const label = input && input.closest("label");
    if (!input || !label) return;
    clearInvoiceInputError(input);
    const details = input.closest("details");
    if (details) details.open = true;
    const extra = input.closest(".extra-row");
    if (extra) {
      extra.hidden = false;
      const add = input.closest(".position")?.querySelector(".add-extras");
      if (add) add.hidden = true;
    }
    const optional = input.closest("#discount-row, #prepaid-row");
    if (optional) {
      optional.hidden = false;
      const add = document.getElementById("add-" + optional.id.replace("-row", ""));
      if (add) add.hidden = true;
    }
    const hint = document.createElement("span");
    hint.id = `invoice-input-error-${error.field}-${error.index || 0}`;
    hint.className = "input-error-message";
    hint.textContent = error.message;
    const positionHead = !extra && input.closest(".position")?.querySelector(".position-head");
    if (positionHead) positionHead.insertAdjacentElement("afterend", hint);
    else label.appendChild(hint);
    label.classList.add("export-field-error");
    const controls = invoiceErrorControls(input);
    for (const control of controls) {
      control.setAttribute("aria-invalid", "true");
      const describedBy = control.getAttribute("aria-describedby");
      control.setAttribute("aria-describedby", [describedBy, hint.id].filter(Boolean).join(" "));
    }
    // The custom unit picker dispatches change on its underlying select.
    const event = input.tagName === "SELECT" ? "change" : "input";
    input.addEventListener(event, () => clearInvoiceInputError(input), {once: true});
    first ||= controls[0];
  });
  if (first && focus) {
    first.focus({preventScroll: true});
    first.scrollIntoView({block: "center"});
  }
}
showInvoiceInputErrors(window.FORM_ERRORS || []);
