const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function history(fetchImpl) {
  const requests = [];
  const error = { hidden: true, textContent: "Action failed" };
  let click;
  const button = {
    disabled: false,
    dataset: { url: "/archive/versions/invoice.pdf/old-version/pdf/reveal?issuer=studio" },
    addEventListener: (_, handler) => { click = handler; },
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../static/archive_versions.js"), "utf8"), {
    document: { getElementById: () => error, querySelectorAll: () => [button] },
    fetch: (...args) => { requests.push(args); return fetchImpl(...args); },
  });
  return { button, error, requests, click: () => click() };
}

test("desktop history reveals the selected version once while awaiting the native file manager", async () => {
  let finish;
  const ui = history(() => new Promise(resolve => { finish = resolve; }));
  const pending = ui.click();
  assert.equal(ui.button.disabled, true);
  await ui.click();
  assert.equal(ui.requests.length, 1);
  assert.equal(ui.requests[0][0], ui.button.dataset.url);
  assert.equal(ui.requests[0][1].method, "POST");
  finish({ ok: true, json: async () => ({ ok: true }) });
  await pending;
  assert.equal(ui.button.disabled, false);
  assert.equal(ui.error.hidden, true);
});

for (const [name, fail] of [
  ["HTTP error", async () => ({ ok: false })],
  ["native failure", async () => ({ ok: true, json: async () => ({ ok: false }) })],
  ["connection failure", async () => { throw new Error("offline"); }],
]) {
  test(`desktop history shows ${name} and allows a successful retry`, async () => {
    let attempts = 0;
    const ui = history(() => ++attempts === 1 ? fail() : { ok: true, json: async () => ({ ok: true }) });
    await ui.click();
    assert.equal(ui.error.hidden, false);
    assert.equal(ui.button.disabled, false);
    await ui.click();
    assert.equal(ui.error.hidden, true);
    assert.equal(ui.button.disabled, false);
    assert.equal(ui.requests.length, 2);
  });
}

test("desktop download shows an interrupted-invoice message and resets it for later errors", async () => {
  let attempts = 0;
  const ui = history(async () => ++attempts === 1
    ? {ok: false, json: async () => ({ok: false, message: "Please retry the export"})}
    : {ok: false});
  await ui.click();
  assert.equal(ui.error.hidden, false);
  assert.equal(ui.error.textContent, "Please retry the export");
  await ui.click();
  assert.equal(ui.error.hidden, false);
  assert.equal(ui.error.textContent, "Action failed");
});
