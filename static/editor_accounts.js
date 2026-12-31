// The editor and invoice_core.select_account must resolve the same payment
// account, including drafts written before the versioned keys existed.
window.EditorAccounts = (() => {
  "use strict";
  const unresolved = "bank:v1:unresolved";

  function normalize(value) {
    // Match Python str.split(). JS \s would silently remove U+FEFF from
    // archived keys and overlook some whitespace recognized by Python.
    return value.replace(/[\p{White_Space}\u001c-\u001f]+/gu, "").toUpperCase();
  }

  function clean(name, value) {
    // Match clean_account_identifier. BOMs alone aren't an account number,
    // but a nonempty proprietary ID must retain its exact spelling.
    if (name.endsWith("iban") || name.endsWith("account_number")) {
      const visible = InvoiceCalc.trimNumericInput(value.replace(/\ufeff/g, ""));
      if (!visible || name.endsWith("iban")) return visible;
    }
    return InvoiceCalc.trimNumericInput(value);
  }

  function validate(form, markField) {
    let complete = true;
    for (const box of [form, ...form.querySelectorAll(".extra-account")]) {
      // An untouched additional row is optional. As soon as any of its
      // fields is populated, highlight the identifier for the active kind.
      const required = box === form || [...box.querySelectorAll("input")].some(el => clean(el.name, el.value));
      const prefix = box === form ? "" : "acct_";
      const intl = box.querySelector(".acct-kind")?.value === "intl";
      for (const field of ["iban", "account_number"]) {
        const el = box.querySelector('[name="' + prefix + field + '"]');
        const missing = required && field === (intl ? "account_number" : "iban") && !clean(field, el?.value || "");
        markField(el, missing);
        if (missing) complete = false;
      }
    }
    return complete;
  }

  function read(box, prefix) {
    const field = name => clean(name, box.querySelector('[name="' + prefix + name + '"]')?.value || "");
    const kind = field(prefix ? "kind" : "bank_kind") || "iban";
    const intl = kind === "intl";
    const paymentFields = [field(intl ? "account_number" : "iban"),
      intl ? field("routing") : "", field(intl ? "swift" : "bic")];
    const [number, routing, code] = paymentFields.map(normalize);
    if (!number) return null;
    const bank = field("bank_name"), holder = field("account_name");
    // Match invoice_core.account_key exactly. The same account number can
    // be used by different banks, especially with domestic routing codes.
    const key = "bank:v1:" + JSON.stringify([kind, number, routing, code, bank, holder]);
    return {key, paymentFields, number, bank, routing, code, holder, box};
  }

  function collect(form) {
    if (!form) return [];
    const others = [...form.querySelectorAll(".extra-account")];
    return [read(form, ""), ...others.map(box => read(box, "acct_"))].filter(Boolean);
  }

  // The key normalizes whitespace and case. A PDF or XML can still change
  // if only the spelling or the fallback payee changes during a pending save.
  function snapshot(select, form) {
    const source = select.options[select.selectedIndex]?.accountSource;
    const account = collect(form).find(a => a.box === source);
    if (!account) return [select.name, select.value];
    const payee = account.holder || InvoiceCalc.trimNumericInput(form.querySelector('[name="name"]')?.value);
    return [select.name, select.value, account.paymentFields, payee];
  }

  function label(account, digits = 4) {
    const tail = "…" + account.number.slice(-digits);
    return account.bank ? account.bank + " · " + tail : tail;
  }

  function labels(accounts) {
    // The browser collapses spaces in option text. Compare what is visible
    // without modifying the bank name or holder used in the payment key.
    const visible = text => text.replace(/\s+/g, " ").trim();
    const short = accounts.map(account => visible(label(account)));
    const details = accounts.map(a => visible([a.routing, a.code, a.holder].filter(Boolean).join(" · ")));
    const texts = accounts.map((account, index) => {
      let duplicate = false;
      let digits = 4;
      for (let i = 0; i < accounts.length; i++) {
        if (i === index || short[i] !== short[index]) continue;
        duplicate = true;
        // Reveal additional digits only when the normal details still leave
        // different accounts indistinguishable. Compare from the end once.
        const other = accounts[i].number;
        if (account.number === other || details[i] !== details[index]) continue;
        let common = 4;
        while (common < Math.min(account.number.length, other.length) &&
               account.number[account.number.length - common - 1] === other[other.length - common - 1]) common++;
        digits = Math.max(digits, common + 1);
      }
      return duplicate ? [visible(label(account, digits)), details[index]].filter(Boolean).join(" · ") : short[index];
    });
    // Identical numbers can still belong to separate rows in the issuer form.
    return texts.map((text, i) => texts.indexOf(text) === texts.lastIndexOf(text) ? text : text + " (" + (i + 1) + ")");
  }

  function resolve(options, key) {
    const exact = options.filter(option => option.value === key);
    if (exact.length || key.startsWith("bank:v1:")) return exact.length === 1 ? options.indexOf(exact[0]) : -1;
    // A legacy number takes priority over an index, even if ambiguous.
    const number = normalize(key);
    const matches = options.filter(option => option.dataset?.number === number);
    if (matches.length) return matches.length === 1 ? options.indexOf(matches[0]) : -1;
    // Indices were canonical integers. Never treat a missing account number
    // with leading zeros as a request to pay another account.
    if (/^(?:0|[1-9]\d{0,8})$/.test(key)) {
      const accounts = options.filter(option => option.value !== unresolved);
      return options.indexOf(accounts[Number(key)]);
    }
    return -1;
  }

  function create(syncDisplay) {
    function restore(select, stored) {
      if (stored == null) return;
      const key = InvoiceCalc.trimNumericInput(stored);
      if (!select.options.length && key === "0") return;
      // FormData omits a select with no options. Preserve an explicit
      // "No bank account" only while no payment account could replace it.
      if (!key && !select.options.length) select.add(new Option(select.dataset.none, ""));
      const index = resolve(Array.from(select.options), key);
      if (index >= 0) select.selectedIndex = index;
      else {
        // Only offer an explicit empty choice if there is no bank to fall
        // back to. The unresolved value survives language and export retries.
        if (!select.options.length) select.add(new Option(select.dataset.none, ""));
        if (select.options[0]?.value !== unresolved) {
          const prompt = document.createElement("option");
          prompt.textContent = select.dataset.choose;
          prompt.value = unresolved;
          select.prepend(prompt);
        }
        select.selectedIndex = 0;
        document.getElementById("bank-select-wrap").hidden = false;
      }
      syncDisplay(select);
    }

    function sync() {
      const wrap = document.getElementById("bank-select-wrap");
      const select = document.getElementById("bank-account-select");
      if (!wrap || !select) return;
      const accounts = collect(document.getElementById("settings-form"));
      const previous = select.options[select.selectedIndex];
      const source = previous?.accountSource;
      const texts = labels(accounts);
      select.innerHTML = "";
      wrap.hidden = accounts.length < 2 && previous?.value !== "";
      accounts.forEach((account, index) => {
        const option = document.createElement("option");
        option.value = account.key;
        option.dataset.number = account.number;
        option.accountSource = account.box;
        option.textContent = texts[index];
        select.appendChild(option);
      });
      // Follow the selected row even if it temporarily shares another
      // row's key. If it disappears, never switch to the other row.
      const current = accounts.findIndex(account => account.box === source);
      if (current >= 0) {
        select.selectedIndex = current;
        syncDisplay(select);
      } else {
        restore(select, source ? unresolved : previous?.value ?? accounts[0]?.key);
      }
    }

    return {sync, restore, snapshot, validate};
  }

  function fromStoredDraft(key) {
    // A browser handoff lacks the original account list for a legacy index
    // or number. Only the server can resolve those references safely.
    return typeof key === "string" && (key === "" || key.startsWith("bank:v1:")) ? key : unresolved;
  }

  function needsSelection(select) {
    return select.value === unresolved;
  }

  return {create, fromStoredDraft, needsSelection};
})();
