import dev.phonebridge.HotspotPolicy as H

fun check(label: String, ok: Boolean) = println("  ${if (ok) "ok " else "FAIL"} $label")

fun main() {
    check("the three actions are understood", H.ACTIONS.all { H.action(it) == it })
    for (bad in listOf<Any?>("bogus", "", "START_LOCAL", "status ", null, 5, true, "x".repeat(100_000)))
        check("'${bad.toString().take(12)}' does nothing", H.action(bad) == null && H.needsPermission(bad))
    check("only stopping is free", !H.needsPermission("stop_local") && H.needsPermission("start_local")
          && H.needsPermission("open_settings"))
    val a = Any()
    check("credentials go to the connection that asked, while allowed", H.mayShare(a, a, false))
    check("not to a newer connection, after the link ended, or once denied",
          !H.mayShare(a, Any(), false) && !H.mayShare(a, null, false) && !H.mayShare(null, null, false) && !H.mayShare(a, a, true))
}
