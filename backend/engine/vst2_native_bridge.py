# Role: adapter
"""Ponte Nativa C ABI (`VSTPluginMain` 64-bit via `ctypes`) para as 34 DLLs VST 2.4 em `assets/plugins/`.

Carrega e invoca `processReplacing` diretamente nas DLLs 64-bit locais (GVST e ReaPlugs)
em blocos seguros de memória float32, retornando `None` caso uma DLL específica exija host
GUI/REAPER proprietário para que o `VstHostEngine` use o fallback DSP IIR/Biquad transparente.
"""

from __future__ import annotations

import ctypes
from pathlib import Path
from typing import Dict, List, Optional
import numpy as np

# Opcodes padrão Steinberg VST 2.4
_EFF_OPEN = 0
_EFF_CLOSE = 1
_EFF_SET_SAMPLE_RATE = 10
_EFF_SET_BLOCK_SIZE = 11
_EFF_MAINS_CHANGED = 12
_AUDIO_MASTER_VERSION = 1

_VST_MAGIC = 0x56737450  # 'VstP'

# Callback host -> plugin (`audioMasterCallback`)
_AudioMasterCallback = ctypes.CFUNCTYPE(
    ctypes.c_ssize_t,
    ctypes.c_void_p,
    ctypes.c_int32,
    ctypes.c_int32,
    ctypes.c_ssize_t,
    ctypes.c_void_p,
    ctypes.c_float,
)


def _host_callback(
    _effect: int,
    opcode: int,
    _index: int,
    _value: int,
    _ptr: int,
    _opt: float,
) -> int:
    if opcode == _AUDIO_MASTER_VERSION:
        return 2400  # VST 2.4
    return 0


_GLOBAL_HOST_CB = _AudioMasterCallback(_host_callback)


class _AEffect(ctypes.Structure):
    """Estrutura C `AEffect` da especificação Steinberg VST 2.4 (64-bit Windows)."""

    _fields_ = [
        ("magic", ctypes.c_int32),
        ("dispatcher", ctypes.c_void_p),
        ("process", ctypes.c_void_p),
        ("setParameter", ctypes.c_void_p),
        ("getParameter", ctypes.c_void_p),
        ("numPrograms", ctypes.c_int32),
        ("numParams", ctypes.c_int32),
        ("numInputs", ctypes.c_int32),
        ("numOutputs", ctypes.c_int32),
        ("flags", ctypes.c_int32),
        ("resvd1", ctypes.c_ssize_t),
        ("resvd2", ctypes.c_ssize_t),
        ("initialDelay", ctypes.c_int32),
        ("realQualities", ctypes.c_int32),
        ("offQualities", ctypes.c_int32),
        ("ioRatio", ctypes.c_float),
        ("object", ctypes.c_void_p),
        ("user", ctypes.c_void_p),
        ("uniqueID", ctypes.c_int32),
        ("version", ctypes.c_int32),
        ("processReplacing", ctypes.c_void_p),
        ("processDoubleReplacing", ctypes.c_void_p),
    ]


_DispatcherProc = ctypes.CFUNCTYPE(
    ctypes.c_ssize_t,
    ctypes.POINTER(_AEffect),
    ctypes.c_int32,
    ctypes.c_int32,
    ctypes.c_ssize_t,
    ctypes.c_void_p,
    ctypes.c_float,
)

_SetParamProc = ctypes.CFUNCTYPE(
    None,
    ctypes.POINTER(_AEffect),
    ctypes.c_int32,
    ctypes.c_float,
)

_ProcessReplacingProc = ctypes.CFUNCTYPE(
    None,
    ctypes.POINTER(_AEffect),
    ctypes.POINTER(ctypes.POINTER(ctypes.c_float)),
    ctypes.POINTER(ctypes.POINTER(ctypes.c_float)),
    ctypes.c_int32,
)

_VstEntryProc = ctypes.CFUNCTYPE(ctypes.POINTER(_AEffect), _AudioMasterCallback)


class Vst2NativeBridge:
    """Adaptador C ABI para instanciar e processar áudio float32 em DLLs VST 2.4 64-bit."""

    def __init__(self, sample_rate: int = 44100, block_size: int = 2048) -> None:
        self.sr = int(sample_rate)
        self.block_size = max(256, int(block_size))
        self._loaded_dlls: Dict[str, ctypes.CDLL] = {}
        self._blacklist: set[str] = set()

    def _get_dll(self, dll_path: Path) -> Optional[ctypes.CDLL]:
        key = str(dll_path.resolve())
        if key in self._blacklist:
            return None
        if key not in self._loaded_dlls:
            try:
                self._loaded_dlls[key] = ctypes.CDLL(key)
            except Exception:
                self._blacklist.add(key)
                return None
        return self._loaded_dlls[key]

    def process_dll(
        self,
        dll_path: Path,
        audio: np.ndarray,
        normalized_params: Optional[List[float]] = None,
    ) -> Optional[np.ndarray]:
        """
        Processa um buffer estéreo float32 através de `VSTPluginMain` -> `processReplacing`.
        Retorna `None` caso a DLL não suporte processamento headless padrão.
        """
        if audio.size == 0 or not dll_path.exists():
            return None
        dll = self._get_dll(dll_path)
        if dll is None:
            return None

        entry_addr = getattr(dll, "VSTPluginMain", None) or getattr(dll, "main", None)
        if entry_addr is None:
            return None

        try:
            entry_fn = _VstEntryProc(ctypes.cast(entry_addr, ctypes.c_void_p).value)  # type: ignore[arg-type]
            aeffect_ptr = entry_fn(_GLOBAL_HOST_CB)
            if not aeffect_ptr:
                return None
            aeffect = aeffect_ptr.contents
            if aeffect.magic != _VST_MAGIC or not aeffect.dispatcher or not aeffect.processReplacing:
                return None
            if aeffect.numInputs < 1 or aeffect.numOutputs < 1:
                return None

            dispatcher = _DispatcherProc(aeffect.dispatcher)
            set_param = _SetParamProc(aeffect.setParameter) if aeffect.setParameter else None
            proc_rep = _ProcessReplacingProc(aeffect.processReplacing)

            stereo = (
                np.column_stack([audio, audio]).astype(np.float32)
                if audio.ndim == 1
                else audio[:, :2].astype(np.float32)
            )
            n_frames = stereo.shape[0]
            blk = min(max(256, n_frames), 8192)

            dispatcher(aeffect_ptr, _EFF_OPEN, 0, 0, None, 0.0)
            try:
                dispatcher(aeffect_ptr, _EFF_SET_SAMPLE_RATE, 0, 0, None, float(self.sr))
                dispatcher(aeffect_ptr, _EFF_SET_BLOCK_SIZE, 0, blk, None, 0.0)
                dispatcher(aeffect_ptr, _EFF_MAINS_CHANGED, 0, 1, None, 0.0)

                if set_param and normalized_params and aeffect.numParams > 0:
                    for idx, val in enumerate(normalized_params[: aeffect.numParams]):
                        clamped = max(0.0, min(1.0, float(val)))
                        set_param(aeffect_ptr, idx, clamped)

                in_ch = max(2, int(aeffect.numInputs))
                out_ch = max(2, int(aeffect.numOutputs))
                out_stereo = np.zeros_like(stereo, dtype=np.float32)

                pos = 0
                while pos < n_frames:
                    chunk_len = min(blk, n_frames - pos)
                    in_bufs = [np.zeros(chunk_len, dtype=np.float32) for _ in range(in_ch)]
                    in_bufs[0][:] = stereo[pos : pos + chunk_len, 0]
                    in_bufs[1][:] = stereo[pos : pos + chunk_len, 1]
                    out_bufs = [np.zeros(chunk_len, dtype=np.float32) for _ in range(out_ch)]

                    in_ptrs = (ctypes.POINTER(ctypes.c_float) * in_ch)(
                        *[b.ctypes.data_as(ctypes.POINTER(ctypes.c_float)) for b in in_bufs]
                    )
                    out_ptrs = (ctypes.POINTER(ctypes.c_float) * out_ch)(
                        *[b.ctypes.data_as(ctypes.POINTER(ctypes.c_float)) for b in out_bufs]
                    )
                    proc_rep(aeffect_ptr, in_ptrs, out_ptrs, chunk_len)
                    out_stereo[pos : pos + chunk_len, 0] = out_bufs[0]
                    out_stereo[pos : pos + chunk_len, 1] = out_bufs[1] if out_ch > 1 else out_bufs[0]
                    pos += chunk_len

                return np.nan_to_num(out_stereo, nan=0.0, posinf=0.98, neginf=-0.98).astype(np.float32)
            finally:
                try:
                    dispatcher(aeffect_ptr, _EFF_MAINS_CHANGED, 0, 0, None, 0.0)
                finally:
                    dispatcher(aeffect_ptr, _EFF_CLOSE, 0, 0, None, 0.0)
        except Exception:
            self._blacklist.add(str(dll_path.resolve()))
            return None
