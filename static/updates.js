// Shared by the invoice form (including its lazy settings panel) and /validate.
(() => {
  const consent = document.getElementById("update-consent");
  const details = document.getElementById("update-details");
  const closeDetails = document.getElementById("update-continue");
  const badge = document.getElementById("update-badge");
  const config = document.getElementById("update-checks");
  const download = document.getElementById("update-download-status");
  const validVersion = value => typeof value === "string" && /^\d{1,6}\.\d{1,6}\.\d{1,6}$/.test(value);
  const startup = config.hasAttribute("data-startup");
  let downloadEnabled = config.hasAttribute("data-download");
  let automatic = consent ? null : document.getElementById("auto-update-checks")?.checked ?? startup;
  let consentRevision = config.dataset.consentRevision;
  let saving = null;
  let preferenceWrite = null;
  let pendingOptIn = false;
  let preferenceChanges = 0;
  let saveFailed = false;
  let preferenceUnknown = config.hasAttribute("data-state-unreadable");
  let lastSuccess = 0;
  let revocation = null;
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

  function setDownloadLinks(element, data) {
    // Both the Windows site and the release page lead to installers.
    for (const link of element.querySelectorAll("a")) {
      link.hidden = !data;
      if (data) link.href = link.dataset.downloadPage || releaseUrl(data);
      else link.removeAttribute("href");
    }
  }

  // A local backup belongs to one folder and release.
  function backupFor(latest) {
    return backup && backup.scope === scope() && backup.version === latest ? backup : null;
  }

  function installPending() {
    return ["installing", "queued"].includes(download?.dataset.state);
  }

  // A cached notice is never proof of a backup. Keep the link absent until
  // the user can open it normally, also in webviews blocking async popups.
  function renderDownload(element, data) {
    const current = backupFor(data.latest);
    const locked = (config.hasAttribute("data-backup-required") || data.error === "backup" || !!current) &&
      (manualPending || submitting || !current?.ok);
    setDownloadLinks(element, locked ? null : data);
    const button = element.querySelector("[data-prepare-backup]");
    const pending = installPending();
    button.hidden = !locked || pending;
    button.disabled = manualPending || !!backup?.pending || submitting;
    const status = element.querySelector("[data-backup-status]");
    const checking = manualPending && document.getElementById("update-result")?.dataset.checking;
    // Another window may already be installing. Keep any local failure for
    // cancellation, but never show a retry hint without its action.
    status.textContent = pending ? "" : checking || current?.message || "";
    status.hidden = !status.textContent;
    const failed = !!current && !current.pending && !current.ok;
    status.classList.toggle("update-save-error", !pending && !checking && failed);
  }

  let displayed;
  function refreshDownloads() {
    if (!badge.hidden && displayed) renderDownload(details, displayed);
    if (download?.dataset.state) renderPackage();
    syncManualResult();
  }

  async function prepareBackup() {
    if (badge.hidden || !displayed || manualPending || backup?.pending || submitting || installPending()) return;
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

  function renderNotice(data) {
    displayed = data;
    const urgent = data.severity === "critical";
    fillNotice(details, data);
    // Keep the manual Windows instructions alongside important release notices.
    details.querySelector("#update-normal").hidden = !!data.message && !details.querySelector("[data-download-page]");
    details.querySelector("#update-recommendation").hidden = !urgent;
    closeDetails.textContent = urgent ? closeDetails.dataset.continue : closeDetails.dataset.close;
    badge.dataset.severity = data.severity;
    badge.querySelector("[data-update-version]").textContent = data.latest;
    badge.hidden = false;
  }

  function showNotice(data, check, prompt = true) {
    renderNotice(data);
    if (download) {
      // A late warning can still be relevant even after its package was revoked.
      const state = revocation && check < revocation.check ? revocation.state : data.download;
      showDownload(downloadEnabled ? state : "off", data.job, undefined, data.download_valid_ms);
    } else labelBadge();
    if (data.severity === "critical" && prompt) whenFree(async deferred => {
      if (check !== lastSuccess || !pendingCritical()) return;
      // A different window may have superseded a warning while the user
      // was editing. Recheck locally before opening it, including on blur.
      if (deferred) await refreshNotice(false);
      whenFree(() => { if (pendingCritical()) details.showModal(); });
    });
  }

  function labelBadge() {
    const description = [...details.querySelectorAll(":scope > p[id]:not([hidden])")];
    details.setAttribute("aria-describedby", description.map(p => p.id).join(" "));
    // The accessible name and tooltip also convey priority without color.
    const level = details.querySelector(".update-tag").textContent;
    badge.title = [badge.textContent.trim(), level].filter(Boolean).join(" · ");
    badge.setAttribute("aria-label", badge.title);
  }

  const version = () => details.querySelector("[data-update-version]").textContent;
  const install = document.getElementById("update-install");
  const prompt = document.getElementById("update-install-prompt");
  const unsaved = document.getElementById("update-install-error");
  let pollTimer, pollId = 0, submitting = false;
  let expiresAt = 0;
  let downloadJob = null, confirmation = null;

  function syncDownloadPanel() {
    const state = document.getElementById("update-download-state");
    if (!state) return;
    // A manual check already shows the retry action in the settings result.
    // Otherwise keep the shortcut to the dialog beside the backup message.
    const message = !manualPending && !manualResult()?.update_available && download.dataset.state === "ready" && download.hidden
      ? backupFor(version())?.message : "";
    state.hidden = download.hidden && !message;
    state.querySelector("span").textContent = message || download.textContent;
  }

  // The download can be ready while a local backup is pending or has failed.
  // Keep the job and its expiry intact so retrying the backup needs no new download.
  function renderPackage() {
    const state = download.dataset.state;
    const current = backupFor(version());
    const blocked = manualPending || submitting || !!backup?.pending || (!!current && !current.ok);
    const ready = state === "ready";
    if (ready && blocked) resetConfirmation();
    download.hidden = state === "off" || (ready && blocked);
    download.textContent = download.hidden ? "" : download.dataset[state];
    install.hidden = !ready || blocked;
    install.disabled = blocked;
    syncDownloadPanel();
    labelBadge();
  }

  function resetConfirmation() {
    confirmation = null;
    prompt.hidden = unsaved.hidden = true;
    document.getElementById("update-actions").hidden = false;
  }

  function showDownload(state = "off", job = null, remaining = 180, validMs) {
    clearTimeout(pollTimer);
    const id = ++pollId;
    if (validMs === 0 && ["ready", "queued", "unavailable"].includes(state)) state = "expired";
    const active = state === "downloading" || state === "installing";
    if (active && !remaining) state = "unknown";
    if (state === "ready" && (typeof job !== "string" || !job)) state = "unknown";
    const ready = state === "ready";
    const restart = state === "queued";
    expiresAt = (ready || restart) && validMs > 0 ? Date.now() + validMs : 0;
    const urgent = badge.dataset.severity === "critical" && !restart;
    if (!ready || confirmation?.version !== version() || confirmation.job !== job) resetConfirmation();
    downloadJob = job;
    download.dataset.state = state;
    document.getElementById("update-refresh").hidden = state !== "unknown";
    details.querySelector("#update-normal").hidden = state !== "off" || !details.querySelector("[data-update-message]").hidden;
    details.querySelector("#update-recommendation").hidden = !urgent;
    closeDetails.textContent = urgent ? closeDetails.dataset.continue : closeDetails.dataset.close;
    const link = details.querySelector("a");
    const secondary = ready || active || restart || state === "unknown";
    link.classList.toggle("update-release-link", secondary);
    link.textContent = secondary ? link.dataset.open : link.dataset.download;
    const title = state === "folder_changed" ? download.dataset.cancelledTitle :
      state === "install_failed" ? download.dataset.failureTitle :
      restart ? download.dataset.restart : download.dataset.available;
    for (const element of [badge, details]) {
      element.querySelector("[data-update-title]").textContent = title;
    }
    refreshDownloads();
    if (active && remaining && (!submitting || state === "downloading")) {
      pollTimer = setTimeout(() => refreshDownload(id, remaining - 1), 2000);
    } else if (expiresAt) {
      pollTimer = setTimeout(() => {
        showDownload("expired");
        refreshDownload(pollId);
      }, validMs);
    }
  }

  // Timers can be suspended while the desktop sleeps or the page is hidden.
  function recheckPackage(event) {
    if (saving || submitting || document.hidden) return;
    // The switches may have changed elsewhere even without a ready package.
    const refreshOnFocus = event?.type === "focus" &&
      (downloadEnabled || document.getElementById("auto-update-downloads"));
    if (!expiresAt && !refreshOnFocus) return;
    if (expiresAt && Date.now() >= expiresAt) showDownload("expired");
    refreshDownload(++pollId);
  }

  // Local status only. A check or preference change in another window can
  // change the notice, the approved job, or both, even for the same version.
  async function refreshDownload(id, remaining) {
    if (!pageActive || navigating()) return;
    const revision = preferenceChanges;
    try {
      const response = await fetch("/updates/download-status", {
        mode: "same-origin", cache: "no-store", signal: AbortSignal.timeout(8000),
      });
      if (!response.ok) throw new Error();
      const data = await response.json();
      if (id !== pollId) return;
      if (!saving && revision === preferenceChanges && data.consent_revision &&
          data.consent_revision !== consentRevision && typeof data.enabled === "boolean") {
        automatic = data.enabled;
        downloadEnabled = automatic && data.download !== "off";
        consentRevision = data.consent_revision;
        ++preferenceChanges;
        syncPreference();
      }
      if (data.download === "off") return showDownload("off");
      // Some responses only describe an existing job. Only a full notice
      // may replace the displayed release or retire a previous warning.
      if (validVersion(data.latest) && typeof data.update_available === "boolean") {
        if (lastResult && (data.latest !== lastResult.latest || data.severity !== lastResult.severity ||
            data.message !== lastResult.message)) {
          lastResult = data;
          syncManualResult();
        }
        if (!data.update_available) return clearNotice();
        renderNotice(data);
      }
      if (data.latest !== version() || !data.download) throw new Error();
      showDownload(downloadEnabled ? data.download : "off", data.job, remaining, data.download_valid_ms);
    } catch {
      if (id === pollId && !badge.hidden) showDownload("unknown");
    }
  }

  function canInstall() {
    if (saving || submitting || install.disabled || !downloadEnabled || download.dataset.state !== "ready" || !validVersion(version())) return false;
    if (expiresAt && Date.now() >= expiresAt) {
      recheckPackage();
      return false;
    }
    const folder = document.getElementById("data-dir-input");
    // Fail closed on the form if its draft checker hasn't finished loading.
    if ((folder && folder.value !== folder.defaultValue) ||
        (document.getElementById("invoice-form") && window.hasPendingInvoiceChanges?.() !== false)) {
      resetConfirmation();
      unsaved.hidden = false;
      closeDetails.focus();
      return false;
    }
    return true;
  }

  if (download) {
    window.addEventListener("focus", recheckPackage);
    window.addEventListener("pageshow", recheckPackage);
    document.addEventListener("visibilitychange", recheckPackage);
    badge.addEventListener("click", recheckPackage);
    document.getElementById("update-refresh").addEventListener("click", () => refreshDownload(++pollId));
    details.addEventListener("close", resetConfirmation);
    install.addEventListener("click", () => {
      if (!canInstall()) return;
      confirmation = { version: version(), job: downloadJob };
      document.getElementById("update-actions").hidden = true;
      prompt.hidden = false;
      document.getElementById("update-install-cancel").focus();
    });
    document.getElementById("update-install-cancel").addEventListener("click", () => {
      resetConfirmation();
      install.focus();
    });
    document.getElementById("update-install-confirm").addEventListener("click", async () => {
      if (confirmation?.version !== version() || confirmation.job !== downloadJob || !canInstall()) return;
      const requested = confirmation;
      const requestedScope = scope();
      submitting = true;
      // The old manual backup cannot attest to the result of this request if its reply is lost.
      backup = null;
      refreshDownloads();
      showDownload("installing", requested.job);
      closeDetails.focus();
      let state = "unknown";
      try {
        const response = await fetch("/updates/install", {
          method: "POST", headers: { ...scopedPost().headers, "Content-Type": "application/json" },
          body: JSON.stringify(requested),
        });
        const result = await response.json();
        if (response.ok) state = result.download;
        else if (result.error === "scope" || result.error === "backup") {
          if (requestedScope === scope()) {
            backup = {scope: requestedScope, version: requested.version, message: result.message};
          }
        } else if (response.status !== 409) state = "install_failed";
      } catch {
        // A lost response doesn't establish that installation failed. Only
        // refresh the local status; never retry the install request.
      } finally {
        submitting = false;
        refreshDownloads();
        if (requested.version === version() && requested.job === downloadJob && download.dataset.state === "installing") {
          showDownload(state, requested.job);
          // A second window might already have queued this job. Never POST twice.
          if (state === "unknown") refreshDownload(pollId);
        }
      }
    });
  }

  function clearNotice() {
    badge.hidden = true;
    if (download) showDownload("off");
    setDownloadLinks(details, null);
    if (details.open) details.close();
  }

  // The settings pane may be replaced during a request. Render from the
  // current check state, including a newer automatic result, into the live pane.
  function manualResult() {
    return manualCheck && !manualPending && lastConfirmed >= manualCheck && lastResult;
  }

  function syncManualResult() {
    const result = document.getElementById("update-result");
    if (!result) return;
    document.getElementById("check-updates-btn").disabled = manualPending || !!backup?.pending || submitting;
    if (!manualCheck) return;
    result.hidden = false;
    const notice = result.querySelector("[data-available]");
    const text = result.querySelector("[data-status]");
    const current = manualResult();
    notice.hidden = !current?.update_available;
    if (!notice.hidden) {
      text.textContent = current.cancelled ? result.dataset.cancelled : "";
      fillNotice(notice, current);
    } else {
      setDownloadLinks(notice, null);
      text.textContent = manualPending ? result.dataset.checking :
        !current ? manualError || result.dataset.offline : current.cancelled ? result.dataset.cancelled : result.dataset.uptodate;
    }
  }

  function checkOrder(data) {
    const check = data.check_order;
    if (data.update_session !== session || !Number.isSafeInteger(check) || check < 1) throw new Error();
    return check;
  }

  function acceptResult(data, check, prompt, local = false) {
    const pending = installPending();
    const revoked = data.download === "unavailable" || data.download === "off";
    const cancelled = pending && (revoked || (validVersion(data.latest) && data.latest !== version()) ||
      (data.job && data.job !== downloadJob));
    if (download && data.error && revoked && check > lastSuccess && check > (revocation?.check ?? 0)) {
      revocation = { check, state: data.download };
      if (!badge.hidden) showDownload(downloadEnabled ? data.download : "off");
    }
    // A failed snapshot locks the download, but the release check succeeded.
    if ((data.error && data.error !== "backup") || !validVersion(data.latest)) return;
    // Re-reading an old release cannot prove that a manual check succeeded.
    if (!local) lastConfirmed = Math.max(lastConfirmed, check);
    if (check <= lastSuccess) return;
    lastSuccess = check;
    lastResult = { ...data, cancelled };
    if (!data.update_available) return clearNotice();
    // A snapshot taken before confirmation can still report "ready". Do
    // not offer a second install, but always show superseding releases.
    if (pending && !cancelled && data.download === "ready") {
      showNotice({ ...data, download: download.dataset.state }, check, prompt);
      if (!submitting) refreshDownload(++pollId);
    } else showNotice(data, check, prompt);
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
    if (manual && (manualPending || backup?.pending || submitting)) return;
    let path = "/check-updates";
    const requestedScope = scope();
    if (manual) {
      // Navigation may interrupt delivery after the server received the result.
      // Only remember that a manual check was requested, never its contents.
      remember("update-manual");
      manualCheck = lastSuccess + 1;
      manualPending = true;
      manualError = "";
      refreshDownloads();
    } else {
      const cached = mode === "restore" || mode === "manual-cache" ||
        (mode === "startup" && remembered("update-startup"));
      path = cached ? "/updates/startup?cached=1" : "/updates/startup";
    }
    try {
      const response = await fetch(path, manual ? scopedPost() : {method: "POST"});
      const data = await response.json();
      if (manual && requestedScope === scope()) {
        if (response.ok && data.error === "backup") {
          backup = {scope: requestedScope, version: data.latest, message: data.backup_error || config.dataset.backupFailed};
        } else if (data.message && (data.error || !response.ok)) {
          manualError = data.message;
          // A failed version check cannot resolve an earlier backup failure.
          if (backup?.ok) backup = null;
        } else if (response.ok && data.backup && !data.error) {
          backup = {scope: requestedScope, version: data.latest, ok: true, message: data.backup};
        }
      }
      if (!response.ok) throw new Error();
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
      if (manual) {
        manualPending = false;
        refreshDownloads();
      } else syncManualResult();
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
    const downloads = document.getElementById("auto-update-downloads");
    if (downloads) {
      downloads.indeterminate = preferenceUnknown;
      downloads.checked = box.checked && (saving?.download ?? downloadEnabled);
      downloads.disabled = !!saving || preferenceUnknown || !box.checked;
      syncDownloadPanel();
    }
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
      if ((state.enabled !== null && typeof state.enabled !== "boolean") ||
          (download && typeof state.download !== "boolean") || !state.consent_revision) throw new Error();
      automatic = state.enabled;
      downloadEnabled = !!(download && automatic && state.download);
      consentRevision = state.consent_revision;
      saveFailed = automatic !== choice.enabled || ("download" in choice && downloadEnabled !== choice.download);
    } catch {
      if (saving !== choice) return;
      automatic = null;
      downloadEnabled = false;
      preferenceUnknown = saveFailed = true;
    }
    if (download) {
      // Drop stale install actions before asking only for the local package status.
      showDownload("off");
      if (downloadEnabled) refreshDownload(pollId);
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
      if (download && downloadEnabled && !badge.hidden) {
        // Retire stale confirmation and restart actions before reading the new selection.
        showDownload("unknown");
        refreshDownload(pollId);
      }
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
            const enabled = !!(automatic && document.getElementById("auto-update-downloads")?.defaultChecked);
            if (download && enabled !== downloadEnabled) {
              downloadEnabled = enabled;
              if (enabled) checkUpdates(null, "restore");
              else showDownload("off");
            } else if (enabled) recheckPackage();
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
  function savePreference(enabled, changeDownloads = false) {
    if (!saving) preferenceWrite = persistPreference(enabled, changeDownloads);
  }

  async function persistPreference(enabled, changeDownloads) {
    const initial = !!consent?.open;
    const choice = initial ? { enabled, initial } : { enabled };
    const downloads = document.getElementById("auto-update-downloads");
    if (downloads) choice.download = enabled && downloads.checked;
    if (changeDownloads) choice.downloads_only = true;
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
        keepalive: !enabled || (changeDownloads && !choice.download),
        headers: { "Content-Type": "application/json", "X-Update-Consent": consentRevision },
        body: JSON.stringify(choice),
      });
      if (!response.ok) throw new Error();
      const data = await response.json();
      if (data.enabled !== enabled || (downloads && data.download !== choice.download)) throw new Error();
      if (saving !== choice) return;
      automatic = enabled;
      consentRevision = response.headers.get("X-Update-Consent") || consentRevision;
      pendingOptIn = false;
      ++preferenceChanges;
      downloadEnabled = enabled && data.download === true;
      if (!downloadEnabled && download) showDownload("off");
      if (initial && consent.open) consent.close();
      if (enabled && (!changeDownloads || downloadEnabled)) checkUpdates(null, "enabled");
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
      } else if (saveFailed && (pendingOptIn || document.getElementById("settings-pane")?.hidden)) {
        window.EditorNotifications?.error(!enabled ? config.dataset.optoutError :
          document.getElementById("update-preference-error")?.dataset.failed);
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
    if (event.target.id === "auto-update-downloads" && !preferenceUnknown) savePreference(automatic, true);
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
    if (event.target.closest("#update-download-details")) badge.click();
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
