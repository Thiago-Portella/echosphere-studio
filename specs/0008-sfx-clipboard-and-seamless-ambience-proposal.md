# Proposal 0008: Área de Transferência Inteligente de Efeitos, Crossfade Automático de Camadas e Loop Sem Cliques

- **Status:** Accepted
- **Data:** 2026-11-15

## 1. Contexto e Problema (Por quê)
Durante produções reais no Echosphere Studio, o diretor de áudio frequentemente recorta trechos exatos em um software externo e precisa ancorá-los rapidamente no Roteiro Vivo sem abrir diálogos a cada arquivo, além de clonar efeitos já mixados (com volume, pan, pré-rolagem e plugins VST) entre palavras repetidas. Ao mesmo tempo, o atalho de colar estava preso ao catálogo de vozes, ambiências e músicas na mesma camada permaneciam empilhadas indefinidamente quando uma nova entrava na cena, o ponto de saída atuava sem seletor quando havia múltiplos fundos e repetições contínuas usavam junção seca sujeita a estalos.

## 2. Condições de Sucesso
- **Decided:** `V` permanece exclusivo para o Catálogo de Vozes no Roteiro Vivo (`Shift+V` cicla no elenco e `Ctrl+Alt+V` foca o Rack VST no personagem), liberando `Ctrl+V` e `Ctrl+Shift+V` para colagem inteligente.
- **Decided:** `Ctrl+V` no Roteiro Vivo inspeciona a área de transferência e: (1) se houver arquivo ou caminho de áudio válido, copia para `assets/sfx_imported/`, ancora imediatamente na palavra atual como efeito sonoro e reproduz pré-escuta no contexto; (2) se houver efeito clonado interno, cria um clone completo com cadeia de plugins VST, volume, pan, camada e pré-rolagem na palavra atual; (3) se houver texto de diálogo, abre o diálogo de inserção de falas pré-preenchido. `Ctrl+Shift+V` abre o diálogo de adição de efeito já preenchido com o arquivo copiado.
- **Decided:** `Ctrl+C` no Roteiro Vivo copia o efeito sonoro ancorado na palavra atual (avisando por voz se não houver efeito ali), enquanto `Ctrl+Shift+C` copia o texto da fala ou seleção atual. No Gerenciador de Efeitos da Cena, `Ctrl+C` copia o efeito selecionado e `Ctrl+V` cola um clone ou arquivo de áudio.
- **Decided:** Quando um novo evento de `AMBIENCE` ou `MUSIC` entra numa palavra/fala em `loop_scene=True` sem modo explícito de sobreposição (`OVERLAP`), o evento anterior da mesma camada na mesma cena sem ponto de saída manual encerra com crossfade automático cruzado. Ao pressionar `Alt+E` com dois ou mais fundos ativos na cena, o usuário escolhe em um seletor acessível qual fundo encerrar na palavra atual.
- **Decided:** Repetições em loop aplicam crossfade de potência constante (*equal-power crossfade*) nas emendas para evitar cliques e o usuário pode alternar a repetição (`loop_scene`) com a tecla `R` no Gerenciador de Efeitos.

## 3. Não-Objetivos (Out of Scope)
- Não será construído um editor visual/acústico interno para fatiar arquivos longos com marcação manual de entrada e saída, pois o usuário já entrega os trechos recortados externamente.
- Não serão alteradas as diretrizes da Topologia Dual-SQLite definidas nas Specs 0005 e 0007.

## 4. Alternativas Rejeitadas (`Rejected`)
- **Rejected:** Manter `Ctrl+V` abrindo o Catálogo de Vozes quando não houver áudio no clipboard — *Motivo:* Gera abertura acidental de modal quando o usuário pretende colar um arquivo; a decisão explícita foi dedicar `V` ao catálogo e `Ctrl+V` para colar.
- **Rejected:** Referenciar arquivos externos colados no caminho temporário de origem sem copiar para dentro do projeto — *Motivo:* Arquivos recortados em pastas temporárias podem ser apagados ou movidos externamente, corrompendo o projeto.
- **Rejected:** Manter `np.tile` seco para loops de ambiência e música — *Motivo:* Gera descontinuidade de fase e clique audível na emenda entre o fim e o recomeço do arquivo.
- **Rejected:** Concentrar toda a lógica nos arquivos monolíticos da interface e do motor de áudio — *Motivo:* Violaria o teto de linhas (`LEGACY_RATCHET_CEILING`) e dificultaria testes unitários isolados.
