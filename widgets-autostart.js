/* Smart Widgets hub: the QR card opens the camera as soon as it is on screen,
   so the tile is one tap from a live scanner instead of two. The page's own
   start button and its permission messages do the rest.
   Also keeps the page's two cameras from running at the same time. */
(function () {
  'use strict';

  function ready(fn) {
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', fn);
    else fn();
  }

  ready(function () {
    var card = document.getElementById('w-qr');
    var startBtn = document.getElementById('qrStart');
    if (!card || !startBtn) return;

    function stopQr() {
      var s = document.getElementById('qrStop');
      if (s && !s.disabled) s.click();
    }

    function stopDoc() {
      var d = document.getElementById('dsCamera');
      if (d && /stop/i.test(d.textContent)) d.click();
    }

    /* One camera at a time: opening one closes the other. */
    startBtn.addEventListener('click', stopDoc);
    var docBtn = document.getElementById('dsCamera');
    if (docBtn) docBtn.addEventListener('click', stopQr);

    if (!('IntersectionObserver' in window)) return;

    var done = false;
    var io = new IntersectionObserver(function (entries) {
      for (var i = 0; i < entries.length; i++) {
        var en = entries[i];
        if (!done && en.isIntersecting && en.intersectionRatio >= 0.5) {
          done = true;
          io.disconnect();
          if (!startBtn.disabled) startBtn.click();
        }
      }
    }, { threshold: [0.5] });
    io.observe(card);
  });
})();
