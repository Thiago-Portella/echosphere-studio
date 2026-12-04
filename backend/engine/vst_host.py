# Role: service
"""Fachada de compatibilidade para o host headless de plugins VST/VST2/Nyquist/Nativos."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import numpy as np

from backend.engine.vst import (
    IMPORTED_PLUGIN_SPECS,
    NATIVE_CATALOG,
    NO_AUTO_GAIN_KEYS,
    PROPRIETARY_HOST_ONLY_DLL_KEYS,
    classify_parameter_category,
    create_plugin_instance,
    delay_line,
    get_imported_key,
    inspect_vst3_parameters,
    is_auto_gain_exempt,
    is_limiter_plugin,
    lin_norm,
    log_norm,
    make_plugin_param,
    map_params_to_vst2_norm,
    process_chain_with_auto_gain,
    process_single_plugin,
    resolve_local_dll_path,
    scan_available_plugins,
    try_native_dll,
)
from backend.engine.vst2_native_bridge import Vst2NativeBridge
from backend.engine.vst_dsp_fallbacks_policy import (
    apply_pitch_shift_preserve_duration,
    apply_sos_stereo,
    normalize_stereo_f32,
    restore_stereo_shape,
    safe_butter,
)
from backend.models.project import PluginInstance, PluginParameter

_PROPRIETARY_HOST_ONLY_DLL_KEYS = PROPRIETARY_HOST_ONLY_DLL_KEYS
_NO_AUTO_GAIN_KEYS = NO_AUTO_GAIN_KEYS
_log_norm = log_norm
_lin_norm = lin_norm
_param = make_plugin_param


class VstHostEngine:
    """
    Host Headless de Plugins VST/VST3, Nyquist (.ny) e Cadeia de Efeitos Nativos Acessível:
    - Escaneia plugins copiados para o workspace (assets/plugins e assets/plugins/nyquist)
      e fornece uma suíte completa de plugins nativos sempre disponíveis.
    - Classifica automaticamente qualquer parâmetro em 5 categorias semânticas:
      [Principais, Dinâmica, Frequências, Espaço, Saída/Mix] para evitar listas cegas no NVDA.
    - Aplica Auto-Gain Match (compensação automática de LUFS/RMS) para evitar distorção
      ou ilusão psicoacústica de volume ao ligar/desligar um efeito.
    """

    NATIVE_CATALOG: List[Dict[str, Any]] = NATIVE_CATALOG
    IMPORTED_PLUGIN_SPECS: Dict[str, Dict[str, Any]] = IMPORTED_PLUGIN_SPECS

    def __init__(self, sample_rate: int = 44100) -> None:
        self.sr = sample_rate
        self.discovered_vst3: List[Dict[str, Any]] = []
        self.vst2_bridge = Vst2NativeBridge(sample_rate=sample_rate)

    def scan_available_plugins(self, vst3_folders: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        return scan_available_plugins(self, vst3_folders=vst3_folders)

    def classify_parameter_category(self, param_name: str) -> str:
        return classify_parameter_category(param_name)

    def _get_imported_key(self, plugin_id: str) -> str:
        return get_imported_key(plugin_id)

    def _is_limiter_plugin(self, plugin_id: str) -> bool:
        return is_limiter_plugin(plugin_id)

    def _is_auto_gain_exempt(self, plugin_id: str) -> bool:
        return is_auto_gain_exempt(plugin_id)

    def create_plugin_instance(self, plugin_id: str) -> PluginInstance:
        return create_plugin_instance(self, plugin_id)

    def process_chain_with_auto_gain(
        self, audio: np.ndarray, chain: List[PluginInstance]
    ) -> Tuple[np.ndarray, float]:
        return process_chain_with_auto_gain(self, audio, chain)

    def _ensure_stereo(self, audio: np.ndarray) -> Tuple[np.ndarray, bool]:
        return normalize_stereo_f32(audio)

    def _restore_shape(self, stereo: np.ndarray, was_mono: bool) -> np.ndarray:
        return restore_stereo_shape(stereo, was_mono)

    def _delay_line(
        self, sig: np.ndarray, delay_ms: float, feedback: float = 0.0, wet: float = 0.3
    ) -> np.ndarray:
        return delay_line(self.sr, sig, delay_ms, feedback=feedback, wet=wet)

    def _pitch_resample(self, sig: np.ndarray, semitones: float) -> np.ndarray:
        return apply_pitch_shift_preserve_duration(sig, self.sr, semitones)

    def _safe_butter(self, n: int, Wn: Any, btype: str = "lowpass") -> np.ndarray:
        return safe_butter(self.sr, n, Wn, btype=btype)

    def _resolve_local_dll_path(self, inst: PluginInstance, key: str) -> Optional[Path]:
        return resolve_local_dll_path(self, inst, key)

    def _map_params_to_vst2_norm(
        self, key: str, p: Dict[str, float], raw_params: List[PluginParameter]
    ) -> List[float]:
        return map_params_to_vst2_norm(key, p, raw_params)

    def _try_native_dll(
        self, inst: PluginInstance, key: str, params: Dict[str, float], stereo: np.ndarray
    ) -> Optional[np.ndarray]:
        return try_native_dll(self, inst, key, params, stereo)

    def _process_single_plugin(self, audio: np.ndarray, inst: PluginInstance) -> np.ndarray:
        return process_single_plugin(self, audio, inst)

    def _inspect_vst3_parameters(
        self, vst3_path: Optional[str], plugin_id: Optional[str] = None
    ) -> List[PluginParameter]:
        return inspect_vst3_parameters(self, vst3_path, plugin_id=plugin_id)

    def _apply_sos(self, audio: np.ndarray, sos: np.ndarray) -> np.ndarray:
        if audio.ndim == 2 and audio.shape[1] >= 2:
            return apply_sos_stereo(audio, sos)
        stereo, was_mono = self._ensure_stereo(audio)
        out = apply_sos_stereo(stereo, sos)
        return self._restore_shape(out, was_mono)


__all__ = [
    "VstHostEngine",
    "_NO_AUTO_GAIN_KEYS",
    "_PROPRIETARY_HOST_ONLY_DLL_KEYS",
    "_lin_norm",
    "_log_norm",
    "_param",
]
