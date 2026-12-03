# Known limitations (1.5.0 in preparation)

- Tested on few devices. **The 1.5.0 changes have not been tested on a phone yet.**
- No independent human security review. Planned hardening work is not complete.
- PC and phone app must be updated together.
- File sharing needs Linux 5.6 or newer. Uploads from the phone: 2 GiB per file, 4 GiB in `Incoming`, two at a time.
- MMS has never been sent through a real carrier. Declining a call is best effort.
- Bluetooth call audio and per-app streaming are experimental.
- Screen rotation is not synchronised. Screen mirroring needs an unlocked phone and a consent tap each time.
- The webcam video sink has no automated test.
- The relay has been tested on loopback only, not across the internet.
- Joining the phone's hotspot has never been tried against a real access point.
- The Android main screen is landscape-only.
- The Terminal tab is unavailable.
- Relays with private-network, VPN or Tailscale addresses are refused.
- PC permissions: any of them can be granted "forever", keyboard and screen included. Docker listing is part of "system
  details". Not yet tried with a real phone.
- Revocation: a file the owner is sending from the PC continues unless the phone is revoked or disconnected. On the phone,
  switching "files" or "photos" to Deny ends only what the PC asked for. A hotspot already started is not stopped. The
  phone side is tested on the JVM, not on a device.
- No screenshots in the README yet.
