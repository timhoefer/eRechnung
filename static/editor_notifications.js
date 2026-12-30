// Ordinary notices replace each other. Undo has its own action and lifetime.
window.EditorNotifications = (() => {
  let noticeTimer, undoTimer;

  function toast(id, className, role) {
    let el = document.getElementById(id);
    if (!el) {
      el = document.createElement("div");
      el.id = id;
      document.body.appendChild(el);
    }
    el.className = className;
    el.setAttribute("role", role);
    return el;
  }

  function notice(message, failed) {
    const el = toast("toast", failed ? "toast" : "toast toast-ok", failed ? "alert" : "status");
    el.textContent = message;
    el.hidden = false;
    clearTimeout(noticeTimer);
    noticeTimer = setTimeout(() => { el.hidden = true; }, 4000);
  }

  function error(message) { notice(message || window.MSG_ACTION_FAILED || "Fehler", true); }
  function success(message) { notice(message || "", false); }

  function undo(message, onUndo) {
    const el = toast("undo-toast", "toast toast-undo", "status");
    const span = document.createElement("span");
    span.textContent = message || "";
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "toast-undo-btn";
    btn.textContent = window.MSG_UNDO || "Rückgängig";
    el.replaceChildren(span, btn);
    el.hidden = false;
    const dismiss = () => {
      el.hidden = true;
      btn.onclick = null;
    };
    clearTimeout(undoTimer);
    undoTimer = setTimeout(dismiss, 6000);
    btn.onclick = () => {
      if (!el.contains(btn)) return;
      clearTimeout(undoTimer);
      dismiss();
      if (onUndo) onUndo();
    };
  }

  function announce(message) {
    const live = document.getElementById("a11y-live");
    if (live && message) live.textContent = message;
  }

  function showFlashes(messages) {
    messages.forEach(([category, message], i) => {
      setTimeout(() => (category === "err" ? error : success)(message), i * 4200);
    });
  }

  return {error, success, undo, announce, showFlashes};
})();
