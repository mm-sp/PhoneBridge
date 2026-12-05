"""Not part of the suite (it needs the bind mounts). Extra checks around the mandatory bind-mount test. Runs as the unprivileged user inside the disposable VM.
phase "mounted": bind mounts at Outgoing/mnt and Incoming/mnt. phase "unmounted": after root removed them."""
import asyncio, os, sys, time, types
from pathlib import Path

repo, phase = sys.argv[1], sys.argv[2]
sys.path.insert(0, repo + "/linux")
# The screen portal needs GStreamer, which this image lacks and these checks never use.
stub = types.ModuleType("phonebridge.pc_remote")
stub.BTN_LEFT = stub.BTN_MIDDLE = stub.BTN_RIGHT = 0
stub.KEYSYMS, stub.RemoteDesktop, stub.ScreenStreamer = {}, object, object
sys.modules["phonebridge.pc_remote"] = stub
from phonebridge import file_transfer as ft, pc_control, shared_files as sf, shared_layout

PASS = FAIL = 0
def check(label, ok):
    global PASS, FAIL
    PASS, FAIL = PASS + bool(ok), FAIL + (not ok)
    print(f"  {'ok ' if ok else 'FAIL'} {label}")
def refused(fn, *kinds):
    try:
        fn()
    except kinds or (sf.PathRejected,):
        return True
    return False

share = Path.home() / "PhoneBridge-Shared"     # HOME is /srv/pbtest/home, whose share is the prepared one
lay = shared_layout.ensure_layout()

async def main():
    audits, sent = [], []
    control = pc_control.PcControl.__new__(pc_control.PcControl)
    control._server = types.SimpleNamespace(audit=lambda *a, **k: audits.append((a, k)), get_connection=lambda fp: None)
    control._control_ended = {}
    control._sending = {}
    control._allowed = lambda _fp, _cap: True   # permission is not what is tested here: the paths are
    async def off(fn, *args): return fn(*args)
    control._off_thread = off
    class Conn:
        fingerprint = "vm"
        async def send(self, _c, t, p): sent.append((t, p))
    async def ask(handler, path):
        sent.clear()
        await handler(Conn(), types.SimpleNamespace(payload={"path": path}))
        return sent[0] if sent else (None, {})
    if phase == "mounted":
        for path in ("mnt/outside.txt", "../secret/outside.txt", "/etc/passwd", "../../etc/passwd", "mnt/../ok.txt",
                     "ok.txt/..", "link_out", "link_dir/passwd", "ok.txt\0x", "hard_link", ".hidden"):
            t, p = await ask(control._on_files_get, path)
            check(f"download of {path!r} refused, nothing offered", t == "pc.status" and "can't be sent" in p.get("message", ""))
        audits.clear()
        await ask(control._on_files_get, "mnt/outside.txt")
        check(f"the refused download behind the mount is audited: {audits}",
              len(audits) == 1 and audits[0][0][0] == "access.denied" and "outside" not in repr(audits))
        t, p = await ask(control._on_files_list, "/")
        names = [e["name"] for e in p.get("entries", [])]
        check(f"listing shows neither the mount, links nor hidden files: {names}", names == ["ok.txt"])
        for path in ("mnt", "..", "link_dir", "/etc"):
            t, p = await ask(control._on_files_list, path)
            check(f"listing {path!r} refused", not p.get("entries") and p.get("error"))
        for name, expect in (("mnt/new.txt", "new.txt"), ("../../secret/x", "x"), ("mnt", "mnt (1)")):
            part = lay.temporary / ".pb-vm.part"; part.write_bytes(b"upload")
            dest = ft._store(part, lay.incoming, name)
            check(f"upload named {name!r} is saved as Incoming/{dest.name}", dest.parent == lay.incoming and dest.name == expect)
        part = lay.temporary / ".pb-vm2.part"; part.write_bytes(b"upload")
        check("moving a partial into the mounted folder fails (no rename across a mount)",
              refused(lambda: shared_layout.move_no_replace(part, lay.incoming / "mnt" / "n"), OSError))
        check("…and the partial is still there", part.exists()); part.unlink()
        check("the outgoing root does not allow writing through the resolver (no write call exists)",
              not any(n.startswith(("create", "write", "delete", "rename", "mkdir")) for n in dir(sf.SafeRoot)))
        check("another user can't list the shared folder (0700)",
              all(oct(os.stat(d).st_mode & 0o777) == "0o700" for d in (lay.base, lay.outgoing, lay.incoming, lay.temporary)))
        check("an unprivileged user can't mount or unmount", os.system(f"umount '{lay.outgoing}/mnt' 2>/dev/null") != 0)
    else:
        # failure recovery and cleanup
        t, p = await ask(control._on_files_list, "/")
        check("after unmounting, the folder is an ordinary empty one", "mnt" in [e["name"] for e in p["entries"]]
              and not (lay.outgoing / "mnt" / "outside.txt").exists())
        old = lay.temporary / ".pb-crash.part"; old.write_bytes(b"x"); os.utime(old, (1, 1))
        fresh = lay.temporary / ".pb-live.part"; fresh.write_bytes(b"x")
        os.symlink("/srv/pbtest/secret/outside.txt", lay.temporary / ".pb-link.part")
        ft.purge_stale_partials(lay.temporary)
        check("a partial abandoned by a crash is removed after 24 h, a recent one kept", not old.exists() and fresh.exists())
        check("purging never follows a link to its target", Path("/srv/pbtest/secret/outside.txt").exists())
        os.rename(lay.outgoing, lay.base / "Outgoing.away"); os.symlink("/srv/pbtest/secret", lay.outgoing)
        t, p = await ask(control._on_files_list, "/")
        check("Outgoing replaced by a link is refused, not followed", not p.get("entries") and p.get("error"))
        t, p = await ask(control._on_files_get, "outside.txt")
        check("…also for download", t == "pc.status")
        os.unlink(lay.outgoing); os.rename(lay.base / "Outgoing.away", lay.outgoing)
        t, p = await ask(control._on_files_get, "nothing")
        t, p = await ask(control._on_files_list, "/")
        check("sharing works again once the folder is restored", "ok.txt" in [e["name"] for e in p.get("entries", [])])
    print(f"{PASS} passed, {FAIL} failed")

asyncio.run(main())
raise SystemExit(1 if FAIL else 0)
