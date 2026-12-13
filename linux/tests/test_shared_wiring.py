#!/usr/bin/env python3
"""The shared folder as the application uses it: layout (COMMIT-A2) and browse/download from Outgoing only (COMMIT-A3).
Run directly: `python3 tests/test_shared_wiring.py`"""
import time
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import asyncio
import os
import stat
import sys
import tempfile
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
_HOME = Path(tempfile.mkdtemp()).resolve()
os.environ["HOME"] = str(_HOME)   # before the import: some modules read the home folder when loaded

from phonebridge import pairing, file_transfer, pc_control, pc_info, shared_files as sf, shared_layout  # noqa: E402

PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


def refused(fn) -> bool:
    try:
        fn()
    except sf.PathRejected:
        return True
    return False


def mode(path) -> int:
    return stat.S_IMODE(os.lstat(path).st_mode)


def test_shared_root_layout_modes():
    layout = shared_layout.ensure_layout()
    check("the folder is ~/PhoneBridge-Shared", layout.base == _HOME / "PhoneBridge-Shared")
    for folder in (layout.base, layout.outgoing, layout.incoming, layout.temporary):
        check(f"{folder.name} is 0700", folder.is_dir() and mode(folder) == 0o700)
    os.chmod(layout.outgoing, 0o777)
    shared_layout.ensure_layout()
    check("an opened-up folder is closed again", mode(layout.outgoing) == 0o700)


def test_shared_root_rejects_unsafe_roots():
    check("/ is refused", refused(lambda: shared_layout.check_root(Path("/"))))
    check("home is refused", refused(lambda: shared_layout.check_root(_HOME)))
    for name in (".ssh", ".ssh/keys", ".config", ".local", ".local/share/phonebridge", "Docs/.hidden"):
        check(f"~/{name} is refused", refused(lambda: shared_layout.check_root(_HOME / name)))
    (_HOME / "elsewhere").mkdir()
    (_HOME / "linked").symlink_to(_HOME / "elsewhere")
    check("a symlink is refused", refused(lambda: shared_layout.check_root(_HOME / "linked")))
    check("a folder of another user is refused", refused(lambda: shared_layout.check_root(Path("/usr"))))
    base = _HOME / "Shared2"
    base.mkdir()
    (base / "Incoming").symlink_to(_HOME)
    check("a link in place of Incoming stops the layout", refused(lambda: shared_layout.ensure_layout(base)))


def test_old_download_folder_untouched():
    old = _HOME / "Downloads" / "PhoneBridge"
    old.mkdir(parents=True)
    (old / "kept.txt").write_text("old")
    os.chmod(old, 0o755)
    shared_layout.ensure_layout()
    check("the old download folder keeps its files and mode",
          (old / "kept.txt").read_text() == "old" and mode(old) == 0o755)


class _Conn:
    fingerprint = "cafe"

    def __init__(self):
        self.sent = []

    async def send(self, _channel, type_, payload):
        self.sent.append((type_, payload))


def _control():
    control = pc_control.PcControl.__new__(pc_control.PcControl)
    control._server = types.SimpleNamespace(audit=lambda *a, **k: None)

    async def off_thread(fn, *args):
        return fn(*args)

    control._off_thread = off_thread
    control._gate_cache = {}
    control._sending = {}
    pairing.PairedDevice("cafe", "Test Phone", os.urandom(32), pc_grants={"pc.files": time.time() + 600}).save()
    return control


def ask(path: str) -> tuple[dict, list]:
    """(the listing for `path`, the names of files the PC would send for it)."""
    sent: list = []

    async def fake_send(_conn, name, opened=None, **_kw):
        sent.append((name.name, os.pread(opened.fd, 100, 0)))

    async def run():
        conn = _Conn()
        control = _control()
        env = types.SimpleNamespace(payload={"path": path})
        await control._on_files_list(conn, env)
        await control._on_files_get(conn, env)
        await asyncio.sleep(0.05)
        return conn.sent[0][1]

    real = file_transfer.send_file
    file_transfer.send_file = fake_send
    try:
        return asyncio.run(run()), sent
    finally:
        file_transfer.send_file = real


def test_refused_paths_are_audited():
    layout = shared_layout.ensure_layout()
    (layout.outgoing / "private-name").symlink_to("/etc/hostname")
    records: list = []
    control = _control()
    control._server = types.SimpleNamespace(audit=lambda event, device, **meta: records.append((event, device, meta)))

    async def run():
        await control._on_files_get(_Conn(), types.SimpleNamespace(payload={"path": "private-name"}))

    asyncio.run(run())
    (layout.outgoing / "private-name").unlink()
    check("a refused download is recorded as access.denied, with the rule", len(records) == 1
          and records[0][0] == "access.denied" and records[0][2]["mode"].startswith("files.refused."))
    check("…and without the file's name", "private-name" not in repr(records))


def names(listing) -> list:
    return [e["name"] for e in listing["entries"]]


def test_shared_root_blocks_home_files():
    layout = shared_layout.ensure_layout()
    (_HOME / "Documents").mkdir(exist_ok=True)
    (_HOME / "Documents" / "tax.pdf").write_text("private")
    (layout.outgoing / "hello.txt").write_text("hi")
    (layout.outgoing / "sub").mkdir(exist_ok=True)
    (layout.outgoing / "sub" / "in.txt").write_text("in")
    (layout.incoming / "upload.txt").write_text("up")
    root, _ = ask("/")
    check("the top of the listing is Outgoing, nothing else", names(root) == ["sub", "hello.txt"])
    check("a shared file is served", ask("/hello.txt")[1] == [("hello.txt", b"hi")])
    check("…also from a sub-folder", ask("/sub/in.txt")[1] == [("in.txt", b"in")] and names(ask("/sub")[0]) == ["in.txt"])
    for path in ("Documents/tax.pdf", "/Documents/tax.pdf", "../../Documents/tax.pdf", "../Incoming/upload.txt",
                 str(_HOME / "Documents" / "tax.pdf"), "sub/../../Incoming/upload.txt", "x\0y"):
        listing, sent = ask(path)
        check(f"{path!r} is neither listed nor sent", not sent and not listing["entries"] and listing.get("error"))
    check("the old whole-home functions are gone",
          not hasattr(pc_info, "list_dir") and not hasattr(pc_info, "resolve_home_file"))


def test_shared_root_blocks_passphrase_filename():
    layout = shared_layout.ensure_layout()
    secret = _HOME / "phonebridge-signing-backup-passphrase.txt"   # a stand-in, in a throw-away home
    secret.write_text("not a real passphrase")
    (layout.outgoing / "link-to-it").symlink_to(secret)
    os.link(secret, layout.outgoing / "hardlink-to-it")
    for path in (secret.name, "../../" + secret.name, "link-to-it", "hardlink-to-it"):
        check(f"{path} is not sent", not ask(path)[1])
    check("neither link is listed", not {"link-to-it", "hardlink-to-it"} & set(names(ask("/")[0])))


def test_shared_root_blocks_dotdirs_and_signing_dir():
    layout = shared_layout.ensure_layout()
    for folder in (".ssh", ".config/phonebridge", "PhoneBridge-signing"):
        (_HOME / folder).mkdir(parents=True, exist_ok=True)
        (_HOME / folder / "key").write_text("secret")
        listing, sent = ask(folder)
        check(f"{folder} is not listed or sent", not listing["entries"] and not sent and not ask(folder + "/key")[1])
    (layout.outgoing / ".hidden").write_text("h")
    (layout.outgoing / "keys").symlink_to(_HOME / ".ssh")
    check("hidden names and linked folders stay refused",
          not ask(".hidden")[1] and not ask("keys/key")[1] and not ask("keys")[0]["entries"]
          and not {".hidden", "keys"} & set(names(ask("/")[0])))


for name, test in list(globals().items()):
    if name.startswith("test_"):
        print(name)
        test()
print(f"{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
