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
