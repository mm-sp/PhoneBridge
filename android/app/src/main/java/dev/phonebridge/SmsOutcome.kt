package dev.phonebridge

/** The radio's answers for the parts of one text message: decides once whether the message went out. */
class SmsOutcome(parts: Int) {
    private var open = parts
    private var decided = false

    /** One part's answer. True: the whole message went out. False: it failed. Null: still open, or decided before. */
    @Synchronized
    fun part(ok: Boolean): Boolean? {
        if (decided) return null
        if (ok && --open > 0) return null
        decided = true
        return ok
    }

    /** Stops waiting for answers. True if nothing had been decided. */
    @Synchronized
    fun giveUp(): Boolean {
        val wasOpen = !decided
        decided = true
        return wasOpen
    }

    companion object {
        /** Why a part failed, from the result code SmsManager hands to the "sent" intent. */
        fun reason(code: Int): String = when (code) {
            2 -> "the phone's mobile radio is off (airplane mode?)"   // RESULT_ERROR_RADIO_OFF
            4 -> "no mobile service"                                  // RESULT_ERROR_NO_SERVICE
            else -> "the phone couldn't send it (code $code)"
        }
    }
}
