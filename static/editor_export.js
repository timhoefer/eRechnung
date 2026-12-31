// The editor owns the draft and navigation. This controller owns the single
// active submission, from the first click to handing the POST to the browser.
window.EditorExport = (() => {
  "use strict";

  function validateBuyerVat(form) {
    const treatment = document.querySelector("#tax_treatment")?.value;
    if (treatment !== "eu_reverse" && treatment !== "non_eu") return true;
    const vat = form.querySelector('[name="buyer_vat_id"]');
    if (!vat || vat.value.trim()) return true;
    vat.setCustomValidity(window.MSG_NEED_BUYER_VAT || "VAT ID required");
    // A quick focus change can cancel WebKit's deferred validation scroll.
    const field = vat.closest("label") || vat;
    field.scrollIntoView({block: "nearest", inline: "nearest"});
    vat.reportValidity();
    vat.focus();
    return false;
  }

  function reviewContext(form) {
    // The pending document lives on disk. Never post the open invoice or
    // consume its draft when reviewing an interrupted export.
    const body = new URLSearchParams({_review_pending: "1"});
    for (const name of ["issuer", "data_scope", "output_scope", "correction_source", "doc_type",
                        "correction_revision", "revision_ticket"]) {
      const field = form.elements.namedItem(name);
      if (field) body.set(name, field.value);
    }
    return body;
  }

  function showRecovered(message) {
    const recovery = document.getElementById("export-recovery");
    recovery.hidden = true;
    document.getElementById("export-recovered")?.remove();
    const notice = document.createElement("div");
    notice.className = "callout";
    notice.id = "export-recovered";
    notice.setAttribute("role", "status");
    recovery.after(notice);
    notice.textContent = message;
  }

  function connect({autosave, preview, navigationPending, customerPending, snapshot, sellerSnapshot, flush,
                    stopLanguageRedirect, onSubmitted, onRecovered, onError}) {
    let state = "idle";

    function resetSubmission() {
      // A stopped navigation or a cached page can bring back the original
      // editor. Unlock it without submitting a second time.
      if (state !== "submitted") return;
      state = "idle";
      const button = document.getElementById("generate-btn");
      if (button) button.disabled = false;
    }

    async function recover(form, confirmation) {
      const body = reviewContext(form);
      // The pending export may itself prevent a new seller save.
      autosave.seller.cancel();
      await autosave.seller.pending();
      const response = await confirmation.fetch(form.action, {method: "POST", body});
      const result = await response.json();
      if (!response.ok || !result.ok) {
        window.EditorNotifications.error(result.message);
        return;
      }
      onRecovered(result);
      showRecovered(result.message);
    }

    async function generate(form, cancelled) {
      preview.cancel();
      stopLanguageRedirect();
      // Inputs remain editable while both save queues drain. A changed
      // invoice needs a new click, even if the form is still valid.
      const invoice = snapshot();
      if (!await flush() || cancelled() || !form.reportValidity()) return;
      // The local notice read and the critical warning dialog can outlive
      // both the debounce and a complete seller write. Check both again.
      const seller = sellerSnapshot();
      const saved = autosave.seller.pending();
      if (window.UpdateChecks && !await window.UpdateChecks.confirmExport()) return;
      if (cancelled()) return;
      if (autosave.seller.conflict || navigationPending() || customerPending() || invoice !== snapshot()
          || seller !== sellerSnapshot() || saved !== autosave.seller.pending()) {
        window.EditorNotifications.error(window.MSG_EXPORT_CHANGED);
        return;
      }
      if (!form.reportValidity()) return;
      const revision = document.getElementById("settings-form")?.querySelector('[name="seller_revision"]');
      const expected = form.querySelector('[name="seller_revision"]');
      if (revision && expected) expected.value = revision.value;

      // prepareExport attaches a one-shot formdata listener for the POST.
      // No new FormData or asynchronous work between here and submit().
      window.EditorDrafts.prepareExport(form);
      autosave.seller.cancel();
      autosave.customer.cancel();
      form.submit();
      state = "submitted";
      onSubmitted?.();
      preview.handOff();
    }

    async function submit(event) {
      const {target: form, submitter: button} = event;
      if (form.id !== "invoice-form") return;
      const review = button?.name === "_review_pending" && window.ChangeConfirmation;
      // Preserve other form actions and the server-rendered review fallback.
      if (!review && button?.hasAttribute("formaction")) return;
      event.preventDefault();
      if (state !== "idle" || navigationPending()) return;
      if (!review) {
        if (customerPending()) return;
        if (autosave.seller.conflict) { autosave.seller.showConflict(); return; }
        if (!validateBuyerVat(form)) return;
      }

      state = "saving";
      if (button) button.disabled = true;
      // Blurring a field can open a deferred warning during the first save.
      // Escape must cancel the entire submission, even before confirmExport.
      const notice = review ? null : document.getElementById("update-details");
      let cancelled = false;
      const cancelExport = () => { cancelled = true; };
      notice?.addEventListener("cancel", cancelExport);
      try {
        if (review) await recover(form, review);
        else await generate(form, () => cancelled);
      } catch (error) {
        // After the POST only the preview can fail. A generic retry prompt
        // here could lead to a duplicate export.
        if (state === "submitted") window.EditorNotifications.error(window.MSG_PREVIEW_STALE);
        else onError(error);
      } finally {
        notice?.removeEventListener("cancel", cancelExport);
        if (state === "saving") {
          state = "idle";
          if (button) button.disabled = false;
          preview.update(true);
        }
      }
    }

    document.addEventListener("submit", submit);
    document.addEventListener("input", event => {
      if (event.target.name === "buyer_vat_id") event.target.setCustomValidity("");
    });
    return {
      get saving() { return state === "saving"; },
      get idle() { return state === "idle"; },
      resetSubmission,
    };
  }

  return {connect};
})();
