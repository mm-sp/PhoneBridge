import dev.phonebridge.CallEvents
import dev.phonebridge.CallEvents.State.IDLE
import dev.phonebridge.CallEvents.State.OFFHOOK
import dev.phonebridge.CallEvents.State.RINGING

fun show(e: CallEvents.Event?) = if (e == null) "-" else "${e.state}/${e.number}/${e.direction}"

fun main() {
    val calls = CallEvents()
    println("START ${show(calls.onState(IDLE, ""))}")

    // Answered incoming call. All events are printed afterwards: each must still describe its own moment.
    val incoming = listOf(calls.onState(RINGING, "111"), calls.onState(OFFHOOK, ""), calls.onState(OFFHOOK, null),
        calls.onState(IDLE, ""), calls.onState(IDLE, ""))
    println("INCOMING ${incoming.joinToString(" ") { show(it) }}")

    val outgoing = listOf(calls.onState(OFFHOOK, ""), calls.onState(IDLE, ""))
    println("OUTGOING ${outgoing.joinToString(" ") { show(it) }}")

    val missed = listOf(calls.onState(RINGING, "222"), calls.onState(IDLE, ""), calls.onState(RINGING, ""))
    println("MISSED ${missed.joinToString(" ") { show(it) }}")

    // What a PC that connects in the middle of a call is told.
    val later = CallEvents()
    val now = mutableListOf(show(later.current()))
    for ((state, number) in listOf(RINGING to "333", OFFHOOK to "", IDLE to "")) {
        later.onState(state, number)
        now.add(show(later.current()))
    }
    println("CURRENT ${now.joinToString(" ")}")
}
