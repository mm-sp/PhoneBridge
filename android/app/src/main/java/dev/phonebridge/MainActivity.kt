package dev.phonebridge

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.content.ComponentName
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Bundle
import android.os.PowerManager
import android.provider.Settings
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import com.google.zxing.integration.android.IntentIntegrator
import org.json.JSONObject

class MainActivity : Activity(), LocalHost {
    override val localInstance: Long = kotlin.random.Random.nextLong()
    override val hostResumed: Boolean get() = Companion.resumed

    private lateinit var statusText: TextView
    private lateinit var pairedText: TextView
    private lateinit var checklist: LinearLayout
    private lateinit var unpairBtn: Button
    private lateinit var connectBtn: Button
    private lateinit var scanBtn: Button
    private lateinit var pinBtn: Button
    private lateinit var setupTitle: TextView
    private val todoRows = mutableListOf<View>()
    private val doneRows = mutableListOf<View>()

    private val runtimePermissions = arrayOf(
        Manifest.permission.READ_SMS, Manifest.permission.SEND_SMS, Manifest.permission.RECEIVE_SMS,
        Manifest.permission.READ_CONTACTS, Manifest.permission.READ_CALL_LOG, Manifest.permission.READ_PHONE_STATE,
        Manifest.permission.CALL_PHONE, Manifest.permission.ANSWER_PHONE_CALLS,
        Manifest.permission.READ_EXTERNAL_STORAGE, Manifest.permission.WRITE_EXTERNAL_STORAGE,
        Manifest.permission.CAMERA, Manifest.permission.ACCESS_FINE_LOCATION,
    ) + (if (android.os.Build.VERSION.SDK_INT >= 31) arrayOf(Manifest.permission.BLUETOOTH_SCAN) else emptyArray())

    override fun onCreate(savedInstanceState: Bundle?) {
        PcAccess.migrate(this)
        super.onCreate(savedInstanceState)
        window.statusBarColor = Ui.BG
        setContentView(buildShell())
        applyOrientation()
        // An explicit launch (launcher icon, notification tap) is origin USER and is forwarded to the PC; a launch caused
        // by a sync command carries EXTRA_ORIGIN=auto and is not (no ping-pong). A restore after process death is not a launch.
        if (savedInstanceState == null) reportLaunch(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        reportLaunch(intent)
    }

    private fun reportLaunch(intent: Intent?) {
        val origin = if (intent?.getStringExtra(EXTRA_ORIGIN) == Origin.AUTO.wire) Origin.AUTO else Origin.USER
        launchGate.launched(origin == Origin.AUTO)
        if (origin == Origin.AUTO) BridgeService.instance?.screenSync?.onUserOpenedApp(origin)
    }

    private val launchGate = LaunchGate()

    override fun dispatchTouchEvent(ev: android.view.MotionEvent): Boolean {
        if (ev.actionMasked == android.view.MotionEvent.ACTION_DOWN) {
            val touch = launchGate.touch(ev.flags and android.view.MotionEvent.FLAG_WINDOW_IS_OBSCURED != 0)
            if (touch.forwardLaunch) {
                val sync = BridgeService.instance?.screenSync
                if (sync != null) sync.onUserOpenedApp(Origin.USER)
                else ScreenSync.pendingOpen = true   // service not up yet: forwarded when the link is
            }
            // Delayed, so that a tap on "Send clipboard to PC now" is handled (and reported) by that button first.
            if (touch.first) statusHandler.postDelayed({ if (resumed) Clipboard.sendIfNew(this) }, 400)
        }
        return super.dispatchTouchEvent(ev)
    }

    override fun onStop() {
        launchGate.hidden()
        super.onStop()
    }

    override fun onResume() {
        super.onResume()
        resumed = true
        LocalIntentGate.enter(this)
        BridgeService.stateListener = { runOnUiThread { refresh(); followLink() } }
        BridgeService.pcListener = ::routePcMessage
        followLink(reload = false)   // it may have changed while the app was in the background
        current?.onShow()
        // Opening the app (re)starts the link; it stops itself again if it can't connect.
        if (Store.load(this) != null && !Store.isPaused(this)) {
            BridgeService.instance?.let { if (!it.isConnected()) it.wake() } ?: BridgeService.start(this)
        }
        refresh()
        offerPermissionChoices()
        laterPrompts.clear()   // coming back to the app shows a question put off with "Later" again
        promptTicker.run()
    }

    private var choicesDialog: android.app.Dialog? = null
    private var choicesOffered = false

    /** Once per run of the app while paired and never saved; "Not now" leaves a reminder in the setup list. */
    private fun offerPermissionChoices() {
        if (choicesOffered || Store.load(this) == null || !PcAccess.choicesPending(this)) return
        choicesOffered = true
        showPermissionChoices()
    }

    private fun showPermissionChoices() {
        if (choicesDialog?.isShowing == true) return
        choicesDialog = PermissionScreen(this) { refresh() }.show()
    }

    override fun onPause() {
        resumed = false
        LocalIntentGate.leave(this)
        statusHandler.removeCallbacks(promptTicker)
        closePrompt()
        BridgeService.stateListener = null
        BridgeService.pcListener = null
        current?.onHide()
        super.onPause()
    }

    // ---- a question from the PC that is waiting for Allow or Deny (see PcAccess.ask)
    private val statusHandler = android.os.Handler(android.os.Looper.getMainLooper())
    private var promptDialog: AlertDialog? = null
    private var promptShown: PendingPrompts.Prompt? = null
    private val laterPrompts = HashSet<String>()
    private val promptTicker = object : Runnable {
        override fun run() {
            showPendingPrompt()
            statusHandler.postDelayed(this, 1000)
        }
    }

    private var promptCountdown: TextView? = null
    private var promptWarned = false

    private fun closePrompt() {
        promptShown = null
        promptCountdown = null
        promptDialog?.dismiss()
        promptDialog = null
    }

    private fun showPendingPrompt() {
        val live = PcAccess.prompts.live()
        promptShown?.let { shown ->
            if (live.none { it === shown }) {   // answered elsewhere, expired or withdrawn
                if (shown.deadline <= android.os.SystemClock.elapsedRealtime()) say(PromptText.EXPIRED)
                closePrompt()
            }
        }
        val p = promptShown ?: live.firstOrNull { it.key !in laterPrompts } ?: return
        val seconds = maxOf(0L, (p.deadline - android.os.SystemClock.elapsedRealtime()) / 1000)
        promptCountdown?.let { countdown ->
            countdown.text = PromptText.countdown(seconds)
            PromptText.warning(seconds, promptWarned)?.let { promptWarned = true; countdown.announceForAccessibility(it) }
            return
        }
        promptShown = p
        promptWarned = false
        val label = PcAccess.FEATURES[p.feature] ?: p.feature
        // The countdown has a view of its own that screen readers skip: rewriting the question every second would make
        // TalkBack start reading it again.
        val countdown = TextView(this).apply {
            text = PromptText.countdown(seconds)
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            setPadding(dp(24), 0, dp(24), 0)
        }
        promptCountdown = countdown
        val dialog = AlertDialog.Builder(this)
            .setTitle(PromptText.title(label))
            .setMessage(PromptText.body(Store.load(this)?.name ?: "your paired PC", label, p.detail,
                p.feature in PcAccess.ASK_EVERY_TIME))
            .setView(countdown)
            .setPositiveButton("Allow") { _, _ -> PcAccess.answer(p.key, true); closePrompt() }
            .setNegativeButton("Deny") { _, _ -> PcAccess.answer(p.key, false); closePrompt() }
            .setNeutralButton("Later") { _, _ -> laterPrompts.add(p.key); closePrompt() }
            .setOnCancelListener { laterPrompts.add(p.key); closePrompt() }
            .create()
        promptDialog = dialog
        dialog.show()
        // Another app drawn over the button must not be able to collect the tap.
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).filterTouchesWhenObscured = true
    }

    private fun say(message: String) {
        Toast.makeText(this, message, Toast.LENGTH_LONG).show()
        window.decorView.announceForAccessibility(message)
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        // The only moment Android 10+ lets us read the clipboard: while we're focused. Not for a screen another app may
        // have just put in front of the owner: see LaunchGate.
        if (hasFocus && launchGate.touched) Clipboard.sendIfNew(this)
    }

    // ------------------------------------------------------------------ UI

    // ------------------------------------------------------------------ tabs

    private lateinit var panels: List<PcPanel>
    private lateinit var filesPanel: FilesPanel
    private lateinit var content: android.widget.FrameLayout
    private lateinit var homeView: View
    private val tabButtons = ArrayList<Button>()
    private lateinit var headerTitle: TextView
    private lateinit var headerChip: TextView
    private var currentIndex = 0
    private var current: PcPanel? = null

    private lateinit var root: LinearLayout
    private lateinit var right: LinearLayout
    private lateinit var railScroll: ScrollView
    private lateinit var railBar: LinearLayout
    private lateinit var stripScroll: android.widget.HorizontalScrollView
    private lateinit var stripBar: LinearLayout

    private fun isPortrait() = resources.configuration.orientation == android.content.res.Configuration.ORIENTATION_PORTRAIT

    /**
     * Home (pairing/setup) + the "control this PC" tabs.
     * Landscape: a scrollable column of tabs on the left (1/4 of the width), the selected tab in the remaining 3/4.
     * Portrait: the selected tab fills the screen and the tabs sit in a scrollable strip along the bottom.
     */
    private fun buildShell(): View {
        filesPanel = FilesPanel(this)
        panels = PanelCatalog.TITLES.map { title ->
            when (title) {
                "Device" -> DevicePanel(this)
                "Files" -> filesPanel
                "Screen" -> ScreenPanel(this)
                "Apps" -> AppsPanel(this)
                "Ports" -> PortsPanel(this)
                "Servers" -> ServersPanel(this)
                "Security" -> SecurityPanel(this)
                else -> error("no panel for $title")
            }
        }
        homeView = buildUi()
        content = android.widget.FrameLayout(this)

        railBar = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(10), dp(12), dp(10), dp(12)) }
        stripBar = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; setPadding(dp(6), dp(4), dp(6), dp(4)) }
        val titles = listOf("Home") + panels.map { it.title }
        titles.forEachIndexed { i, t ->
            val b = Button(this).apply {
                text = t
                // Line icons in the laptop app's style, tinted with the label colour.
                TAB_ICONS[t]?.let { res ->
                    setCompoundDrawablesRelativeWithIntrinsicBounds(getDrawable(res)?.mutate(), null, null, null)
                    compoundDrawablePadding = dp(14)
                }
                isAllCaps = false
                stateListAnimator = null
                textSize = 14f
                minHeight = dp(48); minimumHeight = dp(48)   // 48dp touch target; grows with large font sizes
                setOnClickListener { selectTab(i) }
            }
            tabButtons.add(b)
        }
        right = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        val header = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(18), dp(10), dp(14), dp(6))
        }
        headerTitle = Ui.text(this, "", 20f, bold = true)
        androidx.core.view.ViewCompat.setAccessibilityHeading(headerTitle, true)
        header.addView(headerTitle, LinearLayout.LayoutParams(0, -2, 1f))
        headerChip = Ui.chip(this, "", Ui.MUTED, Ui.SURFACE2)
        headerChip.accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE   // announces connect/disconnect
        header.addView(headerChip)
        right.addView(header)
        right.addView(content, LinearLayout.LayoutParams(-1, 0, 1f))
        root = LinearLayout(this).apply { setBackgroundColor(Ui.BG) }
        railScroll = ScrollView(this).apply {
            isVerticalScrollBarEnabled = false
            setBackgroundColor(Ui.RAIL)
            addView(railBar)
        }
        stripScroll = android.widget.HorizontalScrollView(this).apply {
            isHorizontalScrollBarEnabled = false
            setBackgroundColor(Ui.RAIL)
            addView(stripBar)
        }
        selectTab(0)
        return root
    }

    /** Re-arranges the same views for the current orientation (the activity handles rotation itself, it is not recreated). */
    private fun applyOrientation() {
        val portrait = isPortrait()
        // Landscape screens are short: hide the status bar there so the tabs 
        // get that space. In portrait keep it.
        @Suppress("DEPRECATION")
        if (portrait) window.clearFlags(android.view.WindowManager.LayoutParams.FLAG_FULLSCREEN)
        else window.addFlags(android.view.WindowManager.LayoutParams.FLAG_FULLSCREEN)

        root.removeAllViews()
        railBar.removeAllViews()
        stripBar.removeAllViews()
        if (portrait) {
            root.orientation = LinearLayout.VERTICAL
            tabButtons.forEach { b ->
                b.gravity = Gravity.CENTER
                b.setPadding(dp(12), dp(4), dp(12), dp(4))
                val icon = b.compoundDrawablesRelative[0] ?: b.compoundDrawablesRelative[1]
                b.setCompoundDrawablesRelativeWithIntrinsicBounds(null, icon, null, null)
                b.compoundDrawablePadding = dp(2)
                b.textSize = 12f
                stripBar.addView(b, LinearLayout.LayoutParams(-2, -2).apply { marginEnd = dp(4) })
            }
            root.addView(right, LinearLayout.LayoutParams(-1, 0, 1f))
            root.addView(stripScroll, LinearLayout.LayoutParams(-1, -2))
        } else {
            root.orientation = LinearLayout.HORIZONTAL
            railBar.addView(Ui.text(this, "PhoneBridge", 18f, bold = true, color = Ui.TEXT).apply {
                setPadding(dp(10), dp(4), 0, dp(14))
            })
            tabButtons.forEach { b ->
                b.gravity = Gravity.START or Gravity.CENTER_VERTICAL
                b.setPadding(dp(14), 0, dp(8), 0)
                val icon = b.compoundDrawablesRelative[0] ?: b.compoundDrawablesRelative[1]
                b.setCompoundDrawablesRelativeWithIntrinsicBounds(icon, null, null, null)
                b.compoundDrawablePadding = dp(14)
                b.textSize = 14f
                railBar.addView(b, LinearLayout.LayoutParams(-1, -2).apply { bottomMargin = dp(4) })
            }
            root.addView(railScroll, LinearLayout.LayoutParams(0, -1, 1f))
            root.addView(right, LinearLayout.LayoutParams(0, -1, 3f))
        }
        styleTabs(currentIndex)   // the open panel is left alone: rotating must not restart it
    }

    override fun onConfigurationChanged(newConfig: android.content.res.Configuration) {
        super.onConfigurationChanged(newConfig)
        applyOrientation()
    }

    private fun styleTabs(index: Int) {
        tabButtons.forEachIndexed { i, b ->
            b.background = Ui.rounded(if (i == index) Ui.ACCENT_SOFT else Color.TRANSPARENT, dp(12).toFloat())
            b.setTextColor(if (i == index) Ui.TEXT else Ui.TEXT2)
            b.compoundDrawableTintList = android.content.res.ColorStateList.valueOf(if (i == index) Ui.TEXT else Ui.MUTED)
            b.typeface = Typeface.create(if (i == index) "sans-serif-medium" else "sans-serif", Typeface.NORMAL)
            b.isSelected = i == index   // TalkBack: "Files, selected"
            androidx.core.view.ViewCompat.setStateDescription(b, if (i == index) "Selected" else null)
        }
    }

    private fun selectTab(index: Int) {
        current?.onHide()
        content.removeAllViews()
        currentIndex = index
        styleTabs(index)
        headerTitle.text = if (index == 0) "Home" else panels[index - 1].title
        updateHeaderChip()
        if (index == 0) {
            current = null
            content.addView(homeView)
            refresh()
            return
        }
        val panel = panels[index - 1]
        current = panel
        content.addView(panel.view)
        panel.onShow()
    }

    /** The "● Connected to …" chip in the header bar. */
    private fun updateHeaderChip() {
        val svc = BridgeService.instance
        val pc = Store.load(this)
        when {
            svc?.isConnected() == true -> {
                headerChip.text = "●  ${pc?.name ?: "PC"}"
                headerChip.contentDescription = "Connected to ${pc?.name ?: "PC"}"
                headerChip.setTextColor(Ui.GREEN)
                headerChip.background = Ui.rounded(Color.parseColor("#163327"), dp(20).toFloat())
            }
            pc == null -> {
                headerChip.text = "○  Not paired"
                headerChip.contentDescription = "Not paired"
                headerChip.setTextColor(Ui.MUTED)
                headerChip.background = Ui.rounded(Ui.SURFACE2, dp(20).toFloat())
            }
            else -> {
                headerChip.text = "○  Disconnected"
                headerChip.contentDescription = "Disconnected from ${pc.name}"
                headerChip.setTextColor(Ui.WARN)
                headerChip.background = Ui.rounded(Color.parseColor("#3A2E14"), dp(20).toFloat())
            }
        }
    }

    @Deprecated("Deprecated in Java")
    override fun onBackPressed() {
        if ((current as? ScreenPanel)?.handleBack() == true) return
        @Suppress("DEPRECATION")
        super.onBackPressed()
    }

    /** The connection the tabs were last filled over; null: none. */
    private var shownLink: Connection? = null

    /** Tells the tabs when their connection is gone, and loads the open one again over a new connection (a request made
     *  while there was none, or whose answer the old one took with it, would otherwise stay "Loading…"). */
    private fun followLink(reload: Boolean = true) {
        val link = BridgeService.instance?.connection()
        if (link === shownLink) return
        if (shownLink != null) panels.forEach { it.onLinkLost() }
        shownLink = link
        if (reload && link != null) current?.onShow()
    }

    private fun routePcMessage(type: String, p: org.json.JSONObject) {
        // Clipboard history and file-saved notices are kept even when their tab isn't open.
        if (type == "pc.file_saved" && current !== filesPanel) filesPanel.onMessage(type, p)
        if (type == "pc.status" && p.optBoolean("denied")) {
            current?.onDenied(p.optString("message")) ?: toast(p.optString("message"))
            return
        }
        if (type == "pc.status" && p.optBoolean("approved")) {
            toast(p.optString("message"))
            current?.onShow()   // load what was refused while the PC was waiting for its owner
            return
        }
        current?.onMessage(type, p)
    }

    private fun buildUi(): View {
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(18), dp(4), dp(18), dp(24))
        }
        root.addView(Ui.text(this, "Link this phone to your Linux PC — no account, no cloud.", 13f, color = Ui.MUTED).apply {
            setPadding(dp(2), 0, 0, dp(12))
        })

        val card = card()
        pairedText = Ui.text(this, "", 18f, bold = true)
        statusText = Ui.text(this, "", 13f, color = Ui.TEXT2).apply { setPadding(0, dp(4), 0, dp(10)); accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE }
        card.addView(pairedText)
        card.addView(statusText)
        connectBtn = button("Connect to PC", primary = true) {
            Ui.localClick(this) { by ->
                Store.setPaused(this, false, by)   // the pause flag changes only by this press
                BridgeService.start(this, BridgeService.ACTION_CONNECT)
                refresh()
            }
        }
        card.addView(connectBtn)
        scanBtn = button("Scan QR code on PC", primary = true) { scanQr() }
        card.addView(scanBtn)
        pinBtn = button("Pair with PIN instead") { pinDialog() }
        card.addView(pinBtn)
        unpairBtn = button("Unpair") { confirmUnpair() }.also { Ui.styleButton(it, Ui.Kind.DANGER) }
        card.addView(unpairBtn)
        root.addView(card)

        root.addView(section("Clipboard"))
        val clipCard = card()
        clipCard.addView(Ui.text(this, "Copy on the PC → paste on this phone, automatically. Copy on this phone → it's sent " +
            "to the PC when you tap Copy/Cut or an app says \"Copied\" (needs \"Control phone from PC\" and " +
            "\"Open apps & screen mirror\" allowed below). This button sends it by hand.",
            13f, color = Ui.TEXT2))
        clipCard.addView(button("Get PC clipboard") {
            toast(BridgeService.instance?.requestPcClipboard() ?: "Not connected")
        })
        clipCard.addView(button("Send clipboard to PC now") {
            val sent = Clipboard.sendIfNew(this)
            toast(if (BridgeService.instance?.isConnected() != true) "Not connected" else if (sent) "Sent" else "Already sent or empty")
        })
        root.addView(clipCard)

        setupTitle = section("Setup")
        root.addView(setupTitle)
        checklist = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        root.addView(checklist)

        return ScrollView(this).apply { setBackgroundColor(Ui.BG); addView(root) }
    }

    private fun refresh() {
        val pc = Store.load(this)
        val svc = BridgeService.instance
        pairedText.text = if (pc == null) "Not paired" else "Paired with ${pc.name}"
        statusText.text = svc?.stateDetail?.ifEmpty { null } ?: BridgeService.lastStopReason
            ?: if (pc == null) "Open PhoneBridge on your PC, click \"Pair a device\" and scan its QR code." else "Not connected."
        unpairBtn.visibility = if (pc == null) View.GONE else View.VISIBLE
        connectBtn.visibility = if (pc != null && svc?.isConnected() != true) View.VISIBLE else View.GONE
        // One filled button at a time: Connect once paired, otherwise the QR scan; re-pairing is the quieter choice.
        Ui.styleButton(scanBtn, if (pc == null) Ui.Kind.PRIMARY else Ui.Kind.SECONDARY)
        Ui.styleButton(pinBtn, if (pc == null) Ui.Kind.SECONDARY else Ui.Kind.GHOST)
        if (::headerChip.isInitialized) updateHeaderChip()

        checklist.removeAllViews()
        todoRows.clear(); doneRows.clear()
        if (pc != null) offerPermissionChoices()   // just paired
        if (pc != null) addCheck("What this PC may do with your phone", !PcAccess.choicesPending(this),
            if (PcAccess.choicesPending(this)) "Not reviewed yet: until then it has to ask" else "Reviewed") { showPermissionChoices() }
        val missingRuntime = runtimePermissions.filter { checkSelfPermission(it) != PackageManager.PERMISSION_GRANTED }
        addCheck("Messages, calls, contacts, photos, files, camera", missingRuntime.isEmpty(),
            if (missingRuntime.isEmpty()) "All allowed" else "${missingRuntime.size} permission(s) still needed") {
            requestPermissions(runtimePermissions, 10)
        }
        val nm = getSystemService(NOTIFICATION_SERVICE) as android.app.NotificationManager
        addCheck("PhoneBridge notifications", nm.areNotificationsEnabled(),
            "Needed for \"Send clipboard to PC\" and screen-mirroring/app prompts") {
            startActivity(Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, packageName))
        }
        addCheck("Notifications on PC", notificationAccess(), "Shows your phone's notifications on the PC") {
            startActivity(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS))
        }
        addCheck("Control phone from PC", InputService.instance != null,
            "Settings › Accessibility › PhoneBridge remote control — needed to tap/type while mirroring") {
            startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
        }
        addCheck("Open apps & screen mirror from PC", Settings.canDrawOverlays(this),
            "\"Display over other apps\" lets the PC launch apps and start mirroring") {
            startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName")))
        }
        if (android.os.Build.VERSION.SDK_INT >= 33 && (!notificationAccess() || InputService.instance == null)) {
            // Android 13+ greys out Notification access / Accessibility for sideloaded apps
            // until the user allows "restricted settings" from App info.
            addCheck("Android blocked a setting above?", false,
                "If a toggle is greyed out or says \"Restricted setting\": tap Allow → ⋮ (top right) → " +
                    "\"Allow restricted settings\", then come back and enable it.") {
                startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName")))
            }
        }
        val pm = getSystemService(POWER_SERVICE) as PowerManager
        addCheck("Stay connected in background", pm.isIgnoringBatteryOptimizations(packageName),
            "Stops Android from cutting the connection to save battery") {
            @Suppress("BatteryLife")
            startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName")))
        }
        // Things still to do come first; finished ones shrink to a single line below.
        todoRows.forEach { checklist.addView(it) }
        doneRows.forEach { checklist.addView(it) }
        val total = todoRows.size + doneRows.size
        setupTitle.text = if (todoRows.isEmpty()) "SETUP · ALL DONE" else "SETUP · ${doneRows.size} OF $total DONE"
    }

    private fun notificationAccess(): Boolean {
        val flat = Settings.Secure.getString(contentResolver, "enabled_notification_listeners") ?: return false
        val me = ComponentName(this, NotificationRelay::class.java).flattenToString()
        return flat.split(":").any { it == me }
    }

    private fun addCheck(title: String, ok: Boolean, detail: String, onAllow: () -> Unit) {
        val row = card()
        if (ok) row.setPadding(dp(16), dp(8), dp(16), dp(8))
        val top = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        top.addView(Ui.chip(this, if (ok) "✓" else "!", if (ok) Ui.GREEN else Ui.WARN,
            Color.parseColor(if (ok) "#163327" else "#3A2E14")).apply { setPadding(dp(10), dp(4), dp(10), dp(4)) })
        val texts = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(12), 0, dp(8), 0) }
        texts.addView(Ui.text(this, title, 15f, bold = true, color = if (ok) Ui.TEXT2 else Ui.TEXT))
        if (!ok) texts.addView(Ui.text(this, detail, 12f, color = Ui.MUTED))
        top.addView(texts, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        if (!ok) top.addView(Ui.button(this, "Allow", Ui.Kind.PRIMARY) { onAllow() })
        row.addView(top)
        (if (ok) doneRows else todoRows).add(row)
    }

    // ------------------------------------------------------------------ pairing

    private fun scanQr() {
        IntentIntegrator(this).apply {
            setDesiredBarcodeFormats(IntentIntegrator.QR_CODE)
            setPrompt("Scan the QR code shown in PhoneBridge on your PC")
            setBeepEnabled(false)
            setOrientationLocked(false)
        }.initiateScan()
    }

    @Deprecated("Deprecated in Java")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        if (requestCode == FilesPanel.REQUEST_PICK) {
            if (resultCode == RESULT_OK && data != null) {
                val uris = ArrayList<Uri>()
                data.clipData?.let { cd -> for (i in 0 until cd.itemCount) uris.add(cd.getItemAt(i).uri) }
                data.data?.let { if (uris.isEmpty()) uris.add(it) }
                filesPanel.sendPicked(uris)
            }
            return
        }
        val result = IntentIntegrator.parseActivityResult(requestCode, resultCode, data)
        if (result == null) {
            super.onActivityResult(requestCode, resultCode, data)
            return
        }
        val contents = result.contents ?: return
        val qr = runCatching { JSONObject(contents) }.getOrNull()
        if (qr == null || !qr.has("token") || !qr.has("pub")) {
            toast("That isn't a PhoneBridge pairing code")
            return
        }
        doPair(qr, null)
    }

    /** Full-screen PIN entry using PhoneBridge's own keyboard (numbers page first). */
    private fun pinDialog() {
        val root = window.decorView as ViewGroup
        val panel = android.widget.FrameLayout(this).apply { setBackgroundColor(Ui.BG); isClickable = true }
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
            setPadding(dp(24), dp(16), dp(24), 0)
        }
        box.addView(Ui.text(this, "Pair with PIN", 20f, bold = true))
        box.addView(Ui.text(this, "Enter the 6-digit number shown under the QR code on your PC. " +
            "The phone finds the PC on your Wi-Fi.", 13f, color = Ui.TEXT2).apply {
            gravity = Gravity.CENTER; setPadding(0, dp(6), 0, dp(12))
        })
        val pinView = Ui.text(this, "", 30f, bold = true).apply {
            gravity = Gravity.CENTER
            letterSpacing = 0.4f
            background = Ui.rounded(Ui.SURFACE2, dp(14).toFloat(), Ui.ACCENT, dp(2))
            setPadding(dp(24), dp(10), dp(24), dp(10))
            minWidth = dp(260)
        }
        box.addView(pinView)
        val digits = StringBuilder()
        fun show() { pinView.text = digits.toString().padEnd(6, '·').chunked(1).joinToString("") }
        show()
        fun close() = root.removeView(panel)
        fun submit() {
            if (digits.length == 6) { close(); doPair(null, digits.toString()) } else toast("Enter all 6 digits")
        }
        val buttons = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER }
        buttons.addView(Ui.button(this, "Cancel") { close() })
        buttons.addView(View(this), LinearLayout.LayoutParams(dp(12), 1))
        buttons.addView(Ui.button(this, "Pair", Ui.Kind.PRIMARY) { submit() })
        box.addView(buttons, LinearLayout.LayoutParams(-2, -2).apply { topMargin = dp(12) })
        val keyboard = InAppKeyboard(this,
            onText = { t -> t.filter { it.isDigit() }.forEach { if (digits.length < 6) digits.append(it) }; show() },
            onKey = { k -> if (k == "BackSpace") { if (digits.isNotEmpty()) digits.setLength(digits.length - 1); show() } else submit() },
            onHide = { close() }, numbersFirst = true)
        panel.addView(box, android.widget.FrameLayout.LayoutParams(-1, -2, Gravity.TOP))
        panel.addView(keyboard, android.widget.FrameLayout.LayoutParams(-1, -2, Gravity.BOTTOM))
        root.addView(panel, ViewGroup.LayoutParams(-1, -1))
    }

    /** Asks the user (on the UI thread; blocks the pairing thread) whether the PC shows the same code. */
    private fun confirmCode(code: String): Boolean {
        val answer = java.util.concurrent.CompletableFuture<Boolean>()
        runOnUiThread {
            AlertDialog.Builder(this)
                .setTitle("Check the code on your PC")
                .setMessage("Your PC should be asking to allow this phone and showing:\n\n${code.substring(0, 3)} ${code.substring(3)}\n\n" +
                    "Pair only if it is exactly the same. If your PC shows nothing or a different code, someone else may be answering — cancel.")
                .setCancelable(false)
                .setPositiveButton("Same code — pair") { _, _ -> answer.complete(true) }
                .setNegativeButton("Cancel") { _, _ -> answer.complete(false) }
                .show()
        }
        return try { answer.get(180, java.util.concurrent.TimeUnit.SECONDS) } catch (_: Exception) { false }
    }

    private fun doPair(qr: JSONObject?, pin: String?) {
        val missing = runtimePermissions.filter { checkSelfPermission(it) != PackageManager.PERMISSION_GRANTED }
        if (missing.isNotEmpty()) requestPermissions(runtimePermissions, 10)
        val progress = AlertDialog.Builder(this).setMessage("Pairing…").setCancelable(false).show()
        Thread {
            val error = try {
                Pairing.pair(this, qr, pin, { step -> runOnUiThread { progress.setMessage(step) } }) { code -> confirmCode(code) }
                null
            } catch (e: Exception) {
                e.message ?: e.toString()
            }
            runOnUiThread {
                progress.dismiss()
                if (error == null) {
                    toast("Paired!")
                    BridgeService.start(this, BridgeService.ACTION_RECONNECT)
                } else {
                    AlertDialog.Builder(this).setTitle("Pairing failed").setMessage(error).setPositiveButton("OK", null).show()
                }
                refresh()
            }
        }.start()
    }

    private fun confirmUnpair() {
        AlertDialog.Builder(this)
            .setMessage("Forget this PC? You'll need to scan its QR code again.")
            .setPositiveButton("Unpair") { _, _ ->
                Store.clear(this)
                BridgeService.start(this, BridgeService.ACTION_UNPAIR)
                refresh()
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        refresh()
        BridgeService.instance?.sendDeviceInfo()
    }

    // ------------------------------------------------------------------ helpers

    private fun card() = Ui.card(this)

    private fun section(title: String) = Ui.sectionTitle(this, title)

    private fun button(label: String, primary: Boolean = false, onClick: () -> Unit) =
        Ui.button(this, label, if (primary) Ui.Kind.PRIMARY else Ui.Kind.SECONDARY, onClick).apply {
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT)
                .apply { topMargin = dp(8) }
        }

    private fun toast(msg: String) = Toast.makeText(this, msg, Toast.LENGTH_SHORT).show()
    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()

    companion object {
        private val ACCENT = Ui.ACCENT
        /** True while the activity is in the foreground (what "app already open" means for sync). */
        @Volatile var resumed = false
        const val EXTRA_ORIGIN = "pb_origin"

        private val TAB_ICONS = mapOf(
            "Home" to R.drawable.ic_tab_home, "Device" to R.drawable.ic_tab_device, "Files" to R.drawable.ic_tab_files,
            "Screen" to R.drawable.ic_tab_screen, "Apps" to R.drawable.ic_tab_apps,
            "Ports" to R.drawable.ic_tab_ports, "Servers" to R.drawable.ic_tab_servers, "Security" to R.drawable.ic_tab_security,
        )
    }
}
