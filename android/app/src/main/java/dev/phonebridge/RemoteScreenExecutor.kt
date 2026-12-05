package dev.phonebridge

/*
 * Every action a PC's `sync.command` can take on this phone goes through here. No Android classes: the phone's effects
 * are the ports below, so the rules are tested on a plain JVM (linux/tests/test_android_screen_executor.py).
 */

/** What the owner's permission says now: carry it out, refuse it, or nothing until they have been asked. */
enum class ScreenGate { ALLOW, DENY, ASK }

data class ScreenSettings(val autoAppSync: Boolean, val smartMode: String, val autoScreenOff: Boolean)

interface ScreenPorts {
    fun gate(feature: String): ScreenGate
    /** Raise the owner's prompt. Must not block: the command that caused it is not carried out later. */
    fun ask(feature: String)
    fun settings(): ScreenSettings
    /** True once if the owner pressed "screen off" on this phone just now. */
    fun takeAskedHere(): Boolean
    fun openApp(command: SyncCommand): Pair<Boolean, String>
    fun requestMirror()
    fun stopMirror()
    /** [performed]: the PC already switched the panel off and this only records it; else dim. False if neither can be. */
    fun blank(performed: Boolean): Boolean
    fun restore(why: String)
    fun contentProbe(): Boolean
    fun tellPcDisplayOn()
    /** Status fields for the dashboard only. Nothing that arrives here may do anything else. */
    fun peerStatus(args: org.json.JSONObject)
    fun changed()
}

class RemoteScreenExecutor(private val ports: ScreenPorts, private val sm: SyncStateMachine) {
    companion object {
        const val PERMISSION = "screen_sync"
    }

    /** The refusal for [feature] (asking the owner if nothing is decided), or null when it may go ahead. */
    private fun refusal(feature: String): Pair<Boolean, String>? = when (ports.gate(feature)) {
        ScreenGate.ALLOW -> null
        ScreenGate.DENY -> false to "permission_denied"
        ScreenGate.ASK -> { ports.ask(feature); false to "awaiting_permission" }
    }

    /** -> (ok, result) for the acknowledgement. The sender's `origin` grants nothing. */
    fun execute(c: SyncCommand): Pair<Boolean, String> = when (c.cmd) {
        Cmd.OPEN_PHONE_BRIDGE -> refusal(PERMISSION) ?: ports.openApp(c)
        Cmd.START_MIRRORING -> start()
        // Stopping and turning the display back on only give something back: never refused.
        Cmd.STOP_MIRRORING -> { ports.stopMirror(); ports.restore("PC stopped mirroring"); true to "stopping" }
        Cmd.DISPLAY_ON -> {
            ports.restore("PC asked for the display")
            if (sm.state == SyncState.DISPLAY_OFF) sm.transition(SyncState.MIRROR_ACTIVE, "display on")
            ports.changed()
            true to "on"
        }
        Cmd.DISPLAY_OFF -> displayOff(c.args.optBoolean("performed", false))
        Cmd.MIRROR_READY -> {
            if (sm.state == SyncState.MIRROR_STARTING) sm.transition(SyncState.MIRROR_ACTIVE, "PC confirmed frames")
            ports.peerStatus(c.args)
            ports.changed()
            true to "ok"
        }
        Cmd.CONNECTION_STATUS -> status(c)
        Cmd.OPEN_PHONE_BRIDGE_VIEWER -> false to "not_allowed_here"
    }

    private fun start(): Pair<Boolean, String> {
        if (!ScreenPolicy.mayStart(ports.settings().autoAppSync)) return true to "sync_disabled"
        refusal(PERMISSION)?.let { return it }
        if (sm.state in SyncStateMachine.MIRRORING) return true to "already_active"
        // The "screen" permission applies to this route too. With "Ask", the mirror.start the PC sends alongside
        // raises the prompt and starts the capture once allowed.
        return when (ports.gate("screen")) {
            ScreenGate.DENY -> false to "permission_denied"
            ScreenGate.ASK -> true to "awaiting_permission"
            ScreenGate.ALLOW -> { ports.requestMirror(); true to "starting" }
        }
    }

    private fun displayOff(performed: Boolean): Pair<Boolean, String> {
        if (sm.state != SyncState.MIRROR_ACTIVE && sm.state != SyncState.DISPLAY_OFF) return false to "not_mirroring"
        val askedHere = ports.takeAskedHere()
        val s = ports.settings()
        val gate = ports.gate(PERMISSION)
        val permitted = gate != ScreenGate.DENY && ports.gate("screen") != ScreenGate.DENY && (gate == ScreenGate.ALLOW || askedHere)
        if (!permitted || !ScreenPolicy.mayBlank(s.smartMode, s.autoScreenOff, askedHere)) {
            if (gate == ScreenGate.ASK && !askedHere) ports.ask(PERMISSION)
            // The PC may already have switched the panel off by itself: undo that, and ask it to.
            if (performed) { ports.restore("the phone did not allow the display to be turned off"); ports.tellPcDisplayOn() }
            return true to "refused_by_phone_setting"
        }
        if (!ports.blank(performed)) return false to "dim_unavailable"
        sm.transition(SyncState.DISPLAY_OFF, if (performed) "panel off (adb on PC)" else "dimmed")
        ports.changed()
        return true to if (performed) "off" else "dimmed"
    }

    private fun status(c: SyncCommand): Pair<Boolean, String> {
        ports.peerStatus(c.args)
        ports.changed()
        if (!c.args.optBoolean("probe_content", false)) return true to "ok"
        // Drawing the probe is an action, not status: it needs the permission, and never raises a prompt.
        if (ports.gate(PERMISSION) != ScreenGate.ALLOW) return true to "probe_denied"
        return true to if (ports.contentProbe()) "probing" else "probe_unavailable"
    }
}
