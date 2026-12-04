# Role: policy
"""Testes de sincronia entre o manual AGENTS.md, docs/ARCHITECTURE.md e o verificador tools/dev.py."""

from __future__ import annotations

from pathlib import Path

from tools.governance_rules import (
    check_architecture_doc,
    check_comment_hygiene,
    check_forbidden_filenames,
    check_line_limits,
    check_roles,
    run_all_governance_checks,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

REQUIRED_GATES_IN_MANUAL = (
    "Role:",
    "250 linhas",
    "utils",
    "Decided",
    "tools/dev.py check",
    "docs/ARCHITECTURE.md",
)


def test_the_checks_are_those_the_agents_manual_requires() -> None:
    agents_md = (PROJECT_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    dev_py = (PROJECT_ROOT / "tools" / "dev.py").read_text(encoding="utf-8")
    gov_py = (PROJECT_ROOT / "tools" / "governance_rules.py").read_text(encoding="utf-8")
    combined_checker = dev_py + "\n" + gov_py

    for token in REQUIRED_GATES_IN_MANUAL:
        assert token in agents_md, f"Token obrigatório ausente do AGENTS.md: {token}"

    for step in (
        "check_roles",
        "check_role_purity",
        "check_test_hygiene",
        "check_build_staleness",
        "check_line_limits",
        "check_forbidden_filenames",
        "check_comment_hygiene",
        "check_architecture_doc",
        "run_all_tests",
    ):
        assert step in combined_checker, f"Etapa de verificação ausente em tools/: {step}"


def test_governance_rules_pass_on_repository() -> None:
    ok, errors = run_all_governance_checks(PROJECT_ROOT)
    assert ok, "Falhas de governança detectadas:\n" + "\n".join(errors)
    assert check_roles(PROJECT_ROOT) == []
    assert check_forbidden_filenames(PROJECT_ROOT) == []
    assert check_line_limits(PROJECT_ROOT) == []
    assert check_comment_hygiene(PROJECT_ROOT) == []
    assert check_architecture_doc(PROJECT_ROOT) == []
