# Role: service
from __future__ import annotations

from typing import Any, Dict, Optional

from backend.models.project import ProjectModel
from backend.services.command_parser_policy import (
    _extract_stem_and_query,
    extract_after_prefix,
    parse_timing_command,
)


def handle_chorus_align_command(
    parser: Any, cmd: str, low: str, project: ProjectModel
) -> Optional[Dict[str, Any]]:
    if low == "alinhar" or low.startswith("alinhar ") or low.startswith("sincronizar vozes") or low == "sincronizar coro":
        _, line, _ = parser._resolve_context(project)
        if not line:
            return {"ok": False, "spoken": "Nenhuma fala selecionada para alinhar o coro."}
        tech: Optional[str] = None
        if any(k in low for k in ("subbloco", "sub-bloco", "sub blocos", "curto", "tecnica 3", "3")):
            tech = "SUBBLOCKS"
        elif any(k in low for k in ("frase", "pontuacao", "oracao", "tecnica 1", "1")):
            tech = "PHRASES"
        elif any(k in low for k in ("original", "desfazer", "reverter", "sem alinhamento")):
            tech = "ORIGINAL"
        res = parser.audio_engine.align_multi_track_chorus(
            project,
            line_id=line.id,
            technique=tech,
            direction=1,
            auto_play=True,
        )
        return {
            "ok": bool(res.get("ok")),
            "action": "CHORUS_ALIGNED" if res.get("ok") else "CHORUS_ALIGN_FAILED",
            **res,
        }

    return None


def handle_timing_and_stem_command(
    parser: Any, cmd: str, low: str, project: ProjectModel
) -> Optional[Dict[str, Any]]:
    if any(
        low == p or low.startswith(p + " ")
        for p in ("pausa", "gap", "timing", "interromper", "sobrepor fala", "sobreposicao fala", "sobreposicao de fala")
    ):
        _, line, _ = parser._resolve_context(project)
        if not line:
            return {"ok": False, "spoken": "Nenhuma fala selecionada para ajustar a pausa."}

        delta_ms, abs_gap_ms = parse_timing_command(low)
        res = parser.audio_engine.adjust_line_dramatic_pause(
            project, line_id=line.id, delta_ms=delta_ms, abs_gap_ms=abs_gap_ms, auto_preview=True
        )
        return {"ok": bool(res.get("ok")), "action": "TIMING_ADJUSTED", **res}

    if any(low.startswith(p + " ") for p in ("solo", "mute", "mudo", "silenciar", "desmutar")):
        is_solo_cmd = low.startswith("solo ")
        is_unmute = low.startswith("desmutar ")
        rest_layer = extract_after_prefix(cmd, ("solo", "mute", "mudo", "silenciar", "desmutar")) or ""
        target_layer, _ = _extract_stem_and_query(rest_layer)
        bus = project.stems.get(target_layer)
        if not bus:
            return {"ok": False, "spoken": f"Camada {target_layer.value} não encontrada."}
        if is_solo_cmd:
            if "off" in low or "desligar" in low or "desativar" in low:
                bus.solo = False
            elif "on" in low or "ligar" in low or "ativar" in low:
                bus.solo = True
            else:
                bus.solo = not bool(getattr(bus, "solo", False))
            spoken = f"{bus.name}: {'SOLO ATIVADO' if bus.solo else 'SOLO DESATIVADO'}."
        else:
            if is_unmute or "off" in low or "desligar" in low:
                bus.muted = False
            elif "on" in low or "ligar" in low:
                bus.muted = True
            else:
                bus.muted = not bool(bus.muted)
            spoken = f"{bus.name}: {'MUDO (Silenciada)' if bus.muted else 'ATIVA (Som ligado)'}."
        parser.audio_engine.invalidate_mix_cache()
        return {
            "ok": True,
            "action": "STEM_UPDATED",
            "layer": target_layer.value,
            "muted": bus.muted,
            "solo": bus.solo,
            "spoken": spoken,
        }

    return None
