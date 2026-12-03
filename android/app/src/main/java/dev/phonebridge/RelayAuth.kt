package dev.phonebridge

import java.security.MessageDigest
import java.util.Base64
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec
import org.bouncycastle.crypto.params.Ed25519PrivateKeyParameters
import org.bouncycastle.crypto.signers.Ed25519Signer

/** The phone's half of relay registration, matching crypto.relay_*() on the PC: an Ed25519 key both derive from the
 *  pairing key, a room that is the hash of its public half, and a signature over the relay's challenge. */
object RelayAuth {
    private fun identity(sessionKey: ByteArray): Ed25519PrivateKeyParameters {
        val mac = Mac.getInstance("HmacSHA256")
        mac.init(SecretKeySpec(sessionKey, "HmacSHA256"))
        return Ed25519PrivateKeyParameters(mac.doFinal("phonebridge-relay-auth-v2".toByteArray()), 0)
    }

    fun room(sessionKey: ByteArray): String {
        val md = MessageDigest.getInstance("SHA-256")
        md.update("phonebridge-relay-room-v2".toByteArray())
        md.update(identity(sessionKey).generatePublicKey().encoded)
        return md.digest().take(16).joinToString("") { "%02x".format(it) }
    }

    /** The AUTH line for `role` ("phone") in this pairing's room, answering `nonce`. */
    fun line(sessionKey: ByteArray, role: String, nonce: String): String {
        val key = identity(sessionKey)
        val text = "PBRELAY2|$role|${room(sessionKey)}|$nonce".toByteArray()
        val signer = Ed25519Signer()
        signer.init(true, key)
        signer.update(text, 0, text.size)
        val b64 = Base64.getEncoder()
        return "AUTH ${b64.encodeToString(key.generatePublicKey().encoded)} ${b64.encodeToString(signer.generateSignature())}\n"
    }
}
