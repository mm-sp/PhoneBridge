import dev.phonebridge.PanelCatalog

fun check(label: String, ok: Boolean) = println("  ${if (ok) "ok  " else "FAIL"} $label")

fun main() {
    check("the tabs are exactly the supported ones",
        PanelCatalog.TITLES == listOf("Device", "Files", "Screen", "Apps", "Ports", "Servers", "Security"))
    check("no terminal tab", PanelCatalog.TITLES.none { it.contains("term", ignoreCase = true) })
    check("terminal output is not handed to any tab",
        PanelCatalog.TAB_REPLIES.none { it.startsWith("pc.term") })
}
