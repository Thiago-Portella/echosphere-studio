# Role: policy
"""Políticas puras de formatação e verbosidade enxuta para anúncios NVDA no Roteiro Vivo."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from backend.engine.dialogue_hygiene_policy import describe_hygiene_mode, resolve_effective_hygiene_mode
from ui_wx.script_text import (
    clean_spoken_voice_name,
    extract_audio_tags,
    format_seconds,
    format_speaker_group_short,
    strip_audio_tags,
)


def resolve_cast_voice_label(voice_cast: Dict[str, Any], speaker: str) -> str:
    cast = voice_cast.get((speaker or "").upper())
    if not cast:
        return "Voz Padrão"
    return clean_spoken_voice_name(str(cast.voice_name))


def get_editor_notes_spoken(ln: Any) -> str:
    notes = [n.strip() for n in (getattr(ln, "editor_notes", None) or []) if n and n.strip()]
    return f" Comentário do editor: {'; '.join(notes)}." if notes else ""


def format_credits_status_short(res: Dict[str, Any]) -> str:
    sub = res.get("subscription") or {}
    rem = int(sub.get("remaining_credits", 10000) or 0)
    lim = int(sub.get("character_limit", 10000) or 10000)
    mode_short = "Estúdio v4" if str(res.get("quality_mode", "DRAFT_FLASH")) == "STUDIO_V3" else "Rascunho v4 Turbo"
    line_cred = float(res.get("current_line_estimated_credits", 0.0) or 0.0)
    return f"{rem} de {lim} créditos ({mode_short}, {line_cred} créditos nesta fala)."


def get_line_track_notes(ln: Any) -> str:
    if not ln:
        return ""
    tracks = getattr(ln, "voice_tracks", None) or []
    total_tracks = len(tracks)
    enabled_tracks = [t for t in tracks if getattr(t, "enabled", True)]
    is_multi = bool(getattr(ln, "is_multi_track", False) or total_tracks > 1)
    take_mode = getattr(ln, "take_mode", "SIMULTANEOUS")
    is_exclusive = take_mode in ("EXCLUSIVE", "TAKE_EXCLUSIVE")
    active_idx = next((i for i, t in enumerate(tracks) if getattr(t, "id", None) == getattr(ln, "active_track_id", None)), 0)
    has_overdub = any(str(getattr(t, "source_type", "")).lower() in ("mic", "microphone") for t in tracks)
    track_note = (
        f" [Take {active_idx + 1} de {total_tracks}]"
        if (is_multi and is_exclusive)
        else f" [{len(enabled_tracks)} de {total_tracks} camadas ativas]"
        if is_multi
        else ""
    )
    overdub_note = " [contém overdub]" if has_overdub else ""
    return f"{track_note}{overdub_note}"


def format_line_announcement(
    ln: Any,
    idx_in_scene: int,
    total_in_scene: int,
    scene: Optional[Any],
    voice_label: str,
    prev_spoken_voice: Optional[str],
    prev_line: Optional[Any] = None,
) -> Tuple[str, str]:
    spoken = strip_audio_tags(ln.text) or "fala vazia"
    spk_display = format_speaker_group_short(ln)
    out = f"{spk_display}: {spoken} ({idx_in_scene + 1} de {total_in_scene})"
    out += get_line_track_notes(ln)
    tags = ", ".join(extract_audio_tags(ln.text))
    prev_tags = ", ".join(extract_audio_tags(prev_line.text)) if prev_line else ""
    if tags and tags != prev_tags:
        out += f". Tags: {tags}"
    if prev_spoken_voice != voice_label:
        out += f". Voz: {voice_label}"
    sfx_count = len([ev for ev in scene.scene_events if any(w.id == ev.anchor_word_id for w in ln.words)]) if scene else 0
    if sfx_count > 0:
        out += f" ({sfx_count} efeitos ancorados)"
    if any(n and n.strip() for n in (getattr(ln, "editor_notes", None) or [])):
        out += " (com nota)"
    return f"{out}.", voice_label


def format_line_details(
    ln: Any,
    idx_in_scene: int,
    total_in_scene: int,
    scene: Optional[Any],
    voice_label: str,
    voice_cast: Dict[str, Any],
    default_hygiene_mode: str,
) -> str:
    tags = extract_audio_tags(ln.text)
    sfx = [ev for ev in scene.scene_events if any(w.id == ev.anchor_word_id for w in ln.words)] if scene else []
    gain_db = float(getattr(ln, "gain_db", 0.0) or 0.0)
    vol_text = f"Volume: {'+' if gain_db >= 0 else ''}{gain_db:.1f} dB"
    v_tracks = getattr(ln, "voice_tracks", None) or []
    unique_spks: List[str] = []
    for trk in v_tracks:
        t_spk = (getattr(trk, "speaker", None) or "").strip().upper()
        if t_spk and t_spk not in unique_spks:
            unique_spks.append(t_spk)
    if len(v_tracks) > 1 and len(unique_spks) > 1:
        trk_vol_parts = [
            f"{(getattr(trk, 'speaker', None) or getattr(trk, 'label', None) or 'Voz').strip()}: {'+' if float(getattr(trk, 'gain_db', 0.0) or 0.0) >= 0 else ''}{float(getattr(trk, 'gain_db', 0.0) or 0.0):.1f} dB"
            for trk in v_tracks
        ]
        vol_text += f" ({', '.join(trk_vol_parts)})"
    parts = [
        f"Detalhes da fala {idx_in_scene + 1} de {total_in_scene}{f', {scene.title}' if scene else ''}",
        f"Personagem {ln.speaker}, voz {voice_label}",
        vol_text,
        f"Tags de instrução: {', '.join(tags) if tags else 'nenhuma'}",
        f"De {format_seconds(ln.start_ms)} a {format_seconds(ln.end_ms)}",
    ]
    if scene and 0 < idx_in_scene < len(scene.lines):
        prev_ln = scene.lines[idx_in_scene - 1]
        gap_ms = int(ln.start_ms) - int(prev_ln.end_ms)
        if gap_ms < 0:
            parts.append(f"Sobreposição com fala anterior: {gap_ms / 1000.0:.2f}s ({gap_ms}ms)")
        else:
            parts.append(f"Pausa antes da fala: +{gap_ms / 1000.0:.2f}s (+{gap_ms}ms)")
    elif getattr(ln, "timing_explicitly_set", False):
        c_gap = int(getattr(ln, "custom_gap_ms", 0) or 0)
        parts.append(f"Pausa inicial antes da fala: +{c_gap / 1000.0:.2f}s (+{c_gap}ms)")
    parts.extend([
        f"Fonte do áudio: {getattr(ln, 'generation_source', None) or 'sem áudio gerado'}",
        f"{len(strip_audio_tags(ln.text))} caracteres",
    ])
    tracks = get_line_track_notes(ln).strip()
    if tracks:
        parts.append(tracks)
    chorus_mode = getattr(ln, "chorus_alignment_mode", None)
    if chorus_mode == "PHRASES":
        parts.append("Coro alinhado: Técnica 1 (Frases e Pontuação)")
    elif chorus_mode == "SUBBLOCKS":
        parts.append("Coro alinhado: Técnica 3 (Sub-blocos curtos)")
    if sfx:
        sfx_descs = [
            f"{s.name} ({abs(int(getattr(s, 'offset_ms', 0) or 0)) / 1000.0:.1f}s antes)"
            if int(getattr(s, "offset_ms", 0) or 0) < 0
            else s.name
            for s in sfx
        ]
        parts.append(f"Efeitos ancorados: {', '.join(sfx_descs)}")
    cast_m = voice_cast.get((ln.speaker or "").strip().upper())
    eff_h = resolve_effective_hygiene_mode(
        getattr(ln, "hygiene_mode", "INHERIT"),
        getattr(cast_m, "voice_profile", None),
        default_hygiene_mode,
    )
    parts.append(f"Higiene vocal: {describe_hygiene_mode(eff_h)}")
    return f"{'. '.join(parts)}.{get_editor_notes_spoken(ln)}"


def format_word_announcement(ln: Any, scene: Optional[Any], w_idx: int) -> str:
    if not ln or not (0 <= w_idx < len(ln.words)):
        return ""
    w = ln.words[w_idx]
    anchored = [e for e in scene.scene_events if e.anchor_word_id == w.id] if (w.id and scene) else []
    sfx_label = ""
    if anchored:
        labels = [
            f"{a.name} ({abs(int(getattr(a, 'offset_ms', 0) or 0)) / 1000.0:.1f}s antes)"
            if int(getattr(a, "offset_ms", 0) or 0) < 0
            else a.name
            for a in anchored
        ]
        sfx_label = f". Âncora ativa: {', '.join(labels)}"
    kfs = (
        [
            ev.name
            for ev in (getattr(scene, "scene_events", None) or [])
            if any(kf.anchor_word_id == w.id for kf in (getattr(ev, "automation_keyframes", None) or []))
        ]
        if scene
        else []
    )
    auto_lbl = f". Automação em {', '.join(kfs)}" if kfs else ""
    return f"{w.text}{sfx_label}{auto_lbl}"
