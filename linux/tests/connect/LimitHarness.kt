// Exercises the real Android FrameLimit.kt on a JVM (test_android_connect.py checks the output).
import dev.phonebridge.FrameLimit
import dev.phonebridge.PreviewBudget

fun main() {
    println("LIMIT ${FrameLimit.MAX_MESSAGE_BYTES}")
    println("PREVIEWS ${FrameLimit.PREVIEW_CHARS}")
    println("REQUESTS " + listOf("sms.thread_list", "sms.thread_messages", "calls.history", "contacts.list",
        "photos.list_result", "files.list_result", "apps.list").joinToString(",") { FrameLimit.requestFor(it) })
    println("NO_REQUEST [${FrameLimit.requestFor("notifications.all")}]")

    val budget = PreviewBudget(10)
    var made = 0
    fun picture(size: Int) = budget.take { made++; "x".repeat(size) }.length
    println("TAKEN ${picture(4)},${picture(6)},${picture(1)} made=$made")

    val tight = PreviewBudget(10)
    var more = 0
    fun next(size: Int) = tight.take { more++; "y".repeat(size) }.length
    println("OVER ${next(8)},${next(5)},${next(1)} made=$more")

    // A conversation page full of large previews stays within one message.
    val page = PreviewBudget()
    var total = 0L
    repeat(360) { total += page.take { "z".repeat(200_000) }.length }
    println("PAGE $total")
}
