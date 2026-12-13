import dev.phonebridge.VideoPolicy as V
import java.net.InetAddress

fun check(label: String, ok: Boolean) = println("  ${if (ok) "ok " else "FAIL"} policy: $label")
fun a(s: String): InetAddress = InetAddress.getByName(s)

fun main() {
    check("USB loopback is local", !V.isRemote(a("127.0.0.1"), false))
    check("home LAN 10.x is local", !V.isRemote(a("10.106.48.204"), false))
    check("192.168.x is local", !V.isRemote(a("192.168.1.5"), false))
    check("172.16.x is local", !V.isRemote(a("172.20.0.1"), false))
    check("link-local IPv6 is local", !V.isRemote(a("fe80::1"), false))
    check("IPv6 unique-local fd00::/8 is local", !V.isRemote(a("fd12::1"), false))
    check("Tailscale 100.x is remote", V.isRemote(a("100.87.158.83"), false))
    check("public IPv4 is remote", V.isRemote(a("8.8.8.8"), false))
    check("public IPv6 is remote", V.isRemote(a("2401:4900::1"), false))
    check("relayed is remote whatever the address", V.isRemote(a("10.0.0.1"), true))
    check("unknown peer keeps normal limits", !V.isRemote(null, false))
    check("remote caps 5 Mbps to the limit", V.maxBitrate(5_000_000, true) == V.REMOTE_MAX_BITRATE)
    check("remote never raises a lower request", V.maxBitrate(500_000, true) == 500_000)
    check("local keeps the requested rate", V.maxBitrate(5_000_000, false) == 5_000_000)
}
