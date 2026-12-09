// Comportements minimaux (aucun script en ligne : CSP « default-src 'self' »).
document.addEventListener("click", function (e) {
  var t = e.target.closest("[data-print]");
  if (t) { e.preventDefault(); window.print(); }
});

// Choix du canal d'invitation (e-mail / WhatsApp) : n'affiche que le champ utile.
document.addEventListener("change", function (e) {
  var r = e.target.closest("[data-channel]");
  if (!r) return;
  var form = r.closest("form");
  form.querySelectorAll("[data-channel-field]").forEach(function (box) {
    var on = box.getAttribute("data-channel-field").split(" ").indexOf(r.getAttribute("data-channel")) >= 0;
    box.hidden = !on;
    box.querySelectorAll("input").forEach(function (i) { i.required = on; if (!on) i.value = ""; });
  });
});

// Confirmation avant une action sensible : <button data-confirm="Message">
document.addEventListener("click", function (e) {
  var b = e.target.closest("[data-confirm]");
  if (b && !window.confirm(b.getAttribute("data-confirm"))) e.preventDefault();
});
