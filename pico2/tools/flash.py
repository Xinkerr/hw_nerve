# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Xinkerr

"""Build (optional) and flash hw_nerve over USB.

If the device is running HW Nerve firmware, sends the BOOTSEL command (0x05) to
reboot it into the ROM USB bootloader, then uses picotool to load the UF2.
If the device is not running compatible firmware, put it into BOOTSEL mode
manually (hold BOOTSEL while plugging in) and run again.

Usage:
    python tools/flash.py              # build + flash
    python tools/flash.py --no-build   # flash existing build/hw_nerve.uf2
    python tools/flash.py --bootsel    # only reboot the running device into BOOTSEL
"""
import argparse
import os
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

UF2 = ROOT / "build" / "hw_nerve.uf2"
pico_home = pathlib.Path(os.environ.get("USERPROFILE") or pathlib.Path.home()) / ".pico-sdk"
PICOTOOL = os.environ.get("PICOTOOL") or str(pico_home / "picotool" / "2.3.1" / "picotool" / "picotool.exe")
NINJA = os.environ.get("NINJA") or str(pico_home / "ninja" / "v1.13.2" / "ninja.exe")


def picotool_in_bootsel():
    try:
        res = subprocess.run([PICOTOOL, "info"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return res.returncode == 0 and "Program Information" in res.stdout


def wait_bootsel(timeout=6.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if picotool_in_bootsel():
            return True
        time.sleep(0.25)
    return False


def request_bootsel():
    try:
        import hn_host
    except ImportError as e:
        print(f"cannot import hn_host: {e}")
        return False
    try:
        dev = hn_host.Nerve()
    except Exception as e:
        print(f"device not accessible via WinUSB: {e}")
        return False
    try:
        print("requesting BOOTSEL via command 0x05 ...")
        st = dev.enter_bootsel()
        if st is not None:
            print("BOOTSEL response status:", hn_host.STATUS.get(st, st))
            if st != 0:
                return False
        return True
    except Exception as e:
        print(f"BOOTSEL request failed: {e}")
        return False
    finally:
        dev.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-build", action="store_true", help="skip ninja build")
    ap.add_argument("--bootsel", action="store_true", help="only enter BOOTSEL mode")
    args = ap.parse_args()

    if not args.no_build and not args.bootsel:
        if not (ROOT / "build" / "build.ninja").exists():
            print("build directory is not configured; configure it first (CMake configure).")
            return 1
        print("building ...")
        res = subprocess.run([NINJA, "-C", str(ROOT / "build")])
        if res.returncode != 0:
            print("build failed")
            return 1

    if not picotool_in_bootsel():
        if not request_bootsel():
            print("Put the board into BOOTSEL manually (hold BOOTSEL while plugging in), then rerun.")
            return 1
        if not wait_bootsel(6.0):
            print("device did not appear in BOOTSEL mode")
            return 1
    print("device is in BOOTSEL mode")

    if args.bootsel:
        return 0

    if not UF2.exists():
        print(f"missing {UF2}; build first")
        return 1
    print(f"flashing {UF2.name} ...")
    res = subprocess.run([PICOTOOL, "load", str(UF2), "-fx"])
    if res.returncode != 0:
        print("flash failed")
        return 1
    print("flash done; device rebooted into the application")
    return 0


if __name__ == "__main__":
    sys.exit(main())
