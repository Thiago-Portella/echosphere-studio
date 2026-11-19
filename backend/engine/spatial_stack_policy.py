# Role: policy
"""Política pura de empilhamento da Pintura Acústica como plugin VST (`native.acoustic_painter`)."""

from __future__ import annotations

import math
import uuid
from typing import Any, Dict, List, Optional
import numpy as np
from scipy import signal

from backend.engine.biquad_envelope_dsp import apply_dynamic_pan_trajectory
from backend.engine.true_peak_limiter_policy import coerce_stereo_f32
from backend.models.project import PluginInstance, PluginParameter, SpatialPreset

ACOUSTIC_PAINTER_PLUGIN_ID = "native.acoustic_painter"
_VALID_SPATIAL_PRESETS: Dict[str, SpatialPreset] = {sp.value: sp for sp in SpatialPreset}
_PRESET_ORDER: List[SpatialPreset] = list(SpatialPreset)
_PRESET_TO_CODE: Dict[str, int] = {sp.value: i for i, sp in enumerate(_PRESET_ORDER)}
_CODE_TO_PRESET: Dict[int, str] = {i: sp.value for i, sp in enumerate(_PRESET_ORDER)}


def _painter_param(pid: str, name: str, category: str, value: float, min_val: float, max_val: float, step: float, fine: float, unit: str) -> PluginParameter:
    return PluginParameter(id=pid, name=name, category=category, value=value, min_value=min_val, max_value=max_val, step=step, fine_step=fine, unit=unit)


def build_painter_default_params() -> List[PluginParameter]:
    """Parâmetros semânticos do plugin empilhável de Pintura Acústica."""
    return [
        _painter_param("phone_radio_pct", "Filtro Telefone / Rádio (400 Hz–3.2 kHz)", "Frequências", 0.0, 0.0, 100.0, 10.0, 2.0, "%"),
        _painter_param("occlusion_pct", "Oclusão Fora do Quarto / Atrás da Porta", "Frequências", 0.0, 0.0, 100.0, 10.0, 2.0, "%"),
        _painter_param("cave_echo_pct", "Eco de Caverna Profunda", "Espaço", 0.0, 0.0, 100.0, 10.0, 2.0, "%"),
        _painter_param("pan_start_pct", "Posição Pan Inicial (-100=Esq, +100=Dir)", "Espaço", 0.0, -100.0, 100.0, 10.0, 2.0, "%"),
        _painter_param("pan_end_pct", "Posição Pan Final / Movimento (-100=Esq, +100=Dir)", "Espaço", 0.0, -100.0, 100.0, 10.0, 2.0, "%"),
        _painter_param("chorus_spread_pct", "Abertura de Palco do Coro / Dueto (-100=Inv, +100=Esq/Dir)", "Espaço", 0.0, -100.0, 100.0, 15.0, 5.0, "%"),
        _painter_param("distance_start_pct", "Distância Inicial (0=Perto, 100=Longe)", "Espaço", 0.0, 0.0, 100.0, 10.0, 2.0, "%"),
        _painter_param("distance_end_pct", "Distância Final (Aproximar / Afastar)", "Espaço", 0.0, 0.0, 100.0, 10.0, 2.0, "%"),
        _painter_param("wet_mix", "Intensidade Geral do Efeito (Mix)", "Saída/Mix", 100.0, 0.0, 100.0, 5.0, 1.0, "%"),
    ]


ACOUSTIC_PAINTER_SPEC: Dict[str, Any] = {
    "plugin_id": ACOUSTIC_PAINTER_PLUGIN_ID,
    "name": "Pintor Acústico & Movimento 3D (Telefone, Oclusão, Caverna, Pan)",
    "format": "NATIVE_DSP",
    "description": "Plugin empilhável de Pintura Acústica: combine telefone, atrás da porta, caverna, distância e movimento estéreo na mesma fala.",
    "default_params": build_painter_default_params(),
}

PRESET_TO_PAINTER_PARAMS: Dict[SpatialPreset, Dict[str, float]] = {
    SpatialPreset.CENTER_CLOSE: {},
    SpatialPreset.LEFT_CLOSE: {"pan_start_pct": -45.0, "pan_end_pct": -45.0},
    SpatialPreset.RIGHT_CLOSE: {"pan_start_pct": 45.0, "pan_end_pct": 45.0},
    SpatialPreset.LEFT_FAR: {"pan_start_pct": -65.0, "pan_end_pct": -65.0, "distance_start_pct": 75.0, "distance_end_pct": 75.0},
    SpatialPreset.RIGHT_FAR: {"pan_start_pct": 65.0, "pan_end_pct": 65.0, "distance_start_pct": 75.0, "distance_end_pct": 75.0},
    SpatialPreset.OUTSIDE_ROOM: {"occlusion_pct": 100.0},
    SpatialPreset.CAVE_ECHO: {"cave_echo_pct": 100.0},
    SpatialPreset.PHONE_RADIO: {"phone_radio_pct": 100.0},
    SpatialPreset.MOVE_LEFT_TO_RIGHT: {"pan_start_pct": -85.0, "pan_end_pct": 85.0},
    SpatialPreset.MOVE_RIGHT_TO_LEFT: {"pan_start_pct": 85.0, "pan_end_pct": -85.0},
    SpatialPreset.MOVE_FAR_TO_CLOSE: {"distance_start_pct": 100.0, "distance_end_pct": 0.0},
    SpatialPreset.MOVE_CLOSE_TO_FAR: {"distance_start_pct": 0.0, "distance_end_pct": 100.0},
}


def get_instance_preset_tag(inst: PluginInstance) -> str:
    """Obtém a identificação textual do preset espacial associada a uma instância do pintor."""
    if inst.params and "spatial_preset_code" in inst.params:
        code = int(round(float(inst.params["spatial_preset_code"])))
        if code in _CODE_TO_PRESET:
            return _CODE_TO_PRESET[code]
    for sp_val, desc in ((sp.value, sp.value) for sp in SpatialPreset):
        if inst.name and desc in inst.name:
            return sp_val
    pmap = {p.id: p.value for p in inst.parameters}
    for sp, ov in PRESET_TO_PAINTER_PARAMS.items():
        if ov and all(abs(pmap.get(k, 0.0) - v) < 1e-3 for k, v in ov.items()):
            return sp.value
    return "CUSTOM"


def build_spatial_plugin_instance(
    preset: SpatialPreset, label_map: Optional[Dict[SpatialPreset, str]] = None, suffix_id: Optional[str] = None
) -> PluginInstance:
    """Constrói uma instância do plugin Pintor Acústico pré-ajustada para o preset informado."""
    desc = (label_map or {}).get(preset, preset.value)
    overrides = PRESET_TO_PAINTER_PARAMS.get(preset, {})
    params = build_painter_default_params()
    for p in params:
        if p.id in overrides:
            p.value = float(overrides[p.id])
    code = float(_PRESET_TO_CODE.get(preset.value, 0))
    return PluginInstance(
        instance_id=suffix_id or f"inst-{uuid.uuid4().hex[:6]}", plugin_id=ACOUSTIC_PAINTER_PLUGIN_ID,
        name=f"Pintura Acústica: {desc}", format="NATIVE_DSP", bypassed=False,
        auto_gain_match=False, parameters=params, params={"spatial_preset_code": code},
    )


def has_stacked_acoustic_painter(chain: Optional[List[PluginInstance]]) -> bool:
    """Indica se a cadeia possui ao menos um plugin de Pintura Acústica ativo."""
    return bool(chain and any(p.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID and not p.bypassed for p in chain))


def resolve_effective_spatial_preset(
    base_preset: Any, primary_chain: Optional[List[PluginInstance]], cast_chain: Optional[List[PluginInstance]] = None
) -> SpatialPreset:
    """Retorna CENTER_CLOSE se houver pintor empilhado na fala, track ou elenco, evitando dupla filtragem."""
    if has_stacked_acoustic_painter(primary_chain) or has_stacked_acoustic_painter(cast_chain):
        return SpatialPreset.CENTER_CLOSE
    if isinstance(base_preset, SpatialPreset):
        return base_preset
    return _VALID_SPATIAL_PRESETS.get(str(base_preset or "CENTER_CLOSE"), SpatialPreset.CENTER_CLOSE)


def filter_cast_chain_for_line(
    cast_chain: Optional[List[PluginInstance]], line_or_track_chain: Optional[List[PluginInstance]], spatial_explicit: bool
) -> List[PluginInstance]:
    """Filtra pintores do personagem para impedir duplicação ou mutação retroativa em falas antigas."""
    if not cast_chain:
        return []
    skip_painter = spatial_explicit or has_stacked_acoustic_painter(line_or_track_chain)
    return [p for p in cast_chain if not (skip_painter and p.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID)]


def resolve_chorus_track_pan(
    base_pan: float, track_idx: int, total_tracks: int,
    line_chain: Optional[List[PluginInstance]] = None, track_chain: Optional[List[PluginInstance]] = None,
) -> float:
    """Calcula o pan efetivo de uma faixa em fala multi-voz considerando `chorus_spread_pct` ativo."""
    eff_base = max(-1.0, min(1.0, float(base_pan or 0.0)))
    if total_tracks < 2:
        return eff_base
    spread_pct = 0.0
    for chain in (line_chain, track_chain):
        for inst in (chain or []):
            if inst.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID and not inst.bypassed:
                p_sp = next((p for p in (inst.parameters or []) if p.id == "chorus_spread_pct"), None)
                if p_sp is not None and math.isfinite(float(p_sp.value)) and abs(float(p_sp.value)) > 1e-4:
                    spread_pct = float(p_sp.value)
    if abs(spread_pct) <= 1e-4:
        return eff_base
    ratio = (2.0 * track_idx / float(total_tracks - 1)) - 1.0
    return round(max(-1.0, min(1.0, eff_base + (spread_pct / 100.0) * ratio)), 3)


def extract_stacked_spatial_presets(line_preset: Any, chain: Optional[List[PluginInstance]]) -> List[str]:
    """Lista ordenada dos presets de Pintura Acústica atualmente empilhados na cadeia."""
    out: List[str] = []
    for inst in (chain or []):
        if inst.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID and not inst.bypassed:
            tag = get_instance_preset_tag(inst)
            if tag not in out:
                out.append(tag)
    if not out:
        val = line_preset.value if hasattr(line_preset, "value") else str(line_preset or SpatialPreset.CENTER_CLOSE.value)
        if val != SpatialPreset.CENTER_CLOSE.value:
            out.append(val)
    return out or [SpatialPreset.CENTER_CLOSE.value]


def stack_spatial_preset_on_chain(
    chain: List[PluginInstance], preset: SpatialPreset, prior_preset: Optional[Any] = None,
    label_map: Optional[Dict[SpatialPreset, str]] = None, stack: bool = True, clear: bool = False,
) -> List[str]:
    """Empilha ou limpa efeitos de Pintura Acústica na `fx_chain` preservando demais plugins VST."""
    if clear or preset == SpatialPreset.CENTER_CLOSE or not stack:
        chain[:] = [p for p in chain if p.plugin_id != ACOUSTIC_PAINTER_PLUGIN_ID]
        if preset == SpatialPreset.CENTER_CLOSE or clear:
            return [SpatialPreset.CENTER_CLOSE.value]
    if stack and not any(p.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID for p in chain) and prior_preset is not None:
        prior_val = prior_preset.value if hasattr(prior_preset, "value") else str(prior_preset)
        if prior_val != SpatialPreset.CENTER_CLOSE.value and prior_val != preset.value:
            prior_enum = _VALID_SPATIAL_PRESETS.get(prior_val)
            if prior_enum is not None:
                chain.append(build_spatial_plugin_instance(prior_enum, label_map=label_map))
    idx = next((i for i, p in enumerate(chain) if p.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID and get_instance_preset_tag(p) == preset.value), -1)
    if idx >= 0:
        inst = chain.pop(idx)
        inst.bypassed = False
        chain.append(inst)
    else:
        chain.append(build_spatial_plugin_instance(preset, label_map=label_map))
    return extract_stacked_spatial_presets(preset, chain)


def _ensure_stereo_f32(audio: np.ndarray) -> np.ndarray:
    stereo, _, _ = coerce_stereo_f32(audio)
    return stereo


def _apply_sos_stereo(sig: np.ndarray, sos: np.ndarray) -> np.ndarray:
    return np.column_stack([signal.sosfilt(sos, sig[:, 0]), signal.sosfilt(sos, sig[:, 1])]).astype(np.float32)


def _add_reflection(sig: np.ndarray, sr: int, delay_ms: int, decay: float) -> np.ndarray:
    d = max(1, int(sr * (delay_ms / 1000.0)))
    out = sig.copy()
    if out.shape[0] > d:
        out[d:, 0] += sig[:-d, 1] * decay
        out[d:, 1] += sig[:-d, 0] * decay
    return out.astype(np.float32)


def process_acoustic_painter_plugin(audio: np.ndarray, params: Dict[str, float], sr: int) -> np.ndarray:
    """Processa em série os parâmetros empilháveis de Telefone, Oclusão, Caverna, Distância e Pan."""
    if audio is None or np.asarray(audio).size == 0:
        return audio
    was_mono = np.asarray(audio).ndim == 1
    dry = _ensure_stereo_f32(audio)
    out = dry.copy()
    n, nyq = out.shape[0], max(200.0, float(sr) * 0.48)
    _p = lambda k, d=0.0: float(params.get(k, d)) if math.isfinite(float(params.get(k, d))) else d

    phone_amt = max(0.0, min(1.0, _p("phone_radio_pct") / 100.0))
    if phone_amt > 1e-4:
        sos_bp = signal.butter(2, [min(400.0, nyq * 0.4), min(3200.0, nyq)], btype="bandpass", fs=sr, output="sos")
        out = ((1.0 - phone_amt) * out + phone_amt * np.tanh(_apply_sos_stereo(out, sos_bp) * 1.8) * 0.7).astype(np.float32)
    occ_amt = max(0.0, min(1.0, _p("occlusion_pct") / 100.0))
    if occ_amt > 1e-4:
        sos_occ = signal.butter(2, min(720.0, nyq), btype="lowpass", fs=sr, output="sos")
        out = ((1.0 - occ_amt) * out + occ_amt * (_apply_sos_stereo(out, sos_occ) * 0.48)).astype(np.float32)
    cave_amt = max(0.0, min(1.0, _p("cave_echo_pct") / 100.0))
    if cave_amt > 1e-4:
        out = ((1.0 - cave_amt) * out + cave_amt * _add_reflection(_add_reflection(out, sr, 110, 0.45), sr, 230, 0.32)).astype(np.float32)
    d0, d1 = max(0.0, min(1.0, _p("distance_start_pct") / 100.0)), max(0.0, min(1.0, _p("distance_end_pct") / 100.0))
    if d0 > 1e-4 or d1 > 1e-4:
        far_sig = _add_reflection(_apply_sos_stereo(out, signal.butter(2, min(1800.0, nyq), btype="lowpass", fs=sr, output="sos")) * 0.35, sr, 55, 0.28)
        d_curve = np.linspace(d0, d1, n, dtype=np.float32)[:, None]
        out = (out * (1.0 - d_curve) + far_sig * d_curve).astype(np.float32)
    pan0, pan1 = max(-1.0, min(1.0, _p("pan_start_pct") / 100.0)), max(-1.0, min(1.0, _p("pan_end_pct") / 100.0))
    if abs(pan1 - pan0) > 1e-4:
        out = apply_dynamic_pan_trajectory(out, pan_start=pan0, pan_end=pan1, gain_db=0.0)
    elif abs(pan0) > 1e-4:
        ang = (pan0 + 1.0) * (math.pi / 4.0)
        out = np.column_stack([out[:, 0] * math.cos(ang), out[:, 1] * math.sin(ang)]).astype(np.float32)
    if phone_amt <= 1e-4 and occ_amt <= 1e-4 and cave_amt <= 1e-4 and d0 <= 1e-4 and d1 <= 1e-4 and abs(pan0) <= 1e-4 and abs(pan1) <= 1e-4 and abs(_p("chorus_spread_pct")) <= 1e-4:
        out = (out * 0.998).astype(np.float32)
    wet = max(0.0, min(1.0, _p("wet_mix", 100.0) / 100.0))
    res = np.nan_to_num((1.0 - wet) * dry + wet * out, nan=0.0, posinf=0.99, neginf=-0.99).astype(np.float32)
    return (0.5 * (res[:, 0] + res[:, 1])).astype(np.float32) if was_mono else res
