# Behaviour Spec 0016: Enquadramento em Engenharia em Loop Fechado (Onda 1)

## Exemplo Concreto de Uso (Aprovado pelo Humano)
```python
from pathlib import Path
from tools.governance_ast_policy import (
    audit_source_ast,
    audit_test_source_ast,
    is_artifact_stale,
)

# 1. Auditoria AST pura (zero I/O) em código de produção
prod_errors = audit_source_ast(
    rel_path="backend/services/exemplo.py",
    source_text="# Role: policy\nimport pathlib\ndef f():\n    try:\n        return 1\n    except ValueError:\n        pass\n",
)
assert len(prod_errors) == 2  # import proibido em policy + except silencioso

# 2. Auditoria AST pura em testes (proíbe pytest.skip / xfail)
test_errors = audit_test_source_ast(
    rel_path="backend/tests/test_exemplo.py",
    source_text="import pytest\ndef test_x():\n    pytest.skip('motivo')\n",
)
assert len(test_errors) == 1

# 3. Detecção determinística de artefato defasado por mtime
assert is_artifact_stale(artifact_mtime=100.0, newest_source_mtime=150.0) is True
assert is_artifact_stale(artifact_mtime=200.0, newest_source_mtime=150.0) is False
```

## Cenários Observáveis (Casos Antes da Aceitação)

### Cenário 1: Detecção AST de `except` Silencioso em Produção
- **Dado (Given):** Um módulo de produção contendo `except OSError: pass` ou `except Exception: return None` sem logging nem tratamento observável.
- **Quando (When):** `audit_source_ast(rel_path, source_text)` é executado.
- **Então (Then):** Retorna lista não-vazia identificando arquivo, linha e o padrão proibido (`except silencioso`).

### Cenário 2: Detecção AST de Import de I/O ou `open()` em `policy`/`value`
- **Dado (Given):** Um módulo com `# Role: policy` ou `# Role: value` importando `pathlib`, `os`, `sqlite3` ou chamando `open()`.
- **Quando (When):** `audit_source_ast(rel_path, source_text)` é executado.
- **Então (Then):** Retorna erro explícito citando o papel puro e o símbolo/módulo de I/O proibido.

### Cenário 3: Bloqueio de `pytest.skip` e `pytest.xfail` em Testes
- **Dado (Given):** Um arquivo `backend/tests/test_*.py` chamando `pytest.skip(...)`, `pytest.xfail(...)` ou decorado com `@pytest.mark.skip` / `@pytest.mark.xfail`.
- **Quando (When):** `audit_test_source_ast(rel_path, source_text)` é executado.
- **Então (Then):** Retorna erro explícito bloqueando o pulo de teste.

### Cenário 4: Detecção de Artefato Defasado (`--if-stale`) por `mtime`
- **Dado (Given):** Um artefato ausente (`artifact_mtime=None`) ou com `artifact_mtime < newest_source_mtime`, versus um artefato atualizado (`artifact_mtime >= newest_source_mtime`).
- **Quando (When):** `is_artifact_stale(artifact_mtime, newest_source_mtime)` é avaliado.
- **Então (Then):** Retorna `True` quando ausente ou defasado e `False` quando atualizado.

### Cenário 5: Repositório Real 100% Limpo nos Novos Gates e Catraca Apertada
- **Dado (Given):** O repositório completo do Echosphere Studio após a limpeza dos 15 `except` silenciosos, do `pytest.skip` e da allowlist legada.
- **Quando (When):** `run_all_governance_checks(PROJECT_ROOT)` é executado.
- **Então (Then):** Retorna `(True, [])`, `agent_telemetry.py` e `fx_presets_dialog.py` não constam em `LEGACY_RATCHET_CEILING`, e todas as entradas legadas têm teto exato igual ao seu número atual de linhas (sem folga).
