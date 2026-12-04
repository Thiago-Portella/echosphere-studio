# Role: service
"""Serviço Profissional: Automação Elástica por Palavra, Higiene Híbrida e Capítulos BWF."""

from __future__ import annotations

import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
import uuid

from backend.engine.broadcast_chapter_policy import (
    build_bwf_bext_and_cue_chunks,
    build_flac_vorbis_comment_payload,
    build_id3v2_with_chapters,
    extract_scene_chapters,
    inject_flac_vorbis_chapters,
    inject_mp3_id3_chapters,
    inject_wav_bwf_chunks,
)
from backend.engine.dialogue_hygiene_policy import (
    HYGIENE_MODES,
    describe_hygiene_mode,
    normalize_hygiene_mode,
    resolve_effective_hygiene_mode,
)
from backend.engine.elastic_automation_policy import (
    build_automation_ramp_preview_window,
    resolve_event_keyframes_ms,
)
from backend.models.project import AnchoredEvent, AutomationKeyframe, ProjectModel, Scene


def collect_anchor_lookups(project: ProjectModel) -> tuple[Dict[str, int], Dict[str, int]]:
    word_starts: Dict[str, int] = {}
    line_starts: Dict[str, int] = {}
    for act in project.acts:
        for sc in act.scenes:
            for ln in sc.lines:
                line_starts[ln.id] = int(ln.start_ms)
                for w in ln.words or []:
                    word_starts[w.id] = int(w.start_ms)
    return word_starts, line_starts


def find_event_in_project(project: ProjectModel, event_id: Optional[str]) -> tuple[Optional[Scene], Optional[AnchoredEvent]]:
    for act in project.acts:
        for sc in act.scenes:
            for ev in getattr(sc, "scene_events", None) or []:
                if ev.id == event_id:
                    return sc, ev
    return None, None


def find_scene_events_at_cursor(project: ProjectModel) -> List[AnchoredEvent]:
    """Retorna eventos sonoros da cena atual ordenados (Música, Ambiência, SFX)."""
    cur_sc = next((sc for act in project.acts for sc in act.scenes if sc.id == project.selected_scene_id), None)
    if cur_sc is None and project.acts and project.acts[0].scenes:
        cur_sc = project.acts[0].scenes[0]
    if cur_sc is None:
        return []
    order = {"MUSIC": 0, "AMBIENCE": 1, "SFX": 2}
    evts = list(getattr(cur_sc, "scene_events", None) or [])
    evts.sort(key=lambda e: order.get(getattr(e.layer, "value", str(e.layer)), 3))
    return evts


def upsert_event_automation_keyframe(
    project: ProjectModel, audio_engine: Any, event_id: str, word_id: Optional[str] = None,
    line_id: Optional[str] = None, keyframe_id: Optional[str] = None, offset_ms: int = 0,
    ramp_ms: int = 1000, curve: str = "S_CURVE", target_gain_db: Optional[float] = None,
    target_pan: Optional[float] = None, lowpass_hz: Optional[float] = None,
    highpass_hz: Optional[float] = None, auto_preview: bool = False,
) -> Dict[str, Any]:
    sc, ev = find_event_in_project(project, event_id)
    if ev is None:
        return {"ok": False, "spoken": "Nenhum evento sonoro encontrado nesta cena para automatizar."}
    w_id = word_id or project.selected_word_id
    l_id = line_id or project.selected_line_id
    eff_curve = "LINEAR" if str(curve or "S_CURVE").upper() == "LINEAR" else "S_CURVE"
    eff_ramp = max(20, min(15000, int(ramp_ms or 1000)))
    kfs = list(getattr(ev, "automation_keyframes", None) or [])
    target_kf = next((k for k in kfs if keyframe_id and k.id == keyframe_id), None)
    if target_kf is None and w_id:
        target_kf = next((k for k in kfs if k.anchor_word_id == w_id and k.offset_ms == int(offset_ms or 0)), None)

    vals = {
        "ramp_ms": eff_ramp,
        "curve": eff_curve,
        "target_gain_db": round(float(target_gain_db), 1) if target_gain_db is not None else None,
        "target_pan": round(max(-1.0, min(1.0, float(target_pan))), 2) if target_pan is not None else None,
        "lowpass_hz": round(max(80.0, min(20000.0, float(lowpass_hz))), 1) if lowpass_hz is not None else None,
        "highpass_hz": round(max(20.0, min(4000.0, float(highpass_hz))), 1) if highpass_hz is not None else None,
    }
    if target_kf is None:
        target_kf = AutomationKeyframe(id=f"kf-{uuid.uuid4().hex[:6]}", anchor_word_id=w_id, anchor_line_id=l_id, offset_ms=int(offset_ms or 0), **vals)
        kfs.append(target_kf)
    else:
        for k_name, k_val in vals.items():
            setattr(target_kf, k_name, k_val)
    ev.automation_keyframes = kfs
    audio_engine.invalidate_mix_cache()
    if auto_preview:
        preview_automation_ramp(project, audio_engine, ev.id, target_kf.id)
    parts = [f"rampa {eff_ramp}ms ({eff_curve})"]
    if target_kf.target_gain_db is not None: parts.append(f"volume {target_kf.target_gain_db:+.1f} dB")
    if target_kf.target_pan is not None: parts.append(f"pan {int(round(target_kf.target_pan * 100))}%")
    if target_kf.lowpass_hz is not None: parts.append(f"low-pass {int(round(target_kf.lowpass_hz))} Hz")
    if target_kf.highpass_hz is not None: parts.append(f"high-pass {int(round(target_kf.highpass_hz))} Hz")
    return {"ok": True, "event_id": ev.id, "scene_id": sc.id if sc else None, "keyframe": target_kf.model_dump(), "spoken": f"Automação ancorada em {ev.name}: {', '.join(parts)}."}


def remove_event_automation_keyframe(project: ProjectModel, audio_engine: Any, event_id: str, keyframe_id: str) -> Dict[str, Any]:
    _, ev = find_event_in_project(project, event_id)
    if ev is None:
        return {"ok": False, "spoken": "Evento sonoro não encontrado."}
    old_kfs = list(getattr(ev, "automation_keyframes", None) or [])
    kept = [k for k in old_kfs if k.id != keyframe_id]
    if len(kept) == len(old_kfs):
        return {"ok": False, "spoken": "Ponto de automação não encontrado."}
    ev.automation_keyframes = kept
    audio_engine.invalidate_mix_cache()
    return {"ok": True, "event_id": ev.id, "remaining": len(kept), "spoken": f"Keyframe removido de {ev.name}."}


def preview_automation_ramp(project: ProjectModel, audio_engine: Any, event_id: str, keyframe_id: Optional[str] = None) -> Dict[str, Any]:
    """Reproduz a janela `±2s` ao redor da rampa para escuta crítica silenciosa."""
    _, ev = find_event_in_project(project, event_id)
    if ev is None:
        return {"ok": False, "spoken": "Evento sonoro não encontrado para pré-escuta."}
    w_map, l_map = collect_anchor_lookups(project)
    ev_start_ms, ev_end_ms = audio_engine.resolve_event_timeline_window(project, ev)
    resolved = resolve_event_keyframes_ms(ev, w_map, l_map, ev_start_ms, ev_end_ms)
    target = next((k for k in resolved if keyframe_id and k["id"] == keyframe_id), resolved[0] if resolved else None)
    win_start_ms, win_end_ms = build_automation_ramp_preview_window(ev_start_ms, target["abs_ms"] if target else ev_start_ms, target["ramp_ms"] if target else 1000)
    voice_bus, bg_bus, _ = audio_engine.render_full_mix(project)
    mix = voice_bus + bg_bus
    if hasattr(audio_engine, "_apply_project_master_stage"):
        mix = audio_engine._apply_project_master_stage(project, mix)
    n_tot = int(mix.shape[0])
    raw_s0 = max(0, int(audio_engine.sr * (win_start_ms / 1000.0)))
    raw_s1 = max(raw_s0 + 64, int(audio_engine.sr * (win_end_ms / 1000.0)))
    s1 = min(n_tot, raw_s1)
    s0 = min(raw_s0, max(0, s1 - 64))
    buf = mix[s0:s1].copy()
    audio_engine._play_buffer_nonblocking(buf, abs_start_ms=None, loop=False)
    return {"ok": True, "win_start_ms": win_start_ms, "win_end_ms": win_end_ms, "samples": int(buf.shape[0])}


def cycle_or_set_line_hygiene(
    project: ProjectModel, audio_engine: Any, line_id: Optional[str] = None,
    mode: Optional[str] = None, direction: int = 1, apply_to_cast: bool = False,
) -> Dict[str, Any]:
    _, ln = audio_engine.find_line_by_id(project, line_id or project.selected_line_id)
    if ln is None:
        return {"ok": False, "spoken": "Nenhuma fala selecionada para ajustar higiene vocal."}
    codes = [m[0] for m in HYGIENE_MODES]
    if mode is not None:
        next_mode = normalize_hygiene_mode(mode)
    else:
        cur = normalize_hygiene_mode(getattr(ln, "hygiene_mode", "INHERIT"))
        next_mode = codes[(codes.index(cur) + (1 if direction >= 0 else -1)) % len(codes)] if cur in codes else "SMOOTH"
    if apply_to_cast and ln.speaker and ln.speaker.strip().upper() in project.voice_cast:
        spk_k = ln.speaker.strip().upper()
        prof = dict(project.voice_cast[spk_k].voice_profile or {})
        prof["breath_hygiene_mode"] = "SMOOTH" if next_mode == "INHERIT" else next_mode
        project.voice_cast[spk_k].voice_profile = prof
    ln.hygiene_mode = next_mode
    spk_key = (ln.speaker or "").strip().upper()
    cast_prof = project.voice_cast[spk_key].voice_profile if spk_key in project.voice_cast else None
    effective = resolve_effective_hygiene_mode(next_mode, cast_prof, getattr(project.settings, "default_hygiene_mode", "SMOOTH"))
    audio_engine.invalidate_mix_cache()
    desc, eff_desc = describe_hygiene_mode(next_mode), describe_hygiene_mode(effective)
    spoken = f"Higiene da fala: {desc}." if next_mode != "INHERIT" else f"Higiene da fala: Herdada ({eff_desc})."
    return {"ok": True, "line_id": ln.id, "hygiene_mode": next_mode, "effective_mode": effective, "spoken": spoken}


def update_publication_metadata(project: ProjectModel, payload: Dict[str, Any], audio_engine: Any = None) -> Dict[str, Any]:
    """Atualiza metadados editoriais e padrão de higiene/capítulos em `project.settings`."""
    st = project.settings
    old_hygiene = str(getattr(st, "default_hygiene_mode", "SMOOTH") or "SMOOTH").upper()
    if "title" in payload and str(payload["title"]).strip():
        project.title = str(payload["title"]).strip()
    for field_name, key in (("publication_author", "author"), ("publication_director", "director"), ("publication_series", "series"), ("publication_copyright", "copyright"), ("publication_synopsis", "synopsis")):
        if key in payload:
            setattr(st, field_name, str(payload[key] or "").strip())
    if "episode" in payload and payload["episode"] is not None:
        st.publication_episode = max(1, int(payload["episode"]))
    if "year" in payload and payload["year"] is not None:
        st.publication_year = max(1900, min(2999, int(payload["year"])))
    if "embed_chapters" in payload:
        st.embed_chapters_on_export = bool(payload["embed_chapters"])
    if "default_hygiene_mode" in payload:
        norm = normalize_hygiene_mode(str(payload["default_hygiene_mode"]))
        st.default_hygiene_mode = "SMOOTH" if norm == "INHERIT" else norm
        if audio_engine is not None and st.default_hygiene_mode != old_hygiene:
            audio_engine.invalidate_mix_cache()
    return {"ok": True, "spoken": f"Ficha técnica salva: {project.title} (Série: {st.publication_series or 'Independente'}, Episódio {st.publication_episode})."}


def embed_broadcast_and_chapter_metadata(
    file_path: Path, fmt_str: str, project: ProjectModel, target_scenes: List[Scene],
    sample_rate: int, time_offset_ms: int = 0, total_duration_ms: int = 0,
) -> int:
    """Injeta chunks RIFF BWF/Cue (WAV), ID3v2 CHAP (MP3) ou Vorbis Chapters (FLAC)."""
    if not file_path.exists():
        return 0
    chapters = extract_scene_chapters(target_scenes, time_offset_ms=time_offset_ms, total_duration_ms=total_duration_ms)
    st = project.settings
    cast_names = ", ".join(m.speaker for m in (project.voice_cast or {}).values())
    meta = {
        "title": project.title, "author": getattr(st, "publication_author", "") or cast_names,
        "director": getattr(st, "publication_director", ""), "series": getattr(st, "publication_series", ""),
        "episode": getattr(st, "publication_episode", 1), "year": getattr(st, "publication_year", 2026),
        "copyright": getattr(st, "publication_copyright", ""), "synopsis": getattr(st, "publication_synopsis", ""),
        "cast_summary": cast_names,
    }
    raw, fmt = file_path.read_bytes(), fmt_str.upper()
    if fmt in ("WAV_24", "WAV_FLOAT", "PCM_24", "FLOAT", "WAV"):
        now = datetime.datetime.now()
        file_path.write_bytes(inject_wav_bwf_chunks(raw, build_bwf_bext_and_cue_chunks(meta, chapters, sample_rate, now.strftime("%Y-%m-%d"), now.strftime("%H:%M:%S"))))
    elif fmt == "MP3":
        file_path.write_bytes(inject_mp3_id3_chapters(raw, build_id3v2_with_chapters(meta, chapters)))
    elif fmt == "FLAC":
        file_path.write_bytes(inject_flac_vorbis_chapters(raw, build_flac_vorbis_comment_payload(meta, chapters)))
    return len(chapters)
