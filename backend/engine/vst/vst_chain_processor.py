# Role: service
"""Orquestração de cadeia VST com Auto-Gain Match e despacho via ponte VST2."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import numpy as np

from backend.engine.spatial_stack_policy import (
    ACOUSTIC_PAINTER_PLUGIN_ID,
    process_acoustic_painter_plugin,
)
from backend.engine.vst.catalog_native_specs import PROPRIETARY_HOST_ONLY_DLL_KEYS
from backend.engine.vst.vst_core_dsp_dispatch import process_core_dsp_plugin
from backend.engine.vst.vst_fx_dsp_dispatch import process_fx_dsp_plugin
from backend.engine.vst_dsp_fallbacks_policy import (
    normalize_stereo_f32,
    restore_stereo_shape,
)
from backend.models.project import PluginInstance


def delay_line(
    sr: int, sig: np.ndarray, delay_ms: float, feedback: float = 0.0, wet: float = 0.3
) -> np.ndarray:
    """Linha de atraso simples com feedback para efeitos de eco e multi-tap."""
    d_samples = max(1, min(len(sig) - 1, int(sr * (delay_ms / 1000.0)))) if len(sig) > 2 else 1
    if len(sig) <= d_samples:
        return sig
    delayed = np.zeros_like(sig)
    delayed[d_samples:] = sig[:-d_samples]
    if feedback > 0.01 and len(sig) > d_samples * 2:
        delayed[d_samples * 2 :] += sig[: -d_samples * 2] * (feedback * 0.5)
    return ((1.0 - wet) * sig + wet * (sig + delayed * max(0.2, feedback))).astype(np.float32)


def try_native_dll(
    host: Any,
    inst: PluginInstance,
    key: str,
    params: Dict[str, float],
    stereo: np.ndarray,
) -> Optional[np.ndarray]:
    """Tenta processar áudio pela DLL VST 2.4 local via Vst2NativeBridge."""
    dll_path = host._resolve_local_dll_path(inst, key)
    if dll_path is None or host.vst2_bridge.is_blacklisted(dll_path):
        return None
    norm_vals = host._map_params_to_vst2_norm(key, params, inst.parameters)
    vst_res = host.vst2_bridge.process_dll(dll_path, stereo, norm_vals)
    if vst_res is None:
        return None
    n = stereo.shape[0]
    if key in ("gduckdly", "grevdly") and n < int(host.sr * 0.6) and np.allclose(vst_res, stereo, atol=1e-6):
        if float(params.get("wet_mix", 32.0)) > 1.0:
            return None
    if key in ("gband", "ghi", "glow"):
        mix = max(0.0, min(1.0, float(params.get("mix", 100.0)) / 100.0))
        if mix < 0.999:
            return ((1.0 - mix) * stereo + mix * vst_res).astype(np.float32)
    return vst_res


def process_single_plugin(host: Any, audio: np.ndarray, inst: PluginInstance) -> np.ndarray:
    """Executa um único plugin tentando DLL nativa antes do fallback DSP Python."""
    if audio is None or audio.size == 0:
        return audio
    stereo, was_mono = host._ensure_stereo(audio)
    params = {p.id: p.value for p in inst.parameters}
    extra_params = getattr(inst, "params", None) or (inst.__pydantic_extra__ or {}).get("params")
    if isinstance(extra_params, dict):
        for k, v in extra_params.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                params[str(k)] = float(v)
    pid = inst.plugin_id
    key = host._get_imported_key(pid).replace("_", "-")
    if pid == ACOUSTIC_PAINTER_PLUGIN_ID:
        return host._restore_shape(process_acoustic_painter_plugin(stereo, params, host.sr), was_mono)

    if key not in PROPRIETARY_HOST_ONLY_DLL_KEYS or (
        inst.vst3_path and not host.vst2_bridge.is_blacklisted(Path(inst.vst3_path))
    ):
        dll_out = host._try_native_dll(inst, key, params, stereo)
        if dll_out is not None:
            return host._restore_shape(dll_out, was_mono)

    core_out = process_core_dsp_plugin(host, stereo, pid, key, params, was_mono)
    if core_out is not None:
        return core_out
    return process_fx_dsp_plugin(host, stereo, key, params, was_mono)


def process_chain_with_auto_gain(
    host: Any,
    audio: np.ndarray,
    chain: List[PluginInstance],
) -> Tuple[np.ndarray, float]:
    """Processa cadeia de plugins aplicando Auto-Gain Match seguro e proteção contra clipping."""
    if audio is None or audio.size == 0 or not chain:
        return audio, 0.0

    stereo_in, was_mono_1d = normalize_stereo_f32(audio)
    if all(inst.bypassed for inst in chain):
        if audio.ndim == 1 or (audio.ndim == 2 and audio.shape[1] == 2):
            return audio.copy(), 0.0
        return stereo_in, 0.0

    out: np.ndarray = stereo_in.copy()

    for inst in chain:
        if inst.bypassed:
            continue
        cur_in_rms = float(np.sqrt(np.mean(out ** 2)))
        cur_in_peak = float(np.max(np.abs(out)))
        raw_out = host._process_single_plugin(out, inst)
        out_stereo, _ = normalize_stereo_f32(raw_out)
        out = np.nan_to_num(out_stereo, nan=0.0, posinf=1.0, neginf=-1.0).astype(np.float32)

        if host._is_auto_gain_exempt(inst.plugin_id or ""):
            inst.compensation_gain_db = 0.0
            if cur_in_peak <= 1.0 and float(np.max(np.abs(out))) > 0.99:
                over = np.abs(out) > 0.99
                out[over] = np.sign(out[over]) * (0.99 + 0.009 * np.tanh((np.abs(out[over]) - 0.99) * 20.0))
            continue

        if inst.auto_gain_match and cur_in_rms > 1e-4:
            out_rms = float(np.sqrt(np.mean(out ** 2))) + 1e-6
            ratio = (cur_in_rms + 1e-6) / out_rms
            comp_db = max(-12.0, min(12.0, 20.0 * math.log10(ratio)))
            out_peak = float(np.max(np.abs(out)))
            if out_peak > 1e-6:
                max_safe_peak = max(0.99, min(1.0, cur_in_peak))
                max_safe_db = 20.0 * math.log10(max_safe_peak / out_peak)
                comp_db = min(comp_db, max_safe_db)
            inst.compensation_gain_db = round(comp_db, 2)
            out = (out * (10.0 ** (comp_db / 20.0))).astype(np.float32)
        else:
            inst.compensation_gain_db = 0.0

    final_out = restore_stereo_shape(out, was_mono_1d)
    total_comp = round(float(sum(i.compensation_gain_db for i in chain if not i.bypassed)), 2)
    return final_out, total_comp
