// The editor and invoice_core.select_account must resolve the same payment
// account, including drafts written before the versioned keys existed.
window.EditorAccounts = (() => {
  "use strict";
  const unresolved = "bank:v1:unresolved";

  function normalize(value) {
    return value.replace(/\s+/g, "").toUpperCase();
  }

  function read(box, prefix) {
    const field = name => box.querySelector('[name="' + prefix + name + '"]')?.value.trim() || "";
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
    const account = collect(form).find(a => a.key === select.value);
    if (!account) return [select.name, select.value];
    const payee = account.holder || form.querySelector('[name="name"]')?.value.trim() || "";
    return [select.name, select.value, account.paymentFields, payee];
  }

  function label(account, digits = 4) {
    const tail = "…" + account.number.slice(-digits);
    return account.bank ? account.bank + " · " + tail : tail;
  }

  function labels(accounts) {
    const short = accounts.map(account => label(account));
    const details = accounts.map(a => [a.routing, a.code, a.holder].filter(Boolean).join(" · "));
    return accounts.map((account, index) => {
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
      return duplicate ? [label(account, digits), details[index]].filter(Boolean).join(" · ") : short[index];
    });
  }

  function resolve(options, key) {
    const exact = options.findIndex(option => option.value === key);
    if (exact >= 0 || key.startsWith("bank:v1:")) return exact;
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
      const key = String(stored ?? "").trim();
      if (!key || (!select.options.length && key === "0")) return;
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
      const previous = select.value;
      const source = select.options[select.selectedIndex]?.accountSource;
      const texts = labels(accounts);
      select.innerHTML = "";
      wrap.hidden = accounts.length < 2;
      accounts.forEach((account, index) => {
        const option = document.createElement("option");
        option.value = account.key;
        option.dataset.number = account.number;
        option.accountSource = account.box;
        option.textContent = texts[index];
        select.appendChild(option);
      });
      // Follow the selected row even if it temporarily has the same key as
      // another row. Use the stored key only if that row is no longer present.
      const current = accounts.findIndex(account => account.box === source);
      if (current >= 0) {
        select.selectedIndex = current;
        syncDisplay(select);
      } else {
        restore(select, previous || accounts[0]?.key);
      }
    }

    return {sync, restore, snapshot};
  }

  return {create};
})();
