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
| Adaptador de Governança Estática | `tools/governance_rules.py` | `adapter` | Varredura de disco de papéis, catraca de linhas, higiene e frescor de artefatos |
| Política Pura de Análise AST e Frescor | `tools/governance_ast_policy.py` | `policy` | Análise AST pura de pureza de `Role`, `except` silencioso, `pytest.skip` e `mtime` |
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
| Instrumento de Voo Único | `tools/dev.py` | `controller` | Executa `doctor`, `build --if-stale`, `check` e `cov` (governança + suíte completa de testes e cobertura paralela) |
| Executor Paralelo de Cobertura | `tools/coverage_runner.py` | `service` | Executa `coverage run --parallel-mode` nos shards de teste, combina resultados e gera resumo de produção |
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
| Política Pura de Limitador e Ganho em Tempo Real | `backend/engine/realtime_limiter_policy.py` | `policy` | Estágio mestre leve O(N) para prévia interativa com compressão suave e proteção de pico |
| Política Pura de Fatiamento de Janela de Eventos | `backend/engine/event_window_slice_policy.py` | `policy` | Corte cirúrgico por amostra de laços e bordas de eventos sonoros com crossfade de janela |
| Transmissor Progressivo de Reprodução em Janela | `backend/engine/playback_streamer.py` | `service` | Renderização progressiva em blocos de 2.5s/4.0s cancelável por geração e empurrão em fila |
| Política Pura de Coalescência de Desfazer | `backend/services/undo_coalesce_policy.py` | `policy` | Janela determinística de 600ms para agrupar ajustes rápidos sobre a mesma fala ou evento |
| Trabalhador Assíncrono de Persistência SQLite | `backend/storage/async_persistence_worker.py` | `adapter` | Gravação com atraso de 350ms em produção, execução síncrona em testes e flush garantido |
| Escritor Assíncrono Persistente de Telemetria | `backend/services/telemetry_async_writer.py` | `adapter` | Conexão WAL persistente e fila em segundo plano para registro não-bloqueante de eventos |
| Anchored Events Mixin | `backend/engine/audio/anchored_events_mixin.py` | `service` | Mixin de serviço para ancoragem e atualização in-place de eventos sonoros |
| Audition Render Mixin | `backend/engine/audio/audition_render_mixin.py` | `service` | Mixin de serviço para audição contextual in-place, micro-loop e earcons |
| Batch Cleanup Mixin | `backend/engine/audio/batch_cleanup_mixin.py` | `service` | Mixin de serviço para limpeza em lote de voz e aplicação cirúrgica de Clip Gain |
| Chorus Align Mixin | `backend/engine/audio/chorus_align_mixin.py` | `service` | Mixin de serviço para calibração e alinhamento elástico de coro multi-personagem |
| Chorus Breath Cut Policy | `backend/engine/audio/chorus_breath_cut_policy.py` | `policy` | Política pura de corte de respirações, detecção de ataques e divisão de frases para coro |
| Chorus Warp Policy | `backend/engine/audio/chorus_warp_policy.py` | `policy` | Política pura de warp elástico WSOLA, sincronização de ataques e reconstrução de faixas em coro |
| Cleanup Clip Dsp Policy | `backend/engine/audio/cleanup_clip_dsp_policy.py` | `policy` | Políticas puras de DSP para atenuação de respirações, corte de pausas e Clip Gain cirúrgico |
| Device Registry Mixin | `backend/engine/audio/device_registry_mixin.py` | `adapter` | Mixin adaptador para descoberta e deduplicação de dispositivos de áudio PortAudio |
| Dramatic Pause Mixin | `backend/engine/audio/dramatic_pause_mixin.py` | `service` | Mixin de serviço para pausa dramática entre falas e inspeção acústica do momento ativo |
| Event Anchor Policy | `backend/engine/audio/event_anchor_policy.py` | `policy` | Políticas puras de validação, atualização in-place e resumo de eventos ancorados |
| Facade Lookup | `backend/engine/audio/facade_lookup.py` | `adapter` | Consulta dinâmica a símbolos globais da fachada para preservar monkeypatches de testes |
| Import Mixin | `backend/engine/audio/import_mixin.py` | `service` | Mixin de serviço para importação de arquivos de áudio externos e alinhamento à timeline |
| Mix Render Mixin | `backend/engine/audio/mix_render_mixin.py` | `service` | Mixin de serviço para renderização de mixagem completa, cenas isoladas e barramentos de voz |
| Playback Cursor Policy | `backend/engine/audio/playback_cursor_policy.py` | `policy` | Políticas puras de resolução de cursor, pré-rolagem contínua e fatiamento de reprodução |
| Playback Refresh Mixin | `backend/engine/audio/playback_refresh_mixin.py` | `service` | Mixin de serviço para atualização em tempo real e micro-preview após ajuste de parâmetro |
| Playback Story Mixin | `backend/engine/audio/playback_story_mixin.py` | `service` | Mixin de serviço para reprodução da história a partir do cursor nos modos isolado e contínuo |
| Recording Mixin | `backend/engine/audio/recording_mixin.py` | `adapter` | Mixin adaptador para gravação por microfone, overdub e monitoração de fala |
| Stream Transport Mixin | `backend/engine/audio/stream_transport_mixin.py` | `adapter` | Mixin adaptador para transporte PortAudio persistente, fila de playback e monitoração |
| Timeline Ripple Policy | `backend/engine/audio/timeline_ripple_policy.py` | `policy` | Políticas puras de busca na timeline, propagação ripple e resolução de janelas de eventos |
| Timeline Sync Mixin | `backend/engine/audio/timeline_sync_mixin.py` | `service` | Mixin de serviço para sincronização temporal, ripple entre falas e janelas de eventos |
| Wav Cache Mixin | `backend/engine/audio/wav_cache_mixin.py` | `service` | Mixin de serviço para cache LRU em RAM, resolução de takes e busca na timeline |
| Waveform Splice Policy | `backend/engine/audio/waveform_splice_policy.py` | `policy` | Políticas puras de DSP para emenda de palavras, cruzamento por zero, earcons e monitoração |
| Window Render Mixin | `backend/engine/audio/window_render_mixin.py` | `service` | Mixin de serviço para higiene, automação elástica, estágio master e fatiamento de janelas |
| Word Cut Mixin | `backend/engine/audio/word_cut_mixin.py` | `service` | Mixin de serviço para corte destrutivo de palavras ou trechos com Zero-Crossing e Ripple |
| Loudness Lufs Policy | `backend/engine/dsp/loudness_lufs_policy.py` | `policy` | Política pura de medição LUFS ITU-R BS.1770-4, True Peak e normalização |
| Mix Health Probes Policy | `backend/engine/dsp/mix_health_probes_policy.py` | `policy` | Política pura de saúde de mixagem, sonda de compressão e solo de banda de EQ |
| Semantic Xray Frames Policy | `backend/engine/dsp/semantic_xray_frames_policy.py` | `policy` | Política pura de detecção de clipping, pausas longas e respirações no Raio-X |
| Semantic Xray Policy | `backend/engine/dsp/semantic_xray_policy.py` | `policy` | Política pura de orquestração do Raio-X Semântico e detecção impulsiva/transientes |
| Zero Crossing Policy | `backend/engine/dsp/zero_crossing_policy.py` | `policy` | Política pura de sanitização finita, busca de Zero-Crossing e ponto de sincronia |
| Export Delivery Adapter | `backend/engine/export_delivery_adapter.py` | `adapter` | Adaptador de gravação SoundFile, legendas e entrega Master / Cenas Separadas |
| Export Scope Policy | `backend/engine/export_scope_policy.py` | `policy` | Políticas puras de escopo, janelamento temporal, reamostragem e higienização de nomes |
| Export Stem Render Adapter | `backend/engine/export_stem_render_adapter.py` | `adapter` | Adaptador de exportação de 4 Stems sincronizados e faixas isoladas por personagem |
| Export Types | `backend/engine/export_types.py` | `value` | Tipos imutáveis, presets de volume e opções normalizadas do motor de exportação |
| Catalog Native Specs | `backend/engine/vst/catalog_native_specs.py` | `value` | Definições imutáveis do catálogo nativo de plugins e conjuntos de isenção |
| Gvst Core Specs | `backend/engine/vst/gvst_core_specs.py` | `value` | Especificações semânticas dos plugins GVST principais (gband a gmax) |
| Gvst Fx Specs | `backend/engine/vst/gvst_fx_specs.py` | `value` | Especificações semânticas dos plugins GVST de espaço, modulação e saturação |
| Nyquist Plugin Specs | `backend/engine/vst/nyquist_plugin_specs.py` | `value` | Especificações dos 21 plugins Nyquist (.ny) e consolidação do catálogo importado |
| Reaplugs Plugin Specs | `backend/engine/vst/reaplugs_plugin_specs.py` | `value` | Especificações semânticas dos 11 plugins da suíte ReaPlugs (REAPER) |
| Vst2 Param Mapper | `backend/engine/vst/vst2_param_mapper.py` | `policy` | Política pura de mapeamento e normalização de parâmetros para plugins VST2 |
| Vst Chain Processor | `backend/engine/vst/vst_chain_processor.py` | `service` | Orquestração de cadeia VST com Auto-Gain Match e despacho via ponte VST2 |
| Vst Core Dsp Dispatch | `backend/engine/vst/vst_core_dsp_dispatch.py` | `policy` | Política pura de despacho DSP para EQ, dinâmica, reverb, delay e pitch |
| Vst Fx Dsp Dispatch | `backend/engine/vst/vst_fx_dsp_dispatch.py` | `policy` | Política pura de despacho DSP para efeitos espaciais, espectrais, reparo e texturas |
| Vst Scanner Factory | `backend/engine/vst/vst_scanner_factory.py` | `service` | Serviço de descoberta de plugins no workspace, classificação e instanciação |
| Dialogue Line | `backend/models/schema/dialogue_line.py` | `entity` | Submódulo dialogue line |
| Dialogue Migration Policy | `backend/models/schema/dialogue_migration_policy.py` | `policy` | Submódulo dialogue migration policy |
| Dialogue Track Ops | `backend/models/schema/dialogue_track_ops.py` | `policy` | Submódulo dialogue track ops |
| Enums And Plugins | `backend/models/schema/enums_and_plugins.py` | `value` | Submódulo enums and plugins |
| Project Root | `backend/models/schema/project_root.py` | `entity` | Submódulo project root |
| Timeline Events | `backend/models/schema/timeline_events.py` | `entity` | Submódulo timeline events |
| App State | `backend/routes/app_state.py` | `service` | Submódulo app state |
| App State Lifecycle | `backend/routes/app_state_lifecycle.py` | `service` | Submódulo app state lifecycle |
| Command Diagnostic Routes | `backend/routes/command_diagnostic_routes.py` | `controller` | Submódulo command diagnostic routes |
| Elevenlabs Community Synth Routes | `backend/routes/elevenlabs_community_synth_routes.py` | `controller` | Submódulo elevenlabs community synth routes |
| Elevenlabs Voice Routes | `backend/routes/elevenlabs_voice_routes.py` | `controller` | Submódulo elevenlabs voice routes |
| Project Audio Routes | `backend/routes/project_audio_routes.py` | `controller` | Submódulo project audio routes |
| Project Storage Routes | `backend/routes/project_storage_routes.py` | `controller` | Submódulo project storage routes |
| Project Undo Mixer Routes | `backend/routes/project_undo_mixer_routes.py` | `controller` | Submódulo project undo mixer routes |
| Project Undo Service | `backend/routes/project_undo_service.py` | `service` | Submódulo project undo service |
| Scene Ops Service | `backend/routes/scene_ops_service.py` | `service` | Submódulo scene ops service |
| Scenes Routes | `backend/routes/scenes_routes.py` | `controller` | Submódulo scenes routes |
| Schemas Elevenlabs Vst | `backend/routes/schemas_elevenlabs_vst.py` | `value` | Submódulo schemas elevenlabs vst |
| Schemas Project Audio | `backend/routes/schemas_project_audio.py` | `value` | Submódulo schemas project audio |
| Schemas Script Tracks | `backend/routes/schemas_script_tracks.py` | `value` | Submódulo schemas script tracks |
| Schemas Sfx | `backend/routes/schemas_sfx.py` | `value` | Submódulo schemas sfx |
| Script Editing Routes | `backend/routes/script_editing_routes.py` | `controller` | Submódulo script editing routes |
| Script Insert Service | `backend/routes/script_insert_service.py` | `service` | Submódulo script insert service |
| Script Lines Service | `backend/routes/script_lines_service.py` | `service` | Submódulo script lines service |
| Script Timing Record Routes | `backend/routes/script_timing_record_routes.py` | `controller` | Submódulo script timing record routes |
| Sfx Clipboard Gen Routes | `backend/routes/sfx_clipboard_gen_routes.py` | `controller` | Submódulo sfx clipboard gen routes |
| Sfx Operations Service | `backend/routes/sfx_operations_service.py` | `service` | Submódulo sfx operations service |
| Spatial Peaks Service | `backend/routes/spatial_peaks_service.py` | `service` | Submódulo spatial peaks service |
| Track Pan Service | `backend/routes/track_pan_service.py` | `service` | Submódulo track pan service |
| Tracks Routes | `backend/routes/tracks_routes.py` | `controller` | Submódulo tracks routes |
| Transport Sfx Routes | `backend/routes/transport_sfx_routes.py` | `controller` | Submódulo transport sfx routes |
| Volume Character Service | `backend/routes/volume_character_service.py` | `service` | Submódulo volume character service |
| Volume Scope Service | `backend/routes/volume_scope_service.py` | `service` | Submódulo volume scope service |
| Vst Chain Resolver | `backend/routes/vst_chain_resolver.py` | `service` | Submódulo vst chain resolver |
| Vst Core Routes | `backend/routes/vst_core_routes.py` | `controller` | Submódulo vst core routes |
| Vst Plugins Service | `backend/routes/vst_plugins_service.py` | `service` | Submódulo vst plugins service |
| Vst Presets Routes | `backend/routes/vst_presets_routes.py` | `controller` | Submódulo vst presets routes |
| Vst Presets Service | `backend/routes/vst_presets_service.py` | `service` | Submódulo vst presets service |
| Vst Probe Service | `backend/routes/vst_probe_service.py` | `service` | Submódulo vst probe service |
| Ambience Music Commands | `backend/services/commands/ambience_music_commands.py` | `service` | Submódulo ambience music commands |
| Chorus Timing Stem Commands | `backend/services/commands/chorus_timing_stem_commands.py` | `service` | Submódulo chorus timing stem commands |
| Cut Eq Commands | `backend/services/commands/cut_eq_commands.py` | `service` | Submódulo cut eq commands |
| Discovery Telemetry Commands | `backend/services/commands/discovery_telemetry_commands.py` | `service` | Submódulo discovery telemetry commands |
| Elevenlabs Take Commands | `backend/services/commands/elevenlabs_take_commands.py` | `service` | Submódulo elevenlabs take commands |
| Elevenlabs Voice Commands | `backend/services/commands/elevenlabs_voice_commands.py` | `service` | Submódulo elevenlabs voice commands |
| Plugin Commands | `backend/services/commands/plugin_commands.py` | `service` | Submódulo plugin commands |
| Project Backup Commands | `backend/services/commands/project_backup_commands.py` | `service` | Submódulo project backup commands |
| Sfx Cleanup Commands | `backend/services/commands/sfx_cleanup_commands.py` | `service` | Submódulo sfx cleanup commands |
| Spatial Mix Commands | `backend/services/commands/spatial_mix_commands.py` | `service` | Submódulo spatial mix commands |
| Studio Pro Scene Commands | `backend/services/commands/studio_pro_scene_commands.py` | `service` | Submódulo studio pro scene commands |
| Volume Commands | `backend/services/commands/volume_commands.py` | `service` | Submódulo volume commands |
| Demo Audio Synth | `backend/services/demo_audio_synth.py` | `adapter` | Submódulo demo audio synth |
| Demo Stems Catalog | `backend/services/demo_stems_catalog.py` | `policy` | Submódulo demo stems catalog |
| Demo Story Catalog | `backend/services/demo_story_catalog.py` | `policy` | Submódulo demo story catalog |
| Cache Hydration Mixin | `backend/services/elevenlabs/cache_hydration_mixin.py` | `service` | Mixin de hidratação automática de falas a partir do cache neural ElevenLabs em disco/SQLite |
| Catalog Merge Mixin | `backend/services/elevenlabs/catalog_merge_mixin.py` | `service` | Mixin de consulta e fusão do catálogo ao vivo (GET /v1/voices) com o catálogo curado |
| Catalog Search Mixin | `backend/services/elevenlabs/catalog_search_mixin.py` | `service` | Mixin de escalação de elenco por personagem e busca/filtragem no catálogo de vozes |
| Community Catalog Data | `backend/services/elevenlabs/community_catalog_data.py` | `value` | Presets legados de emoção, catálogo curado da comunidade e texto padrão de Voice Design |
| Community Filter Policy | `backend/services/elevenlabs/community_filter_policy.py` | `policy` | Políticas puras de normalização, inferência de perfil, filtragem e favoritos da comunidade |
| Community Voice Add Mixin | `backend/services/elevenlabs/community_voice_add_mixin.py` | `service` | Mixin de adição de vozes compartilhadas da comunidade à conta e elenco |
| Community Voices Mixin | `backend/services/elevenlabs/community_voices_mixin.py` | `service` | Mixin de busca na Biblioteca Pública da Comunidade ElevenLabs (Shared Voice Library) |
| Config Auth Mixin | `backend/services/elevenlabs/config_auth_mixin.py` | `service` | Mixin de inicialização, credenciais, metadados de cache e modo de qualidade ElevenLabs |
| Dialogue Gen Commit Mixin | `backend/services/elevenlabs/dialogue_gen_commit_mixin.py` | `service` | Mixin de orquestração e commit final da geração de fala (`generate_dialogue_line`) |
| Dialogue Gen Prep Service | `backend/services/elevenlabs/dialogue_gen_prep_service.py` | `service` | Serviço de validação, contexto dramático, elenco e consulta de cache para `generate_dialogue_line` |
| Dialogue Gen Synth Service | `backend/services/elevenlabs/dialogue_gen_synth_service.py` | `service` | Serviço de execução de síntese TTS, fallback de voz restrita/offline e velocidade para diálogos |
| Dialogue Track Builder Service | `backend/services/elevenlabs/dialogue_track_builder_service.py` | `service` | Serviço de criação e atualização de VoiceTrack espacial/FX durante geração de diálogo |
| Favorites Quota Mixin | `backend/services/elevenlabs/favorites_quota_mixin.py` | `service` | Mixin de favoritos, remoção de vozes da conta e consulta de saldo/cota ElevenLabs |
| Line Text Edit Mixin | `backend/services/elevenlabs/line_text_edit_mixin.py` | `service` | Mixin de edição de texto/personagem da fala e cálculo do hash SHA-256 de cache |
| Local Synth And Line Ops Mixin | `backend/services/elevenlabs/local_synth_and_line_ops_mixin.py` | `service` | Mixin de síntese vocal local expressiva e utilitários de linha/ripple/âncoras |
| Profile Lexicon Audience | `backend/services/elevenlabs/profile_lexicon_audience.py` | `value` | Léxico PT->EN de público-alvo e características negativas a evitar no Perfil de Voz |
| Profile Lexicon Basic | `backend/services/elevenlabs/profile_lexicon_basic.py` | `value` | Léxico PT->EN de idioma, textura, ritmo, entonação e emoção do Construtor de Perfil de Voz |
| Profile Lexicon Persona | `backend/services/elevenlabs/profile_lexicon_persona.py` | `value` | Léxico PT->EN de arquétipos e contextos de uso do Construtor de Perfil de Voz |
| Segment Regen Mixin | `backend/services/elevenlabs/segment_regen_mixin.py` | `service` | Mixin de orquestração de regeneração e emenda de trecho (`regenerate_line_segment`) |
| Segment Regen Prep Service | `backend/services/elevenlabs/segment_regen_prep_service.py` | `service` | Serviço de validação, carga do áudio fonte e preparação de contexto para regeneração de trecho |
| Segment Regen Splice Adapter | `backend/services/elevenlabs/segment_regen_splice_adapter.py` | `adapter` | Adaptador DSP e I/O para recorte, cruzamento por zero e emenda crossfade de trechos |
| Segment Regen Synth Service | `backend/services/elevenlabs/segment_regen_synth_service.py` | `service` | Serviço de síntese e cache para regeneração de trecho de fala (`regenerate_line_segment`) |
| Sfx Catalog Data | `backend/services/elevenlabs/sfx_catalog_data.py` | `value` | Dicionários de mapeamento PT->EN para adaptação de prompts de efeitos sonoros |
| Sfx Generation Mixin | `backend/services/elevenlabs/sfx_generation_mixin.py` | `service` | Mixin de adaptação de prompts e geração de efeitos sonoros (API ElevenLabs + fallback procedural) |
| Sfx Synthesis Policy | `backend/services/elevenlabs/sfx_synthesis_policy.py` | `policy` | Políticas puras de normalização, tradução PT->EN e síntese procedural de efeitos sonoros |
| Tts Client Alignment Mixin | `backend/services/elevenlabs/tts_client_alignment_mixin.py` | `adapter` | Adaptador HTTP `/with-timestamps`, decodificação estéreo e alinhamento de palavras |
| Voice Catalog Data | `backend/services/elevenlabs/voice_catalog_data.py` | `value` | Catálogo base, mapa de modelos e traduções estáticas de vozes ElevenLabs |
| Voice Design Previews Mixin | `backend/services/elevenlabs/voice_design_previews_mixin.py` | `service` | Mixin de geração de 3 amostras de Voice Design via API ElevenLabs ou fallback formântico |
| Voice Design Profile Mixin | `backend/services/elevenlabs/voice_design_profile_mixin.py` | `service` | Mixin do Construtor de Perfil de Voz (wrappers de política e atualização de elenco) |
| Voice Design Sanitize Policy | `backend/services/elevenlabs/voice_design_sanitize_policy.py` | `policy` | Políticas puras de recuperação JSON, sanitização etária e fallback seguro de Voice Design |
| Voice Design Save Mixin | `backend/services/elevenlabs/voice_design_save_mixin.py` | `service` | Mixin de criação permanente de voz desenhada na conta ElevenLabs e catálogo local |
| Voice Layer Mixin | `backend/services/elevenlabs/voice_layer_mixin.py` | `service` | Mixin de anexação de camada de voz adicional (`append_voice_layer`) em falas do roteiro |
| Voice Layer Synth Service | `backend/services/elevenlabs/voice_layer_synth_service.py` | `service` | Serviço de síntese e cache para anexação de camada de voz (`append_voice_layer`) |
| Voice Preview Mixin | `backend/services/elevenlabs/voice_preview_mixin.py` | `adapter` | Adaptador de pré-escuta a custo zero (CDN cache + fallback formântico) para amostras de voz |
| Voice Profile Prompt Policy | `backend/services/elevenlabs/voice_profile_prompt_policy.py` | `policy` | Políticas puras de construção de texto de amostra e prompt do Construtor de Perfil de Voz |
| Voice Profile Pt Policy | `backend/services/elevenlabs/voice_profile_pt_policy.py` | `policy` | Políticas puras de formatação de descrição em português do Perfil de Voz |
| Autosave Config Policy | `backend/services/project/autosave_config_policy.py` | `policy` | Políticas puras e construtores determinísticos para configuração de salvamento automático e projetos |
| Project Backup Io Service | `backend/services/project/project_backup_io_service.py` | `service` | Serviço de backups rotativos, configuração de salvamento automático e importação/exportação `.echo.json` |
| Project Conflict Service | `backend/services/project/project_conflict_service.py` | `service` | Serviço de quarentena de conflitos e ingestão segura de arquivos `.echo.json` soltos |
| Project Lifecycle Service | `backend/services/project/project_lifecycle_service.py` | `service` | Serviço de ciclo de vida de projetos: criação, salvamento, abertura e listagem |
| Project Pointer Service | `backend/services/project/project_pointer_service.py` | `service` | Serviço de gerenciamento de ponteiro do último projeto e restauração de sessão |
| Drafts And Telemetry | `ui_wx/controller_parts/drafts_and_telemetry.py` | `adapter` | Persistência de rascunhos em KV SQLite, fala NVDA e telemetria na Caixa-Preta |
| Generation Queue | `ui_wx/controller_parts/generation_queue.py` | `service` | Gerenciamento e consulta da fila de geração de áudio em segundo plano |
| Generation Worker | `ui_wx/controller_parts/generation_worker.py` | `service` | Trabalhador em segundo plano da fila de síntese ElevenLabs |
| Panel Catalog | `ui_wx/controller_parts/panel_catalog.py` | `value` | Constantes de painéis, ajuda contextual e estrutura de job de geração |
| Playback Transport | `ui_wx/controller_parts/playback_transport.py` | `controller` | Busca no roteiro e controle de transporte de áudio (Play, Pause e Cursor) |
| Project Commands | `ui_wx/controller_parts/project_commands.py` | `controller` | Comandos de projeto, histórico, paleta natural, autosave, efeitos e exportação |
| Command Palette Catalog | `ui_wx/dialogs/command_palette_catalog.py` | `value` | Catálogo de sugestões e filtragem NFKD da Paleta de Comandos Natural (`/`) |
| Command Palette Executor | `ui_wx/dialogs/command_palette_executor.py` | `controller` | Executor de roteamento e despacho de comandos da Paleta Natural (`/`) |
| Export Options Policy | `ui_wx/dialogs/export_options_policy.py` | `policy` | Opções puras e cálculo de parâmetros do diálogo de exportação e masterização |
| Focus Bridge | `ui_wx/dialogs/project_dialog_parts/focus_bridge.py` | `controller` | Ponte dinâmica de foco e fechamento para preservar monkeypatches na fachada `project_dialogs` |
| Import Audio Dialog | `ui_wx/dialogs/project_dialog_parts/import_audio_dialog.py` | `controller` | Modal I para importar arquivo WAV/MP3 para a fala atual |
| Insert Lines Dialog | `ui_wx/dialogs/project_dialog_parts/insert_lines_dialog.py` | `controller` | Modal Insert / Shift+Insert para inserir falas depois/antes da fala atual |
| Line Edit Dialog | `ui_wx/dialogs/project_dialog_parts/line_edit_dialog.py` | `controller` | Modal F para edição do texto, tags `[...]` e comentários `//` da fala atual |
| New Project Dialog | `ui_wx/dialogs/project_dialog_parts/new_project_dialog.py` | `controller` | Modal Ctrl+N para criação de um novo projeto no Echosphere Studio |
| Open Project Dialog | `ui_wx/dialogs/project_dialog_parts/open_project_dialog.py` | `controller` | Modal Ctrl+O para pesquisar e abrir projetos salvos |
| Paste Script Dialog | `ui_wx/dialogs/project_dialog_parts/paste_script_dialog.py` | `controller` | Modal N para colar ou escrever novas linhas de roteiro no fim da cena |
| Speaker Edit Dialog | `ui_wx/dialogs/project_dialog_parts/speaker_edit_dialog.py` | `controller` | Modal Shift+F para editar o nome do personagem da fala atual |
| Scene Edit Props Dialog | `ui_wx/dialogs/scene_edit_props_dialog.py` | `controller` | Diálogo acessível (F2 / E) de Propriedades da Cena, Acústica IR, Pontes e Crossfade |
| Event Dropdown Actions | `ui_wx/dialogs/scene_events/event_dropdown_actions.py` | `controller` | Ações de ciclagem e dropdown pesquisável (Pre-Roll, Modo, Camada, Fade-In/Out) |
| Event Exit And Dialogs | `ui_wx/dialogs/scene_events/event_exit_and_dialogs.py` | `controller` | Ponto de saída (Término), subdiálogos (Arquivo/IA/VST/Cirúrgico) e menu de contexto |
| Event Format Policy | `ui_wx/dialogs/scene_events/event_format_policy.py` | `policy` | Políticas puras de formatação, filtragem e leitura NVDA para eventos ancorados da cena |
| Event Inplace Actions | `ui_wx/dialogs/scene_events/event_inplace_actions.py` | `controller` | Ações in-place de edição, pré-escuta com debounce e reprodução de contexto da cena |
| Event List Navigation | `ui_wx/dialogs/scene_events/event_list_navigation.py` | `controller` | Construção de UI, atualização da tabela, filtro e navegação de teclado de eventos da cena |
| Scene Manager Actions | `ui_wx/dialogs/scene_manager_actions.py` | `controller` | Ações de teclado, menu de contexto e CRUD do Gerenciador Estrutural de Cenas |
| Unified Search Policy | `ui_wx/dialogs/unified_search_policy.py` | `policy` | Políticas puras de indexação e filtragem da Busca Unificada no Roteiro Vivo |
| Catalog Defaults | `ui_wx/dialogs/voice_catalog/catalog_defaults.py` | `value` | Constantes padrão imutáveis do Catálogo de Vozes e Voice Design |
| Community Input Mixin | `ui_wx/dialogs/voice_catalog/community_input_mixin.py` | `controller` | Mixin de teclado e menu de contexto da Biblioteca da Comunidade |
| Community List Mixin | `ui_wx/dialogs/voice_catalog/community_list_mixin.py` | `controller` | Mixin de renderização de lista, detalhes e escalação na Biblioteca da Comunidade |
| Community Paging Mixin | `ui_wx/dialogs/voice_catalog/community_paging_mixin.py` | `controller` | Mixin de paginação da Biblioteca da Comunidade em lotes de 30 vozes |
| Community Search Mixin | `ui_wx/dialogs/voice_catalog/community_search_mixin.py` | `controller` | Mixin de busca síncrona e assíncrona na Biblioteca da Comunidade |
| Design Tab Builder | `ui_wx/dialogs/voice_catalog/design_tab_builder.py` | `controller` | Construtor da aba Voice Design do Catálogo de Vozes |
| Design Tab Mixin | `ui_wx/dialogs/voice_catalog/design_tab_mixin.py` | `controller` | Mixin de ações e entrada de teclado da aba Voice Design do Catálogo de Vozes |
| Facade Bridge | `ui_wx/dialogs/voice_catalog/facade_bridge.py` | `controller` | Ponte dinâmica para resolução em runtime de símbolos monkeypatcháveis na fachada |
| Filter Dropdown Mixin | `ui_wx/dialogs/voice_catalog/filter_dropdown_mixin.py` | `controller` | Mixin de filtros rápidos, limpeza, ordenação e dropdowns do Catálogo de Vozes |
| Global Shortcuts | `ui_wx/dialogs/voice_catalog/global_shortcuts.py` | `controller` | Despachante global de atalhos de teclado (EVT_CHAR_HOOK) do Catálogo de Vozes |
| My Voices Input Mixin | `ui_wx/dialogs/voice_catalog/my_voices_input_mixin.py` | `controller` | Mixin de teclado e menu de contexto da aba Minhas Vozes |
| My Voices Mixin | `ui_wx/dialogs/voice_catalog/my_voices_mixin.py` | `controller` | Mixin de listagem, pesquisa, pré-escuta e escalação da aba Minhas Vozes |
| Post Assign Mixin | `ui_wx/dialogs/voice_catalog/post_assign_mixin.py` | `controller` | Mixin de ações pós-troca de voz, favoritos e remoção de vozes da conta |
| Tab Builders | `ui_wx/dialogs/voice_catalog/tab_builders.py` | `controller` | Construtores das abas Minhas Vozes e Biblioteca da Comunidade do Catálogo de Vozes |
| Voice Label Policy | `ui_wx/dialogs/voice_catalog/voice_label_policy.py` | `policy` | Políticas puras de formatação de rótulos e normalização de amostra do Catálogo de Vozes |
| Voice Profile Controls | `ui_wx/dialogs/voice_profile_controls.py` | `controller` | Controles de UI e manipuladores de interação do Construtor de Perfil de Voz |
| Voice Tracks Actions | `ui_wx/dialogs/voice_tracks_actions.py` | `controller` | Ações de edição, menu de contexto e fechamento do Gerenciador de Faixas de Voz |
| Voice Tracks Formatting | `ui_wx/dialogs/voice_tracks_formatting.py` | `policy` | Políticas puras de formatação, cálculo de ganho e tabelas de menu para faixas de voz |
| Dialog Launchers | `ui_wx/main_frame_parts/dialog_launchers.py` | `controller` | Lançadores de diálogos e anúncios contextuais da janela principal |
| Key Hook Router | `ui_wx/main_frame_parts/key_hook_router.py` | `controller` | Roteador global de teclado (EVT_CHAR_HOOK), guardas de foco e telemetria de latência |
| Menubar Builder | `ui_wx/main_frame_parts/menubar_builder.py` | `controller` | Construção da barra de menus nativa Win32 do Echosphere Studio |
| Status Sync | `ui_wx/main_frame_parts/status_sync.py` | `controller` | Atualização de título, barra de status, sincronização de estado e pulso de timer |
| Mixer Actions | `ui_wx/panels/mixer_actions.py` | `controller` | Ações de comando, atalhos de teclado e menu de contexto do SceneMixerPanel |
| Mixer Constants | `ui_wx/panels/mixer_constants.py` | `value` | Constantes, limites e formatação pura do Mixer de 4 Camadas |
| Context Menu Actions | `ui_wx/panels/script/context_menu_actions.py` | `controller` | Menu de contexto nativo (AppsKey / Shift+F10) do Roteiro Vivo |
| Cursor Selection Delegate | `ui_wx/panels/script/cursor_selection_delegate.py` | `controller` | Delegação de seleção em 2 níveis, formatação de anúncios NVDA e movimentação de cursor |
| Generation Actions | `ui_wx/panels/script/generation_actions.py` | `controller` | Ações de geração ElevenLabs (fala, trecho selecionado, lote e coro) |
| Generation Policy | `ui_wx/panels/script/generation_policy.py` | `policy` | Políticas puras de construção de especificações de geração ElevenLabs |
| Key Audio Timing Handler | `ui_wx/panels/script/key_audio_timing_handler.py` | `controller` | Manipulador de teclado: reprodução, volume, timing, gravação, VST, qualidade, coro e higiene |
| Key Editing Dialogs Handler | `ui_wx/panels/script/key_editing_dialogs_handler.py` | `controller` | Manipulador de teclado: edição, diálogos, deleção, voz, busca e metadados |
| Key Nav Selection Handler | `ui_wx/panels/script/key_nav_selection_handler.py` | `controller` | Manipulador de teclado: seleção em 2 níveis, navegação contínua e Tab em eventos |
| Line Dialog Actions | `ui_wx/panels/script/line_dialog_actions.py` | `controller` | Diálogos de inserção, edição de texto, edição de personagem e colagem de roteiro |
| Line Edit Actions | `ui_wx/panels/script/line_edit_actions.py` | `controller` | Ações de edição direta de falas: exclusão com ripple, comentários e fusão |
| Scene Events And Manager Actions | `ui_wx/panels/script/scene_events_and_manager_actions.py` | `controller` | Ações de eventos sonoros ancorados, ponto de saída e gerenciador de cenas |
| Script Actions Mixin | `ui_wx/panels/script/script_actions_mixin.py` | `controller` | Composição dos métodos de ação e despacho de teclado do Roteiro Vivo |
| Script Constants | `ui_wx/panels/script/script_constants.py` | `value` | Constantes imutáveis e metadados do painel de Roteiro Vivo |
| Script Formatting Policy | `ui_wx/panels/script/script_formatting_policy.py` | `policy` | Políticas puras de formatação e verbosidade enxuta para anúncios NVDA no Roteiro Vivo |
| Search And Jump Actions | `ui_wx/panels/script/search_and_jump_actions.py` | `controller` | Ações de busca unificada, navegação de ocorrências, seleção por personagem e salto direto |
| Selection Policy | `ui_wx/panels/script/selection_policy.py` | `policy` | Políticas puras de seleção em 2 níveis (palavras e falas) do Roteiro Vivo |
| Timeline View Sync | `ui_wx/panels/script/timeline_view_sync.py` | `controller` | Sincronização da visualização do Roteiro Vivo, lista de falas e prévia agendada |
| Voice And Quality Actions | `ui_wx/panels/script/voice_and_quality_actions.py` | `controller` | Ações de faixas de voz, catálogo de vozes, qualidade, pintura espacial e coro |
| Vst Playback And Hygiene Actions | `ui_wx/panels/script/vst_playback_and_hygiene_actions.py` | `controller` | Ações de Rack VST, reprodução contextual com Espaço, automação, metadados e higiene |
| Waveform Canvas | `ui_wx/panels/script/waveform_canvas.py` | `controller` | Painel visual de forma de onda e blocos de palavras do Roteiro Vivo |
| Settings Actions | `ui_wx/panels/settings/settings_actions.py` | `controller` | Ações de ativação, navegação por teclado e menu de contexto das Configurações |
| Settings Catalog Policy | `ui_wx/panels/settings/settings_catalog_policy.py` | `policy` | Políticas puras de construção de catálogo, rótulos de tema e autosave das Configurações |
| Settings Dropdowns | `ui_wx/panels/settings/settings_dropdowns.py` | `controller` | Diálogos pesquisáveis (dropdowns) e entrada segura de chave ElevenLabs das Configurações |
| Settings Theme Audio | `ui_wx/panels/settings/settings_theme_audio.py` | `controller` | Construção de UI, tema visual, sincronização de dispositivos e status ElevenLabs |
| Vst Announcements | `ui_wx/panels/vst_rack/vst_announcements.py` | `controller` | Anúncios de voz acessíveis para alvo, plugin, categoria e parâmetro no Rack VST |
| Vst Chain Actions | `ui_wx/panels/vst_rack/vst_chain_actions.py` | `controller` | Operações de mutação da cadeia de plugins e presets no Rack VST |
| Vst Key Handler | `ui_wx/panels/vst_rack/vst_key_handler.py` | `controller` | Despacho de atalhos de teclado e retorno do Rack VST para o Roteiro Vivo |
| Vst Navigation Actions | `ui_wx/panels/vst_rack/vst_navigation_actions.py` | `controller` | Ciclagem de alvos, plugins, categorias e menus dropdown pesquisáveis do Rack VST |
| Vst Param Actions | `ui_wx/panels/vst_rack/vst_param_actions.py` | `controller` | Ações de ajuste de parâmetro, bypass, sonda GR, solo de EQ e reset no Rack VST |
| Vst View Sync | `ui_wx/panels/vst_rack/vst_view_sync.py` | `controller` | Construção de interface e sincronização de estado do Rack VST |
| Personality Options | `ui_wx/voice_profile_parts/personality_options.py` | `value` | Listas extensas de emoções e arquétipos da seção Personalidade e Expressão |
| Profile State Policy | `ui_wx/voice_profile_parts/profile_state_policy.py` | `policy` | Políticas puras de normalização, progresso e resumo do Construtor de Perfil de Voz |
| Prompt Builder Policy | `ui_wx/voice_profile_parts/prompt_builder_policy.py` | `policy` | Política pura de construção do prompt técnico em inglês para ElevenLabs Voice Design |
| Prompt Translation Maps | `ui_wx/voice_profile_parts/prompt_translation_maps.py` | `value` | Dicionários de tradução de idioma, textura e ritmo para prompts ElevenLabs |
| Section Sound Technique | `ui_wx/voice_profile_parts/section_sound_technique.py` | `value` | Seção Som e Técnica do Construtor de Perfil de Voz |
| Sections Catalog | `ui_wx/voice_profile_parts/sections_catalog.py` | `value` | Catálogo consolidado das 5 seções do Construtor de Perfil de Voz |
| Sections Identity Context | `ui_wx/voice_profile_parts/sections_identity_context.py` | `value` | Seções de Identidade Vocal, Contexto e Observações do Perfil de Voz |
