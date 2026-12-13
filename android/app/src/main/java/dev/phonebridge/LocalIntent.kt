package dev.phonebridge

/*
 * Evidence that the owner just pressed one of this app's own buttons. The actions that change what the PC may do, or
 * keep the phone off the PC, need one. No Android classes: run on a plain JVM (linux/tests/test_android_localintent.py).
 *
 * Only the app's own click handlers make one, through LocalIntentGate.click. Nothing that arrives from outside can: an
 * Intent, a broadcast, a notification action, a deep link or a message from the PC has no way to carry or create a
 * LocalIntent (it is not Parcelable or Serializable, and nothing but [LocalIntents.create] constructs it).
 */

/** What the activity is doing right now. */
interface ActivityStatePort {
    val resumed: Boolean
    val hasFocus: Boolean
    val interactive: Boolean
    val locked: Boolean
}

interface ClockPort { fun nowMs(): Long }

/** One press. Single use, short, tied to the activity instance that made it, never saved. */
class LocalIntent internal constructor(internal val instanceId: Long, internal val bornMs: Long, internal val serial: Long)

enum class IntentCheck { OK, NONE, UNKNOWN, USED_OR_GONE, EXPIRED, OTHER_ACTIVITY }

class LocalIntents(private val clock: ClockPort, private val lifetimeMs: Long = LIFETIME_MS, private val limit: Int = LIMIT) {
    companion object {
        const val LIFETIME_MS = 10_000L
        const val LIMIT = 16
    }

    private val live = LinkedHashMap<Long, LocalIntent>()
    private var next = 1L
    private var current: Long? = null

    /** An activity is in front. Tokens of any other instance stop counting. */
    @Synchronized fun enter(instanceId: Long) {
        if (current != instanceId) live.clear()
        current = instanceId
    }

    /** The activity left the front, or was destroyed. Everything it made is void. */
    @Synchronized fun leave(instanceId: Long) {
        if (current == instanceId) { current = null; live.clear() }
    }

    /** A token for a press, or null unless the window is in front, has focus, the screen is on and the phone unlocked. */
    @Synchronized fun create(instanceId: Long, state: ActivityStatePort): LocalIntent? {
        if (current != instanceId || !state.resumed || !state.hasFocus || !state.interactive || state.locked) return null
        prune()
        while (live.size >= limit) live.remove(live.keys.first())
        val token = LocalIntent(instanceId, clock.nowMs(), next++)
        live[token.serial] = token
        return token
    }

    /** Uses the token up. Only the one made here, once, within its lifetime, while its activity is still in front. */
    @Synchronized fun consume(token: LocalIntent?): IntentCheck {
        if (token == null) return IntentCheck.NONE
        val known = live[token.serial]
        if (known == null || known !== token) return if (known == null && token.serial >= next) IntentCheck.UNKNOWN else IntentCheck.USED_OR_GONE
        live.remove(token.serial)
        if (clock.nowMs() - token.bornMs > lifetimeMs || clock.nowMs() < token.bornMs) return IntentCheck.EXPIRED
        if (current != token.instanceId) return IntentCheck.OTHER_ACTIVITY
        return IntentCheck.OK
    }

    private fun prune() {
        val now = clock.nowMs()
        live.values.removeAll { now - it.bornMs > lifetimeMs || now < it.bornMs }
    }

    @Synchronized fun count() = live.size
}
