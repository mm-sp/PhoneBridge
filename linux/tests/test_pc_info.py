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


def app_overrides() -> None:
    """The user's own copy of a Flatpak or Snap app's entry is the one listed and launched, as on the desktop."""
    real_dirs = pc_info._APP_DIRS
    user_dir = pc_info.HOME / ".local/share/applications"
    with tempfile.TemporaryDirectory() as tmp:
        # The real folders in their real order, moved under a temporary root.
        moved = {d: Path(tmp) / d.relative_to("/") for d in real_dirs}

        def app(folder: Path, file: str, name: str, *lines: str) -> None:
            moved[folder].mkdir(parents=True, exist_ok=True)
            (moved[folder] / file).write_text(
                "\n".join(["[Desktop Entry]", "Type=Application", f"Name={name}", "Exec=true", *lines]) + "\n")

        others = [d for d in real_dirs if d != user_dir]
        for i, folder in enumerate(others):
            app(folder, f"edited{i}.desktop", f"packaged{i}")
            app(user_dir, f"edited{i}.desktop", f"mine{i}")
            app(folder, f"hidden{i}.desktop", f"unwanted{i}")
            app(user_dir, f"hidden{i}.desktop", f"unwanted{i}", "NoDisplay=true")
        pc_info._APP_DIRS = list(moved.values())
        try:
            names = {a["name"] for a in pc_info.list_apps()}
            launched = [pc_info.desktop_file_path(f"edited{i}.desktop") for i in range(len(others))]
        finally:
            pc_info._APP_DIRS = real_dirs
    check("the user's edited entry is listed instead of the packaged one",
          names == {f"mine{i}" for i in range(len(others))})
    check("the user's edited entry is the one launched",
          all(p is not None and p.parent == moved[user_dir] for p in launched))


def open_ports() -> None:
    """A port the network can reach is never shown as local-only."""
    real_run = pc_info.subprocess.run

    def ports(*locals_: str) -> list[dict]:
        output = "".join(f"tcp LISTEN 0 128 {local} 0.0.0.0:*\n" for local in locals_)
        pc_info.subprocess.run = lambda argv, **kw: types.SimpleNamespace(stdout=output, returncode=0)
        try:
            return pc_info.listening_ports()
        finally:
            pc_info.subprocess.run = real_run

    for order in (("127.0.0.53%lo:53", "192.168.122.1:53"), ("192.168.122.1:53", "127.0.0.53%lo:53")):
        found = ports(*order)
        check(f"a port open on loopback and on the network is listed once, as exposed ({order[0]} first)",
              [(p["port"], p["address"], p["exposed"]) for p in found] == [(53, "192.168.122.1", True)])
    check("every loopback address counts as local-only",
          all(not ports(a)[0]["exposed"] for a in ("127.0.0.1:80", "127.0.1.1:80", "[::1]:80",
                                                   "[::ffff:127.0.0.1]:80")))
    check("wildcard and network addresses count as exposed",
          all(ports(a)[0]["exposed"] for a in ("0.0.0.0:80", "*:80", "[::]:80", "[fe80::1]%eth0:80")))


def versioned_services() -> None:
    """PHP-FPM is listed under the unit names distributions give it."""
    real_run = pc_info.subprocess.run

    def services(*units: tuple[str, str]) -> list[tuple[str, str, str]]:
        output = "".join(f"{unit} loaded {active} running A server\n" for unit, active in units)
        pc_info.subprocess.run = lambda argv, **kw: types.SimpleNamespace(stdout=output, returncode=0)
        try:
            return [(s["name"], s["unit"], s["active"]) for s in pc_info.system_services()]
        finally:
            pc_info.subprocess.run = real_run

    for unit in ("php-fpm.service", "php8.3-fpm.service", "php7-fpm.service"):
        check(f"{unit} is listed as php-fpm", services((unit, "active")) == [("php-fpm", unit, "active")])
    check("of two PHP versions the running one is shown",
          services(("php8.1-fpm.service", "inactive"), ("php8.3-fpm.service", "active"))
          == [("php-fpm", "php8.3-fpm.service", "active")])
    check("other PHP units are not taken for the server", services(("phpsessionclean.service", "active")) == [])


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

    app_list()
    app_overrides()
    open_ports()
    versioned_services()

    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
