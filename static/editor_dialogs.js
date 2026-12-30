// Confirm a local editor action. Network-backed changes use ChangeConfirmation.
window.EditorDialogs = (() => {
  const pending = new WeakSet();

  function confirm(id, action) {
    const dialog = document.getElementById(id);
    // close() queues a close event. Don't reuse its result for a second request.
    if (!dialog || dialog.open || pending.has(dialog)) return Promise.resolve(false);
    return new Promise((resolve, reject) => {
      dialog.returnValue = "cancel";
      function finish() {
        pending.delete(dialog);
        resolve(dialog.returnValue === action);
      }
      pending.add(dialog);
      dialog.addEventListener("close", finish, {once: true});
      try {
        dialog.showModal();
      } catch (error) {
        dialog.removeEventListener("close", finish);
        pending.delete(dialog);
        reject(error);
      }
    });
  }

  return {confirm};
})();
