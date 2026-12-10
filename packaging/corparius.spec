# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the standalone corparius binary.

    pip install pyinstaller
    pyinstaller packaging/corparius.spec --noconfirm

Output (one file, so the download is a single artifact):
    dist/corparius            Linux / macOS binary
    dist/corparius.exe        Windows
    dist/corparius.app        macOS application bundle (also produced on macOS)

The console HTML, the example company and .env.example ship as read-only
resources; corparius/kernel/paths.py routes all writable state (the SQLite store, .env, the
companies the operator creates, backups) to a per-OS folder at runtime. The
heavy optionals (playwright/chromium, boto3, anthropic, the MCP SDK) are
excluded on purpose so the base binary stays small; they remain available on the
source/pip and Docker paths.
"""
import sys
from importlib.util import find_spec
from pathlib import Path
from runpy import run_path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).resolve().parent   # packaging/ -> repository root
VERSION = run_path(str(ROOT / "corparius" / "__init__.py"))["__version__"]

datas = [
    # target dir "corparius" must match paths.page_file(), which looks for
    # resource_dir()/"corparius"/"webui.html" under a frozen build.
    (str(ROOT / "corparius" / "webui.html"), "corparius"),
    (str(ROOT / "corparius" / "workflow-evaluation-v1.json"), "corparius"),
    # The built console, if it is here. A directory this time rather than a file, and the target
    # must match paths.console_dir() -> resource_dir()/"corparius"/"api"/"static".
    #
    # Guarded, because PyInstaller fails the whole build on a datas entry that does not exist and a
    # frozen build without the new console is a perfectly good product — `/` still serves the
    # single-file page. CI runs `npm run build` first, so the release carries it.
    *(
        [(str(ROOT / "corparius" / "api" / "static"), "corparius/api/static")]
        if (ROOT / "corparius" / "api" / "static" / "index.html").is_file()
        else []
    ),
    (str(ROOT / "companies" / "example"), "companies/example"),
    (str(ROOT / "plugins" / "registry.json"), "plugins"),
    # `corparius skills install starter` copies out of this one.
    (str(ROOT / "packaging" / "skill-pack-starter"), "packaging/skill-pack-starter"),
    (str(ROOT / ".env.example"), "."),
]

# corparius modules are imported lazily in several places (orchestrator, sitegen,
# deploy, backup, update_check...), so pull the whole package in explicitly.
hiddenimports = collect_submodules("corparius")
desktop = find_spec("webview") is not None
if desktop:
    datas += collect_data_files("webview", subdir="js")
    hiddenimports.extend(
        [
            "webview",
            {
                "win32": "webview.platforms.winforms",
                "darwin": "webview.platforms.cocoa",
                "linux": "webview.platforms.qt",
            }[sys.platform],
        ]
    )

a = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(ROOT), str(ROOT / "packaging")],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "playwright", "boto3", "anthropic", "mcp"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="corparius",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,                 # UPX trips more antivirus heuristics than it saves
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,              # preserve the CLI when an existing terminal invokes the binary
    hide_console="hide-early" if desktop and sys.platform == "win32" else None,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,          # each CI runner builds for its own arch
    codesign_identity=None,    # unsigned; see docs/install.md for the OS warnings
    entitlements_file=None,
)

if sys.platform == "darwin":
    app = BUNDLE(
        exe,
        name="corparius.app",
        icon=None,
        bundle_identifier="com.corparius.console",
        version=VERSION,
        info_plist={
            "CFBundleName": "corparius",
            "CFBundleDisplayName": "corparius",
            "LSBackgroundOnly": False,
            "NSHighResolutionCapable": True,
        },
    )
