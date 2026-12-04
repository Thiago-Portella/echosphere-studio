# Role: policy
"""Políticas puras de análise AST e frescor de artefatos para governança fechada.

Não realiza qualquer I/O de disco ou rede: recebe apenas strings e carimbos
numéricos de tempo (`mtime`) para garantir testes determinísticos em memória.
"""

from __future__ import annotations

import ast
import re
from typing import List, Optional, Set

_ROLE_RE = re.compile(r"^\s*(?:#|//)\s*Role:\s*([a-z_]+)\s*$", re.IGNORECASE)

PURE_ROLES: Set[str] = {"policy", "value", "entity"}

FORBIDDEN_PURE_IO_MODULES: Set[str] = {
    "ctypes",
    "glob",
    "httpx",
    "io",
    "os",
    "pathlib",
    "requests",
    "shutil",
    "socket",
    "soundfile",
    "sqlite3",
    "subprocess",
    "sys",
    "tempfile",
    "urllib",
}

FORBIDDEN_POLICY_CLOCK_MODULES: Set[str] = {"datetime", "time"}


def extract_declared_role(source_text: str) -> Optional[str]:
    """Extrai o papel `# Role: <papel>` declarado nas 10 primeiras linhas."""
    for line in source_text.splitlines()[:10]:
        match = _ROLE_RE.match(line)
        if match:
            return match.group(1).lower()
    return None


def _is_silent_except_handler(node: ast.ExceptHandler) -> Optional[str]:
    if len(node.body) != 1:
        return None
    stmt = node.body[0]
    if isinstance(stmt, ast.Pass):
        return "except silencioso com 'pass'"
    if (
        isinstance(stmt, ast.Return)
        and isinstance(stmt.value, ast.Constant)
        and stmt.value.value is None
    ):
        return "except silencioso com 'return None'"
    return None


def _check_pure_role_imports(
    rel_path: str, role: str, tree: ast.AST
) -> List[str]:
    errors: List[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if top in FORBIDDEN_PURE_IO_MODULES:
                    errors.append(
                        f"{rel_path}:{node.lineno}: papel puro '{role}' não pode importar módulo de I/O '{top}'."
                    )
                if role == "policy" and top in FORBIDDEN_POLICY_CLOCK_MODULES:
                    errors.append(
                        f"{rel_path}:{node.lineno}: política pura não pode depender de relógio '{top}'."
                    )
        elif isinstance(node, ast.ImportFrom) and node.module:
            top = node.module.split(".")[0]
            if top in FORBIDDEN_PURE_IO_MODULES:
                errors.append(
                    f"{rel_path}:{node.lineno}: papel puro '{role}' não pode importar módulo de I/O '{top}'."
                )
            if role == "policy" and top in FORBIDDEN_POLICY_CLOCK_MODULES:
                errors.append(
                    f"{rel_path}:{node.lineno}: política pura não pode depender de relógio '{top}'."
                )
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id == "open":
                errors.append(
                    f"{rel_path}:{node.lineno}: papel puro '{role}' não pode invocar 'open()'."
                )
    return errors


def audit_source_ast(rel_path: str, source_text: str) -> List[str]:
    """Audita pureza de papéis e ausência de `except` silencioso em código de produção."""
    try:
        tree = ast.parse(source_text, filename=rel_path)
    except SyntaxError as exc:
        return [f"{rel_path}:{exc.lineno or 1}: erro de sintaxe AST: {exc.msg}"]

    errors: List[str] = []
    role = extract_declared_role(source_text)
    if role in PURE_ROLES:
        errors.extend(_check_pure_role_imports(rel_path, role, tree))

    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            reason = _is_silent_except_handler(node)
            if reason:
                errors.append(
                    f"{rel_path}:{node.lineno}: {reason} é proibido; registre diagnóstico ou trate explicitamente."
                )
    return errors


def _match_pytest_skip_or_xfail(node: ast.AST) -> Optional[str]:
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        if node.value.id == "pytest" and node.attr in ("skip", "xfail"):
            return f"pytest.{node.attr}"
    if (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Attribute)
        and isinstance(node.value.value, ast.Name)
        and node.value.value.id == "pytest"
        and node.value.attr == "mark"
        and node.attr in ("skip", "skipif", "xfail")
    ):
        return f"pytest.mark.{node.attr}"
    return None


def audit_test_source_ast(rel_path: str, source_text: str) -> List[str]:
    """Audita código de teste bloqueando `pytest.skip`, `pytest.xfail` e marcadores equivalentes."""
    try:
        tree = ast.parse(source_text, filename=rel_path)
    except SyntaxError as exc:
        return [f"{rel_path}:{exc.lineno or 1}: erro de sintaxe AST em teste: {exc.msg}"]

    errors: List[str] = []
    decorator_calls: Set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            for dec in node.decorator_list:
                if isinstance(dec, ast.Call):
                    decorator_calls.add(id(dec))
                target = dec.func if isinstance(dec, ast.Call) else dec
                hit = _match_pytest_skip_or_xfail(target)
                if hit:
                    errors.append(
                        f"{rel_path}:{dec.lineno}: decorador '@{hit}' é proibido em suítes de teste."
                    )
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and id(node) not in decorator_calls:
            hit = _match_pytest_skip_or_xfail(node.func)
            if hit:
                errors.append(
                    f"{rel_path}:{node.lineno}: '{hit}' é proibido em suítes de teste (anti-reward-hacking)."
                )
    return errors


def is_artifact_stale(
    artifact_mtime: Optional[float],
    newest_source_mtime: Optional[float],
    tolerance_sec: float = 0.001,
) -> bool:
    """Retorna True se o artefato não existir ou estiver mais antigo que a fonte mais recente."""
    if artifact_mtime is None:
        return True
    if newest_source_mtime is None:
        return False
    return (newest_source_mtime - artifact_mtime) > tolerance_sec
