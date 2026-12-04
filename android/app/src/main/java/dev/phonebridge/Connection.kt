package dev.phonebridge

import org.json.JSONObject
import java.io.DataInputStream
import java.io.BufferedOutputStream
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.SocketTimeoutException
import java.security.MessageDigest
import java.security.cert.X509Certificate
import java.util.concurrent.atomic.AtomicLong
import java.util.concurrent.locks.ReentrantLock
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLSocket
import javax.net.ssl.X509TrustManager
import kotlin.concurrent.withLock

/**
 * One TLS connection to the PC (protocol/PROTOCOL.md sections 2-3). The control
 * connection identifies with "<fingerprint>\n"; the on-demand video connection with
 * "<fingerprint>:video\n" (section 1b).
 *
 * TLS is pinned to the cert fingerprint learned during pairing (no CA); every frame
 * inside it is additionally AES-GCM encrypted with the pairing session key.
 */
class Connection private constructor(private val socket: SSLSocket, pc: PairedPc, initialCipher: Crypto.SessionCipher) {
    /** The PC reaches this phone's localhost through the USB cable (`adb reverse`). */
    val isUsb: Boolean get() = socket.inetAddress?.isLoopbackAddress == true

    private var cipher = initialCipher
    private var maxFrame = Int.MAX_VALUE   // lowered while the handshake runs: its frames are small

    /** True once the PC sent an authenticated session.end: this close was deliberate, not a reset or truncation. */
    @Volatile var peerEnded = false

    /** Set once the v4 handshake has run on a control connection (see SecureSession). */
    @Volatile var session: SecureSession.Session? = null
        private set
    private val input = DataInputStream(socket.inputStream.buffered(256 * 1024))
    private val output = BufferedOutputStream(socket.outputStream, 256 * 1024)
    private val seq = AtomicLong(0)

    /** What the phone asked the PC for on this connection (protocol v5). */
    val correlation = Correlation()

    /** Held for a whole file transfer so no other message lands between its raw chunks. */
    val writeLock = ReentrantLock()

    @Volatile var closed = false
        private set

    /** Throws [MessageTooLarge], with nothing written, for a message the PC would drop the link over. */
    fun send(type: String, payload: JSONObject = JSONObject(), ch: String = "control", re: String? = null) {
        val env = JSONObject()
            .put("ch", ch).put("type", type).put("seq", seq.incrementAndGet()).put("payload", payload)
        correlation.outgoing(type)?.let { env.put("req", it) }
        if (re != null) env.put("re", re)
        val bytes = env.toString().toByteArray(Charsets.UTF_8)
        if (bytes.size > FrameLimit.MAX_MESSAGE_BYTES) throw MessageTooLarge(type, bytes.size)
        writeLock.withLock { writeBlob(bytes) }
    }

    /** Caller must hold [writeLock] when this is part of a multi-frame sequence. */
    fun sendRaw(data: ByteArray) = writeLock.withLock { writeBlob(data) }

    private fun writeBlob(plain: ByteArray) {
        Crypto.writeFrame(output, cipher.encrypt(plain))
        output.flush()
    }

    /** A frame that is already sealed (the v4 handshake hello) — must not be encrypted again. */
    private fun writePlainFrame(frame: ByteArray) {
        Crypto.writeFrame(output, frame)
        output.flush()
    }

    /** One length-prefixed frame exactly as it came off the wire (handshake frames aren't under the session keys yet). */
    private fun readFramePlain(): ByteArray {
        input.mark(4)
        val head = ByteArray(4)
        input.readFully(head)
        // The PC sends a plain "PBUNPAIRED" instead of frames when it has forgotten us.
        if (String(head, Charsets.US_ASCII) == "PBUN") throw UnpairedException()
        // "PBBUSY <name>\n": the PC already has another phone connected (one at a time).
        if (String(head, Charsets.US_ASCII) == "PBBU") {
            val rest = java.io.ByteArrayOutputStream()
            while (true) {
                val b = input.read()
                if (b < 0 || b == '\n'.code) break
                rest.write(b)
            }
            throw BusyException(rest.toString("UTF-8").removePrefix("SY ").trim())
        }
        // "PBVERSION <PC> <phone>\n": the PC speaks another protocol version.
        if (String(head, Charsets.US_ASCII) == "PBVE") {
            val rest = StringBuilder()
            while (rest.length < 32) {
                val b = input.read()
                if (b < 0 || b == '\n'.code) break
                rest.append(b.toChar())
            }
            val theirs = rest.toString().removePrefix("RSION ").substringBefore(' ').toIntOrNull()
            throw SecureSession.HandshakeException("Your PC uses protocol ${theirs ?: "another version"} and this phone uses " +
                "${SecureSession.VERSION}. Update PhoneBridge on both devices.")
        }
        val length = java.nio.ByteBuffer.wrap(head).int
        if (length < 0 || length > maxFrame) throw java.io.IOException("oversized frame during the handshake")
        input.reset()
        return Crypto.readFrame(input)
    }

    fun recvRaw(): ByteArray = cipher.decrypt(readFramePlain())

    /** Control messages. Key rotation (PROTOCOL.md section 1h) is handled here and never surfaces to callers. */
    fun recv(): JSONObject {
        while (true) {
            val obj = JSONObject(String(recvRaw(), Charsets.UTF_8))
            val s = session
            when (obj.optString("type")) {
                "rekey" -> if (s != null) {
                    val eph = s.respondRekey(obj.getJSONObject("payload").getString("eph"))
                    // The ack is the last frame under the old send key; then we switch to the new one (in order, under the lock).
                    writeLock.withLock {
                        val env = JSONObject().put("ch", "control").put("type", "rekey.ack").put("seq", seq.incrementAndGet())
                            .put("payload", JSONObject().put("eph", eph))
                        writeBlob(env.toString().toByteArray(Charsets.UTF_8))
                        s.commitSend()
                    }
                    continue
                }
                // The PC announces (under the old key) that everything after this uses the new keys.
                "rekey.done" -> if (s != null) { s.commitRecv(); continue }
            }
            return obj
        }
    }

    /** Runs the client side of the v4 handshake on a freshly connected control socket. */
    private fun handshake(pc: PairedPc) {
        val identity = pc.identity ?: throw SecureSession.HandshakeException("no device identity")
        val (hello, state) = SecureSession.clientHello(pc.sessionKey, pc.fingerprint, pc.certFingerprint, identity)
        writePlainFrame(hello)   // sealed only by the handshake layer
        maxFrame = RelayDialer.MAX_HANDSHAKE_FRAME
        val s = SecureSession.clientFinish(state, readFramePlain(), pc.pcIdentityPub)
        maxFrame = Int.MAX_VALUE
        session = s
        cipher = s.cipher
    }

    /** Says goodbye with an authenticated message (so a forged reset/truncation can be told apart), then closes and
     *  drops the session. Used when the app disconnects on purpose. */
    fun endSession(reason: String) {
        runCatching { send("session.end", JSONObject().put("reason", reason)) }
        close()
        session = null
    }

    fun close() {
        closed = true
        if (control === this) { control = null; controlRoute = null }
        runCatching { socket.close() }
    }

    companion object {
        const val DISCOVERY_PORT = 28101
        private const val TLS_HANDSHAKE_TIMEOUT_MS = 15_000
        /** `adb reverse` makes the PC reachable at this address through the USB cable only. */
        const val USB_HOST = "127.0.0.1"

        /** The live, authenticated control connection: file/video data connections and UDP video derive their keys from it. */
        @Volatile var control: Connection? = null
            private set

        /** Address the live control connection uses; file/video data connections follow the same route (USB has no LAN IP). */
        @Volatile var controlRoute: Pair<String, Int>? = null
            private set

        /**
         * Opens a pinned-TLS connection. A control connection (no [dataLabel]) runs the v4 handshake; a data connection
         * ("video", "file|<transfer id>") gets a key derived from the live control session and fails without one.
         */
        fun open(pc: PairedPc, video: Boolean = false, host: String = pc.lanIp, port: Int = pc.lanPort, ident: String? = null,
                 dataLabel: String? = if (video) "video" else null): Connection {
            if (pc.pcIdentityPub.isEmpty() && dataLabel == null) throw UnpairedException()   // pre-v4 pairing: pair again
            val route = if (dataLabel != null) controlRoute else null
            val useHost = route?.first ?: host
            val usePort = route?.second ?: port
            val dataCipher = dataLabel?.let {
                (control?.session ?: throw java.io.IOException("no authenticated control session")).dataCipher(it)
            }
            val ctx = SSLContext.getInstance("TLS")
            ctx.init(null, arrayOf(PinningTrustManager(pc.certFingerprint)), null)
            val relayHost = Relay.host
            val socket: SSLSocket
            var relayed: Deadline? = null
            var relayGuard: AutoCloseable? = null
            if (Relay.active && relayHost != null) {
                // Away from the PC's network: meet it at the relay (PROTOCOL.md section 1g), then run the very
                // same pinned TLS handshake through the tunnel. RelayAddressPolicy decides what may be connected.
                val deadline = Deadline(RelayDialer.OVERALL_MS)
                val raw = RelayDialer.open(relayHost, Relay.port, Crypto.relayRoom(pc.sessionKey), deadline,
                    auth = { RelayAuth.line(pc.sessionKey, "phone", it) }, allowPrivate = Relay.allowPrivate)
                try {
                    relayGuard = deadline.guard(raw)
                    raw.soTimeout = deadline.cap(RelayDialer.PHASE_MS)
                    socket = ctx.socketFactory.createSocket(raw, relayHost, Relay.port, true) as SSLSocket
                    socket.startHandshake()
                    socket.soTimeout = 0
                    relayed = deadline
                } catch (e: Exception) {
                    relayGuard?.close()
                    runCatching { raw.close() }
                    throw e
                }
            } else {
                socket = ctx.socketFactory.createSocket() as SSLSocket
                socket.connect(InetSocketAddress(useHost, usePort), 3000)
                socket.tcpNoDelay = true
                socket.keepAlive = true
                // An address that accepts the connection and then says nothing (a stale one now used by another device, a
                // network lost mid-handshake) must not hold the connection loop for ever: the next route has to be tried.
                try {
                    socket.soTimeout = TLS_HANDSHAKE_TIMEOUT_MS
                    socket.startHandshake()
                    socket.soTimeout = 0
                } catch (e: Exception) {
                    runCatching { socket.close() }
                    throw e
                }
            }
            // The control link gets a pong every 30 s; silence for this long means it's dead
            // (network changed under us) and recv() throws so the service reconnects.
            if (!video) socket.soTimeout = 90_000
            val settled = socket.soTimeout
            val conn: Connection
            try {
                relayed?.let { socket.soTimeout = it.cap(RelayDialer.PHASE_MS) }
                val identLine = ident ?: if (video) "${pc.fingerprint}:video\n" else "${pc.fingerprint}\n"
                socket.outputStream.write(identLine.toByteArray())
                socket.outputStream.flush()
                conn = Connection(socket, pc, dataCipher ?: Crypto.SessionCipher(pc.sessionKey))
                if (dataLabel == null) {
                    try {
                        conn.handshake(pc)
                    } catch (e: Exception) {
                        conn.close()
                        throw e
                    }
                    control = conn
                    controlRoute = host to port
                }
                socket.soTimeout = settled
            } catch (e: Exception) {
                runCatching { socket.close() }
                throw e
            } finally {
                relayGuard?.close()   // the deadline ends with the handshake
            }
            return conn
        }

        /**
         * Asks the LAN "where is the PC I paired with?" — the PC answers only for a
         * fingerprint it knows. Used when the stored IP stops working (new DHCP lease).
         */
        fun discover(pc: PairedPc, timeoutMs: Int = 2500): Pair<String, Int>? {
            return try {
                DatagramSocket().use { sock ->
                    sock.broadcast = true
                    sock.soTimeout = timeoutMs
                    sock.soTimeout = timeoutMs / 3
                    val bucket = System.currentTimeMillis() / 1000 / 300
                    val msg = JSONObject().put("phonebridge", "discover")
                        .put("tag", Crypto.discoveryTag(pc.sessionKey, bucket)).toString().toByteArray()
                    val buf = ByteArray(1024)
                    var found: Pair<String, Int>? = null
                    for (attempt in 0 until 3) {
                        // Every interface's broadcast address, so a PC on this phone's own
                        // hotspot is reached too (see Net.kt).
                        Net.broadcast(sock, msg, DISCOVERY_PORT)
                        val reply = DatagramPacket(buf, buf.size)
                        try {
                            sock.receive(reply)
                        } catch (_: SocketTimeoutException) {
                            continue
                        }
                        val obj = JSONObject(String(reply.data, 0, reply.length))
                        if (obj.optString("phonebridge") == "here") {
                            found = reply.address.hostAddress!! to obj.optInt("port", pc.lanPort)
                            break
                        }
                    }
                    found
                }
            } catch (_: SocketTimeoutException) {
                null
            } catch (_: Exception) {
                null
            }
        }
    }
}

/**
 * Certificate pinning: the PC's self-signed certificate is trusted if, and only if, its SHA-256 equals the fingerprint
 * handed over (inside the PIN-authenticated channel) at pairing. There is no CA, no hostname check and no expiry check by
 * design — the pin IS the identity. This is a client-side manager only; it never accepts client certificates.
 */
private class PinningTrustManager(private val expectedSha256Hex: String) : X509TrustManager {
    override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) {
        throw java.security.cert.CertificateException("this side never authenticates peers by client certificate")
    }

    override fun checkServerTrusted(chain: Array<out X509Certificate>, authType: String?) {
        if (chain.isEmpty()) throw java.security.cert.CertificateException("the PC sent no certificate")
        val actual = MessageDigest.getInstance("SHA-256").digest(chain[0].encoded).toHex()
        if (!MessageDigest.isEqual(actual.lowercase().toByteArray(), expectedSha256Hex.lowercase().toByteArray())) {
            throw java.security.cert.CertificateException("PC certificate doesn't match the one from pairing")
        }
    }

    override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
}

/**
 * Optional relay server (PROTOCOL.md section 1g). The PC proposes one with `relay.config`; only what the phone's owner
 * approved ([RelayApproval]) is ever used, and it is the last route tried.
 */
object Relay {
    @Volatile var host: String? = null
        private set
    @Volatile var port: Int = 28200
        private set
    @Volatile var allowPrivate = false
        private set
    @Volatile var active = false
    /** Why the last attempt through the relay failed (shown on the Security tab), null once one works. */
    @Volatile var lastError: String? = null

    fun approval(ctx: android.content.Context): RelayApproval {
        val p = ctx.applicationContext.getSharedPreferences("relay_approval", android.content.Context.MODE_PRIVATE)
        return RelayApproval(object : RelayApproval.Store {
            override fun get(key: String) = p.getString(key, null)
            override fun put(key: String, value: String?) { p.edit().putString(key, value).commit() }
        })
    }

    /** Sets what may be used from the stored approval for the paired PC. */
    fun load(ctx: android.content.Context, pcFingerprint: String) {
        // Earlier versions stored whatever the PC sent, without asking: that is not carried over.
        ctx.applicationContext.getSharedPreferences("relay", android.content.Context.MODE_PRIVATE).edit().clear().apply()
        val a = approval(ctx).active(pcFingerprint)
        host = a?.host
        port = a?.port ?: 28200
        allowPrivate = a?.allowPrivate ?: false
    }

    /** What the connected PC sent. */
    fun propose(ctx: android.content.Context, pcFingerprint: String, newHost: Any?, newPort: Any?): RelayApproval.Result {
        val result = approval(ctx).propose(newHost, newPort, pcFingerprint)
        load(ctx, pcFingerprint)
        return result
    }

    /** Remote access off, or a new pairing. */
    fun remove(ctx: android.content.Context) {
        approval(ctx).remove()
        load(ctx, "")
    }
}
