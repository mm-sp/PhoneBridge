// Compile-time stand-ins for classes the audit/permission code references but the JVM test never calls.
package dev.phonebridge

import android.content.Context

object Store {
    fun identity(ctx: Context): SecureSession.Identity = throw NotImplementedError("device only")
}

class MainActivity {
    companion object {
        const val EXTRA_ORIGIN = "pb_origin"
    }
}

class BridgeService {
    fun forgetAnswers(feature: String): Unit = throw NotImplementedError("device only: $feature")
    fun onWithdrawn(feature: String): Unit = throw NotImplementedError("device only: $feature")

    companion object {
        const val CHANNEL_ALERTS = "alerts"
        val instance: BridgeService? = null
    }
}
