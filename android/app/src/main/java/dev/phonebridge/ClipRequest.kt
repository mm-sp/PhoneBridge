package dev.phonebridge

/**
 * The one "Get PC clipboard" request that may be waiting for its answer. A reply counts only if it names this request,
 * arrived over the connection it was sent on, in time, and for the first time; everything else is dropped.
 * Pure Kotlin: tests/test_android_clip_request.py runs it on the JVM.
 */
class ClipRequest(private val newId: () -> String, private val now: () -> Long) {
    private var id: String? = null
    private var link: Any? = null
    private var until = 0L

    /** The id to send, or null while an earlier request over this connection is still waiting. */
    @Synchronized fun begin(over: Any): String? {
        if (id != null && link === over && now() < until) return null
        return newId().also { id = it; link = over; until = now() + TIMEOUT_MS }
    }

    /** True exactly once, for the reply this phone is waiting for. */
    @Synchronized fun take(replyId: String, over: Any): Boolean {
        if (id == null || replyId != id || link !== over || now() >= until) return false
        id = null
        link = null
        return true
    }

    companion object {
        const val TIMEOUT_MS = 30_000L
        const val MAX_CHARS = 256 * 1024
    }
}
