// Explicit customer actions share one lock and the existing autosave queue.
// The displayed name can be a search, a rename or a new customer. Only the
// saved identity may identify a record for updates and deletion.
window.EditorCustomers = (() => {
  "use strict";

  // Keep the clicked row through reordering. A list replacement must still
  // contain exactly one copy of that record before we apply it.
  function resolve(target) {
    if (!target) return -1;
    const list = window.CUSTOMERS || [];
    const index = list.indexOf(target);
    if (index >= 0) return index;
    const matches = list.filter(c => target._selection ? c._selection === target._selection :
      c.name === target.name && JSON.stringify(c) === JSON.stringify(target));
    return matches.length === 1 ? list.indexOf(matches[0]) : -1;
  }

  function choices(input, choose) {
    const query = input.value.trim().toLowerCase();
    const matches = (window.CUSTOMERS || []).filter(c => !query || (c.name || "").toLowerCase().includes(query));
    // A response can replace or reorder the list while the menu is open.
    const options = matches.map(c => ({
      label: c.name,
      detail: (c._selection
        ? [c.city, c.postcode, c.country, c.address_line, c.contact, c.reference, c.vat_id, c.email]
        : [c.city, c.vat_id]).filter(Boolean).join(" · "),
    }));
    return {
      options,
      choose(index) {
        const current = resolve(matches[index]);
        if (current >= 0) return choose(current);
      },
    };
  }

  function buyerSnapshot(form) {
    const fields = form.querySelectorAll('[name^="buyer_"]');
    return {
      buyer: JSON.stringify([...fields].map(field => [field.name, field.value])),
      due: form.querySelector('[name="due_date"]')?.value,
      treatment: form.querySelector('[name="tax_treatment"]')?.value,
    };
  }

  function changedSince(form, original) {
    const current = buyerSnapshot(form);
    return original.buyer !== current.buyer || original.due !== current.due || original.treatment !== current.treatment;
  }

  function create({queue, request, onError, selection, view}) {
    let pending = false;
    let deletion = null;

    // Capture fields on click, then let an already running save settle before
    // reading prev_name. No queued autosave may recreate a deleted customer.
    async function run(action, fail = onError) {
      if (pending) return;
      pending = true;
      try {
        queue.cancel();
        view.refresh();
        await queue.pending();
        await action();
      } catch (error) {
        fail(error);
      } finally {
        pending = false;
        view.refresh();
      }
    }

    async function choose(index) {
      if (pending) return;
      const isNew = index === null;
      const target = isNew ? null : window.CUSTOMERS?.[index];
      if (!isNew && !target) return;
      const form = document.getElementById("invoice-form");
      const original = buyerSnapshot(form);
      let switched = false;
      await run(async () => {
        if (changedSince(form, original)) return;
        if ((isNew || window.ChangeConfirmation) && selection.changed(isNew)) {
          if (!await view.confirmSwitch()) return;
        }
        // The name used to search is intentionally replaced, a later edit is not.
        if (changedSince(form, original)) return;
        if (isNew) view.clear({focus: true});
        else {
          const current = resolve(target);
          if (current < 0) return;
          view.apply(current, selection.saved() === window.CUSTOMERS[current]);
        }
        window.EditorAutosave.showPendingChange("customer", false);
        switched = true;
      });
      if (!switched) queue.schedule();
    }

    function save(button) {
      if (pending || button.disabled) return;
      const form = document.getElementById("invoice-form");
      const body = window.EditorAutosave.customerFields(form);
      return run(async () => {
        body.append("prev_name", selection.name);
        if (selection.revision) body.append("_customer_revision", selection.revision);
        const response = await request(button.getAttribute("formaction"), {
          method: "POST", body, headers: {"X-Requested-With": "fetch"},
        });
        const data = await response.json();
        if (!response.ok || !data.ok) {
          if (!view.showErrors(data, body)) window.EditorNotifications.error(data.message);
          return;
        }
        window.EditorAutosave.showPendingChange("customer", false);
        selection.replaceCustomers(data.customers);
        selection.setIdentity((body.get("buyer_name") || "").trim(), data.selection);
        view.clearNameError(form);
        window.EditorNotifications.success(data.message);
      });
    }

    function promptDelete() {
      if (pending) return;
      const record = selection.saved();
      if (!record) return;
      deletion = {name: record.name, revision: selection.revision,
        snapshot: buyerSnapshot(document.getElementById("invoice-form"))};
      if (window.ChangeConfirmation) return document.getElementById("cust-delete-confirm").click();
      const message = document.getElementById("cust-del-message");
      if (message) message.textContent = message.dataset.template.replace("{name}", record.name);
      document.getElementById("cust-delete-modal").hidden = false;
    }

    function cancelDelete() {
      const modal = document.getElementById("cust-delete-modal");
      if (modal) modal.hidden = true;
      deletion = null;
    }

    async function remove(button) {
      if (pending || !deletion) return;
      const {name, revision, snapshot} = deletion;
      button.disabled = true;
      try {
        await run(async () => {
          // A preceding save may have renamed the record since the click.
          if (selection.saved()?.name !== name || selection.revision !== revision) return;
          const body = new FormData();
          body.append("data_scope", window.ISSUER_SCOPE);
          body.append("buyer_name", name);
          if (selection.revision) body.append("_customer_revision", selection.revision);
          const response = await request(button.dataset.url, {
            method: "POST", body, headers: {"X-Requested-With": "fetch"},
          });
          const data = await response.json();
          if (!response.ok || !data.ok) return window.EditorNotifications.error(data.message);
          selection.replaceCustomers(data.customers);
          // A manual deadline or tax change belongs to the invoice. Preserve
          // it without repopulating the deleted customer on the next export.
          const form = document.getElementById("invoice-form");
          const current = buyerSnapshot(form);
          if (snapshot.buyer === current.buyer) {
            view.clear({keepDue: snapshot.due !== current.due, keepTreatment: snapshot.treatment !== current.treatment});
          } else {
            // Export also saves new customers by name. Keep later edits, but
            // require an explicit name before the deleted record can reappear.
            selection.setIdentity("");
            const buyer = form.querySelector('[name="buyer_name"]');
            if (buyer.value.trim().toLowerCase() === name.trim().toLowerCase()) {
              buyer.value = "";
              view.clearNameError(form);
              view.schedulePreview();
            }
          }
          window.EditorAutosave.showPendingChange("customer", false);
          window.EditorNotifications.success(data.message);
        });
      } finally {
        cancelDelete();
        button.disabled = false;
      }
    }

    return {get pending() { return pending; }, choose, save, promptDelete, cancelDelete, remove, run};
  }

  return {create, choices};
})();
