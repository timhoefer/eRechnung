const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function loadApp(navigation) {
  const elements = {};
  const document = {
    querySelector: () => null,
    querySelectorAll: () => [],
    getElementById: (id) => elements[id] || null,
    addEventListener: () => {},
    body: { classList: { add() {}, remove() {} } },
  };
  const context = vm.createContext({
    document,
    window: Object.assign(new EventTarget(), {navigation, MSG_LIVE_PREVIEW: "Live preview"}),
    sessionStorage: { getItem: () => null },
    InvoiceCalc: require("../static/calc.js"),
    InvoiceItems: require("../static/invoice_items.js"),
    AbortController,
    requestAnimationFrame: setImmediate,
    URLSearchParams,
    FormData: class extends URLSearchParams {},
    setTimeout: () => 1,
    clearTimeout() {},
  });
  for (const name of ["editor_dialogs.js", "editor_dropdowns.js", "editor_notifications.js"]) {
    vm.runInContext(fs.readFileSync(path.join(__dirname, "../static", name), "utf8"), context);
  }
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../static/invoice_draft.js"), "utf8"), context);
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../static/app.js"), "utf8"), context);
  const frame = () => ({
    dataset: {}, style: {}, srcdoc: "Live invoice HTML",
    parentElement: { style: {}, parentElement: { clientWidth: 400 } },
    removeAttribute(name) { delete this[name]; },
  });
  elements["preview-frame"] = frame();
  elements["drawer-frame"] = frame();
  elements["preview-drawer"] = { hidden: true };
  elements["preview-label"] = { textContent: "Live preview" };
  elements["preview-pages-hint"] = { hidden: false, textContent: "Multiple pages" };
  return { app: context, elements };
}

test("returning to displayed A cancels a late B and failed previews are retried", async () => {
  const {app, elements} = loadApp();
  const form = elements["invoice-form"] = {note: "A"};
  const frame = elements["preview-frame"];
  app.window.PREVIEW_URL = "/preview-html";
  app.window.MSG_PREVIEW_STALE = "Out of date";
  const requests = [];
  app.fetch = (url, options) => new Promise(resolve => requests.push({options, resolve}));
  const finish = async (index, ok, html) => {
    requests[index].resolve({ok, text: async () => html});
    await new Promise(resolve => setImmediate(resolve));
  };
  app.updatePreview();
  await finish(0, true, "Preview A");
  assert.equal(frame.srcdoc, "Preview A");
  form.note = "B";
  app.updatePreview();
  form.note = "A";
  app.updatePreview();
  assert.equal(requests.length, 2);
  assert.ok(requests[1].options.signal.aborted);
  await finish(1, true, "Preview B");
  assert.equal(frame.srcdoc, "Preview A");
  form.note = "C";
  app.updatePreview();
  await finish(2, false, "HTTP error");
  assert.equal(frame.srcdoc, "Preview A");
  assert.equal(elements["preview-label"].textContent, "Out of date");
  app.updatePreview();
  await finish(3, true, "Preview C");
  assert.equal(frame.srcdoc, "Preview C");
  assert.equal(elements["preview-label"].textContent, "Live preview");
});

test("committing an already previewed value on blur keeps the live title during export", async () => {
  const {app, elements} = loadApp();
  elements["invoice-form"] = {note: "A"};
  app.window.PREVIEW_URL = "/preview-html";
  app.window.MSG_PREVIEW_PAUSED = "Preview paused";
  app.fetch = async () => ({ok: true, text: async () => "Preview A"});
  app.updatePreview();
  await new Promise(resolve => setImmediate(resolve));
  // The change event on blur queues the same draft even after a successful input preview.
  app.schedulePreview();
  app.cancelLivePreview();
  app.previewHandedOff();
  assert.equal(elements["preview-label"].textContent, "Live preview");
});

test("a design saved during language switch reaches the preview after a silent cancellation", async () => {
  const {app, elements} = loadApp();
  const form = elements["invoice-form"] = {design_revision: "before"};
  app.window.PREVIEW_URL = "/preview-html";
  app.window.MSG_PREVIEW_PAUSED = "Preview paused";
  app.window.location = {assign() {}};
  app.saveNavigationDraft = () => "#draft";
  app.fetch = async (_, {body}) => ({ok: true, text: async () => body.get("design_revision")});
  app.updatePreview();
  await new Promise(resolve => setImmediate(resolve));
  app.flushSellerSaves = async () => {
    form.design_revision = "after";
    app.updatePreview(true);
    return true;
  };
  await app.switchLanguage("/setlang/en");
  assert.equal(elements["preview-frame"].srcdoc, "before");
  app.window.dispatchEvent(new Event("pointerdown"));
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(elements["preview-frame"].srcdoc, "after");
});

for (const outcome of ["abort", "back", "superseded", "no navigation API"]) {
  test(`language navigation during the preview debounce: ${outcome}`, async () => {
    const navigation = outcome === "no navigation API" ? undefined : new EventTarget();
    const {app, elements} = loadApp(navigation);
    const form = elements["invoice-form"] = {note: "A"};
    const requests = [];
    app.window.PREVIEW_URL = "/preview-html";
    app.window.MSG_PREVIEW_PAUSED = "Preview paused";
    app.fetch = async (_, {body}) => {
      requests.push(body.get("note"));
      return {ok: true, text: async () => "Preview " + body.get("note")};
    };
    const attempt = new AbortController();
    app.window.location = {assign() {
      navigation?.dispatchEvent(Object.assign(new Event("navigate"), {signal: attempt.signal}));
    }};
    app.flushSellerSaves = async () => true;
    app.saveNavigationDraft = () => "#draft-b";
    app.updatePreview();
    await new Promise(resolve => setImmediate(resolve));
    form.note = "B";
    app.schedulePreview();
    await app.switchLanguage("/setlang/en");
    assert.deepEqual(requests, ["A"]);
    if (outcome === "back") {
      app.window.dispatchEvent(Object.assign(new Event("pageshow"), {persisted: true}));
    } else if (!navigation) {
      assert.equal(elements["preview-label"].textContent, "Preview paused");
      app.window.dispatchEvent(new Event("keydown"));
      app.window.dispatchEvent(new Event("pointerdown"));
    } else {
      attempt.abort();
      if (outcome === "superseded") {
        navigation.dispatchEvent(Object.assign(new Event("navigate"), {signal: new AbortController().signal}));
      }
    }
    await new Promise(resolve => setImmediate(resolve));
    const expected = outcome === "superseded" ? ["A"] : ["A", "B"];
    assert.deepEqual(requests, expected);
    assert.equal(elements["preview-frame"].srcdoc, "Preview " + expected.at(-1));
    assert.equal(elements["preview-label"].textContent, outcome === "superseded" ? "Preview paused" : "Live preview");
  });
}

test("archive refreshes reuse the dependency check and retry after HTTP errors", async () => {
  const {app, elements} = loadApp();
  app.window.SETTINGS_DEPINFO_URL = "/settings/depinfo";
  const requests = [];
  app.fetch = () => new Promise(resolve => requests.push(resolve));
  const old = elements["deps-card"] = {isConnected: true};
  const first = app.loadDepsAsync();
  old.isConnected = false;
  const current = elements["deps-card"] = {isConnected: true};
  const second = app.loadDepsAsync();
  assert.equal(requests.length, 1);
  requests[0]({ok: false});
  await Promise.all([first, second]);
  const retry = app.loadDepsAsync();
  assert.equal(requests.length, 2);
  requests[1]({ok: true, text: async () => "Checked"});
  await retry;
  assert.equal(current.innerHTML, "Checked");
  const refreshed = elements["deps-card"] = {isConnected: true};
  await app.loadDepsAsync();
  assert.equal(requests.length, 2);
  assert.equal(refreshed.innerHTML, "Checked");
});

function row(number) {
  return {
    dataset: { previewUrl: `/archive/preview/${number}.pdf`, viewUrl: `/view/${number}.pdf` },
    querySelector: () => ({ textContent: number }),
  };
}

test("archive selection and expanded preview use the selected original PDF", () => {
  const { app, elements } = loadApp();
  vm.runInContext("settingsOpen = true", app);
  const frame = elements["preview-frame"];
  app.previewRow(row("OLD-1"));
  assert.equal(frame.src, "/archive/preview/OLD-1.pdf#toolbar=0&navpanes=0&view=FitH");
  assert.equal(frame.srcdoc, undefined); // srcdoc would override the PDF navigation.
  assert.equal(elements["preview-pages-hint"].hidden, true);
  app.previewRow(row("OLD-2"));
  assert.match(frame.src, /OLD-2\.pdf#/);
  assert.equal(elements["preview-label"].textContent, "OLD-2");
  app.openPreviewDrawer();
  assert.equal(elements["drawer-frame"].src, "/archive/preview/OLD-2.pdf");
  assert.equal(elements["drawer-frame"].srcdoc, undefined);
});

test("returning to live preview restores HTML sizing even at the same width", () => {
  const { app, elements } = loadApp();
  const frame = elements["preview-frame"];
  app.scaleMiniPreview();
  const liveWidth = frame.style.width;
  const liveTransform = frame.style.transform;
  app.previewRow(row("OLD-1"));
  assert.equal(frame.style.width, "400px");
  assert.equal(frame.style.transform, "none");
  app.restoreLivePreview();
  assert.equal(frame.src, undefined);
  assert.equal(frame.srcdoc, "");
  assert.equal(frame.style.width, liveWidth);
  assert.equal(frame.style.transform, liveTransform);
  assert.equal(elements["preview-label"].textContent, "Live preview");
});

test("a pending live response cannot replace an archived PDF", async () => {
  const { app, elements } = loadApp();
  elements["invoice-form"] = {};
  app.window.PREVIEW_URL = "/preview-html";
  let resolve;
  app.fetch = () => new Promise((done) => { resolve = done; });
  app.updatePreview(true);
  vm.runInContext("settingsOpen = true", app);
  app.previewRow(row("OLD-1"));
  resolve({ text: () => Promise.resolve("Stale live HTML") });
  await new Promise((done) => setImmediate(done));
  assert.equal(elements["preview-frame"].srcdoc, undefined);
  assert.match(elements["preview-frame"].src, /OLD-1\.pdf#/);
});

test("standalone XML loads its inert text preview at readable width", () => {
  const { app, elements } = loadApp();
  vm.runInContext("settingsOpen = true", app);
  const xmlRow = row("XML-1");
  xmlRow.dataset.previewUrl = "/archive/preview/XML-1.xml";
  xmlRow.dataset.previewType = "xml";
  app.previewRow(xmlRow);
  const frame = elements["preview-frame"];
  assert.equal(frame.src, "/archive/preview/XML-1.xml");
  assert.equal(frame.dataset.previewType, "xml");
  assert.equal(frame.style.width, "400px");
  assert.equal(frame.style.transform, "none");
  app.openPreviewDrawer();
  assert.equal(elements["drawer-frame"].src, "/archive/preview/XML-1.xml");
  app.restoreLivePreview();
  assert.equal(frame.dataset.previewType, undefined);
});
