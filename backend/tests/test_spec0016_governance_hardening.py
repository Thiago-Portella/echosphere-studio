# Role: policy
"""Testes da Spec 0016: Exemplo Concreto e mapeamento 1-para-1 dos 5 cenários de governança."""

from __future__ import annotations

from pathlib import Path

from tools.governance_ast_policy import (
    audit_source_ast,
    audit_test_source_ast,
    is_artifact_stale,
)
from tools.governance_rules import (
    LEGACY_RATCHET_CEILING,
    run_all_governance_checks,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


def test_concrete_example_from_spec_0016() -> None:
    """Executa literalmente o Exemplo Concreto aprovado na Behaviour Spec 0016."""
    prod_errors = audit_source_ast(
        rel_path="backend/services/exemplo.py",
        source_text=(
            "# Role: policy\n"
            "import pathlib\n"
            "def f():\n"
            "    try:\n"
            "        return 1\n"
            "    except ValueError:\n"
            "        pass\n"
        ),
    )
    assert len(prod_errors) == 2

    test_errors = audit_test_source_ast(
        rel_path="backend/tests/test_exemplo.py",
        source_text="import pytest\ndef test_x():\n    pytest.skip('motivo')\n",
    )
    assert len(test_errors) == 1

    assert is_artifact_stale(artifact_mtime=100.0, newest_source_mtime=150.0) is True
    assert is_artifact_stale(artifact_mtime=200.0, newest_source_mtime=150.0) is False


def test_scenario_1_detects_silent_except_in_production() -> None:
    """Cenário 1: Detecção AST de except silencioso (pass e return None)."""
    src = (
        "# Role: service\n"
        "def a():\n"
        "    try:\n"
        "        return 1\n"
        "    except OSError:\n"
        "        pass\n"
        "def b():\n"
        "    try:\n"
        "        return 2\n"
        "    except Exception:\n"
        "        return None\n"
    )
    errors = audit_source_ast("backend/services/sample.py", src)
    assert len(errors) == 2
    assert any("pass" in err for err in errors)
    assert any("return None" in err for err in errors)


def test_scenario_2_detects_pure_role_io_imports_and_open() -> None:
    """Cenário 2: Detecção AST de imports de I/O ou open() em policy/value."""
    src_policy = (
        "# Role: policy\n"
        "import os\n"
        "from pathlib import Path\n"
        "def load():\n"
        "    return open('x.txt')\n"
    )
    errors = audit_source_ast("backend/engine/bad_policy.py", src_policy)
    assert len(errors) == 3
    assert any("'os'" in err for err in errors)
    assert any("'pathlib'" in err for err in errors)
    assert any("open()" in err for err in errors)


def test_scenario_3_blocks_pytest_skip_and_xfail_in_tests() -> None:
    """Cenário 3: Bloqueio de pytest.skip, pytest.xfail e decoradores equivalentes."""
    src_test = (
        "import pytest\n"
        "@pytest.mark.skip(reason='nao rodar')\n"
        "def test_a():\n"
        "    assert 1 == 1\n"
        "def test_b():\n"
        "    pytest.xfail('falha esperada')\n"
    )
    errors = audit_test_source_ast("backend/tests/test_bad.py", src_test)
    assert len(errors) == 2
    assert any("pytest.mark.skip" in err for err in errors)
    assert any("pytest.xfail" in err for err in errors)


def test_scenario_4_detects_stale_artifact_by_mtime() -> None:
    """Cenário 4: Detecção determinística de artefato ausente, defasado ou atualizado."""
    assert is_artifact_stale(artifact_mtime=None, newest_source_mtime=100.0) is True
    assert is_artifact_stale(artifact_mtime=99.0, newest_source_mtime=100.0) is True
    assert is_artifact_stale(artifact_mtime=100.0, newest_source_mtime=100.0) is False
    assert is_artifact_stale(artifact_mtime=101.0, newest_source_mtime=100.0) is False


def test_scenario_5_repository_passes_hardened_gates_and_tight_ratchet() -> None:
    """Cenário 5: Repositório real passa nos novos gates e catraca legada está limpa e apertada."""
    ok, errors = run_all_governance_checks(PROJECT_ROOT)
    assert ok, "Falhas de governança:\n" + "\n".join(errors)
    assert "backend/services/agent_telemetry.py" not in LEGACY_RATCHET_CEILING
    assert "ui_wx/dialogs/fx_presets_dialog.py" not in LEGACY_RATCHET_CEILING
    for rel, ceiling in LEGACY_RATCHET_CEILING.items():
        actual_lines = len((PROJECT_ROOT / rel).read_text(encoding="utf-8").splitlines())
        assert actual_lines <= ceiling, f"{rel}: {actual_lines} > {ceiling}"
        assert ceiling - actual_lines <= 10, (
            f"Catraca folgada demais em {rel}: atual={actual_lines}, teto={ceiling}"
        )
