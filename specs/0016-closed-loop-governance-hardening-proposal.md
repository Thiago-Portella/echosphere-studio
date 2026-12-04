# Proposal 0016: Enquadramento em Engenharia em Loop Fechado (Onda 1 — Gates, Pureza e Higiene)

- **Status:** Accepted
- **Data:** 2026-11-20

## 1. Contexto e Problema (Por quê)
Embora o repositório já possua verificações básicas de cabeçalho `# Role:`, nomes proibidos e sincronia de `docs/ARCHITECTURE.md`, a auditoria contra o sistema operacional de Engenharia em Loop Fechado revelou lacunas concretas que permitem regressões silenciosas:
1. `tools/dev.py build --if-stale` é um *stub* que não compara o `mtime` real das fontes contra `EchosphereStudio.exe`.
2. `tools/governance_rules.py` declara `# Role: policy`, mas importa `pathlib` e realiza leitura direta de disco (violando a fronteira de pureza de `policy`).
3. O verificador estático não bloqueia `except` silencioso (`pass` / `return None`), `pytest.skip` / `xfail`, nem imports de I/O (`os`, `pathlib`, `io`, `ctypes`, `tempfile`, `glob`) em módulos `policy`/`value`.
4. Existem `15` blocos `except` silenciosos distribuídos em 5 módulos de produção (`dpapi_vault.py`, `voice_favorites_service.py`, `whisper_service.py`, `voice_profile.py`, `engine_bridge.py`) e `1` `pytest.skip` em `test_challenger_m4_2_bundle_hygiene.py`.
5. Dois módulos (`backend/services/agent_telemetry.py` com 250 linhas e `ui_wx/dialogs/fx_presets_dialog.py` com 225 linhas) já atingiram o teto de 250 linhas, mas permanecem listados na catraca legada (`LEGACY_RATCHET_CEILING`).

## 2. Condições de Sucesso
- **Decided:** `tools/governance_rules.py` será reclassificado para `# Role: adapter` (com o núcleo puro de regras AST/texto isolado em `tools/governance_ast_policy.py` com `# Role: policy`, `<= 250` linhas e zero imports de I/O).
- **Decided:** `tools/dev.py build --if-stale` comparará o `mtime` mais recente das fontes de produção (`main_wx.py`, `EchosphereStudio.spec`, `VERSION`, `backend/`, `ui_wx/`) contra `EchosphereStudio.exe`, acionando `build_exe.py` quando defasado e suportando `--check-only` para diagnóstico não-destrutivo.
- **Decided:** O verificador estático em `tools/governance_ast_policy.py` e `tools/dev.py check` bloqueará: (a) qualquer `except` silencioso (`pass` ou `return None` como única instrução), (b) qualquer `pytest.skip` / `pytest.xfail` em `backend/tests/test_*.py`, e (c) qualquer import de I/O (`os`, `sys`, `pathlib`, `io`, `socket`, `sqlite3`, `subprocess`, `shutil`, `urllib`, `httpx`, `requests`, `soundfile`, `ctypes`, `tempfile`, `glob`) ou chamada `open()` em módulos `# Role: policy` ou `# Role: value`.
- **Decided:** Todos os `15` blocos `except` silenciosos de produção serão substituídos por tratamento explícito com registro de diagnóstico (`logging.warning` / `logger.debug` ou fallback determinístico observável) e o `pytest.skip` será substituído por verificação determinística sem pulo.
- **Decided:** `backend/services/agent_telemetry.py` e `ui_wx/dialogs/fx_presets_dialog.py` serão removidos de `LEGACY_RATCHET_CEILING`, reduzindo o passivo de `28` para `26` entradas e apertando o teto histórico de cada arquivo legado para o seu tamanho atual exato (catraca real sem folga artificial).

## 3. Não-Objetivos (Out of Scope)
- Fatiamento dos `26` monolitos legados `> 250` linhas (será executado em ondas dedicadas calibradas `Lote 2` após este endurecimento).
- Recompilação forçada de `EchosphereStudio.exe` durante `tools/dev.py check` quando apenas código de teste for alterado (o `--if-stale` checa exclusivamente fontes de produção).

## 4. Alternativas Rejeitadas (`Rejected`)
- **Rejected:** Manter `tools/governance_rules.py` como `# Role: policy` abrindo exceção para `pathlib` — viola o invariante universal de que nenhum módulo `policy` pode realizar I/O de disco.
- **Rejected:** Usar apenas regex para detectar `except` silencioso e imports proibidos — frágil para comentários inline, blocos multi-linha e aliases de import; análise via `ast` é determinística e imune a falsos negativos.
- **Rejected:** Rodar `build_exe.py` incondicionalmente em todo `tools/dev.py check` — inviabilizaria o ciclo rápido de desenvolvimento; a verificação por `mtime` (`--if-stale`) recompila apenas quando fontes reais mudaram e o `--check-only` permite inspeção instantânea.
