package dev.phonebridge

/**
 * Per-PC message rate limits (the numbers of the security plan, section 7.7). Mirrors linux/phonebridge/security/ratelimit.py.
 * A bucket belongs to the PC, not the connection: reconnecting never refills it. No Android classes.
 */
data class Limit(val sustained: Int, val windowMs: Long, val burst: Int)

class RateLimiter(private val clock: () -> Long, private val limits: Map<String, Limit> = TABLE) {
    enum class Verdict { OK, DROP, CLOSE }

    private class Bucket(var tokens: Double, var at: Long)
    private val buckets = HashMap<String, Bucket>()
    private val dropWindows = HashMap<String, ArrayList<Long>>()
    private val audited = HashMap<String, Long>()
    private val blockedUntil = HashMap<String, Long>()

    private fun take(device: String, name: String, sub: String): Boolean {
        val limit = limits.getValue(name)
        val now = clock()
        if (buckets.size > 4096) buckets.values.removeAll { now - it.at > 900_000 }
        val b = buckets.getOrPut("$device\u0000$name\u0000$sub") { Bucket(limit.burst.toDouble(), now) }
        b.tokens = minOf(limit.burst.toDouble(), b.tokens + (now - b.at).toDouble() * limit.sustained / limit.windowMs)
        b.at = now
        if (b.tokens < 1.0) return false
        b.tokens -= 1.0
        return true
    }

    /** For a sender keeping within the other side's limit: 0 (and one is counted) when it may send now, else how long
     *  to wait before asking again. */
    @Synchronized fun delayMs(device: String, name: String): Long {
        if (take(device, name, "")) return 0
        val l = limits.getValue(name)
        return ((1.0 - buckets.getValue("$device\u0000$name\u0000").tokens) * l.windowMs / l.sustained).toLong() + 1
    }

    @Synchronized fun check(device: String, name: String, sub: String = ""): Verdict {
        if (take(device, name, sub)) return Verdict.OK
        val window = clock() / limits.getValue(name).windowMs
        val seen = dropWindows.getOrPut("$device\u0000$name") { ArrayList() }
        if (seen.isEmpty() || seen.last() != window) {
            seen.add(window)
            while (seen.size > 3) seen.removeAt(0)
        }
        if (name in CLOSE_AT_ONCE || seen == listOf(window - 2, window - 1, window)) {
            seen.clear()
            blockedUntil[device] = maxOf(blockedUntil[device] ?: 0L, clock() + QUARANTINE_MS)
            return Verdict.CLOSE
        }
        return Verdict.DROP
    }

    /** True at most once a minute per PC and limit. */
    @Synchronized fun auditDue(device: String, name: String): Boolean {
        val now = clock()
        val last = audited["$device\u0000$name"]
        if (last != null && now - last < AUDIT_EVERY_MS) return false
        audited["$device\u0000$name"] = now
        return true
    }

    /** How long this PC is still kept out after breaking a limit. */
    @Synchronized fun blockedFor(device: String): Long = maxOf(0L, (blockedUntil[device] ?: 0L) - clock())

    companion object {
        val TABLE = mapOf(
            "ping" to Limit(4, 60_000, 4), "pong" to Limit(4, 60_000, 4), "session.end" to Limit(3, 60_000, 3),
            "rekey" to Limit(1, 30_000, 1), "identity.rotate" to Limit(3, 86_400_000, 3),
            "identity.rotated" to Limit(3, 86_400_000, 3), "device.unpair" to Limit(1, 600_000, 1),
            "link.disconnect" to Limit(6, 600_000, 6), "relay.config" to Limit(6, 600_000, 3), "error" to Limit(10, 60_000, 5),
            "load.progress" to Limit(10, 1_000, 20), "device.info" to Limit(1, 10_000, 3), "screen.state" to Limit(2, 1_000, 4),
            "volume.state" to Limit(2, 1_000, 4), "hotspot.request" to Limit(6, 600_000, 3), "hotspot.state" to Limit(1, 1_000, 3),
            "stream.status" to Limit(10, 10_000, 20), "stream.start" to Limit(6, 60_000, 3), "sync.command" to Limit(10, 60_000, 5),
            "CONNECTION_STATUS" to Limit(1, 2_000, 3), "MIRROR_READY" to Limit(1, 5_000, 2), "sync.ack" to Limit(40, 60_000, 20),
            "notification" to Limit(50, 10_000, 100), "sms.new" to Limit(20, 60_000, 40), "call" to Limit(10, 10_000, 20),
            "clipboard.update" to Limit(10, 10_000, 20), "file.offer" to Limit(20, 60_000, 5),
            "file.cancel" to Limit(20, 60_000, 10), "sessions" to Limit(30, 600_000, 30), "bad_message" to Limit(20, 60_000, 20),
        )
        private val CLOSE_AT_ONCE = setOf("rekey", "bad_message")
        /** Files sent without being asked count against the PC's "file.offer" limit, so the phone paces itself a little
         *  inside it: many files then take longer instead of being refused. */
        val SEND_PACE = mapOf("file.offer" to Limit(18, 60_000, 4))
        const val QUARANTINE_MS = 60_000L
        private const val AUDIT_EVERY_MS = 60_000L

        /** (limit name, sub-key) for a message from the PC, or null if the table has no limit for it. [cmd] is a
         *  sync.command's command. */
        fun bucketFor(type: String, cmd: String?): Pair<String, String>? = when {
            type == "sync.command" -> (if (cmd == "CONNECTION_STATUS" || cmd == "MIRROR_READY") cmd else type) to ""
            type == "mirror.start" || type == "webcam.start" || type == "webcam.switch" -> "stream.start" to ""
            type != "sessions" && type != "bad_message" && type in TABLE -> type to ""
            else -> null
        }

        /** Why a rekey from the PC must not be taken, or null. [sinceLastMs] is null for the first one. */
        fun rekeyRefusal(gen: Int, current: Int, pending: Boolean, sinceLastMs: Long?): String? = when {
            pending -> "a rekey is already pending"
            gen != current + 1 -> "wrong generation"
            sinceLastMs != null && sinceLastMs < 30_000 -> "too soon after the last one"
            else -> null
        }
    }
}
