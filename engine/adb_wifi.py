"""Operaciones de descubrimiento, vinculacion y conexion ADB sobre Wi-Fi (TCP/IP y TLS/mDNS)."""

from __future__ import annotations

import ipaddress
import re
import time
from typing import Any

from engine import device, deviceinfo

DEFAULT_TCPIP_PORT = 5555
PAIRING_CODE_RE = re.compile(r"^\d{6}$")
HOST_LABEL_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
SAFE_SERIAL_RE = re.compile(r"^[A-Za-z0-9\[][A-Za-z0-9._:\-\]]{0,127}$")
IPV4_CIDR_RE = re.compile(r"\binet\s+(\d{1,3}(?:\.\d{1,3}){3})/\d+\b")
SRC_IP_RE = re.compile(r"\bsrc\s+(\d{1,3}(?:\.\d{1,3}){3})\b")


class AdbWifiError(RuntimeError):
    """Error de validacion o de comunicacion durante una operacion ADB inalambrica."""

    def __init__(self, message: str, field: str = "") -> None:
        super().__init__(message)
        self.field = field


def validate_serial(raw: str, field: str = "serial") -> str:
    value = (raw or "").strip()
    if not value:
        raise AdbWifiError("El identificador (serial) del dispositivo es obligatorio.", field)
    if value.startswith("-") or not SAFE_SERIAL_RE.match(value):
        raise AdbWifiError(f"Identificador ADB no valido: {value!r}", field)
    return value


def _validate_host(host: str, field: str) -> str:
    cleaned = host.strip()
    if not cleaned or cleaned.startswith("-"):
        raise AdbWifiError("La direccion IP o nombre de host no es valida.", field)
    try:
        addr = ipaddress.ip_address(cleaned)
        return f"[{addr}]" if isinstance(addr, ipaddress.IPv6Address) else str(addr)
    except ValueError:
        pass
    labels = cleaned.rstrip(".").split(".")
    if all(HOST_LABEL_RE.match(label) for label in labels):
        return cleaned
    raise AdbWifiError(f"Direccion IP o host no valido: {host!r}", field)


def _validate_port(raw_port: str | int, field: str, minimum: int = 1) -> int:
    try:
        port = int(str(raw_port).strip())
    except ValueError as exc:
        raise AdbWifiError(f"Puerto no numerico: {raw_port!r}", field) from exc
    if port < minimum or port > 65535:
        raise AdbWifiError(f"El puerto debe estar entre {minimum} y 65535.", field)
    return port


def normalize_endpoint(
    raw: str,
    *,
    default_port: int | None = None,
    field: str = "endpoint",
) -> str:
    text = (raw or "").strip()
    if not text:
        raise AdbWifiError("Indique la direccion IP y puerto del dispositivo.", field)

    host_part = text
    port_part: str | None = None

    if text.startswith("["):
        closing = text.find("]")
        if closing == -1:
            raise AdbWifiError("Direccion IPv6 mal formada (falta ']').", field)
        host_part = text[1:closing]
        remainder = text[closing + 1 :]
        if remainder.startswith(":"):
            port_part = remainder[1:]
        elif remainder:
            raise AdbWifiError(f"Formato de endpoint no valido: {text!r}", field)
    elif text.count(":") == 1:
        host_part, port_part = text.rsplit(":", 1)
    elif text.count(":") > 1:
        # IPv6 sin corchetes y sin puerto
        host_part = text

    normalized_host = _validate_host(host_part, field)
    if port_part is not None and port_part != "":
        port = _validate_port(port_part, field)
        return f"{normalized_host}:{port}"
    if default_port is not None:
        port = _validate_port(default_port, field)
        return f"{normalized_host}:{port}"
    raise AdbWifiError(
        "Debe incluir el puerto (ejemplo: 192.0.2.45:37123).",
        field,
    )


def validate_pairing_code(raw: str, field: str = "code") -> str:
    cleaned = re.sub(r"[\s-]+", "", (raw or "").strip())
    if not PAIRING_CODE_RE.match(cleaned):
        raise AdbWifiError(
            "El codigo de vinculacion Wi-Fi debe constar exactamente de 6 digitos numericos.",
            field,
        )
    return cleaned


def parse_mdns_services(text: str) -> list[dict[str, str]]:
    """Analiza la salida de ``adb mdns services``."""
    services: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("List of discovered") or line.startswith("*"):
            continue
        parts = line.split()
        if len(parts) < 3:
            continue
        instance_name, reg_type, endpoint = parts[0], parts[1], parts[2]
        if "_adb-tls-pairing" in reg_type:
            kind = "pairing"
        elif "_adb-tls-connect" in reg_type or "_adb._tcp" in reg_type:
            kind = "connect"
        else:
            kind = "other"
        key = (instance_name, kind, endpoint)
        if key in seen:
            continue
        seen.add(key)
        services.append(
            {
                "name": instance_name,
                "service": reg_type,
                "kind": kind,
                "endpoint": endpoint,
            }
        )
    return services


def parse_wlan_ip(text: str) -> str | None:
    """Extrae una direccion IPv4 LAN privada/enlace desde ``ip addr`` o ``ip route``."""
    for pattern in (IPV4_CIDR_RE, SRC_IP_RE):
        for match in pattern.finditer(text):
            candidate = match.group(1)
            try:
                addr = ipaddress.IPv4Address(candidate)
            except ValueError:
                continue
            if not addr.is_loopback and not addr.is_unspecified:
                return str(addr)
    return None


def discover_adb(
    adb_bin: str,
    declared: list[dict[str, str]] | None = None,
    timeout: float = 6.0,
) -> dict[str, Any]:
    """Consulta ``adb devices -l`` y ``adb mdns services`` fusionando los seriales declarados."""
    declared_list = list(declared or [])
    declared_by_serial = {item["serial"]: item for item in declared_list if item.get("serial")}

    if not adb_bin or not device.is_executable_adb(adb_bin):
        return {
            "adb_available": False,
            "adb_version": None,
            "mdns_available": False,
            "devices": [
                {
                    "serial": item["serial"],
                    "label": item.get("label") or item["serial"],
                    "role": item.get("role") or "primary",
                    "state": "absent",
                    "connected": False,
                    "transport": deviceinfo.serial_transport(item["serial"]),
                    "model": None,
                    "product": None,
                    "declared": True,
                }
                for item in declared_list
            ],
            "mdns": [],
        }

    ver_code, ver_out, _ = device.run_command([adb_bin, "version"], timeout=timeout)
    adb_ver = deviceinfo.parse_adb_version(ver_out) if ver_code == 0 else None

    dev_code, dev_out, _ = device.run_command([adb_bin, "devices", "-l"], timeout=timeout)
    attached = deviceinfo.parse_devices_l(dev_out) if dev_code == 0 else {}

    merged: list[dict[str, Any]] = []
    seen: set[str] = set()

    for serial, entry in attached.items():
        decl = declared_by_serial.get(serial)
        seen.add(serial)
        merged.append(
            {
                "serial": serial,
                "label": (decl.get("label") if decl else None) or entry.get("model") or serial,
                "role": (decl.get("role") if decl else None) or "dynamic",
                "state": entry.get("state") or "unknown",
                "connected": entry.get("state") == "device",
                "transport": entry.get("transport") or deviceinfo.serial_transport(serial),
                "model": entry.get("model"),
                "product": entry.get("product"),
                "declared": decl is not None,
            }
        )

    for item in declared_list:
        serial = item.get("serial", "")
        if not serial or serial in seen:
            continue
        seen.add(serial)
        merged.append(
            {
                "serial": serial,
                "label": item.get("label") or serial,
                "role": item.get("role") or "primary",
                "state": "disconnected",
                "connected": False,
                "transport": deviceinfo.serial_transport(serial),
                "model": None,
                "product": None,
                "declared": True,
            }
        )

    mdns_available = False
    mdns_services: list[dict[str, str]] = []
    check_code, check_out, _ = device.run_command([adb_bin, "mdns", "check"], timeout=3.0)
    if check_code == 0 and "mdns daemon" in check_out.lower():
        mdns_available = True
        svc_code, svc_out, _ = device.run_command([adb_bin, "mdns", "services"], timeout=3.0)
        if svc_code == 0:
            mdns_services = parse_mdns_services(svc_out)

    return {
        "adb_available": True,
        "adb_version": adb_ver,
        "mdns_available": mdns_available,
        "devices": merged,
        "mdns": mdns_services,
    }


def pair_wifi(
    adb_bin: str,
    endpoint: str,
    code: str,
    timeout: float = 20.0,
) -> dict[str, Any]:
    if not adb_bin or not device.is_executable_adb(adb_bin):
        raise AdbWifiError("El binario 'adb' no esta disponible en este sistema.")
    target = normalize_endpoint(endpoint, default_port=None, field="endpoint")
    pairing_code = validate_pairing_code(code, field="code")
    rc, output, _ = device.run_command([adb_bin, "pair", target, pairing_code], timeout=timeout)
    cleaned = output.strip()
    lowered = cleaned.lower()
    if rc != 0 or "successfully paired" not in lowered:
        detail = cleaned or f"codigo {rc}"
        raise AdbWifiError(f"No se pudo vincular con {target}: {detail}", "endpoint")
    return {
        "paired": True,
        "endpoint": target,
        "message": cleaned,
    }


def connect_wifi(
    adb_bin: str,
    endpoint: str,
    timeout: float = 15.0,
) -> dict[str, Any]:
    if not adb_bin or not device.is_executable_adb(adb_bin):
        raise AdbWifiError("El binario 'adb' no esta disponible en este sistema.")
    target = normalize_endpoint(endpoint, default_port=DEFAULT_TCPIP_PORT, field="endpoint")
    rc, output, _ = device.run_command([adb_bin, "connect", target], timeout=timeout)
    cleaned = output.strip()
    lowered = cleaned.lower()
    ok = (
        rc == 0
        and ("connected to" in lowered or "already connected to" in lowered)
        and "failed to connect" not in lowered
        and "cannot connect" not in lowered
        and "unable to connect" not in lowered
    )
    if not ok:
        detail = cleaned or f"codigo {rc}"
        raise AdbWifiError(f"No se pudo conectar a {target}: {detail}", "endpoint")
    return {
        "connected": True,
        "already_connected": "already connected" in lowered,
        "endpoint": target,
        "serial": target,
        "message": cleaned,
    }


def disconnect_wifi(
    adb_bin: str,
    endpoint: str,
    timeout: float = 10.0,
) -> dict[str, Any]:
    if not adb_bin or not device.is_executable_adb(adb_bin):
        raise AdbWifiError("El binario 'adb' no esta disponible en este sistema.")
    target = validate_serial(endpoint, field="endpoint")
    rc, output, _ = device.run_command([adb_bin, "disconnect", target], timeout=timeout)
    cleaned = output.strip()
    if rc != 0:
        raise AdbWifiError(f"No se pudo desconectar {target}: {cleaned or f'codigo {rc}'}", "endpoint")
    return {
        "disconnected": True,
        "endpoint": target,
        "message": cleaned,
    }


def enable_tcpip_from_usb(
    adb_bin: str,
    usb_serial: str,
    port: int = DEFAULT_TCPIP_PORT,
    auto_connect: bool = True,
    timeout: float = 15.0,
) -> dict[str, Any]:
    if not adb_bin or not device.is_executable_adb(adb_bin):
        raise AdbWifiError("El binario 'adb' no esta disponible en este sistema.")
    serial = validate_serial(usb_serial, field="serial")
    validated_port = _validate_port(port, field="port", minimum=1024)

    state_rc, state_out, _ = device.run_command([adb_bin, "-s", serial, "get-state"], timeout=timeout)
    if state_rc != 0 or state_out.strip() != "device":
        raise AdbWifiError(
            f"El dispositivo USB {serial} no esta listo (estado: {state_out.strip() or 'desconectado'}).",
            "serial",
        )

    wlan_ip: str | None = None
    for iface_cmd in (
        ["shell", "ip", "-f", "inet", "addr", "show", "wlan0"],
        ["shell", "ip", "-f", "inet", "addr", "show", "swlan0"],
        ["shell", "ip", "route"],
    ):
        ip_rc, ip_out, _ = device.run_command([adb_bin, "-s", serial, *iface_cmd], timeout=5.0)
        if ip_rc == 0 and ip_out:
            wlan_ip = parse_wlan_ip(ip_out)
            if wlan_ip:
                break

    tcp_rc, tcp_out, _ = device.run_command(
        [adb_bin, "-s", serial, "tcpip", str(validated_port)],
        timeout=timeout,
    )
    if tcp_rc != 0 or "error:" in tcp_out.lower():
        raise AdbWifiError(
            f"Fallo al habilitar TCP/IP en {serial}: {tcp_out.strip() or f'codigo {tcp_rc}'}",
            "serial",
        )

    endpoint = f"{wlan_ip}:{validated_port}" if wlan_ip else None
    connected = False
    connect_message = ""
    if endpoint and auto_connect:
        time.sleep(0.8)
        try:
            conn = connect_wifi(adb_bin, endpoint, timeout=timeout)
            connected = bool(conn["connected"])
            connect_message = conn["message"]
        except AdbWifiError as exc:
            connect_message = str(exc)

    return {
        "tcpip_enabled": True,
        "usb_serial": serial,
        "port": validated_port,
        "wlan_ip": wlan_ip,
        "endpoint": endpoint,
        "connected": connected,
        "message": connect_message or tcp_out.strip(),
    }


__all__ = [
    "AdbWifiError",
    "DEFAULT_TCPIP_PORT",
    "connect_wifi",
    "device",
    "discover_adb",
    "disconnect_wifi",
    "enable_tcpip_from_usb",
    "normalize_endpoint",
    "pair_wifi",
    "parse_mdns_services",
    "parse_wlan_ip",
    "validate_pairing_code",
    "validate_serial",
]
