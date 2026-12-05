package dev.phonebridge

/**
 * Which "control this PC" tabs exist, and which PC replies are handed to them. There is no terminal: the PC refuses
 * every terminal request, so the phone has neither a tab for one nor a path that would take its output.
 */
object PanelCatalog {
    val TITLES = listOf("Device", "Files", "Screen", "Apps", "Ports", "Servers", "Security")

    val TAB_REPLIES = setOf("pc.info", "pc.ports", "pc.servers", "pc.apps", "pc.files", "pc.status", "pc.remote_status",
        "pc.screen_started")
}
