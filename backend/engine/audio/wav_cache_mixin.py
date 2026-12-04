# Role: service
"""Mixin de serviço para cache LRU em RAM, resolução de takes e busca na timeline."""

from pathlib import Path
import shutil
from typing import Optional, Tuple
import numpy as np

from backend.engine.audio.timeline_ripple_policy import (
    find_line_by_id as _find_line_by_id_policy,
    find_word_by_id as _find_word_by_id_policy,
)
from backend.engine.scene_bus_render_service import ensure_stereo_f32
from backend.models.project import DialogueLine, ProjectModel, Scene, WordToken


class WavCacheMixin:
    """Gerencia invalidação de mixagem, leitura em cache RAM e localização de falas/palavras."""

    def invalidate_mix_cache(self) -> None:
        self._mix_dirty = True
        self._scene_mix_cache.clear()

    def _resolve_existing_audio_path(self, path_str: str) -> Optional[str]:
        if not path_str:
            return None
        if path_str in self._wav_ram_cache:
            return path_str
        p = Path(path_str)
        if not p.is_absolute():
            p = self.base_dir / p
        if not p.exists():
            mirror = self.base_dir / "assets" / "elevenlabs_cache" / "takes" / p.name
            if mirror.exists():
                try:
                    p.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(str(mirror), str(p))
                except Exception as _exc:
                    _ = _exc
                    p = mirror
            else:
                return None
        return str(p.resolve())

    def _load_wav_cached(self, path_str: str) -> Optional[np.ndarray]:
        if not path_str:
            return None
        cached = self._wav_ram_cache.get(path_str)
        if cached is not None:
            return ensure_stereo_f32(cached)
        canonical_key = self._resolve_existing_audio_path(path_str)
        if not canonical_key:
            return None
        cached = self._wav_ram_cache.get(canonical_key)
        if cached is not None:
            return ensure_stereo_f32(cached)
        stereo = self._wav_ram_cache.load(canonical_key)
        return ensure_stereo_f32(stereo) if stereo is not None else None

    def _load_wav_readonly(self, path_str: str) -> Optional[np.ndarray]:
        if not path_str:
            return None
        cached = self._wav_ram_cache.get_readonly(path_str)
        if cached is not None:
            return cached
        canonical_key = self._resolve_existing_audio_path(path_str)
        if not canonical_key:
            return None
        return self._wav_ram_cache.load_readonly(canonical_key)

    def _get_wav_duration_samples(self, path_str: str) -> int:
        if not path_str:
            return 0
        if path_str in self._wav_ram_cache:
            return self._wav_ram_cache.get_duration_samples(path_str)
        canonical_key = self._resolve_existing_audio_path(path_str)
        return self._wav_ram_cache.get_duration_samples(canonical_key) if canonical_key else 0

    def _invalidate_wav_cache(self, path_str: Optional[str]) -> None:
        if not path_str:
            return
        try:
            p = Path(path_str)
            if not p.is_absolute():
                p = self.base_dir / p
            resolved = str(p.resolve())
            self._wav_ram_cache.pop(resolved, None)
            self._wav_ram_cache.pop(path_str, None)
        except Exception as _exc:
            _ = _exc
            self._wav_ram_cache.pop(path_str, None)

    def find_word_by_id(
        self, project: ProjectModel, word_id: Optional[str],
    ) -> Tuple[Optional[Scene], Optional[DialogueLine], Optional[WordToken]]:
        return _find_word_by_id_policy(project, word_id)

    def find_line_by_id(
        self, project: ProjectModel, line_id: Optional[str],
    ) -> Tuple[Optional[Scene], Optional[DialogueLine]]:
        return _find_line_by_id_policy(project, line_id)
