import dev.phonebridge.Correlation

fun main() {
    var now = 0L
    val c = Correlation { now }
    fun say(name: String, v: Any?) = println("$name $v")
    say("NOT_A_REQUEST", c.outgoing("ping"))
    val id = c.outgoing("pc.info_request")!!
    say("ID_SHAPE", Regex("[A-Za-z0-9_-]{22}").matches(id))
    say("UNSOLICITED", c.incoming("pc.info", null, null))
    say("UNKNOWN_RE", c.incoming("pc.info", null, "A".repeat(22)))
    say("MISMATCH", c.incoming("pc.files", null, id))
    say("ACCEPTED", c.incoming("pc.info", null, id))
    say("REPEATED", c.incoming("pc.info", null, id))
    val late = c.outgoing("pcfiles.list")!!
    now += 121_000
    say("EXPIRED", c.incoming("pc.files", null, late))
    val file = c.outgoing("pcfiles.get")!!
    say("ANSWERS", "${c.answers(file, "file.offer")} ${c.answers(null, "file.offer")} ${c.answers(file, "pc.info")}")
    say("PUSH", c.incoming("clipboard.update", null, null))
    say("REQ_TWICE", "${c.incoming("files.list", "B".repeat(22), null)} ${c.incoming("files.list", "B".repeat(22), null)}")
    say("REQ_BAD", c.incoming("files.list", "short", null))
    say("OTHER_CONNECTION", Correlation { now }.incoming("file.offer", null, file))
}
