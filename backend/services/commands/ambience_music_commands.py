# Role: service
from __future__ import annotations

import re
from typing import Any, Dict, Optional

from backend.models.project import ProjectModel, StemLayer
from backend.services.command_parser_policy import (
    _parse_offset_and_entry_mode,
    extract_after_prefix,
    strip_background_modifiers,
)


def handle_ambience_music_command(
    parser: Any, cmd: str, low: str, project: ProjectModel
) -> Optional[Dict[str, Any]]:
    if low in ("ambiente", "bg", "clima") or low.startswith(("ambiente ", "bg ", "clima ")):
        match_db = re.search(r"(?:^|\s)(-?\d+(?:\.\d+)?)\s*db(?=$|\s)", low)
        gain_db = float(match_db.group(1)) if match_db else -20.0
        if gain_db > 0:
            gain_db = -gain_db

        tail_amb = extract_after_prefix(cmd, ("ambiente", "bg", "clima")) or ""
        clean_q = strip_background_modifiers(tail_amb, strip_scene=True)
        offset_ms, entry_mode, clean_q = _parse_offset_and_entry_mode(clean_q)
        clean_q = clean_q.strip() or "chuva"

        try:
            best = parser.sfx_librarian.resolve_sfx_reference(clean_q)
        except (FileNotFoundError, ValueError) as exc:
            return {"ok": False, "spoken": str(exc)}
        if not best:
            results = parser.sfx_librarian.search("ambiente", limit=1)
            best = results[0] if results else None

        scene, line, word = parser._resolve_context(project)
        if not scene:
            return {"ok": False, "spoken": "Nenhuma cena ativa para aplicar ambiência."}
        if not best:
            return {"ok": False, "spoken": f"Nenhuma ambiência encontrada para '{clean_q}'."}

        target_wid = word.id if word else (line.words[0].id if line and line.words else project.selected_word_id)
        evt = parser.audio_engine.anchor_sfx_to_word(
            project,
            best,
            target_wid,
            layer=StemLayer.AMBIENCE,
            gain_db=gain_db,
            offset_ms=offset_ms,
            entry_mode=entry_mode,
            loop_scene=True,
        )
        if StemLayer.AMBIENCE in project.stems:
            project.stems[StemLayer.AMBIENCE].gain_db = gain_db
            project.stems[StemLayer.AMBIENCE].ducking.enabled = True
        parser.audio_engine.invalidate_mix_cache()

        if offset_ms != 0:
            _, _, anchored_w = parser.audio_engine.find_word_by_id(project, evt.anchor_word_id)
            w_txt = anchored_w.text if anchored_w else "início da fala"
            sec = abs(offset_ms) / 1000.0
            if offset_ms < 0:
                mode_lbl = (
                    f"abrindo {sec:.1f}s de espaço com Ripple"
                    if evt.pushed_ripple_ms > 0
                    else "sobrepondo na fala anterior"
                )
                spoken = (
                    f"Ambiência '{best['name']}' ({gain_db:.1f} dB) ancorada {sec:.1f}s antes de '{w_txt}' "
                    f"({mode_lbl}) em loop na {scene.title}."
                )
            else:
                spoken = f"Ambiência '{best['name']}' ({gain_db:.1f} dB) ancorada {sec:.1f}s após '{w_txt}' em loop na {scene.title}."
        else:
            mode_suffix = "em modo sobrepor" if entry_mode == "OVERLAP" else "com crossfade automático"
            spoken = f"Ambiência contínua '{best['name']}' ({gain_db:.1f} dB) configurada na {scene.title} {mode_suffix}."
        return {
            "ok": True,
            "action": "AMBIENCE_SET",
            "event": evt.model_dump(),
            "gain_db": gain_db,
            "offset_ms": offset_ms,
            "entry_mode": entry_mode,
            "spoken": spoken,
            "project": project.model_dump(),
        }

    if low in ("musica", "trilha") or low.startswith(("musica ", "trilha ")):
        match_db = re.search(r"(?:^|\s)(-?\d+(?:\.\d+)?)\s*db(?=$|\s)", low)
        val = float(match_db.group(1)) if match_db else -14.0
        if val > 0:
            val = -val

        tail_mus = extract_after_prefix(cmd, ("musica", "trilha")) or ""
        clean_q = strip_background_modifiers(tail_mus, strip_ducking=True)
        offset_ms, entry_mode, clean_q = _parse_offset_and_entry_mode(clean_q)
        clean_q = clean_q.strip() or "suspense"

        try:
            best_music = parser.sfx_librarian.resolve_sfx_reference(clean_q)
        except (FileNotFoundError, ValueError) as exc:
            return {"ok": False, "spoken": str(exc)}
        if not best_music:
            results = parser.sfx_librarian.search("musica", limit=1)
            best_music = results[0] if results else None

        scene, line, word = parser._resolve_context(project)
        scene_title = scene.title if scene else "cena atual"
        target_wid = word.id if word else (line.words[0].id if line and line.words else project.selected_word_id)

        evt = None
        if best_music and scene:
            evt = parser.audio_engine.anchor_sfx_to_word(
                project,
                best_music,
                target_wid,
                layer=StemLayer.MUSIC,
                gain_db=-8.0,
                offset_ms=offset_ms,
                entry_mode=entry_mode,
                loop_scene=True,
            )

        if StemLayer.MUSIC in project.stems:
            project.stems[StemLayer.MUSIC].ducking.reduction_db = val
            project.stems[StemLayer.MUSIC].ducking.enabled = True
        parser.audio_engine.invalidate_mix_cache()

        music_name = best_music["name"] if best_music else "Música"
        if offset_ms != 0 and evt is not None:
            _, _, anchored_w = parser.audio_engine.find_word_by_id(project, evt.anchor_word_id)
            w_txt = anchored_w.text if anchored_w else "início da fala"
            sec = abs(offset_ms) / 1000.0
            if offset_ms < 0:
                mode_lbl = (
                    f"abrindo {sec:.1f}s de espaço com Ripple"
                    if evt.pushed_ripple_ms > 0
                    else "sobrepondo na fala anterior"
                )
                spoken = (
                    f"Música '{music_name}' ancorada {sec:.1f}s antes de '{w_txt}' "
                    f"({mode_lbl}) com Auto-Ducking espectral em {val:.1f} dB."
                )
            else:
                spoken = (
                    f"Música '{music_name}' ancorada {sec:.1f}s após '{w_txt}' "
                    f"com Auto-Ducking espectral em {val:.1f} dB."
                )
        else:
            spoken = f"Música '{music_name}' configurada na {scene_title} com Auto-Ducking espectral em {val:.1f} dB."
        return {
            "ok": True,
            "action": "MUSIC_SET",
            "event": evt.model_dump() if evt is not None else None,
            "ducking_db": val,
            "offset_ms": offset_ms,
            "entry_mode": entry_mode,
            "spoken": spoken,
            "project": project.model_dump(),
        }

    return None
