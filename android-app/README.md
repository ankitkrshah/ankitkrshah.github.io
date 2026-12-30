# Android app for ankitkrshah.github.io

A signed Android app that opens this site full-screen on a phone. It is a WebView
wrapper, not a Trusted Web Activity, so it needs no assetlinks.json and never shows
a browser bar.

Long-pressing the app icon shows five static shortcuts - Calculator, QR Scan, Doc Scan, Watchlist
and PDF Studio - each opening its page directly through `MainActivity`'s
`io.github.ankitkrshah.hub.PAGE` extra, so search terms like calc, qr, doc or watchlist can
match on launchers that index shortcuts.

Six home screen widgets ship with it: Date (1x1), QR Scan (1x1), Doc Scan (1x1),
Watchlist (2x1), IPO Pulse (2x1) and Calculator (4x3). The scan tiles open their tool directly; the two
data tiles read releases.json and data/ipos.json, cache the last numbers, and repaint
every 30 minutes.

- Calculator widget: a working keypad, not a shortcut. Every key is a TextView in a RemoteViews layout
  carrying its own broadcast `PendingIntent`; `CalcKeyReceiver` runs the arithmetic and repaints the two
  display lines with `partiallyUpdateAppWidget`. `CalcEngine` holds the maths (16 significant digits,
  BigDecimal) and `CalcStore` keeps one state per widget id, so a running total survives reboot, an app
  update and the process being killed. Tapping the display opens `calculator.html` in the app.
- Package id: `io.github.ankitkrshah.hub`
- App name: CMA Ankit
- Version: 1.14 (versionCode 18), Android 7.0 and newer, target API 34
- Install file: `cma-ankit-hub-1.14.apk` in the repository root
- Share sheet: accepts `image/*` through `ACTION_SEND` and `ACTION_SEND_MULTIPLE`, and `application/pdf`
  through `ACTION_SEND` (`.ShareActivity`), copies the
  shared photo into the app cache and hands it to `image-studio.html` through the `CMAShare` bridge in `assets/bridge.js`.
  A shared PDF is forwarded as `ACTION_VIEW` to `MainActivity`, the same intake "Open with" already uses.
- Save as: `CMABridge.saveAsStart(name, mime)` and `saveAsDone(id)` in `DownloadBridge` stage the bytes in the
  cache and then start `ACTION_CREATE_DOCUMENT`, so the user picks the folder and the file name. Share keeps
  its own `CMAShareOut` button. `MainActivity.onBackPressed` goes back in the WebView history before it leaves the app.
- Share out: a WebView has no `navigator.share`, so 1.8 registers `CMAShareOut` (`ShareOut.java`) alongside the
  other bridges. The page hands it bytes in chunks through `window.__cmaShareBlob(blob, name, text)` in
  `assets/bridge.js`; the app writes them to its cache and opens Android's share chooser with `ACTION_SEND`, the
  file attached and the text alongside. From 1.11 `ShareOut` also takes a target package (`to(pkg)`, `hasApp(pkg)` in `assets/bridge.js` as
`window.__cmaShareBlobTo(blob, name, text, pkg)`): the page names `com.whatsapp` or `com.instagram.android`
and the app launches that one app with the image instead of the chooser, after checking it is installed.
The manifest declares those packages under `<queries>` so package visibility allows the check.
`ShareFiles` is the ContentProvider (`io.github.ankitkrshah.hub.sharefiles`)
  that serves those cached files to the receiving app, read-only and by per-intent grant. Pages call the bridge
  only when it exists and keep their web path otherwise, so Chrome and desktop are unaffected.
- "Open with": `ACTION_VIEW` for Word, Excel, PowerPoint and CSV, by MIME type and by file extension
  (`.OfficeOpenActivity`). It keeps the document, opens the shell on `office-viewer.html?cma=1` and the page pulls the
  bytes through the `CMAOffice` bridge. PDFs stay on `MainActivity`.
- Signing certificate SHA-256: `ea79e52912533066bf5d7bb2ce0dc37a2bec0b9ef04cd39c61cbd8eff2d090ad`

## Where the signing key lives

The signing key is deliberately **not** in this repository: this repo is public, and a
key stored beside the app it signs is only an offline brute-force target. It is held in
two places, neither of them public:

- **The key file:** the owner's private GitHub repository
  `ankitkrshah/cma-ankit-android-signing`, as `keystore.jks`, with
  `keystore.jks.base64.txt` holding the same file base64-encoded.
- **The keystore password:** the owner's Instinct vault, entry
  "CMA Ankit Android app signing key".

Keystore alias `cmahub`, 2048-bit RSA, self-signed, valid until December 2056.

Every future version must be signed with that same key. A different key makes Android
treat it as a separate app, and phones refuse the update over the installed copy.

## Shipping an update

Raise `versionCode` and `versionName`, build, sign with the key above, and upload the
new APK to the repository root. The source lives outside this repository; ask Instinct
for it.

From 1.3 the app updates itself, so a new APK is not enough on its own: the manifest
below has to be updated in the same release, or no phone will ever be offered the build.

## In-app updates (1.3 and newer)

The app reads `https://ankitkrshah.github.io/app-version.json` at launch, at most once
every six hours, and shows a small Update bar when the manifest's `versionCode` is higher
than the installed one. The fields it uses:

```json
{
  "versionCode": 4,
  "versionName": "1.3",
  "apkUrl": "https://ankitkrshah.github.io/cma-ankit-hub-1.6.apk",
  "sha256": "<sha256 of that exact APK>",
  "notes": "Updates install from inside the app."
}
```

- `apkUrl` must be `https` on `ankitkrshah.github.io`. A manifest pointing anywhere else
  is ignored, so a bad or tampered manifest cannot send the app to another host.
- `sha256` must be the hash of the exact bytes at `apkUrl`. The app checks it after
  downloading and refuses to install a file that does not match.
- A missing, malformed or non-200 manifest reads as "no update": no banner, no error, no
  nag. Same for an offline phone.
- One-time setup: the first in-app update sends the user to Settings to allow installs
  from CMA Ankit. The grant sticks. Android still shows its own "Update app?" screen for
  every update, because the app is sideloaded; that confirmation cannot be removed.
