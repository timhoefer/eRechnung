// The submitted profile is the source of truth. Restoring a draft only renders
// its state. Only a choice from the menu can replace an unknown profile.
window.EditorFormat = (() => {
  "use strict";

  function current() {
    return document.getElementById("profile")?.value ?? "en16931";
  }

  function apply() {
    const profile = current();
    const xr = profile === "xrechnung";
    const known = xr || profile === "en16931";
    const trigger = document.getElementById("format-trigger");
    const error = document.getElementById("format-error");
    if (!trigger || !error) return;

    error.hidden = known;
    const name = trigger.querySelector(".fmt-name");
    name.textContent = known ? (xr ? "XRechnung" : "ZUGFeRD") : error.dataset.prompt;
    if (known) {
      trigger.removeAttribute("aria-invalid");
      trigger.removeAttribute("aria-describedby");
    } else {
      trigger.setAttribute("aria-invalid", "true");
      trigger.setAttribute("aria-describedby", error.id);
    }

    // Seller contacts are required for export, but an incomplete seller
    // profile can still be saved. Only buyer fields use native validation.
    document.querySelectorAll("[data-xr-required], [data-xr-mark]").forEach(input => {
      if (input.hasAttribute("data-xr-required")) input.required = xr;
      const mark = input.closest("label")?.querySelector(".req-mark");
      if (mark) mark.hidden = !xr;
    });
    document.querySelectorAll(".lbl[data-xr]").forEach(label => {
      label.textContent = xr ? label.dataset.xr : label.dataset.zug;
    });

    const button = document.getElementById("generate-btn");
    const note = document.querySelector(".preview-note");
    const variant = xr ? "xr" : "zug";
    if (button) button.textContent = known ? button.dataset[variant] : button.dataset.check;
    if (note) note.textContent = known ? note.dataset[variant] : "";
  }

  function create(onChoose) {
    function choose(profile) {
      const field = document.getElementById("profile");
      if (!field) return;
      field.value = profile;
      apply();
      // Re-selecting the same format also retries a failed live preview.
      onChoose(profile);
    }
    return {current, apply, choose};
  }

  return {create};
})();
