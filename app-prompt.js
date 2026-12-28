/* Homepage prompt offering the Android app. Loaded only by index.html.
   Shows a small bottom card to Android browser visitors. Never inside the app,
   never to someone who has already chosen, never on a non-Android device. */
(function () {
  var STORAGE_KEY = "cma_app_prompt_v1";
  var APK_URL = "/cma-ankit-hub-1.6.apk";
  var ua = navigator.userAgent || "";

  // The Android app marks itself two ways: a user-agent token and a JS interface. Either one
  // means the app is already installed, so it must never offer to install itself.
  if (/CmaAnkitHub/i.test(ua)) return;
  if (window.CMAApp) return;
  try {
    if (document.documentElement.classList.contains("cma-in-app")) return;
  } catch (e) {}
  // The APK is Android-only.
  if (!/Android/i.test(ua)) return;
  // Already running as an installed app: nothing to offer.
  try {
    if (window.matchMedia && window.matchMedia("(display-mode: standalone)").matches) return;
    if (window.navigator.standalone) return;
  } catch (e) {}

  try {
    if (localStorage.getItem(STORAGE_KEY)) return;
  } catch (e) {}

  function remember(value) {
    try { localStorage.setItem(STORAGE_KEY, value); } catch (e) {}
  }

  var CSS = [
    ".cma-ap{position:fixed;left:10px;right:10px;bottom:calc(10px + env(safe-area-inset-bottom,0px));z-index:1900;",
    "max-width:430px;margin:0 auto;background:#142942;color:#F8FAFC;border:1px solid rgba(142,173,213,.28);",
    "border-radius:14px;padding:12px 12px 11px;box-shadow:0 14px 34px rgba(15,23,42,.45);",
    "font-family:'Inter',system-ui,-apple-system,'Segoe UI',sans-serif;",
    "opacity:0;transform:translateY(14px);visibility:hidden;pointer-events:none;",
    "transition:opacity .28s ease,transform .28s ease,visibility .28s}",
    ".cma-ap.show{opacity:1;transform:none;visibility:visible;pointer-events:auto}",
    ".cma-ap-head{display:flex;align-items:flex-start;gap:9px}",
    ".cma-ap-logo{width:44px;height:44px;border-radius:11px;object-fit:cover;flex:0 0 auto}",
    ".cma-ap-copy{flex:1 1 auto;min-width:0}",
    ".cma-ap-pill{display:inline-block;font-size:9px;font-weight:700;letter-spacing:.04em;text-transform:uppercase;",
    "padding:2px 6px;border-radius:999px;background:rgba(52,211,153,.2);color:#6EE7B7;margin-bottom:4px}",
    ".cma-ap h3{margin:0;font-family:'Plus Jakarta Sans','Inter',sans-serif;font-size:13px;line-height:1.25;font-weight:700;color:#FFFFFF}",
    ".cma-ap p{margin:3px 0 0;font-size:11px;line-height:1.35;color:#94A3B8}",
    ".cma-ap-close{flex:0 0 auto;width:24px;height:24px;border-radius:6px;border:1px solid rgba(142,173,213,.3);",
    "background:rgba(255,255,255,.08);color:#E2E8F0;font-size:15px;line-height:1;cursor:pointer;padding:0}",
    ".cma-ap-actions{display:flex;gap:8px;margin-top:10px}",
    ".cma-ap-primary{flex:1 1 auto;text-align:center;text-decoration:none;border-radius:8px;padding:8px 10px;",
    "font-size:12px;font-weight:700;background:#34D399;color:#0F172A}",
    ".cma-ap-secondary{flex:1 1 auto;border:1px solid rgba(142,173,213,.3);border-radius:8px;padding:8px 10px;",
    "font-size:12px;font-weight:700;background:rgba(255,255,255,.08);color:#CBD5E1;cursor:pointer;font-family:inherit}"
  ].join("");

  function build() {
    var style = document.createElement("style");
    style.id = "cmaAppPromptStyle";
    style.textContent = CSS;
    document.head.appendChild(style);

    var card = document.createElement("div");
    card.id = "cmaAppPrompt";
    card.className = "cma-ap";
    card.setAttribute("role", "dialog");
    card.setAttribute("aria-labelledby", "cmaApTitle");
    card.innerHTML =
      '<div class="cma-ap-head">' +
        '<img class="cma-ap-logo" src="/icon-mark.png" alt="" width="44" height="44" />' +
        '<div class="cma-ap-copy">' +
          '<span class="cma-ap-pill">Android app</span>' +
          '<h3 id="cmaApTitle">Get the CMA Ankit app</h3>' +
          '<p>Five widgets on your home screen - date, QR, Doc Scan, Watchlist, IPO - and it doubles as your PDF viewer. Free, no login.</p>' +
        '</div>' +
        '<button type="button" class="cma-ap-close" id="cmaApClose" aria-label="Continue in browser">&times;</button>' +
      '</div>' +
      '<div class="cma-ap-actions">' +
        '<a class="cma-ap-primary" id="cmaApGet" href="' + APK_URL + '">Download app</a>' +
        '<button type="button" class="cma-ap-secondary" id="cmaApBrowser">Continue in browser</button>' +
      '</div>';
    document.body.appendChild(card);

    function close(choice) {
      remember(choice);
      card.classList.remove("show");
      setTimeout(function () {
        if (card.parentNode) card.parentNode.removeChild(card);
      }, 400);
    }

    document.getElementById("cmaApGet").addEventListener("click", function () { close("apk"); });

    // Point the download at whatever app-version.json currently serves, so this
    // card cannot fall behind a release the way the hardcoded path did.
    fetch("/app-version.json", { cache: "no-store" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (v) {
        var link = document.getElementById("cmaApGet");
        if (link && v && v.apkUrl) {
          link.href = v.apkUrl;
          if (v.versionName) link.textContent = "Download v" + v.versionName;
        }
      })
      .catch(function () {});
    document.getElementById("cmaApBrowser").addEventListener("click", function () { close("browser"); });
    document.getElementById("cmaApClose").addEventListener("click", function () { close("browser"); });

    // Never cover the hero: reveal only once the hero has a settled height and there
    // is room for the card below it on this screen. Re-checks for a few seconds so a
    // late webfont or image cannot leave the card sitting over the headline.
    var shown = false;
    var lastHeroBottom = -1;
    var ticks = 0;
    function tick() {
      var hero = document.querySelector(".hero");
      var heroBottom = hero ? hero.getBoundingClientRect().bottom + (window.pageYOffset || 0) : 0;
      var cardHeight = card.getBoundingClientRect().height || 150;
      var viewportBottom = (window.pageYOffset || 0) + window.innerHeight;
      var settled = Math.abs(heroBottom - lastHeroBottom) < 1;
      lastHeroBottom = heroBottom;
      var room = viewportBottom >= heroBottom + cardHeight + 12;
      if (room && settled) {
        if (!shown) { shown = true; card.classList.add("show"); }
      } else if (shown) {
        shown = false;
        card.classList.remove("show");
      }
    }
    var started = false;
    function begin() {
      if (started) return;
      started = true;
      setTimeout(tick, 1500);
      var timer = setInterval(function () {
        ticks++;
        tick();
        if (ticks > 30) clearInterval(timer);
      }, 500);
    }
    window.addEventListener("scroll", tick, { passive: true });
    window.addEventListener("resize", tick);
    var fontsReady = (document.fonts && document.fonts.ready) ? document.fonts.ready.catch(function () {}) : Promise.resolve();
    fontsReady.then(function () {
      if (document.readyState === "complete") { begin(); } else { window.addEventListener("load", begin); }
    });
    setTimeout(begin, 6000);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", build);
  } else {
    build();
  }
})();
