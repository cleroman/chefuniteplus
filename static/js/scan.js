// Pointage par caméra. Deux modes, choisis automatiquement :
//  1) navigateur avec BarcodeDetector (Chrome Android, Edge) : lecture locale ;
//  2) tous les autres (Firefox, Safari, Chrome Windows) : une image est envoyée au serveur, qui lit le QR (OpenCV).
// Le scan est continu : on pointe plusieurs apprenants sans recharger la page.
(function () {
  var box = document.getElementById('scan-box');
  if (!box) return;
  var url = box.getAttribute('data-url');
  var video = document.getElementById('cam-video'), frame = document.getElementById('scan-frame');
  var start = document.getElementById('cam-start'), stop = document.getElementById('cam-stop');
  var photo = document.getElementById('scan-photo'), result = document.getElementById('scan-result');
  var list = document.getElementById('present-list'), count = document.getElementById('scan-count');
  var form = document.getElementById('scan-form'), input = document.getElementById('token');
  var csrf = form.querySelector('input[name=csrfmiddlewaretoken]').value;
  var stream = null, timer = null, busy = false, last = '', lastAt = 0;
  var detector = ('BarcodeDetector' in window) ? new BarcodeDetector({ formats: ['qr_code'] }) : null;

  // Lecteur USB : le code arrive dans le champ puis « Entrée » valide (comportement natif du formulaire).
  function show(level, text) {
    result.hidden = false; result.className = 'scan-result ' + level; result.textContent = text;
  }
  function beep(ok) {
    try {
      var c = new (window.AudioContext || window.webkitAudioContext)(), o = c.createOscillator(), g = c.createGain();
      o.frequency.value = ok ? 880 : 220; g.gain.value = 0.05; o.connect(g); g.connect(c.destination);
      o.start(); setTimeout(function () { o.stop(); c.close(); }, ok ? 120 : 300);
    } catch (e) {}
    if (navigator.vibrate) navigator.vibrate(ok ? 60 : [80, 60, 80]);
  }
  function addPresent(nom) {
    var empty = document.getElementById('present-empty'); if (empty) empty.remove();
    var tr = document.createElement('tr'), a = document.createElement('td'), b = document.createElement('td');
    a.textContent = nom; var d = new Date(); b.textContent = ('0' + d.getHours()).slice(-2) + ':' + ('0' + d.getMinutes()).slice(-2);
    tr.appendChild(a); tr.appendChild(b); list.insertBefore(tr, list.firstChild);
  }
  function handle(data) {
    if (!data.decoded) { if (data.level === 'error') show('error', data.message); return; }
    show(data.level, (data.nom ? data.nom + ' — ' : '') + data.message);
    beep(data.result === 'ok');
    if (data.result === 'ok') { addPresent(data.nom || 'Apprenant'); if (data.presents != null) count.textContent = data.presents; }
  }
  function send(blob) {
    var fd = new FormData(); fd.append('image', blob, 'frame.jpg');
    return fetch(url, { method: 'POST', body: fd, credentials: 'same-origin', headers: { 'X-CSRFToken': csrf } })
      .then(function (r) { return r.json(); }).then(handle)
      .catch(function () { show('error', 'Connexion perdue : réessayez.'); });
  }
  function submitToken(token) {   // mode local : on envoie le texte du QR via le formulaire AJAX-less
    input.value = token; form.submit();
  }
  function tick() {
    if (busy || !video.videoWidth) return; busy = true;
    if (detector) {
      detector.detect(video).then(function (codes) {
        if (codes.length) { var v = codes[0].rawValue, now = Date.now(); if (v !== last || now - lastAt > 4000) { last = v; lastAt = now; submitToken(v); } }
      }).catch(function () {}).then(function () { busy = false; });
      return;
    }
    var w = Math.min(video.videoWidth, 720), h = Math.round(video.videoHeight * w / video.videoWidth);
    var cv = document.createElement('canvas'); cv.width = w; cv.height = h; cv.getContext('2d').drawImage(video, 0, 0, w, h);
    cv.toBlob(function (blob) {
      var now = Date.now();
      if (!blob || now - lastAt < 2500) { busy = false; return; }   // pause après chaque lecture pour éviter les doublons
      send(blob).then(function () { lastAt = Date.now(); busy = false; });
    }, 'image/jpeg', 0.8);
  }
  function halt() {
    if (timer) clearInterval(timer); timer = null;
    if (stream) stream.getTracks().forEach(function (t) { t.stop(); }); stream = null;
    video.hidden = true; frame.hidden = true; stop.hidden = true; start.hidden = false;
  }
  start.addEventListener('click', function () {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      show('error', 'Caméra indisponible ici. Utilisez « Photographier un badge » ou la saisie manuelle.'); return;
    }
    navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' }, audio: false }).then(function (s) {
      stream = s; video.srcObject = s; video.hidden = false; frame.hidden = false; start.hidden = true; stop.hidden = false;
      video.play(); timer = setInterval(tick, detector ? 400 : 800);
    }).catch(function () { show('error', 'Accès à la caméra refusé. Autorisez-la dans le navigateur, ou utilisez « Photographier un badge ».'); });
  });
  stop.addEventListener('click', halt);
  photo.addEventListener('change', function () {
    if (photo.files && photo.files[0]) { show('info', 'Lecture du badge…'); send(photo.files[0]).then(function () { photo.value = ''; }); }
  });
})();
