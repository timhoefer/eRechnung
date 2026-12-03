function fmt(n) {
  const locale = window.UI_LANG === "en" ? "en-US" : "de-DE";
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
    taxSel: q("#tax_treatment"), discount: q("#discount"),
    discountType: q('[name="discount_type"]'), prepaid: q("#prepaid"),
    subRow: q("#t-sub-row"), discRow: q("#t-disc-row"),
    tSub: q("#t-sub"), tDisc: q("#t-disc"),
    tNet: q("#t-net"), tTax: q("#t-tax"), tGrand: q("#t-grand"),
    prepaidRow: q("#t-prepaid-row"), dueRow: q("#t-due-row"),
    tPrepaid: q("#t-prepaid"), tDue: q("#t-due"), taxLabel: q("#t-tax-label"),
  };
  return _recalcEls;
}

function recalc() {
  const el = recalcEls();
  const opt = el.taxSel && el.taxSel.options[el.taxSel.selectedIndex];
  const rate = num(opt ? opt.dataset.rate : 0);
  const rows = document.querySelectorAll("#items .item");
  const items = [];
  rows.forEach((row) => {
    const extra = itemExtraOf(row);
    const dInp = extra && extra.querySelector(".disc-input");
    const dType = extra && extra.querySelector(".disc-type");
    items.push({
      qty: row.querySelector(".qty").value,
      price: row.querySelector(".price").value,
      discVal: dInp ? dInp.value : 0,
      discType: dType ? dType.value : "pct",
    });
  });
  const t = InvoiceCalc.totals({
    items: items,
    rate: rate,
    discount: el.discount ? el.discount.value : 0,
    discountType: el.discountType ? el.discountType.value : "pct",
    prepaid: el.prepaid ? el.prepaid.value : 0,
  });
  rows.forEach((row, i) => { row.querySelector(".line-sum").textContent = fmt(t.lines[i]); });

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
  const opt = sel.querySelector("option:checked");
  const explain = document.querySelector("#tax-explain");
  const warn = document.querySelector("#tax-warn");
  const cc = document.querySelector("[name='buyer_country']");
  const country = cc ? cc.value : "DE";
  const ok = isTreatmentCompatible(sel.value, country);
  // Erklärung der GEWÄHLTEN Behandlung immer zeigen (auch bei Mismatch);
  // die Warnung erscheint zusätzlich darüber.
  if (explain) {
    explain.textContent = opt.dataset.explain || "";
    explain.hidden = !opt.dataset.explain;
  }
  if (warn) {
    if (ok) {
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
function autoSelectTreatment() {
  const sel = document.querySelector("#tax_treatment");
  if (!sel) return;
  // Kleinunternehmer bleibt unangetastet; alle anderen ggf. an das Land anpassen.
  if (sel.value !== "kleinunternehmer") {
    const cc = document.querySelector("[name='buyer_country']");
    const want = deriveTreatment(cc ? cc.value : "DE");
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
  const xr = currentProfile() === "xrechnung";
  // Titel-Schalter beschriften (ggf. nach Wiederherstellung).
  const name = document.querySelector("#format-trigger .fmt-name");
  if (name) name.textContent = xr ? "XRechnung" : "ZUGFeRD";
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
  if (gen && gen.dataset.xr) gen.textContent = xr ? gen.dataset.xr : gen.dataset.zug;
  // Hinweis unter der Vorschau: XRechnung = XML + PDF (kein eingebettetes XML).
  const note = document.querySelector(".preview-note");
  if (note && note.dataset.xr) note.textContent = xr ? note.dataset.xr : note.dataset.zug;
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

// "entspricht Rechnungsdatum": Zeitraumfelder sperren (Werte bleiben erhalten,
// werden aber nicht gesendet -> BT-72 = Rechnungsdatum, PDF zeigt Hinweis).

// Den Pflicht-Hinweis nur zeigen, solange die Angabe noch fehlt. Sobald ein
// Zeitraum eingetragen ODER "entspricht Rechnungsdatum" gewählt ist, ausblenden.
function updatePeriodHint() {
  const hint = document.getElementById("period-hint");
  if (!hint) return;
  const docType = (document.querySelector("#doc_type") || {}).value;
  if (docType === "386") {
    // Vorausrechnung: Leistung noch nicht erbracht -> eigener Hinweis, immer sichtbar.
    if (window.MSG_PERIOD_HINT_PREPAY) hint.textContent = window.MSG_PERIOD_HINT_PREPAY;
    hint.hidden = false;
    return;
  }
  if (window.MSG_PERIOD_HINT) hint.textContent = window.MSG_PERIOD_HINT;
  const s = document.querySelector('#invoice-form [name="service_start"]');
  const en = document.querySelector('#invoice-form [name="service_end"]');
  const filled = !!(s && en && s.value && en.value);
  hint.hidden = filled;  // informativ: nur ausblenden, wenn ein Zeitraum eingetragen ist
}

// Bezugsfelder (Storno/Korrektur) nur bei Belegart != 380 (normale Rechnung) zeigen.
function toggleRefFields() {
  const sel = document.querySelector("#doc_type");
  if (!sel) return;
  const show = sel.value === "381" || sel.value === "384";  // Bezug nur bei Storno/Korrektur
  document.querySelectorAll(".ref-field").forEach((el) => {
    el.hidden = !show;
  });
  const refNo = document.querySelector("[name='ref_number']");
  if (refNo) refNo.required = show;
}

// Bezugs-Datum automatisch füllen, wenn die gewählte/getippte Nummer zu einer
// im Tool erzeugten Rechnung gehört. Externe Nummern (nicht in der Liste) lassen
// das Datum unangetastet -> manuell ausfüllbar.
const REF_DATES = Object.fromEntries(
  (Array.isArray(window.REF_INVOICES) ? window.REF_INVOICES : []).map((r) => [r.number, r.date])
);
function fillRefDate(input) {
  const d = REF_DATES[input.value.trim()];
  if (!d) return;
  const dateEl = document.querySelector("[name='ref_date']");
  if (dateEl) dateEl.value = d;
}

// Bundesländer/Staaten je Land: [Code, Anzeigename]. Code wandert ins XML (BT-54).
const STATES = {
  US: [
    ["AL", "Alabama"], ["AK", "Alaska"], ["AZ", "Arizona"], ["AR", "Arkansas"],
    ["CA", "California"], ["CO", "Colorado"], ["CT", "Connecticut"], ["DE", "Delaware"],
    ["DC", "District of Columbia"], ["FL", "Florida"], ["GA", "Georgia"], ["HI", "Hawaii"],
    ["ID", "Idaho"], ["IL", "Illinois"], ["IN", "Indiana"], ["IA", "Iowa"], ["KS", "Kansas"],
    ["KY", "Kentucky"], ["LA", "Louisiana"], ["ME", "Maine"], ["MD", "Maryland"],
    ["MA", "Massachusetts"], ["MI", "Michigan"], ["MN", "Minnesota"], ["MS", "Mississippi"],
    ["MO", "Missouri"], ["MT", "Montana"], ["NE", "Nebraska"], ["NV", "Nevada"],
    ["NH", "New Hampshire"], ["NJ", "New Jersey"], ["NM", "New Mexico"], ["NY", "New York"],
    ["NC", "North Carolina"], ["ND", "North Dakota"], ["OH", "Ohio"], ["OK", "Oklahoma"],
    ["OR", "Oregon"], ["PA", "Pennsylvania"], ["RI", "Rhode Island"], ["SC", "South Carolina"],
    ["SD", "South Dakota"], ["TN", "Tennessee"], ["TX", "Texas"], ["UT", "Utah"],
    ["VT", "Vermont"], ["VA", "Virginia"], ["WA", "Washington"], ["WV", "West Virginia"],
    ["WI", "Wisconsin"], ["WY", "Wyoming"],
  ],
  CA: [
    ["AB", "Alberta"], ["BC", "British Columbia"], ["MB", "Manitoba"], ["NB", "New Brunswick"],
    ["NL", "Newfoundland and Labrador"], ["NS", "Nova Scotia"], ["NT", "Northwest Territories"],
    ["NU", "Nunavut"], ["ON", "Ontario"], ["PE", "Prince Edward Island"], ["QC", "Québec"],
    ["SK", "Saskatchewan"], ["YT", "Yukon"],
  ],
  AU: [
    ["ACT", "Australian Capital Territory"], ["NSW", "New South Wales"],
    ["NT", "Northern Territory"], ["QLD", "Queensland"], ["SA", "South Australia"],
    ["TAS", "Tasmania"], ["VIC", "Victoria"], ["WA", "Western Australia"],
  ],
};

// Staat-Feld nur bei relevanten Ländern zeigen und passende Auswahl befüllen.
function updateStateField(desired) {
  const country = document.querySelector("#buyer_country");
  const field = document.querySelector("#buyer-state-field");
  const sel = document.querySelector("#buyer_state");
  if (!country || !field || !sel) return;
  const list = STATES[country.value];
  if (!list) {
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
  updateDiscTypeLabels();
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
    fields.querySelectorAll('input[type="date"]').forEach((i) => (i.value = ""));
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
    const hasDisc = dInp && dInp.value.trim() && InvoiceCalc.parseNumber(dInp.value) !== 0;
    const reason = extra.querySelector(".disc-reason");
    const hasReason = reason && reason.value.trim();
    showExtras(row, !!(hasPeriod || hasDisc || hasReason));
  });
}

// Beschriftung der „Betrag“-Option am Währungssymbol ausrichten.
function currencySymbol(code) {
  return { EUR: "€", USD: "$", GBP: "£", CHF: "CHF", JPY: "¥" }[code] || code || "€";
}
function updateDiscTypeLabels() {
  const curEl = document.querySelector("[name='currency']");
  const sym = currencySymbol((curEl ? curEl.value : "EUR").trim().toUpperCase());
  // €-Option am Währungssymbol ausrichten und Button-Label neu setzen.
  document.querySelectorAll('.disc-type option[value="abs"]').forEach((o) => {
    o.text = sym;
  });
  document.querySelectorAll(".disc-type").forEach(syncUnitDisplay);
}

// Formularzustand sichern/wiederherstellen (z. B. beim Sprachwechsel).
const ITEM_FORM_DEFAULTS = {
  description: "", quantity: "1", unit: "HUR", unit_price: "0",
  item_start: "", item_end: "", item_discount: "0", item_discount_type: "pct", item_discount_reason: "",
};
function snapshotForm(form) {
  const data = {};
  new FormData(form).forEach((v, k) => {
    (data[k] = data[k] || []).push(v);
  });
  return data;
}
function snapshotCustomerDraft(form) {
  return {...snapshotForm(form), _customer_identity: [lastSavedCustomerName]};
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
    if ((amount && amount.value.trim() && InvoiceCalc.parseNumber(amount.value) !== 0) || (note && note.value.trim())) {
      row.hidden = false;
      add.hidden = true;
    }
  }
}
function restoreForm(form, data) {
  if (!form || !data) return;
  if (data.issuer && data.issuer[0] !== window.ISSUER_ID) return;
  if (data._customer_identity) setCustomerIdentity(data._customer_identity[0]);
  const repeating = Object.keys(ITEM_FORM_DEFAULTS);
  const itemCount = (data.description || []).length;
  let rows = form.querySelectorAll("#items .item").length;
  while (rows < itemCount) {
    addRow();
    rows++;
  }
  repeating.forEach((name) => {
    const els = form.querySelectorAll(`[name="${name}"]`);
    (data[name] || []).forEach((val, i) => {
      if (els[i]) els[i].value = val;
    });
  });
  Object.keys(data).forEach((name) => {
    if (["issuer", "seller_revision", "correction_source", "revision_ticket", "_customer_identity"].includes(name) || repeating.includes(name)) return;
    if (window.REVISION_TICKET && ["number", "doc_type", "ref_number", "ref_date"].includes(name)) return;
    if (window.CORRECTION_SOURCE && (["ref_number", "ref_date"].includes(name)
      || (name === "doc_type" && !["381", "384"].includes(data[name][0])))) return;
    const el = form.querySelector(`[name="${name}"]`);
    if (el) el.value = data[name][0];
  });
  revealInvoiceExtras(form);
}

let lastSavedCustomerName = "";
function setCustomerIdentity(name) {
  lastSavedCustomerName = name || "";
  const field = document.querySelector('#invoice-form [name="_customer_identity"]');
  if (field) field.value = lastSavedCustomerName;
}

function fillCustomer(idx) {
  const c = (window.CUSTOMERS || [])[idx];
  if (!c) return;
  setCustomerIdentity(c.name);
  const map = {
    buyer_name: c.name,
    buyer_contact: c.contact,
    buyer_address_line: c.address_line,
    buyer_postcode: c.postcode,
    buyer_city: c.city,
    buyer_state: c.state,
    buyer_country: c.country,
    buyer_vat_id: c.vat_id,
    buyer_email: c.email,
    buyer_reference: c.reference,
    buyer_payment_term_days: c.payment_term_days,
  };
  Object.entries(map).forEach(([n, v]) => {
    const el = document.querySelector(`[name="${n}"]`);
    if (el) el.value = v || "";
  });
  const cc = document.querySelector('[name="buyer_country"]');
  if (cc && !cc.value) cc.value = "DE";
  updateStateField(c.state);
  // Zahlungsziel: eigenes des Kunden, sonst Default 14 Tage – Feld ist immer
  // befüllt, "Fällig am" wird daraus vorbelegt (pro Rechnung manuell änderbar).
  const termEl = document.querySelector('[name="buyer_payment_term_days"]');
  const own = parseInt(c.payment_term_days, 10);
  const days = own >= 0 ? own : 14;
  if (termEl) termEl.value = days;
  // Selecting updated customer details must not extend a correction's deadline.
  if (!window.CORRECTION_SOURCE && !window.REVISION_TICKET) setDueDateFromTerm(days);
  updateCustomerActions();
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
  due.value = d.toISOString().slice(0, 10);
  schedulePreview();
}

// Archivierte Rechnung als Vorlage laden: Inhalt übernehmen, Nummer/Datum bleiben frisch.
function applyDraft() {
  const d = window.DRAFT;
  if (!d) return;
  const form = document.getElementById("invoice-form");
  if (!form) return;
  const b = d.buyer || {};
  const buyerMap = {
    buyer_name: b.name, buyer_contact: b.contact, buyer_address_line: b.address_line,
    buyer_postcode: b.postcode, buyer_city: b.city, buyer_state: b.state,
    buyer_country: b.country, buyer_vat_id: b.vat_id, buyer_email: b.email,
    buyer_reference: b.reference, buyer_payment_term_days: b.payment_term_days,
  };
  Object.entries(buyerMap).forEach(([n, v]) => {
    const el = form.querySelector(`[name="${n}"]`);
    if (el) el.value = v || "";
  });
  const cc = form.querySelector('[name="buyer_country"]');
  if (cc && !cc.value) cc.value = "DE";
  updateStateField(b.state);
  setCustomerIdentity(b.name); // verhindert Kunden-Duplikat beim Autosave

  const inv = d.invoice || {};
  const items = d.items || [];
  const set = (n, v) => {
    const el = form.querySelector(`[name="${n}"]`);
    if (el && v != null && v !== "") el.value = v;
  };
  set("currency", inv.currency);
  set("note", inv.note);
  set("language", inv.language);
  set("tax_treatment", inv.tax_treatment);
  set("profile", inv.profile);
  const orderReference = form.querySelector('[name="order_reference"]');
  if (orderReference) {
    orderReference.value = inv.order_reference || "";
    setOrderReferenceVisible(!!orderReference.value.trim());
  }
  if (window.CORRECTION_SOURCE || window.REVISION_TICKET) {
    const due = form.querySelector('[name="due_date"]');
    if (due) due.value = inv.due_date || "";
    // Mirror the XML supply-date fallback: a correction has a new issue date,
    // so an originally implicit supply date must now be shown explicitly.
    const fallbackDate = inv.service_date || (
      !items.some((item) => item.item_end) && inv.doc_type !== "386" ? inv.issue_date : null
    );
    set("service_start", inv.service_start || (!inv.service_end ? fallbackDate : null));
    set("service_end", inv.service_end || fallbackDate);
  }
  // Neue Sidecars speichern IBAN/Kontonummer als Option-value. Erst den Schlüssel
  // suchen, dann auf alte numerische Indizes zurückfallen: internationale
  // Kontonummern können ebenfalls nur aus Ziffern bestehen.
  // syncBankSelector() muss vorher gelaufen sein (Optionen existieren).
  const ba = inv.bank_account;
  const bsel = form.querySelector('[name="bank_account"]');
  if (bsel && ba != null && ba !== "") {
    const key = String(ba);
    if (Array.from(bsel.options).some((option) => option.value === key)) {
      bsel.value = key;
    } else if (/^\d+$/.test(key)) {
      if (bsel.options[Number(key)]) bsel.selectedIndex = Number(key);
    }
    // Ohne Treffer die bestehende Standardauswahl beibehalten.
    syncUnitDisplay(bsel); // Custom-Trigger-Label nachziehen
  }
  // Gesamtrabatt wiederherstellen und ggf. ausklappen.
  set("discount", inv.discount);
  set("discount_reason", inv.discount_reason);
  const dt = form.querySelector('[name="discount_type"]');
  if (dt && inv.discount_type) { dt.value = inv.discount_type; syncUnitDisplay(dt); }
  // Anzahlung wiederherstellen und ggf. ausklappen.
  set("prepaid", inv.prepaid);
  set("prepaid_ref", inv.prepaid_ref);
  revealInvoiceExtras(form);

  if (items.length) {
    // Share the complete line-field mapping with language/conflict restoration.
    // Ordinary templates start with fresh service dates; adjustments retain them.
    const fields = Object.entries(ITEM_FORM_DEFAULTS)
      .filter(([name]) => window.CORRECTION_SOURCE || window.REVISION_TICKET || !["item_start", "item_end"].includes(name));
    restoreForm(form, Object.fromEntries(fields.map(([name, fallback]) =>
      [name, items.map((item) => item[name] ?? fallback)])));
  }
}

function currentCustomer() {
  const el = document.querySelector("[name='buyer_name']");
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
let comboInput = null; // aktuell aktives Beschreibungsfeld
let comboMenu = null; // gemeinsames Dropdown-Element
let comboIndex = -1; // hervorgehobene Option

function ensureComboMenu() {
  if (comboMenu) return comboMenu;
  comboMenu = document.createElement("div");
  comboMenu.className = "combo-menu";
  comboMenu.hidden = true;
  document.body.appendChild(comboMenu);
  return comboMenu;
}

function closeComboMenu() {
  if (comboMenu) comboMenu.hidden = true;
  if (comboInput) comboInput.setAttribute("aria-expanded", "false");
  comboInput = null;
  comboIndex = -1;
}
// Wird bei Kundenwechsel / nach dem Speichern aufgerufen.
function refreshSavedItems() {
  closeComboMenu();
}

function positionComboMenu(input) {
  const r = input.getBoundingClientRect();
  comboMenu.style.left = r.left + "px";
  comboMenu.style.top = r.bottom + 3 + "px";
  comboMenu.style.width = Math.max(r.width, 220) + "px";
}

function openComboMenu(input) {
  const menu = ensureComboMenu();
  comboInput = input;
  comboIndex = -1;
  const q = input.value.trim().toLowerCase();
  const pool = savedItemsPool().filter(
    (it) => !q || (it.description || "").toLowerCase().includes(q)
  );
  menu.innerHTML = "";
  menu._pool = pool;
  if (pool.length === 0) {
    menu.hidden = true;
    input.setAttribute("aria-expanded", "false");
    return;
  }
  pool.forEach((it, i) => {
    const opt = document.createElement("div");
    opt.className = "combo-opt";
    opt.dataset.index = i;
    const d = document.createElement("span");
    d.className = "combo-opt-desc";
    d.textContent = it.description || "";
    opt.appendChild(d);
    if (it.unit_price) {
      const p = document.createElement("span");
      p.className = "combo-opt-price";
      p.textContent = it.unit_price;
      opt.appendChild(p);
    }
    opt.addEventListener("mousedown", (ev) => {
      ev.preventDefault(); // Fokus im Eingabefeld halten
      chooseComboItem(input, it);
    });
    menu.appendChild(opt);
  });
  positionComboMenu(input);
  menu.hidden = false;
  input.setAttribute("aria-expanded", "true");
}

function chooseComboItem(input, it) {
  const row = input.closest(".item");
  if (!row) return;
  input.value = it.description || "";
  clearInvoiceInputError(input);
  if (it.quantity) clearInvoiceInputError(row.querySelector(".qty"));
  if (it.unit_price) clearInvoiceInputError(row.querySelector(".price"));
  if (it.quantity) row.querySelector(".qty").value = it.quantity;
  const u = row.querySelector(".unit");
  if (u && it.unit) u.value = it.unit;
  syncUnitDisplay(u);
  if (it.unit_price) row.querySelector(".price").value = it.unit_price;
  closeComboMenu();
  recalc();
  schedulePreview();
}

function highlightCombo(delta) {
  if (!comboMenu || comboMenu.hidden) return;
  const opts = comboMenu.querySelectorAll(".combo-opt");
  if (!opts.length) return;
  comboIndex = (comboIndex + delta + opts.length) % opts.length;
  opts.forEach((o, i) => o.classList.toggle("active", i === comboIndex));
  opts[comboIndex].scrollIntoView({ block: "nearest" });
}

// ---- Kunden-Combobox: Name/Firma schlägt gespeicherte Kunden vor ----------
let custMenu = null;
let custInput = null;
let custIndex = -1;
function ensureCustMenu() {
  if (custMenu) return custMenu;
  custMenu = document.createElement("div");
  custMenu.className = "combo-menu";
  custMenu.hidden = true;
  document.body.appendChild(custMenu);
  return custMenu;
}
function closeCustMenu() {
  if (custMenu) custMenu.hidden = true;
  if (custInput) custInput.setAttribute("aria-expanded", "false");
  custInput = null;
  custIndex = -1;
}
function positionCustMenu(input) {
  const r = input.getBoundingClientRect();
  custMenu.style.left = r.left + "px";
  custMenu.style.top = r.bottom + 3 + "px";
  custMenu.style.width = Math.max(r.width, 240) + "px";
}
function openCustMenu(input) {
  const menu = ensureCustMenu();
  custInput = input;
  custIndex = -1;
  const q = input.value.trim().toLowerCase();
  const pool = (window.CUSTOMERS || [])
    .map((c, i) => ({ c, i }))
    .filter(({ c }) => !q || (c.name || "").toLowerCase().includes(q));
  menu.innerHTML = "";
  menu._pool = pool;
  if (pool.length === 0) {
    menu.hidden = true;
    input.setAttribute("aria-expanded", "false");
    return;
  }
  pool.forEach(({ c, i }, idx) => {
    const opt = document.createElement("div");
    opt.className = "combo-opt";
    opt.dataset.index = idx;
    const d = document.createElement("span");
    d.className = "combo-opt-desc";
    d.textContent = c.name || "";
    opt.appendChild(d);
    const sub = [c.city, c.vat_id].filter(Boolean).join(" · ");
    if (sub) {
      const p = document.createElement("span");
      p.className = "combo-opt-price";
      p.textContent = sub;
      opt.appendChild(p);
    }
    opt.addEventListener("mousedown", (ev) => {
      ev.preventDefault();
      chooseCust(i);
    });
    menu.appendChild(opt);
  });
  positionCustMenu(input);
  menu.hidden = false;
  input.setAttribute("aria-expanded", "true");
}
function selectedSavedCustomer() {
  return (window.CUSTOMERS || []).find(c =>
    c.name.toLowerCase() === lastSavedCustomerName.toLowerCase()) || null;
}
function updateCustomerActions() {
  const form = document.getElementById("invoice-form");
  if (!form) return;
  const name = form.querySelector('[name="buyer_name"]')?.value.trim();
  const changed = customerHasUnsavedChanges(true);
  const busy = customerSavePending || customerSwitchPending || customerDeletionPending;
  const save = document.getElementById("cust-save-btn");
  const remove = document.getElementById("cust-delete-btn");
  const create = document.getElementById("cust-new-btn");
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
      const days = parseInt(saved[key], 10);
      value = days >= 0 ? days : 14;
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
  if (customerSwitchPending || customerDeletionPending || customerSavePending) return;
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
    if (isNew) {
      const form = document.getElementById("invoice-form");
      form.querySelectorAll('[name^="buyer_"]').forEach(el => {
        el.value = "";
        el.setCustomValidity("");
      });
      form.querySelector('[name="buyer_country"]').value = "DE";
      form.querySelector('[name="buyer_payment_term_days"]').value = "14";
      setCustomerIdentity("");
      updateStateField();
      setDueDateFromTerm(14);
      form.querySelector('[name="buyer_name"]').focus();
      closeCustMenu();
    } else {
      const index = window.CUSTOMERS.findIndex(c => c.name === target.name);
      if (index < 0) return;
      fillCustomer(index);
    }
    showPendingChange("customer", false);
    autoSelectTreatment();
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
function highlightCust(delta) {
  if (!custMenu || custMenu.hidden) return;
  const opts = custMenu.querySelectorAll(".combo-opt");
  if (!opts.length) return;
  custIndex = (custIndex + delta + opts.length) % opts.length;
  opts.forEach((o, i) => o.classList.toggle("active", i === custIndex));
  opts[custIndex].scrollIntoView({ block: "nearest" });
}

// ---- Bezugs-Combobox (Storno/Korrektur) – gleiche Optik wie die Kunden-Combobox.
// Choosing an archived reference opens the same fully prefilled editor as the archive.
let refMenu = null;
let refInput = null;
let refIndex = -1;
function ensureRefMenu() {
  if (refMenu) return refMenu;
  refMenu = document.createElement("div");
  refMenu.className = "combo-menu";
  refMenu.hidden = true;
  document.body.appendChild(refMenu);
  return refMenu;
}
function closeRefMenu() {
  if (refMenu) refMenu.hidden = true;
  if (refInput) refInput.setAttribute("aria-expanded", "false");
  refInput = null;
  refIndex = -1;
}
function positionRefMenu(input) {
  const r = input.getBoundingClientRect();
  refMenu.style.left = r.left + "px";
  refMenu.style.top = r.bottom + 3 + "px";
  refMenu.style.width = Math.max(r.width, 240) + "px";
}
function openRefMenu(input) {
  if (input.readOnly) return;
  const menu = ensureRefMenu();
  refInput = input;
  refIndex = -1;
  const q = input.value.trim().toLowerCase();
  const pool = (window.REF_INVOICES || []).filter(
    (r) => !q || (r.number || "").toLowerCase().includes(q)
  );
  menu.innerHTML = "";
  menu._pool = pool;
  if (!pool.length) {
    menu.hidden = true;
    input.setAttribute("aria-expanded", "false");
    return;
  }
  pool.forEach((r) => {
    const opt = document.createElement("div");
    opt.className = "combo-opt";
    const d = document.createElement("span");
    d.className = "combo-opt-desc";
    d.textContent = r.number || "";
    opt.appendChild(d);
    if (r.date) {
      const p = document.createElement("span");
      p.className = "combo-opt-price";
      p.textContent = r.date;
      opt.appendChild(p);
    }
    opt.addEventListener("mousedown", (ev) => { ev.preventDefault(); chooseRef(r); });
    menu.appendChild(opt);
  });
  positionRefMenu(input);
  menu.hidden = false;
  input.setAttribute("aria-expanded", "true");
}
let referenceLoadPending = false;
async function loadReference(r) {
  const kind = document.getElementById("doc_type")?.value;
  const destination = r && r[kind];
  if (!destination || window.CORRECTION_SOURCE || window.REVISION_TICKET || referenceLoadPending
      || issuerSwitchPending || languageSwitchPending || invoiceSubmitPending) return;
  referenceLoadPending = true;
  try {
    if (invoiceHasContent()) {
      const dialog = document.getElementById("reference-load-dialog");
      const accepted = await new Promise(resolve => {
        dialog.returnValue = "cancel";
        dialog.addEventListener("close", () => resolve(dialog.returnValue === "load"), {once: true});
        dialog.showModal();
      });
      if (!accepted) return;
    }
    clearTimeout(sellerSaveTimer);
    if (await flushSellerSaves()) window.location.assign(destination);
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
  if (refInput) refInput.value = r.number || "";
  const dateEl = document.querySelector("[name='ref_date']");
  if (dateEl && r.date) dateEl.value = r.date;
  closeRefMenu();
  return loadReference(r);
}
function highlightRef(delta) {
  if (!refMenu || refMenu.hidden) return;
  const opts = refMenu.querySelectorAll(".combo-opt");
  if (!opts.length) return;
  refIndex = (refIndex + delta + opts.length) % opts.length;
  opts.forEach((o, i) => o.classList.toggle("active", i === refIndex));
  opts[refIndex].scrollIntoView({ block: "nearest" });
}

// ---- Eigenes Einheiten-Dropdown (gestylt wie die Beschreibungs-Combobox) ----
// Der native <select class="unit"> bleibt versteckt als Werteträger erhalten,
// damit XML-Erzeugung und Speichern unverändert über .value funktionieren.
let unitMenu = null;
let unitSelectEl = null; // aktuell geöffnetes <select>
let unitIndex = -1;

function ensureUnitMenu() {
  if (unitMenu) return unitMenu;
  unitMenu = document.createElement("div");
  unitMenu.className = "combo-menu";
  unitMenu.hidden = true;
  document.body.appendChild(unitMenu);
  return unitMenu;
}
function closeUnitMenu() {
  if (unitMenu) unitMenu.hidden = true;
  if (unitSelectEl) {
    const btn = unitSelectEl.parentElement.querySelector(".unitsel-btn");
    if (btn) btn.setAttribute("aria-expanded", "false");
  }
  unitSelectEl = null;
  unitIndex = -1;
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
      if (lump && qty.value !== "1") { qty.value = "1"; recalc(); schedulePreview(); }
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
function positionUnitMenu(btn) {
  const r = btn.getBoundingClientRect();
  unitMenu.style.left = r.left + "px";
  unitMenu.style.top = r.bottom + 3 + "px";
  unitMenu.style.width = Math.max(r.width, 140) + "px";
}
function openUnitMenu(select) {
  const menu = ensureUnitMenu();
  unitSelectEl = select;
  unitIndex = select.selectedIndex;
  const btn = select.parentElement.querySelector(".unitsel-btn");
  menu.innerHTML = "";
  [...select.options].forEach((o, i) => {
    const opt = document.createElement("div");
    opt.className = "combo-opt";
    opt.dataset.index = i;
    const d = document.createElement("span");
    d.className = "combo-opt-desc";
    d.textContent = o.text;
    opt.appendChild(d);
    if (i === select.selectedIndex) opt.classList.add("active");
    opt.addEventListener("mousedown", (ev) => {
      ev.preventDefault();
      chooseUnit(select, i);
    });
    menu.appendChild(opt);
  });
  positionUnitMenu(btn);
  menu.hidden = false;
  if (btn) btn.setAttribute("aria-expanded", "true");
}
function chooseUnit(select, i) {
  select.selectedIndex = i;
  syncUnitDisplay(select);
  closeUnitMenu();
  select.dispatchEvent(new Event("change", { bubbles: true })); // löst Vorschau-Update aus
}
function highlightUnit(delta) {
  if (!unitMenu || unitMenu.hidden) return;
  const opts = unitMenu.querySelectorAll(".combo-opt");
  if (!opts.length) return;
  unitIndex = (unitIndex + delta + opts.length) % opts.length;
  opts.forEach((o, i) => o.classList.toggle("active", i === unitIndex));
  opts[unitIndex].scrollIntoView({ block: "nearest" });
}

function saveCustomerItems() {
  const form = document.getElementById("invoice-form");
  const status = document.querySelector("#items-status");
  const name = (form.querySelector('[name="buyer_name"]').value || "").trim();
  if (!name) {
    if (status) status.textContent = window.MSG_NEED_NAME_ITEMS || "";
    return;
  }
  const fd = new FormData();
  // Positionen zeilenweise (ausgerichtet, leere Beschreibungen filtert der Server).
  form.querySelectorAll("#items .item").forEach((row) => {
    fd.append("description", row.querySelector('[name="description"]').value);
    fd.append("quantity", row.querySelector(".qty").value);
    fd.append("unit", row.querySelector(".unit").value);
    fd.append("unit_price", row.querySelector(".price").value);
  });
  // Käuferdaten mitsenden, falls der Kunde neu angelegt werden muss.
  form.querySelectorAll('[name^="buyer_"]').forEach((el) => fd.append(el.name, el.value));
  changeFetch(window.CUSTOMER_ITEMS_SAVE_URL, { method: "POST", body: fd })
    .then((r) => r.json())
    .then((d) => {
      if (!d || !d.ok) return;
      const list = window.CUSTOMERS || (window.CUSTOMERS = []);
      const entry = list.find((c) => (c.name || "").toLowerCase() === d.name.toLowerCase());
      if (entry) entry.items = d.items;
      refreshSavedItems();
      if (status) status.textContent = (window.MSG_ITEMS_SAVED || "") + " (" + d.items.length + ")";
    })
    .catch(() => {});
}

let previewTimer;
let settingsOpen = false; // true, solange das Einstellungen-Panel offen ist
// Vorschau-Anfragen: laufende abbrechen (neueste gewinnt, Server rendert Veraltetes
// nicht zu Ende) + identische Eingaben nicht erneut rendern.
let _previewAbort = null;
let _previewLastKey = null;
let _drawerAbort = null;
const A4_W = 794; // 210 mm bei 96 dpi – logische Breite der Mini-Vorschau
const A4_H = 1123; // 297 mm bei 96 dpi – A4-Höhe (eine Seite)
function scaleMiniPreview() {
  const frame = document.getElementById("preview-frame");
  const inner = frame && frame.parentElement;
  const wrap = inner && inner.parentElement;
  if (!frame || !inner || !wrap) return;
  const wrapW = wrap.clientWidth;
  const isPdf = !!frame.dataset.previewType; // Archived PDFs and XML text size themselves.
  // Nur bei tatsächlicher Breitenänderung neu skalieren -> verhindert eine
  // ResizeObserver-Rückkopplung (Zittern beim Öffnen, bevor das Layout steht).
  if (wrapW <= 0 || (wrapW === scaleMiniPreview._lastW && isPdf === scaleMiniPreview._lastPdf)) return;
  scaleMiniPreview._lastW = wrapW;
  scaleMiniPreview._lastPdf = isPdf;
  const s = wrapW / A4_W;
  // Der PDF-Viewer passt die Seite selbst ein; seine Bedienelemente nicht skalieren.
  frame.style.width = (isPdf ? wrapW : A4_W) + "px";
  frame.style.height = (isPdf ? A4_H * s : A4_H) + "px";
  frame.style.transform = isPdf ? "none" : "scale(" + s + ")";
  inner.style.height = A4_H * s + "px";
}
// force=true erzwingt ein Rendern trotz unveränderter Eingabe (z. B. nachdem sich
// die Stammdaten geändert haben – die stecken nicht im invoice-form-FormData).
function updatePreview(force) {
  if (settingsOpen) return; // im Einstellungen-Modus zeigt die Vorschau Archiv-PDFs
  const form = document.getElementById("invoice-form");
  const frame = document.getElementById("preview-frame");
  if (!form || !frame || !window.PREVIEW_URL) return;
  const data = new FormData(form);
  data.append("_full", "mini");
  // Dedup: identische Eingabe nicht erneut rendern (spart Server-Renders).
  let key = null;
  try { key = new URLSearchParams(data).toString(); } catch (e) { key = null; }
  if (!force && key !== null && key === _previewLastKey) return;
  // Veraltete, noch laufende Anfrage abbrechen -> ihre (späte) Antwort wird verworfen
  // und kann die neuere nicht out-of-order überschreiben; Verbindung wird frei.
  if (_previewAbort) _previewAbort.abort();
  const ctrl = new AbortController();
  _previewAbort = ctrl;
  fetch(window.PREVIEW_URL, { method: "POST", body: data, signal: ctrl.signal })
    .then((r) => r.text())
    .then((html) => {
      // Stale-Guard wie im Drawer: war die Antwort schon gepuffert, ist abort() ein
      // No-op – ohne den Check könnte eine überholte Antwort die neuere überschreiben.
      if (ctrl.signal.aborted || settingsOpen) return;
      _previewLastKey = key; // erst nach Erfolg merken
      frame.srcdoc = html;
    })
    .catch(() => {}); // abgebrochene/fehlgeschlagene ignorieren
  // Der ausgeklappte Drawer zeigt das echte PDF und wird NICHT live aktualisiert
  // (PDF-Rendern ist zu langsam für jede Eingabe) -> nur beim Öffnen, s. openPreviewDrawer.
}
// Mehrseitig? Wenn der Inhalt das eine Mini-A4-Blatt überläuft, kleinen Hinweis zeigen.
// Heuristik (HTML-Überlauf ≈ PDF-Pagination); für die exakte Seitenzahl gibt es nur
// das echte PDF im ausgeklappten Drawer.
function checkMiniPages() {
  const frame = document.getElementById("preview-frame");
  const hint = document.getElementById("preview-pages-hint");
  if (!frame || !hint) return;
  const measure = () => {
    if (settingsOpen || frame.dataset.previewType) {
      hint.textContent = "";
      hint.hidden = true;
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
      const multi = contentBottom > b.clientHeight - pb + 4;
      hint.textContent = multi ? " " + (window.MSG_PREVIEW_MULTIPAGE || "") : "";
      hint.hidden = !multi;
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
  const data = new FormData(form);
  // #R4: laufende Drawer-Anfrage abbrechen, sonst kann eine langsamere ältere Antwort
  // nach einer neueren landen und ein veraltetes PDF zeigen.
  if (_drawerAbort) _drawerAbort.abort();
  const ctrl = new AbortController();
  _drawerAbort = ctrl;
  fetch(window.PREVIEW_PDF_URL, { method: "POST", body: data, signal: ctrl.signal })
    .then((r) => (r.ok ? r.blob() : Promise.reject(r)))
    .then((blob) => {
      if (ctrl.signal.aborted || drawer.hidden) return; // überholt oder inzwischen zu
      if (frame._objUrl) URL.revokeObjectURL(frame._objUrl);
      frame._objUrl = URL.createObjectURL(blob);
      frame.removeAttribute("srcdoc");
      frame.src = frame._objUrl;
    })
    .catch((err) => {
      if (err && err.name === "AbortError") return; // bewusst abgebrochen, kein Fehler
      frame.removeAttribute("src");
      frame.srcdoc =
        "<!doctype html><meta charset='utf-8'><body style='font:14px sans-serif;padding:40px;color:#888'>" +
        (window.MSG_NO_PREVIEW || "") + "</body>";
    });
}
function schedulePreview(force) {
  clearTimeout(previewTimer);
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
          showSellerConflict(data.message);
          return false;
        }
        if (!r.ok) throw new Error("save failed");
        revision.value = r.headers.get("X-Seller-Revision");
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

async function flushSellerSaves() {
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
    if (queued === pendingSellerSave && before === state()) return true;
  }
}

let customerSaveTimer;
let customerSavePending = false;
let customerDeletionPending = false;
let customerToDelete = "";
let customerSwitchPending = false;
let pendingCustomerSave = Promise.resolve();
function autosaveCustomer() {
  if (customerDeletionPending || customerSwitchPending || customerSavePending) return pendingCustomerSave;
  // Keep a new customer as a draft until the user explicitly saves it. Otherwise
  // the first typing pause creates a partial record and later input looks like
  // an overwrite of an existing customer, requiring change confirmation.
  if (!selectedSavedCustomer()) return;
  const form = document.getElementById("invoice-form");
  if (!form || !window.CUSTOMER_AUTOSAVE_URL) return;
  const nameEl = form.querySelector('[name="buyer_name"]');
  if (!nameEl || !nameEl.value.trim()) return;
  const fd = new FormData();
  form.querySelectorAll('[name^="buyer_"]').forEach((el) => fd.append(el.name, el.value));
  fd.append("prev_name", lastSavedCustomerName);
  pendingCustomerSave = pendingCustomerSave.then(() => {
    if (customerDeletionPending || customerSwitchPending || customerSavePending) return null;
    return changeFetch(window.CUSTOMER_AUTOSAVE_URL, { method: "POST", body: fd }, false)
    .then((r) => { showPendingChange("customer", r.status === 428); return r.json(); })
    .then((d) => {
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
  if (customerDeletionPending || customerSwitchPending || customerSavePending) return;
  clearTimeout(customerSaveTimer);
  customerSaveTimer = setTimeout(autosaveCustomer, 700);
}

document.addEventListener("input", (e) => {
  if (e.target.closest("#settings-form")) {
    scheduleSellerSave();
    if (e.target.name === "vat_id" || e.target.name === "tax_number") updateTaxnrHint();
    // Bank-/Kontofelder ändern -> Auswähler live nachziehen.
    if (["iban", "bank_name", "account_number", "bank_kind"].includes(e.target.name)
        || (e.target.name || "").startsWith("acct_")) syncBankSelector();
    validateMasterData();
    return;
  }
  recalc();
  schedulePreview();
  // A correction keeps its original deadline unless the payment term is edited.
  if (e.target.name === "buyer_payment_term_days"
      || (e.target.name === "issue_date" && !window.CORRECTION_SOURCE && !window.REVISION_TICKET)) {
    const t = parseInt((document.querySelector('[name="buyer_payment_term_days"]') || {}).value, 10);
    if (t >= 0) setDueDateFromTerm(t);
  }
  if (e.target.classList.contains("qty")) {
    const qu = e.target.closest(".qtyunit");
    if (qu) syncUnitDisplay(qu.querySelector(".unit")); // Plural/Singular nachziehen
  }
  if (e.target.name && e.target.name.startsWith("buyer_")) scheduleCustomerSave();
  if (e.target.name === "service_start" || e.target.name === "service_end") updatePeriodHint();
  if (e.target.classList.contains("ref-name")) { fillRefDate(e.target); openRefMenu(e.target); }
  if (e.target.matches('#items [name="description"]')) openComboMenu(e.target);
  if (e.target.classList.contains("cust-name")) openCustMenu(e.target);
});
document.addEventListener("change", (e) => {
  if (e.target.name === "ref_number" || e.target.id === "doc_type") {
    const number = document.querySelector('[name="ref_number"]')?.value.trim();
    const reference = (window.REF_INVOICES || []).find(r => r.number === number);
    if (reference) { closeRefMenu(); loadReference(reference); }
  }
  if (e.target.name === "service_start" || e.target.name === "service_end") updatePeriodHint();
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
  if (!e.target.matches('#items [name="description"]')) return;
  if (!comboMenu || comboMenu.hidden) {
    if (e.key === "ArrowDown") {
      openComboMenu(e.target);
      e.preventDefault();
    }
    return;
  }
  if (e.key === "ArrowDown") {
    highlightCombo(1);
    e.preventDefault();
  } else if (e.key === "ArrowUp") {
    highlightCombo(-1);
    e.preventDefault();
  } else if (e.key === "Enter") {
    if (comboIndex >= 0 && comboMenu._pool && comboMenu._pool[comboIndex]) {
      chooseComboItem(e.target, comboMenu._pool[comboIndex]);
      e.preventDefault();
    }
  } else if (e.key === "Escape") {
    closeComboMenu();
  }
});
// Tastaturbedienung der Kunden-Combobox.
document.addEventListener("keydown", (e) => {
  if (!e.target.classList || !e.target.classList.contains("cust-name")) return;
  if (!custMenu || custMenu.hidden) {
    if (e.key === "ArrowDown") {
      openCustMenu(e.target);
      e.preventDefault();
    }
    return;
  }
  if (e.key === "ArrowDown") {
    highlightCust(1);
    e.preventDefault();
  } else if (e.key === "ArrowUp") {
    highlightCust(-1);
    e.preventDefault();
  } else if (e.key === "Enter") {
    const pool = custMenu._pool;
    if (custIndex >= 0 && pool && pool[custIndex]) {
      chooseCust(pool[custIndex].i);
      e.preventDefault();
    }
  } else if (e.key === "Escape") {
    closeCustMenu();
  }
});
// Tastaturbedienung der Bezugs-Combobox.
document.addEventListener("keydown", (e) => {
  if (!e.target.classList || !e.target.classList.contains("ref-name")) return;
  if (!refMenu || refMenu.hidden) {
    if (e.key === "ArrowDown") {
      openRefMenu(e.target);
      e.preventDefault();
    }
    return;
  }
  if (e.key === "ArrowDown") {
    highlightRef(1);
    e.preventDefault();
  } else if (e.key === "ArrowUp") {
    highlightRef(-1);
    e.preventDefault();
  } else if (e.key === "Enter") {
    const pool = refMenu._pool;
    if (refIndex >= 0 && pool && pool[refIndex]) {
      chooseRef(pool[refIndex]);
      e.preventDefault();
    }
  } else if (e.key === "Escape") {
    closeRefMenu();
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
// Tastaturbedienung des Einheiten-Dropdowns.
document.addEventListener("keydown", (e) => {
  if (!e.target.closest(".unitsel-btn")) return;
  const sel = e.target.closest(".unitsel").querySelector("select.unit");
  if (!sel) return;
  if (!unitMenu || unitMenu.hidden) {
    if (e.key === "ArrowDown" || e.key === "Enter" || e.key === " ") {
      openUnitMenu(sel);
      e.preventDefault();
    }
    return;
  }
  if (e.key === "ArrowDown") {
    highlightUnit(1);
    e.preventDefault();
  } else if (e.key === "ArrowUp") {
    highlightUnit(-1);
    e.preventDefault();
  } else if (e.key === "Enter" || e.key === " ") {
    if (unitIndex >= 0) chooseUnit(sel, unitIndex);
    e.preventDefault();
  } else if (e.key === "Escape") {
    closeUnitMenu();
  }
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
function repositionMenus() {
  if (comboInput && comboMenu && !comboMenu.hidden) positionComboMenu(comboInput);
  if (custInput && custMenu && !custMenu.hidden) positionCustMenu(custInput);
  if (refInput && refMenu && !refMenu.hidden) positionRefMenu(refInput);
  const fm = document.getElementById("format-menu");
  if (fm && !fm.hidden) positionFormatMenu();
  if (unitSelectEl && unitMenu && !unitMenu.hidden) {
    const btn = unitSelectEl.parentElement.querySelector(".unitsel-btn");
    if (btn) positionUnitMenu(btn);
  }
}
window.addEventListener("scroll", repositionMenus, true);
window.addEventListener("resize", repositionMenus);
document.addEventListener("change", (e) => {
  if (e.target.id === "tax_treatment") showNote();
  if (e.target.id === "doc_type") { toggleRefFields(); updatePeriodHint(); }
  if (e.target.classList.contains("disc-type")) recalc();
  if (e.target.name === "currency") updateDiscTypeLabels();
  if (e.target.id === "buyer_country") {
    updateStateField();
    autoSelectTreatment();
  }
  if (e.target.name?.startsWith("buyer_")) updateCustomerActions();
  schedulePreview();
});
document.addEventListener("click", (e) => {
  const langLink = e.target.closest(".langswitch a");
  if (langLink) {
    e.preventDefault();
    return switchLanguage(langLink.href);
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
    if (customerSwitchPending || customerSavePending || customerDeletionPending || e.target.disabled) return;
    clearTimeout(customerSaveTimer);
    const form = document.getElementById("invoice-form");
    const btn = e.target;
    customerSavePending = true;
    updateCustomerActions();
    const body = new FormData(form);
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
          flashOk(d.message);
        } else {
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
    if (customerSwitchPending || customerSavePending || customerDeletionPending) return;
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
    if (customerDeletionPending || customerSavePending || customerSwitchPending || !customerToDelete) return;
    customerDeletionPending = true;
    updateCustomerActions();
    clearTimeout(customerSaveTimer);
    const form = document.getElementById("invoice-form");
    const fd = new FormData();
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
          setDueDateFromTerm(14);
          autoSelectTreatment();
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
  // Logo entfernen.
  if (e.target.id === "logo-remove") {
    const f = document.getElementById("logo-file");
    if (f) f.value = "";
    setLogo("");
    return;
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
      if (unitSelectEl === sel && unitMenu && !unitMenu.hidden) closeUnitMenu();
      else openUnitMenu(sel);
    }
    return;
  }
  const caret = e.target.closest(".combo-caret");
  if (caret) {
    const input = caret.parentElement.querySelector(".combo-input");
    if (input && input.classList.contains("cust-name")) {
      if (custInput === input && custMenu && !custMenu.hidden) closeCustMenu();
      else {
        input.focus();
        openCustMenu(input);
      }
    } else if (input && input.classList.contains("ref-name")) {
      if (refInput === input && refMenu && !refMenu.hidden) closeRefMenu();
      else {
        input.focus();
        openRefMenu(input);
      }
    } else if (input) {
      if (comboInput === input && comboMenu && !comboMenu.hidden) closeComboMenu();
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
let invoiceSubmitPending = false;
window.addEventListener("pageshow", (event) => {
  // Back navigation may restore the disabled button and JS state from bfcache.
  if (!event.persisted || !invoiceSubmitPending) return;
  invoiceSubmitPending = false;
  const button = document.getElementById("generate-btn");
  if (button) button.disabled = false;
});
document.addEventListener("submit", async (e) => {
  const form = e.target;
  if (form.id !== "invoice-form") return;
  if (e.submitter && e.submitter.hasAttribute("formaction")) return; // nur der Erzeugen-Button
  e.preventDefault();
  if (invoiceSubmitPending || referenceLoadPending) return;
  if (sellerConflict) { showSellerConflict(); return; }
  const treatment = document.querySelector("#tax_treatment");
  const vat = form.querySelector('[name="buyer_vat_id"]');
  if (treatment && (treatment.value === "eu_reverse" || treatment.value === "non_eu") && vat && !vat.value.trim()) {
    vat.setCustomValidity(window.MSG_NEED_BUYER_VAT || "VAT ID required");
    vat.reportValidity();
    vat.focus();
    return;
  }
  invoiceSubmitPending = true;
  const button = e.submitter;
  if (button) button.disabled = true;
  clearTimeout(sellerSaveTimer);
  let submitted = false;
  try {
    if (await flushSellerSaves() && form.reportValidity()) {
      const revision = document.getElementById("settings-form")?.querySelector('[name="seller_revision"]');
      const expected = form.querySelector('[name="seller_revision"]');
      if (revision && expected) expected.value = revision.value;
      form.submit();
      submitted = true;
    }
  } finally {
    if (!submitted) {
      invoiceSubmitPending = false;
      if (button) button.disabled = false;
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
  sessionStorage.setItem(languageDraftKey(), JSON.stringify(snapshotCustomerDraft(document.getElementById("invoice-form"))));
  window.location.assign(window.FORM_URL);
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
    const response = await fetch(button.dataset.url, {method: "POST", body});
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

function invoiceHasContent() {
  const form = document.getElementById("invoice-form");
  return !!form && [...form.querySelectorAll('[name="buyer_name"], [name="description"]')]
    .some((el) => el.value.trim());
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
  if (issuerSwitchPending || issuerDeletionPending || referenceLoadPending) return;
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

let languageSwitchPending = false;
document.addEventListener("submit", async (event) => {
  if (!event.target.matches?.(".archive-revise-form")) return;
  event.preventDefault();
  const button = event.submitter;
  if (button?.disabled) return;
  if (button) button.disabled = true;
  try {
    const response = await changeFetch(event.target.action, {method: "POST", body: new FormData(event.target)}, true);
    const data = await response.json();
    if (!response.ok || !data.url) throw new Error(data.message || window.MSG_ACTION_FAILED);
    window.location.assign(data.url);
  } catch (error) {
    changeError(error);
  } finally {
    if (button) button.disabled = false;
  }
});

async function switchLanguage(url) {
  if (languageSwitchPending || issuerSwitchPending || issuerDeletionPending || referenceLoadPending
      || customerSavePending || customerDeletionPending || customerSwitchPending) return;
  languageSwitchPending = true;
  try {
    // Existing master-data edits are only saved after explicit confirmation.
    // Cancelling or a failed save leaves the current form open with all edits.
    if (!(await flushSellerSaves())) return;
    const form = document.getElementById("invoice-form");
    if (form) sessionStorage.setItem(languageDraftKey(), JSON.stringify(snapshotCustomerDraft(form)));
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
    window.location.assign(url);
  } catch (error) {
    changeError(error);
  } finally {
    languageSwitchPending = false;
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

let restoredFromLang = false;
(function restoreAfterLangSwitch() {
  const raw = sessionStorage.getItem(languageDraftKey());
  if (!window.SUBMITTED_FORM && !raw) return;
  sessionStorage.removeItem(languageDraftKey());
  try {
    const parsed = window.SUBMITTED_FORM || JSON.parse(raw);
    restoreForm(document.getElementById("invoice-form"), parsed);
    if (!parsed._customer_identity) setCustomerIdentity((parsed.buyer_name || [""])[0]);
    updateStateField((parsed.buyer_state || [])[0]); // Staat-Auswahl nach Sprachwechsel wiederherstellen
    restoredFromLang = true;
  } catch (e) {
    /* ignorieren */
  }
})();

if (!restoredFromLang) applyDraft();
updateCustomerActions();
// Nach restoreForm (Sprachwechsel) kann der Bank-Select-Wert gesetzt worden sein,
// ohne dass das sichtbare Trigger-Label folgte -> einmal nachziehen.
syncUnitDisplay(document.getElementById("bank-account-select"));

const previewFrameEl = document.getElementById("preview-frame");
if (previewFrameEl) previewFrameEl.addEventListener("load", function () { scaleMiniPreview(); checkMiniPages(); });
window.addEventListener("resize", scaleMiniPreview);
// Spaltenbreite beobachten: neu skalieren, wenn sich die Layout-Breite ändert
// (Settle nach (Sprach-)Reload, Fonts) – nicht nur bei window.resize.
// WICHTIG: die STABILE Spalte (.preview-col) beobachten, nicht .preview-frame-wrap –
// deren Größe wird von der Skalierung beeinflusst (Rückkopplung -> Zittern).
// Zusätzlich per rAF drosseln, damit kein ResizeObserver-Loop entsteht.
const previewColEl = previewFrameEl && previewFrameEl.closest(".preview-col");
if (previewColEl && window.ResizeObserver) {
  let roPending = false;
  new ResizeObserver(() => {
    if (roPending) return;
    roPending = true;
    requestAnimationFrame(() => { roPending = false; scaleMiniPreview(); });
  }).observe(previewColEl);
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
updatePeriodHint();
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
// Bankkonten aus dem Stammdaten-Formular sammeln – Hauptkonto (flache Felder) zuerst,
// dann die weiteren Blöcke. Identifiziert wird ein Konto über seinen Schlüssel (IBAN
// bzw. Kontonummer bei International); angezeigt als "Bank · …1234".
function collectAccounts() {
  const accts = [];
  const sf = document.getElementById("settings-form");
  if (!sf) return accts;
  const val = (sel, box) => { const el = (box || sf).querySelector(sel); return el ? el.value.trim() : ""; };
  const push = (box, k, i, a, b) => {
    const kind = val('[name="' + k + '"]', box) || "iban";
    const key = kind === "intl" ? val('[name="' + a + '"]', box) : val('[name="' + i + '"]', box);
    if (key) accts.push({ key: key, bank: val('[name="' + b + '"]', box) });
  };
  push(sf, "bank_kind", "iban", "account_number", "bank_name");
  sf.querySelectorAll(".extra-account").forEach((box) => {
    push(box, "acct_kind", "acct_iban", "acct_account_number", "acct_bank_name");
  });
  return accts;
}

// Logo (Briefkopf): als data-URI in den Stammdaten speichern; erscheint oben rechts
// im PDF/in der Vorschau. setLogo() speichert direkt und frischt die Vorschau auf.
function setLogo(data) {
  const hid = document.getElementById("logo-data");
  const img = document.getElementById("logo-preview");
  const rm = document.getElementById("logo-remove");
  if (hid) hid.value = data || "";
  if (img) {
    if (data) { img.src = data; img.hidden = false; }
    else { img.removeAttribute("src"); img.hidden = true; }
  }
  if (rm) rm.hidden = !data;
  autosaveSeller(); // sofort speichern + Vorschau auffrischen (Logo steckt im PDF)
}
document.addEventListener("change", (e) => {
  if (e.target.id !== "logo-file") return;
  const file = e.target.files && e.target.files[0];
  if (!file) return;
  if (!/^image\//.test(file.type)) { flashError(window.MSG_LOGO_TYPE); e.target.value = ""; return; }
  if (file.size > 512 * 1024) { flashError(window.MSG_LOGO_SIZE); e.target.value = ""; return; }
  const reader = new FileReader();
  reader.onload = () => setLogo(String(reader.result || ""));
  reader.onerror = () => flashError();
  reader.readAsDataURL(file);
});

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

// Anzeigetext eines Kontos: "Bank · …1234" (bzw. nur "…1234" ohne Bankname).
function acctDisplay(a) {
  const tail = "…" + a.key.replace(/\s+/g, "").slice(-4);
  return a.bank ? a.bank + " · " + tail : tail;
}

// Konto-Auswähler (neben der Währung) live aus den eingetragenen Konten aufbauen.
// Erscheint nur ab 2 Konten. Der option-value ist die IBAN (stabiler Schlüssel):
// die Auswahl übersteht damit Umsortierungen/Entfernen anderer Konten.
function syncBankSelector() {
  const wrap = document.getElementById("bank-select-wrap");
  const sel = document.getElementById("bank-account-select");
  if (!wrap || !sel) return;
  const accts = collectAccounts();
  if (accts.length < 2) { wrap.hidden = true; sel.innerHTML = ""; return; }
  const prev = sel.value;
  sel.innerHTML = "";
  accts.forEach((a) => {
    const o = document.createElement("option");
    o.value = a.key;
    o.textContent = acctDisplay(a);
    sel.appendChild(o);
  });
  if (prev && accts.some((a) => a.key === prev)) sel.value = prev;
  syncUnitDisplay(sel); // sichtbares Label des Custom-Triggers nachziehen
  wrap.hidden = false;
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

function loadDepsAsync() {
  const slot = document.getElementById("deps-card");
  if (!slot || !window.SETTINGS_DEPINFO_URL) return;
  fetch(window.SETTINGS_DEPINFO_URL)
    .then((r) => r.text())
    .then((html) => { slot.innerHTML = html; })
    .catch(() => {});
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
      lastPreviewUrl = null;
      showNoPreview(window.MSG_LIVE_PREVIEW);
    }
  } finally {
    selects.forEach(select => { select.disabled = false; });
    form.ariaBusy = "false";
  }
}

async function saveDataDirectory(form) {
  try {
    const response = await fetch(form.action, {
      method: "POST", body: new FormData(form), headers: {"X-Requested-With": "fetch"},
    });
    const data = await response.json();
    if (!response.ok || !data.ok) { flashError(data.message); return; }
    window.ISSUER_SCOPE = data.issuer_scope;
    flashOk(data.message);
    await loadSettingsPanel();
  } catch (error) {
    flashError();
  }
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
          lastPreviewUrl = null;
          showNoPreview(window.MSG_LIVE_PREVIEW);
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
        .then((r) => { if (!r.ok) throw new Error("delete failed"); return loadSettingsPanel(); })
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
    // CSV einer Einzelrechnung (Desktop): Server schreibt sie + zeigt sie im Finder.
    const csvBtn = e.target.closest(".csv-export-btn");
    if (csvBtn) {
      e.preventDefault();
      fetch(csvBtn.dataset.url, {headers: {"X-Requested-With": "fetch"}})
        .then(async response => {
          const data = await response.json();
          if (!response.ok || !data.ok) flashError(data.message);
        }).catch(() => flashError());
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

// Export errors are attached after every draft/extra-field restoration has run.
// Use visible, persistent hints instead of native validity state that can become
// stale when a related field (e.g. the other end of a period) is edited.
function clearInvoiceInputError(input) {
  const ids = (input.getAttribute("aria-describedby") || "").split(/\s+/);
  const retained = ids.filter(id => id && !id.startsWith("invoice-input-error-"));
  ids.filter(id => id.startsWith("invoice-input-error-")).forEach(id => document.getElementById(id)?.remove());
  if (retained.length) input.setAttribute("aria-describedby", retained.join(" "));
  else input.removeAttribute("aria-describedby");
  input.removeAttribute("aria-invalid");
  input.closest("label")?.classList.remove("export-field-error");
}
function clearInvoiceInputErrors(scope) {
  scope.querySelectorAll('[aria-invalid="true"]').forEach(clearInvoiceInputError);
}
function showInvoiceInputErrors(errors) {
  let first = null;
  errors.forEach((error, index) => {
    const input = document.querySelectorAll(`[name="${error.field}"]`)[error.index || 0];
    const label = input && input.closest("label");
    if (!input || !label) return;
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
    hint.id = "invoice-input-error-" + index;
    hint.className = "input-error-message";
    hint.textContent = error.message;
    const positionHead = input.closest(".position")?.querySelector(".position-head");
    if (positionHead) positionHead.insertAdjacentElement("afterend", hint);
    else label.appendChild(hint);
    label.classList.add("export-field-error");
    input.setAttribute("aria-invalid", "true");
    const describedBy = input.getAttribute("aria-describedby");
    input.setAttribute("aria-describedby", [describedBy, hint.id].filter(Boolean).join(" "));
    input.addEventListener("input", () => clearInvoiceInputError(input), {once: true});
    if (!first) first = input;
  });
  if (first) {
    first.focus({preventScroll: true});
    first.scrollIntoView({block: "center"});
  }
}
showInvoiceInputErrors(window.FORM_ERRORS || []);
