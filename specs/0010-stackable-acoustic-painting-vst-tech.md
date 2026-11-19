# Tech Spec 0010: Arquitetura de Empilhamento de Pintura Acústica como Plugin VST

## 1. Decisões Técnicas Congeladas
- **Decided:** Toda a política de conversão, empilhamento, extração de presets e processamento DSP combinado da Pintura Acústica vive no módulo puro `backend/engine/spatial_stack_policy.py` (`# Role: policy`, `<= 250` linhas, sem I/O nem relógio).
- **Decided:** Cada camada de Pintura Acústica empilhada é representada na `fx_chain` da fala, da `VoiceTrack` ativa e do `VoiceCastMember` como uma instância de `PluginInstance` com `plugin_id = "native.acoustic_painter"`, `auto_gain_match = False` e `params["spatial_preset_code"]` numérico (resolvido via `get_instance_preset_tag(inst)`), preservando a tipagem `Dict[str, float]` de `PluginInstance.params`.
- **Decided:** Quando `has_stacked_acoustic_painter(fx_chain)` for verdadeiro na renderização de voz (`AudioEngine` e `preview_voice_track`), `SpatialPainter.apply_spatial_preset` recebe `SpatialPreset.CENTER_CLOSE` (aplicando apenas `pan` e `gain_db` base), evitando dupla filtragem/panorâmica sobre o processamento já executado em série pelos plugins `native.acoustic_painter` na `fx_chain`.
- **Decided:** `SpatialUpdateRequest` mantém retrocompatibilidade integral com `line_id`, `preset` e `speaker`, adicionando `stack: bool = True` e `clear: bool = False`. Selecionar `CENTER_CLOSE` (ou `clear=True`) remove apenas os plugins `native.acoustic_painter`, preservando outros plugins VST da cadeia.
- **Decided:** No `ScriptTimelinePanel`, `Ctrl+Shift+S` deixa de existir; `Alt+S` é o único atalho de lista rápida de pintura acústica empilhável; `S` abre o `VstRackPanel` (`Alt+4`) focado na `LINE` atual e `Shift+S` foca no `CHARACTER` atual.

## 2. Mapa de Módulos e Papéis (Proibido `utils`/`helpers`, Teto <= 250 linhas)

| Arquivo / Classe | Papel (`Role`) | Responsabilidade Única | Colaboradores Permitidos |
| :--- | :--- | :--- | :--- |
| `backend/engine/spatial_stack_policy.py` | `policy` | Empilhamento de pintura acústica e DSP puro de `native.acoustic_painter` | `PluginInstance`, `SpatialPreset` (`entity`), `biquad_envelope_dsp` (`policy`) |
| `backend/engine/vst_host.py` | `service` | Registra e despacha `native.acoustic_painter` no catálogo de plugins | `spatial_stack_policy` (`policy`), `PluginInstance` (`entity`) |
| `backend/engine/audio_engine.py` | `service` | Renderiza cadeias com `native.acoustic_painter` sem dupla aplicação em `SpatialPainter` | `vst_host`, `spatial_stack_policy` |
| `backend/engine/export_service.py` | `service` | Exporta faixas isoladas de personagens aplicando a mesma regra de empilhamento sem dupla filtragem | `vst_host`, `spatial_stack_policy` |
| `backend/main.py` | `controller` | Rota `/api/spatial/apply` com empilhamento e resposta `stacked_presets` | `spatial_stack_policy`, `AudioEngine` |
| `backend/services/command_parser.py` | `service` | Interpreta comandos simples ou compostos de pintura acústica na Paleta `/` | `spatial_stack_policy`, `AudioEngine` |
| `ui_wx/panels/script_panel.py` | `controller` | Unifica `S`/`Shift+S` com o Rack VST e mantém `Alt+S` como lista única empilhável | `StudioController`, `VstRackPanel` |
| `ui_wx/panels/vst_rack_panel.py` | `controller` | Permite selecionar `LINE`/`CHARACTER` e gerenciar plugins de pintura empilhados | `StudioController`, `backend.main` |
