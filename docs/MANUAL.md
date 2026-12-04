# Manual Completo do Echosphere Studio

Bem-vindo ao **Manual Oficial do Echosphere Studio**, seu estúdio acessível de áudio-drama, direção de voz, sonoplastia elástica e mixagem para Windows com leitura direta no **NVDA** em latência zero.

> **Dica rápida dentro do programa:** A qualquer momento no Echosphere Studio:
> - Pressione **`F1`** para ouvir um lembrete falado dos atalhos do painel atual.
> - Pressione **`Shift+F1`** — ou acesse **Ajuda e Diagnóstico -> Manual Interativo e Guia 'Como Fazer'...'** — para abrir o **Manual Interativo pesquisável**, onde você pode digitar o que precisa fazer (ex.: *"musica antes da fala"*, *"cortar palavra"*, *"coro"*), navegar pelas receitas passo a passo e copiar comandos com `Ctrl+C`.
> - Pressione **`/`** para abrir a **Paleta de Comandos** e executar comandos em português sem precisar decorar todos os menus (inclusive `/manual <sua dúvida>`).

---

## Sumário
1. [1. Visão Geral Rápida: Como o Echosphere Studio Funciona](#1-visão-geral-rápida-como-o-echosphere-studio-funciona)
2. [2. Guia Prático: Como Fazer... (Passo a Passo por Objetivo)](#2-guia-prático-como-fazer-passo-a-passo-por-objetivo)
3. [3. Referência Completa de Atalhos por Janela e Painel](#3-referência-completa-de-atalhos-por-janela-e-painel)
4. [4. Guia Completo da Paleta de Comandos (`/`) com Exemplos Prontos](#4-guia-completo-da-paleta-de-comandos--com-exemplos-prontos)

---

## 1. Visão Geral Rápida: Como o Echosphere Studio Funciona

O programa é organizado em **4 painéis principais**, **2 gerenciadores auxiliares de cena/efeitos** e **diálogos especializados**:

1. **`Alt+1` — Roteiro Vivo & Direção de Diálogo (Seu lugar principal):**
   Onde você navega de fala em fala e de palavra em palavra, edita textos e emoções, gera vozes, faz cortes limpos, ajusta volumes e pausas e ancora sons nas palavras.
2. **`Alt+2` (ou `E` / `Shift+E` dentro do Roteiro) — Gerenciador Unificado de Efeitos Sonoros da Cena:**
   Abre diretamente a lista de efeitos (`SFX`), ambientes (`AMBIENCE`) e trilhas (`MUSIC`) da cena atual. Dentro dele você adiciona arquivos do seu computador (`A` ou `Insert`), gera SFX com IA (`G`), ajusta volume, pan, pré-rolagem (*Pre-Roll*), loop contínuo (`R`) e salta para os plugins VST do efeito (`V`).
3. **`Alt+3` — Mixer Inteligente de 4 Camadas:**
   Controla o volume global, Pan, **Mute (`M`)**, **Solo (`S`)** e **Auto-Ducking espectral (`D` / `Shift+D`)** das 4 camadas do estúdio: **Vozes**, **SFX**, **Ambiência** e **Música**.
4. **`Alt+4` — Host Acessível de Plugins VST3 / DSP (60 Plugins):**
   Permite colocar e ajustar compressores, equalizadores, de-essers, reverbs e outros 60 plugins em qualquer camada (`Bus`), no `Master`, em um `Personagem`, em uma `Fala` isolada ou em um `Efeito` específico.
5. **`Alt+5` — Configurações & Diagnóstico:**
   Escolha de placa de som principal e monitor, Auto-Save, restauração de backups automáticos, chave API da ElevenLabs, Modo Debug e tema visual.
6. **`Alt+C` — Gerenciador Estrutural de Cenas:**
   Permite criar cenas, **dividir uma cena longa em duas exatamente na fala atual (`D`)**, fundir cenas (`M`), mudar título, ambiente acústico e crossfade (`F2`) e reordená-las.
7. **`/` — Paleta de Comandos em Linguagem Natural:**
   Permite digitar comandos diretos em português, sem precisar de acentos (ex.: `/musica suspense -5s sobrepor`, `/cortar silencio`, `/volume +3db`).

### A Regra de Ouro do Silêncio Cirúrgico do NVDA
Em comandos feitos para você **ouvir um detalhe minúsculo do áudio**, o Echosphere Studio **cala o NVDA propositalmente** para que a voz do leitor de telas não fale por cima do som que você está julgando:
- **`P`** no Roteiro Vivo (Micro-Loop de fronteira antes de cortar uma palavra).
- **`Alt+Seta Cima / Alt+Seta Baixo`** no Roteiro Vivo (ajuste de volume em dB com prévia — o NVDA só fala se bater no limite `-60.0 dB` ou `+24.0 dB`).
- **`Alt+Seta Esquerda / Alt+Seta Direita`** no Roteiro Vivo (ajuste de pausa ou sobreposição entre falas com prévia da emenda).
- **`Seta Esquerda / Direita`** (ou `[` / `]`) ajustando volume no Mixer (`Alt+3`), no Gerenciador de Efeitos (`E`) ou no Gerenciador de Faixas (`Shift+L`).

---

## 2. Guia Prático: Como Fazer... (Passo a Passo por Objetivo)

### 2.1. Como criar um projeto novo ou colar um roteiro inteiro de várias cenas
1. Pressione **`Ctrl+N`** para criar um projeto em branco e dê um título (ou digite `/novo projeto Meu Conto` na Paleta `/`).
2. No Roteiro Vivo (`Alt+1`), pressione **`N`** para abrir a janela de **Colar Roteiro Bruto**.
3. Use o formato simples com uma fala por linha:
   ```text
   CENA: Taverna na Tempestade
   NARRADOR: [calm] A chuva batia forte contra as vidraças.
   DETETIVE: [whispers] Alguém nos seguiu até aqui. // nota interna que não vira áudio
   CARLOS, ANA: [excited] Conseguimos abrir a porta!
   ```
   - Linhas começando com `CENA:` criam uma nova cena automaticamente.
   - Dois personagens separados por vírgula (`CARLOS, ANA:`) criam automaticamente uma fala em coro com múltiplas faixas de voz.
4. Para inserir mais falas depois em qualquer ponto do roteiro, pare na fala de referência e pressione **`Insert`** (inserir abaixo) ou **`Shift+Insert`** (inserir acima).
5. Pressione **`Ctrl+S`** para salvar a qualquer momento (ou ative Auto-Save contínuo em `Alt+5`).

### 2.2. Como escrever emoções `[tags]`, comentários `//` e editar falas
1. Navegue até a fala e pressione **`F`** para editar o texto e as tags de atuação.
   - Escreva as rubricas entre colchetes no texto, como `[whispers]`, `[sad]`, `[angry]`, `[sighs]`, `[laughs]`.
   - Pressione `Ctrl+Enter` dentro da janela de edição para salvar e já enviar a fala para geração de voz.
2. Para deixar lembretes escritos para você mesmo que **não serão falados** na geração de voz, coloque `// sua anotação` ao final da linha.
3. Para trocar o personagem da fala atual, pressione **`Shift+F`**.
4. Para procurar qualquer texto, personagem, `[tag]` ou comentário `//` no roteiro, pressione **`Ctrl+F`** (e use **`F3`** / **`Shift+F3`** para saltar entre as ocorrências encontradas).

### 2.3. Como escolher, favoritar ou criar a voz de um personagem (sem gastar créditos)
1. Pare o cursor em uma fala do personagem e pressione **`V`** para abrir **Minhas Vozes ElevenLabs** (ou **`B`** para abrir diretamente a **Biblioteca da Comunidade**).
   - Ouvir prévias com **`Espaço`** ou **`Enter`** tem **custo zero** de créditos.
2. Para filtrar rápido por idioma, gênero, idade e estilo, pressione **`F2`** (e **`F3`** para limpar os filtros).
3. Para favoritar ou adicionar/remover da sua conta sem fechar a janela, pressione **`F7`** (ou `Alt+F`).
4. Para alterar a ordenação (favoritas, mais recentes, populares), use **`F8` / `Shift+F8`** (ou **`Ctrl+F8`** para lista pesquisável).
5. Para criar uma voz do zero sem saber descrevê-la em inglês: pressione **`Ctrl+P`** (ou **`F6`** dentro da aba *Criar Voz*). Você responde às 14 características em português usando listas simples de uma única parada de `Tab` (navega com setas e marca com `Espaço`), e o estúdio gera o prompt técnico em inglês para o Voice Design.
6. Para ciclar rapidamente entre as vozes já usadas no elenco sem abrir janelas, pressione **`Shift+V`**.

### 2.4. Como gerar vozes e corrigir só uma palavra ou trecho ruim
1. Pressione **`Q`** para alternar o modo entre **Rascunho Rápido** (0.5x crédito) e **Estúdio Dramático** (1x crédito).
2. Pressione **`G`** na fala para colocá-la na fila de geração em segundo plano (você pode continuar navegando enquanto gera; um bipe avisa quando termina). Pressione **`U`** para consultar o andamento da fila.
3. Se a geração saiu com entonação indesejada, pressione **`Shift+G`** para forçar um **Novo Take Inédito** ignorando o cache.
4. **Regenerar apenas um trecho da fala (sem gastar créditos na fala inteira):**
   - Navegue até a primeira palavra que ficou estranha.
   - Selecione as palavras problemáticas com **`Shift+Seta Direita`** (ou marque início com **`[`** e fim com **`]`**).
   - Pressione **`G`** (ou `Shift+G`). O estúdio sintetiza só aquele trecho com contexto gratuito ao redor e emenda sem estalo no take existente.
5. **Gerar várias falas de uma vez:** selecione as falas desejadas com **`Shift+Seta Baixo`** e pressione **`G`**.

### 2.5. Como funciona a seleção em dois níveis (palavras vs. falas)
1. **Nível 1 — Selecionar palavras dentro de uma fala:**
   - **`Shift+Seta Direita / Esquerda`**, **`Shift+Home / End`** ou marque o início com **`[`** e o fim com **`]`** na mesma fala.
2. **Nível 2 — Selecionar falas inteiras:**
   - **`Shift+Seta Cima / Baixo`**, **`Ctrl+Shift+Home / End`** ou marque `[` numa fala e `]` em outra fala.
3. **Atenção importante:** navegar com as setas **sem `Shift`** **não apaga sua seleção**. Quando o cursor entra ou sai da área selecionada, o NVDA avisa *"(dentro da seleção)"* ou *"(fora da seleção)"*.
   - **Dentro da seleção:** `Espaço` toca só a seleção, `Shift+Espaço` toca a seleção em loop, `G` regenera o trecho/lote, `Delete` corta o trecho ou apaga as falas, e `Alt+Seta Cima/Baixo` ajusta o volume da seleção.
   - **Limpar a seleção:** pressione **`Escape`**.

### 2.6. Como cortar palavras, gagueiras, respirações e silêncios sem estalos
1. Navegue palavra por palavra usando **`Seta Direita / Esquerda`**.
2. Pressione **`P`** na palavra que pretende cortar. O programa silencia o NVDA e toca um **Micro-Loop de Fronteira** para você ouvir exatamente o ponto de corte em cruzamento por zero (*Zero-Crossing*).
3. Pressione **`Delete`** para cortar aquela palavra — ou todo o trecho de palavras selecionado — puxando automaticamente o restante da linha do tempo (*Ripple*). O `Backspace` isolado nunca apaga nem corta itens em listas.
4. Para apagar uma fala inteira (ou todas as falas selecionadas), pressione **`Ctrl+Backspace`**.
5. Para limpar pausas longas ou atenuar respirações em todo o projeto de uma vez, pressione **`/`** e digite `/cortar silencio` ou `/atenuar respiracoes`.

### 2.7. Como ajustar o volume de um personagem inteiro, de uma fala ou de uma palavra
Os atalhos **`Alt+Seta Cima` (`+1 dB`)**, **`Alt+Seta Baixo` (`-1 dB`)** e **`Alt+Shift+Seta Cima/Baixo` (`+/- 3 dB`)** trabalham em silêncio cirúrgico do NVDA e mudam o alcance conforme o que estiver selecionado:
1. **Sem seleção (ou cursor fora da seleção):** ajusta o volume de **todas as falas daquele personagem** no roteiro (incluindo sua faixa dentro de falas em coro multi-personagem), preservando diferenças relativas já feitas.
2. **Seleção de várias falas (`Shift+Seta Baixo`):** ajusta somente as falas selecionadas.
3. **Todas as palavras da fala selecionadas (`Home` -> `Shift+End`):** ajusta apenas aquela fala isolada.
4. **Seleção parcial de palavras (`Shift+Seta Direita` em parte da frase):** aplica **Clip Gain Cirúrgico** com rampa suave apenas naquelas palavras.
- Pressione **`H`** para ouvir o volume exato em dB e demais detalhes da fala.

### 2.8. Como ajustar pausas dramáticas e fazer personagens se interromperem
1. Pare o cursor na fala que entra depois.
2. Pressione **`Alt+Seta Direita`** (`+100 ms`) ou **`Alt+Shift+Seta Direita`** (`+500 ms`) para aumentar o silêncio dramático antes da fala.
3. Pressione **`Alt+Seta Esquerda`** (`-100 ms`) ou **`Alt+Shift+Seta Esquerda`** (`-500 ms`) para aproximar a resposta — e se continuar reduzindo para valores negativos, a fala passa a **sobrepor o final da fala anterior**, criando uma interrupção natural!
4. A cada toque, o NVDA fica em silêncio e o programa reproduz uma prévia curta da transição entre as duas falas.
5. Pressione **`H`** para conferir exatamente quantos milissegundos existem antes da fala. Na Paleta `/`, você também pode usar `/pausa +500ms` ou `/interromper 300ms`.

### 2.9. Como colocar efeitos sonoros, ambientes e músicas na palavra certa (com Pre-Roll)
1. Pare o cursor na **palavra exata** onde o efeito ou fundo deve ocorrer (ou onde a música deve entrar).
2. Pressione **`E`** (ou **`Alt+2`** / **`Shift+E`**) para abrir o **Gerenciador Unificado de Efeitos Sonoros da Cena**.
3. Dentro dele:
   - Pressione **`A`** (ou **`Insert`**) para selecionar um arquivo `.wav`, `.mp3`, `.ogg` ou `.flac` do seu computador (ou um stem integrado), testar com **`Espaço`** e ancorar.
   - Ou pressione **`G`** para gerar um efeito sonoro novo por IA (ElevenLabs SFX).
4. Para fazer o som começar **antes** da palavra ou da fala (**Pre-Roll**, `offset_ms < 0`):
   - No Gerenciador de Efeitos, selecione o evento e pressione **`O`** / **`Shift+O`** (ou **`Ctrl+O`** para escolher em lista pesquisável), ou adicione direto pela Paleta `/` com:
     - `/sfx porta abrindo -1.5s` (toca 1.5s antes da palavra, empurrando a fala com Ripple)
     - `/ambiente chuva -3s` (abre espaço de 3s antes da fala e continua em loop)
     - `/musica suspense -5s sobrepor` (começa 5s antes da fala, sobrepondo sobre a fala anterior sem criar buraco no diálogo)
5. **Reprodução na 1ª palavra da fala:** pressionar **`Espaço`** toca estritamente a partir da voz; pressionar **`Ctrl+Espaço`** na 1ª palavra toca incluindo todo o *Pre-Roll* que antecede a fala.

### 2.10. Como trocar de ambiente/música sem corte brusco e encerrar fundos numa palavra
1. **Auto-Crossfade na mesma camada:** quando você ancora um novo ambiente (`AMBIENCE`) ou nova música (`MUSIC`) na mesma cena com modo padrão (não `OVERLAP`), o evento anterior da mesma camada encerra automaticamente com crossfade suave no ponto de entrada do novo som.
2. **Ponto de saída manual numa palavra:** navegue até a palavra onde você quer que a música ou chuva pare e pressione **`Alt+E`**.
   - Se houver apenas um fundo ativo na cena, o ponto de saída é marcado imediatamente nessa palavra.
   - Se houver 2 ou mais fundos ativos simultaneamente, abre-se uma lista acessível para você escolher qual deles deve encerrar ali.
3. **Loop sem cliques (`R`):** no Gerenciador de Efeitos (`E` / `Alt+2`), pressione **`R`** para ativar ou desativar a repetição contínua em cena com crossfade *equal-power* sem estalos na emenda.

### 2.11. Como copiar/colar efeitos (com VST) ou colar áudios do Windows Explorer
1. **Clonar um efeito já configurado entre palavras:**
   - Pare na palavra que tem o efeito (ou navegue entre efeitos da cena com **`Tab`** / **`Shift+Tab`**).
   - Pressione **`Ctrl+C`** para copiar o efeito inteiro (arquivo, volume, pan, Pre-Roll e cadeia de plugins VST).
   - Vá até outra palavra e pressione **`Ctrl+V`** para colar o clone pronto.
2. **Colar um arquivo de áudio copiado no Windows Explorer:**
   - Copie qualquer arquivo `.wav`/`.mp3` no Explorer com `Ctrl+C`, volte ao Roteiro Vivo, pare na palavra desejada e pressione **`Ctrl+V`**: o áudio é importado para o projeto, ancorado na palavra e reproduzido em contexto.
   - Se preferir escolher camada (`SFX`, `AMBIENCE`, `MUSIC`) e Pre-Roll antes de confirmar, pressione **`Ctrl+Shift+V`**.
3. **Copiar texto do diálogo:** para copiar o texto da fala ou seleção de palavras para a área de transferência, use **`Ctrl+Shift+C`**.

### 2.12. Como fazer dois personagens falarem ao mesmo tempo (Coro e Camadas de Voz)
1. No roteiro, coloque dois ou mais nomes separados por vírgula (ex.: `CARLOS, ANA: Vamos agora!`), ou abra uma fala existente e use `/nova camada Rachel` na Paleta `/`.
2. Pressione **`Shift+L`** (ou **`Alt+T`**) para abrir o **Gerenciador de Faixas e Camadas de Voz**:
   - **`M`** alterna entre **Camadas Simultâneas (Coro)** e **Take Exclusivo**.
   - **`Espaço`** ativa ou muta cada voz; **`Enter`** define a faixa principal; **`Seta Esquerda/Direita`** (ou `[`/`]`) ajusta o volume de cada voz; **`,` / `.`** ajusta o Pan individual (ex.: um personagem à esquerda e outro à direita); **`P`** ouve solo.
3. No Roteiro Vivo, pressione **`A`** (`Shift+A` / `Ctrl+A`) para **Alinhar Coro** automaticamente pela Técnica 1 (*Frases e Pontuação*) ou Técnica 3 (*Sub-blocos de 2 a 3 palavras*), mantendo os personagens sincronizados sem alterar a velocidade da voz.
4. Para gravar você mesmo cantando ou falando junto por cima de uma fala já existente, pressione **`Shift+R`** (*Overdub Multipista*).

### 2.13. Como aplicar Pintura Acústica empilhável (telefone + movimento no Rack VST)
1. Pare em qualquer fala e pressione **`S`** para abrir o **Pintor Acústico** diretamente no **Rack de Plugins VST (`Alt+4`)** focado na fala atual, ou **`Shift+S`** para focar nos plugins do **Personagem atual**. Assim você ajusta telefone, oclusão, caverna, distância e movimento como plugins reais empilháveis.
2. Dentro do Rack (`Alt+4`), pressione **`P`** para escolher presets prontos empilháveis (*Telefone / Rádio*, *Movimento Esquerda para Direita*, *Atrás da Porta*, *Caverna*) ou **`A`** (`Ctrl+A` / `Insert`) para inserir o plugin **Pintor Acústico & Movimento 3D**; escolher *Centro Próximo* limpa apenas os efeitos espaciais preservando compressor e EQ.
3. Pela Paleta `/`: `/mover esquerda -> direita 3s`, `/posicionar telefone`, `/empilhar telefone + esquerda para direita`.

### 2.14. Como mixar as 4 camadas e usar o Auto-Ducking
1. Pressione **`Alt+3`** para ir ao **Mixer de 4 Camadas** (*Vozes*, *SFX*, *Ambiência*, *Música*).
2. Use **`Seta Cima / Baixo`** para escolher a camada e **`Seta Esquerda / Direita`** para ajustar o volume (com `Shift` para ajuste fino de `0.5 dB`).
3. Pressione **`M`** para **Mute** (silenciar a camada) e **`S`** para **Solo** (ouvir apenas aquela camada).
4. Pressione **`D`** para ligar/desligar o **Auto-Ducking espectral** (que abaixa música/ambiente automaticamente sempre que uma voz fala) e **`Shift+D`** para configurar redução em dB, limiar, ataque e release.
5. Pressione **`I`** para alternar o **Modo de Inspeção Vertical** (`Cima/Baixo` = Volume, `Esquerda/Direita` = Pan) e **`H`** para ouvir o **Resumo de Saúde da Mixagem** (LUFS integrado, Pico real e risco de mascaramento vocal).

### 2.15. Como adicionar e ajustar os 60 Plugins VST/DSP
1. Para ir direto aos plugins de quem você quer processar:
   - No Roteiro Vivo (`Alt+1`), pressione **`S`** para abrir o Rack focado na **Fala atual**, ou **`Shift+S`** para focar no **Personagem atual**.
   - No Gerenciador de Efeitos (`E`), selecione o efeito e pressione **`V`** para abrir o Rack focado naquele **Efeito específico**.
   - Ou pressione **`Alt+4`** a qualquer momento e use **`L`** / **`Shift+L`** (ou **`Ctrl+L`**) para escolher o Alvo (`Bus`, `Master`, `Personagem`, `Fala` ou `Efeito`).
2. Pressione **`A`**, **`Ctrl+A`** ou **`Insert`** para abrir o catálogo pesquisável dos **60 plugins locais** (e **`P`** para aplicar ou **`Shift+P`** para salvar um **Preset de Cadeia FX**).
3. Use **`Tab`** / **`Shift+Tab`** para navegar pelos controles internos do painel (`Ctrl+Tab` abre a lista pesquisável de plugins na cadeia), **`Alt+Seta Cima/Baixo`** (ou `[`/`]`) para reordená-los, **`Delete`** para remover o plugin selecionado (ou **`Ctrl+Delete`** para limpar a cadeia toda — `Backspace` não apaga) e **`Escape`** para voltar ao Roteiro Vivo.
4. Filtre parâmetros pelas 5 abas semânticas usando **`0`** (Todos) a **`5`** (ou **`C`** para ciclar), escolha o parâmetro com **`Cima/Baixo`** e ajuste com **`Esquerda/Direita`** (`Shift` fino, `PageUp/PageDown` largo).
5. Recursos exclusivos de acessibilidade no Rack:
   - **`B`**: Bypass com **Auto-Gain Match** automático (compensa a diferença de volume para você comparar apenas a qualidade, sem ser enganado por volume mais alto).
   - **`G`**: **Sonda de Redução de Ganho (GR)** (lê em voz alta quantos dB o compressor está comprimindo).
   - **`S`**: **Solo de Banda de Equalizador** para varrer frequências e achar ressonâncias irritantes.
   - **`R`** / **`Shift+R`**: Restaura parâmetro (ou todo o plugin) ao padrão de fábrica.

### 2.16. Como dividir, criar, fundir e organizar cenas (`Alt+C`)
1. No Roteiro Vivo (`Alt+1`), pare na fala onde deseja começar uma nova cena e pressione **`Alt+C`**.
2. Pressione **`D`** para **Dividir a cena atual exatamente na fala onde o cursor está** (todos os efeitos ancorados das falas movidas acompanham suas palavras!).
3. Outras ações dentro de `Alt+C`:
   - **`Enter`**: salta imediatamente para a cena selecionada.
   - **`Insert`** / **`Shift+Insert`**: cria nova cena depois ou antes da selecionada.
   - **`M`**: funde a cena selecionada com a próxima cena.
   - **`F2`** ou **`E`**: edita Título, Ambiente Acústico (ex.: *Caverna*, *Sala de Estar*, *Rua*) e tempo de Crossfade (ms).
   - **`Alt+Seta Cima/Baixo`** ou **`[` / `]`**: move a cena para cima ou para baixo na ordem da história.
   - **`Delete`**: exclui a cena selecionada.

### 2.17. Como exportar a história masterizada e faixas separadas
1. Pressione **`Ctrl+E`** (ou digite `/exportar wav` ou `/exportar mp3` na Paleta `/`).
2. Escolha o formato (`WAV`, `MP3`), ative a geração de **Stems separados** (*Vozes*, *SFX*, *Ambiência*, *Música*) e legenda/roteiro sincronizado (`.srt` / `.vtt` / `.txt`).
3. O motor aplica a normalização **LUFS** configurada (padrão `-16 LUFS`, ajustável com `/normalizar -16 lufs`) com proteção contra *clipping* (*True Peak*).

---

## 3. Referência Completa de Atalhos por Janela e Painel

### 3.1. Padrão Universal de Ciclagem (`<Tecla>`, `Shift+<Tecla>`, `Ctrl+<Tecla>`)
Sempre que uma tecla alternar opções no Echosphere Studio, vale a mesma regra:
- **`<Tecla>`**: avança para a próxima opção (`+1`).
- **`Shift + <Tecla>`**: volta para a opção anterior (`-1`).
- **`Ctrl + <Tecla>`**: abre uma lista pesquisável (`CycleDropdownDialog`) já posicionada no item atual.

### 3.2. Atalhos Globais (Qualquer Painel)
| Atalho | Ação |
| :--- | :--- |
| `Alt+1` | Ir para **1. Roteiro Vivo & Direção de Diálogo** |
| `Alt+2` | Abrir diretamente o **2. Gerenciador Unificado de Efeitos Sonoros da Cena** |
| `Alt+3` | Ir para **3. Mixer Inteligente de 4 Camadas** |
| `Alt+4` | Ir para **4. Host Acessível de Plugins VST3 (60 Plugins)** |
| `Alt+5` | Ir para **5. Configurações & Diagnóstico** |
| `F6` / `Shift+F6` / `Ctrl+F6` | Ciclar entre painéis / abrir lista pesquisável de painéis |
| `/` | Abrir **Paleta de Comandos em Linguagem Natural** |
| `Ctrl+N` / `Ctrl+O` / `Ctrl+S` | Novo Projeto / Abrir Projeto (SQLite) / Salvar Projeto |
| `Ctrl+E` | Exportar e Masterizar Áudio Final |
| `Ctrl+Z` / `Ctrl+Y` (ou `Ctrl+Shift+Z`) | Desfazer / Refazer (até 50 níveis) |
| `Ctrl+P` | Abrir **Construtor Guiado de Perfil Vocal** (14 atributos) |
| `F1` | Ouvir resumo rápido de atalhos do painel atual |
| `Shift+F1` | Abrir **Manual Interativo e Guia "Como Fazer..."** |
| `F12` | Marcar Bug na Caixa-Preta (Flight Recorder) |
| `Ctrl+Shift+D` | Ligar / Desligar Modo Debug (Telemetria) |
| `F9` | Executar Validação **Pré-Voo** antes de exportar |
| `Alt+F4` | Sair do Echosphere Studio |

### 3.3. Roteiro Vivo & Direção de Diálogo (`Alt+1`)
| Atalho | Ação |
| :--- | :--- |
| `Seta Cima` / `Seta Baixo` | Fala anterior / próxima (atravessando cenas continuamente) |
| `Ctrl+Seta Cima` / `Ctrl+Seta Baixo` | Saltar para cena anterior / próxima |
| `Seta Esquerda` / `Seta Direita` | Palavra anterior / próxima (leitura limpa) |
| `Ctrl+Seta Esquerda` / `Ctrl+Seta Direita` | Saltar 5 palavras atrás / adiante dentro da fala atual |
| `Home` / `End` | Primeira / última palavra da fala atual |
| `Ctrl+Home` / `Ctrl+End` | Primeira fala / última palavra da cena atual |
| `Shift+Esq/Dir` ou `Shift+Home/End` | Selecionar palavras dentro da fala |
| `Shift+Cima/Baixo` ou `Ctrl+Shift+Home/End` | Selecionar falas inteiras |
| `[` / `]` | Marcar início `[` e fim `]` de seleção (palavras ou falas) |
| `Escape` | Limpar seleção (setas sem Shift mantêm a seleção guardada) |
| `Espaço` | Tocar/Pausar fala atual ou seleção quando o cursor está dentro dela |
| `Shift+Espaço` | Tocar seleção em loop contínuo |
| `Ctrl+Espaço` | Tocar continuamente (na 1ª palavra inclui Pre-Roll de efeitos) |
| `J` / `L` | Voltar 2 palavras / Avançar 2 palavras (`L` sobre seleção abre Comping de Takes) |
| `Alt+Cima` / `Alt+Baixo` (`+Shift`: 3 dB) | Ajustar volume (+/- 1 dB ou +/- 3 dB) em **silêncio do NVDA** |
| `Alt+Esq` / `Alt+Dir` (`+Shift`: 500 ms) | Ajustar pausa dramática / sobreposição antes da fala em **silêncio** |
| `F` / `Shift+F` | Editar texto e tags `[...]` da fala / Trocar personagem |
| `Insert` / `Shift+Insert` | Inserir falas abaixo / acima da fala atual |
| `N` | Colar ou escrever roteiro bruto com várias cenas |
| `G` / `Shift+G` / `U` | Gerar voz (ou regenerar trecho / gerar lote) / Novo Take / Fila |
| `Q` / `Shift+Q` / `Ctrl+Q` | Alternar modo Rascunho (0.5x) e Estúdio (1x) |
| `V` / `B` / `Shift+V` | Catálogo Minhas Vozes / Comunidade / Ciclar voz do elenco |
| `Shift+L` ou `Alt+T` | Abrir **Gerenciador de Faixas de Voz / Coro** |
| `A` / `Shift+A` / `Ctrl+A` | Alinhar Coro Multi-Faixa (Frases / Sub-blocos / Original) |
| `R` / `Shift+R` / `I` | Gravar microfone / Overdub multipista / Importar WAV/MP3 |
| `P` / `Delete` | Ouvir Micro-Loop em silêncio / Cortar palavra ou seleção com Ripple |
| `Ctrl+Backspace` | Apagar fala atual ou falas selecionadas com Ripple |
| `Tab` / `Shift+Tab` | Ir para próximo / anterior efeito sonoro ancorado na cena |
| `E` / `Shift+E` / `Alt+2` | Abrir **Gerenciador Unificado de Efeitos Sonoros da Cena** |
| `Alt+E` | Definir/escolher ponto de saída na palavra para fundos ativos |
| `Shift+Delete` | Remover efeito ancorado da palavra atual (sem cortar a palavra) |
| `Ctrl+C` / `Ctrl+Shift+C` | Copiar efeito ancorado da palavra / Copiar texto da fala ou seleção |
| `Ctrl+V` / `Ctrl+Shift+V` | Colar efeito clonado, arquivo WAV/MP3 ou falas / Colar com opções |
| `S` / `Shift+S` | Abrir **Rack VST (`Alt+4`)** focado na Fala / no Personagem atual |
| `H` / `Shift+H` / `C` | Ler detalhes completos da fala / Ler apenas comentário `//` / Créditos ElevenLabs |
| `Ctrl+F` / `F3` / `Shift+F3` | Busca Unificada no roteiro / Próxima / Anterior ocorrência |
| `Ctrl+G` / `Ctrl+M` | Salto Direto por tempo ou fala / Unir fala com a próxima |
| `W` / `Alt+V` / `Alt+L` / `Alt+M` | Automação Elástica / Direção Expressiva e Léxico / Auto-Level / Ficha Técnica |
| `Alt+C` | Abrir **Gerenciador Estrutural de Cenas** |
| `Apps` ou `Shift+F10` | Menu de Contexto Nativo completo |

### 3.4. Gerenciador de Efeitos Sonoros da Cena (`E` / `Alt+2`)
| Atalho | Ação |
| :--- | :--- |
| `A` ou `Insert` | Adicionar arquivo de áudio do computador ou stem integrado |
| `G` | Gerar novo efeito sonoro com IA (ElevenLabs SFX) |
| `V` | Abrir Rack VST (`Alt+4`) focado no efeito selecionado |
| `Enter` / `P` | Saltar no roteiro para a palavra ancorada / Pré-escuta rápida |
| `Ctrl+Espaço` | Tocar/Pausar reprodução contínua a partir do evento selecionado (inclui Pre-Roll na 1ª palavra) |
| `Espaço` / `Delete` | Mutar ou Desmutar efeito / Remover efeito da cena |
| `Seta Esq/Dir` ou `[` / `]` | Ajustar volume (+/- 1 dB, `Shift` +/- 3 dB) em silêncio com audition |
| `,` / `.` (`Shift` ajusta ponto final) | Ajustar Pan Estéreo (-10% / +10%) |
| `O` / `Shift+O` / `Ctrl+O` | Ciclar ou escolher **Pre-Roll** (`offset_ms`, ex.: `-1.5s`, `-3s`) |
| `M` / `Ctrl+M` | Alternar modo **RIPPLE** (empurra fala) vs **SOBREPOR** (`OVERLAP`) |
| `L` / `Shift+L` / `Ctrl+L` | Alternar camada (`SFX`, `AMBIENCE`, `MUSIC`) |
| `R` | Ligar/Desligar **Loop Contínuo** na cena (*equal-power crossfade*) |
| `I` / `Shift+I` / `Ctrl+I` e `F` / `Shift+F` / `Ctrl+Shift+F` | Ajustar (avançar/retroceder/lista) Fade-In e Fade-Out em ms |
| `T` | Selecionar palavra para Ponto de Saída do fundo |
| `Ctrl+F` / `Ctrl+C` / `Ctrl+V` | Filtrar lista / Copiar evento / Colar evento ou arquivo de áudio |

### 3.5. Gerenciador Estrutural de Cenas (`Alt+C`)
| Atalho | Ação |
| :--- | :--- |
| `Setas Cima/Baixo` / `Enter` | Navegar pelas cenas / Saltar para a cena selecionada |
| `Insert` / `Shift+Insert` | Criar nova cena depois / antes da cena selecionada |
| `D` | **Dividir a cena atual** exatamente na fala selecionada no roteiro |
| `M` | **Fundir** a cena selecionada com a cena adjacente |
| `F2` ou `E` | Editar Título, Ambiente Acústico e tempo de Crossfade (ms) |
| `Alt+Seta Cima/Baixo` ou `[` / `]` | Reordenar cena para cima ou para baixo |
| `Delete` | Excluir cena selecionada |

### 3.6. Catálogo de Vozes (`V` / `B`), Perfil Vocal (`Ctrl+P`) e Faixas/Coro (`Shift+L`)
| Janela / Atalho | Ação |
| :--- | :--- |
| **Catálogo (`V`/`B`):** `Alt+1` / `Alt+2` / `Alt+3` | Trocar entre Minhas Vozes / Comunidade / Criar Voz (Voice Design) |
| `Espaço` / `Enter` | Ouvir prévia gratuita da voz / Escalar voz para o personagem |
| `F4` ou `Ctrl+F` / `F2` / `F3` / `F5` | Focar busca / Filtros Rápidos / Limpar filtros / Atualizar lista |
| `F7` ou `Alt+F` | Favoritar ou Adicionar/Remover voz da conta sem fechar janela |
| `F8` / `Shift+F8` / `Ctrl+F8` (ou `Alt+O`) | Ciclar ou escolher ordenação das vozes |
| `F6` / `Alt+PgDn` / `Alt+PgUp` | Paginar resultados da Comunidade (ou abrir Perfil na aba Criar Voz) |
| **Perfil Vocal (`Ctrl+P`):** `Tab` / `Espaço` / Letras | Listas de parada única de `Tab`: navegue com setas, marque com `Espaço` |
| **Faixas/Coro (`Shift+L`):** `Espaço` / `Enter` / `M` | Ligar-Mutar faixa / Definir principal / Alternar Coro vs Exclusivo |
| **Faixas/Coro:** `Esq/Dir` (`[`/`]`) / `,` `.` / `P` / `Del` | Volume dB / Pan / Ouvir Solo / Excluir faixa |

### 3.7. Mixer (`Alt+3`), Rack VST (`Alt+4`) e Configurações (`Alt+5`)
| Painel / Atalho | Ação |
| :--- | :--- |
| **Mixer (`Alt+3`):** `Cima/Baixo` / `Esq/Dir` (`+Shift`) | Escolher camada (ou 5ª linha Master Bus via `L`/`End`/`5`) / Ajustar ganho em dB |
| **Mixer:** `M` / `S` / `D` / `Shift+D` / `B` / `Shift+H` / `Enter` / `Ctrl+D` | Mute ou Checagem Mono (no Master) / Solo / Auto-Ducking / Config Ducking ou Teto True-Peak / Alternar Slots A/B / Inspetor de Anomalias da Mixagem (salta ao ponto com `Enter`) / Lista LUFS e True-Peak do Master |
| **Rack VST (`Alt+4`):** `L` / `Ctrl+L` | Ciclar / escolher Alvo (`Bus`, `Master`, `Personagem`, `Fala`, `Efeito`) |
| **Rack VST:** `Tab` / `Ctrl+Tab` / `A` (`Ctrl+A`, `Ins`) / `P` (`Shift+P`) / `Alt+Cima-Baixo` / `Del` (`Ctrl+Del`) / `Esc` | Navegar controles / Lista de plugins na cadeia / Inserir dos 60 plugins / Aplicar ou Salvar Presets FX / Reordenar / Remover ou limpar / Voltar |
| **Rack VST:** `0`..`5` / `C` / `Esq-Dir` / `PgUp-PgDn` / `R` | Filtrar categoria semântica / Ajustar parâmetro / Restaurar padrão |
| **Rack VST:** `B` / `Shift+B` / `G` / `S` / `H` | Bypass com Auto-Gain Match / Comparação A/B da cadeia / Sonda GR / Solo banda EQ / Detalhes |
| **Configurações (`Alt+5`):** `Enter`/`Espaço` / `Shift+Enter` / `Ctrl+Enter` | Avançar / Retroceder / Lista pesquisável de dispositivos, auto-save, backups, API e item 15 (Pré-Roll Contínuo de 0 a 5000 ms para `Ctrl+Espaço`) |

### 3.8. Estação Profissional: Acústica IR Real, Direção Expressiva, Comping e Confiabilidade (Spec 0013)
| Funcionalidade / Atalho | Ação |
| :--- | :--- |
| **Acústica Real da Cena (`Alt+C` -> `F2`/`E`):** `Reverb IR (%)`, `Cauda IR (ms)`, `IR WAV Próprio`, `Intro`/`Outro (ms)`, `Ponte Musical` | Aplica convolução IR real por cena com atenuação e absorção do ar contínuas por distância, cauda sem corte seco e entrada/saída automáticas |
| **Edição Cirúrgica de SFX (`Alt+2`):** `E` ou `F2` / `Alt+Esq/Dir` (`+Shift`) | Abre Trim, Ponto de Sincronia, Pitch (`-12..+12` st), Velocidade (`0.5x..2.0x`), Reverso, Curva de Fade, Sidechain Ducking e ajuste fino de deslocamento (`±50 ms` / `±10 ms`) |
| **Direção Vocal (`Alt+V` no Roteiro):** Estabilidade, Estilo, Velocidade, Léxico Fonético | Sobrepõe expressividade/velocidade da fala e cadastra pronúncias fonéticas enviadas só ao TTS sem alterar o texto nem as legendas `.srt`/`.vtt` |
| **Micro-Pausa (`Alt+Esq/Dir` na 2ª+ palavra)** e **Comping (`L` sobre seleção de palavras)** | Encurta/alonga silêncio interno entre palavras com Ripple ou costura um trecho de palavra vindo de outro take alternativo |
| **Auto-Level Dramático (`Alt+L`)**, **Pré-Voo (`F9`)** e **Histórico (`Ctrl+Shift+Z`)** | Nivela diálogos preservando sussurros, gritos e distância; valida assets ausentes e falas sem voz antes de exportar; navega estados Desfazer/Refazer |
| **Bíblia de Elenco e Pacote Portátil (`.echopack`)** via Menu `Arquivo` | Importa vozes, perfis, cadeias VST, léxico e stems de outro episódio ou empacota/abre o projeto completo com todas as mídias e IRs em `.echopack` |

---

## 4. Guia Completo da Paleta de Comandos (`/`) com Exemplos Prontos

Pressione **`/`** em qualquer painel, digite o comando desejado (não precisa colocar acentos; **`Tab`** preenche a sugestão selecionada e **`Enter`** executa):

### Efeitos Sonoros, Ambiências, Trilhas e Saídas
- `/sfx trovao` — Ancora o som de trovão na palavra atual.
- `/sfx porta rangendo -1.5s` — Ancora 1.5s antes da palavra abrindo espaço (Ripple).
- `/sfx passos -2s sobrepor pan -1 -> +1` — Entra 2s antes sobrepondo e caminha da esquerda para a direita.
- `/ambiente chuva -20db -3s` — Inicia chuva em loop 3s antes da fala em `-20 dB`.
- `/musica suspense -14db -5s sobrepor` — Inicia trilha 5s antes sobrepondo na fala anterior com Auto-Ducking em `-14 dB`.
- `/parar musica` ou `/parar ambiente` — Define ponto de saída (fade-out) na palavra atual.
- `/gerar sfx explosao laser` — Abre o gerador de SFX por IA com a descrição já preenchida.

### Edição de Voz, Volume, Pausas, Cortes e Coro
- `/volume +3db` — Aumenta em 3 dB todas as falas do personagem atual.
- `/volume DETETIVE -2db` — Ajusta apenas o personagem `DETETIVE`.
- `/volume fala -2db` — Ajusta somente a fala atual.
- `/pausa +500ms` — Adiciona 500ms de pausa dramática antes da fala atual.
- `/pausa -200ms` ou `/interromper 300ms` — Cria sobreposição negativa para interrupção de fala.
- `/preroll 2000ms` (ou `/pre-roll 2s`) — Ajusta quantos ms recuar antes da palavra atual ao acionar `Ctrl+Espaço`.
- `/pronuncia Echosphere=Écosfír` — Cadastra substituição fonética para síntese mantendo a grafia original nas legendas.
- `/nivelar vozes` (ou `/nivelar projeto`) — Executa Auto-Level Dramático na cena atual ou em todo o projeto.
- `/cortar` ou `/cortar -2s` — Corta palavra/seleção ou os últimos 2s da fala com Zero-Crossing + Ripple.
- `/cortar silencio` — Encurta pausas longas acima de 400ms no projeto inteiro.
- `/atenuar respiracoes` — Atenua respirações detectadas em lote (`-12 dB`).
- `/personagem NARRADOR` — Renomeia o locutor da fala atual.
- `/nova camada Rachel` — Adiciona uma segunda faixa de voz em coro na fala atual.
- `/alinhar frases` ou `/alinhar subblocos` ou `/alinhar original` — Sincroniza vozes em coro.
- `/overdub` — Inicia ou finaliza gravação em overdub sobre a fala atual.
- `/mover esquerda -> direita 3s` ou `/posicionar caverna` ou `/espaco esquerda` — Aplica Pintura Acústica.

### Mixagem e Plugins VST
- `/solo vozes` / `/mute sfx` / `/desmutar musica` — Controla Solo e Mute das camadas.
- `/ducking -14db` — Ativa e define redução de Auto-Ducking da música.
- `/plugin vozes compressor` — Adiciona plugin na camada/personagem (ex.: `deesser`, `eq`, `reacomp`, `reaeq`).
- `/bypass vozes` / `/remover plugin vozes` / `/plugins` — Gerencia bypass, remoção e listagem de plugins.
- `/eq voz cortar 250hz 4db` — Aplica equalização rápida na voz.
- `/normalizar -16 lufs` — Define alvo LUFS da masterização.
- `/resumo mix` — Lê LUFS, Pico real e saúde de mascaramento vocal.

### Vozes ElevenLabs, Projetos, Cenas, Exportação e Manual
- `/criar voz homem grave de 50 anos` — Abre o Voice Design gerando prévias.
- `/comunidade suspense` / `/buscar vozes` / `/creditos` — Busca vozes (custo zero) e consulta saldo/economia de cache.
- `/modo flash` / `/modo estudio` — Alterna qualidade ElevenLabs.
- `/novo projeto O Misterio` / `/abrir Taverna` / `/salvar` / `/projetos` — Gerencia projetos no SQLite.
- `/backups` / `/restaurar backup` / `/autosave 30s` — Gerencia pontos de restauração e Auto-Save.
- `/cena nova O Porto` / `/cena dividir` / `/cena fundir` / `/cena renomear A Fuga` — Organiza cenas.
- `/consolidar` / `/limpar takes` — Empacota mídias usadas ou limpa takes órfãos sem vínculo.
- `/exportar wav` ou `/exportar mp3` — Renderiza e exporta a história masterizada.
- `/manual [termo]` ou `/como fazer [objetivo]` — Consulta imediata de orientação e abre o Manual Interativo.
- `/telemetria ligar` / `/marcar bug <nota>` / `/versao` — Diagnóstico da Caixa-Preta e versão instalada.
- `/pre-voo` / `/mono` — Executa Validador Pré-Voo para entrega ou alterna checagem Mono do Master Bus.
