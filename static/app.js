// Restoring a language handoff consumes it. Fail before reading it if the
// modules needed to restore and edit the invoice did not load.
if (typeof InvoiceCalc === "undefined" || typeof InvoiceItems === "undefined"
    || !window.EditorAutosave || !window.EditorExport || !window.EditorNavigation
    || !window.EditorCustomers || !window.EditorAccounts || !window.EditorFormat) {
  throw new Error("Missing invoice editor module");
}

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
      if (!hasLinePeriod && InvoiceItems.hasDescription(values.description)
          && extra?.querySelector('[name="item_start"]')?.value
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
  if (!bankAccounts.validate(form, markField)) complete = false;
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
  editorMenus.refreshReference(show ? refNo : null);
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
  editorMenus.closeReferences();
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
  clearExtras(item);
}

// Restoring a collapsed row must not rewrite its values.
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
  return fields;
}

function clearExtras(el) {
  const fields = showExtras(el, false);
  if (!fields) return;
  clearInvoiceInputErrors(fields);
  fields.querySelectorAll('input[type="date"]').forEach(input => setDateValue(input, ""));
  const inp = fields.querySelector(".disc-input");
  if (inp) inp.value = "0";
  const sel = fields.querySelector(".disc-type");
  if (sel) { sel.selectedIndex = 0; syncUnitDisplay(sel); }
  const reason = fields.querySelector(".disc-reason");
  if (reason) reason.value = "";
}

// Beim Laden/Wiederherstellen: Zusatzfelder zeigen, wenn irgendein Wert gesetzt ist.
function syncItemExtras() {
  document.querySelectorAll("#items .item").forEach((row) => {
    const extra = itemExtraOf(row);
    if (!extra) return;
    const hasPeriod = [...extra.querySelectorAll('input[type="date"]')].some((i) => i.value);
    const dInp = extra.querySelector(".disc-input");
    const hasDisc = (dInp && InvoiceCalc.parseNumber(dInp.value) !== 0)
      || extra.querySelector(".disc-type")?.value === "abs";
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
function restoreReviewPrompts(form, review) {
  const design = form.querySelector('[name="design_revision"]');
  if (review.designChanged || (design && (review.designRevision ?? design.dataset.default) !== design.value)) {
    document.getElementById("export-design-conflict").hidden = false;
  }
  // An unchecked acknowledgement is absent from FormData. Never silently
  // adopt the new revision from a language-switch GET for an older draft.
  const revision = form.querySelector('input[type="hidden"][name="correction_revision"]');
  if (revision && review.correctionRevision !== revision.value) {
    revision.replaceWith(document.getElementById("correction-conflict-template").content.cloneNode(true));
  }
}

function restoreForm(form, submitted) {
  const draft = window.EditorDrafts.take(submitted);
  if (!form || !draft) return;
  if (draft.review) restoreReviewPrompts(form, draft.review);
  if (draft.buyer) fillBuyerFields(form, draft.buyer);
  for (const [name, value] of Object.entries(draft.fields)) {
    const el = form.querySelector(`[name="${name}"]`);
    if (!el) continue;
    if (name === "bank_account") bankAccounts.restore(el, value);
    else if (el.type === "date") setDateValue(el, value);
    else el.value = value;
  }
  // Customer selection would overwrite the draft's manual payment deadline.
  // Only a new template can derive one from a saved term, including zero days.
  const days = paymentTermDays(draft.paymentTerm);
  if (days !== null) setDueDateFromTerm(days);
  if (!draft.buyer) updateStateField(draft.fields.buyer_state);
  setCustomerIdentity(draft.customerIdentity ?? currentCustomer()?.name, draft.customerRevision);
  if (draft.items.rows.length || draft.items.needsReview) restoreItemFields(form, draft.items);
  revealInvoiceExtras(form);
}

let lastSavedCustomerName = "";
let customerRevision = "";
function setCustomerIdentity(name, revision = "") {
  lastSavedCustomerName = (name || "").trim();
  customerRevision = revision;
  const field = document.querySelector('#invoice-form [name="_customer_identity"]');
  if (field) field.value = lastSavedCustomerName;
  const token = document.querySelector('#invoice-form [name="_customer_revision"]');
  if (token) token.value = revision;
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
function fillCustomer(idx, sameCustomer = false) {
  const c = (window.CUSTOMERS || [])[idx];
  if (!c) return;
  fillBuyerFields(document, c);
  setCustomerIdentity(c.name, c._selection);
  // Zahlungsziel: eigenes des Kunden, sonst Default 14 Tage – Feld ist immer
  // befüllt, "Fällig am" wird daraus vorbelegt (pro Rechnung manuell änderbar).
  const termEl = document.querySelector('[name="buyer_payment_term_days"]');
  const days = paymentTermDays(c.payment_term_days) ?? 14;
  if (termEl) termEl.value = days;
  applyCustomerTerm(days, sameCustomer);
  updateCustomerActions();
}

// Parse the entire HTML number, including e.g. 1e2, also for saved customers.
function paymentTermDays(value) {
  const text = String(value ?? "").trim();
  if (!/^(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/.test(text)) return null;
  const days = Number(text);
  return Number.isSafeInteger(days) && days >= 0 ? days : null;
}

function applyCustomerTerm(days, sameCustomer = false) {
  // A new buyer normally sets a new deadline. Archive dates belong to the
  // document, so undo the discarded term even on a switch to another buyer.
  const archived = window.CORRECTION_SOURCE || window.REVISION_TICKET;
  if (!archived && !sameCustomer) setDueDateFromTerm(days);
  else if (dueBeforeTerm?.value) {
    const [original, date] = dueBeforeTerm.value.split("/");
    if (date !== undefined && (!sameCustomer || original === String(days))) {
      setDateValue(document.querySelector('[name="due_date"]'), date);
    } else setDueDateFromTerm(days);
  }
  if (dueBeforeTerm) dueBeforeTerm.value = "";
}

// "Fällig am" aus Rechnungsdatum + Zahlungsziel (Tage) berechnen.
const dueBeforeTerm = document.querySelector('[name="due_before_term"]');
function setDueDateFromTerm(days, termEdited = false) {
  const issue = document.querySelector('[name="issue_date"]');
  const due = document.querySelector('[name="due_date"]');
  if (!issue || !due || !issue.value) return;
  // Durchgängig UTC: lokales Datum + toISOString() würde westlich von UTC bzw. bei
  // Sommerzeit-Differenzen einen Tag verrutschen (10.06.+30 -> 09.07. statt 10.07.).
  const d = new Date(issue.value + "T00:00:00Z");
  if (isNaN(d)) return;
  // Keep the original deadline, including an explicit blank, until
  // the change is saved, discarded or superseded by a manual deadline.
  if (termEdited && dueBeforeTerm) {
    const saved = selectedSavedCustomer();
    if (saved || window.CORRECTION_SOURCE || window.REVISION_TICKET) {
      dueBeforeTerm.value ||= (paymentTermDays(saved?.payment_term_days) ?? 14) + "/" + due.value;
    }
  }
  d.setUTCDate(d.getUTCDate() + days);
  const inRange = Number.isFinite(d.getTime()) && d.getUTCFullYear() <= 9999;
  setDateValue(due, inRange ? d.toISOString().slice(0, 10) : "");
  schedulePreview();
}

function currentCustomer() {
  const el = document.querySelector('[name="buyer_name"]');
  const name = el && el.value.trim().toLowerCase();
  if (!name) return null;
  if (name === lastSavedCustomerName.toLowerCase()) return selectedSavedCustomer();
  const matches = (window.CUSTOMERS || []).filter(c => c.name.trim().toLowerCase() === name);
  return matches.length === 1 ? matches[0] : null;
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
    if (!InvoiceItems.hasDescription(desc)) return;
    const key = desc.toLowerCase();
    if (seen.has(key)) return;
    seen.add(key);
    pool.push(it);
  });
  return pool;
}

// ---- Positions-Combobox --------------------------------------------------
// Wird bei Kundenwechsel / nach dem Speichern aufgerufen.
function refreshSavedItems() { editorMenus.closeItems(); }
function itemChoices(input) {
  const q = input.value.trim().toLowerCase();
  const pool = savedItemsPool().filter(
    it => !q || (it.description || "").toLowerCase().includes(q)
  );
  return {
    options: pool.map(it => ({label: it.description, detail: String(it.unit_price ?? "")})),
    choose: i => chooseComboItem(input, pool[i]),
  };
}

function chooseComboItem(input, it) {
  const row = input.closest(".item");
  if (!row) return;
  input.value = it.description || "";
  clearInvoiceInputError(input);
  // Older customer files can contain numeric zeros as well as strings.
  if (it.quantity != null && it.quantity !== "") {
    const quantity = row.querySelector(".qty");
    clearInvoiceInputError(quantity);
    quantity.value = InvoiceItems.quantityInputValue(it.quantity);
  }
  if (it.unit_price != null && it.unit_price !== "") {
    const price = row.querySelector(".price");
    clearInvoiceInputError(price);
    price.value = it.unit_price;
  }
  const u = row.querySelector(".unit");
  if (u && it.unit != null) {
    restoreItemUnit(u, it.unit);
    if (it.unit) clearInvoiceInputError(u);
  }
  syncUnitDisplay(u);
  editorMenus.closeItems();
  recalc();
  schedulePreview();
}

// ---- Kunden-Combobox ----------------------------------------------------
function replaceCustomers(customers) {
  if (!customers) return;
  window.CUSTOMERS = customers;
  editorMenus.closeCustomers();
  refreshSavedItems();
}
function customerChoices(input) {
  return window.EditorCustomers.choices(input, chooseCust);
}
function selectedSavedCustomer() {
  if (!lastSavedCustomerName) return null;
  const matches = (window.CUSTOMERS || []).filter(c =>
    c.name.trim().toLowerCase() === lastSavedCustomerName.toLowerCase() &&
    (!customerRevision || c._selection === customerRevision));
  return matches.length === 1 ? matches[0] : null;
}
function customerActionPending() {
  return customerActions.pending;
}
function updateCustomerActions() {
  const form = document.getElementById("invoice-form");
  if (!form) return;
  const name = form.querySelector('[name="buyer_name"]')?.value.trim();
  const changed = customerHasUnsavedChanges(true);
  if (dueBeforeTerm?.value && !customerActionPending()) {
    const selected = selectedSavedCustomer();
    const term = form.querySelector('[name="buyer_payment_term_days"]');
    // While typing 140, the intermediate 14 can equal the saved term.
    if (selected && document.activeElement !== term &&
        paymentTermDays(term.value) === (paymentTermDays(selected.payment_term_days) ?? 14)) {
      dueBeforeTerm.value = "";
    }
  }
  const busy = customerActionPending();
  const save = document.getElementById("cust-save-btn");
  const remove = document.getElementById("cust-delete-btn");
  const create = document.getElementById("cust-new-btn");
  const saveItems = document.getElementById("save-items");
  if (saveItems) saveItems.disabled = busy;
  if (save) save.disabled = busy || !name || !changed;
  if (remove) remove.disabled = busy || !selectedSavedCustomer();
  if (create) create.disabled = busy;
  if (!changed) window.EditorAutosave.showPendingChange("customer", false);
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
  return window.EditorDialogs.confirm("customer-switch-dialog", "discard");
}
function chooseCust(idx) {
  editorMenus.closeCustomers();
  return customerActions.choose(idx);
}

function clearCustomer({focus, keepDue, keepTreatment}) {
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
  if (!keepDue) applyCustomerTerm(14);
  if (focus) form.querySelector('[name="buyer_name"]').focus();
  editorMenus.closeCustomers();
  refreshCustomerInvoice(false, keepTreatment);
}

function refreshCustomerInvoice(sameCustomer, keepTreatment = false) {
  if (keepTreatment) showNote();
  else autoSelectTreatment(sameCustomer || !!window.CORRECTION_SOURCE || !!window.REVISION_TICKET);
  refreshSavedItems();
  recalc();
  schedulePreview();
}
// ---- Bezugs-Combobox (Storno/Korrektur) ----------------------------------
function referenceChoices(input) {
  if (input.readOnly) return;
  const q = input.value.trim().toLowerCase();
  const kind = document.getElementById("doc_type")?.value;
  const pool = Array.from(referencesByNumber.values()).filter(
    r => canReference(r, kind) && (!q || (r.number || "").toLowerCase().includes(q))
  );
  return {
    options: pool.map(r => ({label: r.number, detail: r.date})),
    choose: i => chooseRef(pool[i], input),
  };
}
let dataDirectoryPending = false;
// These actions all drain the same save queue. Two concurrent drains would
// keep seeing each other's writes and enqueue new saves indefinitely.
function navigationPending() {
  return dataDirectoryPending || issuerDeletionPending || editorNavigation.pending || departure?.locked === true;
}
function editorActionPending() {
  // A submitted POST still blocks a second export. Navigation must remain
  // possible if the browser silently stopped the POST.
  return navigationPending() || invoiceExport.saving;
}
function loadReference(r) {
  const kind = document.getElementById("doc_type")?.value;
  const destination = r && r[kind];
  if (!destination || window.CORRECTION_SOURCE || window.REVISION_TICKET) return;
  return editorNavigation.loadArchiveInvoice(destination, true);
}
function chooseRef(r, input) {
  const kind = document.getElementById("doc_type")?.value;
  if (r[kind] && !window.CORRECTION_SOURCE && !window.REVISION_TICKET) {
    editorMenus.closeReferences();
    return loadReference(r);
  }
  if (input) {
    input.value = r.number || "";
    fillRefDate(input, true);
    schedulePreview();
  }
  editorMenus.closeReferences();
  return loadReference(r);
}
// ---- Eigenes Einheiten-Dropdown -----------------------------------------
// The native select remains the value holder for forms and exports.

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
  if (select.id === "bank-account-select") {
    const button = select.parentElement.querySelector(".unitsel-btn");
    if (window.EditorAccounts.needsSelection(select)) button.setAttribute("aria-invalid", "true");
    else button.removeAttribute("aria-invalid");
  }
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
function unitChoices(select) {
  const options = [...select.options].filter(o => !o.hidden);
  return {
    options: options.map(o => ({label: o.text})),
    choose: i => chooseUnit(select, options[i].index),
    trigger: select.parentElement.querySelector(".unitsel-btn"),
    index: options.indexOf(select.selectedOptions[0]),
  };
}
function chooseUnit(select, i) {
  select.selectedIndex = i;
  syncUnitDisplay(select);
  editorMenus.closeUnits();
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
    if (!item) return window.EditorNotifications.error(window.MSG_ACTION_FAILED);
    for (const [field, value] of Object.entries(item)) fd.append(field, value);
  }
  // Käuferdaten mitsenden, falls der Kunde neu angelegt werden muss.
  form.querySelectorAll('[name^="buyer_"]').forEach((el) => fd.append(el.name, el.value));
  return customerActions.run(async () => {
    fd.append("prev_name", lastSavedCustomerName);
    if (customerRevision) fd.append("_customer_revision", customerRevision);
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
      window.EditorNotifications.error(data.message);
      return;
    }
    replaceCustomers(data.customers);
    setCustomerIdentity(data.name, data.selection);
    if (status) status.textContent = (window.MSG_ITEMS_SAVED || "") + " (" + data.items.length + ")";
  }, error => {
    if (status && error.name !== "AbortError") status.textContent = window.MSG_ACTION_FAILED;
    changeError(error);
  });
}

let settingsOpen = false;
let languageHandoff = false;
// Inert leaves values available to FormData, unlike disabled controls. The
// export button can still explicitly supersede a slow language redirect.
const editorControls = "#form-content, #settings-pane, #design-open, #preview-expand, #format-trigger, " +
  ".combo-menu, #settings-toggle, #preview-bank-notice button, #undo-toast";
function setEditorBusy(busy, allowLanguage = false) {
  for (const el of document.querySelectorAll(editorControls + (allowLanguage ? "" : ", .langswitch a"))) {
    el.inert = busy;
    el.ariaBusy = String(busy);
  }
}
// A native GET or POST can leave the old document visible while it loads.
// Keep the language links available to supersede a submitted export.
let departure = null;
function guardDeparture(exporting = false) {
  if (!document.getElementById("form-content")) return;
  const current = departure = {exporting, locked: true};
  setEditorBusy(true, true);
  window.setTimeout(() => {
    // Older engines and a 204 may never signal an abort. Allow editing again,
    // but do not stop a slow response unless the user actually resumes work.
    if (departure !== current) return;
    current.locked = false;
    setEditorBusy(languageHandoff || dataDirectoryPending);
  }, 1200);
}
function resumeEditing(event) {
  if (!departure || departure.locked || !event.target.closest?.(editorControls)) return;
  // Return to editing on a primary press in an editable field, a form
  // change or action. Focus, Tab and context menus leave the request alone.
  if (event.type === "pointerdown" && (event.button !== 0 || event.ctrlKey ||
      !event.target.matches("input:read-write, textarea:read-write"))) return;
  if (event.type === "click" && !event.target.closest("button, [role=button], input[type=submit]")) return;
  // Custom menus select on mousedown or keyboard activation, before click.
  if (event.type === "mousedown" && !event.target.closest(".combo-opt")) return;
  if (event.type === "keydown" && (!(event.key === "Enter" || event.key === " ") ||
      !event.target.closest('[aria-expanded="true"]'))) return;
  const {exporting} = departure;
  departure = null;
  window.stop();
  invoicePreview.schedule(true);
  if (exporting) window.EditorNotifications.error(window.MSG_EXPORT_INTERRUPTED);
}
for (const type of ["input", "change", "click", "mousedown", "keydown", "pointerdown"]) {
  window.addEventListener(type, resumeEditing, true);
}
function setLanguageHandoff(active) {
  if (active) departure = null;
  languageHandoff = active;
  const cancel = document.getElementById("cancel-language");
  if (cancel) cancel.hidden = !active;
  setEditorBusy(active || dataDirectoryPending || departure?.locked === true, !!departure);
}
function stopLanguageRedirect() {
  if (!languageHandoff) return;
  setLanguageHandoff(false);
  window.stop();
  try { window.InvoiceDraft.clear(window.EditorDrafts.key()); }
  catch { /* The fragment still prevents a replay on an unrelated page. */ }
}
// Older engines may report no abort signal after stopping a navigation.
function cancelLanguage() {
  if (!languageHandoff) return;
  stopLanguageRedirect();
  requestAnimationFrame(() => updatePreview(true));
}
const invoicePreview = window.InvoicePreview.create({
  isArchiveOpen: () => settingsOpen,
  // WebKit rejects preview requests while a navigation is outstanding.
  isPaused: () => invoiceExport.saving || editorNavigation.switchingLanguage || languageHandoff || !!departure,
  announce: window.EditorNotifications.announce,
});
document.getElementById("cancel-language")?.addEventListener("click", cancelLanguage);
window.addEventListener("keydown", event => {
  if (event.key === "Escape") cancelLanguage();
});

function schedulePreview(force) {
  invoicePreview.schedule(force);
}

// Also used by the designer after saving a template.
function updatePreview(force) {
  invoicePreview.update(force);
}

function changeFetch(url, options, interactive = true) {
  return window.ChangeConfirmation ? window.ChangeConfirmation.fetch(url, options, interactive) : fetch(url, options);
}
function changeError(error) {
  if (error.name !== "AbortError") window.EditorNotifications.error();
}
let issuerDeletionPending = false;
const autosave = window.EditorAutosave.create({
  request: (...args) => changeFetch(...args),
  seller: {
    deleting: () => issuerDeletionPending,
    reportInvalid(input) {
      if (dataDirectoryPending) setEditorBusy(false);
      if (settingsOpen) closeSettings();
      document.getElementById("master-data").open = true;
      input.reportValidity();
      input.focus();
    },
    saved(changed, label) {
      // Master data is absent from the invoice form's preview key.
      if (changed) invoicePreview.invalidate();
      updatePreview(true);
      const select = document.getElementById("issuer-select");
      const option = select && [...select.options].find(o => o.value === window.ISSUER_ID);
      if (option && label) option.textContent = label;
    },
  },
  customer: {
    busy: customerActionPending,
    selected: () => selectedSavedCustomer() && lastSavedCustomerName,
    revision: () => customerRevision,
    showErrors: (data, body) => showCustomerInputErrors(data, body, false),
    refresh: () => updateCustomerActions(),
    saved(data) {
      const saved = selectedSavedCustomer();
      setCustomerIdentity(data.name, data.selection);
      if (!data.customer) return;
      const list = window.CUSTOMERS || (window.CUSTOMERS = []);
      if (saved) {
        Object.assign(saved, data.customer);
        if (data.selection) saved._selection = data.selection;
        else delete saved._selection;
      } else list.push(data.customer);
    },
  },
});

const customerActions = window.EditorCustomers.create({
  queue: autosave.customer,
  request: (...args) => changeFetch(...args),
  onError: changeError,
  selection: {
    get name() { return lastSavedCustomerName; },
    get revision() { return customerRevision; },
    setIdentity: setCustomerIdentity,
    saved: selectedSavedCustomer,
    replaceCustomers,
    changed: customerHasUnsavedChanges,
  },
  view: {
    confirmSwitch: confirmCustomerSwitch,
    refresh: () => updateCustomerActions(),
    clear: clearCustomer,
    schedulePreview,
    apply(index, sameCustomer) {
      fillCustomer(index, sameCustomer);
      refreshCustomerInvoice(sameCustomer);
    },
    showErrors: showCustomerInputErrors,
    clearNameError(form) {
      const name = form.querySelector('[name="buyer_name"]');
      if (name.getAttribute?.("aria-invalid") !== "true" || name.value.trim() !== lastSavedCustomerName) return;
      const status = document.getElementById("items-status");
      if (status && status.textContent === document.getElementById("invoice-input-error-buyer_name-0")?.textContent) {
        status.textContent = "";
      }
      clearInvoiceInputError(name);
    },
  },
});

function sellerSnapshot() {
  const form = document.getElementById("settings-form");
  if (!form) return "";
  // A successful save updates the revision without changing the visible edits.
  return JSON.stringify([...new FormData(form)].filter(([name]) => name !== "seller_revision"));
}
function flushSellerSaves(options) {
  return autosave.flush(sellerSnapshot, options);
}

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
document.addEventListener("input", (e) => {
  if (e.target.closest("#settings-form")) {
    autosave.seller.schedule();
    if (e.target.name === "vat_id" || e.target.name === "tax_number") updateTaxnrHint();
    // Bank-/Kontofelder ändern -> Auswähler live nachziehen.
    if (["iban", "bic", "bank_name", "account_name", "account_number", "bank_kind", "routing", "swift"].includes(e.target.name)
        || (e.target.name || "").startsWith("acct_")) bankAccounts.sync();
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
    // A changed issue date invalidates the old deadline even if the
    // payment term is temporarily empty while the customer is edited.
    const termEdited = e.target.name === "buyer_payment_term_days";
    if (!termEdited && e.target.value && dueBeforeTerm && selectedSavedCustomer()) dueBeforeTerm.value = "auto";
    if (days !== null) setDueDateFromTerm(days, termEdited);
  }
  if (e.target.name === "due_date" && dueBeforeTerm) dueBeforeTerm.value = "";
  if (e.target.classList.contains("qty")) {
    const qu = e.target.closest(".qtyunit");
    if (qu) syncUnitDisplay(qu.querySelector(".unit")); // Plural/Singular nachziehen
  }
  if (e.target.name && e.target.name.startsWith("buyer_")) autosave.customer.schedule();
  if (e.target.name === "ref_date") document.querySelector("[name='_auto_ref_number']").value = "";
  if (e.target.classList.contains("ref-name")) fillRefDate(e.target);
});
document.addEventListener("change", (e) => {
  if (e.target.name === "ref_number" || e.target.id === "doc_type") {
    const input = document.querySelector('[name="ref_number"]');
    const reference = referencesByNumber.get(input?.value.trim());
    if (reference) { editorMenus.closeReferences(); loadReference(reference); }
  }
  // Bankkonto über das Custom-Menü gewählt (chooseUnit feuert "change") -> Vorschau.
  if (e.target.id === "bank-account-select") schedulePreview();
  // Kontotyp umgeschaltet -> passende Feldgruppe (data-kind) zeigen, Auswähler + Save.
  if (e.target.classList.contains("acct-kind")) {
    const head = e.target.closest(".acct-head");
    if (head) head.dataset.kind = e.target.value === "intl" ? "intl" : "iban";
    bankAccounts.sync();
    if (e.target.closest("#settings-form")) { autosave.seller.schedule(); validateMasterData(); }
  }
});
const editorFormat = window.EditorFormat.create(profile => {
  // A format switch invalidates only server errors specific to the old profile.
  document.querySelectorAll("[data-error-profile]").forEach(input => {
    if (input.dataset.errorProfile !== profile) clearInvoiceInputError(input);
  });
  schedulePreview();
});
const editorMenus = window.EditorDropdowns.connect({
  itemChoices, customerChoices, referenceChoices, unitChoices,
  currentProfile: editorFormat.current, chooseFormat: editorFormat.choose,
});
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
    if (!window.ISSUER_SCOPE) return editorNavigation.switchLanguage(langLink.href);
    // Bind the redirect to the live editor, including a verified folder move.
    const language = new URL(langLink.href);
    const next = new URL(window.FORM_URL, language);
    next.searchParams.set("draft_scope", window.ISSUER_SCOPE);
    language.searchParams.set("next", next.pathname + next.search);
    return editorNavigation.switchLanguage(language.href);
  }
  if (e.target.closest("#cust-new-btn")) return chooseCust(null);
  if (e.target.id === "cust-save-btn") {
    e.preventDefault();
    return customerActions.save(e.target);
  }
  if (e.target.id === "cust-delete-btn") return customerActions.promptDelete();
  if (e.target.id === "cust-delete-cancel" || e.target.id === "cust-delete-modal") return customerActions.cancelDelete();
  if (e.target.id === "cust-delete-confirm") return customerActions.remove(e.target);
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
    if (block) {
      block.remove();
      autosave.seller.schedule();
      bankAccounts.sync();
      validateMasterData();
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
    if (extra) clearExtras(extra.previousElementSibling);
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
      window.EditorNotifications.announce(window.MSG_ITEM_DELETED || "");
      window.EditorNotifications.undo(window.MSG_ITEM_DELETED, () => {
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

const invoiceExport = window.EditorExport.connect({
  autosave,
  preview: invoicePreview,
  navigationPending,
  customerPending: customerActionPending,
  // A rename and a switch to an existing customer can look identical.
  snapshot: () => JSON.stringify([
    lastSavedCustomerName, customerRevision, document.querySelector('#invoice-form [name="design_revision"]')?.value,
    invoiceFieldValues({forExport: true}),
  ]),
  flush: () => flushSellerSaves({waitForCustomer: true}),
  stopLanguageRedirect,
  onSubmitted: () => guardDeparture(true),
  onRecovered: refreshArchiveReferences,
  onError: changeError,
});

window.addEventListener("pageshow", (event) => {
  // Back navigation may restore the disabled button and JS state from bfcache.
  if (!event.persisted) return;
  departure = null;
  setLanguageHandoff(false);
  invoiceExport.resetSubmission();
  updatePreview(true);
});
let lastNavigationSignal = null;
window.navigation?.addEventListener("navigate", (event) => {
  lastNavigationSignal = event.signal;
  if (!editorNavigation.switchingLanguage) setLanguageHandoff(false);
  const exporting = event.sourceElement?.id === "invoice-form" && event.formData;
  if (!editorNavigation.switchingLanguage && !exporting && !editorNavigation.pending && !departure) return;
  event.signal.addEventListener("abort", () => {
    // The POST was interrupted even if another navigation has already taken over.
    // Unlock the form without replaying it. Only the preview follows the latest navigation.
    if (lastNavigationSignal === event.signal) {
      departure = null;
      setLanguageHandoff(false);
    }
    if (exporting) invoiceExport.resetSubmission();
    // Stop also cancels fetches started in this handler. Wait until the next frame.
    requestAnimationFrame(() => {
      if (lastNavigationSignal === event.signal && invoiceExport.idle) updatePreview(true);
    });
  }, {once: true});
});

window.EditorNotifications.showFlashes(window.FLASHES || []);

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
    autosave.seller.cancel();
    autosave.seller.save(true).then((ok) => { if (ok) window.EditorNotifications.success(window.MSG_MASTER_SAVED); });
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
    window.EditorNotifications.error();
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
  if (!button || editorActionPending()) return false;
  issuerDeletionPending = true;
  button.disabled = true;
  autosave.seller.cancel();
  let deleted = false;
  try {
    // Drain already queued writes before deletion and suppress any new autosave.
    await autosave.seller.pending();
    const response = await changeFetch(form.action, {method: "POST", body: new FormData(form)});
    const data = await response.json();
    if (!response.ok || !data.ok) {
      document.getElementById("issuer-delete-dialog").close();
      window.EditorNotifications.error(data.message);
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
      autosave.seller.schedule();
    }
  }
}

function invoiceFieldValues({forExport = false} = {}) {
  const form = document.getElementById("invoice-form");
  if (!form) return [];
  // Include repeating items and optional inputs. The hidden format selector is
  // user-editable, unlike issuer IDs and other bookkeeping.
  return [...form.querySelectorAll('input[name]:not([type=hidden]), select[name], textarea[name], #profile')]
    .map(el => {
      // Editing the default account alone doesn't create an invoice draft.
      // Export, however, must compare the exact payment details at click time.
      if (!forExport && el.name === "bank_account" && el.selectedIndex <= 0) return [el.name, ""];
      if (forExport && el.name === "bank_account") return bankAccounts.snapshot(el, settingsFormEl);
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
const editorNavigation = window.EditorNavigation.create({
  busy: () => dataDirectoryPending || issuerDeletionPending || invoiceExport.saving || customerActionPending(),
  hasContent: reference => invoiceHasContent(reference),
  sellerSnapshot,
  snapshot: () => JSON.stringify([lastSavedCustomerName, customerRevision, invoiceFieldValues()]),
  flush: options => flushSellerSaves(options),
  saveDraft: () => saveNavigationDraft(),
  settings: () => ({open: settingsOpen, url: settingsPanelUrl}),
  preview: invoicePreview,
  onDeparture: guardDeparture,
  handOff() {
    setLanguageHandoff(true);
    invoicePreview.handOff();
  },
  onError: changeError,
});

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
    return editorNavigation.switchIssuer(form).catch(changeError);
  });
}

function saveNavigationDraft() {
  return window.EditorDrafts.save(document.getElementById("invoice-form"), lastSavedCustomerName);
}

document.addEventListener("submit", async (event) => {
  if (!event.target.matches?.(".archive-revise-form")) return;
  event.preventDefault();
  const button = event.submitter;
  if (button?.disabled) return;
  if (button) button.disabled = true;
  try {
    await editorNavigation.loadArchiveInvoice(async () => {
      const response = await changeFetch(event.target.action, {method: "POST", body: new FormData(event.target)}, true);
      const data = await response.json();
      if (!response.ok || !data.url) throw new Error(data.message || window.MSG_ACTION_FAILED);
      return data.url;
    });
  } finally {
    if (button) button.disabled = false;
  }
});

// Restoration from either the creation dialog or archive keeps the same identity.
// Like any issuer switch, it waits for saves and asks before discarding a draft.
document.addEventListener("submit", (event) => {
  if (!event.target.matches(".issuer-restore-form")) return;
  event.preventDefault();
  return editorNavigation.switchIssuer(event.target).catch(changeError);
});

// Build bank options and record the clean state before applying any source.
const bankAccounts = window.EditorAccounts.create(syncUnitDisplay);
bankAccounts.sync();
const initialInvoiceFields = invoiceFieldValues();
restoreForm(document.getElementById("invoice-form"), window.SUBMITTED_FORM);
// Even a plain GET can restore a local draft via its URL fragment. Keep the
// inputs in FormData but block editing and export until restoration finishes.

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

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    const m = document.getElementById("cust-delete-modal");
    if (m && !m.hidden) m.hidden = true;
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
editorFormat.apply();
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

// Nativen Ordner-Dialog öffnen und den gewählten Pfad ins Eingabefeld schreiben –
// genutzt vom Erststart-Dialog und vom Datenordner-Feld in den Einstellungen.
function browseDataDir(btn, input) {
  btn.disabled = true;
  fetch(window.DATA_DIR_BROWSE_URL, { method: "POST" })
    .then((r) => r.json())
    .then((d) => { if (d.ok && d.path && input) input.value = d.path; })
    .catch(() => window.EditorNotifications.error())
    .finally(() => { btn.disabled = false; });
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
    if (loadId === settingsPanelLoadId) window.EditorNotifications.error();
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
      invoicePreview.clearArchive();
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
  if (editorActionPending() || customerActionPending()) return;
  dataDirectoryPending = true;
  try {
    // The settings pane may have been refreshed after another tab reconnected.
    // Both the original editor and this form must belong to the folder being moved.
    // The archive filter may show a different issuer from the open invoice.
    const url = new URL(form.action);
    url.searchParams.set("issuer", window.ISSUER_ID);
    if (window.location?.search && !window.CORRECTION_SOURCE && !window.REVISION_TICKET) {
      const current = new URLSearchParams(window.location.search);
      if (current.get("from")) {
        for (const key of ["from", "scope", "archive_revision"]) {
          if (current.has(key)) url.searchParams.set(key, current.get(key));
        }
      }
    }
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
    // Keep the draft in the DOM. Modal confirmation stays available while a
    // pending change is approved, and no new writes can start during the copy.
    setEditorBusy(true);
    autosave.customer.flushScheduled();
    if (!await flushSellerSaves({onlyIfEdited: true, waitForCustomer: true})) return;
    const response = await fetch(url, {
      method: "POST", body,
      headers: {"X-Requested-With": "fetch", "X-Data-Scope": window.ISSUER_SCOPE},
    });
    const data = await response.json();
    if (!response.ok || !data.ok) { window.EditorNotifications.error(data.message); return; }
    // Saving the current path must not rebind a draft to a replaced archive.
    if (data.issuer_scope !== window.ISSUER_SCOPE) {
      if (!data.issuer_scope || (output && !data.output_scope) ||
          (window.REVISION_TICKET && !data.revision_ticket) ||
          (window.CORRECTION_SOURCE && !data.correction_revision)) { window.EditorNotifications.error(); return; }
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
    window.EditorNotifications.success(data.message);
    await loadSettingsPanel();
  } catch (error) {
    window.EditorNotifications.error();
    return;
  } finally {
    dataDirectoryPending = false;
    setEditorBusy(false);
  }
}

function openSettings(initialSelection = null) {
  const pane = document.getElementById("settings-pane");
  const content = document.getElementById("form-content");
  const btn = document.getElementById("settings-toggle");
  if (!pane || !content) return;
  settingsOpen = true;
  invoicePreview.enterArchive();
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
    window.EditorNotifications.announce(window.MSG_SETTINGS_OPENED);
  });
}

function closeSettings() {
  const pane = document.getElementById("settings-pane");
  const content = document.getElementById("form-content");
  const btn = document.getElementById("settings-toggle");
  settingsOpen = false;
  ++settingsPanelLoadId; // Ignore responses from requests made before closing.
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
  window.EditorNotifications.announce(window.MSG_SETTINGS_CLOSED);
  invoicePreview.restoreLive();
}

async function revealArchiveFile(button) {
  if (button.disabled) return;
  button.disabled = true;
  try {
    const response = await fetch(button.dataset.url, { method: "POST" });
    const data = await response.json();
    if (!response.ok || !data.ok) window.EditorNotifications.error(data.message);
  } catch (_) {
    window.EditorNotifications.error();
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
    if (row) invoicePreview.showRow(row);
  });
  pane.addEventListener("focusin", (e) => {
    const row = e.target.closest(".arch-row");
    if (row) invoicePreview.showRow(row);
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
          invoicePreview.clearArchive();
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
        editorNavigation.loadArchiveInvoice(link.href);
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
      fetch("/check-updates", {
        method: "POST", headers: { "X-Data-Scope": window.ISSUER_SCOPE, "X-Requested-With": "fetch" },
      })
        .then((r) => r.json())
        .then((d) => {
          if (!out) return;
          if (d.error || d.ok === false) {
            out.textContent = d.message || window.MSG_UPDATE_OFFLINE || "Offline.";
          } else if (d.update_available) {
            out.innerHTML = "";
            const strong = document.createElement("strong");
            strong.textContent = (window.MSG_UPDATE_AVAILABLE || "Update verfügbar:") + " " + d.latest + " ";
            const a = document.createElement("a");
            a.href = d.url; a.target = "_blank"; a.className = "link";
            a.textContent = window.MSG_UPDATE_OPEN || "Releases öffnen";
            out.appendChild(strong);
            if (d.backup) out.append(d.backup + " ");
            out.appendChild(a);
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
      fd.append("refresh_references", "1");
      del.disabled = true;
      changeFetch(del.dataset.url, { method: "POST", body: fd })
        .then(async response => {
          if (response.ok) {
            const data = await response.json();
            if (data.issuer === window.ISSUER_ID && data.issuer_scope === window.ISSUER_SCOPE) {
              refreshArchiveReferences(data);
            }
            // A different invoice may have gained focus during the request.
            const row = del.closest(".arch-row");
            if (row) {
              invoicePreview.clearArchive(row);
              window.ArchiveSelection?.removeEntry(row);
              row.remove();
            }
            if (settingsOpen) await loadSettingsPanel();
            return;
          }
          const data = await response.json().catch(() => ({}));
          window.EditorNotifications.error(data.message);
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
  const key = window.EditorDrafts.key() + ":settings";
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
  input.removeAttribute("data-error-profile");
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
    // editorFormat displays the error at the visible control for the hidden field.
    if (error.field === "profile") {
      first ||= document.getElementById("format-trigger");
      return;
    }
    const input = document.querySelectorAll(`[name="${error.field}"]`)[error.index || 0];
    const label = input && input.closest("label");
    if (!input || !label) return;
    clearInvoiceInputError(input);
    if (error.profile) input.dataset.errorProfile = error.profile;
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
// Autosave and calculations are ready. Validation can now focus the first error.
document.getElementById("master-data")?.removeAttribute("inert");
document.getElementById("invoice-form")?.removeAttribute("inert");
document.getElementById("generate-btn")?.removeAttribute("inert");
showInvoiceInputErrors(window.FORM_ERRORS || []);
