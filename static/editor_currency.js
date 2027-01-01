// Only a committed ISO code belongs to the invoice. The search field lives
// outside the form, so filtering cannot change a draft, preview or export.
window.EditorCurrency = (() => {
  "use strict";

  const codes = new Set(window.CURRENCY_CODES);
  const preferred = ["EUR", "USD", "GBP", "CHF", "CAD", "AUD", "JPY", "CNY"];
  const aliases = {
    USD: ["US$"], CAD: ["C$", "CA$"], AUD: ["A$", "AU$"], NIO: ["C$"],
    NZD: ["NZ$"], HKD: ["HK$"], SGD: ["S$"], JPY: ["JP¥"], CNY: ["CN¥"],
  };

  function code(value) {
    const normalized = InvoiceCalc.currencyCode(value);
    return codes.has(normalized) ? normalized : null;
  }

  function key(value) {
    return value.toLowerCase().normalize("NFD").replace(/\p{M}/gu, "").replace(/[\s.-]+/g, "");
  }

  // Localised names and symbols are search aids. The operating system's
  // currency database may differ from the shipped XML validator.
  function catalog() {
    const lang = window.UI_LANG === "en" ? "en" : "de";
    const names = new Intl.DisplayNames([lang], {type: "currency"});
    const other = new Intl.DisplayNames([lang === "de" ? "en" : "de"], {type: "currency"});
    const nameFor = id => {
      const local = names.of(id);
      return local === id ? other.of(id) : local;
    };
    const label = id => {
      const name = nameFor(id);
      return name && name !== id ? id + " · " + name : id;
    };
    let entries;
    function matching(term) {
      if (!entries) {
        const ordered = new Set([...preferred, ...codes]);
        entries = [...ordered].filter(id => codes.has(id)).map(id => {
          const parts = new Intl.NumberFormat(lang, {
            style: "currency", currency: id, currencyDisplay: "narrowSymbol",
          }).formatToParts(1);
          const symbol = parts.find(p => p.type === "currency")?.value;
          const name = nameFor(id);
          return {
            id, name: name === id ? "" : name, symbol: symbol !== id ? symbol : "",
            keys: [id, name, other.of(id), symbol, ...(aliases[id] || [])].filter(Boolean).map(key),
          };
        });
      }
      const query = key(term);
      if (!query) return entries;
      const exact = entries.filter(row => row.keys.includes(query));
      if (exact.length) return exact;
      return entries.filter(row => row.keys.some(k => k.includes(query)));
    }
    return {label, matching};
  }

  // Keep the search anchored to the field even when filtering flips the
  // menu above or below it. Only explicit navigation activates a result.
  function bindSearch(trigger, catalog, current, choose) {
    const menu = document.getElementById("currency-menu");
    const search = document.getElementById("currency-search");
    const list = document.getElementById("currency-options");
    const empty = document.getElementById("currency-empty");
    let active = -1;
    function position() {
      if (!menu.hidden) window.EditorDropdowns.positionMenu(menu, trigger, 295, true);
    }
    function highlight(index) {
      list.children[active]?.classList.remove("active");
      active = index;
      const option = list.children[index];
      if (!option) return search.removeAttribute("aria-activedescendant");
      option.classList.add("active");
      search.setAttribute("aria-activedescendant", option.id);
      option.scrollIntoView({block: "nearest"});
    }
    function render() {
      const rows = catalog.matching(search.value);
      const selected = current();
      highlight(-1);
      const fragment = document.createDocumentFragment();
      for (const {id, name, symbol} of rows) {
        const option = document.createElement("div");
        option.id = "currency-" + id;
        option.dataset.code = id;
        option.className = "combo-opt";
        option.setAttribute("role", "option");
        option.setAttribute("aria-selected", String(id === selected));
        const iso = document.createElement("strong");
        iso.textContent = id;
        const sign = document.createElement("span");
        sign.className = "currency-symbol";
        sign.textContent = symbol;
        const text = document.createElement("span");
        text.textContent = name;
        option.append(iso, text, sign);
        fragment.append(option);
      }
      list.replaceChildren(fragment);
      list.scrollTop = 0;
      empty.hidden = rows.length > 0;
      position();
    }
    function close(refocus = false) {
      menu.hidden = true;
      trigger.setAttribute("aria-expanded", "false");
      if (refocus) trigger.focus({preventScroll: true});
    }
    function open() {
      search.value = "";
      menu.hidden = false;
      trigger.setAttribute("aria-expanded", "true");
      render();
      search.focus({preventScroll: true});
    }
    function pick(option) {
      if (!option) return;
      close(true);
      choose(option.dataset.code);
    }
    trigger.addEventListener("click", () => menu.hidden ? open() : close());
    trigger.addEventListener("keydown", event => {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        open();
      }
    });
    search.addEventListener("input", render);
    search.addEventListener("keydown", event => {
      if (event.isComposing) return;
      const count = list.childElementCount;
      if (event.key === "Escape" || event.key === "Tab") {
        if (event.key === "Escape") event.preventDefault();
        close(true);
      } else if (event.key === "Enter") {
        event.preventDefault();
        if (active >= 0) pick(list.children[active]);
        else if (count === 1) pick(list.firstElementChild);
      } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        if (!count) return;
        const down = event.key === "ArrowDown";
        highlight(active < 0 ? (down ? 0 : count - 1) : (active + (down ? 1 : -1) + count) % count);
      }
    });
    list.addEventListener("mousedown", event => event.preventDefault());
    list.addEventListener("click", event => pick(event.target.closest("[role=option]")));
    function dismiss(event) {
      if (!menu.hidden && !menu.contains(event.target) && !trigger.contains(event.target)) close();
    }
    document.addEventListener("pointerdown", dismiss);
    document.addEventListener("focusin", dismiss);
    window.addEventListener("resize", position);
    window.addEventListener("scroll", event => {
      if (!menu.hidden && !menu.contains(event.target)) position();
    }, true);
  }

  function hasAmounts(form) {
    for (const input of form.querySelectorAll('[name="unit_price"], #prepaid, .disc-input')) {
      if (input.closest(".discfield")?.querySelector(".disc-type")?.value === "pct") continue;
      if (InvoiceCalc.parseNumber(input.value) !== 0) return true;
    }
    return false;
  }

  // The initial editor response has the issuer's archive suggestions.
  // Subsequent customer saves refresh the address book without a new scan.
  function customerHistory(form, suggestions) {
    const fields = window.CUSTOMER_CURRENCY_FIELDS;
    function identity(values) {
      return JSON.stringify(values.map(value => InvoiceCalc.trimNumericInput(value).toLowerCase()));
    }
    const savedKey = customer => identity(fields.map(field => customer[field]));
    const last = new Map(suggestions.map(([values, id]) => [identity(values), id]));
    return customer => {
      if (!customer || !last.size) return;
      const saved = savedKey(customer);
      if (!last.has(saved) || saved !== identity(fields.map(field => form.elements["buyer_" + field].value))) return;
      // Saving a previously distinct address can make a duplicate ambiguous.
      if (customer._selection && window.CUSTOMERS.some(c => c !== customer && savedKey(c) === saved)) return;
      return last.get(saved);
    };
  }

  function connect(selectedCustomer) {
    const trigger = document.getElementById("currency-trigger");
    if (!trigger) return;
    const form = trigger.form;
    const input = form.elements.currency;
    const currencies = catalog();
    let history = customerHistory(form, window.CUSTOMER_CURRENCIES);
    const hint = document.getElementById("currency-suggestion");
    const use = hint.querySelector("button");
    const current = () => code(input.value);
    const format = (el, value) => { el.textContent = el.dataset.template.replace("{currency}", value); };

    function suggestion() {
      if (window.CORRECTION_SOURCE || window.REVISION_TICKET || !["380", "386"].includes(form.elements.doc_type.value)) return;
      return history(selectedCustomer());
    }
    function refreshSuggestion() {
      const id = suggestion();
      hint.hidden = !id || id === current();
      if (!hint.hidden) format(use, currencies.label(id));
    }
    function sync() {
      const id = current();
      trigger.textContent = id ? currencies.label(id) : trigger.dataset.prompt;
      trigger.title = trigger.textContent;
      if (!id) trigger.setAttribute("aria-invalid", "true");
      else trigger.removeAttribute("aria-invalid");
      refreshSuggestion();
    }
    async function choose(id, fromSuggestion = false) {
      const previous = current();
      if (!codes.has(id) || id === previous) return;
      if (hasAmounts(form)) {
        format(document.getElementById("currency-title"), currencies.label(id));
        format(document.querySelector("#currency-change [value=apply]"), id);
        if (!await window.EditorDialogs.confirm("currency-change", "apply")) return;
        if (current() !== previous || (fromSuggestion && suggestion() !== id)) return;
      }
      input.value = id;
      input.dispatchEvent(new Event("input", {bubbles: true}));
    }
    bindSearch(trigger, currencies, current, choose);
    use.addEventListener("click", () => choose(suggestion(), true));
    input.addEventListener("input", sync);
    for (const field of window.CUSTOMER_CURRENCY_FIELDS) {
      form.elements["buyer_" + field].addEventListener("input", refreshSuggestion);
    }
    form.elements.doc_type.addEventListener("change", refreshSuggestion);
    sync();
    return {
      refreshSuggestion,
      setHistory(suggestions = []) {
        history = customerHistory(form, suggestions);
        refreshSuggestion();
      },
    };
  }

  return {code, connect};
})();
