# Tech Spec 0007: Desenho Interno do Fluxo Direto de SFX e Topologia Dual-SQLite

- **Status:** Accepted
- **Data:** 2026-11-15
- **Substitui Cláusula da Spec 0005:** Retira `data/sfx_catalog.db` do desenho arquitetural oficial.

## 1. Decisões Técnicas Congeladas (`**Decided**`)
- **Decided:** **Topologia Dual-SQLite WAL:** O aplicativo mantém apenas `data/echosphere.db` (projetos, elenco, cenas, falas, eventos ancorados, snapshots, KV/cofre e cache ElevenLabs) e `logs/telemetry.db` (Caixa-Preta). `data/sfx_catalog.db` é aposentado e proibido.
- **Decided:** `backend/services/sfx_librarian.py` (`# Role: service`, `<= 250` linhas) opera estritamente em memória sobre arquivos em disco (`inspect_audio_file`, `resolve_sfx_reference`, `get_by_id`, `search`) com cache LRU em memória chaveado por `(resolved_path, mtime_ns)`, sem qualquer import ou abertura de SQLite.
- **Decided:** `ui_wx/dialogs/add_sfx_file_dialog.py` (`# Role: controller`, `<= 250` linhas) encapsula o diálogo de seleção de arquivo em disco, escolha de camada/pre-roll/modo/preset espacial, pré-escuta em silêncio cirúrgico (`preview_sfx_isolated` e `render_audition_in_place`) e confirmação de ancoragem, mantendo `ui_wx/dialogs/scene_events_dialog.py` abaixo do teto de `1060` linhas.
- **Decided:** Navegação global preservada: `Alt+1` (Roteiro Vivo), `Alt+2` (abre o Gerenciador Unificado de Efeitos da Cena no contexto atual), `Alt+3` (Mixer), `Alt+4` (Rack VST), `Alt+5` (Configurações), enquanto `Ctrl+Tab`, `E` e `Shift+E` no Roteiro Vivo também abrem o Gerenciador Unificado.

## 2. Mapa de Módulos Impactados

| Caminho | Papel | Limite de Linhas | Responsabilidade |
| :--- | :--- | :--- | :--- |
| `backend/services/sfx_librarian.py` | `service` | `<= 250` | Inspetor e resolvedor direto de arquivos SFX em memória (zero SQLite) |
| `ui_wx/dialogs/add_sfx_file_dialog.py` | `controller` | `<= 250` | Diálogo acessível para escolher, pré-escutar e ancorar arquivo de áudio do disco |
| `ui_wx/dialogs/scene_events_dialog.py` | `controller` | `<= 1060` (legado) | Gerenciador unificado de eventos ancorados com ações A/Insert, G e salto VST `V` |
| `ui_wx/panels/vst_rack_panel.py` | `controller` | `<= 987` (legado) | Seleção direta de alvo `EVENT` (`select_event_target`) para plugins em SFX ancorado |
