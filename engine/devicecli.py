"""Verbo ``device``: informacion del dispositivo, gestion ADB Wi-Fi y snapshot local."""

from __future__ import annotations

import argparse
import json
import sys

from engine import adb_wifi, appscan, device, devicenav, deviceinfo
from engine import project as project_module


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="qa-engine device",
        description="Informacion del dispositivo, conexion ADB Wi-Fi y snapshot del proyecto.",
    )
    parser.add_argument("--serial", default=None, help="Serial del dispositivo a consultar")
    actions = parser.add_subparsers(dest="action", required=True)

    info = actions.add_parser("info", help="Lee la informacion del dispositivo")
    info.add_argument("--serial", default=argparse.SUPPRESS, help="Serial del dispositivo")
    info.add_argument("--json", dest="as_json", action="store_true", help="Salida JSON")
    info.add_argument(
        "--save", action="store_true", help="Escribe qa/projects/<id>/device-info.json"
    )
    info.add_argument(
        "--cached", action="store_true", help="Solo lee el snapshot guardado; no consulta adb"
    )

    ls_cmd = actions.add_parser("list", help="Lista dispositivos ADB conectados y mDNS Wi-Fi")
    ls_cmd.add_argument("--json", dest="as_json", action="store_true", help="Salida JSON")

    pair_cmd = actions.add_parser(
        "pair", help="Vincula un dispositivo Android 11+ mediante Depuracion inalambrica"
    )
    pair_cmd.add_argument("endpoint", help="IP y puerto de vinculacion (ej. 192.0.2.45:37123)")
    pair_cmd.add_argument("code", help="Codigo de vinculacion de 6 digitos")

    conn_cmd = actions.add_parser("connect", help="Conecta un dispositivo Android por Wi-Fi")
    conn_cmd.add_argument("endpoint", help="IP[:puerto] de conexion (ej. 192.0.2.45:41892)")

    disc_cmd = actions.add_parser("disconnect", help="Desconecta un endpoint ADB Wi-Fi")
    disc_cmd.add_argument("endpoint", help="IP:puerto o serial mDNS a desconectar")

    tcpip_cmd = actions.add_parser(
        "tcpip", help="Conmuta un dispositivo USB conectado a modo ADB TCP/IP y conecta por Wi-Fi"
    )
    tcpip_cmd.add_argument("--serial", default=argparse.SUPPRESS, help="Serial USB de origen")
    tcpip_cmd.add_argument("--port", type=int, default=adb_wifi.DEFAULT_TCPIP_PORT, help="Puerto TCP")

    scan_cmd = actions.add_parser(
        "scan", help="Escanea la pantalla actual de una app instalada (solo lectura)"
    )
    scan_cmd.add_argument("--serial", default=argparse.SUPPRESS, help="Serial del dispositivo")
    scan_cmd.add_argument(
        "--package", default=None, help="Paquete Android; por defecto el de project.json"
    )
    scan_cmd.add_argument("--label", default="", help="Etiqueta para el directorio del escaneo")
    scan_cmd.add_argument(
        "--out", default="", help="Directorio de salida; relativo a outputRoot"
    )
    scan_cmd.add_argument(
        "--launch", action="store_true", help="Abre la app antes de capturar la pantalla"
    )
    scan_cmd.add_argument("--json", dest="as_json", action="store_true", help="Salida JSON")

    tap_cmd = actions.add_parser("tap", help="Toca un elemento de la pantalla actual")
    tap_cmd.add_argument("--serial", default=argparse.SUPPRESS, help="Serial del dispositivo")
    tap_cmd.add_argument("--id", default="", help="resource-id o testId del elemento")
    tap_cmd.add_argument("--text", default="", help="Texto o content-desc exacto")
    tap_cmd.add_argument("--at", default="", help="Coordenadas x,y si no hay selector")
    tap_cmd.add_argument("--index", type=int, default=-1, help="Indice 0-based si hay varias coincidencias")
    tap_cmd.add_argument("--record", default="", help="Sesion record.json donde anotar la accion")
    tap_cmd.add_argument("--json", dest="as_json", action="store_true", help="Salida JSON")

    input_cmd = actions.add_parser("input", help="Escribe texto en un campo de la pantalla actual")
    input_cmd.add_argument("--serial", default=argparse.SUPPRESS, help="Serial del dispositivo")
    input_cmd.add_argument("--id", default="", help="resource-id o testId del campo")
    input_cmd.add_argument("--index", type=int, default=-1, help="Indice 0-based si hay varias coincidencias")
    input_cmd.add_argument("--value", required=True, help="Texto a escribir")
    input_cmd.add_argument("--record", default="", help="Sesion record.json donde anotar la accion")
    input_cmd.add_argument("--json", dest="as_json", action="store_true", help="Salida JSON")

    back_cmd = actions.add_parser("back", help="Pulsa el boton Atras del dispositivo")
    back_cmd.add_argument("--serial", default=argparse.SUPPRESS, help="Serial del dispositivo")
    back_cmd.add_argument("--record", default="", help="Sesion record.json donde anotar la accion")
    back_cmd.add_argument("--json", dest="as_json", action="store_true", help="Salida JSON")

    swipe_cmd = actions.add_parser("swipe", help="Desliza entre dos coordenadas")
    swipe_cmd.add_argument("--serial", default=argparse.SUPPRESS, help="Serial del dispositivo")
    swipe_cmd.add_argument("--from", dest="start", required=True, help="Origen x,y")
    swipe_cmd.add_argument("--to", dest="end", required=True, help="Destino x,y")
    swipe_cmd.add_argument("--duration", type=int, default=300, help="Duracion en milisegundos")
    swipe_cmd.add_argument("--record", default="", help="Sesion record.json donde anotar la accion")
    swipe_cmd.add_argument("--json", dest="as_json", action="store_true", help="Salida JSON")

    record_cmd = actions.add_parser("record", help="Graba acciones y emite un modelo de caso")
    record_actions = record_cmd.add_subparsers(dest="record_action", required=True)
    record_start = record_actions.add_parser("start", help="Inicia una sesion de grabacion")
    record_start.add_argument("--serial", default=argparse.SUPPRESS, help="Serial del dispositivo")
    record_start.add_argument("--package", default=None, help="Paquete Android; por defecto el del proyecto")
    record_start.add_argument("--label", default="", help="Etiqueta para el directorio de la sesion")
    record_start.add_argument("--id", default="", help="ID del caso a generar")
    record_start.add_argument("--module", default="", help="Modulo del caso a generar")
    record_start.add_argument("--title", default="", help="Titulo del caso")
    record_start.add_argument(
        "--priority", choices=devicenav.PRIORITIES, default="media", help="Prioridad del caso"
    )
    record_start.add_argument("--out", default="", help="Directorio de la sesion; relativo a outputRoot")
    record_start.add_argument("--json", dest="as_json", action="store_true", help="Salida JSON")
    record_stop = record_actions.add_parser("stop", help="Cierra la sesion y escribe el modelo")
    record_stop.add_argument("--session", required=True, help="Ruta del record.json")
    record_stop.add_argument("--id", default="", help="ID del caso (si no se declaro al iniciar)")
    record_stop.add_argument("--module", default="", help="Modulo del caso (si no se declaro al iniciar)")
    record_stop.add_argument("--title", default="", help="Titulo del caso")
    record_stop.add_argument(
        "--priority",
        choices=devicenav.PRIORITIES + ("",),
        default="",
        help="Prioridad del caso",
    )
    record_stop.add_argument("--force", action="store_true", help="Reemplaza un modelo existente")
    record_stop.add_argument("--json", dest="as_json", action="store_true", help="Salida JSON")
    return parser


def _print(payload: dict, as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return
    print(deviceinfo.describe(payload))


def _cached(project: project_module.Project, as_json: bool) -> int:
    payload = deviceinfo.load_snapshot(project)
    if payload is None:
        print(
            f"ERROR: no existe un snapshot en {project.display(deviceinfo.snapshot_path(project))}",
            file=sys.stderr,
        )
        return 1
    _print(payload, as_json)
    return 0


def main(project: project_module.Project, argv: list[str]) -> int:
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as error:
        return int(error.code or 0)

    if args.action == "scan":
        return appscan.main(project, args)
    if args.action in ("tap", "input", "back", "swipe", "record"):
        return devicenav.main(project, args)

    adb_bin = device.adb_binary(project)

    try:
        if args.action == "list":
            declared = [
                {"serial": d.serial, "label": d.label, "role": d.role}
                for d in project.devices
            ]
            res = adb_wifi.discover_adb(adb_bin, declared=declared)
            if args.as_json:
                print(json.dumps(res, ensure_ascii=False, indent=2))
            else:
                for item in res["devices"]:
                    print(
                        f"{item['serial']}\t{item['state']}\t{item['transport']}\t{item['label']}"
                    )
                for svc in res["mdns"]:
                    print(f"mdns:{svc['kind']}\t{svc['endpoint']}\t{svc['name']}")
            return 0
        if args.action == "pair":
            res = adb_wifi.pair_wifi(adb_bin, args.endpoint, args.code)
            print(res["message"])
            return 0
        if args.action == "connect":
            res = adb_wifi.connect_wifi(adb_bin, args.endpoint)
            print(res["message"])
            return 0
        if args.action == "disconnect":
            res = adb_wifi.disconnect_wifi(adb_bin, args.endpoint)
            print(res["message"] or f"disconnected {res['endpoint']}")
            return 0
        if args.action == "tcpip":
            usb_serial = args.serial or project.default_serial
            res = adb_wifi.enable_tcpip_from_usb(adb_bin, usb_serial, port=args.port)
            print(json.dumps(res, ensure_ascii=False))
            return 0
    except adb_wifi.AdbWifiError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1

    if args.action != "info":
        print("ERROR: verbo 'device' desconocido", file=sys.stderr)
        return 2
    if args.cached and args.save:
        print("ERROR: --cached no se combina con --save", file=sys.stderr)
        return 2
    if args.cached:
        return _cached(project, args.as_json)
    payload = deviceinfo.collect(project, args.serial)
    connected = deviceinfo.has_device(payload)
    if not connected:
        cached = deviceinfo.load_snapshot(project)
        if cached is not None:
            print("AVISO: dispositivo desconectado; se muestra el snapshot guardado.", file=sys.stderr)
            _print(cached, args.as_json)
            return 0
        _print(payload, args.as_json)
        print("ERROR: no hay dispositivo conectado y no existe snapshot.", file=sys.stderr)
        return 1
    if args.save:
        path = deviceinfo.save_snapshot(project, payload)
        print(f"snapshot={project.display(path)}", file=sys.stderr)
    _print(payload, args.as_json)
    return 0


__all__ = ["build_parser", "main"]
