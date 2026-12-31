// Both the inline archive and the standalone page require an explicit PyPI check.
(() => {
  let dependencyCheck;
  let expires = 0;
  document.addEventListener("click", async event => {
    const button = event.target.closest("#check-deps-btn");
    if (!button || button.disabled) return;
    const slot = document.getElementById("deps-card");
    button.disabled = true;
    slot.textContent = button.dataset.checking;
    // Archive changes replace the panel, so share in-flight and recent checks.
    if (!dependencyCheck || Date.now() >= expires) {
      expires = Date.now() + 5 * 60 * 1000;
      dependencyCheck = fetch(button.dataset.url, {method: "POST"})
        .then(response => response.ok ? response.text() : Promise.reject(response))
        .catch(() => null);
    }
    const check = dependencyCheck;
    const html = await check;
    // A replaced panel can still own the only callback for a failed check.
    if (check === dependencyCheck && (!html || html.includes("data-dep-error"))) dependencyCheck = null;
    if (!slot.isConnected) return;
    button.disabled = false;
    if (html) {
      slot.innerHTML = html;
    } else {
      slot.textContent = button.dataset.failed;
    }
  });
})();
