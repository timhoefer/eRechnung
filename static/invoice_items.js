/* Line item data shared by the editor's draft, archive and preview paths.
   The editor owns the controls; calc.js owns number parsing and arithmetic. */
(function (root) {
  "use strict";
  const node = typeof module !== "undefined" && module.exports;
  const calc = node ? require("./calc.js") : root.InvoiceCalc;

  // Customer templates only store these four values. An archived invoice can
  // also carry line periods and discounts. Defaults apply to archives only.
  const base = {description: "", quantity: "1", unit: "HUR", unit_price: "0"};
  const defaults = {
    ...base, item_start: "", item_end: "",
    item_discount: "0", item_discount_type: "pct", item_discount_reason: "",
  };
  const customerFields = Object.freeze(Object.keys(base));
  const fields = Object.freeze(Object.keys(defaults));
  // These fields can legally be empty on submission, so a lost value may
  // pass validation even when it removes a free line or a service period.
  const reviewIfLost = new Set(["description", "item_start", "item_end", "item_discount_reason"]);

  // Match Python str.strip() plus a pasted BOM, including mixtures of both.
  function hasDescription(value) {
    return /[^\p{White_Space}\u001c-\u001f\ufeff]/u.test(value ?? "");
  }

  // Keep the canonical spelling used by older drafts. Preserve all digits,
  // deliberately cleared quantities and invalid text that still needs fixing.
  function quantityInputValue(value) {
    const text = calc.trimNumericInput(value);
    if (!text) return "";
    return calc.numericText(text)?.replace(/^\+/, "").replace(/\.(?=[eE]|$)/, "") ?? text;
  }

  function discountMode(value, fallback = "pct") {
    if (value == null || value === "") return fallback;
    return value === "abs" || value === "pct" ? value : "invalid";
  }

  // An empty discount means zero. A missing amount or mode must instead stay
  // unresolved until corrected, even after another language switch.
  function missingValue(name) {
    if (name === "item_discount") return "?";
    if (name === "item_discount_type") return "invalid";
    return "";
  }

  // Only short FormData columns need rebuilding. Each cell represents one
  // original row, including disabled fields and absent controls (null).
  function repairColumn(name, cells) {
    let needsReview = false;
    const values = cells.map(cell => {
      if (cell && !cell.omitted) return cell.value;
      if (reviewIfLost.has(name) && (!cell || (name === "description" ? hasDescription(cell.value) : cell.value.trim()))) {
        needsReview = true;
      }
      return missingValue(name);
    });
    return {values, needsReview};
  }

  function editorRow(read, isRevision) {
    const row = {};
    for (const name of fields) row[name] = read(name);
    // Archive receipts include the exact quantity spelling. Preserve it in
    // revisions, including after a language switch or a rejected submission.
    if (!isRevision) row.quantity = quantityInputValue(row.quantity);
    row.item_discount_type = discountMode(row.item_discount_type);
    return row;
  }

  function fromDraft(data, {isRevision = false} = {}) {
    const columns = {};
    for (const name of fields) columns[name] = Array.isArray(data[name]) ? data[name] : [];
    const count = Math.max(...fields.map(name => columns[name].length));
    const used = columns.description.reduce((end, value, i) => hasDescription(value) ? i + 1 : end, 0);
    // Older clients could omit optional columns, or stop at the last used
    // line. A partial column has no reliable index for the missing cell.
    const ambiguous = fields.some(name => {
      const size = columns[name].length;
      return size > 0 && size < (customerFields.includes(name) ? count : used);
    });
    const rows = Array.from({length: count}, (_, i) => editorRow(name => {
      const column = columns[name];
      return column[i] ?? (column.length && i < used ? missingValue(name) : "");
    }, isRevision));
    return {rows, needsReview: !!data._review_items || ambiguous};
  }

  function fromArchive(items, {keepPeriods, isRevision = false}) {
    const rows = items.map(item => editorRow(name => {
      if (!keepPeriods && (name === "item_start" || name === "item_end")) return "";
      return item[name] ?? defaults[name];
    }, isRevision));
    return {rows, needsReview: false};
  }

  function forPreview(row, modeReady) {
    // Keep an unreadable row's place so later line sums remain aligned.
    if (!row) return {item: {qty: "", price: ""}, provisional: true};
    const description = hasDescription(row.description);
    const qty = calc.trimNumericInput(row.quantity);
    const parsedQty = calc.parseNumber(qty);
    const parsedDiscount = calc.parseNumber(row.item_discount);
    const price = calc.trimNumericInput(row.unit_price);
    const parsedPrice = calc.parseNumber(price);
    const priceReady = price !== "" && parsedPrice !== null && parsedPrice >= 0;
    const discountReady = modeReady && parsedDiscount !== null;
    const complete = description && qty && priceReady && row.unit.trim() && discountReady;
    // An untouched blank line is optional. A genuine zero is a complete value.
    // The preview clamps negative values and substitutes zero while typing.
    // Never present that fallback as the final amount.
    const provisional = parsedQty === null || parsedQty < 0 || parsedDiscount < 0 ||
      (!complete && !!(description || !discountReady || parsedQty !== 1 || parsedPrice !== 0));
    return {
      item: {qty: complete ? qty : "", price, discVal: row.item_discount, discType: row.item_discount_type},
      provisional,
    };
  }

  const api = {fields, customerFields, repairColumn, fromDraft, fromArchive, forPreview, quantityInputValue,
    discountMode, hasDescription};
  if (node) module.exports = api;
  else root.InvoiceItems = api;
})(typeof self !== "undefined" ? self : this);
