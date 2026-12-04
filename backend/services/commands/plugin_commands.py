# Role: service
from __future__ import annotations

from typing import Any, Dict, Optional

from backend.models.project import PluginInstance, ProjectModel, StemLayer, VoiceCastMember
from backend.services.command_parser_policy import (
    _LAYER_ALIASES,
    _extract_stem_and_query,
    _normalize_text,
    extract_after_prefix,
)


def match_plugin_in_catalog(vst_host: Any, query: str) -> Optional[Dict[str, Any]]:
    if not query:
        return None
    query_clean = query.strip().strip('"\'“”‘’')
    if not query_clean:
        return None
    catalog = vst_host.scan_available_plugins()
    norm_q = _normalize_text(query_clean).lower()

    for item in catalog:
        pid = item["plugin_id"].lower()
        stem_id = pid.split(".", 1)[-1] if "." in pid else pid
        if norm_q in (pid, stem_id):
            return item

    for item in catalog:
        pname = _normalize_text(item["name"]).lower()
        if norm_q == pname or pname.startswith(norm_q + " ") or pname.startswith(norm_q + "("):
            return item

    for item in catalog:
        pid = item["plugin_id"].lower()
        stem_id = pid.split(".", 1)[-1] if "." in pid else pid
        if norm_q in stem_id:
            return item

    for item in catalog:
        pname = _normalize_text(item["name"]).lower()
        pdesc = _normalize_text(item.get("description", "")).lower()
        if norm_q in pname or norm_q in pdesc:
            return item

    return None


_match_plugin_in_catalog = match_plugin_in_catalog


def _apply_voice_plugin_target(parser: Any, project: ProjectModel, inst: PluginInstance) -> Optional[str]:
    _, line, _ = parser._resolve_context(project)
    if not line:
        return None
    target_spk = line.last_generated_speaker or (line.speakers[0] if line.speakers else line.speaker)
    target_spk = target_spk.strip().upper()
    line.fx_explicitly_set = True
    line.fx_chain.append(PluginInstance.model_validate(inst.model_dump()))
    target_track = next(
        (t for t in line.voice_tracks if (t.speaker and t.speaker.strip().upper() == target_spk) or t.id == line.active_track_id),
        line.voice_tracks[0] if line.voice_tracks else None,
    )
    if target_track:
        target_track.fx_explicitly_set = True
        target_track.fx_chain.append(PluginInstance.model_validate(inst.model_dump()))
    cast = project.voice_cast.get(target_spk)
    if not cast:
        found_k = next((k for k in project.voice_cast if k.upper() == target_spk), None)
        if found_k:
            cast = project.voice_cast[found_k]
        else:
            cast = VoiceCastMember(speaker=target_spk, voice_id="eleven-voice-1", voice_name="Adam")
            project.voice_cast[target_spk] = cast
    if cast:
        cast.fx_chain.append(PluginInstance.model_validate(inst.model_dump()))
    return target_spk


def _sync_voice_plugin_mutation(
    parser: Any, project: ProjectModel, ref_inst: PluginInstance, *, bypassed: Optional[bool] = None, remove: bool = False
) -> None:
    _, line, _ = parser._resolve_context(project)
    if not line:
        return
    target_spk = (line.last_generated_speaker or (line.speakers[0] if line.speakers else line.speaker)).strip().upper()
    target_track = next(
        (t for t in line.voice_tracks if (t.speaker and t.speaker.strip().upper() == target_spk) or t.id == line.active_track_id),
        line.voice_tracks[0] if line.voice_tracks else None,
    )
    cast = project.voice_cast.get(target_spk) or next(
        (v for k, v in project.voice_cast.items() if k.upper() == target_spk), None
    )
    chains = [line.fx_chain] + ([target_track.fx_chain] if target_track else []) + ([cast.fx_chain] if cast else [])
    for chain in chains:
        idx = next((i for i, p in enumerate(chain) if p.instance_id == ref_inst.instance_id), -1)
        if idx == -1:
            idx = next((i for i, p in enumerate(chain) if p.plugin_id == ref_inst.plugin_id), -1)
        if idx == -1:
            continue
        if remove:
            chain.pop(idx)
        elif bypassed is not None:
            chain[idx].bypassed = bypassed


def handle_plugin_command(
    parser: Any, cmd: str, low: str, project: ProjectModel
) -> Optional[Dict[str, Any]]:
    is_explicit_plugin = (
        low.startswith("plugin ")
        or low == "plugin"
        or low.startswith("vst ")
        or low == "vst"
        or low.startswith("adicionar plugin ")
        or low.startswith("inserir plugin ")
    )
    is_efeito = low.startswith("efeito ")

    # /efeito só entra aqui se casar com plugin do catálogo; caso contrário segue para SFX
    plugin_match_from_efeito = None
    rest_efeito = ""
    if is_efeito:
        rest_efeito = extract_after_prefix(cmd, ("efeito",)) or ""
        target_layer_ef, query_ef = _extract_stem_and_query(rest_efeito)
        first_tok = _normalize_text(rest_efeito.split()[0]) if rest_efeito.split() else ""
        if first_tok in _LAYER_ALIASES and query_ef:
            p_cand = match_plugin_in_catalog(parser.audio_engine.vst_host, query_ef)
            if p_cand is not None:
                plugin_match_from_efeito = (p_cand, target_layer_ef)
        else:
            p_direct = match_plugin_in_catalog(parser.audio_engine.vst_host, rest_efeito)
            if p_direct is not None:
                plugin_match_from_efeito = (p_direct, StemLayer.VOICES)

    if is_explicit_plugin or (is_efeito and plugin_match_from_efeito is not None):
        if is_efeito and plugin_match_from_efeito is not None:
            matched_plugin, target_layer = plugin_match_from_efeito
            plugin_query = rest_efeito
        else:
            sub = extract_after_prefix(cmd, ("adicionar plugin", "inserir plugin", "plugin", "vst")) or ""
            target_layer, plugin_query = _extract_stem_and_query(sub)
            if not plugin_query:
                return {
                    "ok": False,
                    "spoken": "Especifique o plugin e opcionalmente a camada. Exemplo: /plugin vozes gband ou /plugin reaeq",
                }
            matched_plugin = match_plugin_in_catalog(parser.audio_engine.vst_host, plugin_query)

        if not matched_plugin:
            return {
                "ok": False,
                "spoken": f"Nenhum plugin encontrado para '{plugin_query if not is_efeito else rest_efeito}'. Use '/plugins' para listar opções disponíveis.",
            }

        stem = project.stems.get(target_layer)
        if not stem:
            return {"ok": False, "spoken": f"Camada {target_layer.value} não encontrada."}

        inst = parser.audio_engine.vst_host.create_plugin_instance(matched_plugin["plugin_id"])
        stem.fx_chain.append(inst)
        target_spk = _apply_voice_plugin_target(parser, project, inst) if target_layer == StemLayer.VOICES else None
        parser.audio_engine.invalidate_mix_cache()
        if parser.app_state is not None:
            parser.app_state.auto_save()
        if target_spk:
            spoken = f"Plugin '{inst.name}' adicionado aos efeitos do personagem {target_spk} com Auto-Gain Match ativo."
        else:
            spoken = f"Plugin '{inst.name}' adicionado à camada {stem.name} com Auto-Gain Match ativo."
        return {
            "ok": True,
            "action": "PLUGIN_ADDED",
            "layer": target_layer.value,
            "plugin": inst.model_dump(),
            "spoken": spoken,
            "project": project.model_dump(),
        }

    if low in ("plugins", "listar plugins", "ver plugins") or low.startswith("plugins ") or low.startswith("listar plugins "):
        rest_list = extract_after_prefix(cmd, ("listar plugins", "ver plugins", "plugins")) or ""
        if rest_list:
            target_layer, _ = _extract_stem_and_query(rest_list)
            stem = project.stems.get(target_layer)
            count = len(stem.fx_chain) if stem else 0
            names = ", ".join(p.name for p in stem.fx_chain) if stem and stem.fx_chain else "nenhum plugin"
            spoken = f"Camada {stem.name if stem else target_layer.value} possui {count} plugins: {names}."
        else:
            lines = []
            for lyr in (StemLayer.VOICES, StemLayer.SFX, StemLayer.AMBIENCE, StemLayer.MUSIC):
                st = project.stems.get(lyr)
                if st and st.fx_chain:
                    lines.append(f"{st.name}: {', '.join(p.name for p in st.fx_chain)}")
            spoken = f"Plugins ativos nas camadas: {'; '.join(lines)}." if lines else "Nenhum plugin inserido nas camadas de áudio."
        return {"ok": True, "action": "PLUGINS_LISTED", "spoken": spoken, "project": project.model_dump()}

    if low.startswith("bypass ") or low == "bypass" or low.startswith("plugin bypass"):
        sub_text = extract_after_prefix(cmd, ("plugin bypass", "bypass")) or ""
        target_layer, p_target = _extract_stem_and_query(sub_text)
        stem = project.stems.get(target_layer)
        if not stem or not stem.fx_chain:
            return {"ok": False, "spoken": f"Nenhum plugin na camada {stem.name if stem else target_layer.value} para alternar bypass."}
        target_inst = None
        if p_target:
            norm_pt = _normalize_text(p_target)
            target_inst = next((i for i in stem.fx_chain if norm_pt in _normalize_text(i.name) or norm_pt in i.plugin_id.lower()), None)
        target_inst = target_inst or stem.fx_chain[0]
        target_inst.bypassed = not target_inst.bypassed
        if target_layer == StemLayer.VOICES:
            _sync_voice_plugin_mutation(parser, project, target_inst, bypassed=target_inst.bypassed)
        parser.audio_engine.invalidate_mix_cache()
        if parser.app_state is not None:
            parser.app_state.auto_save()
        st_str = "BYPASS (desligado)" if target_inst.bypassed else "ATIVO (ligado)"
        spoken = f"Plugin '{target_inst.name}' em {stem.name}: {st_str} (Auto-Gain Match compensando {target_inst.compensation_gain_db} dB)."
        return {"ok": True, "action": "PLUGIN_BYPASSED", "layer": target_layer.value, "instance_id": target_inst.instance_id, "bypassed": target_inst.bypassed, "spoken": spoken, "project": project.model_dump()}

    if low.startswith("remover plugin ") or low.startswith("deletar plugin "):
        rest_rem = extract_after_prefix(cmd, ("remover plugin", "deletar plugin")) or ""
        target_layer, p_target = _extract_stem_and_query(rest_rem)
        stem = project.stems.get(target_layer)
        if not stem or not stem.fx_chain:
            return {"ok": False, "spoken": f"Nenhum plugin na camada {stem.name if stem else target_layer.value} para remover."}
        target_idx = -1
        if p_target:
            norm_pt = _normalize_text(p_target)
            target_idx = next((idx for idx, inst in enumerate(stem.fx_chain) if norm_pt in _normalize_text(inst.name) or norm_pt in inst.plugin_id.lower()), -1)
        if target_idx == -1:
            target_idx = len(stem.fx_chain) - 1
        removed = stem.fx_chain.pop(target_idx)
        if target_layer == StemLayer.VOICES:
            _sync_voice_plugin_mutation(parser, project, removed, remove=True)
        parser.audio_engine.invalidate_mix_cache()
        if parser.app_state is not None:
            parser.app_state.auto_save()
        spoken = f"Plugin '{removed.name}' removido da camada {stem.name}."
        return {"ok": True, "action": "PLUGIN_REMOVED", "layer": target_layer.value, "instance_id": removed.instance_id, "spoken": spoken, "project": project.model_dump()}

    return None
