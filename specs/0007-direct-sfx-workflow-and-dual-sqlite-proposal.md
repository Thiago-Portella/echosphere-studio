# Proposal 0007: Fluxo Direto de SFX Sem Biblioteca Interna e Topologia Dual-SQLite

- **Status:** Accepted (Aprovada pelo usuário e substitui a cláusula `data/sfx_catalog.db` da Spec 0005)
- **Data:** 2026-11-15
- **Supersede Parcialmente:** `specs/0005-sqlite-persistence-and-mcp-unification-tech.md` (retira `data/sfx_catalog.db`, passando da Topologia Tri-Banco para **Topologia Dual-SQLite** `data/echosphere.db` + `logs/telemetry.db`).

## 1. Problema
Com o desenvolvimento do projeto externo `t:\codigos\sound-intelligence` assumindo a indexação semântica e acústica do acervo pessoal (~29.200 arquivos), manter indexação de pastas, índice FTS5 e banco `data/sfx_catalog.db` dentro do Echosphere Studio tornou-se redundante e adiciona complexidade e artefatos desnecessários. O editor deve focar na adição direta de efeitos sonoros (arquivo de áudio do disco ou geração com IA), sua ancoragem elástica com Pre-Roll/Sync-Point e seu processamento via plugins DSP/VST.

## 2. Condições e Motivos
1. **Eliminação de Banco e Indexação de Biblioteca Interna (`**Decided**`):** O Echosphere Studio não cria, não abre e não varre `data/sfx_catalog.db`, nem expõe diálogos/comandos de indexação ou configuração de pasta de biblioteca (`/biblioteca`, `/indexar sfx`, `SfxLibraryFolderDialog`, item 15 das Configurações).
2. **Análise Sob Demanda e Adição Direta (`**Decided**`):** Qualquer arquivo de áudio do disco (ou ativo gerado por IA / embutido para demonstração) tem `duration_ms`, `sync_point_ms`, `peak_db` e `rms_db` calculados sob demanda em memória pelo `DspAnalyzer` no momento da pré-escuta ou ancoragem, sem gravar tabela FTS5 em disco.
3. **Fluxo Unificado no Gerenciador de Efeitos da Cena (`**Decided**`):** A aba dedicada `SFX_LIBRARIAN` (`ui_wx/panels/sfx_panel.py`) é removida. No Roteiro Vivo, `E`, `Shift+E`, `Ctrl+Tab` (e `Alt+2`) abrem diretamente o `SceneEventsManagerDialog`, que integra edição in-place, importação direta de arquivo (`AddSfxFileDialog` via tecla `A`/`Insert`), geração via IA (`GenerateSfxDialog` via tecla `G`) e salto direto para o Rack VST no alvo `EVENT` (via tecla `V`).
4. **Topologia Dual-SQLite (`**Decided**`):** A aplicação utiliza exatamente 2 bancos SQLite em modo WAL: `data/echosphere.db` e `logs/telemetry.db`.

## 3. Alternativas Consideradas e Descartadas (`Rejected`)
- `Rejected`: Manter `data/sfx_catalog.db` vazio para compatibilidade silenciosa — mantém código morto e viola o requisito de remover o banco da biblioteca.
- `Rejected`: Inserir toda a interface de importação de arquivo dentro de `ui_wx/dialogs/scene_events_dialog.py` — `scene_events_dialog.py` aproxima-se do teto de catraca legada (`1060` linhas); extrair `ui_wx/dialogs/add_sfx_file_dialog.py` (`<= 250` linhas) preserva o limite estrito por módulo.
- `Rejected`: Remover suporte a `/sfx <nome>`, `/ambiente <nome>` e `/musica <nome>` na paleta — quebrar-se-iam comandos de demonstração e fluxos rápidos; o serviço sem banco aceita tanto caminhos diretos em disco quanto nomes curtos dos ativos embutidos em `assets/sfx_library/` e takes em `assets/elevenlabs_sfx_cache/`.

## 4. Exemplo Concreto de Uso
```python
sfx_item = state.sfx_librarian.inspect_audio_file("assets/sfx_library/door_creak_heavy.wav")
evt = state.audio_engine.anchor_sfx_to_word(
    project=state.project,
    sfx_item=sfx_item,
    word_id="line-1-w-2",
    layer=StemLayer.SFX,
    offset_ms=0,
    entry_mode="RIPPLE",
)
state.audio_engine.vst_host.add_plugin_to_chain(evt.fx_chain, "reacomp")
```
