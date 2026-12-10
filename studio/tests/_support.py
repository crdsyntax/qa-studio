"""Utilidades de prueba: fixture copiado a un directorio temporal y servidor efimero."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

TESTS_DIR = Path(__file__).resolve().parent
STUDIO_DIR = TESTS_DIR.parent
QA_ROOT = STUDIO_DIR.parent
if str(QA_ROOT) not in sys.path:
    sys.path.insert(0, str(QA_ROOT))

from studio.config import StudioConfig
from studio.server import create_server

FIXTURE_SOURCE = QA_ROOT / "projects" / "_fixture"

FAKE_ADB = '''#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
usb_serial = "FIXTURE-ANDROID-01"
mode = os.environ.get("FAKE_ADB_MODE", "connected")
state_file = Path(os.environ.get("FAKE_ADB_STATE", "")) if os.environ.get("FAKE_ADB_STATE") else None

def load_wifi():
    if state_file and state_file.is_file():
        try:
            return list(json.loads(state_file.read_text(encoding="utf-8")))
        except Exception:
            return []
    return []

def save_wifi(items):
    if state_file:
        state_file.write_text(json.dumps(items), encoding="utf-8")

wifi_list = load_wifi()
online_serials = set(wifi_list)
if mode == "connected":
    online_serials.add(usb_serial)

if args in (["devices"], ["devices", "-l"]):
    print("List of devices attached")
    if mode != "absent":
        st = "device" if mode == "connected" else mode
        print(usb_serial + "\\t" + st + " usb:1-1 product:Fixture_Phone model:Fixture_Phone device:fixture transport_id:2")
    for idx, ep in enumerate(wifi_list, start=10):
        print(ep + "\\tdevice product:Fixture_Phone model:Fixture_Phone device:fixture transport_id:" + str(idx))
    raise SystemExit(0)
if args == ["version"]:
    print("Android Debug Bridge version 1.0.41")
    raise SystemExit(0)
if args == ["mdns", "check"]:
    print("mdns daemon version [adb discovery 0.0.0]")
    raise SystemExit(0)
if args == ["mdns", "services"]:
    print("List of discovered mdns services")
    if os.environ.get("FAKE_ADB_MDNS", "1") == "1":
        print("adb-FIXTURE\\t_adb-tls-pairing._tcp.\\t192.0.2.45:37123")
        print("adb-FIXTURE\\t_adb-tls-connect._tcp.\\t192.0.2.45:41892")
    raise SystemExit(0)
if len(args) == 3 and args[0] == "pair":
    ep, code = args[1], args[2]
    if code == "000000":
        print("Failed: Wrong password or connection was dropped.")
        raise SystemExit(0)
    print("Successfully paired to " + ep + " [guid=adb-FIXTURE]")
    raise SystemExit(0)
if len(args) == 2 and args[0] == "connect":
    ep = args[1]
    if ep.startswith("198.51.100."):
        print("failed to connect to " + ep)
        raise SystemExit(0)
    if ep not in wifi_list:
        wifi_list.append(ep)
        save_wifi(wifi_list)
    print("connected to " + ep)
    raise SystemExit(0)
if len(args) == 2 and args[0] == "disconnect":
    ep = args[1]
    wifi_list = [item for item in wifi_list if item != ep]
    save_wifi(wifi_list)
    print("disconnected " + ep)
    raise SystemExit(0)

if len(args) < 2 or args[0] != "-s":
    raise SystemExit(1)
target_serial = args[1]
rest = args[2:]
if rest == ["get-state"]:
    if target_serial in online_serials:
        print("device")
        raise SystemExit(0)
    if target_serial == usb_serial and mode != "absent":
        print(mode)
        raise SystemExit(0)
    print("error: device not found", file=sys.stderr)
    raise SystemExit(1)
if target_serial not in online_serials:
    print("error: device offline or absent", file=sys.stderr)
    raise SystemExit(1)
if rest == ["shell", "ip", "-f", "inet", "addr", "show", "wlan0"]:
    print("3: wlan0: <BROADCAST,MULTICAST,UP> mtu 1500")
    print("    inet 192.0.2.45/24 brd 192.0.2.255 scope global wlan0")
    raise SystemExit(0)
if len(rest) == 2 and rest[0] == "tcpip":
    print("restarting in TCP mode port: " + rest[1])
    raise SystemExit(0)
if rest == ["shell", "getprop", "ro.product.model"]:
    print("Fixture Phone")
elif rest == ["shell", "getprop", "ro.build.version.release"]:
    print("14")
elif rest == ["shell", "getprop"]:
    print("[ro.product.manufacturer]: [Fixture]")
    print("[ro.product.model]: [Fixture Phone]")
    print("[ro.product.brand]: [Fixture]")
    print("[ro.product.device]: [fixture]")
    print("[ro.build.version.release]: [14]")
    print("[ro.build.version.sdk]: [34]")
    print("[ro.build.id]: [FIXTURE.240101.001]")
    print("[ro.product.cpu.abi]: [arm64-v8a]")
    print("[ro.product.locale.language]: [es]")
    print("[ro.product.locale.region]: [MX]")
    print("[persist.sys.locale]: [es-MX]")
    print("[persist.sys.timezone]: [America/Mexico_City]")
elif rest == ["shell", "cat", "/proc/cpuinfo"]:
    for index in range(8):
        print("processor\\t: " + str(index))
elif rest == ["shell", "wm", "size"]:
    print("Physical size: 1080x2400")
elif rest == ["shell", "wm", "density"]:
    print("Physical density: 440")
elif rest == ["shell", "dumpsys", "input"]:
    print("SurfaceOrientation: 0")
elif rest == ["shell", "dumpsys", "window"]:
    print("mCurrentRotation=ROTATION_0")
elif rest == ["shell", "dumpsys", "display"]:
    print("mRefreshRate=60.0")
elif rest == ["shell", "dumpsys", "battery"]:
    print("Current Battery Service state:")
    print("  AC powered: false")
    print("  USB powered: true")
    print("  Wireless powered: false")
    print("  status: 2")
    print("  level: 78")
    print("  voltage: 4210")
    print("  temperature: 312")
elif rest == ["shell", "dumpsys", "package", "com.example.fixture"]:
    print("Packages:")
    print("  Package [com.example.fixture] (abc123):")
    print("    versionCode=1 minSdk=24 targetSdk=34")
    print("    versionName=1.0.0-fixture")
    print("    flags=[ DEBUGGABLE HAS_CODE ]")
    print("    firstInstallTime=2026-10-02 09:14:51")
    print("    lastUpdateTime=2026-11-16 18:02:07")
elif rest == ["shell", "dumpsys", "power"]:
    print("mWakefulness=Awake")
elif rest == ["shell", "dumpsys", "activity", "activities"]:
    print("mResumedActivity: ActivityRecord{abc u0 com.example.fixture/.MainActivity t1}")
elif rest == ["shell", "df", "-k", "/data"]:
    print("Filesystem       1K-blocks      Used Available Use% Mounted on")
    print("/dev/block/dm-6  115343360  48234112  67109248  42% /data")
elif rest == ["shell", "cat", "/proc/meminfo"]:
    print("MemTotal:        7722540 kB")
    print("MemAvailable:    3183216 kB")
elif rest[:3] == ["shell", "settings", "get"]:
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
elif rest[:4] == ["shell", "pm", "list", "packages"]:
    print("package:com.example.fixture")
raise SystemExit(0)
'''

FAKE_MAESTRO = '''#!/usr/bin/env python3
import os
import sys
import time
from pathlib import Path

args = sys.argv[1:]
if "--version" in args:
    print("2.0.0-fake")
    raise SystemExit(0)
delay = float(os.environ.get("FAKE_MAESTRO_DELAY", "0") or 0)
if delay:
    time.sleep(delay)
target = Path(args[-1])
output = Path(args[args.index("--output") + 1])
files = sorted(target.glob("*.yaml")) if target.is_dir() else [target]
fail = os.environ.get("FAKE_MAESTRO_FAIL") == "1"
items = []
for item in files:
    body = '<failure message="fallo simulado"></failure>' if fail else ""
    items.append(
        '<testcase id="%s" name="%s caso" classname="flow" time="2.5">%s</testcase>'
        % (item.stem, item.stem, body)
    )
output.parent.mkdir(parents=True, exist_ok=True)
output.write_text(
    "<?xml version='1.0' encoding='UTF-8'?><testsuite tests='%d'>%s</testsuite>"
    % (len(items), "".join(items)),
    encoding="utf-8",
)
print("fake maestro", len(items))
raise SystemExit(1 if fail else 0)
'''


class StudioHarness:
    def __init__(
        self,
        maestro_delay: str = "0.35",
        adb_mode: str = "connected",
        source: Path | None = None,
        project_name: str = "_fixture",
        mutate=None,
    ) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="qa-studio-test-")
        self.root = Path(self.temp.name)
        self.projects_root = self.root / "projects"
        self.projects_root.mkdir()
        shutil.copytree(
            source or FIXTURE_SOURCE,
            self.projects_root / project_name,
            ignore=shutil.ignore_patterns("registry.db", "__pycache__"),
        )
        if mutate is not None:
            mutate(self.root, self.projects_root)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self._write_tool("adb", FAKE_ADB)
        self._write_tool("maestro", FAKE_MAESTRO)
        self.server = None
        self.thread = None
        self._patch = None
        self._env = {
            "PATH": f"{self.bin}{os.pathsep}{os.environ.get('PATH', '')}",
            "ADB_BIN": str(self.bin / "adb"),
            "MAESTRO_BIN": str(self.bin / "maestro"),
            "FAKE_MAESTRO_DELAY": maestro_delay,
            "FAKE_ADB_MODE": adb_mode,
            "FAKE_ADB_STATE": str(self.root / "adb_wifi_state.json"),
        }

    def _write_tool(self, name: str, body: str) -> Path:
        path = self.bin / name
        path.write_text(body, encoding="utf-8")
        path.chmod(0o755)
        return path

    def start(self) -> "StudioHarness":
        self._patch = mock.patch.dict(os.environ, self._env)
        self._patch.start()
        config = StudioConfig(projects_root=self.projects_root, port=0)
        self.server = create_server(config)
        self.server.quiet = True
        self.thread = threading.Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": 0.05},
            daemon=True,
        )
        self.thread.start()
        return self

    def stop(self) -> None:
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
            self.server.job_manager.close()
            self.server = None
        if self._patch is not None:
            self._patch.stop()
            self._patch = None
        self.temp.cleanup()

    @property
    def base_url(self) -> str:
        host, port = self.server.server_address[:2]
        return f"http://{host}:{port}"

    def request(self, method: str, path: str, body=None):
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            self.base_url + path, data=data, method=method, headers=headers
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                payload = response.read()
                status = response.status
                response_headers = dict(response.headers)
        except urllib.error.HTTPError as error:
            payload = error.read()
            status = error.code
            response_headers = dict(error.headers)
            error.close()
        parsed = None
        if payload:
            try:
                parsed = json.loads(payload)
            except (UnicodeDecodeError, json.JSONDecodeError):
                parsed = payload
        return status, response_headers, parsed

    def get(self, path: str):
        return self.request("GET", path)

    def post(self, path: str, body=None):
        return self.request("POST", path, body if body is not None else {})

    def wait_job(self, job_id: str, timeout: float = 30.0) -> dict:
        deadline = time.monotonic() + timeout
        snapshot = None
        while time.monotonic() < deadline:
            status, _headers, snapshot = self.get(f"/api/jobs/{job_id}")
            assert status == 200, snapshot
            if snapshot["state"] in ("done", "failed"):
                return snapshot
            time.sleep(0.1)
        raise AssertionError(f"el trabajo {job_id} no termino: {snapshot}")

    def output_root(self) -> Path:
        return self.root / "reviews" / "_fixture"


__all__ = ["FIXTURE_SOURCE", "QA_ROOT", "STUDIO_DIR", "StudioHarness", "TESTS_DIR"]
