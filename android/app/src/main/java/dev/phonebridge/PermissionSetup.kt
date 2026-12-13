package dev.phonebridge

/*
 * What the owner is asked after pairing ("What may this PC do with your phone?"), and the one-time rewrite of older
 * settings into explicit ones. No Android classes: run on a plain JVM (linux/tests/test_android_permission_setup.py).
 */

/** One permission in readable words. [push]: a sharing switch on the phone that goes with it, or null. */
data class Choice(val id: String, val title: String, val explain: String, val permission: String?, val push: String?,
                  val options: List<Option>)

/** What picking [label] stores: the permission's mode (ALLOW, ASK, DENY) and the sharing switch. */
data class Option(val label: String, val mode: String?, val push: Boolean?)

object PermissionSetup {
    const val SCHEMA = 2
    const val PUSH_NOTIFICATIONS = "notif_enabled"
    const val PUSH_CLIPBOARD = "clip_enabled"

    private val THREE = listOf(Option("Always", "ALLOW", null), Option("Ask", "ASK", null), Option("Never", "DENY", null))
    private val ASK_OR_NEVER = listOf(Option("Ask each time", "ASK", null), Option("Never", "DENY", null))

    private fun gate(id: String, title: String, explain: String, options: List<Option> = THREE) =
        Choice(id, title, explain, id, null, options)

    val CHOICES: List<Choice> = listOf(
        Choice("notifications", "Show your notifications on the PC",
            "The PC sees the app name and text of notifications as they arrive, which can include private messages and codes.",
            "notifications", PUSH_NOTIFICATIONS, listOf(Option("Always", "ALLOW", true), Option("Ask", "ASK", true), Option("Never", "DENY", false))),
        gate("notification_actions", "Answer and dismiss notifications from the PC",
            "The PC can reply to messages and press notification buttons as you."),
        gate("clipboard", "Share the clipboard",
            "The PC can put text on this phone's clipboard. \"Never\" also stops anything being sent from it."),
        Choice("clipboard_send", "Send what you copy to the PC",
            "Text you copy here is sent by itself, including anything private you copy. Off: only when you press send.",
            null, PUSH_CLIPBOARD, listOf(Option("On", null, true), Option("Off", null, false))),
        gate("device_status", "Phone status", "Model, battery, network state, screen and volume."),
        Choice("device_info", "Device details", "Network names and addresses, storage and memory. These can show where you are.",
            "device_info", null, listOf(Option("Always", "ALLOW", null), Option("Never", "DENY", null))),
        gate("files_browse", "List your files", "The PC sees the names and sizes of files in shared storage."),
        gate("files_download", "Copy files to the PC", "The PC can take a copy of a file. \"Ask\" asks for each one."),
        gate("files_upload", "Save files from the PC", "The PC can add files to Download/PhoneBridge. \"Ask\" asks for each one."),
        gate("photos", "Photos and videos", "The PC can see and copy your pictures and videos."),
        gate("screen", "See your screen", "The PC can watch what is on the screen. Android asks too."),
        gate("webcam", "Use your camera", "The PC can turn on the camera and watch it. Android asks too."),
        gate("screen_sync", "Open PhoneBridge and dim the display while mirroring",
            "A PC you trust for USB debugging can still turn the display off by itself."),
        gate("remote_control", "Control this phone", "The PC can touch, type, wake and change the volume."),
        gate("apps", "Your apps", "The PC can list your apps and open them."),
        gate("sms", "Read messages", "The PC can read your text messages, including codes sent by banks."),
        gate("sms_send", "Send messages", "Texts are sent from your number and may cost money. \"Ask\" asks for each one."),
        gate("calls", "Calls and contacts", "The PC sees who calls, your call history and contacts, and can answer or end calls."),
        gate("call_dial", "Place calls", "Calls are made from your number and may cost money. \"Ask\" asks for each one."),
        gate("hotspot", "Hotspot", "The PC can start your hotspot and receive its password.", ASK_OR_NEVER),
    )

    /** The option that matches what is in force now, so saving without touching anything changes nothing. */
    fun selected(choice: Choice, mode: String?, push: Boolean?): Int {
        if (choice.push != null && push != true) {
            val off = choice.options.indexOfFirst { it.push == false }
            if (off >= 0) return off
        }
        val match = choice.options.indexOfFirst { (it.mode == null || it.mode == mode) && (it.push == null || it.push == push) }
        // a stored mode the screen does not offer (such as "Always" for the hotspot) shows as the first that asks
        return if (match >= 0) match else choice.options.indexOfFirst { it.mode == "ASK" }.coerceAtLeast(0)
    }

    interface Store {
        fun schema(): Int
        /** What the owner chose for a permission, null if nothing (an unreadable value reads as DENY). */
        fun mode(permission: String): String?
        fun setMode(permission: String, mode: String)
        fun push(name: String): Boolean?
        fun setPush(name: String, on: Boolean)
        /** Written last, and only after everything else is on disk. */
        fun setSchema(version: Int)
    }

    /**
     * Makes every setting explicit, once. Nothing becomes more generous: a chosen value stays, a missing one gets
     * [resolve]'s safe default (never "Always"), and a sharing switch nobody set is off. Safe to run again after being
     * interrupted anywhere. [screenSyncRefused]: the older screen-sync settings were switched off by the owner.
     */
    fun migrate(store: Store, permissions: List<String>, resolve: (String, (String) -> String?) -> String,
                screenSyncRefused: Boolean) {
        if (store.schema() >= SCHEMA) return
        val before = (permissions + "files").associateWith { store.mode(it) }
        for (p in permissions) {
            if (before[p] != null) { store.setMode(p, before.getValue(p)!!); continue }
            store.setMode(p, if (p == "screen_sync" && screenSyncRefused) "DENY" else resolve(p) { before[it] })
        }
        for (name in listOf(PUSH_NOTIFICATIONS, PUSH_CLIPBOARD)) if (store.push(name) == null) store.setPush(name, false)
        store.setSchema(SCHEMA)
    }
}
