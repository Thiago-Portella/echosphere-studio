# Role: policy
"""Políticas puras de validação, atualização in-place e resumo de eventos ancorados."""

from __future__ import annotations

import math
from typing import Any, Dict, Optional, Tuple

from backend.models.project import AnchoredEvent, DialogueLine, ProjectModel, Scene, StemLayer, WordToken

_LAYER_PREFIXES = ("SFX: ", "Ambiência: ", "Ambiencia: ", "Música: ", "Musica: ", "Trilha: ")


def _finite_float_or_none(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
        return num if math.isfinite(num) else None
    except (TypeError, ValueError) as exc:
        _ = exc
        return None


def _finite_float_or(val: Any, default: float) -> float:
    num = _finite_float_or_none(val)
    return default if num is None else num


def _finite_int_or(val: Any, default: int) -> int:
    num = _finite_float_or_none(val)
    return int(round(num)) if num is not None else default


def normalize_entry_mode(entry_mode: Optional[str]) -> str:
    """Normaliza o modo de entrada do evento para `RIPPLE` ou `OVERLAP`."""
    return "OVERLAP" if str(entry_mode or "RIPPLE").strip().upper() in ("OVERLAP", "SOBREPOR") else "RIPPLE"


def format_event_layer_name(raw_name: str, layer: StemLayer, strip_prefix: bool = False) -> str:
    """Padroniza o prefixo legível do evento conforme sua camada de destino."""
    clean = str(raw_name or "Efeito Sonoro")
    if strip_prefix:
        for pfx in _LAYER_PREFIXES:
            if clean.lower().startswith(pfx.lower()):
                clean = clean[len(pfx) :].strip()
                break
        if layer == StemLayer.AMBIENCE:
            return f"Ambiência: {clean}"
        return f"Música: {clean}" if layer == StemLayer.MUSIC else f"SFX: {clean}"
    low = clean.lower()
    if layer == StemLayer.AMBIENCE and not low.startswith(("ambiência:", "ambiencia:", "sfx:")):
        return f"Ambiência: {clean}"
    if layer == StemLayer.MUSIC and not low.startswith(("música:", "musica:", "trilha:", "sfx:")):
        return f"Música: {clean}"
    if layer == StemLayer.SFX and not low.startswith("sfx:"):
        return f"SFX: {clean}"
    return clean


def compute_preroll_push_ms(eff_offset_ms: int, norm_mode: str, ref_ms: int) -> int:
    """Calcula quantos milissegundos devem ser empurrados para acomodar pré-roll negativo."""
    safe_off = _finite_int_or(eff_offset_ms, 0)
    safe_ref = _finite_int_or(ref_ms, 0)
    if safe_off >= 0:
        return 0
    if norm_mode == "RIPPLE":
        return abs(safe_off)
    return -(safe_ref + safe_off) if safe_ref + safe_off < 0 else 0


def find_anchored_event_in_project(project: ProjectModel, event_id: str) -> Tuple[Optional[Scene], Optional[AnchoredEvent]]:
    """Localiza cena e evento ancorado pelo `event_id`."""
    for act in project.acts:
        for sc in act.scenes:
            for ev in getattr(sc, "scene_events", []) or []:
                if ev.id == event_id:
                    return sc, ev
    return None, None


def apply_event_gain_and_pan_updates(
    target_evt: AnchoredEvent, min_gain_db: float, max_gain_db: float,
    gain_db: Optional[float], delta_gain_db: Optional[float],
    pan: Optional[float], delta_pan: Optional[float],
    pan_end: Optional[float], delta_pan_end: Optional[float],
) -> Tuple[Optional[str], str]:
    """Atualiza ganho (com clamping) e panorama inicial/final de um evento ancorado."""
    hit_limit: Optional[str] = None
    limit_spoken = ""
    safe_min_g = _finite_float_or(min_gain_db, -60.0)
    safe_max_g = max(safe_min_g, _finite_float_or(max_gain_db, 24.0))
    req_g = _finite_float_or_none(gain_db)
    req_dg = _finite_float_or_none(delta_gain_db)
    if req_g is not None or req_dg is not None:
        base_g = _finite_float_or(getattr(target_evt, "gain_db", 0.0), 0.0)
        raw_g = req_g if req_g is not None else base_g + (req_dg or 0.0)
        if raw_g >= safe_max_g:
            raw_g, hit_limit, limit_spoken = safe_max_g, "MAX", f"Volume máximo atingido (+{safe_max_g:.1f} dB)."
        elif raw_g <= safe_min_g:
            raw_g, hit_limit, limit_spoken = safe_min_g, "MIN", f"Volume mínimo atingido ({safe_min_g:.1f} dB)."
        target_evt.gain_db = round(raw_g, 1)

    req_p = _finite_float_or_none(pan)
    req_dp = _finite_float_or_none(delta_pan)
    if req_p is not None or req_dp is not None:
        base_p = _finite_float_or(getattr(target_evt, "pan", 0.0), 0.0)
        raw_p = req_p if req_p is not None else base_p + (req_dp or 0.0)
        target_evt.pan = round(max(-1.0, min(1.0, raw_p)), 2)

    req_pe = _finite_float_or_none(pan_end)
    req_dpe = _finite_float_or_none(delta_pan_end)
    if req_pe is not None or req_dpe is not None:
        base_pe = _finite_float_or_none(getattr(target_evt, "pan_end", None))
        if base_pe is None:
            base_pe = _finite_float_or(getattr(target_evt, "pan", 0.0), 0.0)
        raw_pe = req_pe if req_pe is not None else base_pe + (req_dpe or 0.0)
        target_evt.pan_end = round(max(-1.0, min(1.0, raw_pe)), 2)
    return hit_limit, limit_spoken


def apply_event_metadata_updates(
    project: ProjectModel, target_evt: AnchoredEvent, spatial_preset: Optional[Any],
    layer: Optional[StemLayer], loop_scene: Optional[bool],
    fade_in_ms: Optional[int], fade_out_ms: Optional[int], muted: Optional[bool],
) -> None:
    """Atualiza camada, espacialização, loop, fades e estado mudo do evento ancorado."""
    if spatial_preset is not None:
        target_evt.spatial_preset = spatial_preset
    if layer is not None:
        target_evt.layer = layer
        if loop_scene is None:
            target_evt.loop_scene = layer in (StemLayer.AMBIENCE, StemLayer.MUSIC)
        target_evt.name = format_event_layer_name(target_evt.name, layer, strip_prefix=True)
        if layer in (StemLayer.AMBIENCE, StemLayer.MUSIC) and layer in project.stems:
            project.stems[layer].ducking.enabled = True
    if loop_scene is not None:
        target_evt.loop_scene = bool(loop_scene)
    safe_fi = _finite_float_or_none(fade_in_ms)
    if safe_fi is not None:
        target_evt.fade_in_ms = max(0, int(round(safe_fi)))
    safe_fo = _finite_float_or_none(fade_out_ms)
    if safe_fo is not None:
        target_evt.fade_out_ms = max(0, int(round(safe_fo)))
    if muted is not None:
        target_evt.muted = bool(muted)


def build_event_update_response(
    target_evt: AnchoredEvent, target_scene: Scene, anchor_line: Optional[DialogueLine],
    anchor_word: Optional[WordToken], is_volume_change: bool,
    hit_limit: Optional[str], limit_spoken: str,
) -> Dict[str, Any]:
    """Constrói resumo falado e payload de resposta após atualização de evento ancorado."""
    safe_pan = _finite_float_or(getattr(target_evt, "pan", 0.0), 0.0)
    safe_off = _finite_int_or(getattr(target_evt, "offset_ms", 0), 0)
    safe_gain = _finite_float_or(getattr(target_evt, "gain_db", 0.0), 0.0)
    pan_pct = int(round(safe_pan * 100))
    pan_str = "Centro" if pan_pct == 0 else (f"{abs(pan_pct)}% Esq" if pan_pct < 0 else f"{pan_pct}% Dir")
    off_sec = safe_off / 1000.0
    off_str = "0.0s (no ponto)" if safe_off == 0 else f"{off_sec:+.1f}s"
    mode_str = "Abrir Espaço (Ripple)" if target_evt.entry_mode == "RIPPLE" else "Sobrepor na fala anterior"
    state_str = "Mudo" if target_evt.muted else "Ativo"
    summary_spoken = (
        limit_spoken
        if (is_volume_change and limit_spoken)
        else (
            f"{target_evt.name} ({getattr(target_evt.layer, 'value', target_evt.layer)}, {state_str}): "
            f"Volume {safe_gain:+.1f} dB, Pan {pan_str}, Offset {off_str}, Modo {mode_str}."
        )
    )
    return {
        "ok": True,
        "event": target_evt.model_dump(),
        "scene_id": target_scene.id,
        "line_id": anchor_line.id if anchor_line else None,
        "word_id": anchor_word.id if anchor_word else None,
        "hit_limit": hit_limit,
        "limit_spoken": limit_spoken,
        "spoken": summary_spoken,
    }
