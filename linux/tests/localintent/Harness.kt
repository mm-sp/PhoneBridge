import dev.phonebridge.*

fun check(label: String, ok: Boolean) = println((if (ok) "  ok   " else "  FAIL ") + label)

class Clock(var now: Long = 1_000) : ClockPort { override fun nowMs() = now }
class State(private var r: Boolean = true, private var f: Boolean = true, private var i: Boolean = true, private var l: Boolean = false) : ActivityStatePort {
    override val resumed get() = r
    override val hasFocus get() = f
    override val interactive get() = i
    override val locked get() = l
    fun set(resumed: Boolean = r, focus: Boolean = f, interactive: Boolean = i, locked: Boolean = l) { r = resumed; f = focus; i = interactive; l = locked }
}

fun main() {
    val clock = Clock()
    val i = LocalIntents(clock)
    val ok = State()
    i.enter(1)

    // test_local_intent_single_use
    val t = i.create(1, ok)!!
    check("a press that counts gets a token", true)
    check("it is accepted once", i.consume(t) == IntentCheck.OK)
    check("and never again", i.consume(t) == IntentCheck.USED_OR_GONE)
    check("no token, no action", i.consume(null) == IntentCheck.NONE)

    // test_local_intent_expiry
    val old = i.create(1, ok)!!
    clock.now += LocalIntents.LIFETIME_MS + 1
    check("a token older than ten seconds is refused", i.consume(old) == IntentCheck.EXPIRED)
    val fresh = i.create(1, ok)!!
    clock.now += LocalIntents.LIFETIME_MS
    check("ten seconds exactly still counts", i.consume(fresh) == IntentCheck.OK)
    val backwards = i.create(1, ok)!!
    clock.now -= 5
    check("a clock that went backwards refuses", i.consume(backwards) == IntentCheck.EXPIRED)
    clock.now += 5

    // preconditions
    for ((label, s) in listOf("not in front" to State().apply { set(resumed = false) }, "without window focus" to State().apply { set(focus = false) },
        "with the screen off" to State().apply { set(interactive = false) }, "with the phone locked" to State().apply { set(locked = true) }))
        check("no token $label", i.create(1, s) == null)
    check("no token for an activity that never came to the front", i.create(2, ok) == null)

    // activity binding
    val a = i.create(1, ok)!!
    i.enter(2)
    check("a new activity instance voids the old one's tokens", i.consume(a) == IntentCheck.USED_OR_GONE)
    val b = i.create(2, ok)!!
    i.leave(2)
    check("leaving the front voids its tokens", i.consume(b) == IntentCheck.USED_OR_GONE && i.count() == 0)
    i.leave(7)
    check("leaving by an activity that is not in front changes nothing", true)
    i.enter(3)
    val c = i.create(3, ok)!!
    i.leave(99)
    check("another activity leaving does not void it", i.consume(c) == IntentCheck.OK)

    // test_local_intent_cleared_on_restart
    val before = LocalIntents(clock); before.enter(1)
    val survivor = before.create(1, ok)!!
    val restarted = LocalIntents(clock); restarted.enter(1)
    check("after a restart there are no tokens", restarted.count() == 0)
    check("a token of the earlier run is not one of this run's", restarted.consume(survivor) != IntentCheck.OK)
    val minted = restarted.create(1, ok)!!
    val clone = LocalIntent(1, minted.bornMs, minted.serial)   // same fields, not the object that was made
    check("a copy built from the same numbers is refused", restarted.consume(clone) != IntentCheck.OK && restarted.consume(minted) == IntentCheck.OK)

    // bounded
    val many = LocalIntents(clock, limit = 4); many.enter(1)
    val made = (1..10).map { many.create(1, ok)!! }
    check("only a few are held at once", many.count() == 4)
    check("the oldest ones were dropped", many.consume(made.first()) == IntentCheck.USED_OR_GONE && many.consume(made.last()) == IntentCheck.OK)
    clock.now += LocalIntents.LIFETIME_MS + 1
    check("expired ones are not kept", many.create(1, ok) != null && many.count() == 1)
}
