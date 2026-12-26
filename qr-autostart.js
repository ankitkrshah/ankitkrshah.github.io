/* QR Studio: open the camera on arrival.
   One tap from the tool grid lands on a live scanner instead of a second tap.
   Falls back to the tap button when the browser wants a gesture, when permission
   is blocked, or when no camera is available. */
(function () {
  'use strict';

  function start() {
    var placeholder = document.getElementById('cam-placeholder');
    if (!placeholder || typeof window.startCamera !== 'function') return;

    var label = placeholder.querySelector('.cam-cta-label');
    var hint = placeholder.querySelector('.cam-cta-hint');
    var controls = document.getElementById('cam-controls');
    var attempted = false;

    function setFallback(kind) {
      if (label && hint) {
        if (kind === 'denied') {
          label.textContent = 'Camera is blocked for this site';
          hint.innerHTML = 'Allow the camera in your browser settings, then tap here. Or scan from a picture below.';
        } else if (kind === 'none') {
          label.textContent = 'No camera found';
          hint.innerHTML = 'Scan from a picture below instead.';
        } else if (kind === 'gesture') {
          label.textContent = 'Tap to open the camera';
          hint.innerHTML = 'This browser needs one tap first. Or scan from a picture below.';
        } else {
          label.textContent = 'Tap to open the camera';
          hint.innerHTML = 'The camera did not start by itself. You can also scan from a picture below.';
        }
      }
      placeholder.style.display = 'flex';
      if (controls) controls.style.display = 'none';
    }

    function live() {
      var reader = document.getElementById('reader');
      return !!(reader && reader.querySelector('video'));
    }

    function activeTab() {
      var t = document.querySelector('.tab-panel.active');
      return !t || t.id === 'scan-tab';
    }

    function tryOpen() {
      if (attempted || document.hidden || !activeTab()) return;
      attempted = true;

      var proceed = function (state) {
        if (state === 'denied') { setFallback('denied'); return; }
        setTimeout(function () {
          if (!live() && placeholder.style.display !== 'none') {
            if (label && hint) {
              label.textContent = 'Waiting for the camera';
              hint.innerHTML = 'Allow the camera in the prompt, or scan from a picture below.';
            }
          }
        }, 9000);
        Promise.resolve()
          .then(function () { return window.startCamera(); })
          .catch(function () {})
          .then(function () {
            if (!live()) {
              var nav = navigator.mediaDevices && navigator.mediaDevices.enumerateDevices;
              if (!nav) { setFallback('none'); return; }
              setFallback(state === 'prompt' ? 'gesture' : 'error');
            }
          });
      };

      if (navigator.permissions && navigator.permissions.query) {
        navigator.permissions.query({ name: 'camera' })
          .then(function (st) { proceed(st.state); })
          .catch(function () { proceed('prompt'); });
      } else {
        proceed('prompt');
      }
    }

    var startBtn = document.getElementById('btn-start-cam');
    if (startBtn) startBtn.addEventListener('click', function () { attempted = true; });

    if (document.hidden) {
      document.addEventListener('visibilitychange', function once() {
        if (!document.hidden) {
          document.removeEventListener('visibilitychange', once);
          tryOpen();
        }
      });
    } else {
      setTimeout(tryOpen, 250);
    }
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();
