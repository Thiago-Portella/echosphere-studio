<!-- Context: living-notes | Priority: high | Version: 1.0 | Updated: 2026-12-05 -->
# Living Notes — Echosphere Studio

Invariantes operacionais, armadilhas já evitadas e convenções de engenharia que economizam depuração.

## Acessibilidade NVDA & UI `wxPython`
- **Silêncio cirúrgico em escuta crítica:** `P` (micro-loop zero-crossing), `Alt+Setas` (volume/pausa no Roteiro), `Setas`/`[`/`]` no `VoiceTracksDialog` e ajuste de volume em `SceneEventsManagerDialog` devem chamar `silence_announcer()` e permanecer mudos (falar só ao bater nos limites `+24.0 dB` / `-60.0 dB`).
- **Foco assíncrono seguro (`ui_wx/focus_guard.py`):** Nunca chamar `.SetFocus()` direto em `wx.CallLater` / `wx.CallAfter`; usar `schedule_safe_focus` / `safe_focus` (`is_window_alive`), aguardar `30ms` após atalho de letra que abre `wx.Dialog` e restaurar `origin_control` ao fechar.
- **MenuBar sem aceleradores de letra simples:** Nunca registrar `\t<Letra>` ou `\tShift+<Letra>` em `wx.MenuBar` (eles roubam digitação de `wx.TextCtrl`); mostrar dica entre parênteses no rótulo e tratar fora de campos editáveis. Bloquear `EVT_CHAR` em `wx.ListCtrl` para impedir busca incremental do Windows.
- **Proteção de mnemônicos Win32 em handlers de teclado (`v1.18.20`):** Handlers `EVT_KEY_DOWN` / `EVT_CHAR_HOOK` de diálogos e painéis devem proteger teclas simples (`Space`, `Enter`, Setas, letras) com `not alt` / `not ctrl` para não engolir mnemônicos Win32 (`Alt+Space`, `Alt+Enter`).
- **Fast-path de cursor na palavra:** `move_to_word` usa `_refresh_word_strip_only()` e `on_cursor_only_change` na mesma fala para evitar reconstruir a `wx.ListCtrl` e os outros painéis; micro-previews rápidos usam debounce cancelável de `50 ms` apenas quando o loop `wx` está ativo.
- **Smart Ducking do NVDA:** Nunca usar `.split('.')` (trunca decimais como `0.27s`); usar `.split('. ')` e nunca suprimir o texto da fala durante navegação.
- **Ciclagem universal:** Todo atalho cíclico segue `<Tecla>` (`+1`), `Shift+<Tecla>` (`-1`) e `Ctrl+<Tecla>` (`CycleDropdownDialog` pesquisável `NFKD` posicionado no item ativo).
- **Verbosidade enxuta:** Navegar falas anuncia `PERSONAGEM: texto (N de M)` sem ler `[tags]`; navegar palavras anuncia apenas a palavra limpa (mais aviso curto se houver SFX ancorado).

## Áudio, DSP e ElevenLabs
- **Estabilidade `float32`:** Sempre garantir arrays `(N, 2)` finitos (`coerce_stereo_f32`) e `np.clip(..., 0.0, 1.0)` antes de potências fracionárias em plugins DSP; converter mono->estéreo e fazer resample para `self.sr` em `_load_wav_cached`.
- **Anti-deadlock PortAudio e streamer (`v1.18.19`–`v1.18.20`):** Em `start_recording`, `stop_recording` e `close()`, sempre liberar `_recording_lock` antes de `start()`/`stop()`/`close()` do PortAudio; `stop_recording()` cancela `_streamer` fora de `_pb_lock`.
- **Streaming com monitoramento dividido (`v1.18.19`):** `PlaybackWindowStreamer` e o split-monitoring sincronizam via `_monitor_queue` e usam `eff_gen = 0` quando todo o trecho cabe no 1º buffer, impedindo descarte prematuro ou dessincronia de geração.
- **Isolamento VST por alvo e coro multi-personagem (`v1.18.19`–`v1.18.20`):** Em VST, `target_type="STEM"` não dispara `sync_voice_fx_chain_from_bus` e `_reset_spatial_when_painter_removed` ignora `MASTER`/`BUS`/`STEM`/`EVENT`. Em falas em coro, ajuste individual de volume, `_should_sync_line_pan` e `auto_level_project_dialogues` preservam `line.pan` e `line.gain_db` sem contaminar os demais locutores.
- **Proteção de cache, fallback de voz e marcadores (`v1.18.19`):** Jamais injetar bipes/marcadores acústicos automáticos no áudio de fala; jamais modificar `.wav` em `assets/elevenlabs_cache/` in-place; preservar `anchor_word_id` ao regenerar trechos (`regenerate_elevenlabs_segment`) e enviar `previous_text`/`next_text` sanitizados (`elevenlabs_context_policy`). Em fallback de voz restrita na ElevenLabs, recalcular `cache_hash` com o `fallback_vid` efetivo e os parâmetros da voz substituta para não envenenar o cache da voz original.
- **Normalização `NFKD`:** Todos os comandos da Paleta `/` (`command_parser.py` / `command_parser_policy.py`), buscas e filtros usam normalização `NFKD` sem diacríticos.

## Persistência, Testes e Governança
- **Locking de `AppState` e Undo seguro em falhas (`v1.18.20`):** `AppState` nunca deve chamar `_persistence_worker.flush()` segurando `self._lock`; rotas mutadoras que chamam I/O, engine ou parse devem adiar `push_undo` ou proteger com `try/except` + `rollback_last_undo` / `abort_coalesced_undo`.
- **Sem bypass de produção para testes:** Proibido `if _is_test_runtime(): return` para pular gravações SQLite; testes isolam/restauram estado em `conftest.py` e limpam projetos/takes temporários em `try...finally`.
- **Isolamento de `MediaConsolidator`:** Só ler `ECHOSPHERE_WORKER_DB_PATH` quando `base_dir` resolver para a raiz real do repositório; sempre abrir SQLite em modo read-only via URI com `timeout=5.0` e `contextlib.closing`.
- **Ordem FIFO, timeout e pós-fechamento em workers (`v1.18.19`):** `AsyncPersistenceWorker.schedule_undo_op(..., immediate=True)` deve drenar pendências FIFO antes de executar e `flush(timeout)` deve respeitar `deadline`; `TelemetryAsyncWriter.enqueue_write` chamado após `close()` deve gravar usando conexão efêmera sem reabrir `self._conn`.
- **Pureza de `# Role: policy`:** Módulos `policy` não importam I/O (`os`, `sys`, `subprocess`, `sqlite3`, `open`) nem `datetime`/`time` (recebem timestamps já formatados da camada `service`).
- **Sincronia obrigatória em novos módulos:** Todo arquivo `.py` novo de produção exige `# Role:` nas 5 primeiras linhas, `<= 250` linhas, zero nomes `utils`/`helpers`/`common`/`shared`/`misc`, linha correspondente na tabela `"Onde vive"` de `docs/ARCHITECTURE.md` com o mesmo `Role`, e inclusão em `hiddenimports` de `EchosphereStudio.spec` se empacotado.
- **Teclas modificadoras e Caixa-Preta:** Ignorar modificadores isolados (`Control`/`Shift`/`Alt`/`Meta`) e `IsAutoRepeat()` em atalhos e telemetria; toda nova feature exige eventos de telemetria (`FOCUS_CHANGE`, `ANOMALY`) e validação em `tools/dev.py check`.
- **WAL e sidecars no Windows:** Após operações SQLite ou antes de `tools/dev.py doctor`, drenar `AsyncPersistenceWorker` / `TelemetrySqliteStore` com `flush()` + `PRAGMA wal_checkpoint(TRUNCATE);` para evitar `-wal` não checkpointado.
