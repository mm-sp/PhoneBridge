import dev.phonebridge.ClipRoute

private const val SYNCED = "PhoneBridge synced"

fun main() {
    fun route(label: String?, mimes: List<String>, uri: Boolean) = ClipRoute.of(label, SYNCED, mimes, uri)

    println("TEXT ${route("copied", listOf("text/plain"), false)}")
    println("IMAGE ${route(null, listOf("image/png"), true)}")
    println("MIXED ${route("x", listOf("text/uri-list", "image/jpeg"), true)}")
    println("NO_URI ${route("x", listOf("image/png"), false)}")
    println("FILE ${route("x", listOf("application/pdf"), true)}")
    println("OWN_TEXT ${route(SYNCED, listOf("text/plain"), false)}")
    println("OWN_IMAGE ${route(SYNCED, listOf("image/png"), true)}")
    println("NOTHING ${route(null, emptyList(), false)}")
}
