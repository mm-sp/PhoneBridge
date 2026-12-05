"""The approval question as read aloud and seen: words, announcements, touch size and contrast. Automated checks only:
they say nothing about how TalkBack behaves on a phone. Run directly: `python3 tests/test_android_accessibility.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import re
import sys
import tempfile
from pathlib import Path

import _kotlin as K

HERE = Path(__file__).resolve().parent
PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


tc = K.find()
with tempfile.TemporaryDirectory() as tmp:
    built = K.compile_pure(tc, ["PromptText.kt"], Path(tmp) / "out", harness=[HERE / "prompttext/PromptHarness.kt"])
    result = K.run(tc, Path(tmp) / "out", "PromptHarnessKt", []) if built.ok else None
    lines = [x for x in (result.stdout.splitlines() if result else []) if x.startswith("  ")]
    check("PromptText.kt compiles and its harness runs", bool(result and result.ok and lines))
    for line in lines:
        check(line[6:].strip(), line.startswith("  ok"))

ui = (K.ANDROID_SRC / "Ui.kt").read_text()
colour = dict(re.findall(r'val (\w+) = Color\.parseColor\("#([0-9A-Fa-f]{6})"\)', ui))


def ratio(a: str, b: str) -> float:
    def luminance(h):
        c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        c = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


# WCAG AA for ordinary text.
low = [f"{fg} on {bg} {ratio(colour[fg], colour[bg]):.2f}" for fg in ("TEXT", "TEXT2", "MUTED", "GREEN", "WARN", "RED")
       for bg in ("BG", "RAIL", "SURFACE", "SURFACE2") if ratio(colour[fg], colour[bg]) < 4.5]
check(f"text colours reach 4.5:1 on every background {low}", not low)
low = [bg for bg in ("BG", "RAIL", "SURFACE") if ratio(colour["ACCENT"], colour[bg]) < 4.5]
check(f"accent-coloured text reaches 4.5:1 where it is used {low}", not low)
check("white reaches 4.5:1 on filled buttons", ratio("FFFFFF", colour["ACCENT_FILL"]) >= 4.5
      and "Kind.PRIMARY -> ACCENT_FILL to Color.WHITE" in ui)
check("the destructive button's text reaches 4.5:1", ratio(colour["RED"], "3A1E25") >= 4.5)
check("buttons are at least 48 dp tall", "b.minHeight = dp(ctx, 48); b.minimumHeight = dp(ctx, 48)" in ui)

activity = (K.ANDROID_SRC / "MainActivity.kt").read_text()
prompt = activity[activity.index("private fun showPendingPrompt()"):activity.index("override fun onWindowFocusChanged(")]
check("the question is set once; only a view screen readers skip changes each second",
      "setMessage(text)" not in prompt and "countdown.text = PromptText.countdown(seconds)" in prompt
      and "IMPORTANT_FOR_ACCESSIBILITY_NO" in prompt)
check("running short of time and expiry are announced", "announceForAccessibility(it)" in prompt
      and "say(PromptText.EXPIRED)" in prompt)
check("Allow ignores touches through another app's window", "filterTouchesWhenObscured = true" in prompt)
access = (K.ANDROID_SRC / "PcAccess.kt").read_text()
check("the notification's Allow exists only where unlocking can be required",
      'if (PromptText.allowOnNotification(android.os.Build.VERSION.SDK_INT)) addAction(button("Allow", true))' in access
      and "setAuthenticationRequired(true)" in access)

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
