"""Serving the operator console. Rank 6, and one command.

Its own module rather than a line in another group, because `api/` is a whole half of the
product and `ui` is the only door to it. The import is deferred inside the command: starting a
console is the one case where loading the transport is what the operator asked for, and the
other 28 commands should not pay for it.
"""

from __future__ import annotations

import sys
from typing import Literal

from ..config.settings import Settings, setup_logging
from ..kernel import paths


def _show_desktop_error(message: str) -> None:
    if sys.stderr is not None:
        print(message, file=sys.stderr)
    elif sys.platform == "win32":
        from ctypes import windll

        windll.user32.MessageBoxW(None, message, "Corparius", 0x10)


def _desktop(port: int | None = None) -> int:
    from ..api import serve

    if not paths.console_built():
        _show_desktop_error(
            "Corparius Desktop needs the built console. In a source checkout, "
            "run `npm ci --prefix web` and `npm run build --prefix web`."
        )
        return 1
    try:
        import webview
    except ImportError:
        _show_desktop_error(
            'Install the desktop extra with `pip install "corparius[desktop]"` '
            'or `pip install "corparius[desktop-linux]"` on Linux.'
        )
        return 1

    def display(url: str) -> None:
        webview.settings["ALLOW_DOWNLOADS"] = True
        webview.settings["ALLOW_FILE_URLS"] = False
        webview.create_window("Corparius", url, width=1280, height=850, min_size=(760, 550))
        renderer: Literal["qt", "edgechromium"] | None = (
            "qt" if sys.platform.startswith("linux") else None
        )
        if sys.platform == "win32":
            renderer = "edgechromium"
        webview.start(gui=renderer, private_mode=True)

    try:
        status = serve(Settings(), port=port, display=display)
    except (OSError, RuntimeError, webview.WebViewException) as exc:
        _show_desktop_error(f"Corparius Desktop could not open the window. {exc}")
        return 1
    if status:
        _show_desktop_error(
            "Corparius Desktop could not start its local server. Close the other console "
            "if it is running, or check the port with `corparius ui --desktop`."
        )
    return status


def desktop_main() -> int:
    """Entry point for the desktop application shortcut."""
    from .. import company

    setup_logging()
    company.seed_examples()
    return _desktop()


def cmd_ui(args) -> None:
    from ..api import serve

    if args.desktop:
        if args.host is not None and args.host != "127.0.0.1":
            _show_desktop_error("Corparius Desktop listens on 127.0.0.1.")
            raise SystemExit(2)
        raise SystemExit(_desktop(args.port))
    raise SystemExit(serve(Settings(), host=args.host, port=args.port))


def register(sub) -> None:
    sp = sub.add_parser("ui", help="serve the operator console")
    sp.add_argument("--host", default=None)
    sp.add_argument("--port", type=int, default=None)
    sp.add_argument("--desktop", action="store_true", help="open a desktop window")
    sp.set_defaults(fn=cmd_ui)
