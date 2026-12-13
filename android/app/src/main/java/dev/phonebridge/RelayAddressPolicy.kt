package dev.phonebridge

import java.io.IOException
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.Socket
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException

/**
 * Which relay the phone may connect to, and how (docs/SECURITY.md, "Relay"). The relay's address comes from the PC, so
 * a compromised PC or DNS must not be able to point the phone at an arbitrary host: the name is checked before any
 * lookup, every address of the answer must be allowed, only validated literal addresses are connected, and one deadline
 * covers everything up to the end of the handshake. No android.* here: it is tested on the JVM.
 */
object RelayAddressPolicy {
    enum class AddressClass { PUBLIC, PRIVATE, REJECTED }

    private val RESERVED = listOf("localhost", "local", "localdomain", "invalid", "onion", "in-addr.arpa", "ip6.arpa")
    private val PRIVATE_NAMES = listOf("lan", "internal", "home.arpa", "corp", "home")
    private val LABEL = Regex("[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")
    private val OCTET = Regex("0|[1-9][0-9]{0,2}")
    private val GROUP = Regex("[0-9a-f]{1,4}")

    fun portAllowed(port: Int): Boolean = port == 443 || port in 1024..65535

    /** Why `host` may not be a relay's name, or null if it may. Nothing is looked up. */
    fun hostProblem(host: String, allowPrivate: Boolean = false): String? {
        if (host.isEmpty() || host.length > 253) return "host_length"
        if (host.any { it.code <= 32 || it.code >= 127 }) return "host_grammar"
        val h = host.lowercase()
        if (':' in h) return if (ipv6(h) != null) null else "host_grammar"
        if (ipv4(h) != null) return null
        val labels = h.split('.')
        if (labels.any { !LABEL.matches(it) }) return "host_grammar"
        // 127.1, 2130706433, 0x7f.1 and the like are addresses in disguise to some resolvers.
        val last = labels.last()
        if (labels.size < 2 || last.length < 2 || last[0] !in 'a'..'z') return "host_numeric_form"
        fun under(suffix: String) = h == suffix || h.endsWith(".$suffix")
        if (RESERVED.any(::under) || (!allowPrivate && PRIVATE_NAMES.any(::under))) return "host_reserved_name"
        return null
    }

    fun ipv4(h: String): ByteArray? {
        val parts = h.split('.')
        if (parts.size != 4 || parts.any { !OCTET.matches(it) || it.toInt() > 255 }) return null
        return ByteArray(4) { parts[it].toInt().toByte() }
    }

    /** Hexadecimal groups with at most one "::"; no zone, brackets or dotted suffix. */
    fun ipv6(h: String): ByteArray? {
        val halves = h.lowercase().split("::")
        if (halves.size > 2) return null
        fun groups(s: String): List<String>? =
            if (s.isEmpty()) emptyList() else s.split(':').takeIf { g -> g.all { GROUP.matches(it) } }
        val head = groups(halves[0]) ?: return null
        val tail = if (halves.size == 2) groups(halves[1]) ?: return null else emptyList()
        val missing = 8 - head.size - tail.size
        if (if (halves.size == 2) missing < 1 else missing != 0) return null
        val all = head + List(missing) { "0" } + tail
        return ByteArray(16) { val v = all[it / 2].toInt(16); (if (it % 2 == 0) v shr 8 else v and 0xff).toByte() }
    }

    fun classify(address: ByteArray): AddressClass = when (address.size) {
        4 -> classify4(address)
        16 -> classify6(address)
        else -> AddressClass.REJECTED
    }

    private fun within(a: ByteArray, prefix: ByteArray, bits: Int): Boolean = (0 until bits).all {
        val mask = 0x80 shr (it % 8)
        (a[it / 8].toInt() and mask) == (prefix[it / 8].toInt() and mask)
    }

    private fun inAny(a: ByteArray, vararg nets: String): Boolean = nets.any {
        val (text, bits) = it.split('/')
        within(a, (if (':' in text) ipv6(text) else ipv4(text))!!, bits.toInt())
    }

    private fun classify4(a: ByteArray): AddressClass = when {
        inAny(a, "0.0.0.0/8", "127.0.0.0/8", "169.254.0.0/16", "224.0.0.0/4", "240.0.0.0/4", "192.0.0.0/24",
              "192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24", "198.18.0.0/15", "192.88.99.0/24") -> AddressClass.REJECTED
        inAny(a, "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10") -> AddressClass.PRIVATE
        else -> AddressClass.PUBLIC
    }

    private fun classify6(a: ByteArray): AddressClass = when {
        // IPv4-mapped and NAT64 carry an IPv4 address: that is what gets reached, so that is what is judged.
        inAny(a, "::ffff:0:0/96", "64:ff9b::/96") -> classify4(a.copyOfRange(12, 16))
        inAny(a, "::/96", "fe80::/10", "fec0::/10", "ff00::/8", "2001:db8::/32", "2001::/32", "2002::/16",
              "64:ff9b:1::/48", "100::/64") -> AddressClass.REJECTED
        inAny(a, "fc00::/7") -> AddressClass.PRIVATE
        inAny(a, "2000::/3") -> AddressClass.PUBLIC
        else -> AddressClass.REJECTED
    }
}

/** One time budget on a monotonic clock. */
class Deadline(budgetMs: Long, private val nanos: () -> Long = System::nanoTime) {
    private val end = nanos() + budgetMs * 1_000_000

    /** The timeout a phase may use: its own cap or what is left, whichever is less. */
    fun cap(phaseMs: Int): Int {
        val left = (end - nanos()) / 1_000_000
        if (left <= 0) throw IOException("the relay took too long")
        return minOf(phaseMs.toLong(), left).toInt()
    }

    /** Closes `socket` when the budget runs out, however slowly bytes trickle in. Close the result once done. */
    fun guard(socket: Socket): AutoCloseable {
        val task = watchdog.schedule({ runCatching { socket.close() } }, maxOf(0, end - nanos()), TimeUnit.NANOSECONDS)
        return AutoCloseable { task.cancel(false) }
    }

    private companion object {
        val watchdog = Executors.newSingleThreadScheduledExecutor { Thread(it, "relay-deadline").apply { isDaemon = true } }
    }
}

object RelayDialer {
    const val OVERALL_MS = 15_000L
    const val DNS_MS = 3_000
    const val CONNECT_MS = 4_000
    const val EXCHANGE_MS = 2_000
    const val PHASE_MS = 4_000        // TLS, and the identity line with the handshake
    const val MAX_REPLY = 16
    const val MAX_ADDRESSES = 16
    const val MAX_HANDSHAKE_FRAME = 16 * 1024

    fun interface Dns { fun resolve(host: String): List<ByteArray> }
    fun interface Connector { fun connect(socket: Socket, address: InetAddress, port: Int, timeoutMs: Int) }

    val systemDns = Dns { host -> InetAddress.getAllByName(host).map { it.address } }
    val systemConnector = Connector { s, address, port, timeout -> s.connect(InetSocketAddress(address, port), timeout) }

    private val lookups = Executors.newCachedThreadPool { Thread(it, "relay-dns").apply { isDaemon = true } }

    /** The literal addresses that may be connected for `host`. One refused address refuses the whole answer. */
    fun resolve(host: String, allowPrivate: Boolean, deadline: Deadline, dns: Dns = systemDns): List<InetAddress> {
        RelayAddressPolicy.hostProblem(host, allowPrivate)?.let { throw IOException("relay address refused ($it)") }
        val h = host.lowercase()
        val literal = RelayAddressPolicy.ipv4(h) ?: RelayAddressPolicy.ipv6(h)
        val answer = if (literal != null) listOf(literal) else {
            val pending = lookups.submit<List<ByteArray>> { dns.resolve(h) }
            try {
                pending.get(deadline.cap(DNS_MS).toLong(), TimeUnit.MILLISECONDS)
            } catch (e: TimeoutException) {
                pending.cancel(true)
                throw IOException("couldn't look up the relay: it took too long")
            } catch (e: java.util.concurrent.ExecutionException) {
                throw IOException("couldn't look up the relay", e.cause)
            }
        }
        if (answer.isEmpty() || answer.size > MAX_ADDRESSES) throw IOException("couldn't look up the relay")
        for (a in answer) {
            val kind = RelayAddressPolicy.classify(a)
            if (kind == RelayAddressPolicy.AddressClass.REJECTED ||
                (kind == RelayAddressPolicy.AddressClass.PRIVATE && !allowPrivate)) {
                throw IOException("relay address refused (address_class)")
            }
        }
        // Built from the bytes, with the name attached: connecting looks nothing up again.
        return answer.map { InetAddress.getByAddress(h, it) }
    }

    /** A socket the relay has joined to the PC ("OK"), connected to a validated address. Resolved anew every time. */
    fun open(host: String, port: Int, room: String, deadline: Deadline, auth: (String) -> String,
             allowPrivate: Boolean = false,
             dns: Dns = systemDns, connector: Connector = systemConnector): Socket {
        if (!RelayAddressPolicy.portAllowed(port)) throw IOException("relay address refused (port_range)")
        var failure: IOException? = null
        for (address in resolve(host, allowPrivate, deadline, dns)) {
            val raw = Socket()
            try {
                connector.connect(raw, address, port, deadline.cap(CONNECT_MS))
            } catch (e: IOException) {
                runCatching { raw.close() }
                failure = e
                continue
            }
            try {
                deadline.guard(raw).use { join(raw, room, deadline, auth) }
                return raw
            } catch (e: Exception) {
                runCatching { raw.close() }
                throw e
            }
        }
        throw failure ?: IOException("couldn't reach the relay")
    }

    private val CHALLENGE = Regex("CHALLENGE ([0-9a-f]{32})")
    private const val MAX_CHALLENGE = 48

    /** Registers for `room` (PBRELAY2): `auth` turns the relay's challenge into the signed AUTH line. */
    private fun join(raw: Socket, room: String, deadline: Deadline, auth: (String) -> String) {
        raw.tcpNoDelay = true
        raw.keepAlive = true
        val phase = Deadline(deadline.cap(EXCHANGE_MS).toLong())
        fun send(line: String) = raw.getOutputStream().run { write(line.toByteArray()); flush() }
        fun line(max: Int): String {
            val answer = StringBuilder()
            while (true) {   // byte by byte: nothing past the newline may be consumed (TLS follows)
                raw.soTimeout = phase.cap(EXCHANGE_MS)
                val b = raw.getInputStream().read()
                if (b < 0) throw IOException("The relay refused the connection")
                if (b == '\n'.code) return answer.toString()
                answer.append(b.toChar())
                if (answer.length >= max) throw IOException("The relay refused the connection")
            }
        }
        send("PBRELAY2 phone $room\n")
        val nonce = CHALLENGE.matchEntire(line(MAX_CHALLENGE))?.groupValues?.get(1)
            ?: throw IOException("The relay didn't ask us to prove who we are (an older relay server? update it)")
        send(auth(nonce))
        val answer = line(MAX_REPLY)
        if (answer != "OK") {
            throw IOException(if (answer == "NOPC") "The PC isn't connected to the relay"
            else "The relay refused the connection")
        }
    }
}
