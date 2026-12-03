package dev.phonebridge

import org.json.JSONObject

/**
 * Whether this phone connects from other networks, and through which relay. The PC can only propose: nothing is used
 * until the phone's owner approves exactly that host and port for exactly that PC. Removing it, or 90 days without use,
 * ends it. Plain JVM code so it can be tested without a device.
 */
class RelayApproval(private val store: Store, private val now: () -> Long = System::currentTimeMillis) {
    interface Store {
        fun get(key: String): String?
        fun put(key: String, value: String?)
    }

    data class Proposal(val host: String, val port: Int, val pc: String) {
        /** Names and addresses that only exist on a private network need the owner to say so: without that choice the
         *  dialer refuses them, so a plain "Allow" would approve a relay that can never be used. */
        val privateName: Boolean get() {
            if (RelayAddressPolicy.hostProblem(host) != null) return true
            val literal = RelayAddressPolicy.ipv4(host) ?: RelayAddressPolicy.ipv6(host) ?: return false
            return RelayAddressPolicy.classify(literal) != RelayAddressPolicy.AddressClass.PUBLIC
        }
    }

    data class Approval(val host: String, val port: Int, val pc: String, val allowPrivate: Boolean)

    enum class Result { PROPOSED, PENDING, UNCHANGED, CLEARED, INVALID, DECLINED }

    private fun read(key: String): JSONObject? = store.get(key)?.let { runCatching { JSONObject(it) }.getOrNull() }
    private fun write(key: String, value: JSONObject?) = store.put(key, value?.toString())

    /** What the PC [pc] sent as `relay.config`. An empty host only takes the relay away, so it needs no question. */
    fun propose(rawHost: Any?, rawPort: Any?, pc: String): Result {
        val host = (rawHost as? String ?: return Result.INVALID).lowercase()
        if (host.isEmpty()) { remove(); return Result.CLEARED }
        val port = rawPort as? Int ?: return Result.INVALID
        if (pc.isEmpty() || !RelayAddressPolicy.portAllowed(port) ||
            RelayAddressPolicy.hostProblem(host, allowPrivate = true) != null) return Result.INVALID
        val wanted = Proposal(host, port, pc)
        active(pc)?.let { if (it.host == host && it.port == port) { write("proposal", null); return Result.UNCHANGED } }
        val declined = read("declined")
        if (declined != null && declined.optString("value") == "$host $port $pc" &&
            now() - declined.optLong("at") in 0 until DECLINE_MS) return Result.DECLINED
        if (proposal() == wanted) return Result.PENDING
        write("proposal", JSONObject().put("host", host).put("port", port).put("pc", pc))
        return Result.PROPOSED
    }

    fun proposal(): Proposal? = read("proposal")?.let { Proposal(it.optString("host"), it.optInt("port"), it.optString("pc")) }

    /** The owner's yes to what is on screen. False if the proposal has changed since it was shown, or if the name needs
     *  [allowPrivate] and didn't get it. */
    fun approve(shown: Proposal, allowPrivate: Boolean): Boolean {
        if (proposal() != shown || (shown.privateName && !allowPrivate)) return false
        write("approval", JSONObject().put("host", shown.host).put("port", shown.port).put("pc", shown.pc)
            .put("allow_private", allowPrivate).put("last_used", now()))
        write("proposal", null)
        write("declined", null)
        return true
    }

    fun decline() {
        val p = proposal() ?: return
        write("declined", JSONObject().put("value", "${p.host} ${p.port} ${p.pc}").put("at", now()))
        write("proposal", null)
    }

    /** The relay that may be used for the PC [pc] right now, or null. */
    fun active(pc: String): Approval? {
        val a = read("approval") ?: return null
        if (pc.isEmpty() || a.optString("pc") != pc || now() - a.optLong("last_used") > IDLE_EXPIRY_MS) return null
        return Approval(a.optString("host"), a.optInt("port"), pc, a.optBoolean("allow_private"))
    }

    /** A session came up through the relay. */
    fun used(pc: String) {
        if (active(pc) != null) write("approval", read("approval")?.put("last_used", now()))
    }

    /** Remote access off: forgets the relay and anything still waiting for an answer. */
    fun remove() {
        write("approval", null)
        write("proposal", null)
    }

    companion object {
        const val DECLINE_MS = 24L * 3600 * 1000
        const val IDLE_EXPIRY_MS = 90L * 24 * 3600 * 1000
    }
}
