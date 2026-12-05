#!/usr/bin/env python3
"""Uploads from a phone (COMMIT-A4): no overwrite, safe names, size/quota/concurrency/free-space limits, partial files.
Run directly: `python3 tests/test_upload_hardening.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import asyncio
import errno
import os
import re
import sys
import tempfile
import threading
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
_HOME = Path(tempfile.mkdtemp()).resolve()
os.environ["HOME"] = str(_HOME)

from phonebridge import file_transfer as ft, shared_layout  # noqa: E402

PASS = FAIL = 0
ft.MIN_FREE_BYTES, ft.MIN_FREE_FRACTION = 0, 0.0   # this machine's disk must not decide these tests


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


def raises(kind, fn) -> bool:
    try:
        fn()
    except kind:
        return True
    return False


def fresh() -> Path:
    return Path(tempfile.mkdtemp(dir=_HOME))


def part_in(folder: Path, data: bytes = b"new") -> Path:
    path = folder / f".pb-{os.urandom(4).hex()}.part"
    path.write_bytes(data)
    return path


def no_renameat2(src, dst):
    raise OSError(errno.EINVAL, "unsupported")


def test_upload_renameat2_noreplace():
    d = fresh()
    part = part_in(d)
    shared_layout.move_no_replace(part, d / "a")
    check("moved to a free name", (d / "a").read_bytes() == b"new" and not part.exists())
    part = part_in(d, b"other")
    check("an existing file is not replaced", raises(FileExistsError, lambda: shared_layout.move_no_replace(part, d / "a"))
          and (d / "a").read_bytes() == b"new" and part.exists())
    (d / "dangling").symlink_to(d / "nowhere")
    check("nor is a dangling link", raises(FileExistsError, lambda: shared_layout.move_no_replace(part, d / "dangling")))


def test_upload_link_fallback():
    d, real = fresh(), shared_layout._renameat2_noreplace
    shared_layout._renameat2_noreplace = no_renameat2
    try:
        part = part_in(d)
        shared_layout.move_no_replace(part, d / "a")
        check("without renameat2, link() moves the file", (d / "a").read_bytes() == b"new" and not part.exists())
        part = part_in(d, b"other")
        check("…and still never replaces", raises(FileExistsError, lambda: shared_layout.move_no_replace(part, d / "a"))
              and (d / "a").read_bytes() == b"new")
    finally:
        shared_layout._renameat2_noreplace = real


def test_upload_refused_when_neither_available():
    d, real, real_link = fresh(), shared_layout._renameat2_noreplace, os.link

    def no_link(*_a, **_k):
        raise OSError(errno.EPERM, "no hard links")

    shared_layout._renameat2_noreplace, os.link = no_renameat2, no_link
    try:
        part = part_in(d)
        check("the upload is refused", raises(ft.TransferError, lambda: ft._store(part, d, "a"))
              and not (d / "a").exists())
    finally:
        shared_layout._renameat2_noreplace, os.link = real, real_link


def test_upload_same_name_race_no_overwrite():
    d = fresh()
    parts = [part_in(d, str(i).encode()) for i in range(40)]
    results: list = []
    threads = [threading.Thread(target=lambda p=p: results.append(ft._store(p, d, "same.txt"))) for p in parts]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    check("40 racing uploads make 40 different files", len(set(results)) == 40)
    check("…and every content survives", sorted(int(r.read_bytes()) for r in results) == list(range(40)))


def test_upload_same_name_two_offers_forty_times():
    wrong = 0
    for _ in range(40):
        d = fresh()
        parts = [part_in(d, b"one"), part_in(d, b"two")]
        threads = [threading.Thread(target=ft._store, args=(p, d, "same.txt")) for p in parts]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        wrong += sorted(p.read_bytes() for p in d.iterdir()) != [b"one", b"two"]
    check("two offers for one name make exactly two files, 40 times over", wrong == 0)


def streamed(size: int, chunks: list, dest: Path, between=None):
    """Runs the real receiving loop on `chunks` as the data connection would deliver them; returns (error, partial)."""
    real, left = ft._read_incoming, list(chunks)
    part = ft._partial_dir(dest) / f".pb-{os.urandom(4).hex()}.part"

    async def read(_reader, _cipher):
        if between and len(left) < len(chunks):
            between()
        return left.pop(0)

    async def run():
        inb = ft._Inbound(payload={"size": size, "filename": "s.bin"}, device_fp="cafe", dest_dir=dest, part_path=part,
                          offset=0, on_progress=None, session_id="s1")
        await ft._stream_inbound(inb, None, None, None)

    ft._read_incoming = read
    try:
        asyncio.run(run())
        return "", part
    except ft.TransferError as exc:
        return str(exc), part
    finally:
        ft._read_incoming = real


def test_upload_size_cap_while_streaming():
    d = fresh()
    why, part = streamed(8, [b"12345", b"67890"], d)
    check("bytes past the offered size end the transfer", "more bytes" in why and not list(d.glob("s.bin")))
    check("…and are never written", part.stat().st_size == 5)
    part.unlink()


def test_upload_quota_while_streaming():
    incoming = shared_layout.ensure_layout().incoming
    real, step = ft.INCOMING_QUOTA_BYTES, ft.RECHECK_BYTES
    ft.INCOMING_QUOTA_BYTES, ft.RECHECK_BYTES = 1000, 4
    try:
        why, part = streamed(12, [b"1234", b"5678", b"9012"], incoming,
                             between=lambda: (incoming / "grew").write_bytes(b"x" * 999))
        check("a folder that fills during the transfer ends it", "full" in why)
        check("…and the partial is deleted", not part.exists() and not (incoming / "s.bin").exists())
    finally:
        ft.INCOMING_QUOTA_BYTES, ft.RECHECK_BYTES = real, step
        (incoming / "grew").unlink(missing_ok=True)


def test_upload_free_space_while_streaming():
    d = fresh()
    step = ft.RECHECK_BYTES
    ft.RECHECK_BYTES = 4
    try:
        why, part = streamed(12, [b"1234", b"5678", b"9012"], d,
                             between=lambda: setattr(ft, "MIN_FREE_BYTES", 1 << 62))
        check("a disk that fills during the transfer ends it", "free space" in why and not part.exists())
    finally:
        ft.RECHECK_BYTES, ft.MIN_FREE_BYTES = step, 0
    source = Path(ft.__file__).read_text()
    check("the reserve is 1 GiB or 5 %, whichever is larger", "MIN_FREE_BYTES = 1024 ** 3 " in source
          and "MIN_FREE_FRACTION = 0.05" in source and "max(MIN_FREE_BYTES, int(usage.total * MIN_FREE_FRACTION))" in source)


def test_upload_name_rules():
    check("paths are stripped", ft._safe_name("../../etc/passwd") == "passwd")
    check("leading dots are replaced", ft._safe_name(".bashrc") == "_bashrc" and ft._safe_name("..") not in ("", ".."))
    check("control characters are replaced", ft._safe_name("a\nb\0c\x7f.txt") == "a_b_c_.txt")
    check("a right-to-left override can't disguise the extension",
          ft._safe_name("invoice\u202efdp.exe") == "invoice_fdp.exe" and ft._safe_name("a\u2066b\u200bc") == "a_b_c")
    check("joiners that emoji need are kept", ft._safe_name("\U0001f468\u200d\U0001f469.jpg") == "\U0001f468\u200d\U0001f469.jpg")
    check("names are NFC", ft._safe_name("é.txt") == "é.txt")
    long = ft._safe_name("é" * 300 + ".jpg")
    check("255 bytes at most, extension kept", len(long.encode()) <= 255 and long.endswith(".jpg"))
    check("empty becomes 'file'", ft._safe_name("") == "file" and ft._safe_name(".") == "file")
    check("unpaired surrogates don't raise", ft._safe_name("a\udcff") != "")


def test_no_os_replace_in_upload_static():
    source = Path(ft.__file__).read_text()
    check("file_transfer.py never renames over a file", not re.search(r"os\.(replace|rename)\(|\.rename\(|\.replace\(\s*dest",
                                                                      source))


class _Conn:
    def __init__(self, fingerprint="cafe"):
        self.fingerprint, self.session_id, self.sent, self.server = fingerprint, "s1", [], None

    async def send(self, _channel, type_, payload):
        self.sent.append((type_, payload))


def offer(conn, dest, size, tid="t1", name="f.bin", key=None):
    env = types.SimpleNamespace(payload={"transfer_id": tid, "filename": name, "size": size, "data_conn": True,
                                         "resume_key": key or tid})
    return ft.accept_offer(conn, env, dest)


def run_offers(*offers_, before=None):
    """Runs the offers on one loop and returns what the phone was told; the accepted ones are then dropped."""
    async def run():
        conn = _Conn()
        for args, kwargs in offers_:
            await offer(conn, *args, **kwargs)
        for inb in list(ft._IN.values()):
            if not inb.done.done():
                inb.done.set_exception(ft.TransferError("end of test"))
        await asyncio.sleep(0.05)
        return [(t, p.get("reason", "")) for t, p in conn.sent]

    try:
        return asyncio.run(run())
    finally:
        ft._IN.clear()


def one(dest, size, **kwargs):
    return (dest, size), kwargs


def test_upload_size_cap():
    d = fresh()
    check("exactly 2 GiB is not refused for size",
          "2 GiB" not in run_offers(one(d, 2 * 1024 ** 3))[0][1])
    got = run_offers(one(d, 2 * 1024 ** 3 + 1))
    check("one byte more is refused", got[0][0] == "file.reject" and "2 GiB" in got[0][1])


def test_upload_quota_enforced():
    incoming = shared_layout.ensure_layout().incoming
    real = ft.INCOMING_QUOTA_BYTES
    ft.INCOMING_QUOTA_BYTES = 1000
    try:
        (incoming / "old").write_bytes(b"x" * 600)
        check("within the quota is accepted", run_offers(one(incoming, 400))[0][0] == "file.accept")
        got = run_offers(one(incoming, 401))
        check("over it is refused", got[0][0] == "file.reject" and "full" in got[0][1])
        got = run_offers(one(incoming, 300, tid="a"), one(incoming, 300, tid="b"))
        check("running uploads count too", [t for t, _ in got] == ["file.accept", "file.reject"])
        check("other folders (photos) have no quota", run_offers(one(fresh(), 5000))[0][0] == "file.accept")
        check("while writing it is counted again", ft._quota_exceeded(incoming, 401))
    finally:
        ft.INCOMING_QUOTA_BYTES = real
        (incoming / "old").unlink()


def test_upload_concurrency_cap():
    d = fresh()
    got = run_offers(one(d, 10, tid="a"), one(d, 10, tid="b"), one(d, 10, tid="c"))
    check("two at once, the third is refused", [t for t, _ in got] == ["file.accept", "file.accept", "file.reject"])


def test_upload_free_space_reserve():
    d = fresh()
    ft.MIN_FREE_BYTES = 1 << 62
    try:
        got = run_offers(one(d, 10))
        check("the reserve is kept free", got[0][0] == "file.reject" and "free space" in got[0][1])
    finally:
        ft.MIN_FREE_BYTES = 0
    ft.MIN_FREE_FRACTION = 1.0
    try:
        check("…as a share of the volume too", run_offers(one(d, 10))[0][0] == "file.reject")
    finally:
        ft.MIN_FREE_FRACTION = 0.0


def aged(folder: Path, hours: float) -> Path:
    path = part_in(folder)
    then = time.time() - hours * 3600
    os.utime(path, (then, then))
    return path


def test_partial_ttl_purge():
    d = fresh()
    old, young = aged(d, 25), aged(d, 23)
    ft.purge_stale_partials(d)
    check("partials older than 24 h go, younger ones stay", not old.exists() and young.exists())


def test_partial_deleted_on_cancel():
    temporary = shared_layout.ensure_layout().temporary

    async def run():
        conn = _Conn()
        await offer(conn, shared_layout.layout().incoming, 10)
        part = ft._IN["t1"].part_path
        part.write_bytes(b"half")
        await ft.cancel_transfer(conn, "t1")
        await asyncio.sleep(0.05)
        return part

    part = asyncio.run(run())
    ft._IN.clear()
    check("the partial is in Temporary", part.parent == temporary)
    check("cancel deletes it", not part.exists())


def test_partial_deleted_on_revoke():
    temporary = shared_layout.ensure_layout().temporary

    async def run():
        conn = _Conn()
        await offer(conn, shared_layout.layout().incoming, 10)
        part = ft._IN["t1"].part_path
        part.write_bytes(b"half")
        ft.revoke_transfers("cafe")
        await asyncio.sleep(0.05)
        return part

    part = asyncio.run(run())
    ft._IN.clear()
    check("revoking deletes a running upload's partial", not part.exists())
    mine, other = (temporary / (ft._part_prefix(fp) + "k.part") for fp in ("cafe", "beef"))
    mine.write_bytes(b"left"), other.write_bytes(b"left")
    ft.revoke_transfers("cafe", "files")
    check("switching one permission off keeps an interrupted upload for a retry", mine.exists())
    ft.revoke_transfers("cafe")
    check("revoking the phone deletes what it left behind, and no one else's", not mine.exists() and other.exists())
    ft.revoke_transfers()
    check("disconnecting everything deletes all of them", not other.exists())


def test_partials_outside_the_shared_folder():
    from phonebridge import app, phone_fs
    from phonebridge.ui.photos_page import PHOTOS_DIR

    check("the app registers the requested-photos folder", PHOTOS_DIR in ft.PARTIAL_DIRS)
    mount = phone_fs.CACHE_ROOT / "cafe" / "k"
    for folder in (PHOTOS_DIR, mount):
        folder.mkdir(parents=True, exist_ok=True)
    stale = [aged(PHOTOS_DIR, 30), aged(mount, 30)]
    ft.purge_all_stale_partials()
    check("old partials there are swept too", not any(p.exists() for p in stale))
    left = [folder / (ft._part_prefix("cafe") + "k.part") for folder in (PHOTOS_DIR, mount)]
    for p in left:
        p.write_bytes(b"left")
    ft.revoke_transfers("cafe")
    check("…and revoking the phone deletes its partials there", not any(p.exists() for p in left))


def test_partial_startup_sweep():
    from phonebridge import app

    left = aged(shared_layout.ensure_layout().temporary, 30)
    owner = next(v for v in vars(app).values() if isinstance(v, type) and "_prepare_shared_folder" in vars(v))
    owner._prepare_shared_folder(None)
    check("a crash leftover is removed when the app starts", not left.exists())
    source = Path(app.__file__).read_text()
    check("…at start and then hourly", "self._prepare_shared_folder()" in source
          and "timeout_add_seconds(3600, self._prepare_shared_folder)" in source)


BAD_OFFERS = [
    ("no size", {"size": None}, True), ("size null", {"size": None}, False), ("negative size", {"size": -1}, False),
    ("size as text", {"size": "5"}, False), ("size as a fraction", {"size": 5.0}, False), ("size true", {"size": True}, False),
    ("infinite size", {"size": float("inf")}, False), ("size as a list", {"size": [5]}, False),
    ("no transfer id", {"transfer_id": None}, True), ("empty id", {"transfer_id": ""}, False),
    ("huge id", {"transfer_id": "a" * 129}, False), ("id as a number", {"transfer_id": 7}, False),
    ("no data connection", {"data_conn": None}, True), ("data_conn as a number", {"data_conn": 1}, False),
    ("name as a list", {"filename": ["x"]}, False), ("source path as an object", {"source_path": {}}, False),
    ("resume key as a number", {"resume_key": 7}, False),
]


def test_malformed_offers():
    dest = fresh()
    failures: list = []

    async def run():
        conn = _Conn()
        good = {"transfer_id": "good", "filename": "good.bin", "size": 5, "data_conn": True}
        await ft.accept_offer(conn, types.SimpleNamespace(payload=dict(good)), dest)
        running = ft._IN["good"]
        for label, change, drop in BAD_OFFERS:
            payload = {"transfer_id": "bad", "filename": "bad.bin", "size": 5, "data_conn": True, **change}
            if drop:
                payload.pop(next(iter(change)))
            before, parts = len(conn.sent), set(dest.iterdir())
            try:
                await ft.accept_offer(conn, types.SimpleNamespace(payload=payload), dest,
                                      on_failed=lambda p, why: failures.append(p))
                refused_ = [t for t, _p in conn.sent[before:]] == ["file.reject"]
            except Exception as exc:  # noqa: BLE001
                refused_ = False
                print(f"      {type(exc).__name__}: {exc}")
            check(f"{label}: refused, no state, no file",
                  refused_ and list(ft._IN) == ["good"] and set(dest.iterdir()) == parts)
        before = len(conn.sent)
        await ft.accept_offer(conn, types.SimpleNamespace(payload={**good, "filename": "other.bin", "size": 9}), dest)
        check("a second offer with a running transfer's id changes nothing",
              ft._IN.get("good") is running and len(conn.sent) == before)
        await ft.accept_offer(conn, types.SimpleNamespace(payload={**good, "transfer_id": "next", "filename": "n.bin"}), dest)
        check("a good offer after all of them is accepted and the first is still running",
              conn.sent[-1][0] == "file.accept" and not running.done.done())
        check("callbacks only ever got text fields", all(isinstance(v, str) for p in failures for v in p.values()))
        for inb in list(ft._IN.values()):
            inb.done.set_exception(ft.TransferError("end of test"))
        await asyncio.sleep(0.05)
        check("an empty file (size 0) is still allowed", ft.offer_problem({**good, "size": 0}) is None)

    ft._IN.clear()
    try:
        asyncio.run(run())
    finally:
        ft._IN.clear()


for name, test in list(globals().items()):
    if name.startswith("test_"):
        print(name)
        test()
print(f"{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
