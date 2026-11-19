# Tech Spec 0012: Fonte Única de Verdade em `fx_chain` e Higiene de Atalhos

## 1. Decisões Técnicas Congeladas
- **Decided:** `backend/engine/fx_chain_presets_catalog.py` inclui os 11 presets espaciais de fábrica com `native.acoustic_painter` (mantendo o módulo `<= 250` linhas).
- **Decided:** `apply_vst_chain_preset` em `backend/main.py` preserva `auto_gain_match=False` para `native.acoustic_painter` e sincroniza `fx_chain` / `spatial_preset` em `active_line` e suas `voice_tracks` quando `target_type == "LINE"`.
- **Decided:** Na renderização de voz em `AudioEngine`, `resolve_effective_spatial_preset` usa apenas `CENTER_CLOSE` quando não há `native.acoustic_painter` na `fx_chain` (materiais legados com `spatial_preset != CENTER_CLOSE` e `fx_chain == []` são materializados como `PluginInstance` visível na abertura ou migrados no banco).
- **Decided:** Os handlers de teclado em `ui_wx/main_frame.py`, `ui_wx/panels/script_panel.py`, `ui_wx/panels/vst_rack_panel.py` e `ui_wx/panels/mixer_panel.py` respondem apenas ao atalho único canônico de cada ação, e `ui_wx/controller.py`, `ui_wx/manual_topics_*.py` e `AGENTS.md` refletem exatamente esse mapa único.
