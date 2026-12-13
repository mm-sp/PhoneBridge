#!/usr/bin/env python3
"""COMMIT-A1: the `SafeRoot` path engine (`phonebridge/shared_files.py`), tested on its own (it is not wired in yet).

Needs a kernel with `openat2` (5.6 or newer) and at least one real mount point (/proc, /dev, ...). Where the engine is
unavailable the engine itself refuses to work, and these tests then FAIL: there is no fallback to test instead.
Run directly: `python3 tests/test_shared_files.py`"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import errno
import os
import random
import re
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phonebridge import shared_files as sf  # noqa: E402

PASS = FAIL = 0


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


def rejects(fn, *exc_types):
    try:
        fn()
    except exc_types or (Exception,):
        return True
    except Exception:
        return False
    return False


def write(path, data=b"data", mode=0o600):
    with open(path, "wb") as fh:
        fh.write(data)
    os.chmod(path, mode)


def make_tree():
    """tmp/outside/secret and tmp/root/{a.txt, sub/b.txt}; the root is 0700."""
    tmp = tempfile.mkdtemp(prefix="pb-sf-")
    root = os.path.join(tmp, "root")
    os.makedirs(os.path.join(root, "sub"))
    os.makedirs(os.path.join(tmp, "outside"))
    os.chmod(root, 0o700)
    write(os.path.join(root, "a.txt"), b"alpha")
    write(os.path.join(root, "sub", "b.txt"), b"beta")
    write(os.path.join(tmp, "outside", "secret"), b"SECRET")
    return tmp, root


def read_all(opened):
    with opened:
        return os.read(opened.fd, 1 << 16)


def test_basics_and_listing():
    tmp, root = make_tree()
    try:
        os.symlink("a.txt", os.path.join(root, "link.txt"))
        write(os.path.join(root, ".hidden"), b"h")
        os.mkfifo(os.path.join(root, "fifo"))
        with sf.SafeRoot(root) as r:
            check("a file in the root and in a sub-folder opens",
                  read_all(r.open_file("a.txt")) == b"alpha" and read_all(r.open_file("sub/b.txt")) == b"beta")
            entries, truncated = r.list_dir()
            names = {e["name"]: e for e in entries}
            check("listing shows files and folders only: no dotfile, symlink or FIFO, no counts for folders",
                  set(names) == {"a.txt", "sub"} and not truncated and names["a.txt"]["size"] == 5
                  and names["sub"] == {"name": "sub", "kind": "dir", "mtime": names["sub"]["mtime"]})
            check("a sub-folder lists", [e["name"] for e in r.list_dir("sub")[0]] == ["b.txt"])
            check("a missing file is a normal FileNotFoundError", rejects(lambda: r.open_file("nope"), FileNotFoundError))
        mode = os.stat(root).st_mode
        os.chmod(root, 0o777)
        try:
            check("a root other users can write to is refused", rejects(lambda: sf.SafeRoot(root), sf.PathRejected))
        finally:
            os.chmod(root, mode & 0o7777)
        os.symlink(root, os.path.join(tmp, "rootlink"))
        check("a root that is a symlink, or a plain file, is refused",
              rejects(lambda: sf.SafeRoot(os.path.join(tmp, "rootlink")), sf.PathRejected)
              and rejects(lambda: sf.SafeRoot(os.path.join(root, "a.txt")), sf.PathRejected))
        check("a root owned by somebody else is refused", rejects(lambda: sf.SafeRoot(root, owner_uid=os.getuid() + 1),
                                                                   sf.PathRejected))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_path_traversal_variants_refused():
    tmp, root = make_tree()
    try:
        bad = ["../outside/secret", "sub/../../outside/secret", "sub/../a.txt", "./a.txt", "a.txt/.", "sub//b.txt",
               "sub/", "/a.txt", os.path.join(tmp, "outside", "secret"), "", "..", ".", "sub/.hidden", ".a",
               "a" * 256, "sub/" + "b" * 300, "x/" * 3000 + "y", "a\nb", "a\x7fb", "\udc80", "..\\outside",
               "%2e%2e/outside/secret"]
        with sf.SafeRoot(root) as r:
            results = []
            for p in bad:
                try:
                    r.open_file(p).close()
                    results.append((p, "opened"))
                except sf.PathRejected:
                    pass
                except FileNotFoundError:
                    if p in ("..\\outside", "%2e%2e/outside/secret"):
                        pass  # literal odd names: just absent
                    else:
                        results.append((p, "not rejected lexically"))
            check("every traversal / absolute / hidden / malformed / over-long variant is refused: " + repr(results),
                  not results)
            check("a non-string path is refused", rejects(lambda: r.open_file(b"a.txt"), sf.PathRejected)
                  and rejects(lambda: r.open_file(None), sf.PathRejected))
            check("list_dir refuses the same escapes", all(
                rejects(lambda p=p: r.list_dir(p), sf.PathRejected) for p in ("..", "../outside", "/", "sub/..", ".x")))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_symlink_variants_refused():
    tmp, root = make_tree()
    try:
        os.symlink(os.path.join(tmp, "outside", "secret"), os.path.join(root, "abs_link"))
        os.symlink("../outside/secret", os.path.join(root, "rel_escape"))
        os.symlink("a.txt", os.path.join(root, "in_tree"))
        os.symlink("sub", os.path.join(root, "dir_link"))
        os.symlink(os.path.join(tmp, "outside"), os.path.join(root, "sub", "up_dir"))
        os.symlink("nowhere", os.path.join(root, "dangling"))
        with sf.SafeRoot(root) as r:
            cases = ["abs_link", "rel_escape", "in_tree", "dir_link/b.txt", "sub/up_dir/secret", "dangling"]
            bad = [p for p in cases if not rejects(lambda p=p: r.open_file(p), sf.PathRejected, FileNotFoundError)]
            opened = []
            for p in cases:
                try:
                    r.open_file(p).close()
                    opened.append(p)
                except Exception:
                    pass
            check("an absolute, an escaping, an in-tree, a directory and a dangling symlink are all refused: "
                  + repr(bad or opened), not bad and not opened)
            check("a symlinked directory is not listed into", rejects(lambda: r.list_dir("dir_link"), sf.PathRejected))
            check("symlinks are not listed", all("link" not in e["name"] and e["name"] not in ("in_tree", "dangling",
                                                                                              "rel_escape")
                                                 for e in r.list_dir()[0]))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_hardlink_refused():
    tmp, root = make_tree()
    try:
        os.link(os.path.join(tmp, "outside", "secret"), os.path.join(root, "hard"))
        os.link(os.path.join(root, "a.txt"), os.path.join(root, "twin"))
        with sf.SafeRoot(root) as r:
            check("a hard link to a file outside is refused", rejects(lambda: r.open_file("hard"), sf.PathRejected))
            check("both names of a file with two links are refused",
                  rejects(lambda: r.open_file("a.txt"), sf.PathRejected)
                  and rejects(lambda: r.open_file("twin"), sf.PathRejected))
            check("hard-linked files are not listed", [e["name"] for e in r.list_dir()[0]] == ["sub"])
        os.unlink(os.path.join(root, "twin"))
        with sf.SafeRoot(root) as r:
            check("a file is available again once only one name is left", read_all(r.open_file("a.txt")) == b"alpha")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_nul_byte_path_rejected_cleanly():
    tmp, root = make_tree()
    try:
        with sf.SafeRoot(root) as r:
            outcomes = []
            for p in ("a.txt\0", "a.txt\0/../x", "\0", "sub/b.txt\0.png", "a.txt\x00../../outside/secret"):
                try:
                    r.open_file(p)
                    outcomes.append("opened")
                except sf.PathRejected as exc:
                    outcomes.append(exc.reason)
                except Exception as exc:
                    outcomes.append(type(exc).__name__)
            check("a NUL byte gives PathRejected('nul'), never a truncated path: " + repr(outcomes),
                  outcomes == ["nul"] * 5)
            check("list_dir with a NUL is rejected too", rejects(lambda: r.list_dir("sub\0"), sf.PathRejected))
            check("the raw call refuses a NUL as well", rejects(
                lambda: sf._raw_openat2(r._fd, b"a.txt\0x", os.O_RDONLY, 0, sf.RESOLVE_ALL), sf.PathRejected))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_fifo_and_device_node_refused():
    tmp, root = make_tree()
    try:
        os.mkfifo(os.path.join(root, "pipe"))
        with sf.SafeRoot(root) as r:
            start = time.monotonic()
            ok_fifo = rejects(lambda: r.open_file("pipe"), sf.PathRejected)
            check("a FIFO is refused without blocking", ok_fifo and time.monotonic() - start < 2)
            check("a directory is not a file", rejects(lambda: r.open_file("sub"), sf.PathRejected))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    # A real device node can't be made without privileges: use /dev, pretending to be its owner (root).
    try:
        with sf.SafeRoot("/dev", owner_uid=0) as r:
            check("a character device (/dev/null) is refused", rejects(lambda: r.open_file("null"), sf.PathRejected))
    except sf.PathRejected:
        check("a character device is refused (the /dev root itself was refused)", True)


def test_directory_swapped_for_symlink_during_open():
    tmp, root = make_tree()
    try:
        os.makedirs(os.path.join(tmp, "outside", "sub"), exist_ok=True)
        write(os.path.join(tmp, "outside", "sub", "b.txt"), b"SECRET")
        stop = threading.Event()
        sub, hold = os.path.join(root, "sub"), os.path.join(root, "sub_hold")

        def flipper():
            while not stop.is_set():
                try:
                    os.rename(sub, hold)
                    os.symlink(os.path.join(tmp, "outside", "sub"), sub)
                    os.unlink(sub)
                    os.rename(hold, sub)
                except OSError:
                    pass

        t = threading.Thread(target=flipper, daemon=True)
        leaked = opened = 0
        with sf.SafeRoot(root) as r:
            t.start()
            end = time.monotonic() + 1.5
            while time.monotonic() < end:
                try:
                    data = read_all(r.open_file("sub/b.txt"))
                except (sf.PathRejected, OSError):
                    continue
                opened += 1
                if data != b"beta":
                    leaked += 1
            stop.set()
            t.join(3)
        check(f"a folder swapped for a symlink while opening never leaks the outside file (opened {opened} times, "
              f"leaked {leaked})", leaked == 0 and opened > 0)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_path_property_random_inputs():
    tmp, root = make_tree()
    try:
        rng = random.Random(20261202)
        alphabet = ["a", "b", ".", "..", "/", "/", "sub", "a.txt", "b.txt", "\0", "\n", "é", " ", "\\", "~", "‮"]

        def oracle_bad(s):
            if s == "" or "\0" in s or s.startswith("/"):
                return True
            for c in s.split("/"):
                if c in ("", ".", "..") or c.startswith(".") or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in c):
                    return True
            return False

        mismatches, escapes = [], []
        with sf.SafeRoot(root) as r:
            for _ in range(4000):
                s = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 7)))
                try:
                    opened = r.open_file(s)
                except sf.PathRejected as exc:
                    lexical = exc.reason in ("empty", "nul", "absolute", "component", "hidden", "too_long", "control",
                                             "encoding", "type")
                    if lexical != oracle_bad(s):
                        mismatches.append(s)  # (other reasons, e.g. a directory or a path below a file, are legitimate)
                    continue
                except OSError:
                    if oracle_bad(s):
                        mismatches.append(s)
                    continue
                with opened:
                    real = os.path.realpath(f"/proc/self/fd/{opened.fd}")
                    if oracle_bad(s):
                        mismatches.append(s)
                    if not real.startswith(os.path.realpath(root) + os.sep):
                        escapes.append(s)
        check("random paths: the engine and an independent rule agree and nothing opens outside the root: "
              + repr((mismatches[:3], escapes[:3])), not mismatches and not escapes)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_mount_point_crossing_refused_dev_proc_tmpfs():
    crossed, tested = [], []
    for mount, rel in (("/proc", "proc/self/status"), ("/dev", "dev/null")):
        if os.path.ismount(mount):
            try:
                root = sf.SafeRoot("/", owner_uid=0)
            except PermissionError:
                continue  # the sandbox hides "/" itself; the /dev/shm case below still covers a mount crossing
            tested.append(mount)
            with root as r:
                try:
                    r.open_file(rel).close()
                    crossed.append(mount)
                except sf.PathRejected:
                    pass
                except OSError:
                    crossed.append(mount + " (wrong error)")
    check("a path through /proc or /dev (a mount point) is never opened: tested " + repr(tested) + ", crossed "
          + repr(crossed), not crossed)
    if os.path.ismount("/dev/shm"):
        d = tempfile.mkdtemp(prefix="pb-sf-", dir="/dev/shm")
        try:
            write(os.path.join(d, "f"), b"t")
            try:
                dev_root = sf.SafeRoot("/dev", owner_uid=0)
            except PermissionError:
                dev_root = None
            if dev_root is not None:
                tested.append("/dev/shm")
                with dev_root as r:
                    check("a tmpfs under the root (/dev/shm) is refused", rejects(
                        lambda: r.open_file("shm/" + os.path.basename(d) + "/f"), sf.PathRejected))
            with sf.SafeRoot(d) as r:
                check("the same tmpfs is fine as the root itself", read_all(r.open_file("f")) == b"t")
        finally:
            shutil.rmtree(d, ignore_errors=True)
    else:
        print("  (/dev/shm is not a mount here; the tmpfs case was not run)")
    check("at least one real mount crossing could be tried here: " + repr(tested), bool(tested))


def test_openat2_self_test_fail_closed():
    tmp, root = make_tree()
    real = sf._raw_openat2
    try:
        check("the self-test passes on this kernel", sf.engine_status()[0] is True)
        for err in (errno.ENOSYS, errno.EPERM, errno.EINVAL):
            def broken(*_a, _err=err):
                raise OSError(_err, os.strerror(_err))
            sf._raw_openat2 = broken
            sf._reset_self_test()
            ok, reason = sf.engine_status()
            check(f"{errno.errorcode[err]} from openat2 disables the engine with a reason: {reason!r}", not ok and reason)
            check(f"{errno.errorcode[err]}: no SafeRoot can be created", rejects(lambda: sf.SafeRoot(root), sf.ResolverUnavailable))

        def ignores_flags(dirfd, path, flags, mode, resolve):
            return real(dirfd, path, flags, mode, 0)  # a kernel that doesn't enforce the restrictions
        sf._raw_openat2 = ignores_flags
        sf._reset_self_test()
        ok, reason = sf.engine_status()
        check(f"an openat2 that ignores the restrictions fails the self-test: {reason!r}", not ok)

        sf._raw_openat2 = real
        sf._reset_self_test()
        with sf.SafeRoot(root) as r:
            sf._raw_openat2 = lambda *a: (_ for _ in ()).throw(OSError(errno.ENOSYS, "x"))
            sf._reset_self_test()
            check("an open SafeRoot stops working once the engine is found unusable",
                  rejects(lambda: r.open_file("a.txt"), sf.ResolverUnavailable)
                  and rejects(lambda: r.list_dir(), sf.ResolverUnavailable))
    finally:
        sf._raw_openat2 = real
        sf._reset_self_test()
        shutil.rmtree(tmp, ignore_errors=True)
    check("the engine works again after the patches are removed", sf.engine_status()[0] is True)


def test_no_fallback_resolver_static():
    src = Path(sf.__file__).read_text(encoding="utf-8")
    code = "\n".join(re.sub(r"#.*", "", ln) for ln in src.splitlines())
    code = re.sub(r'""".*?"""', "", code, flags=re.S)
    forbidden = [r"\brealpath\b", r"\.resolve\(", r"os\.walk", r"\breadlink\b", r"\bdir_fd\b", r"os\.path\.abspath",
                 r"os\.path\.normpath", r"os\.path\.commonpath", r"os\.path\.commonprefix", r"\.is_relative_to",
                 r"os\.stat\(", r"os\.lstat\(", r"os\.listdir", r"\bglob\b", r"openat\(", r"fwalk"]
    found = [p for p in forbidden if re.search(p, code)]
    check("the module has no fallback resolver (realpath, walk, dir_fd, stat by path, ...): " + repr(found), not found)
    check("exactly one os.open call exists (the helper that opens a directory without following links)",
          len(re.findall(r"\bos\.open\(", code)) == 1 and "O_NOFOLLOW" in code.split("def _open_dir_nofollow")[1][:200])
    check("every resolution goes through the single openat2 wrapper",
          code.count("_raw_openat2(") >= 3 and "RESOLVE_ALL" in code)
    flags = [sf.RESOLVE_BENEATH, sf.RESOLVE_NO_XDEV, sf.RESOLVE_NO_SYMLINKS, sf.RESOLVE_NO_MAGICLINKS]
    check("RESOLVE_ALL is exactly the four flags of the design",
          sf.RESOLVE_ALL == sum(flags) and sorted(flags) == [1, 2, 4, 8])


def run():
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            print(name)
            fn()
    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


def run_bindmount(share: str) -> int:
    """The maintainer's VM check: `share` has Outgoing/ok.txt and a bind mount at Outgoing/mnt holding outside.txt,
    from the same file system. Only a disposable VM can set that up (it needs root to mount)."""
    outgoing = os.path.join(share, "Outgoing")

    def refused(fn) -> bool:
        try:
            fn()
        except sf.PathRejected:
            return True
        return False

    check("the bind mount is in place and on the same file system (st_dev cannot tell them apart)",
          os.path.isfile(os.path.join(outgoing, "mnt", "outside.txt"))
          and os.stat(os.path.join(outgoing, "mnt")).st_dev == os.stat(outgoing).st_dev)
    with sf.SafeRoot(outgoing) as root:
        with root.open_file("ok.txt") as got:
            check("an ordinary file is served", os.read(got.fd, 100).startswith(b"permitted"))
        check("a file behind the bind mount is refused", refused(lambda: root.open_file("mnt/outside.txt")))
        check("the mount is not listed", [e["name"] for e in root.list_dir("")[0]] == ["ok.txt"])
        check("the mounted folder cannot be listed", refused(lambda: root.list_dir("mnt")))
    dfd = os.open(outgoing, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fd = sf._raw_openat2(dfd, b"mnt/outside.txt", os.O_RDONLY, 0, sf.RESOLVE_BENEATH)
        check("negative control: without NO_XDEV the kernel does open it", os.read(fd, 100) == b"OUTSIDE-SECRET\n")
        os.close(fd)
    except OSError as exc:
        check(f"negative control: without NO_XDEV the kernel does open it ({exc})", False)
    finally:
        os.close(dfd)
    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--bindmount"]:
        raise SystemExit(run_bindmount(sys.argv[2]))
    raise SystemExit(run())
