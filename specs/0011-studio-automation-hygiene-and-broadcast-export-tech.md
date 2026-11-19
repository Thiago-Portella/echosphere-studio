# Tech Spec 0011: Automação Elástica, Higiene Híbrida de Diálogo e Exportação Broadcast

## 1. Arquitetura e Papéis (`Role:`)
- `backend/engine/elastic_automation_policy.py` (`Role: policy`): resolução de keyframes a partir de `anchor_word_id` / `anchor_line_id`, geração de envoltória contínua (`S_CURVE` / `LINEAR`) de ganho/pan, processamento Biquad Butterworth LPF/HPF variável por blocos e cálculo de janela `±2s` para pré-escuta.
- `backend/engine/dialogue_hygiene_policy.py` (`Role: policy`): resolução de herança (`line -> cast -> project.settings`), atenuação não-destrutiva de respirações/cliques fora dos núcleos vocálicos das palavras e costura contínua de *Room Tone* mantendo duração exata em amostras.
- `backend/engine/broadcast_chapter_policy.py` (`Role: policy`): extração pura de capítulos por Cena e construção determinística de bytes RIFF `bext`/`cue `/`LIST`, `ID3v2.3` (`TIT2`, `TPE1`, `TALB`, `TRCK`, `TYER`, `TCOP`, `COMM`, `CTOC`, `CHAP`) e bloco `METADATA_block_vorbis_comment` para FLAC.
- `backend/services/studio_pro_service.py` (`Role: service`): orquestração de CRUD de keyframes, pré-escuta silenciosa da rampa, atualização de higiene híbrida, persistência de metadados de publicação e injeção pós-escrita de capítulos/BWF no `ExportService`.
- `ui_wx/dialogs/automation_keyframe_dialog.py` (`Role: controller`): diálogo nativo wxPython (`W`) com foco após `30ms`, edição de parâmetros de rampa/oclusão e pré-escuta `P` silenciosa.
- `ui_wx/dialogs/publication_metadata_dialog.py` (`Role: controller`): diálogo nativo wxPython (`Alt+M`) para Ficha Técnica, modo padrão de higiene e leitura do elenco/capítulos.

## 2. Esquema SQLite e Persistência
- Tabela `scene_events`: nova coluna `automation_json TEXT NOT NULL DEFAULT '[]'` (adicionada em `SCHEMA_SQL` e via `ALTER TABLE` idempotente em `SqliteConnectionManager.ensure_schema`).
- Tabela `dialogue_lines`: nova coluna `hygiene_mode TEXT NOT NULL DEFAULT 'INHERIT'`.
- Tabela `projects.settings_json`: armazena `default_hygiene_mode`, `embed_chapters_on_export`, `publication_author`, `publication_director`, `publication_series`, `publication_episode`, `publication_year`, `publication_copyright`, `publication_synopsis` em `AccessibilitySettings`.
- `project_serializer.py` e `project_repository.py` atualizados para serializar/desserializar ambos os campos mantendo compatibilidade retroativa com snapshots anteriores.

## 3. Integração Binária Seguro em WAV, MP3 e FLAC
- **WAV (`bext` + `cue ` + `LIST`):** Anexa os subchunks word-aligned ao final do container RIFF e atualiza o inteiro `uint32` little-endian nos bytes `4..8` (`riff_size = len(data) - 8`), preservando intacta a abertura por `libsndfile` (`sf.read`).
- **MP3 (`ID3v2.3`):** Remove tag ID3v2 pré-existente no byte `0` (se houver) e prefixa a tag `ID3v2.3` com tamanho synchsafe contendo `CTOC` raiz e `CHAP` por cena.
- **FLAC:** Insere ou substitui o bloco `VORBIS_COMMENT` (tipo `4`) na cadeia de metadata blocks logo após `STREAMINFO` (tipo `0`), atualizando corretamente o bit `is_last` (`0x80`) do último bloco anterior a `frames`.
