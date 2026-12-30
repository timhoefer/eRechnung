const test = require("node:test");
const assert = require("node:assert/strict");
const items = require("../static/invoice_items.js");

test("quantity restoration preserves digits, empty inputs and invalid text for correction", () => {
  for (const [value, expected] of [
    ["+2", "2"], ["2.", "2"], ["2,e+2", "2e+2"], ["1.234,56", "1234.56"],
    ["+1.000000000000000001", "1.000000000000000001"], ["0", "0"], ["", ""],
    ["\u0085", ""], ["\u001c+2\u0085", "2"], ["\ufeff2", "\ufeff2"],
    [0, "0"], ["1,5", "1.5"], ["1,,5", "1,,5"], ["-1,5", "-1.5"],
  ]) assert.equal(items.quantityInputValue(value), expected);
});

test("archive defaults never fill missing draft values or overwrite explicit empty inputs", () => {
  const [archived, cleared] = items.fromArchive([
    {description: "Old"}, {description: "Edited", quantity: "", unit: "", unit_price: ""},
  ], {keepPeriods: false}).rows;
  const [draft] = items.fromDraft({description: ["Edited"]}).rows;
  const base = row => [row.quantity, row.unit, row.unit_price];
  assert.deepEqual(base(archived), ["1", "HUR", "0"]);
  assert.deepEqual(base(cleared), ["", "", ""]);
  assert.deepEqual(base(draft), ["", "", ""]);
});

test("a missing middle cell stays in place, including the unresolved discount markers", () => {
  for (const [name, missing] of [
    ["quantity", ""], ["unit", ""], ["unit_price", ""], ["item_discount", "?"], ["item_discount_type", "invalid"],
  ]) {
    const column = items.repairColumn(name, [{value: "A"}, {value: "omitted", omitted: true}, {value: "B"}]);
    assert.deepEqual(column.values, ["A", missing, "B"]);
    assert.equal(column.needsReview, false);
  }
});

test("only missing or previously populated text and dates need a manual check", () => {
  for (const field of ["description", "item_discount_reason", "item_start", "item_end"]) {
    assert.equal(items.repairColumn(field, [null]).needsReview, true);
    assert.equal(items.repairColumn(field, [{value: " ", omitted: true}]).needsReview, false);
    const lost = items.repairColumn(field, [{value: "entered", omitted: true}, {value: ""}]);
    assert.deepEqual(lost, {values: ["", ""], needsReview: true});
  }
});

test("draft length includes optional details beyond the last description", () => {
  const data = {description: ["Design"], item_discount_reason: ["", "Bundle"]};
  const draft = items.fromDraft(data);
  assert.equal(draft.needsReview, true);
  assert.equal(draft.rows.length, 2);
  assert.equal(draft.rows[1].item_discount_reason, "Bundle");
  assert.equal(draft.rows[1].description, "");
  assert.deepEqual(data.description, ["Design"]);
});

test("older optional columns may stop after the last used line", () => {
  const data = {
    description: ["Design", ""], quantity: ["2", "1"], unit: ["DAY", "HUR"], unit_price: ["100", "0"],
    item_discount: ["20"], item_discount_type: ["abs"],
  };
  assert.equal(items.fromDraft(data).needsReview, false);
  assert.equal(items.fromDraft({...data, _review_items: ["1"]}).needsReview, true);
});

test("pasted prices use the same whitespace rules for blank checks and calculations", () => {
  const row = {description: "Editing", quantity: "2", unit: "HUR", item_discount: "0"};
  const preview = unit_price => items.forPreview({...row, unit_price}, true);
  for (const price of ["\u0085", "\ufeff0", "0\ufeff", "1\u00852"]) {
    assert.equal(preview(price).provisional, true, JSON.stringify(price));
  }
  assert.equal(preview("\u00850").provisional, false);
  assert.equal(preview("12\u0085").item.qty, "2");
});

test("preview distinguishes zero values, unused rows and unresolved amounts", () => {
  const row = {description: "Design", quantity: "1", unit: "HUR", unit_price: "0", item_discount: "0", item_discount_type: "pct"};
  const preview = (overrides, modeReady = true) => {
    const {item, provisional} = items.forPreview({...row, ...overrides}, modeReady);
    return [item.qty, provisional];
  };
  assert.deepEqual(preview({}), ["1", false]);
  assert.deepEqual(preview({quantity: "0"}), ["0", false]);
  assert.deepEqual(preview({description: " "}), ["", false]);
  assert.deepEqual(preview({description: "", unit_price: " "}), ["", false]);
  assert.deepEqual(preview({description: "", unit_price: "10"}), ["", true]);
  assert.deepEqual(preview({description: "", unit_price: "12 EUR"}), ["", true]);
  for (const unit_price of ["", " ", "12 EUR", "1.2.3", "-5", "NaN", "1e309", "1e-13", "1000000000000.00001"]) {
    assert.deepEqual(preview({unit_price}), ["", true], unit_price);
  }
  for (const unit_price of ["0,00", "1.234,56", "0.0049999999999999999", "1e-12", "1e12"]) {
    assert.deepEqual(preview({unit_price}), ["1", false], unit_price);
    assert.equal(items.forPreview({...row, unit_price}, true).item.price, unit_price);
  }
  assert.deepEqual(preview({unit: ""}), ["", true]);
  assert.deepEqual(preview({item_discount: "?"}), ["", true]);
  for (const value of ["-5", "1e13", "1e-13", "invalid"]) {
    assert.equal(items.forPreview({...row, quantity: value}, true).provisional, true, value);
    assert.equal(items.forPreview({...row, item_discount: value}, true).provisional, true, value);
  }
  for (const value of ["0", "1e-12", "1e12", "1,5"]) {
    assert.equal(items.forPreview({...row, quantity: value, item_discount: value}, true).provisional, false, value);
  }
  assert.deepEqual(preview({item_discount: "20", item_discount_type: "invalid"}, false), ["", true]);
});
