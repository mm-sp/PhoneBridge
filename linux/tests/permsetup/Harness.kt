
import dev.phonebridge.PermissionSetup

fun check(label: String, ok: Boolean) = println((if (ok) "  ok   " else "  FAIL ") + label)

class Fake(start: Map<String, String> = emptyMap(), pushes: Map<String, Boolean> = emptyMap(), var version: Int = 0,
           var stopAfter: Int = Int.MAX_VALUE) : PermissionSetup.Store {
    val modes = HashMap(start)
    val switches = HashMap(pushes)
    private fun write(f: () -> Unit) { if (stopAfter-- <= 0) throw RuntimeException("killed"); f() }
    override fun schema() = version
    override fun mode(permission: String) = modes[permission]
    override fun setMode(permission: String, mode: String) = write { modes[permission] = mode }
    override fun push(name: String) = switches[name]
    override fun setPush(name: String, on: Boolean) = write { switches[name] = on }
    override fun setSchema(version: Int) = write { this.version = version }
}

/** The PERMS line (permission ids) and the resolve rule come from the arguments the Python test passes in. */
fun main(args: Array<String>) {
    val perms = args[0].split(",")
    // the same shape as PcAccess.resolve: chosen, else a refusal carried over from what it was split from, else Ask
    val resolve = { p: String, chosen: (String) -> String? ->
        chosen(p) ?: if (p.startsWith("files_") && chosen("files") == "DENY") "DENY" else if (p == "device_info") "DENY" else if (p == "webcam" && chosen("screen") == "DENY") "DENY" else "ASK"
    }
    fun run(f: Fake, refused: Boolean = false) = PermissionSetup.migrate(f, perms, resolve, refused)

    val fresh = Fake()
    run(fresh)
    check("fresh: every permission is written and none is Always", fresh.modes.keys == perms.toSet() && "ALLOW" !in fresh.modes.values)
    check("fresh: both sharing switches are off", fresh.switches == mapOf("notif_enabled" to false, "clip_enabled" to false))
    check("fresh: the version is marked", fresh.version == PermissionSetup.SCHEMA)
    for (m in listOf("ALLOW", "ASK", "DENY")) {
        val f = Fake(perms.associateWith { m }, mapOf("notif_enabled" to true, "clip_enabled" to false))
        run(f)
        check("upgrade: explicit $m and the switches are kept", f.modes.values.all { it == m } && f.switches["notif_enabled"] == true && f.switches["clip_enabled"] == false)
    }
    val denied = Fake(mapOf("files" to "DENY"))
    run(denied)
    check("upgrade: an old files refusal covers all three parts", listOf("files_browse", "files_download", "files_upload").all { denied.modes[it] == "DENY" })
    val allowed = Fake(mapOf("files" to "ALLOW"))
    run(allowed)
    check("upgrade: an old files Allow widens nothing", listOf("files_browse", "files_download", "files_upload").all { allowed.modes[it] == "ASK" })
    val cam = Fake(mapOf("screen" to "DENY"))
    run(cam)
    check("upgrade: a refused screen (which held the camera) leaves the camera refused", cam.modes["webcam"] == "DENY")
    val camAllowed = Fake(mapOf("screen" to "ALLOW"))
    run(camAllowed)
    check("upgrade: an allowed screen does not allow the camera", camAllowed.modes["webcam"] == "ASK")
    val sync = Fake()
    run(sync, refused = true)
    check("upgrade: screen sync switched off before stays refused", sync.modes["screen_sync"] == "DENY")
    val reference = Fake(mapOf("files" to "DENY", "photos" to "ALLOW"), mapOf("notif_enabled" to true)).also { run(it) }
    var all = true
    for (stop in 0..perms.size + 3) {
        val f = Fake(mapOf("files" to "DENY", "photos" to "ALLOW"), mapOf("notif_enabled" to true), stopAfter = stop)
        val finished = runCatching { run(f) }.isSuccess
        if (!finished && f.version != 0) all = false
        f.stopAfter = Int.MAX_VALUE
        run(f)
        if (f.modes != reference.modes || f.switches != reference.switches || f.version != PermissionSetup.SCHEMA) all = false
    }
    check("interrupted after any write: not marked done, and running again gives the same result", all)
    val again = Fake(reference.modes, reference.switches, PermissionSetup.SCHEMA)
    again.modes["photos"] = "DENY"
    run(again)
    check("a migrated install is left alone", again.modes["photos"] == "DENY" && again.modes.size == reference.modes.size)

    val choices = PermissionSetup.CHOICES
    check("every permission has a choice", perms.all { p -> choices.count { it.permission == p } == 1 })
    check("no choice names anything else or appears twice",
        choices.all { it.permission == null || it.permission in perms } && choices.map { it.id }.toSet().size == choices.size)
    check("each is explained and can be refused", choices.all { c -> c.title.isNotBlank() && c.explain.length > 20 &&
        c.options.any { it.mode == "DENY" || it.push == false } })
    check("the hotspot has no Always", choices.single { it.id == "hotspot" }.options.none { it.mode == "ALLOW" })
    check("on a fresh install nothing preselected grants", choices.all { c ->
        val o = c.options[PermissionSetup.selected(c, c.permission?.let { fresh.modes[it] }, c.push?.let { fresh.switches[it] })]
        o.mode != "ALLOW" && o.push != true })
    check("an existing Allow is preselected", choices.single { it.id == "photos" }.let { it.options[PermissionSetup.selected(it, "ALLOW", null)].mode == "ALLOW" })
}
