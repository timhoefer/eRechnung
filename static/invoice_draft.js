// One local handoff for a language switch, a master-data reload or the
// cancellation of a pending export. Never apply it to an unrelated invoice.
window.InvoiceDraft = (() => {
  function clear(key) {
    sessionStorage.removeItem(key);
    sessionStorage.removeItem(key + ":settings");
    sessionStorage.removeItem(key + ":target");
  }

  function save(key, fields) {
    clear(key);
    // A fragment survives a redirect without sending anything to the server.
    const target = "#draft-" + window.crypto.randomUUID();
    sessionStorage.setItem(key + ":target", target);
    if (fields) sessionStorage.setItem(key, JSON.stringify(fields));
    return target;
  }

  function take(key) {
    const target = sessionStorage.getItem(key + ":target");
    if (target && window.location.hash !== target) {
      clear(key);
      return null;
    }
    if (target) {
      sessionStorage.removeItem(key + ":target");
      window.history.replaceState(window.history.state, "", window.location.pathname + window.location.search);
    }
    // Older drafts carry no marker. Keep their existing recovery path.
    const raw = sessionStorage.getItem(key);
    if (raw !== null) sessionStorage.removeItem(key);
    return raw;
  }

  return {save, take, clear};
})();
