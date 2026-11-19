# Role: policy
"""Política pura de pareamento de faixas, sincronização de texto e raiz de coros multi-personagem."""

from __future__ import annotations

import difflib
import re
from typing import Dict, List, Optional, Sequence, Set, Tuple

from backend.models.project import DialogueLine, VoiceTrack, WordToken
from backend.services.speaker_detection import normalize_speaker_key, split_speaker_names


def _norm_word(txt: str) -> str:
    return re.sub(r"[^\w]", "", (txt or "").lower())


def resolve_effective_line_speakers(line: DialogueLine) -> List[str]:
    """Resolve lista deduplicada de personagens da fala suportando `,`, `+`, `&` e ` e `."""
    raw_items = list(getattr(line, "speakers", None) or [])
    if not raw_items and getattr(line, "speaker", None):
        raw_items = [line.speaker]
    out: List[str] = []
    seen: Set[str] = set()
    for item in raw_items:
        for part in split_speaker_names(str(item or "")):
            up = part.strip().upper()
            key = normalize_speaker_key(up)
            if up and key not in seen:
                seen.add(key)
                out.append(up)
    if not out:
        fallback = str(getattr(line, "speaker", "") or "LOCUTOR").strip().upper() or "LOCUTOR"
        out.append(fallback)
    return out


def update_tracks_on_speaker_change(line: DialogueLine, new_speakers: Sequence[str]) -> None:
    """Atualiza `trk.speaker` ao editar locutores sem corromper faixas sobreviventes de coro."""
    tracks = list(getattr(line, "voice_tracks", None) or [])
    if not tracks or not new_speakers:
        return
    if len(tracks) == 1:
        tracks[0].speaker = new_speakers[0]
        return

    new_keys = {normalize_speaker_key(s) for s in new_speakers}
    used_keys: Set[str] = set()
    unmatched: List[VoiceTrack] = []
    for trk in tracks:
        t_key = normalize_speaker_key(trk.speaker or "")
        if t_key and t_key in new_keys and t_key not in used_keys:
            used_keys.add(t_key)
        else:
            unmatched.append(trk)

    available = [s for s in new_speakers if normalize_speaker_key(s) not in used_keys]
    if len(new_speakers) == 1:
        active = line.get_active_track()
        if active is not None:
            active.speaker = new_speakers[0]
        return

    for trk, spk in zip(unmatched, available):
        trk.speaker = spk


def _distribute_proportional_words(
    tokens: Sequence[WordToken],
    span_start_ms: int,
    span_end_ms: int,
) -> List[WordToken]:
    count = len(tokens)
    if count == 0:
        return []
    safe_start = max(0, int(span_start_ms))
    safe_end = max(safe_start + 40 * count, int(span_end_ms))
    total_dur = safe_end - safe_start
    weights = [max(2, len(t.text or "")) for t in tokens]
    total_w = sum(weights) or count
    out: List[WordToken] = []
    cursor = float(safe_start)
    for idx, (tok, w_len) in enumerate(zip(tokens, weights)):
        seg = total_dur * (w_len / total_w)
        s_ms = int(round(cursor))
        e_ms = safe_end if idx == count - 1 else int(round(cursor + seg))
        e_ms = max(s_ms + 40, e_ms)
        out.append(WordToken(id=tok.id, text=tok.text, start_ms=s_ms, end_ms=e_ms, confidence=tok.confidence))
        cursor += seg
    return out


def sync_voice_tracks_words_on_text_update(
    line: DialogueLine,
    old_track_words_by_id: Dict[str, List[WordToken]],
) -> None:
    """Sincroniza `voice_tracks[*].words` com `line.words` preservando timings válidos de cada faixa."""
    new_lw = list(getattr(line, "words", None) or [])
    new_keys = [_norm_word(w.text) for w in new_lw]
    for trk in getattr(line, "voice_tracks", None) or []:
        if not new_lw:
            trk.words = []
            continue
        old_tw = old_track_words_by_id.get(trk.id, [])
        off = int(getattr(trk, "time_offset_ms", 0) or 0)
        if not old_tw:
            trk.words = [
                WordToken(
                    id=w.id,
                    text=w.text,
                    start_ms=max(0, w.start_ms + off),
                    end_ms=max(max(0, w.start_ms + off) + 40, w.end_ms + off),
                    confidence=w.confidence,
                )
                for w in new_lw
            ]
            continue

        old_keys = [_norm_word(w.text) for w in old_tw]
        base_ms = max(0, line.start_ms + off)
        trk_dur = int(getattr(trk, "duration_ms", 0) or 0) or max(600, old_tw[-1].end_ms - base_ms)
        end_bound = max(base_ms + 200, base_ms + trk_dur, old_tw[-1].end_ms)

        matcher = difflib.SequenceMatcher(a=old_keys, b=new_keys, autojunk=False)
        synced: List[WordToken] = []
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == "equal" or (tag == "replace" and (i2 - i1) == (j2 - j1)):
                for oi, nj in zip(range(i1, i2), range(j1, j2)):
                    ow, nw = old_tw[oi], new_lw[nj]
                    synced.append(
                        WordToken(
                            id=nw.id,
                            text=nw.text,
                            start_ms=ow.start_ms,
                            end_ms=max(ow.start_ms + 40, ow.end_ms),
                            confidence=ow.confidence,
                        )
                    )
            elif tag in ("replace", "insert") and j2 > j1:
                span_s = synced[-1].end_ms if synced else (old_tw[i1].start_ms if i1 < len(old_tw) else base_ms)
                span_e = old_tw[i2].start_ms if i2 < len(old_tw) else end_bound
                synced.extend(_distribute_proportional_words(new_lw[j1:j2], span_s, span_e))

        # Garante monotonicidade sem mexer em tokens válidos já ordenados
        prev_end = -1
        for tok in synced:
            if prev_end >= 0 and tok.start_ms < prev_end:
                tok.start_ms = prev_end
            if tok.end_ms < tok.start_ms + 40:
                tok.end_ms = tok.start_ms + 40
            prev_end = tok.end_ms
        trk.words = synced


def select_chorus_track_for_speaker(
    line: DialogueLine,
    target_spk: str,
    effective_speakers: Sequence[str],
    ready_track_ids: Set[str],
) -> Optional[VoiceTrack]:
    """Localiza `VoiceTrack` por speaker normalizado sem jamais sobrescrever `active_track` de outro personagem."""
    target_key = normalize_speaker_key(target_spk)
    tracks = list(getattr(line, "voice_tracks", None) or [])
    for trk in tracks:
        if normalize_speaker_key(trk.speaker or "") == target_key:
            return trk

    # Fala solo com única faixa: mantém atualização in-place da faixa existente
    if len(tracks) == 1 and len(effective_speakers) <= 1:
        return tracks[0]

    # Em coro, só reaproveita placeholder vazio sem dono no elenco atual (nunca faixa pronta de outro personagem)
    speaker_keys = {normalize_speaker_key(s) for s in effective_speakers}
    for trk in tracks:
        t_key = normalize_speaker_key(trk.speaker or "")
        is_empty_unowned = (
            trk.id not in ready_track_ids
            and not getattr(trk, "audio_file_path", None)
            and (not t_key or t_key not in speaker_keys)
        )
        if is_empty_unowned:
            return trk
    return None


def choose_chorus_root_track(
    line: DialogueLine,
    target_track_id: Optional[str],
    new_duration_ms: int,
    prev_active_track_id: Optional[str],
    effective_speakers: Sequence[str],
    ready_track_ids: Set[str],
) -> Tuple[bool, Optional[VoiceTrack]]:
    """Decide se `target_track` pode atualizar `line.words`/`line.audio_path` ou deve preservar outra faixa."""
    if len(effective_speakers) <= 1:
        return True, None

    other_ready = [
        t
        for t in (getattr(line, "voice_tracks", None) or [])
        if t.id != target_track_id and getattr(t, "enabled", True) and t.id in ready_track_ids
    ]
    if not other_ready:
        return True, None

    prev_primary = next((t for t in other_ready if t.id == prev_active_track_id), None)
    if prev_primary is not None:
        return False, prev_primary

    longest_other = max(other_ready, key=lambda t: int(getattr(t, "duration_ms", 0) or 0))
    if int(getattr(longest_other, "duration_ms", 0) or 0) > int(new_duration_ms or 0):
        return False, longest_other

    return True, None
