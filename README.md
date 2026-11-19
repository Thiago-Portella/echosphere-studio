# Echosphere Studio

**Echosphere Studio** é uma estação de trabalho de áudio digital (DAW) voltada para **direção de voz, áudio-drama, podcasts narrativos, sonoplastia elástica e mixagem**, projetada com **acessibilidade nativa de latência zero (< 5ms) para o leitor de telas NVDA** em Windows.

Construído 100% em Python com controles Win32 nativos (`wxPython`) e comunicação direta com a DLL oficial do NVDA (`nvdaControllerClient64.dll`), o Echosphere Studio elimina completamente o Modo de Navegação (buffer virtual) e garante resposta imediata entre teclado, síntese vocal do leitor de telas e motor de áudio.

> **Manual do Usuário:** Leia o [**Manual Completo do Echosphere Studio**](docs/MANUAL.md) para ver guias passo a passo *"Como Fazer..."*, todos os atalhos por painel e a referência da Paleta de Comandos (`/`). Dentro do programa, pressione **`Shift+F1`** (ou digite `/manual` na Paleta) para abrir o **Manual Interativo pesquisável**.

---

## Principais Recursos

- **Roteiro Vivo (`Alt+1`) e Sincronia Elástica (Word-Level Anchoring):**
  - Navegação contínua fala a fala (`ArrowUp`/`ArrowDown`) e palavra a palavra (`ArrowLeft`/`ArrowRight`, `Home`/`End`).
  - Seleção em dois níveis (palavras ou falas inteiras com `Shift+Setas` ou `[` / `]`), corte com cruzamento por zero (*Zero-Crossing*) + *Ripple* automático, inserção de falas (`Insert` / `Shift+Insert`) e exclusão com Ripple (`Ctrl+Backspace`).
  - Ajuste cirúrgico de volume por personagem, seleção ou *Clip Gain* de palavras (`Alt+Up`/`Alt+Down`), além de pausa dramática e sobreposição de falas (`Alt+Left`/`Alt+Right`).
- **Direção de Voz com ElevenLabs, Voice Design e Biblioteca da Comunidade:**
  - Cache imutável `SHA-256` em disco e SQLite (`data/echosphere.db`) e RAM para custo zero em repetições, envio automático de `previous_text`/`next_text` com timestamps palavra a palavra e regeneração cirúrgica de trechos (`G` / `Shift+G`).
  - Hub de Vozes unificado (`V` / `B`) com **Minhas Vozes**, **Biblioteca da Comunidade** e **Construtor de Perfil de Voz (`F6` / `Ctrl+P`)** com 14 atributos em português que geram prompts técnicos de estúdio em inglês.
  - Suporte a múltiplas camadas de voz / coro por personagem (`Shift+L`).
- **Gerenciador Unificado de Efeitos Sonoros da Cena (`E` / `Ctrl+Tab` / `Alt+2`):**
  - Fluxo direto sem indexação externa: adição direta de áudios do disco (`A`/`Insert`), geração por IA (`G`), salto direto para plugins VST do evento (`V`) e inspeção DSP sob demanda em memória (`SfxLibrarianService`).
  - Ancoragem de efeitos sonoros (`SFX`), ambientes (`AMBIENCE`) e trilhas (`MUSIC`) diretamente nas palavras do roteiro, com suporte a **Pre-Roll (`offset_ms < 0`)**, cópia/colagem inteligente (`Ctrl+C`/`Ctrl+V`) e modos **Ripple** ou **Overlap**.
- **Mixer de Cena (`Alt+3`) e Rack de Efeitos DSP (`Alt+4`):**
  - Mixagem multicanal com **Solo (`S`)**, **Mute (`M`)** e **Auto-Ducking espectral (`D` / `Shift+D`)** guiado pela voz.
  - Catálogo local de **60 plugins de processamento DSP em `float32`** (GVST, ReaPlugs e Nyquist), com *Auto-Gain Match* (`B`), *Gain Reduction Probe* (`G`), *EQ Band Solo* (`S`) e Presets de Cadeia de Efeitos (`P`).
- **Gerenciador Estrutural de Cenas (`Alt+C`) e Paleta de Comandos Naturais (`/`):**
  - Criação, divisão, fusão, reordenação e transição entre cenas.
  - Comandos naturais com normalização Unicode `NFKD` (ex.: `/ambiente chuva -3s`, `/pausa +500ms`, `/cortar silencio`, `/criar voz ...`, `/manual`).
- **Desfazer/Refazer Multi-Nível (`Ctrl+Z` / `Ctrl+Y`) e Caixa-Preta (`AgentTelemetryService`):**
  - Histórico profundo de até 50 níveis em todas as operações mutadoras persistido no SQLite WAL (`data/echosphere.db`) e telemetria estruturada em SQLite WAL (`logs/telemetry.db`) com mascaramento automático de credenciais.

---

## Tecnologias Utilizadas

- **Linguagem:** Python 3.14+
- **Interface Gráfica e Acessibilidade:** `wxPython` (Win32 nativo) + `nvdaControllerClient64.dll` (`ctypes`)
- **Motor de Áudio e DSP:** `numpy`, `scipy`, `sounddevice` (PortAudio stream persistente), `soundfile`
- **Backend e API Local:** `FastAPI`, `uvicorn`, `pydantic`, `httpx`, `websockets`
- **Empacotamento:** `PyInstaller` (executável único `EchosphereStudio.exe`)
- **Testes Automatizados:** `pytest`

---

## Pré-requisitos e Instalação

1. **Sistema Operacional:** Windows 10 ou 11 (64 bits), preferencialmente com o leitor de telas **NVDA** ativo.
2. **Python:** Python 3.12+ (ou Python 3.14).
3. Instale as dependências do projeto:

```powershell
pip install -r requirements.txt
pip install wxPython pyinstaller
```

---

## Variáveis de Ambiente

Copie o arquivo `.env.example` para `.env` (ou configure a chave diretamente pela interface em `Alt+5` -> Configurações / Paleta `/`):

```powershell
Copy-Item .env.example .env
```

Variáveis suportadas (veja [`.env.example`](.env.example)):
- `ELEVENLABS_API_KEY`: Chave da API ElevenLabs para síntese de voz, Voice Design e vozes da comunidade.
- `ECHOSPHERE_DEBUG`: Define `1` para iniciar a Caixa-Preta (Flight Recorder) ativa por padrão.
- `ECHOSPHERE_BASE_DIR`: Caminho base opcional para dados e assets.

---

## Como Compilar e Executar

### Compilar o Executável Único (`EchosphereStudio.exe`)

Para gerar ou atualizar o executável único na raiz do projeto:

```powershell
python build_exe.py
```

Para incrementar a versão SemVer (`patch`, `minor` ou `major`) e compilar:

```powershell
python build_exe.py --bump patch
```

### Executar o Echosphere Studio

Através do executável compilado ou dos scripts `.bat`:

```powershell
.\EchosphereStudio.exe
# Ou em modo debug (Caixa-Preta ativa):
.\echosphere.bat --debug
```

Para executar diretamente a partir do código-fonte durante o desenvolvimento:

```powershell
python main_wx.py --debug
```

### Executar a Suíte de Testes

```powershell
python -m pytest
```

---

## Licença

Distribuído sob a licença **MIT**. Consulte o arquivo [`LICENSE`](LICENSE) para mais informações.
