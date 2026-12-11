"""Exercise a real desktop renderer against Corparius's bundled console."""

from __future__ import annotations

import json
import os
import threading
import time
import traceback
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit


def _wait_for(window, expression: str):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if value := window.evaluate_js(expression):
            return value
        time.sleep(0.15)
    raise AssertionError(f"Desktop control did not reach: {expression}")


def _workflow(window) -> None:
    def wait_for(expression: str):
        return _wait_for(window, expression)

    def click(label: str) -> None:
        pattern = json.dumps(label)
        wait_for(
            "(() => {"
            "const button = [...document.querySelectorAll('#panel-workflows button')].find("
            f"button => !button.disabled && new RegExp({pattern}, 'i').test(button.textContent));"
            "if (!button) return false; button.click(); return true; })()"
        )

    wait_for("!!document.querySelector('#tab-workflows')")
    window.evaluate_js("document.querySelector('#tab-workflows').click()")
    click("Portfolio case|Dossier de démonstration")
    run = wait_for("document.querySelector('#panel-workflows select')?.value")
    click("Replay the form event|Rejouer l’événement")
    wait_for(
        "/Duplicate accepted|Doublon reçu/.test(document.querySelector('#panel-workflows').textContent)"
    )
    assert window.evaluate_js("document.querySelector('#panel-workflows select').value") == run
    click("Run next step|Exécuter l’étape suivante")
    wait_for(
        "/Triage the case|Qualifier le dossier/.test(document.querySelector('#panel-workflows ol')?.textContent)"
    )
    click("Run next step|Exécuter l’étape suivante")
    wait_for(
        "document.querySelector('#panel-workflows dl')?.textContent.includes('customer@example.invalid')"
    )
    click(r"^\s*(Approve|Approuver)\s*$")
    click("Run next step|Exécuter l’étape suivante")
    wait_for(
        "/Simulated delivery|Envoi simulé/.test(document.querySelector('#panel-workflows ol')?.textContent)"
    )


def _knowledge(window) -> None:
    tab = "#tab-knowledge"
    panel = "#panel-knowledge"
    _wait_for(window, f"!!document.querySelector('{tab}')")
    window.evaluate_js(f"document.querySelector('{tab}').click()")
    _wait_for(
        window,
        f"document.querySelector('{panel} .map-stage')?.getAttribute('aria-busy') === 'false'",
    )
    canvas = f"document.querySelector('{panel} canvas')"
    _wait_for(
        window,
        "(() => {"
        f"const canvas = {canvas};"
        "const context = canvas?.getContext('2d');"
        "if (!context || !canvas.width || !canvas.height) return false;"
        "return context.getImageData(0, 0, canvas.width, canvas.height).data"
        ".some((value, index) => index % 4 === 3 && value > 0);"
        "})()",
    )
    assert window.evaluate_js(
        "(() => {"
        f"const canvas = {canvas};"
        "const before = canvas.toDataURL();"
        "canvas.dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowRight'}));"
        "return canvas.toDataURL() !== before;"
        "})()"
    ), "Rotating the company graph did not change its projection"

    def ask(question: str) -> None:
        window.evaluate_js(
            "(() => {"
            f"const field = document.querySelector('{panel} input[maxlength=\"400\"]');"
            f"field.value = {json.dumps(question)};"
            "field.dispatchEvent(new Event('input', {bubbles: true}));"
            "})()"
        )
        submit = f"document.querySelector('{panel} button[type=submit]')"
        _wait_for(window, f"{submit} && !{submit}.disabled")
        window.evaluate_js(f"{submit}.click()")

    ask("What is the escalation threshold?")
    _wait_for(
        window,
        f"document.querySelector('{panel} .answer')?.textContent.includes('Two incident reports')",
    )
    ask("And then?")
    _wait_for(
        window,
        f"document.querySelector('{panel} ol.turns > li:last-child > strong')?.textContent === 'And then?' && "
        f"document.querySelector('{panel} ol.turns > li:last-child .evidence')"
        "?.textContent.includes('Notify the duty lead')",
    )
    window.evaluate_js(
        f"document.querySelector('{panel} ol.turns > li:last-child .sources').open = true"
    )
    assert window.evaluate_js(
        f"[...document.querySelectorAll('{panel} ol.turns > li:last-child button')].some("
        "button => { if (!button.textContent.includes('Handoff')) return false;"
        "button.click(); return true; })"
    ), "Could not select the related knowledge source"
    _wait_for(window, f"document.querySelector('{panel} .inspect h3')?.textContent === 'handoff'")
    window.evaluate_js(f"document.querySelector('{panel} .nodes-button').click()")
    field = f"document.querySelector('{panel} dialog[open] input[type=search]')"
    _wait_for(window, f"{field} === document.activeElement")
    window.evaluate_js(
        "(() => {"
        f"const field = {field};"
        f"const type = document.querySelector('{panel} dialog[open] select');"
        "type.value = 'document'; type.dispatchEvent(new Event('change', {bubbles: true}));"
        "field.value = 'triage'; field.dispatchEvent(new Event('input', {bubbles: true}));"
        "})()"
    )
    _wait_for(window, f"document.querySelectorAll('{panel} dialog[open] .results li').length === 1")
    window.evaluate_js(
        f"{field}.dispatchEvent(new KeyboardEvent('keydown', {{key: 'Enter', bubbles: true}}))"
    )
    _wait_for(window, f"document.querySelector('{panel} .inspect h3')?.textContent === 'triage'")


def smoke(directory: Path, expected_renderer: str, launch: Callable[[], int] | None = None) -> None:
    os.environ.update(
        CORP_HOME=str(directory),
        CORP_DATA_PATH=str(directory / "data"),
        CORP_UI_TOKEN="",
        CORP_UI_PORT="0",
        CORP_LLM_MOCK="true",
        CORP_PLUGINS_ENABLED="false",
        CORP_UPDATE_CHECK="false",
    )
    if expected_renderer == "edgechromium":
        # The test window is hidden. Keep its rendering and timers active during the smoke test.
        webview_args = "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"
        background_flags = (
            "--disable-backgrounding-occluded-windows "
            "--disable-renderer-backgrounding --disable-background-timer-throttling"
        )
        os.environ[webview_args] = f"{os.environ.get(webview_args, '')} {background_flags}".strip()
    import webview

    from corparius.api.server import port_in_use
    from corparius.cli import main

    company = directory / "companies" / "demo"
    company.mkdir(parents=True)
    (company / "company.yaml").write_text(
        "slug: demo\nname: Desktop Demo\noffer:\n  product: Widgets\n", encoding="utf-8"
    )
    documents = company / "documents"
    documents.mkdir()
    (documents / "triage.md").write_text(
        "# Escalation threshold\n\nTwo incident reports in one hour. Follow [[handoff]].\n",
        encoding="utf-8",
    )
    (documents / "handoff.md").write_text("# Handoff\n\nNotify the duty lead.\n", encoding="utf-8")
    native_create = webview.create_window
    outcome: dict[str, str] = {}

    def create_window(title, url, **kwargs):
        # Qt WebEngine can load the DOM of a hidden window without painting its canvas.
        # The Linux job runs on a private Xvfb display, so exercise its visible render path.
        window = native_create(title, url, hidden=expected_renderer != "qtwebengine", **kwargs)
        outcome["url"] = url
        started = threading.Event()

        def verify():
            if started.is_set():
                return
            started.set()
            try:
                renderer = webview.guilib.renderer
                assert renderer == expected_renderer, (renderer, expected_renderer)
                _workflow(window)
                _knowledge(window)
                outcome["renderer"] = renderer
            except Exception:
                outcome["error"] = traceback.format_exc()
            finally:
                window.destroy()

        window.events.loaded += verify
        return window

    def timed_out():
        print("Desktop smoke test timed out", flush=True)
        os._exit(1)

    webview.create_window = create_window
    watchdog = threading.Timer(75, timed_out)
    watchdog.daemon = True
    watchdog.start()
    try:
        try:
            status = launch() if launch else main(["ui", "--desktop", "--port", "0"])
        except SystemExit as exc:
            status = exc.code
    finally:
        watchdog.cancel()
        webview.create_window = native_create
    assert status == 0 and outcome.get("renderer") == expected_renderer, outcome
    endpoint = urlsplit(outcome["url"])
    assert endpoint.hostname == "127.0.0.1" and endpoint.port is not None
    assert not port_in_use(endpoint.hostname, endpoint.port), "Desktop server is still listening"
    print(
        f"{expected_renderer}: portfolio and knowledge graph completed, window closed, port released."
    )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("renderer", choices=["edgechromium", "qtwebengine", "wkwebview"])
    args = parser.parse_args()
    with TemporaryDirectory(prefix="corparius-desktop-") as workdir:
        smoke(Path(workdir), args.renderer)
