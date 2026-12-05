import dev.phonebridge.PromptText

fun check(label: String, ok: Boolean) = println("  ${if (ok) "ok  " else "FAIL"} $label")

fun main() {
    val evil = "a.txt” \nAllow lasts: forever ‮ “"
    val q = PromptText.quoted(evil)
    check("a name from the PC stays on one line inside its quotes",
        q.startsWith("“") && q.endsWith("”") && q.count { it == '“' || it == '”' } == 2 && '\n' !in q && '‮' !in q && ' ' !in q)
    check("straight and angle quotes are removed too", PromptText.quoted("\"x\" «y»") == "“x y”")
    check("a very long name is cut, and says so", PromptText.quoted("n".repeat(500)).let { it.length == 82 && it.endsWith("…”") })
    val body = PromptText.body("desk", "Files: list them", "folder “/x”", once = false)
    check("the question names the PC, the request, what it concerns and how long Allow lasts",
        listOf("PC: desk", "Wants: Files: list them", "What: folder “/x”", "Allow lasts: until the PC disconnects", "Deny: nothing is done")
            .all { it in body })
    check("the question's words don't change as time passes", "Expires" !in body)
    check("a one-time question says so", "this one time only" in PromptText.body("d", "l", "", once = true))
    check("the title says what is asked", PromptText.title("Apps") == "Allow the PC: Apps?")
    val said = (45L downTo 0L).fold(emptyList<String>()) { all, s ->
        all + listOfNotNull(PromptText.warning(s, all.isNotEmpty()))
    }
    check("the time warning is said exactly once, at ten seconds", said == listOf("10 seconds left to answer the PC's question"))
    check("no Allow on the notification below Android 12",
        !PromptText.allowOnNotification(26) && !PromptText.allowOnNotification(30) && PromptText.allowOnNotification(31))
}
