# Proposal 0001: Migração da Persistência JSON de Projetos, Cache e Configurações para SQLite Relacional (`data/echosphere.db`)

- **Status:** Accepted
- **Data:** 2026-11-10

## 1. Contexto e Problema (Por quê)
O Echosphere Studio armazenava apenas o catálogo de efeitos sonoros em SQLite (`data/sfx_catalog.db`), enquanto todo o restante da aplicação espalhava milhares de arquivos JSON pelo sistema de arquivos NTFS:
1. **Projetos e Roteiros (`projects/*.echo.json` + `data/autosave_backups/<slug>/*.echo.json`):** Cada ajuste de volume (`Alt+Up/Down`), pausa (`Alt+Left/Right`), edição de texto (`F`) ou efeito ancorado reserializava o grafo completo do `ProjectModel` em arquivos temporários `.tmp` seguidos de `os.replace`. A listagem de projetos (`Ctrl+O`) precisava abrir e fazer parse do JSON completo de todos os arquivos da pasta só para contar cenas e falas.
2. **Histórico de Desfazer/Refazer Volátil:** A pilha de `Ctrl+Z` / `Ctrl+Y` vivia exclusivamente na RAM e era perdida ao fechar o programa ou alternar entre projetos.
3. **Cache de Metadados e Timestamps da ElevenLabs (`assets/elevenlabs_cache/*.json`):** Mais de 1.230 arquivos `.json` individuais acompanhavam os `.wav` no diretório de cache, causando sobrecarga de I/O de metadados no NTFS durante a hidratação de projetos na inicialização.
4. **Configurações, Presets VST e Rascunhos Soltos (`data/*.json`):** Cinco arquivos distintos (`last_project.json`, `sfx_config.json`, `elevenlabs_config.json`, `fx_chain_presets.json` e `ui_drafts.json`) operavam sem transações ACID unificadas, chegando a deixar arquivos `.tmp` órfãos no disco.

## 2. Condições de Sucesso
- **Decided:** Centralizar a persistência de aplicação e projetos em `data/echosphere.db` operando em modo `WAL` (`PRAGMA journal_mode=WAL`, `PRAGMA synchronous=NORMAL`, `PRAGMA foreign_keys=ON`, `busy_timeout=15000`), mantendo `data/sfx_catalog.db` separado para os ~28 mil arquivos da biblioteca de efeitos sonoros.
- **Decided:** Adotar a modelagem Híbrida Relacional em `data/echosphere.db` com tabelas normalizadas para `projects`, `project_cast`, `acts`, `scenes`, `dialogue_lines`, `scene_events`, `project_snapshots` (backups rotativos + histórico persistente de `Undo/Redo` por projeto), `elevenlabs_cache_meta`, `fx_chain_presets`, `ui_drafts` e `app_config`, mantendo listas internas de alta frequência da fala (`words`, `voice_tracks`, `fx_chain`) como JSON tipado nas colunas da linha.
- **Decided:** Executar migração automática, idempotente e verificada no startup (e via utilitário explícito) importando todos os projetos `.echo.json`, backups rotativos, configurações `data/*.json` e os `1.230+` arquivos `.json` de `assets/elevenlabs_cache/` para `data/echosphere.db`, removendo os arquivos `.json` legados após validação de integridade (preservando 100% dos arquivos `.wav`) e mantendo suporte sob demanda para exportar/importar `.echo.json`.
- **Decided:** Manter a pilha de `Ctrl+Z` / `Ctrl+Y` em RAM para resposta em `< 1ms`, sincronizando os níveis de `Undo/Redo` por projeto na tabela `project_snapshots` do SQLite para que o histórico sobreviva ao fechamento do programa ou troca de projeto.
- **Decided:** Fatiar a nova camada `backend/storage/` em módulos coesos com cabeçalho `# Role:` e no máximo **250 linhas** por arquivo novo, sem nomes genéricos (`utils`/`helpers`).

## 3. Não-Objetivos (Out of Scope)
- Migração dos logs da Caixa-Preta (`logs/*.jsonl`) para SQLite nesta entrega (permanecem em `.jsonl` conforme decisão explícita do usuário no `/grill-me`).
- Armazenamento de blobs binários de áudio `.wav` dentro do SQLite (os arquivos `.wav` em `assets/elevenlabs_cache/`, `assets/elevenlabs_previews/` e `assets/audio/` permanecem no sistema de arquivos para streaming direto via `soundfile`/`numpy`).

## 4. Alternativas Rejeitadas (`Rejected`)
- **Rejected:** Unificar `sfx_catalog.db` (28 mil áudios FTS5) dentro do mesmo arquivo `data/echosphere.db` — descartado porque escritas em lote durante a indexação de pastas do Google Drive disputariam o lock de escrita único do SQLite com o auto-save em tempo real do roteiro.
- **Rejected:** Normalização extrema criando tabelas relacionais separadas para cada `WordToken` e `PluginParameter` — descartado porque um projeto de 200 falas possui ~3.500 palavras e centenas de parâmetros DSP, exigindo milhares de `DELETE`/`INSERT` a cada corte de palavra ou síntese na ElevenLabs sem benefício prático de latência.
- **Rejected:** Modelo de documento opaco (`projects` com uma única coluna `payload_json` sem tabelas `acts`, `scenes`, `dialogue_lines`, `scene_events` e `project_cast`) — descartado porque impede consultas relacionais por cena, personagem ou evento ancorado e obriga a regravar o blob inteiro em qualquer edição.
- **Rejected:** Corte total de importação/exportação `.echo.json` — descartado para preservar a capacidade de exportar ou importar um projeto em arquivo único caso o usuário deseje transportar uma história entre máquinas.
