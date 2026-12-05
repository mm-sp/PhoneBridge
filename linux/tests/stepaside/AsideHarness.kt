import dev.phonebridge.StepAside

fun check(label: String, ok: Boolean) = println("  ${if (ok) "ok  " else "FAIL"} $label")

fun main() {
    var now = 50_000L
    val a = StepAside { now }
    check("nothing is held at the start", a.remainingMs() == 0L)
    check("a request holds the phone off for exactly 600 s", a.requested() && a.remainingMs() == 600_000L)
    now += 100_000
    check("test_repeated_link_disconnect_does_not_extend_backoff: a second request moves nothing",
        !a.requested() && a.remainingMs() == 500_000L)
    now += 499_999
    check("still held just before the end", a.remainingMs() == 1L)
    now += 1
    check("test_link_disconnect_backoff_expires: it ends by itself", a.remainingMs() == 0L && a.requested())
    a.clear()
    check("test_backoff_cleared_by_local_connect: the owner can end it at once", a.remainingMs() == 0L)
    a.requested()
    check("test_backoff_not_persisted_across_restart: a new service starts free", StepAside { now }.remainingMs() == 0L)
}
