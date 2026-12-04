import dev.phonebridge.LaunchGate

fun check(label: String, cond: Boolean) = println((if (cond) "  ok  " else "  FAIL ") + label)

fun main() {
    var g = LaunchGate()
    check("a screen nobody touched lets nothing out", !g.touched)
    g.launched(false)
    check("a launch alone is not a touch", !g.touched)
    check("a touch under another app's window does not count", g.touch(true).let { !it.first && !it.forwardLaunch } && !g.touched)
    var t = g.touch(false)
    check("the first real touch opens the gate and forwards the launch", t.first && t.forwardLaunch && g.touched)
    t = g.touch(false)
    check("... once", !t.first && !t.forwardLaunch)
    g.hidden()
    check("after the screen was hidden it must be touched again (brought forward with no intent)", !g.touched)
    t = g.touch(false)
    check("that touch opens it, with no launch to forward", t.first && !t.forwardLaunch)
    g = LaunchGate()
    g.launched(true)
    t = g.touch(false)
    check("our own launch is never forwarded", t.first && !t.forwardLaunch)
    g.hidden(); g.launched(false); g.launched(true)
    check("a later intent can take a pending forward back but not vouch for itself", !g.touched && !g.touch(false).forwardLaunch)
}
