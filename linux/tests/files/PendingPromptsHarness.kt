import dev.phonebridge.PendingPrompts

fun main() {
    var now = 0L
    val p = PendingPrompts { now }
    val a = p.open("files_upload", "files_upload", "a.txt", 100)!!
    println("SAME ${p.open("files_upload", "files_upload", "b.txt", 900) === a} ${a.deadline}")
    p.open("hotspot#1", "hotspot", "", 100)
    println("LIVE ${p.live().joinToString(",") { it.key }}")
    println("ANSWER ${p.answer("files_upload", true)} ${a.answer.getNow(null)}")
    println("TWICE ${p.answer("files_upload", false)}")
    println("UNKNOWN ${p.answer("nothing", true)}")
    now = 100
    println("LATE ${p.answer("hotspot#1", true)} ${p.live().size}")
    now = 0
    val b = p.open("photos", "photos", "", 100)!!
    val c = p.open("files_browse", "files_browse", "", 100)!!
    p.cancel("photos")
    println("CANCEL ${b.answer.isCancelled} ${c.answer.isCancelled} ${p.answer("photos", true)}")
    p.cancel()
    println("ALL ${c.answer.isCancelled} ${p.live().size}")

    now = 0
    val q = PendingPrompts { now }
    val no = q.open("apps", "apps", "", 100)!!
    q.answer("apps", false)
    q.close(no)
    println("QUIET_AFTER_NO ${q.open("apps", "apps", "", 100) == null}")
    now = PendingPrompts.QUIET_MILLIS
    val ignored = q.open("apps", "apps", "", 100)
    println("QUIET_ENDS ${ignored != null}")
    q.close(ignored!!)
    println("QUIET_AFTER_SILENCE ${q.open("apps", "apps", "", 100) == null}")
    q.cancel("apps")
    println("CHANGE_ASKS_AGAIN ${q.open("apps", "apps", "", 100) != null}")
    val yes = q.open("screen", "screen", "", 100)!!
    q.answer("screen", true)
    q.close(yes)
    println("NO_QUIET_AFTER_YES ${q.open("screen", "screen", "", 100) != null}")
    q.cancel()
    println("NO_QUIET_AFTER_LOST_LINK ${q.open("screen", "screen", "", 100) != null}")
    q.cancel()
    val many = (1..20).count { q.open("sms_send#$it", "sms_send", "", 100) != null }
    println("CAP $many")
}
