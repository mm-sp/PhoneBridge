import dev.phonebridge.Correlation

fun check(label: String, ok: Boolean) = println((if (ok) "  ok   " else "  FAIL ") + label)

class Clock { var now = 1_000_000L; fun read() = now }

fun fresh(): Pair<Correlation, Clock> { val k = Clock(); return Correlation { k.read() } to k }

fun main() {
    val ttl = 120_000L
    // test_wrong_request_id_rejected
    run {
        val (c, _) = fresh(); val id = c.outgoing("pc.info_request")!!
        check("test_wrong_request_id_rejected", c.incoming("pc.info", null, "A".repeat(22)) == "unsolicited" && c.incoming("pc.info", null, id) == null)
    }
    // wrong session / device: one instance per connection
    run {
        val (a, _) = fresh(); val (b, _) = fresh(); val id = a.outgoing("pc.info_request")!!
        check("test_wrong_session_id_rejected: an id of another connection means nothing here", b.incoming("pc.info", null, id) == "unsolicited")
        check("test_wrong_device_identity_rejected: nor does a reply for another PC", b.incoming("pc.info", null, id) == "unsolicited" && a.incoming("pc.info", null, id) == null)
    }
    // duplicate
    run {
        val (c, _) = fresh(); val id = c.outgoing("pc.info_request")!!
        val first = c.incoming("pc.info", null, id)
        check("test_duplicate_response_rejected", first == null && c.incoming("pc.info", null, id) == "duplicate" && c.incoming("pc.info", null, id) == "duplicate")
    }
    // expired
    run {
        val (c, k) = fresh(); val id = c.outgoing("pc.info_request")!!
        k.now += ttl
        check("test_expired_request_rejected", c.incoming("pc.info", null, id) == "expired" && c.incoming("pc.info", null, id) == "unsolicited")
    }
    // revocation
    run {
        val (c, _) = fresh(); val info = c.outgoing("pc.info_request")!!; val apps = c.outgoing("pc.apps_request")!!
        val gone = c.forget(setOf("pc.info_request"))
        check("test_response_after_revocation_dropped: what waited under the permission is gone", gone == 1 && c.incoming("pc.info", null, info) == "unsolicited")
        check("...and only that permission's requests", c.incoming("pc.apps", null, apps) == null)
    }
    // reconnection
    run {
        val (old, _) = fresh(); val id = old.outgoing("pc.info_request")!!
        val (new, _) = fresh()
        check("test_response_after_reconnection_dropped", new.incoming("pc.info", null, id) == "unsolicited")
    }
    // unsolicited
    run {
        val (c, _) = fresh()
        check("test_unsolicited_files_list_result_rejected (the PC's directory listing)", c.incoming("pc.files", null, null) == "unsolicited")
        check("test_unsolicited_file_offer_with_re_rejected", c.incoming("file.offer", null, "B".repeat(22)) == "unsolicited")
        check("test_unsolicited_clipboard_update_not_applied_phone: a PC clipboard answer nobody asked for", c.incoming("pc.clipboard", null, null) == "unsolicited"
            && c.incoming("pc.clipboard", null, "C".repeat(22)) == "unsolicited")
        check("a push that needs no request is let through", c.incoming("clipboard.update", null, null) == null)
    }
    // malformed
    run {
        val (c, _) = fresh()
        val bad = listOf("", "short", "A".repeat(33), "A".repeat(15), "bad id with spaces!", "A".repeat(16) + "\n")
        check("test_missing_malformed_overlong_req_rejected", bad.all { c.incoming("pc.info_request", it, null) == "invalid" })
        check("a good id passes, and a repeat is refused", c.incoming("pc.info_request", "A".repeat(16), null) == null && c.incoming("pc.info_request", "A".repeat(16), null) == "duplicate"
            && c.incoming("pc.info_request", "A".repeat(32), null) == null)
    }
    // re mismatch not a push; wrong type
    run {
        val (c, _) = fresh(); val id = c.outgoing("pc.info_request")!!
        check("test_re_mismatch_not_accepted_as_push", c.incoming("clipboard.update", null, id) == "mismatch" && c.incoming("notification.posted", null, "F".repeat(22)) == "unsolicited" && c.incoming("pc.info", null, id) == null)
        val (d, _) = fresh(); val x = d.outgoing("pc.info_request")!!
        check("test_reply_of_wrong_type_rejected", d.incoming("pc.apps", null, x) == "mismatch" && d.incoming("pc.info", null, x) == null)
        val (e, _) = fresh(); val y = e.outgoing("pcfiles.get")!!
        check("a refusal may answer any request, once", e.incoming("pc.status", null, y) == null && e.incoming("pc.status", null, y) == "duplicate")
    }
    // table bound
    run {
        val (c, _) = fresh(); val ids = (1..300).map { c.outgoing("pc.info_request")!! }
        check("the table is bounded and keeps the newest", c.incoming("pc.info", null, ids.first()) == "unsolicited" && c.incoming("pc.info", null, ids.last()) == null)
        check("a message that expects no reply gets no id", fresh().first.outgoing("ping") == null)
    }
}
