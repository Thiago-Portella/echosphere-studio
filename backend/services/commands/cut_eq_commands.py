# Role: service
from __future__ import annotations

import re
from typing import Any, Dict, Optional

from backend.models.project import ProjectModel, StemLayer
from backend.services.command_parser_policy import select_eq_parameter_id


def handle_cut_eq_command(
    parser: Any, cmd: str, low: str, project: ProjectModel
) -> Optional[Dict[str, Any]]:
    if low.startswith("cortar") or low.startswith("deletar") or low == "apagar":
        prev_start = project.selection_start_ms
        prev_end = project.selection_end_ms
        selection_mutated = False
        match_dur = re.search(r"(-?\d+(?:\.\d+)?)\s*(s|seg|ms)", low)
        if match_dur:
            val = abs(float(match_dur.group(1)))
            unit = match_dur.group(2)
            dur_ms = val if unit == "ms" else val * 1000.0
            _, line, _ = parser._resolve_context(project)
            if line:
                project.selection_start_ms = max(line.start_ms, int(line.end_ms - dur_ms))
                project.selection_end_ms = line.end_ms
                selection_mutated = True
        try:
            res = parser.audio_engine.delete_word_or_selection_with_ripple(project)
        except Exception:
            if selection_mutated:
                project.selection_start_ms = prev_start
                project.selection_end_ms = prev_end
            raise
        if not res.get("ok") and selection_mutated:
            project.selection_start_ms = prev_start
            project.selection_end_ms = prev_end
        return {"ok": res["ok"], "action": "RIPPLE_CUT", "spoken": res["spoken"]}

    if low.startswith("eq ") or low.startswith("equalizador ") or "eq voz" in low or "equalizador voz" in low:
        target_layer = StemLayer.VOICES
        if "sfx" in low or "efeito" in low:
            target_layer = StemLayer.SFX
        elif "musica" in low or "trilha" in low:
            target_layer = StemLayer.MUSIC
        elif "ambiente" in low or "bg" in low:
            target_layer = StemLayer.AMBIENCE

        is_cut = any(k in low for k in ("cortar", "cut", "reduzir", "atenuar"))
        match_freq = re.search(r"(\d+(?:\.\d+)?)\s*(hz|khz)", low)
        freq_val = float(match_freq.group(1)) if match_freq else 250.0
        unit = match_freq.group(2) if match_freq else "hz"
        freq_hz = freq_val * 1000.0 if unit == "khz" else freq_val

        match_db = re.search(r"(-?\d+(?:\.\d+)?)\s*db", low)
        if match_db:
            raw_db = float(match_db.group(1))
            gain_db = -abs(raw_db) if is_cut else raw_db
        else:
            gain_db = -4.0 if is_cut else 4.0

        stem = project.stems.get(target_layer)
        if stem is None:
            return {"ok": False, "spoken": f"Camada {target_layer.value} indisponível."}

        plugin = next((p for p in stem.fx_chain if p.plugin_id == "native.vocal_clarity_eq"), None)
        if not plugin:
            plugin = parser.audio_engine.vst_host.create_plugin_instance("native.vocal_clarity_eq")
            stem.fx_chain.append(plugin)

        param_id = select_eq_parameter_id(freq_hz)
        target_param = next((p for p in plugin.parameters if p.id == param_id), None)

        if target_param:
            if target_param.id == "low_cut_hz":
                target_param.value = max(target_param.min_value, min(target_param.max_value, freq_hz))
            else:
                target_param.value = max(target_param.min_value, min(target_param.max_value, gain_db))

        parser.audio_engine.invalidate_mix_cache()
        layer_name = "Vozes" if target_layer == StemLayer.VOICES else target_layer.value
        if target_param and target_param.id == "low_cut_hz":
            spoken = (
                f"EQ na camada {layer_name}: corte de graves (High-Pass) em {int(round(target_param.value))} Hz "
                f"aplicado no Equalizador Vocal com Auto-Gain Match."
            )
        else:
            op_label = "corte" if gain_db < 0 else "reforço"
            spoken = (
                f"EQ na camada {layer_name}: {op_label} de {abs(gain_db):.0f} dB em {int(freq_hz)} Hz "
                f"aplicado no Equalizador Vocal com Auto-Gain Match."
            )
        return {
            "ok": True,
            "action": "EQ_UPDATED",
            "layer": target_layer.value,
            "plugin_id": plugin.plugin_id,
            "freq_hz": freq_hz,
            "gain_db": gain_db,
            "spoken": spoken,
            "project": project.model_dump(),
        }

    return None
