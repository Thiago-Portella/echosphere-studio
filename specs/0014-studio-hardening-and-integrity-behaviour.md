# Behaviour Spec 0014: Blindagem de Integridade, Acessibilidade NVDA, Motor DSP/VST e Roteiro Vivo

## Exemplo Concreto de Uso — Onda 1 (Aprovado pelo Humano)
```python
from pathlib import Path
from backend.services.project_service import ProjectStorageService
from backend.services.media_consolidator import MediaConsolidator
from backend.services.echopack_archive_service import import_portable_echopack

svc = ProjectStorageService(base_dir)
# 1. Ingestão segura: não apaga stray .echo.json em conflito de nome/substring
svc._ingest_stray_json_projects()

# 2. Importação de .echopack colidente cria cópia isolada sem AttributeError
res_pack = import_portable_echopack(Path("episodio.echopack"), base_dir, svc)
assert res_pack["ok"] is True

# 3. Limpeza de órfãos aborta em erro de DB e move órfãos reais para lixeira segura
consolidator = MediaConsolidator(base_dir)
res_purge = consolidator.purge_orphan_takes(active_project=proj)
assert res_purge["ok"] is True
```

## Cenários Observáveis — Onda 1 (Casos Antes da Aceitação)

### Cenário 1: Ingestão `.echo.json` com nome substring de projeto existente
- **Dado (Given):** Existe no SQLite um projeto com slug `"episodio-piloto-final"` e na pasta `projects/` há um arquivo solto inédito `"piloto.echo.json"` com ID próprio.
- **Quando (When):** `ProjectStorageService._ingest_stray_json_projects()` é executado.
- **Então (Then):** A checagem exata (`WHERE id = ? OR slug = ?`) não encontra conflito e importa `"piloto.echo.json"` normalmente no SQLite; se houver conflito exato de `id` ou `slug`, o arquivo não é apagado às cegas e é preservado em `projects/_quarantine_conflicts/`.

### Cenário 2: Importação de pacote `.echopack` e preservação de `unaligned_audio_path`
- **Dado (Given):** Um pacote `.echopack` válido contendo mídia de `VoiceTrack.unaligned_audio_path` e um `project.id` que já existe em `data/echosphere.db`.
- **Quando (When):** `import_portable_echopack(...)` é executado.
- **Então (Then):** Retorna `ok=True` sem `AttributeError`, preserva o projeto antigo intocado, grava a cópia importada com novo `id`/`slug` livre no SQLite, restaura o arquivo de `unaligned_audio_path` e atualiza `current_project_path` e `last_project`.

### Cenário 3: Rotação de backups preserva `UNDO`/`REDO` e `spillover_tail_ms=0`
- **Dado (Given):** Um projeto salvo com snapshots `UNDO` e `REDO` em `project_snapshots`, renomeado para novo título/slug, e com uma cena configurada com `spillover_tail_ms=0`.
- **Quando (When):** O projeto é salvo, `_prune_orphan_backups()` é executado e o projeto é recarregado do SQLite.
- **Então (Then):** Os snapshots `UNDO`/`REDO` permanecem intactos no banco e `scene.spillover_tail_ms == 0` é restaurado exatamente como zero.

### Cenário 4: Hidratação de cache não destrói takes editados e suporta `[tags]`
- **Dado (Given):** Um projeto contém uma fala A cujo `audio_path` aponta para um arquivo existente em `assets/audio/` (ou `is_recorded=True` ou `generation_source == "SEGMENT_SPLICE"`), e uma fala B sem áudio com texto `"[sad] Olá mundo"` cujo áudio neutro correspondente está no cache ElevenLabs.
- **Quando (When):** `hydrate_project_from_cache(project)` é executado.
- **Então (Then):** A fala A permanece 100% intacta (não é revertida para o cache bruto) e a fala B sem áudio é hidratada pelo cache.

### Cenário 5: Consolidação, limpeza segura com lixeira e aborto em falha SQLite
- **Dado (Given):** Existem rotas `/api/projects/consolidate` e `/api/projects/purge-orphans`, um arquivo `.wav` referenciado em `Scene.custom_ir_path` e um arquivo órfão real `take_orfao.wav` em `assets/audio/`.
- **Quando (When):** `purge_orphan_takes` roda com banco válido e, em outro cenário, com banco corrompido/ilegível.
- **Então (Then):** As rotas HTTP não lançam `ImportError`; com banco válido, `custom_ir_path` é preservado e `take_orfao.wav` é movido para `assets/audio/_trash_orphans/<ts>/`; com erro de leitura no SQLite, a limpeza aborta imediatamente (`ok=False`) sem tocar em nenhum arquivo.

### Cenário 6: Telemetria NVDA, sanitizador sem falsos positivos, IPC UTF-8 e MCP read-only
- **Dado (Given):** Um evento `SCREEN_READER_OUTPUT` gravado com `details={"spoken_text": "Cena 1"}`, strings técnicas `"task_manager"` / `"disk_space"` / `"sk_1234567890abcdef"`, e uma chamada IPC com acentos UTF-8 (`"Ação"`).
- **Quando (When):** `AgentTelemetryService.record_event`, `flag_user_bug`, `mask_api_key_str`, `TelemetryIpcBridge`, `diagnostics_policy` e `SqliteTelemetryRepository` são executados.
- **Então (Then):** `evt.nvda_spoken_text == "Cena 1"`, `flag_user_bug` e `get_agent_summary` refletem a fala, `"task_manager"` e `"disk_space"` não são corrompidos enquanto a chave `sk_...` é mascarada, `Content-Length` IPC bate exatamente com os bytes UTF-8, `execute_command` via IPC não levanta `TypeError` em `push_undo`, e `SqliteTelemetryRepository` em modo consulta nunca cria arquivo `.db` inexistente.

## Resumo dos Contratos das Próximas Ondas
- **Onda 2 (UI/NVDA):** `Tab` navega controles em todos os painéis exceto salto de eventos no Roteiro Vivo; `Delete` exclusivo para exclusões em listas; `Enter`/`Ctrl+Enter` padronizado em campos multilinha; Canal 5 acessível no Mixer; foco restaurado via `schedule_safe_focus` com `EVT_CLOSE`.
- **Onda 3 (DSP/VST):** Bridge VST 2.4 funcional para as 34 DLLs locais; pan `-3 dB` consistente; Master Bus em `LINE_ONLY`/`CONTINUOUS`; convolução por distância individual e `SceneMixCache` local com teto LRU; Limiter sem OOM.
- **Onda 4 (Roteiro/Parser):** Realocação automática de `AMBIENCE`/`MUSIC` ao deletar fala; recuo de Pre-Roll limitado sem invasão; preservação de coros em Undo/Redo; parser `/` `NFKD`/NFC sem falsos offsets em nomes de arquivo.
