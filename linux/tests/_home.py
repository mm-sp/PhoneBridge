"""Keeps every test away from the person's real home folder, settings, keyring and desktop session.

Import it before anything from `phonebridge` (several modules read the home folder when they are loaded):
    import _home  # noqa: F401
HOME, the XDG folders and TMPDIR point into one throw-away folder that is removed when the test ends, and the D-Bus
addresses lead nowhere, so no keyring, settings, notification or network service of the desktop can be reached.
Only the Kotlin toolchain is linked in from the real home, to be read. With PHONEBRIDGE_TEST_REAL_NM=1 the system bus
stays reachable for test_wifi_join.py, which then adds and deletes a NetworkManager profile."""
import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

_MARK = "PHONEBRIDGE_TEST_ROOT"


def _isolate() -> None:
    if os.environ.get(_MARK):   # a child process of an isolated test stays in its parent's folder
        return
    real = Path.home()
    root = Path(tempfile.mkdtemp(prefix="pb-test-"))
    home = root / "home"
    folders = {"HOME": home, "XDG_CONFIG_HOME": home / ".config", "XDG_CACHE_HOME": home / ".cache",
               "XDG_DATA_HOME": home / ".local" / "share", "XDG_STATE_HOME": home / ".local" / "state",
               "XDG_RUNTIME_DIR": root / "run", "TMPDIR": root / "tmp"}
    for name, folder in folders.items():
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.environ[name] = str(folder)
    tempfile.tempdir = None   # read TMPDIR again
    for toolchain in (".gradle", "Android"):
        if (real / toolchain).is_dir():
            (home / toolchain).symlink_to(real / toolchain)
    nowhere = f"unix:path={root}/no-bus"
    if os.environ.get("PHONEBRIDGE_TEST_REAL_NM") != "1":
        os.environ["DBUS_SYSTEM_BUS_ADDRESS"] = nowhere
    os.environ.update({_MARK: str(root), "DBUS_SESSION_BUS_ADDRESS": nowhere,
                       "GSETTINGS_BACKEND": "memory", "MESA_SHADER_CACHE_DISABLE": "true", "PHONEBRIDGE_KEYSTORE": "file", "GDK_BACKEND": "x11"})
    os.environ.pop("WAYLAND_DISPLAY", None)
    owner = os.getpid()

    def cleanup() -> None:
        if os.getpid() != owner:   # a forked child must not remove its parent's folder
            return
        report = os.environ.get("PHONEBRIDGE_TEST_HOME_REPORT")
        if report:   # what the test wrote into its home, i.e. what it would otherwise have written into the real one
            wrote = [os.path.relpath(os.path.join(d, f), home) for d, _s, files in os.walk(home) for f in files]
            wrote += [os.path.relpath(os.path.join(d, s), home) + "/" for d, subs, _f in os.walk(home) for s in subs]
            Path(report, Path(sys.argv[0]).stem).write_text("\n".join(sorted(wrote)))
        shutil.rmtree(root, ignore_errors=True)   # removes the toolchain links, never what they point to

    atexit.register(cleanup)


_isolate()
