# -*- mode: python ; coding: utf-8 -*-
"""Especificação PyInstaller (--onefile) do Echosphere Studio.

Gera um único executável nativo Windows (`EchosphereStudio.exe`) na raiz do projeto.
Sempre compile através de:
    C:\\Python314\\python.exe build_exe.py
"""

from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

PROJECT_ROOT = Path(SPECPATH).resolve()
VERSION_FILE = PROJECT_ROOT / "build" / "file_version_info.txt"

datas = []
binaries = []

# Empacota a DLL nativa do NVDA dentro do executável único
nvda_bin_dir = PROJECT_ROOT / "assets" / "bin"
if nvda_bin_dir.exists():
    for dll_file in nvda_bin_dir.glob("*.dll"):
        datas.append((str(dll_file), "assets/bin"))

# Inclui o arquivo VERSION
if (PROJECT_ROOT / "VERSION").exists():
    datas.append((str(PROJECT_ROOT / "VERSION"), "."))

# Garante os binários nativos de PortAudio (sounddevice) e libsndfile (soundfile)
datas += collect_data_files("sounddevice")
datas += collect_data_files("soundfile")
binaries += collect_dynamic_libs("sounddevice")
binaries += collect_dynamic_libs("soundfile")

hiddenimports = [
    "backend",
    "backend.version",
    "backend.main",
    "backend.engine.audio_engine",
    "backend.engine.dsp_analyzer",
    "backend.engine.spatial_painter",
    "backend.engine.vst_host",
    "backend.models.project",
    "backend.services.agent_telemetry",
    "backend.services.command_parser",
    "backend.services.demo_generator",
    "backend.services.editor_comments",
    "backend.services.elevenlabs_service",
    "backend.services.project_service",
    "backend.services.sfx_librarian",
    "backend.services.speaker_detection",
    "backend.services.whisper_service",
    "ui_wx",
    "ui_wx.controller",
    "ui_wx.main_frame",
    "ui_wx.nvda_speaker",
    "ui_wx.script_text",
    "ui_wx.voice_profile",
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.loops.asyncio",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "uvicorn.lifespan.off",
    "sounddevice",
    "soundfile",
    "_sounddevice_data",
    "_soundfile_data",
]

excludes = [
    "pytest",
    "pytest_cov",
    "coverage",
    "instaloader",
    "yt_dlp",
    "imageio_ffmpeg",
    "Pygments",
    "tkinter",
    "matplotlib",
    "IPython",
]

a = Analysis(
    [str(PROJECT_ROOT / "main_wx.py")],
    pathex=[str(PROJECT_ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="EchosphereStudio",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version=str(VERSION_FILE) if VERSION_FILE.exists() else None,
)
