/* Saving a file from inside the CMA Ankit Android app.

   The app injects its own bridge (assets/bridge.js in the APK). That bridge
   saves a download by taking the blob URL the page has just made and reading
   the blob back out of the browser. On some phones that read fails, so a file
   that is perfectly fine ends with the page saying "Saved invoice.pdf" and the
   app saying "Could not read the file" a moment later.

   This script saves the same download with the bytes themselves, handed
   straight to the app's own file writer, so nothing is read back. Pages need
   no changes: it takes over the blob and data downloads they already make.
   Outside the app it does nothing at all, and if any step fails the page's
   original path runs exactly as before. */
(function () {
  'use strict';

  /* The app's writer, once the app has attached it. */
  function bridge() {
    var b = window.CMABridge;
    if (!b || typeof b.start !== 'function' || typeof b.chunk !== 'function' || typeof b.done !== 'function') return null;
    return b;
  }

  var CHUNK = 96 * 1024;                    /* the size the app's bridge uses */
  var MAX_BYTES = 24 * 1024 * 1024;
  var blobs = new Map();

  /* Base64 by hand, not String.fromCharCode.apply: passing a whole chunk as
     arguments blows the call stack on some WebView builds, and that failure
     looked exactly like the one this file is here to fix. */
  var B64 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';

  function toBase64(u8) {
    var out = '', i = 0, n = u8.length, a, b, c;
    for (; i + 2 < n; i += 3) {
      a = u8[i]; b = u8[i + 1]; c = u8[i + 2];
      out += B64[a >> 2] + B64[((a & 3) << 4) | (b >> 4)] + B64[((b & 15) << 2) | (c >> 6)] + B64[c & 63];
    }
    var left = n - i;
    if (left === 1) {
      a = u8[i];
      out += B64[a >> 2] + B64[(a & 3) << 4] + '==';
    } else if (left === 2) {
      a = u8[i]; b = u8[i + 1];
      out += B64[a >> 2] + B64[((a & 3) << 4) | (b >> 4)] + B64[(b & 15) << 2] + '=';
    }
    return out;
  }

  /* Hand bytes to the app's writer. True only when the app took them. */
  function writeBytes(u8, name, mime) {
    var A = bridge();
    if (u8 && typeof u8.length !== 'number' && u8.byteLength !== undefined) u8 = new Uint8Array(u8);  /* an ArrayBuffer */
    if (!A || !u8 || !u8.length) return false;
    var id;
    try { id = A.start(name || 'download', mime || 'application/octet-stream'); }
    catch (e) { return false; }
    if (!id || id < 0) return false;
    try {
      for (var i = 0; i < u8.length; i += CHUNK) {
        A.chunk(id, toBase64(u8.subarray(i, Math.min(i + CHUNK, u8.length))));
      }
      A.done(id);
      return true;
    } catch (e) {
      try { A.cancel(id); } catch (x) {}
      return false;
    }
  }

  function fromDataUrl(url) {
    var comma = url.indexOf(',');
    if (comma < 0) return null;
    var meta = url.slice(5, comma);
    var payload = url.slice(comma + 1);
    var bin;
    try {
      if (/;base64/i.test(meta)) bin = atob(payload);
      else bin = decodeURIComponent(payload);
    } catch (e) { return null; }
    var u = new Uint8Array(bin.length);
    for (var i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i);
    return { bytes: u, mime: (meta.split(';')[0] || 'application/octet-stream') };
  }

  /* FileReader rather than Blob.arrayBuffer: reading a file this way is what
     already works in this app, and it is the read that was failing. */
  function fromBlob(blob) {
    return new Promise(function (resolve) {
      if (!blob || !blob.size || blob.size > MAX_BYTES) { resolve(null); return; }
      var settled = false, reader;
      function done(v) { if (!settled) { settled = true; resolve(v); } }
      try {
        reader = new FileReader();
        reader.onload = function () { done(fromDataUrl(String(reader.result || ''))); };
        reader.onerror = function () { done(null); };
        reader.onabort = function () { done(null); };
        reader.readAsDataURL(blob);
      } catch (e) { done(null); }
    });
  }

  /* The app's own save screen, from 1.14: the bytes go to the app, and Android's
     ACTION_CREATE_DOCUMENT opens with the file name filled in and a folder to
     pick. That is the dialog a save should give, and it is not the share sheet. */
  function dialogBridge() {
    var A = bridge();
    if (!A || typeof A.saveAsStart !== 'function' || typeof A.saveAsDone !== 'function') return null;
    return A;
  }

  function saveWithDialog(u8, name, mime) {
    var A = dialogBridge();
    if (!A || !u8 || !u8.length) return false;
    var id;
    try { id = A.saveAsStart(name || 'file', mime || 'application/octet-stream'); } catch (e) { return false; }
    if (typeof id !== 'number' || id < 0) return false;
    try {
      for (var i = 0; i < u8.length; i += CHUNK) {
        A.chunk(id, toBase64(u8.subarray(i, Math.min(i + CHUNK, u8.length))));
      }
      try { A.toastMsg('Choose where to save'); } catch (e) {}
      A.saveAsDone(id);
      return true;
    } catch (e) {
      try { A.cancel(id); } catch (x) {}
      return false;
    }
  }

  /* In the app a save asks where it should go. On a 1.13 or older app, which has
     no save dialog, it falls back to the share sheet, and on an older one still
     to the app's own writer. A plain browser never reaches here. */
  function deliver(u8, name, mime) {
    var A = bridge();
    if (!A || !u8 || !u8.length) return false;
    if (saveWithDialog(u8, name, mime)) return true;
    try {
      if (typeof window.__cmaShareBlob === 'function') {
        try { A.toastMsg('Choose where to save'); } catch (e) {}
        window.__cmaShareBlob(new Blob([u8], { type: mime || 'application/octet-stream' }), name || 'file', '');
        return true;
      }
    } catch (e) {}
    return writeBytes(u8, name, mime);
  }

  /* Save one blob or data URL. False means this script cannot take it, so the
     page's own save must run untouched. */
  function save(url, name, fallback) {
    if (!url || !bridge()) return false;
    if (url.indexOf('data:') === 0) {
      var direct = fromDataUrl(url);
      if (direct && deliver(direct.bytes, name, direct.mime)) return true;
      if (fallback) { try { fallback(); } catch (e) {} }
      return true;
    }
    var blob = blobs.get(url);
    if (!blob) return false;
    fromBlob(blob).then(function (got) {
      var ok = got && deliver(got.bytes, name, got.mime || blob.type || '');
      if (!ok && fallback) { try { fallback(); } catch (e) {} }
    });
    return true;
  }

  function downloadAnchor(node) {
    var a = node && node.closest ? node.closest('a[download]') : null;
    if (!a) return null;
    var href = a.getAttribute('href') || '';
    if (href.indexOf('blob:') !== 0 && href.indexOf('data:') !== 0) return null;
    return a;
  }

  function anchorName(a) {
    return a.getAttribute('download') || 'download';
  }

  /* Keep every blob a page registers, so a blob URL can be turned back into
     bytes without asking the browser to read it again. */
  try {
    var createUrl = URL.createObjectURL;
    URL.createObjectURL = function (obj) {
      var url = createUrl.apply(URL, arguments);
      try { blobs.set(url, obj); } catch (e) {}
      return url;
    };
  } catch (e) {}

  /* Every page in this app saves by clicking a link it just built. Wrap that
     click so the bytes go to the app instead. Installed again a few times,
     because the app attaches its own bridge at its own moment and whichever
     runs last owns the click. */
  function takeOverClicks() {
    var click = HTMLAnchorElement.prototype.click;
    if (!click || click.__appSave) return;
    var wrapped = function () {
      var a = downloadAnchor(this);
      if (a) {
        var href = a.getAttribute('href') || '';
        if (save(href, anchorName(a), function () { try { click.call(a); } catch (e) {} })) return;
      }
      return click.apply(this, arguments);
    };
    wrapped.__appSave = true;
    HTMLAnchorElement.prototype.click = wrapped;
  }

  /* A link clicked as an event rather than through .click(), as some bundled
     libraries do. Taken on the way down, before the app's own bridge. */
  function onPointerClick(ev) {
    if (!bridge()) return;
    var a = downloadAnchor(ev.target);
    if (!a) return;
    if (save(a.getAttribute('href') || '', anchorName(a), null)) {
      ev.preventDefault();
      ev.stopImmediatePropagation();
    }
  }

  /* A link fired as an event instead of clicked - which is what the bundled
     file-saver library does, and it is how CV Studio's exports go out. */
  function takeOverDispatch() {
    var dispatch = EventTarget.prototype.dispatchEvent;
    if (!dispatch || dispatch.__appSave) return;
    var wrapped = function (ev) {
      if (ev && ev.type === 'click' && bridge()) {
        var a = downloadAnchor(this);
        if (a && save(a.getAttribute('href') || '', anchorName(a), null)) return true;
      }
      return dispatch.apply(this, arguments);
    };
    wrapped.__appSave = true;
    EventTarget.prototype.dispatchEvent = wrapped;
  }

  /* Pages that call the app's own save directly (Smart Widgets does). */
  function takeOverDirect() {
    var direct = window.__appSaveUrl;
    if (typeof direct !== 'function' || direct.__appSave) return;
    var wrapped = function (url, name) {
      if (save(url, name || 'download', function () { try { direct(url, name); } catch (e) {} })) return;
      return direct(url, name);
    };
    wrapped.__appSave = true;
    window.__appSaveUrl = wrapped;
  }

  function install() {
    if (!bridge()) return;
    takeOverClicks();
    takeOverDispatch();
    takeOverDirect();
  }

  try { window.addEventListener('click', onPointerClick, true); } catch (e) {}
  install();
  [0, 400, 1500, 4000].forEach(function (ms) { setTimeout(install, ms); });
  try {
    document.addEventListener('DOMContentLoaded', install);
    window.addEventListener('load', install);
  } catch (e) {}
  /* The app can attach its bridge a moment after the page has loaded, so take
     the click over again on the first sign of the reader's own touch. */
  ['pointerdown', 'touchstart', 'mousedown', 'keydown', 'visibilitychange'].forEach(function (name) {
    try { window.addEventListener(name, install, true); } catch (e) {}
  });

  /* Sharing, where the app can host a real Android share sheet. A WebView has
     no navigator.share, so without this every Share button in the app fell back
     to saving a copy or copying a link. */
  window.AppShare = {
    can: function () {
      try {
        if (typeof window.__cmaShareBlob === 'function') return true;
        return !!(window.CMAShareOut && typeof window.CMAShareOut.text === 'function');
      } catch (e) { return false; }
    },
    text: function (text) {
      try {
        if (window.CMAShareOut && typeof window.CMAShareOut.text === 'function') {
          window.CMAShareOut.text(String(text == null ? '' : text));
          return true;
        }
      } catch (e) {}
      return false;
    },
    file: function (blob, name, text) {
      if (!blob || typeof window.__cmaShareBlob !== 'function') return Promise.resolve(false);
      try {
        return window.__cmaShareBlob(blob, name || 'file', text || '').then(
          function () { return true; }, function () { return false; });
      } catch (e) { return Promise.resolve(false); }
    },
    to: function (blob, name, text, pkg) {
      if (!blob || typeof window.__cmaShareBlobTo !== 'function') return Promise.resolve(false);
      try {
        return window.__cmaShareBlobTo(blob, name || 'file', text || '', pkg || '').then(
          function () { return true; }, function () { return false; });
      } catch (e) { return Promise.resolve(false); }
    }
  };

  /* For a page that would rather hand over the bytes it already has. */
  window.AppSave = {
    ready: function () { return !!bridge(); },
    dialog: function () { return !!dialogBridge(); },
    bytes: deliver,
    blob: function (blob, name, mime) {
      return fromBlob(blob).then(function (got) {
        return !!(got && deliver(got.bytes, name, mime || got.mime));
      });
    }
  };
})();
