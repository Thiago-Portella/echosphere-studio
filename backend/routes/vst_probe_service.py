# Role: service
from __future__ import annotations

from typing import Any, Dict

import numpy as np

from backend.models.project import StemLayer
from backend.routes import live_state as state
from backend.routes.schemas_elevenlabs_vst import (
    VstProbeCompressionRequest,
    VstProbeEqSoloRequest,
)
from backend.routes.vst_chain_resolver import audio_to_b64_wav


def _resolve_stem_layer(layer: StemLayer | None, stem: str | None) -> StemLayer:
    if layer is None and stem:
        for sl in StemLayer:
            if sl.value == stem or sl.name == stem:
                return sl
    return layer or StemLayer.VOICES


def probe_compression_impl(req: VstProbeCompressionRequest) -> Dict[str, Any]:
    layer = _resolve_stem_layer(req.layer, req.stem)
    bus = state.project.stems.get(layer)
    voice_bus, bg_bus, _ = state.audio_engine.render_full_mix(state.project)
    audio = voice_bus if layer == StemLayer.VOICES else bg_bus

    comp_inst = None
    if bus:
        comp_inst = next(
            (i for i in bus.fx_chain if "comp" in i.plugin_id.lower() or "dinam" in str(i).lower()),
            None,
        )

    thresh_db = -18.0
    ratio = 3.0
    if comp_inst:
        params = {p.id: p.value for p in comp_inst.parameters}
        thresh_db = params.get("threshold_db", -18.0)
        ratio = max(1.0, params.get("ratio", 3.0))

    if audio.size > 0:
        mono = np.mean(audio, axis=1) if audio.ndim > 1 else audio
        mono_slice = mono[: int(state.audio_engine.sr * 1.5)]
        abs_sig = np.maximum(np.abs(mono_slice), 1e-6)
        thresh_lin = 10.0 ** (thresh_db / 20.0)
        over = abs_sig > thresh_lin
        gr_curve = np.zeros_like(abs_sig)
        if np.any(over):
            db_over = 20.0 * np.log10(abs_sig[over] / thresh_lin)
            gr_curve[over] = -(db_over - (db_over / ratio))
    else:
        gr_curve = np.linspace(0.0, -8.0, 100, dtype=np.float32)

    avg_gr = float(np.mean(np.abs(gr_curve))) if gr_curve.size > 0 else 3.5
    probe_tone = state.audio_engine.dsp.synthesize_gain_reduction_probe(gr_curve, duration_ms=500)
    state.audio_engine._play_buffer_nonblocking(probe_tone)
    b64_audio = audio_to_b64_wav(probe_tone, state.audio_engine.sr)

    spoken = f"Sonda de Compressão ({bus.name if bus else layer.value}): atenuação média de {avg_gr:.1f} dB."
    state.telemetry.record_event(
        {
            "category": "AUDIO_STATE",
            "source": "BACKEND",
            "active_panel": "VST_RACK",
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {"layer": layer.value, "gain_reduction_db": round(avg_gr, 1)},
        }
    )
    return {
        "status": "ok",
        "ok": True,
        "gain_reduction_db": round(avg_gr, 1),
        "probe_audio_b64": b64_audio,
        "spoken": spoken,
        "project": state.project.model_dump(),
    }


def probe_eq_solo_impl(req: VstProbeEqSoloRequest) -> Dict[str, Any]:
    layer = _resolve_stem_layer(req.layer, req.stem)
    bus = state.project.stems.get(layer)
    voice_bus, bg_bus, _ = state.audio_engine.render_full_mix(state.project)
    raw_stem = voice_bus if layer == StemLayer.VOICES else bg_bus
    if raw_stem.size == 0 or np.all(raw_stem == 0):
        dur = int(state.audio_engine.sr * 0.8)
        t = np.linspace(0, 0.8, dur, endpoint=False, dtype=np.float32)
        syn = 0.25 * (
            np.sin(2 * np.pi * 220 * t)
            + 0.2 * np.sin(2 * np.pi * 440 * t)
            + 0.15 * np.sin(2 * np.pi * 880 * t)
            + 0.1 * np.sin(2 * np.pi * 1760 * t)
        )
        raw_stem = np.column_stack([syn, syn]).astype(np.float32)

    solo_audio = state.audio_engine.dsp.apply_eq_band_solo(
        raw_stem[: int(state.audio_engine.sr * 1.2)],
        center_hz=req.freq_hz,
        q=req.q,
    )
    state.audio_engine._play_buffer_nonblocking(solo_audio)
    b64_audio = audio_to_b64_wav(solo_audio, state.audio_engine.sr)

    spoken = f"Solo de Banda de EQ em {req.freq_hz:.0f} Hz (Q={req.q:.1f}) na {bus.name if bus else layer.value}."
    state.telemetry.record_event(
        {
            "category": "AUDIO_STATE",
            "source": "BACKEND",
            "active_panel": "VST_RACK",
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {"layer": layer.value, "freq_hz": req.freq_hz, "q": req.q},
        }
    )
    return {
        "status": "ok",
        "ok": True,
        "freq_hz": req.freq_hz,
        "q": req.q,
        "probe_audio_b64": b64_audio,
        "spoken": spoken,
        "project": state.project.model_dump(),
    }
