const test = require("node:test");
const assert = require("node:assert/strict");
const {startEditor} = require("./editor_fixture.js");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");

function loadApp(navigation) {
  const elements = {};
  const document = Object.assign(new EventTarget(), {
    querySelector: () => null,
    querySelectorAll: () => [],
    getElementById: (id) => elements[id] || null,
    body: { classList: { add() {}, remove() {} } },
  });
  const frame = () => Object.assign(new EventTarget(), {
    closest: () => null,
    dataset: {}, style: {}, srcdoc: "Live invoice HTML",
    parentElement: { style: {}, parentElement: { clientWidth: 400 } },
    removeAttribute(name) { delete this[name]; },
  });
  elements["preview-frame"] = frame();
  elements["drawer-frame"] = frame();
  elements["preview-drawer"] = Object.assign(new EventTarget(), {
    open: false, showModal() { this.open = true; }, close() { this.open = false; },
  });
  elements["preview-label"] = { textContent: "Live preview" };
  elements["preview-pages-hint"] = { hidden: false, textContent: "Multiple pages" };
  for (const id of ["preview-expand", "drawer-close"]) {
    elements[id] = Object.assign(new EventTarget(), {focus() { document.activeElement = this; }});
  }
  const context = vm.createContext({
    document,
    window: Object.assign(new EventTarget(), {navigation, stop() {}, MSG_LIVE_PREVIEW: "Live preview"}),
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
  startEditor(context);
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
  app.preview.cancel();
  app.preview.handOff();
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
  await app.editorNavigation.switchLanguage("/setlang/en");
  assert.equal(elements["preview-frame"].srcdoc, "before");
  app.window.dispatchEvent(new Event("pointerdown"));
  assert.equal(elements["preview-frame"].srcdoc, "before");
  app.window.dispatchEvent(Object.assign(new Event("keydown"), {key: "Escape"}));
  await new Promise(resolve => setImmediate(resolve));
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
    await app.editorNavigation.switchLanguage("/setlang/en");
    assert.deepEqual(requests, ["A"]);
    if (outcome === "back") {
      app.window.dispatchEvent(Object.assign(new Event("pageshow"), {persisted: true}));
    } else if (!navigation) {
      assert.equal(elements["preview-label"].textContent, "Preview paused");
      app.window.dispatchEvent(new Event("keydown"));
      app.window.dispatchEvent(new Event("pointerdown"));
      assert.deepEqual(requests, ["A"]);
      app.window.dispatchEvent(Object.assign(new Event("keydown"), {key: "Escape"}));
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

test("manual checks across archive refreshes share requests and retry after errors", async () => {
  const {app, elements} = loadApp();
  let click;
  app.document.addEventListener = (name, fn) => { if (name === "click") click = fn; };
  const requests = [];
  app.fetch = (url, options) => {
    assert.equal(url, "/settings/depinfo");
    assert.equal(options.method, "POST");
    return new Promise(resolve => requests.push(resolve));
  };
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../static/dependencies.js"), "utf8"), app);
  const check = () => click({target: {closest: () => ({dataset: {url: "/settings/depinfo"}})}});
  await click({target: {closest: () => null}});
  assert.equal(requests.length, 0);
  const old = elements["deps-card"] = {isConnected: true};
  const first = check();
  old.isConnected = false;
  const current = elements["deps-card"] = {isConnected: true, querySelector: () => null};
  const second = check();
  assert.equal(requests.length, 1);
  requests[0]({ok: false});
  await Promise.all([first, second]);
  const retry = check();
  assert.equal(requests.length, 2);
  requests[1]({ok: true, text: async () => "Checked"});
  await retry;
  assert.equal(current.innerHTML, "Checked");
  const refreshed = elements["deps-card"] = {isConnected: true, querySelector: () => null};
  await check();
  assert.equal(requests.length, 2);
  assert.equal(refreshed.innerHTML, "Checked");
});

function enterArchive(app) {
  vm.runInContext("settingsOpen = true", app);
  app.preview.enterArchive();
}

function restoreLive(app) {
  vm.runInContext("settingsOpen = false", app);
  app.preview.restoreLive();
}

function row(number) {
  return {
    dataset: { previewUrl: `/archive/preview/${number}.pdf`, viewUrl: `/view/${number}.pdf` },
    querySelector: () => ({ textContent: number }),
  };
}

test("archive selection and expanded preview use the selected original PDF", () => {
  const { app, elements } = loadApp();
  enterArchive(app);
  const frame = elements["preview-frame"];
  app.preview.showRow(row("OLD-1"));
  assert.equal(frame.src, "/archive/preview/OLD-1.pdf#toolbar=0&navpanes=0&view=FitH");
  assert.equal(frame.srcdoc, undefined); // srcdoc would override the PDF navigation.
  assert.equal(elements["preview-pages-hint"].hidden, true);
  app.preview.showRow(row("OLD-2"));
  assert.match(frame.src, /OLD-2\.pdf#/);
  assert.equal(elements["preview-label"].textContent, "OLD-2");
  elements["preview-expand"].dispatchEvent(new Event("click"));
  assert.equal(elements["drawer-frame"].src, "/archive/preview/OLD-2.pdf");
  assert.equal(elements["drawer-frame"].srcdoc, undefined);
});

test("returning to live preview restores HTML sizing even at the same width", () => {
  const { app, elements } = loadApp();
  const frame = elements["preview-frame"];
  app.window.dispatchEvent(new Event("resize"));
  const liveWidth = frame.style.width;
  const liveTransform = frame.style.transform;
  enterArchive(app);
  app.preview.showRow(row("OLD-1"));
  assert.equal(frame.style.width, "400px");
  assert.equal(frame.style.transform, "none");
  restoreLive(app);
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
  let resolve, signal;
  app.fetch = async (_, options) => {
    signal = options.signal;
    return {ok: true, text: () => new Promise(done => { resolve = done; })};
  };
  const pending = app.preview.update(true);
  await new Promise(done => setImmediate(done));
  enterArchive(app);
  assert.ok(signal.aborted);
  app.preview.showRow(row("OLD-1"));
  resolve("Stale live HTML");
  await pending;
  assert.equal(elements["preview-frame"].srcdoc, undefined);
  assert.match(elements["preview-frame"].src, /OLD-1\.pdf#/);
});

test("standalone XML loads its inert text preview at readable width", () => {
  const { app, elements } = loadApp();
  enterArchive(app);
  const xmlRow = row("XML-1");
  xmlRow.dataset.previewUrl = "/archive/preview/XML-1.xml";
  xmlRow.dataset.previewType = "xml";
  app.preview.showRow(xmlRow);
  const frame = elements["preview-frame"];
  assert.equal(frame.src, "/archive/preview/XML-1.xml");
  assert.equal(frame.dataset.previewType, "xml");
  assert.equal(frame.style.width, "400px");
  assert.equal(frame.style.transform, "none");
  elements["preview-expand"].dispatchEvent(new Event("click"));
  assert.equal(elements["drawer-frame"].src, "/archive/preview/XML-1.xml");
  restoreLive(app);
  assert.equal(frame.dataset.previewType, undefined);
});

test("returning from the archive cancels the debounce and renders the same draft afresh", async () => {
  const {app, elements} = loadApp();
  elements["invoice-form"] = {note: "A"};
  app.window.PREVIEW_URL = "/preview-html";
  const timers = new Set();
  app.setTimeout = cb => { timers.add(cb); return cb; };
  app.clearTimeout = cb => timers.delete(cb);
  let renders = 0;
  app.fetch = async () => ({ok: true, text: async () => "Live " + ++renders});
  await app.preview.update();
  app.schedulePreview();
  assert.equal(timers.size, 1);
  enterArchive(app);
  app.preview.showRow(row("OLD"));
  app.schedulePreview();
  assert.equal(timers.size, 0);
  restoreLive(app);
  assert.equal(timers.size, 1);
  await [...timers][0]();
  assert.equal(elements["preview-frame"].srcdoc, "Live 2");
  assert.equal(timers.size, 0);
});

test("a late deletion clears only its own archived preview and drawer", () => {
  const {app, elements} = loadApp();
  enterArchive(app);
  app.preview.showRow(row("BEFORE"));
  app.preview.showRow(row("AFTER"));
  elements["preview-expand"].dispatchEvent(new Event("click"));
  app.preview.clearArchive(row("BEFORE"));
  assert.equal(elements["preview-label"].textContent, "AFTER");
  assert.equal(elements["drawer-frame"].src, "/archive/preview/AFTER.pdf");
  app.preview.clearArchive(row("AFTER"));
  assert.equal(elements["preview-drawer"].open, false);
  assert.equal(elements["drawer-frame"].src, undefined);
  assert.equal(elements["preview-frame"].src, undefined);
  assert.equal(elements["preview-frame"].dataset.previewType, undefined);
});

test("closing and reopening the drawer ignores buffered PDFs and releases exactly the visible URL", async () => {
  const {app, elements} = loadApp();
  elements["invoice-form"] = {note: "A"};
  app.window.PREVIEW_PDF_URL = "/preview-pdf";
  const requests = [];
  app.fetch = async (_, {signal}) => ({
    ok: true, headers: new Map(),
    blob: () => new Promise(resolve => requests.push({signal, resolve})),
  });
  const urls = [];
  app.URL = {
    createObjectURL(blob) { urls.push("create " + blob); return "blob:" + blob; },
    revokeObjectURL(url) { urls.push("release " + url); },
  };
  const settle = () => new Promise(resolve => setImmediate(resolve));
  elements["preview-expand"].dispatchEvent(new Event("click"));
  await settle();
  elements["drawer-close"].dispatchEvent(new Event("click"));
  assert.ok(requests[0].signal.aborted);
  elements["preview-expand"].dispatchEvent(new Event("click"));
  await settle();
  requests[1].resolve("new");
  await settle();
  requests[0].resolve("old");
  await settle();
  assert.equal(elements["drawer-frame"].src, "blob:new");
  elements["preview-drawer"].dispatchEvent(new Event("click"));
  assert.equal(elements["drawer-frame"].src, undefined);
  assert.deepEqual(urls, ["create new", "release blob:new"]);
});

test("late font metrics never replace a matching PDF page count", async () => {
  const {app, elements} = loadApp();
  Object.assign(app.window, {
    PREVIEW_URL: "/preview-html", PREVIEW_PDF_URL: "/preview-pdf",
    MSG_PREVIEW_OVERFLOW: "Check page breaks", MSG_PREVIEW_MULTIPAGE: "{pages} pages",
  });
  elements["invoice-form"] = {note: "A"};
  app.URL = {createObjectURL: () => "blob:pdf", revokeObjectURL() {}};
  app.fetch = async () => ({
    ok: true, text: async () => "Live HTML", blob: async () => "pdf",
    headers: new Map([["X-Preview-Revision", "A"], ["X-Preview-Pages", "2"]]),
  });
  const frame = elements["preview-frame"];
  const hint = elements["preview-pages-hint"];
  let finishFonts;
  frame.contentDocument = {
    body: {clientHeight: 100, lastElementChild: {offsetTop: 75, offsetHeight: 15}},
    defaultView: {getComputedStyle: () => ({paddingBottom: "20px"})},
    fonts: {ready: new Promise(done => { finishFonts = done; })},
  };
  await app.preview.update();
  frame.dispatchEvent(new Event("load"));
  assert.equal(hint.textContent.trim(), "Check page breaks");
  elements["preview-expand"].dispatchEvent(new Event("click"));
  await new Promise(done => setImmediate(done));
  assert.equal(hint.textContent.trim(), "2 pages");
  finishFonts();
  await new Promise(done => setImmediate(done));
  assert.equal(hint.textContent.trim(), "2 pages");
});

test("the archive placeholder never opens a draft, but the still visible live preview does", () => {
  const {app, elements} = loadApp();
  elements["invoice-form"] = {note: "unsaved draft"};
  app.window.PREVIEW_PDF_URL = "/preview-pdf";
  app.window.MSG_NO_PREVIEW = "No preview";
  const urls = [];
  app.fetch = url => { urls.push(url); return new Promise(() => {}); };
  const expand = () => elements["preview-expand"].dispatchEvent(new Event("click"));
  enterArchive(app);
  expand();
  assert.deepEqual(urls, ["/preview-pdf"]);
  elements["drawer-close"].dispatchEvent(new Event("click"));
  app.preview.showRow(row("OLD-1"));
  app.preview.clearArchive();
  expand();
  assert.match(elements["drawer-frame"].srcdoc, /No preview/);
  assert.deepEqual(urls, ["/preview-pdf"]);
  restoreLive(app);
  expand();
  assert.deepEqual(urls, ["/preview-pdf", "/preview-pdf"]);
});
