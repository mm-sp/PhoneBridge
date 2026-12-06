package dev.phonebridge

import java.security.SecureRandom

/**
 * Which request a reply answers (protocol v5, protocol/PROTOCOL.md section 1j). A request carries `req`, a random id;
 * its reply carries `re`. One instance belongs to one connection. Mirrors linux/phonebridge/correlation.py. No Android
 * classes: also run on a plain JVM by the tests.
 */
class Correlation(private val clock: () -> Long = { System.nanoTime() / 1_000_000 }) {
    private val out = LinkedHashMap<String, Pair<String, Long>>()   // id -> (request type, expiry in ms)
    private val seen = LinkedHashSet<String>()                      // request ids the PC has used on this connection
    private val answered = LinkedHashSet<String>()                  // ids already answered: a second copy is a duplicate

    /** The `req` for a message about to be sent, or null if it expects no reply. */
    @Synchronized
    fun outgoing(type: String): String? {
        if (type !in REQUESTS) return null
        val now = clock()
        out.values.removeAll { it.second <= now }
        while (out.size >= MAX_OUTSTANDING) out.remove(out.keys.first())
        val id = newId()
        out[id] = type to now + TTL_MS
        return id
    }

    /** True if [type], answering [re], is the reply to a `pcfiles.get` or other request still outstanding. */
    @Synchronized
    fun answers(re: String?, type: String): Boolean {
        val entry = out[re ?: return false] ?: return false
        return entry.second > clock() && type in REQUESTS.getValue(entry.first)
    }

    /** Drops what still waits for an answer to these requests (their permission was revoked). A later reply is unsolicited. */
    @Synchronized
    fun forget(requestTypes: Set<String>): Int {
        val gone = out.filterValues { it.first in requestTypes }.keys.toList()
        gone.forEach { out.remove(it) }
        return gone.size
    }

    /** Null if the message may be handled, else why not. [req] and [re] are empty strings or null when absent. */
    @Synchronized
    fun incoming(type: String, req: String?, re: String?): String? {
        if (req != null) {
            if (!ID.matches(req)) return "invalid"
            if (req in seen) return "duplicate"
            if (seen.size >= MAX_SEEN) seen.remove(seen.first())
            seen.add(req)
        }
        if (re == null) return if (type in ONLY_REPLIES) "unsolicited" else null
        val entry = out[re] ?: return if (re in answered) "duplicate" else "unsolicited"
        if (entry.second <= clock()) { out.remove(re); return "expired" }
        if (type !in REQUESTS.getValue(entry.first) && type !in REFUSALS) return "mismatch"
        out.remove(re)
        if (answered.size >= MAX_SEEN) answered.remove(answered.first())
        answered.add(re)
        return null
    }

    companion object {
        private const val TTL_MS = 120_000L
        private const val MAX_OUTSTANDING = 256
        private const val MAX_SEEN = 4096
        private val ID = Regex("[A-Za-z0-9_-]{16,32}")
        private val random = SecureRandom()

        /** What the phone asks the PC for -> the reply types that may answer it. */
        val REQUESTS = mapOf(
            "pc.info_request" to setOf("pc.info"),
            "pc.ports_request" to setOf("pc.ports"),
            "pc.servers_request" to setOf("pc.servers"),
            "pc.server_action" to setOf("pc.servers", "pc.status"),
            "pc.apps_request" to setOf("pc.apps"),
            "pcfiles.list" to setOf("pc.files"),
            "pcfiles.get" to setOf("file.offer", "pc.status"),
            "pc.clipboard_get" to setOf("pc.clipboard"),
        )
        private val REFUSALS = setOf("permission.denied", "error", "file.reject", "pc.status")

        /** Replies the phone never takes without having asked. */
        private val ONLY_REPLIES = setOf("pc.info", "pc.ports", "pc.servers", "pc.apps", "pc.files", "pc.clipboard")

        private fun newId(): String {
            val b = ByteArray(16).also { random.nextBytes(it) }
            return java.util.Base64.getUrlEncoder().withoutPadding().encodeToString(b)
        }
    }
}
