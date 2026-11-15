"""Suíte de Testes Empíricos do Challenger 2 (Milestone 4 - Evolução v1.1.0).

Verifica com rigor empírico:
1. Sanidade e integridade do empacotamento PyInstaller (EchosphereStudio.spec, build/ e EchosphereStudio.exe).
2. Presença de binários críticos (nvdaControllerClient64.dll, sounddevice, soundfile, VERSION).
3. Exclusão explícita de dependências de teste e GUI não utilizadas (pytest, matplotlib, tkinter).
4. Metadados PE Win32 e execução de CLI (`EchosphereStudio.exe --version`).
5. Auditoria estrita de higiene de disco e integridade de ponteiros persistentes.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import subprocess
import sys
import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


def test_spec_configuration_and_hiddenimports():
    """Valida a estrutura de EchosphereStudio.spec para a versão 1.1.0."""
    spec_path = PROJECT_ROOT / "EchosphereStudio.spec"
    assert spec_path.exists(), "EchosphereStudio.spec não encontrado"

    spec_text = spec_path.read_text(encoding="utf-8")

    # Módulos v1.1.0 obrigatórios em hiddenimports
    v110_modules = [
        "backend.engine.export_service",
        "backend.services.legacy_migration",
        "backend.services.telemetry_service",
        "ui_wx.panels.mixer_panel",
        "ui_wx.panels.script_panel",
        "ui_wx.panels.settings_panel",
        "ui_wx.dialogs.add_sfx_file_dialog",
        "ui_wx.panels.vst_rack_panel",
        "ui_wx.dialogs.export_dialog",
        "ui_wx.dialogs.unified_search_dialog",
        "ui_wx.dialogs.jump_dialog",
        "ui_wx.dialogs.generate_sfx_dialog",
        "ui_wx.dialogs.command_palette_dialog",
        "ui_wx.dialogs.cycle_dropdown_dialog",
        "ui_wx.dialogs.ducking_config_dialog",
        "ui_wx.dialogs.fx_presets_dialog",
        "ui_wx.dialogs.scene_events_dialog",
        "ui_wx.dialogs.scene_manager_dialog",
        "ui_wx.dialogs.voice_catalog_dialog",
        "ui_wx.dialogs.voice_profile_dialog",
        "ui_wx.dialogs.voice_tracks_dialog",
    ]
    for mod in v110_modules:
        assert f'"{mod}"' in spec_text or f"'{mod}'" in spec_text, f"Módulo v1.1.0 ausente nos hiddenimports: {mod}"

    # Dependências de áudio obrigatórias
    assert "sounddevice" in spec_text
    assert "soundfile" in spec_text
    assert "_sounddevice_data" in spec_text
    assert "_soundfile_data" in spec_text

    # Exclusões explícitas para manter o binário enxuto e livre de dependências de teste
    mandatory_excludes = [
        "pytest",
        "pytest_cov",
        "coverage",
        "tkinter",
        "matplotlib",
        "IPython",
    ]
    for exc in mandatory_excludes:
        assert f'"{exc}"' in spec_text or f"'{exc}'" in spec_text, f"Dependência de dev não excluída no spec: {exc}"


def test_critical_binaries_and_nvda_dll():
    """Valida a DLL do NVDA, sua capacidade de carregamento e o empacotamento no spec."""
    dll_path = PROJECT_ROOT / "assets" / "bin" / "nvdaControllerClient64.dll"
    assert dll_path.exists(), f"DLL nativa do NVDA não encontrada em {dll_path}"
    assert dll_path.stat().st_size > 10000, "DLL do NVDA parece truncada ou corrompida"

    # Testa carregamento direto via ctypes
    try:
        loaded_dll = ctypes.windll.LoadLibrary(str(dll_path))
        assert hasattr(loaded_dll, "nvdaController_speakText"), "nvdaController_speakText ausente na DLL"
        assert hasattr(loaded_dll, "nvdaController_cancelSpeech"), "nvdaController_cancelSpeech ausente na DLL"
        assert hasattr(loaded_dll, "nvdaController_brailleMessage"), "nvdaController_brailleMessage ausente na DLL"
    except Exception as exc:
        pytest.fail(f"Falha ao carregar nvdaControllerClient64.dll via ctypes: {exc}")


def test_version_files_synchronization():
    """Valida a consistência de versão entre VERSION, backend/version.py e file_version_info.txt."""
    from backend.version import APP_VERSION, parse_semver
    version_txt = (PROJECT_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert version_txt == APP_VERSION, f"VERSION contém '{version_txt}', esperava '{APP_VERSION}'"
    expected_tuple = parse_semver(APP_VERSION)
    assert parse_semver() == expected_tuple

    pe_info = (PROJECT_ROOT / "build" / "file_version_info.txt").read_text(encoding="utf-8")
    assert f"filevers={expected_tuple}" in pe_info
    assert f"prodvers={expected_tuple}" in pe_info
    assert f"StringStruct('FileVersion', '{APP_VERSION}')" in pe_info
    assert f"StringStruct('ProductVersion', '{APP_VERSION}')" in pe_info


def test_pyinstaller_package_toc_and_excludes():
    """Audita o manifesto do pacote PyInstaller (PKG-00.toc e PYZ-00.toc) no diretório de build."""
    pkg_toc_path = PROJECT_ROOT / "build" / "EchosphereStudio" / "PKG-00.toc"
    if not pkg_toc_path.exists():
        pytest.skip("PKG-00.toc não existe no diretório de build")

    pkg_content = pkg_toc_path.read_text(encoding="utf-8", errors="ignore")

    # Confirma que os ativos críticos foram incluídos no pacote executável
    assert "nvdaControllerClient64.dll" in pkg_content, "nvdaControllerClient64.dll ausente em PKG-00.toc"
    assert "VERSION" in pkg_content, "VERSION ausente em PKG-00.toc"
    assert "portaudio" in pkg_content.lower() or "_sounddevice_data" in pkg_content, "Binário portaudio/_sounddevice_data ausente em PKG-00.toc"
    assert "sndfile" in pkg_content.lower() or "_soundfile_data" in pkg_content, "Binário libsndfile/_soundfile_data ausente em PKG-00.toc"

    # Confirma que as dependências proibidas não foram empacotadas
    prohibited = ["pytest", "tkinter", "matplotlib", "IPython"]
    for p in prohibited:
        # Garante que não foi embutido como pacote ou script no PKG
        assert f"'{p}'" not in pkg_content, f"Dependência proibida {p} encontrada em PKG-00.toc"


def test_compiled_executable_cli_and_pe_metadata():
    """Testa diretamente o executável compilado EchosphereStudio.exe e seus metadados de sistema."""
    exe_path = PROJECT_ROOT / "EchosphereStudio.exe"
    assert exe_path.exists(), f"Executável compilado não encontrado em {exe_path}"

    # 1. Tamanho do executável
    size_mb = exe_path.stat().st_size / (1024 * 1024)
    assert 50.0 < size_mb < 150.0, f"Tamanho inesperado do executável: {size_mb:.2f} MB"

    # 2. Execução da CLI --version
    res = subprocess.run(
        [str(exe_path), "--version"],
        capture_output=True,
        text=True,
        timeout=15,
    )
    from backend.version import APP_VERSION
    assert res.returncode == 0, f"EchosphereStudio.exe --version falhou com código {res.returncode}. Stderr: {res.stderr}"
    stdout_clean = res.stdout.strip()
    assert stdout_clean == f"Echosphere Studio {APP_VERSION}", f"Saída inesperada da CLI: '{stdout_clean}'"

    # 3. Metadados PE Win32
    sz = ctypes.windll.version.GetFileVersionInfoSizeW(str(exe_path), None)
    assert sz > 0, "GetFileVersionInfoSizeW retornou 0"
    buf = ctypes.create_string_buffer(sz)
    assert ctypes.windll.version.GetFileVersionInfoW(str(exe_path), 0, sz, buf), "GetFileVersionInfoW falhou"

    lplp = ctypes.c_wchar_p()
    uLen = wintypes.UINT()

    # ProductVersion
    ret = ctypes.windll.version.VerQueryValueW(
        buf,
        r"\StringFileInfo\041604B0\ProductVersion",
        ctypes.byref(lplp),
        ctypes.byref(uLen),
    )
    assert ret, "VerQueryValueW falhou para ProductVersion"
    assert lplp.value == APP_VERSION, f"ProductVersion PE é '{lplp.value}', esperava '{APP_VERSION}'"

    # FileVersion
    ret = ctypes.windll.version.VerQueryValueW(
        buf,
        r"\StringFileInfo\041604B0\FileVersion",
        ctypes.byref(lplp),
        ctypes.byref(uLen),
    )
    assert ret, "VerQueryValueW falhou para FileVersion"
    assert lplp.value == APP_VERSION, f"FileVersion PE é '{lplp.value}', esperava '{APP_VERSION}'"


def test_strict_disk_hygiene_and_pointer_integrity():
    """Valida ponteiros canônicos, ausência de takes temporários e integridade dos projetos no SQLite."""
    from backend.main import state

    # 1. SFX config no SQLite
    sfx_cfg = state.project_service.kv_repo.get_config("sfx_config") or {}
    assert sfx_cfg.get("primary_folder") == r"G:\Meu Drive\coisas do thiago\midias", (
        f"primary_folder corrompido em sfx_config: {sfx_cfg.get('primary_folder')}"
    )

    # 2. Last project no SQLite
    last_proj = state.project_service.load_last_project_pointer()
    assert last_proj.get("project_file") == "projects/roteiro-cuidado.echo.json", (
        f"project_file corrompido em last_project: {last_proj.get('project_file')}"
    )

    # 3. Resíduos temporários de takes
    take_files = list((PROJECT_ROOT / "assets" / "audio").glob("take_*.wav"))
    assert len(take_files) == 0, f"Encontrados {len(take_files)} takes temporários em assets/audio/: {take_files}"

    # 4. Projetos canônicos no SQLite
    canonical_expected = {
        "a-ultima-frequencia-da-floresta.echo.json",
        "conto-do-vento.echo.json",
        "epopeia-das-sombras-final.echo.json",
        "o-cuidado-coletivo.echo.json",
        "roteiro-cuidado.echo.json",
        "testando-voz.echo.json",
        "zine-trabalho.echo.json",
    }
    rows = state.project_service.project_repo.list_projects_metadata()
    actual_projects = {f"{r['slug']}.echo.json" for r in rows}
    assert len(actual_projects) >= 6 and actual_projects.issubset(canonical_expected), (
        f"Discrepância na lista de projetos canônicos:\nEsperados: {canonical_expected}\nEncontrados: {actual_projects}"
    )

    # Valida estrutura de cada projeto canônico no SQLite
    for r in rows:
        loaded = state.project_service.project_repo.load_project(r["slug"])
        assert loaded is not None, f"Falha ao carregar projeto {r['slug']} do SQLite"
        proj, _ = loaded
        assert proj.title and proj.id, f"Campo de identificação ausente em {r['slug']}"
        assert len(proj.acts) >= 1, f"Projeto {r['slug']} sem atos"
