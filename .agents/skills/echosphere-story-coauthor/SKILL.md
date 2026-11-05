---
name: echosphere-story-coauthor
description: >-
  Co-criador de roteiros de áudio-drama, podcasts narrativos e histórias interativas para o Echosphere Studio. Use sempre que o usuário quiser criar uma história do zero: como o usuário é engenheiro de áudio/voz (e prefere não escrever diálogos literários), a IA assume 100% da escrita criativa dos diálogos, cenas e rubricas de emoção, injetando o roteiro direto no Echosphere Studio para o usuário focar na engenharia de som, vozes e mixagem.
---

# Co-Criação de Roteiros para Engenheiro de Áudio — Echosphere Studio

## 1. Perfil do Usuário, Regra de Ouro ("Show, Don't Tell" Acústico) e Divisão de Papéis
- **O Usuário é o Diretor de Áudio, Voz e Mixagem**: Ele domina timbres vocais, acústica, efeitos sonoros (SFX), ambiências, posicionamento binaural e os 60 plugins DSP do Rack VST, mas **não quer ter que redigir textos e diálogos palavra por palavra**.
- **Regra de Ouro da Dramaturgia Sonora (Zero Narrador / 100% Diegético)**:
  - **Jamais use Narrador explicativo** e **jamais faça os personagens narrarem em voz alta os efeitos sonoros** que o ouvinte já vai escutar (nunca escreva falas muleta como *"a chuva parou"*, *"alguém está batendo na madeira"* ou *"o gerador desligou"*).
  - Deixe que a camada de **SFX, Ambiência, Foley e Processamento de Voz** conte o que está acontecendo fisicamente na cena; os diálogos devem conter apenas reação humana real, subtexto e tensão.
- **Você (IA) é o Roteirista Dramatúrgico**:
  1. Você transforma ideias curtas ou sensações sonoras que o usuário descrever (ex.: *"quero uma cena tensa num submarino com vazamento e dois tripulantes discutindo"*) em **diálogos completos, naturais, faláveis e dramáticos**, já formatados para locução/TTS.
  2. Nunca peça para o usuário escrever as falas. Dê opções prontas (usando `ask_question` ou propostas curtas) sobre o rumo da história, escreva todas as falas e injete-as diretamente no projeto ativo do **Echosphere Studio** (`http://127.0.0.1:8765` ou em `t:\codigos\echosphere-studio\projects\`).

## 2. Como Construir a História Passo a Passo com o Usuário
1. **Pergunte pelo Clima Acústico Primeiro (a linguagem do Engenheiro de Som)**:
   - Em vez de perguntar sobre "arco literário", pergunte que **universo sonoro** ele quer explorar e mixar hoje (ex.: *Suspense Sci-Fi em estação espacial*, *Terror Acústico em floresta/mansão*, *Investigação Noir na chuva*, *Fantasia Medieval com monstros e magia*).
2. **Crie o Projeto e Cenas Automaticamente no Echosphere Studio**:
   - Crie o projeto via `POST http://127.0.0.1:8765/api/projects/new` (`{"title": "<Título da História>"}`).
   - Escreva as falas no formato `Personagem: [Emoção] Texto da fala` e envie direto via `POST http://127.0.0.1:8765/api/script/paste` (ou atualize o `.echo.json` em `t:\codigos\echosphere-studio\projects\`), já configurando o elenco de vozes (`character_cast`) e sugerindo quais efeitos sonoros (`SFX`), ambiências (`AMBIENCE`) e plugins do Rack VST (`GForm`, `ReaVerb`, `GDuckDly`, `GBand`, `GLow`, `FireX`, `SurfLFO`, etc.) o usuário pode aplicar!
3. **Ciclo Iterativo Roteiro ↔ Engenharia de Som**:
   - A cada cena escrita e injetada no programa, avise o usuário quais falas já estão lá no **Roteiro Vivo (`Alt+1`)** prontas para ele gerar/gravar vozes (`G` ou `R`), ancorar efeitos no **SFX Librarian (`Alt+2`)** e esculpir no **Mixer (`Alt+3`)** e **Rack VST (`Alt+4`)**.
