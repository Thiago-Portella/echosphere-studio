# Behaviour Spec 0015: Desempenho de Nível DAW, Streaming em Janelas e Caixa-Preta de Baixa Latência

## Exemplo Concreto de Uso (Aprovado pelo Humano)
```python
from pathlib import Path
from backend.engine.audio_engine import AudioEngine
from backend.engine.realtime_limiter_policy import apply_realtime_master_stage
from backend.engine.event_window_slice_policy import extract_event_raw_window, apply_window_edge_fades
from backend.engine.playback_streamer import PlaybackWindowStreamer
from backend.services.undo_coalesce_policy import should_coalesce_undo
from mcp.telemetry_server.diagnostics_policy import evaluate_perf_profile

# 1. Estágio Master interativo leve (< 2ms, finito, <= ceiling_dbtp)
rt_out = apply_realtime_master_stage(audio_stereo, gain_db=0.0, ceiling_dbtp=-1.0, mono_check=False, sample_rate=44100)

# 2. Leitura zero-copy de duração e recorte cirúrgico de evento em loop
dur_samples = engine._wav_ram_cache.get_duration_samples(wav_path)
raw_ro = engine._wav_ram_cache.load_readonly(wav_path)
seg, rel_s, ev_tot = extract_event_raw_window(
    raw_ro, sample_rate=44100, ev_start_ms=0, ev_end_ms=250000,
    win_start_ms=10000, win_end_ms=13000, loop_scene=True,
)
seg = apply_window_edge_fades(seg, sample_rate=44100, rel_start_samp=rel_s, ev_total_samp=ev_tot,
                              fade_in_ms=400, fade_out_ms=800, fade_curve="S_CURVE",
                              scene_xfade_ms=1200, apply_scene_out_xfade=True)

# 3. Streaming progressivo cancelável por token de geração
streamer = PlaybackWindowStreamer()
res_play = streamer.start_continuous(engine, project, abs_start_ms=0, end_ms=250000, line=line, word=word, loop=False)

# 4. Coalescência de Undo em janela de 600ms e alarme real de latência > 100ms
coalesce = should_coalesce_undo("sfx:evt-1:gain", 1000.0, "sfx:evt-1:gain", 1250.0, window_ms=600.0)
perf_report = evaluate_perf_profile(events, perf_samples=[])
```

## Cenários Observáveis (Casos Antes da Aceitação)

### Cenário 1: `Ctrl+Space` contínuo com música longa em loop inicia imediatamente via streaming progressivo
- **Dado (Given):** Um projeto com fala e um evento `MUSIC` de ~150 s em `loop_scene=True` totalizando >180 s de cena, tanto com `_mix_dirty=True` quanto com `_cached_mix_master` já pronto.
- **Quando (When):** `play_story_from_cursor(project, cursor_ms=0, mode="CONTINUOUS")` é acionado.
- **Então (Then):** A chamada retorna em `< 80 ms` entregando o chunk inicial imediato ao stream (`_pb_buffer.shape[0] > 0`) usando `apply_realtime_master_stage`, e o streamer progressivo cancelável produz os blocos seguintes cobrindo a linha do tempo sem executar `apply_true_peak_limiter_blockwise` na thread principal.

### Cenário 2: `Space` / `J` / `L` com mix sujo toca em baixa latência sem renderizar o loop inteiro nem copiar WAVs
- **Dado (Given):** Um projeto com 20+ falas com WAV em disco e música de 150 s em loop com `_mix_dirty=True`.
- **Quando (When):** `play_story_from_cursor(..., mode="LINE_ONLY")` é acionado repetidamente (simulando `Space`, `J` e `L`), inclusive em fala sem áudio próprio (`no_voice`).
- **Então (Then):** `_sync_line_durations_and_prevent_overlap` consulta `get_duration_samples()` sem copiar PCM (`load()` não é chamado na sincronia), `_render_bg_slice_for_window` fatia apenas a janela da fala via `event_window_slice_policy`, e cada chamada conclui em `< 60 ms`.

### Cenário 3: Rajada rápida de `J` cancela gerações obsoletas por token atômico
- **Dado (Given):** O `PlaybackWindowStreamer` está reproduzindo um trecho de geração `g1`.
- **Quando (When):** 10 comandos consecutivos de busca/reprodução (`J` / `start_continuous`) ou `stop_playback` são disparados rapidamente.
- **Então (Then):** Cada chamada incrementa `playback_gen`, descartando chunks pendentes das gerações antigas na fila `_pb_queue`, mantendo apenas a geração mais recente ativa sem empilhar travamentos.

### Cenário 4: Boot e troca de projeto sem `render_full_mix` bloqueante
- **Dado (Given):** Um projeto real em `data/echosphere.db` com eventos e falas de áudio existentes.
- **Quando (When):** `AppState` inicializa sem `ECHOSPHERE_SKIP_BOOT_WARMUP` ou executa `_refresh_mix_on_project_load()`.
- **Então (Then):** `render_full_mix()` não é invocado no boot nem no carregamento do projeto, `_mix_dirty` permanece `True`, apenas a sincronia leve de durações é executada e a inicialização conclui sem bloqueio de renderização.

### Cenário 5: `render_audition_in_place` recorta a janela antes de espacializar e aplicar DSP
- **Dado (Given):** Um evento `MUSIC` de ~150 s com `offset_ms=-2110` e `loop_scene=True` é ajustado repetidamente.
- **Quando (When):** `render_audition_in_place` é executado tanto para `offset_ms < 0` quanto para `offset_ms >= 0`.
- **Então (Then):** O áudio bruto é obtido via `load_readonly` e fatiado para a janela curta (~4,1 s ou ~2,2 s) **antes** de executar cadeia VST, `apply_spatial_preset`, automação e ducking, concluindo em `< 40 ms`.

### Cenário 6: Coalescência de `Undo` em 600 ms e gravação incremental assíncrona com `flush()` garantido
- **Dado (Given):** Um usuário ajusta `gain_db` ou `offset_ms` 5 vezes em `250 ms` no mesmo evento, depois aguarda `> 600 ms` e faz novo ajuste, e por fim salva/fecha o aplicativo.
- **Quando (When):** `AppState.push_undo(..., coalesce_key=...)` e `SqliteSnapshotRepository.append_undo_entry` são acionados.
- **Então (Then):** Os 5 ajustes dentro de `600 ms` coalescem em **1 entrada** na pilha de `Undo` (o ajuste após `> 600 ms` cria a 2ª entrada); `append_undo_entry` grava apenas 1 registro incremental no SQLite; e `save_project()`/`close()` executam `flush()` drenando todas as gravações pendentes para `data/echosphere.db`.

### Cenário 7: Exportação preserva True-Peak 4x completo e `SceneMixCache` esparso evita descarte silencioso
- **Dado (Given):** Uma cena de 4+ minutos onde 3 dos 4 barramentos são silenciosos (zeros), com `render_full_mix` / `ExportService.export_project` sendo executados.
- **Quando (When):** `SceneMixCache.put` armazena a cena e `ExportService.export_project` exporta com `ceiling_dbtp=-1.0`.
- **Então (Then):** Barramentos silenciosos ocupam `0 bytes` (`None`) na entrada em cache, permitindo o cacheamento sem descarte silencioso (`len(cache._entries) == 1`), e o áudio exportado continua passando por `apply_true_peak_limiter_blockwise` garantindo True Peak `<= ceiling_dbtp`.

### Cenário 8: `Ctrl+Space` no Gerenciador de Efeitos (`E`) e `Ctrl+ArrowLeft/Right` no Roteiro Vivo
- **Dado (Given):** O usuário está com o `SceneEventsManagerDialog` aberto sobre um evento ancorado (com ou sem pré-roll), ou no `ScriptTimelinePanel` em uma fala com 12 palavras.
- **Quando (When):** Pressiona `Ctrl+Space` em `E` (duas vezes: iniciar e pausar), e no Roteiro pressiona `Ctrl+ArrowRight` / `Ctrl+ArrowLeft`.
- **Então (Then):** Em `E`, `Ctrl+Space` inicia reprodução contínua da cena a partir do contexto do efeito selecionado (incluindo pré-roll) e a segunda pressão pausa; no Roteiro, `Ctrl+ArrowRight`/`Ctrl+ArrowLeft` saltam 5 palavras por toque dentro da fala atual anunciando a palavra alcançada.

### Cenário 9: Navegação palavra a palavra (`move_to_word`) em `< 5 ms` sem redraw da lista de falas
- **Dado (Given):** Um `ScriptTimelinePanel` populado com 25+ falas na `wx.ListCtrl`.
- **Quando (When):** `move_to_word()` é executado ao navegar com `ArrowRight` / `ArrowLeft`.
- **Então (Then):** A função atualiza apenas `lbl_word_strip`, `waveform` e statusbar leve sem invocar `list_ctrl.GetItemText`, `list_ctrl.Freeze()` ou `sync_from_project()` completo nos demais painéis, mantendo tempo `< 5 ms`.

### Cenário 10: Caixa-Preta persistente/assíncrona, `perf_samples` e alarme real para `dt > 100 ms`
- **Dado (Given):** Eventos de telemetria gravados com conexão persistente e um histórico contendo `KEY_PRESS` seguido de resposta após `9615 ms` (ou tecla de ação órfã após `300 ms`).
- **Quando (When):** `AgentTelemetryService.record_perf_sample`, `TelemetrySqliteStore.close()` e `diagnostics_policy.evaluate_perf_profile` / `evaluate_accessibility_tts` são executados.
- **Então (Then):** `close()` faz `flush()` completo + `PRAGMA wal_checkpoint(TRUNCATE)` sem deixar WAL residual; `telemetry_perf_samples` recebe registros reais; e `diagnostics_policy` reprova a sessão (`clean=False`) acusando explicitamente `UI_LATENCY_SPIKE` / `DEAD_KEY` sempre que `dt > 100 ms` entre `KEY_PRESS` e resposta.
