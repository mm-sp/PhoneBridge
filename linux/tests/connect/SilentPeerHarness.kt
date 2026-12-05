// The real Android Connection.kt against an address that accepts the TCP connection and then says nothing
// (test_android_connect.py checks the output). PairedPc and Net stand in for the classes that need Android.
package dev.phonebridge

import java.net.DatagramSocket
import java.net.InetAddress
import java.net.ServerSocket

class PairedPc(
    val fingerprint: String,
    val sessionKey: ByteArray,
    val lanIp: String,
    val lanPort: Int,
    val certFingerprint: String,
    val pcIdentityPub: String,
    val pcIdentityPrev: String = "",
    val identity: SecureSession.Identity? = null,
)

object Net {
    fun broadcast(sock: DatagramSocket, msg: ByteArray, port: Int): Unit = throw NotImplementedError("not used here")
}

fun main() {
    // The kernel completes the TCP handshake from the listen backlog; nothing ever reads or answers.
    ServerSocket(0, 5, InetAddress.getByName("127.0.0.1")).use { silent ->
        val pc = PairedPc("abcd", ByteArray(32), "127.0.0.1", silent.localPort, "00".repeat(32), "key")
        var outcome = "still waiting"
        val started = System.currentTimeMillis()
        val attempt = Thread {
            outcome = try {
                Connection.open(pc)
                "connected"
            } catch (e: Exception) {
                e.javaClass.simpleName
            }
        }
        attempt.isDaemon = true
        attempt.start()
        attempt.join(30_000)
        println("OUTCOME $outcome")
        println("SECONDS " + (System.currentTimeMillis() - started) / 1000)
    }
    kotlin.system.exitProcess(0)
}
