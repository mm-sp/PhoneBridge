package dev.phonebridge

import java.security.MessageDigest
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import javax.net.ssl.X509TrustManager

/**
 * Certificate pinning: the PC's self-signed certificate is trusted if, and only if, the SHA-256 of the certificate the
 * server proves it holds equals the fingerprint handed over (inside the PIN-authenticated channel) at pairing. There is
 * no CA, no hostname check and no expiry check by design: the pin IS the identity, and the PC is reached by changing
 * addresses. A new PC certificate needs pairing again. Client side only; it never accepts client certificates.
 * Pure JVM, so `test_tls_pinning` runs it against real TLS servers.
 */
class PinningTrustManager(private val expectedSha256Hex: String) : X509TrustManager {
    override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) {
        throw CertificateException("this side never authenticates peers by client certificate")
    }

    override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {
        val leaf = chain?.firstOrNull() ?: throw CertificateException("the PC sent no certificate")
        val actual = MessageDigest.getInstance("SHA-256").digest(leaf.encoded)
            .joinToString("") { "%02x".format(it.toInt() and 0xff) }
        if (!MessageDigest.isEqual(actual.toByteArray(), expectedSha256Hex.lowercase().toByteArray())) {
            throw CertificateException("PC certificate doesn't match the one from pairing")
        }
    }

    override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
}
