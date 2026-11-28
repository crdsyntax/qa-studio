#!/usr/bin/env python3
"""Aplicacion nativa de escritorio para QA Studio sobre GTK 3 y WebKit2GTK 4.1."""

from __future__ import annotations

import argparse
import json
import signal
import sys
import threading
import urllib.request
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine import cli as engine_cli
from studio import __version__, catalog, updater
from studio import server as studio_server
from studio.config import QA_ROOT, StudioConfig, xdg_data_dir

APP_ID = "qa-studio"
APP_TITLE = "QA Studio"


def _candidate_icon_paths() -> tuple[Path, ...]:
    return (
        QA_ROOT / "packaging" / "qa-studio.svg",
        Path("/usr/share/icons/hicolor/scalable/apps/qa-studio.svg"),
    )


def ensure_user_workspace(config: StudioConfig) -> None:
    """Inicializa el directorio escribible de proyectos y vincula suites locales previas."""
    root = config.projects_root
    root.mkdir(parents=True, exist_ok=True)
    if root.parent == xdg_data_dir():
        (root.parent / "reviews").mkdir(parents=True, exist_ok=True)
        existing = catalog.load_projects(root, config.extra_projects)
        if not existing:
            repo_projects = Path.home() / "Documents" / "GitHub" / "qa-studio" / "projects"
            if repo_projects.is_dir() and repo_projects.resolve() != root.resolve():
                for item in sorted(repo_projects.iterdir()):
                    if (
                        item.is_dir()
                        and not item.name.startswith("_")
                        and (item / "project.json").is_file()
                    ):
                        try:
                            catalog.register_external_project(root, item)
                        except catalog.CatalogError:
                            continue


def _import_gui():
    import gi

    gi.require_version("Gtk", "3.0")
    try:
        gi.require_version("WebKit2", "4.1")
    except ValueError:
        gi.require_version("WebKit2", "4.0")
    from gi.repository import GLib, Gtk, WebKit2

    return GLib, Gtk, WebKit2


def _register_unix_signals(GLib, handler) -> None:
    try:
        import gi

        gi.require_version("GLibUnix", "2.0")
        from gi.repository import GLibUnix

        GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, handler)
        GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, handler)
        return
    except Exception:  # noqa: BLE001
        pass
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, handler)
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, handler)


def _apply_window_icon(window) -> None:
    for icon_path in _candidate_icon_paths():
        if icon_path.is_file():
            try:
                window.set_icon_from_file(str(icon_path))
                return
            except Exception:  # noqa: BLE001
                continue


def _build_webkit_settings(WebKit2):
    settings = WebKit2.Settings()
    settings.set_enable_developer_extras(True)
    if hasattr(settings, "set_user_agent_with_application_details"):
        settings.set_user_agent_with_application_details("QAStudio", __version__)
    return settings


def _build_main_window(Gtk, WebKit2, base_url: str, shutdown_callback):
    settings = _build_webkit_settings(WebKit2)
    window = Gtk.Window(title=APP_TITLE)
    window.set_default_size(1360, 860)
    window.set_position(Gtk.WindowPosition.CENTER)
    _apply_window_icon(window)

    webview = WebKit2.WebView.new_with_settings(settings)

    def on_title_changed(view, _param) -> None:
        title = view.get_title()
        window.set_title(title if title else APP_TITLE)

    def on_create_auxiliary(view, navigation_action):
        request = navigation_action.get_request()
        uri = request.get_uri() if request else ""
        aux_window = Gtk.Window(title=f"{APP_TITLE} — Evidencia")
        aux_window.set_default_size(1040, 740)
        aux_window.set_transient_for(window)
        _apply_window_icon(aux_window)
        aux_view = WebKit2.WebView.new_with_related_view(view)
        aux_window.add(aux_view)
        aux_view.connect("ready-to-show", lambda _v: aux_window.show_all())
        if uri:
            aux_view.load_uri(uri)
            aux_window.show_all()
        return aux_view

    def on_web_process_terminated(view, _reason) -> None:
        current_uri = view.get_uri() or base_url
        view.load_uri(current_uri)

    webview.connect("notify::title", on_title_changed)
    webview.connect("create", on_create_auxiliary)
    webview.connect("web-process-terminated", on_web_process_terminated)
    window.connect("destroy", shutdown_callback)
    window.add(webview)
    return window, webview


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="qa-studio",
        description=(
            "Aplicacion de escritorio QA Studio. "
            "Subcomandos opcionales: 'server' (solo HTTP) o 'engine' (CLI del motor)."
        ),
    )
    parser.add_argument("--version", action="store_true", help="Muestra la version y termina")
    parser.add_argument(
        "--port",
        type=int,
        default=0,
        help="Puerto loopback interno (0 = efimero automatico)",
    )
    parser.add_argument(
        "--projects-root",
        default="",
        help="Directorio del contenido de proyectos",
    )
    parser.add_argument(
        "--extra-project",
        action="append",
        default=[],
        dest="extra_projects",
        help="Ruta adicional a un project.json externo (repetible)",
    )
    parser.add_argument(
        "--self-check",
        action="store_true",
        help="Verifica el servidor efimero, configuracion WebKit2 y bibliotecas GTK",
    )
    parser.add_argument(
        "--smoke-ui",
        action="store_true",
        help="Abre la ventana real, espera carga completa de la SPA y cierra automaticamente",
    )
    return parser


def _run_self_check(config: StudioConfig) -> int:
    ensure_user_workspace(config)
    _GLib, Gtk, WebKit2 = _import_gui()
    settings = _build_webkit_settings(WebKit2)
    if Gtk.init_check([])[0]:
        win, _view = _build_main_window(Gtk, WebKit2, "http://127.0.0.1/", lambda *_a: False)
        win.destroy()
    httpd = studio_server.create_server(config, host="127.0.0.1", port=config.port)
    httpd.quiet = True  # type: ignore[attr-defined]
    thread = threading.Thread(
        target=httpd.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True
    )
    thread.start()
    try:
        host, port = httpd.server_address[:2]
        url = f"http://{host}:{port}/api/health"
        with urllib.request.urlopen(url, timeout=5.0) as response:
            payload = json.loads(response.read().decode("utf-8"))
        if not payload.get("ok"):
            print("ERROR: /api/health devolvio estado no valido.", file=sys.stderr)
            return 1
        ua = settings.get_user_agent() if hasattr(settings, "get_user_agent") else ""
        print(
            f"self-check ok version={payload.get('version')} "
            f"bind={host}:{port} ua_ok={'QAStudio' in ua} projects_root={config.projects_root}"
        )
        return 0
    finally:
        httpd.shutdown()
        httpd.job_manager.close()  # type: ignore[attr-defined]
        httpd.server_close()


def launch_desktop(config: StudioConfig, smoke_ui: bool = False) -> int:
    ensure_user_workspace(config)
    try:
        GLib, Gtk, WebKit2 = _import_gui()
    except Exception as error:  # noqa: BLE001
        print(
            f"ERROR: dependencias graficas GTK3/WebKit2 no disponibles: {error}",
            file=sys.stderr,
        )
        return 2

    if not Gtk.init_check([])[0]:
        print(
            "ERROR: no hay sesion grafica activa (DISPLAY / WAYLAND_DISPLAY). "
            "Use 'qa-studio server' para modo solo HTTP.",
            file=sys.stderr,
        )
        return 2

    GLib.set_prgname(APP_ID)
    GLib.set_application_name(APP_TITLE)

    try:
        httpd = studio_server.create_server(config, host="127.0.0.1", port=config.port)
    except (OSError, ValueError) as error:
        print(f"ERROR: no se pudo iniciar el servidor local: {error}", file=sys.stderr)
        return 2
    httpd.quiet = True  # type: ignore[attr-defined]

    server_thread = threading.Thread(
        target=httpd.serve_forever,
        kwargs={"poll_interval": 0.2},
        name="qa-studio-http",
        daemon=True,
    )
    server_thread.start()

    host, port = httpd.server_address[:2]
    base_url = f"http://{host}:{port}/"

    stopped = False
    smoke_rc = 0

    def shutdown_all(*_args) -> bool:
        nonlocal stopped
        if not stopped:
            stopped = True
            threading.Thread(
                target=lambda: (
                    httpd.shutdown(),
                    httpd.job_manager.close(),  # type: ignore[attr-defined]
                    httpd.server_close(),
                ),
                daemon=True,
            ).start()
            if Gtk.main_level() > 0:
                Gtk.main_quit()
        return False

    window, webview = _build_main_window(Gtk, WebKit2, base_url, shutdown_all)

    if smoke_ui:
        def on_smoke_title(view, _param) -> None:
            title = view.get_title() or ""
            if title.startswith("QA Studio ·"):
                print(f"smoke-ui ok title={title!r} url={base_url}")
                GLib.timeout_add(150, shutdown_all)

        def on_smoke_timeout() -> bool:
            nonlocal smoke_rc
            print("ERROR: timeout esperando inicializacion de la SPA en WebKit2.", file=sys.stderr)
            smoke_rc = 1
            shutdown_all()
            return False

        webview.connect("notify::title", on_smoke_title)
        GLib.timeout_add(8000, on_smoke_timeout)

    _register_unix_signals(GLib, shutdown_all)

    window.show_all()
    webview.load_uri(base_url)

    Gtk.main()
    return smoke_rc


def _run_update_cli(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="qa-studio update",
        description="Consulta, descarga verificada e instalacion de actualizaciones desde Cloudflare.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Consulta si existe una version mas reciente")
    mode.add_argument("--download", action="store_true", help="Descarga y verifica SHA-256 del paquete .deb")
    mode.add_argument("--apply", action="store_true", help="Descarga, verifica e instala la actualizacion")
    parser.add_argument("--force", action="store_true", help="Fuerza descarga aunque coincida la version")
    parser.add_argument("--url", default="", help="URL del servidor de actualizaciones")
    args = parser.parse_args(argv)
    try:
        if args.apply:
            result = updater.apply_update(args.url, current_version=__version__, allow_tty_sudo=sys.stdin.isatty())
            print(
                f"updated {result['previous_version']} -> {result['installed_version']} "
                f"sha256={result['sha256']} (reinicie QA Studio)"
            )
            return 0
        if args.download:
            deb_path, status = updater.download_verified_package(
                args.url, current_version=__version__, force=args.force
            )
            print(
                f"downloaded version={status['latest_version']} path={deb_path} "
                f"sha256={status['artifact']['sha256']}"
            )
            return 0
        status = updater.check_update(args.url, current_version=__version__)
        print(
            f"current={status['current_version']} latest={status['latest_version']} "
            f"update_available={status['update_available']} sha256={status['artifact']['sha256']}"
        )
        return 0
    except updater.UpdateError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments and arguments[0] == "server":
        return studio_server.main(arguments[1:])
    if arguments and arguments[0] == "engine":
        return engine_cli.main(arguments[1:])
    if arguments and arguments[0] == "update":
        return _run_update_cli(arguments[1:])

    args = build_parser().parse_args(arguments)
    if args.version:
        print(f"QA Studio {__version__}")
        return 0

    base = StudioConfig()
    projects_root = Path(args.projects_root) if args.projects_root else base.projects_root
    config = StudioConfig(
        projects_root=projects_root,
        extra_projects=tuple(Path(item) for item in args.extra_projects),
        host="127.0.0.1",
        port=args.port,
    ).resolved()

    if not config.engine_cli.is_file():
        print(f"ERROR: no se encontro el CLI del motor: {config.engine_cli}", file=sys.stderr)
        return 2

    if args.self_check:
        return _run_self_check(config)

    return launch_desktop(config, smoke_ui=args.smoke_ui)


if __name__ == "__main__":
    sys.exit(main())
