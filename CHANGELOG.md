# Changelog

## 1.5.0 - 13 December 2026 (pre-release)
- **Changed, security (phone app):** the camera is its own permission, separate from screen mirroring. A "screen" you had refused keeps the camera refused; otherwise the camera starts at Ask. Turning either off stops only that stream.
- **Changed, security (phone app):** pausing, resuming, Disconnect now, permission changes and relay approval now need your own press in the app (they cannot be triggered from outside). Anything the PC asked for that is running (a transfer, a screen or camera stream) ends when its session ends, when the permission is switched off, or when either side's key changes.
- **Changed (PC):** saved phone permissions now name every feature, so going back to an older version cannot fall back to a more generous default. The record as it was is kept next to it (`<phone>.json.v1.bak`). A value or record that cannot be read refuses instead of allowing.
- **New (phone app):** after pairing, and once after upgrading, "What may this PC do with your phone?" explains each permission. Nothing changes unless you press Save.
- **Changed, security (phone app):** notifications and the clipboard are no longer sent until you turn them on, notification access asks, and saved settings are made explicit once without widening any of them.
- **Changed, security (phone app):** new permission "Screen sync" (Ask by default). Before, a paired PC could open PhoneBridge on the phone and dim its display without any permission.
- **Changed, security (relay server):** the relay serves only your own pairings. Run `--list-rooms` on the PC and start the relay with `--allow-file` (or `--open` on a private network); it no longer starts without one of the two. Before, anyone could make a key and fill the relay.
- Revoking a phone also deletes uploads it had left unfinished.
- A key renewal is dropped, closing the session, if the phone answers with the wrong generation or not within 5 s.
- The PC names every phone permission in its messages, and clears the phone's readings when it disconnects.
- **Changed, privacy:** the phone's status (model, Android version, battery, network, screen and volume state) now needs
  the "Phone status" permission on the phone, Ask by default. After upgrading, the PC's Device page shows nothing about
  the phone until you press "Ask the phone" and allow it, or set the permission to Allow.
- Connecting no longer requests messages, call history or contacts; they are asked for when you open their page.
- Phone: the Terminal tab, which the PC always refused, is gone.
- **Fixed, security:** received file names are cleaned on both sides: the phone saved hidden names, control characters
  and direction overrides as sent, and the PC kept direction overrides ("fdp.exe" shown as "exe.pdf").
- **Changed:** "Disconnect" on the PC no longer switches the phone off until you tap Connect; the phone stays away for
  ten minutes (or until you tap Connect, or it restarts).
- Phone: the question from the PC is no longer rewritten every second (screen readers started it over), the last ten
  seconds and expiry are announced, names sent by the PC are shown in quotes, button and text colours meet 4.5:1
  contrast, and below Android 12 "Allow" is only in the app, not on the notification (it worked on a locked screen).
- Both: limits on how often the other side may send each kind of message, kept across reconnects. Sending many files
  at once is slowed to stay inside them.
- PC: "Sync automatically" for the clipboard is now off until you turn it on, and the choice is remembered. Upgrading
  users who relied on automatic PC-to-phone copying need to switch it on once.
- Phone: opening PhoneBridge no longer sends the clipboard by itself; it goes after you first touch the screen, so
  another app cannot cause a send by bringing PhoneBridge to the front.
- **Incompatible: protocol version 5.** The PC app and the phone app must both be 1.5.0; neither works with 1.4.0 and
  nothing falls back. Pairings are kept. Replies carry the id of their request, and listings, files and hotspot
  credentials nobody asked for are refused.
- **Changed, security (PC permissions):** only shared-file access can be granted for days or "forever". Mouse, keyboard,
  clipboard reading, applications and Docker last at most 15 minutes, screen view and system details 60, and all of them
  end when the phone disconnects, the connection is replaced or PhoneBridge restarts. Longer or "forever" grants saved by
  an earlier build are removed at the first start and have to be approved again (recorded in the audit log).
- **Changed, security (phone permissions):** "Files" is now three permissions on the phone (list, copy to the PC, save
  from the PC), and they and "Photos and videos" ask by default. A choice you had made for "Files" applies to all three.
  Changing a permission forgets an earlier "yes" to its prompt.
- **Changed, security:** a phone sending a file to the PC, or setting the PC's clipboard, now asks at the PC (the answer
  lasts for that connection). This applies to existing pairings too unless you had chosen Allow or Deny. Files and
  folder listings you request from the PC don't ask.
- **New:** "Get PC clipboard" on the phone's Home tab. Needs the "Read this PC's clipboard" permission, copies text up
  to 256 KiB, and records the request (never the text) in both audit logs.
- **Fixed, security:** pairing a phone again no longer resets what you had set to Deny or Ask on the PC back to Allow. Allows and PC permissions are not carried over. Phones are matched by name, as before.
- **Fixed (relay server):** a parked connection pushed out by the per-room limit was never released and stayed counted against its address, which could in time get that address refused until the relay restarted. Update the relay.
- The pairing dialog on the PC no longer says a paired phone can see this PC's files and screen and control it: those are separate permissions, off until you allow them.
- **Changed, security (hotspot, PC):** the "Phone hotspot is on" dialog no longer shows the password. "Join from this PC" makes a temporary Wi-Fi connection that NetworkManager keeps in memory only, and PhoneBridge removes exactly that connection when the hotspot is stopped or goes away, the phone stays gone for a minute, joining fails or the app quits (after a crash: at the next start). A "PhoneBridge hotspot" connection saved by an earlier version is not touched; remove it in your network settings.
- **Fixed:** a relay given as a private-network address (such as `10.x` or `192.168.x`) could be approved with plain "Allow", which then never connected; the phone now offers only the private-network choice. The Security tab no longer keeps showing a connection after the link is lost.
- Android: a screen mirroring request with notifications switched off now tells the PC so, instead of asking for a tap on a notification that was never shown.
- **Fixed:** the PC app's audit log and its signing key now follow `$HOME` like the pairings. A run with a different HOME used to write into the account's real audit log, which then failed verification.
- Phone Security tab says why the last relay attempt failed. A video connection left over from an ended session no longer counts against the address's failed-attempt limit.
- **Fixed:** a file the PC asked a phone for (mounted phone folder) is matched to that phone, not only to the path, so another phone can't answer or cancel it.
- **Fixed, security (screen sync):** the phone no longer lets the PC override "Smart Screen Mode: disabled" or app sync by claiming a command came from the user, and the "Automatic screen-off" switch now has an effect. Stop and screen-on are always accepted, also when screen access is denied.
- **Changed, security (hotspot):** the phone asks every time before starting its hotspot for the PC (new "Hotspot" permission), sends the network name and password only to the connection that asked, and stops it on Deny, "Disconnect now" or unpairing. An unknown request no longer returns them. The PC shows the password only in the dialog for a start you asked for.
- **Changed, security (relay):** new registration protocol `PBRELAY2`: PC and phone sign the relay's challenge, and the relay limits connections, rate, idle time and bytes. The phone uses a relay only after you approve it there (it can be a private-network one if you say so); relays saved by earlier versions are discarded. The PC can deny remote access per phone. Update relay server, PC and phone together.
- **Security:** withdrawing access reaches more running work. On the phone, setting files or photos to Deny stops those transfers (queued ones too), setting screen to Deny stops mirroring and camera, and "Disconnect now" or unpairing stops every transfer. On the PC, switching a phone's screen off closes its video connection and tells it to stop capturing, "Disconnect all" and revoking close video connections, and a Deny set while an Ask prompt is open wins (needs the updated phone app).
- **Changed, security:** "Allow PC control" is replaced by eight separate permissions (shared files, screen view, mouse, keyboard, clipboard reading, applications, Docker, system details), each granted, timed and revoked on its own; revoking one ends what runs under it. The old approval is not carried over. "Clipboard sync" is split into "phone may set this PC's clipboard" and "send this PC's clipboard to the phone". The phone's Security tab lists what it holds and can give permissions up (needs the updated phone app).
- A file offer with a missing or mistyped field (such as no size) is refused on its own. One without a size could make the next upload fail and drop the connection; an offer repeating the id of a running transfer is ignored.
- A shared-folder request the PC refuses is now recorded in the audit log as `access.denied`, with the rule that refused it and without the file name.
- **Changed, security (phone app):** the relay's address is checked before the phone connects: public addresses only, port 443 or 1024-65535, one 15-second limit up to the end of the handshake. **A relay on a home-network, VPN or Tailscale address no longer works.**
- **Security:** revoking a phone, "Disconnect all", denying files or photos, and PC control ending now stop the file transfers that rest on that access. A half-received file is deleted.
- Security page: the result of the anchor check, including a failed verification, could stay hidden behind "checking the anchors…" on a busy PC.
- **Fixed, security:** an answer to an Ask prompt no longer outlives what it was given for: changing the setting asks again, and a yes for a connection that has meanwhile ended does nothing. On the phone (Android 12 and later), allowing from the lock screen needs an unlock first.
- The PC no longer drops the phone's session when handling one message fails; the message is dropped and recorded, and five failures on one connection end it.
- **Changed, security (phone app):** screen and camera, apps, setting the phone clipboard and notification buttons and replies now start at Ask; choices you made are kept. Copying and saving files ask for each file.
- **Changed, privacy (phone app):** network names and signal, carrier, the phone's custom name, storage and memory are sent only if "Device details" is set to Allow (off by default). Name, model, Android version, battery and whether Wi-Fi or hotspot is on are still sent.
- **Changed, security (phone app):** opening PhoneBridge opens the PC viewer only once you touch the screen, so another app cannot do it for you. The boot receiver is no longer exported.
- **Security:** limits on unauthenticated connections and new sessions; a refused question is not asked again right away, even after reconnecting; at most five questions wait on the phone. On the PC an Allow for a file covers that file only.
- Phone app: a request waiting for Allow or Deny is now also shown inside the app, naming the PC, what it wants, how long Allow lasts, how to take it back and the time left. Disconnecting or changing the setting cancels it.
- **Changed, security (phone app): files and photos ask first.** Browsing the phone's files, downloading from it, sending files to it and reading its photos are four separate settings, each starting at Ask. If you had set the old files permission to Deny, all three stay Deny; otherwise, including an earlier Allow, all three start at Ask. A file you fetch from the PC using the phone app needs no extra prompt.
- **Changed, security (phone app):** the PC can no longer open or list hidden files and folders on the phone, and a file sent from the PC lands in the phone's `Download/PhoneBridge` (or a folder inside it), whatever folder the PC asked for.
- **Changed, privacy:** the PC keeps no clipboard history unless you turn on "Keep history". A history saved by an earlier version is left untouched until you choose to keep, export or delete it; its entries no longer expire by themselves.
- Identity key changes are numbered (a replayed notice is refused) and both devices notify you. A lost
  acknowledgement can no longer leave the phone unable to reconnect.
- Messages, call details and clipboard text are no longer sent while their "Ask" question is unanswered.
- The PC can act only on notifications it was actually sent.
- Re-pairing removes only the same phone's old record, not another phone of the same model.
- Limits on unauthenticated connections, files being sent at once, and text typed per message.
- System details are two permissions now: basic (name, system, memory, storage) and detailed (everything else).
- Discovery: the PC's host name is no longer in its network announcements (they point at a random name), its pairing
  messages or its system panel. Phones see "Linux PC xxxx" or the name you choose.
- **Changed, security: the phone can no longer browse your home folder.** With PC control approved it sees only `~/PhoneBridge-Shared/Outgoing`: put there what the phone may download. Files the phone sends are now saved in `~/PhoneBridge-Shared/Incoming`; the old `~/Downloads/PhoneBridge` is left as it is. The Files tab has buttons for these folders. Requires Linux 5.6 or newer; where the safe file lookup is unavailable, sharing is off rather than less safe.
- Uploads from a phone are limited: 2 GiB per file, 4 GiB in `Incoming` (move files out when it is full), two at a time, and the PC keeps 1 GiB or 5 % of the disk free. A received file never replaces an existing one, names starting with a dot are saved without hiding them, and abandoned partial files are removed after 24 hours.
- Android: what happens on the phone now reaches the PC in the order it happened: notifications and their removal, the full notification list, copied text and pictures, new texts, the screen's on/unlocked state, and the keys and touches typed on the phone's view of the PC. These left on several threads at once, so a removal could overtake its notification (which then stayed on the PC), an older copy could replace a newer one, and keys could arrive swapped (needs the updated phone app; not yet tried on a device).
- PC downloads: when the download folder can't be used (no permission, a file in its place, a read-only disk), a file from the phone is refused with the reason and the phone stays connected. The error ended the whole connection.
- Android: asking the PC to open a phone app that has meanwhile been removed or disabled now says so. The phone did nothing and gave no answer (needs the updated phone app).
- Android security log: opening the Security tab while an event is being written no longer reports a failed verification by mistake, and the app ending while it shortens a full log no longer loses the log (needs the updated phone app).
- Sending files from the phone: if the PC vanishes or stops taking a file, the upload now fails after two minutes with the reason, and one still waiting for the PC to accept it fails as soon as the connection is lost. It stayed on "Sending…" (up to many minutes), and since the phone sends two picked files at a time, the next ones waited behind it (needs the updated phone app; not yet tried on a device).
- Audit-log anchoring (optional, `anchor.json`): an anchor service that doesn't answer no longer freezes the PC window for several seconds at start-up and each time the Security tab is shown. The tab shows what the log itself proves at once and adds the anchors' answer when it arrives. The PC also stops starting a new attempt for every further event while the service is down.
- Security page: an audit log damaged with bytes that are not text now shows the failed verification. It broke the page, and at the next start left the app without an audit log.
- Android: when Android stops the PhoneBridge service, the phone's goodbye can now reach the PC, which then records a clean end of the session. It was written on a thread where Android refuses network writes (needs the updated phone app; not yet tried on a device).
- Photos keep their orientation: a camera picture that the phone shrinks to send as MMS, its preview in a conversation on the PC, and a picture copied from the phone to the PC are turned the way the photo was taken. The camera's rotation note was dropped, so such pictures could arrive sideways or upside down (needs the updated phone app; not yet tried on a device).
- Phone's "Rotate identity key": without a connection it now says "Not connected". It claimed the new key had been sent. Pressing it again before the PC had confirmed made a replacement key, after which the PC could refuse the phone a week later until it was paired again; the waiting key is now sent again instead (needs the updated phone app).
- PC control: switching control off on the PC, or letting its time run out, now tells a phone that is viewing the PC screen, and its view ends. The phone stayed on the last picture with a "Stop" button (ending the view needs the updated phone app). Tapping "Stop" after control had ended no longer raises a prompt on the PC asking to allow control.
- Terminal: the phone's Terminal tab is unavailable. The PC refuses every terminal request, whether or not PC control is allowed, without raising an approval prompt, and records it in the audit log. A phone with PC control can still run commands in a terminal window on the PC through mouse, keyboard and screen view.
- PC control: instead of "Allow 1 hour" you now choose a custom time (minutes, hours or days, up to 30 days) or "Allow forever", which lasts, also after restarts, until you revoke it (now shared files only; see above). The custom-time field stops at 30 days in every unit. Ticking "Allow PC control" on the Device page, or choosing Allow on the Security page, asks the same. Only the person at the PC can choose.
- Android screen sync without ADB: dimming the phone screen during mirroring ("Smart Screen Mode: Enabled") should now take effect. The phone tried to add the dimming window from a background thread, where Android refuses it, while the PC showed the screen as dimmed (needs the updated phone app; not yet tried on a device).
- Android clipboard: text or a picture from the PC stays for the full "Clear after" time. The timer of an earlier synced item also cleared a newer one, so something copied shortly before the old timer ran out disappeared within seconds (needs the updated phone app).
- Android Security tab: a damaged or altered security log containing a line that is not a record shows the failed verification; reading such a line could close the app (needs the updated phone app).
- PC downloads: a second file with a very long name is saved under a shortened numbered name. The added " (1)" made the name too long, so the transfer failed after the whole file had arrived.
- Screen mirror tab: pressing Delete (or another key that stands for no character) over the phone's picture no longer inserts an invisible control character into the phone's text box.
- Sending a file to the phone: if the phone vanishes or stops taking it, the transfer now fails after two minutes with the reason, instead of staying on "Sending…" until the network gave up many minutes later; Cancel releases the connection at once.
- Relay: a phone that was away when you switched the relay off is told at its next connection on your network, and a new pairing makes the phone forget the relay of the earlier one (needs the updated phone app). It kept trying the old address whenever the PC was out of reach.
- Android: a file from the PC that cannot be saved because the folder cannot be created now says to allow the Storage permission; it claimed there was not enough free space (needs the updated phone app).
- Security page: an audit log containing lines that are not records (tampering, damage) now shows the failed verification. It broke the page, after which permission changes made there were silently ignored; such a line at the start also left the app without an audit log.
- Relay server: a phone that disconnects at the moment the PC answers, or a PC answer without a line end, no longer leaves that connection open on the server for good.
- Clipboard: copying a very long text on the PC no longer risks closing the phone app; if the phone's clipboard does not take it, the PC says so (needs the updated phone app).
- Android: a failure while carrying out a request from the PC (opening an app, calling, mirroring, the camera) is reported on the PC instead of being able to close the phone app.
- Large lists no longer disconnect the phone: a conversation page with many picture messages (or a huge app list or folder) could exceed the 8 MiB the PC accepts in one message, and the PC then dropped the link, again each time it was opened. The newest pictures get previews until the room is used up (the rest show their name), and anything still too large is explained instead of sent (needs the updated phone app).
- Phone's Device tab: after the PC refuses control it stops asking. It kept requesting every few seconds, so the PC's owner was prompted again every two minutes while the tab was open; a "Try again" button asks once more.
- Phone folder mount: opening a file just as the connection drops, before the phone has started sending it, now fails at once instead of leaving the program that opened it waiting for 15 minutes.
- PC keys without a desktop keyring (the private file store): two changes at the same moment could fail or undo each other, losing a key such as a new pairing's. Writes now take turns.
- Files and Photos tabs: a download, folder or photo page asked for just as the connection drops, or while no phone is connected, is marked as failed instead of staying on "Requesting from phone…", "Loading…" or a spinner.
- Apps tab on the phone: PC apps whose program has been removed, or that are not meant for this desktop, are no longer listed; tapping an app that cannot be opened now says so instead of giving no answer.
- Security: closing the "Pair a device" dialog now ends pairing for good. Within a minute of being closed it made a new code and listened for phones again (and answered PIN-pairing searches), repeating every minute until the app quit, with nothing on screen. Pairing still needed the right PIN and your "Allow".
- When the phone cannot read a list the PC asked for (for example a missing Android permission for contacts or messages), the tab shows that reason at once and asks again next time. It kept loading for a minute, then said the phone didn't answer (needs the updated phone app).
- Messages: "Load older messages" no longer leaves gaps. A picture message sent between the oldest text of one page and the newest of the next was shown on neither (needs the updated phone app), and a text typed on the PC that was refused or still unanswered made the next page skip one message.
- Android discovery: with more than one PC running PhoneBridge on the network, the phone now looks at each one in turn. All answers shared one listener, which Android refuses while it is in use, so a PC found while another was still being looked up was skipped (possibly the paired one, after its address changed).
- Relay on Python 3.10 (Ubuntu 22.04): a relay that did not answer a connection in time is tried again with the usual back-off. That waiting connection was given up and only replaced at the next 20-second refresh, with an error in the log.
- Android: when the connection drops, the Screen tab's view of the PC now ends. It kept the last picture with a "Stop" button, and touches on that frozen picture still moved and clicked on the PC after the phone reconnected. The open tab also loads again over a new connection instead of staying on "Loading…".
- PC app: names containing `&` or `<` are shown. A carrier such as "AT&T", a Wi-Fi network, phone or file name with those characters left the line blank (Device card, hotspot details, file transfers, Screen mirroring tab).
- Messages: a picture message arriving from the same number no longer marks a text that is still waiting as sent (needs the updated phone app).
- Calls: a PC that connects, or reconnects, while the phone is ringing or in a call now shows it (needs the updated phone app).
- Messages: attaching a file over the 4 MB limit refuses it at once. The whole file was read into memory first, so picking a large video by mistake could freeze the PC app.
- Android: Enter and Backspace on the on-screen keyboard of the full-screen PC view work. The phone sent key names the PC doesn't know, so both keys did nothing.
- PC desktop notifications now appear. Announcing an incoming call, a new text or a phone notification failed with an internal error (a function name that doesn't exist in the Python GTK bindings), so nothing was shown unless you were already on that tab. The "Incoming call" notification also goes away once the call is answered, not only when it ends.
- Installer: the app-menu entry names the installed launcher by its full path, so PhoneBridge starts from the menu even when `~/.local/bin` is not on the desktop session's PATH (for example right after a first installation).
- Notifications tab: a reply you are typing stays (with the cursor) when that notification updates, for example when another chat message arrives, or the list is refreshed. Before, the text was wiped.
- Android connection: an address that accepts the connection but never answers (an old address now used by another device, a network lost at that moment) is given up after 15 s, so the phone goes on to the next route instead of staying on "connecting" indefinitely.
- PC keys: if the desktop keyring is locked or unreachable at start-up, PhoneBridge now says so and stops, instead of making a new identity that overwrote the PC's certificate (every phone then had to be paired again, even after the keyring came back) and signed the audit ledger with a new key.
- Android calls: the PC now hears about a call's changes in the order they happen, with the number and direction of that moment. An "ended" could overtake the message before it (leaving the call banner up), an answered incoming call could be reported as outgoing, and call notices waited behind large requests such as the app list.
- Identity rotation on the phone: if the PC's acknowledgement is lost (the link drops at that moment), the PC now repeats it at the next connection, so the phone switches to its new key instead of being refused once the old key's 7-day grace period ends.
- Pairing: the "Pair a device" dialog keeps accepting phones over Wi-Fi (and Bluetooth) after it swaps in a new code. Every other code could not be reached ("Wi-Fi pairing unavailable: address already in use"), because the previous code's listener still held the port.
- Android: a file picked on the phone to send to the PC whose size the holding app does not give is now explained instead of silently skipped.
- Messages: older messages loaded in a conversation stay on screen when a new text or picture message refreshes it; "New message" no longer carries the previous conversation's messages over (they reappeared under the new recipient once the text was answered).
- Android privacy: "Hide sensitive notifications" now also hides messages worded like "Your code is 482913", "482913 is your … code" or "Your PIN is 4821", which reached the PC with their text.
- Loading bars: a request made just after the previous answer no longer loses its progress bar.
- Files tab: dropping a folder (or a file that is gone) now says it can't be sent instead of doing nothing.
- Texting from the PC: a text is marked as sent only once the phone's radio confirms it. No service, airplane mode or another failure is now reported on the PC with the reason, instead of looking sent.
- Audit ledger: an unusable `anchor.json` no longer leaves the PC app without any audit ledger; the Security page says when the anchors could not be checked (service unreachable), and a malformed anchor answer is reported as a failed verification instead of breaking the page.
- Video over UDP: a lost frame is no longer reported to the phone twice, and the replay protection now forgets the oldest retired stream first.
- Phone-to-PC screen view: ending the share from the PC's desktop, or a capture that fails, is now reported on the phone instead of leaving a frozen picture; touch and typing alone cannot reopen the share for 30 s.
- Clipboard: copying the same text or picture again after something else (a picture, files, a password) now syncs it again; the phone no longer receives old text that has left the PC clipboard.
- Clipboard: a picture from the phone is no longer sent straight back to it, is placed on the PC clipboard also without the background helper, and a picture that cannot be read is reported instead of "Copied".
- Android clipboard: a picture is only ever sent as a picture (opening the app again could replace the PC clipboard with its `content://` address), and what the PC put on the phone's clipboard is no longer sent back to it.
- PC files on the phone: browsing and downloading work when the PC's home folder is reached through a symbolic link, and an invalid path no longer disconnects the phone.
- Android privacy: tapping Deny on an "Ask" prompt (messages, calls, notifications, clipboard) now also stops the phone sending that data by itself until the PC disconnects.
- Android: pairing with another PC while connected now switches to it at once (the phone used to stay linked to the old PC while showing the new one as paired).
- Android: a notification reply typed on the PC that cannot be delivered (the notification is gone) is now reported instead of looking sent.
- Screen sync: when no picture arrives, the error repeats what the phone said it was waiting for.
- A file or photo the phone cannot read (deleted meanwhile, no permission) is shown as failed on the PC instead of staying "Requesting from phone…", and opening it in the mounted phone folder fails at once instead of after 15 minutes.
- Android: the app no longer crashes when something finishes after the connection service has stopped (a picture message's delivery result, the call log refresh after a call).
- "Use PC audio" for a call now says when the PC could not switch the phone to the headset profile instead of claiming the audio is on the PC, and a failed switch back is retried.
- The Pair dialog no longer leaves a temporary folder with a QR picture behind for every code it shows, and still offers the PIN when the QR code cannot be drawn.
- Android: while PC control is off, waiting for approval on the PC, or a feature is unavailable (the terminal), the PC tabs show why instead of staying on "Loading…" or "Starting…", and reload once you allow it on the PC.
- Android privacy: with "Messages (read)" set to Deny the phone no longer sends new texts or picture-message senders to the PC (nor the conversation after the PC sends a text), and with "Calls and contacts" set to Deny no incoming caller, call state or the call history it used to send after every call.
- PC: the "Calling…" banner goes away if the phone never reports the call (missing phone permission, no signal, or calls switched off for the PC); a sent text is marked as sent also when the phone doesn't show the PC the conversation.
- Android: cancelling mirroring (or losing the PC) while Android's "Start now" prompt is open now cancels that prompt, so tapping it later no longer starts capturing the screen; an earlier prompt's timer can no longer close the next one.
- Android: a camera that cannot be queried is reported to the PC instead of crashing the app; a screen or app stream that fails to start leaves nothing running; a broken video connection is explained on the PC.
- Pairing a phone again no longer removes its working pairing unless the new one completes (cancelled on the phone, connection lost).
- A phone that reconnects while the PC app is still starting is no longer left connected but shown as "not connected" with its messages ignored: the PC accepts phones only once the app is ready.
- Relay address: an address or port that cannot work is explained instead of reported as "turned on", and a bad saved or `PHONEBRIDGE_RELAY` setting no longer stops the app from starting.
- Screen sync: stopping mirroring, losing the link or tapping "Turn screen on" just after the phone screen went off no longer disables automatic screen-off until the PC app restarts, or leaves the PC showing the screen as off when it is on.
- Screen sync: if the phone screen cannot be turned back on (ADB unreachable) the PC says so and keeps retrying at the next opportunity, instead of reporting it restored; after a restart it restores the phone that was actually turned off; when the stream cannot be checked, the message names the missing phone permission.
- Asking for a phone file again after a reconnect: ending the abandoned attempt no longer fails the new request in the mounted phone folder or stops the file from opening after it downloads.
- Android: two different files with the same name finishing at the same moment are saved side by side (they could be mixed into one), and a save that fails no longer leaves a cut-off file in Download.
- Transferring the same file twice at the same time (a double click, or sending it again while it is still going) could save a damaged copy that was reported as complete; each transfer now writes its own partial file, on the PC and on the phone.
- The Security page is up to date when opened with no phone connected (newly paired devices, events, who is connected) and follows a phone connecting or disconnecting while it is open.
- Connecting a different phone no longer leaves the previous phone's conversations, open message and draft, call history, contacts, photos, file listing and apps on the PC's tabs (a reply typed there could be sent from the new phone to the old phone's contact).
- A file or photo from the phone that cannot arrive (connection lost, damaged data, no free space, nothing sent for two minutes) is now shown as failed on the PC instead of staying "Requesting…" or "Receiving…". Uploads that keep delivering are no longer abandoned after an hour.
- Files tab: "This folder is empty" and folder error messages are shown again; downloading a file a second time makes "Open" open the new copy, and "Cancel" no longer also cancels earlier transfers of that row.
- Two phones connecting at the same moment can no longer both be accepted; a failure while the PC sets up a new connection no longer leaves it answering every other phone "busy".
- When the phone refuses a request (a permission set to Deny, an "Ask" prompt refused or unanswered), the PC now says which permission it was: texts are marked as not sent, the "Calling…" banner goes away, loading bars, photo and file downloads, file sending, screen mirroring and camera stop waiting. Before, they stayed pending or blamed the connection.
- Android: requests that only read data and arrive while an "Ask" prompt is open (for example contacts right after call history) now wait for your answer instead of being refused.
- Connecting no longer makes the phone ask for the "Remote control of this phone" permission.
- A feature set to Deny on the PC is no longer requested from the phone (so the phone does not read or prompt for data the PC would discard); the tab says it is switched off on this PC.
- A file the phone sends while the PC refuses it now fails at once on the phone instead of after two minutes.
- Privacy: with "Clipboard sync" set to Deny for a phone on the PC, text and pictures copied on the PC are no longer sent to it (only the incoming direction was blocked).
- Mirror dashboard: when mirroring fails (declined on the phone, no picture arriving) the reason now stays on screen instead of being erased at once.
- Camera: when the phone's camera fails, is taken by another app, or screen/camera access is switched off on the phone, the phone releases it and the PC's Camera tab stops and says why (before, it kept showing "Stop camera" over a frozen or empty picture, and the phone could stay awake).
- Files tab: a file sent to the phone is marked saved even when the phone had to rename it (it stayed "waiting for phone to save…"), saving one file no longer marks another whose name ends the same way, and a failure to save on the phone is shown on its row.
- Android: sending several files from the phone's Files tab no longer freezes everything else the phone does for the PC while they upload, and a failed upload says why.
- Android: Backspace typed from the PC removes a whole emoji instead of leaving a broken character.
- Messages: a plain text addressed to several numbers is no longer handed to the phone as one bad number; the PC says that group messages need an attachment (MMS).
- Connection: unanswered "Ask" prompts on the PC no longer make the phone drop and re-open the link.
- The Device card's "Allow PC control" box now shows the real state: it follows "Revoke now", the Security page and approvals given in a dialog (before, it could stay ticked after a revoke, or unticked while control was on).
- Update check (`python -m phonebridge.updates check`): a downloaded file that does not match the signed release is now deleted instead of left in the download folder.
- With no phone connected, a text or picture message you try to send stays in the box, and dialling shows no "Calling…" banner. A call banner no longer stays on screen after the phone disconnects (with call audio on the PC, only that switch remains).
- Phone-to-PC screen view and input: refusing the PC's screen-share dialog (or leaving it unanswered) no longer counts as an open session; the next request asks again, and touch events alone do not re-open the dialog for 30 s after a refusal.
- Approving that dialog late no longer starts a screen view or injects waiting input if PC control was meanwhile revoked or expired, the phone disconnected, or the phone tapped Stop; touch or typed input that waited more than 5 s is dropped.
- A screen view of the PC now ends when the phone reconnects before the PC noticed the old link was gone (capture no longer keeps running for nobody).
- A change to a phone's "Allow PC control" setting is no longer missed when it happens within one file-timestamp tick of the previous change.
- File transfer: cancelling a PC to phone transfer before the phone has accepted it now ends it immediately instead of after two minutes.
- PC info on the phone: a Wi-Fi network name containing ":" no longer disconnects the phone, and the current network is recognised when the PC's language is not English.
- Pairing: a connection that stalls or is reset no longer stops the "Pair a device" dialog from listening on Wi-Fi, and a connection lost just after you allow a phone leaves no unusable pairing behind.
- Pairing: taking more than 30 seconds to tap "Same code — pair" on the phone no longer leaves the phone paired and the PC not; the PC now waits as long as the phone does, and the dialog keeps its code until that attempt ends.
- Uninstall: `packaging/uninstall.sh` no longer deletes the whole folder named by `PHONEBRIDGE_HOME` (only the virtualenv the installer made there), and finds that virtualenv also when `XDG_DATA_HOME` is set.
- Release tooling: `tools/release.sh` now stops when the build fails instead of packaging an earlier build's output.
- Relay: a connection that fails after a phone picked it up no longer leaves an extra idle connection parked at the relay each time, and the relay server drops parked connections the PC has closed.
- Permissions on the PC: setting a feature to Deny now applies at once, even if you had approved an "ask" prompt earlier in the same connection. Refusing an "ask" prompt now lasts for the connection instead of asking again for every message; an unanswered prompt is removed after a minute and not repeated for two minutes (the same removal applies to the PC-control prompt).
- The "Screen mirroring and camera" permission now also applies to video arriving over UDP, and switching it off stops a stream that is already running.
- Photos tab: no longer stays stuck loading after the phone reconnects while a page was loading.
- Files tab: browsing the mounted phone folder no longer changes the folder shown in the tab.
- Clipboard: expiring text received from the phone no longer wipes something you copied afterwards (a picture, a password-manager entry, a file, or an image sent by the phone).
- Android connection: when the PC has forgotten the phone, or is connected to another phone, the app now says so (and stops retrying in the first case, or after two minutes of "busy" with that reason) instead of reporting that it cannot reach the PC.
- Android privacy: with clipboard sync switched off or denied, copying text on the phone (or the PC's "Copy" button) no longer sends the selection to the PC; with notification sharing off or an app blocked, nothing about its notifications is sent, including their removal.
- Android permissions: screen-sync can no longer start a capture while the phone's "Screen mirroring and camera" permission is Deny or still waiting on "Ask"; switching it to Deny stops a running screen or camera stream; stopping a stream from the PC is never blocked.
- Android permissions: tapping Allow on a prompt after the connection that asked has ended (including after "Disconnect now") no longer carries out the request; tapping Deny is remembered until the PC disconnects.
- Phone folder mount: file managers asking about one folder from several threads no longer get errors after a 20 s wait; with the phone disconnected the error is immediate; a phone named ".." or "." can no longer move the mount point.

## 1.4.0 - 2026-11 (unreleased; no tag/publication yet)
- Pairing v4 (SPAKE2), device identities, forward secrecy, key rotation, signed hash-chained audit ledger, permission manager, security dashboards, USB link, signed-update verification.
- Screen sync with PC-driven display-off and a restore watchdog.
- Phone-to-PC control now needs approval on the PC: a phone's request raises a prompt (Deny / 15 min / 1 hour); maximum one hour; a banner shows who has control with "Revoke now"; revoke/expiry close running shells; refusal/revoke starts a 2-minute cooldown; all steps are audit-logged. Shell no longer inherits `PHONEBRIDGE_*` variables.
- Android: documented the `Clipboard.overlay` lint warning as a false positive (application-context view, always cleared).
- Android: the main screen is landscape-only (`sensorLandscape`, both landscape directions; the QR scanner keeps `fullSensor`); a portrait layout exists in the code but is dormant and untested, split-screen is not verified; a manifest test guards the orientation; TalkBack support added (not yet tested on a device); release build with R8 + resource shrinking and log stripping; cleartext traffic disabled.
- Release signing moved to a permanent key stored outside the repository.
- Tooling: `tools/run_tests.sh` (strict), `tools/release.sh`, keystore backup/verify scripts, GitHub Actions workflow (unrun).
- Licensed under Apache-2.0 (`LICENSE`, `NOTICE`).
- Earlier history: see `RELEASE_NOTES.md` (1.0 - 1.3).
