import dev.phonebridge.RelayApproval
import dev.phonebridge.RelayApproval.Result

fun check(label: String, ok: Boolean) = println("  ${if (ok) "ok " else "FAIL"} $label")

class Mem : RelayApproval.Store {
    val map = mutableMapOf<String, String>()
    override fun get(key: String) = map[key]
    override fun put(key: String, value: String?) { if (value == null) map.remove(key) else map[key] = value }
}

fun main() {
    var t = 1_000_000L
    val store = Mem()
    val r = RelayApproval(store) { t }
    check("nothing is used before anyone approves", r.active("pc1") == null && r.proposal() == null)
    check("what the PC sends is only a proposal", r.propose("Relay.Example.com", 28200, "pc1") == Result.PROPOSED
          && r.active("pc1") == null && r.proposal()?.host == "relay.example.com")
    check("sending it again asks nothing new", r.propose("relay.example.com", 28200, "pc1") == Result.PENDING)
    for ((label, host, port) in listOf(Triple("a loopback name", "localhost", 28200), Triple("a URL", "http://x.example.com", 28200),
            Triple("a refused port", "relay.example.com", 22), Triple("a number for a host", 5, 28200),
            Triple("a port as text", "relay.example.com", "28200"), Triple("a numeric host in disguise", "2130706433", 28200)))
        check("$label is invalid", r.propose(host, port, "pc1") == Result.INVALID)
    check("…and leaves the waiting proposal", r.proposal()?.host == "relay.example.com")
    val shown = r.proposal()!!
    r.propose("evil.example.com", 28200, "pc1")
    check("a yes to what was shown doesn't approve what replaced it", !r.approve(shown, false) && r.active("pc1") == null)
    r.propose("relay.example.com", 28200, "pc1")
    check("approval makes it usable, without private addresses unless chosen",
          r.approve(r.proposal()!!, false) && r.active("pc1")?.allowPrivate == false && r.proposal() == null)
    check("it is for that PC only", r.active("pc2") == null && r.active("") == null)
    check("the approved value again is unchanged", r.propose("relay.example.com", 28200, "pc1") == Result.UNCHANGED)
    check("a changed value waits for a new yes; the old one stays", r.propose("relay.example.com", 4000, "pc1") == Result.PROPOSED
          && r.active("pc1")?.port == 28200)
    r.decline()
    check("a declined value isn't asked about again for a day", r.propose("relay.example.com", 4000, "pc1") == Result.DECLINED
          && r.proposal() == null && r.active("pc1")?.port == 28200)
    t += RelayApproval.DECLINE_MS + 1
    check("…after a day it may be proposed again", r.propose("relay.example.com", 4000, "pc1") == Result.PROPOSED)
    r.decline()
    r.propose("nas.lan", 28200, "pc1")
    check("a home-network name needs the private choice",
          r.proposal()!!.privateName && !r.approve(r.proposal()!!, false) && r.approve(r.proposal()!!, true)
          && r.active("pc1")?.allowPrivate == true)
    for (private in listOf("10.74.71.58", "192.168.1.5", "100.100.1.1", "fd00::1")) {
        r.propose(private, 28200, "pc1")
        check("a private address ($private) can't be allowed without the private choice",
              r.proposal()!!.privateName && !r.approve(r.proposal()!!, false))
    }
    r.propose("8.8.8.8", 28200, "pc1")
    check("a public address needs no such choice", !r.proposal()!!.privateName)
    t += RelayApproval.IDLE_EXPIRY_MS - 10
    r.used("pc1")
    t += RelayApproval.IDLE_EXPIRY_MS - 10
    check("use keeps it alive", r.active("pc1") != null)
    t += 20
    check("90 days without use ends it", r.active("pc1") == null)
    r.propose("relay.example.com", 28200, "pc1"); r.approve(r.proposal()!!, false)
    r.propose("other.example.com", 28200, "pc1")
    check("an empty host takes the relay and the question away",
          r.propose("", null, "pc1") == Result.CLEARED && r.active("pc1") == null && r.proposal() == null)
    store.map["approval"] = "{broken"
    check("a damaged record allows nothing", r.active("pc1") == null)
}
