# Behaviour Spec 0011: Automação Elástica, Higiene Híbrida de Diálogo e Exportação Broadcast

## Cenário 1: Automação Elástica Ancorada em Palavra Sobrevive a Ripple Edit
- **Dado** um projeto com trilha musical ancorada na Cena 1 e um `AutomationKeyframe` ancorado na palavra `"segredo"` definindo `target_gain_db = -14.0`, `lowpass_hz = 800.0`, `ramp_ms = 1000` e `curve = "S_CURVE"` (via tecla `W` ou `/automacao musica -14db 1s`).
- **Quando** a palavra anterior sofre corte com *Ripple* ou a fala tem sua pausa dramática alterada (`Alt+Setas`), deslocando `"segredo"` na linha do tempo.
- **Então** o instante absoluto da rampa recalcula-se automaticamente acompanhando o novo `start_ms` de `"segredo"`, o sinal após a rampa reflete a atenuação de ganho e o corte de altas frequências acima de `800 Hz`, e pressionar `P` no editor de automação reproduz `2s` antes até `2s` depois da rampa com o NVDA em silêncio cirúrgico.

## Cenário 2: Higiene Acústica Híbrida de Diálogo (`D` / `Shift+D` / `Ctrl+D`)
- **Dado** um personagem configurado com padrão `"NATURAL"` (`-6 dB`) e duas falas na cena: uma com `hygiene_mode = "INHERIT"` e outra ofegante com `hygiene_mode = "OFF"`.
- **Quando** o motor renderiza a mixagem e o usuário cicla o modo com `D` / `Shift+D` ou escolhe no dropdown `Ctrl+D` (ou via `/respiracao suave|limpa|natural|crua|herdar`).
- **Então** a fala herdada atenua respirações inter-palavras sem alterar a duração total em amostras e preenche lacunas digitais com *Room Tone* contínuo, enquanto a fala `"OFF"` preserva 100% do áudio respiratório original.

## Cenário 3: Ficha Técnica (`Alt+M`) e Capítulos / BWF na Exportação (`Ctrl+E`)
- **Dado** um projeto com 2 ou mais Cenas e metadados de publicação preenchidos em `Alt+M` (`author`, `director`, `series_title`, `episode_number`, `release_year`, `copyright_notice`, `synopsis`).
- **Quando** o usuário exporta em `WAV_24`, `MP3` e `FLAC` com a opção de embutir ficha técnica e capítulos marcada.
- **Então** os arquivos `.wav` gerados continuam legíveis por `soundfile.read` e contêm chunks RIFF `bext` e `cue ` com os marcadores de Cena; o arquivo `.mp3` contém tag `ID3v2` com `CTOC` e um frame `CHAP` por cena; e o `.flac` recebe bloco Vorbis Comment com `CHAPTER001`, `CHAPTER002` e metadados editoriais.

## Cenário 4: Governança, Telemetria e Persistência Relacional
- **Dado** qualquer operação via atalhos `W`, `D`, `Alt+M`, comandos `/` ou diálogo de exportação.
- **Quando** o projeto é salvo no SQLite `data/echosphere.db` e reaberto em nova sessão.
- **Então** todos os keyframes em `scene_events.automation_json`, `dialogue_lines.hygiene_mode` e metadados em `settings_json` retornam íntegros, e a Caixa-Preta (`logs/telemetry.db`) registra eventos estruturados e `FOCUS_CHANGE` nos diálogos.
