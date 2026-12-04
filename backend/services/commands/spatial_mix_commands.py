# Role: service
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from backend.engine.spatial_stack_policy import stack_spatial_preset_on_chain
from backend.models.project import ProjectModel, SpatialPreset, StemLayer, VoiceCastMember


def _resolve_spatial_presets(low: str) -> List[SpatialPreset]:
    presets: List[SpatialPreset] = []
    if "esquerda" in low and "direita" in low:
        pos_esq, pos_dir = low.find("esquerda"), low.find("direita")
        presets.append(SpatialPreset.MOVE_LEFT_TO_RIGHT if pos_esq < pos_dir else SpatialPreset.MOVE_RIGHT_TO_LEFT)
    elif "esquerda" in low and "longe" in low:
        presets.append(SpatialPreset.LEFT_FAR)
    elif "direita" in low and "longe" in low:
        presets.append(SpatialPreset.RIGHT_FAR)
    elif "esquerda" in low:
        presets.append(SpatialPreset.LEFT_CLOSE)
    elif "direita" in low:
        presets.append(SpatialPreset.RIGHT_CLOSE)

    if "fora" in low or "abafado" in low or "porta" in low:
        presets.append(SpatialPreset.OUTSIDE_ROOM)
    if "caverna" in low:
        presets.append(SpatialPreset.CAVE_ECHO)
    if "telefone" in low or "radio" in low:
        presets.append(SpatialPreset.PHONE_RADIO)
    if "aproximar" in low or "longe para perto" in low:
        presets.append(SpatialPreset.MOVE_FAR_TO_CLOSE)
    elif "afastar" in low or "perto para longe" in low:
        presets.append(SpatialPreset.MOVE_CLOSE_TO_FAR)
    if not presets or "centro" in low or "limpar" in low or "seco" in low:
        presets = [SpatialPreset.CENTER_CLOSE]
    return presets


def handle_spatial_mix_command(
    parser: Any, cmd: str, low: str, project: ProjectModel
) -> Optional[Dict[str, Any]]:
    if any(low == p or low.startswith(p + " ") for p in ("espalhar", "palco", "separar vozes", "pan coro")):
        _, line, _ = parser._resolve_context(project)
        if not line:
            return {"ok": False, "spoken": "Nenhuma fala selecionada para espalhar no panorama."}
        spread_mode = "CYCLE"
        if any(k in low for k in ("centro", "centralizar", "0")):
            spread_mode = "CENTER"
        elif any(k in low for k in ("invert", "direita primeiro")):
            spread_mode = "INV_45"
        elif any(k in low for k in ("amplo", "largo", "75")):
            spread_mode = "STAGE_75"
        elif any(k in low for k in ("confort", "45")):
            spread_mode = "STAGE_45"
        import backend.main as bm

        if bm.state.project is project:
            res = bm.set_voice_track_pan(
                bm.LineTrackPanRequest(line_id=line.id, spread_mode=spread_mode, auto_preview=True, update_cast=False)
            )
            return {"ok": bool(res.get("ok")), "action": "CHORUS_SPREAD_APPLIED", **res}
        from backend.routes.track_pan_service import apply_pan_to_line_track, resolve_spread_width

        width, mode_lbl = resolve_spread_width(line, spread_mode)
        enabled_trks = [t for t in line.voice_tracks if t.enabled] or list(line.voice_tracks)
        n_trks = len(enabled_trks)
        for idx_t, trk_item in enumerate(enabled_trks):
            t_pan = 0.0 if (abs(width) <= 1e-4 or n_trks < 2) else round(width * ((2.0 * idx_t / float(n_trks - 1)) - 1.0), 2)
            apply_pan_to_line_track(line, trk_item, t_pan, mark_explicit=True)
        if getattr(parser, "audio_engine", None) is not None:
            parser.audio_engine.invalidate_mix_cache()
        pos_parts = [
            f"{(t.speaker or t.label)} ({'Centro' if t.pan == 0 else (f'{abs(int(round(t.pan * 100)))}% Esq' if t.pan < 0 else f'{int(round(t.pan * 100))}% Dir')})"
            for t in enabled_trks
        ]
        spoken = f"{mode_lbl} aplicado: {', '.join(pos_parts)}."
        return {
            "ok": True,
            "action": "CHORUS_SPREAD_APPLIED",
            "spread_mode": spread_mode,
            "width": width,
            "spoken": spoken,
            "project": project.model_dump(),
        }

    if any(low.startswith(p) for p in ("mover", "posicionar", "espacializar", "empilhar")):
        match_dur = re.search(r"(\d+(?:\.\d+)?)\s*(?:s|seg)", low)
        dur_sec = float(match_dur.group(1)) if match_dur else None
        presets = _resolve_spatial_presets(low)
        preset = presets[-1]
        _, line, _ = parser._resolve_context(project)
        if not line:
            return {"ok": False, "spoken": "Nenhuma fala encontrada para aplicar pintura acústica."}

        label_map = parser.audio_engine.painter.PRESET_DESCRIPTIONS
        should_clear = preset == SpatialPreset.CENTER_CLOSE
        target_spk = (line.last_generated_speaker or (line.speakers[0] if line.speakers else line.speaker)).strip().upper()
        target_track = next(
            (t for t in line.voice_tracks if (t.speaker and t.speaker.strip().upper() == target_spk) or t.id == line.active_track_id),
            line.voice_tracks[0] if line.voice_tracks else None,
        )
        prior_l = line.spatial_preset
        prior_t = target_track.spatial_preset if target_track else line.spatial_preset
        stacked: List[str] = []
        for idx_p, sp_item in enumerate(presets):
            stacked = stack_spatial_preset_on_chain(
                line.fx_chain, sp_item, prior_preset=(prior_l if idx_p == 0 else None), label_map=label_map, stack=True, clear=should_clear,
            )
            if target_track and not should_clear:
                stack_spatial_preset_on_chain(
                    target_track.fx_chain, sp_item, prior_preset=(prior_t if idx_p == 0 else None), label_map=label_map, stack=True, clear=False,
                )
        if should_clear:
            for trk in line.voice_tracks:
                stack_spatial_preset_on_chain(trk.fx_chain, SpatialPreset.CENTER_CLOSE, prior_preset=trk.spatial_preset, label_map=label_map, stack=False, clear=True)
                trk.fx_explicitly_set, trk.spatial_preset, trk.spatial_explicitly_set = True, SpatialPreset.CENTER_CLOSE.value, True
        line.fx_explicitly_set, line.spatial_preset, line.spatial_explicitly_set = True, preset, True
        if target_track and not should_clear:
            target_track.fx_explicitly_set = True
            target_track.spatial_preset = preset.value if hasattr(preset, "value") else str(preset)
            target_track.spatial_explicitly_set = True

        cast_targets = list(dict.fromkeys([s.strip().upper() for s in (line.speakers or []) if s and s.strip()])) if should_clear else [target_spk]
        if target_spk not in cast_targets:
            cast_targets.append(target_spk)
        for spk_item in cast_targets:
            cast = project.voice_cast.get(spk_item) or next((v for k, v in project.voice_cast.items() if k.upper() == spk_item), None)
            if not cast and spk_item == target_spk:
                cast = VoiceCastMember(speaker=target_spk, voice_id="eleven-voice-1", voice_name="Adam")
                project.voice_cast[target_spk] = cast
            if cast:
                prior_c = cast.spatial_preset
                for idx_p, sp_item in enumerate(presets):
                    stack_spatial_preset_on_chain(cast.fx_chain, sp_item, prior_preset=(prior_c if idx_p == 0 else None), label_map=label_map, stack=True, clear=should_clear)
                cast.spatial_preset = preset

        if len(stacked) > 1:
            descs = " + ".join(label_map.get(SpatialPreset(s), s) if s in [sp.value for sp in SpatialPreset] else s for s in stacked)
            spoken = f"Pintura Acústica empilhada na fala de {target_spk}: {descs}."
        else:
            desc = label_map[preset]
            spoken_dur = f" ({dur_sec:.0f}s)" if dur_sec is not None else ""
            spoken = f"Pintura Acústica do personagem {target_spk}: {desc}{spoken_dur}."
        parser.audio_engine.invalidate_mix_cache()
        if parser.app_state is not None:
            parser.app_state.auto_save()
        return {
            "ok": True,
            "action": "SPATIAL_PRESET_APPLIED",
            "preset": preset.value,
            "stacked_presets": stacked,
            "duration_s": dur_sec,
            "spoken": spoken,
        }

    # Deve ficar após ambiente/música que consomem 'ducking' como modificador
    if "ducking" in low:
        match = re.search(r"(-?\d+(?:\.\d+)?)\s*db", low)
        val = float(match.group(1)) if match else -12.0
        if val > 0:
            val = -val
        music_bus = project.stems.get(StemLayer.MUSIC)
        if music_bus is None:
            return {"ok": False, "action": "DUCKING_UPDATED", "spoken": "Camada de Música não configurada neste projeto."}
        music_bus.ducking.reduction_db = val
        music_bus.ducking.enabled = True
        parser.audio_engine.invalidate_mix_cache()
        return {
            "ok": True,
            "action": "DUCKING_UPDATED",
            "spoken": f"Auto-Ducking espectral da Música ajustado para {val} dB durante as falas.",
        }

    if "normalizar" in low or "lufs" in low:
        match = re.search(r"(-?\d+(?:\.\d+)?)", low)
        target = float(match.group(1)) if match else -16.0
        if target > 0:
            target = -target
        project.target_lufs = target
        parser.audio_engine.invalidate_mix_cache()
        return {
            "ok": True,
            "action": "NORMALIZE_LUFS",
            "spoken": f"Alvo de sonoridade do projeto normalizado para {target} LUFS com proteção True Peak.",
        }

    if low.startswith("exportar") or low.startswith("renderizar"):
        ext = "mp3" if "mp3" in low else "wav"
        filename = f"historia_masterizada.{ext}"
        try:
            _, _, report = parser.audio_engine.render_full_mix(project, export_filename=filename)
        except Exception:
            ext = "wav"
            filename = "historia_masterizada.wav"
            _, _, report = parser.audio_engine.render_full_mix(project, export_filename=filename)
        return {
            "ok": True,
            "action": "EXPORTED",
            "format": ext,
            "report": report,
            "spoken": f"História exportada com sucesso em {report.get('exported_path')}. {report.get('status_spoken', '')}".strip(),
        }

    return None
