const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function loadApp() {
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
    window: { addEventListener() {}, MSG_LIVE_PREVIEW: "Live preview" },
    sessionStorage: { getItem: () => null },
    InvoiceCalc: require("../static/calc.js"),
    InvoiceItems: require("../static/invoice_items.js"),
    AbortController,
    URLSearchParams,
    FormData: class extends URLSearchParams {},
    setTimeout: () => 1,
    clearTimeout() {},
  });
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
