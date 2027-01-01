// Minimal DOM for testing the editor with its real scripts.
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

function startEditor(context, beforeStart) {
  function run(file) {
    vm.runInContext(fs.readFileSync(path.join(__dirname, "../static", file), "utf8"), context, {filename: file});
  }
  for (const file of ["editor_dialogs.js", "editor_customers.js", "editor_dropdowns.js", "editor_format.js", "editor_notifications.js", "editor_accounts.js",
    "editor_autosave.js", "editor_currency.js", "invoice_draft.js", "editor_drafts.js", "editor_navigation.js", "preview_layout.js",
    "preview_drawer.js", "invoice_preview.js", "editor_export.js"]) run(file);
  beforeStart?.(context);
  run("app.js");
  context.autosave = vm.runInContext("autosave", context);
  context.editorNavigation = vm.runInContext("editorNavigation", context);
  context.preview = vm.runInContext("invoicePreview", context);
  return context;
}

function loadApp(beforeStart) {
  const document = {
    listeners: {},
    querySelector: () => null,
    querySelectorAll: () => [],
    getElementById: () => null,
    addEventListener(type, handler) { (this.listeners[type] ||= []).push(handler); },
  };
  const context = vm.createContext({
    document,
    window: {
      CURRENCY_CODES: ["EUR", "USD", "GBP", "CHF", "JPY"],
      crypto: {randomUUID: () => "one-time"},
      listeners: {},
      addEventListener(type, handler) { (this.listeners[type] ||= []).push(handler); },
    },
    sessionStorage: { getItem: () => null, removeItem() {} },
    InvoiceCalc: require("../static/calc.js"),
    InvoiceItems: require("../static/invoice_items.js"),
  });
  return startEditor(context, beforeStart);
}

module.exports = {loadApp, startEditor};
