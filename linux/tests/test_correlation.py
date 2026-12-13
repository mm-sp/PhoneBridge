#!/usr/bin/env python3
"""Strict request/reply correlation on the PC: a reply is taken only for a request that is waiting, of the right kind, on
this connection, once, in time. Test names follow the plan; the phone's twin is test_android_correlation.py."""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from phonebridge import correlation, transport  # noqa: E402
from phonebridge.protocol import Envelope  # noqa: E402
from phonebridge.security import permissions as perms  # noqa: E402

PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


def fresh():
    clock = Clock()
    return correlation.Correlator(clock=clock), clock


def wire(**fields):
    base = {"ch": "control", "type": "files.list_result", "seq": 1, "payload": {}}
    return json.dumps(base | fields).encode()


def rejected(blob):
    try:
        Envelope.from_json(blob)
    except ValueError:
        return True
    return False


# test_wrong_request_id_rejected
c, _ = fresh()
rid = c.outgoing("files.list")
check("test_wrong_request_id_rejected", c.incoming("files.list_result", {}, None, "A" * 22) == "unsolicited" and c.incoming("files.list_result", {}, None, rid) is None)
# test_wrong_session_id_rejected / test_wrong_device_identity_rejected: one correlator per connection
a, _ = fresh()
b, _ = fresh()
rid = a.outgoing("files.list")
check("test_wrong_session_id_rejected: an id of another connection means nothing here", b.incoming("files.list_result", {}, None, rid) == "unsolicited")
check("test_wrong_device_identity_rejected: nor does one from another phone", b.incoming("files.list_result", {}, None, rid) == "unsolicited" and a.incoming("files.list_result", {}, None, rid) is None)
src = Path(transport.__file__).read_text()
check("a connection makes its own correlator", "self.correlator = correlation.Correlator()" in src and src.count("correlation.Correlator()") == 1)
# test_duplicate_response_rejected
c, _ = fresh()
rid = c.outgoing("files.list")
first = c.incoming("files.list_result", {}, None, rid)
check("test_duplicate_response_rejected", first is None and c.incoming("files.list_result", {}, None, rid) == "duplicate" and c.incoming("files.list_result", {}, None, rid) == "duplicate")
# test_expired_request_rejected
c, clock = fresh()
rid = c.outgoing("files.list")
clock.now += correlation.TTL
check("test_expired_request_rejected", c.incoming("files.list_result", {}, None, rid) == "expired" and c.incoming("files.list_result", {}, None, rid) == "unsolicited")
# test_response_after_revocation_dropped
c, _ = fresh()
rid = c.outgoing("files.list")
other = c.outgoing("sms.list_threads")
device = type("D", (), {"fingerprint": "f" * 16})()
server = transport.ControlChannelServer(0)
server._connections[device.fingerprint] = type("C", (), {"correlator": c})()
server._forget_waiting(device, "files", perms.DENY)
check("test_response_after_revocation_dropped: what waited under the permission is gone, even once it is allowed again",
      c.incoming("files.list_result", {}, None, rid) == "unsolicited")
check("...and only that permission's requests", c.incoming("sms.thread_list", {}, None, other) is None)
c2, _ = fresh()
rid2 = c2.outgoing("photos.list")
server._connections[device.fingerprint] = type("C", (), {"correlator": c2})()
server._forget_waiting(device, "photos", perms.ALLOW)
check("allowing something does not drop its waiting requests", c2.incoming("photos.list_result", {}, None, rid2) is None)
# test_response_after_reconnection_dropped
old, _ = fresh()
rid = old.outgoing("files.list")
new, _ = fresh()   # the next connection
check("test_response_after_reconnection_dropped", new.incoming("files.list_result", {}, None, rid) == "unsolicited")
# unsolicited
c, _ = fresh()
check("test_unsolicited_files_list_result_rejected", c.incoming("files.list_result", {}, None, None) == "unsolicited")
check("test_unsolicited_file_offer_with_re_rejected", c.incoming("file.offer", {"source_path": "a"}, None, "B" * 22) == "unsolicited"
      and c.incoming("file.offer", {"photo_id": "1"}, None, None) == "unsolicited")
check("a file the owner sends from the phone names neither and needs no request", c.incoming("file.offer", {"filename": "a"}, None, None) is None)
check("test_unsolicited_clipboard_update_not_applied_pc: a clipboard update that claims to answer something is dropped",
      c.incoming("clipboard.update", {"text": "x"}, None, "C" * 22) == "unsolicited")
# test_missing_malformed_overlong_req_rejected
check("test_missing_malformed_overlong_req_rejected: malformed ids never become messages",
      all(rejected(wire(req=v)) for v in ("", "short", "A" * 33, "A" * 15, "bad id with spaces!", 5, ["a"], {"a": 1}, "A" * 16 + "\n")))
check("...for a reply id as well", all(rejected(wire(re=v)) for v in ("", "x", "A" * 40, 7, ["a"])))
ok_env = Envelope.from_json(wire(req="A" * 22))
check("a good id passes", ok_env.req == "A" * 22 and not rejected(wire(re="A" * 16)) and not rejected(wire(re="A" * 32)))
c, _ = fresh()
check("a request id used twice on one connection is refused", c.incoming("files.list", {}, "E" * 22, None) is None and c.incoming("files.list", {}, "E" * 22, None) == "duplicate")
# test_re_mismatch_not_accepted_as_push
c, _ = fresh()
rid = c.outgoing("files.list")
check("test_re_mismatch_not_accepted_as_push: a message with re is only a reply: if it does not match it is dropped, never read as a push",
      c.incoming("clipboard.update", {"text": "x"}, None, rid) == "mismatch" and c.incoming("notification.posted", {}, None, "F" * 22) == "unsolicited"
      and c.incoming("files.list_result", {}, None, rid) is None)
# test_reply_of_wrong_type_rejected
c, _ = fresh()
rid = c.outgoing("files.list")
check("test_reply_of_wrong_type_rejected", c.incoming("sms.thread_list", {}, None, rid) == "mismatch" and c.incoming("files.list_result", {}, None, rid) is None)
c, _ = fresh()
rid = c.outgoing("files.get")
check("a refusal may answer any request", c.incoming("permission.denied", {}, None, rid) is None and c.incoming("permission.denied", {}, None, rid) == "duplicate")
# test_subscription_event_after_end_rejected
c, clock = fresh()
rid = c.outgoing("hotspot.request")
check("a subscription takes several events while open", c.incoming("hotspot.state", {}, None, rid) is None and c.incoming("hotspot.state", {}, None, rid) is None)
clock.now += correlation.TTL
check("test_subscription_event_after_end_rejected: after its end (the time limit) the next event is refused", c.incoming("hotspot.state", {}, None, rid) == "expired")
check("a hotspot credential pushed without asking is refused", c.incoming("hotspot.state", {"password": "p"}, None, None) == "unsolicited")
# bounds
c, _ = fresh()
ids = [c.outgoing("files.list") for _ in range(correlation.MAX_OUTSTANDING + 50)]
check("the table is bounded", len(c._out) == correlation.MAX_OUTSTANDING and c.incoming("files.list_result", {}, None, ids[0]) == "unsolicited"
      and c.incoming("files.list_result", {}, None, ids[-1]) is None)
check("a request that expects no reply gets no id", fresh()[0].outgoing("ping") is None)
print(f"{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
