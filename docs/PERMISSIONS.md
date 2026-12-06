# Android permissions

What the manifest asks for and why. Android asks you for the sensitive ones; a feature without its permission does not work.

| Permission | Used for |
|---|---|
| INTERNET, ACCESS_NETWORK_STATE, ACCESS_WIFI_STATE | the encrypted link to your PC |
| FOREGROUND_SERVICE, WAKE_LOCK, RECEIVE_BOOT_COMPLETED, REQUEST_IGNORE_BATTERY_OPTIMIZATIONS | staying connected in the background |
| CAMERA | scanning the pairing code; phone as a webcam |
| BLUETOOTH*, ACCESS_FINE/COARSE_LOCATION, NEARBY_WIFI_DEVICES, CHANGE_WIFI_STATE | Bluetooth wake and the hotspot feature (Android ties these to location) |
| READ/SEND/RECEIVE_SMS, READ_CONTACTS | messages on the PC |
| READ_CALL_LOG, READ_PHONE_STATE, CALL_PHONE, ANSWER_PHONE_CALLS, MODIFY_AUDIO_SETTINGS | call history, dialling and call controls |
| READ/WRITE_EXTERNAL_STORAGE | browsing and receiving files (hidden files are never offered to the PC) |
| SYSTEM_ALERT_WINDOW | screen dimming during mirroring; opening screens from the background |
| Notification access (enabled in Settings) | mirroring notifications to the PC |
| Accessibility service (enabled in Settings) | controlling the phone from the PC |

On the PC, controlling the computer from the phone is off until approved there. The per-feature switches on both
Security screens apply on top of the Android permissions.

## What the paired PC may do (PC access, on the phone)

Each is Allow, Ask or Deny. Files (list, copy, save), photos, messages, calls, remote control, the hotspot, screen, camera (its own permission since 1.5.0; a refused "screen" from 1.4.0 keeps the camera refused) and
camera, apps, clipboard writes and notification buttons start at Ask. Notification mirroring starts at Allow, and also
needs Android's notification access. Device details start at Deny and are shared only on Allow.
"Phone status" (model, Android version, battery, whether on Wi-Fi or running a hotspot, screen and volume state) starts
at Ask: nothing of it is sent until you say yes, and the PC asks only when you press "Ask the phone" there.
New texts, calls as they ring and clipboard changes are likewise sent only after a yes or on Allow; with Ask, the
question appears when the PC asks for messages or calls, or sends its clipboard.
Sending a text, placing a call, the hotspot, copying a file and saving a file ask every time; the others remember your
answer until the PC disconnects. To move many files at once, set that permission to Allow for the time being.
A waiting question is shown as a notification and inside the app and expires after 45 seconds. After a Deny or no
answer it is not asked again for 30 seconds; at most five questions wait at once.

PC permissions given to the phone are described in `protocol/PROTOCOL.md`: only shared files can be stored; the rest are
short and end with the connection.

**Screen sync** (phone, Ask by default): needed before the PC's sync commands may open PhoneBridge on the phone,
start mirroring that way, dim the display or record it as off, or draw the mirroring probe. Stopping, and turning the
display back on, never need it.

**Choices after pairing and upgrade.** The phone shows every permission with what it allows. A new install shares
nothing until chosen: both sharing switches are off and nothing is "Always". On upgrade, what you had chosen is kept,
what you had not becomes "Ask" (device details: Never), and earlier screen-sync settings you had switched off become
Never. "Basic system details" on the PC stays off until granted, a stricter choice than the plan's table.
