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


@dataclass
class CachedSceneMix:
    signature: str
    voice_bus: np.ndarray
    sfx_bus: np.ndarray
    amb_bus: np.ndarray
    music_bus: np.ndarray


class SceneMixCache:
    """Gerencia os sub-buffers renderizados por `scene_id` com invalidação automática por hash."""

    def __init__(self, max_scenes: int = 32) -> None:
        self.max_scenes = max(2, int(max_scenes))
        self._entries: OrderedDict[str, CachedSceneMix] = OrderedDict()
        self._lock = threading.RLock()

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def invalidate_scene(self, scene_id: str) -> None:
        with self._lock:
            self._entries.pop(scene_id, None)

    def compute_scene_signature(self, project: ProjectModel, scene: Scene) -> str:
        """Gera uma assinatura determinística do estado acústico de uma cena e do elenco associado."""
        cast_snapshot = {}
        for spk, member in (project.voice_cast or {}).items():
            cast_snapshot[spk] = {
                "gain_db": member.gain_db,
                "pan": member.pan,
                "spatial": str(member.spatial_preset),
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
        payload: Any = {
            "scene_id": scene.id,
            "env": getattr(scene, "environment_preset", "Quarto Neutro"),
            "xfade": getattr(scene, "crossfade_ms", 1200),
            "room_tone": getattr(project.settings, "auto_room_tone_enabled", True),
            "cast": cast_snapshot,
            "lines": lines_payload,
            "events": evts_payload,
        }
        raw = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def get(
        self, scene_id: str, expected_signature: str
    ) -> Optional[Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]]:
        with self._lock:
            entry = self._entries.get(scene_id)
            if entry is None or entry.signature != expected_signature:
                return None
            self._entries.move_to_end(scene_id)
            return entry.voice_bus.copy(), entry.sfx_bus.copy(), entry.amb_bus.copy(), entry.music_bus.copy()

    def put(
        self,
        scene_id: str,
        signature: str,
        voice_bus: np.ndarray,
        sfx_bus: np.ndarray,
        amb_bus: np.ndarray,
        music_bus: np.ndarray,
    ) -> None:
        with self._lock:
            if scene_id in self._entries:
                self._entries.pop(scene_id, None)
            while len(self._entries) >= self.max_scenes:
                self._entries.popitem(last=False)
            self._entries[scene_id] = CachedSceneMix(
                signature=signature,
                voice_bus=voice_bus.copy(),
                sfx_bus=sfx_bus.copy(),
                amb_bus=amb_bus.copy(),
                music_bus=music_bus.copy(),
            )
