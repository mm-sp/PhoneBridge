package dev.phonebridge

/**
 * Turns the phone's call state changes into what the PC is told. Each [Event] is a snapshot of the moment the state
 * changed, so it still describes that moment when it is sent later (after a contact lookup). No Android classes: also
 * run on a plain JVM by the tests.
 */
class CallEvents {
    enum class State { IDLE, RINGING, OFFHOOK }

    /** [direction] ("incoming" / "outgoing") is only set for a call that is in progress. */
    data class Event(val state: State, val number: String, val direction: String = "")

    private var last = State.IDLE
    private var number = ""
    private var direction = ""

    /** The call in progress as last reported, for a PC that has only just connected; null while there is none. */
    fun current(): Event? = when (last) {
        State.IDLE -> null
        State.RINGING -> Event(last, number)
        State.OFFHOOK -> Event(last, number, direction)
    }

    /** What to tell the PC about this change, or null if there is nothing to tell. */
    fun onState(state: State, reported: String?): Event? {
        if (!reported.isNullOrBlank()) number = reported
        val before = last
        last = state
        return when (state) {
            State.RINGING -> Event(state, number)
            State.OFFHOOK -> {
                // A repeated report of the same call keeps the direction it started with.
                if (before == State.RINGING) direction = "incoming" else if (before == State.IDLE) direction = "outgoing"
                Event(state, number, direction)
            }
            State.IDLE -> {
                val ended = if (before == State.IDLE) null else Event(state, number)
                if (ended != null) number = ""
                ended
            }
        }
    }
}
