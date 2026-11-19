# Role: adapter
"""Cache LRU em RAM para buffers de áudio WAV com teto em bytes (padrão 512 MB).

Responsabilidades:
- Compatível com a interface de dicionário (`cache[key]`, `cache.get()`, `cache.pop()`, `cache.clear()`, `in`)
  para substituição transparente de `_wav_ram_cache` no `AudioEngine`.
- Converte automaticamente arquivos mono para estéreo (2 canais) e aplica resample para `target_sr`.
- Evita exaustão de RAM ao navegar por bibliotecas com dezenas de milhares de arquivos de áudio.
"""

from __future__ import annotations

import logging
import threading
from collections import OrderedDict
from fractions import Fraction
import math
from pathlib import Path
from typing import Iterator, Optional
import numpy as np
import soundfile as sf
from scipy import signal

_LOGGER = logging.getLogger(__name__)
DEFAULT_MAX_RAM_BYTES: int = 512 * 1024 * 1024  # 512 MB


class LruWavCache:
    """Cache LRU thread-safe limitado por bytes para arrays `np.ndarray` float32 estéreos."""

    def __init__(self, target_sr: int = 44100, max_bytes: int = DEFAULT_MAX_RAM_BYTES) -> None:
        self.target_sr = int(target_sr)
        self.max_bytes = max(64 * 1024, int(max_bytes))
        self._store: OrderedDict[str, np.ndarray] = OrderedDict()
        self._current_bytes: int = 0
        self._lock = threading.RLock()

    @property
    def current_bytes(self) -> int:
        with self._lock:
            return self._current_bytes

    def __len__(self) -> int:
        with self._lock:
            return len(self._store)

    def __contains__(self, key: object) -> bool:
        if not isinstance(key, str):
            return False
        with self._lock:
            return key in self._store

    def __iter__(self) -> Iterator[str]:
        with self._lock:
            return iter(list(self._store.keys()))

    def get(self, key: str, default: Optional[np.ndarray] = None) -> Optional[np.ndarray]:
        with self._lock:
            if key not in self._store:
                return default
            self._store.move_to_end(key)
            return self._store[key].copy()

    def __getitem__(self, key: str) -> np.ndarray:
        with self._lock:
            val = self._store[key]
            self._store.move_to_end(key)
            return val.copy()

    def __setitem__(self, key: str, value: np.ndarray) -> None:
        self.put(key, value)

    def __delitem__(self, key: str) -> None:
        self.pop(key, None)

    def _store_sanitized(self, key: str, arr: np.ndarray) -> None:
        item_bytes = int(arr.nbytes)
        with self._lock:
            if key in self._store:
                old = self._store.pop(key)
                self._current_bytes -= int(old.nbytes)
            # Se um único arquivo exceder o limite, ainda pode ficar isolado se maior que max_bytes?
            # Evicta entradas antigas até caber ou esvaziar
            while self._store and (self._current_bytes + item_bytes > self.max_bytes):
                _, evicted = self._store.popitem(last=False)
                self._current_bytes -= int(evicted.nbytes)
            self._store[key] = arr
            self._current_bytes = max(0, self._current_bytes + item_bytes)

    def put(self, key: str, value: np.ndarray) -> None:
        if not isinstance(value, np.ndarray):
            return
        arr = np.ascontiguousarray(np.nan_to_num(value, copy=True, nan=0.0, posinf=1.0, neginf=-1.0), dtype=np.float32)
        self._store_sanitized(key, arr)

    def pop(self, key: str, default: Optional[np.ndarray] = None) -> Optional[np.ndarray]:
        with self._lock:
            if key not in self._store:
                return default
            val = self._store.pop(key)
            self._current_bytes = max(0, self._current_bytes - int(val.nbytes))
            return val

    def clear(self) -> None:
        with self._lock:
            self._store.clear()
            self._current_bytes = 0

    def load(self, path_str: Optional[str]) -> Optional[np.ndarray]:
        """Carrega do cache LRU ou lê do disco convertendo para float32 estéreo em `target_sr`."""
        if not path_str:
            return None
        cached = self.get(path_str)
        if cached is not None:
            return cached

        p = Path(path_str)
        if not p.exists():
            return None
        try:
            sig, sr = sf.read(str(p), dtype="float32", always_2d=True)
            if sig.ndim == 1:
                sig = np.column_stack([sig, sig])
            elif sig.shape[1] == 1:
                sig = np.column_stack([sig[:, 0], sig[:, 0]])
            elif sig.shape[1] > 2:
                sig = sig[:, :2]
            if sr != self.target_sr and sr > 0 and sig.shape[0] > 0:
                in_sr = int(sr)
                g = math.gcd(self.target_sr, in_sr)
                up = self.target_sr // g
                down = in_sr // g
                if max(up, down) > 2048:
                    frac = Fraction(self.target_sr, in_sr).limit_denominator(1024)
                    up, down = frac.numerator, frac.denominator
                if up != down:
                    sig = signal.resample_poly(sig, up, down, axis=0).astype(np.float32)
            stereo = np.ascontiguousarray(
                np.nan_to_num(sig, copy=False, nan=0.0, posinf=1.0, neginf=-1.0),
                dtype=np.float32,
            )
            self._store_sanitized(path_str, stereo)
            return stereo.copy()
        except Exception as exc:
            _LOGGER.debug("Falha ao carregar áudio para cache LRU '%s': %s", path_str, exc)
            return None
