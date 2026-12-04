# Tech Spec 0016: Enquadramento em Engenharia em Loop Fechado (Onda 1)

## 1. Decisões Técnicas Congeladas
- **Decided:** Separar a lógica pura de análise AST e comparação de `mtime` em `tools/governance_ast_policy.py` (`# Role: policy`, zero I/O, `<= 250` linhas), reclassificando `tools/governance_rules.py` para `# Role: adapter` (responsável por percorrer o disco e delegar para `governance_ast_policy`).
- **Decided:** `tools/dev.py build --if-stale` usa `check_build_staleness(ROOT_DIR)` (baseado em `is_artifact_stale`) comparando `EchosphereStudio.exe` com os arquivos de `main_wx.py`, `EchosphereStudio.spec`, `VERSION`, `backend/` (excluindo `tests/`) e `ui_wx/`. Com `--check-only`, apenas reporta o status sem recompilar; sem `--check-only` e com `--if-stale`, invoca `build_exe.py` quando defasado.
- **Decided:** Os 15 `except` silenciosos em produção passam a registrar diagnóstico estruturado via `logging.getLogger(__name__).warning(...)` (ou `debug(...)` para falhas esperadas de socket IPC offline no `engine_bridge.py` e conversão de inteiro em `voice_profile.py`, substituindo `try/except ValueError: pass` em `voice_profile.py` por verificação determinística ou fallback explícito sem `pass` solto).
- **Decided:** Em `backend/tests/test_challenger_m4_2_bundle_hygiene.py`, `test_pyinstaller_package_toc_and_excludes` substitui `pytest.skip` por asserção direta da existência de `PKG-00.toc` (já que o teste seguinte já exige `EchosphereStudio.exe` compilado na raiz).
- **Decided:** Atualizar `docs/ARCHITECTURE.md`, `tools/dev.py` (`REQUIRED_SPECS`), `backend/tests/test_manual_sync.py` e `EchosphereStudio.spec` (se aplicável a módulos empacotados) para refletir 100% da nova estrutura.

## 2. Mapa de Módulos e Papéis (Proibido `utils`/`helpers`, Teto <= 250 linhas)

| Arquivo / Classe | Papel (`Role`) | Responsabilidade Única | Colaboradores Permitidos |
| :--- | :--- | :--- | :--- |
| `tools/governance_ast_policy.py` | `policy` | Análise AST pura de pureza de `Role`, `except` silencioso, `pytest.skip` e `is_artifact_stale` | `ast`, `re`, `typing` (zero I/O) |
| `tools/governance_rules.py` | `adapter` | Varredura de disco do repositório, tabela `LEGACY_RATCHET_CEILING` e despacho para `governance_ast_policy` | `pathlib`, `tools/governance_ast_policy.py` |
| `tools/dev.py` | `controller` | CLI único `doctor`, `build --if-stale [--check-only]` e `check` | `tools/governance_rules.py`, `tools/governance_ast_policy.py` |
| `backend/tests/test_spec0016_governance_hardening.py` | `policy` | Teste literal do Exemplo Concreto e mapeamento 1-para-1 dos 5 cenários da Spec 0016 | `tools/governance_ast_policy.py`, `tools/governance_rules.py` |
