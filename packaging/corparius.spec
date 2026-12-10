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
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).resolve().parent   # packaging/ -> repository root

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

a = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(ROOT)],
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
    console=True,              # keep the [corparius] log visible; matches the project's transparency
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
        info_plist={
            "CFBundleName": "corparius",
            "CFBundleDisplayName": "corparius",
            "LSBackgroundOnly": False,
            "NSHighResolutionCapable": True,
        },
    )
