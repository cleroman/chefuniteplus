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
  window.addEventListener("pageshow", function () { set(false); });   // retour arrière : ne jamais restaurer un menu ouvert
  var side = document.getElementById("sidenav");
  if (side) side.addEventListener("click", function (e) { if (e.target.closest("a")) set(false); });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") set(false); });
})();

// Application : l'en-tête affiche le titre de la page ; une flèche de retour apparaît hors des onglets principaux.
(function () {
  if (!document.body.classList.contains("appmode")) return;
  var brand = document.querySelector(".topbar .brand"), h1 = document.querySelector("h1");
  if (!brand) return;
  var tabs = Array.prototype.map.call(document.querySelectorAll(".tabbar a"), function (a) { return a.getAttribute("href"); });
  var root = document.body.classList.contains("public") || tabs.indexOf(location.pathname) >= 0 || location.pathname === "/" || location.pathname === "/connexion/";
  if (h1 && !root) {
    var label = brand.querySelector("span") || brand;
    label.textContent = h1.textContent.trim().slice(0, 28);
    var back = document.createElement("button");
    back.type = "button"; back.className = "appback"; back.setAttribute("aria-label", "Retour"); back.textContent = "\u2039";
    back.addEventListener("click", function () { if (history.length > 1) history.back(); else location.href = "/"; });
    brand.parentNode.insertBefore(back, brand);
  }
})();

// Application : barre de chargement, bulles de message, tirer pour actualiser.
(function () {
  var body = document.body;
  if (!body.classList.contains("appmode")) return;
  var bar = document.createElement("div"); bar.className = "navbar"; bar.setAttribute("aria-hidden", "true");
  var ptr = document.createElement("div"); ptr.className = "ptr"; ptr.setAttribute("aria-hidden", "true"); ptr.textContent = "\u21BB";
  body.appendChild(bar); body.appendChild(ptr);
  function busy() { body.classList.add("loading"); }
  document.addEventListener("click", function (e) {
    var a = e.target.closest("a[href]");
    if (!a || e.defaultPrevented || a.target === "_blank" || a.hasAttribute("download") || a.hasAttribute("data-confirm")) return;
    var h = a.getAttribute("href");
    if (!h || h.charAt(0) === "#" || h.indexOf("javascript:") === 0 || /\.(pdf|csv|png|apk)(\?|$)/i.test(h) || (a.host && a.host !== location.host)) return;
    busy();
  });
  document.addEventListener("submit", function (e) { if (!e.defaultPrevented) busy(); });
  window.addEventListener("pageshow", function () { body.classList.remove("loading"); });

  // bulles : les succès et infos disparaissent seuls ; un toucher ferme toute bulle
  document.querySelectorAll(".toasts .msg").forEach(function (m) {
    m.addEventListener("click", function () { m.classList.add("gone"); });
    if (m.classList.contains("success") || m.classList.contains("info")) setTimeout(function () { m.classList.add("gone"); }, 4500);
  });

  // tirer vers le bas depuis le haut de la page pour recharger (pas sur le pointage caméra)
  if (location.pathname.indexOf("/pointage/") >= 0) return;
  var y0 = null, dy = 0;
  document.addEventListener("touchstart", function (e) {
    y0 = (window.scrollY <= 0 && !body.classList.contains("menu-open") && e.touches.length === 1) ? e.touches[0].clientY : null; dy = 0;
  }, { passive: true });
  document.addEventListener("touchmove", function (e) {
    if (y0 === null) return;
    dy = e.touches[0].clientY - y0;
    body.classList.toggle("ptr-pull", dy > 25);
    body.classList.toggle("ptr-ready", dy > 90);
  }, { passive: true });
  document.addEventListener("touchend", function () {
    var go = y0 !== null && dy > 90;
    y0 = null; body.classList.remove("ptr-pull", "ptr-ready");
    if (go) { busy(); location.reload(); }
  });
})();

// Application : l'avatar ouvre une feuille (notifications, profil, badge, déconnexion).
(function () {
  var b = document.getElementById("avatar-btn"), sheet = document.getElementById("profile-sheet"), scrim = document.getElementById("ps-scrim");
  if (!b || !sheet) return;
  function set(open) { sheet.hidden = !open; if (scrim) scrim.hidden = !open; b.setAttribute("aria-expanded", open ? "true" : "false"); }
  b.addEventListener("click", function () { set(sheet.hidden); });
  if (scrim) scrim.addEventListener("click", function () { set(false); });
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") set(false); });
  window.addEventListener("pageshow", function () { set(false); });
  sheet.addEventListener("click", function (e) { if (e.target.closest("a")) set(false); });
})();
