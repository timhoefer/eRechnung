// Shared by the invoice form (including its lazy settings panel) and /validate.
(() => {
  const consent = document.getElementById("update-consent");
  const details = document.getElementById("update-details");
  const closeDetails = document.getElementById("update-continue");
  const badge = document.getElementById("update-badge");
  const config = document.getElementById("update-checks");
  const startup = config.hasAttribute("data-startup");
  let automatic = consent ? null : document.getElementById("auto-update-checks")?.checked ?? startup;
  let consentRevision = config.dataset.consentRevision;
  let saving = null;
  let preferenceWrite = null;
  let pendingOptIn = false;
  let preferenceChanges = 0;
  let saveFailed = false;
  let preferenceUnknown = config.hasAttribute("data-state-unreadable");
  let lastSuccess = 0;
  let lastConfirmed = 0;
  let lastResult = null;
  let manualCheck = 0;
  let manualPending = false;
  let manualError = "";
  let backup = null;
  let pageActive = true;
  let navigating = () => false;

  // Flags belong to this tab and app process. History covers reloads. If
  // storage is full, an unnamed tab can also carry them between app pages.
  const session = config.dataset.session;
  const shown = new Set(history.state?.updates?.session === session ? history.state.updates.keys : []);
  const flagPrefix = "erechnung-updates:" + session + ":";
  if (window.name.startsWith(flagPrefix)) {
    for (const flag of window.name.slice(flagPrefix.length).split(",")) {
      if (/^update-(startup|manual|critical-\d{1,6}\.\d{1,6}\.\d{1,6})$/.test(flag)) shown.add(flag);
    }
  }
  function remembered(key) {
    if (shown.has(key)) return true;
    try {
      return sessionStorage.getItem(key) === session;
    } catch { /* Optional, e.g. in private browser windows. */ }
    return false;
  }

  function remember(key) {
    shown.add(key);
    try {
      sessionStorage.setItem(key, session);
    } catch {
      // Never replace a window name supplied by the caller or include
      // invoice data, URLs, release text or permissions in this fallback.
      if (!window.name || window.name.startsWith("erechnung-updates:")) {
        window.name = flagPrefix + [...shown].join(",");
      }
      try {
        history.replaceState({ ...history.state, updates: { session, keys: [...shown] } }, "");
      } catch { /* The in-memory flags still work within this page. */ }
    }
  }

  function pendingCritical() {
    if (badge.hidden || badge.dataset.severity !== "critical") return null;
    const key = "update-critical-" + badge.querySelector("[data-update-version]").textContent;
    return remembered(key) ? null : key;
  }

  function acknowledge() {
    const key = pendingCritical();
    if (key) remember(key);
  }

  function whenFree(show, deferred = false) {
    const retry = () => requestAnimationFrame(() => whenFree(show, true));
    const other = document.querySelector("dialog[open]");
    if (other) {
      other.addEventListener("close", retry, { once: true });
      return;
    }
    const overlay = document.querySelector(".modal-backdrop:not([hidden])");
    if (overlay) {
      const observer = new MutationObserver(() => { observer.disconnect(); retry(); });
      observer.observe(overlay, { attributeFilter: ["hidden"] });
      return;
    }
    // Let the user finish typing. Recheck after focus moves to another field.
    const field = document.activeElement;
    if (field?.matches("input:not([type=checkbox]), textarea, select, [contenteditable]")) {
      field.addEventListener("blur", retry, { once: true });
      return;
    }
    show(deferred);
  }

  function releaseUrl(data) {
    const release = "https://github.com/timhoefer/eRechnung/releases/tag/";
    // Never use an arbitrary link or HTML from the release metadata.
    const bare = data.url === release + data.latest || data.tag === data.latest;
    return release + (bare ? data.latest : "v" + data.latest);
  }

  function scope() {
    return window.ISSUER_SCOPE || config.dataset.scope;
  }

  function scopedPost() {
    return {method: "POST", headers: {"X-Data-Scope": scope(), "X-Requested-With": "fetch"}};
  }

  // A local backup belongs to one folder and release. A cached notice is
  // never proof of a backup. Keep the link absent until the user can open
  // it normally, including in webviews that block asynchronous popups.
  function renderDownload(element, data) {
    const current = backup?.scope === scope() && backup.version === data.latest ? backup : null;
    const locked = (config.hasAttribute("data-backup-required") || data.error === "backup") && !current?.ok;
    const link = element.querySelector("a");
    link.hidden = locked;
    if (locked) link.removeAttribute("href");
    else link.href = releaseUrl(data);
    const button = element.querySelector("[data-prepare-backup]");
    button.hidden = !locked;
    button.disabled = !!current?.pending;
    const status = element.querySelector("[data-backup-status]");
    status.textContent = current?.message || "";
    status.hidden = !status.textContent;
  }

  let displayed;
  function refreshDownloads() {
    if (!badge.hidden && displayed) renderDownload(details, displayed);
    syncManualResult();
  }

  async function prepareBackup() {
    if (badge.hidden || !displayed || backup?.pending) return;
    const request = {scope: scope(), version: displayed.latest, pending: true, message: config.dataset.backupPending};
    backup = request;
    refreshDownloads();
    try {
      const response = await fetch("/updates/backup", scopedPost());
      const result = await response.json();
      request.ok = response.ok && result.ok && !!result.backup;
      request.message = request.ok ? result.backup : result.message || config.dataset.backupFailed;
    } catch {
      request.message = config.dataset.backupFailed;
    } finally {
      request.pending = false;
      if (backup === request) refreshDownloads();
    }
  }

  function fillNotice(element, data) {
    renderDownload(element, data);
    element.querySelector("[data-update-version]").textContent = data.latest;
    const tag = element.querySelector(".update-tag");
    tag.dataset.severity = data.severity;
    tag.textContent = tag.dataset[data.severity] || "";
    tag.hidden = !tag.textContent;
    const message = element.querySelector("[data-update-message]");
    message.textContent = data.message || "";
    message.hidden = !data.message;
  }

  function showNotice(data, check) {
    displayed = data;
    const urgent = data.severity === "critical";
    fillNotice(details, data);
    details.querySelector("#update-normal").hidden = !!data.message;
    details.querySelector("#update-recommendation").hidden = !urgent;
    const description = data.message ? "update-details-message" : "update-normal";
    details.setAttribute("aria-describedby", description + (urgent ? " update-recommendation" : ""));
    closeDetails.textContent = urgent ? closeDetails.dataset.continue : closeDetails.dataset.close;
    badge.dataset.severity = data.severity;
    badge.querySelector("[data-update-version]").textContent = data.latest;
    // The accessible name and tooltip also convey priority without color.
    const level = details.querySelector(".update-tag").textContent;
    badge.title = [badge.textContent.trim(), level].filter(Boolean).join(" · ");
    badge.setAttribute("aria-label", badge.title);
    badge.hidden = false;
    if (urgent && check !== null) whenFree(async deferred => {
      if (check !== lastSuccess || !pendingCritical()) return;
      // A different window may have superseded a warning while the user
      // was editing. Recheck locally before opening it, including on blur.
      if (deferred) await refreshNotice(false);
      whenFree(() => { if (pendingCritical()) details.showModal(); });
    });
  }

  // The settings pane may be replaced during a request. Render from the
  // current check state, including a newer automatic result, into the live pane.
  function syncManualResult() {
    const result = document.getElementById("update-result");
    if (!result || !manualCheck) return;
    document.getElementById("check-updates-btn").disabled = manualPending;
    result.hidden = false;
    const notice = result.querySelector("[data-available]");
    const text = result.querySelector("[data-status]");
    const current = !manualPending && lastConfirmed >= manualCheck && lastResult;
    notice.hidden = !current?.update_available;
    if (!notice.hidden) {
      text.textContent = "";
      fillNotice(notice, current);
    } else {
      notice.querySelector("a").removeAttribute("href");
      text.textContent = manualPending ? result.dataset.checking :
        current ? result.dataset.uptodate : manualError || result.dataset.offline;
    }
  }

  function checkOrder(data) {
    const check = data.check_order;
    if (data.update_session !== session || !Number.isSafeInteger(check) || check < 1) throw new Error();
    return check;
  }

  function acceptResult(data, check, prompt, local = false) {
    // A failed snapshot locks the download, but the release check succeeded.
    if (data.error && data.error !== "backup") return;
    if (!/^\d{1,6}\.\d{1,6}\.\d{1,6}$/.test(data.latest)) return;
    // Re-reading an old release cannot prove that a manual check succeeded.
    if (!local) lastConfirmed = Math.max(lastConfirmed, check);
    if (check <= lastSuccess) return;
    lastSuccess = check;
    lastResult = data;
    if (data.update_available) showNotice(data, prompt ? check : null);
    else {
      badge.hidden = true;
      details.querySelector("a").removeAttribute("href");
      if (details.open) details.close();
    }
  }

  // Only read the local app here. Never queue an export behind a GitHub
  // request, or turn a dropped response into another external check.
  async function refreshNotice(prompt = true) {
    // WebKit can reject an in-flight check while tearing the page down.
    // The destination (or a restored page) reads the same local notice.
    if (!pageActive || navigating()) return false;
    try {
      const lang = encodeURIComponent(document.documentElement.lang);
      const response = await fetch("/updates/notice?lang=" + lang, {
        mode: "same-origin", cache: "no-store", signal: AbortSignal.timeout(800),
      });
      if (!response.ok) return true;
      const data = await response.json();
      const check = checkOrder(data);
      // Another window may have changed the preference since this draft opened.
      if (!data.enabled && !remembered("update-manual")) return false;
      acceptResult(data, check, prompt && !!document.getElementById("invoice-form"), true);
      syncManualResult();
      return !!data.pending;
    } catch {
      return true;
    }
  }

  let localRetry;
  function retryNotice(attempt = 0) {
    const delays = [250, 750, 2000, 5000, 10000, 12000];
    if (!pageActive || attempt >= delays.length) return;
    clearTimeout(localRetry);
    localRetry = setTimeout(async () => {
      if (await refreshNotice()) retryNotice(attempt + 1);
    }, delays[attempt]);
  }

  async function checkUpdates(manual, mode = "startup") {
    if (manual && manualPending) return;
    let path = "/check-updates";
    const requestedScope = scope();
    if (manual) {
      // Navigation may interrupt delivery after the server received the result.
      // Only remember that a manual check was requested, never its contents.
      remember("update-manual");
      manualCheck = lastSuccess + 1;
      manualPending = true;
      manualError = "";
      syncManualResult();
    } else {
      const cached = mode === "restore" || mode === "manual-cache" ||
        (mode === "startup" && remembered("update-startup"));
      path = cached ? "/updates/startup?cached=1" : "/updates/startup";
    }
    try {
      const response = await fetch(path, manual ? scopedPost() : {method: "POST"});
      const data = await response.json();
      if (manual && response.ok && data.error === "backup") {
        backup = {scope: requestedScope, version: data.latest, message: config.dataset.backupFailed};
        refreshDownloads();
      } else if (manual && data.message && (data.error || !response.ok)) {
        manualError = data.message;
        backup = null;
        refreshDownloads();
      }
      if (!response.ok) throw new Error();
      if (manual && data.backup && !data.error && requestedScope === scope()) {
        backup = {scope: requestedScope, version: data.latest, ok: true, message: data.backup};
      }
      // A manual request may reach the local server after a later click.
      const check = checkOrder(data);
      if (manual) manualCheck = check;
      if (data.pending || (!manual && data.enabled === null && data.error)) retryNotice();
      if (!manual && mode !== "manual-cache") {
        if (!automatic || data.enabled !== true) return;
        if (mode !== "restore") remember("update-startup");
      }
      acceptResult(data, check, mode !== "restore");
    } catch {
      // Navigation can abort a request before WebKit fires pagehide. Defer
      // the local read so an unloading page never starts a second request.
      retryNotice();
    } finally {
      if (manual) manualPending = false;
      syncManualResult();
    }
  }

  // The settings pane can be replaced while its preference request is in flight.
  function syncPreference() {
    const box = document.getElementById("auto-update-checks");
    if (!box) return;
    // A click on an indeterminate checkbox must always turn checks off.
    box.indeterminate = preferenceUnknown;
    box.checked = saving?.enabled ?? automatic ?? preferenceUnknown;
    box.disabled = !!saving;
    const error = document.getElementById("update-preference-error");
    error.textContent = preferenceUnknown ? error.dataset.unknown : error.dataset.failed;
    error.hidden = !saveFailed && !preferenceUnknown;
  }

  // A dropped reply does not tell us whether the server saved this choice.
  // Read only the local preference, without starting an update check.
  async function reconcilePreference(choice) {
    try {
      const response = await fetch("/updates/state", {
        mode: "same-origin", cache: "no-store", signal: AbortSignal.timeout(8000),
      });
      if (!response.ok) throw new Error();
      const state = await response.json();
      if (saving !== choice) return;
      if ((state.enabled !== null && typeof state.enabled !== "boolean") || !state.consent_revision) throw new Error();
      automatic = state.enabled;
      consentRevision = state.consent_revision;
      saveFailed = automatic !== choice.enabled;
    } catch {
      if (saving !== choice) return;
      automatic = null;
      preferenceUnknown = saveFailed = true;
    }
    ++preferenceChanges;
  }

  // Load the next page with the latest saved theme. Wait for local writes
  // only, including choices made while another save is in flight.
  function pendingPreference() {
    return saving ? preferenceWrite : window.AppTheme?.pending;
  }

  window.UpdateChecks = {
    setNavigationGuard(isLeaving) { navigating = isLeaving; },
    invalidateBackup() {
      backup = null;
      refreshDownloads();
    },
    // Wait only for a local save and its reconciliation, never for GitHub.
    async waitForPreference() {
      // Saving a theme alone must not resurrect an earlier opt-out error.
      const completed = saving ? null : preferenceWrite;
      while (pendingPreference()) await pendingPreference();
      if (completed === preferenceWrite || !saveFailed) return true;
      document.getElementById("update-preference-error")?.scrollIntoView({ block: "center" });
      return false;
    },
    // A freshly rendered panel includes changes from other windows. Only a
    // pending save or one completed since this request takes precedence.
    preparePanel() {
      const revision = preferenceChanges;
      return () => {
        const box = document.getElementById("auto-update-checks");
        if (box && !saving && revision === preferenceChanges) {
          // A failed read cannot revoke the last confirmed choice or suppress
          // a valid response already on its way from the startup check.
          preferenceUnknown = box.hasAttribute("data-state-unreadable") ||
            (preferenceUnknown && box.hasAttribute("data-no-consent-state"));
          if (!preferenceUnknown) {
            automatic = box.defaultChecked;
            consentRevision = box.dataset.consentRevision;
          }
        }
        syncPreference();
        syncManualResult();
      };
    },
    // Never wait for a network check. Escape leaves this invoice editable.
    async confirmExport() {
      await refreshNotice(false);
      if (!pendingCritical()) return true;
      details.returnValue = "";
      if (!details.open) details.showModal();
      return new Promise(resolve => {
        details.addEventListener("close", () => resolve(details.returnValue === "continue"), { once: true });
      });
    },
  };

  const skip = document.getElementById("update-skip");
  const consentError = document.getElementById("update-consent-error");
  function savePreference(enabled) {
    if (!saving) preferenceWrite = persistPreference(enabled);
  }

  async function persistPreference(enabled) {
    const initial = !!consent?.open;
    const choice = initial ? { enabled, initial } : { enabled };
    saving = choice;
    preferenceUnknown = saveFailed = false;
    syncPreference();
    let timer;
    if (initial) {
      if (enabled) pendingOptIn = true;
      consentError.hidden = skip.hidden = true;
      consent.querySelectorAll(".modal-actions button").forEach(button => { button.disabled = true; });
      timer = setTimeout(() => { skip.hidden = false; }, 1500);
    }
    try {
      const response = await fetch("/updates/preference", {
        method: "POST",
        keepalive: !enabled,
        headers: { "Content-Type": "application/json", "X-Update-Consent": consentRevision },
        body: JSON.stringify(choice),
      });
      if (!response.ok || (await response.json()).enabled !== enabled) throw new Error();
      if (saving !== choice) return;
      automatic = enabled;
      consentRevision = response.headers.get("X-Update-Consent") || consentRevision;
      pendingOptIn = false;
      ++preferenceChanges;
      if (initial && consent.open) consent.close();
      if (enabled) checkUpdates(null, "enabled");
    } catch {
      if (saving !== choice) return;
      await reconcilePreference(choice);
      if (saving !== choice) return;
      // If the user later chooses to leave despite the failure, this session
      // can still restore local notices but must not start a fresh check.
      if (saveFailed && !enabled) remember("update-startup");
      if (initial && consent.open) {
        if (!saveFailed) {
          pendingOptIn = false;
          consent.close();
        } else {
          consentError.textContent = preferenceUnknown ? consentError.dataset.unknown : consentError.dataset.failed;
          consentError.hidden = skip.hidden = false;
        }
      } else if (saveFailed && !enabled && (pendingOptIn || document.getElementById("settings-pane")?.hidden)) {
        window.EditorNotifications?.error(config.dataset.optoutError);
      }
    } finally {
      clearTimeout(timer);
      if (saving === choice) {
        saving = null;
        if (initial) consent.querySelectorAll(".modal-actions button").forEach(button => { button.disabled = false; });
        syncPreference();
      }
    }
  }

  function skipConsent() {
    consent.close();
    // Closing a pending manual-only choice must not unlock the settings
    // checkbox until that write has finished or been reconciled.
    if (saving && !saving.enabled) return;
    saving = null;
    // Even a lost response may have saved the opt-in. The server orders this
    // opt-out ahead of a late first-run activation under the same lock.
    if (pendingOptIn) savePreference(false);
  }

  document.addEventListener("change", event => {
    if (event.target.id === "auto-update-checks") savePreference(!preferenceUnknown && event.target.checked);
  });
  // Standalone validation and archive forms navigate away just like links.
  // Resume only the first submission, retaining its submitter and validation.
  let awaitingSubmission = false;
  document.addEventListener("submit", async event => {
    if (!pendingPreference() || event.defaultPrevented || document.getElementById("invoice-form")) return;
    const form = event.target;
    if (form.method === "dialog") return;
    event.preventDefault();
    if (awaitingSubmission) return;
    awaitingSubmission = true;
    try {
      if (await window.UpdateChecks.waitForPreference() && form.isConnected) {
        form.requestSubmit(event.submitter ?? undefined);
      }
    } finally {
      awaitingSubmission = false;
    }
  });
  document.addEventListener("click", event => {
    if (event.target.closest("[data-prepare-backup]")) prepareBackup();
    if (event.target.closest("#check-updates-btn")) checkUpdates(true);
    // The standalone validation page does not load the editor's switchLanguage.
    const link = event.target.closest(".langswitch a, .back-link a, a[data-load-invoice], a[data-archive-page], a[data-archive-history]");
    if (pendingPreference() && link && !document.getElementById("invoice-form") && !event.defaultPrevented &&
        !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) {
      event.preventDefault();
      window.UpdateChecks.waitForPreference().then(saved => {
        if (saved) location.assign(link.href);
      });
    }
  });
  badge.addEventListener("click", () => details.showModal());
  details.addEventListener("cancel", acknowledge);
  closeDetails.addEventListener("click", () => {
    acknowledge();
    details.close("continue");
  });
  if (consent) {
    skip.addEventListener("click", skipConsent);
    document.getElementById("update-enable").addEventListener("click", () => savePreference(true));
    document.getElementById("update-manual").addEventListener("click", () => savePreference(false));
    consent.addEventListener("cancel", event => {
      event.preventDefault();
      if (saving || !consentError.hidden) skipConsent();
      else savePreference(false);
    });
  }
  window.addEventListener("pagehide", () => {
    pageActive = false;
    clearTimeout(localRetry);
  });
  window.addEventListener("pageshow", async event => {
    pageActive = true;
    if (event.persisted && await refreshNotice()) retryNotice();
  });
  window.addEventListener("load", () => {
    if (preferenceUnknown) syncPreference();
    if (consent) whenFree(() => {
      if (automatic === null && !saving) consent.showModal();
    });
    // A prior manual check on /validate may have completed during navigation.
    // Restore it locally even when this is the first visit to the editor.
    if (startup) {
      if (config.dataset.notice && !lastSuccess) showNotice(JSON.parse(config.dataset.notice), 0);
      checkUpdates();
    }
    else if (automatic) checkUpdates(null, "restore");
    else if (remembered("update-manual")) checkUpdates(null, "manual-cache");
  }, { once: true });
})();
