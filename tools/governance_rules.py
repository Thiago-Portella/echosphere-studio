# Role: adapter
"""Adaptador de varredura de disco da Engenharia em Loop Fechado (Marlon Engineering OS).

Percorre o repositório e delega as verificações puras de AST e frescor de artefatos
para `tools/governance_ast_policy.py` (`# Role: policy`).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from tools.governance_ast_policy import (
    audit_source_ast,
    audit_test_source_ast,
    extract_declared_role,
    is_artifact_stale,
)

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

# Catraca congelada (Ratchet) zerada: 100% dos módulos de produção obedecem ao teto de 250 linhas.
LEGACY_RATCHET_CEILING: Dict[str, int] = {}

_ROLE_RE = re.compile(r"^\s*(?:#|//)\s*Role:\s*([a-z_]+)\s*$", re.IGNORECASE)
_PR_HISTORY_RE = re.compile(
    r"^\s*#.*(?:\bantes era\b|\bmudou no milestone\b|\bremovido no pr\b|\bchangelog:\b)",
    re.IGNORECASE,
)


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


def iter_test_py_files(root: Path) -> List[Path]:
    """Lista todos os arquivos de teste automatizado em `backend/tests/`."""
    tests_dir = root / "backend" / "tests"
    if not tests_dir.exists():
        return []
    return sorted(tests_dir.glob("test_*.py"))


def check_roles(root: Path) -> List[str]:
    """Garante que todo arquivo de implementação declare `# Role: <papel>` nas primeiras 10 linhas."""
    errors: List[str] = []
    for py in iter_production_py_files(root):
        rel = py.relative_to(root).as_posix()
        found_role = extract_declared_role(py.read_text(encoding="utf-8", errors="replace"))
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

    listed_paths: Set[str] = set(re.findall(r"\|\s*`([^`]+\.py)`\s*\|", text))
    actual_paths: Set[str] = {
        p.relative_to(root).as_posix()
        for p in iter_production_py_files(root)
        if p.name != "__init__.py"
    }

    for missing in sorted(actual_paths - listed_paths):
        errors.append(f"docs/ARCHITECTURE.md ('Onde vive'): módulo real ausente da tabela: {missing}")
    for orphan in sorted(listed_paths - actual_paths):
        errors.append(f"docs/ARCHITECTURE.md ('Onde vive'): entrada órfã inexistente no disco: {orphan}")

    doc_roles = {
        m.group(1): m.group(2).lower()
        for m in re.finditer(r"\|\s*`([^`]+\.py)`\s*\|\s*`([a-z_]+)`\s*\|", text)
    }
    for py in iter_production_py_files(root):
        if py.name == "__init__.py":
            continue
        rel = py.relative_to(root).as_posix()
        a_role = extract_declared_role(py.read_text(encoding="utf-8", errors="replace"))
        d_role = doc_roles.get(rel)
        if a_role and d_role and a_role != d_role:
            errors.append(f"docs/ARCHITECTURE.md ('Onde vive'): papel divergente em {rel} ('{d_role}' != '{a_role}').")
    return errors


def check_role_purity(root: Path) -> List[str]:
    """Audita pureza de `Role` e ausência de `except` silencioso em produção via AST."""
    errors: List[str] = []
    for py in iter_production_py_files(root):
        rel = py.relative_to(root).as_posix()
        errors.extend(audit_source_ast(rel, py.read_text(encoding="utf-8", errors="replace")))
    return errors


def check_test_hygiene(root: Path) -> List[str]:
    """Bloqueia `pytest.skip` e `pytest.xfail` em toda a suíte de testes via AST."""
    errors: List[str] = []
    for py in iter_test_py_files(root):
        rel = py.relative_to(root).as_posix()
        errors.extend(audit_test_source_ast(rel, py.read_text(encoding="utf-8", errors="replace")))
    return errors


def check_build_staleness(root: Path) -> Tuple[bool, Optional[str]]:
    """Compara o `mtime` mais recente das fontes de produção contra `EchosphereStudio.exe`."""
    exe_path = root / "EchosphereStudio.exe"
    artifact_mtime: Optional[float] = exe_path.stat().st_mtime if exe_path.exists() else None
    source_paths: List[Path] = []
    for top in ("main_wx.py", "EchosphereStudio.spec", "VERSION", "docs/MANUAL.md"):
        p = root / top
        if p.exists():
            source_paths.append(p)
    bin_dir = root / "assets" / "bin"
    if bin_dir.exists():
        for dll in sorted(bin_dir.glob("*.dll")):
            source_paths.append(dll)
    for folder in ("backend", "ui_wx", "mcp"):
        base = root / folder
        if base.exists():
            for py in base.rglob("*.py"):
                if "tests" not in py.parts and "__pycache__" not in py.parts:
                    source_paths.append(py)
    newest_path: Optional[Path] = max(source_paths, key=lambda f: f.stat().st_mtime) if source_paths else None
    newest_mtime: Optional[float] = newest_path.stat().st_mtime if newest_path else None
    stale = is_artifact_stale(artifact_mtime, newest_mtime)
    return stale, (newest_path.relative_to(root).as_posix() if newest_path else None)


def run_all_governance_checks(root: Path) -> Tuple[bool, List[str]]:
    """Executa todas as políticas estáticas de governança em produção e testes."""
    all_errors = (
        check_roles(root)
        + check_role_purity(root)
        + check_test_hygiene(root)
        + check_forbidden_filenames(root)
        + check_line_limits(root)
        + check_comment_hygiene(root)
        + check_architecture_doc(root)
    )
    return len(all_errors) == 0, all_errors
