# Role: service
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from backend.engine.spatial_stack_policy import (
    extract_stacked_spatial_presets,
    stack_spatial_preset_on_chain,
)
from backend.models.project import SpatialPreset, VoiceCastMember
from backend.routes import live_state as state
from backend.routes.schemas_sfx import SpatialUpdateRequest

_PEAKS_CACHE: Dict[Tuple[Any, ...], List[List[float]]] = {}
_PEAKS_CACHE_MAX = 128
_PEAKS_CACHE_LOCK = threading.RLock()


def clear_peaks_cache() -> None:
    with _PEAKS_CACHE_LOCK:
        _PEAKS_CACHE.clear()


def compute_line_peaks(sources: List[Tuple[str, int]], buckets: int) -> Optional[Tuple[List[List[float]], int]]:
    """Composição mono das faixas (respeitando time_offset_ms) -> [[min, max], ...] em float32 [-1, 1]."""
    loaded: List[Tuple[np.ndarray, int]] = []
    total = 0
    for path, offset_ms in sources:
        sig = state.audio_engine._load_wav_cached(path)
        if sig is None or sig.shape[0] == 0:
            continue
        mono = np.asarray(sig, dtype=np.float32)
        mono = mono.mean(axis=1) if mono.ndim > 1 else mono
        mono = np.nan_to_num(mono, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32)
        off = max(0, int(state.audio_engine.sr * (offset_ms / 1000.0)))
        loaded.append((mono, off))
        total = max(total, off + mono.shape[0])
    if not loaded or total <= 0:
        return None
    comp = np.zeros(total, dtype=np.float32)
    for mono, off in loaded:
        comp[off : off + mono.shape[0]] += mono
    comp = np.clip(comp, -1.0, 1.0)
    edges = np.linspace(0, total, buckets + 1).astype(np.int64)
    peaks: List[List[float]] = []
    for b in range(buckets):
        a, z = int(edges[b]), int(edges[b + 1])
        if z <= a:
            z = min(total, a + 1)
        chunk = comp[a:z]
        if chunk.size == 0:
            peaks.append([0.0, 0.0])
            continue
        peaks.append([round(float(chunk.min()), 4), round(float(chunk.max()), 4)])
    duration_ms = int(total * 1000.0 / state.audio_engine.sr)
    return peaks, duration_ms


def get_line_peaks_impl(line_id: str, buckets: int = 600) -> Dict[str, Any]:
    buckets = max(50, min(2000, int(buckets)))
    _, line = state.elevenlabs._find_line_and_scene(state.project, line_id)
    if not line:
        return {"ok": False, "line_id": line_id, "peaks": [], "spoken": "Fala não encontrada."}
    sources: List[Tuple[str, int]] = []
    for trk in line.voice_tracks:
        if trk.enabled and trk.audio_file_path and Path(trk.audio_file_path).exists():
            sources.append((str(trk.audio_file_path), int(trk.time_offset_ms or 0)))
    if not sources and line.audio_path and Path(line.audio_path).exists():
        sources.append((str(line.audio_path), 0))
    span_ms = max(0, line.end_ms - line.start_ms)
    result: Optional[Tuple[List[List[float]], int]] = None
    if sources:
        key = (tuple(sources), buckets)
        with _PEAKS_CACHE_LOCK:
            cached = _PEAKS_CACHE.get(key)
        if cached is not None:
            result = cached
        else:
            result = compute_line_peaks(sources, buckets)
            if result is not None:
                with _PEAKS_CACHE_LOCK:
                    if len(_PEAKS_CACHE) >= _PEAKS_CACHE_MAX:
                        _PEAKS_CACHE.pop(next(iter(_PEAKS_CACHE)))
                    _PEAKS_CACHE[key] = result
    if result is None:
        state.telemetry.record_event(
            {
                "category": "WAVEFORM_PEAKS_SERVED",
                "source": "BACKEND",
                "active_panel": "SCRIPT",
                "cursor_ms": state.project.cursor_ms,
                "summary": f"Forma de onda indisponível (sem áudio) para a fala {line.id}",
                "details": {"line_id": line.id, "buckets": buckets, "has_audio": False},
            }
        )
        return {
            "ok": False,
            "line_id": line.id,
            "start_ms": line.start_ms,
            "end_ms": line.end_ms,
            "duration_ms": span_ms,
            "peaks": [],
        }
    peaks, duration_ms = result
    state.telemetry.record_event(
        {
            "category": "WAVEFORM_PEAKS_SERVED",
            "source": "BACKEND",
            "active_panel": "SCRIPT",
            "cursor_ms": state.project.cursor_ms,
            "summary": f"Forma de onda da fala {line.id} servida ({buckets} colunas, {len(sources)} faixa(s))",
            "details": {"line_id": line.id, "buckets": buckets, "sources": len(sources), "duration_ms": duration_ms},
        }
    )
    return {
        "ok": True,
        "line_id": line.id,
        "start_ms": line.start_ms,
        "end_ms": line.end_ms,
        "duration_ms": duration_ms,
        "peaks": peaks,
    }


def apply_spatial_impl(req: SpatialUpdateRequest) -> Dict[str, Any]:
    for act in state.project.acts:
        for sc in act.scenes:
            for ln in sc.lines:
                if ln.id != req.line_id:
                    continue
                state.push_undo(f"Pintura acústica alterada para {req.preset.value}")
                target_spk = (req.speaker or ln.last_generated_speaker or (ln.speakers[0] if ln.speakers else ln.speaker)).strip().upper()
                target_track = None
                for t in ln.voice_tracks:
                    if (t.speaker and t.speaker.strip().upper() == target_spk) or (t.id == ln.active_track_id and not req.speaker):
                        target_track = t
                        break
                if target_track is None and ln.voice_tracks and not req.speaker:
                    target_track = ln.voice_tracks[0]
                label_map = state.audio_engine.painter.PRESET_DESCRIPTIONS
                prior_t = target_track.spatial_preset if target_track else ln.spatial_preset
                prior_l = ln.spatial_preset
                is_clearing = bool(req.clear or req.preset == SpatialPreset.CENTER_CLOSE)
                if is_clearing:
                    # Limpar pintura acústica deve zerar todas as faixas do coro para impedir som residual movendo uma voz secundária.
                    for trk in ln.voice_tracks:
                        stack_spatial_preset_on_chain(
                            trk.fx_chain, SpatialPreset.CENTER_CLOSE, prior_preset=trk.spatial_preset, label_map=label_map, stack=False, clear=True,
                        )
                        trk.spatial_preset = SpatialPreset.CENTER_CLOSE.value
                        trk.spatial_explicitly_set = True
                        trk.fx_explicitly_set = True
                elif req.stack and target_track:
                    stack_spatial_preset_on_chain(
                        target_track.fx_chain, req.preset, prior_preset=prior_t, label_map=label_map, stack=req.stack, clear=req.clear,
                    )
                    target_track.fx_explicitly_set = True
                if target_track and not is_clearing:
                    target_track.spatial_preset = req.preset.value if hasattr(req.preset, "value") else str(req.preset)
                    target_track.spatial_explicitly_set = True

                primary_spk = (ln.speakers[0] if ln.speakers else ln.speaker)
                primary_spk = primary_spk.strip().upper() if primary_spk else ""
                last_spk = ln.last_generated_speaker.strip().upper() if ln.last_generated_speaker else ""
                stacked_list: List[str] = []
                if is_clearing or (not ln.speakers or len(ln.speakers) <= 1) or target_spk == primary_spk or (last_spk and target_spk == last_spk):
                    if req.stack or is_clearing:
                        stacked_list = stack_spatial_preset_on_chain(
                            ln.fx_chain, req.preset, prior_preset=prior_l, label_map=label_map, stack=req.stack, clear=req.clear,
                        )
                        ln.fx_explicitly_set = True
                    ln.spatial_preset = req.preset
                    ln.spatial_explicitly_set = True
                elif target_track:
                    stacked_list = extract_stacked_spatial_presets(target_track.spatial_preset, target_track.fx_chain)

                cast_targets = list(dict.fromkeys([s.strip().upper() for s in (ln.speakers or []) if s and s.strip()])) if is_clearing else [target_spk]
                if target_spk not in cast_targets:
                    cast_targets.append(target_spk)
                for spk_item in cast_targets:
                    cast = state.project.voice_cast.get(spk_item)
                    if not cast:
                        found_k = next((k for k in state.project.voice_cast if k.upper() == spk_item), None)
                        if found_k:
                            cast = state.project.voice_cast[found_k]
                        elif spk_item == target_spk:
                            cast = VoiceCastMember(speaker=target_spk, voice_id="eleven-voice-1", voice_name="Adam")
                            state.project.voice_cast[target_spk] = cast
                    if cast:
                        prior_c = cast.spatial_preset
                        if req.stack or is_clearing:
                            stack_spatial_preset_on_chain(
                                cast.fx_chain, req.preset, prior_preset=prior_c, label_map=label_map, stack=req.stack, clear=req.clear,
                            )
                        cast.spatial_preset = req.preset

                state.audio_engine.invalidate_mix_cache()
                desc = label_map.get(req.preset, req.preset.value if hasattr(req.preset, "value") else str(req.preset))
                if not stacked_list:
                    stacked_list = extract_stacked_spatial_presets(req.preset, ln.fx_chain)
                if len(stacked_list) > 1:
                    labels = " + ".join(
                        label_map.get(SpatialPreset(s), s) if s in [sp.value for sp in SpatialPreset] else s
                        for s in stacked_list
                    )
                    spoken = f"Pintura Acústica empilhada para {target_spk}: {labels} (também editável no Rack VST Alt+4)."
                else:
                    spoken = f"Pintura Acústica do personagem {target_spk}: {desc}."
                state.telemetry.record_event(
                    {
                        "category": "STATE_MUTATION",
                        "source": "BACKEND",
                        "active_panel": "SCRIPT",
                        "cursor_ms": state.project.cursor_ms,
                        "summary": spoken,
                        "details": {"line_id": ln.id, "preset": req.preset.value, "speaker": target_spk, "stacked_presets": stacked_list},
                    }
                )
                state.auto_save()
                return {"ok": True, "project": state.project.model_dump(), "spoken": spoken, "stacked_presets": stacked_list}
    return {"ok": False, "spoken": "Fala não encontrada."}
