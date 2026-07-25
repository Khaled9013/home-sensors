// app.js — tiny shared helpers, no dependencies.

(function () {
  // Auto-dismiss flash alerts after a few seconds.
  document.querySelectorAll(".alert").forEach(function (el) {
    setTimeout(function () {
      el.style.transition = "opacity .4s";
      el.style.opacity = "0";
      setTimeout(function () { el.remove(); }, 400);
    }, 4000);
  });

  // Confirm guard: any element with data-confirm="..." asks before submitting.
  document.querySelectorAll("[data-confirm]").forEach(function (el) {
    el.addEventListener("submit", function (e) {
      if (!window.confirm(el.getAttribute("data-confirm"))) {
        e.preventDefault();
      }
    });
    el.addEventListener("click", function (e) {
      if (el.tagName === "BUTTON" || el.tagName === "A") {
        if (!window.confirm(el.getAttribute("data-confirm"))) {
          e.preventDefault();
        }
      }
    });
  });
})();
