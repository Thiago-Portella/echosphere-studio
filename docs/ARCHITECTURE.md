# Arquitetura do Sistema — Echosphere Studio

## 1. Visão Geral e Fluxo de Dependências

```mermaid
flowchart TD
    UI["Controllers: UI wxPython + Rotas FastAPI (main_wx.py, ui_wx/, backend/main.py)"] --> SVC["Services: Orquestração de Domínio (project_service, elevenlabs_service, sfx_librarian, command_parser)"]
    SVC --> DOM["Domain & Policies: Modelos e Políticas Puras (project.py, project_serializer.py, dsp_analyzer.py, spatial_painter.py)"]
    SVC --> PORT["Ports & Storage Facade (backend/storage/__init__.py)"]
    ADP["Adapters: SQLite WAL Duplo (data/echosphere.db, logs/telemetry.db), AudioEngine PortAudio, VST Host, NvdaSpeaker"] -.->|implementa| PORT
```

### Descrição Textual da Arquitetura (Acessível para Leitor de Tela / NVDA)
1. **Camada de Entrada (`controllers` — `main_wx.py`, `ui_wx/main_frame.py`, `ui_wx/controller.py`, `backend/main.py`):** Captura atalhos de teclado em tempo real no Windows, despacha fala e silêncio cirúrgico diretamente para a DLL nativa do NVDA (`nvdaControllerClient64.dll`) e invoca em memória os serviços de domínio.
2. **Camada de Aplicação (`services` — `backend/services/` e `backend/storage/json_to_sqlite_migrator.py`):** Orquestra criação, abertura e salvamento de projetos, inspeção direta de arquivos de áudio sob demanda em memória (`sfx_librarian.py`), síntese neural com timestamps na ElevenLabs, alinhamento Whisper, parser de comandos em linguagem natural (`NFKD`) e migração automática de dados legados.
3. **Núcleo de Domínio e Políticas Puras (`entities`, `values`, `policies` — `backend/models/project.py`, `backend/storage/project_serializer.py`, `backend/engine/dsp_analyzer.py`, `backend/engine/spatial_painter.py`):** Define as estruturas de roteiro (`ProjectModel`, `Act`, `Scene`, `DialogueLine`, `VoiceTrack`, `WordToken`, `AnchoredEvent`), serialização relacional determinística e algoritmos matemáticos de áudio sem efeitos colaterais de disco.
4. **Camada de Adaptadores de Infraestrutura (`adapters` — `backend/storage/*.py`, `backend/engine/audio_engine.py`, `backend/engine/vst_host.py`, `ui_wx/nvda_speaker.py`):** Realiza I/O real em topologia **Dual-SQLite WAL** (`data/echosphere.db` para projetos, snapshots de Undo/Redo, configurações, rascunhos, presets VST e metadados de cache da ElevenLabs; `logs/telemetry.db` para Caixa-Preta), stream de áudio persistente PortAudio e carregamento local dos 60 plugins DSP/VST.

## 2. Onde vive (Mapa Canônico de Módulos)

| Subsistema / Preocupação | Caminho no Repositório | Papel (`Role`) | Invariante Principal |
| :--- | :--- | :--- | :--- |
| Ponto de Entrada Desktop Nativo | `main_wx.py` | `controller` | Inicia servidor local e loop wxPython com suporte a `--version` e `--debug` |
| Controlador In-Process wxPython | `ui_wx/controller.py` | `controller` | Conecta painéis wxPython ao `AppState` e persiste rascunhos em `data/echosphere.db` |
| Janela Principal e Hook Global de Teclas | `ui_wx/main_frame.py` | `controller` | Intercepta `EVT_CHAR_HOOK` global e gerencia as 4 abas + `Alt+2` unificado |
| Ponte Nativa NVDA (`nvdaControllerClient64.dll`) | `ui_wx/nvda_speaker.py` | `adapter` | Fala imediata e silêncio cirúrgico em comandos de escuta crítica |
| Utilitários de Texto do Roteiro UI | `ui_wx/script_text.py` | `policy` | Extração e limpeza pura de tags de áudio `[...]` e formatação de segundos |
| Construtor de Prompt de Perfil de Voz | `ui_wx/voice_profile.py` | `policy` | Normalização `NFKD` e geração de prompt técnico em inglês (`<= 950` chars) |
| Painel 1: Roteiro Vivo | `ui_wx/panels/script_panel.py` | `controller` | Navegação contínua entre cenas, seleção em 2 níveis e atalhos de direção |
| Painel 2: Mixer de 4 Camadas | `ui_wx/panels/mixer_panel.py` | `controller` | Controles de ganho, pan, Mute (`M`), Solo (`S`) e Auto-Ducking (`D`) |
| Painel 3: Rack de Plugins VST/DSP | `ui_wx/panels/vst_rack_panel.py` | `controller` | Gestão de cadeia de 60 plugins em 5 abas semânticas (inclusive eventos `EVENT`) |
| Resolvedor de Alvos e Menu do Rack VST | `ui_wx/panels/vst_rack_targets.py` | `controller` | Resolução hierárquica de alvos com contagem de plugins ativos e busca de camada herdada |
| Painel 4: Configurações e Diagnóstico | `ui_wx/panels/settings_panel.py` | `controller` | Ajuste de dispositivos, auto-save, chave ElevenLabs e restauração de snapshots |
| Diálogo Adicionar Efeito Sonoro Direto (`A`/`Insert`) | `ui_wx/dialogs/add_sfx_file_dialog.py` | `controller` | Seleciona áudio direto do disco ou stem integrado, com audition e ancoragem |
| Diálogo da Paleta de Comandos (`/`) | `ui_wx/dialogs/command_palette_dialog.py` | `controller` | Execução de comandos naturais com restauração de foco após `30ms` |
| Diálogo de Ciclagem Pesquisável (`Ctrl+Tecla`) | `ui_wx/dialogs/cycle_dropdown_dialog.py` | `controller` | Busca incremental `NFKD` posicionada no item ativo (`X de N`) |
| Diálogo de Configuração de Auto-Ducking | `ui_wx/dialogs/ducking_config_dialog.py` | `controller` | Edição de limiar, redução, ataque, release e prioridade espectral |
| Diálogo de Presets de Cadeia FX (`P`) | `ui_wx/dialogs/fx_presets_dialog.py` | `controller` | Aplicação, salvamento e exclusão de presets em `data/echosphere.db` |
| Diálogos de Projeto e Edição de Fala | `ui_wx/dialogs/project_dialogs.py` | `controller` | Criação, abertura/exportação/importação de projetos e inserção/edição de falas |
| Diálogo de Eventos Sonoros da Cena (`E` / `Ctrl+Tab` / `Alt+2`) | `ui_wx/dialogs/scene_events_dialog.py` | `controller` | Gerenciador unificado: adição direta (`A`/`Insert`), geração por IA (`G`), salto para plugins (`V`), edição in-place (volume, pan, pre-roll, Ripple/Overlap) |
| Diálogo Gerenciador Estrutural de Cenas (`Alt+C`) | `ui_wx/dialogs/scene_manager_dialog.py` | `controller` | Criar, dividir, fundir, renomear, reordenar e excluir cenas |
| Diálogo de Catálogo e Design de Vozes (`V`) | `ui_wx/dialogs/voice_catalog_dialog.py` | `controller` | Exploração a custo zero, favoritos (`F7` / `Alt+F`), ordenação (`F8` / `Alt+O`), Voice Design e biblioteca da comunidade |
| Diálogo de Filtros Rápidos e Ordenação (`F2`) | `ui_wx/dialogs/voice_filter_dialog.py` | `controller` | 5 listas de parada única de `Tab` (Gênero, Idade, Idioma, Origem/Estilo e Ordenar por) |
| Diálogo de Regeneração Pós-Troca de Voz | `ui_wx/dialogs/voice_regen_dialog.py` | `controller` | Escolha pós-escalação de voz quando o personagem já possui falas geradas no roteiro |
| Diálogo de Perfil de Voz (`F6` / `Ctrl+P`) | `ui_wx/dialogs/voice_profile_dialog.py` | `controller` | 14 atributos vocais com listas de parada única de `Tab` (`wx.CheckListBox`) |
| Diálogo de Faixas e Camadas de Voz (`Shift+L`) | `ui_wx/dialogs/voice_tracks_dialog.py` | `controller` | Gestão de takes alternativos e camadas em coro com micro-preview |
| Servidor FastAPI e Estado Central (`AppState`) | `backend/main.py` | `controller` | Endpoints HTTP/WebSocket e orquestração em memória com Undo/Redo persistente |
| Fonte Única de Versão SemVer | `backend/version.py` | `adapter` | Define `APP_VERSION`, `BUILD_DATE` e resolução de diretórios do executável |
| Entidades e Valores do Projeto | `backend/models/project.py` | `entity` | Invariantes de `ProjectModel`, `Scene`, `DialogueLine`, `VoiceTrack` e `AnchoredEvent` |
| Motor de Áudio e Stream Persistente | `backend/engine/audio_engine.py` | `service` | Mixagem float32 em memória, cache RAM de WAVs e stream PortAudio sem reabertura |
| Filtros Biquad e Envelopes DSP | `backend/engine/biquad_envelope_dsp.py` | `policy` | Filtros IIR biquad e cálculos puros de envelope de ganho |
| Política de Alinhamento Contínuo de Coro | `backend/engine/chorus_alignment_policy.py` | `policy` | Busca de vale silencioso entre frases e WSOLA contínuo sem cortes intra-frase |
| Política de Agrupamento Fonológico de Coro | `backend/engine/chorus_grouping_policy.py` | `policy` | Segmentação por pontuação/pausas reais e detecção de ataques e vales entre faixas |
| Analisador Acústico e Zero-Crossing | `backend/engine/dsp_analyzer.py` | `policy` | Detecção pura de sync point, LUFS, picos e cruzamento por zero |
| Política Pura de Formatação de Legendas | `backend/engine/subtitle_formatter_policy.py` | `policy` | Geração pura de legendas SRT, WebVTT e roteiro TXT sincronizado |
| Serviço de Exportação de Áudio | `backend/engine/export_service.py` | `service` | Orquestra renderização final estéreo e stems com normalização LUFS |
| Cache LRU de Áudio em Memória | `backend/engine/lru_wav_cache.py` | `adapter` | Cache em RAM com limite de tamanho para carregamento ultrarrápido de WAVs |
| Política Pura de Tom de Sala | `backend/engine/room_tone_policy.py` | `policy` | Gera ruído de conforto estéreo contínuo e loop de ambiência neutra |
| Cache de Mixagem por Cena | `backend/engine/scene_mix_cache.py` | `service` | Invalidação determinística de buffers de cena pré-renderizados |
| Pintor Acústico Espacial | `backend/engine/spatial_painter.py` | `policy` | Presets binaurais, filtragem de oclusão e automação de pan |
| Host de 60 Plugins DSP/VST | `backend/engine/vst_host.py` | `service` | Catálogo local em `assets/plugins/` e processamento float32 sem `NaN`/`Inf` |
| Catálogo de Presets de Fábrica de Cadeias FX | `backend/engine/fx_chain_presets_catalog.py` | `value` | Define os presets de fábrica de cadeias de efeitos combinando plugins nativos, GVST, ReaPlugs e Nyquist |
| Ponte Nativa para Plugins VST2 | `backend/engine/vst2_native_bridge.py` | `adapter` | Carregamento de DLLs VST2 e chamadas de despacho em float32 |
| Alinhador Forçado Acústico | `backend/services/acoustic_forced_aligner.py` | `service` | Alinhamento fino de sílabas e fonemas com áudios de referência |
| Cofre Seguro de Credenciais DPAPI | `backend/services/dpapi_vault.py` | `adapter` | Criptografia DPAPI e persistência segura em banco SQLite |
| Consolidador de Mídias e Limpeza de Takes | `backend/services/media_consolidator.py` | `service` | Empacotamento de WAVs e coleta de lixo de áudios órfãos protegendo banco |
| Ponte IPC de Telemetria e Diagnóstico | `backend/services/telemetry_ipc_bridge.py` | `adapter` | Servidor TCP e despacho de comandos bidirecionais de observabilidade |
| Modelos de Telemetria e Diagnóstico | `backend/services/telemetry_models.py` | `value` | Estruturas de eventos, sanitização de segredos e envelopes MCP |
| Simulador de Passos de Diagnóstico | `backend/services/telemetry_simulator.py` | `service` | Orquestrador de reprodução de passos determinísticos de teste |
| Executores de Comandos do Simulador | `backend/services/telemetry_simulator_cmds.py` | `service` | Execução de ações de comando e atalhos durante simulações |
| Injetores de Teclado do Simulador | `backend/services/telemetry_simulator_keys.py` | `service` | Tradução de teclas e eventos de foco durante simulações |
| Repositório Relacional de Telemetria | `backend/services/telemetry_sqlite_store.py` | `adapter` | Gravação 100% SQLite WAL de sessões, eventos e métricas de desempenho |
| Política Pura de Diagnóstico MCP | `mcp/telemetry_server/diagnostics_policy.py` | `policy` | Heurísticas puras de detecção de gargalos, latência e anomalias de foco |
| Ponte do Motor no Servidor MCP | `mcp/telemetry_server/engine_bridge.py` | `adapter` | Leitura offline de projetos no SQLite e bridge IPC com o aplicativo |
| Catálogo Estático do Servidor MCP | `mcp/telemetry_server/mcp_catalog.py` | `value` | Metadados, descrições e schemas de 12 Tools, 5 Resources e 4 Prompts |
| Ponto de Entrada do Servidor MCP | `mcp/telemetry_server/server.py` | `controller` | Servidor FastMCP padrão sobre STDIO com injeção automática de raiz |
| Repositório de Telemetria MCP | `mcp/telemetry_server/sqlite_repository.py` | `adapter` | Consultas read-only a `telemetry.db` e `echosphere.db` |
| Regras de Governança Estática | `tools/governance_rules.py` | `policy` | Verificação de papéis, tetos de linhas, higiene e integridade documental |
| Diálogo de Exportação de Áudio | `ui_wx/dialogs/export_dialog.py` | `controller` | Interface de exportação estéreo e faixas isoladas com barra de progresso |
| Diálogo de Geração de SFX | `ui_wx/dialogs/generate_sfx_dialog.py` | `controller` | Interface para criação de novos efeitos sonoros com prompts descritivos |
| Diálogo de Salto Rápido | `ui_wx/dialogs/jump_dialog.py` | `controller` | Navegação imediata por tempo ou numeração de ato e cena |
| Guarda Segura de Foco e Teclas wxPython | `ui_wx/focus_guard.py` | `adapter` | Foco assíncrono à prova de destruição C++ e normalização de códigos de tecla |
| Diálogo de Busca Unificada | `ui_wx/dialogs/unified_search_dialog.py` | `controller` | Pesquisa global de texto, efeitos e falas com foco acessível |
| Gerenciador de Conexão e Schema SQLite WAL | `backend/storage/sqlite_connection.py` | `adapter` | Inicializa `data/echosphere.db` em modo WAL com `foreign_keys=ON` e 11 tabelas |
| Serializador Relacional de Projeto | `backend/storage/project_serializer.py` | `policy` | Mapeia `ProjectModel` <-> linhas relacionais e calcula `structural_hash` |
| Repositório Relacional de Projetos | `backend/storage/project_repository.py` | `adapter` | CRUD transacional de `projects`, `project_cast`, `acts`, `scenes`, `dialogue_lines` e `scene_events` |
| Repositório de Snapshots e Undo/Redo | `backend/storage/snapshot_repository.py` | `adapter` | Gerencia backups rotativos e pilhas `Undo/Redo` persistentes em `project_snapshots` |
| Repositório de Configs, Presets, Rascunhos e Cache TTS | `backend/storage/app_kv_repository.py` | `adapter` | Persiste `app_config`, `fx_chain_presets`, `ui_drafts` e `elevenlabs_cache_meta` |
| Migrador Automático JSON -> SQLite | `backend/storage/json_to_sqlite_migrator.py` | `service` | Importa `.echo.json`, `data/*.json` e `elevenlabs_cache/*.json` para `data/echosphere.db` |
| Serviço de Armazenamento de Projetos | `backend/services/project_service.py` | `service` | Orquestra ciclo de vida de projetos, auto-save, backups e exportação/importação |
| Serviço de Síntese e Alinhamento ElevenLabs | `backend/services/elevenlabs_service.py` | `service` | Síntese TTS com cache SHA-256 no SQLite, splicing cirúrgico e catálogo de vozes |
| Serviço de Favoritos e Exclusão de Vozes | `backend/services/voice_favorites_service.py` | `service` | Persistência local de favoritos e adição/remoção de vozes da conta sem escalar elenco |
| Política de Favoritos e Ordenação de Vozes | `backend/services/voice_catalog_policy.py` | `policy` | Ordenação pura por data de salvamento, favoritos, popularidade e filtros do catálogo |
| Política de Fronteira Sintática ElevenLabs v4 | `backend/services/elevenlabs_context_policy.py` | `policy` | Fecha pontuação suspensiva e remove tags de `previous_text`/`next_text` em falas sem `[tag]` inicial |
| Serviço de Inspeção Direta de SFX em Memória | `backend/services/sfx_librarian.py` | `service` | Inspeção DSP sob demanda e resolução de stems sem SQLite (`data/sfx_catalog.db` aposentado) |
| Parser de Comandos Naturais (`NFKD`) | `backend/services/command_parser.py` | `service` | Interpreta comandos da paleta `/` sem sensibilidade a acentos |
| Gravador da Caixa-Preta (Flight Recorder) | `backend/services/agent_telemetry.py` | `service` | Registra telemetria diagnóstica mascarando chaves sensíveis |
| Gerador da História Demo | `backend/services/demo_generator.py` | `service` | Constrói o projeto de demonstração imutável e seus assets sintéticos |
| Utilitário de Comentários do Editor (`//`) | `backend/services/editor_comments.py` | `policy` | Separa notas de direção `//` do texto falado enviado à ElevenLabs |
| Migração de Campos Legados de Modelos | `backend/services/legacy_migration.py` | `policy` | Converte `emotion_cue` legado para tags inline `[...]` |
| Detecção e Normalização de Personagens | `backend/services/speaker_detection.py` | `policy` | Extrai múltiplos interlocutores e normaliza chaves de elenco |
| Ponte de Telemetria Simplificada | `backend/services/telemetry_service.py` | `adapter` | Reexportação compatível de `AgentTelemetryService` e `DiagnosticEvent` |
| Serviço de Alinhamento Whisper | `backend/services/whisper_service.py` | `adapter` | Alinhamento forçado local para gravações de microfone e arquivos importados |
| Instrumento de Voo Único | `tools/dev.py` | `controller` | Executa `doctor`, `build --if-stale` e `check` (governança + suíte completa de testes) |
| Empacotador do Executável Único | `build_exe.py` | `controller` | Incrementa SemVer e compila `EchosphereStudio.exe` via PyInstaller |
| Política Pura de Loop Contínuo e Crossfade | `backend/engine/loop_crossfade_policy.py` | `policy` | Crossfade equal-power cosseno/seno sem cliques e auto-crossfade na mesma camada |
| Serviço de Área de Transferência de SFX | `backend/services/sfx_clipboard_service.py` | `service` | Cópia/colagem de eventos ancorados com VSTs e importação para `assets/sfx_imported/` |
| Adaptador de Área de Transferência e Saída Multi-Fundo | `ui_wx/clipboard_sfx_helper.py` | `adapter` | Integração `Ctrl+C`/`Ctrl+V`/`Ctrl+Shift+V`/`Ctrl+Shift+C` e seletor `Alt+E` em wxPython |
| Tópicos Práticos "Como Fazer" do Manual | `ui_wx/manual_topics_howto.py` | `value` | Catálogo imutável de categorias e primeiras receitas passo a passo do manual |
| Receitas Complementares do Manual | `ui_wx/manual_topics_extra.py` | `value` | Catálogo imutável complementar de fluxos de trabalho passo a passo |
| Referência de Atalhos e Paleta do Manual | `ui_wx/manual_topics_panels.py` | `value` | Catálogo imutável de atalhos por painel e comandos naturais da paleta `/` |
| Política de Busca do Manual Interativo | `ui_wx/manual_catalog_policy.py` | `policy` | Normalização `NFKD`, busca ranqueada pura e formatação acessível para NVDA |
| Diálogo do Manual Interativo (`Shift+F1`) | `ui_wx/dialogs/user_manual_dialog.py` | `controller` | Consulta pesquisável no estúdio com leitura completa e cópia de comandos |
| Política de Empilhamento de Pintura Acústica | `backend/engine/spatial_stack_policy.py` | `policy` | Empilhamento de presets espaciais como plugin nativo `native.acoustic_painter` na `fx_chain` |
| Política de Automação Elástica por Palavra | `backend/engine/elastic_automation_policy.py` | `policy` | Curvas S-Curve/Linear de ganho, pan e Biquad LPF/HPF ancoradas em `word_id` |
| Política de Higiene Híbrida de Diálogo | `backend/engine/dialogue_hygiene_policy.py` | `policy` | Atenuação não-destrutiva de respirações, de-click e costura contínua de Room Tone |
| Política de Capítulos e BWF Broadcast | `backend/engine/broadcast_chapter_policy.py` | `policy` | Geração pura de chunks RIFF `bext`/`cue`, frames `ID3v2 CHAP` e tags FLAC |
| Serviço Profissional de Estúdio | `backend/services/studio_pro_service.py` | `service` | Orquestração de keyframes de automação, higiene vocal, metadados e empacotamento BWF |
| Diálogo de Automação Elástica (`W`) | `ui_wx/dialogs/automation_keyframe_dialog.py` | `controller` | Editor de keyframes ancorados em palavras com pré-escuta silenciosa `±2s` (`P`) |
| Diálogo de Ficha Técnica e Capítulos (`Alt+M`) | `ui_wx/dialogs/publication_metadata_dialog.py` | `controller` | Edição de autor, diretor, série, episódio, higiene padrão e resumo de capítulos |
| Política Pura de Convolução Acústica por Cena | `backend/engine/scene_convolution_policy.py` | `policy` | Geração determinística de IRs por ambiente, convolução e atenuação por distância |
| Política Pura de Edição Cirúrgica de SFX | `backend/engine/sfx_surgical_dsp_policy.py` | `policy` | Corte não-destrutivo, afinação, velocidade, reverso, curvas de fade e sidechain |
| Política Pura de Direção Vocal e Nivelamento | `backend/engine/dialogue_leveler_policy.py` | `policy` | Léxico fonético, Auto-Level dramático, micro-pausa interna e comping de takes |
| Política Pura de Canal Master e Inspetor | `backend/engine/mix_anomaly_inspector_policy.py` | `policy` | Estágio Master com modo mono e varredura de anomalias acústicas e pré-voo |
| Serviço Orquestrador Profissional do Estúdio | `backend/services/workstation_pro_service.py` | `service` | Master Bus, inspetor, pré-voo, nivelamento, micro-pausa, comping e comparação A/B |
| Serviço de Pacotes Portáteis e Bíblia de Elenco | `backend/services/echopack_archive_service.py` | `service` | Empacotamento autônomo `.echopack` e importação de elenco entre episódios |
| Adaptador de Ações Profissionais da Janela Principal | `ui_wx/studio_pro_actions.py` | `adapter` | Fluxos de Pré-Voo, anomalias no Mixer, histórico Undo, Bíblia e `.echopack` |
| Editor Cirúrgico de Efeito Sonoro (`E` / `F2`) | `ui_wx/dialogs/sfx_surgical_dialog.py` | `controller` | Edição de Trim, Sync Point, Pitch, velocidade, reverso, curva e sidechain |
| Diálogos de Pré-Voo, Anomalias e Direção Expressiva | `ui_wx/dialogs/studio_diagnostics_dialogs.py` | `controller` | Lista saltável de anomalias/pré-voo (`F9`/`Shift+H`) e direção/léxico (`Alt+V`) |
| Política Pura de Limiter True-Peak em Blocos | `backend/engine/true_peak_limiter_policy.py` | `policy` | Coerção estéreo `(N, 2)` finita, medição True-Peak 4x e limiter com lookahead sem OOM |
| Política Pura de Fallbacks DSP de Plugins | `backend/engine/vst_dsp_fallbacks_policy.py` | `policy` | Processamento multibanda LR4, phase vocoder, janela Hanning, crossover e normalização mono |
| Serviço de Renderização por Cena e Barramentos | `backend/engine/scene_bus_render_service.py` | `service` | Renderiza cena local, envio individual de IR por fala, eventos e hierarquia de voz |
| Política Pura da Paleta de Comandos `/` | `backend/services/command_parser_policy.py` | `policy` | Normalização NFC/NFKD, extração de prefixos, offsets, volume, timing e EQ da paleta |
| Política Pura de Metadados e IDs de SFX | `backend/services/sfx_metadata_policy.py` | `policy` | Metadados semânticos, ranqueamento em memória e alocação determinística de IDs |
| Política Pura de Preservação de Âncoras SFX | `backend/services/elevenlabs_anchor_policy.py` | `policy` | Preservação de `anchor_word_id` em palavras repetidas e realocação proporcional |
| Política Pura de Faixas e Raiz de Coros | `backend/services/elevenlabs_chorus_policy.py` | `policy` | Pareamento de faixas de coro por locutor, escolha de raiz e sincronia de texto |
| Política Pura de Regeneração de Trecho TTS | `backend/services/elevenlabs_segment_policy.py` | `policy` | Auto-cura de alinhamento de faixas e reconstrução monotônica de tokens regenerados |
| Política Pura de Linha do Tempo e Undo do Roteiro | `backend/services/script_timeline_policy.py` | `policy` | Recuo seguro de Pre-Roll, realocação de eventos em exclusão e classificação NFKD de Undo |
