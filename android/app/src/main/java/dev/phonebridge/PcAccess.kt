package dev.phonebridge

import android.app.Notification
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import org.json.JSONObject
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.TimeUnit

/**
 * The phone's permission manager: what the paired PC may ask this phone to do. Pairing grants nothing by itself —
 * every PC request is mapped to a feature and checked here, per feature: Allow / Ask / Deny. "Ask" shows a
 * notification with Allow/Deny and the answer holds for that connection only. Android's own runtime permissions
 * still apply on top; this never bypasses them.
 */
object PcAccess {
    enum class Mode { ALLOW, ASK, DENY }

    val FEATURES = linkedMapOf(
        "files_browse" to "Files: list them", "files_download" to "Files: copy them to the PC",
        "files_upload" to "Files: save files from the PC", "photos" to "Photos and videos", "notifications" to "Notifications",
        "notification_actions" to "Notification buttons and replies",
        "device_status" to "Phone status: model, battery, network state, screen and volume",
        "device_info" to "Device details: network names, storage, memory (shared only when set to Allow)",
        "sms" to "Messages (read)", "sms_send" to "Sending messages", "calls" to "Calls and contacts",
        "call_dial" to "Placing calls", "clipboard" to "Clipboard sync",
        "screen" to "Screen mirroring and camera", "remote_control" to "Remote control of this phone", "apps" to "Apps",
        "hotspot" to "Hotspot: start it and give the PC its password",
        "screen_sync" to "Screen sync: open PhoneBridge and dim or turn off the display (a PC you trust for USB debugging can still do that itself)",
    )

    /** The three parts of what was one "Files" permission until 1.5.0 (stored as "files"). */
    val FILE_FEATURES = listOf("files_browse", "files_download", "files_upload")

    /** Sensitive features ask by default; the rest keep working as before. */
    private val DEFAULTS = mapOf("sms" to Mode.ASK, "sms_send" to Mode.ASK, "calls" to Mode.ASK, "call_dial" to Mode.ASK,
        "remote_control" to Mode.ASK, "hotspot" to Mode.ASK, "files_browse" to Mode.ASK, "files_download" to Mode.ASK,
        "files_upload" to Mode.ASK, "photos" to Mode.ASK, "screen" to Mode.ASK, "apps" to Mode.ASK,
        "clipboard" to Mode.ASK, "notification_actions" to Mode.ASK, "device_status" to Mode.ASK, "device_info" to Mode.DENY, "notifications" to Mode.ASK,
        "screen_sync" to Mode.ASK)

    /** Features where "Ask" means ask for EVERY request (with what is being requested), not once per connection:
     *  sending a message or placing a call costs money and can't be undone, and a yes for one file is not a yes for
     *  the next. */
    val ASK_EVERY_TIME = setOf("sms_send", "call_dial", "hotspot", "files_download", "files_upload")

    /** PC->phone messages that need no permission: housekeeping, replies to what this phone asked, stopping, and
     *  `relay.config`, which is only a proposal the owner has to approve. A type that is neither here nor mapped by
     *  [featureFor] has no rule and is refused. */
    val EXEMPT = setOf("ping", "pong", "session.end", "link.disconnect", "identity.rotate", "identity.rotated",
        "permission.denied", "file.accept", "file.reject", "file.cancel", "file.done", "relay.config",
        "mirror.stop", "webcam.stop", "sync.command", "sync.ack", "pc.clipboard", "pc.permissions", "pc.screen_frame") +
        PanelCatalog.TAB_REPLIES

    fun hasRule(type: String) = type in EXEMPT || featureFor(type) != null

    /** Which feature a PC->phone message belongs to (null = housekeeping or a reply, needs no permission). */
    fun featureFor(type: String): String? = when {
        type == "device.info_request" -> "device_status"
        type == "files.list" -> "files_browse"
        type == "files.get" -> "files_download"
        type == "file.offer" -> "files_upload"
        type.startsWith("photos.") -> "photos"
        type == "notifications.sync" -> "notifications"
        type == "notification.action" -> "notification_actions"
        type == "sms.send" || type == "sms.send_mms" -> "sms_send"
        type.startsWith("sms.") -> "sms"
        type == "call.dial" -> "call_dial"
        type == "calls.history_request" || type == "contacts.list_request" || type == "call.action" -> "calls"
        type == "clipboard.update" -> "clipboard"
        // Stopping a stream only takes access away, so it is never blocked and never prompts.
        type == "mirror.stop" || type == "webcam.stop" -> null
        type == "hotspot.request" -> "hotspot"
        type == "mirror.start" || type.startsWith("webcam.") -> "screen"
        type == "mirror.input" || type == "screen.state_request" ||
            type in setOf("wake", "unlock", "lock", "volume_up", "volume_down", "volume_mute", "copy") -> "remote_control"
        type.startsWith("apps.") -> "apps"
        else -> null
    }

    /** The permission covering message and call data this phone sends the PC, by itself or in answer (null: not covered
     *  here; notifications and the clipboard have their own checks). `sms.sent` is not listed: after a text the PC sent it
     *  only repeats the number the PC gave. */
    fun sharedFeature(type: String): String? = when (type) {
        "sms.new", "sms.thread_list", "sms.thread_messages" -> "sms"
        "call.ringing", "call.state", "calls.history", "contacts.list" -> "calls"
        "device.info", "screen.state", "volume.state" -> "device_status"
        else -> null
    }

    /** False when nothing of a permission may leave the phone, pushed or already being answered: it is Deny, or it is Ask
     *  and the user refused its prompt ([answer], for this connection). An unanswered Ask doesn't stop what is pushed. */
    fun mayShare(mode: Mode, answer: Boolean?, needsYes: Boolean = false) =
        mode == Mode.ALLOW || (mode == Mode.ASK && if (needsYes) answer == true else answer != false)

    /** Shared only after a yes: for these, a question nobody has answered sends nothing. */
    val NEEDS_YES = setOf("device_status", "sms", "calls", "clipboard", "notifications")

    /** Whether the PC may act on a notification: only on one it was actually sent and that may still be shared; replying
     *  or pressing its buttons only if those were sent too (they aren't when its text is hidden). */
    fun mayActOnNotification(action: String, sent: Boolean, withButtons: Boolean, shareable: Boolean) =
        sent && shareable && (action == "dismiss" || action == "open" || withButtons)

    private fun prefs(ctx: Context) = ctx.applicationContext.getSharedPreferences("pc_access", Context.MODE_PRIVATE)

    fun mode(ctx: Context, feature: String): Mode = resolve(feature) { stored(ctx, it) }

    /** The mode in force, given what the owner has chosen ([chosen]: null where nothing was). A Deny made before a
     *  permission was split off still counts for the parts of it; an older Allow or Ask makes each part start at Ask,
     *  so nothing is allowed that wasn't allowed under its own name. */
    fun resolve(feature: String, chosen: (String) -> Mode?): Mode {
        chosen(feature)?.let { return it }
        if (feature in FILE_FEATURES && chosen("files") == Mode.DENY) return Mode.DENY   // else the default: Ask
        if (feature == "notification_actions" && chosen("notifications") == Mode.DENY) return Mode.DENY
        // The hotspot was part of remote control until 1.5.0: a Deny there stays a Deny.
        if (feature == "hotspot" && chosen("remote_control") == Mode.DENY) return Mode.DENY
        return DEFAULTS[feature] ?: Mode.DENY   // a name nothing knows is never allowed
    }

    /** What to store when [feature] is set. For a file permission all three are written, and "files" gets the strictest
     *  of them, so an older PhoneBridge installed over this one reads nothing more generous than was chosen. */
    fun changes(feature: String, mode: Mode, chosen: (String) -> Mode?): Map<String, Mode> {
        if (feature !in FILE_FEATURES) return mapOf(feature to mode)
        val all = FILE_FEATURES.associateWith { if (it == feature) mode else resolve(it, chosen) }
        return all + ("files" to all.values.maxByOrNull { it.ordinal }!!)
    }

    private fun stored(ctx: Context, feature: String): Mode? =
        prefs(ctx).getString(feature, null)?.let { runCatching { Mode.valueOf(it) }.getOrDefault(Mode.DENY) }

    /** Rewrites older settings into explicit ones, once (see [PermissionSetup.migrate]). */
    @Synchronized
    fun migrate(ctx: Context) {
        val app = ctx.applicationContext
        val privacy = app.getSharedPreferences("privacy", Context.MODE_PRIVATE)
        val sync = app.getSharedPreferences("screensync", Context.MODE_PRIVATE)
        val store = object : PermissionSetup.Store {
            override fun schema() = prefs(app).getInt("perm_schema", 0)
            override fun mode(permission: String) = stored(app, permission)?.name
            // commit(), not apply(): the version mark must not reach the disk before what it vouches for.
            override fun setMode(permission: String, mode: String) { prefs(app).edit().putString(permission, mode).commit() }
            override fun push(name: String) = if (privacy.contains(name)) privacy.getBoolean(name, false) else null
            override fun setPush(name: String, on: Boolean) { privacy.edit().putBoolean(name, on).commit() }
            override fun setSchema(version: Int) { prefs(app).edit().putInt("perm_schema", version).commit() }
        }
        val refused = !sync.getBoolean("auto_app_sync", true) || !sync.getBoolean("auto_screen_off", true) ||
            sync.getString("smart_mode", null) == "disabled"
        PermissionSetup.migrate(store, FEATURES.keys.toList(),
            { feature, chosen -> resolve(feature) { name -> chosen(name)?.let { Mode.valueOf(it) } }.name }, refused)
    }

    /** True until the owner has saved the choices screen once. */
    fun choicesPending(ctx: Context) = !prefs(ctx).getBoolean("choices_saved", false)
    fun setChoicesSaved(ctx: Context) { prefs(ctx).edit().putBoolean("choices_saved", true).apply() }

    fun setMode(ctx: Context, feature: String, mode: Mode) {
        val edit = prefs(ctx).edit()
        for ((key, value) in changes(feature, mode) { stored(ctx, it) }) edit.putString(key, value.name)
        edit.apply()
        PhoneAudit.log(ctx, "permission.changed", "feature" to feature, "mode" to mode.name.lowercase())
        BridgeService.instance?.forgetAnswers(feature)   // an earlier "yes" to Ask doesn't outlive a change
        if (mode == Mode.DENY) BridgeService.instance?.onWithdrawn(feature)
    }

    /** What "Ask" remembers about each connection: an answer the user gave, yes or no, holds until it ends. Nothing is
     *  remembered for [ASK_EVERY_TIME] features, or when nobody answered. */
    class SessionAnswers {
        private val answers = ConcurrentHashMap<String, Boolean>()
        fun get(sessionId: String, feature: String): Boolean? = answers["$sessionId/$feature"]
        fun forget(feature: String) { answers.keys.removeAll { it.endsWith("/$feature") } }
        fun record(sessionId: String, feature: String, answer: Boolean?) {
            if (answer != null && feature !in ASK_EVERY_TIME) answers["$sessionId/$feature"] = answer
        }
    }

    /** Requests that only read something and that the PC sends in bursts (history and contacts together, say). While the
     *  prompt for their permission is open they wait for its answer. Nothing else does: input, calls, messages and other
     *  actions must not run later than the user expects, and are refused until there is an answer. */
    private val CAN_WAIT = setOf("sms.list_threads", "sms.get_thread", "calls.history_request", "contacts.list_request",
        "notifications.sync", "photos.list", "files.list", "apps.list_request", "device.info_request")

    fun canWait(type: String) = type in CAN_WAIT

    /** The requests waiting for one open prompt, per key (connection and permission). */
    class Waiting<T>(private val limit: Int = 16) {
        private val held = HashMap<String, MutableList<T>>()
        /** A prompt for [key] is about to be shown. */
        @Synchronized fun open(key: String) { held.getOrPut(key) { mutableListOf() } }
        @Synchronized fun isOpen(key: String) = key in held
        /** False if no prompt for [key] is open, or too many requests are waiting for it already. */
        @Synchronized fun hold(key: String, item: T): Boolean {
            val list = held[key] ?: return false
            if (list.size >= limit) return false
            return list.add(item)
        }
        /** The prompt is over: what waited for it, oldest first. */
        @Synchronized fun close(key: String): List<T> = held.remove(key) ?: emptyList()
    }

    /** The `permission.denied` payload for a request: names it by the ids the PC chose (never its content), so the PC
     *  knows which of its requests failed. */
    fun denial(feature: String, type: String, p: JSONObject): JSONObject {
        val out = JSONObject().put("feature", feature).put("type", type)
        for (id in listOf("transfer_id", "request_id", "path")) if (p.has(id)) out.put(id, p.optString(id))
        return out
    }

    // ---- "Ask": a notification with Allow / Deny, answered through PcAccessReceiver
    private const val ASK_MILLIS = 45_000L
    val prompts = PendingPrompts { android.os.SystemClock.elapsedRealtime() }
    private const val ACTION = "dev.phonebridge.PC_ACCESS_ANSWER"

    private val requestSeq = java.util.concurrent.atomic.AtomicInteger()

    /** Describes WHAT is being requested for the prompt (a recipient or number, never a message body). */
    fun describe(type: String, p: JSONObject): String = oneLine(detailOf(type, p))

    /** The words come from the PC: no line breaks or text-direction marks that could rewrite the question around them. */
    private fun oneLine(s: String) =
        s.filter { !it.isISOControl() && Character.getType(it).toByte() !in
            setOf(Character.FORMAT, Character.LINE_SEPARATOR, Character.PARAGRAPH_SEPARATOR) }

    private fun detailOf(type: String, p: JSONObject): String {
        fun q(s: String) = PromptText.quoted(s)
        return when (type) {
            "sms.send" -> "to ${q(p.optString("number"))}"
            "sms.send_mms" -> "to " + q(p.optJSONArray("numbers")?.let { a -> (0 until a.length()).joinToString(", ") { a.optString(it) } }
                ?: p.optString("number"))
            "call.dial" -> "to ${q(p.optString("number"))}"
            "files.list" -> "folder ${q("/" + p.optString("path").trimStart('/'))}"
            "files.get" -> q(p.optString("path"))
            "file.offer" -> q(p.optString("filename")) + " (${p.optLong("size")} bytes) into Download/PhoneBridge" +
                p.optString("dest_path").trim('/').let { if (it.isEmpty()) "" else ", folder ${q(it)}" }
            "apps.launch" -> q(p.optString("pkg"))
            "webcam.start" -> "${q(p.optString("facing", "back").take(8))} camera"
            else -> ""
        }
    }

    /** Blocks (never call on the connection's reader thread) until the user answers or 45 s pass. Returns the answer,
     *  or null if there was none; only `true` allows anything. */
    fun ask(ctx: Context, feature: String, detail: String = ""): Boolean? {
        // Per-request features get their own prompt every time; others share one prompt per feature.
        val key = if (feature in ASK_EVERY_TIME) "$feature#${requestSeq.incrementAndGet()}" else feature
        val prompt = prompts.open(key, feature, detail, ASK_MILLIS) ?: run {
            PhoneAudit.log(ctx.applicationContext, "access.throttled", "feature" to feature)
            return null   // just refused, or too many questions open: no answer, so nothing is done
        }
        val app = ctx.applicationContext
        val nm = app.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        fun action(allow: Boolean) = PendingIntent.getBroadcast(
            app, key.hashCode() * 2 + (if (allow) 1 else 0),
            Intent(app, PcAccessReceiver::class.java).setAction(ACTION).putExtra("feature", key).putExtra("allow", allow),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val label = FEATURES[feature] ?: feature
        fun button(title: String, allow: Boolean) = Notification.Action.Builder(null, title, action(allow)).apply {
            // Allowing from a locked screen needs the owner to unlock first (Android 12+).
            if (allow && android.os.Build.VERSION.SDK_INT >= 31) setAuthenticationRequired(true)
        }.build()
        val notification = Notification.Builder(app, BridgeService.CHANNEL_ALERTS)
            .setSmallIcon(android.R.drawable.ic_lock_lock)
            .setContentTitle(if (feature in ASK_EVERY_TIME) "Allow the PC to do this? ($label $detail)".trim() else "Allow the PC to use “$label”?")
            .setContentText(if (!PromptText.allowOnNotification(android.os.Build.VERSION.SDK_INT)) "Tap to open PhoneBridge and answer."
                            else if (feature in ASK_EVERY_TIME) "Your paired PC is asking. You will be asked again next time."
                            else "Your paired PC is asking. This lasts until it disconnects.")
            .setAutoCancel(true)
            // Opens the app, where the same question is shown in full. Marked automatic so the PC isn't told to open.
            .setContentIntent(PendingIntent.getActivity(app, 0,
                Intent(app, MainActivity::class.java).putExtra(MainActivity.EXTRA_ORIGIN, "auto"),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT))
            .setVisibility(Notification.VISIBILITY_PRIVATE)
            // Below Android 12 a notification button works on a locked screen, so Allow is only in the app there.
            .apply { if (PromptText.allowOnNotification(android.os.Build.VERSION.SDK_INT)) addAction(button("Allow", true)) }
            .addAction(button("Deny", false))
            .build()
        val id = 7000 + (key.hashCode() and 0xfff)
        nm.notify(id, notification)
        PhoneAudit.log(app, "access.asked", "feature" to feature)
        var result: Boolean? = null
        return try {
            result = prompt.answer.get(maxOf(0L, prompt.deadline - android.os.SystemClock.elapsedRealtime()), TimeUnit.MILLISECONDS)
            result
        } catch (_: Exception) {
            null
        } finally {
            prompts.close(prompt)
            nm.cancel(id)
            PhoneAudit.log(app, "access.answered", "feature" to feature,
                "answer" to when (result) { true -> "allowed"; false -> "denied"; null -> "none" })
        }
    }

    fun isPending(feature: String) = prompts.isOpen(feature)

    fun answer(key: String, allow: Boolean) { prompts.answer(key, allow) }
}

class PcAccessReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val feature = intent.getStringExtra("feature") ?: return
        PcAccess.answer(feature, intent.getBooleanExtra("allow", false))
    }
}
