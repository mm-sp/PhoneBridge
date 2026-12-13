# Installation

## Linux app
Requirements: Python 3.10+, GTK 4 and libadwaita with the PyGObject bindings (Debian/Ubuntu: `python3-gi gir1.2-gtk-4.0 gir1.2-adw-1`), **GStreamer with its GObject bindings (required: the app does not start without them; Debian/Ubuntu: `gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 gstreamer1.0-plugins-base gstreamer1.0-plugins-good gstreamer1.0-plugins-bad gstreamer1.0-libav`)**, `adb` (optional: USB link and screen sync), `v4l2loopback` (optional: webcam), Avahi (optional: mDNS).
```sh
git clone https://github.com/mm-sp/PhoneBridge.git && cd PhoneBridge
./packaging/install.sh          # user-local venv, launcher, desktop entry; no root
phonebridge                     # or start it from the app menu
./packaging/uninstall.sh        # removes what install.sh created
```
Webcam: `packaging/setup-webcam.sh` (needs root to load the kernel module). Running from a checkout without installing: `cd linux && python3 -m phonebridge.app` (needs `pip install -r requirements.txt`).

## Android app
1. Download `phonebridge-<version>.apk` and `SHA256SUMS` from the release page and check `sha256sum -c SHA256SUMS`.
2. Allow your file manager/browser to "Install unknown apps" (Settings -> Apps -> Special app access).
3. Open the APK. Google Play Protect may warn about an app from an unknown developer that uses accessibility, SMS and screen capture. Use "More details" -> "Install anyway" only if you obtained the APK from the official release and the checksum matches. Do not disable Play Protect. Alternative: `adb install phonebridge-<version>.apk`.
4. Installing a build signed with a different key (for example a debug build) over an existing install is refused by Android; uninstall first (this removes the pairing).
5. Grant the runtime permissions the app asks for, then in Android settings enable: Accessibility -> PhoneBridge remote control (for control from the PC), Notification access -> PhoneBridge, "Display over other apps" (per-app streaming), and exempt the app from battery optimisation if you want it to stay connected.

## First pairing
Open PhoneBridge on the PC ("Pair a device"), then in the Android app scan the QR code or enter the 6-digit PIN. Confirm that the confirmation codes match on both screens. The code is valid for 60 seconds.

## Where files go
| | |
|---|---|
| Phone downloads from the PC | only what you put in `~/PhoneBridge-Shared/Outgoing` on the PC |
| Files the phone sends | `~/PhoneBridge-Shared/Incoming` (2 GiB per file, 4 GiB in total, two at a time) |
| Files the PC sends | the phone's `Download/PhoneBridge` |

`~/Downloads/PhoneBridge` from 1.4.0 is not moved or deleted. Sharing needs Linux 5.6 or newer.

## Updating
From 1.4.0 to 1.5.0: put files the phone should be able to download in `~/PhoneBridge-Shared/Outgoing`; turn clipboard
history on again if you want it; check that any relay you use has a public address.

Install the new APK over the old one (same signing key required). Upgrade the PC app and the phone app together: older protocol versions are not compatible.

## Using it from another network (optional, self-hosted relay)

On one network or over USB nothing extra is needed. From elsewhere you need a relay **that you run**; the project hosts
none, and there is no direct connection through NAT.

1. On a machine both devices can reach (public server or your VPN), with this repository's `linux/` folder:
   `python3 -m phonebridge.relay_server --list-rooms > rooms.txt` on the PC, copy that file to the relay machine and run `python3 -m phonebridge.relay_server --allow-file rooms.txt` there (port 28200). Update the file after pairing a phone again. Allow only that port to it. Don't forward ports to the PC.
2. In the PC app, Device tab, enter its address. Stay connected to the phone while you do.
3. On the phone, Security tab, "Remote access": check the address and press Allow (a home-network, VPN or Tailscale
   address needs "Allow, on my private network").
4. To stop: "Remove remote access" on the phone, or deny "Connect from other networks" for the phone on the PC.

The relay cannot read the traffic; it sees addresses, times and sizes. Limits and protocol: `protocol/PROTOCOL.md` 1g.

