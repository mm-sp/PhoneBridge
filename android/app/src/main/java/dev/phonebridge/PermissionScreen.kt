package dev.phonebridge

import android.app.Activity
import android.app.Dialog
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.ScrollView

/** "What may this PC do with your phone?": shown after pairing, and once on an install that predates it. */
class PermissionScreen(private val act: Activity, private val done: () -> Unit) {
    fun show(): Dialog {
        val dialog = Dialog(act, android.R.style.Theme_Material_NoActionBar)
        val list = LinearLayout(act).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(Ui.dp(act, 18), Ui.dp(act, 18), Ui.dp(act, 18), Ui.dp(act, 24))
        }
        list.addView(Ui.text(act, "What may this PC do with your phone?", 20f, bold = true))
        list.addView(Ui.text(act, "Pairing alone allows nothing. \"Ask\" shows a question when the PC wants it. Nothing changes " +
            "until you press Save, and you can change any of this later on the Security tab.", 13f, color = Ui.TEXT2))
        val picked = HashMap<String, Int>()
        for (choice in PermissionSetup.CHOICES) {
            val mode = choice.permission?.let { PcAccess.mode(act, it).name }
            val push = choice.push?.let { pushNow(it) }
            val start = PermissionSetup.selected(choice, mode, push)
            val card = Ui.card(act)
            card.addView(Ui.text(act, choice.title, 15f, bold = true))
            card.addView(Ui.text(act, choice.explain, 12f, color = Ui.TEXT2))
            val row = LinearLayout(act).apply { orientation = LinearLayout.HORIZONTAL }
            val buttons = ArrayList<android.widget.Button>()
            fun mark(index: Int) = buttons.forEachIndexed { i, b ->
                Ui.styleButton(b, if (i == index) Ui.Kind.PRIMARY else Ui.Kind.SECONDARY)
                b.isSelected = i == index
                b.contentDescription = "${choice.title}: ${choice.options[i].label}" + if (i == index) ", selected" else ""
            }
            choice.options.forEachIndexed { i, option ->
                val b = Ui.button(act, option.label, Ui.Kind.SECONDARY) { picked[choice.id] = i; mark(i) }
                b.layoutParams = LinearLayout.LayoutParams(0, -2, 1f).apply { marginEnd = Ui.dp(act, 6); topMargin = Ui.dp(act, 6) }
                buttons.add(b)
                row.addView(b)
            }
            mark(start)
            card.addView(row)
            list.addView(card)
        }
        val save = Ui.button(act, "Save", Ui.Kind.PRIMARY) {
            Ui.localClick(act, dialog.window) { by ->
                // Only what was touched is written: opening and saving must not change anything by itself.
                val modes = LinkedHashMap<String, PcAccess.Mode>()
                for (choice in PermissionSetup.CHOICES) {
                    val option = choice.options[picked[choice.id] ?: continue]
                    if (choice.permission != null && option.mode != null) modes[choice.permission] = PcAccess.Mode.valueOf(option.mode)
                }
                if (!PcAccess.setModes(act, modes, by)) return@localClick
                for (choice in PermissionSetup.CHOICES) {
                    val option = choice.options[picked[choice.id] ?: continue]
                    if (choice.push != null && option.push != null) setPush(choice.push, option.push)
                }
                PcAccess.setChoicesSaved(act)
                dialog.dismiss()
                done()
            }
        }
        save.filterTouchesWhenObscured = true   // a window drawn over this one must not press it
        list.addView(save)
        list.addView(Ui.button(act, "Not now", Ui.Kind.GHOST) { dialog.dismiss() })
        val scroll = ScrollView(act).apply { setBackgroundColor(Ui.BG); filterTouchesWhenObscured = true; addView(list) }
        dialog.setContentView(scroll, ViewGroup.LayoutParams(-1, -1))
        dialog.show()
        return dialog
    }

    private fun pushNow(name: String) =
        if (name == PermissionSetup.PUSH_NOTIFICATIONS) Privacy.notificationsEnabled(act) else Privacy.clipboardEnabled(act)

    private fun setPush(name: String, on: Boolean) =
        if (name == PermissionSetup.PUSH_NOTIFICATIONS) Privacy.setNotificationsEnabled(act, on) else Privacy.setClipboardEnabled(act, on)
}
