import dev.phonebridge.RateLimiter
import dev.phonebridge.SecureSession

private fun check(label: String, ok: Boolean) = println("${if (ok) "ok " else "FAIL"} $label")

fun main() {
    check("requires_pending_and_generation|the next generation with nothing pending is taken",
        RateLimiter.rekeyRefusal(1, 0, false, null) == null)
    check("requires_pending_and_generation|refused while one is pending", RateLimiter.rekeyRefusal(1, 0, true, null) != null)
    check("requires_pending_and_generation|refused for any other generation",
        listOf(-1, 0, 2, 7).all { RateLimiter.rekeyRefusal(it, 0, false, null) != null })
    check("frequency_limited|refused within 30 s of the last", RateLimiter.rekeyRefusal(2, 1, false, 29_999) != null)
    check("frequency_limited|taken after 30 s", RateLimiter.rekeyRefusal(2, 1, false, 30_000) == null)
    val session = SecureSession.Session(ByteArray(32) { 1 }, "s")
    val refused = runCatching { session.commitRecv() }.isFailure
    check("stray_done|rekey.done without a rekey is refused", refused)
    check("stray_done|and changes nothing", session.generation == 0 && !session.rekeyPending)
}
