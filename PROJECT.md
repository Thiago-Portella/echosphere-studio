# Project: Echosphere Studio v1.1.0 Evolution

## Architecture
Echosphere Studio is a 100% Python native desktop audio drama DAW and direction environment built with wxPython Win32 controls, NVDA screen reader integration via `assets/bin/nvdaControllerClient64.dll` (<5ms latency, surgical silence, zero virtual buffer), in-process state management (`StudioController`), float32 DSP audio engine with 60 local VST/Nyquist plugins, and background FastAPI server (`127.0.0.1:8765`).

### Data Flow & Processing Pipeline
1. **Script & Scenes**: `ProjectModel` -> `Act` -> `Scene` -> `DialogueLine` -> `VoiceTrack` / `WordToken`.
2. **4-Level Hierarchical DSP**:
   - Level 1: `DialogueLine.fx_chain` / `VoiceTrack.fx_chain` (take/fala).
   - Level 2: `VoiceCastMember.fx_chain` (personagem).
   - Level 3: `StemBusConfig.fx_chain` (4 barramentos: `VOICES`, `SFX`, `AMBIENCE`, `MUSIC`).
   - Level 4: `ProjectModel.master_fx_chain` (mixagem master).
3. **Dramatic Audio Timeline & Events**:
   - `AnchoredEvent`: `offset_ms`, `sync_point_ms`, `fade_in_ms`, `fade_out_ms`, `end_anchor_word_id`, `end_line_id`.
   - Event timeline window resolved with start anchor and end anchor, applying cosine fade-in/out envelopes and scene crossfades (`scene.crossfade_ms`).
4. **Export & Mastering Engine**:
   - Multi-scope rendering (Whole story, current scene, all scenes separate, active selection).
   - Multi-delivery stems (Master stereo, 4 stems, character isolated tracks).
   - Multi-format encoding via `soundfile` (WAV 24-bit/Float32, FLAC, MP3).
   - Exact ITU-R BS.1770-4 K-weighting LUFS normalization & 4x oversampled True-Peak limiter (-16 Podcast, -14 Streaming, -23 Broadcast, Bypass).
   - Synchronized subtitles (.srt, .vtt) & script (.txt) generation.
5. **Fast Unified Search & Direct Navigation**:
   - Search across Text, Characters, Instruction Tags `[...]`, Comments `//`.
   - Result jumping, cyclic navigation (`F3` next, `Shift+F3` prev), character batch selection, direct jump (`Ctrl+G`).
6. **AI SFX Generation (ElevenLabs Sound Effects)**:
   - PT->EN acoustic studio translation/adaptation.
   - Immutable SHA-256 caching in `assets/elevenlabs_sfx_cache/<hash>.wav`.
   - Offline procedural audio fallback for testing and quota protection.
   - Auto-save to `assets/sfx_library/Gerados_ElevenLabs/` with on-demand in-memory DSP inspection (Spec 0007, no SQLite catalog).

## Code Layout
- `backend/models/project.py`: Pydantic data models (`AnchoredEvent`, `ProjectModel`, `StemBusConfig`, `DialogueLine`, `VoiceCastMember`).
- `backend/engine/dsp_analyzer.py`: ITU-R BS.1770-4 LUFS measurement & True-Peak limiter.
- `backend/engine/export_service.py` & `backend/engine/audio_engine.py`: Audio export, stem splitting, 4-level DSP hierarchy, timeline resolution with end anchor.
- `backend/services/elevenlabs_service.py`: ElevenLabs Sound Effects API, prompt translation, SHA-256 caching.
- `backend/services/sfx_librarian.py`: Direct in-memory DSP audio inspector (`inspect_audio_file`, `resolve_sfx_reference`) and built-in stem resolver (no SQLite catalog).
- `backend/main.py`: FastAPI endpoints for export, VST multi-target, SFX generation, telemetry logging.
- `ui_wx/main_frame.py` & `ui_wx/controller.py`: Main window, menus, `EVT_CHAR_HOOK` shortcuts, controller bridges.
- `ui_wx/panels/script_panel.py`: Script timeline, `Alt+E` exit point, `Ctrl+F`, `F3`/`Shift+F3`, `Ctrl+G`, VST rack shortcuts.
- `ui_wx/panels/vst_rack_panel.py`: 4-level target selector (`L`/`Shift+L`/`Ctrl+L`), DSP parameter management.
- `ui_wx/dialogs/add_sfx_file_dialog.py`: `AddSfxFileDialog` (`A`/`Insert` inside `SceneEventsManagerDialog`) for direct file/stem anchoring and contextual audition.
- `ui_wx/dialogs/export_dialog.py`: `ExportProjectDialog` (`Ctrl+E`, `/exportar`).
- `ui_wx/dialogs/unified_search_dialog.py`: Unified search dialog (`Ctrl+F`).
- `ui_wx/dialogs/jump_dialog.py`: Direct jump dialog (`Ctrl+G`).
- `ui_wx/dialogs/generate_sfx_dialog.py`: AI SFX generation dialog.
- `ui_wx/dialogs/scene_events_dialog.py`: Anchored events manager with `I` (fade-in), `F` (fade-out), `T` (exit point).
- `ui_wx/dialogs/command_palette_dialog.py`: Command palette (`/`) with `/exportar`, `/parar musica`, `/parar ambiente`, `/gerar sfx`.
- `backend/tests/`: Automated pytest test suite covering all 5 features, accessibility, disk hygiene, and telemetry.
- `build_exe.py` & `EchosphereStudio.spec`: PyInstaller build script and configuration for SemVer minor bump to v1.1.0.

## Feature Inventory
| # | Feature | Description | Milestone | Source |
|---|---------|-------------|-----------|--------|
| 1 | ExportProjectDialog UI (Ctrl+E, /exportar) | Diálogo nativo wxPython para exportar áudio com escopos, stems, formatos e LUFS | M2 | Survey |
| 2 | Multi-Scope Export Engine | Exportação por História, Cena Atual, Cenas Separadas e Seleção | M1 | Survey |
| 3 | Multi-Delivery Stems & Character Tracks | Exportação de Master Estéreo, 4 Stems (VOICES, SFX, AMBIENCE, MUSIC) e faixas isoladas por personagem | M1 | Survey |
| 4 | Multi-Format Encoding (WAV 24/Float, FLAC, MP3) | Codificação nativa de estúdio sem dependências externas via soundfile | M1 | Survey |
| 5 | ITU-R BS.1770-4 LUFS Normalization & True-Peak Limiter | Cálculo determinístico de sonoridade (-16, -14, -23 LUFS, Bypass) e limiter True Peak | M1 | Survey |
| 6 | Subtitles & Script Export (.srt, .vtt, .txt) | Geração sincronizada de legendas e arquivo de roteiro na pasta exports/<projeto>/ | M1 | Survey |
| 7 | End Anchor Point (Alt+E, /parar musica, /parar ambiente) | Ponto de saída temporal para música e ambiência ancorado na palavra/fala | M1, M2 | Survey |
| 8 | SceneEventsManagerDialog Shortcuts (I, F, T) | Teclas I (Fade-In ms), F (Fade-Out ms) e T (Ponto de Saída) com feedback NVDA | M2 | Survey |
| 9 | Crossfade & Fade Envelopes in Playback/Export | Aplicação de fade-in/out cosseno e crossfade entre cenas no áudio | M1 | Survey |
| 10 | 4-Level DSP Processing Pipeline | Processamento float32 hierárquico: Fala -> Personagem -> Bus -> Master | M1 | Survey |
| 11 | VstRackPanel Target Selector (L/Shift+L/Ctrl+L) | Seletor expandido para 4 níveis (Busses, Personagens, Falas, Efeitos) | M2 | Survey |
| 12 | Script Timeline VST Navigation Shortcuts | Atalhos Ctrl+Alt+V (Personagem) e Ctrl+Alt+F (Fala) para abrir Rack no alvo | M2 | Survey |
| 13 | Unified Search Dialog (Ctrl+F) | Busca por Texto, Personagem, Tags [...], Comentários // | M2 | Survey |
| 14 | Search Navigation & Cycling (Enter, F3, Shift+F3) | Salto direto no Enter e navegação cíclica contínua no Roteiro Vivo | M2 | Survey |
| 15 | Batch Character Selection | Seleção em lote de todas as falas de um personagem para operações conjuntas | M2 | Survey |
| 16 | Direct Jump Dialog (Ctrl+G) | Salto direto por número ordinal de fala ou tempo em segundos | M2 | Survey |
| 17 | ElevenLabs Sound Effects API Integration | Síntese de SFX via POST /v1/sound-effects com adaptação PT->EN e cache SHA-256 | M1 | Survey |
| 18 | Unified SFX Manager & AI SFX Dialog (E/Alt+2 -> A/Insert, G, V, /gerar sfx) | Adição direta de arquivos, geração por IA sem indexação SQLite e salto para VST_RACK do evento | M2 / Spec 0007 | Survey |
| 19 | Comprehensive Automated Test Suite | Testes unitários e de integração no pytest para as 5 frentes e higiene de disco | M3 | Survey |
| 20 | Telemetry & Secret Masking | Eventos estruturados na Caixa-Preta para todas as novas ações sem vazamento de chaves | M1, M2 | Survey |
| 21 | SemVer Minor Bump & Compilation v1.1.0 | Compilação com build_exe.py --bump minor gerando EchosphereStudio.exe v1.1.0 | M4 | Survey |

## Milestones
| # | Name | Scope | Dependencies | Status |
|---|------|-------|-------------|--------|
| M1 | Backend Core: Export/LUFS, Dramatic Audio, 4-Level DSP & ElevenLabs SFX | Modelos Pydantic, DSP analyzer BS.1770, export service, timeline end anchor, 4-level DSP hierarchy, ElevenLabs SFX service, endpoints FastAPI | none | DONE (33/33 tests passed, Audit CLEAN) |
| M2 | Frontend UI & NVDA Accessibility: Dialogs, Shortcuts & Panels | ExportProjectDialog, UnifiedSearchDialog, JumpDirectDialog, GenerateSfxDialog, SceneEventsManagerDialog I/F/T, ScriptTimelinePanel shortcuts, VstRackPanel 4-level selector | M1 | DONE (58/58 tests passed, Audit CLEAN) |
| M3 | Comprehensive E2E Test Suite & Disk Hygiene | Testes automatizados cobrindo as 5 frentes, normalização LUFS, atalhos, headless wxPython, higiene de disco e telemetria | M1, M2 | DONE (40/40 tests passed, Audit CLEAN) |
| M4 | SemVer Bump, PyInstaller Compilation & v1.1.0 Verification | build_exe.py --bump minor -> 1.1.0, compilação de EchosphereStudio.exe, verificação de versão e testes pós-build | M3 | DONE (EchosphereStudio.exe 69MB v1.1.0 compiled, Audit CLEAN) |

## Interface Contracts

### Backend ↔ Frontend: Export Engine
- `POST /api/export` (ou `controller.export_project(payload)`):
  - Request:
    ```json
    {
      "scope": "ENTIRE_STORY | CURRENT_SCENE | ALL_SCENES_SEPARATE | ACTIVE_SELECTION",
      "delivery": "MASTER_STEREO | FOUR_STEMS | ISOLATED_CHARACTERS",
      "format": "WAV_24 | WAV_FLOAT32 | FLAC | MP3",
      "sample_rate": 44100,
      "lufs_preset": "PODCAST_16 | STREAMING_14 | BROADCAST_23 | BYPASS",
      "subtitles": ["SRT", "VTT", "TXT"],
      "output_dir": "exports/<slug>"
    }
    ```
  - Response:
    ```json
    {
      "success": true,
      "files_created": ["exports/<slug>/master.wav", "exports/<slug>/subtitles.srt"],
      "measured_lufs": -16.02,
      "true_peak_dbtp": -1.05
    }
    ```

### Backend ↔ Frontend: Scene Events Dramatic Control
- `AnchoredEvent.end_anchor_word_id: Optional[str] = None`
- `POST /api/sfx/update-event`:
  - Request: `SfxEventUpdateRequest(event_id=..., fade_in_ms=..., fade_out_ms=..., end_anchor_word_id=...)`
- `POST /api/sfx/set-exit-point`:
  - Request: `{"scene_id": "...", "event_id": "...", "word_id": "..."}`

### Backend ↔ Frontend: VST Rack Multi-Target
- Target descriptor: `{"target_type": "BUS | CHARACTER | LINE | EVENT | MASTER", "target_id": "..."}`
- `GET /api/vst/chain?target_type=...&target_id=...` -> `List[PluginInstance]`
- `POST /api/vst/add`, `POST /api/vst/remove`, `POST /api/vst/reorder`, `POST /api/vst/update-param` aceitam `target_type` e `target_id`.

### Backend ↔ Frontend: ElevenLabs SFX Generation
- `POST /api/sfx/generate`:
  - Request:
    ```json
    {
      "prompt": "passos pesados na madeira",
      "duration_seconds": 3.0,
      "loop": false,
      "layer": "SFX"
    }
    ```
  - Response:
    ```json
    {
      "success": true,
      "asset_id": "sfx-gen-...",
      "name": "passos pesados na madeira",
      "file_path": "G:\\Meu Drive\\coisas do thiago\\midias\\Gerados_ElevenLabs\\passos_pesados_....wav",
      "duration_ms": 3000,
      "cached": false
    }
    ```
