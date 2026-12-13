# Known limitations (1.5.0)

- Tested on few devices. On 13 December 2026 the main features were tried on one OnePlus (Android 14) over USB.
  Wi-Fi mirroring, the relay and the hotspot were not tried on a phone.
- The PC app can log `audit ledger FAILED verification` on an existing installation. The cause is not yet known.
- No independent human security review. Planned hardening work is not complete.
- PC and phone app must be updated together.
- File sharing needs Linux 5.6 or newer. Uploads from the phone: 2 GiB per file, 4 GiB in `Incoming`, two at a time.
- MMS has never been sent through a real carrier. Declining a call is best effort.
- Bluetooth call audio and per-app streaming are experimental.
- Screen rotation is not synchronised. Screen mirroring needs an unlocked phone and a consent tap each time.
- The webcam video sink has no automated test.
- Remote access is a relay you host yourself, and nothing else: no NAT traversal, no direct remote connection, no
  hosted service. It has been tested on loopback only, never between two separate networks or on a real phone.
- The relay port has no TLS. With `--allow-file` only your own pairings are served, but a large enough flood of
  connections can still delay or interrupt sign-in, as with any server open to the internet. `--open` serves anybody.
- Joining the phone's hotspot has never been tried against a real access point.
- The temporary hotspot connection is removed once the PC is off that network, checked every 15 seconds, so a short signal loss also removes it (ask for the hotspot again). If the app is killed, it stays in NetworkManager's memory until the next start of the app or a restart of the PC.
- The Android main screen is landscape-only.
- There is no terminal.
- PhoneBridge announces itself under a random name, but the system's own mDNS service (avahi-daemon) may still
  answer for this computer's host name, as it does without PhoneBridge. A phone paired by an earlier version keeps
  showing the name the PC sent then, until it is paired again.
- The name phones show is "Linux PC" with four characters. To choose one, write it in
  `~/.config/phonebridge/display_name`; it applies to pairings made afterwards.
- Opening the PC app starts screen mirroring by itself (automatic app sync), so the phone asks for "Screen mirroring and
  camera" soon after it connects.
- Message limits: a PC that is rate limited has its messages dropped without saying which; limits are held in memory
  (a restart of the app clears them). Prompt cool-downs after a refusal are shorter than the security plan's.
- "Disconnect" on the PC holds the phone off for ten minutes; the notification has no Reconnect button of its own
  (open the app and tap Connect).
- The certificate check trusts exactly the certificate saved at pairing; it ignores expiry and host name. A new PC
  certificate means pairing again.
- TalkBack has not been tried on a device.
- A private-network, VPN or Tailscale relay works only if the phone owner approves private addresses for it.
- PC permissions: only shared files can be granted "forever". A grant given on the PC while the phone is offline applies to its next connection. In the several-at-once window every time limit is at most 60 minutes. Docker listing is part of "system
  details". Not yet tried with a real phone.
- Revocation: a file the owner is sending from the PC continues unless the phone is revoked or disconnected. On the phone,
  switching a file permission or photos to Deny ends only what the PC asked for. A hotspot the PC
  started is stopped by denying "Hotspot", "Disconnect now" or unpairing, but not by an ordinary lost connection. The
  phone side is tested on the JVM, not on a device.
- No screenshots in the README yet.
- Protocol 5 request ids cover requested data. Messages either side also sends on its own (new message threads, call history after a call, notification lists, status) are accepted without one. A 1.4.0 app on either side shows only a general connection failure.
