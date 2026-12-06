package dev.phonebridge

import android.content.Context

/** Stands in for the signed audit log in a JVM build that only compiles Connection.kt. */
object PhoneAudit {
    fun log(ctx: Context, event: String, vararg fields: Pair<String, Any?>) {}
}
