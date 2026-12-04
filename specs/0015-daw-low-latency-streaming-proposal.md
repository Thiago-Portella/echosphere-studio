# Proposal 0015: Desempenho de Nível DAW, Streaming em Janelas e Caixa-Preta de Baixa Latência

- **Status:** Accepted
- **Data:** 2026-11-20

## 1. Contexto e Problema (Por quê)
A análise da sessão real `20261119_104020` (`EchosphereStudio.exe v1.17.4`, projeto `zine trabalho`: 1 cena, 23 falas, ~4 min 14 s, 1 música de 153,9 s em loop) combinada à cronometragem isolada dos caminhos de código comprovou que o desempenho interativo estava objetivamente pior que o de uma DAW comum:

1. **Abertura do aplicativo (`Boot`):** **21,94 s** (`17,5 s` consumidos por `AppState.__init__` chamando `render_full_mix()` sincronamente).
2. **Reprodução contínua (`Ctrl+Space` com mix limpo):** **9.615–9.632 ms** (~9,6 s!), porque `play_story_from_cursor` ignorava `_cached_mix_master` e executava `apply_true_peak_limiter_blockwise` (oversampling 4x `signal.resample_poly`) sobre todos os 254 s novamente (`8.825 ms` só no limiter).
3. **Reprodução de fala / navegação tocando (`Space` / `J` / `L` com mix sujo):** **451–586 ms** antes da edição e **1.275–1.673 ms** após editar a música, porque `_sync_line_durations_and_prevent_overlap` copiava todos os WAVs do projeto na RAM apenas para ler o comprimento (`364 ms`) e `_render_bg_slice_for_window` renderizava o loop inteiro de 254 s da música (`945 ms`) para tocar uma fala de poucos segundos — empilhando travamentos ao bater `J` rapidamente.
4. **Descarte silencioso no `SceneMixCache`:** Os 5 barramentos densos de 254 s somavam `428,4 MB > 256 MB`, sendo descartados silenciosamente por `put()`.
5. **Edição no Gerenciador de Efeitos (`E`, `Alt+Left/Right`):** **450–855 ms** por toque (`render_audition_in_place` copiando/espacializando 153,9 s inteiros = `240 ms`; `save_undo_redo_stacks` apagando e reinserindo até 50 snapshots no SQLite a cada clique; `auto_save` síncrono = `50–84 ms`).
6. **Navegação simples palavra a palavra (`ArrowLeft/Right`):** **19–28 ms**, porque `move_to_word()` redesenhava todas as 8 colunas de todas as linhas da `wx.ListCtrl` e a telemetria abria e fechava 4 conexões SQLite síncronas na thread de UI por tecla.
7. **Teclas mortas e ponto cego da auditoria:** `Ctrl+Space` dentro de `E` e `Ctrl+ArrowLeft` no Roteiro retornavam 0 resposta; `get_perf_lod_profile` e `audit_accessibility_tts` reportavam `"CLEAN (0 violações)"` por ausência de `perf_samples` e falta de correlação temporal `dt` entre `KEY_PRESS` e a resposta.

## 2. Condições de Sucesso (`**Decided**`)
1. **Decided (Streaming Progressivo + Limiter Leve Interativo):** `Space`, `Ctrl+Space`, `J` e `L` renderizam apenas uma janela curta imediata (`2,5 s` iniciais em `CONTINUOUS`, ou apenas a fatia da fala em `LINE_ONLY`) com limiter leve `O(N)` em tempo real (`< 2 ms`), continuando o streaming em chunks de `4 s` em segundo plano com cancelamento atômico por geração (`playback_gen`). O True-Peak Limiter 4x completo (`apply_true_peak_limiter_blockwise`) permanece 100% ativo na Exportação, no Pré-Voo e na Medição de Saúde.
2. **Decided (Leitura Zero-Copy + Recorte Cirúrgico de Eventos):** `_sync_line_durations_and_prevent_overlap` consulta durações via `LruWavCache.get_duration_samples()` (sem `.copy()` de áudio em RAM). Eventos longos em `_render_bg_slice_for_window` e `render_audition_in_place` leem `load_readonly` e recortam estritamente a janela `[win_start, win_end)` (com loop modular e fades apenas nas bordas reais).
3. **Decided (Boot Sem Bloqueio + `SceneMixCache` Esparso):** `AppState.__init__` e `_refresh_mix_on_project_load` não chamam `render_full_mix()` sincronamente. `SceneMixCache` omite barramentos 100% silenciosos (`None`, 0 bytes) e eleva o teto LRU para `512 MB`, impedindo descarte silencioso em cenas longas durante Exportação/Pré-Voo.
4. **Decided (Coalescência de `Undo` em 600 ms + Persistência Incremental/Assíncrona):** Ajustes contínuos repetidos no mesmo alvo/propriedade dentro de `600 ms` coalescem em um único passo lógico de `Undo`. `SqliteSnapshotRepository` insere apenas 1 linha incremental no `Undo` em vez de reescrever 50 snapshots. Em uso desktop interativo, persistência de `Undo` e `auto_save` ocorrem em fila assíncrona com debounce fora da UI, com `flush()` síncrono garantido em `Ctrl+S`, troca de projeto e `AppState.close()`. Em runtime de teste (`pytest`), o `flush()` ocorre sincronamente (zero bypass).
5. **Decided (Cancelamento Imediato + Micro-Debounce Só no Preview de Ajustes):** `Space`, `Ctrl+Space`, `J` e `L` têm `0 ms` de debounce e cancelam gerações obsoletas instantaneamente. Ajustes rápidos (`Alt+Setas` / volume em `E` e no Roteiro) aplicam o estado imediatamente (`< 5 ms`) e agendam o preview com micro-debounce cancelável de `50 ms`.
6. **Decided (Novos Atalhos de Ergonomia):** Em `E` (`SceneEventsManagerDialog`), `Ctrl+Space` alterna Play/Pause da cena em contexto a partir do efeito selecionado (incluindo pré-roll). No Roteiro Vivo (`Alt+1`), `Ctrl+ArrowLeft` e `Ctrl+ArrowRight` saltam em blocos de 5 palavras dentro da fala atual.
7. **Decided (Navegação `< 5 ms` + Caixa-Preta Assíncrona e Alarme Real de Latência):** `ScriptTimelinePanel.move_to_word()` atualiza apenas os rótulos da palavra, forma de onda e statusbar sem percorrer a `wx.ListCtrl`. `TelemetrySqliteStore` mantém conexão persistente com fila assíncrona em background (`0 ms` na UI, `flush()` + `PRAGMA wal_checkpoint(TRUNCATE)` no `close()`), grava `perf_samples` e `diagnostics_policy.py` acusa qualquer `dt > 100 ms` entre `KEY_PRESS` e a primeira resposta.

## 3. Não-Objetivos (Out of Scope)
- Alterar a topologia **Dual-SQLite** (`data/echosphere.db` + `logs/telemetry.db`) ou remover `ExportService` com True-Peak 4x.
- Redesenhar a arquitetura de processos (ex.: mover o motor de áudio para processo separado com IPC/multiprocessing).

## 4. Alternativas Rejeitadas (`Rejected`)
- **Rejected:** Rodar `render_full_mix()` completo em background no boot — ainda queimaria ~17,5 s de CPU e >428 MB de RAM na abertura e invalidaria tudo na primeira edição de volume/offset.
- **Rejected:** Aplicar True-Peak 4x (`resample_poly`) em toda janela interativa de 2–4 s — adicionaria ~40–80 ms de latência por Play/Seek durante edição quando um limiter `O(N)` de `< 2 ms` mantém o teto seguro e o True-Peak 4x completo é preservado na Exportação e Pré-Voo.
- **Rejected:** Desativar o cache RAM de WAVs lendo do disco a cada bloco — arquivos em pastas sincronizadas/nuvem introduzem jitter de I/O no Windows; leitura `readonly` zero-copy em RAM dá acesso `< 0,1 ms` sem duplicar dezenas de megabytes.
- **Rejected:** Usar `multiprocessing` no Windows — serializar `ProjectModel` e arrays entre processos no `--onefile` custa mais que renderizar 3 s de áudio; NumPy/SciPy liberam o GIL, tornando `threading` com token de geração mais simples e ágil.
