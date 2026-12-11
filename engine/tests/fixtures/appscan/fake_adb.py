#!/usr/bin/env python3
import os
import sys
from pathlib import Path

FIXTURES = Path(os.environ.get("FAKE_APPSCAN_FIXTURES") or Path(__file__).resolve().parent)
SERIAL = os.environ.get("FAKE_APPSCAN_SERIAL", "TMP-0001")
MODE = os.environ.get("FAKE_APPSCAN_MODE", "ok")


def emit(name):
    sys.stdout.write((FIXTURES / name).read_text(encoding="utf-8"))
    raise SystemExit(0)


def main():
    args = sys.argv[1:]
    log = os.environ.get("FAKE_APPSCAN_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as handle:
            handle.write(" ".join(args) + "\n")
    if args == ["version"]:
        print("Android Debug Bridge version 1.0.41")
        raise SystemExit(0)
    if args in (["devices"], ["devices", "-l"]):
        print("List of devices attached")
        print(SERIAL + "\tdevice")
        raise SystemExit(0)
    if len(args) < 3 or args[0] != "-s" or args[1] != SERIAL:
        sys.stderr.write("adb: unknown device\n")
        raise SystemExit(1)
    rest = args[2:]
    if rest == ["get-state"]:
        print("device" if MODE == "ok" else MODE)
        raise SystemExit(0)
    if MODE != "ok":
        sys.stderr.write("error: device " + MODE + "\n")
        raise SystemExit(1)
    if rest == ["shell", "getprop", "ro.product.model"]:
        print("DemoPhone X1")
        raise SystemExit(0)
    if rest == ["shell", "getprop", "ro.build.version.release"]:
        print("14")
        raise SystemExit(0)
    if rest == ["shell", "wm", "size"]:
        emit("wm_size.txt")
    if rest == ["shell", "wm", "density"]:
        emit("wm_density.txt")
    if rest == ["shell", "dumpsys", "input"]:
        emit("dumpsys_input.txt")
    if rest == ["shell", "dumpsys", "activity", "activities"]:
        emit("dumpsys_activity.txt")
    if rest[:4] == ["shell", "pm", "list", "packages"]:
        if os.environ.get("FAKE_APPSCAN_PACKAGE_ABSENT") == "1" or rest[4] == "com.ausente.app":
            print("package:com.otra.app")
            raise SystemExit(0)
        if os.environ.get("FAKE_APPSCAN_PACKAGE_PREFIX") == "1":
            print("package:" + rest[4] + ".debug")
            raise SystemExit(0)
        print("package:" + rest[4])
        raise SystemExit(0)
    if rest[:3] == ["shell", "dumpsys", "package"]:
        emit("dumpsys_package.txt")
    if rest[:3] == ["shell", "uiautomator", "dump"]:
        print("UI hierchary dumped to: " + rest[3])
        raise SystemExit(0)
    if rest[:2] == ["exec-out", "cat"]:
        emit("hierarchy.xml")
    if rest[:2] == ["exec-out", "screencap"]:
        sys.stdout.buffer.write((FIXTURES / "screen.png").read_bytes())
        raise SystemExit(0)
    if rest[:3] == ["shell", "rm", "-f"]:
        raise SystemExit(0)
    if rest[:2] == ["shell", "monkey"]:
        print("Events injected: 1")
        raise SystemExit(0)
    if rest[:3] == ["shell", "input", "tap"]:
        raise SystemExit(0)
    if rest[:3] == ["shell", "input", "text"]:
        raise SystemExit(0)
    if rest[:3] == ["shell", "input", "keyevent"]:
        raise SystemExit(0)
    if rest[:3] == ["shell", "input", "swipe"]:
        raise SystemExit(0)
    sys.stderr.write("fake adb: unsupported " + " ".join(rest) + "\n")
    raise SystemExit(1)


if __name__ == "__main__":
    main()
