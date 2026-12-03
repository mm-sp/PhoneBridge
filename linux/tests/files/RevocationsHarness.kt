import dev.phonebridge.Revocations

fun check(label: String, ok: Boolean) = println((if (ok) "  ok   " else "  FAIL ") + label)

fun main() {
    val r = Revocations()
    val stopped = mutableListOf<String>()
    val a = r.open("files").also { it.bind { stopped.add("a") } }
    val b = r.open("files")   // queued: nothing to interrupt yet
    val c = r.open("photos").also { it.bind { stopped.add("c") } }
    val done = r.open("files").also { it.bind { stopped.add("done") }; it.done() }
    check("withdrawing one kind ends only its work", r.withdraw("files") == 2 && stopped == listOf("a") && !a.alive && !b.alive && c.alive)
    check("finished work is left alone", done.alive)
    b.bind { stopped.add("b") }
    check("work that was waiting is stopped as soon as it starts", stopped == listOf("a", "b"))
    check("withdrawing again does nothing", r.withdraw("files") == 0)
    check("a request made after the access is back works", r.open("files").alive)
    r.open("own").bind { throw IllegalStateException("close failed") }
    check("everything can be ended, even if one stop fails", r.withdraw() == 3 && !c.alive && "c" in stopped)
}
