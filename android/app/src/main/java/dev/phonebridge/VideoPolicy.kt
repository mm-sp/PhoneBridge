package dev.phonebridge

import java.net.InetAddress

/**
 * How hard the screen/camera encoder may push, by the kind of path to the PC. A phone on mobile data (or any route that
 * isn't the local network or the USB cable) has an uplink that queues instead of dropping, so the loss-driven bitrate
 * control never sees a problem while the picture falls seconds behind. Capping the rate keeps the queue short.
 * No android.* here: it is tested on the JVM.
 */
object VideoPolicy {
    /** Highest video bitrate on a path that is not the local network or USB. */
    const val REMOTE_MAX_BITRATE = 800_000

    /**
     * True when the PC is reached other than over USB (loopback) or the local network (private or link-local address).
     * Tailscale's 100.64.0.0/10 and public addresses count as remote, and so does a relayed connection.
     */
    fun isRemote(peer: InetAddress?, relayed: Boolean): Boolean {
        if (relayed) return true
        if (peer == null) return false   // unknown: keep the normal limits rather than degrade a working path
        return !(peer.isLoopbackAddress || peer.isSiteLocalAddress || peer.isLinkLocalAddress || isUniqueLocal(peer))
    }

    /** fc00::/7, which java.net does not treat as site-local. */
    private fun isUniqueLocal(a: InetAddress): Boolean = a.address.size == 16 && (a.address[0].toInt() and 0xFE) == 0xFC

    fun maxBitrate(requested: Int, remote: Boolean): Int = if (remote) minOf(requested, REMOTE_MAX_BITRATE) else requested
}
