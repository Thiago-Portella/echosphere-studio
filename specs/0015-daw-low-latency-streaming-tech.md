# Tech Spec 0015: Arquitetura de Streaming em Janelas, Persistência Incremental e Telemetria Assíncrona

## 1. Decisões Técnicas Congeladas (`**Decided**`)
- **Decided (Motor DSP Interativo vs Offline):**
  - `realtime_limiter_policy.apply_realtime_master_stage` opera exclusivamente sobre o slice curto em `O(N)` com envelope por bloco de 64 amostras + soft-clipper `tanh` acima de `0.94 * ceiling_lin` + `np.clip(..., -ceil_lin, ceil_lin)`. Zero `resample_poly` em playback interativo.
  - `mix_anomaly_inspector_policy.apply_master_bus_stage` (`apply_true_peak_limiter_blockwise` 4x) permanece obrigatório para `ExportService`, Pré-Voo e `measure_mix_health`.
- **Decided (Recorte de Eventos e Cache Zero-Copy):**
  - `event_window_slice_policy.extract_event_raw_window` fatia apenas a interseção `[ov_start_ms, ov_end_ms]` da view read-only retornada por `LruWavCache.load_readonly`, calculando loop modular e aplicando `apply_window_edge_fades` e `compute_window_pan_endpoints` apenas no recorte.
  - `LruWavCache.get_duration_samples` consulta `self._store[key].shape[0]` em `O(1)` ou `sf.info(path)` (apenas cabeçalho, cacheado por `(mtime_ns, size)`), sem copiar PCM.
  - `SceneMixCache` armazena barramentos totalmente nulos como `None` (`0 bytes`) e usa teto padrão de `512 MB`.
- **Decided (Streaming Progressivo Cancelável):**
  - `PlaybackWindowStreamer` renderiza `2.500 ms` iniciais sincronamente e continua com chunks de `4.000 ms` em thread daemon vinculada ao token atômico `_generation`, alimentando `_pb_queue` (`deque`) consumida pelo callback PortAudio sem lacunas e com backpressure de no máximo 3 chunks à frente.
  - Quando `_mix_dirty == False` e `_cached_mix_master` já existe para o projeto ativo, `play_story_from_cursor(..., mode="CONTINUOUS")` fatia diretamente `_cached_mix_master[start:end]` sem recalcular o limiter.
- **Decided (Coalescência de Undo e Persistência Assíncrona):**
  - `undo_coalesce_policy.should_coalesce_undo` agrupa mutações repetidas com o mesmo `coalesce_key` dentro de `600 ms`.
  - `SqliteSnapshotRepository.append_undo_entry` insere apenas 1 linha por entrada nova (sem apagar e regravar 50 linhas) e `update_latest_undo_label` atualiza apenas o rótulo coalescido.
  - `AsyncPersistenceWorker` agrupa e persiste `auto_save` e deltas de Undo com debounce (`350 ms`) em background no desktop, com `flush()` síncrono em `save_project`, `open_project`, `create_new_project`, `restore_backup` e `close()`, e execução síncrona determinística em runtime de teste (`pytest`).
- **Decided (UI wxPython e Caixa-Preta):**
  - `ScriptTimelinePanel.move_to_word` usa fast-path `_refresh_word_strip_only()` e `StudioController.select_word_cursor` aciona `on_cursor_only_change` quando permanece na mesma fala, evitando varrer a `wx.ListCtrl` e os outros 2 painéis.
  - Preview rápido de ajustes (`Alt+Setas`, `[`/`]`) usa micro-debounce cancelável de `50 ms` quando o loop wx está rodando (e disparo imediato em testes diretos sem loop).
  - `TelemetrySqliteStore` mantém conexão persistente com `_known_sessions` e fila assíncrona em produção (síncrono com conexão persistente em teste), drenando com `flush()` + `PRAGMA wal_checkpoint(TRUNCATE)` no `close()`.
  - `diagnostics_policy` correlaciona `dt = resp.ts_ms - key.ts_ms` apenas quando ambos `ts_ms > 0`, acusando `UI_LATENCY_SPIKE` (`HIGH`) para `dt > 100 ms` e `DEAD_KEY` para teclas de ação ignoradas sem resposta.

## 2. Mapa de Módulos Novos e Papéis (Teto `<= 250` linhas, Proibido `utils`/`helpers`)

| Arquivo / Classe | Papel (`Role`) | Responsabilidade Única | Colaboradores Permitidos |
| :--- | :--- | :--- | :--- |
| `backend/engine/realtime_limiter_policy.py` | `policy` | Estágio Master leve `O(N)` em tempo real (`< 2 ms`, finito) | `true_peak_limiter_policy.coerce_stereo_f32` |
| `backend/engine/event_window_slice_policy.py` | `policy` | Recorte puro da fatia de evento, loop modular, fades de borda e pan proporcional | `loop_crossfade_policy`, `sfx_surgical_dsp_policy` |
| `backend/engine/playback_streamer.py` | `service` | Streaming progressivo em chunks (`2,5 s` + `4 s`) cancelável por `playback_gen` | `AudioEngine` |
| `backend/services/undo_coalesce_policy.py` | `policy` | Regra pura de coalescência temporal de `Undo` (janela `600 ms`) | Nenhum (puro) |
| `backend/storage/async_persistence_worker.py` | `adapter` | Worker com debounce para `auto_save` e delta `Undo/Redo` + `flush()` seguro | `ProjectStorageService`, `SqliteSnapshotRepository` |
| `backend/services/telemetry_async_writer.py` | `adapter` | Fila assíncrona dedicada para escrita SQLite sem travar a thread de UI (caso necessário manter `telemetry_sqlite_store.py <= 250` linhas) | `TelemetrySqliteStore` |
