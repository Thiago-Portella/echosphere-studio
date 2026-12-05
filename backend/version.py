# Role: adapter
"""Fonte Única de Verdade de Versão e Resolução de Diretórios do Echosphere Studio.

Regras de Versionamento Semântico (SemVer — MAJOR.MINOR.PATCH):
- MAJOR (X.0.0): Mudanças arquiteturais profundas ou incompatíveis com o formato anterior.
- MINOR (1.X.0): Novas funcionalidades, diálogos, painéis, comandos na paleta `/` ou atalhos.
- PATCH (1.0.X): Correções de bugs, ajustes de fala/silêncio do NVDA, performance ou refatorações internas.

Toda alteração de código deve incrementar `APP_VERSION` (e o arquivo `VERSION`) e recompilar `EchosphereStudio.exe`
via `C:\\Python314\\python.exe build_exe.py`, pois o usuário utiliza exclusivamente o executável compilado.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Dict, Tuple

APP_NAME: str = "Echosphere Studio"
APP_VERSION: str = "1.18.20"
__version__: str = APP_VERSION
BUILD_DATE: str = "2026-12-05"


def parse_semver(version_str: str = APP_VERSION) -> Tuple[int, int, int, int]:
    """Converte a string SemVer (ex.: '1.0.0') em tupla de 4 inteiros para metadados PE do Windows."""
    parts = [int(p) for p in version_str.strip().split(".")[:3] if p.isdigit()]
    while len(parts) < 3:
        parts.append(0)
    return (parts[0], parts[1], parts[2], 0)


def is_frozen_exe() -> bool:
    """Retorna True quando o programa está rodando a partir do executável compilado (PyInstaller)."""
    return bool(getattr(sys, "frozen", False))


def get_runtime_mode() -> str:
    """Retorna 'EXE_COMPILADO' quando rodando pelo .exe ou 'PYTHON_DEV' durante testes/desenvolvimento."""
    return "EXE_COMPILADO" if is_frozen_exe() else "PYTHON_DEV"


def get_runtime_mode_label() -> str:
    """Rótulo amigável em português para o NVDA."""
    return "Executável Compilado" if is_frozen_exe() else "Ambiente de Desenvolvimento Python"


def resolve_base_dir() -> Path:
    """Resolve o diretório raiz persistente da aplicação (`projects/`, `data/`, `logs/`, `exports/`, `assets/`).

    - Se a variável de ambiente `ECHOSPHERE_BASE_DIR` estiver definida, usa esse caminho.
    - No executável compilado (`sys.frozen == True`), usa a pasta onde `EchosphereStudio.exe` reside
      (ou a pasta pai caso seja executado de dentro de `dist/`).
    - Em modo de desenvolvimento/testes (`pytest`), usa a raiz do repositório.
    """
    env_dir = os.environ.get("ECHOSPHERE_BASE_DIR", "").strip()
    if env_dir:
        return Path(env_dir).resolve()

    if is_frozen_exe():
        exe_dir = Path(sys.executable).resolve().parent
        if exe_dir.name.lower() == "dist" and (exe_dir.parent / "projects").exists():
            return exe_dir.parent
        return exe_dir

    return Path(__file__).resolve().parent.parent


def resolve_bundle_dir() -> Path:
    """Resolve o diretório interno de recursos empacotados no executável (`sys._MEIPASS`) ou `resolve_base_dir()`."""
    if is_frozen_exe() and hasattr(sys, "_MEIPASS"):
        return Path(getattr(sys, "_MEIPASS")).resolve()
    return resolve_base_dir()


def get_version_info() -> Dict[str, Any]:
    """Retorna metadados completos de versão e ambiente de execução para API, UI e Caixa-Preta."""
    base_dir = resolve_base_dir()
    exe_path = Path(sys.executable).resolve()
    return {
        "app_name": APP_NAME,
        "version": APP_VERSION,
        "build_date": BUILD_DATE,
        "runtime_mode": get_runtime_mode(),
        "runtime_mode_label": get_runtime_mode_label(),
        "is_frozen_exe": is_frozen_exe(),
        "executable_path": str(exe_path),
        "executable_name": exe_path.name,
        "base_dir": str(base_dir),
    }
