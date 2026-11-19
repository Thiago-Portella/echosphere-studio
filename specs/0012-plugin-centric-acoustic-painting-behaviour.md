# Behaviour Spec 0012: Pintura Acústica em Plugins/Presets e Atalhos Únicos Canônicos

## Exemplo Concreto de Uso (Aprovado pelo Humano)
```python
import backend.main as bm
from backend.models.project import StemLayer

bm.state.open_project("demo")
line = bm.state.project.acts[0].scenes[0].lines[0]

# 1. Aplica preset espacial do catálogo do Rack VST diretamente na fala:
res = bm.apply_vst_chain_preset(
    bm.VstPresetApplyRequest(
        preset_id="factory.spatial_move_left_to_right",
        layer=StemLayer.VOICES,
        target_type="LINE",
        target_id=line.id,
        replace_existing=False,
    )
)
assert res["ok"] is True
assert any(p.plugin_id == "native.acoustic_painter" for p in line.fx_chain)

# 2. Remove o plugin no Rack (Delete em Alt+4):
inst_id = line.fx_chain[0].instance_id
bm.remove_plugin_from_layer(
    bm.VstRemovePluginRequest(
        layer=StemLayer.VOICES,
        target_type="LINE",
        target_id=line.id,
        instance_id=inst_id,
    )
)
assert line.fx_chain == []
```

## Cenários Observáveis
1. **Lista de plugins vazia == áudio centralizado e seco:** Se uma fala não possui `native.acoustic_painter` na `fx_chain`, o som não aplica movimento estéreo nem filtros ocultos.
2. **Presets de Pintura Acústica no Rack (`P` em `Alt+4`):** Todos os 11 efeitos clássicos de Pintura Acústica aparecem no `FxChainPresetsDialog` como presets de fábrica baseados em `native.acoustic_painter`.
3. **Atalhos canônicos únicos:** Atalhos duplicados antigos (`Alt+S`, `Ctrl+Alt+V`, `Ctrl+Alt+F`, `Ctrl+Tab`, `Shift+E`, `Alt+T`, `Ctrl+J`, `Enter`/`K` no Roteiro, `[`/`]`, `Backspace`, `Ctrl+A`, `Insert`, `Ctrl+F1`, `Ctrl+Shift+Z`, `Ctrl+Shift+B`, `Ctrl+D`) deixam de disparar as ações duplicadas, restando apenas um atalho por função em toda a interface e nos manuais.
