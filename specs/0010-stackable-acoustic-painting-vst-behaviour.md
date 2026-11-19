# Behaviour Spec 0010: Empilhamento de Pintura Acústica e Unificação como Plugin no Rack VST

## Exemplo Concreto de Uso (Aprovado pelo Humano)
```python
import backend.main as bm
from backend.models.project import SpatialPreset

bm.state.open_project("demo")
line = bm.state.project.acts[0].scenes[0].lines[0]

# Empilha Telefone e depois Movimentação Esquerda -> Direita na mesma fala:
res1 = bm.apply_spatial(bm.SpatialUpdateRequest(line_id=line.id, preset=SpatialPreset.PHONE_RADIO))
res2 = bm.apply_spatial(bm.SpatialUpdateRequest(line_id=line.id, preset=SpatialPreset.MOVE_LEFT_TO_RIGHT))

assert res1["ok"] is True and res2["ok"] is True
assert "PHONE_RADIO" in res2["stacked_presets"]
assert "MOVE_LEFT_TO_RIGHT" in res2["stacked_presets"]
assert len([p for p in line.fx_chain if p.plugin_id.startswith("native.acoustic_painter")]) == 2
```

## Cenários Observáveis (Casos Antes da Aceitação)

### Cenário 1: Empilhamento de Telefone e Movimentação na mesma fala (API, Paleta `/` e DSP `float32`)
- **Dado (Given):** Uma fala com áudio gerado no projeto atual.
- **Quando (When):** O usuário aplica `PHONE_RADIO` e em seguida `MOVE_LEFT_TO_RIGHT` via `apply_spatial` (ou via Paleta `/posicionar telefone` seguido de `/mover esquerda -> direita`, ou comando combinado `/posicionar telefone mover esquerda -> direita`).
- **Então (Then):** Ambas as instâncias de `native.acoustic_painter` permanecem empilhadas em `line.fx_chain`, `res["stacked_presets"]` contém ambos os presets, o anúncio falado menciona o efeito empilhado e a renderização em `AudioEngine` produz sinal `float32` finito que possui filtragem passa-banda telefônica **e** movimento panorâmico real da esquerda para a direita (canal esquerdo dominante no início, canal direito dominante no fim).

### Cenário 2: Limpeza seletiva com Centro Seco (`CENTER_CLOSE`) preserva demais plugins VST
- **Dado (Given):** Uma fala contendo um compressor (`native.studio_compressor`) e dois efeitos de pintura acústica empilhados (`PHONE_RADIO` e `MOVE_LEFT_TO_RIGHT`) na sua `fx_chain`.
- **Quando (When):** O usuário aplica `SpatialPreset.CENTER_CLOSE` via `apply_spatial` (ou escolhe Centro Perto na lista `Alt+S`).
- **Então (Then):** Apenas as instâncias `native.acoustic_painter` são removidas da `fx_chain`, `line.spatial_preset` volta para `CENTER_CLOSE` e o compressor permanece intacto na cadeia.

### Cenário 3: Unificação de teclas no Roteiro Vivo (`S`, `Shift+S` e `Alt+S` única tecla de lista)
- **Dado (Given):** O usuário está no Roteiro Vivo (`Alt+1`) sobre uma fala.
- **Quando (When):** Pressiona `Ctrl+Shift+S`, depois `S`, depois `Alt+S`.
- **Então (Then):** `Ctrl+Shift+S` **não** abre nenhuma lista duplicada (retorna `False`); `S` abre diretamente a tela do Rack VST (`Alt+4`) focada na `LINE` atual (`target_type="LINE"`, `target_id=line.id`) para familiarização com a tela de plugins (e `Shift+S` foca o `CHARACTER`); e `Alt+S` é a única tecla que abre o `CycleDropdownDialog` de Pintura Acústica Empilhável (com opção direta para abrir o Rack VST `Alt+4`).

### Cenário 4: Uso e ajuste direto do plugin `native.acoustic_painter` no Rack VST (`Alt+4`)
- **Dado (Given):** O usuário está na tela do Rack VST (`Alt+4`) com alvo na `LINE` ou `CHARACTER`.
- **Quando (When):** Insere `native.acoustic_painter` do catálogo (`Ctrl+A` / `add_plugin_to_layer`) e ajusta os parâmetros semânticos (`phone_radio_pct`, `occlusion_pct`, `cave_echo_pct`, `pan_start_pct`, `pan_end_pct`, `distance_start_pct`, `distance_end_pct`, `wet_mix`).
- **Então (Then):** Os parâmetros ficam distribuídos nas categorias semânticas acessíveis (`Frequências`, `Espaço`, `Saída/Mix`, `Principais`), o processamento DSP combina simultaneamente telefone, oclusão, eco e trajetória panorâmica em `float32` finito, sem o Auto-Gain Match anular atenuações espaciais intencionais.

### Cenário 5: Imutabilidade do passado ao empilhar efeitos em fala posterior
- **Dado (Given):** Um projeto com 3 falas do mesmo personagem (`VIAJANTE`), sendo a Fala 1 já configurada com `RIGHT_CLOSE` e as Falas 2 e 3 herdando `RIGHT_CLOSE`.
- **Quando (When):** O usuário empilha `PHONE_RADIO` + `MOVE_LEFT_TO_RIGHT` na Fala 3.
- **Então (Then):** Apenas a Fala 3 e o perfil futuro em `voice_cast["VIAJANTE"]` recebem o novo empilhamento, preservando intactas as Falas 1 e 2 já existentes no passado.
