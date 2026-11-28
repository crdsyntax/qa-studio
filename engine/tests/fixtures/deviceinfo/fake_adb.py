#!/usr/bin/env python3
import os
import sys
import time
from pathlib import Path

FIXTURES = Path(os.environ.get("FAKE_DEVICE_FIXTURES") or Path(__file__).resolve().parent)
SERIAL = "DEMO000000000001"


def emit(name):
    sys.stdout.write((FIXTURES / name).read_text(encoding="utf-8"))
    raise SystemExit(0)


def main():
    args = sys.argv[1:]
    mode = os.environ.get("FAKE_DEVICE_MODE", "device")
    slow = os.environ.get("FAKE_DEVICE_SLOW", "")
    if args == ["version"]:
        emit("adb_version.txt")
    if args in (["devices"], ["devices", "-l"]):
        if mode == "absent":
            print("List of devices attached")
            raise SystemExit(0)
        if mode == "unauthorized":
            emit("devices_l_unauthorized.txt")
        if mode == "offline":
            emit("devices_l_offline.txt")
        if mode == "tcpip":
            emit("devices_l_tcpip.txt")
        emit("devices_l.txt")
    if len(args) < 3 or args[0] != "-s" or args[1] != SERIAL:
        raise SystemExit(1)
    rest = args[2:]
    if rest == ["get-state"]:
        print(mode)
        raise SystemExit(0)
    if mode != "device":
        print("error: device " + mode, file=sys.stderr)
        raise SystemExit(1)
    if rest == ["shell", "getprop"]:
        emit("getprop.txt")
    if rest == ["shell", "cat", "/proc/cpuinfo"]:
        emit("cpuinfo.txt")
    if rest == ["shell", "wm", "size"]:
        if slow == "wm":
            time.sleep(2)
        if os.environ.get("FAKE_DEVICE_SIZE_OVERRIDE") == "1":
            emit("wm_size_override.txt")
        emit("wm_size_physical.txt")
    if rest == ["shell", "wm", "density"]:
        if os.environ.get("FAKE_DEVICE_DENSITY_OVERRIDE") == "1":
            emit("wm_density_override.txt")
        emit("wm_density_physical.txt")
    if rest == ["shell", "dumpsys", "input"]:
        if os.environ.get("FAKE_DEVICE_WINDOW_ONLY") == "1":
            raise SystemExit(1)
        emit("dumpsys_input.txt")
    if rest == ["shell", "dumpsys", "window"]:
        emit("dumpsys_window.txt")
    if rest == ["shell", "dumpsys", "display"]:
        emit("dumpsys_display.txt")
    if rest == ["shell", "dumpsys", "battery"]:
        if os.environ.get("FAKE_DEVICE_BATTERY") == "discharging":
            emit("dumpsys_battery_discharging.txt")
        emit("dumpsys_battery_charging.txt")
    if rest[:3] == ["shell", "dumpsys", "package"]:
        if rest[3] == "com.ausente.app":
            emit("dumpsys_package_absent.txt")
        emit("dumpsys_package.txt")
    if rest == ["shell", "dumpsys", "power"]:
        emit("dumpsys_power.txt")
    if rest == ["shell", "dumpsys", "activity", "activities"]:
        emit("dumpsys_activity.txt")
    if rest == ["shell", "df", "-k", "/data"]:
        emit("df_data.txt")
    if rest == ["shell", "cat", "/proc/meminfo"]:
        emit("meminfo.txt")
    if rest[:3] == ["shell", "settings", "get"]:
        values = {
            ("secure", "navigation_mode"): "2",
            ("system", "font_scale"): "1.0",
            ("global", "stay_on_while_plugged_in"): "3",
            ("global", "window_animation_scale"): "0",
            ("global", "transition_animation_scale"): "0",
            ("global", "animator_duration_scale"): "0",
            ("global", "heads_up_notifications_enabled"): "0",
        }
        print(values.get((rest[3], rest[4]), "null"))
        raise SystemExit(0)
    if rest[:4] == ["shell", "pm", "list", "packages"]:
        print("package:com.example.demo")
        raise SystemExit(0)
    raise SystemExit(1)


main()
