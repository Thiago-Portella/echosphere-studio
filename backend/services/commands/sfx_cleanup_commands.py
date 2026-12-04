# Role: service
from __future__ import annotations

import re
from typing import Any, Dict, Optional

from backend.models.project import ProjectModel
from backend.services.command_parser_policy import _parse_offset_and_entry_mode, extract_after_prefix


def handle_sfx_cleanup_command(
    parser: Any, cmd: str, low: str, project: ProjectModel
) -> Optional[Dict[str, Any]]:
    if low.startswith("sfx ") or low.startswith("efeito "):
        raw_query = extract_after_prefix(cmd, ("sfx", "efeito")) or ""
        pan_m = re.search(
            r"\bpan\s+([+-]?\d+(?:[.,]\d+)?)\s*(?:a|ate|até|->)\s*([+-]?\d+(?:[.,]\d+)?)",
            raw_query,
            re.I,
        )
        pan_pair = (
            max(-1.0, min(1.0, float(pan_m.group(1).replace(",", ".")))),
            max(-1.0, min(1.0, float(pan_m.group(2).replace(",", ".")))),
        ) if pan_m else None
        if pan_m:
            raw_query = (raw_query[:pan_m.start()] + " " + raw_query[pan_m.end():]).strip()
        offset_ms, entry_mode, query = _parse_offset_and_entry_mode(raw_query)
        query = query or raw_query
        try:
            best = parser.sfx_librarian.resolve_sfx_reference(query)
        except (FileNotFoundError, ValueError) as exc:
            return {"ok": False, "spoken": str(exc)}
        if not best:
            return {"ok": False, "spoken": f"Nenhum efeito sonoro encontrado para '{query}'."}
        evt = parser.audio_engine.anchor_sfx_to_word(
            project, best, project.selected_word_id, offset_ms=offset_ms, entry_mode=entry_mode
        )
        if pan_pair is not None:
            evt.pan, evt.pan_end = round(pan_pair[0], 2), round(pan_pair[1], 2)
            parser.audio_engine.invalidate_mix_cache()
        _, _, word = parser.audio_engine.find_word_by_id(project, evt.anchor_word_id or project.selected_word_id)
        w_txt = word.text if word else "ponto atual"
        if offset_ms < 0:
            sec = abs(offset_ms) / 1000.0
            mode_lbl = f"abrindo {sec:.1f}s de espaço com Ripple" if evt.pushed_ripple_ms > 0 else "sobrepondo na fala anterior"
            spoken = f"Efeito '{best['name']}' ancorado {sec:.1f}s antes da palavra '{w_txt}' ({mode_lbl})."
        elif offset_ms > 0:
            spoken = f"Efeito '{best['name']}' ancorado {offset_ms / 1000.0:.1f}s após a palavra '{w_txt}'."
        else:
            spoken = f"Efeito '{best['name']}' ancorado na palavra '{w_txt}' com impacto sincronizado em {best['sync_point_ms']} milissegundos."
        return {
            "ok": True,
            "action": "SFX_ANCHORED",
            "event": evt.model_dump(),
            "offset_ms": offset_ms,
            "entry_mode": entry_mode,
            "spoken": spoken,
        }

    if "atenuar respira" in low or "limpar respira" in low or "remover respira" in low:
        match = re.search(r"(-?\d+(?:\.\d+)?)\s*db", low)
        att = float(match.group(1)) if match else -12.0
        if att > 0:
            att = -att
        res = parser.audio_engine.batch_cleanup(project, action="attenuate_breaths", attenuation_db=att)
        return {"ok": res["ok"], "action": "BATCH_CLEANUP", "spoken": res["spoken"], "project": project.model_dump()}

    # Deve permanecer antes do bloco genérico 'cortar'
    if "cortar silenc" in low or "encurtar pausa" in low or "cortar pausa" in low:
        match = re.search(r"(\d+(?:\.\d+)?)\s*(?:s|seg|ms)", low)
        dur_ms = (float(match.group(1)) if "ms" in match.group(0) else float(match.group(1)) * 1000.0) if match else 400.0
        res = parser.audio_engine.batch_cleanup(project, action="shorten_pauses", max_pause_ms=dur_ms)
        return {"ok": res["ok"], "action": "BATCH_CLEANUP", "spoken": res["spoken"], "project": project.model_dump()}

    return None
