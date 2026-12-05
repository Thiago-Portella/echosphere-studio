<!-- Context: project-intelligence | Priority: high | Version: 1.0 | Updated: 2026-12-05 -->
# Project Intelligence — Echosphere Studio

## 1. Domínio e Propósito
- **Produto:** Estúdio nativo desktop de direção, edição, sonoplastia, voz neural (ElevenLabs) e mixagem de áudio-dramas e podcasts narrativos, desenhado *NVDA-first* para operação 100% por teclado com latência `< 5 ms`.
- **Versão Atual:** `1.18.20` (`VERSION` / `backend/version.py`), empacotado em executável único `EchosphereStudio.exe` via PyInstaller (`build_exe.py`, `EchosphereStudio.spec`).
- **Qualidade & Suíte:** `1421` testes automatizados em `147` arquivos (`tools/dev.py check`).
- **Stack:** Python 100%, `wxPython` (controles Win32 nativos, zero navegador/buffer virtual), ponte direta `assets/bin/nvdaControllerClient64.dll` (`ui_wx/nvda_speaker.py`), motor DSP `float32` (`numpy`/`scipy`/`soundfile`/`sounddevice`), `FastAPI` em background (`127.0.0.1:8765`), Dual-SQLite `WAL` e servidor MCP de telemetria (`mcp/telemetry_server/`).

## 2. Arquitetura em 4 Camadas (`Role:`)
1. **Controllers (`main_wx.py`, `ui_wx/`, `backend/main.py`, `backend/routes/`, `tools/dev.py`):** Capturam `EVT_CHAR_HOOK` global, gerenciam as 4 abas (`Roteiro Vivo`, `Mixer`, `Rack VST`, `Configurações`) + `SceneEventsManagerDialog` unificado (`E`/`Alt+2`), invocam o `AppState` in-process via `StudioController` e expõem rotas HTTP locais.
2. **Services (`backend/services/`, `backend/engine/audio_engine.py`, `backend/engine/export_service.py`, `backend/engine/vst_host.py`, `backend/engine/playback_streamer.py`):** Orquestram projetos, síntese ElevenLabs com cache SHA-256 e timestamps, inspeção direta de SFX em memória, mixagem/streaming progressivo, exportação multi-stems/LUFS, consolidação de mídia e Caixa-Preta.
3. **Domain & Policies (`backend/models/project.py`, `backend/engine/*_policy.py`, `backend/storage/project_serializer.py`, `backend/services/*_policy.py`, `tools/governance_ast_policy.py`):** Entidades (`ProjectModel`, `Act`, `Scene`, `DialogueLine`, `VoiceTrack`, `WordToken`, `AnchoredEvent`) e políticas puras determinísticas sem I/O (`datetime`/`time` proibidos em `# Role: policy`).
4. **Adapters (`backend/storage/*.py`, `ui_wx/nvda_speaker.py`, `ui_wx/focus_guard.py`, `backend/engine/lru_wav_cache.py`, `backend/engine/vst2_native_bridge.py`, `backend/services/dpapi_vault.py`, `backend/services/telemetry_sqlite_store.py`, `mcp/telemetry_server/`):** I/O real em **Dual-SQLite WAL** (`data/echosphere.db` e `logs/telemetry.db`), stream persistente PortAudio, cofre DPAPI e DLLs locais (`assets/plugins/` — 60 plugins: 23 GVST, 11 ReaPlugs, 21 Nyquist e nativos).

## 3. Pipeline de Áudio e Persistência
- **Hierarquia DSP em 4 Níveis:** `DialogueLine/VoiceTrack` (e `AnchoredEvent`) -> `VoiceCastMember` -> 4 `StemBusConfig` (`VOICES`, `SFX`, `AMBIENCE`, `MUSIC`) -> `ProjectModel.master_fx_chain`.
- **Playback Interativo vs Offline:** Playback usa `PlaybackWindowStreamer` (2,5s iniciais + chunks de 4s canceláveis por geração) + `realtime_limiter_policy` `O(N)` sem `resample_poly`; exportação/Pré-Voo usa ITU-R BS.1770-4 + `true_peak_limiter_policy` 4x em blocos.
- **Dual-SQLite WAL (`foreign_keys=ON`):** `data/echosphere.db` (11 tabelas: projetos, elenco, atos, cenas, falas, eventos, backups/Undo-Redo, configs, presets FX, rascunhos UI, metadados de cache TTS) e `logs/telemetry.db` (Caixa-Preta / MCP).

## 4. Comandos Canônicos de Verificação e Build
- **Diagnóstico de saúde (DBs, specs, artefatos):** `python tools/dev.py doctor` (`--fix` faz checkpoint WAL e limpa resíduos).
- **Instrumento de voo único (governança + suíte completa):** `python tools/dev.py check`
- **Cobertura paralela:** `python tools/dev.py cov`
- **Verificação / Build incremental do `.exe`:** `python tools/dev.py build --if-stale --check-only` / `python build_exe.py --bump patch`

## Codebase References
- `main_wx.py` — ponto de entrada desktop wxPython + FastAPI em background
- `ui_wx/main_frame.py` — janela principal, `EVT_CHAR_HOOK` global e roteamento de painéis
- `ui_wx/controller.py` — `StudioController` in-process conectado a `backend.main.state`
- `ui_wx/nvda_speaker.py` — ponte direta para `assets/bin/nvdaControllerClient64.dll`
- `ui_wx/focus_guard.py` — foco assíncrono seguro (`schedule_safe_focus` / `is_window_alive`)
- `ui_wx/panels/script_panel.py` — Painel 1: Roteiro Vivo, seleção em 2 níveis e direção
- `ui_wx/panels/mixer_panel.py` — Painel 2: Mixer de 4 camadas, Solo/Mute e Auto-Ducking
- `ui_wx/panels/vst_rack_panel.py` — Painel 3: Rack VST/DSP multi-alvo (5 abas semânticas)
- `ui_wx/panels/settings_panel.py` — Painel 4: Dispositivos, tema, auto-save, ElevenLabs e backups
- `ui_wx/dialogs/scene_events_dialog.py` — Gerenciador unificado de SFX da cena (`E` / `Alt+2`)
- `ui_wx/dialogs/voice_catalog_dialog.py` — Catálogo de vozes, favoritos, comunidade e Voice Design
- `backend/main.py` — fachada FastAPI e `AppState` central
- `backend/version.py` — fonte única de `APP_VERSION` (`VERSION`) e resolução de diretórios
- `backend/models/project.py` — entidades Pydantic e invariantes do roteiro
- `backend/engine/audio_engine.py` — fachada do motor de áudio e stream PortAudio persistente
- `backend/engine/playback_streamer.py` — streaming progressivo cancelável em chunks
- `backend/engine/vst_host.py` — catálogo local dos 60 plugins e processamento `float32`
- `backend/engine/export_service.py` — renderização multi-escopo, 4 stems, LUFS e legendas
- `backend/storage/sqlite_connection.py` — schema SQLite WAL (11 tabelas) de `data/echosphere.db`
- `backend/storage/project_repository.py` — CRUD transacional e busca exata de projetos
- `backend/storage/snapshot_repository.py` — backups rotativos e Undo/Redo incremental
- `backend/storage/async_persistence_worker.py` — auto-save e Undo com debounce `350ms` + `flush()`
- `backend/services/project_service.py` — ciclo de vida de projetos, conflitos e `.echo.json`
- `backend/services/elevenlabs_service.py` — TTS neural com cache SHA-256, timestamps e SFX IA
- `backend/services/sfx_librarian.py` — inspeção DSP sob demanda em memória (zero DB de SFX)
- `backend/services/command_parser.py` — parser natural da Paleta `/` normalizado em `NFKD`
- `backend/services/agent_telemetry.py` — Caixa-Preta com mascaramento de segredos
- `backend/services/telemetry_sqlite_store.py` — persistência WAL em `logs/telemetry.db`
- `mcp/telemetry_server/server.py` — servidor FastMCP STDIO (12 tools, 5 resources, 4 prompts)
- `tools/dev.py` — CLI único de governança (`doctor`, `build`, `check`, `cov`)
- `tools/governance_rules.py` — varredura de `Role:`, teto de linhas e higiene de arquitetura
- `tools/governance_ast_policy.py` — análise AST pura de pureza, `except` silencioso e frescor
- `docs/ARCHITECTURE.md` — diagrama acessível e tabela canônica `"Onde vive"`
- `EchosphereStudio.spec` — especificação PyInstaller e lista de `hiddenimports`
