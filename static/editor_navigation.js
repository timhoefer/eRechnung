// One navigation may prepare a new editor at a time. Replacing an invoice
// needs consent; changing the UI language keeps the current draft instead.
window.EditorNavigation = (() => {
  "use strict";

  function saveSettings(panelUrl) {
    const pane = document.getElementById("settings-pane");
    const form = pane.querySelector("#archive-issuer-form");
    const url = new URL(form?.action || panelUrl || window.SETTINGS_PANEL_URL, window.location.href);
    if (form) {
      url.search = new URLSearchParams(new FormData(form)).toString();
      // A pending refresh locks filters at their visible values. FormData
      // omits disabled controls, but the translated view must retain them.
      for (const select of form.querySelectorAll("select:disabled")) {
        url.searchParams.set(select.name, select.value);
      }
    }
    sessionStorage.setItem(window.EditorDrafts.key() + ":settings", JSON.stringify({
      url: url.href, selection: window.ArchiveSelection?.capture(pane),
    }));
  }

  function create({busy, hasContent, snapshot, sellerSnapshot, flush,
                   saveDraft, settings, preview, handOff, onDeparture, onError}) {
    let active = null;

    // Keep a failed opt-out visible in this editor before any navigation
    // can replace it. Only wait for the local write, never an update check.
    async function flushBeforeNavigation(options) {
      if (window.UpdateChecks && !await window.UpdateChecks.waitForPreference()) return false;
      return flush({waitForCustomer: true, ...options});
    }

    // Consent only applies to the invoice the user saw. The form remains
    // editable during saves and while an archive revision is being prepared.
    function unchanged(invoice, seller) {
      if (!busy() && invoice === snapshot() && (seller === undefined || seller === sellerSnapshot())) return true;
      window.EditorNotifications.error(window.MSG_NAVIGATION_CHANGED);
      return false;
    }

    async function switchIssuer(form) {
      const select = document.getElementById("issuer-select");
      const target = select?.value;
      const switching = form.id === "issuer-switch-form";
      // Even ignored changes must leave the current issuer selected.
      if (select) select.value = window.ISSUER_ID;
      if (active || busy() || (switching && target === window.ISSUER_ID)) return;
      active = "issuer";
      if (select) select.disabled = true;
      const dialog = form.closest?.("dialog");
      const label = form.elements?.namedItem("profile_label");
      const requestedName = label?.value;
      let cancelled = false;
      function cancel() { cancelled = true; }
      dialog?.addEventListener("close", cancel);
      try {
        const invoice = snapshot();
        if (hasContent() && !await window.EditorDialogs.confirm("issuer-switch-dialog", "switch")) return;
        if (!await flushBeforeNavigation()) return;
        // A cancelled creation/restoration must stay cancelled even if the
        // same dialog has already been opened again by the time saving ends.
        if (cancelled || (dialog && !dialog.open) || form.isConnected === false) return;
        if (label?.value !== requestedName) {
          window.EditorNotifications.error(window.MSG_NAVIGATION_CHANGED);
          return;
        }
        if (!unchanged(invoice)) return;
        // A disabled select is omitted from the native GET.
        if (select) select.disabled = false;
        if (switching) select.value = target;
        form.submit();
        // This modal lives outside the locked editor. Once the browser
        // has accepted the POST, a second click must not create another issuer.
        dialog?.close();
        onDeparture?.();
      } finally {
        dialog?.removeEventListener("close", cancel);
        if (select) {
          select.disabled = false;
          // submit() captured the target synchronously. A stopped GET or
          // 204 leaves this document (and its original issuer) in place.
          select.value = window.ISSUER_ID;
        }
        active = null;
      }
    }

    async function loadArchiveInvoice(destination, loadingReference = false) {
      if (active || busy()) return;
      active = "archive";
      try {
        const invoice = snapshot();
        if (hasContent(loadingReference)) {
          const id = loadingReference ? "reference-load-dialog" : "archive-load-dialog";
          if (!await window.EditorDialogs.confirm(id, "load")) return;
        }
        if (!await flushBeforeNavigation({onlyIfEdited: !loadingReference})) return;
        if (!unchanged(invoice)) return;
        // A revision needs another round trip before its URL is available.
        if (typeof destination === "function") {
          // The user can reopen the editor and change the seller after
          // the initial save finished, before the next autosave fires.
          const seller = sellerSnapshot();
          destination = await destination();
          if (!unchanged(invoice, seller)) return;
        }
        window.location.assign(destination);
        onDeparture?.();
      } catch (error) {
        onError(error);
      } finally {
        active = null;
      }
    }

    async function switchLanguage(url) {
      if (active || busy()) return;
      active = "language";
      let navigating = false;
      try {
        preview.cancel();
        if (!await flushBeforeNavigation() || busy()) return;
        // A dialog opened during saving can hold edits outside the draft.
        if (document.querySelector("dialog[open]")) return;
        const target = saveDraft();
        const panel = settings();
        if (panel.open) saveSettings(panel.url);
        window.location.assign(url + target);
        navigating = true;
        handOff();
      } catch (error) {
        onError(error);
      } finally {
        active = null;
        if (!navigating) preview.update(true);
      }
    }

    return {
      get pending() { return active !== null; },
      get switchingLanguage() { return active === "language"; },
      switchIssuer, loadArchiveInvoice, switchLanguage,
    };
  }

  return {create};
})();
