# Role: adapter
"""Ponte Nativa C ABI (`VSTPluginMain` 64-bit via `ctypes`) para as DLLs VST 2.4 em `assets/plugins/`.

Carrega e invoca `processReplacing` nas DLLs 64-bit locais com trava thread-safe (`RLock`),
espelhamento automático de saída mono (`numOutputs == 1`), compensação de latência (`initialDelay` / PDC)
e retorno `None` seguro para DLLs que exijam host proprietário/GUI, permitindo fallback DSP transparente.
"""

from __future__ import annotations

import ctypes
import logging
import threading
from pathlib import Path
from typing import Dict, List, Optional
import numpy as np

_LOGGER = logging.getLogger(__name__)
_EFF_OPEN, _EFF_CLOSE = 0, 1
_EFF_SET_SAMPLE_RATE, _EFF_SET_BLOCK_SIZE, _EFF_MAINS_CHANGED = 10, 11, 12
_AUDIO_MASTER_VERSION, _AUDIO_MASTER_GET_SAMPLE_RATE, _AUDIO_MASTER_GET_BLOCK_SIZE = 1, 16, 17
_AUDIO_MASTER_GET_PROCESS_LEVEL, _AUDIO_MASTER_GET_VENDOR, _AUDIO_MASTER_GET_PRODUCT = 23, 32, 33
_AUDIO_MASTER_GET_VENDOR_VER, _AUDIO_MASTER_CAN_DO, _AUDIO_MASTER_GET_LANGUAGE = 34, 37, 38
_VST_MAGIC = 0x56737450  # 'VstP'
_SUPPORTED_CANDO = {
    "supplyIdle", "sendVstEvents", "sendVstMidiEvent",
    "receiveVstEvents", "receiveVstMidiEvent", "sendVstTimeInfo",
    "offline", "asyncProcessing",
}
_CB_CTX = threading.local()

_AudioMasterCallback = ctypes.CFUNCTYPE(
    ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_int32, ctypes.c_int32,
    ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_float,
)


def _write_cstr(ptr: Optional[int], text: bytes, limit: int = 64) -> int:
    if not ptr:
        return 0
    payload = text[: max(1, limit - 1)] + b"\x00"
    ctypes.memmove(ptr, payload, len(payload))
    return 1


def _host_callback(
    _effect: Optional[int], opcode: int, _index: int, _value: int, ptr: Optional[int], _opt: float
) -> int:
    if opcode == _AUDIO_MASTER_VERSION:
        return 2400
    if opcode == _AUDIO_MASTER_GET_SAMPLE_RATE:
        return int(getattr(_CB_CTX, "sr", 44100))
    if opcode == _AUDIO_MASTER_GET_BLOCK_SIZE:
        return int(getattr(_CB_CTX, "block_size", 2048))
    if opcode == _AUDIO_MASTER_GET_PROCESS_LEVEL or opcode == _AUDIO_MASTER_GET_LANGUAGE:
        return 1
    if opcode == _AUDIO_MASTER_GET_VENDOR:
        return _write_cstr(ptr, b"Echosphere")
    if opcode == _AUDIO_MASTER_GET_PRODUCT:
        return _write_cstr(ptr, b"Echosphere Studio")
    if opcode == _AUDIO_MASTER_GET_VENDOR_VER:
        return 1000
    if opcode == _AUDIO_MASTER_CAN_DO and ptr:
        try:
            cap = ctypes.string_at(ptr, 128).split(b"\x00", 1)[0].decode("ascii", "ignore")
            return 1 if cap in _SUPPORTED_CANDO else 0
        except Exception as exc:
            _LOGGER.debug("Falha ao decodificar capability canDo da DLL VST2: %s", exc)
            return 0
    return 0


_GLOBAL_HOST_CB = _AudioMasterCallback(_host_callback)


class _AEffect(ctypes.Structure):
    """Estrutura C `AEffect` da especificação Steinberg VST 2.4 (64-bit Windows)."""

    _fields_ = [
        ("magic", ctypes.c_int32), ("dispatcher", ctypes.c_void_p),
        ("process", ctypes.c_void_p), ("setParameter", ctypes.c_void_p),
        ("getParameter", ctypes.c_void_p), ("numPrograms", ctypes.c_int32),
        ("numParams", ctypes.c_int32), ("numInputs", ctypes.c_int32),
        ("numOutputs", ctypes.c_int32), ("flags", ctypes.c_int32),
        ("resvd1", ctypes.c_ssize_t), ("resvd2", ctypes.c_ssize_t),
        ("initialDelay", ctypes.c_int32), ("realQualities", ctypes.c_int32),
        ("offQualities", ctypes.c_int32), ("ioRatio", ctypes.c_float),
        ("object", ctypes.c_void_p), ("user", ctypes.c_void_p),
        ("uniqueID", ctypes.c_int32), ("version", ctypes.c_int32),
        ("processReplacing", ctypes.c_void_p), ("processDoubleReplacing", ctypes.c_void_p),
    ]


_DispatcherProc = ctypes.CFUNCTYPE(
    ctypes.c_ssize_t, ctypes.POINTER(_AEffect), ctypes.c_int32, ctypes.c_int32,
    ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_float,
)
_SetParamProc = ctypes.CFUNCTYPE(None, ctypes.POINTER(_AEffect), ctypes.c_int32, ctypes.c_float)
_ProcessReplacingProc = ctypes.CFUNCTYPE(
    None, ctypes.POINTER(_AEffect), ctypes.POINTER(ctypes.POINTER(ctypes.c_float)),
    ctypes.POINTER(ctypes.POINTER(ctypes.c_float)), ctypes.c_int32,
)
_VstEntryProc = ctypes.CFUNCTYPE(ctypes.POINTER(_AEffect), _AudioMasterCallback)


def _normalize_stereo_f32(audio: np.ndarray) -> np.ndarray:
    clean = np.nan_to_num(np.asarray(audio, dtype=np.float32), nan=0.0, posinf=1.0, neginf=-1.0)
    if clean.ndim == 1:
        return np.column_stack([clean, clean]).astype(np.float32)
    if clean.ndim > 2:
        clean = clean.reshape(clean.shape[0], -1)
    ch = clean.shape[1]
    if ch == 0:
        return np.zeros((clean.shape[0], 2), dtype=np.float32)
    if ch == 1:
        return np.column_stack([clean[:, 0], clean[:, 0]]).astype(np.float32)
    if ch == 2:
        return clean.astype(np.float32)
    return np.column_stack([
        np.mean(clean[:, 0::2], axis=1, dtype=np.float32),
        np.mean(clean[:, 1::2], axis=1, dtype=np.float32),
    ]).astype(np.float32)


class Vst2NativeBridge:
    """Adaptador C ABI thread-safe para instanciar e processar áudio float32 em DLLs VST 2.4 64-bit."""

    def __init__(self, sample_rate: int = 44100, block_size: int = 2048) -> None:
        self.sr = max(8000, int(sample_rate))
        self.block_size = max(256, int(block_size))
        self._lock = threading.RLock()
        self._loaded_dlls: Dict[str, ctypes.CDLL] = {}
        self._blacklist: set[str] = set()

    def is_blacklisted(self, dll_path: Path) -> bool:
        with self._lock:
            return str(dll_path.resolve()) in self._blacklist

    def _get_dll(self, dll_path: Path) -> Optional[ctypes.CDLL]:
        key = str(dll_path.resolve())
        with self._lock:
            if key in self._blacklist:
                return None
            if key not in self._loaded_dlls:
                try:
                    self._loaded_dlls[key] = ctypes.CDLL(key)
                except Exception as exc:
                    _LOGGER.debug("DLL VST2 indisponível (%s), movendo para fallback: %s", dll_path.name, exc)
                    self._blacklist.add(key)
                    return None
            return self._loaded_dlls[key]

    def process_dll(
        self, dll_path: Path, audio: np.ndarray, normalized_params: Optional[List[float]] = None
    ) -> Optional[np.ndarray]:
        """Processa buffer float32 via `VSTPluginMain` -> `processReplacing` com PDC e proteção mono."""
        if audio is None or audio.size == 0 or not dll_path.exists():
            return None
        key = str(dll_path.resolve())
        with self._lock:
            dll = self._get_dll(dll_path)
            entry_addr = (getattr(dll, "VSTPluginMain", None) or getattr(dll, "main", None)) if dll else None
            if entry_addr is None:
                self._blacklist.add(key)
                return None

            stereo = _normalize_stereo_f32(audio)
            n_frames = stereo.shape[0]
            blk = min(max(256, n_frames), self.block_size)
            prev_sr, prev_blk = getattr(_CB_CTX, "sr", None), getattr(_CB_CTX, "block_size", None)
            _CB_CTX.sr, _CB_CTX.block_size = self.sr, blk
            try:
                entry_ptr = ctypes.cast(entry_addr, ctypes.c_void_p).value
                if not entry_ptr:
                    self._blacklist.add(key)
                    return None
                entry_fn = _VstEntryProc(int(entry_ptr))
                aeffect_ptr = entry_fn(_GLOBAL_HOST_CB)
                if not aeffect_ptr:
                    self._blacklist.add(key)
                    return None
                ae = aeffect_ptr.contents
                if ae.magic != _VST_MAGIC or not ae.dispatcher:
                    self._blacklist.add(key)
                    return None
                if not ae.processReplacing:
                    _DispatcherProc(ae.dispatcher)(aeffect_ptr, _EFF_CLOSE, 0, 0, None, 0.0)
                    self._blacklist.add(key)
                    return None
                rep_in, rep_out = int(ae.numInputs), int(ae.numOutputs)
                if rep_in < 1 or rep_out < 1:
                    _DispatcherProc(ae.dispatcher)(aeffect_ptr, _EFF_CLOSE, 0, 0, None, 0.0)
                    self._blacklist.add(key)
                    return None

                disp = _DispatcherProc(ae.dispatcher)
                set_param = _SetParamProc(ae.setParameter) if ae.setParameter else None
                proc_rep = _ProcessReplacingProc(ae.processReplacing)
                disp(aeffect_ptr, _EFF_OPEN, 0, 0, None, 0.0)
                try:
                    disp(aeffect_ptr, _EFF_SET_SAMPLE_RATE, 0, 0, None, float(self.sr))
                    disp(aeffect_ptr, _EFF_SET_BLOCK_SIZE, 0, blk, None, 0.0)
                    disp(aeffect_ptr, _EFF_MAINS_CHANGED, 0, 1, None, 0.0)
                    if set_param and normalized_params and ae.numParams > 0:
                        for idx, val in enumerate(normalized_params[: ae.numParams]):
                            set_param(aeffect_ptr, idx, max(0.0, min(1.0, float(val))))

                    pdc = max(0, min(int(ae.initialDelay), max(65536, n_frames)))
                    padded = np.vstack([stereo, np.zeros((pdc, 2), dtype=np.float32)]) if pdc > 0 else stereo
                    total_len = padded.shape[0]
                    out_full = np.zeros((total_len, 2), dtype=np.float32)
                    in_ch, out_ch = max(2, rep_in), max(2, rep_out)

                    pos = 0
                    while pos < total_len:
                        clen = min(blk, total_len - pos)
                        in_bufs = [np.zeros(clen, dtype=np.float32) for _ in range(in_ch)]
                        if rep_in == 1:
                            in_bufs[0][:] = 0.5 * (padded[pos : pos + clen, 0] + padded[pos : pos + clen, 1])
                        else:
                            in_bufs[0][:] = padded[pos : pos + clen, 0]
                            in_bufs[1][:] = padded[pos : pos + clen, 1]
                        out_bufs = [np.zeros(clen, dtype=np.float32) for _ in range(out_ch)]
                        in_ptrs = (ctypes.POINTER(ctypes.c_float) * in_ch)(*[b.ctypes.data_as(ctypes.POINTER(ctypes.c_float)) for b in in_bufs])
                        out_ptrs = (ctypes.POINTER(ctypes.c_float) * out_ch)(*[b.ctypes.data_as(ctypes.POINTER(ctypes.c_float)) for b in out_bufs])
                        proc_rep(aeffect_ptr, in_ptrs, out_ptrs, clen)
                        out_full[pos : pos + clen, 0] = out_bufs[0]
                        out_full[pos : pos + clen, 1] = out_bufs[1] if rep_out > 1 else out_bufs[0]
                        pos += clen

                    out_slice = out_full[pdc : pdc + n_frames] if pdc > 0 else out_full
                    return np.nan_to_num(out_slice, nan=0.0, posinf=0.98, neginf=-0.98).astype(np.float32)
                finally:
                    try:
                        disp(aeffect_ptr, _EFF_MAINS_CHANGED, 0, 0, None, 0.0)
                    finally:
                        disp(aeffect_ptr, _EFF_CLOSE, 0, 0, None, 0.0)
            except Exception as exc:
                _LOGGER.debug("Falha ao processar DLL VST2 '%s', ativando fallback: %s", dll_path.name, exc)
                self._blacklist.add(key)
                return None
            finally:
                _CB_CTX.sr = 44100 if prev_sr is None else prev_sr
                _CB_CTX.block_size = 2048 if prev_blk is None else prev_blk