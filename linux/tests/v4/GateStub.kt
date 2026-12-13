package dev.phonebridge

import android.content.Context

/** Stands in for the activity-bound gate (which needs a real Activity) in JVM builds that only compile the callers. */
object LocalIntentGate {
    fun consume(ctx: Context, token: LocalIntent?, action: String): Boolean = token != null
}
