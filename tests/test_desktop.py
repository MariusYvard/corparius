import ctypes
import sys
from contextlib import closing
from http.client import HTTPConnection
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from corparius.api.server import port_in_use, serve
from corparius.cli import build_parser, console
from corparius.config.settings import Settings


def test_desktop_window_owns_a_loopback_server(monkeypatch, tmp_path):
    monkeypatch.setattr("corparius.api.server.ROOT", tmp_path)
    monkeypatch.setenv("CORP_UI_HOST", "0.0.0.0")
    monkeypatch.setenv("CORP_UI_TOKEN", "desktop-test-token")
    monkeypatch.setenv("CORP_UI_ALLOWED_HOSTS", "web.example.invalid")
    monkeypatch.setenv("CORP_UI_ALLOWED_ORIGINS", "https://web.example.invalid")
    address = []

    def display(url):
        bound = urlsplit(url)
        assert bound.hostname == "127.0.0.1" and bound.path == "/app/"
        address.append(bound.port)
        with closing(HTTPConnection(bound.hostname, bound.port, timeout=5)) as conn:
            conn.request("GET", "/api/v1/companies")
            response = conn.getresponse()
            assert response.status == 401
            response.read()
            conn.request(
                "GET",
                "/api/v1/companies",
                headers={
                    "Host": "web.example.invalid",
                    "Authorization": "Bearer desktop-test-token",
                },
            )
            response = conn.getresponse()
            assert response.status == 403
            response.read()
            conn.request(
                "GET",
                "/api/v1/companies",
                headers={
                    "Origin": "https://web.example.invalid",
                    "Authorization": "Bearer desktop-test-token",
                },
            )
            response = conn.getresponse()
            assert response.status == 200 and not response.getheader("Access-Control-Allow-Origin")
            response.read()

    assert serve(Settings(), host="0.0.0.0", port=0, display=display) == 0
    assert not port_in_use("127.0.0.1", address[0])
    (tmp_path / "data" / "corparius.sqlite").unlink()


@pytest.mark.parametrize(
    ("platform", "renderer"), [("win32", "edgechromium"), ("darwin", None), ("linux", "qt")]
)
def test_desktop_window_configures_the_native_engine(monkeypatch, platform, renderer):
    calls = []
    webview = SimpleNamespace(
        settings={},
        WebViewException=type("WebViewException", (Exception,), {}),
        create_window=lambda *args, **kwargs: calls.append((args, kwargs)),
        start=lambda **kwargs: calls.append(kwargs),
    )
    monkeypatch.setitem(sys.modules, "webview", webview)
    monkeypatch.setattr(console.paths, "console_built", lambda: True)
    monkeypatch.setattr(sys, "platform", platform)

    def fake_serve(_settings, *, port, display):
        assert port == 8601
        display("http://127.0.0.1:8601/app/")
        return 0

    monkeypatch.setattr("corparius.api.serve", fake_serve)
    args = build_parser().parse_args(["ui", "--desktop", "--port", "8601"])
    with pytest.raises(SystemExit) as result:
        args.fn(args)
    assert result.value.code == 0
    assert calls[0][0] == ("Corparius", "http://127.0.0.1:8601/app/")
    assert calls[1] == {"gui": renderer, "private_mode": True}
    assert not webview.settings["ALLOW_FILE_URLS"]


def test_desktop_rejects_an_explicit_non_local_host():
    args = build_parser().parse_args(["ui", "--desktop", "--host", "0.0.0.0"])
    with pytest.raises(SystemExit) as result:
        args.fn(args)
    assert result.value.code == 2


@pytest.mark.parametrize(
    ("bundle", "module", "error"),
    [(False, None, "needs the built console"), (True, None, "Install the desktop extra")],
)
def test_desktop_reports_missing_prerequisites(monkeypatch, capsys, bundle, module, error):
    monkeypatch.setattr(console.paths, "console_built", lambda: bundle)
    monkeypatch.setitem(sys.modules, "webview", module)
    assert console._desktop() == 1
    assert error in capsys.readouterr().err


@pytest.mark.parametrize("reason", [RuntimeError("renderer failed"), 1])
def test_desktop_reports_launch_failures(monkeypatch, capsys, reason):
    monkeypatch.setattr(console.paths, "console_built", lambda: True)
    monkeypatch.setitem(
        sys.modules,
        "webview",
        SimpleNamespace(WebViewException=type("WebViewException", (Exception,), {})),
    )

    def fake_serve(*_args, **_kwargs):
        if isinstance(reason, Exception):
            raise reason
        return reason

    monkeypatch.setattr("corparius.api.serve", fake_serve)
    assert console._desktop() == 1
    assert "Corparius Desktop could not" in capsys.readouterr().err


def test_desktop_shortcut_initializes_the_application(monkeypatch):
    calls = []
    monkeypatch.setattr(console, "setup_logging", lambda: calls.append("logging"))
    monkeypatch.setattr("corparius.company.seed_examples", lambda: calls.append("companies"))
    monkeypatch.setattr(console, "_desktop", lambda: 0)
    assert console.desktop_main() == 0
    assert calls == ["logging", "companies"]


def test_windows_shortcut_reports_errors_without_a_console(monkeypatch):
    dialogs = []
    user32 = SimpleNamespace(MessageBoxW=lambda *args: dialogs.append(args))
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32), raising=False)
    with monkeypatch.context() as context:
        context.setattr(sys, "stderr", None)
        context.setattr(sys, "platform", "win32")
        console._show_desktop_error("Could not start")
        context.setattr(sys, "platform", "linux")
        console._show_desktop_error("Could not start")
    assert dialogs == [(None, "Could not start", "Corparius", 0x10)]


def test_browser_console_remains_available(monkeypatch):
    calls = []
    monkeypatch.setattr("corparius.api.serve", lambda *_args, **kwargs: calls.append(kwargs) or 0)
    args = build_parser().parse_args(["ui", "--host", "0.0.0.0", "--port", "8601"])
    with pytest.raises(SystemExit) as result:
        args.fn(args)
    assert result.value.code == 0
    assert calls == [{"host": "0.0.0.0", "port": 8601}]
