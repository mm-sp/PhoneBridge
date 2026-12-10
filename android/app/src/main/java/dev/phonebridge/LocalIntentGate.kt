package dev.phonebridge

import android.app.Activity
import android.app.KeyguardManager
import android.content.Context
import android.os.PowerManager
import android.os.SystemClock

/** An activity that can say whether it is in front (implemented by MainActivity). */
interface LocalHost {
    val localInstance: Long
    val hostResumed: Boolean   // not "isResumed": newer Android has a final Activity.isResumed() this would clash with
}

/** The one place a LocalIntent is made, and the one place it is used up. */
object LocalIntentGate {
    private val clock = object : ClockPort { override fun nowMs() = SystemClock.elapsedRealtime() }
    private val intents = LocalIntents(clock)

    fun enter(host: LocalHost) = intents.enter(host.localInstance)
    fun leave(host: LocalHost) = intents.leave(host.localInstance)

    /** Runs [action] with a fresh token if this press may count; otherwise tells the owner and does nothing. */
    fun click(act: Activity, action: (LocalIntent) -> Unit) = click(act, null, action)

    /** [window]: the window that was pressed when it is a dialog of the activity (its focus is the one that counts). */
    fun click(act: Activity, window: android.view.Window?, action: (LocalIntent) -> Unit) {
        val host = act as? LocalHost
        val token = host?.let { intents.create(it.localInstance, state(act, it, window)) }
        if (token == null) {
            PhoneAudit.log(act, "local_intent.refused", "reason" to "not_a_local_press")
            android.widget.Toast.makeText(act, "Not now. Try again with the screen on and PhoneBridge in front.", android.widget.Toast.LENGTH_SHORT).show()
            return
        }
        action(token)
    }

    /** True once for a token made here by a press of this app. Anything else is refused and recorded. */
    fun consume(ctx: Context, token: LocalIntent?, action: String): Boolean {
        val result = intents.consume(token)
        if (result != IntentCheck.OK) PhoneAudit.log(ctx, "local_intent.refused", "action" to action, "reason" to result.name.lowercase())
        return result == IntentCheck.OK
    }

    private fun state(act: Activity, host: LocalHost, window: android.view.Window?) = object : ActivityStatePort {
        override val resumed get() = host.hostResumed
        override val hasFocus get() = window?.decorView?.hasWindowFocus() ?: act.hasWindowFocus()
        override val interactive get() = (act.getSystemService(Context.POWER_SERVICE) as PowerManager).isInteractive
        override val locked get() = (act.getSystemService(Context.KEYGUARD_SERVICE) as KeyguardManager).isKeyguardLocked
    }
}
