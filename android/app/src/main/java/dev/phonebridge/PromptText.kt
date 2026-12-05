package dev.phonebridge

/** The words of a question from the PC, on screen and read aloud. No Android classes. */
object PromptText {
    /** What the PC supplied (a file name, a number): quoted, one line, and unable to close its own quotation or to look
     *  like another line of the question. */
    fun quoted(fromPc: String, limit: Int = 80): String {
        val clean = fromPc.filter { c ->
            !c.isISOControl() && c !in "“”\"«»" && Character.getType(c).toByte() !in
                setOf(Character.FORMAT, Character.LINE_SEPARATOR, Character.PARAGRAPH_SEPARATOR)
        }
        return "“" + (if (clean.length > limit) clean.take(limit - 1) + "…" else clean) + "”"
    }

    fun title(label: String) = "Allow the PC: $label?"

    fun body(pc: String, label: String, detail: String, once: Boolean): String =
        "PC: $pc\nWants: $label" + (if (detail.isEmpty()) "" else "\nWhat: $detail") +
            "\nAllow lasts: " + (if (once) "this one time only" else "until the PC disconnects") +
            "\nDeny: nothing is done. To change your answer later, use PC access on the Security tab."

    fun countdown(secondsLeft: Long) = "Expires in $secondsLeft s"

    /** Said aloud once when the time gets short, not every second: null otherwise. */
    fun warning(secondsLeft: Long, alreadyWarned: Boolean): String? =
        if (!alreadyWarned && secondsLeft in 1..10) "$secondsLeft seconds left to answer the PC's question" else null

    const val EXPIRED = "The PC's question expired without an answer. Nothing was done."

    /** Whether the notification itself may offer "Allow": only where Android can insist on unlocking first. */
    fun allowOnNotification(sdk: Int) = sdk >= 31
}
