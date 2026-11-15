# Proposal 0006: Favoritar/Remover Vozes da Conta e Ordenação por Data de Salvamento no Catálogo de Vozes

- **Status:** Accepted
- **Data:** 2026-11-11

## 1. Contexto e Problema (Por quê)
Na janela de escolher vozes (`VoiceCatalogDialog`), o usuário possui mais de 340 vozes da comunidade salvas na própria conta ElevenLabs (`category="professional"`, `sharing.status="copied"`, `is_bookmarked=True`) além de vozes criadas pelo próprio usuário (`category="generated"`). Anteriormente:
1. Na aba **Biblioteca da Comunidade**, pressionar `Enter` escalava a voz imediatamente para o personagem e fechava o catálogo, impedindo que o usuário navegasse pela comunidade apenas para favoritar/salvar várias vozes na sua conta ou remover uma voz já salva sem sair da lista.
2. Na aba **Minhas Vozes Salvas**, não havia atalho para remover uma voz da conta ou desfavoritá-la quando deixasse de ser útil.
3. A listagem da aba **Minhas Vozes Salvas** agrupava primeiro as vozes criadas, depois as oficiais e por último as centenas de vozes da Biblioteca Pro em ordem alfabética da API, ignorando o carimbo de data real (`created_at_unix` / `sharing.date_unix` / `favorited_at_unix`) em que o usuário salvou cada voz na conta.

## 2. Condições de Sucesso
- **Decided:** Disponibilizar os atalhos **`F7`** e **`Alt+F`** (funcionando tanto na lista de vozes quanto dentro do campo de busca nas abas `Minhas Vozes Salvas` e `Biblioteca da Comunidade`), além da tecla **`Delete`** na lista da aba `Minhas Vozes Salvas`, para favoritar ou remover/desfavoritar uma voz sem fechar o catálogo nem escalar o personagem.
- **Decided:** Preservar todas as letras simples (`F`, `O`, etc.) na lista de vozes para a digitação direta na caixa de busca incremental (com exceção de `H` que lê a descrição completa).
- **Decided:** Na aba **Biblioteca da Comunidade (`Alt+2`)**, pressionar `F7` ou `Alt+F` em uma voz ainda não salva na conta adiciona essa voz à conta ElevenLabs (`POST /v1/voices/add/{public_owner_id}/{voice_id}`, com fallback local/favorito persistido em SQLite quando offline ou quando o limite da conta for atingido) sem escalar o personagem e sem fechar a janela; se a voz já estiver na conta/favoritos, pressionar `F7` ou `Alt+F` remove a voz da conta (`DELETE /v1/voices/{voice_id}`) e dos favoritos locais.
- **Decided:** Na aba **Minhas Vozes Salvas (`Alt+1`)**, pressionar `F7` ou `Alt+F` alterna o estado de favorito/presença na conta (ou remove da conta se for voz adicionada da comunidade/criada quando acionado via `Delete`), mantendo vozes oficiais (`premade`) sempre disponíveis no catálogo mas permitindo favoritá-las/desfavoritá-las localmente no banco SQLite `data/echosphere.db`.
- **Decided:** A aba **Minhas Vozes Salvas (`Alt+1`)** deve abrir por padrão ordenada por **`Salvas Mais Recentemente Primeiro`** (`sort_by="recent"`), utilizando o timestamp real da conta ElevenLabs (`created_at_unix`, `favorited_at_unix` ou `sharing.date_unix`) combinado com o timestamp local de adição/favorito no SQLite, de modo que as últimas vozes salvas pelo usuário (como *Pai Wesley*, *Carol*, *Julieanne*, *jão*, etc.) apareçam imediatamente no topo da lista.
- **Decided:** Permitir ordenar os resultados em ambas as abas (`Minhas Vozes Salvas` e `Biblioteca da Comunidade`) através do **Menu de Filtros Rápidos (`F2`)** (como 5ª lista de parada única de `Tab`) e pelo atalho direto **`Alt+O`** / **`F8`** (com `Shift+Alt+O` / `Shift+F8` para retroceder e `Ctrl+Alt+O` / `Ctrl+F8` para abrir o `CycleDropdownDialog` pesquisável).

## 3. Não-Objetivos (Out of Scope)
- Alterar o comportamento de `Enter`, `Ctrl+Enter` ou `Shift+Enter`, que continuam escalando a voz para o personagem e fechando o diálogo.
- Consumir créditos de síntese TTS durante operações de favoritar, remover ou reordenar vozes.

## 4. Alternativas Rejeitadas (`Rejected`)
- **Rejected:** Usar as teclas simples `F` e `O` sem modificador na lista de vozes — descartado por decisão explícita do usuário para que digitar letras na lista continue transferindo o foco e o caractere diretamente para o campo de busca.
- **Rejected:** Manter a ordem estática antiga (`generated` -> `curated` -> `premade` -> `professional` alfabética) como padrão na aba `Minhas Vozes Salvas` — descartado porque esconde no fim da lista as vozes que o usuário acabou de salvar da comunidade na conta ElevenLabs.
