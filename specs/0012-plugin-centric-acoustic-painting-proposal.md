# Proposal 0012: Pintura Acústica 100% Orientada a Plugins e Unificação Canônica de Atalhos

- **Status:** Accepted
- **Data:** 2026-11-16
- **Substitui parcialmente:** Proposal 0010 (removendo menu paralelo `Alt+S` e o fallback de `spatial_preset` fora da `fx_chain`)

## 1. Contexto e Problema (Por quê)
Manter o atributo `spatial_preset` aplicando processamento sonoro escondido mesmo quando a cadeia de plugins (`fx_chain`) está vazia confunde o usuário: no Rack de Plugins (`Alt+4`) a fala aparece com 0 plugins, mas o áudio continua sofrendo filtragem ou movimento panorâmico. Além disso, o acúmulo de atalhos repetidos para a mesma função (`Alt+S`/`Ctrl+Alt+F`, `Ctrl+Alt+V`, `Ctrl+Tab`/`Shift+E`, `Alt+T`, `Ctrl+J`, `Enter`/`K`, `Backspace`, `[`/`]`, `Ctrl+Shift+Z`, `Ctrl+Shift+B`, `Ctrl+F1`, `Ctrl+D`) prejudica a previsibilidade e a memória muscular do usuário cego.

## 2. Condições de Sucesso
- **Decided:** A Pintura Acústica é orientada 100% ao Rack de Plugins (`Alt+4`), operando exclusivamente como instâncias visíveis do plugin nativo `native.acoustic_painter` na `fx_chain` e como Presets de Fábrica no catálogo do Rack (`P` em `Alt+4`).
- **Decided:** Na renderização de voz, não existe fallback espacial oculto quando `fx_chain` não possui `native.acoustic_painter`: lista de plugins vazia significa áudio seco e centralizado (preservando apenas `gain_db` e `pan` manual da faixa).
- **Decided:** Eliminação de atalhos duplicados em toda a interface, adotando um único atalho canônico por função: `S` (Rack VST da Fala), `Shift+S` (Rack VST do Personagem), `E` / `Alt+2` (Efeitos da Cena), `Shift+L` (Faixas de Voz), `Ctrl+M` (Unir Falas), `Espaço` (Play/Pause no Roteiro), `Shift+Setas` (Seleção), `Delete` (Cortar Palavra / Remover Plugin), `A` (Inserir Plugin no Rack), `Alt+Seta Cima/Baixo` (Reordenar Plugin), `F12` (Bug), `Shift+F1` (Manual), `Ctrl+Y` (Refazer), `Shift+D` (Configurar Ducking).
- **Decided:** Todos os manuais internos e a documentação de referência ficam sincronizados exclusivamente com os atalhos únicos canônicos.
