# Role: service
"""Cache granular de sub-mixagem por Cena (`SceneMixCache`).

Permite que episódios longos (30–60+ min) re-renderizem apenas a cena que sofreu edição,
reutilizando os barramentos (`voice_bus`, `sfx_bus`, `amb_bus`, `music_bus`) das demais cenas.
"""

from __future__ import annotations

import hashlib
import json
from collections import OrderedDict
from dataclasses import dataclass
import threading
from typing import Any, Optional, Tuple
import numpy as np

from backend.models.project import ProjectModel, Scene


DEFAULT_MAX_SCENE_CACHE_BYTES: int = 256 * 1024 * 1024  # 256 MB


@dataclass
class CachedSceneMix:
    signature: str
    voice_bus: np.ndarray
    sfx_bus: np.ndarray
    amb_bus: np.ndarray
    music_bus: np.ndarray
    start_sample: int = 0
    sfx_sidechain_bus: Optional[np.ndarray] = None
    max_sidechain_duck_db: float = 0.0
    nbytes: int = 0


class SceneMixCache:
    """Gerencia os sub-buffers locais por `scene_id` com teto LRU em memória e invalidação por hash."""

    def __init__(self, max_scenes: int = 32, max_bytes: int = DEFAULT_MAX_SCENE_CACHE_BYTES) -> None:
        self.max_scenes = max(2, int(max_scenes))
        self.max_bytes = max(1024, int(max_bytes))
        self._entries: OrderedDict[str, CachedSceneMix] = OrderedDict()
        self._current_bytes: int = 0
        self._lock = threading.RLock()

    @property
    def current_bytes(self) -> int:
        with self._lock:
            return self._current_bytes

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._current_bytes = 0

    def invalidate_scene(self, scene_id: str) -> None:
        with self._lock:
            old = self._entries.pop(scene_id, None)
            if old is not None:
                self._current_bytes = max(0, self._current_bytes - int(old.nbytes))

    def compute_scene_signature(self, project: ProjectModel, scene: Scene) -> str:
        """Gera uma assinatura determinística do estado acústico de uma cena e do elenco associado."""
        cast_snapshot = {}
        for spk, member in (project.voice_cast or {}).items():
            prof = getattr(member, "voice_profile", None) or {}
            cast_snapshot[spk] = {
                "gain_db": member.gain_db,
                "pan": member.pan,
                "spatial": str(member.spatial_preset),
                "breath_hygiene": prof.get("breath_hygiene_mode") if isinstance(prof, dict) else None,
                "fx": [p.model_dump() for p in getattr(member, "fx_chain", [])],
            }

        lines_payload = []
        for ln in scene.lines:
            lines_payload.append({
                "id": ln.id,
                "spk": ln.speaker,
                "start": ln.start_ms,
                "end": ln.end_ms,
                "audio": ln.audio_path,
                "active_trk": getattr(ln, "active_track_id", None),
                "multi_trk": bool(getattr(ln, "is_multi_track", False)),
                "take_mode": getattr(ln, "take_mode_explicit", None),
                "chorus": getattr(ln, "chorus_alignment_mode", None),
                "sp_exp": bool(getattr(ln, "spatial_explicitly_set", False)),
                "fx_exp": bool(getattr(ln, "fx_explicitly_set", False)),
                "gain": ln.gain_db,
                "pan": ln.pan,
                "muted": getattr(ln, "muted", False),
                "hygiene": getattr(ln, "hygiene_mode", "INHERIT"),
                "speed": getattr(ln, "speed_override", None),
                "spatial": str(ln.spatial_preset),
                "fx": [p.model_dump() for p in getattr(ln, "fx_chain", [])],
                "tracks": [
                    {
                        "id": t.id,
                        "en": t.enabled,
                        "src_type": getattr(t, "source_type", None),
                        "path": t.audio_file_path,
                        "vol": t.volume,
                        "gain": t.gain_db,
                        "pan": t.pan,
                        "spatial": str(getattr(t, "spatial_preset", "CENTER_CLOSE")),
                        "sp_exp": bool(getattr(t, "spatial_explicitly_set", False)),
                        "fx_exp": bool(getattr(t, "fx_explicitly_set", False)),
                        "off": t.time_offset_ms,
                        "fx": [p.model_dump() for p in getattr(t, "fx_chain", [])],
                    }
                    for t in getattr(ln, "voice_tracks", [])
                ],
            })

        evts_payload = [e.model_dump() for e in scene.scene_events]
        raw_reverb = getattr(scene, "reverb_wet_pct", None)
        raw_spill = getattr(scene, "spillover_tail_ms", None)
        payload: Any = {
            "scene_id": scene.id,
            "env": getattr(scene, "environment_preset", "Quarto Neutro"),
            "xfade": getattr(scene, "crossfade_ms", 1200),
            "reverb_wet": 18.0 if raw_reverb is None else float(raw_reverb),
            "custom_ir": getattr(scene, "custom_ir_path", None),
            "spillover": 800 if raw_spill is None else int(raw_spill),
            "intro_pre": int(getattr(scene, "intro_preroll_ms", 0) or 0),
            "outro_post": int(getattr(scene, "outro_postroll_ms", 0) or 0),
            "music_bridge": bool(getattr(scene, "music_bridge", False)),
            "room_tone": getattr(project.settings, "auto_room_tone_enabled", True),
            "default_hygiene": getattr(project.settings, "default_hygiene_mode", "SMOOTH"),
            "cast": cast_snapshot,
            "lines": lines_payload,
            "events": evts_payload,
        }
        raw = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def get_entry(self, scene_id: str, expected_signature: str) -> Optional[CachedSceneMix]:
        with self._lock:
            entry = self._entries.get(scene_id)
            if entry is None or entry.signature != expected_signature:
                return None
            self._entries.move_to_end(scene_id)
            return CachedSceneMix(
                signature=entry.signature,
                start_sample=int(entry.start_sample),
                voice_bus=entry.voice_bus.copy(),
                sfx_bus=entry.sfx_bus.copy(),
                amb_bus=entry.amb_bus.copy(),
                music_bus=entry.music_bus.copy(),
                sfx_sidechain_bus=entry.sfx_sidechain_bus.copy() if entry.sfx_sidechain_bus is not None else None,
                max_sidechain_duck_db=float(entry.max_sidechain_duck_db),
                nbytes=int(entry.nbytes),
            )

    def get(
        self, scene_id: str, expected_signature: str
    ) -> Optional[Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]]:
        entry = self.get_entry(scene_id, expected_signature)
        if entry is None:
            return None
        return entry.voice_bus, entry.sfx_bus, entry.amb_bus, entry.music_bus

    def put(
        self,
        scene_id: str,
        signature: str,
        voice_bus: np.ndarray,
        sfx_bus: np.ndarray,
        amb_bus: np.ndarray,
        music_bus: np.ndarray,
        start_sample: int = 0,
        sfx_sidechain_bus: Optional[np.ndarray] = None,
        max_sidechain_duck_db: float = 0.0,
    ) -> None:
        v_cp = np.ascontiguousarray(voice_bus, dtype=np.float32)
        s_cp = np.ascontiguousarray(sfx_bus, dtype=np.float32)
        a_cp = np.ascontiguousarray(amb_bus, dtype=np.float32)
        m_cp = np.ascontiguousarray(music_bus, dtype=np.float32)
        sc_cp = np.ascontiguousarray(sfx_sidechain_bus, dtype=np.float32) if sfx_sidechain_bus is not None else None
        entry_bytes = int(v_cp.nbytes + s_cp.nbytes + a_cp.nbytes + m_cp.nbytes + (sc_cp.nbytes if sc_cp is not None else 0))

        with self._lock:
            old = self._entries.pop(scene_id, None)
            if old is not None:
                self._current_bytes = max(0, self._current_bytes - int(old.nbytes))
            if entry_bytes > self.max_bytes:
                return
            while self._entries and (
                len(self._entries) >= self.max_scenes or (self._current_bytes + entry_bytes > self.max_bytes)
            ):
                _, evicted = self._entries.popitem(last=False)
                self._current_bytes = max(0, self._current_bytes - int(evicted.nbytes))
            self._entries[scene_id] = CachedSceneMix(
                signature=signature,
                start_sample=max(0, int(start_sample)),
                voice_bus=v_cp,
                sfx_bus=s_cp,
                amb_bus=a_cp,
                music_bus=m_cp,
                sfx_sidechain_bus=sc_cp,
                max_sidechain_duck_db=float(max_sidechain_duck_db),
                nbytes=entry_bytes,
            )
            self._current_bytes += entry_bytes
