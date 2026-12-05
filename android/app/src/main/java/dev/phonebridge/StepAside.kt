package dev.phonebridge

/**
 * "Disconnect" on the PC: the phone leaves it alone for ten minutes. Held in memory only, so a restart clears it and
 * the phone can never be silenced for good by the PC; only the owner can pause it persistently. No Android classes.
 */
class StepAside(private val clock: () -> Long) {
    @Volatile private var until = 0L

    /** The PC asked. False (and nothing moves) while an earlier request is still running. */
    @Synchronized fun requested(): Boolean {
        if (remainingMs() > 0) return false
        until = clock() + DURATION_MS
        return true
    }

    fun remainingMs(): Long = maxOf(0L, until - clock())

    /** The owner tapped Connect, or paired anew. */
    @Synchronized fun clear() { until = 0 }

    companion object { const val DURATION_MS = 600_000L }
}
