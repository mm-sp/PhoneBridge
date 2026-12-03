package dev.phonebridge

/** Work that rests on an access that can be taken away: each piece takes a ticket when it is asked for (also if it then
 *  waits its turn), and withdrawing its kind kills the ticket for good. Plain JVM code so it can be tested. */
class Revocations {
    inner class Ticket(val kind: String) {
        private var stop: (() -> Unit)? = null
        private var dead = false
        val alive: Boolean get() = synchronized(this@Revocations) { !dead }

        /** How to interrupt the work; run at once if the ticket is already dead. */
        fun bind(action: () -> Unit) {
            val already = synchronized(this@Revocations) { stop = action; dead }
            if (already) action()
        }

        fun done() = synchronized(this@Revocations) { open.remove(this); Unit }

        internal fun kill(): (() -> Unit)? { dead = true; return stop }
    }

    private val open = LinkedHashSet<Ticket>()

    @Synchronized
    fun open(kind: String): Ticket = Ticket(kind).also { open.add(it) }

    /** Ends everything of [kind], or everything (null). Returns how many pieces of work that was. */
    fun withdraw(kind: String? = null): Int {
        val actions = synchronized(this) {
            val hit = open.filter { kind == null || it.kind == kind }
            open.removeAll(hit.toSet())
            hit.map { it.kill() }
        }
        actions.forEach { runCatching { it?.invoke() } }   // outside the lock: closing a connection may block
        return actions.size
    }
}
