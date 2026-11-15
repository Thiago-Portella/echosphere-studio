# Role: policy
"""Conversão pura e determinística entre `ProjectModel` e tuplas relacionais do SQLite."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from typing import Any, Dict, List, Tuple

from backend.models.project import (
    AccessibilitySettings,
    Act,
    AnchoredEvent,
    DialogueLine,
    ProjectModel,
    Scene,
    SpatialPreset,
    StemBusConfig,
    StemLayer,
    VoiceCastMember,
)


def slugify_project_title(text: str) -> str:
    """Gera identificador slug ASCII limpo a partir do título do projeto."""
    normalized = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
    cleaned = re.sub(r"[^\w\s-]", "", normalized.lower()).strip()
    slug = re.sub(r"[-\s]+", "-", cleaned).strip("-_")
    return slug or "projeto"


def compute_structural_hash(project: ProjectModel) -> str:
    """Calcula hash SHA-256 estrutural ignorando cursor e seleção transitória."""
    dump = project.model_dump(
        exclude={
            "cursor_ms",
            "is_playing",
            "selected_act_id",
            "selected_scene_id",
            "selected_line_id",
            "selected_word_id",
            "selection_start_ms",
            "selection_end_ms",
        }
    )
    raw = json.dumps(dump, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _enum_str(val: Any) -> str:
    return val.value if hasattr(val, "value") else str(val)


def serialize_project_to_rows(project: ProjectModel, slug: str, modified_at: float) -> Dict[str, Any]:
    """Desmembra `ProjectModel` em tuplas prontas para inserção nas 6 tabelas relacionais."""
    scene_count = sum(len(a.scenes) for a in project.acts)
    line_count = sum(len(sc.lines) for a in project.acts for sc in a.scenes)
    stems_dict = {_enum_str(k): v.model_dump() for k, v in (project.stems or {}).items()}
    if project.master_fx_chain:
        stems_dict["__master_fx_chain__"] = [p.model_dump() for p in project.master_fx_chain]
    project_row = (
        project.id, slug, project.title, int(project.sample_rate), float(project.target_lufs),
        int(project.cursor_ms), project.selected_act_id, project.selected_scene_id,
        project.selected_line_id, project.selected_word_id, project.selection_start_ms,
        project.selection_end_ms, project.last_generated_speaker, scene_count, line_count,
        float(modified_at), json.dumps(project.settings.model_dump(), ensure_ascii=False),
        json.dumps(stems_dict, ensure_ascii=False),
    )
    cast_rows = [
        (
            project.id, str(spk_key), m.speaker, m.voice_id, m.voice_name, m.description,
            float(m.stability), float(m.similarity_boost), float(m.style), _enum_str(m.spatial_preset),
            float(m.pan), float(m.gain_db),
            json.dumps([p.model_dump() for p in m.fx_chain], ensure_ascii=False),
            json.dumps(m.voice_profile or {}, ensure_ascii=False),
        )
        for spk_key, m in (project.voice_cast or {}).items()
    ]
    act_rows: List[Tuple[Any, ...]] = []
    scene_rows: List[Tuple[Any, ...]] = []
    line_rows: List[Tuple[Any, ...]] = []
    event_rows: List[Tuple[Any, ...]] = []

    for act_idx, act in enumerate(project.acts):
        act_rows.append((act.id, project.id, act_idx, act.title))
        for sc_idx, sc in enumerate(act.scenes):
            scene_rows.append((
                sc.id, project.id, act.id, sc_idx, sc.title, sc.description,
                sc.environment_preset, int(sc.crossfade_ms),
            ))
            for ln_idx, ln in enumerate(sc.lines):
                line_rows.append((
                    ln.id, project.id, sc.id, ln_idx, ln.speaker, ln.text, ln.audio_path,
                    int(ln.start_ms), int(ln.end_ms), float(ln.gain_db), float(ln.pan),
                    _enum_str(ln.spatial_preset), ln.emotion_cue, ln.stability_override,
                    ln.style_override, ln.generation_source, int(ln.last_char_cost), ln.cache_hash,
                    int(bool(ln.is_recorded)), ln.take_id,
                    json.dumps(list(ln.speakers or []), ensure_ascii=False),
                    ln.last_generated_speaker, int(bool(ln.spatial_explicitly_set)),
                    int(bool(ln.fx_explicitly_set)),
                    json.dumps([p.model_dump() for p in ln.fx_chain], ensure_ascii=False),
                    json.dumps([t.model_dump() for t in ln.voice_tracks], ensure_ascii=False),
                    ln.active_track_id, int(bool(ln.is_multi_track)), ln.take_mode_explicit,
                    int(bool(getattr(ln, "muted", False))), ln.chorus_alignment_mode,
                    ln.custom_gap_ms, int(bool(ln.timing_explicitly_set)),
                    json.dumps(list(ln.editor_notes or []), ensure_ascii=False),
                    json.dumps([w.model_dump() for w in ln.words], ensure_ascii=False),
                    json.dumps([m.model_dump() for m in ln.acoustic_markers], ensure_ascii=False),
                ))
            for ev_idx, ev in enumerate(sc.scene_events):
                event_rows.append((
                    ev.id, project.id, sc.id, ev_idx, ev.name, _enum_str(ev.layer), ev.asset_path,
                    ev.anchor_word_id, ev.end_anchor_word_id, ev.end_line_id,
                    int(ev.offset_ms), int(ev.sync_point_ms), int(ev.duration_ms),
                    float(ev.gain_db), float(ev.pan), ev.pan_end, _enum_str(ev.spatial_preset),
                    int(bool(ev.loop_scene)), int(ev.fade_in_ms), int(ev.fade_out_ms),
                    int(bool(ev.muted)), ev.entry_mode, int(ev.pushed_ripple_ms),
                    json.dumps([p.model_dump() for p in ev.fx_chain], ensure_ascii=False),
                ))
    return {
        "project": project_row, "cast": cast_rows, "acts": act_rows,
        "scenes": scene_rows, "lines": line_rows, "events": event_rows,
    }


def deserialize_project_from_rows(
    proj_row: Dict[str, Any],
    cast_rows: List[Dict[str, Any]],
    act_rows: List[Dict[str, Any]],
    scene_rows: List[Dict[str, Any]],
    line_rows: List[Dict[str, Any]],
    event_rows: List[Dict[str, Any]],
) -> ProjectModel:
    """Reconstrói `ProjectModel` validado a partir das linhas lidas das 6 tabelas."""
    lines_by_scene: Dict[str, List[DialogueLine]] = {}
    for r in line_rows:
        ln = DialogueLine.model_validate({
            "id": r["id"], "speaker": r["speaker"], "text": r["text"], "audio_path": r["audio_path"],
            "start_ms": r["start_ms"], "end_ms": r["end_ms"], "gain_db": r["gain_db"], "pan": r["pan"],
            "spatial_preset": r["spatial_preset"] or SpatialPreset.CENTER_CLOSE.value,
            "emotion_cue": r["emotion_cue"] or "NEUTRO", "stability_override": r["stability_override"],
            "style_override": r["style_override"], "generation_source": r["generation_source"] or "DEMO_SYNTH",
            "last_char_cost": r["last_char_cost"] or 0, "cache_hash": r["cache_hash"],
            "is_recorded": bool(r["is_recorded"]), "take_id": r["take_id"],
            "speakers": json.loads(r["speakers_json"] or "[]"),
            "last_generated_speaker": r["last_generated_speaker"],
            "spatial_explicitly_set": bool(r["spatial_explicitly_set"]),
            "fx_explicitly_set": bool(r["fx_explicitly_set"]),
            "fx_chain": json.loads(r["fx_chain_json"] or "[]"),
            "voice_tracks": json.loads(r["voice_tracks_json"] or "[]"),
            "active_track_id": r["active_track_id"], "is_multi_track": bool(r["is_multi_track"]),
            "take_mode_explicit": r.get("take_mode_explicit"),
            "muted": bool(r.get("muted", 0)),
            "chorus_alignment_mode": r["chorus_alignment_mode"], "custom_gap_ms": r["custom_gap_ms"],
            "timing_explicitly_set": bool(r["timing_explicitly_set"]),
            "editor_notes": json.loads(r["editor_notes_json"] or "[]"),
            "words": json.loads(r["words_json"] or "[]"), "acoustic_markers": [],
        })
        lines_by_scene.setdefault(r["scene_id"], []).append(ln)

    events_by_scene: Dict[str, List[AnchoredEvent]] = {}
    for r in event_rows:
        ev = AnchoredEvent.model_validate({
            "id": r["id"], "name": r["name"], "layer": r["layer"] or StemLayer.SFX.value,
            "asset_path": r["asset_path"], "anchor_word_id": r["anchor_word_id"],
            "end_anchor_word_id": r.get("end_anchor_word_id"), "end_line_id": r.get("end_line_id"),
            "scene_id": r["scene_id"], "offset_ms": r["offset_ms"], "sync_point_ms": r["sync_point_ms"],
            "duration_ms": r["duration_ms"], "gain_db": r["gain_db"], "pan": r["pan"], "pan_end": r.get("pan_end"),
            "spatial_preset": r["spatial_preset"] or SpatialPreset.CENTER_CLOSE.value,
            "loop_scene": bool(r["loop_scene"]), "fade_in_ms": r["fade_in_ms"], "fade_out_ms": r["fade_out_ms"],
            "muted": bool(r["muted"]), "entry_mode": r["entry_mode"] or "RIPPLE",
            "pushed_ripple_ms": r["pushed_ripple_ms"] or 0, "fx_chain": json.loads(r["fx_chain_json"] or "[]"),
        })
        events_by_scene.setdefault(r["scene_id"], []).append(ev)

    scenes_by_act: Dict[str, List[Scene]] = {}
    for r in scene_rows:
        sc = Scene(
            id=r["id"], title=r["title"], description=r["description"] or "",
            environment_preset=r["environment_preset"] or "Quarto Neutro",
            crossfade_ms=int(r["crossfade_ms"] if r["crossfade_ms"] is not None else 1200),
            lines=lines_by_scene.get(r["id"], []), scene_events=events_by_scene.get(r["id"], []),
        )
        scenes_by_act.setdefault(r["act_id"], []).append(sc)

    acts = [Act(id=r["id"], title=r["title"], scenes=scenes_by_act.get(r["id"], [])) for r in act_rows]
    voice_cast = {
        r["speaker_key"]: VoiceCastMember.model_validate({
            "speaker": r["speaker"], "voice_id": r["voice_id"], "voice_name": r["voice_name"],
            "description": r["description"] or "", "stability": r["stability"],
            "similarity_boost": r["similarity_boost"], "style": r["style"],
            "spatial_preset": r["spatial_preset"] or SpatialPreset.CENTER_CLOSE.value,
            "pan": r["pan"], "gain_db": r["gain_db"],
            "fx_chain": json.loads(r["fx_chain_json"] or "[]"),
            "voice_profile": json.loads(r["voice_profile_json"] or "{}"),
        })
        for r in cast_rows
    }
    raw_stems = json.loads(proj_row["stems_json"] or "{}")
    raw_master_fx = raw_stems.pop("__master_fx_chain__", [])
    stems = {
        StemLayer(k): StemBusConfig.model_validate(v)
        for k, v in raw_stems.items()
    }
    settings = AccessibilitySettings.model_validate(json.loads(proj_row["settings_json"] or "{}"))

    return ProjectModel(
        id=proj_row["id"], title=proj_row["title"], sample_rate=int(proj_row["sample_rate"]),
        target_lufs=float(proj_row["target_lufs"]), cursor_ms=int(proj_row["cursor_ms"]),
        is_playing=False, selected_act_id=proj_row["selected_act_id"],
        selected_scene_id=proj_row["selected_scene_id"], selected_line_id=proj_row["selected_line_id"],
        selected_word_id=proj_row["selected_word_id"], selection_start_ms=proj_row["selection_start_ms"],
        selection_end_ms=proj_row["selection_end_ms"], is_recording=False, recording_line_id=None,
        acts=acts, stems=stems, voice_cast=voice_cast, settings=settings,
        last_generated_speaker=proj_row["last_generated_speaker"], master_fx_chain=raw_master_fx,
    )
