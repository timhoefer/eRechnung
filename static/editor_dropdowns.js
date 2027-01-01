// Own the menu DOM, focus and keyboard state. The editor supplies current
// options and selection callbacks for each opening, including cloned rows.
window.EditorDropdowns = (() => {
  function nextIndex(index, delta, count) {
    // When no entry is active, start at the first (down) or last (up).
    if (index < 0) return delta > 0 ? 0 : count - 1;
    return (index + delta + count) % count;
  }

  function positionMenu(menu, trigger, minWidth, alignRight = false) {
    const r = trigger.getBoundingClientRect();
    const {clientWidth, clientHeight} = document.documentElement;
    const gap = 3, margin = 4;
    const width = Math.min(Math.max(r.width, minWidth), clientWidth - 2 * margin);
    const style = menu.style;
    style.width = width + "px";
    const left = alignRight ? r.right - width : r.left;
    style.left = Math.max(margin, Math.min(left, clientWidth - width - margin)) + "px";

    // Measure at the final width. Prefer opening below when the menu fits.
    const above = r.top - gap - margin;
    const below = clientHeight - r.bottom - gap - margin;
    style.setProperty("--menu-space", Math.max(0, above, below) + "px");
    const height = menu.getBoundingClientRect().height;
    const upwards = height > below && above > below;
    style.top = (upwards ? r.top - gap - height : r.bottom + gap) + "px";
  }

  class ComboDropdown {
    constructor(build, minWidth, menuClass = "") {
      this.build = build;
      this.minWidth = minWidth;
      this.menuClass = menuClass;
      this.menu = null;
      this.input = null;
      this.trigger = null;
      this.index = -1;
    }
    get isOpen() { return !!this.menu && !this.menu.hidden; }
    open(input) {
      const model = this.build(input);
      if (!model) return this.close();
      const {options, choose, trigger = input, index = -1} = model;
      if (this.trigger && this.trigger !== trigger) this.close();
      if (!this.menu) {
        this.menu = document.createElement("div");
        this.menu.className = "combo-menu";
        if (this.menuClass) this.menu.classList.add(this.menuClass);
        this.menu.hidden = true;
        document.body.appendChild(this.menu);
      }
      this.input = input;
      this.trigger = trigger;
      this.index = index;
      this.options = options;
      this.choose = choose;
      this.menu.replaceChildren();
      options.forEach(({label, detail}, i) => {
        const opt = document.createElement("div");
        opt.className = "combo-opt";
        opt.dataset.index = i;
        const text = document.createElement("span");
        text.className = "combo-opt-desc";
        text.textContent = label || "";
        opt.appendChild(text);
        if (detail) {
          const sub = document.createElement("span");
          sub.className = "combo-opt-price";
          sub.textContent = detail;
          opt.appendChild(sub);
        }
        if (i === index) opt.classList.add("active");
        opt.addEventListener("mousedown", ev => {
          ev.preventDefault(); // Keep focus on the input/trigger.
          choose(i);
        });
        this.menu.appendChild(opt);
      });
      this.menu.hidden = !options.length;
      if (trigger) trigger.setAttribute("aria-expanded", String(!!options.length));
      if (options.length) this.position(true);
    }
    close() {
      if (this.menu) {
        this.menu.hidden = true;
        this.menu.replaceChildren();
      }
      this.options = this.choose = null;
      if (this.trigger) this.trigger.setAttribute("aria-expanded", "false");
      this.input = this.trigger = null;
      this.index = -1;
    }
    position(revealActive = false) {
      if (!this.isOpen || !this.trigger) return;
      positionMenu(this.menu, this.trigger, this.minWidth);
      // Resizing can reflow labels or shrink the list. Never fight manual scrolling.
      if (revealActive) this.menu.querySelector(".active")?.scrollIntoView({block: "nearest"});
    }
    highlight(delta) {
      if (!this.isOpen) return;
      const opts = this.menu.querySelectorAll(".combo-opt");
      if (!opts.length) return;
      this.index = nextIndex(this.index, delta, opts.length);
      opts.forEach((opt, i) => opt.classList.toggle("active", i === this.index));
      opts[this.index].scrollIntoView({block: "nearest"});
    }
    toggle(input, focus = false) {
      if (this.isOpen && this.input === input) return this.close();
      if (focus) input.focus();
      // focusin opens a text menu synchronously unless the input already had focus.
      if (this.input !== input || !this.isOpen) this.open(input);
    }
    keydown(event, input, select = false) {
      if (this.input && this.input !== input) this.close();
      const activate = event.key === "Enter" || (select && event.key === " ");
      if (!this.isOpen) {
        if (event.key === "ArrowDown" || (select && activate)) {
          this.open(input);
          event.preventDefault();
        }
      } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        this.highlight(event.key === "ArrowDown" ? 1 : -1);
        event.preventDefault();
      } else if (activate) {
        if (this.index >= 0 && this.options[this.index]) {
          this.choose(this.index);
          event.preventDefault();
        } else if (select) event.preventDefault();
      } else if (event.key === "Escape" || event.key === "Tab") this.close();
    }
  }

  // The format selector has server-rendered, translated options. Keep its
  // intrinsic width and the button's native Enter/Space activation when closed.
  function bindFormat(currentProfile, chooseFormat) {
    const trigger = document.getElementById("format-trigger");
    const menu = document.getElementById("format-menu");
    if (!trigger || !menu) return;
    const options = [...menu.querySelectorAll(".combo-opt")];

    function position() {
      if (menu.hidden) return;
      const r = trigger.getBoundingClientRect();
      menu.style.left = r.left + "px";
      menu.style.top = r.bottom + 6 + "px";
      menu.style.width = "max-content";
      menu.style.minWidth = r.width + "px";
    }
    function open() {
      const current = currentProfile();
      options.forEach(o => o.classList.toggle("active", o.dataset.profile === current));
      menu.hidden = false;
      trigger.setAttribute("aria-expanded", "true");
      position();
    }
    function close() {
      menu.hidden = true;
      trigger.setAttribute("aria-expanded", "false");
    }
    function choose(option) {
      if (!option) return;
      close();
      chooseFormat(option.dataset.profile);
    }
    trigger.addEventListener("click", () => menu.hidden ? open() : close());
    menu.addEventListener("click", e => choose(e.target.closest(".combo-opt")));
    trigger.addEventListener("keydown", e => {
      if (e.key === "Tab") return close(); // allow normal focus navigation
      const arrow = e.key === "ArrowDown" || e.key === "ArrowUp";
      const index = options.findIndex(o => o.classList.contains("active"));
      if (arrow) {
        if (menu.hidden) open();
        else {
          const next = nextIndex(index, e.key === "ArrowDown" ? 1 : -1, options.length);
          options.forEach((o, i) => o.classList.toggle("active", i === next));
        }
        e.preventDefault();
      } else if (!menu.hidden && (e.key === "Enter" || e.key === " ")) {
        choose(options[index]);
        e.preventDefault();
      }
    });
    document.addEventListener("keydown", e => {
      if (e.key === "Escape") close();
    });
    function dismissOutside(event) {
      if (!menu.hidden && !trigger.contains(event.target) && !menu.contains(event.target)) close();
    }
    document.addEventListener("mousedown", dismissOutside);
    document.addEventListener("focusin", dismissOutside);
    return position;
  }

  function connect({itemChoices, customerChoices, referenceChoices, unitChoices, currentProfile, chooseFormat}) {
    const items = new ComboDropdown(itemChoices, 220);
    const customers = new ComboDropdown(customerChoices, 240);
    const references = new ComboDropdown(referenceChoices, 240, "reference-menu");
    const units = new ComboDropdown(unitChoices, 140);
    const menus = [items, customers, references, units];
    const positionFormat = bindFormat(currentProfile, chooseFormat);

    function textMenu(input) {
      if (input.matches('#items [name="description"]')) return items;
      if (input.matches(".cust-name")) return customers;
      if (input.matches(".ref-name")) return references;
    }
    function updateTextMenu({target}) {
      textMenu(target)?.open(target);
    }
    document.addEventListener("focusin", updateTextMenu);
    document.addEventListener("input", updateTextMenu);
    document.addEventListener("keydown", e => {
      if (e.target.closest(".unitsel-btn")) {
        const select = e.target.closest(".unitsel").querySelector("select.unit");
        if (select) units.keydown(e, select, true);
      } else {
        textMenu(e.target)?.keydown(e, e.target);
      }
    });
    document.addEventListener("click", e => {
      const unitTrigger = e.target.closest(".unitsel-btn, .unitsel .combo-caret");
      if (unitTrigger) {
        const select = unitTrigger.closest(".unitsel").querySelector("select.unit");
        if (select) units.toggle(select);
        return;
      }
      const caret = e.target.closest(".combo-caret");
      const input = caret?.parentElement.querySelector(".combo-input");
      if (input) textMenu(input)?.toggle(input, true);
    });
    document.addEventListener("mousedown", e => {
      if (e.target.closest(".combo-menu")) return;
      const owner = e.target.closest(".combo, .unitsel");
      for (const menu of menus) {
        if (menu.input && !owner?.contains(menu.input)) menu.close();
      }
    });
    function reposition(event) {
      menus.forEach(menu => menu.position(event.type === "resize"));
      positionFormat?.();
    }
    window.addEventListener("scroll", reposition, true);
    window.addEventListener("resize", reposition);

    return {
      closeItems: () => items.close(),
      closeCustomers: () => customers.close(),
      closeUnits: () => units.close(),
      closeReferences: () => references.close(),
      refreshReference(input) {
        if (!references.input) return;
        if (input && input === document.activeElement) references.open(input);
        else references.close();
      },
    };
  }

  return {connect, positionMenu};
})();
