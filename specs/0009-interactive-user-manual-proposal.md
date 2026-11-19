# Proposal 0009: Manual Interativo Pesquisável ("Como Fazer...") e Guia Completo de Operação

- **Status:** Accepted
- **Data:** 2026-11-16

## 1. Contexto e Problema (Por quê)
O Echosphere Studio cresceu com dezenas de atalhos de teclado, modos de seleção em dois níveis, gerenciamento unificado de efeitos sonoros com pré-rolagem, catálogo e construtor de vozes, mixer de quatro camadas, rack com sessenta plugins de processamento e paleta de comandos naturais. Até agora, a ajuda interna limitava-se a uma leitura corrida pela tecla de ajuda contextual, dificultando que o usuário encontre rapidamente como realizar uma tarefa específica durante a produção.

## 2. Condições de Sucesso
- **Decided:** A ajuda contextual rápida por tecla simples permanece intacta e ganha ao final a orientação para abrir o Manual Interativo pesquisável com Shift mais tecla de ajuda ou pela paleta de comandos.
- **Decided:** O programa oferece um diálogo nativo acessível para o leitor de telas, pesquisável sem sensibilidade a acentos e organizado por objetivos práticos, painéis e comandos naturais, com leitura imediata por voz, painel detalhado linha a linha e cópia direta de exemplo de comando para a área de transferência.
- **Decided:** Existe um manual externo completo em documentação Markdown estruturado em visão geral, guia prático passo a passo orientado a objetivos, referência completa de atalhos por janela e guia da paleta de comandos com exemplos prontos.
- **Decided:** Os módulos novos respeitam o teto de duzentas e cinquenta linhas, declaram cabeçalho de papel arquitetural explícito, evitam colisões de mnemônicos na barra de menus e mantêm o teto histórico de linhas nos arquivos legados modificados.

## 3. Não-Objetivos (Out of Scope)
- Não será incluída renderização visual em HTML ou navegador embutido, pois o sistema adota controles nativos acessíveis com latência zero para o leitor de telas.
- Não serão alterados fluxos de banco de dados nem políticas de persistência existentes.

## 4. Alternativas Rejeitadas (`Rejected`)
- **Rejected:** Substituir a ajuda rápida contextual existente por um diálogo modal bloqueante — Quebraria testes existentes e removeria o lembrete rápido sem perder o foco atual.
- **Rejected:** Inserir os textos do manual diretamente no controlador ou na janela principal — Violaria o teto da catraca legada e misturaria dados de guia com controle de janela.
- **Rejected:** Manter apenas documentação externa sem busca dentro do programa — O usuário precisa consultar rapidamente como fazer uma ação sem sair do estúdio enquanto opera com o leitor de telas.
