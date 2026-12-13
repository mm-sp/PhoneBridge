<p align="center">
  <img src="docs/images/banner.png" alt="PhoneBridge: your Android phone and Linux desktop, directly connected" width="100%">
</p>

# PhoneBridge

**Use your Android phone from your Linux desktop. No account, no cloud.**

Mirror and control the screen, use the phone as a webcam, read and send SMS, handle notifications, sync the clipboard and move files. The two devices talk directly to each other over Wi-Fi or USB, with encryption.

> **Early pre-release (1.5.0).** Expect bugs. Tested on only a few devices, and there has been no independent security review. See [known limitations](docs/KNOWN_LIMITATIONS.md). Testers are very welcome: [open an issue](https://github.com/mm-sp/PhoneBridge/issues). Not on Google Play (see `docs/PLAY_STORE.md`).

## What it does
**Tried on a OnePlus (Android 14) over USB with this release:** pairing, screen mirroring and control, file transfer both ways, notifications, clipboard, SMS, disconnect and reconnect.

**Partial, experimental or not tried on a real phone with this release**
- Phone as a webcam (needs `v4l2loopback`)
- Calls, MMS (never sent through a real carrier), Bluetooth call audio, per-app streaming
- Use away from home through a relay you host (tested on loopback only)
- Letting the phone control the PC (needs approval on the PC, for a limited time)

The phone can browse only `~/PhoneBridge-Shared/Outgoing` on the PC, not your home folder or system files.

## Quick start
You need Linux 5.6+ with Python 3.10+, GTK 4, libadwaita and GStreamer (packages are listed in the [installation guide](docs/INSTALLATION.md)).

**PC**
```sh
git clone https://github.com/mm-sp/PhoneBridge.git && cd PhoneBridge
./packaging/install.sh   # user-local, no root
phonebridge
```
**Phone:** download `phonebridge-1.5.0.apk` from the [v1.5.0 release](https://github.com/mm-sp/PhoneBridge/releases/tag/v1.5.0) and install it. Then pair by QR code or PIN.

The PC app and the phone app must both be 1.5.0.

## Security
The phone app can ask for sensitive access (SMS, calls, screen capture, accessibility, notifications). Each feature has its own permission that you can refuse or revoke. Connections use TLS 1.3 with a pinned certificate, a signed key exchange, AES-256-GCM and SPAKE2 PIN pairing. This has had automated tests, fuzzing and an AI-assisted review, **not** a human audit. See [the security model](docs/SECURITY.md). Report problems privately as described in [SECURITY.md](SECURITY.md).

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
