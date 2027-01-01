const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const {loadApp} = require("./editor_fixture.js");

function bankSelect(values) {
  const label = { textContent: "" };
  return {
    options: values.map((value) => ({ value, text: value })),
    dataset: { choose: "Please choose", none: "No bank account" },
    add(option) { this.options.push(option); },
    prepend(option) { this.options.unshift(option); },
    selectedIndex: 0,
    get value() { return this.options[this.selectedIndex]?.value || ""; },
    set value(value) { this.selectedIndex = this.options.findIndex((o) => o.value === value); },
    parentElement: { querySelector: () => label },
    closest: () => null,
    label,
  };
}

function orderReferenceForm() {
  const app = loadApp();
  let focused = null;
  const control = (id, hidden = false) => ({
    value: "", hidden, listeners: {}, attributes: {},
    setAttribute(name, value) { this.attributes[name] = value; },
    addEventListener(event, callback) { this.listeners[event] = callback; },
    focus() { focused = id; },
  });
  const input = control("input");
  const add = control("add");
  const row = control("row", true);
  const del = control("delete");
  const form = {
    querySelectorAll: () => [],
    querySelector: selector => selector === '[name="order_reference"]' ? input : null,
  };
  const elements = {"order-reference": input, "add-order-reference": add,
    "order-reference-row": row, "del-order-reference": del, "invoice-form": form};
  app.document.getElementById = id => elements[id] || null;
  return {app, form, input, add, row, del, focus: () => focused};
}

test("purchase order add/remove focuses controls and clears the exported value", () => {
  const {app, input, add, row, del, focus} = orderReferenceForm();
  let previews = 0;
  app.schedulePreview = () => { previews++; };
  app.initOrderReference();
  add.listeners.click();
  assert.equal(row.hidden, false);
  assert.equal(add.hidden, true);
  assert.equal(add.attributes["aria-expanded"], "true");
  assert.equal(focus(), "input");
  input.value = "PO-123";
  del.listeners.click();
  assert.equal(input.value, "");
  assert.equal(row.hidden, true);
  assert.equal(add.hidden, false);
  assert.equal(add.attributes["aria-expanded"], "false");
  assert.equal(focus(), "add");
  assert.equal(previews, 1);
  add.listeners.click();
  assert.equal(input.value, "");
});

for (const journey of ["template", "correction", "cancellation", "revision", "language/conflict restore"]) {
  test(`saved purchase order is restored and expanded for ${journey}`, () => {
    const {app, form, input, add, row} = orderReferenceForm();
    if (["correction", "cancellation"].includes(journey)) app.window.CORRECTION_SOURCE = "original.pdf";
    if (journey === "revision") app.window.REVISION_TICKET = "signed-ticket";
    const value = "PO-2026/017 & A";
    if (journey === "language/conflict restore") {
      app.restoreForm(form, {order_reference: [value]});
    } else {
      app.window.DRAFT = {invoice: {order_reference: value}};
      app.restoreForm(form);
    }
    assert.equal(input.value, value);
    assert.equal(row.hidden, false);
    assert.equal(add.hidden, true);
    assert.equal(add.attributes["aria-expanded"], "true");
  });
}

for (const value of [undefined, null, ""]) {
  test(`an old invoice with order ${String(value)} does not inherit a buyer reference`, () => {
    const {app, form, input, row, add} = orderReferenceForm();
    app.window.DRAFT = {invoice: {order_reference: value}, buyer: {reference: "OLD-PO-OR-ROUTING"}};
    app.restoreForm(form);
    assert.equal(input.value, "");
    assert.equal(row.hidden, true);
    assert.equal(add.hidden, false);
  });
}

test("selecting a saved customer leaves the invoice's purchase order unchanged", () => {
  const {app, input} = orderReferenceForm();
  input.value = "INVOICE-ORDER";
  app.window.CUSTOMERS = [{name: "Example", reference: "ROUTING", order_reference: "IGNORED"}];
  app.updateCustomerActions = () => {};
  app.fillCustomer(0);
  assert.equal(input.value, "INVOICE-ORDER");
});

test("restoring a removed purchase order closes the prefilled original's field", () => {
  const {app, form, input, row, add} = orderReferenceForm();
  input.value = "ORIGINAL-ORDER";
  app.setOrderReferenceVisible(true);
  app.restoreForm(form, {order_reference: [""]});
  assert.equal(input.value, "");
  assert.equal(row.hidden, true);
  assert.equal(add.hidden, false);
});

for (const [name, stored, accounts, expected] of [
  ["international account number", "1234567890", ["DE123", "1234567890"], "1234567890"],
  ["account number before legacy index", "1", ["1", "DE123"], "1"],
  ["leading zeros in account number", "001234", ["DE123", "001234"], "001234"],
  ["IBAN after reordering", "DE456", ["DE456", "DE123"], "DE456"],
  ["legacy string index", "1", ["DE123", "DE456"], "DE456"],
  ["legacy numeric index", 1, ["DE123", "DE456"], "DE456"],
  ["empty choice without a bank account", "", [], ""],
  ["empty choice after a bank was added", "", ["DE123"], "bank:v1:unresolved"],
  ["legacy default without a bank account", "0", [], ""],
  ["removed account needs a choice", "DE999", ["DE123", "DE456"], "bank:v1:unresolved"],
  ["missing number with leading zeros is not an index", "0001", ["DE123", "DE456"], "bank:v1:unresolved"],
]) {
  test(`archive restores bank selection: ${name}`, () => {
    const app = loadApp();
    const select = bankSelect(accounts);
    const form = { querySelector: (s) => s === '[name="bank_account"]' ? select : null };
    const wrap = {hidden: true};
    app.Option = class {
      constructor(text, value) { this.text = text; this.value = value; }
    };
    app.document.createElement = () => ({ get text() { return this.textContent; } });
    app.document.getElementById = (id) => ({ "invoice-form": form, "bank-select-wrap": wrap })[id];
    app.window.DRAFT = { invoice: { bank_account: stored } };
    app.restoreForm(form);
    assert.equal(select.value, expected);
    if (expected === "bank:v1:unresolved") {
      assert.equal(select.label.textContent, "Please choose");
      assert.equal(wrap.hidden, false);
    } else assert.equal(select.label.textContent, stored === "" ? "No bank account" : expected);
  });
}

test("language restore preserves every line's discount reason, including blank reasons", () => {
  const app = loadApp();
  const fields = {
    description: ["", "", ""].map((value) => ({ value })),
    item_discount_reason: ["", "", ""].map((value) => ({ value })),
  };
  const form = {
    querySelectorAll(selector) {
      if (selector === "#items .item") return fields.description;
      return fields[selector.match(/name="([^"]+)"/)[1]] || [];
    },
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; },
  };
  app.restoreForm(form, {
    description: ["Beratung", "Design", "Support"],
    item_discount_reason: ["Treuerabatt", "", "Aktionsrabatt"],
  });
  assert.deepEqual(fields.item_discount_reason.map((el) => el.value),
    ["Treuerabatt", "", "Aktionsrabatt"]);
});

test("language drafts are scoped to both the data directory and issuer", () => {
  const app = loadApp();
  app.window.ISSUER_SCOPE = "folder-a";
  app.window.ISSUER_ID = "default";
  const first = app.window.EditorDrafts.key();
  app.window.ISSUER_ID = "company";
  assert.notEqual(app.window.EditorDrafts.key(), first);
  app.window.ISSUER_ID = "default";
  app.window.ISSUER_SCOPE = "folder-b";
  assert.notEqual(app.window.EditorDrafts.key(), first);
});

test("a restored secondary draft never inherits the current archive's scope", () => {
  const app = loadApp();
  const output = {value: "replacement"};
  const form = {
    querySelectorAll: () => [],
    querySelector: selector => selector === '[name="output_scope"]' ? output : null,
  };
  app.restoreForm(form, {output_scope: ["original"]});
  assert.equal(output.value, "original");
  app.restoreForm(form, {});
  assert.equal(output.value, "");
});

test("correction drafts cannot inherit a normal invoice or another original's draft", () => {
  const app = loadApp();
  const normal = app.window.EditorDrafts.key();
  app.window.CORRECTION_SOURCE = "Rechnung_2026-001.pdf";
  const first = app.window.EditorDrafts.key();
  assert.notEqual(first, normal);
  app.window.CORRECTION_SOURCE = "Rechnung_2026-002.pdf";
  assert.notEqual(app.window.EditorDrafts.key(), first);
  app.window.CORRECTION_SOURCE = "Rechnung_2026-001.pdf";
  assert.equal(app.window.EditorDrafts.key(), first);
});

test("revision drafts are isolated by their signed editing session", () => {
  const app = loadApp();
  const ordinary = app.window.EditorDrafts.key();
  app.window.REVISION_TICKET = "first-ticket";
  const first = app.window.EditorDrafts.key();
  assert.notEqual(first, ordinary);
  app.window.REVISION_TICKET = "second-ticket";
  assert.notEqual(app.window.EditorDrafts.key(), first);
});

test("revision restoration cannot change its number, type, reference or permission", async () => {
  const app = loadApp();
  app.window.REVISION_TICKET = "signed-ticket";
  const fields = {number: {value: "2026-011"}, doc_type: {value: "380"}, ref_number: {value: ""},
    ref_date: {value: ""}, revision_ticket: {value: "signed-ticket"}, buyer_address_line: {value: "Old"}};
  const form = {querySelectorAll: () => [], querySelector: s => fields[s.match(/name="([^"]+)"/)[1]]};
  app.restoreForm(form, {number: ["2026-012"], doc_type: ["384"], ref_number: ["Other"],
    ref_date: ["2000-01-01"], revision_ticket: ["forged"], buyer_address_line: ["New"]});
  assert.deepEqual(Object.fromEntries(Object.entries(fields).map(([k, v]) => [k, v.value])), {
    number: "2026-011", doc_type: "380", ref_number: "", ref_date: "", revision_ticket: "signed-ticket", buyer_address_line: "New"});
  app.fetch = () => { throw new Error("must not save archived issuer details"); };
  assert.equal(await app.autosave.seller.save(), true);
});

for (const kind of ["381", "384"]) {
  test(`choosing an archived reference loads the complete ${kind} editor after master saves`, async () => {
    const app = loadApp();
    const destination = `/?issuer=example&correction_source=original.pdf&doc_type=${kind}`;
    app.document.getElementById = id => id === "doc_type" ? {value: kind} : null;
    app.clearTimeout = () => {};
    let finish, navigated;
    app.flushSellerSaves = () => new Promise(resolve => { finish = resolve; });
    app.window.location = {assign(url) { navigated = url; }};
    const loading = app.chooseRef({number: "2026-011", [kind]: destination});
    assert.equal(navigated, undefined);
    finish(true);
    await loading;
    assert.equal(navigated, destination);
  });
}

for (const choice of ["cancel", "load"]) {
  test(`reference loading ${choice} protects an existing invoice draft`, async () => {
    const app = loadApp();
    const dialog = {addEventListener(_, fn) { this.finish = fn; }, showModal() {}};
    app.document.getElementById = id => id === "doc_type" ? {value: "384"} : id === "reference-load-dialog" ? dialog : null;
    app.invoiceHasContent = () => true;
    app.clearTimeout = () => {};
    let saves = 0, navigations = 0;
    app.flushSellerSaves = async () => { saves++; return true; };
    app.window.location = {assign() { navigations++; }};
    const loading = app.loadReference({"384": "/?correction_source=original.pdf"});
    assert.equal(navigations, 0);
    dialog.returnValue = choice;
    dialog.finish();
    await loading;
    assert.equal(saves, choice === "load" ? 1 : 0);
    assert.equal(navigations, choice === "load" ? 1 : 0);
  });
}

test("reselecting a customer keeps compatible tax choices but updates mismatches", () => {
  const app = loadApp();
  const treatment = {options: ["de_19", "non_eu"].map(value => ({value}))};
  const country = {value: "US"};
  app.document.querySelector = selector => selector === "#tax_treatment" ? treatment : country;
  app.showNote = () => {};
  treatment.value = "non_eu_g";
  app.autoSelectTreatment(true);
  assert.equal(treatment.value, "non_eu_g");
  country.value = "DE";
  app.autoSelectTreatment(true);
  assert.equal(treatment.value, "de_19");
  treatment.value = "kleinunternehmer";
  app.autoSelectTreatment(true);
  assert.equal(treatment.value, "kleinunternehmer");
});

test("external references and already linked corrections do not reload the editor", async () => {
  const app = loadApp();
  app.document.getElementById = id => id === "doc_type" ? {value: "384"} : null;
  app.flushSellerSaves = () => { throw new Error("must stay in the current editor"); };
  await app.loadReference({number: "EXTERNAL-42"});
  app.window.CORRECTION_SOURCE = "original.pdf";
  await app.loadReference({"384": "/?correction_source=original.pdf"});
});

test("an export response supersedes and consumes the local draft even when there is an archive", () => {
  const app = loadApp();
  const drafts = app.window.EditorDrafts;
  app.window.DRAFT = {invoice: {note: "Original"}};
  const storage = new Map([[drafts.key(), JSON.stringify({note: ["Older edit"]})]]);
  app.sessionStorage = {getItem: key => storage.get(key), removeItem: key => storage.delete(key)};
  const submitted = {
    note: [""], description: ["First", "Second"], _customer_identity: [""],
    due_date: [""], _draft_due_date: ["2026-01-02"], _draft_ref_number: ["REF"],
    _draft_ref_date: ["2026-01-01"], _draft__auto_ref_number: ["REF"],
    _draft_buyer_name: ["Ignored"], _review_design: ["1"],
  };
  const draft = drafts.take(submitted);
  assert.equal(draft.fields.note, "");
  assert.equal(draft.fields.due_date, "");
  assert.equal(draft.fields.ref_number, "REF");
  assert.equal(draft.fields.ref_date, "2026-01-01");
  assert.equal(draft.fields._auto_ref_number, "REF");
  assert.equal(draft.fields.buyer_name, undefined);
  assert.equal(draft.customerIdentity, "");
  assert.equal(draft.review.designChanged, true);
  assert.equal(draft.items.rows[1].description, "Second");
  assert.equal(submitted.ref_number, undefined);
  assert.equal(storage.size, 0);
  assert.equal(drafts.take().fields.note, "Original");
});

test("returning a POST does not depend on working tab storage", () => {
  const app = loadApp();
  app.sessionStorage.getItem = () => { throw new Error("storage unavailable"); };
  app.window.DRAFT = {invoice: {note: "Original"}};
  const draft = app.window.EditorDrafts.take({note: ["Latest edit"], _draft_due_date: ["2026-01-02"]});
  assert.equal(draft.fields.note, "Latest edit");
  assert.equal(draft.fields.due_date, "2026-01-02");
});

test("unusable local drafts cannot replace an archive or its conflict prompts", () => {
  const app = loadApp();
  const drafts = app.window.EditorDrafts;
  app.window.ISSUER_ID = "current";
  app.window.ISSUER_SCOPE = "folder";
  app.window.DRAFT = {invoice: {note: "Original"}, items: [{description: "Archived"}]};
  for (const raw of ["{", "null", "[]", "{}", '{"note":"not a list"}', '{"note":[]}',
    '{"_review_design":["1"]}', '{"output_scope":["stale"]}',
    '{"issuer":["other"],"_review_design":["1"]}', '{"data_scope":["elsewhere"],"note":["Other"]}']) {
    const storage = new Map([[drafts.key(), raw]]);
    app.sessionStorage = {getItem: key => storage.get(key), removeItem: key => storage.delete(key)};
    const draft = drafts.take();
    assert.equal(draft.fields.note, "Original", raw);
    assert.equal(draft.items.rows[0].description, "Archived");
    assert.equal(draft.review, undefined);
    assert.equal(storage.size, 0);
  }
});

test("a rejected export keeps all edits when repeated issuer and scope values agree", () => {
  const app = loadApp();
  const drafts = app.window.EditorDrafts;
  app.window.ISSUER_ID = "current";
  app.window.ISSUER_SCOPE = "folder";
  app.window.DRAFT = {items: [{description: "Archived"}]};
  const fields = {
    issuer: ["current", "current"], data_scope: ["folder", "folder"],
    description: ["First", "Second"], unit_price: ["10", "invalid"],
  };
  const draft = drafts.take(fields);
  assert.equal(draft.items.rows.length, 2);
  assert.equal(draft.items.rows[1].unit_price, "invalid");
  for (const mismatch of [{issuer: []}, {issuer: ["current", "other"]}, {data_scope: ["folder", "other"]}]) {
    assert.equal(drafts.take({...fields, ...mismatch}).items.rows[0].description, "Archived");
  }
});

test("stored correction and revision edits must match the selected original", () => {
  const app = loadApp();
  const drafts = app.window.EditorDrafts;
  app.window.DRAFT = {invoice: {note: "Original"}};
  for (const [field, context] of [["correction_source", "CORRECTION_SOURCE"], ["revision_ticket", "REVISION_TICKET"]]) {
    app.window[context] = "current";
    const storage = new Map();
    app.sessionStorage = {getItem: key => storage.get(key), removeItem: key => storage.delete(key)};
    storage.set(drafts.key(), JSON.stringify({[field]: ["unrelated"], note: ["Other"]}));
    assert.equal(drafts.take().fields.note, "Original");
    storage.set(drafts.key(), JSON.stringify({[field]: ["current"], note: [""]}));
    assert.equal(drafts.take().fields.note, "");
    delete app.window[context];
  }
});

test("stored edits keep the original bank when the selector was omitted and respect explicit choices", () => {
  for (const context of ["CORRECTION_SOURCE", "REVISION_TICKET"]) {
    const app = loadApp();
    app.window[context] = "current";
    app.window.DRAFT = {invoice: {bank_account: "bank:v1:original"}};
    const drafts = app.window.EditorDrafts;
    const storage = new Map();
    app.sessionStorage = {getItem: key => storage.get(key), removeItem: key => storage.delete(key)};
    for (const [stored, expected] of [[undefined, "bank:v1:original"], ["0", "bank:v1:unresolved"],
      ["DE1234", "bank:v1:unresolved"], ["", ""], ["bank:v1:new", "bank:v1:new"]]) {
      const local = {note: ["Retained"]};
      if (stored !== undefined) local.bank_account = [stored];
      storage.set(drafts.key(), JSON.stringify(local));
      const draft = drafts.take();
      assert.equal(draft.fields.note, "Retained");
      assert.equal(draft.fields.bank_account, expected);
    }
  }
});

test("restoring an invoice from another issuer does not change any field", () => {
  const app = loadApp();
  app.window.ISSUER_ID = "company";
  const form = {querySelectorAll() { throw new Error("must not restore another issuer's fields"); }};
  app.restoreForm(form, {issuer: ["default"], buyer_name: ["Private client"]});
});

test("invoice restore never replaces the form's issuer identity", () => {
  const app = loadApp();
  app.window.ISSUER_ID = "company";
  const buyer = {value: ""};
  const form = {
    querySelectorAll: () => [],
    querySelector(selector) {
      assert.notEqual(selector, '[name="issuer"]');
      return selector === '[name="buyer_name"]' ? buyer : null;
    },
  };
  app.restoreForm(form, {issuer: ["company"], buyer_name: ["Company client"]});
  assert.equal(buyer.value, "Company client");
});

test("cancelling a profile switch keeps its issuer and invoice fields", async () => {
  const app = loadApp();
  app.window.ISSUER_ID = "default";
  const select = {value: "company"};
  const buyer = {value: "Existing customer"};
  const invoice = {querySelectorAll: () => [buyer]};
  app.document.getElementById = (id) => id === "issuer-select" ? select : id === "invoice-form" ? invoice : null;
  app.window.EditorDialogs.confirm = async () => false;
  app.autosave.seller.save = () => { throw new Error("cancelled switch must not save or navigate"); };
  await app.editorNavigation.switchIssuer({id: "issuer-switch-form", submit() { throw new Error("must stay on current form"); }});
  assert.equal(select.value, "default");
  assert.equal(buyer.value, "Existing customer");
});

test("profile navigation waits for saved master data and stops on save failure", async () => {
  const app = loadApp();
  app.clearTimeout = () => {};
  app.window.ISSUER_ID = "default";
  const select = {value: "company"};
  app.document.getElementById = (id) => id === "issuer-select" ? select : null;
  let finishSave;
  app.autosave.seller.save = () => new Promise((resolve) => { finishSave = resolve; });
  let navigated = false;
  const form = {id: "issuer-switch-form", submit() { navigated = select.value; }};
  const pending = app.editorNavigation.switchIssuer(form);
  assert.equal(navigated, false);
  assert.equal(select.value, "default");
  finishSave(false);
  await pending;
  assert.equal(navigated, false);
  select.value = "company";
  const retry = app.editorNavigation.switchIssuer(form);
  finishSave(true);
  await retry;
  assert.equal(navigated, "company");
  assert.equal(select.value, "default");
});

for (const outcome of ["success", "failure", "error"]) {
  test(`repeated profile switches keep the current issuer consistent on save ${outcome}`, async () => {
    const app = loadApp();
    app.clearTimeout = () => {};
    app.window.ISSUER_ID = "default";
    const select = {value: "company", disabled: false};
    app.document.getElementById = (id) => id === "issuer-select" ? select : null;
    let finishSave, failSave, saves = 0;
    app.autosave.seller.save = () => {
      saves++;
      return new Promise((resolve, reject) => { finishSave = resolve; failSave = reject; });
    };
    let submitted = null;
    const form = {id: "issuer-switch-form", submit() {
      // Disabled selects are omitted from the browser's native GET submission.
      assert.equal(select.disabled, false);
      submitted = select.value;
    }};
    const pending = app.editorNavigation.switchIssuer(form);
    select.value = "other-company";
    await app.editorNavigation.switchIssuer(form);
    assert.equal(select.value, "default");
    assert.equal(select.disabled, true);
    assert.equal(saves, 1);
    if (outcome === "error") {
      failSave(new Error("unexpected save error"));
      await assert.rejects(pending, /unexpected save error/);
    } else {
      finishSave(outcome === "success");
      await pending;
    }
    assert.equal(select.disabled, false);
    assert.equal(submitted, outcome === "success" ? "company" : null);
    assert.equal(select.value, "default");
  });
}

test("cancelling a pending profile confirmation restores the enabled current selector", async () => {
  const app = loadApp();
  app.window.ISSUER_ID = "default";
  const select = {value: "company", disabled: false};
  const invoice = {querySelectorAll: () => [{value: "Existing customer"}]};
  app.document.getElementById = (id) => id === "issuer-select" ? select : id === "invoice-form" ? invoice : null;
  let confirm;
  app.window.EditorDialogs.confirm = () => new Promise((resolve) => { confirm = resolve; });
  app.autosave.seller.save = () => { throw new Error("cancelled switch must not save"); };
  const form = {id: "issuer-switch-form", submit() { throw new Error("must stay on current form"); }};
  const pending = app.editorNavigation.switchIssuer(form);
  select.value = "other-company";
  await app.editorNavigation.switchIssuer(form);
  assert.equal(select.value, "default");
  assert.equal(select.disabled, true);
  confirm(false);
  await pending;
  assert.equal(select.value, "default");
  assert.equal(select.disabled, false);
});

test("adding the second issuer works while the profile selector is absent", async () => {
  const app = loadApp();
  app.clearTimeout = () => {};
  app.window.ISSUER_ID = "default";
  let finishSave;
  app.autosave.seller.save = () => new Promise((resolve) => { finishSave = resolve; });
  let submitted = false;
  const pending = app.editorNavigation.switchIssuer({id: "issuer-create-form", submit() { submitted = true; }});
  assert.equal(submitted, false);
  finishSave(true);
  await pending;
  assert.equal(submitted, true);
});

test("adding a profile also asks before discarding a filled invoice", async () => {
  const app = loadApp();
  const buyer = {value: "Existing customer"};
  app.document.getElementById = (id) => id === "invoice-form" ? {querySelectorAll: () => [buyer]} : null;
  app.window.EditorDialogs.confirm = async () => false;
  app.autosave.seller.save = () => { throw new Error("cancelled creation must not save or navigate"); };
  await app.editorNavigation.switchIssuer({id: "issuer-create-form", submit() { throw new Error("must not create a profile"); }});
  assert.equal(buyer.value, "Existing customer");
});

test("deleting an issuer drains pending saves and suppresses later autosaves", async () => {
  const app = loadApp();
  app.clearTimeout = () => {};
  app.FormData = class {};
  const button = {disabled: false};
  app.document.getElementById = (id) => id === "issuer-delete-confirm" ? button : null;
  let finishSave;
  app.delayedSave = new Promise((resolve) => { finishSave = resolve; });
  app.autosave.seller.pending = () => app.delayedSave;
  let requests = 0;
  app.fetch = async () => {
    requests++;
    return {ok: true, json: async () => ({ok: true, next_url: "/?issuer=other"})};
  };
  let destination;
  app.window.location = {assign(url) { destination = url; }};
  const deletion = app.deleteIssuer({action: "/issuers/delete"});
  assert.equal(requests, 0);
  assert.equal(button.disabled, true);
  assert.equal(await app.autosave.seller.save(), false);
  finishSave(true);
  assert.equal(await deletion, true);
  assert.equal(requests, 1);
  assert.equal(destination, "/?issuer=other");
  assert.equal(await app.autosave.seller.save(), false);
});

test("refused deletion keeps the page and resumes autosaving", async () => {
  const app = loadApp();
  app.clearTimeout = () => {};
  app.FormData = class {};
  const button = {disabled: false};
  let closed = false;
  const dialog = {close() { closed = true; }};
  app.document.getElementById = (id) => id === "issuer-delete-confirm" ? button : dialog;
  app.fetch = async () => ({ok: false, json: async () => ({ok: false, message: "Could not save"})});
  app.window.location = {assign() { throw new Error("must not leave the current invoice"); }};
  let message, resumed = false;
  app.window.EditorNotifications.error = (text) => { message = text; };
  app.autosave.seller.schedule = () => { resumed = true; };
  assert.equal(await app.deleteIssuer({action: "/issuers/delete"}), false);
  assert.equal(message, "Could not save");
  assert.equal(button.disabled, false);
  assert.equal(closed, true);
  assert.equal(resumed, true);
});

test("setting the default keeps the current invoice form and reports persistence", async () => {
  const app = loadApp();
  app.window.ISSUER_ID = "company";
  const submitted = {};
  app.FormData = class { append(key, value) { submitted[key] = value; } };
  const label = {textContent: "Set as default"};
  const check = {hidden: true, removeAttribute() { this.hidden = false; }};
  const button = {disabled: false, querySelector: (selector) => selector === ".issuer-default-label" ? label : check,
    dataset: {url: "/issuers/default?issuer=company", savedLabel: "Default issuer"}};
  let finish;
  app.fetch = (url) => {
    assert.equal(url, button.dataset.url);
    return new Promise((resolve) => { finish = resolve; });
  };
  app.window.location = {assign() { throw new Error("must not navigate or reset the invoice"); }};
  const saving = app.setDefaultIssuer(button);
  assert.equal(button.disabled, true);
  assert.deepEqual(submitted, {issuer: "company"});
  finish({ok: true, json: async () => ({ok: true})});
  assert.equal(await saving, true);
  assert.equal(label.textContent, "Default issuer");
  assert.equal(button.disabled, true);
});

test("failed default save restores the action without showing success", async () => {
  const app = loadApp();
  app.FormData = class { append() {} };
  app.fetch = async () => ({ok: false, json: async () => ({ok: false})});
  let error = false;
  app.window.EditorNotifications.error = () => { error = true; };
  const button = {disabled: false, textContent: "Set as default", dataset: {url: "/issuers/default", savedLabel: "Default issuer"}};
  assert.equal(await app.setDefaultIssuer(button), false);
  assert.equal(button.disabled, false);
  assert.equal(button.textContent, "Set as default");
  assert.equal(error, true);
});

test("archive reveal reports an interrupted invoice and allows retry", async () => {
  const app = loadApp();
  const button = {disabled: false, dataset: {url: "/reveal/invoice.pdf?issuer=studio"}};
  const errors = [];
  app.window.EditorNotifications.error = (message) => errors.push(message);
  let finish;
  let calls = 0;
  app.fetch = (url, options) => {
    calls++;
    assert.equal(url, button.dataset.url);
    assert.equal(options.method, "POST");
    return new Promise(resolve => { finish = resolve; });
  };
  const first = app.revealArchiveFile(button);
  assert.equal(button.disabled, true);
  await app.revealArchiveFile(button);
  assert.equal(calls, 1);
  finish({ok: false, json: async () => ({ok: false, message: "Please retry the export"})});
  await first;
  assert.deepEqual(errors, ["Please retry the export"]);
  assert.equal(button.disabled, false);
  const retry = app.revealArchiveFile(button);
  finish({ok: true, json: async () => ({ok: true})});
  await retry;
  assert.equal(button.disabled, false);
  assert.equal(errors.length, 1);
});
test("rapid archive switches ignore an older response and retain the chosen archive on reload", async () => {
  const app = loadApp();
  const pane = {innerHTML: ""};
  app.document.getElementById = (id) => id === "settings-pane" ? pane : null;
  const requests = [];
  app.fetch = (url) => new Promise((resolve) => { requests.push({url, resolve}); });
  const first = app.loadSettingsPanel("/settings/panel?issuer=old");
  const second = app.loadSettingsPanel("/settings/panel?issuer=chosen");
  requests[1].resolve({ok: true, text: async () => "Chosen archive"});
  await second;
  requests[0].resolve({ok: true, text: async () => "Stale archive"});
  await first;
  assert.equal(pane.innerHTML, "Chosen archive");
  const reload = app.loadSettingsPanel();
  assert.equal(requests[2].url, "/settings/panel?issuer=chosen");
  requests[2].resolve({ok: true, text: async () => "Chosen reloaded"});
  await reload;
  assert.equal(pane.innerHTML, "Chosen reloaded");
});

function settingsView() {
  const app = loadApp();
  const pane = {innerHTML: "Current archive", hidden: true, focus() {}};
  const content = {hidden: false};
  const button = {dataset: {open: "Open", close: "Close"}, classList: {add() {}, remove() {}}, setAttribute() {}, focus() {}};
  const elements = {"settings-pane": pane, "form-content": content, "settings-toggle": button,
    "settings-loading": {innerHTML: "Loading settings"}};
  app.document.getElementById = (id) => elements[id] || null;
  app.window.SETTINGS_PANEL_URL = "/settings/panel?issuer=current";
  app.window.scrollTo = () => {};
  app.window.EditorNotifications.error = () => {};
  return {app, pane, content, button};
}

test("settings appear immediately while the archive is still loading", async () => {
  const {app, pane, content, button} = settingsView();
  let finish;
  app.fetch = () => new Promise((resolve) => { finish = resolve; });
  const opening = app.openSettings();
  assert.equal(pane.hidden, false);
  assert.equal(content.hidden, true);
  assert.equal(pane.ariaBusy, "true");
  assert.equal(pane.innerHTML, "Loading settings");
  assert.equal(button.textContent, "Close");
  finish({ok: true, text: async () => "Loaded archive"});
  await opening;
  assert.equal(pane.innerHTML, "Loaded archive");
  assert.equal(pane.ariaBusy, "false");
});

test("closing settings during loading keeps the invoice visible", async () => {
  const {app, pane, content} = settingsView();
  let finish;
  app.fetch = () => new Promise((resolve) => { finish = resolve; });
  const opening = app.openSettings();
  app.closeSettings();
  finish({ok: true, text: async () => "Late archive"});
  await opening;
  await new Promise(setImmediate);
  assert.equal(content.hidden, false);
  assert.equal(pane.hidden, true);
  assert.equal(pane.innerHTML, "Loading settings");
  assert.equal(pane.ariaBusy, "false");
});

test("a failed settings load restores the invoice and open button", async () => {
  const {app, pane, content, button} = settingsView();
  app.fetch = async () => ({ok: false});
  await app.openSettings();
  assert.equal(content.hidden, false);
  assert.equal(pane.hidden, true);
  assert.equal(button.textContent, "Open");
  assert.equal(pane.ariaBusy, "false");
});

test("an old load failure cannot close settings after reopening", async () => {
  const {app, pane, content} = settingsView();
  const requests = [];
  app.fetch = () => new Promise((resolve) => { requests.push(resolve); });
  const first = app.openSettings();
  app.closeSettings();
  const second = app.openSettings();
  requests[0]({ok: false});
  await first;
  assert.equal(pane.hidden, false);
  assert.equal(pane.ariaBusy, "true");
  requests[1]({ok: true, text: async () => "Latest archive"});
  await second;
  assert.equal(content.hidden, true);
  assert.equal(pane.hidden, false);
  assert.equal(pane.innerHTML, "Latest archive");
});

test("archive selection stays with visible invoices while loading and after a failure", async () => {
  const {app, pane} = settingsView();
  app.URL = URL;
  app.URLSearchParams = URLSearchParams;
  app.window.location = {href: "http://localhost/"};
  const select = {value: "other", options: [{value: "current", defaultSelected: true}, {value: "other"}]};
  const sort = {value: "number", options: [{value: "created", defaultSelected: true}, {value: "number"}]};
  const form = {action: "/settings/panel", querySelectorAll: () => [select, sort]};
  app.FormData = class { constructor() { return new URLSearchParams({issuer: select.value, sort: sort.value}); } };
  let finish;
  app.fetch = (url) => {
    assert.equal(new URL(url).searchParams.get("issuer"), "other");
    assert.equal(new URL(url).searchParams.get("sort"), "number");
    return new Promise((resolve) => { finish = resolve; });
  };
  const switching = app.switchArchive(form);
  assert.equal(select.value, "current");
  assert.equal(sort.value, "created");
  assert.equal(select.disabled, true);
  assert.equal(sort.disabled, true);
  finish({ok: false});
  await switching;
  assert.equal(select.value, "current");
  assert.equal(sort.value, "created");
  assert.equal(select.disabled, false);
  assert.equal(sort.disabled, false);
  assert.equal(pane.innerHTML, "Current archive");
});

test("archive controls block overlapping switches until the chosen issuer is loaded", async () => {
  const {app, pane} = settingsView();
  app.URL = URL;
  app.URLSearchParams = URLSearchParams;
  app.window.location = {href: "http://localhost/"};
  const issuer = {value: "other", options: [{value: "current", defaultSelected: true}, {value: "other"}]};
  const sort = {value: "created", options: [{value: "created", defaultSelected: true}, {value: "number"}]};
  const form = {action: "/settings/panel", querySelectorAll: () => [issuer, sort]};
  app.FormData = class { constructor() { return new URLSearchParams({issuer: issuer.value, sort: sort.value}); } };
  const requests = [];
  app.fetch = url => new Promise(resolve => requests.push({url, resolve}));
  const switching = app.switchArchive(form);
  assert.equal(issuer.disabled, true);
  assert.equal(sort.disabled, true);
  await app.switchArchive(form);
  assert.equal(requests.length, 1);
  assert.equal(new URL(requests[0].url).searchParams.get("issuer"), "other");
  requests[0].resolve({ok: true, text: async () => "Other issuer's archive"});
  await switching;
  assert.equal(pane.innerHTML, "Other issuer's archive");
  assert.equal(issuer.disabled, false);
  assert.equal(sort.disabled, false);
});

test("reloading the archive initializes a fresh selection for its current filters", async () => {
  const {app, pane} = settingsView();
  const initialized = [];
  app.window.ArchiveSelection = {init: root => initialized.push(root)};
  app.fetch = async () => ({ok: true, text: async () => "Filtered archive"});
  await app.loadSettingsPanel("/settings/panel?issuer=all&year=2025");
  assert.equal(pane.innerHTML, "Filtered archive");
  assert.deepEqual(initialized, [pane]);
});

test("sorting the in-place archive restores the latest selection after a successful response", async () => {
  const {app, pane} = settingsView();
  app.URL = URL;
  app.URLSearchParams = URLSearchParams;
  app.window.location = {href: "http://localhost/"};
  const sort = {name: "sort", value: "number", options: [{value: "created", defaultSelected: true}, {value: "number"}]};
  const form = {action: "/settings/panel", querySelectorAll: () => [sort]};
  app.FormData = class { constructor() { return new URLSearchParams({issuer: "all", year: "2026", sort: sort.value}); } };
  let selection = {entries: ["first"]};
  const restored = [];
  app.window.ArchiveSelection = {
    isSortChange: actual => { assert.equal(actual, form); assert.equal(sort.value, "number"); return true; },
    capture: root => { assert.equal(root, pane); assert.equal(pane.innerHTML, "Current archive"); return selection; },
    init: (root, state) => restored.push({root, state}),
  };
  let finish;
  app.fetch = () => new Promise(resolve => { finish = resolve; });
  const loading = app.switchArchive(form);
  selection = {entries: ["changed while loading"]};
  finish({ok: true, text: async () => "Sorted archive"});
  await loading;
  assert.equal(pane.innerHTML, "Sorted archive");
  assert.deepEqual(restored, [{root: pane, state: selection}]);
});

test("data folder conflicts are shown without reloading the archive or changing draft scope", async () => {
  const {app, pane} = settingsView();
  app.URL = URL;
  app.window.ISSUER_ID = "current";
  app.window.ISSUER_SCOPE = "old";
  app.FormData = class {};
  let message;
  app.window.EditorNotifications.error = (text) => { message = text; };
  app.fetch = async (url, options) => {
    assert.equal(url.href, "http://localhost/data-dir?issuer=current");
    assert.equal(options.headers["X-Requested-With"], "fetch");
    return {ok: true, json: async () => ({ok: false, message: "Conflicting archive"})};
  };
  await app.saveDataDirectory({action: "http://localhost/data-dir?issuer=current"});
  assert.equal(message, "Conflicting archive");
  assert.equal(pane.innerHTML, "Current archive");
  assert.equal(app.window.ISSUER_SCOPE, "old");
});

test("moving data updates language draft storage without resetting the invoice", async () => {
  const {app, content} = settingsView();
  app.URL = URL;
  app.window.ISSUER_SCOPE = "old";
  app.window.ISSUER_ID = "company";
  const oldKey = app.window.EditorDrafts.key();
  const scopes = [{value: "old"}, {value: "old"}];
  const output = {value: "old-company"};
  app.document.querySelector = selector => selector === '#invoice-form [name="output_scope"]' ? output : null;
  app.document.querySelectorAll = selector => selector === 'input[name="data_scope"]' ? scopes : [];
  app.FormData = class extends Map { constructor() { super(); } };
  app.window.EditorNotifications.success = () => {};
  app.fetch = async (url, options) => {
    assert.equal(app.editorActionPending(), true);
    assert.equal(options.headers["X-Data-Scope"], "old");
    assert.equal(url.searchParams.get("issuer"), "company");
    assert.equal(options.body.get("output_scope"), "old-company");
    return {ok: true, json: async () => ({ok: true, issuer_scope: "new", output_scope: "new-company"})};
  };
  app.loadSettingsPanel = async () => true;
  await app.saveDataDirectory({action: "http://localhost/data-dir?issuer=default"});
  assert.equal(app.editorActionPending(), false);
  assert.equal(output.value, "new-company");
  assert.equal(app.window.ISSUER_SCOPE, "new");
  assert.deepEqual(scopes.map(field => field.value), ["new", "new"]);
  assert.notEqual(app.window.EditorDrafts.key(), oldKey);
  assert.equal(app.window.ISSUER_ID, "company");
  assert.equal(content.hidden, false);
});

test("saving the current directory cannot refresh the invoice's archive identity", async () => {
  const {app} = settingsView();
  app.URL = URL;
  app.window.ISSUER_SCOPE = "same-folder";
  app.window.ISSUER_ID = "company";
  const output = {value: "original"};
  app.document.querySelector = selector => selector === '#invoice-form [name="output_scope"]' ? output : null;
  app.FormData = class extends Map { constructor() { super(); } };
  app.window.EditorNotifications.success = () => {};
  app.fetch = async () => ({
    ok: true, json: async () => ({ok: true, issuer_scope: "same-folder", output_scope: "replacement"}),
  });
  app.loadSettingsPanel = async () => true;
  await app.saveDataDirectory({action: "http://localhost/data-dir?issuer=default"});
  assert.equal(output.value, "original");
});

function masterForm() {
  const app = loadApp();
  const revision = {value: "initial"};
  const fields = {name: "First edit"};
  const notice = {hidden: true, scrollIntoView() {}};
  const details = {open: false};
  const form = {querySelector: () => revision};
  const elements = {"settings-form": form, "master-conflict": notice, "master-data": details};
  app.document.getElementById = (id) => elements[id] || null;
  app.window.SELLER_AUTOSAVE_URL = "/settings/autosave?issuer=default";
  app.FormData = class extends Map { constructor() { super([["name", fields.name], ["seller_revision", revision.value]]); } };
  app.updatePreview = app.window.EditorNotifications.error = () => {};
  return {app, revision, fields, notice, details};
}

for (const language of ['en', 'de']) {
  test(`switching to ${language} restores settings, archive filters and selection once`, async () => {
    const {app, pane, content, button} = settingsView();
    app.URL = URL;
    app.URLSearchParams = URLSearchParams;
    const selected = {scope: 'same-folder:all:2025', entries: ['["other","Invoice.xml"]']};
    const restored = [];
    app.window.ArchiveSelection = {capture: () => selected, init: (root, state) => restored.push(state)};
    const archiveForm = {action: '/settings/panel', querySelectorAll: () => []};
    pane.querySelector = () => archiveForm;
    app.FormData = class extends URLSearchParams {
      constructor() { super({issuer: 'all', year: '2025', sort: 'customer'}); }
    };
    const storage = new Map();
    app.sessionStorage = {getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value), removeItem: key => storage.delete(key)};
    let destination;
    app.window.location = {href: 'http://localhost/?issuer=current', origin: 'http://localhost', assign: url => { destination = url; }};
    app.flushSellerSaves = async () => true;
    const requests = [];
    app.fetch = async url => { requests.push(url); return {ok: true, text: async () => 'Translated archive'}; };
    await app.openSettings();
    await app.editorNavigation.switchLanguage('/setlang/' + language);
    assert.equal(destination, '/setlang/' + language + '#draft-one-time');
    app.closeSettings(); // Simulate the initial invoice screen after navigation.
    await app.restoreSettingsAfterLanguage();
    assert.equal(requests.at(-1), 'http://localhost/settings/panel?issuer=all&year=2025&sort=customer');
    assert.equal(pane.hidden, false);
    assert.equal(content.hidden, true);
    assert.equal(button.textContent, 'Close');
    assert.deepEqual(JSON.parse(JSON.stringify(restored.at(-1))), selected);
    const count = requests.length;
    await app.restoreSettingsAfterLanguage();
    assert.equal(requests.length, count);
  });
}

for (const language of ['en', 'de']) {
  for (const [field, value] of [['issuer', 'current'], ['year', '2026'], ['sort', 'number']]) {
    test(`switching to ${language} during archive ${field} loading preserves visible filters and selection`, async () => {
      const {app, pane, content} = settingsView();
      app.URL = URL;
      app.URLSearchParams = URLSearchParams;
      const controls = Object.entries({issuer: 'all', year: '2025', sort: 'customer'}).map(([name, value]) => ({
        name, value, disabled: false, options: [{value, defaultSelected: true}],
      }));
      const form = {
        action: '/settings/panel',
        querySelectorAll: selector => selector === 'select:disabled' ? controls.filter(c => c.disabled) : controls,
      };
      pane.querySelector = () => form;
      // Like browser FormData, exclude temporarily disabled archive filters.
      app.FormData = class extends URLSearchParams {
        constructor() { super(controls.filter(c => !c.disabled).map(c => [c.name, c.value])); }
      };
      const selected = {scope: 'same-folder:all:2025', entries: ['["other","Invoice.xml"]']};
      const restored = [];
      app.window.ArchiveSelection = {
        isSortChange: () => field === 'sort', capture: () => selected,
        init: (root, state) => restored.push(state),
      };
      const storage = new Map();
      app.sessionStorage = {getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value), removeItem: key => storage.delete(key)};
      let destination;
      app.window.location = {href: 'http://localhost/?issuer=current', origin: 'http://localhost', assign: url => { destination = url; }};
      app.flushSellerSaves = async () => true;
      app.fetch = async () => ({ok: true, text: async () => 'Current archive'});
      await app.openSettings();

      controls.find(c => c.name === field).value = value;
      let finish;
      app.fetch = () => new Promise(resolve => { finish = resolve; });
      const loading = app.switchArchive(form);
      assert.ok(controls.every(c => c.disabled));
      await app.editorNavigation.switchLanguage('/setlang/' + language);
      assert.equal(destination, '/setlang/' + language + '#draft-one-time');
      // Navigation interrupts the pending load; it must not be needed for restoration.
      finish({ok: false});
      await loading;
      app.closeSettings();
      let restoredUrl;
      app.fetch = async url => { restoredUrl = url; return {ok: true, text: async () => 'Translated archive'}; };
      await app.restoreSettingsAfterLanguage();
      const params = new URL(restoredUrl).searchParams;
      assert.equal(params.get('issuer'), 'all');
      assert.equal(params.get('year'), '2025');
      assert.equal(params.get('sort'), 'customer');
      assert.deepEqual(JSON.parse(JSON.stringify(restored.at(-1))), selected);
      assert.equal(pane.hidden, false);
      assert.equal(content.hidden, true);
    });
  }
}

for (const destination of ['https://other.example/settings/panel', '/generate']) {
  test(`language restoration ignores an invalid settings destination: ${destination}`, async () => {
    const {app, pane, content} = settingsView();
    app.URL = URL;
    app.window.location = {href: 'http://localhost/', origin: 'http://localhost'};
    app.sessionStorage = {getItem: () => JSON.stringify({url: destination}), removeItem() {}};
    app.fetch = () => { throw new Error('Must not request an invalid destination'); };
    await app.restoreSettingsAfterLanguage();
    assert.equal(pane.hidden, true);
    assert.equal(content.hidden, false);
  });
}

function languageView() {
  const h = masterForm();
  const {app, fields, revision} = h;
  const invoice = {querySelectorAll: () => []};
  const lookup = app.document.getElementById;
  app.document.getElementById = id => id === 'invoice-form' ? invoice : lookup(id);
  app.FormData = class extends URLSearchParams {
    constructor(form) {
      super(form === invoice
        ? [['buyer_name', 'Draft customer'], ['description', 'First line'], ['description', 'Second line']]
        : [['name', fields.name], ['seller_revision', revision.value]]);
    }
  };
  app.clearTimeout = () => {};
  const stored = [], destinations = [];
  app.sessionStorage.setItem = (key, value) => stored.push({key, fields: key.endsWith(':target') ? value : JSON.parse(value)});
  app.window.location = {assign: url => destinations.push(url)};
  let prevented = false;
  return {...h, stored, destinations, prevented: () => prevented,
    click: () => Promise.all(app.document.listeners.click.map(handler => handler({
      preventDefault() { prevented = true; },
      target: {closest: selector => selector === '.langswitch a' ? {href: '/lang/en'} : null},
    })))};
}

test('language click waits for master confirmation and edits made during approval, preserving every invoice line', async () => {
  const {app, fields, stored, destinations, click, prevented} = languageView();
  const requests = [];
  app.window.ChangeConfirmation = {fetch(url, options, interactive) {
    if (!interactive) return Promise.resolve({status: 428});
    return new Promise(resolve => requests.push({body: options.body, resolve}));
  }};
  assert.equal(await app.autosave.seller.save(), false);
  const switching = click();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(prevented(), true);
  assert.equal(destinations.length, 0);
  assert.equal(stored.length, 0);
  assert.equal(requests[0].body.get('name'), 'First edit');
  await click(); // Ignore a second click while the first approval is pending.
  assert.equal(requests.length, 1);
  fields.name = 'Latest edit';
  requests[0].resolve({ok: true, headers: {get: () => 'first-approved'}});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(destinations.length, 0);
  assert.equal(requests[1].body.get('name'), 'Latest edit');
  requests[1].resolve({ok: true, headers: {get: () => 'latest-approved'}});
  await switching;
  assert.deepEqual(destinations, ['/lang/en#draft-one-time']);
  assert.deepEqual(stored, [{key: app.window.EditorDrafts.key() + ':target', fields: '#draft-one-time'},
    {key: app.window.EditorDrafts.key(), fields: {
    buyer_name: ['Draft customer'], description: ['First line', 'Second line'],
    _customer_identity: [''],
  }}]);
});

for (const failure of ['cancel', 'server', 'stale']) {
  test(`language switch keeps all edits when master confirmation fails: ${failure}`, async () => {
    const {app, fields, stored, destinations, click} = languageView();
    app.window.ChangeConfirmation = {async fetch() {
      if (failure === 'cancel') throw Object.assign(new Error('Cancelled'), {name: 'AbortError'});
      return {ok: false, status: failure === 'stale' ? 409 : 500,
        json: async () => ({message: 'Changed elsewhere'})};
    }};
    await click();
    assert.equal(destinations.length, 0);
    assert.equal(stored.length, 0);
    assert.equal(fields.name, 'First edit');
    if (failure !== 'stale') {
      app.window.ChangeConfirmation.fetch = async () => ({ok: true, headers: {get: () => 'approved'}});
      await click();
      assert.deepEqual(destinations, ['/lang/en#draft-one-time']);
    }
  });
}

test("install stays blocked until the last seller edit has been saved", async () => {
  const {app, fields} = masterForm();
  app.clearTimeout = app.setTimeout = () => {};
  app.fetch = async () => ({ok: true, headers: {get: () => "saved"}});
  app.autosave.seller.schedule();
  const first = app.autosave.seller.save();
  fields.name = "Change while saving";
  app.autosave.seller.schedule();
  assert.equal(await first, true);
  assert.equal(app.hasPendingInvoiceChanges(), true);
  assert.equal(await app.autosave.seller.save(), true);
  assert.equal(app.hasPendingInvoiceChanges(), false);
});

test("queued master edits use the previous save's revision without losing the newer edit", async () => {
  const {app, revision, fields} = masterForm();
  const requests = [];
  app.fetch = (url, options) => new Promise((resolve) => requests.push({body: options.body, resolve}));
  const first = app.autosave.seller.save();
  fields.name = "Second edit";
  const second = app.autosave.seller.save();
  await Promise.resolve();
  assert.equal(requests.length, 1);
  assert.equal(requests[0].body.get("seller_revision"), "initial");
  requests[0].resolve({ok: true, headers: {get: () => "after-first"}});
  assert.equal(await first, true);
  await Promise.resolve();
  assert.equal(requests[1].body.get("seller_revision"), "after-first");
  assert.equal(requests[1].body.get("name"), "Second edit");
  requests[1].resolve({ok: true, headers: {get: () => "after-second"}});
  assert.equal(await second, true);
  assert.equal(revision.value, "after-second");
});

for (const action of ["switch", "export"]) {
  for (const queued of [false, true]) {
    test(`${action} waits for edits made during saving, including ${queued ? "queued" : "debounced"} saves`, async () => {
      const {app, fields, revision} = masterForm();
      app.clearTimeout = () => {};
      app.window.ISSUER_ID = "default";
      const invoiceRevision = {value: "initial"};
      let submissions = 0;
      const form = {
        id: action === "switch" ? "issuer-create-form" : "invoice-form",
        matches: () => false,
        addEventListener() {},
        querySelector: (selector) => selector === '[name="seller_revision"]' ? invoiceRevision : null,
        reportValidity: () => true,
        submit() { submissions++; },
      };
      const requests = [];
      app.fetch = (url, options) => new Promise((resolve) => requests.push({body: options.body, resolve}));
      const pending = action === "switch" ? app.editorNavigation.switchIssuer(form)
        : Promise.all(app.document.listeners.submit.map((handler) => handler({target: form, preventDefault() {}})));
      await Promise.resolve();
      fields.name = "Changed while waiting";
      if (queued) app.autosave.seller.save();
      requests[0].resolve({ok: true, headers: {get: () => "after-first"}});
      // Drain microtasks, keeping every later network response pending.
      await new Promise((resolve) => setImmediate(resolve));
      assert.equal(submissions, 0);
      assert.equal(requests[1].body.get("name"), "Changed while waiting");
      // A failure in a later write must also prevent leaving the current page.
      if (queued) {
        requests[1].resolve({ok: false, status: 409, json: async () => ({message: "Changed elsewhere"})});
        await pending;
        assert.equal(submissions, 0);
        assert.equal(fields.name, "Changed while waiting");
        return;
      }
      for (let i = 1; i < requests.length; i++) {
        requests[i].resolve({ok: true, headers: {get: () => "latest"}});
        await new Promise((resolve) => setImmediate(resolve));
      }
      await pending;
      assert.equal(submissions, 1);
      assert.equal(revision.value, "latest");
      if (action === "export") assert.equal(invoiceRevision.value, "latest");
    });
  }
}

test("a master-data conflict preserves local fields and stops queued saves and profile navigation", async () => {
  const {app, revision, fields, notice, details} = masterForm();
  app.clearTimeout = () => {};
  let requests = 0;
  app.fetch = async () => {
    requests++;
    return {status: 409, ok: false, json: async () => ({message: "Changed elsewhere"})};
  };
  const first = app.autosave.seller.save();
  const queued = app.autosave.seller.save();
  assert.equal(await first, false);
  assert.equal(await queued, false);
  assert.equal(requests, 1);
  assert.equal(notice.hidden, false);
  assert.equal(details.open, true);
  assert.equal(fields.name, "First edit");
  assert.equal(revision.value, "initial");
  await app.editorNavigation.switchIssuer({id: "issuer-create-form", submit() { throw new Error("must not navigate"); }});
  assert.equal(requests, 1);
});

test("loading current master data preserves the invoice draft before reloading", () => {
  const app = loadApp();
  app.window.ISSUER_ID = "company";
  const form = {querySelectorAll: () => [{name: "due_date", value: "2026-03-08"}]};
  app.document.getElementById = id => id === "invoice-form" ? form : null;
  app.FormData = class extends Map { constructor() { super([["buyer_name", "Client"], ["description", "Work"]]); } };
  const saved = new Map();
  app.sessionStorage.setItem = (key, value) => saved.set(key, value);
  app.window.FORM_URL = "/?issuer=company";
  app.window.location = {assign(url) {
    const key = app.window.EditorDrafts.key();
    assert.equal(saved.get(key + ":target"), "#draft-one-time");
    assert.equal(url, app.window.FORM_URL + saved.get(key + ":target"));
    assert.deepEqual(JSON.parse(saved.get(key)), {
      buyer_name: ["Client"], description: ["Work"], due_date: ["2026-03-08"], _customer_identity: [""],
    });
  }};
  app.reloadMasterData();
});

test("retired issuer details are never autosaved and restored drafts cannot replace their original reference", async () => {
  const {app} = masterForm();
  app.window.ISSUER_RETIRED = true;
  app.window.CORRECTION_SOURCE = "original.pdf";
  app.fetch = () => { throw new Error("retired master data must stay unchanged"); };
  assert.equal(await app.autosave.seller.save(), true);
  const fields = {doc_type: {value: "381"}, ref_number: {value: "2026-011"}, ref_date: {value: "2026-10-01"}, correction_source: {value: "original.pdf"}};
  const form = {querySelectorAll: () => [], querySelector: (selector) => fields[selector.match(/name="([^"]+)"/)[1]]};
  app.restoreForm(form, {doc_type: ["380"], ref_number: ["Wrong"], ref_date: ["2000-01-01"], correction_source: ["other.pdf"]});
  assert.equal(fields.doc_type.value, "381");
  assert.equal(fields.ref_number.value, "2026-011");
  assert.equal(fields.ref_date.value, "2026-10-01");
  assert.equal(fields.correction_source.value, "original.pdf");
});

test("active correction keeps its original reference across language and conflict restoration", () => {
  const app = loadApp();
  app.window.CORRECTION_SOURCE = "original.pdf";
  const fields = {doc_type: {value: "384"}, ref_number: {value: "2026-011"},
    ref_date: {value: "2026-10-01"}, buyer_address_line: {value: "Old address"}};
  const form = {querySelectorAll: () => [], querySelector: (selector) => fields[selector.match(/name="([^"]+)"/)[1]]};
  app.restoreForm(form, {doc_type: ["380"], ref_number: ["Wrong"], ref_date: ["2000-01-01"],
    buyer_address_line: ["Correct address"]});
  assert.equal(fields.doc_type.value, "384");
  assert.equal(fields.ref_number.value, "2026-011");
  assert.equal(fields.ref_date.value, "2026-10-01");
  assert.equal(fields.buyer_address_line.value, "Correct address");
});

test("correction without an original due date does not introduce a payment deadline", () => {
  const app = loadApp();
  app.window.CORRECTION_SOURCE = "original.pdf";
  app.window.DRAFT = {invoice: {}};
  const due = {value: "2026-12-17"};
  const form = {querySelector: (selector) => selector === '[name="due_date"]' ? due : null};
  app.document.getElementById = (id) => id === "invoice-form" ? form : null;
  app.restoreForm(form);
  assert.equal(due.value, "");
});

test("selecting corrected customer details keeps the original correction deadline", () => {
  const {app, fields} = customerSwitchForm();
  app.window.CORRECTION_SOURCE = "original.pdf";
  app.setDueDateFromTerm = () => { throw new Error("must keep the original deadline"); };
  app.fillCustomer(1);
  assert.equal(fields.buyer_name.value, "B");
});

for (const mode of ["template", "active correction", "retired correction", "revision"]) {
  const correction = mode !== "template";
  for (const dates of ["period", "line", "implicit", "legacy", "prepayment", "prepayment correction"]) {
    test(`${mode} restores discounts and ${correction ? "original" : "fresh"} service dates: ${dates}`, () => {
      const app = loadApp();
      app.window.ISSUER_RETIRED = mode === "retired correction";
      app.window.CORRECTION_SOURCE = correction && mode !== "revision" ? "original.pdf" : "";
      app.window.REVISION_TICKET = mode === "revision" ? "signed-ticket" : "";
      app.syncUnitDisplay = () => {};
      const items = [
        {description: "Design", quantity: "2", unit: "DAY", unit_price: "100", item_discount: "10", item_discount_type: "pct", item_discount_reason: "Discount", item_start: "2026-09-01", item_end: "2026-09-02"},
        {description: "Review", quantity: "0", unit: "HUR", unit_price: "25", item_discount: "0", item_discount_type: "abs", item_discount_reason: "", item_start: null, item_end: null},
      ];
      if (!["period", "line"].includes(dates)) {
        items[0].item_start = null;
        items[0].item_end = null;
      }
      const fields = {};
      Object.keys(items[0]).forEach((name) => { fields[name] = items.map(() => ({value: ""})); });
      for (const [name, value] of Object.entries({number: "2026-020", issue_date: "2026-10-29", due_date: "2026-11-12", doc_type: correction ? "384" : "380", ref_number: "2026-019", service_start: "", service_end: "", discount: "0", prepaid: "0"})) {
        fields[name] = [{value}];
      }
      const rows = items.map((_, i) => ({querySelector(selector) {
        const name = {".qty": "quantity", ".price": "unit_price", ".unit": "unit"}[selector] || selector.match(/name="([^"]+)"/)[1];
        return fields[name][i];
      }}));
      const form = {
        querySelectorAll(selector) { return selector === "#items .item" ? rows : fields[selector.match(/name="([^"]+)"/)[1]] || []; },
        querySelector(selector) { return this.querySelectorAll(selector)[0] || null; },
      };
      app.document.getElementById = (id) => id === "invoice-form" ? form : null;
      app.document.querySelector = (selector) => selector === "#items" ? {querySelectorAll: () => rows} : null;
      const invoice = {number: "2026-019", issue_date: "2026-09-03", due_date: "2026-09-17", doc_type: dates === "prepayment" ? "386" : "380"};
      if (dates === "period") Object.assign(invoice, {service_start: "2026-09-01", service_end: "2026-09-02"});
      if (dates === "legacy") invoice.service_date = "2026-08-31";
      if (dates === "prepayment correction") Object.assign(invoice, {doc_type: "384", prepayment_reference: true});
      app.window.DRAFT = {items, invoice};
      app.restoreForm(form);
      for (const [name, value] of Object.entries(items[0])) {
        assert.equal(fields[name][0].value, !correction && ["item_start", "item_end"].includes(name) ? "" : value ?? "", name);
      }
      assert.equal(fields.quantity[1].value, "0");
      assert.equal(fields.item_discount_reason[1].value, "");
      const expected = !correction ? ["", ""] : {
        period: ["2026-09-01", "2026-09-02"], line: ["", ""],
        implicit: mode === "revision" ? ["", ""] : ["2026-09-03", "2026-09-03"],
        legacy: ["2026-08-31", "2026-08-31"], prepayment: ["", ""], "prepayment correction": ["", ""],
      }[dates];
      assert.equal(fields.service_start[0].value, expected[0]);
      assert.equal(fields.service_end[0].value, expected[1]);
      assert.equal(fields.number[0].value, "2026-020");
      assert.equal(fields.issue_date[0].value, "2026-10-29");
      assert.equal(fields.due_date[0].value, correction ? "2026-09-17" : "2026-11-12");
      assert.equal(fields.doc_type[0].value, correction ? "384" : "380");
      assert.equal(fields.ref_number[0].value, "2026-019");
      const totals = app.InvoiceCalc.totals({items: items.map((_, i) => ({qty: fields.quantity[i].value, price: fields.unit_price[i].value, discVal: fields.item_discount[i].value, discType: fields.item_discount_type[i].value})), rate: 19});
      assert.equal(totals.grand, 214.2);
    });
  }
}

test("invoice export waits for master data, blocks on failure and prevents double submission", async () => {
  const app = loadApp();
  app.clearTimeout = () => {};
  let finishSave, saves = 0, exports = 0;
  app.autosave.seller.save = () => { saves++; return new Promise((resolve) => { finishSave = resolve; }); };
  const form = {id: "invoice-form", matches: () => false, addEventListener() {}, querySelector: () => null,
    reportValidity: () => true, submit() { exports++; }};
  const button = {disabled: false, hasAttribute: () => false};
  app.document.getElementById = (id) => id === "generate-btn" ? button : null;
  let prevented = 0;
  const event = {target: form, submitter: button, preventDefault() { prevented++; }};
  const submit = () => Promise.all(app.document.listeners.submit.map((handler) => handler(event)));
  const first = submit();
  assert.equal(prevented, 1);
  assert.equal(exports, 0);
  assert.equal(button.disabled, true);
  await submit();
  assert.equal(saves, 1);
  finishSave(false);
  await first;
  assert.equal(exports, 0);
  assert.equal(button.disabled, false);
  const retry = submit();
  finishSave(true);
  await retry;
  assert.equal(exports, 1);
  await submit();
  assert.equal(exports, 1);
  // Browsers may restore this page without executing the script again.
  app.window.listeners.pageshow.forEach((handler) => handler({persisted: true}));
  assert.equal(button.disabled, false);
  const afterBack = submit();
  finishSave(true);
  await afterBack;
  assert.equal(exports, 2);
});

function customerExport(app = loadApp()) {
  const timers = new Set();
  if (!app.document.getElementById("invoice-form")) app.updateCustomerActions = () => {};
  app.setTimeout = fn => { timers.add(fn); return fn; };
  app.clearTimeout = id => timers.delete(id);
  app.autosave.seller.save = async () => true;
  app.invoiceFieldValues = () => [app.customerName];
  app.customerName = "Sample";
  const submissions = [];
  const form = {
    id: "invoice-form", matches: () => false, addEventListener() {}, querySelector: () => null,
    reportValidity: () => true, submit: () => submissions.push(timers.has(app.autosave.customer.save)),
  };
  const submit = () => Promise.all(app.document.listeners.submit.map(handler =>
    handler({target: form, preventDefault() {}})));
  return {app, form, timers, submissions, submit};
}

test("the verified invoice POST takes over the pending customer edit only on handoff", async () => {
  const {app, form, timers, submissions, submit} = customerExport();
  app.autosave.customer.schedule();
  assert.ok(timers.has(app.autosave.customer.save));
  form.reportValidity = () => false;
  await submit();
  assert.deepEqual(submissions, []);
  assert.ok(timers.has(app.autosave.customer.save));
  form.reportValidity = () => true;
  app.autosave.seller.schedule();
  await submit();
  assert.deepEqual(submissions, [false]);
  // A stopped navigation need not report an abort. A fresh edit must still save.
  app.autosave.customer.schedule();
  assert.ok(timers.has(app.autosave.customer.save));
});

test("choosing a different saved customer while exporting requires a new click even with identical fields", async () => {
  const {app, fields} = customerSwitchForm();
  const form = app.document.getElementById("invoice-form");
  let exported = false;
  Object.assign(form, {id: "invoice-form", matches: () => false, reportValidity: () => true,
    addEventListener() {}, submit() { exported = true; }});
  app.window.CUSTOMERS[1].city = fields.buyer_city.value;
  fields.buyer_name.value = "B"; // A renamed to B is not the same as selecting B.
  const visible = JSON.stringify(app.invoiceFieldValues());
  let release;
  app.autosave.seller.save = () => new Promise(resolve => { release = resolve; });
  const notices = [];
  app.window.EditorNotifications.error = message => notices.push(message);
  app.window.MSG_EXPORT_CHANGED = "changed";
  const submit = Promise.all(app.document.listeners.submit.map(handler =>
    handler({target: form, preventDefault() {}})));
  await app.chooseCust(1);
  assert.equal(app.selectedSavedCustomer().name, "B");
  assert.equal(JSON.stringify(app.invoiceFieldValues()), visible);
  release(true);
  await submit;
  assert.equal(exported, false);
  assert.deepEqual(notices, ["changed"]);
});

// Start a real action, pausing just its initial wait on the autosave queue.
// Other callers can still observe the original queue, including export.
function holdCustomerAction(editor, action) {
  const {app, fields, click, save} = editor;
  const original = app.autosave.customer.pending;
  let release;
  app.autosave.customer.pending = () => new Promise(resolve => { release = resolve; });
  fields.buyer_city.value = "Hamburg";
  app.changeFetch = async () => { throw Object.assign(new Error("Cancelled"), {name: "AbortError"}); };
  const running = action === "save" ? save() : action === "delete" ? click("cust-delete-btn") : app.chooseCust(1);
  app.autosave.customer.pending = original;
  assert.equal(app.customerActionPending(), true);
  return async () => {
    release();
    await running;
    assert.equal(app.customerActionPending(), false);
  };
}

for (const action of ["save", "delete", "switch"]) {
  test(`invoice export cannot race a customer action: ${action}`, async () => {
    const editor = customerSwitchForm();
    const {app} = editor;
    const {submissions, submit} = customerExport(app);
    const finishFirst = holdCustomerAction(editor, action);
    await submit();
    assert.deepEqual(submissions, []);
    await finishFirst();
    let finish;
    app.autosave.seller.save = () => new Promise(resolve => { finish = resolve; });
    const pending = submit();
    const finishSecond = holdCustomerAction(editor, action);
    const notices = [];
    app.window.EditorNotifications.error = message => notices.push(message);
    app.window.MSG_EXPORT_CHANGED = "changed";
    finish(true);
    await pending;
    assert.deepEqual(submissions, []);
    assert.deepEqual(notices, ["changed"]);
    await finishSecond();
  });
}

test("export drains a second customer write and rechecks edits to the seller", async () => {
  const {app, submissions, timers, submit} = customerExport();
  app.document.getElementById = id => id === "settings-form" ? {querySelector: () => null} : null;
  let name = "First";
  app.FormData = class extends URLSearchParams { constructor() { super({name}); } };
  const saves = [];
  app.autosave.seller.save = async () => { saves.push(name); return true; };
  const enqueue = () => {
    let end;
    app.saving = new Promise(resolve => { end = resolve; });
    app.autosave.customer.pending = () => app.saving;
    return end;
  };
  const first = enqueue();
  const pending = submit();
  await new Promise(resolve => setImmediate(resolve));
  const second = enqueue();
  first();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(submissions, []);
  name = "Second";
  app.autosave.seller.schedule();
  second();
  await pending;
  assert.deepEqual(saves, ["First", "Second"]);
  assert.deepEqual(submissions, [false]);
  assert.equal(timers.size, 0);
});

for (const changed of [false, true]) {
  test(`export waits for a customer save started during seller save, edited=${changed}`, async () => {
    const {app, timers, submissions, submit} = customerExport();
    let finishSeller, finishCustomer;
    app.autosave.seller.save = () => new Promise(resolve => { finishSeller = resolve; });
    const attempt = submit();
    app.saving = new Promise(resolve => { finishCustomer = resolve; });
    app.autosave.customer.pending = () => app.saving;
    finishSeller(true);
    await new Promise(resolve => setImmediate(resolve));
    assert.deepEqual(submissions, []);
    app.autosave.seller.schedule(); // an edit reverted before the customer write finishes
    const notices = [];
    app.window.EditorNotifications.error = message => notices.push(message);
    app.window.MSG_EXPORT_CHANGED = "changed";
    if (changed) {
      app.customerName = "Another customer";
      app.autosave.customer.schedule();
    }
    finishCustomer();
    await attempt;
    assert.deepEqual(notices, changed ? ["changed"] : []);
    assert.deepEqual(submissions, changed ? [] : [false]);
    assert.equal(timers.has(app.autosave.customer.save), changed);
    assert.equal(timers.size, changed ? 2 : 0);
  });
}

test("reactivation from the archive or dialog respects draft cancellation and pending master saves", async () => {
  const app = loadApp();
  app.clearTimeout = () => {};
  let confirmed = false, submissions = 0;
  app.invoiceHasContent = () => true;
  app.window.EditorDialogs.confirm = async () => confirmed;
  let finishSave;
  let saveStarted;
  const saving = new Promise((resolve) => { saveStarted = resolve; });
  app.autosave.seller.save = () => new Promise((resolve) => { finishSave = resolve; saveStarted(); });
  const form = {id: "", matches: (selector) => selector === ".issuer-restore-form", submit() { submissions++; }};
  const event = {target: form, preventDefault() {}};
  const submit = () => Promise.all(app.document.listeners.submit.map((handler) => handler(event)));
  await submit();
  assert.equal(submissions, 0);
  assert.equal(finishSave, undefined);
  confirmed = true;
  const pending = submit();
  await saving;
  assert.equal(submissions, 0);
  finishSave(true);
  await pending;
  assert.equal(submissions, 1);
});

test("only an absent legacy currency defaults to EUR when restoring a template", () => {
  const {window} = loadApp();
  for (const currency of [null, "", "ZZZ", "USD"]) {
    window.DRAFT = {invoice: {currency}};
    const restored = window.EditorDrafts.take();
    assert.equal(restored.fields.currency, currency ?? "");
  }
  window.DRAFT = {invoice: {}};
  assert.equal(window.EditorDrafts.take().fields.currency, undefined);
});

for (const source of ["submitted form", "archive"]) {
  for (const currency of ["EUR", "USD"]) {
    test(source + " reveals and preserves imported discounts and prepayments in " + currency, () => {
      const app = loadApp();
      const fields = Object.fromEntries([
        "currency", "discount", "discount_reason", "prepaid", "prepaid_ref",
      ].map(name => [name, {value: ""}]));
      fields.discount_type = bankSelect(["pct", "abs"]);
      const elements = {
        "discount-row": {hidden: true}, "prepaid-row": {hidden: true},
        "add-discount": {hidden: false}, "add-prepaid": {hidden: false},
      };
      const form = {
        querySelectorAll: () => [],
        querySelector(selector) { return fields[selector.match(/name="([^"]+)"/)?.[1]] || null; },
      };
      app.document.getElementById = id => id === "invoice-form" ? form : elements[id] || null;
      const invoice = {
        currency, discount: "25", discount_type: "abs", discount_reason: "Project discount",
        prepaid: "100", prepaid_ref: "Paid invoice EX-001",
      };
      if (source === "submitted form") {
        app.restoreForm(form, Object.fromEntries(Object.entries(invoice).map(([key, val]) => [key, [val]])));
      } else {
        app.window.DRAFT = {invoice};
        app.restoreForm(form);
      }
      for (const [key, value] of Object.entries(invoice)) assert.equal(fields[key].value, value);
      assert.equal(elements["discount-row"].hidden, false);
      assert.equal(elements["prepaid-row"].hidden, false);
      assert.equal(elements["add-discount"].hidden, true);
      assert.equal(elements["add-prepaid"].hidden, true);
    });
  }
}

test("restoring an older draft distinguishes omitted options from a truncated discount column", () => {
  const app = loadApp();
  const notice = {hidden: true};
  const review = {required: false, closest: () => notice};
  app.document.getElementById = id => id === "review-items" ? review : null;
  const fields = {};
  for (const name of ["description", "quantity", "unit_price", "item_discount", "item_discount_type"]) {
    fields[name] = Array.from({length: 3}, () => ({value: "template"}));
  }
  const form = {
    querySelector: () => null,
    querySelectorAll(selector) {
      if (selector === "#items .item") return fields.description;
      return fields[selector.match(/name="([^"]+)"/)?.[1]] || [];
    },
  };
  const data = {description: ["Design", "Editing", ""], quantity: ["+2.", "0", "1"], unit_price: ["100", "", "0"]};
  const values = name => fields[name].map(el => el.value);
  app.restoreForm(form, data);
  assert.equal(review.required, false);
  assert.deepEqual(values("quantity"), ["2", "0", "1"]);
  assert.deepEqual(values("unit_price"), ["100", "", "0"]);
  assert.deepEqual(values("item_discount"), ["", "", ""]);
  assert.deepEqual(values("item_discount_type"), ["pct", "pct", "pct"]);

  app.restoreForm(form, {...data, item_discount: ["5"], item_discount_type: ["abs"]});
  assert.equal(notice.hidden, false);
  assert.equal(review.required, true);
  assert.deepEqual(values("item_discount"), ["5", "?", ""]);
  assert.deepEqual(values("item_discount_type"), ["abs", "invalid", "pct"]);
});

test("restoring line discounts preserves percent/amount and row alignment", () => {
  const app = loadApp();
  const data = {
    description: ["First", "Second", "No discount"],
    item_discount: ["10", "5", "0"],
    item_discount_type: ["pct", "abs", "pct"],
    item_discount_reason: ["Loyalty", "Bundle", ""],
  };
  const fields = Object.fromEntries(Object.keys(data).map(key => [key, [{value: ""}, {value: ""}, {value: ""}]]));
  const form = {
    querySelectorAll(selector) {
      if (selector === "#items .item") return fields.description;
      return fields[selector.match(/name="([^"]+)"/)?.[1]] || [];
    },
    querySelector: () => null,
  };
  app.restoreForm(form, data);
  for (const key of Object.keys(data)) assert.deepEqual(fields[key].map(el => el.value), data[key]);
});

// Keep a real first write in flight so the next snapshot must wait behind it.
// Count calls outside the request handler, including errors caught by the UI.
async function holdCustomerWrite(app) {
  let release;
  const gate = new Promise(resolve => { release = resolve; });
  let calls = 0;
  app.changeFetch = async () => {
    calls++;
    await gate;
    return {status: 428};
  };
  const first = app.autosave.customer.save();
  await Promise.resolve();
  assert.equal(calls, 1);
  const queued = app.autosave.customer.save();
  return async () => {
    release();
    await Promise.all([first, queued]);
    assert.equal(calls, 1);
  };
}

test('a queued customer autosave cannot recreate a customer during deletion', async () => {
  const {app, click} = customerSwitchForm();
  const finish = await holdCustomerWrite(app);
  const deleting = click('cust-delete-btn');
  assert.equal(app.customerActionPending(), true);
  let release;
  app.changeFetch = () => new Promise(resolve => { release = resolve; });
  await finish();
  let requests = 0;
  app.changeFetch = async () => { requests++; return {status: 428}; };
  await app.autosave.customer.save();
  assert.equal(requests, 0);
  release({ok: true, json: async () => ({ok: true, customers: []})});
  await deleting;
  assert.equal(app.selectedSavedCustomer(), null);
});

test('customer autosave leaves an overwrite pending without showing a dialog', async () => {
  const app = loadApp();
  app.window.CUSTOMER_AUTOSAVE_URL = '/customers/autosave';
  app.window.CUSTOMERS = [{name: 'Existing customer'}];
  app.setCustomerIdentity("Existing customer");
  const name = {name: 'buyer_name', value: 'Renamed customer'};
  const notice = {hidden: true};
  app.document.getElementById = id => id === 'invoice-form' ? {
    querySelector: () => name, querySelectorAll: () => [name],
  } : id === 'customer-change-pending' ? notice : null;
  app.FormData = class { append() {} };
  app.changeFetch = async (url, options, interactive) => {
    assert.equal(interactive, false);
    return {status: 428, json: async () => ({ok: false})};
  };
  await app.autosave.customer.save();
  assert.equal(notice.hidden, false);
});

function customerSwitchForm() {
  const app = loadApp();
  const fields = Object.fromEntries(Object.entries({buyer_name: '', buyer_city: '',
    buyer_country: 'DE', buyer_payment_term_days: '14', buyer_vat_id: '',
    buyer_address_line: '', buyer_postcode: '', buyer_contact: '', buyer_email: '',
    buyer_reference: '', buyer_state: ''}).map(([name, initial]) => {
      let value = initial;
      return [name, {name, get value() { return value; }, set value(v) { value = String(v); },
        setCustomValidity(message) { this.validationMessage = message; },
        focus() { this.focused = true; }}];
    }));
  const notice = {hidden: true};
  const form = {
    querySelectorAll: () => Object.values(fields),
    querySelector: selector => fields[selector.match(/name=["']([^"']+)["']/)?.[1]] || null,
  };
  const prompts = [], answers = [];
  let close;
  const dialog = {
    returnValue: '',
    addEventListener(event, handler) { close = handler; },
    showModal() {
      prompts.push({name: fields.buyer_name.value, city: fields.buyer_city.value});
      this.returnValue = answers.shift() || 'cancel';
      close();
    },
  };
  const buttons = Object.fromEntries(['cust-save-btn', 'cust-new-btn', 'cust-delete-btn', 'cust-delete-confirm']
    .map(id => [id, {id, disabled: false, closest: () => null,
      dataset: {url: '/customers/delete'}, getAttribute: () => '/customers/save'}]));
  const deleteModal = {hidden: true};
  const deleteMessage = {dataset: {template: 'Delete {name} and saved items?'}, textContent: ''};
  app.document.getElementById = id => buttons[id] || ({'invoice-form': form, 'customer-change-pending': notice,
    'customer-switch-dialog': dialog, 'cust-delete-modal': deleteModal, 'cust-del-message': deleteMessage}[id] || null);
  app.document.querySelector = selector => form.querySelector(selector);
  app.FormData = class extends Map {
    constructor(form) {
      super();
      form?.querySelectorAll('[name^="buyer_"]').forEach(el => this.append(el.name, el.value));
    }
    append(key, value) { this.set(key, value); }
  };
  app.setTimeout = fn => { app.debounce = fn; return 1; };
  app.clearTimeout = () => { app.debounce = null; };
  app.window.CUSTOMERS = [{name: 'A', city: 'Berlin', country: 'DE', items: [{description: 'Saved item'}]},
    {name: 'B', city: 'Leipzig', country: 'DE'}];
  app.window.ChangeConfirmation = {};
  app.window.CUSTOMER_AUTOSAVE_URL = '/customers/autosave';
  for (const fn of ['updateStateField', 'setDueDateFromTerm', 'autoSelectTreatment',
    'refreshSavedItems', 'recalc', 'schedulePreview']) app[fn] = () => {};
  app.fillCustomer(0);
  app.changeFetch = async () => ({status: 428, json: async () => ({ok: false})});
  app.window.EditorNotifications.success = () => {};
  const click = id => Promise.all(app.document.listeners.click.map(handler => handler({
    target: buttons[id] || {id, closest: () => null}, preventDefault() {},
  })));
  for (const [id, button] of Object.entries(buttons)) button.click = () => click(id);
  return {app, fields, notice, prompts, answers, buttons, click, deleteModal, deleteMessage,
    save: () => { app.updateCustomerActions(); return click('cust-save-btn'); }};
}

for (const isNew of [false, true]) {
  test(`language switch preserves customer identity independently of edited names, new=${isNew}`, async () => {
    const {app, fields, buttons, save} = customerSwitchForm();
    if (isNew) await app.chooseCust(null);
    fields.buyer_name.value = 'B'; // Already exists, but was not selected.
    const storage = new Map();
    app.sessionStorage.setItem = (key, value) => storage.set(key, value);
    app.window.location = {assign() {}};
    app.flushSellerSaves = async () => true;
    await app.editorNavigation.switchLanguage('/lang/en');
    const draft = JSON.parse(storage.get(app.window.EditorDrafts.key()));
    // Simulate a fresh page's selection before restoring the language draft.
    app.fillCustomer(1);
    const form = app.document.getElementById('invoice-form');
    const allFields = form.querySelectorAll;
    form.querySelectorAll = selector => selector === '[name^="buyer_"]' ? allFields() : [];
    app.restoreForm(form, draft);
    app.updateCustomerActions();
    assert.equal(fields.buyer_name.value, 'B');
    assert.equal(buttons['cust-delete-btn'].disabled, isNew);
    assert.equal(app.selectedSavedCustomer()?.name || '', isNew ? '' : 'A');
    let submitted = false;
    app.changeFetch = async (url, {body}) => {
      assert.equal(body.get('prev_name'), isNew ? '' : 'A');
      submitted = true;
      return {json: async () => ({ok: false})};
    };
    app.window.EditorNotifications.error = () => {};
    await save();
    assert.equal(submitted, true);
  });
}

for (const action of ['save', 'autosave']) {
  for (const changed of [false, true]) {
    test(`customer conflict response attaches only to the submitted name: ${action}, changed=${changed}`, async () => {
      const {app, fields, save} = customerSwitchForm();
      fields.buyer_name.value = 'B';
      const errors = [{field: 'buyer_name', index: 0, message: 'Name already used'}];
      const shown = [];
      app.showInvoiceInputErrors = (value, focus) => shown.push({value, focus});
      app.window.EditorNotifications.error = () => { throw new Error('Field errors must not use a toast'); };
      app.changeFetch = async () => {
        if (changed) fields.buyer_name.value = 'New name';
        return {status: 409, json: async () => ({ok: false, form_errors: errors})};
      };
      await (action === 'save' ? save() : app.autosave.customer.save());
      assert.deepEqual(shown, changed ? [] : [{value: errors, focus: action === 'save'}]);
      assert.equal(app.selectedSavedCustomer().name, 'A');
      assert.equal(fields.buyer_name.value, changed ? 'New name' : 'B');
    });
  }
}

test('customer autosave reports a write failure and keeps the selected record and draft', async () => {
  const {app, fields} = customerSwitchForm();
  fields.buyer_city.value = 'Hamburg';
  const errors = [];
  app.window.EditorNotifications.error = message => errors.push(message);
  app.changeFetch = async () => ({status: 503, json: async () => ({ok: false, message: 'Disk full'})});
  await app.autosave.customer.save();
  assert.deepEqual(errors, ['Disk full']);
  assert.equal(app.selectedSavedCustomer().city, 'Berlin');
  assert.equal(fields.buyer_city.value, 'Hamburg');
});

for (const action of ['save', 'delete', 'switch']) {
  test(`language switch cannot interrupt customer ${action}`, async () => {
    const editor = customerSwitchForm();
    const {app} = editor;
    let flushed = false;
    app.flushSellerSaves = async () => { flushed = true; return false; };
    const finish = holdCustomerAction(editor, action);
    await app.editorNavigation.switchLanguage('/lang/en');
    assert.equal(flushed, false);
    await finish();
  });
}

for (const autosaved of [false, true]) {
  test(`cancelling customer switch preserves edits ${autosaved ? 'after' : 'before'} autosave`, async () => {
    const {app, fields, prompts} = customerSwitchForm();
    fields.buyer_city.value = 'Hamburg';
    if (autosaved) await app.autosave.customer.save();
    else app.autosave.customer.schedule();
    await app.chooseCust(1);
    assert.equal(fields.buyer_name.value, 'A');
    assert.equal(fields.buyer_city.value, 'Hamburg');
    assert.equal(app.window.CUSTOMERS[0].city, 'Berlin');
    assert.equal(prompts.length, 1);
  });
}

test('discarding customer edits switches only after a warning and leaves saved data intact', async () => {
  const {app, fields, notice, prompts, answers} = customerSwitchForm();
  fields.buyer_city.value = 'Hamburg';
  await app.autosave.customer.save();
  answers.push('discard');
  await app.chooseCust(1);
  assert.equal(fields.buyer_name.value, 'B');
  assert.equal(fields.buyer_city.value, 'Leipzig');
  assert.equal(notice.hidden, true);
  await app.chooseCust(0);
  assert.equal(fields.buyer_city.value, 'Berlin');
  assert.equal(prompts.length, 1);
});

test('customer search text and unchanged legacy defaults do not trigger discard warnings', async () => {
  const {app, fields, prompts} = customerSwitchForm();
  app.window.CUSTOMERS[0].payment_term_days = '';
  fields.buyer_name.value = 'B';
  await app.chooseCust(1);
  assert.equal(fields.buyer_name.value, 'B');
  assert.equal(fields.buyer_city.value, 'Leipzig');
  assert.equal(prompts.length, 0);
});

test('switch waits for in-flight save and uses the saved data when returning', async () => {
  const {app, fields, prompts} = customerSwitchForm();
  fields.buyer_city.value = 'Hamburg';
  let finish;
  app.changeFetch = () => new Promise(resolve => { finish = resolve; });
  const saving = app.autosave.customer.save();
  await Promise.resolve();
  const switching = app.chooseCust(1);
  assert.equal(fields.buyer_name.value, 'A');
  finish({status: 200, json: async () => ({name: 'A', customer: {name: 'A', city: 'Hamburg', country: 'DE', payment_term_days: '14'}})});
  await saving;
  await switching;
  await app.chooseCust(0);
  assert.equal(fields.buyer_city.value, 'Hamburg');
  assert.equal(app.window.CUSTOMERS[0].items[0].description, 'Saved item');
  assert.equal(prompts.length, 0);
});

test('customer switch suppresses queued autosaves of discarded fields', async () => {
  const {app, fields, answers} = customerSwitchForm();
  fields.buyer_city.value = 'Hamburg';
  const finish = await holdCustomerWrite(app);
  answers.push('discard');
  const switching = app.chooseCust(1);
  await finish();
  await switching;
  assert.equal(fields.buyer_name.value, 'B');
  assert.equal(app.window.CUSTOMERS[0].city, 'Berlin');
});

test('customer switch keeps existing behavior when the experimental flag is off', async () => {
  const {app, fields, prompts} = customerSwitchForm();
  delete app.window.ChangeConfirmation;
  fields.buyer_city.value = 'Hamburg';
  await app.chooseCust(1);
  assert.equal(fields.buyer_name.value, 'B');
  assert.equal(prompts.length, 0);
});

test('new customer clears recipient details and restores defaults without changing saved customers', async () => {
  const {app, fields, notice, prompts} = customerSwitchForm();
  Object.assign(app.window.CUSTOMERS[0], {country: 'US', state: 'CA', payment_term_days: '30',
    vat_id: 'TEST123', address_line: 'Example Street 1', postcode: '90210', contact: 'Example Person',
    email: 'test@example.com', reference: 'OLD-ORDER'});
  app.fillCustomer(0);
  const before = JSON.stringify(app.window.CUSTOMERS);
  let term, stateUpdated = false, previewUpdated = false;
  app.setDueDateFromTerm = days => { term = days; };
  app.updateStateField = () => { stateUpdated = true; };
  app.schedulePreview = () => { previewUpdated = true; };
  notice.hidden = false;
  fields.buyer_vat_id.validationMessage = 'Old validation error';
  app.autosave.customer.schedule();
  app.changeFetch = () => { throw new Error('starting a customer must not save or delete anything'); };
  await app.chooseCust(null);
  for (const [name, field] of Object.entries(fields)) {
    assert.equal(field.value, name === 'buyer_country' ? 'DE' : name === 'buyer_payment_term_days' ? '14' : '');
    assert.equal(field.validationMessage, '');
  }
  assert.equal(fields.buyer_name.focused, true);
  assert.equal(notice.hidden, true);
  assert.equal(app.debounce, null);
  assert.equal(term, 14);
  assert.equal(stateUpdated, true);
  assert.equal(previewUpdated, true);
  assert.equal(prompts.length, 0);
  assert.equal(JSON.stringify(app.window.CUSTOMERS), before);
  await app.chooseCust(0);
  assert.equal(fields.buyer_name.value, 'A');
  assert.equal(fields.buyer_reference.value, 'OLD-ORDER');
});

test('saving after new customer creates another record instead of renaming the previous one', async () => {
  const {app, fields, save} = customerSwitchForm();
  const before = JSON.stringify(app.window.CUSTOMERS);
  await app.chooseCust(null);
  let requests = 0;
  app.changeFetch = () => { requests++; throw new Error('typing must not create a partial customer'); };
  for (const [field, value] of [['buyer_name', 'New'], ['buyer_name', 'New customer'], ['buyer_city', 'Hamburg']]) {
    fields[field].value = value;
    app.autosave.customer.schedule();
    await app.debounce();
  }
  assert.equal(requests, 0);
  assert.equal(JSON.stringify(app.window.CUSTOMERS), before);
  fields.buyer_name.value = 'New customer';
  fields.buyer_city.value = 'Hamburg';
  app.changeFetch = async (url, {body}) => {
    requests++;
    assert.equal(url, '/customers/save');
    assert.equal(body.get('prev_name'), '');
    assert.equal(body.get('buyer_name'), 'New customer');
    return {ok: true, status: 200, json: async () => ({ok: true, customers: [...app.window.CUSTOMERS,
      {name: 'New customer', city: 'Hamburg', country: 'DE', payment_term_days: '14'}]})};
  };
  await save();
  assert.equal(requests, 1);
  assert.equal(app.window.CUSTOMERS.length, 3);
  assert.equal(JSON.stringify(app.window.CUSTOMERS.slice(0, 2)), before);
  await app.chooseCust(0);
  assert.equal(fields.buyer_name.value, 'A');
  assert.equal(fields.buyer_city.value, 'Berlin');
});

test('a newly saved customer is protected when edited again', async () => {
  const {app, fields, notice, save} = customerSwitchForm();
  await app.chooseCust(null);
  fields.buyer_name.value = 'New customer';
  fields.buyer_city.value = 'Hamburg';
  app.changeFetch = async () => ({ok: true, status: 200, json: async () => ({ok: true, customers: [
    ...app.window.CUSTOMERS, {name: 'New customer', city: 'Hamburg'},
  ]})});
  await save();
  fields.buyer_city.value = 'Berlin';
  let requests = 0;
  app.changeFetch = async (url, {body}, interactive) => {
    requests++;
    assert.equal(body.get('prev_name'), 'New customer');
    assert.equal(interactive, false);
    return {status: 428, json: async () => ({ok: false})};
  };
  await app.autosave.customer.save();
  assert.equal(requests, 1);
  assert.equal(notice.hidden, false);
  assert.equal(app.window.CUSTOMERS.at(-1).city, 'Hamburg');
});

test('editing a new name during its first save keeps the submitted customer identity', async () => {
  const {app, fields, save} = customerSwitchForm();
  await app.chooseCust(null);
  fields.buyer_name.value = 'New customer';
  let finish;
  app.changeFetch = () => new Promise(resolve => { finish = resolve; });
  const saving = save();
  await Promise.resolve();
  fields.buyer_name.value = 'Renamed customer';
  finish({ok: true, json: async () => ({ok: true, customers: [...app.window.CUSTOMERS, {name: 'New customer'}]})});
  await saving;
  assert.equal(vm.runInContext('lastSavedCustomerName', app), 'New customer');
  assert.equal(fields.buyer_name.value, 'Renamed customer');
  assert.equal(app.customerHasUnsavedChanges(true), true);
});

for (const confirmations of [false, true]) {
  test(`new customer protects unsaved names, confirmations=${confirmations}`, async () => {
    const {app, fields, prompts, answers} = customerSwitchForm();
    if (!confirmations) delete app.window.ChangeConfirmation;
    fields.buyer_name.value = 'Unsaved name';
    await app.chooseCust(null);
    assert.equal(fields.buyer_name.value, 'Unsaved name');
    assert.equal(fields.buyer_city.value, 'Berlin');
    assert.equal(prompts.length, 1);
    answers.push('discard');
    await app.chooseCust(null);
    assert.equal(fields.buyer_name.value, '');
    assert.equal(fields.buyer_city.value, '');
    assert.equal(app.window.CUSTOMERS[0].name, 'A');
  });
}

test('new customer waits for an in-flight save and cannot inherit its identity', async () => {
  const {app, fields} = customerSwitchForm();
  delete app.window.ChangeConfirmation;
  let finish;
  app.changeFetch = () => new Promise(resolve => { finish = resolve; });
  const saving = app.autosave.customer.save();
  await Promise.resolve();
  const resetting = app.chooseCust(null);
  assert.equal(fields.buyer_name.value, 'A');
  finish({status: 200, json: async () => ({name: 'A', customer: app.window.CUSTOMERS[0]})});
  await saving;
  await resetting;
  assert.equal(fields.buyer_name.value, '');
  assert.equal(vm.runInContext('lastSavedCustomerName', app), '');
});

test('new customer suppresses queued saves of discarded changes', async () => {
  const {app, fields, answers} = customerSwitchForm();
  fields.buyer_city.value = 'Hamburg';
  const finish = await holdCustomerWrite(app);
  answers.push('discard');
  const resetting = app.chooseCust(null);
  await finish();
  await resetting;
  assert.equal(fields.buyer_name.value, '');
  assert.equal(app.window.CUSTOMERS[0].city, 'Berlin');
});

test('new customer cannot interrupt an explicit customer save', async () => {
  const {app, fields, prompts, buttons, save} = customerSwitchForm();
  fields.buyer_city.value = 'Hamburg';
  let finish;
  app.changeFetch = () => new Promise(resolve => { finish = resolve; });
  const saving = save();
  await Promise.resolve();
  assert.equal(buttons['cust-new-btn'].disabled, true);
  await app.chooseCust(null);
  assert.equal(fields.buyer_name.value, 'A');
  assert.equal(prompts.length, 0);
  finish({ok: true, json: async () => ({ok: true, customers: [{name: 'A', city: 'Hamburg'}]})});
  await saving;
  assert.equal(buttons['cust-new-btn'].disabled, false);
});

test('customer save is disabled until fields change and disabled again when changes are reverted', () => {
  const {app, fields, buttons} = customerSwitchForm();
  assert.equal(buttons['cust-save-btn'].disabled, true);
  assert.equal(buttons['cust-delete-btn'].disabled, false);
  assert.equal(buttons['cust-new-btn'].disabled, false);
  fields.buyer_city.value = 'Hamburg';
  app.updateCustomerActions();
  assert.equal(buttons['cust-save-btn'].disabled, false);
  fields.buyer_city.value = 'Berlin';
  app.updateCustomerActions();
  assert.equal(buttons['cust-save-btn'].disabled, true);
  fields.buyer_name.value = 'Renamed';
  app.updateCustomerActions();
  assert.equal(buttons['cust-save-btn'].disabled, false);
  fields.buyer_name.value = ' ';
  app.updateCustomerActions();
  assert.equal(buttons['cust-save-btn'].disabled, true);
});

test('new customer cannot be deleted and needs a name before saving', async () => {
  const {app, fields, buttons, click} = customerSwitchForm();
  await app.chooseCust(null);
  assert.equal(buttons['cust-save-btn'].disabled, true);
  assert.equal(buttons['cust-delete-btn'].disabled, true);
  fields.buyer_city.value = 'Hamburg';
  app.updateCustomerActions();
  assert.equal(buttons['cust-save-btn'].disabled, true);
  fields.buyer_name.value = 'B'; // A matching typed name is not a selected saved record.
  app.updateCustomerActions();
  assert.equal(buttons['cust-save-btn'].disabled, false);
  assert.equal(buttons['cust-delete-btn'].disabled, true);
  app.changeFetch = () => { throw new Error('an unsaved customer must not be deleted'); };
  await click('cust-delete-btn');
});

test("an open customer menu cannot select a different record after deletion", async () => {
  const {app, click, fields} = customerSwitchForm();
  const next = app.window.CUSTOMERS[1];
  app.changeFetch = async () => ({ok: true, json: async () => ({ok: true, customers: [next]})});
  const removing = click("cust-delete-btn");
  const menu = app.customerChoices({value: ""});
  assert.equal(menu.options[0].label, "A");
  await removing;
  await menu.choose(0);
  assert.equal(fields.buyer_name.value, "");
  assert.equal(app.selectedSavedCustomer(), null);
  await menu.choose(1);
  assert.equal(fields.buyer_name.value, "B");
});

test("customer selection leaves a new name typed while waiting for autosave intact", async () => {
  const {app, fields, prompts} = customerSwitchForm();
  const finish = await holdCustomerWrite(app);
  const switching = app.chooseCust(1);
  fields.buyer_name.value = "After the click";
  await finish();
  await switching;
  assert.equal(fields.buyer_name.value, "After the click");
  assert.equal(app.selectedSavedCustomer().name, "A");
  assert.equal(prompts.length, 0);
  assert.equal(app.customerActionPending(), false);
});

test("a customer renamed during autosave cannot be deleted under the stale name", async () => {
  const {app, click, fields} = customerSwitchForm();
  let finish;
  const calls = [];
  fields.buyer_name.value = "Renamed";
  app.changeFetch = url => {
    calls.push(url);
    return new Promise(resolve => { finish = resolve; });
  };
  const saving = app.autosave.customer.save();
  await Promise.resolve();
  const removing = click("cust-delete-btn");
  finish({status: 200, json: async () => ({name: "Renamed", customer: {name: "Renamed", city: "Berlin"}})});
  await saving;
  await removing;
  assert.deepEqual(calls, ["/customers/autosave"]);
  assert.equal(app.selectedSavedCustomer().name, "Renamed");
  assert.equal(fields.buyer_name.value, "Renamed");
  assert.equal(app.customerActionPending(), false);
});

test("a failed manual customer response never replaces the list or leaves a pending action", async () => {
  const {app, save, fields, buttons} = customerSwitchForm();
  const errors = [];
  app.window.EditorNotifications.error = message => errors.push(message);
  fields.buyer_city.value = "New city";
  app.changeFetch = async () => ({ok: false, json: async () => ({ok: true, message: "Failed", customers: []})});
  await save();
  assert.equal(app.selectedSavedCustomer().city, "Berlin");
  assert.equal(fields.buyer_city.value, "New city");
  assert.equal(buttons["cust-save-btn"].disabled, false);
  assert.deepEqual(errors, ["Failed"]);
});

test('deleting targets the selected record, and cancelling leaves customers and fields intact', async () => {
  const {app, fields, buttons, click} = customerSwitchForm();
  fields.buyer_name.value = 'B';
  fields.buyer_city.value = 'Unsaved city';
  const before = JSON.stringify(app.window.CUSTOMERS);
  let requests = 0;
  app.changeFetch = async (url, {body}) => {
    requests++;
    assert.equal(url, '/customers/delete');
    assert.equal(body.get('buyer_name'), 'A');
    assert.equal(buttons['cust-save-btn'].disabled, true);
    assert.equal(buttons['cust-new-btn'].disabled, true);
    throw Object.assign(new Error('Cancelled'), {name: 'AbortError'});
  };
  await click('cust-delete-btn');
  assert.equal(requests, 1);
  assert.equal(JSON.stringify(app.window.CUSTOMERS), before);
  assert.equal(fields.buyer_name.value, 'B');
  assert.equal(fields.buyer_city.value, 'Unsaved city');
  assert.equal(buttons['cust-save-btn'].disabled, false);
  assert.equal(buttons['cust-delete-btn'].disabled, false);
});

test('without the confirmation feature, customer deletion still opens a named confirmation first', async () => {
  const {app, fields, click, deleteModal, deleteMessage} = customerSwitchForm();
  delete app.window.ChangeConfirmation;
  fields.buyer_name.value = 'B';
  let requests = 0;
  app.changeFetch = async () => { requests++; return {json: async () => ({ok: false})}; };
  await click('cust-delete-btn');
  assert.equal(requests, 0);
  assert.equal(deleteModal.hidden, false);
  assert.equal(deleteMessage.textContent, 'Delete A and saved items?');
  await click('cust-delete-cancel');
  assert.equal(deleteModal.hidden, true);
  await click('cust-delete-confirm');
  assert.equal(requests, 0);
});

test("export errors reveal hidden fields, retain values, and clear only their own hint", () => {
  const app = loadApp();
  const hints = [];
  const classes = new Set();
  const label = {appendChild(hint) { hints.push(hint); }, classList: {
    add(value) { classes.add(value); }, remove(value) { classes.delete(value); },
  }};
  const extra = {hidden: true};
  const add = {hidden: false};
  const head = {insertAdjacentElement(where, hint) {
    assert.equal(where, "afterend");
    hints.push(hint);
  }};
  const details = {open: false};
  const attributes = {"aria-describedby": "existing-help"};
  const input = {
    value: "100 EUR", listeners: {}, focused: false, scrolled: false,
    closest(selector) { return selector === "label" ? label : selector === ".extra-row" ? extra
      : selector === "details" ? details : selector === ".position"
        ? {querySelector: key => key === ".position-head" ? head : add} : null; },
    getAttribute(key) { return attributes[key] || null; },
    setAttribute(key, value) { attributes[key] = value; },
    removeAttribute(key) { delete attributes[key]; },
    addEventListener(event, callback) { this.listeners[event] = callback; },
    focus() { this.focused = true; }, scrollIntoView() { this.scrolled = true; },
  };
  app.document.querySelectorAll = () => [{}, input];
  app.document.createElement = () => ({remove() { this.removed = true; }});
  app.document.getElementById = id => hints.find(hint => hint.id === id);
  app.showInvoiceInputErrors([{field: "item_discount", index: 1, message: "Enter a valid number"}]);
  assert.equal(input.value, "100 EUR");
  assert.equal(extra.hidden, false);
  assert.equal(add.hidden, true);
  assert.equal(details.open, true);
  assert.equal(input.focused && input.scrolled, true);
  assert.equal(attributes["aria-invalid"], "true");
  assert.equal(attributes["aria-describedby"], "existing-help invoice-input-error-item_discount-1");
  assert.equal(hints[0].textContent, "Enter a valid number");
  input.listeners.input();
  assert.equal(hints[0].removed, true);
  assert.equal(attributes["aria-describedby"], "existing-help");
  assert.equal(attributes["aria-invalid"], undefined);
  assert.equal(classes.size, 0);
});

for (const mode of ['customer', 'template', 'correction', 'revision']) {
  for (const empty of [false, true]) {
    test(`buyer fields are complete and clear stale values: ${mode}, empty=${empty}`, () => {
      const app = loadApp();
      const buyer = empty ? {name: 'New client'} : {
        name: 'Example Inc', contact: 'Accounts', address_line: '1 Test St', postcode: '10001',
        city: 'New York', state: 'NY', country: 'US', vat_id: 'TEST-ID', email: 'accounts@example.org',
        reference: 'ROUTING', payment_term_days: '30',
      };
      const names = ['name', 'contact', 'address_line', 'postcode', 'city', 'state', 'country',
        'vat_id', 'email', 'reference', 'payment_term_days'];
      const fields = Object.fromEntries(names.map(name => ['buyer_' + name, {value: 'stale'}]));
      fields.order_reference = {value: 'INVOICE-PO'};
      const form = {querySelector: selector => fields[selector.match(/name="([^"]+)"/)?.[1]] || null};
      app.document.querySelector = form.querySelector;
      app.document.getElementById = id => id === 'invoice-form' ? form : null;
      app.setOrderReferenceVisible = app.updateCustomerActions = () => {};
      let state, term;
      app.updateStateField = value => { state = value; };
      app.setDueDateFromTerm = value => { term = value; };
      app.window.CORRECTION_SOURCE = mode === 'correction' ? 'original.pdf' : null;
      app.window.REVISION_TICKET = mode === 'revision' ? 'ticket' : null;
      app.window.CUSTOMERS = [buyer];
      if (mode === 'customer') {
        app.fillCustomer(0);
      } else {
        app.window.DRAFT = {buyer, invoice: {order_reference: 'INVOICE-PO'}};
        app.restoreForm(form);
      }
      for (const name of names) {
        let expected = buyer[name] || '';
        if (name === 'country' && empty) expected = 'DE';
        if (name === 'payment_term_days' && mode === 'customer') expected = empty ? 14 : 30;
        assert.equal(fields['buyer_' + name].value, expected, name);
      }
      assert.equal(state, buyer.state);
      assert.equal(fields.order_reference.value, 'INVOICE-PO');
      assert.equal(vm.runInContext('lastSavedCustomerName', app), buyer.name);
      const expectedTerm = mode === 'customer' ? (empty ? 14 : 30)
        : mode === 'template' && !empty ? 30 : undefined;
      assert.equal(term, expectedTerm);
    });
  }
}

for (const edit of ["none", "save", "fail"]) {
  test("archive waits for late seller changes while draining customer writes: " + edit, async () => {
    const {app, fields, revision} = masterForm();
    app.invoiceHasContent = () => false;
    app.setTimeout = () => 1;
    app.clearTimeout = () => {};
    let release;
    const customer = new Promise(resolve => { release = resolve; });
    app.autosave.customer.pending = () => customer;
    const events = [];
    app.changeFetch = async (url, {body}, interactive) => {
      events.push([body.get("name"), interactive]);
      return {ok: edit !== "fail", headers: {get: () => "saved"}};
    };
    app.window.location = {assign: url => events.push(url)};
    const loading = app.editorNavigation.loadArchiveInvoice("navigate");
    await new Promise(resolve => setImmediate(resolve));
    assert.deepEqual(events, []);
    if (edit !== "none") {
      fields.name = "Late edit";
      app.autosave.seller.schedule();
    }
    release();
    await loading;
    const expected = edit === "none" ? [] : [["Late edit", true]];
    if (edit !== "fail") expected.push("navigate");
    assert.deepEqual(events, expected);
    assert.equal(revision.value, edit === "save" ? "saved" : "initial");
  });
}

test("a missing seller revision blocks navigation without losing the revision for a retry", async () => {
  const {app, revision} = masterForm();
  const revisions = [];
  app.fetch = async (url, {body}) => {
    revisions.push(body.get("seller_revision"));
    return {ok: true, headers: {get: () => revisions.length === 1 ? null : "saved"}};
  };
  assert.equal(await app.flushSellerSaves(), false);
  assert.equal(revision.value, "initial");
  assert.equal(await app.flushSellerSaves(), true);
  assert.deepEqual(revisions, ["initial", "initial"]);
  assert.equal(revision.value, "saved");
});

test("customer write errors preserve the draft and leave the queue usable", async () => {
  const {app, fields} = customerSwitchForm();
  fields.buyer_city.value = "Hamburg";
  let errors = 0;
  app.window.EditorNotifications.error = () => { errors++; };
  app.changeFetch = () => { throw new TypeError("Connection failed"); };
  await app.autosave.customer.save();
  app.changeFetch = async () => ({status: 200, json: async () => { throw new SyntaxError(); }});
  await app.autosave.customer.save();
  assert.equal(errors, 2);
  assert.equal(app.selectedSavedCustomer().city, "Berlin");
  assert.equal(fields.buyer_city.value, "Hamburg");
  app.changeFetch = async () => ({status: 200, json: async () => ({name: "A", customer: {city: "Hamburg"}})});
  await app.autosave.customer.save();
  assert.equal(app.selectedSavedCustomer().city, "Hamburg");
  assert.equal(errors, 2);
});

test("opening the archive flushes a seller edit still waiting on its timer", async () => {
  const {app, revision} = masterForm();
  app.invoiceHasContent = () => false;
  const timers = new Set();
  app.setTimeout = fn => { timers.add(fn); return fn; };
  app.clearTimeout = fn => timers.delete(fn);
  app.fetch = async () => ({ok: true, headers: {get: () => "confirmed"}});
  app.autosave.seller.schedule();
  assert.equal(timers.size, 1);
  let onNavigate;
  app.window.location = {assign() { onNavigate = revision.value; }};
  await app.editorNavigation.loadArchiveInvoice("/archive");
  assert.equal(onNavigate, "confirmed");
  assert.equal(timers.size, 0);
});

test("even with editable settings, an archived revision or retired issuer cannot write master data", async () => {
  for (const flag of ["REVISION_TICKET", "ISSUER_RETIRED"]) {
    const {app, revision} = masterForm();
    app.window[flag] = flag === "REVISION_TICKET" ? "ticket" : true;
    let requests = 0;
    app.fetch = async () => { requests++; return {ok: true, headers: {get: () => "unexpected"}}; };
    assert.equal(await app.flushSellerSaves(), true);
    assert.equal(requests, 0);
    assert.equal(revision.value, "initial");
  }
});

test("a queued customer edit uses the confirmed name and its own snapshot of buyer fields", async () => {
  const {app, fields} = customerSwitchForm();
  app.window.ISSUER_SCOPE = "original-folder";
  const requests = [];
  app.changeFetch = async (url, {body}, interactive) => {
    requests.push({url, fields: Object.fromEntries(body), interactive});
    const name = body.get("buyer_name");
    return {status: 200, json: async () => ({name, customer: {name, city: body.get("buyer_city")}})};
  };
  fields.buyer_name.value = "Studio";
  const first = app.autosave.customer.save();
  fields.buyer_city.value = "Hamburg";
  const second = app.autosave.customer.save();
  fields.buyer_city.value = "Bonn";
  await Promise.all([first, second]);
  const buyer = Object.fromEntries(Object.entries(fields).map(([name, field]) => [name, field.value]));
  const expected = (prev_name, buyer_city) => ({
    url: "/customers/autosave", interactive: false,
    fields: {...buyer, buyer_city, prev_name, data_scope: "original-folder"},
  });
  assert.deepEqual(requests, [expected("A", "Berlin"), expected("Studio", "Hamburg")]);
  assert.equal(app.selectedSavedCustomer().city, "Hamburg");
  assert.equal(fields.buyer_city.value, "Bonn");
  assert.equal(app.window.CUSTOMERS.length, 2);
});

test("a missing editor dependency leaves the language draft available on reload", () => {
  for (const missing of ["InvoiceCalc", "InvoiceItems", "EditorAutosave", "EditorExport", "EditorNavigation", "EditorCustomers", "EditorAccounts", "EditorFormat"]) {
    const key = "erechnung:lang:legacy:default";
    const draft = JSON.stringify({buyer_name: ["Studio Nord"]});
    const storage = new Map([[key, draft], [key + ":target", "#draft-once"]]);
    assert.throws(() => loadApp(context => {
      delete context[missing];
      delete context.window[missing];
      context.window.location = {hash: "#draft-once", pathname: "/", search: ""};
      context.window.history = {replaceState() {}};
      context.sessionStorage = {getItem: k => storage.get(k) ?? null, removeItem: k => storage.delete(k)};
    }), /Missing invoice editor module/);
    assert.equal(storage.get(key), draft);
    assert.equal(storage.get(key + ":target"), "#draft-once");
  }
});
