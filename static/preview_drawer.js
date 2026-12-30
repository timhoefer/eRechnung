/* The enlarged preview renders the actual PDF only when opened. Archive
   entries already have their own original document and never need a POST. */
window.PreviewDrawer = {
  create({archiveEntry, onPages}) {
    const drawer = document.getElementById("preview-drawer");
    const frame = document.getElementById("drawer-frame");
    const expandButton = document.getElementById("preview-expand");
    const closeButton = document.getElementById("drawer-close");
    let request = null;
    let objectUrl = null;

    function reset() {
      request?.abort();
      request = null;
      frame?.removeAttribute("src");
      if (objectUrl) URL.revokeObjectURL(objectUrl);
      objectUrl = null;
    }

    function showMessage(message) {
      frame.srcdoc =
        "<!doctype html><meta charset='utf-8'><body style='font:14px sans-serif;padding:40px;color:#888'>" +
        (message || "") + "</body>";
    }

    function showDocument(url) {
      frame.removeAttribute("srcdoc");
      frame.src = url;
    }

    async function renderPdf(form) {
      const ctrl = new AbortController();
      request = ctrl;
      try {
        const response = await fetch(window.PREVIEW_PDF_URL, {
          method: "POST",
          body: new URLSearchParams(new FormData(form)),
          signal: ctrl.signal,
        });
        if (!response.ok) throw response;
        const blob = await response.blob();
        // A buffered response may finish even after closing and reopening.
        if (ctrl.signal.aborted || !drawer.open) return;
        objectUrl = URL.createObjectURL(blob);
        showDocument(objectUrl);
        const revision = response.headers.get("X-Preview-Revision");
        const pages = Number(response.headers.get("X-Preview-Pages"));
        if (revision && Number.isSafeInteger(pages) && pages > 0) onPages({revision, pages});
      } catch (error) {
        if (ctrl.signal.aborted || !drawer.open || error?.name === "AbortError") return;
        showMessage(window.MSG_NO_PREVIEW);
      } finally {
        if (request === ctrl) request = null;
      }
    }

    function open() {
      if (!drawer || !frame) return;
      reset();
      if (!drawer.open) drawer.showModal();
      closeButton?.focus({preventScroll: true});
      document.body.classList.add("drawer-open");
      const entry = archiveEntry();
      if (entry) {
        if (entry.url) showDocument(entry.url);
        else showMessage(window.MSG_NO_PREVIEW);
        return;
      }
      showMessage(window.MSG_PREVIEW_LOADING);
      const form = document.getElementById("invoice-form");
      if (form && window.PREVIEW_PDF_URL) renderPdf(form);
    }

    function close() {
      if (!drawer?.open) return;
      drawer.close();
      document.body.classList.remove("drawer-open");
      reset();
      expandButton?.focus({preventScroll: true});
      if (document.activeElement !== expandButton) {
        document.getElementById("settings-toggle")?.focus({preventScroll: true});
      }
    }

    expandButton?.addEventListener("click", open);
    closeButton?.addEventListener("click", close);
    drawer?.addEventListener("click", event => {
      if (event.target === drawer) close();
    });
    drawer?.addEventListener("cancel", event => {
      event.preventDefault();
      close();
    });

    return {close};
  },
};
