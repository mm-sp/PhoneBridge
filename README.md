<p align="center">
  <img src="docs/images/banner.png" alt="PhoneBridge: your Android phone and Linux desktop, directly connected" width="100%">
</p>

# PhoneBridge

**Use your Android phone from your Linux desktop. No account, no cloud.**

Mirror and control the screen, use the phone as a webcam, read and send SMS, handle notifications, sync the clipboard and move files. The two devices talk directly to each other over Wi-Fi or USB, with encryption.

> **Early pre-release (1.4.0).** Expect bugs. It has been verified on one phone (Xiaomi Mi A3, Android 17) and one PC (Ubuntu 24.04), and has had no independent security review. Testers on other devices are very welcome: [open an issue](https://github.com/mm-sp/PhoneBridge/issues). Not on Google Play (see `docs/PLAY_STORE.md`).

## Features and status
Labels: **Implemented** = built and covered by automated tests and/or the author's hardware runs; **Partial** = works but with known gaps; **Experimental** = may fail on some apps/devices; **Not tested** = code exists, not exercised on a device in this release. Details and file locations: [`docs/PROJECT_REPORT.md`](docs/PROJECT_REPORT.md).

| Feature | Status |
|---|---|
| QR / PIN pairing (SPAKE2), encrypted sessions, discovery, USB link | Implemented |
| Notifications (mirror, dismiss, reply) | Implemented |
| File transfer both ways (resume, SHA-256), photo browser | Implemented |
| Clipboard sync (text, images) | Implemented (phone to PC only while the app is focused: Android 10+ limit) |
| SMS read and send | Implemented |
| MMS | **Partial** - never sent through a real carrier |
| Calls (history, dial, answer, mute) | **Partial** - declining a call is best-effort on Android |
| Call audio on the PC (Bluetooth) | **Experimental** |
| Screen mirroring with mouse/keyboard control | Implemented (needs an unlocked phone and a consent tap each time) |
| Per-app streaming | **Experimental** |
| Screen sync / smart display-off | **Partial** - rotation sync not implemented; some hardware paths unverified |
| Phone camera as a webcam (v4l2loopback) | **Partial** - no automated test of the video sink |
| Self-hosted relay (use away from home) | **Partial** - tested on loopback only, not across the internet |
| Mount the phone's files on the PC (FUSE) | **Partial** |
| Join the phone's hotspot from the PC | **Partial** - a real access point was never exercised |
| Phone controls the PC (shell, files, screen, input) | Implemented - off by default, approval on the PC, one hour at most |
| Security dashboards, signed audit log, per-feature permissions | Implemented |
| Android main screen: landscape-only, both landscape directions (by design) | Implemented, seen on one phone. Portrait is **not supported**; split-screen behaviour is **not verified** |
| TalkBack support on Android | **Not tested** on a device |
| The shrunk (R8) release APK | **Partially tested** on one phone (Mi A3, Android 17, USB tunnel): it starts, pairs, mirrors, transfers a file and enforces the PC-control approval with no crash in those paths; most features were not exercised - see `docs/DEVICE_SMOKE_TEST.md` |
| iPhone app, screen-rotation sync, localisation | Not implemented |

## Quick start
You build the phone app yourself for now. There is no APK release that matches this code, so **do not use the `-auto` debug APK on the releases page**: it is 1.5.0 and cannot connect to the 1.4.0 PC app.

**PC** (system packages are listed in the [installation guide](docs/INSTALLATION.md)):
```sh
git clone https://github.com/mm-sp/PhoneBridge.git && cd PhoneBridge
./packaging/install.sh   # user-local, no root
phonebridge
```
**Phone** (needs JDK 17, Android SDK platform 35 and Gradle 8.14; see the [build guide](docs/BUILD_GUIDE.md)):
```sh
cd android
echo "sdk.dir=$HOME/Android/Sdk" > local.properties
gradle :app:assembleDebug
adb install app/build/outputs/apk/debug/app-debug.apk
```
Then pair by QR code or PIN.

## Documentation
| | |
|---|---|
| `docs/INSTALLATION.md`, `docs/BUILD_GUIDE.md`, `docs/TROUBLESHOOTING.md` | using and building |
| `docs/ARCHITECTURE.md`, `protocol/PROTOCOL.md` | design and wire protocol |
| `docs/SECURITY.md`, `SECURITY.md` | security model / reporting a vulnerability |
| `docs/PROJECT_REPORT.md`, `docs/AUDIT_REPORT.md` | status and audit results |
| `docs/SIGNING.md`, `docs/RELEASE.md`, `docs/PLAY_STORE.md` | signing, releasing, Google Play |
| `CHANGELOG.md`, `RELEASE_NOTES.md`, `docs/DEVELOPMENT_HISTORY.md` | history |

## Security in one paragraph
TLS 1.3 with a pinned certificate, an Ed25519-signed ephemeral key exchange, AES-256-GCM, SPAKE2 PIN pairing, per-feature permissions on both devices, a signed hash-chained audit log. Phone-controls-PC is off by default, needs approval on the PC, shows a banner while active and ends after at most one hour. This has had automated tests, fuzzing and an AI-assisted review, **not** an independent human audit. Limits are listed in `docs/SECURITY.md`.

## Contributing / bugs
`CONTRIBUTING.md`. Report security problems privately through GitHub's "Report a vulnerability" (`SECURITY.md`), never in a public issue.

## License
Apache License 2.0 - see `LICENSE` and `NOTICE`. Copyright 2026 Saiprakash Manepalli.
