/* One controller owns the editor's preview frame. Navigation and form
   submission are handled by the editor and can suspend rendering. */
window.InvoicePreview = {
  create({isArchiveOpen, isPaused, announce}) {
    const frame = document.getElementById("preview-frame");
    const head = document.getElementById("preview-label");
    const hint = document.getElementById("preview-pages-hint");
    const bankNotice = document.getElementById("preview-bank-notice");
    const chooseBank = bankNotice?.querySelector("button");
    chooseBank?.addEventListener("click", () => {
      const field = document.querySelector("#bank-select-wrap .unitsel-btn");
      field?.focus();
      field?.scrollIntoView({block: "center"});
    });
    let timer;
    let request = null;
    let displayed = null;
    let current = false;
    let resumeOnInteraction = false;
    let pdfPages = null;
    // Null while the draft is still visible (including just after opening
    // Settings). An archive entry without a URL represents the placeholder.
    let archiveEntry = null;
    const layout = window.PreviewLayout.attach(frame, checkPages);
    const drawer = window.PreviewDrawer.create({
      archiveEntry: () => archiveEntry,
      onPages(result) {
        pdfPages = result;
        checkPages();
      },
    });

    function setHead(label) {
      if (head && label) head.textContent = label;
    }

    function setHint(message) {
      if (!hint) return;
      hint.textContent = message ? " " + message : "";
      hint.hidden = !message;
    }

    // HTML overflow is a suggestion. The exact count for a matching PDF
    // revision takes precedence, whichever response finishes first.
    function checkPages() {
      if (!frame || isArchiveOpen() || frame.dataset.previewType || !current) {
        setHint("");
        return;
      }
      if (pdfPages && pdfPages.revision === displayed?.revision) {
        const pages = pdfPages.pages;
        setHint(pages > 1 ? window.MSG_PREVIEW_MULTIPAGE.replace("{pages}", pages) : "");
        return;
      }
      const doc = frame.contentDocument;
      if (doc?.body) setHint(window.PreviewLayout.overflows(doc) ? window.MSG_PREVIEW_OVERFLOW : "");
    }

    function cancel() {
      if (timer !== undefined) clearTimeout(timer);
      timer = undefined;
      request?.abort();
      request = null;
    }

    function invalidate() {
      cancel();
      displayed = null;
      current = false;
      setHint("");
    }

    function formData(form) {
      const data = new URLSearchParams(new FormData(form));
      data.append("_full", "mini");
      return data;
    }

    function reuse(key) {
      if (key !== displayed?.key) return false;
      current = true;
      setHead(window.MSG_LIVE_PREVIEW);
      checkPages();
      return true;
    }

    // Issuer details can change outside the invoice form. Force a new
    // rendering in that case, even if the form data is identical.
    async function update(force) {
      if (isArchiveOpen() || isPaused()) return;
      resumeOnInteraction = false;
      const form = document.getElementById("invoice-form");
      if (!form || !frame || !window.PREVIEW_URL) return;
      const data = formData(form);
      // Cancel B even if we can reuse the displayed A for a quick A → B → A edit.
      cancel();
      const key = data.toString();
      if (!force && reuse(key)) return;
      if (force) displayed = null;
      current = false;
      const ctrl = new AbortController();
      request = ctrl;
      try {
        const response = await fetch(window.PREVIEW_URL, {method: "POST", body: data, signal: ctrl.signal});
        if (!response.ok) throw response;
        const html = await response.text();
        if (ctrl.signal.aborted || isArchiveOpen()) return;
        displayed = {key, revision: response.headers?.get("X-Preview-Revision")};
        current = true;
        setHead(window.MSG_LIVE_PREVIEW);
        if (bankNotice) bankNotice.hidden = response.headers?.get("X-Preview-Bank-Pending") !== "1";
        frame.srcdoc = html;
      } catch {
        if (ctrl.signal.aborted || isArchiveOpen()) return;
        current = false;
        setHint("");
        const message = frame.srcdoc ? window.MSG_PREVIEW_STALE : window.MSG_NO_PREVIEW;
        setHead(message);
        announce(message);
      } finally {
        if (request === ctrl) request = null;
      }
    }

    function schedule(force) {
      cancel(); // invalidate immediately, also during the debounce
      current = false;
      setHint("");
      if (force) displayed = null;
      if (!frame || isArchiveOpen() || isPaused()) return;
      timer = setTimeout(() => update(force), 250);
    }

    function handOff() {
      if (isArchiveOpen()) return;
      // Blurring a field on submit may have queued the already displayed draft.
      // Saving a design during autosave can change the key without input.
      const form = document.getElementById("invoice-form");
      if (form && displayed && reuse(formData(form).toString())) return;
      current = false;
      setHint("");
      resumeOnInteraction = true;
      if (head?.textContent === window.MSG_LIVE_PREVIEW) setHead(window.MSG_PREVIEW_PAUSED);
    }

    // Navigation can be silently cancelled. Resume only the preview on the
    // next interaction, never the submitted POST.
    for (const type of ["pointerdown", "keydown", "focus"]) {
      window.addEventListener(type, () => {
        if (resumeOnInteraction) update(true);
      });
    }

    function enterArchive() {
      // Settings initially leaves the draft visible, but hides its form.
      if (chooseBank) chooseBank.hidden = true;
      invalidate();
      drawer.close();
    }

    function showPlaceholder(label) {
      if (bankNotice) bankNotice.hidden = true;
      if (!frame) return;
      delete frame.dataset.previewType;
      const msg = (window.MSG_NO_PREVIEW || "Keine Vorschau vorhanden").replace(/[<>&]/g, "");
      frame.removeAttribute("src");
      frame.srcdoc =
        '<!doctype html><meta charset="utf-8">' +
        '<body style="margin:0;height:100vh;display:flex;align-items:center;' +
        'justify-content:center;font:14px -apple-system,BlinkMacSystemFont,sans-serif;' +
        'color:#9aa0a6;background:#fff">' + msg + "</body>";
      layout.resize();
      setHead(label);
    }

    // Hover and keyboard focus use the same original document. The browser
    // replaces the previous iframe navigation when the selection changes.
    function showRow(row) {
      const {previewUrl, viewUrl, previewType = "pdf"} = row.dataset;
      const key = previewUrl || viewUrl;
      if (!frame || !key || key === archiveEntry?.key) return;
      archiveEntry = {key, url: previewUrl};
      if (bankNotice) bankNotice.hidden = true;
      const label = row.querySelector(".arch-id")?.textContent.trim();
      if (!previewUrl) return showPlaceholder(label);
      frame.dataset.previewType = previewType;
      frame.removeAttribute("srcdoc");
      frame.src = previewUrl + (previewType === "pdf" ? "#toolbar=0&navpanes=0&view=FitH" : "");
      layout.resize();
      checkPages();
      setHead(label);
    }

    function clearArchive(row) {
      // A late deletion must not clear a newly focused invoice.
      if (row && (row.dataset.previewUrl || row.dataset.viewUrl) !== archiveEntry?.key) return;
      drawer.close();
      archiveEntry = {key: null, url: null};
      showPlaceholder(window.MSG_LIVE_PREVIEW);
    }

    function restoreLive() {
      drawer.close();
      archiveEntry = null;
      if (bankNotice) bankNotice.hidden = true;
      if (chooseBank) chooseBank.hidden = false;
      if (frame) {
        frame.removeAttribute("src");
        delete frame.dataset.previewType;
        frame.srcdoc = "";
      }
      setHead(window.MSG_LIVE_PREVIEW);
      layout.resize();
      schedule(true);
    }

    return {update, schedule, cancel, invalidate, handOff, enterArchive, showRow, clearArchive, restoreLive};
  },
};
