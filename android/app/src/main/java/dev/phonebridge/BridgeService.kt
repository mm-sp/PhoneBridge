package dev.phonebridge

import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.BroadcastReceiver
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.net.ConnectivityManager
import android.net.Network
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.provider.Telephony
import android.util.Log
import org.json.JSONObject
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledFuture
import java.util.concurrent.TimeUnit

/**
 * Holds the live control connection to the paired PC, reconnects when it drops, and
 * routes incoming PC messages to the feature handlers.
 */
class BridgeService : Service() {

    enum class State { NOT_PAIRED, CONNECTING, CONNECTED, DISCONNECTED }

    @Volatile var state = State.DISCONNECTED
        private set
    @Volatile var stateDetail = ""
        private set
    @Volatile private var conn: Connection? = null

    /** Where the control connection to the PC goes (null when not connected): video uses it to pick its bitrate limit. */
    fun controlPeer(): java.net.InetAddress? = conn?.peerAddress
    @Volatile private var running = true
    private val wakeSignal = Object()

    val worker = Executors.newFixedThreadPool(3)
    private val outbox = Executors.newSingleThreadExecutor()   // see inOrder
    private val scheduler = Executors.newSingleThreadScheduledExecutor()
    private var infoTask: ScheduledFuture<*>? = null
    private var pingTask: ScheduledFuture<*>? = null
    private var syncTask: ScheduledFuture<*>? = null
    @Volatile private var networkAddrs: Set<String> = emptySet()
    val main = Handler(Looper.getMainLooper())

    /** Every temporary authorization on the phone: files in transit, capture, camera. See LeaseRegistry. */
    val leases = LeaseRegistry(
        clock = object : ClockPort { override fun nowMs() = android.os.SystemClock.elapsedRealtime() },
        session = object : SessionPort {
            override fun current(): Pair<String, String>? = conn?.takeIf { !it.closed }?.session?.sessionId?.takeIf { connectedTo.isNotEmpty() }?.let { connectedTo to it }
            override fun closeSession(reason: String) { conn?.endSession(reason) }
        },
        policy = object : PolicyPort { override fun denied(capability: String) = PcAccess.mode(this@BridgeService, capability) == PcAccess.Mode.DENY },
        executor = object : ExecutorPort {
            private val pool = Executors.newCachedThreadPool()
            override fun attempt(budgetMs: Long, task: () -> Unit): Boolean {
                val job = pool.submit(task)
                return try { job.get(budgetMs, java.util.concurrent.TimeUnit.MILLISECONDS); true } catch (e: Exception) { job.cancel(true); false }
            }
        },
        audit = { event, fields -> PhoneAudit.log(this, event, *fields.map { it.key to it.value }.toTypedArray()) },
    )

    lateinit var calls: Calls
    lateinit var video: VideoManager
    lateinit var screenSync: ScreenSync
    private lateinit var screenReceiver: ScreenControl.Receiver
    private var wakeLock: PowerManager.WakeLock? = null

    /** Last clipboard text exchanged, to avoid echoing a PC->phone update straight back. */
    @Volatile var lastClipText: String? = null
        set(value) {
            field = value
            if (value != null) Clipboard.forgetImage()
        }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        instance = this
        Transfer.purgeStale(this)   // abandoned partial downloads older than a week
        createChannels()
        startForeground(NOTIF_ID, buildNotification())
        // No permanent wakelock: the foreground service + open socket keep the link alive
        // while idle; the CPU lock is only held during transfers and video (holdWake/releaseWake).
        wakeLock = (getSystemService(POWER_SERVICE) as PowerManager)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "phonebridge:link").apply {
                setReferenceCounted(false)
            }
        calls = Calls(this)
        video = VideoManager(this)
        PcAccess.migrate(this)
        screenSync = ScreenSync(this)
        screenSync.onServiceCreated()   // a kill while the display was off must not leave it dark
        Relay.load(this, Store.load(this)?.fingerprint ?: "")
        registerReceivers()
        screenReceiver = ScreenControl.Receiver(this).also { it.register() }
        calls.startListening()
        Thread(::connectionLoop, "pb-connection").start()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        lastStopReason = null
        when (intent?.action) {
            ACTION_RECONNECT -> { later { dropIfRepaired() }; wake() }
            ACTION_CONNECT -> { stepAside.clear(); wake() }   // the pause flag is cleared by the press itself (MainActivity)
            ACTION_UNPAIR -> worker.execute {
                // Tell the PC to forget us too, so neither side keeps a dead pairing.
                PhoneAudit.log(this, "device.unpaired")
                leases.revokeAll("unpaired")
                main.post { Hotspot.stopLocal() }
                conn?.let { c -> runCatching { c.send("device.unpair") }; c.endSession("unpaired") }
                wake()
            }
        }
        // Not sticky: after it stops itself (disconnected) Android mustn't revive it.
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        running = false
        instance = null
        // This is the main thread, where Android refuses network writes: the goodbye leaves from a thread of its own,
        // which is given a moment before the link is closed anyway.
        leases.revokeAll("service_stopped")
        conn?.let { c ->
            val goodbye = Thread({ c.endSession("app_stopped") }, "pb-goodbye").apply { start() }
            runCatching { goodbye.join(GOODBYE_WAIT_MS) }
            c.close()
        }
        video.stopAll()
        screenSync.onServiceDestroyed()
        calls.stopListening()
        runCatching { unregisterReceiver(batteryReceiver) }
        runCatching { unregisterReceiver(smsReceiver) }
        runCatching { unregisterReceiver(screenReceiver) }
        runCatching { unregisterReceiver(hotspotReceiver) }
        runCatching { contentResolver.unregisterContentObserver(mmsObserver) }
        Hotspot.stopLocal()
        BleWake.stop(this)
        runCatching { (getSystemService(CONNECTIVITY_SERVICE) as ConnectivityManager).unregisterNetworkCallback(netCallback) }
        runCatching { if (wakeLock?.isHeld == true) wakeLock?.release() }
        scheduler.shutdownNow()
        main.removeCallbacksAndMessages(null)   // delayed work (call log, MMS) has nowhere to go now
        outbox.shutdownNow()
        worker.shutdownNow()
        super.onDestroy()
    }

    // ---------------------------------------------------------------- connection

    private fun connectionLoop() {
        var backoffMs = 2000L
        // When the link went down; null while connected. After GIVE_UP_MS of failing to
        // reconnect the service stops itself, so nothing keeps running in the background.
        var downSince: Long? = System.currentTimeMillis()
        while (running) {
            val pc = Store.load(this)
            if (pc == null) {
                stopQuietly("Not paired. Scan the QR code on your PC to pair.")
                return
            }
            if (Store.isPaused(this)) {
                stopQuietly("Disconnected from ${pc.name}. Tap Connect to PC to link again.")
                return
            }
            if (downSince != null && System.currentTimeMillis() - downSince > GIVE_UP_MS) {
                stopQuietly((if (pcBusy) "${pc.name} is still connected to another phone" else "Couldn't reach ${pc.name}") +
                    ", so PhoneBridge stopped. Tap Connect to PC to try again.")
                return
            }
            val aside = stepAside.remainingMs()
            if (aside > 0) {
                setState(State.DISCONNECTED, "${pc.name} asked this phone to step aside. It reconnects in about " +
                    "${(aside + 59_999) / 60_000} min; tap Connect to PC to reconnect now.")
                downSince = System.currentTimeMillis()   // waiting as asked is not "couldn't reach the PC"
                sleepUntilWoken(aside.coerceAtMost(30_000))
                continue
            }
            val heldOff = rates.blockedFor(pc.fingerprint)
            if (heldOff > 0) {
                setState(State.DISCONNECTED, "${pc.name} sent too many messages. Trying again shortly.")
                sleepUntilWoken(heldOff.coerceAtMost(60_000))
                continue
            }
            setState(State.CONNECTING, "Connecting to ${pc.name}…")
            val c = try {
                tryOpen(pc)
            } catch (e: BusyException) {
                waitWhileBusy(pc, e)
                continue
            } catch (e: UnpairedException) {
                stopForgotten(pc)
                return
            }
            if (c == null) {
                pcBusy = false
                setState(State.DISCONNECTED, "Can't reach ${pc.name} — is PhoneBridge open on the PC and on the same Wi-Fi?")
                sleepUntilWoken(backoffMs)
                backoffMs = (backoffMs * 2).coerceAtMost(30_000)
                continue
            }
            backoffMs = 2000L
            if (!running) { c.close(); return }   // the service was destroyed while this connection was being set up
            if (!stillPaired(pc)) { c.endSession("repaired"); continue }   // paired anew meanwhile: use the new pairing
            conn?.session?.sessionId?.let { leases.revokeSession(it, "session_replaced") }   // before the new one can register
            connectedTo = pc.fingerprint
            conn = c
            if (c.session?.pcUsedPrevious == false) Store.retirePreviousPcIdentity(this)
            PhoneAudit.log(this, "session.start", "session" to (c.session?.sessionId ?: ""), "relayed" to Relay.active)
            setState(State.CONNECTED, "Connected to ${pc.name}" + if (Relay.active) " (through the relay)" else "")
            onConnected()
            try {
                while (running && !c.closed) {
                    val env = c.recv()
                    downSince = null  // the PC is really talking to us (not busy/unpaired)
                    pcBusy = false
                    dispatch(c, env)
                }
            } catch (e: BusyException) {
                c.close()
                conn = null
                waitWhileBusy(pc, e)
                continue
            } catch (e: UnpairedException) {
                c.close()
                conn = null
                stopForgotten(pc)
                return
            } catch (e: Exception) {
                Log.i(TAG, "connection lost: $e")
            } finally {
                PhoneAudit.log(this, "session.end", "session" to (c.session?.sessionId ?: ""),
                    "how" to (if (c.peerEnded) "peer" else "abrupt"))
                c.close()
                conn = null
                c.session?.sessionId?.let { leases.revokeSession(it, "disconnected") }   // nothing it started outlives it
                Transfer.onLinkLost(c)
                PcAccess.prompts.cancel()   // nothing asked on this link can still be allowed
                infoTask?.cancel(false)
                pingTask?.cancel(false)
                syncTask?.cancel(false)
                video.stopAll()
                screenSync.onLinkDown()   // restores the display first: the PC may be gone
            }
            if (downSince == null) downSince = System.currentTimeMillis()
            if (running) setState(State.DISCONNECTED, "Disconnected from ${pc.name}, retrying…")
            sleepUntilWoken(1500)
        }
    }

    /** Ends the service and its notification; opening the app (Connect to PC) starts it again. */
    private fun stopQuietly(reason: String) {
        Log.i(TAG, "stopping: $reason")
        lastStopReason = reason
        stateDetail = reason
        state = State.DISCONNECTED
        running = false
        main.post {
            stateListener?.invoke()
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
        }
    }

    /** null = no route reached the PC. Throws [BusyException] / [UnpairedException] when the PC answered with a refusal. */
    private fun tryOpen(pc: PairedPc): Connection? {
        Relay.active = false
        // USB first: if the PC set up `adb reverse`, localhost reaches it through the cable (nothing on any network).
        // With no tunnel this is refused instantly and costs nothing.
        tryRoute { Connection.open(pc, host = Connection.USB_HOST, port = pc.lanPort) }?.let {
            Log.i(TAG, "connected over USB")
            return it
        }
        tryRoute({ e ->
            Log.i(TAG, "direct connect to ${pc.lanIp} failed: $e")
            if (e is SecureSession.HandshakeException) PhoneAudit.log(this, "auth.failed", "reason" to (e.message ?: "handshake"))
        }) { Connection.open(pc) }?.let { return it }
        val found = Mdns.find(this, pc) ?: Connection.discover(pc)
        if (found != null) {
            tryRoute({ e -> Log.i(TAG, "connect to discovered ${found.first} failed: $e") }) {
                Connection.open(pc, host = found.first, port = found.second)
            }?.let {
                if (stillPaired(pc)) Store.updateLan(this, found.first, found.second)   // never into another PC's record
                return it
            }
        }
        // Not on the PC's network: meet it at the relay, if the owner approved one for this PC.
        Relay.load(this, pc.fingerprint)
        if (Relay.host != null) {
            Relay.active = true
            tryRoute({ e ->
                Log.i(TAG, "relay connect failed: $e")
                Relay.lastError = when (e) {
                    is java.net.SocketTimeoutException -> "timed out"
                    is SecureSession.HandshakeException -> "the PC didn't pass the identity check"
                    else -> e.message ?: e.javaClass.simpleName
                }
                Relay.active = false
            }) { Connection.open(pc) }?.let { Relay.lastError = null; Relay.approval(this).used(pc.fingerprint); return it }
        }
        return null
    }

    /** Fingerprint of the pairing [conn] was made with. */
    @Volatile private var connectedTo = ""

    private fun stillPaired(pc: PairedPc) = Store.load(this)?.fingerprint == pc.fingerprint

    /** After pairing anew: a link to the previously paired PC ends, so that the connection loop takes up the new one. */
    private fun dropIfRepaired() {
        val c = conn ?: return
        val now = Store.load(this)?.fingerprint ?: return
        if (now != connectedTo) c.endSession("repaired")
    }

    /** The PC is serving another phone: say so and look again a little later. */
    private fun waitWhileBusy(pc: PairedPc, e: BusyException) {
        pcBusy = true
        setState(State.DISCONNECTED, "${pc.name} is connected to another phone (${e.otherPhone}). " +
            "Trying again for up to 2 minutes.")
        sleepUntilWoken(20_000)
    }

    /** The PC's last answer was "busy" (connection thread only). */
    private var pcBusy = false

    /** The PC no longer knows this phone: retrying cannot help, so stop and ask for a new pairing. */
    private fun stopForgotten(pc: PairedPc) =
        stopQuietly("${pc.name} forgot this phone. Tap \"Scan QR code on PC\" to pair again.")

    private fun sleepUntilWoken(ms: Long) {
        synchronized(wakeSignal) { runCatching { wakeSignal.wait(ms) } }
    }

    private var wakeHolds = 0
    private val stepAside = StepAside { android.os.SystemClock.elapsedRealtime() }

    /** Keeps the CPU awake for a transfer/stream. Always pair with [releaseWake]. */
    fun holdWake() = synchronized(this) {
        if (wakeHolds++ == 0) wakeLock?.acquire(60 * 60 * 1000L)  // 1 h safety timeout
    }

    fun releaseWake() = synchronized(this) {
        if (wakeHolds > 0 && --wakeHolds == 0) runCatching { wakeLock?.release() }
    }

    fun wake() = synchronized(wakeSignal) { wakeSignal.notifyAll() }

    private fun onConnected() {
        infoTask = scheduler.scheduleWithFixedDelay({ sendDeviceInfo() }, 0, 30, TimeUnit.SECONDS)
        pingTask = scheduler.scheduleWithFixedDelay({ send("ping") }, 30, 30, TimeUnit.SECONDS)
        syncTask = scheduler.scheduleWithFixedDelay({ runCatching { screenSync.tick() } }, 5, 5, TimeUnit.SECONDS)
        screenSync.onLinkUp()
        later { NotificationRelay.instance?.sendAll() }
        later { Clipboard.sendCurrentIfReadable(this) }
        main.post { calls.reportCurrent() }
        inOrder {
            send("screen.state", ScreenControl.state(this))
            send("volume.state", ScreenControl.volumeState(this))
        }
    }

    fun isConnected() = conn != null

    /** A rotated identity key waiting for the PC's acknowledgement (the old key keeps working meanwhile). */
    private val pendingIdentity = PendingRotation<SecureSession.Identity>()

    /** Starts rotating this phone's Ed25519 identity: the old key signs for the new one; the switch happens on the PC's
     *  ack. False: there is no connection to send it over (or no pairing). */
    fun rotateIdentity(): Boolean {
        val link = conn ?: return false
        val pc = Store.load(this) ?: return false
        val old = pc.identity ?: return false
        val fresh = pendingIdentity.offer(pc.fingerprint, link) {
            // kept on disk before it is sent: if the PC takes it and this process dies, it is still ours to install
            Store.pendingIdentity(this) ?: SecureSession.Identity.generate().also { Store.setPendingIdentity(this, it) }
        }
            ?: return true   // already on its way
        send("identity.rotate", JSONObject().put("new_pub", fresh.pubB64)
            .put("counter", Store.ownRotations(this) + 1)
            .put("sig", SecureSession.signRotation(old, pc.fingerprint, fresh.pubB64, Store.ownRotations(this) + 1)))
        return true
    }

    /** Fire-and-forget send; silently dropped when not connected. Safe from any thread. */
    fun send(type: String, payload: JSONObject = JSONObject(), re: String? = null) {
        if (!maySend(type)) return   // "Messages (read)" / "Calls and contacts" set to Deny, or refused at the prompt
        if (Looper.myLooper() == Looper.getMainLooper()) {
            // Android forbids network I/O on the main thread (NetworkOnMainThreadException),
            // and callbacks like camera/projection/call-state all arrive there.
            inOrder { send(type, payload, re) }
            return
        }
        val c = conn ?: return
        try {
            c.send(type, payload, re = re)
        } catch (e: MessageTooLarge) {
            // Nothing was written and the link is fine: say what happened where the PC is waiting for it.
            Log.w(TAG, "did not send $type: ${e.message}")
            if (type != "error") {
                send("error", JSONObject().put("message", e.message).put("request", FrameLimit.requestFor(type)))
            }
        } catch (e: Exception) {
            Log.i(TAG, "send $type failed: $e")
            c.close()
        }
    }

    fun connection(): Connection? = conn

    /** Whether data covered by the permission [feature] may go to the PC right now (see [PcAccess.mayShare]). */
    fun mayShare(feature: String) =
        PcAccess.mayShare(PcAccess.mode(this, feature), askAnswers.get(conn?.session?.sessionId ?: "", feature),
            feature in PcAccess.NEEDS_YES)

    private fun maySend(type: String) = PcAccess.sharedFeature(type)?.let { mayShare(it) } ?: true

    /** Runs [block] on a worker, or not at all once the service is gone: a late callback (an MMS result, say) must not
     *  crash the app because the workers have shut down. */
    fun later(block: () -> Unit) {
        try {
            worker.execute(block)
        } catch (e: java.util.concurrent.RejectedExecutionException) {
            Log.i(TAG, "dropped work after the service stopped")
        }
    }

    /**
     * For what the PC must hear in the order it happened (a notification's removal after the notification, "unlocked"
     * after "screen on"): [block] runs after everything handed here before it, on one thread that the PC's bulk requests
     * don't occupy. Dropped once the service is gone.
     */
    fun inOrder(block: () -> Unit) {
        try {
            outbox.execute { runCatching(block).onFailure { Log.w(TAG, "could not tell the PC: $it") } }
        } catch (e: java.util.concurrent.RejectedExecutionException) {
            Log.i(TAG, "dropped work after the service stopped")
        }
    }

    private val progressSent = HashMap<String, Pair<Long, Int>>()

    /**
     * `load.progress` for the PC's loading bars: at most ~6 per second per `what`, always
     * including 0% and 100% (PROTOCOL.md section 4b).
     */
    fun progress(what: String, done: Int, total: Int) {
        if (total <= 0) return
        val pct = (done.toLong() * 100 / total).toInt().coerceIn(0, 100)
        val now = System.currentTimeMillis()
        synchronized(progressSent) {
            val last = progressSent[what]
            val due = last == null || pct == 100 || (pct != last.second && now - last.first >= 150)
            if (!due) return
            progressSent[what] = now to pct
        }
        send("load.progress", JSONObject().put("what", what).put("done", done).put("total", total))
    }

    fun sendDeviceInfo() = later { send("device.info", DeviceInfo.collect(this)) }

    // ---------------------------------------------------------------- dispatch

    private val askPool = java.util.concurrent.Executors.newCachedThreadPool()
    private val askAnswers = PcAccess.SessionAnswers()
    private val askWaiting = PcAccess.Waiting<JSONObject>()

    /** False if this message must not be acted on because the PC is over a limit for it. */
    private fun withinLimits(c: Connection, type: String, p: JSONObject, env: JSONObject): Boolean {
        val (name, subKey) = RateLimiter.bucketFor(type, p.optString("cmd").ifEmpty { null }) ?: return true
        val verdict = limit(c, name, subKey)
        if (verdict == RateLimiter.Verdict.OK) return true
        if (verdict == RateLimiter.Verdict.DROP && type == "file.offer") {
            send("file.reject", JSONObject().put("transfer_id", p.optString("transfer_id")).put("reason", "rate_limited"))
        } else if (verdict == RateLimiter.Verdict.DROP && name in setOf("stream.start", "hotspot.request", "relay.config")) {
            send("error", JSONObject().put("message", "Too many requests: the phone is ignoring them for a while."), replyTo(env))
        }
        return false
    }

    private fun limit(c: Connection, name: String, subKey: String): RateLimiter.Verdict {
        val pc = Store.load(this)?.fingerprint ?: ""
        val verdict = rates.check(pc, name, subKey)
        if (verdict != RateLimiter.Verdict.OK && rates.auditDue(pc, name)) {
            PhoneAudit.log(this, "access.throttled", "message" to name, "reason" to "rate_limited")
        }
        if (verdict == RateLimiter.Verdict.CLOSE) later { c.endSession("rate_limited") }
        return verdict
    }

    /** Zero-trust gate: a paired PC may only do what the permission manager (PcAccess) allows for each feature. */
    private fun dispatch(c: Connection, env: JSONObject) {
        val type = env.optString("type")
        val p = env.optJSONObject("payload") ?: JSONObject()
        val req = if (env.has("req")) env.optString("req") else null
        val re = if (env.has("re")) env.optString("re") else null
        // Asked before incoming() uses the id up: the file this phone itself asked the PC for needs no permission.
        val wanted = type == "file.offer" && c.correlation.answers(re, type)
        // A file this phone asked for is bounded by its own requests, so it is not counted.
        if (!wanted && !withinLimits(c, type, p, env)) return
        c.correlation.incoming(type, req, re)?.let { why ->
            Log.w(TAG, "dropped a message from the PC: $why")
            PhoneAudit.log(this, "protocol.dropped", "message" to type.take(64), "reason" to why)
            limit(c, "bad_message", "")
            return
        }
        if (wanted && PcAccess.mode(this, "files_upload") != PcAccess.Mode.DENY) { dispatchAllowed(c, env); return }
        if (!PcAccess.hasRule(type)) {   // nothing says this may be done, so it is not
            Log.w(TAG, "refused a message with no rule: ${type.take(64)}")
            PhoneAudit.log(this, "access.denied", "message" to type.take(64), "reason" to "unmapped")
            return
        }
        // With sharing switched off there is nothing to ask about: the PC is told so.
        if (type == "notifications.sync" && !Privacy.notificationsEnabled(this)) { send("notifications.unavailable"); return }
        // Stopping a stream, and a hotspot request that is nothing known or only stops it, are handled without asking.
        val free = type == "mirror.stop" || type == "webcam.stop" || (type == "hotspot.request" &&
            (HotspotPolicy.action(p.opt("action")) == null || !HotspotPolicy.needsPermission(p.opt("action"))))
        val feature = if (free) null else PcAccess.featureFor(type)
        if (feature == null) { dispatchAllowed(c, env); return }
        when (PcAccess.mode(this, feature)) {
            PcAccess.Mode.ALLOW -> dispatchAllowed(c, env)
            PcAccess.Mode.DENY -> deny(feature, env)
            PcAccess.Mode.ASK -> {
                val sid = c.session?.sessionId ?: ""
                val each = feature in PcAccess.ASK_EVERY_TIME
                val key = "$sid/$feature"
                // A prompt is already open for this connection: don't pile up prompts. Reads wait for its answer.
                if (!each && PcAccess.canWait(type) && askWaiting.hold(key, env)) return
                val earlier = askAnswers.get(sid, feature)
                when {
                    earlier == true -> dispatchAllowed(c, env)
                    earlier == false -> deny(feature, env)
                    !each && (askWaiting.isOpen(key) || PcAccess.isPending(feature)) -> deny(feature, env)
                    else -> {
                        if (!each) askWaiting.open(key)
                        askPool.execute {
                            // A prompt that can't be shown counts as no answer (the waiting requests must still be released).
                            val answer = runCatching { PcAccess.ask(this, feature, PcAccess.describe(type, p)) }.getOrNull()
                            askAnswers.record(sid, feature, answer)
                            val requests = listOf(env) + (if (each) emptyList() else askWaiting.close(key))
                            for (request in requests) {
                                if (answer == true) runApproved(c, request, feature, each) else deny(feature, request)
                            }
                        }
                    }
                }
            }
        }
    }

    /** The user said yes, possibly long after the request: it is only carried out if the connection that asked is still
     *  the live one (not lost, replaced or ended by "Disconnect now") and the feature wasn't switched off meanwhile. */
    private fun runApproved(c: Connection, env: JSONObject, feature: String, once: Boolean) {
        if (c !== conn || c.closed || PcAccess.mode(this, feature) == PcAccess.Mode.DENY) {
            PhoneAudit.log(this, "access.denied", "feature" to feature, "message" to env.optString("type"), "reason" to "expired")
            send("error", JSONObject().put("message", "The phone's approval came too late, so nothing was done. Try again."))
            return
        }
        PhoneAudit.log(this, "access.granted", "feature" to feature, "once" to once)
        dispatchAllowed(c, env)
    }

    private fun deny(feature: String, env: JSONObject) {
        val type = env.optString("type")
        PhoneAudit.log(this, "access.denied", "feature" to feature, "message" to type)
        send("permission.denied", PcAccess.denial(feature, type, env.optJSONObject("payload") ?: JSONObject()), replyTo(env))
    }

    private fun notifyKeyChange(text: String) {
        val open = android.app.PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java),
            android.app.PendingIntent.FLAG_IMMUTABLE)
        runCatching {
            getSystemService(android.app.NotificationManager::class.java).notify(7302,
                android.app.Notification.Builder(this, CHANNEL_ALERTS)
                    .setSmallIcon(android.R.drawable.ic_lock_lock)
                    .setContentTitle("Security key changed")
                    .setContentText(text)
                    .setStyle(android.app.Notification.BigTextStyle().bigText(text))
                    .setContentIntent(open).setAutoCancel(true).build())
        }
    }

    private fun notifyRelayProposal() {
        val open = android.app.PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java),
            android.app.PendingIntent.FLAG_IMMUTABLE)
        runCatching {
            getSystemService(android.app.NotificationManager::class.java).notify(7301,
                android.app.Notification.Builder(this, CHANNEL_ALERTS)
                    .setSmallIcon(android.R.drawable.ic_lock_lock)
                    .setContentTitle("Your PC proposes remote access")
                    .setContentText("Open PhoneBridge, Security tab, to allow or decline it.")
                    .setContentIntent(open).setAutoCancel(true).build())
        }
    }

    /** The owner approved or removed remote access on the Security tab. */
    fun onRemoteAccessChanged(status: String) {
        Relay.load(this, Store.load(this)?.fingerprint ?: "")
        PhoneAudit.log(this, "relay.$status")
        worker.execute {
            send("relay.status", JSONObject().put("status", status))
            if (Relay.active && Relay.host == null) conn?.endSession("remote_access_removed")
        }
    }

    /** What the owner answered an "Ask" for [feature] in the current connection, null if nothing yet. */
    fun sessionAnswer(feature: String): Boolean? = askAnswers.get(conn?.session?.sessionId ?: "", feature)

    /** Raises the prompt for [feature] and remembers the answer for this connection. Does not block or run anything. */
    fun askInBackground(feature: String, detail: String) {
        val c = conn ?: return
        val sid = c.session?.sessionId ?: return
        if (askAnswers.get(sid, feature) != null || PcAccess.isPending(feature)) return
        askPool.execute {
            val answer = runCatching { PcAccess.ask(this, feature, detail) }.getOrNull()
            if (c === conn && !c.closed) askAnswers.record(sid, feature, answer)
        }
    }

    /** A permission was changed: what "Ask" remembered for it no longer holds. */
    /** After a permission change: earlier answers and open questions about it no longer count. */
    fun forgetAnswers(feature: String) {
        askAnswers.forget(feature)
        PcAccess.prompts.cancel(feature)
    }

    /** A permission was switched to Deny: what is running under it ends now. */
    fun onWithdrawn(feature: String) {
        worker.execute {
            val n = leases.revoke(feature, "permission_changed")
            if (n > 0) PhoneAudit.log(this, "access.revoked", "feature" to feature, "transfers" to n)
        }
        if (feature == "screen") main.post { video.stopMirror() }
        if (feature == "webcam") main.post { video.endWebcam("stopped", "Camera sharing was switched off for the PC on the phone") }
        if (feature == RemoteScreenExecutor.PERMISSION) screenSync.display.restore("the permission was switched off")
        if (feature == "hotspot") main.post { Hotspot.stopLocal() }
    }

    /** Emergency stop from the Security tab: end the session now and stay off until the user taps Connect again. */
    fun emergencyDisconnect(by: LocalIntent) {
        if (!Store.setPaused(this, true, by)) return
        PhoneAudit.log(this, "session.disconnect_all")
        Transfer.pool.execute { leases.revokeAll("lockdown") }
        main.post { Hotspot.stopLocal() }
        worker.execute { conn?.endSession("emergency") }
        wake()
    }

    /** The id a reply to [env] must carry, if it has one. */
    private fun replyTo(env: JSONObject): String? = if (env.has("req")) env.optString("req") else null

    private fun dispatchAllowed(c: Connection, env: JSONObject) {
        val type = env.optString("type")
        val p = env.optJSONObject("payload") ?: JSONObject()
        val re = replyTo(env)
        fun bg(block: () -> Unit) = bg(type, block)
        // Work a PC request does on the main thread: a failure there is reported like any other, not left to end the app.
        fun onMain(block: () -> Unit) = main.post {
            reportFailures(block) { send("error", JSONObject().put("message", it)) }
        }
        when (type) {
            "file.offer" -> Transfer.pool.execute {
                runCatching { Files.receive(this, p) }.onFailure { Log.w(TAG, "file receive failed", it) }
            }
            "hotspot.request" -> main.post { runCatching { Hotspot.handle(this, c, p, re) } }
            "file.cancel" -> Transfer.cancel(p.optString("transfer_id"))
            "file.accept" -> Transfer.onAnswer(p, rejected = false)
            "file.reject" -> Transfer.onAnswer(p, rejected = true)
            "file.done", "pong" -> {}
            // The PC's permissions refused something sent to it. A refused file offer gets no file.reject.
            "permission.denied" -> if (p.optString("type") == "file.offer") {
                Transfer.onAnswer(p.put("reason", "the PC doesn't allow it (PhoneBridge on the PC, Security tab)"), rejected = true)
            }
            "session.end" -> {
                // The PC closed this session on purpose (authenticated, unlike a bare TCP close): it was not truncated.
                c.peerEnded = true
                Log.i(TAG, "PC ended the session: ${p.optString("reason")}")
                c.close()
            }
            "ping" -> send("pong")
            "link.disconnect" -> {
                // The PC asked us to step aside (e.g. to let another phone connect). Ten minutes, never a stored pause.
                PhoneAudit.log(this, if (stepAside.requested()) "link.disconnect.received" else "link.disconnect.ignored")
                c.close()
            }

            "identity.rotate" -> {
                // The PC announces a new identity key, vouched for by the one we already trust (PROTOCOL.md 1h).
                val pc = Store.load(this)
                val newPub = p.optString("new_pub")
                val counter = p.optInt("counter", 0)
                val outcome = if (pc == null) RotationRule.REFUSE else RotationRule.decide(
                    pc.pcIdentityPub, pc.pcIdentityPrev, Store.pcRotations(this), newPub, counter,
                ) { key -> SecureSession.verifyRotation(key, pc.fingerprint, newPub, p.optString("sig"), counter) }
                if (outcome == RotationRule.APPLY) {
                    Store.setPcIdentity(this, newPub, counter)
                    leases.revokeDevice(connectedTo, "identity_rotated")
                    PhoneAudit.log(this, "identity.rotated", "who" to "pc", "new_fp" to SecureSession.fingerprint(newPub))
                    notifyKeyChange("Your PC has a new identity key. The change was signed by the key it had before.")
                }
                if (outcome == RotationRule.REFUSE) Log.w(TAG, "ignored an identity rotation that the trusted PC key did not sign")
                else send("identity.rotated", JSONObject().put("new_pub", newPub))
            }
            // The PC accepted our new identity key.
            "identity.rotated" -> {
                val newPub = p.optString("new_pub")
                // the waiting key, from memory or (after a restart) from disk
                Store.pendingIdentity(this)?.takeIf { it.pubB64 == newPub }?.let { accepted ->
                    pendingIdentity.acknowledged({ it.pubB64 == newPub }) { }
                    Store.setIdentity(this, accepted)
                    leases.revokeDevice(connectedTo, "identity_rotated")
                    PhoneAudit.log(this, "identity.rotated", "who" to "phone", "new_fp" to SecureSession.fingerprint(accepted.pubB64))
                    notifyKeyChange("This phone's identity key was changed and the PC accepted it.")
                }
            }
            "device.info_request" -> {
                sendDeviceInfo()
                // Screen and volume state are part of the same permission: nothing was sent before the yes.
                inOrder {
                    send("screen.state", ScreenControl.state(this))
                    send("volume.state", ScreenControl.volumeState(this))
                }
            }
            "notifications.sync" -> worker.execute { NotificationRelay.instance?.sendAll() ?: send("notifications.unavailable") }
            "notification.action" -> NotificationRelay.instance?.handleAction(p)
            "clipboard.update" -> {
                if (p.has("image")) onMain { Clipboard.setImageFromPc(this, p.optString("image")) }
                else setClipboardFromPc(p.optString("text"))
                main.post { pcListener?.invoke(type, p) }
            }
            // A frame of the PC's screen: the JPEG follows as one raw frame (read it now).
            "pc.screen_frame" -> {
                val jpeg = c.recvRaw()
                val listener = pcFrameListener ?: return
                android.graphics.BitmapFactory.decodeByteArray(jpeg, 0, jpeg.size)?.let { bmp -> main.post { listener(bmp) } }
            }
            "pc.clipboard" -> onPcClipboard(c, p)
            // What this phone may do on that PC, as the PC says; kept with the connection it came over.
            "pc.permissions" -> {
                pcPermissions = c to (p.optJSONArray("permissions") ?: org.json.JSONArray())
                main.post { pcListener?.invoke(type, p) }
            }
            in PanelCatalog.TAB_REPLIES ->
                main.post { pcListener?.invoke(type, p) }

            "sms.list_threads" -> bg {
                send("sms.thread_list", Sms.threads(this, p.optInt("offset", 0), p.optInt("limit", 20)) { d, t -> progress("sms.threads", d, t) }, re)
            }
            "sms.get_thread" -> bg {
                send("sms.thread_messages", Sms.thread(this, p.optString("thread_id"), p.optInt("offset", 0), p.optInt("limit", 20)) { d, t ->
                    progress("sms.thread", d, t)
                }, re)
            }
            "relay.config" -> {
                val result = Relay.propose(this, Store.load(this)?.fingerprint ?: "", p.opt("host"), p.opt("port"))
                if (result == RelayApproval.Result.PROPOSED || result == RelayApproval.Result.INVALID) {
                    PhoneAudit.log(this, "relay.proposed", "result" to result.name.lowercase())
                }
                if (result == RelayApproval.Result.PROPOSED) notifyRelayProposal()
                send("relay.status", JSONObject().put("status", result.name.lowercase()))
            }
            "sms.send" -> bg { Sms.send(this, p.optString("number"), p.optString("text")) }
            "sms.send_mms" -> bg {
                val to = p.optJSONArray("numbers")?.let { arr -> (0 until arr.length()).map { arr.getString(it) } }
                    ?: listOf(p.optString("number"))
                Mms.send(this, p.optString("request_id"), to, p.optString("text"), p.optJSONArray("attachments") ?: org.json.JSONArray())
            }

            "calls.history_request" -> bg {
                send("calls.history", calls.history(p.optInt("offset", 0), p.optInt("limit", 20)) { d, t -> progress("calls.history", d, t) }, re)
            }
            "contacts.list_request" -> bg {
                send("contacts.list", calls.contacts(p.optInt("offset", 0), p.optInt("limit", 50)) { d, t -> progress("contacts", d, t) }, re)
            }
            "call.dial" -> onMain { calls.dial(p.optString("number")) }
            "call.action" -> onMain { calls.action(p.optString("action")) }

            "photos.list" -> bg {
                send("photos.list_result", Photos.list(this, p.optInt("offset", 0), p.optInt("limit", 60)) { d, t -> progress("photos", d, t) }, re)
            }
            "photos.get" -> fetch(c, JSONObject().put("photo_id", p.optString("id"))) { Photos.sendPhoto(this, p.optString("id"), re) }
            "files.list" -> bg { send("files.list_result", Files.list(p.optString("path", "")) { d, t -> progress("files", d, t) }, re) }
            "files.get" -> fetch(c, JSONObject().put("source_path", p.optString("path"))) { Files.sendFile(this, p.optString("path"), re) }

            "apps.list_request" -> bg { send("apps.list", Apps.list(this) { d, t -> progress("apps", d, t) }, re) }
            "apps.launch" -> onMain { Apps.launch(this, p.optString("pkg")) }

            "mirror.start" -> onMain {
                val app = p.optString("app")
                if (app.isNotEmpty()) video.requestAppStream(app) else video.requestMirror()
            }
            "mirror.stop" -> onMain { video.stopMirror() }
            "mirror.input" -> when (if (p.optString("kind") == "key") p.optString("key") else "") {
                // These work without the accessibility service (except lock).
                "wake", "unlock" -> onMain { ScreenControl.wakeAndUnlock(this) }
                "lock" -> onMain { ScreenControl.lock(this) }
                "volume_up", "volume_down", "volume_mute" -> onMain { ScreenControl.volume(this, p.optString("key")) }
                "copy" -> InputService.instance?.copySelection() ?: send("mirror.status", JSONObject().put("state", "no_input")
                    .put("message", "Turn on PhoneBridge remote control in the phone's Accessibility settings to copy from it"))
                else -> InputService.handle(p)
            }
            // Screen-sync session commands (validated, de-duplicated and session-bound inside ScreenSync).
            "sync.command", "sync.ack" -> screenSync.onEnvelope(type, p)
            "screen.state_request" -> bg {
                send("screen.state", ScreenControl.state(this))
                send("volume.state", ScreenControl.volumeState(this))
            }
            "webcam.start" -> onMain { video.startWebcam(p.optString("facing", "back")) }
            "webcam.switch" -> onMain { video.switchWebcam(p.optString("facing", "")) }
            "webcam.stop" -> onMain { video.stopWebcam() }
            else -> Log.i(TAG, "unhandled message type $type")
        }
    }

    /** Runs [block] on a worker; a failure is reported naming the [request], so the PC's tab that is waiting for its
     *  answer can stop and show the reason. */
    private fun bg(request: String, block: () -> Unit) = worker.execute {
        reportFailures(block) { send("error", JSONObject().put("message", it).put("request", request)) }
    }

    /** Sends the PC a file it asked for on [c]. A failure names the request ([about]), so the PC stops waiting for that
     *  file; once [c] is gone it is not reported at all, or it would end the same request made again on a new link. */
    private fun fetch(c: Connection, about: JSONObject, block: () -> Unit) = Transfer.pool.execute {
        reportFailures(block) { if (c === conn) send("error", about.put("message", it)) }
    }

    private fun reportFailures(block: () -> Unit, report: (String) -> Unit) {
        try {
            block()
        } catch (e: SecurityException) {
            report("Permission missing on phone: ${e.message}")
        } catch (e: Exception) {
            Log.w(TAG, "handler failed", e)
            report(e.message ?: e.toString())
        }
    }

    private val clipRequest = ClipRequest(
        { java.util.UUID.randomUUID().toString().replace("-", "") }, { android.os.SystemClock.elapsedRealtime() })

    /** "Get PC clipboard", from the person's own tap only. Returns what to tell them. */
    fun requestPcClipboard(): String {
        val link = connection() ?: return "Not connected to the PC"
        if (!isConnected()) return "Not connected to the PC"
        val id = clipRequest.begin(link) ?: return "Still waiting for the PC's answer"
        PhoneAudit.log(this, "clipboard.requested")
        send("pc.clipboard_get", JSONObject().put("id", id))
        return "Asking the PC…"
    }

    private fun onPcClipboard(c: Connection, p: JSONObject) {
        if (!clipRequest.take(p.optString("id"), c)) return   // not asked for, late or repeated: nothing happens
        val state = p.optString("state")
        val text = p.optString("text")
        PhoneAudit.log(this, "clipboard.answered", "result" to state.take(20))
        main.post {
            var shown = when (state) {
                "ok" -> "PC clipboard copied to this phone"
                "empty" -> "The PC's clipboard has no text"
                "unsupported" -> "The PC's clipboard holds something that can't be sent"
                "too_large" -> "The PC's clipboard is too large to send"
                "busy" -> "Asked too soon: try again in a moment"
                "pending" -> "Waiting for approval on the PC, then tap again"
                else -> "Reading the PC's clipboard isn't allowed"
            }
            if (state == "ok") {
                val set = text.isNotEmpty() && text.length <= ClipRequest.MAX_CHARS && runCatching {
                    (getSystemService(CLIPBOARD_SERVICE) as ClipboardManager)
                        .setPrimaryClip(ClipData.newPlainText(Clipboard.SYNCED_LABEL, text))
                }.isSuccess
                if (set) {
                    lastClipText = text   // so it isn't sent straight back
                    Clipboard.scheduleClear(this)
                } else shown = "The phone's clipboard didn't take that text"
            }
            android.widget.Toast.makeText(this, shown, android.widget.Toast.LENGTH_SHORT).show()
        }
    }

    private fun setClipboardFromPc(text: String) = main.post {
        if (!Clipboard.allowed(this)) return@post
        lastClipText = text
        // Android carries only about a megabyte to its clipboard; more throws, which on this thread would end the app.
        val set = runCatching {
            (getSystemService(CLIPBOARD_SERVICE) as ClipboardManager)
                .setPrimaryClip(ClipData.newPlainText(Clipboard.SYNCED_LABEL, text))
        }
        if (set.isFailure) {
            lastClipText = null
            Log.w(TAG, "text from the PC was not put on the clipboard: ${set.exceptionOrNull()?.javaClass?.simpleName}")
            send("error", JSONObject().put("message", "The phone's clipboard didn't take that text (it may be too long)"))
            return@post
        }
        Clipboard.scheduleClear(this)   // synced text doesn't linger on the clipboard
    }

    // ---------------------------------------------------------------- receivers

    private val batteryReceiver = object : BroadcastReceiver() {
        private var lastPct = -1
        private var lastPlugged = -1
        override fun onReceive(ctx: Context, intent: Intent) {
            val level = intent.getIntExtra("level", -1)
            val plugged = intent.getIntExtra("plugged", 0)
            if (level != lastPct || plugged != lastPlugged) {
                lastPct = level; lastPlugged = plugged
                if (isConnected()) sendDeviceInfo()
            }
        }
    }

    private val smsReceiver = object : BroadcastReceiver() {
        override fun onReceive(ctx: Context, intent: Intent) {
            val msgs = Telephony.Sms.Intents.getMessagesFromIntent(intent) ?: return
            if (msgs.isEmpty()) return
            val address = msgs[0].displayOriginatingAddress ?: ""
            val body = msgs.joinToString("") { it.displayMessageBody ?: "" }
            val ts = msgs[0].timestampMillis
            inOrder { send("sms.new", Sms.incoming(this@BridgeService, address, body, ts)) }
        }
    }

    /** A picture/group message arrived or was stored: refresh that conversation on the PC. */
    private val mmsObserver = object : android.database.ContentObserver(Handler(Looper.getMainLooper())) {
        private val fire = Runnable { later { runCatching { announceNewestMms() } } }
        override fun onChange(selfChange: Boolean) {
            main.removeCallbacks(fire)
            main.postDelayed(fire, 2500)  // the MMS arrives in several writes; wait for them to settle
        }
    }

    private fun announceNewestMms() {
        // Even the sender of a picture message stays on the phone while the PC may not read messages.
        if (!isConnected() || !mayShare("sms")) return
        contentResolver.query(android.provider.Telephony.Mms.CONTENT_URI,
            arrayOf(android.provider.Telephony.Mms._ID, android.provider.Telephony.Mms.THREAD_ID, android.provider.Telephony.Mms.MESSAGE_BOX),
            null, null, "${android.provider.Telephony.Mms.DATE} DESC LIMIT 1")?.use { c ->
            if (!c.moveToFirst()) return
            val tid = c.getString(1) ?: return
            val incoming = c.getInt(2) == android.provider.Telephony.Mms.MESSAGE_BOX_INBOX
            val address = Sms.mmsAddress(this, c.getString(0), incoming)
            // "mms": this only announces a picture message; it confirms nothing the PC may still be waiting for.
            send("sms.sent", JSONObject().put("thread_id", tid).put("address", address).put("mms", true))
            send("sms.thread_messages", Sms.thread(this, tid, 0, 20))
        }
    }

    /** Hotspot switched on/off: the PC's address changes, so look for it again right away. */
    private val hotspotReceiver = object : BroadcastReceiver() {
        override fun onReceive(ctx: Context, intent: Intent) {
            val state = intent.getIntExtra("wifi_state", -1)
            if (state == 13 /* AP enabled */ || state == 11 /* AP disabled */) {
                main.postDelayed({ dropStaleLink("hotspot ${if (state == 13) "on" else "off"}") }, 2000)
            }
        }
    }

    private val netCallback = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) {
            if (conn == null) wake()
        }

        override fun onLost(network: Network) = dropStaleLink("network lost")

        override fun onLinkPropertiesChanged(network: Network, lp: android.net.LinkProperties) {
            val addrs = lp.linkAddresses.map { it.address.hostAddress ?: "" }.toSet()
            val previous = networkAddrs
            networkAddrs = addrs
            // Moved to another Wi-Fi / got a new IP: the old TCP link is silently dead.
            if (previous.isNotEmpty() && previous != addrs) dropStaleLink("network changed")
        }
    }

    private fun dropStaleLink(why: String) {
        val c = conn ?: run { wake(); return }
        Log.i(TAG, "dropping connection: $why")
        later { c.close() }
        wake()
    }

    @SuppressLint("MissingPermission")
    private fun registerReceivers() {
        registerReceiver(batteryReceiver, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        registerReceiver(smsReceiver, IntentFilter(Telephony.Sms.Intents.SMS_RECEIVED_ACTION))
        registerReceiver(hotspotReceiver, IntentFilter(Net.ACTION_AP_STATE_CHANGED))
        runCatching { contentResolver.registerContentObserver(android.net.Uri.parse("content://mms"), true, mmsObserver) }
        runCatching {
            (getSystemService(CONNECTIVITY_SERVICE) as ConnectivityManager).registerDefaultNetworkCallback(netCallback)
        }
    }

    // ---------------------------------------------------------------- notification / state

    private fun setState(s: State, detail: String) {
        state = s
        stateDetail = detail
        if (s == State.CONNECTED) BleWake.stop(this) else if (s == State.DISCONNECTED) BleWake.start(this)
        main.post {
            (getSystemService(NOTIFICATION_SERVICE) as NotificationManager).notify(NOTIF_ID, buildNotification())
            stateListener?.invoke()
        }
    }

    private fun createChannels() {
        val nm = getSystemService(NOTIFICATION_SERVICE) as NotificationManager
        nm.createNotificationChannel(NotificationChannel(CHANNEL_STATUS, "Connection status", NotificationManager.IMPORTANCE_LOW))
        nm.createNotificationChannel(NotificationChannel(CHANNEL_ALERTS, "PC requests", NotificationManager.IMPORTANCE_HIGH))
    }

    private fun buildNotification(): Notification {
        val open = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
        val clip = PendingIntent.getActivity(
            this, 1, Intent(this, ClipboardSendActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
            PendingIntent.FLAG_IMMUTABLE,
        )
        return Notification.Builder(this, CHANNEL_STATUS)
            .setSmallIcon(R.drawable.ic_stat)
            .setContentTitle(if (state == State.CONNECTED) "Linked to PC" else "PhoneBridge")
            .setContentText(stateDetail.ifEmpty { "Starting…" })
            .setContentIntent(open)
            .setOngoing(true)
            .addAction(Notification.Action.Builder(null, "Send clipboard to PC", clip).build())
            .build()
    }

    /** Heads-up notification the user taps when Android blocks us from opening a screen directly. */
    fun alert(id: Int, title: String, text: String, intent: Intent) {
        val pi = PendingIntent.getActivity(this, id, intent, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val n = Notification.Builder(this, CHANNEL_ALERTS)
            .setSmallIcon(R.drawable.ic_stat)
            .setContentTitle(title)
            .setContentText(text)
            .setContentIntent(pi)
            .setAutoCancel(true)
            .build()
        (getSystemService(NOTIFICATION_SERVICE) as NotificationManager).notify(id, n)
    }

    companion object {
        /** For the life of the process, so that neither a reconnect nor a restart of the service refills a limit. */
        private val rates = RateLimiter({ android.os.SystemClock.elapsedRealtime() })
        const val TAG = "PhoneBridge"
        const val NOTIF_ID = 1
        const val CHANNEL_STATUS = "status"
        const val CHANNEL_ALERTS = "alerts"
        const val ACTION_RECONNECT = "dev.phonebridge.RECONNECT"
        const val ACTION_UNPAIR = "dev.phonebridge.UNPAIR"
        const val ACTION_CONNECT = "dev.phonebridge.CONNECT"

        @Volatile var instance: BridgeService? = null
        /** The phone app's PC-control tabs listen here (main thread). */
        @Volatile var pcListener: ((String, JSONObject) -> Unit)? = null
        @Volatile var pcPermissions: Pair<Connection, org.json.JSONArray>? = null
        @Volatile var pcFrameListener: ((android.graphics.Bitmap) -> Unit)? = null
        /** Why the service last stopped itself, shown on the main screen. */
        @Volatile var lastStopReason: String? = null
        private const val GIVE_UP_MS = 2 * 60_000L
        private const val GOODBYE_WAIT_MS = 1_000L
        var stateListener: (() -> Unit)? = null

        fun start(ctx: Context, action: String? = null) {
            val i = Intent(ctx, BridgeService::class.java).setAction(action)
            ctx.startForegroundService(i)   // minSdk is 26
        }
    }
}

class BootReceiver : BroadcastReceiver() {
    override fun onReceive(ctx: Context, intent: Intent) {
        // Only the two system broadcasts this receiver is registered for; anything else (an app sending us a look-alike
        // intent) is ignored.
        if (intent.action != Intent.ACTION_BOOT_COMPLETED && intent.action != Intent.ACTION_MY_PACKAGE_REPLACED) return
        if (Store.load(ctx) != null) BridgeService.start(ctx)
    }
}
