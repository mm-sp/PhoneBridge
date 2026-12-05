
import dev.phonebridge.*
import org.json.JSONObject

fun check(label: String, ok: Boolean) = println((if (ok) "  ok   " else "  FAIL ") + label)

class Fake(var sync: ScreenGate = ScreenGate.ALLOW, var screen: ScreenGate = ScreenGate.ALLOW,
           var prefs: ScreenSettings = ScreenSettings(true, "automatic", true), var askedHere: Boolean = false) : ScreenPorts {
    val calls = ArrayList<String>()
    val asked = ArrayList<String>()
    override fun gate(feature: String) = if (feature == "screen_sync") sync else screen
    override fun ask(feature: String) { asked.add(feature) }
    override fun settings() = prefs
    override fun takeAskedHere() = askedHere.also { askedHere = false }
    override fun openApp(command: SyncCommand): Pair<Boolean, String> { calls.add("open"); return true to "launched" }
    override fun requestMirror() { calls.add("mirror") }
    override fun stopMirror() { calls.add("stop") }
    override fun blank(performed: Boolean): Boolean { calls.add("blank"); return true }
    override fun restore(why: String) { calls.add("restore") }
    override fun contentProbe(): Boolean { calls.add("probe"); return true }
    override fun tellPcDisplayOn() { calls.add("pcOn") }
    override fun peerStatus(args: JSONObject) { calls.add("status") }
    override fun changed() {}
}

fun cmd(c: Cmd, args: JSONObject = JSONObject(), origin: Origin = Origin.USER) = SyncWire.make(c, "a".repeat(16), origin, args)

fun active(): SyncStateMachine = SyncStateMachine().also {
    it.transition(SyncState.MIRROR_STARTING); it.transition(SyncState.MIRROR_ACTIVE)
}

fun run(f: Fake, c: SyncCommand, sm: SyncStateMachine = SyncStateMachine()) = RemoteScreenExecutor(f, sm).execute(c)

fun main() {
    for (gate in listOf(ScreenGate.DENY, ScreenGate.ASK)) {
        for (c in listOf(Cmd.OPEN_PHONE_BRIDGE, Cmd.START_MIRRORING)) {
            val f = Fake(sync = gate)
            val r = run(f, cmd(c))
            check("$gate: $c does nothing, whatever origin it claims", !r.first && f.calls.isEmpty())
            check("$gate: $c asks only when undecided", f.asked == (if (gate == ScreenGate.ASK) listOf("screen_sync") else emptyList()))
        }
        val sm = active()
        val f = Fake(sync = gate)
        val r = run(f, cmd(Cmd.DISPLAY_OFF), sm)
        check("$gate: the display is not turned off", r.second == "refused_by_phone_setting" && "blank" !in f.calls && sm.state == SyncState.MIRROR_ACTIVE)
        val g = Fake(sync = gate)
        run(g, cmd(Cmd.DISPLAY_OFF, JSONObject().put("performed", true)), active())
        check("$gate: a panel the PC already switched off is restored", g.calls == listOf("restore", "pcOn"))
    }
    Fake(screen = ScreenGate.DENY).let { check("screen Deny blocks a sync start", !run(it, cmd(Cmd.START_MIRRORING)).first && it.calls.isEmpty()) }
    Fake(screen = ScreenGate.DENY).let { run(it, cmd(Cmd.DISPLAY_OFF), active()); check("screen Deny blocks display off", "blank" !in it.calls) }
    Fake(prefs = ScreenSettings(false, "automatic", true)).let { check("auto app sync off refuses a start", run(it, cmd(Cmd.START_MIRRORING)).second == "sync_disabled" && it.calls.isEmpty()) }
    Fake(prefs = ScreenSettings(true, "disabled", true)).let { run(it, cmd(Cmd.DISPLAY_OFF), active()); check("the keep-display-on setting wins over Allow", "blank" !in it.calls) }
    Fake().let { check("allowed: mirroring starts", run(it, cmd(Cmd.START_MIRRORING)).second == "starting" && it.calls == listOf("mirror")) }
    Fake().let { val sm = active(); check("allowed: the display goes off", run(it, cmd(Cmd.DISPLAY_OFF), sm).second == "dimmed" && sm.state == SyncState.DISPLAY_OFF) }
    Fake(sync = ScreenGate.ASK, askedHere = true).let { run(it, cmd(Cmd.DISPLAY_OFF), active()); check("the owner's own button on the phone needs no prompt", "blank" in it.calls && it.asked.isEmpty()) }
    Fake(sync = ScreenGate.DENY, askedHere = true).let { run(it, cmd(Cmd.DISPLAY_OFF), active()); check("Deny holds even then", "blank" !in it.calls) }
    for (c in listOf(Cmd.STOP_MIRRORING, Cmd.DISPLAY_ON)) Fake(sync = ScreenGate.DENY, screen = ScreenGate.DENY).let {
        check("$c is never refused", run(it, cmd(c)).first && "restore" in it.calls && it.asked.isEmpty())
    }
    for (c in listOf(Cmd.CONNECTION_STATUS, Cmd.MIRROR_READY)) Fake(sync = ScreenGate.ASK, screen = ScreenGate.ASK).let {
        val sm = SyncStateMachine()
        run(it, cmd(c, JSONObject().put("fps", 30).put("app_open", true)), sm)
        check("$c never prompts and only reports", it.asked.isEmpty() && it.calls == listOf("status") && sm.state == SyncState.DISCONNECTED)
    }
    for (gate in listOf(ScreenGate.DENY, ScreenGate.ASK)) Fake(sync = gate).let {
        val r = run(it, cmd(Cmd.CONNECTION_STATUS, JSONObject().put("probe_content", true)))
        check("$gate: the content probe is neither drawn nor asked about", r.second == "probe_denied" && "probe" !in it.calls && it.asked.isEmpty())
    }
    Fake().let { check("allowed: the probe is drawn", run(it, cmd(Cmd.CONNECTION_STATUS, JSONObject().put("probe_content", true))).second == "probing") }
}
