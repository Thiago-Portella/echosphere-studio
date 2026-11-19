# Proposal 0011: Automação Elástica por Palavra, Higiene Híbrida de Diálogo e Exportação Broadcast com Capítulos

- **Status:** Accepted
- **Data:** 2026-11-16

## 1. Contexto e Problema (Por quê)
Embora o Echosphere Studio já ofereça mixagem em 4 camadas, 60 plugins DSP/VST, pintura acústica empilhável e normalização LUFS ITU-R BS.1770-4, uma pós-produção de nível comercial para rádio-dramas, podcasts narrativos e audiolivros exige três pilares adicionais de engenharia de áudio definidos em sessão interativa de `/grill-me`:
1. **Automação Elástica Ancorada em Palavras:** Trilhas musicais e ambiências precisam variar ganho (`dB`), panorâmica (`pan`) e oclusão espectral (`lowpass_hz` / `highpass_hz`) ao longo de uma cena acompanhando automaticamente qualquer *Ripple Edit* do roteiro.
2. **Higiene Acústica Híbrida de Diálogo:** Respirações e cliques variam conforme o drama; o diretor precisa de um padrão por personagem/projeto com sobrescrita rápida por fala (`INHERIT`, `NATURAL -6 dB`, `SMOOTH -12 dB`, `CLEAN -24 dB`, `OFF`) e costura sutil de *Room Tone* entre palavras sem criar buracos de zero digital nem dessincronizar timestamps.
3. **Metadados Editoriais, Capítulos por Cena e WAV Broadcast (`BWF`):** Arquivos finais precisam transportar ficha técnica, capítulos navegáveis em MP3 (`ID3v2 CHAP`/`CTOC`), FLAC (`CHAPTER001=...`) e WAV (`bext` + `cue ` + `LIST adtl labl`).

## 2. Condições de Sucesso
- **Decided:** Cada `AnchoredEvent` passa a suportar `automation_keyframes: List[AutomationKeyframe]` ancorados em `anchor_word_id` / `anchor_line_id` (persistidos em `scene_events.automation_json` no SQLite `data/echosphere.db`), controlando `target_gain_db`, `target_pan`, `lowpass_hz`, `highpass_hz`, `ramp_ms` e `curve` (`"S_CURVE"` ou `"LINEAR"`).
- **Decided:** A pré-escuta da rampa de automação (`P` no diálogo `W`) reproduz `2.0s` antes até `2.0s` depois da rampa em **Silêncio Cirúrgico do NVDA** (Regra 2).
- **Decided:** Higiene Acústica Híbrida via `DialogueLine.hygiene_mode` (`INHERIT`, `OFF`, `NATURAL`, `SMOOTH`, `CLEAN`) e padrão de personagem/projeto (`VoiceCastMember.voice_profile["breath_hygiene_mode"]` e `AccessibilitySettings.default_hygiene_mode`), com ciclagem rápida via `D` / `Shift+D` / `Ctrl+D` no Roteiro Vivo e aplicação não-destrutiva na mixagem com costura de *Room Tone* preservando exatamente a duração em amostras.
- **Decided:** Ficha Técnica e Metadados de Publicação em `Alt+M` (`AccessibilitySettings` persistido em `settings_json`), checkbox marcado por padrão no `ExportProjectDialog` (`Ctrl+E`) e injeção binária real de chunks BWF `bext`/`cue ` em `.wav`, frames `ID3v2 CHAP`/`CTOC` em `.mp3` e tags `CHAPTERnnn` em `.flac`.
- **Decided:** Todos os módulos novos respeitam o teto de **250 linhas**, declaram `# Role:` explícito, mantêm `policy` livre de I/O e são listados em `docs/ARCHITECTURE.md` e `EchosphereStudio.spec`.

## 3. Alternativas Rejeitadas (`Rejected`)
- **Rejected:** Exportação de sessão `.rpp` (REAPER) ou AAF — descartado no `/grill-me` em favor de manter o Echosphere Studio autossuficiente e elevar diretamente os Masters/Stems WAV para o padrão Broadcast Wave (`bext` + `cue`).
- **Rejected:** Automação por tempo fixo desconectada do texto — descartado porque perderia sincronia dramática após cortes e pausas *Ripple*.
- **Rejected:** De-breath apenas na exportação final — descartado porque o engenheiro precisa ouvir o resultado real imediatamente ao audicionar a fala no Roteiro Vivo.
- **Rejected:** Empilhar lógica nova dentro dos monolitos legados acima da catraca — descartado por violar `LEGACY_RATCHET_CEILING` em `tools/governance_rules.py`.
