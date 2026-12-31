const test = require("node:test");
const assert = require("node:assert/strict");
const {loadApp} = require("./editor_fixture.js");

// Exercise actual submit and navigation listeners, including coexistence
// with other editor actions that can also submit a form.
function editor() {
  const navigation = new EventTarget();
  const frames = [];
  const app = loadApp(context => {
    context.window.navigation = navigation;
    context.requestAnimationFrame = fn => frames.push(fn);
    context.URLSearchParams = URLSearchParams;
  });
  const calls = [];
  const generate = {disabled: false, hasAttribute: () => false};
  const form = {
    id: "invoice-form", action: "/generate?issuer=studio", matches: () => false,
    addEventListener() {}, querySelector: () => null, querySelectorAll: () => [],
    reportValidity: () => true, submit: () => calls.push("post"),
  };
  const nodes = {"invoice-form": form, "generate-btn": generate};
  app.document.getElementById = id => nodes[id] || null;
  app.autosave.seller.save = async () => { calls.push("save"); return true; };
  app.preview.update = () => calls.push("refresh");
  app.window.EditorNotifications.error = message => calls.push(["error", message]);

  async function submit(submitter = generate) {
    let prevented = false;
    const event = {target: form, submitter, preventDefault() { prevented = true; }};
    const results = app.document.listeners.submit.map(listener => listener(event));
    // Browsers take the default action before awaiting any asynchronous handler.
    const cancelled = prevented;
    await Promise.all(results);
    return cancelled;
  }
  function navigate(sourceElement) {
    const controller = new AbortController();
    navigation.dispatchEvent(Object.assign(new Event("navigate"), {
      signal: controller.signal, sourceElement, formData: sourceElement ? {} : null,
    }));
    return controller;
  }
  return {app, calls, form, generate, nodes, submit, navigate, frames};
}

test("explicit form actions keep their own submission and recovery works without the dialog script", async () => {
  const {calls, submit, generate} = editor();
  for (const name of ["_review_pending", "customer"]) {
    assert.equal(await submit({name, hasAttribute: key => key === "formaction"}), false);
  }
  assert.deepEqual(calls, []);
  assert.equal(generate.disabled, false);
});

test("recovery waits for the current write and sends only the context of the pending invoice", async () => {
  const {app, calls, form, nodes, submit} = editor();
  const context = {
    issuer: "studio", data_scope: "folder", output_scope: "out", correction_source: "first.pdf",
    doc_type: "384", correction_revision: "earlier", revision_ticket: "ticket",
  };
  const fields = {...context, number: "NEW", buyer_name: "Unrelated draft", unit_price: "10"};
  form.elements = {namedItem: name => name in fields ? {value: fields[name]} : null};
  const button = {name: "_review_pending", hasAttribute: () => true};
  let finish;
  const saving = new Promise(resolve => { finish = resolve; });
  app.autosave.seller.pending = () => saving;
  app.window.EditorDrafts.prepareExport = () => calls.push("consume draft");
  app.document.createElement = () => ({setAttribute() {}});
  let message;
  const recovery = nodes["export-recovery"] = {hidden: false, after: notice => { message = notice; }};
  app.window.ChangeConfirmation = {fetch: async (url, {method, body}) => {
    calls.push([url, method, Object.fromEntries(body)]);
    return {ok: true, json: async () => ({
      ok: true, message: "Recovered", ref_invoices: [{number: "OLD"}], used_numbers: ["OLD"],
    })};
  }};
  const pending = submit(button);
  assert.equal(button.disabled, true);
  assert.equal(app.editorActionPending(), true);
  assert.equal(await submit(), true);
  assert.equal(await submit(button), true);
  assert.deepEqual(calls, []);
  finish(false); // The interrupted export can itself be blocking that save.
  assert.equal(await pending, true);
  assert.deepEqual(calls, [[form.action, "POST", {_review_pending: "1", ...context}], "refresh"]);
  assert.equal(message.textContent, "Recovered");
  assert.deepEqual(app.window.USED_NUMBERS, ["OLD"]);
  assert.equal(app.window.REF_INVOICES[0].number, "OLD");
  assert.equal(recovery.hidden, true);
  assert.equal(button.disabled, false);
  assert.equal(app.editorActionPending(), false);
});

for (const superseded of [false, true]) {
  test("interrupted POST unlocks once without replaying it, superseded=" + superseded, async () => {
    const {app, calls, form, generate, submit, navigate, frames} = editor();
    assert.equal(await submit(), true);
    assert.equal(generate.disabled, true);
    assert.equal(app.editorActionPending(), false);
    assert.equal(await submit(), true);
    const post = navigate(form);
    if (superseded) navigate(null);
    post.abort();
    assert.equal(generate.disabled, false);
    assert.deepEqual(calls, ["save", "post"]);
    frames.forEach(run => run());
    if (!superseded) assert.deepEqual(calls, ["save", "post", "refresh"]);
    else assert.deepEqual(calls, ["save", "post"]);
    assert.equal(await submit(), true);
    assert.deepEqual(calls.slice(-2), ["save", "post"]);
    assert.equal(calls.filter(action => action === "post").length, 2);
  });
}

test("aborting an unrelated navigation cannot enable a second export", async () => {
  const {calls, generate, submit, navigate} = editor();
  assert.equal(await submit(), true);
  navigate(null).abort();
  assert.equal(await submit(), true);
  assert.equal(generate.disabled, true);
  assert.deepEqual(calls, ["save", "post"]);
});

test("an exception before the POST restores editing and allows an explicit retry", async () => {
  const {app, calls, form, generate, submit} = editor();
  const post = form.submit;
  form.submit = () => { throw new Error("Cannot submit"); };
  assert.equal(await submit(), true);
  assert.deepEqual(calls, ["save", ["error", undefined], "refresh"]);
  assert.equal(generate.disabled, false);
  assert.equal(app.editorActionPending(), false);
  form.submit = post;
  assert.equal(await submit(), true);
  assert.deepEqual(calls.slice(-2), ["save", "post"]);
});

test("a preview failure after the POST never requests a second export", async () => {
  const {app, calls, generate, submit} = editor();
  app.window.MSG_PREVIEW_STALE = "Preview out of date";
  app.preview.handOff = () => { throw new Error("Preview unavailable"); };
  assert.equal(await submit(), true);
  assert.equal(generate.disabled, true);
  assert.equal(await submit(), true);
  assert.deepEqual(calls, ["save", "post", ["error", "Preview out of date"]]);
});

test("an unreadable review response keeps the draft intact and allows another review", async () => {
  const {app, calls, form, nodes, submit} = editor();
  const button = {name: "_review_pending", hasAttribute: () => true};
  form.elements = {namedItem: () => null};
  const recovery = nodes["export-recovery"] = {hidden: false};
  let requests = 0;
  app.window.ChangeConfirmation = {fetch: async () => {
    requests++;
    return {ok: false, json: async () => { throw new SyntaxError("Invalid response"); }};
  }};
  app.window.EditorDrafts.prepareExport = () => calls.push("consume draft");
  assert.equal(await submit(button), true);
  assert.deepEqual(calls, [["error", undefined], "refresh"]);
  assert.equal(recovery.hidden, false);
  assert.equal(button.disabled, false);
  assert.equal(app.editorActionPending(), false);
  assert.equal(requests, 1);
  assert.equal(await submit(button), true);
  assert.equal(requests, 2);
});

test("dismissing a deferred update notice during a save cancels only the current export", async () => {
  const {app, calls, generate, nodes, submit} = editor();
  const notice = nodes["update-details"] = new EventTarget();
  app.window.UpdateChecks = {confirmExport: async () => { calls.push("checked"); return true; }};
  const pending = submit();
  notice.dispatchEvent(new Event("cancel"));
  await pending;
  assert.equal(generate.disabled, false);
  assert.deepEqual(calls, ["save", "refresh"]);
  await submit();
  assert.deepEqual(calls, ["save", "refresh", "save", "checked", "post"]);
});

test("replacing a seller write during notice confirmation requires a fresh export", async () => {
  const {app, calls, generate, submit} = editor();
  app.window.MSG_EXPORT_CHANGED = "changed";
  app.window.UpdateChecks = {confirmExport: async () => {
    const saved = Promise.resolve(true);
    app.autosave.seller.pending = () => saved;
    return true;
  }};
  await submit();
  assert.equal(generate.disabled, false);
  assert.deepEqual(calls, ["save", ["error", "changed"], "refresh"]);
});
