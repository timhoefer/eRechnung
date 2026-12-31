// Seller and customer writes run independently. Within one queue snapshots
// are written in order, and cancelling a timer never cancels an active write.
window.EditorAutosave = (() => {
  "use strict";

  function queue() {
    let timer;
    let tail = Promise.resolve(true);
    function cancel() {
      if (timer !== undefined) clearTimeout(timer);
      timer = undefined;
    }
    function schedule(save) {
      cancel();
      timer = setTimeout(save, 700);
    }
    function enqueue(write) {
      tail = tail.then(write);
      return tail;
    }
    return {cancel, schedule, enqueue, pending: () => tail, scheduled: () => timer !== undefined};
  }

  function showPendingChange(kind, pending) {
    const notice = document.getElementById(kind + "-change-pending");
    if (notice) notice.hidden = !pending;
  }

  function sellerSaves(request, seller) {
    const writes = queue();
    let conflict = false;
    let edits = 0;
    let savedEdits = 0;

    function showConflict(message) {
      conflict = true;
      const notice = document.getElementById("master-conflict");
      if (notice) notice.hidden = false;
      const details = document.getElementById("master-data");
      if (details) details.open = true;
      if (notice) notice.scrollIntoView({block: "center"});
      if (message) window.EditorNotifications.error(message);
    }

    function handleConflict(data, interactive) {
      // A pending export only blocks saves until it has been reviewed.
      const recovery = document.getElementById("export-recovery");
      if (data.pending_export && recovery) {
        recovery.querySelector("p").textContent = data.message;
        recovery.hidden = false;
        if (interactive) recovery.scrollIntoView({block: "center"});
      } else {
        showConflict(data.message);
      }
    }

    function save(interactive = false) {
      if (window.ISSUER_RETIRED || window.REVISION_TICKET) return Promise.resolve(true);
      if (seller.deleting() || conflict) return Promise.resolve(false);
      const form = document.getElementById("settings-form");
      if (!form || !window.SELLER_AUTOSAVE_URL) return Promise.resolve(true);
      // FormData bypasses native validation on autosave, export and navigation.
      // An empty contact is allowed here. XRechnung checks it at export.
      const email = form.querySelector('[name="email"]');
      if (email?.validity?.typeMismatch) {
        if (interactive) seller.reportInvalid(email);
        return Promise.resolve(false);
      }
      // Capture the edit now, but take the revision from the previous completed
      // save (or a logo update) when this write actually starts.
      const body = new FormData(form);
      const edit = edits;
      return writes.enqueue(async () => {
        if (conflict) return false;
        try {
          const revision = form.querySelector('[name="seller_revision"]');
          body.set("seller_revision", revision.value);
          const response = await request(window.SELLER_AUTOSAVE_URL, {method: "POST", body}, interactive);
          showPendingChange("master", response.status === 428 || response.status === 422);
          if (response.status === 428) return false;
          if (response.status === 409) {
            handleConflict(await response.json(), interactive);
            return false;
          }
          if (response.status === 422) {
            if (interactive) {
              const details = document.getElementById("master-data");
              if (details) details.open = true;
              window.EditorNotifications.error((await response.json()).message);
            }
            return false;
          }
          if (!response.ok) throw new Error("Seller save failed");
          const savedRevision = response.headers.get("X-Seller-Revision");
          if (!savedRevision) throw new Error("Missing seller revision");
          const changed = savedRevision !== revision.value;
          revision.value = savedRevision;
          savedEdits = edit;
          seller.saved(changed, body.get("profile_label") || body.get("name"));
          return true;
        } catch (error) {
          if (error.name === "AbortError") showPendingChange("master", true);
          else window.EditorNotifications.error();
          return false;
        }
      });
    }

    function schedule() {
      if (seller.deleting() || conflict) return;
      edits++;
      writes.schedule(save);
    }

    return {
      save, schedule, cancel: writes.cancel, pending: writes.pending, showConflict,
      get conflict() { return conflict; },
      get edited() { return edits > 0; },
      // A newer change may still be waiting for its timer when a write completes.
      get unsaved() { return edits !== savedEdits; },
    };
  }

  function customerFields(form) {
    // No invoice positions or payment details belong in a customer edit.
    const fields = new FormData();
    fields.append("data_scope", window.ISSUER_SCOPE);
    form.querySelectorAll('[name^="buyer_"]').forEach(el => fields.append(el.name, el.value));
    return fields;
  }

  function customerSaves(request, customer) {
    const writes = queue();

    function save() {
      writes.cancel();
      // Keep new customers as drafts until explicitly saved. A pause while
      // typing must never create a partial customer record.
      if (customer.busy() || !customer.selected()) return writes.pending();
      const form = document.getElementById("invoice-form");
      if (!form || !window.CUSTOMER_AUTOSAVE_URL) return writes.pending();
      if (!form.querySelector('[name="buyer_name"]')?.value.trim()) return writes.pending();
      const body = customerFields(form);
      return writes.enqueue(async () => {
        // A switch, deletion or explicit save may have started while waiting.
        if (customer.busy()) return;
        const previous = customer.selected();
        if (!previous) return;
        body.append("prev_name", previous);
        if (customer.revision()) body.append("_customer_revision", customer.revision());
        try {
          const response = await request(window.CUSTOMER_AUTOSAVE_URL, {method: "POST", body}, false);
          showPendingChange("customer", response.status === 428);
          if (response.status === 428) return;
          const data = await response.json();
          if (customer.showErrors(data, body)) return;
          if (response.status >= 400) {
            window.EditorNotifications.error(data.message);
            return;
          }
          if (data.name) customer.saved(data);
        } catch (error) {
          if (error.name !== "AbortError") window.EditorNotifications.error();
        } finally {
          customer.refresh();
        }
      });
    }

    function schedule() {
      customer.refresh();
      if (!customer.busy()) writes.schedule(save);
    }
    function flushScheduled() {
      if (writes.scheduled()) save();
    }
    return {save, schedule, cancel: writes.cancel, pending: writes.pending, flushScheduled};
  }

  function create(options) {
    const seller = sellerSaves(options.request, options.seller);
    const customer = customerSaves(options.request, options.customer);

    async function flush(state, {waitForCustomer = false, onlyIfEdited = false} = {}) {
      // The form stays editable while saving. A second write or a still
      // debounced edit can arrive while either queue is being drained.
      for (;;) {
        seller.cancel();
        const before = state();
        // Just opening the archive must not rewrite untouched issuer data.
        const saving = onlyIfEdited && !seller.edited ? seller.pending() : seller.save(true);
        const queued = seller.pending();
        if (!(await saving)) return false;
        if (waitForCustomer) {
          let current;
          do {
            current = customer.pending();
            await current;
          } while (current !== customer.pending());
        }
        if (queued === seller.pending() && before === state()) return true;
        onlyIfEdited = false;
      }
    }

    return {seller, customer, flush};
  }

  return {create, showPendingChange, customerFields};
})();
