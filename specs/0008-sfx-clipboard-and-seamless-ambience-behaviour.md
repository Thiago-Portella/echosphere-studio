# Behaviour Spec 0008: Área de Transferência de Efeitos, Crossfade Automático e Loop Sem Cliques

## Exemplo Concreto de Uso (Aprovado pelo Humano)
```python
# 1. Copiar um efeito ancorado na palavra atual (com plugins VST, volume, pan e pre-roll):
copy_res = copy_anchored_sfx_event(SfxCopyRequest(word_id="w-1"))
# -> {"ok": True, "event_id": "evt-abc", "clipboard_payload": "ECHOSPHERE_SFX_EVENT_V1:...", "spoken": "Efeito 'SFX: Passos' copiado..."}

# 2. Colar um arquivo .wav externo (copiado do programa de recorte) direto na palavra "w-2":
paste_res = paste_sfx_at_cursor(SfxPasteRequest(
    word_id="w-2",
    file_path="C:/temp/explosao_recorte.wav",
    auto_preview=True,
))
# -> Copia para assets/sfx_imported/explosao_recorte_<hash8>.wav, ancora em "w-2" e toca Audition In-Place!

# 3. Loop sem cliques com crossfade de potência constante:
looped = render_seamless_loop(stereo_arr, target_samples=44100 * 10, sample_rate=44100, crossfade_ms=200)
```

## Cenários Observáveis (Casos Antes da Aceitação)

### Cenário 1: Colagem de arquivo de áudio externo (`Ctrl+V` abrindo diálogo / `paste_sfx_at_cursor`)
- **Dado (Given):** Um arquivo de áudio externo válido em uma pasta externa e uma palavra selecionada no Roteiro Vivo.
- **Quando (When):** O usuário cola o arquivo via `Ctrl+V` na interface (ou confirma o `AddSfxFileDialog` pré-preenchido com camada/modo sugeridos) ou invoca `paste_sfx_at_cursor`.
- **Então (Then):** Na interface, `Ctrl+V` com arquivo externo na área de transferência abre `AddSfxFileDialog` com `initial_file_path` já preenchido e sugestão automática de camada (`MUSIC`/`AMBIENCE`/`SFX`) e modo (`OVERLAP`/`RIPPLE`); ao importar/confirmar ou chamar `paste_sfx_at_cursor`, o arquivo é copiado para `assets/sfx_imported/<stem>_<sha1_8><ext>`, um novo `AnchoredEvent` é criado na palavra selecionada apontando para a cópia interna, o projeto é salvo e a pré-escuta no contexto (`render_audition_in_place`) é disparada quando solicitada.

### Cenário 2: Cópia de efeito ancorado completo com plugins VST e colagem clonada (`Ctrl+C` -> `Ctrl+V`)
- **Dado (Given):** Uma palavra `w-1` com efeito ancorado configurado com ganho, pan, pré-rolagem, camada e cadeia `fx_chain` de plugins VST.
- **Quando (When):** O usuário copia o efeito na palavra `w-1` (`copy_anchored_sfx_event`) e cola na palavra `w-2` (`paste_sfx_at_cursor` com `clipboard_text`).
- **Então (Then):** Um novo `AnchoredEvent` distinto é ancorado em `w-2` preservando ganho, pan, `pan_end`, `spatial_preset`, `layer`, `offset_ms`, `entry_mode`, `loop_scene`, `fade_in_ms`, `fade_out_ms` e uma cópia independente de `fx_chain` com novos `instance_id`s.

### Cenário 3: Falha determinística ao copiar efeito em palavra sem efeito e cópia explícita de texto (`Ctrl+Shift+C`)
- **Dado (Given):** Uma fala com palavras no Roteiro Vivo onde a palavra sob o cursor não possui efeito sonoro ancorado.
- **Quando (When):** O usuário aciona `Ctrl+C` (`handle_script_copy_sfx` / `copy_anchored_sfx_event`) e em seguida `Ctrl+Shift+C` (`handle_script_copy_text`).
- **Então (Then):** A cópia de efeito retorna `ok=False` informando que não há efeito ancorado na palavra e orientando usar `Ctrl+Shift+C`, enquanto `Ctrl+Shift+C` copia o texto limpo da fala/seleção atual para a área de transferência do Windows.

### Cenário 4: Catálogo de Vozes exclusivo em `V` e diálogo pré-preenchido em `Ctrl+V` / `Ctrl+Shift+V`
- **Dado (Given):** O painel `ScriptTimelinePanel` focado e um arquivo de áudio válido disponível na área de transferência.
- **Quando (When):** O usuário pressiona `V`, `Ctrl+V` ou `Ctrl+Shift+V`.
- **Então (Then):** Apenas `V` abre o Catálogo de Vozes; `Ctrl+V` (com arquivo externo) e `Ctrl+Shift+V` jamais abrem o Catálogo de Vozes e abrem `AddSfxFileDialog` com `initial_file_path` já preenchido com o arquivo do clipboard (`Ctrl+V` com clone interno continua colando diretamente).

### Cenário 5: Crossfade automático na mesma camada (`AMBIENCE` / `MUSIC`)
- **Dado (Given):** Uma cena com dois eventos ativos de camada `AMBIENCE` em loop (`ev1` iniciando na primeira fala sem ponto de saída manual e `ev2` entrando posteriormente na mesma cena com `entry_mode="RIPPLE"`).
- **Quando (When):** `resolve_event_timeline_window` calcula a janela de `ev1` ou a mixagem da cena é renderizada.
- **Então (Then):** `ev1` encerra automaticamente após a entrada de `ev2` dentro da janela de crossfade da cena, sem continuar tocando indefinidamente por baixo de `ev2`; caso `ev2` seja marcado como `OVERLAP`, ambos convivem simultaneamente.

### Cenário 6: Seletor de ponto de saída (`Alt+E`) quando há múltiplos fundos ativos
- **Dado (Given):** Uma cena contendo dois ou mais eventos ativos nas camadas `AMBIENCE` ou `MUSIC`.
- **Quando (When):** O usuário aciona `Alt+E` em uma palavra no Roteiro Vivo.
- **Então (Then):** Um seletor acessível (`CycleDropdownDialog`) é exibido com os eventos de fundo ativos na cena para escolher qual terá seu ponto de saída (`end_anchor_word_id`) definido ou removido naquela palavra.

### Cenário 7: Loop sem cliques com crossfade de potência constante e alternância via tecla `R`
- **Dado (Given):** Um sinal estéreo não-periódico repetido para `target_samples` maiores que sua duração e um evento aberto no `SceneEventsManagerDialog`.
- **Quando (When):** `render_seamless_loop` gera o sinal em loop e o usuário pressiona `R` no `SceneEventsManagerDialog`.
- **Então (Then):** As junções entre repetições aplicam crossfade equal-power (`cos`/`sin`) eliminando saltos bruscos de amplitude e sanitizando eventuais `NaN`/`±Inf`, e a tecla `R` alterna `loop_scene` com anúncio claro do novo estado.
