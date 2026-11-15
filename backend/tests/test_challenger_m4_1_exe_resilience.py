"""Suíte de Testes Empíricos e Adversariais do Challenger 1 (Milestone 4 - Evolução v1.1.0).

Verifica com rigor empírico:
1. Execução de `EchosphereStudio.exe --version` via Python subprocess, cmd.exe e PowerShell.
2. Flag curta `-v`.
3. Resiliência de CLI com flags inválidas (`--invalid-flag-xyz`, `--help`, `--port invalid`).
4. Metadados PE Win32 via ctypes.windll.version (VS_FIXEDFILEINFO e StringFileInfo).
5. Higiene de disco após as execuções.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import sys
import pytest

from backend.version import APP_VERSION, parse_semver

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
EXE_PATH = PROJECT_ROOT / "EchosphereStudio.exe"


def test_executable_exists_and_size():
    """Garante que o executável único compilado existe e possui tamanho de produção (>50MB)."""
    assert EXE_PATH.exists(), f"Executável compilado não encontrado em {EXE_PATH}"
    size_mb = EXE_PATH.stat().st_size / (1024 * 1024)
    assert size_mb > 50.0, f"Tamanho inesperado do executável: {size_mb:.2f} MB (esperado > 50 MB)"


def test_version_python_subprocess():
    """Executa 'EchosphereStudio.exe --version' via subprocesso Python puro."""
    assert EXE_PATH.exists()
    res = subprocess.run([str(EXE_PATH), "--version"], capture_output=True, text=True, timeout=30)
    assert res.returncode == 0, f"Retorno diferente de zero: {res.returncode}"
    assert res.stdout == f"Echosphere Studio {APP_VERSION}\n", f"Stdout inesperado: {repr(res.stdout)}"
    assert res.stderr == "", f"Stderr inesperado: {repr(res.stderr)}"


def test_version_short_flag():
    """Executa 'EchosphereStudio.exe -v' garantindo paridade com flag longa."""
    assert EXE_PATH.exists()
    res = subprocess.run([str(EXE_PATH), "-v"], capture_output=True, text=True, timeout=30)
    assert res.returncode == 0, f"Retorno diferente de zero: {res.returncode}"
    assert res.stdout == f"Echosphere Studio {APP_VERSION}\n", f"Stdout inesperado: {repr(res.stdout)}"
    assert res.stderr == "", f"Stderr inesperado: {repr(res.stderr)}"


def test_version_cmd_shell():
    """Executa 'EchosphereStudio.exe --version' via cmd.exe /c e shell=True."""
    assert EXE_PATH.exists()
    # 1. Via cmd.exe /c direto
    res_cmd = subprocess.run(["cmd.exe", "/c", f"{EXE_PATH} --version"], capture_output=True, text=True, timeout=30)
    assert res_cmd.returncode == 0, f"Retorno diferente de zero no cmd: {res_cmd.returncode}"
    assert f"Echosphere Studio {APP_VERSION}" in res_cmd.stdout, f"Stdout inesperado no cmd: {repr(res_cmd.stdout)}"

    # 2. Via shell=True (camada cmd.exe do Windows Subprocess)
    res_shell = subprocess.run([str(EXE_PATH), "--version"], shell=True, capture_output=True, text=True, timeout=30)
    assert res_shell.returncode == 0, f"Retorno diferente de zero com shell=True: {res_shell.returncode}"
    assert f"Echosphere Studio {APP_VERSION}" in res_shell.stdout


def test_version_powershell():
    """Executa 'EchosphereStudio.exe --version' via powershell pipe."""
    assert EXE_PATH.exists()
    ps_cmd = f'& "{EXE_PATH}" --version | Out-String'
    res = subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps_cmd], capture_output=True, text=True, timeout=30)
    assert res.returncode == 0, f"Retorno diferente de zero no powershell: {res.returncode}"
    assert f"Echosphere Studio {APP_VERSION}" in res.stdout, f"Stdout inesperado no powershell: {repr(res.stdout)}"


def test_cli_resilience_help_flag():
    """Testa --help e -h para verificar encerramento gracioso com código 0 e sem hang."""
    assert EXE_PATH.exists()
    for flag in ["--help", "-h"]:
        res = subprocess.run([str(EXE_PATH), flag], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        assert res.returncode == 0, f"Flag {flag} retornou código de erro: {res.returncode}"
        combined = ((res.stdout or "") + (res.stderr or "")).lower()
        assert "usage:" in combined or "opções:" in combined or "options:" in combined, f"Ajuda não exibida para {flag}"


def test_cli_resilience_invalid_flag():
    """Testa flag inexistente: argparse deve emitir erro e encerrar com código 2 sem hang."""
    assert EXE_PATH.exists()
    res = subprocess.run([str(EXE_PATH), "--invalid-flag-xyz"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    assert res.returncode == 2, f"Esperava código 2 de erro de sintaxe do argparse, obteve {res.returncode}"
    combined = (res.stdout or "") + (res.stderr or "")
    assert "unrecognized arguments" in combined or "reconhecido" in combined, f"Erro esperado não encontrado: {combined}"


def test_cli_resilience_invalid_port():
    """Testa argumento inválido de porta: encerra com código 2 sem travar."""
    assert EXE_PATH.exists()
    res = subprocess.run([str(EXE_PATH), "--port", "porta_invalida"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    assert res.returncode == 2, f"Esperava código 2 para porta inválida, obteve {res.returncode}"


def test_win32_pe_fixedfileinfo():
    """Inspeciona diretamente a estrutura VS_FIXEDFILEINFO via ctypes.windll.version."""
    assert EXE_PATH.exists()
    v_dll = ctypes.windll.version

    size = v_dll.GetFileVersionInfoSizeW(str(EXE_PATH), None)
    assert size > 0, "GetFileVersionInfoSizeW retornou 0"

    buf = ctypes.create_string_buffer(size)
    assert v_dll.GetFileVersionInfoW(str(EXE_PATH), 0, size, buf), "GetFileVersionInfoW falhou"

    class VS_FIXEDFILEINFO(ctypes.Structure):
        _fields_ = [
            ("dwSignature", wintypes.DWORD),
            ("dwStrucVersion", wintypes.DWORD),
            ("dwFileVersionMS", wintypes.DWORD),
            ("dwFileVersionLS", wintypes.DWORD),
            ("dwProductVersionMS", wintypes.DWORD),
            ("dwProductVersionLS", wintypes.DWORD),
            ("dwFileFlagsMask", wintypes.DWORD),
            ("dwFileFlags", wintypes.DWORD),
            ("dwFileOS", wintypes.DWORD),
            ("dwFileType", wintypes.DWORD),
            ("dwFileSubtype", wintypes.DWORD),
            ("dwFileDateMS", wintypes.DWORD),
            ("dwFileDateLS", wintypes.DWORD),
        ]

    lplp = ctypes.c_void_p()
    u_len = wintypes.UINT()
    assert v_dll.VerQueryValueW(buf, "\\", ctypes.byref(lplp), ctypes.byref(u_len)), "VerQueryValueW raiz falhou"

    ffi = VS_FIXEDFILEINFO.from_address(lplp.value)
    file_ver = (
        ffi.dwFileVersionMS >> 16,
        ffi.dwFileVersionMS & 0xFFFF,
        ffi.dwFileVersionLS >> 16,
        ffi.dwFileVersionLS & 0xFFFF,
    )
    prod_ver = (
        ffi.dwProductVersionMS >> 16,
        ffi.dwProductVersionMS & 0xFFFF,
        ffi.dwProductVersionLS >> 16,
        ffi.dwProductVersionLS & 0xFFFF,
    )

    expected_tuple = parse_semver(APP_VERSION)
    assert file_ver == expected_tuple, f"FileVersion incorreta no FixedFileInfo: {file_ver}"
    assert prod_ver == expected_tuple, f"ProductVersion incorreta no FixedFileInfo: {prod_ver}"


def test_win32_pe_stringfileinfo():
    """Inspeciona StringFileInfo via ctypes.windll.version."""
    assert EXE_PATH.exists()
    v_dll = ctypes.windll.version

    size = v_dll.GetFileVersionInfoSizeW(str(EXE_PATH), None)
    buf = ctypes.create_string_buffer(size)
    v_dll.GetFileVersionInfoW(str(EXE_PATH), 0, size, buf)

    lplp = ctypes.c_void_p()
    u_len = wintypes.UINT()
    assert v_dll.VerQueryValueW(buf, "\\VarFileInfo\\Translation", ctypes.byref(lplp), ctypes.byref(u_len))

    trans_buf = (ctypes.c_uint16 * (u_len.value // 2)).from_address(lplp.value)
    lang = trans_buf[0]
    cp = trans_buf[1]
    sub_block = f"{lang:04X}{cp:04X}"

    def _get_string(key: str) -> str:
        val_ptr = ctypes.c_wchar_p()
        val_len = wintypes.UINT()
        sub_path = f"\\StringFileInfo\\{sub_block}\\{key}"
        if v_dll.VerQueryValueW(buf, sub_path, ctypes.byref(val_ptr), ctypes.byref(val_len)) and val_ptr.value:
            return val_ptr.value
        return ""

    assert _get_string("FileVersion") == APP_VERSION, f"FileVersion incorreto: {_get_string('FileVersion')}"
    assert _get_string("ProductVersion") == APP_VERSION, f"ProductVersion incorreto: {_get_string('ProductVersion')}"
    assert _get_string("OriginalFilename") == "EchosphereStudio.exe", f"OriginalFilename incorreto: {_get_string('OriginalFilename')}"
    assert _get_string("ProductName") == "Echosphere Studio", f"ProductName incorreto: {_get_string('ProductName')}"
    assert _get_string("InternalName") == "EchosphereStudio", f"InternalName incorreto: {_get_string('InternalName')}"


def test_disk_hygiene_post_execution():
    """Garante que a execução do executável não poluiu o workspace com resíduos."""
    from backend.main import state

    # 1. Config de SFX no SQLite
    sfx_cfg = state.project_service.kv_repo.get_config("sfx_config") or {}
    assert sfx_cfg.get("primary_folder") == r"G:\Meu Drive\coisas do thiago\midias"

    # 2. Último projeto no SQLite
    lp = state.project_service.load_last_project_pointer()
    assert lp.get("project_file") == "projects/roteiro-cuidado.echo.json"

    # 3. Nenhum take residual
    takes = list((PROJECT_ROOT / "assets" / "audio").glob("take_*.wav"))
    assert len(takes) == 0, f"Takes residuais encontrados: {takes}"

    # 4. Projetos canônicos no SQLite
    canonical = {
        "a-ultima-frequencia-da-floresta.echo.json",
        "conto-do-vento.echo.json",
        "epopeia-das-sombras-final.echo.json",
        "o-cuidado-coletivo.echo.json",
        "roteiro-cuidado.echo.json",
        "testando-voz.echo.json",
        "zine-trabalho.echo.json",
    }
    actual = {f"{r['slug']}.echo.json" for r in state.project_service.project_repo.list_projects_metadata()}
    assert len(actual) >= 6 and actual.issubset(canonical)
