# Android app for ankitkrshah.github.io

A signed Android app that opens this site full-screen on a phone. It is a WebView
wrapper, not a Trusted Web Activity, so it needs no assetlinks.json and never shows
a browser bar.

- Package id: `io.github.ankitkrshah.hub`
- App name: CMA Ankit
- Version: 1.0 (versionCode 1), Android 7.0 and newer, target API 34
- Install file: `cma-ankit-hub-1.0.apk` in the repository root
- Signing certificate SHA-256: `ea79e52912533066bf5d7bb2ce0dc37a2bec0b9ef04cd39c61cbd8eff2d090ad`

## Where the signing key lives

The signing key is deliberately **not** in this repository: the repo is public, and a
key stored beside the app it signs is only an offline brute-force target. It is held in
the site owner's Instinct vault as "CMA Ankit Android app signing key" (alias `cmahub`,
2048-bit RSA, 30-year validity), together with its password.

Every future version must be signed with that same key. A different key makes Android
treat it as a separate app, and phones will refuse the update over the installed copy.

## Shipping an update

Raise `versionCode` and `versionName`, build, sign with the vault key, and upload the
new APK to the repository root. The source lives outside this repository; ask Instinct
for it.
