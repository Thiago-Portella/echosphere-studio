---
name: echosphere-bug-guardrails
description: >-
  Invariantes anti-regressão obrigatórios do Echosphere Studio para áudio/PortAudio/streaming, falas em coro multi-personagem, síntese/catálogo ElevenLabs, persistência SQLite/.echopack/Undo e diálogos/transporte wxPython + NVDA. Ative sempre que modificar qualquer um desses subsistemas.
---

# Guardrails Anti-Regressão — Echosphere Studio

Consulte estes 5 blocos de invariantes antes de editar ou revisar qualquer código nos subsistemas críticos abaixo.

## 1. PortAudio, Gravação e Streaming Contínuo
- **Anti-deadlock na captura:** sempre libere `self._recording_lock` **antes** de chamar `InputStream.stop()` e `InputStream.close()`, evitando travamento mútuo com o callback de áudio do PortAudio.
- **Split-monitoring sincronizado:** mantenha `_monitor_queue` sincronizada com o fluxo de captura/reprodução no monitoramento dividido, descartando buffers antigos sem bloquear o callback.
- **Buffer único sem worker ocioso:** quando todo o trecho couber no 1º buffer de streaming, use `eff_gen = 0` e não inicie thread worker redundante.
- **Cancelamento limpo entre falas:** ao cancelar ou trocar o playback para outra fala, limpe todas as filas, flags e contadores pendentes do streaming anterior antes de iniciar o novo.
- **Fallback de IR sintética:** se `custom_ir_path` estiver ausente no disco, faça fallback determinístico para a IR sintética em vez de falhar ou silenciar a convolução.
- **Taxa real no Master Bus e segurança DSP:** propague o `sample_rate` real para `apply_master_bus_stage`, mantenha frequências de bandpass estritamente dentro do limite de Nyquist e use `np.max(np.abs(side))` em medições/processamento estéreo.

## 2. Coro Multi-Personagem (`resolve_hierarchical_voice_params`)
- **Volume por locutor sem contaminar o coro:** ao ajustar volume de um único locutor em fala com 2+ personagens (`volume_commands`, `volume_scope_service`, `volume_character_service`), altere apenas as `VoiceTrack` daquele locutor (marcando `spatial_explicitly_set = True`) e **nunca** sobrescreva `line.gain_db`.
- **Restauração fiel de áudio em coro:** na restauração de falas em coro, restaure `line.audio_path` mesmo quando `active_trk.words` estiver vazio.
- **Corte multi-faixa sem ripple fantasma:** em cortes multi-faixa, não aplique ripple artificial de `20 ms` se nenhuma faixa primária sofreu corte efetivo.

## 3. Síntese Neural e Catálogo ElevenLabs
- **Fallback sem envenenar cache:** em fallback de voz restrita, recalcule `cache_hash`, parâmetros efetivos e caminho do `.wav` usando o `fallback_vid` real, sem sobrescrever nem envenenar o hash da voz original.
- **Pré-escuta gratuita resiliente:** na pré-escuta gratuita, aproveite `cdn_preview_<id>.wav` já existente em disco mesmo quando `preview_url == ""`.
- **Hidratação sincronizada de faixas:** ao hidratar áudio/alinhamento a partir do cache, sincronize também `tracks[0].words` junto aos tokens da fala.
- **Catálogo isolado por instância:** inicialize e isole `self.VOICE_CATALOG` por instância (cópia própria); nunca mute a lista de classe compartilhada.

## 4. Persistência SQLite, `.echopack` e Undo Atômico
- **Snapshot atômico no `auto_save`:** no `auto_save` assíncrono, capture o snapshot do projeto e o `target_path` sob `self._lock` antes de despachar a escrita em background.
- **Ordenação FIFO e prazo em Undo/Flush:** drene operações pendentes em ordem FIFO antes de executar `schedule_undo_op(..., immediate=True)` e respeite estritamente o `deadline` em `flush(timeout)`.
- **Escrita segura pós-`close()` na telemetria:** após `close()` em `TelemetryAsyncWriter`, utilize uma conexão SQLite efêmera e fechada ao final, sem reabrir nem reatribuir `self._conn`.
- **Migrações SQLite explícitas:** liste todas as colunas nominalmente em `INSERT`/`SELECT` de migrações SQLite (proibido `SELECT *`).
- **Sanitização antes de colisão em `.echopack`:** sanitize `proj.id` **antes** da verificação de colisão de projetos na importação de pacotes `.echopack`.
- **Rollback completo em falha:** se uma mutação falhar no meio, reverta o registro de Undo e o estado de seleção (`selection_start_ms` / `selection_end_ms`) para o estado íntegro anterior.

## 5. Diálogos `wxPython`, NVDA e Transporte
- **Fechamento seguro em tarefas assíncronas:** vete `EVT_CLOSE` enquanto houver geração ou exportação em background e verifique `is_window_alive(...)` antes de qualquer acesso a controles em callbacks `wx.CallAfter`.
- **Leitura compatível de evento SFX:** na resposta da geração de SFX, leia o evento com `res.get("anchored_event") or res.get("event")`.
- **Foco seguro e filtro de auto-repeat:** use sempre `safe_focus` para mover foco e filtre repetições de teclado com `is_auto_repeat(event)`.
- **Parada de transporte ao mover cursor:** chame `transport_stop()` sempre que o cursor mudar durante reprodução ativa.
- **Sincronia de configurações:** mantenha `settings_panel` sincronizado dentro de `on_controller_state_change`.
- **Sem fala duplicada em Undo/Redo:** não repita anúncio vocal em `Ctrl+Z` / `Ctrl+Y` quando `StudioController.undo()` / `redo()` já tiver anunciado o resultado ao NVDA.
- **Validação antes de saltar cursor:** valide a existência da cena e da fala alvo antes de reposicionar o cursor no roteiro.
