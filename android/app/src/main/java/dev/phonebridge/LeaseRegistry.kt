package dev.phonebridge

import java.util.concurrent.atomic.AtomicReference

/*
 * Every temporary authorization on the phone that lets work run for a while (a file in transit, a capture, a camera, a
 * video connection, the relay, a hotspot the PC started, display dimming) is a lease. A lease belongs to one paired PC,
 * one session with it, and the permission it rests on. It ends when it is done, when it runs out, or when any of those
 * changes; after that it can never be revived, and the work holding it stops at its next check().
 * No Android classes: run on a plain JVM (linux/tests/test_android_leases.py).
 */

enum class LeaseKind { FILE_IN, FILE_OUT, RELAY, HOTSPOT, SCREEN_CAPTURE, APP_STREAM, WEBCAM, VIDEO_CONN, UDP_SINK, SYNC_DISPLAY }
enum class LeaseState { ACTIVE, CANCELLING, DONE }

/** The operation must not start. */
class LeaseRejected(val why: String) : RuntimeException(why)

/** The operation must stop now. */
class LeaseRevoked(val why: String) : RuntimeException(why)

interface SessionPort {
    /** (paired PC, session id) of the authenticated session now serving the PC, or null when there is none. */
    fun current(): Pair<String, String>?
    fun closeSession(reason: String)
}

interface PolicyPort { fun denied(capability: String): Boolean }

interface ExecutorPort {
    /** Runs [task]; false if it threw or had not finished within [budgetMs]. */
    fun attempt(budgetMs: Long, task: () -> Unit): Boolean
}

/** The record of a lease. [capability] is null for work the owner started on the phone: it ends with its session, not
 *  with a permission. */
class Lease internal constructor(
    val id: Long, val kind: LeaseKind, val deviceFp: String, val sessionId: String, val capability: String?,
    val createdAt: Long, val expiresAt: Long?, internal val cancel: () -> Unit, internal val forceClose: () -> Unit,
) {
    private val state = AtomicReference(LeaseState.ACTIVE)
    @Volatile private var why: String? = null

    val alive: Boolean get() = state.get() == LeaseState.ACTIVE
    val current: LeaseState get() = state.get()
    val reason: String? get() = why

    /** The one transition out of ACTIVE: true for exactly one caller, however many revoke at once. */
    internal fun begin(reason: String): Boolean = state.compareAndSet(LeaseState.ACTIVE, LeaseState.CANCELLING).also { if (it) why = reason }
    internal fun end() { state.set(LeaseState.DONE) }
    internal fun ended(): Boolean = state.get() == LeaseState.DONE

    /** Throws [LeaseRevoked] once the lease has ended or is ending. */
    fun check() { if (!alive) throw LeaseRevoked(why ?: "ended") }

    @Volatile private var bound: (() -> Unit)? = null

    /** How to interrupt the work once it exists (a transfer id is only known after the offer). Run at once if the lease
     *  has already ended: work that starts after its authorization went must not run. */
    fun bind(action: () -> Unit) { bound = action; if (!alive) action() }

    internal fun runCancel() { cancel(); bound?.invoke() }
}

class LeaseRegistry(
    private val clock: ClockPort, private val session: SessionPort, private val policy: PolicyPort,
    private val executor: ExecutorPort, private val audit: (String, Map<String, Any>) -> Unit = { _, _ -> },
    private val cancelBudgetMs: Long = CANCEL_BUDGET_MS,
) {
    companion object { const val CANCEL_BUDGET_MS = 2_000L }

    private val open = LinkedHashMap<Long, Lease>()
    private var next = 1L

    /**
     * Starts a lease for work that [deliveringSession] asked for. Refused unless that is the current authenticated session
     * and, if the work rests on a permission, that permission is not Deny. The caller must not start the work on refusal.
     */
    fun register(kind: LeaseKind, deliveringSession: String, capability: String?, cancel: () -> Unit,
                 forceClose: () -> Unit = {}, expiresAt: Long? = null): Lease {
        val now = session.current() ?: throw LeaseRejected("no_session")
        if (now.second != deliveringSession || deliveringSession.isEmpty()) throw LeaseRejected("stale_session")
        if (capability != null && policy.denied(capability)) throw LeaseRejected("denied")
        if (expiresAt != null && expiresAt <= clock.nowMs()) throw LeaseRejected("expired")
        synchronized(this) {
            val lease = Lease(next++, kind, now.first, now.second, capability, clock.nowMs(), expiresAt, cancel, forceClose)
            open[lease.id] = lease
            return lease
        }
    }

    /** Called per chunk, frame and event by the work holding [lease]. */
    fun check(lease: Lease) {
        lease.check()
        val end = lease.expiresAt
        if (end != null && clock.nowMs() >= end) { cancelAll(listOf(lease), "expired"); lease.check() }
    }

    /** The work finished by itself. */
    fun finish(lease: Lease) {
        synchronized(this) { open.remove(lease.id) }
        if (lease.alive) lease.begin("finished")
        lease.end()
    }

    fun revoke(capability: String, reason: String): Int = revokeWhere(reason) { it.capability == capability }
    fun revokeSession(sessionId: String, reason: String): Int = revokeWhere(reason) { it.sessionId == sessionId }
    fun revokeDevice(deviceFp: String, reason: String): Int = revokeWhere(reason) { it.deviceFp == deviceFp }
    fun revokeAll(reason: String): Int = revokeWhere(reason) { true }

    /** Ends what has run out. Called by a timer. */
    fun sweep(): Int {
        val now = clock.nowMs()
        return revokeWhere("expired") { it.expiresAt?.let { end -> now >= end } == true }
    }

    @Synchronized fun count() = open.size
    @Synchronized fun active(kind: LeaseKind? = null) = open.values.count { it.alive && (kind == null || it.kind == kind) }

    private fun revokeWhere(reason: String, matches: (Lease) -> Boolean): Int {
        val chosen = synchronized(this) { open.values.filter(matches) }
        return cancelAll(chosen, reason)
    }

    /** Marks first (so every check() fails from now on), then cancels outside the lock: closing a socket may block. */
    private fun cancelAll(chosen: List<Lease>, reason: String): Int {
        val mine = chosen.filter { it.begin(reason) }   // a lease revoked from two threads is cancelled by one of them
        for (lease in mine) {
            var ok = executor.attempt(cancelBudgetMs) { lease.runCancel() }
            if (!ok) {
                audit("lease.cancel_failed", mapOf("kind" to lease.kind.name, "reason" to reason))
                ok = executor.attempt(cancelBudgetMs, lease.forceClose)
                if (!ok) { audit("lease.force_close_failed", mapOf("kind" to lease.kind.name)); session.closeSession("lease_cancel_failed") }
            }
            synchronized(this) { open.remove(lease.id) }
            lease.end()
            audit("lease.revoked", mapOf("kind" to lease.kind.name, "capability" to (lease.capability ?: "-"), "reason" to reason))
        }
        return mine.size
    }
}
