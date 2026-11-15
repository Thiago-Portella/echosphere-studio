# Tech Spec 0006: Desenho Interno de Favoritos e Ordenação do Catálogo de Vozes

## 1. Decisões Técnicas Congeladas
- **Decided:** Extrair uma política pura `backend/services/voice_catalog_policy.py` (`# Role: policy`, `<= 250` linhas, zero I/O) responsável pelo cálculo determinístico de timestamps de salvamento (`saved_at_unix`), estado de favorito/remoção da conta e algoritmos de ordenação para `Minhas Vozes` (`recent`, `favorites`, `default`, `name_asc`) e `Comunidade` (`recent`, `popular`, `trending`, `name_asc`).
- **Decided:** Extrair `VoiceFilterDialog` e `VoiceChangeRegenDialog` de `ui_wx/dialogs/voice_catalog_dialog.py` para `ui_wx/dialogs/voice_filter_dialog.py` (`# Role: controller`, `<= 250` linhas) e `ui_wx/dialogs/voice_regen_dialog.py` (`# Role: controller`, `<= 250` linhas), reduzindo o tamanho de `ui_wx/dialogs/voice_catalog_dialog.py` bem abaixo da catraca de `2495` linhas e mantendo re-exportação compatível.
- **Decided:** Persistir os metadados locais de vozes favoritadas/salvas (`voice_favorites_v1` com mapa `{voice_id: saved_at_unix}` e conjunto de vozes desfavoritadas) na tabela `app_config` de `data/echosphere.db` via `SqliteAppKvRepository`, combinando-os com os campos reais retornados por `GET /v1/voices` (`created_at_unix`, `favorited_at_unix`, `is_bookmarked`, `sharing.status == "copied"`, `sharing.date_unix`, `sharing.original_voice_id`).
- **Decided:** Expor no backend `POST /api/elevenlabs/voices/favorite` (`toggle_elevenlabs_voice_favorite`) e `POST /api/elevenlabs/voices/delete` (`delete_elevenlabs_voice`), registrando todos os eventos estruturados no `AgentTelemetryService` (`ELEVENLABS_VOICE_FAVORITE_TOGGLED`, `ELEVENLABS_VOICE_DELETED`, `VOICE_SORT_CHANGED`).

## 2. Mapa de Módulos e Papéis (Proibido `utils`/`helpers`, Teto <= 250 linhas)

| Arquivo / Classe | Papel (`Role`) | Responsabilidade Única | Colaboradores Permitidos |
| :--- | :--- | :--- | :--- |
| `backend/services/voice_catalog_policy.py` | `policy` | Ordenação pura, normalização de `saved_at_unix` e regras de elegibilidade de favorito/exclusão | Tipos nativos Python |
| `backend/services/voice_favorites_service.py` | `service` | Persistência local de favoritos e alternância/remoção de vozes da conta ElevenLabs sem escalar elenco | `voice_catalog_policy`, `SqliteAppKvRepository`, `AgentTelemetryService` |
| `ui_wx/dialogs/voice_filter_dialog.py` | `controller` | Diálogo `F2` com 5 listas de parada única de `Tab` (Gênero, Idade, Idioma, Origem/Estilo e Ordenação) | `StudioController`, `voice_catalog_policy` |
| `ui_wx/dialogs/voice_regen_dialog.py` | `controller` | Diálogo modal de confirmação de regeneração pós-troca de voz de personagem | `StudioController` |
| `ui_wx/dialogs/voice_catalog_dialog.py` | `controller` | Catálogo de vozes com atalhos `F7`/`Alt+F`/`Delete` para favoritar/remover e `Alt+O`/`F8`/`F2` para ordenar | `backend.main`, `StudioController`, `voice_filter_dialog`, `voice_regen_dialog` |
| `backend/services/elevenlabs_service.py` | `service` | Integração com `GET /v1/voices`, `POST /v1/voices/add/...`, `DELETE /v1/voices/{id}` e `GET /v1/shared-voices` com `sort` | `voice_catalog_policy`, `SqliteAppKvRepository`, `AgentTelemetryService` |
| `backend/main.py` | `controller` | Rotas FastAPI `/api/elevenlabs/voices`, `/api/elevenlabs/voices/favorite`, `/api/elevenlabs/voices/delete` e `/api/elevenlabs/community/voices` | `ElevenLabsDialogueService` |
