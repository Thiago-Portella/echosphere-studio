# Role: policy
"""Política pura de formatação de legendas e roteiro textual (`subtitle_formatter_policy.py`)."""

from __future__ import annotations

from typing import Any, List
from backend.services.editor_comments import strip_editor_comments


def format_timestamp_srt(ms: int) -> str:
    ms = max(0, int(ms))
    hours, rem = divmod(ms, 3600000)
    minutes, rem = divmod(rem, 60000)
    seconds, millis = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def format_timestamp_vtt(ms: int) -> str:
    ms = max(0, int(ms))
    hours, rem = divmod(ms, 3600000)
    minutes, rem = divmod(rem, 60000)
    seconds, millis = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}"


def clean_subtitle_spoken_text(raw_text: str) -> str:
    """Remove comentários editoriais `//` preservando falas e marcações cênicas."""
    return " ".join(strip_editor_comments(str(raw_text or "")).split()).strip()


def build_subtitles_srt(lines: List[Any], time_offset_ms: int = 0) -> str:
    entries: List[str] = []
    idx = 1
    for line in lines:
        raw_txt = (getattr(line, "text", "") or "").strip()
        text = clean_subtitle_spoken_text(raw_txt) if raw_txt else ""
        if not text:
            continue
        start_ms = max(0, int(getattr(line, "start_ms", 0)) - time_offset_ms)
        end_ms = max(start_ms + 100, int(getattr(line, "end_ms", 0)) - time_offset_ms)
        speaker = (getattr(line, "speaker", "") or "Voz").strip()
        entries.append(f"{idx}\n{format_timestamp_srt(start_ms)} --> {format_timestamp_srt(end_ms)}\n[{speaker}]: {text}\n")
        idx += 1
    return "\n".join(entries)


def build_subtitles_vtt(lines: List[Any], time_offset_ms: int = 0) -> str:
    entries: List[str] = ["WEBVTT\n"]
    for line in lines:
        raw_txt = (getattr(line, "text", "") or "").strip()
        text = clean_subtitle_spoken_text(raw_txt) if raw_txt else ""
        if not text:
            continue
        start_ms = max(0, int(getattr(line, "start_ms", 0)) - time_offset_ms)
        end_ms = max(start_ms + 100, int(getattr(line, "end_ms", 0)) - time_offset_ms)
        speaker = (getattr(line, "speaker", "") or "Voz").strip()
        entries.append(f"{format_timestamp_vtt(start_ms)} --> {format_timestamp_vtt(end_ms)}\n<v {speaker}>{text}\n")
    return "\n".join(entries)


def build_script_txt(
    project: Any,
    scenes: List[Any],
    time_offset_ms: int = 0,
    exported_at_str: str = "",
) -> str:
    all_proj_scenes = [sc for act in getattr(project, "acts", []) for sc in getattr(act, "scenes", [])] or scenes
    max_dur_ms = 0
    for sc in all_proj_scenes:
        for ln in getattr(sc, "lines", []) or []:
            max_dur_ms = max(max_dur_ms, int(getattr(ln, "end_ms", 0) or 0))
        for ev in getattr(sc, "scene_events", None) or getattr(sc, "events", []) or []:
            ev_start = int(getattr(ev, "start_ms", 0) or getattr(ev, "offset_ms", 0) or 0)
            ev_dur = int(getattr(ev, "duration_ms", 0) or 0)
            max_dur_ms = max(max_dur_ms, ev_start + ev_dur)

    stamp = exported_at_str or "n/d"
    lines_out = [
        f"# ROTEIRO SINCRONIZADO — {project.title}",
        f"# Exportado em: {stamp}",
        f"# Duração Total: {format_timestamp_srt(max_dur_ms)}",
        "=" * 70,
        "",
    ]
    for scene in scenes:
        lines_out.append(f"## CENA: {scene.title} (ID: {scene.id})")
        for line in scene.lines:
            rel_s = max(0, line.start_ms - time_offset_ms)
            rel_e = max(rel_s, line.end_ms - time_offset_ms)
            spk = (line.speaker or "VOZ").upper()
            lines_out.append(f"[{format_timestamp_srt(rel_s)} - {format_timestamp_srt(rel_e)}] {spk}: {line.text}")
        lines_out.append("")
    return "\n".join(lines_out)
