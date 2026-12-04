# Role: controller
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter

from backend.routes import live_state as state
from backend.routes.project_undo_service import execute_project_undo_or_redo
from backend.routes.schemas_project_audio import StemUpdateRequest
from backend.routes.schemas_sfx import SpatialUpdateRequest
from backend.routes.spatial_peaks_service import apply_spatial_impl, get_line_peaks_impl
from backend.services.undo_coalesce_policy import build_undo_coalesce_key

router = APIRouter()


@router.post("/api/project/undo")
def api_project_undo() -> Dict[str, Any]:
    return execute_project_undo_or_redo(is_redo=False)


@router.post("/api/project/redo")
def api_project_redo() -> Dict[str, Any]:
    return execute_project_undo_or_redo(is_redo=True)


@router.post("/api/mixer/stem")
def update_stem_parameters(req: StemUpdateRequest) -> Dict[str, Any]:
    bus = state.project.stems.get(req.layer)
    if not bus:
        return {"ok": False, "spoken": f"Camada {req.layer.value} não encontrada."}
    is_discrete = any(x is not None for x in (req.muted, req.solo, req.ducking_enabled, req.ducking_spectral))
    c_key = build_undo_coalesce_key("mixer", req.layer.value, "gain_pan") if (req.coalesce_undo and not is_discrete) else None
    state.push_undo(f"Ajuste de mixer na camada {req.layer.value}", coalesce_key=c_key)
    if req.gain_db is not None:
        bus.gain_db = round(max(-48.0, min(12.0, req.gain_db)), 1)
    if req.pan is not None:
        bus.pan = round(max(-1.0, min(1.0, req.pan)), 2)
    if req.muted is not None:
        bus.muted = bool(req.muted)
    if req.solo is not None:
        bus.solo = bool(req.solo)
    if req.ducking_enabled is not None:
        bus.ducking.enabled = bool(req.ducking_enabled)
    if req.ducking_threshold_db is not None:
        bus.ducking.threshold_db = round(max(-60.0, min(-3.0, float(req.ducking_threshold_db))), 1)
    if req.ducking_reduction_db is not None:
        bus.ducking.reduction_db = round(max(-36.0, min(0.0, float(req.ducking_reduction_db))), 1)
    if req.ducking_attack_ms is not None:
        bus.ducking.attack_ms = int(round(max(1.0, min(1000.0, float(req.ducking_attack_ms)))))
    if req.ducking_release_ms is not None:
        bus.ducking.release_ms = int(round(max(20.0, min(5000.0, float(req.ducking_release_ms)))))
    if req.ducking_spectral is not None:
        bus.ducking.spectral_voice_priority = bool(req.ducking_spectral)

    state.audio_engine.invalidate_mix_cache()
    pan_str = f", Pan {bus.pan:+.2f}" if bus.pan != 0.0 else ""
    flags: List[str] = []
    if bus.solo:
        flags.append("SOLO")
    if bus.muted:
        flags.append("MUDO")
    flags_str = f" [{', '.join(flags)}]" if flags else ""
    duck_detail = (
        f"ATIVADO (Redução {bus.ducking.reduction_db:+.1f} dB, Limiar {bus.ducking.threshold_db:+.1f} dB, "
        f"Ataque {bus.ducking.attack_ms:.0f}ms, Release {bus.ducking.release_ms:.0f}ms)"
        if bus.ducking.enabled
        else "DESATIVADO"
    )
    if req.muted is not None and req.gain_db is None and req.pan is None and req.solo is None:
        spoken = f"{bus.name}: {'MUDO (Silenciada)' if bus.muted else 'ATIVA (Som ligado)'}."
    elif req.solo is not None and req.gain_db is None and req.pan is None and req.muted is None:
        spoken = f"{bus.name}: {'SOLO ATIVADO' if bus.solo else 'SOLO DESATIVADO'}."
    elif any(
        x is not None
        for x in (
            req.ducking_threshold_db,
            req.ducking_reduction_db,
            req.ducking_attack_ms,
            req.ducking_release_ms,
            req.ducking_spectral,
        )
    ):
        spoken = f"Auto-Ducking em {bus.name}: {duck_detail}."
    else:
        spoken = (
            f"{bus.name}{flags_str}: {bus.gain_db:+.1f} dB{pan_str} "
            f"(Ducking {'ATIVADO' if bus.ducking.enabled else 'DESATIVADO'})."
        )
    state.telemetry.record_event(
        {
            "category": "STATE_MUTATION",
            "source": "BACKEND",
            "active_panel": "MIXER",
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {
                "layer": req.layer.value,
                "gain_db": bus.gain_db,
                "pan": bus.pan,
                "muted": bus.muted,
                "solo": bus.solo,
                "ducking": bus.ducking.model_dump(),
            },
        }
    )
    state.auto_save()
    return {"ok": True, "project": state.project.model_dump(), "spoken": spoken}


@router.get("/api/project")
def get_project() -> Dict[str, Any]:
    return {
        "project": state.project.model_dump(),
        "available_plugins": state.available_plugins,
        "spatial_presets": [
            {"id": k.value, "label": v}
            for k, v in state.audio_engine.painter.PRESET_DESCRIPTIONS.items()
        ],
        "elevenlabs_voices": state.elevenlabs.VOICE_CATALOG,
    }


@router.get("/api/script/lines/{line_id}/peaks")
def get_line_peaks(line_id: str, buckets: int = 600) -> Dict[str, Any]:
    """Forma de onda visual (somente leitura) da composição das faixas ATIVAS da fala."""
    return get_line_peaks_impl(line_id, buckets)


@router.post("/api/spatial/apply")
def apply_spatial(req: SpatialUpdateRequest) -> Dict[str, Any]:
    return apply_spatial_impl(req)


@router.get("/api/inspect")
def inspect_moment(cursor_ms: Optional[int] = None) -> Dict[str, Any]:
    return state.audio_engine.inspect_active_moment(state.project, cursor_ms)


@router.get("/api/mix/summary")
def mix_health_summary() -> Dict[str, Any]:
    _, _, report = state.audio_engine.render_full_mix(state.project)
    return report
