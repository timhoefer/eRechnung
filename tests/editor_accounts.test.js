const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function setup(primary, ...extras) {
  function box(fields, prefix) {
    return {querySelector(selector) {
      const name = selector.match(/name="([^"]+)"/)[1];
      if (name.startsWith(prefix)) return {value: fields[name.slice(prefix.length)] || ""};
      return null;
    }};
  }
  const rows = extras.map(fields => box(fields, "acct_"));
  const form = Object.assign(box(primary, ""), {querySelectorAll: () => rows});
  const select = {
    options: [], selectedIndex: -1, name: "bank_account",
    dataset: {none: "None", choose: "Choose again"},
    get value() { return this.options[this.selectedIndex]?.value || ""; },
    set innerHTML(value) { assert.equal(value, ""); this.options = []; this.selectedIndex = -1; },
    appendChild(option) { this.options.push(option); if (this.selectedIndex < 0) this.selectedIndex = 0; },
    prepend(option) { this.options.unshift(option); },
    add(option) { this.appendChild(option); },
  };
  const wrap = {};
  const elements = {"bank-select-wrap": wrap, "bank-account-select": select, "settings-form": form};
  const context = {
    window: {},
    InvoiceCalc: require("../static/calc.js"),
    document: {getElementById: id => elements[id], createElement: () => ({dataset: {}})},
    Option: class { constructor(text, value) { this.textContent = text; this.value = value; } },
  };
  // Older WebKit has no String.at. Exercise startup with its string API.
  vm.createContext(context);
  vm.runInContext("delete String.prototype.at", context);
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../static/editor_accounts.js"), "utf8"), context);
  const api = context.window.EditorAccounts.create(el => { el.label = el.options[el.selectedIndex]?.textContent; });
  api.sync();
  return {api, select, form, rows, wrap};
}

test("the versioned key normalizes payment codes while export observes original spelling and payee", () => {
  const primary = {iban: " de00 1111 ", bic: "abc def", bank_name: ' Béta "Bank" ', name: "Studio"};
  const {api, select, form} = setup(primary);
  const key = 'bank:v1:' + JSON.stringify(["iban", "DE001111", "", "ABCDEF", 'Béta "Bank"', ""]);
  assert.equal(select.value, key);
  const before = api.snapshot(select, form);
  assert.deepEqual([...before[2]], ["de00 1111", "", "abc def"]);
  assert.equal(before[3], "Studio");
  primary.iban = "DE001111";
  primary.name = "Studio II";
  api.sync();
  assert.equal(select.value, key);
  const after = api.snapshot(select, form);
  assert.equal(after[2][0], "DE001111");
  assert.equal(after[3], "Studio II");
});

test("routing is part of the key and an ambiguous legacy number never becomes an index", () => {
  const {api, select} = setup(
    {bank_kind: "intl", account_number: "1", routing: " aa 01 ", swift: "abc"},
    {kind: "intl", account_number: "1", routing: "bb 02", swift: "abc"},
  );
  const target = 'bank:v1:["intl","1","BB02","ABC","",""]';
  assert.equal(select.options[1].value, target);
  assert.match(select.options[1].textContent, /BB02/);
  api.restore(select, "1");
  assert.equal(select.value, "bank:v1:unresolved");
  api.restore(select, "1");
  assert.equal(select.options.length, 3);
  assert.equal(select.label, "Choose again");
  api.restore(select, target);
  assert.equal(select.value, target);
});

test("temporarily identical rows do not move the selection to the first bank", () => {
  const second = {iban: "DE2222"};
  const {api, select} = setup({iban: "DE1111"}, second);
  select.selectedIndex = 1;
  second.iban = "DE1111";
  api.sync();
  assert.equal(select.selectedIndex, 1);
  second.iban = "DE3333";
  api.sync();
  assert.equal(select.selectedIndex, 1);
  assert.equal(select.label, "…3333");
  assert.equal(select.value, 'bank:v1:["iban","DE3333","","","",""]');
});

test("removing the selected row cannot move a payment to its neighbour or a later replacement", () => {
  const {api, rows, select, wrap} = setup({}, {iban: "DE1111"}, {iban: "DE2222"});
  select.selectedIndex = 1;
  rows.pop();
  api.sync();
  assert.equal(select.value, "bank:v1:unresolved");
  assert.equal(wrap.hidden, false);
  rows.pop();
  api.sync();
  assert.equal(select.value, "bank:v1:unresolved");
  assert.deepEqual(select.options.map(o => o.textContent), ["Choose again", "None"]);
});

test("account suffixes expand only as much as necessary within the matching group", () => {
  const {select} = setup({iban: "DE09012345"}, {iban: "DE08012345"}, {iban: "DE12345"}, {iban: "DE9999"});
  assert.deepEqual(select.options.map(o => o.textContent), ["…9012345", "…8012345", "…E12345", "…9999"]);
});

test("the re-selection prompt never counts as a legacy account index", () => {
  const {api, select} = setup({iban: "DE1111"}, {iban: "DE2222"});
  api.restore(select, "0001");
  assert.equal(select.value, "bank:v1:unresolved");
  api.restore(select, " 1 ");
  assert.equal(select.label, "…2222");
  api.restore(select, "de 11 11");
  assert.equal(select.label, "…1111");
});

test("the re-selection prompt never matches a proprietary account number", () => {
  const {api, select} = setup({bank_kind: "intl", account_number: "BANK:V1:UNRESOLVED"});
  api.restore(select, "bank:v1:unresolved");
  assert.equal(select.value, "bank:v1:unresolved");
});

test("an explicit no-account choice survives sync and requires review when a bank is added", () => {
  const primary = {};
  const {api, select, wrap} = setup(primary);
  api.restore(select, "bank:v1:removed");
  select.selectedIndex = 1;
  api.sync();
  api.sync();
  assert.equal(select.options[select.selectedIndex].value, "");
  assert.equal(select.label, "None");
  assert.equal(wrap.hidden, false);
  primary.iban = "DE1234";
  api.sync();
  assert.equal(select.value, "bank:v1:unresolved");
  assert.equal(wrap.hidden, false);
  assert.ok(!select.options.some(option => option.value === ""));
});

test("a fresh form with no choice yet still defaults to the first bank added", () => {
  const primary = {};
  const {api, select} = setup(primary);
  api.sync();
  assert.equal(select.selectedIndex, -1);
  primary.iban = "DE1234";
  api.sync();
  assert.equal(select.label, "…1234");
});

test("legacy keys use Python whitespace and never clean a BOM as a pasted IBAN", () => {
  const {api, select} = setup({iban: "DE1111"}, {iban: " \ufeffDE 2222 "});
  const second = select.options[1].value;
  assert.equal(second, 'bank:v1:["iban","DE2222","","","",""]');
  for (const key of ["\ufeff1", "\ufeff", "1\ufeff", "DE\ufeff2222", "\ufeff" + second, "00001"]) {
    api.restore(select, key);
    assert.equal(select.value, "bank:v1:unresolved", key);
  }
  for (const key of ["\u001c1\u0085", "de\u00852222", second]) {
    api.restore(select, key);
    assert.equal(select.value, second, key);
  }
});

test("BOMs alone never create a payment option or change a valid proprietary ID", () => {
  const {api, select, form} = setup({bank_kind: "intl", account_number: "\ufeff \ufeff"},
    {kind: "intl", account_number: "ACb 123"}, {kind: "intl", account_number: "\ufeff"});
  const key = 'bank:v1:["intl","ACB123","","","",""]';
  assert.equal(select.options.length, 1);
  api.restore(select, key);
  assert.equal(select.value, key);
  assert.equal(api.snapshot(select, form)[2][0], "ACb 123");
});

test("colliding account keys require review and snapshots follow the actual row", () => {
  const {api, select, form, rows} = setup({iban: "DE1111"},
    {kind: "intl", account_number: "ACb123"}, {kind: "intl", account_number: "ACB123"});
  const second = select.options[2].value;
  assert.equal(select.options[1].value, second);
  api.restore(select, second);
  assert.equal(select.value, "bank:v1:unresolved");
  select.selectedIndex = 3;
  assert.equal(api.snapshot(select, form)[2][0], "ACB123");
  rows.pop();
  api.sync();
  assert.equal(select.value, "bank:v1:unresolved");
});

test("collapsed space in bank and holder labels still reveals distinct suffixes", () => {
  const {select} = setup({iban: "DE02051", bank_name: "Test  Bank", account_name: "Test Co"},
    {iban: "DE32051", bank_name: "Test Bank", account_name: "Test  Co"});
  assert.deepEqual(select.options.map(o => o.textContent),
    ["Test Bank · …02051 · Test Co", "Test Bank · …32051 · Test Co"]);
});
