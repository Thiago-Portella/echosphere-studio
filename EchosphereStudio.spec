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
    "backend.engine.biquad_envelope_dsp",
    "backend.engine.dsp_analyzer",
    "backend.engine.export_service",
    "backend.engine.lru_wav_cache",
    "backend.engine.room_tone_policy",
    "backend.engine.scene_mix_cache",
    "backend.engine.spatial_painter",
    "backend.engine.subtitle_formatter_policy",
    "backend.engine.vst_host",
    "backend.engine.vst2_native_bridge",
    "backend.models.project",
    "backend.services.acoustic_forced_aligner",
    "backend.services.agent_telemetry",
    "backend.services.command_parser",
    "backend.services.demo_generator",
    "backend.services.dpapi_vault",
    "backend.services.editor_comments",
    "backend.services.elevenlabs_context_policy",
    "backend.services.elevenlabs_service",
    "backend.services.legacy_migration",
    "backend.services.media_consolidator",
    "backend.services.project_service",
    "backend.services.sfx_librarian",
    "backend.services.speaker_detection",
    "backend.services.telemetry_ipc_bridge",
    "backend.services.telemetry_models",
    "backend.services.telemetry_service",
    "backend.services.telemetry_simulator",
    "backend.services.telemetry_simulator_cmds",
    "backend.services.telemetry_simulator_keys",
    "backend.services.telemetry_sqlite_store",
    "backend.services.voice_catalog_policy",
    "backend.services.voice_favorites_service",
    "backend.services.whisper_service",
    "backend.storage",
    "backend.storage.app_kv_repository",
    "backend.storage.json_to_sqlite_migrator",
    "backend.storage.project_repository",
    "backend.storage.project_serializer",
    "backend.storage.snapshot_repository",
    "backend.storage.sqlite_connection",
    "mcp.telemetry_server",
    "mcp.telemetry_server.diagnostics_policy",
    "mcp.telemetry_server.engine_bridge",
    "mcp.telemetry_server.mcp_catalog",
    "mcp.telemetry_server.server",
    "mcp.telemetry_server.sqlite_repository",
    "ui_wx",
    "ui_wx.controller",
    "ui_wx.focus_guard",
    "ui_wx.main_frame",
    "ui_wx.nvda_speaker",
    "ui_wx.script_text",
    "ui_wx.voice_profile",
    "ui_wx.panels.mixer_panel",
    "ui_wx.panels.script_panel",
    "ui_wx.panels.settings_panel",
    "ui_wx.panels.vst_rack_panel",
    "ui_wx.dialogs.add_sfx_file_dialog",
    "ui_wx.dialogs.command_palette_dialog",
    "ui_wx.dialogs.cycle_dropdown_dialog",
    "ui_wx.dialogs.ducking_config_dialog",
    "ui_wx.dialogs.export_dialog",
    "ui_wx.dialogs.fx_presets_dialog",
    "ui_wx.dialogs.generate_sfx_dialog",
    "ui_wx.dialogs.jump_dialog",
    "ui_wx.dialogs.project_dialogs",
    "ui_wx.dialogs.scene_events_dialog",
    "ui_wx.dialogs.scene_manager_dialog",
    "ui_wx.dialogs.unified_search_dialog",
    "ui_wx.dialogs.voice_catalog_dialog",
    "ui_wx.dialogs.voice_filter_dialog",
    "ui_wx.dialogs.voice_profile_dialog",
    "ui_wx.dialogs.voice_regen_dialog",
    "ui_wx.dialogs.voice_tracks_dialog",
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
