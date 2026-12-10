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

// Application : met en évidence l'onglet correspondant à la page courante.
(function () {
  var tabs = document.querySelectorAll(".tabbar a");
  if (!tabs.length) return;
  var best = null, len = -1, path = location.pathname;
  tabs.forEach(function (a) {
    var h = a.getAttribute("href");
    if ((path === h || (h.length > 1 && path.indexOf(h) === 0)) && h.length > len) { best = a; len = h.length; }
  });
  if (best) best.classList.add("on");
})();

// Application : l'onglet « Menu » ouvre/ferme le menu complet du rôle (avec Déconnexion).
(function () {
  var b = document.getElementById("tab-menu");
  if (!b) return;
  function set(open) { document.body.classList.toggle("menu-open", open); b.setAttribute("aria-expanded", open ? "true" : "false"); }
  b.addEventListener("click", function () { set(!document.body.classList.contains("menu-open")); });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") set(false); });
})();

// Application : l'en-tête affiche le titre de la page ; une flèche de retour apparaît hors des onglets principaux.
(function () {
  if (!document.body.classList.contains("appmode")) return;
  var brand = document.querySelector(".topbar .brand"), h1 = document.querySelector("h1");
  if (!brand) return;
  var tabs = Array.prototype.map.call(document.querySelectorAll(".tabbar a"), function (a) { return a.getAttribute("href"); });
  var root = tabs.indexOf(location.pathname) >= 0 || location.pathname === "/" || location.pathname === "/connexion/";
  if (h1 && !root) {
    var label = brand.querySelector("span") || brand;
    label.textContent = h1.textContent.trim().slice(0, 28);
    var back = document.createElement("button");
    back.type = "button"; back.className = "appback"; back.setAttribute("aria-label", "Retour"); back.textContent = "\u2039";
    back.addEventListener("click", function () { if (history.length > 1) history.back(); else location.href = "/"; });
    brand.parentNode.insertBefore(back, brand);
  }
})();
