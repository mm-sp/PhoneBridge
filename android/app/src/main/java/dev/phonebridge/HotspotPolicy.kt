package dev.phonebridge

/** The rules of the PC's hotspot requests. Plain JVM code so it can be tested without a device. */
object HotspotPolicy {
    val ACTIONS = setOf("start_local", "stop_local", "open_settings")

    /** The action asked for, or null: anything else, missing or not text does nothing at all. */
    fun action(value: Any?): String? = (value as? String)?.takeIf { it in ACTIONS }

    /** Stopping only takes something away, so it needs no permission and never prompts. */
    fun needsPermission(value: Any?): Boolean = action(value) != "stop_local"

    /** Whether the network name and password may be sent, asked again at the moment of sending: [requester] is the
     *  connection that asked, [current] the live one. */
    fun mayShare(requester: Any?, current: Any?, denied: Boolean): Boolean =
        requester != null && requester === current && !denied
}
