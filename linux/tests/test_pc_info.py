#!/usr/bin/env python3
"""The PC facts sent to the phone's tabs: the current Wi-Fi network from `nmcli -t` output, and which paths of the home
folder the PC-files tab can list and fetch.
Run directly: `python3 tests/test_pc_info.py`
"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import os
import sys
import tempfile
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from phonebridge import pc_info  # noqa: E402

PASS = 0
FAIL = 0


def check(label: str, cond: bool) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {label}")
    else:
        FAIL += 1
        print(f" FAIL {label}")


def home_through_a_link() -> None:
    """The phone's PC-files tab where the home folder is reached through a symlink (/home -> /var/home)."""
    real_home = pc_info.HOME
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        home = base / "var" / "home" / "me"
        (home / "Docs").mkdir(parents=True)
        (home / "Docs" / "a.txt").write_text("hi")
        (home / ".ssh").mkdir()
        (home / ".ssh" / "id").write_text("secret")
        (base / "outside").mkdir()
        (base / "outside" / "x.txt").write_text("out")
        (home / "away").symlink_to(base / "outside")
        (home / "keys").symlink_to(home / ".ssh")
        (home / "loop").symlink_to(home / "loop")
        (base / "link").symlink_to(base / "var" / "home")
        pc_info.HOME = base / "link" / "me"

        def listing(path: str) -> dict:
            try:
                return pc_info.list_dir(path)
            except Exception as exc:  # noqa: BLE001 - a crash here disconnects the phone
                return {"raised": repr(exc)}

        def file(path: str):
            try:
                return pc_info.resolve_home_file(path)
            except Exception as exc:  # noqa: BLE001
                return repr(exc)

        try:
            root = listing("/")
            check("a home reached through a link can be browsed", root.get("path") == "/"
                  and "Docs" in [e["name"] for e in root.get("entries", [])])
            docs = listing("/Docs")
            check("…with paths relative to home", docs.get("path") == "/Docs"
                  and [e["name"] for e in docs.get("entries", [])] == ["a.txt"])
            check("…and its files can be fetched", file("/Docs/a.txt") == home / "Docs" / "a.txt")
            check("hidden folders stay refused, directly or through a link",
                  file(".ssh/id") is None and file("keys/id") is None and bool(listing("keys").get("error")))
            check("links and ../ out of home stay refused", file("away/x.txt") is None
                  and file("../../../../outside/x.txt") is None and bool(listing("away").get("error"))
                  and bool(listing("..").get("error")))
            check("a path with a NUL byte is refused, not raised",
                  bool(listing("Docs\0").get("error")) and file("Docs/a.txt\0") is None)
            check("a name too long for the file system is refused, not raised",
                  bool(listing("n" * 5000).get("error")) and file("n" * 5000) is None)
            check("a link loop is refused, not raised", file("loop/a") is None and bool(listing("loop").get("error")))
        finally:
            pc_info.HOME = real_home


def app_list() -> None:
    """Only what the desktop's own app grid would show is offered to the phone."""
    real_dirs, real_env = pc_info._APP_DIRS, os.environ.get("XDG_CURRENT_DESKTOP")
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)

        def app(name: str, *lines: str) -> None:
            (folder / f"{name}.desktop").write_text(
                "\n".join(["[Desktop Entry]", "Type=Application", f"Name={name}", "Exec=true", *lines]) + "\n")

        app("plain")
        app("found", f"TryExec={sys.executable}")
        app("on-path", "TryExec=sh")
        app("missing", "TryExec=/nonexistent/program")
        app("not-here", "NotShowIn=KDE;GNOME;")
        app("elsewhere-only", "NotShowIn=KDE;")
        app("hidden", "NoDisplay=true")
        pc_info._APP_DIRS = [folder]
        os.environ["XDG_CURRENT_DESKTOP"] = "ubuntu:GNOME"
        try:
            names = [a["name"] for a in pc_info.list_apps()]
        finally:
            pc_info._APP_DIRS = real_dirs
            if real_env is None:
                os.environ.pop("XDG_CURRENT_DESKTOP", None)
            else:
                os.environ["XDG_CURRENT_DESKTOP"] = real_env
    check("an app whose program is gone (TryExec) is not offered", "missing" not in names
          and {"plain", "found", "on-path"} <= set(names))
    check("an app that excludes this desktop (NotShowIn) is not offered", "not-here" not in names
          and "elsewhere-only" in names and "hidden" not in names)


def main() -> int:
    real_run = pc_info.subprocess.run
    seen = {}

    def wifi(output: str) -> dict:
        def fake(argv, **kw):
            seen.update(argv=argv, **kw)
            return types.SimpleNamespace(stdout=output, returncode=0)

        pc_info.subprocess.run = fake
        try:
            return pc_info._wifi()  # noqa: SLF001
        except Exception as exc:  # noqa: BLE001 - a crash here disconnects the phone
            return {"raised": repr(exc)}
        finally:
            pc_info.subprocess.run = real_run

    check("the connected network is picked", wifi("no:Other:90\nyes:Home:72\n")
          == {"wifi_ssid": "Home", "wifi_signal_pct": 72})
    check("a network name containing ':' is read whole", wifi("yes:Cafe\\: guest:55\n")
          == {"wifi_ssid": "Cafe: guest", "wifi_signal_pct": 55})
    check("an escaped backslash is unescaped", wifi("yes:a\\\\b:40\n").get("wifi_ssid") == "a\\b")
    check("a missing signal value is 0", wifi("yes:Home:\n") == {"wifi_ssid": "Home", "wifi_signal_pct": 0})
    check("an unreadable signal value is 0", wifi("yes:Home:--\n").get("wifi_signal_pct") == 0)
    check("a truncated line is ignored", wifi("yes\nyes:Home\n") == {})
    check("no active network gives nothing", wifi("no:Other:90\n") == {})
    check("nmcli is asked for untranslated UTF-8 output",
          seen.get("env", {}).get("LC_ALL") == "C.UTF-8" and seen.get("errors") == "replace")

    home_through_a_link()
    app_list()

    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
