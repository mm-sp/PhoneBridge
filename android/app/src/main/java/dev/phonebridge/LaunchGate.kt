package dev.phonebridge

/**
 * The main screen is exported (it is the launcher entry), so any app can start it or bring it to the front, and an
 * intent says nothing trustworthy about who did. Each time the screen is shown, nothing leaves the phone because of it
 * until it has been touched, with no other window drawn over that touch. Pure JVM (`test_launch_gate`).
 */
class LaunchGate {
    private var forwardPending = false

    /** True once this showing of the screen has been touched. */
    var touched = false
        private set

    /** A launch intent arrived. [auto]: our own, which is not to be forwarded. The extra can only hold back. */
    fun launched(auto: Boolean) { forwardPending = !auto }

    /** The screen is no longer visible: the next showing has to be touched again. */
    fun hidden() { touched = false }

    class Touch(val first: Boolean, val forwardLaunch: Boolean)

    fun touch(obscured: Boolean): Touch {
        if (obscured) return Touch(false, false)
        val result = Touch(!touched, forwardPending)
        touched = true
        forwardPending = false
        return result
    }
}
