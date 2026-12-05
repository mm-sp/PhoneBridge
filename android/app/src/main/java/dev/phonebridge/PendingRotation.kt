package dev.phonebridge

/**
 * The new identity key this phone has sent its PC and the PC hasn't acknowledged yet (PROTOCOL.md 1h). Held in memory
 * only. While it waits it is sent again, never replaced: the PC may already have taken it, and then repeats the
 * acknowledgement for that key alone. A replaced key would leave the phone signing with one the PC soon refuses.
 */
class PendingRotation<K : Any> {
    private var pc = ""
    private var key: K? = null
    private var sentOver: Any? = null

    /**
     * The key to send the PC [pc] over [link]: the one already waiting for that PC, else a new one. Null if the waiting
     * key has already gone over this link: its acknowledgement is still to come.
     */
    @Synchronized fun offer(pc: String, link: Any, create: () -> K): K? {
        val waiting = key.takeIf { this.pc == pc }
        if (waiting != null && sentOver === link) return null
        val offered = waiting ?: create()
        this.pc = pc
        key = offered
        sentOver = link
        return offered
    }

    /** The PC acknowledged a key. If that is the waiting one ([matches]), [install]s it; only then does it stop waiting. */
    @Synchronized fun acknowledged(matches: (K) -> Boolean, install: (K) -> Unit) {
        val waiting = key?.takeIf(matches) ?: return
        install(waiting)
        key = null
        sentOver = null
    }
}

/** What to do with a signed notice that the PC has a new identity key. Pure, tested on a JVM. */
object RotationRule {
    const val APPLY = "apply"
    const val ACK_AGAIN = "ack_again"
    const val REFUSE = "refuse"

    /** [verify] checks the notice's signature against the given key. */
    fun decide(trusted: String, previous: String, done: Int, newPub: String, counter: Int, verify: (String) -> Boolean) = when {
        // already applied: our acknowledgement was lost and the PC repeats the same notice
        newPub == trusted && counter == done && previous.isNotEmpty() && verify(previous) -> ACK_AGAIN
        newPub != trusted && counter == done + 1 && verify(trusted) -> APPLY
        else -> REFUSE
    }
}
