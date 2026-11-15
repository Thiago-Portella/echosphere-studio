# Behaviour Spec 0001: Persistência SQLite Relacional, Migração Automática e Undo/Redo Persistente

## Exemplo Concreto de Uso (Aprovado pelo Humano)
```python
from pathlib import Path
from backend.storage.sqlite_connection import SqliteConnectionManager
from backend.storage.project_repository import SqliteProjectRepository
from backend.storage.snapshot_repository import SqliteSnapshotRepository
from backend.storage.app_kv_repository import SqliteAppKvRepository
from backend.storage.json_to_sqlite_migrator import JsonToSqliteMigrator

conn_mgr = SqliteConnectionManager(Path("data/echosphere.db"))
conn_mgr.ensure_schema()

migrator = JsonToSqliteMigrator(base_dir=Path("."), conn_mgr=conn_mgr)
report = migrator.migrate_all(cleanup_legacy_files=True)
assert report["ok"] is True

proj_repo = SqliteProjectRepository(conn_mgr)
projects = proj_repo.list_projects(active_project_id="proj-conto-do-vento")
loaded_pair = proj_repo.load_project("conto-do-vento")
assert loaded_pair is not None
loaded, loaded_slug = loaded_pair

snap_repo = SqliteSnapshotRepository(conn_mgr)
snap_repo.save_undo_redo_stacks(
    project_id=loaded.id,
    undo_stack=[{"label": "Ajuste de volume", "snapshot": loaded.model_dump()}],
    redo_stack=[],
)
restored_undo, restored_redo = snap_repo.load_undo_redo_stacks(loaded.id)
assert len(restored_undo) == 1
```

## Cenários Observáveis (Casos Antes da Aceitação)

### Cenário 1: Migração Automática e Limpeza de Arquivos `.json` Legados
- **Dado (Given):** Um diretório base contendo projetos em `projects/*.echo.json`, backups em `data/autosave_backups/`, arquivos `data/last_project.json`, `data/sfx_config.json`, `data/elevenlabs_config.json`, `data/fx_chain_presets.json`, `data/ui_drafts.json` e metadados de alinhamento `assets/elevenlabs_cache/*.json` acompanhados de seus `.wav`.
- **Quando (When):** `JsonToSqliteMigrator.migrate_all(cleanup_legacy_files=True)` (ou o startup de `AppState`) é executado.
- **Então (Then):** Todos os projetos, elencos, atos, cenas, falas, eventos ancorados, backups rotativos, configurações, rascunhos, presets VST e metadados de cache da ElevenLabs são gravados em `data/echosphere.db` preservando seus timestamps (`modified_at`) originais; os arquivos `.json` migrados são removidos do disco após verificação de leitura; e 100% dos arquivos `.wav` permanecem intactos.

### Cenário 2: Persistência e Reconstrução Fiel do `ProjectModel` Relacional
- **Dado (Given):** Um `ProjectModel` contendo múltiplos atos, cenas, falas com `WordToken`s, `VoiceTrack`s em coro, `AnchoredEvent`s com `pushed_ripple_ms`, elenco `voice_cast` com `voice_profile` e barramentos `stems` com cadeias de plugins DSP.
- **Quando (When):** `SqliteProjectRepository.save_project(project, slug=...)` é chamado e em seguida `SqliteProjectRepository.load_project(project.id)` é invocado.
- **Então (Then):** O `ProjectModel` carregado das tabelas relacionais (`projects`, `project_cast`, `acts`, `scenes`, `dialogue_lines`, `scene_events`) é estruturalmente idêntico ao projeto salvo, e `list_projects()` retorna a contagem exata de cenas e falas diretamente das colunas indexadas de metadados sem carregar o roteiro completo.

### Cenário 3: Persistência de `Ctrl+Z` / `Ctrl+Y` Entre Sessões e Trocas de Projeto
- **Dado (Given):** O usuário realiza edições em um projeto salvo (gerando entradas em `state.undo_stack`), fecha o projeto ou reinicia o `AppState` e reabre o mesmo projeto.
- **Quando (When):** O usuário aciona `POST /api/project/undo` (`Ctrl+Z`).
- **Então (Then):** A pilha `undo_stack` daquele projeto é restaurada automaticamente da tabela `project_snapshots` do SQLite e reverte a última alteração em `< 5ms`, sincronizando o estado atualizado no banco.

### Cenário 4: Cache de Metadados e Timestamps da ElevenLabs no SQLite
- **Dado (Given):** Um take sintetizado cujo áudio `.wav` está em `assets/elevenlabs_cache/<hash>.wav` e cujos metadados e timestamps de palavras foram salvos em `elevenlabs_cache_meta` no `data/echosphere.db`.
- **Quando (When):** `synthesize_line` ou `hydrate_project_from_cache` consulta o cache para a fala correspondente.
- **Então (Then):** Ocorre `cache_hit = True` lendo os timestamps diretamente da tabela `elevenlabs_cache_meta` em `data/echosphere.db` com custo zero de créditos e sem criar arquivos `.json` soltos em `assets/elevenlabs_cache/`.

### Cenário 5: Exportação e Importação Sob Demanda de `.echo.json`
- **Dado (Given):** Um projeto armazenado no banco `data/echosphere.db` ou um arquivo externo `.echo.json` fornecido para importação/abertura explícita.
- **Quando (When):** O usuário solicita exportar o projeto para um caminho `.echo.json` ou abrir/importar um arquivo `.echo.json` externo.
- **Então (Then):** A exportação gera um arquivo `.echo.json` válido e completo no caminho solicitado, e a importação carrega e persiste o projeto nas tabelas relacionais de `data/echosphere.db`.
