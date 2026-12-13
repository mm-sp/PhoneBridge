import dev.phonebridge.ClipRequest

fun check(name: String, ok: Boolean) = println((if (ok) "  ok   " else "  FAIL ") + name)

fun main() {
    var n = 0
    var t = 0L
    val r = ClipRequest({ "id${++n}" }, { t })
    val a = Any()
    val b = Any()
    check("a reply nobody asked for is dropped", !r.take("id1", a))
    val id = r.begin(a)!!
    check("a second request waits for the first", r.begin(a) == null)
    check("another id is dropped", !r.take("other", a))
    check("another connection is dropped", !r.take(id, b))
    check("the awaited reply is taken", r.take(id, a))
    check("a repeated reply is dropped", !r.take(id, a))
    val late = r.begin(a)!!
    t += ClipRequest.TIMEOUT_MS
    check("a late reply is dropped", !r.take(late, a))
    check("after a time-out a new request goes out", r.begin(a) != null)
    check("a new connection doesn't wait for the old one", r.begin(b) != null)
}
