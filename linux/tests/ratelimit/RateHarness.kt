import dev.phonebridge.RateLimiter
import dev.phonebridge.RateLimiter.Verdict

fun check(label: String, ok: Boolean) = println("  ${if (ok) "ok  " else "FAIL"} $label")

fun main() {
    for ((name, l) in RateLimiter.TABLE) println("ROW $name ${l.sustained} ${l.windowMs} ${l.burst}")
    var now = 1_000_000L
    val r = RateLimiter({ now })
    check("the burst passes, the next is dropped",
        (1..3).all { r.check("pc", "relay.config") == Verdict.OK } && r.check("pc", "relay.config") == Verdict.DROP)
    check("another PC has its own bucket", r.check("other", "relay.config") == Verdict.OK)
    check("one drop is audited, the next within a minute is not", r.auditDue("pc", "relay.config") && !r.auditDue("pc", "relay.config"))
    now += 100_000
    check("it refills with time", r.check("pc", "relay.config") == Verdict.OK)
    check("a second rekey at once ends the session and keeps the PC out",
        r.check("pc", "rekey", "rekey") == Verdict.OK && r.check("pc", "rekey", "rekey") == Verdict.CLOSE && r.blockedFor("pc") == 60_000L)
    val f = RateLimiter({ now })
    val verdicts = ArrayList<Verdict>()
    repeat(3) { w -> repeat(30) { verdicts.add(f.check("pc", "screen.state")) }; now += 1_000 }
    check("flooding for three windows in a row ends the session", Verdict.CLOSE in verdicts)
    check("limits by message name", RateLimiter.bucketFor("webcam.start", null)?.first == "stream.start"
        && RateLimiter.bucketFor("sync.command", "MIRROR_READY")?.first == "MIRROR_READY"
        && RateLimiter.bucketFor("sync.command", "DISPLAY_ON")?.first == "sync.command"
        && RateLimiter.bucketFor("mirror.input", null) == null && RateLimiter.bucketFor("sessions", null) == null)
    check("a rekey is refused while one is pending, with a wrong generation, or too soon",
        RateLimiter.rekeyRefusal(1, 0, false, null) == null && RateLimiter.rekeyRefusal(2, 1, false, 30_000) == null
            && RateLimiter.rekeyRefusal(1, 0, true, null) != null && RateLimiter.rekeyRefusal(2, 0, false, null) != null
            && RateLimiter.rekeyRefusal(0, 0, false, null) != null && RateLimiter.rekeyRefusal(2, 1, false, 29_999) != null)
}
