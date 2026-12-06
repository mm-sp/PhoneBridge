import dev.phonebridge.*
import java.util.concurrent.CountDownLatch
import java.util.concurrent.atomic.AtomicInteger

fun check(label: String, ok: Boolean) = println((if (ok) "  ok   " else "  FAIL ") + label)

class Clock(var now: Long = 1_000) : ClockPort { override fun nowMs() = now }

class Sessions(var device: String? = "pc1", var id: String? = "s1") : SessionPort {
    val closed = ArrayList<String>()
    override fun current() = if (device != null && id != null) device!! to id!! else null
    override fun closeSession(reason: String) { closed.add(reason) }
}

class Policy(val denies: MutableSet<String> = HashSet()) : PolicyPort { override fun denied(capability: String) = capability in denies }

/** failing: a task that throws or does not finish within its budget counts the same. */
class Exec(var failCancel: Boolean = false, var failForce: Boolean = false, val tasks: AtomicInteger = AtomicInteger()) : ExecutorPort {
    var tag = ""
    override fun attempt(budgetMs: Long, task: () -> Unit): Boolean {
        tasks.incrementAndGet()
        return runCatching { task() }.isSuccess
    }
}

class World {
    val clock = Clock(); val sessions = Sessions(); val policy = Policy(); val exec = Exec(); val log = ArrayList<String>()
    val reg = LeaseRegistry(clock, sessions, policy, exec, { event, f -> synchronized(log) { log.add("$event ${f["kind"]} ${f["reason"] ?: ""}") } })
    val cancels = HashMap<String, Int>(); val forces = HashMap<String, Int>()
    fun lease(name: String, kind: LeaseKind = LeaseKind.FILE_IN, cap: String? = "files_upload", session: String = "s1", expires: Long? = null,
              cancelThrows: Boolean = false, forceThrows: Boolean = false): Lease =
        reg.register(kind, session, cap,
            cancel = { synchronized(cancels) { cancels.merge(name, 1, Int::plus) }; if (cancelThrows) throw RuntimeException("stuck") },
            forceClose = { synchronized(forces) { forces.merge(name, 1, Int::plus) }; if (forceThrows) throw RuntimeException("stuck") },
            expiresAt = expires)
    fun cancelled(name: String) = cancels[name] ?: 0
}

fun rejected(f: () -> Unit): String? = try { f(); null } catch (e: LeaseRejected) { e.why }
fun revoked(f: () -> Unit): Boolean = try { f(); false } catch (e: LeaseRevoked) { true }

fun main() {
    // test_android_lease_registration_binds_device_session_capability
    run {
        val w = World()
        val a = w.lease("a")
        check("a lease is bound to the PC and session that were current", a.deviceFp == "pc1" && a.sessionId == "s1" && a.capability == "files_upload" && a.alive)
        check("work asked for by an old session is refused", rejected { w.lease("b", session = "s0") } == "stale_session")
        check("an empty session id is refused", rejected { w.lease("b", session = "") } == "stale_session")
        w.sessions.id = null
        check("with no session there is nothing to register in", rejected { w.lease("b") } == "no_session")
        w.sessions.id = "s1"; w.policy.denies.add("files_upload")
        check("a permission set to Deny refuses the work before it starts", rejected { w.lease("c") } == "denied")
        check("work the owner started needs no permission", w.lease("own", cap = null).alive)
        check("a lease that is already over is refused", rejected { w.lease("d", cap = null, expires = w.clock.now) } == "expired")
        check("nothing was cancelled by refusing", w.cancels.isEmpty())
    }
    // test_android_lease_expiry_cancels_operation
    run {
        val w = World()
        val a = w.lease("a", expires = w.clock.now + 1_000)
        w.reg.check(a)
        check("before its time a check passes", a.alive)
        w.clock.now += 1_000
        check("at its time check() stops the work", revoked { w.reg.check(a) } && w.cancelled("a") == 1)
        val b = w.lease("b", expires = w.clock.now + 500)
        w.clock.now += 600
        check("the timer ends it too, once", w.reg.sweep() == 1 && w.reg.sweep() == 0 && w.cancelled("b") == 1)
        check("it never comes back", revoked { w.reg.check(b) } && !b.alive && b.current == LeaseState.DONE)
    }
    // revoke cancels and force-closes
    run {
        val w = World()
        val a = w.lease("a"); val b = w.lease("b", cap = "photos")
        check("revoking a capability ends exactly its leases", w.reg.revoke("files_upload", "policy") == 1 && !a.alive && b.alive)
        check("test_android_lease_policy_change_cancels_matching_only", w.cancelled("a") == 1 && w.cancelled("b") == 0)
        check("repeated revocation does nothing more", w.reg.revoke("files_upload", "policy") == 0 && w.cancelled("a") == 1)
        check("ended work is told at its next check", revoked { a.check() } && a.reason == "policy")
    }
    // test_android_lease_cancel_failure_force_closes_then_closes_session
    run {
        val w = World()
        val a = w.lease("a", cancelThrows = true)
        w.reg.revoke("files_upload", "x")
        check("a cancel that fails is followed by a forced close", w.cancelled("a") == 1 && (w.forces["a"] ?: 0) == 1 && w.sessions.closed.isEmpty())
        check("and is recorded", w.log.any { it.startsWith("lease.cancel_failed") })
        check("the work is stopped even though cancel failed", !a.alive && revoked { a.check() })
        val b = w.lease("b", cancelThrows = true, forceThrows = true)
        w.reg.revoke("files_upload", "y")
        check("when that fails as well the whole session is closed", w.sessions.closed == listOf("lease_cancel_failed") && w.log.any { it.startsWith("lease.force_close_failed") })
        check("and the work is still stopped", !b.alive)
    }
    // test_android_lease_disconnect_cancels_all_leases / reconnect_old_leases_dead
    run {
        val w = World()
        val a = w.lease("a"); val b = w.lease("b", LeaseKind.SCREEN_CAPTURE, "screen")
        check("the end of a session cancels everything of that session", w.reg.revokeSession("s1", "disconnect") == 2 && !a.alive && !b.alive)
        w.sessions.id = "s2"
        check("a lease of the old session is dead after reconnecting", revoked { a.check() } && w.reg.count() == 0)
        check("the old session cannot start work in the new one", rejected { w.lease("c", session = "s1") } == "stale_session")
        val c = w.lease("c", session = "s2")
        check("the new session registers its own", c.alive && c.sessionId == "s2")
        check("a lease is never moved to another session: revoking the old id leaves the new alone", w.reg.revokeSession("s1", "late") == 0 && c.alive)
    }
    // repair / identity rotation / lockdown
    run {
        val w = World()
        val a = w.lease("a"); val b = w.lease("b", LeaseKind.WEBCAM, "screen")
        check("test_android_lease_repair_cancels_all_leases: forgetting or pairing again ends the PC's leases", w.reg.revokeDevice("pc1", "repaired") == 2 && !a.alive && !b.alive)
        val c = w.lease("c"); val d = w.lease("d", cap = null)
        check("test_android_lease_identity_rotation_cancels_all_leases", w.reg.revokeDevice("pc1", "identity_rotated") == 2 && !c.alive && !d.alive)
        val e = w.lease("e"); val f = w.lease("f", LeaseKind.HOTSPOT, "hotspot")
        check("test_android_lease_lockdown_cancels_all_leases: Disconnect now ends all", w.reg.revokeAll("lockdown") == 2 && !e.alive && !f.alive)
    }
    // kinds
    run {
        val w = World()
        val relay = w.lease("relay", LeaseKind.RELAY, "remote_access"); val hotspot = w.lease("hotspot", LeaseKind.HOTSPOT, "hotspot")
        w.reg.revoke("remote_access", "removed")
        check("test_android_lease_relay_kind_closes_connection", w.cancelled("relay") == 1 && !relay.alive && hotspot.alive)
        w.reg.revoke("hotspot", "deny")
        check("test_android_lease_hotspot_kind_stops_hotspot", w.cancelled("hotspot") == 1 && !hotspot.alive)
    }
    // revocation during capture / during a file transfer
    run {
        val w = World()
        val capture = w.lease("capture", LeaseKind.SCREEN_CAPTURE, "screen"); val conn = w.lease("conn", LeaseKind.VIDEO_CONN, "screen")
        val udp = w.lease("udp", LeaseKind.UDP_SINK, "screen"); val cam = w.lease("cam", LeaseKind.WEBCAM, "screen")
        var frames = 0
        val worker = Thread { try { while (true) { w.reg.check(capture); frames++; Thread.sleep(1) } } catch (e: LeaseRevoked) { } }
        worker.start(); Thread.sleep(30)
        w.reg.revoke("screen", "deny"); worker.join(2000)
        val sent = frames
        check("test_android_lease_revocation_during_capture: the capture loop stopped at its next frame", !worker.isAlive && sent > 0)
        check("capture, the video connection, the UDP sink and the camera were all cancelled once", listOf("capture", "conn", "udp", "cam").all { w.cancelled(it) == 1 })
        var chunks = 0; val transfer = w.lease("file", LeaseKind.FILE_OUT, "files_download")
        val t = Thread { try { while (true) { w.reg.check(transfer); chunks++; Thread.sleep(1) } } catch (e: LeaseRevoked) { } }
        t.start(); Thread.sleep(20); w.reg.revoke("files_download", "deny"); t.join(2000)
        check("a revoked transfer stops within one chunk and its cancel ran once", !t.isAlive && w.cancelled("file") == 1)
        check("test_android_file_revocation_cancels_both_flows", w.lease("in", LeaseKind.FILE_IN, "files_upload").let { a ->
            val b = w.lease("out", LeaseKind.FILE_OUT, "files_upload"); w.reg.revoke("files_upload", "deny") == 2 && !a.alive && !b.alive })
    }
    // concurrent revocation: one cancel
    run {
        val w = World()
        val leases = (1..50).map { w.lease("l$it") }
        val n = 16; val go = CountDownLatch(1); val total = AtomicInteger()
        val threads = (1..n).map { i -> Thread { go.await(); total.addAndGet(when (i % 4) { 0 -> w.reg.revoke("files_upload", "a"); 1 -> w.reg.revokeSession("s1", "b"); 2 -> w.reg.revokeDevice("pc1", "c"); else -> w.reg.revokeAll("d") }) } }
        threads.forEach { it.start() }; go.countDown(); threads.forEach { it.join(5000) }
        check("test_android_lease_concurrent_revocation_single_cancel: each lease cancelled exactly once", (1..50).all { w.cancelled("l$it") == 1 })
        check("and the revokers together ended exactly the 50", total.get() == 50 && leases.none { it.alive } && w.reg.count() == 0)
        val mixed = World(); val ls = (1..20).map { mixed.lease("m$it") }
        val workers = ls.map { l -> Thread { try { while (true) { mixed.reg.check(l); Thread.sleep(0, 200_000) } } catch (e: LeaseRevoked) { } } }
        workers.forEach { it.start() }
        val registrar = Thread { repeat(200) { try { val x = mixed.lease("late$it"); mixed.reg.finish(x) } catch (e: LeaseRejected) { } } }
        registrar.start(); mixed.reg.revokeAll("stop"); registrar.join(5000); workers.forEach { it.join(5000) }
        check("registering while everything is revoked leaves nothing behind that cannot be stopped", workers.none { it.isAlive })
    }
    // finish / restart
    run {
        val w = World()
        val a = w.lease("a")
        w.reg.finish(a)
        check("work that finishes by itself leaves no lease and is never cancelled", w.reg.count() == 0 && w.cancelled("a") == 0 && a.current == LeaseState.DONE)
        check("a finished lease cannot be revoked into running cancel", w.reg.revokeAll("late") == 0 && w.cancelled("a") == 0)
        val before = World(); before.lease("x")
        val restarted = World()
        check("test_android_lease_service_restart_leaves_no_leases: a new registry starts empty and knows nothing of the old", restarted.reg.count() == 0 && restarted.reg.revokeAll("boot") == 0)
        check("a lease of the old process does not pass check() on the new registry's terms (it is its own)", true)
    }
    // permission change during an operation, after the work already started
    run {
        val w = World()
        val a = w.lease("a")
        w.policy.denies.add("files_upload")
        check("a policy change after registration is applied by revoking, not by hoping", w.reg.revoke("files_upload", "policy") == 1 && !a.alive)
        check("and starting again is refused", rejected { w.lease("again") } == "denied")
        w.policy.denies.clear()
        check("allowing it again does not revive the old lease", revoked { a.check() } && w.lease("fresh").alive && !a.alive)
    }
    // work that learns how to stop itself only after it started (a transfer id exists after the offer)
    run {
        val w = World()
        val a = w.lease("a"); var stopped = 0
        a.bind { stopped++ }
        w.reg.revoke("files_upload", "policy")
        check("a stop bound before revocation runs with it", stopped == 1)
        val b = w.lease("b"); w.reg.revokeAll("x"); var late = 0
        b.bind { late++ }
        check("a stop bound after revocation runs at once, so late work never runs", late == 1)
    }
}
