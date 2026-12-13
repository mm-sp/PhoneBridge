#!/usr/bin/env python3
"""packaging/install.sh writes a desktop entry that starts PhoneBridge even when the launcher's folder is not on the
desktop session's PATH. Runs the real script against a temporary home, with a stand-in python3 (no virtualenv is made and
nothing is downloaded). Run: python3 tests/test_install_script.py"""
import os.path as _p, sys as _s; _s.path.insert(0, _p.dirname(_p.abspath(__file__))); import _home  # noqa: E401,E402,F401  (first: isolates HOME)
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "packaging/install.sh"
SOURCE_ENTRY = Path(__file__).resolve().parents[1] / "data/dev.phonebridge.Linux.desktop"
PASS = FAIL = 0

FAKE_PYTHON = """#!/usr/bin/env bash
if [ "$1" = "-m" ] && [ "$2" = "venv" ]; then
  dir="${@: -1}"; mkdir -p "$dir/bin"
  printf '#!/bin/sh\\nexit 0\\n' > "$dir/bin/pip"; chmod +x "$dir/bin/pip"
fi
"""


def check(label, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok ' if cond else 'FAIL'} {label}")


def install(tmp: Path, home: Path, **extra) -> tuple[int, list[str]]:
    """(exit status, the lines of the installed desktop entry)."""
    fake = tmp / "fake-bin"
    fake.mkdir(exist_ok=True)
    (fake / "python3").write_text(FAKE_PYTHON)
    (fake / "python3").chmod(0o755)
    env = {k: v for k, v in os.environ.items() if k not in ("PHONEBRIDGE_HOME", "XDG_DATA_HOME", "XDG_BIN_HOME")}
    env.update(HOME=str(home), PATH=f"{fake}:/usr/bin:/bin", **{k: str(v) for k, v in extra.items()})
    done = subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, env=env, timeout=60)
    if done.returncode:
        print(f"     exit {done.returncode}: {(done.stdout + done.stderr)[-800:]}")
    entry = Path(env.get("XDG_DATA_HOME", home / ".local/share")) / "applications/dev.phonebridge.Linux.desktop"
    return done.returncode, entry.read_text().splitlines() if entry.exists() else []


def main() -> int:
    tmp = Path(tempfile.mkdtemp())
    source = SOURCE_ENTRY.read_text().splitlines()
    others = [line for line in source if not line.startswith("Exec=")]

    print("1. default locations")
    home = tmp / "a"
    status, lines = install(tmp, home)
    launcher = home / ".local/bin/phonebridge"
    check("the script succeeds", status == 0)
    check("the launcher is installed", launcher.is_file() and os.access(launcher, os.X_OK))
    check("the entry names the launcher in full", [l for l in lines if l.startswith("Exec=")] == [f'Exec="{launcher}"'])
    check("the rest of the entry is unchanged", [l for l in lines if not l.startswith("Exec=")] == others)

    print("2. a launcher folder with a space and characters a text replacement could trip over")
    home, bin_dir = tmp / "b", tmp / "b/my tools & |x"
    status, lines = install(tmp, home, XDG_BIN_HOME=bin_dir, XDG_DATA_HOME=tmp / "b/data")
    check("the script succeeds", status == 0)
    check("the path is quoted as it is", f'Exec="{bin_dir}/phonebridge"' in lines)

    print("3. a path the desktop-entry format would need escaped")
    home, bin_dir = tmp / "c", tmp / "c/odd$dir%"
    status, lines = install(tmp, home, XDG_BIN_HOME=bin_dir)
    check("the script succeeds", status == 0)
    check("the entry is installed as shipped rather than broken", lines == source)

    shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
