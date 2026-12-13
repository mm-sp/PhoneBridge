import dev.phonebridge.Deadline
import dev.phonebridge.RelayAddressPolicy as P
import dev.phonebridge.RelayAddressPolicy.AddressClass.PRIVATE
import dev.phonebridge.RelayAddressPolicy.AddressClass.PUBLIC
import dev.phonebridge.RelayAddressPolicy.AddressClass.REJECTED
import dev.phonebridge.RelayDialer
import java.io.IOException
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import kotlin.concurrent.thread

fun check(group: String, label: String, ok: Boolean) = println("  ${if (ok) "ok " else "FAIL"} $group: $label")

fun refused(fn: () -> Unit): String? = try { fn(); null } catch (e: IOException) { e.message ?: "" }

fun ip(text: String): ByteArray = (if (':' in text) P.ipv6(text) else P.ipv4(text))!!

fun line(s: Socket): String {
    val out = StringBuilder()
    while (true) {
        val b = s.getInputStream().read()
        if (b < 0 || b == '\n'.code) return out.toString()
        out.append(b.toChar())
    }
}

val auth: (String) -> String = { "AUTH test $it\n" }

/** A loopback server that behaves as `serve` says; the dialer is pointed at it while believing it dials `address`. */
fun relay(serve: (Socket) -> Unit): Pair<ServerSocket, RelayDialer.Connector> {
    val server = ServerSocket(0, 8, java.net.InetAddress.getByName("127.0.0.1"))
    thread(isDaemon = true) {
        while (!server.isClosed) {
            val s = runCatching { server.accept() }.getOrNull() ?: break
            thread(isDaemon = true) {
                runCatching {
                    line(s)                                                     // PBRELAY2 phone <room>
                    s.getOutputStream().write("CHALLENGE ${"0".repeat(32)}\n".toByteArray())
                    line(s)                                                     // AUTH …
                    serve(s)
                }
            }
        }
    }
    return server to RelayDialer.Connector { socket, _, _, timeout ->
        socket.connect(InetSocketAddress("127.0.0.1", server.localPort), timeout)
    }
}

fun main() {
    for (h in listOf("relay.example.com", "Relay.Example.COM", "a-1.example.org", "xn--bcher-kva.example",
                     "203.0.114.5", "8.8.8.8", "2606:4700::1111"))
        check("grammar", "accepts $h", P.hostProblem(h) == null)
    for (h in listOf("", "a".repeat(254), "http://relay.example.com", "relay.example.com:28200", "relay.example.com/x",
                     "user@relay.example.com", "[2606:4700::1111]", "fe80::1%eth0", "relay example.com", "relay.example.com.",
                     "-a.example.com", "a-.example.com", "a..example.com", "rélay.example.com", "::ffff:1.2.3.4", "1::2::3"))
        check("grammar", "refuses '${h.take(30)}'", P.hostProblem(h) != null)
    for (h in listOf("localhost", "x.localhost", "printer.local", "a.localdomain", "x.invalid", "abc.onion",
                     "1.0.0.127.in-addr.arpa", "nas.lan", "a.internal", "box.home.arpa", "pc.corp", "pc.home"))
        check("grammar", "refuses the reserved name $h", P.hostProblem(h) != null)
    check("grammar", "a private-network name needs the private choice",
          P.hostProblem("nas.lan", allowPrivate = true) == null && P.hostProblem("localhost", allowPrivate = true) != null)
    for (h in listOf("127.1", "2130706433", "0x7f.1", "0177.0.0.1", "0x7f000001", "1.2.3", "1.2.3.4.5", "256.1.1.1",
                     "01.2.3.4", "relay", "example.1com", "example.c"))
        check("numeric", "refuses $h", P.hostProblem(h) != null)

    val table = mapOf(
        REJECTED to listOf("0.0.0.0", "0.1.2.3", "127.0.0.1", "127.255.255.254", "169.254.1.1", "224.0.0.1", "240.0.0.1",
            "255.255.255.255", "192.0.0.1", "192.0.2.1", "198.51.100.1", "203.0.113.1", "198.18.0.1", "198.19.255.1",
            "192.88.99.1", "::", "::1", "::102:304", "fe80::1", "fec0::1", "ff02::1", "2001:db8::1", "2001::1",
            "2002:7f00:1::", "64:ff9b:1::1", "100::1", "4000::1", "::ffff:0:1", "::ffff:7f00:1", "64:ff9b::7f00:1"),
        PRIVATE to listOf("10.0.0.1", "172.16.0.1", "172.31.255.254", "192.168.1.1", "100.64.0.1", "100.127.255.254",
            "fc00::1", "fd12:3456::1", "::ffff:c0a8:101", "64:ff9b::a00:1"),
        PUBLIC to listOf("8.8.8.8", "172.32.0.1", "100.128.0.1", "192.169.0.1", "2606:4700::1111", "::ffff:808:808",
            "64:ff9b::808:808"))
    for ((kind, list) in table) for (a in list) check("classes", "$a is $kind", P.classify(ip(a)) == kind)

    fun dns(vararg a: String) = RelayDialer.Dns { a.map(::ip) }
    fun resolve(d: RelayDialer.Dns, private: Boolean = false) =
        RelayDialer.resolve("relay.example.com", private, Deadline(5000), d)
    check("mixed", "public and loopback is refused whole", refused { resolve(dns("8.8.8.8", "127.0.0.1")) } != null)
    check("mixed", "public and private is refused whole", refused { resolve(dns("8.8.8.8", "192.168.1.1")) } != null)
    check("mixed", "private is allowed only by choice",
          refused { resolve(dns("192.168.1.1")) } != null && resolve(dns("192.168.1.1"), true).size == 1)
    check("mixed", "rejected stays rejected with the choice", refused { resolve(dns("127.0.0.1"), true) } != null)
    check("mixed", "an empty or oversized answer is refused",
          refused { resolve(dns()) } != null && refused { resolve(dns(*Array(17) { "8.8.8.$it" })) } != null)
    val started = System.nanoTime()
    check("mixed", "a lookup that hangs ends at the deadline",
          refused { RelayDialer.resolve("relay.example.com", false, Deadline(300), RelayDialer.Dns { Thread.sleep(5000); emptyList() }) } != null
          && System.nanoTime() - started < 2_000_000_000L)

    val (ok, toOk) = relay { it.getOutputStream().write("OK\n".toByteArray()) }
    var lookups = 0
    val dialled = mutableListOf<String>()
    var answer = "8.8.8.8"
    val counting = RelayDialer.Dns { lookups++; listOf(ip(answer)) }
    val spy = RelayDialer.Connector { s, address, port, t -> dialled.add(address.hostAddress); toOk.connect(s, address, port, t) }
    fun open() = RelayDialer.open("relay.example.com", 28200, "room", Deadline(5000), auth, dns = counting, connector = spy).close()
    open()
    check("pinned", "one lookup, and exactly its address is dialled", lookups == 1 && dialled == listOf("8.8.8.8"))
    answer = "127.0.0.1"
    check("revalidate", "the next connection is looked up and judged again",
          refused { open() } != null && lookups == 2 && dialled.size == 1)
    check("ports", "443 and 1024 up", listOf(443, 1024, 28200, 65535).all(P::portAllowed))
    check("ports", "other well-known and impossible ports are refused", listOf(0, 22, 25, 80, 1023, 65536, -1).none(P::portAllowed))
    check("ports", "a refused port is not even looked up",
          refused { RelayDialer.open("relay.example.com", 80, "r", Deadline(1000), auth, dns = counting, connector = spy) } != null && lookups == 2)
    ok.close()

    fun reply(serve: (Socket) -> Unit, budget: Long = 5000): Pair<String?, Long> {
        val (server, connector) = relay(serve)
        val t = System.nanoTime()
        val why = refused { RelayDialer.open("8.8.8.8", 28200, "r", Deadline(budget), auth, connector = connector).close() }
        server.close()
        return why to (System.nanoTime() - t) / 1_000_000
    }
    fun send(text: String): (Socket) -> Unit = { it.getOutputStream().write(text.toByteArray()); Thread.sleep(500) }
    check("reply", "NOPC says the PC isn't there", reply(send("NOPC\n")).first == "The PC isn't connected to the relay")
    check("reply", "anything else is refused", reply(send("HELLO\n")).first != null && reply(send("OK \n")).first != null)
    check("reply", "a reply over 16 bytes is cut off", reply(send("O".repeat(100) + "\n")).first != null)
    val endless = reply({ s -> while (true) s.getOutputStream().write('x'.code) })
    check("noline", "an endless stream without a newline is dropped at once", endless.first != null && endless.second < 1500)
    val trickle = reply({ s -> while (true) { s.getOutputStream().write('x'.code); Thread.sleep(400) } })
    check("noline", "a trickled reply ends at the phase limit", trickle.first != null && trickle.second < 3500)

    val answered = mutableListOf<String>()
    val old = ServerSocket(0, 8, java.net.InetAddress.getByName("127.0.0.1"))   // a relay that joins without asking
    thread(isDaemon = true) { runCatching { val s = old.accept(); line(s); s.getOutputStream().write("OK\n".toByteArray()); Thread.sleep(500) } }
    check("register", "a relay that answers without a challenge is refused", refused {
        RelayDialer.open("8.8.8.8", 28200, "r", Deadline(3000), { answered.add(it); "AUTH x\n" },
            connector = RelayDialer.Connector { s, _, _, t -> s.connect(InetSocketAddress("127.0.0.1", old.localPort), t) })
    } != null && answered.isEmpty())
    old.close()

    // After "OK" the same budget still runs: a peer that trickles its handshake is cut off when it ends.
    val (slow, toSlow) = relay { s ->
        s.getOutputStream().write("OK\n".toByteArray())
        while (true) { Thread.sleep(150); s.getOutputStream().write(1) }
    }
    val deadline = Deadline(900)
    val socket = RelayDialer.open("8.8.8.8", 28200, "r", deadline, auth, connector = toSlow)
    val t = System.nanoTime()
    val guard = deadline.guard(socket)
    val cut = refused { socket.soTimeout = 5000; while (socket.getInputStream().read() >= 0) Unit }
    check("deadline", "reading stops when the budget ends, however slowly bytes arrive",
          (cut != null || socket.isClosed) && (System.nanoTime() - t) / 1_000_000 < 2000)
    check("deadline", "no phase gets time once it is used up", refused { deadline.cap(100) } != null)
    guard.close(); slow.close()
}
