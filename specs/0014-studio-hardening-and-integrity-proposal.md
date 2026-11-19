# Proposal 0014: Blindagem de Integridade, Acessibilidade NVDA, Motor DSP/VST e Roteiro Vivo (4 Ondas)

- **Status:** Accepted
- **Data:** 2026-11-18

## 1. Contexto e Problema (Por quê)
Uma auditoria paralela com 4 frentes independentes (`storage-telemetry`, `ui-nvda`, `dsp-audio`, `script-sfx`) inspecionou integralmente o repositório e os bancos reais (`data/echosphere.db` e `logs/telemetry.db`), identificando **51 achados** agrupados em 4 ondas de risco:

1. **Onda 1 — Integridade de Dados, SQLite, Telemetria e Proteção de Takes:**
   - `_ingest_stray_json_projects` em `backend/services/project_service.py` usa `load_project(slug_cand)` que cai em `LIKE '%...%'` no repositório, podendo apagar arquivos `.echo.json` novos sem importá-los.
   - `import_portable_echopack` em `backend/services/echopack_archive_service.py` invoca `project_service.save_project_model(proj)` inexistente, falha em colisões de ID/slug e omite `VoiceTrack.unaligned_audio_path`.
   - `purge_orphan_takes` em `backend/services/media_consolidator.py` silencia erros de leitura do SQLite (`except Exception: pass`) e prossegue deletando arquivos `.wav` de `assets/audio/` definitivamente; além disso, rotas em `backend/main.py` importam funções inexistentes de `media_consolidator.py` (`ImportError 500`), e a consolidação omite `Scene.custom_ir_path` e grava paths absolutos sem desambiguar a pasta por `project.id`.
   - `hydrate_project_from_cache` em `backend/services/elevenlabs_service.py` sobrescreve takes já editados/gravados ao reabrir projetos e falha no cache-hit quando a fala contém `[tags]`.
   - `_prune_orphan_backups()` em `project_service.py` e `snapshot_repository.py` apaga snapshots `UNDO`/`REDO` durante a rotação de backups (evidenciado em `data/echosphere.db`: 42 backups e 0 snapshots `UNDO`/`REDO`), enquanto `project_serializer.py` converte `Scene.spillover_tail_ms = 0` em `800`.
   - Em telemetria (`agent_telemetry.py`, `telemetry_models.py`, `telemetry_ipc_bridge.py`, `diagnostics_policy.py`, `mcp/telemetry_server/sqlite_repository.py`): `967/967` falas reais do NVDA e os 3 marcadores `F12` têm `nvda_spoken_text` vazio (texto só vai em `details["spoken_text"]`); o mascarador de chaves corrompe palavras comuns como `task_manager` e `disk_space`; `_handle_ipc_command` passa `snapshot_override` inválido para `push_undo`; e a ponte IPC mede `Content-Length` em caracteres após decode UTF-8.

2. **Onda 2 — Acessibilidade NVDA e Usabilidade wxPython:**
   - Armadilhas de `Tab` em listas (`Mixer`, `Configurações`, `Diagnóstico`, `Rack VST`, `Eventos da Cena`), `Backspace` apagando itens em listas, conflito de `Enter` em diálogos multilinha (`GenerateSfxDialog`, `LineVoiceExpressionDialog`) e em `FxChainPresetsDialog`, quebra em `AddSfxFileDialog`, `Shift+Delete` no Roteiro Vivo, Canal 5 (Master Bus) inacessível no Mixer, `VoiceProfileBuilderDialog` travando `active_panel`, lacunas de silêncio cirúrgico/foco/ciclagem `Ctrl+F2/F3` e dessincronias do Manual (`Shift+F1`) / `PANEL_HELP`.

3. **Onda 3 — Motor DSP, Plugins VST 2.4 e Mixagem:**
   - Ponte nativa VST 2.4 (`vst2_native_bridge.py`) nunca executa nenhuma das 34 DLLs locais (interceptadas em `vst_host.py`), zera o canal direito em plugins mono e ignora `initialDelay`; bugs severos em fallbacks DSP (`_pitch_resample`, `gmulti`, `vocalrediso`, `gduckdly`, `gchorus`, `auto_gain_match`); leis de pan divergentes em ±3 dB; Master Bus ignorado em `LINE_ONLY`/`CONTINUOUS`; loops `AMBIENCE`/`MUSIC` recebendo fade antes da repetição; OOM e falta de lookahead em `apply_true_peak_limiter`; crash com buffers mono `(N, 1)`; convolução por cena usando um único `max_dist_pct` e `SceneMixCache` sem teto LRU e no tamanho do episódio inteiro.

4. **Onda 4 — Roteiro Vivo, Coro, ElevenLabs e Parser `/`:**
   - `remove_anchored_sfx` recuando falas pelo cursor em vez do evento e invadindo fala anterior; `_sync_active_track_state` destruindo `VoiceTrack.words` de coros durante Undo/Redo; lacunas de Undo/Redo e limpeza prematura do `redo_stack`; perda de `anchor_word_id` e atributos cirúrgicos na clonagem/exclusão de falas; bugs de regex/NFC/sobreposição/volume no parser `/`; falhas em `api_merge_scenes`/`paste_script`/`insert_script_lines` e políticas de coro/cache.

## 2. Condições de Sucesso (`**Decided**`)

### Onda 1 — Integridade de Dados, SQLite, Telemetria e Proteção de Takes
- **Decided (Ingestão `.echo.json`):** `_ingest_stray_json_projects` deve consultar existência exclusivamente por igualdade exata (`WHERE id = ? OR slug = ?`, proibido fallback `LIKE`). Em qualquer conflito, jamais deletar o arquivo `.echo.json`; mover para `projects/_quarantine_conflicts/` preservando os dados e registrando aviso claro. Só remover da pasta de origem após persistência confirmada de projeto inédito no SQLite.
- **Decided (Importação `.echopack`):** `import_portable_echopack` deve persistir via `project_service.project_repo.save_project` / `project_service.save_project`, alocando novo `id` e `slug` livres quando houver conflito no banco (preservando integralmente ambos os projetos), atualizando `current_project_path` e `last_project`, e preservando `VoiceTrack.unaligned_audio_path` no export e import.
- **Decided (Hidratação de Cache ElevenLabs):** `hydrate_project_from_cache` só preenche falas realmente sem áudio válido; jamais sobrescreve takes já existentes em `assets/audio/`, com `is_recorded=True`, `generation_source == "SEGMENT_SPLICE"` ou qualquer `audio_path` existente no disco. Ao comparar texto com metadados do cache, remover `[tags]` para permitir cache-hit em falas sem áudio que contenham tags.
- **Decided (Limpeza de Takes Órfãos e Consolidação):** `purge_orphan_takes` deve abrir `echosphere.db` com `Path.as_uri() + "?mode=ro"` e `timeout`, abortar imediatamente retornando `ok=False` em qualquer erro de leitura SQLite (proibido `except Exception: pass`), incluir `Scene.custom_ir_path` na varredura de referências, e mover arquivos órfãos para `assets/audio/_trash_orphans/<timestamp>/` em vez de `unlink()` definitivo imediato. Corrigir o `ImportError` em `backend/main.py` instanciando `MediaConsolidator(state.base_dir)`, gravar paths relativos e desambiguar a pasta consolidada incluindo `project.id`.
- **Decided (Snapshots `UNDO`/`REDO` e Serialização):** `prune_orphan_backups` deve receber `valid_project_ids`, atuar estritamente sobre `kind = 'BACKUP'` e nunca remover `UNDO`/`REDO` ou backups válidos quando o título/slug mudar. Em `project_serializer.py`, preservar `spillover_tail_ms = 0` (`is None`), validar campos extras via modelos Pydantic e filtrar chaves desconhecidas em `stems_json`.
- **Decided (Telemetria, Caixa-Preta e IPC MCP):** Popular `evt.nvda_spoken_text` em `record_event` via `details["spoken_text"]` quando vazio, com fallback em `flag_user_bug` e `get_agent_summary`, e correlacionar `KEY_PRESS` + `SCREEN_READER_OUTPUT` em janela curta em `diagnostics_policy.py`. Corrigir `mask_api_key_str` com lookbehind `(?<![a-zA-Z0-9])`. Corrigir `TypeError` em `_handle_ipc_command` suportando `snapshot_override` em `AppState.push_undo`. Corrigir `telemetry_ipc_bridge.py` (`Content-Length` em bytes UTF-8, HTTP 404, detecção de porta ocupada), `mcp/telemetry_server/sqlite_repository.py` (não criar DB em modo read-only), `json_to_sqlite_migrator.py` (não sobrescrever projeto mais novo no SQLite) e `app_kv_repository.py` (deduplicar presets).

### Onda 2 — Acessibilidade NVDA e Fluxo de Teclado
- **Decided (Navegação `Tab`):** Liberar `Tab`/`Shift+Tab` para percorrer todos os controles internos de painéis e diálogos, mantendo `Tab` para saltar entre efeitos ancorados exclusivamente no Roteiro Vivo (`Alt+1`).
- **Decided (Exclusões e Campos Multilinha):** Restringir exclusões em listas apenas à tecla `Delete` (proibido apagar itens com `Backspace`). Em diálogos com campos `TE_MULTILINE` (`GenerateSfxDialog`, `LineVoiceExpressionDialog`), padronizar `Enter` para quebra de linha e `Ctrl+Enter` para confirmar/gerar, com anúncios NVDA alinhados.
- **Decided (Correções Críticas UI/NVDA):** Corrigir `AddSfxFileDialog` (`delay_ms=30` vs lambda), `Shift+Delete` no Roteiro Vivo, Canal 5 (Master Bus) no Mixer, restauração de `active_panel` em `VoiceProfileBuilderDialog`, `Enter` em `FxChainPresetsDialog`, `EVT_CLOSE` + `schedule_safe_focus(origin_control)`, silêncio cirúrgico no Smart Ducking e limites, `Ctrl+F2/F3` em Design/Comunidade, *type-ahead* `NFKD` + `PageUp/Down` em checklists e sincronia completa do Manual (`Shift+F1`) e `PANEL_HELP`.

### Onda 3 — Motor DSP, Plugins VST 2.4 e Mixagem
- **Decided (VST 2.4 Primário no Windows):** Corrigir `Vst2NativeBridge` (`numOutputs == 1`, compensação de latência `initialDelay`/PDC, lock thread-safe e callbacks de sample rate/block size) e priorizar as 34 DLLs locais quando disponíveis no Windows, mantendo o DSP Python corrigido como fallback automático em ambiente headless/sem DLL.
- **Decided (Referência Sonora e Pan):** Padronizar lei de pan igual-potência (`-3 dB` no centro, sem boost > 0 dB nas bordas) em todo o motor, ativar o estágio Master Bus também em `LINE_ONLY` e `CONTINUOUS`, e desabilitar `auto_gain_match` por padrão em gates, filtros de distância/oclusão e plugins espaciais.
- **Decided (Convolução por Fala e `SceneMixCache`):** Aplicar envio wet/dry da convolução IR individualmente por fala segundo sua distância (eliminando contaminação por `max_dist_pct`), migrar `SceneMixCache` para buffers locais no tamanho de cada cena com limite de memória LRU, eliminar OOM de `apply_true_peak_limiter` (processamento em blocos + lookahead), blindar arrays mono `(N, 1)`, aplicar fades após repetição em loops `AMBIENCE`/`MUSIC` respeitando `music_bridge`, e corrigir os fallbacks DSP críticos.

### Onda 4 — Roteiro Vivo, Coro, ElevenLabs e Parser `/`
- **Decided (Exclusão de Falas e Pre-Roll):** Ao apagar uma fala, realocar automaticamente `AMBIENCE` e `MUSIC` ancorados nela para a fala seguinte (ou anterior se for a última da cena), removendo apenas `SFX` pontuais daquela fala; ao remover/recuar Pre-Roll, limitar o recuo para jamais invadir `prev_ln.end_ms`.
- **Decided (Sincronia, Coro, Parser e Undo):** Corrigir resolução do evento em `remove_anchored_sfx`, `_sync_active_track_state` em coros/Undo, lacunas e ordem de limpeza do `redo_stack`, preservação de `anchor_word_id` e campos cirúrgicos na clonagem/regeneração, parser `/` (`porta-2s.wav`, NFC/NFD, `/sobrepor fala`, `/volume`, `/trocar voz`), `api_merge_scenes`/`paste_script`/`insert_script_lines`, e políticas de coro e cache do `SfxLibrarianService`.

## 3. Não-Objetivos (Out of Scope)
- Reescrever a interface em outro toolkit que não `wxPython` nativo ou introduzir servidor externo de banco de dados.
- Alterar a topologia **Dual-SQLite** (`data/echosphere.db` + `logs/telemetry.db`).
- Excluir arquivos do Google Drive ou de pastas de áudio do usuário fora da lixeira temporária segura.

## 4. Alternativas Rejeitadas (`Rejected`)
- **Rejected:** Apagar órfãos definitivamente com `unlink()` imediato ou ignorar falhas SQLite na limpeza — risco comprovado de perda irreversível de takes.
- **Rejected:** Sobrescrever projetos existentes no import de `.echopack` ou ingestão `.echo.json` — risco de destruição silenciosa de trabalho em andamento.
- **Rejected:** Manter `Tab` capturado dentro de listas em `Alt+2`/`Alt+4`/Mixer/Configurações — cria armadilha de teclado inacessível para leitores de tela.
- **Rejected:** Manter `Backspace` apagando registros em listas e `Enter` submetendo campos multilinha — causa exclusões acidentais e frustração na digitação de prompts.
- **Rejected:** Manter fallback Python como motor exclusivo ignorando as 34 DLLs VST 2.4 — desperdiça o catálogo nativo instalado em `assets/plugins/`.
- **Rejected:** Manter convolução única por `max_dist_pct` na cena inteira ou `Master Bus` desligado no preview — distorce a referência acústica de proximidade e exportação.
