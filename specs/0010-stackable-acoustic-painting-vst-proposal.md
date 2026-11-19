# Proposal 0010: Empilhamento de Pintura Acústica e Unificação como Plugin no Rack VST

- **Status:** Accepted
- **Data:** 2026-11-16

## 1. Contexto e Problema (Por quê)
Atualmente, `DialogueLine.spatial_preset`, `VoiceTrack.spatial_preset` e `VoiceCastMember.spatial_preset` armazenam apenas um único valor escalar de `SpatialPreset`. Por causa disso, não é possível empilhar dois efeitos acústicos na mesma fala (por exemplo, voz de **Telefone / Rádio** combinada com **Movimentação da Esquerda para a Direita**). Além disso, o Roteiro Vivo (`Alt+1`) expõe dois atalhos redundantes para abrir a lista de pintura acústica (`Alt+S` e `Ctrl+Shift+S`) em um diálogo separado da tela de plugins (`VstRackPanel`, `Alt+4`), dificultando a familiarização do usuário com o Rack VST.

## 2. Condições de Sucesso
- **Decided:** É possível empilhar múltiplos efeitos de Pintura Acústica (como `PHONE_RADIO` + `MOVE_LEFT_TO_RIGHT` ou `OUTSIDE_ROOM` + `CAVE_ECHO`) na mesma fala, na faixa ativa e no perfil do personagem, processando todos em série em `float32` sem `NaN`/`±Inf`.
- **Decided:** A Pintura Acústica é unificada como plugin nativo oficial no catálogo do `VstHostEngine` (`native.acoustic_painter`), permitindo adicionar, empilhar, ajustar parâmetros semânticos, colocar em bypass, reordenar e remover diretamente no Rack VST (`Alt+4`).
- **Decided:** Existe **apenas uma tecla** no Roteiro Vivo para abrir a lista rápida de pintura acústica empilhável (`Alt+S`), removendo `Ctrl+Shift+S`. A tecla `S` no Roteiro Vivo foca diretamente a tela de Plugins (`Alt+4`) na fala atual (e `Shift+S` no personagem atual), integrando o fluxo para familiarizar o usuário com o Rack VST.
- **Decided:** A compatibilidade retroativa com projetos existentes e com o campo `spatial_preset` é preservada, incluindo reset ao selecionar `CENTER_CLOSE` (que remove os plugins de pintura acústica empilhados preservando outros plugins VST da fala).

## 3. Não-Objetivos (Out of Scope)
- Não remover ou alterar a estrutura das tabelas relacionais do banco `data/echosphere.db` (os plugins empilhados já são persistidos em `fx_chain_json`).
- Não alterar o comportamento dos eventos ancorados em cena (`AnchoredEvent.spatial_preset` continua compatível com `pan` e `pan_end`).

## 4. Alternativas Rejeitadas (`Rejected`)
- **Rejected:** Criar combinações estáticas no enum `SpatialPreset` (ex.: `PHONE_RADIO_MOVE_LEFT_TO_RIGHT`) — Causaria explosão combinatória de presets e continuaria impedindo empilhamento arbitrário e edição paramétrica no Rack VST.
- **Rejected:** Manter dois atalhos (`Alt+S` e `Ctrl+Shift+S`) para abrir a lista separada de pintura acústica — Contraria diretamente o requisito de existir apenas uma tecla para lista e de unificar a experiência na tela de plugins.
- **Rejected:** Remover o campo `spatial_preset` de `DialogueLine`, `VoiceTrack` e `VoiceCastMember` — Quebraria a compatibilidade com projetos legados e testes de herança acústica já validados.
