(function () {
  const error = document.getElementById("reveal-error");
  document.querySelectorAll(".reveal-btn").forEach((button) => {
    button.addEventListener("click", async () => {
      if (button.disabled) return;
      button.disabled = true;
      error.hidden = true;
      try {
        const response = await fetch(button.dataset.url, { method: "POST" });
        if (!response.ok || !(await response.json()).ok) throw new Error("Reveal failed");
      } catch (_) {
        error.hidden = false;
      } finally {
        button.disabled = false;
      }
    });
  });
})();
