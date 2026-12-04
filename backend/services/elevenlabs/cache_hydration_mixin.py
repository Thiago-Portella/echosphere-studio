# Role: service
"""Mixin de hidratação automática de falas a partir do cache neural ElevenLabs em disco/SQLite."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.models.project import ProjectModel
from backend.services.editor_comments import strip_editor_comments


def _is_protected_audio_path(
    base_dir: Path,
    cache_dir: Path,
    raw_p: Optional[str],
    gen_src: str,
) -> bool:
    raw_s = str(raw_p or "").strip()
    if not raw_s:
        return False
    norm_s = raw_s.replace("\\", "/").lower()
    if "/assets/audio/" in norm_s or norm_s.startswith("assets/audio/"):
        return True
    if gen_src == "DEMO_SYNTH" and (
        "/assets/demo_story/" in norm_s or norm_s.startswith("assets/demo_story/")
    ):
        return False
    p = Path(raw_s)
    resolved = p if p.is_absolute() else (base_dir / p)
    if resolved.name.startswith("offline_") and resolved.resolve().parent == cache_dir.resolve():
        return False
    return resolved.exists()


def _find_matching_cache_entry(
    line_text: str,
    spk: str,
    expected_voice_id: str,
    cached_entries: List[Tuple[float, Path, Dict[str, Any]]],
) -> Optional[Tuple[Path, Dict[str, Any]]]:
    clean_spoken = strip_editor_comments(line_text or "")
    norm_line_text = " ".join(re.sub(r"\[[^\]]*\]", " ", clean_spoken).split()).strip().lower()
    if not norm_line_text:
        return None
    for _, wav_path, meta in cached_entries:
        cached_spoken = strip_editor_comments(
            " ".join(str(w.get("text", "")) for w in meta.get("words", []))
        )
        cached_text = " ".join(re.sub(r"\[[^\]]*\]", " ", cached_spoken).split()).strip().lower()
        if cached_text != norm_line_text:
            continue
        meta_voice_id = str(meta.get("voice_id") or "").strip()
        meta_spk = str(meta.get("speaker") or "").strip().upper()
        if (expected_voice_id and meta_voice_id and meta_voice_id != expected_voice_id) or (
            not expected_voice_id and meta_spk and meta_spk != spk
        ):
            continue
        return wav_path, meta
    return None


class CacheHydrationMixin:
    """Hidrata áudios e alinhamentos de falas usando takes neurais salvos em cache sem créditos."""

    def hydrate_project_from_cache(self, project: ProjectModel) -> int:
        """Verifica takes neurais já presentes em cache/SQLite e os vincula ao roteiro."""
        for meta_path in list(self.cache_dir.glob("*.json")):
            self._load_cache_meta_by_key(meta_path.stem, meta_path)

        cached_entries: List[Tuple[float, Path, Dict[str, Any]]] = []
        for meta in self.kv_repo.list_neural_elevenlabs_cache_entries():
            if meta.get("used_offline_fallback", False) or not meta.get("words"):
                continue
            cache_key = str(meta.get("cache_key") or meta.get("cache_hash") or "")
            if not cache_key or cache_key.startswith("offline_"):
                continue
            wav_path = self.cache_dir / f"{cache_key}.wav"
            if not wav_path.exists() or wav_path.stat().st_size <= 500:
                continue
            cached_entries.append((float(meta.get("updated_at") or wav_path.stat().st_mtime), wav_path, meta))

        if not cached_entries:
            return 0

        cached_entries.sort(key=lambda item: item[0], reverse=True)
        hydrated_count = 0

        for act in project.acts:
            for scene in act.scenes:
                for line in scene.lines:
                    old_gen_src = str(getattr(line, "generation_source", "") or "").upper()
                    tracks = getattr(line, "voice_tracks", None) or []
                    has_trk_audio = len(tracks) > 1 or any(
                        str(getattr(t, "source_type", "") or "").lower() in ("mic", "file", "imported")
                        or _is_protected_audio_path(
                            self.base_dir, self.cache_dir, getattr(t, "audio_file_path", None), old_gen_src
                        )
                        for t in tracks
                    )
                    if (
                        getattr(line, "is_recorded", False)
                        or old_gen_src in ("SEGMENT_SPLICE", "MIC_RECORDING", "AUDIO_IMPORT")
                        or _is_protected_audio_path(self.base_dir, self.cache_dir, line.audio_path, old_gen_src)
                        or has_trk_audio
                    ):
                        continue

                    spk = line.speaker.strip().upper()
                    cast_member = project.voice_cast.get(spk)
                    expected_voice_id = (
                        str(cast_member.voice_id).strip() if cast_member and cast_member.voice_id else ""
                    )
                    matched = _find_matching_cache_entry(
                        line.text or "", spk, expected_voice_id, cached_entries
                    )
                    if matched is None:
                        continue

                    wav_path, meta = matched
                    audio_duration_ms = max(200, int(meta.get("duration_ms", 3000)))
                    old_duration_ms = max(200, line.end_ms - line.start_ms)
                    delta_ms = audio_duration_ms - old_duration_ms
                    trk0_p = str(tracks[0].audio_file_path or "").replace("\\", "/").lower() if tracks else ""
                    is_placeholder_trk = bool(
                        tracks
                        and (
                            Path(tracks[0].audio_file_path or "").name.startswith("offline_")
                            or (
                                old_gen_src == "DEMO_SYNTH"
                                and ("/assets/demo_story/" in trk0_p or trk0_p.startswith("assets/demo_story/"))
                            )
                        )
                    )
                    # Avalia antes de atribuir line.audio_path, pois DialogueLine.__setattr__ propaga para tracks[0].
                    update_trk0 = bool(tracks and (not tracks[0].audio_file_path or is_placeholder_trk))

                    line.end_ms = line.start_ms + audio_duration_ms
                    line.audio_path = str(wav_path)
                    line.cache_hash = str(meta.get("cache_hash", wav_path.stem))
                    line.generation_source = "ELEVENLABS_CACHE"
                    if update_trk0:
                        tracks[0].audio_file_path = str(wav_path)
                        tracks[0].duration_ms = audio_duration_ms
                        tracks[0].cache_hash = line.cache_hash

                    word_timings_rel_ms = [
                        (str(w["text"]), int(w["rel_start_ms"]), int(w["rel_end_ms"]))
                        for w in meta.get("words", [])
                    ]
                    self._apply_word_timings_preserving_anchors(scene, line, word_timings_rel_ms, project=project)
                    if update_trk0:
                        tracks[0].words = [w.model_copy(deep=True) for w in line.words]

                    if abs(delta_ms) > 10:
                        self._ripple_subsequent_lines(project, line.id, delta_ms)

                    self.audio_engine._load_wav_cached(str(wav_path))
                    line.acoustic_markers = []

                    if spk in project.voice_cast and meta.get("voice_id") and meta.get("voice_name"):
                        project.voice_cast[spk].voice_id = str(meta["voice_id"])
                        project.voice_cast[spk].voice_name = str(meta["voice_name"])

                    hydrated_count += 1

        if hydrated_count > 0:
            all_line_ids = {ln.id for a in project.acts for s in a.scenes for ln in s.lines}
            if not project.selected_line_id or project.selected_line_id not in all_line_ids:
                first_line = (
                    project.acts[0].scenes[0].lines[0]
                    if project.acts and project.acts[0].scenes and project.acts[0].scenes[0].lines
                    else None
                )
                if first_line and first_line.words:
                    project.selected_line_id = first_line.id
                    project.selected_word_id = first_line.words[0].id
                    project.cursor_ms = first_line.words[0].start_ms
            self.audio_engine.invalidate_mix_cache()

        return hydrated_count
