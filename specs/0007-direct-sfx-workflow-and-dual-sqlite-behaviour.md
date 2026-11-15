# Behaviour Spec 0007: Fluxo Direto de SFX Sem Biblioteca Interna e Topologia Dual-SQLite

- **Status:** Accepted
- **Data:** 2026-11-15

## Cenário 1 — Inspeção Acústica Sob Demanda Sem `data/sfx_catalog.db`
- **Dado** um arquivo `.wav` existente no disco (incluindo arquivos externos temporários fora do workspace)
- **Quando** o controlador/serviço chama `state.sfx_librarian.inspect_audio_file(caminho)` (ou `/api/sfx/anchor` recebe `file_path`)
- **Então** o áudio é analisado em memória calculando `duration_ms`, `sync_point_ms`, `peak_db` e `rms_db` sem criar `data/sfx_catalog.db` nem executar indexação de pastas.

## Cenário 2 — Ancoragem Direta em Palavra/Cena com Pre-Roll e Audition in Place
- **Dado** uma palavra selecionada no projeto e um efeito analisado diretamente de um arquivo em disco
- **Quando** chamamos `state.audio_engine.anchor_sfx_to_word(..., layer=..., offset_ms=..., entry_mode=...)` e `render_audition_in_place(...)`
- **Então** o `AnchoredEvent` é criado na cena com `asset_path` apontando para o arquivo, aplicando Ripple quando `offset_ms < 0` e respeitando o modo silêncio cirúrgico na pré-escuta.

## Cenário 3 — Processamento de Efeitos Ancorados no Rack VST e Salto Direto (`V`)
- **Dado** um `AnchoredEvent` na cena atual
- **Quando** adicionamos um plugin via `vst_host.add_plugin_to_chain(evt.fx_chain, ...)` ou selecionamos o alvo `EVENT` via `V` no `SceneEventsManagerDialog`
- **Então** o `VstRackPanel` alterna para o modo `[Efeito Ancorado]` com `target_type == "EVENT"` e `target_id == evt.id`, processando o áudio do evento na mixagem.

## Cenário 4 — Fluxo Unificado no `SceneEventsManagerDialog` e Remoção da Aba/Configuração de Biblioteca
- **Dado** a janela principal wxPython carregada
- **Quando** verificamos as abas do `wx.Notebook`, o painel de Configurações e o disco
- **Então**:
  1. Não existe aba `SFX_LIBRARIAN` nem `SfxLibraryFolderDialog` nem item `SFX_LIBRARY_FOLDER` em Configurações.
  2. Pressionar `E` / `Ctrl+Tab` / `Shift+E` (ou `Alt+2`) abre o `SceneEventsManagerDialog` unificado com ações `&Adicionar Arquivo (A / Insert)` -> `AddSfxFileDialog`, `&Gerar SFX com IA (G)` -> `GenerateSfxDialog` e `P&lugins VST do Efeito (V)`.
  3. O arquivo `data/sfx_catalog.db` não é criado na inicialização nem após executar operações de SFX.
