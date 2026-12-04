# Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| "App blocked to protect your device" when installing | Google Play Protect. Use "More details" -> "Install anyway" or `adb install`. Do not disable Play Protect. Make sure the "install unknown apps" permission is granted to the installer app. |
| The Android app is always horizontal | By design: the main screen is landscape-only (both landscape directions). Portrait is not supported. The QR scanner screen does allow portrait. |
| "App not installed" over an existing install | Different signing key (debug vs release). Uninstall first; this removes the pairing. |
| Phone cannot find the PC | Both on the same network? Firewall must allow TCP 28100 and UDP 28101. Try the USB link (`adb`, USB debugging on). Android 8-9 need `PHONEBRIDGE_ALLOW_TLS12=1` on the PC. |
| Pairing fails: wrong PIN | The code lives 60 s and burns after 3 wrong tries; start a new pairing. |
| Screen mirroring never starts | The phone must be unlocked; Android asks for consent every time (tap "Start now"). |
| Remote control from the PC does nothing | Enable the PhoneBridge accessibility service on the phone. Note: `adb shell am force-stop dev.phonebridge` disables it. |
| Phone says something is turned off for it | That PC permission is off or timed out. On the PC: Device page, "PC permissions", tick it and choose how long. After updating from 1.4.0 all of them start off. |
| Phone->PC clipboard not syncing | Android 10+ only allows the focused app to read the clipboard; open PhoneBridge on the phone. |
| App crashes at start with `ValueError: Namespace Gst not available` | The GStreamer GObject bindings are missing: install `gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0` (and the plugin packages listed in `docs/INSTALLATION.md`). |
| Webcam not listed | Load `v4l2loopback` (see `packaging/setup-webcam.sh`). |
| Android notifications/permission prompts missing | Notifications for PhoneBridge are disabled: "ask" prompts then count as deny. |
| GUI tests fail with missing `qrcode` | Use `tools/run_tests.sh`, which builds a venv from `requirements.txt`. |
| "PhoneBridge cannot start: could not reach your desktop keyring" | The keyring is locked or its service is not running. Unlock it, close PhoneBridge and open it again; nothing was changed. |
| Keys lost / keyring wiped | Re-pair the phone; see `docs/SECURITY.md` (incident note). If PhoneBridge will not start because the keyring is gone for good, delete the certificate file named in its message first. |
| The phone's PC files tab is empty | Put files in `~/PhoneBridge-Shared/Outgoing` on the PC; the rest of the home folder is not shared. |
| "File sharing is off" on the phone | The PC could not verify safe file lookup (Linux older than 5.6, or a sandbox that blocks `openat2`). |
| "the PC's Incoming folder is full" | Move or delete files in `~/PhoneBridge-Shared/Incoming` (4 GiB limit). |
| Clipboard history is empty | It is off until you turn on "Keep history" on the Clipboard tab. |
| A file sent from the PC is not in the folder that was open | The phone saves received files in `Download/PhoneBridge`. |
| Phone says "relay address refused" | The relay needs port 443 or 1024-65535. A home-network, VPN or Tailscale address works only if you chose "Allow, on my private network" on the phone's Security tab. |
| Away from home the phone never uses the relay | Open the phone's Security tab while connected at home: the PC's relay must be approved there. On the PC check the phone's "Connect from other networks" setting. |
| "The relay didn't ask us to prove who we are" | The relay server is an older version; update it. |
| "The PC isn't connected to the relay" | The PC app is closed, asleep or offline, or remote access is denied for this phone. |
| "update PhoneBridge on both devices", or pairing says one app is too old | 1.5.0 speaks protocol 5 only. Install 1.5.0 on the PC and on the phone; you don't need to pair again. |
| The phone asks again for files or photos after updating | Expected: they start at Ask. Change it under PC access on the phone if you want. |
| Missed the Allow/Deny notification | Open PhoneBridge on the phone while the request is still waiting (45 seconds). Once it has expired, repeat the action on the PC. |
| "Allow" on the notification asks for the screen lock | Intended on Android 12 and later: approving needs an unlocked phone. |
| Opening the phone app no longer opens the viewer on the PC by itself | Touch the phone screen once; a launch without a touch is not forwarded. |
| The PC shows no network name, signal or storage for the phone | Set "Device details" to Allow under PC access on the phone. |
| A request is refused at once, without a question | You just refused or missed it; wait 30 seconds (phone) or a minute (PC). |

Bug reports: see `CONTRIBUTING.md`. Never attach keys, logs with personal data, or `~/.config/phonebridge` contents.
