(function () {
  const error = document.getElementById("reveal-error");
  const defaultMessage = error.textContent;
  document.querySelectorAll(".reveal-btn").forEach((button) => {
    button.addEventListener("click", async () => {
      if (button.disabled) return;
      button.disabled = true;
      error.hidden = true;
      error.textContent = defaultMessage;
      try {
        const response = await fetch(button.dataset.url, { method: "POST" });
        const data = await response.json();
        if (!response.ok || !data.ok) {
          if (data.message) error.textContent = data.message;
          throw new Error("Reveal failed");
        }
      } catch (_) {
        error.hidden = false;
      } finally {
        button.disabled = false;
      }
    });
  });
})();
