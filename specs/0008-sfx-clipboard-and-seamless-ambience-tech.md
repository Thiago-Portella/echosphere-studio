# Tech Spec 0008: Arquitetura de Clipboard SFX, Crossfade Entre Camadas e Loop Sem Cliques

- **Status:** Accepted
- **Data:** 2026-11-15

## 1. Decisões Técnicas Congeladas (`**Decided**`)
- **Decided:** A lógica pura de loop contínuo e cálculo de término por transição cruzada na mesma camada vive em `backend/engine/loop_crossfade_policy.py` (`# Role: policy`, `<= 250` linhas), sem imports de I/O, relógio ou áudio em disco.
- **Decided:** A importação segura de arquivos externos colados para `assets/sfx_imported/<stem>_<sha1_8><ext>`, a serialização/desserialização do envelope `"ECHOSPHERE_SFX_EVENT_V1:"` e a clonagem profunda de `AnchoredEvent` vivem em `backend/services/sfx_clipboard_service.py` (`# Role: service`, `<= 250` linhas).
- **Decided:** A integração direta com `wx.TheClipboard` (`wx.FileDataObject` e `wx.TextDataObject`), o roteamento de `Ctrl+C`/`Ctrl+Shift+C`/`Ctrl+V`/`Ctrl+Shift+V` e o seletor multi-fundo de `Alt+E` vivem em `ui_wx/clipboard_sfx_helper.py` (`# Role: adapter`, `<= 250` linhas) para manter `script_panel.py` e `scene_events_dialog.py` abaixo de `LEGACY_RATCHET_CEILING`.
- **Decided:** `MediaConsolidator.purge_orphan_takes` só varre `assets/audio/`, preservando integralmente os arquivos importados em `assets/sfx_imported/`.
- **Decided:** Na mixagem (`AudioEngine.render_full_mix`, `_render_bg_slice_for_window` e `render_audition_in_place`), toda repetição com `loop_scene=True` usa `render_seamless_loop(..., crossfade_ms=200)` em vez de `np.tile`.

## 2. Mapa de Módulos Impactados

| Caminho | Papel (`Role`) | Limite de Linhas | Colaboradores Permitidos |
| :--- | :--- | :--- | :--- |
| `backend/engine/loop_crossfade_policy.py` | `policy` | `<= 250` | `numpy`, `math` |
| `backend/services/sfx_clipboard_service.py` | `service` | `<= 250` | `ProjectModel`, `AudioEngine`, `SfxLibrarianService` |
| `ui_wx/clipboard_sfx_helper.py` | `adapter` | `<= 250` | `wx`, `backend.main`, `CycleDropdownDialog`, `AddSfxFileDialog` |
| `backend/engine/audio_engine.py` | `service` (legado) | `<= 4490` | `loop_crossfade_policy` |
| `backend/main.py` | `controller` (legado) | `<= 6140` | `sfx_clipboard_service`, `AudioEngine`, `AppState` |
| `ui_wx/panels/script_panel.py` | `controller` (legado) | `<= 2705` | `ui_wx/clipboard_sfx_helper.py` |
| `ui_wx/dialogs/add_sfx_file_dialog.py` | `controller` | `<= 250` | `backend.main`, `schedule_safe_focus` |
| `ui_wx/dialogs/scene_events_dialog.py` | `controller` (legado) | `<= 1060` | `ui_wx/clipboard_sfx_helper.py`, `backend.main` |
