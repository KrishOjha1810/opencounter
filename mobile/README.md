# OpenCounter for Android

A thin Android app for the distributor (malik). It is a Capacitor shell: on
first launch it asks for your OpenCounter server address, checks that it
answers `/api/health`, then opens the same phone app you get at `/app/`.
Orders, stock, udhaar and the Bolo mic all come from your server, so a server
update shows up in the app without a new APK.

## How the APK is built

Nothing is built on a laptop. The workflow in
[`.github/workflows/android.yml`](../.github/workflows/android.yml) runs on
GitHub's Ubuntu machines:

1. Java 21 (Temurin), the Android SDK and Node 22 are set up.
2. `npm ci` installs Capacitor (pinned in `package.json`).
3. `npx cap sync android` copies `www/` (the first-run screen) into the
   Android project in `android/`.
4. `./gradlew assembleDebug` builds a debug APK, signed with a debug key.
5. The APK is uploaded as the artifact **opencounter-android.apk**. On a
   `v*` tag (for example `v1.0.0`) it is also attached to a GitHub Release.

It runs on every push to `main` that touches `mobile/`, on every `v*` tag, and
by hand from the Actions tab (**android**, then **Run workflow**).

## Install it on an Android phone

1. Open the repo on GitHub, go to **Actions**, open the latest green
   **android** run and download **opencounter-android.apk** from Artifacts
   (it comes as a zip, unzip it). From a tagged build you can instead grab the
   APK straight from the **Releases** page.
2. Copy the APK to the phone (or download it on the phone) and tap it.
3. Android asks to allow installs from this source (Chrome, Files or Drive).
   Allow it once. This is normal for apps that are not from the Play Store.
4. Open **OpenCounter** and type your server address, for example
   `https://opencounter.example.in`, then tap **Jodiye**.
5. The first time you use **Bolo**, allow the microphone.

The server must be on **HTTPS** for the mic to work. Android only lets a web
page use the mic over a secure connection. Plain http is accepted only for
`localhost`, `127.0.0.1` and the emulator host `10.0.2.2`, for testing.

If the server cannot be reached the app comes back to the address screen, where
you can retry or tap **Server badlo** to switch servers.

Debug builds are signed with a fresh key on each CI run, so to install a newer
build over an older one you may need to uninstall the old app first. That is
fine for the demo; a Play Store build needs a proper release key.

## Demo server button

`www/setup.js` has a `DEMO_URL` constant at the top. It is empty, so the
**Demo server** button stays hidden. Put a URL there before a build and the
button appears and fills that address in one tap.

## Change the icon

The launcher icons and splash are made from `app/web/app/icon-512.png` and
`icon-maskable.png` with Pillow:

```
.venv/bin/python mobile/scripts/make_icons.py
```

## Working on it locally

You only need Node 22 to change the shell:

```
cd mobile
npm ci
npx cap sync android
```

Opening `android/` in Android Studio lets you build and run it on a phone, but
that is optional; CI does the real build.

## What about iPhone?

- An iPhone cannot install an APK. APKs are Android only.
- A DMG is a macOS installer, not an iOS one, so a DMG will not help on an
  iPhone either.
- On iPhone the same app installs from Safari: open
  `https://<your server>/app/`, tap **Share**, then **Add to Home Screen**. It
  opens full screen like an app (this is the PWA).
- A real App Store or TestFlight build needs a paid Apple Developer account
  (99 USD per year) and a Mac with Xcode. The Capacitor setup here can add iOS
  later with `npx cap add ios` once those are in place.
