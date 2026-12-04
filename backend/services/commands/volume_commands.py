# Role: service
from __future__ import annotations

import re
from typing import Any, Dict, Optional

from backend.engine.audio_engine import AudioEngine
from backend.models.project import ProjectModel, VoiceCastMember
from backend.services.command_parser_policy import extract_after_prefix, resolve_known_speaker


def _clamp_gain(v: float) -> float:
    return round(max(AudioEngine.MIN_GAIN_DB, min(AudioEngine.MAX_GAIN_DB, float(v))), 2)


def handle_volume_command(
    parser: Any, cmd: str, low: str, project: ProjectModel
) -> Optional[Dict[str, Any]]:
    if not any(
        low == p or low.startswith(p + " ")
        for p in ("volume", "ganho", "aumentar volume", "diminuir volume", "abaixar volume", "subir volume")
    ):
        return None

    _, line, word = parser._resolve_context(project)
    is_down = any(low == p or low.startswith(p + " ") for p in ("diminuir volume", "abaixar volume"))
    is_up = any(low == p or low.startswith(p + " ") for p in ("aumentar volume", "subir volume"))

    cleaned = extract_after_prefix(
        low,
        ("aumentar volume", "diminuir volume", "abaixar volume", "subir volume", "volume", "ganho"),
    ) or ""

    match_num = re.search(r"([+-]?\d+(?:\.\d+)?)\s*db\b", cleaned) or re.search(r"([+-]?\d+(?:\.\d+)?)\b", cleaned)
    has_explicit_sign = False
    val_num: float
    if match_num:
        raw_num_str = match_num.group(1)
        has_explicit_sign = raw_num_str.startswith(("+", "-"))
        val_num = float(raw_num_str)
        if is_down and val_num > 0 and not raw_num_str.startswith("+"):
            val_num = -val_num
            has_explicit_sign = True
        elif is_up:
            has_explicit_sign = True
        cleaned = " ".join((cleaned[: match_num.start()] + " " + cleaned[match_num.end() :]).split())
    elif is_down:
        val_num = -2.0
        has_explicit_sign = True
    else:
        val_num = 2.0
        has_explicit_sign = True

    for stop_w in ("para o ", "para a ", "de ", "da ", "do ", "para ", "em ", "no ", "na "):
        if cleaned.startswith(stop_w):
            cleaned = cleaned[len(stop_w):].strip()

    force_single_line = cleaned in ("fala", "fala atual", "linha", "linha atual")
    explicit_spk: Optional[str] = None
    if cleaned and not force_single_line:
        known_spks = [
            s.strip().upper()
            for act in project.acts
            for sc in act.scenes
            for ln in sc.lines
            for s in (ln.speakers if getattr(ln, "speakers", None) else [ln.speaker])
            if s and s.strip()
        ] + [k.strip().upper() for k in project.voice_cast.keys() if k and k.strip()]
        explicit_spk = resolve_known_speaker(cleaned, known_spks)
        if explicit_spk is None:
            return {
                "ok": False,
                "action": "VOLUME_SPEAKER_NOT_FOUND",
                "spoken": f"Personagem '{cleaned}' não encontrado no roteiro ou elenco. Verifique o nome e tente novamente.",
            }

    if force_single_line and line is not None:
        old_g = float(line.gain_db)
        new_g = _clamp_gain(old_g + val_num if has_explicit_sign else val_num)
        line.gain_db = new_g
        line.spatial_explicitly_set = True
        for t in line.voice_tracks:
            t.gain_db = _clamp_gain((float(t.gain_db) + val_num) if has_explicit_sign else val_num)
            t.spatial_explicitly_set = True
        parser.audio_engine.invalidate_mix_cache()
        parser.audio_engine.refresh_active_playback_or_preview(
            project, line_id=line.id, word_id=word.id if word else None
        )
        return {
            "ok": True,
            "action": "VOLUME_ADJUSTED",
            "scope": "SINGLE_LINE",
            "line_id": line.id,
            "gain_db": new_g,
            "spoken": f"Volume da fala de {line.speaker}: {new_g:+.1f} dB.",
        }

    target_spk = (
        explicit_spk
        or (line.last_generated_speaker if line else None)
        or ((line.speakers[0] if getattr(line, "speakers", None) else line.speaker) if line else "NARRADOR")
    ).strip().upper()

    solo_count = 0
    chorus_count = 0
    observed_gains = []
    for act in project.acts:
        for sc in act.scenes:
            for ln in sc.lines:
                raw_spks = (
                    [s.strip().upper() for s in ln.speakers if s and s.strip()]
                    if getattr(ln, "speakers", None)
                    else [p.strip().upper() for p in (ln.speaker or "").split(",") if p.strip()]
                )
                if len(raw_spks) == 1 and raw_spks[0] == target_spk:
                    ng = _clamp_gain((float(ln.gain_db) + val_num) if has_explicit_sign else val_num)
                    ln.gain_db = ng
                    for t in ln.voice_tracks:
                        t.gain_db = _clamp_gain((float(t.gain_db) + val_num) if has_explicit_sign else val_num)
                    solo_count += 1
                    observed_gains.append(ng)
                elif len(raw_spks) > 1:
                    matched_t = False
                    for t in ln.voice_tracks:
                        if (t.speaker or "").strip().upper() == target_spk:
                            tg = _clamp_gain((float(t.gain_db) + val_num) if has_explicit_sign else val_num)
                            t.gain_db = tg
                            t.spatial_explicitly_set = True
                            matched_t = True
                            observed_gains.append(tg)
                    if matched_t:
                        chorus_count += 1

    cast = project.voice_cast.get(target_spk) or next((v for k, v in project.voice_cast.items() if k.upper() == target_spk), None)
    if not cast:
        cast = VoiceCastMember(speaker=target_spk, voice_id="eleven-voice-1", voice_name="Adam")
        project.voice_cast[target_spk] = cast
    line_ref_gain: Optional[float] = None
    if line is not None:
        line_raw_spks = (
            [s.strip().upper() for s in line.speakers if s and s.strip()]
            if getattr(line, "speakers", None)
            else [p.strip().upper() for p in (line.speaker or "").split(",") if p.strip()]
        )
        if target_spk in line_raw_spks:
            if len(line_raw_spks) > 1:
                trk_ref = next((t for t in line.voice_tracks if (t.speaker or "").strip().upper() == target_spk), None)
                line_ref_gain = float(trk_ref.gain_db) if trk_ref is not None else float(line.gain_db)
            else:
                line_ref_gain = float(line.gain_db)
    ref_gain = line_ref_gain if line_ref_gain is not None else (observed_gains[0] if observed_gains else _clamp_gain((float(cast.gain_db) + val_num) if has_explicit_sign else val_num))
    cast.gain_db = ref_gain
    parser.audio_engine.invalidate_mix_cache()
    parser.audio_engine.refresh_active_playback_or_preview(project, line_id=line.id if line else None, word_id=word.id if word else None)
    spoken = f"Volume do personagem {target_spk}: {ref_gain:+.1f} dB (aplicado em {solo_count} fala(s) solo" + (f" e {chorus_count} faixa(s) de coro)." if chorus_count else ").")
    return {
        "ok": True,
        "action": "VOLUME_ADJUSTED",
        "scope": "CHARACTER",
        "speaker": target_spk,
        "gain_db": ref_gain,
        "modified_solo_lines": solo_count,
        "modified_chorus_tracks": chorus_count,
        "spoken": spoken,
    }
