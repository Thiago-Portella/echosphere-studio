# Role: policy
"""Políticas puras de governança da Engenharia em Loop Fechado (Marlon Engineering OS).

Verifica:
1. Presença de cabeçalho `# Role: <entity|value|policy|port|adapter|service|controller>` nas 10 primeiras linhas.
2. Proibição de gavetas semânticas (`utils.py`, `helpers.py`, `common.py`, `shared.py`, `misc.py`).
3. Teto estrito de 250 linhas para arquivos novos e Catraca (Ratchet) não-crescente para legados.
4. Proibição de comentários arqueológicos de histórico de PR/milestone.
5. Sincronia 100% entre a tabela "Onde vive" em `docs/ARCHITECTURE.md` e os módulos reais no disco.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Set, Tuple

VALID_ROLES: Set[str] = {
    "entity",
    "value",
    "policy",
    "port",
    "adapter",
    "service",
    "controller",
}

FORBIDDEN_STEMS: Set[str] = {"utils", "helpers", "common", "shared", "misc"}

MAX_NEW_FILE_LINES: int = 250

# Catraca congelada (Ratchet) para módulos legados: nenhum pode ultrapassar seu teto histórico;
# apenas diminuir conforme responsabilidades são fatiadas em submódulos <= 250 linhas.
LEGACY_RATCHET_CEILING: Dict[str, int] = {
    "backend/engine/audio_engine.py": 4490,
    "backend/engine/dsp_analyzer.py": 636,
    "backend/engine/export_service.py": 540,
    "backend/engine/vst_host.py": 1295,
    "backend/main.py": 6140,
    "backend/models/project.py": 840,
    "backend/services/agent_telemetry.py": 250,
    "backend/services/command_parser.py": 1805,
    "backend/services/demo_generator.py": 553,
    "backend/services/elevenlabs_service.py": 5305,
    "backend/services/project_service.py": 1160,
    "ui_wx/controller.py": 950,
    "ui_wx/dialogs/command_palette_dialog.py": 336,
    "ui_wx/dialogs/export_dialog.py": 342,
    "ui_wx/dialogs/fx_presets_dialog.py": 310,
    "ui_wx/dialogs/project_dialogs.py": 1045,
    "ui_wx/dialogs/scene_events_dialog.py": 1060,
    "ui_wx/dialogs/scene_manager_dialog.py": 500,
    "ui_wx/dialogs/unified_search_dialog.py": 405,
    "ui_wx/dialogs/voice_catalog_dialog.py": 2495,
    "ui_wx/dialogs/voice_profile_dialog.py": 388,
    "ui_wx/dialogs/voice_tracks_dialog.py": 550,
    "ui_wx/main_frame.py": 740,
    "ui_wx/panels/mixer_panel.py": 423,
    "ui_wx/panels/script_panel.py": 2705,
    "ui_wx/panels/settings_panel.py": 803,
    "ui_wx/panels/vst_rack_panel.py": 987,
    "ui_wx/voice_profile.py": 915,
}

_ROLE_RE = re.compile(r"^\s*(?:#|//)\s*Role:\s*([a-z_]+)\s*$", re.IGNORECASE)
_PR_HISTORY_RE = re.compile(
    r"^\s*#.*(?:\bantes era\b|\bmudou no milestone\b|\bremovido no pr\b|\bchangelog:\b)",
    re.IGNORECASE,
)
_PURE_ROLES: Set[str] = {"policy", "value", "entity"}
_FORBIDDEN_PURE_IMPORTS_RE = re.compile(
    r"^\s*(?:import|from)\s+(soundfile|sqlite3|urllib|httpx|requests|shutil|subprocess|socket)\b"
)
_FORBIDDEN_POLICY_CLOCK_RE = re.compile(r"^\s*(?:import|from)\s+(datetime|time)\b")


def iter_production_py_files(root: Path) -> List[Path]:
    """Lista todos os arquivos `.py` de produção e governança auditados."""
    candidates: List[Path] = []
    for top in ("main_wx.py", "build_exe.py"):
        p = root / top
        if p.exists():
            candidates.append(p)
    for folder in ("backend", "ui_wx", "tools", "mcp"):
        base = root / folder
        if not base.exists():
            continue
        for py in sorted(base.rglob("*.py")):
            if "tests" in py.parts or "__pycache__" in py.parts:
                continue
            candidates.append(py)
    return candidates


def check_roles(root: Path) -> List[str]:
    """Garante que todo arquivo de implementação declare `# Role: <papel>` nas primeiras 10 linhas."""
    errors: List[str] = []
    for py in iter_production_py_files(root):
        rel = py.relative_to(root).as_posix()
        lines = py.read_text(encoding="utf-8", errors="replace").splitlines()[:10]
        found_role = None
        for line in lines:
            m = _ROLE_RE.match(line)
            if m:
                found_role = m.group(1).lower()
                break
        if not found_role:
            errors.append(f"{rel}: cabeçalho '# Role: <role>' ausente nas primeiras 10 linhas.")
        elif found_role not in VALID_ROLES:
            errors.append(f"{rel}: papel inválido '{found_role}' (válidos: {sorted(VALID_ROLES)}).")
    return errors


def check_forbidden_filenames(root: Path) -> List[str]:
    """Bloqueia arquivos genéricos `utils.*`, `helpers.*`, `common.*`, `shared.*`, `misc.*`."""
    errors: List[str] = []
    for py in iter_production_py_files(root):
        stem = py.stem.lower()
        if stem in FORBIDDEN_STEMS:
            rel = py.relative_to(root).as_posix()
            errors.append(f"{rel}: nome de módulo proibido ('{stem}'). Nomeie pela política ou adaptador específico.")
    return errors


def check_line_limits(root: Path) -> List[str]:
    """Impõe teto de 250 linhas para arquivos novos e catraca não-crescente para legados."""
    errors: List[str] = []
    for py in iter_production_py_files(root):
        rel = py.relative_to(root).as_posix()
        count = len(py.read_text(encoding="utf-8", errors="replace").splitlines())
        ceiling = LEGACY_RATCHET_CEILING.get(rel, MAX_NEW_FILE_LINES)
        if count > ceiling:
            kind = "catraca legada" if rel in LEGACY_RATCHET_CEILING else "teto de arquivo novo"
            errors.append(f"{rel}: {count} linhas excede {kind} ({ceiling} linhas). Fatie em submódulos <= 250 linhas.")
    return errors


def check_comment_hygiene(root: Path) -> List[str]:
    """Bloqueia comentários narrativos de histórico de PR/milestone."""
    errors: List[str] = []
    for py in iter_production_py_files(root):
        rel = py.relative_to(root).as_posix()
        for idx, line in enumerate(py.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
            if _PR_HISTORY_RE.match(line):
                errors.append(f"{rel}:{idx}: comentário de histórico de PR proibido: {line.strip()}")
    return errors


def check_architecture_doc(root: Path) -> List[str]:
    """Valida `docs/ARCHITECTURE.md` (Mermaid + lista acessível NVDA + sincronia 100% da tabela 'Onde vive')."""
    arch_path = root / "docs" / "ARCHITECTURE.md"
    if not arch_path.exists():
        return ["docs/ARCHITECTURE.md não encontrado."]

    text = arch_path.read_text(encoding="utf-8", errors="replace")
    errors: List[str] = []
    if "```mermaid" not in text:
        errors.append("docs/ARCHITECTURE.md deve conter diagrama Mermaid.")
    if "Descrição Textual da Arquitetura" not in text:
        errors.append("docs/ARCHITECTURE.md deve conter seção acessível 'Descrição Textual da Arquitetura'.")
    if "## 2. Onde vive" not in text:
        errors.append("docs/ARCHITECTURE.md deve conter a seção '## 2. Onde vive'.")

    # Extrai caminhos listados em `| ... | `caminho/arquivo.py` | ... |`
    listed_paths: Set[str] = set(re.findall(r"\|\s*`([^`]+\.py)`\s*\|", text))
    actual_paths: Set[str] = {
        p.relative_to(root).as_posix()
        for p in iter_production_py_files(root)
        if p.name != "__init__.py"
    }

    missing_in_doc = sorted(actual_paths - listed_paths)
    orphan_in_doc = sorted(listed_paths - actual_paths)
    for m in missing_in_doc:
        errors.append(f"docs/ARCHITECTURE.md ('Onde vive'): módulo real ausente da tabela: {m}")
    for o in orphan_in_doc:
        errors.append(f"docs/ARCHITECTURE.md ('Onde vive'): entrada órfã inexistente no disco: {o}")
    doc_roles = {m.group(1): m.group(2).lower() for m in re.finditer(r"\|\s*`([^`]+\.py)`\s*\|\s*`([a-z_]+)`\s*\|", text)}
    actual_roles: Dict[str, str] = {}
    for py in iter_production_py_files(root):
        if py.name == "__init__.py":
            continue
        rel = py.relative_to(root).as_posix()
        for line in py.read_text(encoding="utf-8", errors="replace").splitlines()[:10]:
            m_r = _ROLE_RE.match(line)
            if m_r:
                actual_roles[rel] = m_r.group(1).lower()
                break
    for rel, d_role in sorted(doc_roles.items()):
        a_role = actual_roles.get(rel)
        if a_role and a_role != d_role:
            errors.append(f"docs/ARCHITECTURE.md ('Onde vive'): papel divergente em {rel} ('{d_role}' != '{a_role}').")
    return errors


def check_role_purity(root: Path) -> List[str]:
    """Bloqueia imports de I/O de disco/rede em módulos declarados como `policy`, `value` ou `entity`."""
    errors: List[str] = []
    for py in iter_production_py_files(root):
        rel = py.relative_to(root).as_posix()
        lines = py.read_text(encoding="utf-8", errors="replace").splitlines()
        role = None
        for line in lines[:10]:
            m = _ROLE_RE.match(line)
            if m:
                role = m.group(1).lower()
                break
        if role not in _PURE_ROLES:
            continue
        for idx, line in enumerate(lines, start=1):
            m_imp = _FORBIDDEN_PURE_IMPORTS_RE.match(line)
            if m_imp:
                errors.append(f"{rel}:{idx}: papel puro '{role}' não pode importar módulo de I/O '{m_imp.group(1)}'.")
            if role == "policy":
                m_clk = _FORBIDDEN_POLICY_CLOCK_RE.match(line)
                if m_clk:
                    errors.append(f"{rel}:{idx}: política pura não pode depender de relógio '{m_clk.group(1)}'.")
    return errors


def run_all_governance_checks(root: Path) -> Tuple[bool, List[str]]:
    """Executa todas as políticas estáticas de governança."""
    all_errors = (
        check_roles(root)
        + check_role_purity(root)
        + check_forbidden_filenames(root)
        + check_line_limits(root)
        + check_comment_hygiene(root)
        + check_architecture_doc(root)
    )
    return len(all_errors) == 0, all_errors
