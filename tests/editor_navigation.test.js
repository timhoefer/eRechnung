const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function setup(UpdateChecks) {
  const events = [];
  const select = {value: "second"};
  const window = {
    UpdateChecks,
    EditorNotifications: {error: message => events.push(message)},
    EditorDialogs: {confirm: async () => true},
    ISSUER_ID: "first", MSG_NAVIGATION_CHANGED: "changed",
    location: {assign: url => events.push(url)},
  };
  const document = {
    getElementById: id => id === "issuer-select" ? select : null,
    querySelector: () => null,
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../static/editor_navigation.js"), "utf8"), {window, document});
  const state = {invoice: "old", seller: "before", busy: false, draft: null};
  const navigation = window.EditorNavigation.create({
    busy: () => state.busy,
    hasContent: () => false,
    snapshot: () => state.invoice,
    sellerSnapshot: () => state.seller,
    flush: () => new Promise(resolve => { state.finish = resolve; }),
    saveDraft() { state.draft = state.invoice; return "#saved"; },
    settings: () => ({open: false}),
    preview: {cancel: () => events.push("pause"), update: () => events.push("resume")},
    handOff: () => events.push("handoff"),
    onError: error => events.push(error.message),
  });
  return {events, state, navigation, select};
}

test("a failed pending preference keeps the current issuer selected", async () => {
  let resolveSave;
  const {events, state, navigation, select} = setup({
    waitForPreference: () => new Promise(resolve => { resolveSave = resolve; }),
  });
  const switching = navigation.switchIssuer({id: "issuer-switch-form", submit: () => events.push("submit")});
  assert.equal(navigation.pending, true);
  assert.equal(select.disabled, true);
  assert.equal(state.finish, undefined);
  resolveSave(false);
  await switching;
  assert.equal(navigation.pending, false);
  assert.equal(select.disabled, false);
  assert.equal(select.value, "first");
  assert.deepEqual(events, []);
});

for (const action of ["cancel", "reopen", "rename", "detach"]) {
  test("issuer creation checks the original dialog after saving: " + action, async () => {
    const {events, state, navigation} = setup();
    const dialog = Object.assign(new EventTarget(), {open: true, close() { this.open = false; }});
    const label = {value: "Studio"};
    const form = {
      id: "issuer-create-form", isConnected: true, closest: () => dialog,
      elements: {namedItem: () => label}, submit: () => events.push(label.value),
    };
    const creating = navigation.switchIssuer(form);
    if (action === "rename") label.value = "Studio II";
    if (action === "detach") form.isConnected = false;
    if (action === "cancel") dialog.open = false;
    if (action === "reopen") dialog.dispatchEvent(new Event("close"));
    state.finish(true);
    await creating;
    assert.deepEqual(events, action === "rename" ? ["changed"] : []);
    assert.equal(navigation.pending, false);
    dialog.open = form.isConnected = true;
    const retry = navigation.switchIssuer(form);
    state.finish(true);
    await retry;
    assert.equal(events.at(-1), label.value);
    assert.equal(dialog.open, false);
  });
}

test("a language switch excludes competing navigations but keeps late edits in the draft", async () => {
  const {events, state, navigation, select} = setup();
  const switching = navigation.switchLanguage("/lang/en");
  const save = state.finish;
  assert.equal(navigation.switchingLanguage, true);
  await navigation.loadArchiveInvoice("/archive");
  await navigation.switchIssuer({id: "issuer-switch-form"});
  assert.equal(select.value, "first");
  assert.equal(state.finish, save);
  state.invoice = "new";
  save(true);
  await switching;
  assert.equal(state.draft, "new");
  assert.equal(navigation.pending, false);
  assert.deepEqual(events, ["pause", "/lang/en#saved", "handoff"]);
});

test("a customer action started during saving blocks a language handoff and restores the preview", async () => {
  const {events, state, navigation} = setup();
  const switching = navigation.switchLanguage("/lang/de");
  state.busy = true;
  state.finish(true);
  await switching;
  assert.equal(state.draft, null);
  assert.equal(navigation.pending, false);
  assert.deepEqual(events, ["pause", "resume"]);
});

test("an archive lookup failure releases the lock and a retry loads only the new destination", async () => {
  const {events, state, navigation} = setup();
  const first = navigation.loadArchiveInvoice(async () => { throw new Error("failed"); });
  state.finish(true);
  await first;
  assert.equal(navigation.pending, false);
  const retry = navigation.loadArchiveInvoice(async () => "/revision");
  state.finish(true);
  await retry;
  assert.deepEqual(events, ["failed", "/revision"]);
});
