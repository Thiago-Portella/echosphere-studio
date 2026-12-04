# Role: test
"""Testes baseados em propriedades (Hypothesis) para políticas puras do Echosphere Studio."""

from __future__ import annotations

import copy
import math
from types import SimpleNamespace
from typing import Any, Dict, List

import numpy as np
from hypothesis import given, settings, strategies as st

from backend.engine.audio.timeline_ripple_policy import (
    resolve_event_timeline_window,
    ripple_subsequent_lines,
    shift_line_and_following_by_ms,
    update_tokens_for_cut,
)
from backend.engine.audio.waveform_splice_policy import (
    apply_fade_edges_stereo,
    splice_word_cut_waveform,
)
from backend.engine.dsp.loudness_lufs_policy import (
    measure_integrated_lufs_for_sr,
    normalize_lufs_for_sr,
)
from backend.models.project import (
    Act,
    AnchoredEvent,
    DialogueLine,
    ProjectModel,
    Scene,
    StemLayer,
    WordToken,
)
from backend.models.schema.dialogue_migration_policy import (
    migrate_legacy_voice_track_dict,
)
from backend.services.legacy_migration import (
    migrate_legacy_emotion_in_line_dict,
)
from backend.services.command_parser_policy import (
    _normalize_text,
    _parse_offset_and_entry_mode,
    collapse_normalized,
    extract_after_prefix,
)
from backend.services.undo_coalesce_policy import (
    build_undo_coalesce_key,
    should_coalesce_undo,
)
from ui_wx.panels.script.selection_policy import (
    build_selection_context_info,
    compute_word_selection_step,
    is_inside_selection,
    resolve_selection,
)

PROP_SETTINGS = settings(derandomize=True, max_examples=40, deadline=None)


def _make_two_line_project(
    start1: int,
    dur1: int,
    gap: int,
    dur2: int,
) -> ProjectModel:
    end1 = start1 + dur1
    start2 = end1 + gap
    end2 = start2 + dur2
    mid1 = start1 + dur1 // 2
    mid2 = start2 + dur2 // 2
    l1 = DialogueLine(
        id="l1",
        speaker="Ana",
        text="primeira fala",
        start_ms=start1,
        end_ms=end1,
        words=[
            WordToken(id="w1", text="primeira", start_ms=start1, end_ms=mid1),
            WordToken(id="w2", text="fala", start_ms=mid1, end_ms=end1),
        ],
    )
    l2 = DialogueLine(
        id="l2",
        speaker="Beto",
        text="segunda fala",
        start_ms=start2,
        end_ms=end2,
        words=[
            WordToken(id="w3", text="segunda", start_ms=start2, end_ms=mid2),
            WordToken(id="w4", text="fala", start_ms=mid2, end_ms=end2),
        ],
    )
    sc = Scene(id="sc1", title="Cena 1", lines=[l1, l2])
    return ProjectModel(id="p1", title="Teste", acts=[Act(id="a1", title="Ato 1", scenes=[sc])])


def _make_flat_lines(n_lines: int, words_per_line: int) -> List[Dict[str, Any]]:
    flat: List[Dict[str, Any]] = []
    t = 0
    for li in range(n_lines):
        words = []
        l_start = t
        for wi in range(words_per_line):
            w_start = t
            w_end = t + 200
            words.append(
                SimpleNamespace(
                    id=f"l{li}_w{wi}",
                    text=f"pal{li}_{wi}",
                    start_ms=w_start,
                    end_ms=w_end,
                )
            )
            t = w_end
        ln = SimpleNamespace(
            id=f"l{li}",
            start_ms=l_start,
            end_ms=t,
            words=words,
        )
        flat.append({"scene": SimpleNamespace(id="sc0"), "line": ln})
        t += 100
    return flat


# =====================================================================
# 1. waveform_splice_policy
# =====================================================================


@PROP_SETTINGS
@given(
    n_frames=st.integers(min_value=1200, max_value=4800),
    frac_start=st.floats(min_value=0.0, max_value=0.8, allow_nan=False, allow_infinity=False),
    frac_len=st.floats(min_value=0.05, max_value=0.5, allow_nan=False, allow_infinity=False),
    amp=st.floats(min_value=0.0, max_value=1.5, allow_nan=False, allow_infinity=False),
    freq_hz=st.floats(min_value=80.0, max_value=1200.0, allow_nan=False, allow_infinity=False),
    sr=st.sampled_from([16000, 22050, 44100, 48000]),
    crossfade_ms=st.floats(min_value=0.0, max_value=30.0, allow_nan=False, allow_infinity=False),
)
def test_prop_waveform_splice_preserves_finite_stereo_and_bounds(
    n_frames: int,
    frac_start: float,
    frac_len: float,
    amp: float,
    freq_hz: float,
    sr: int,
    crossfade_ms: float,
) -> None:
    t = np.arange(n_frames, dtype=np.float32) / float(sr)
    sig = (amp * np.sin(2.0 * np.pi * freq_hz * t)).astype(np.float32)
    stereo = np.column_stack([sig, sig * np.float32(0.8)]).astype(np.float32)

    cut_start = int(n_frames * frac_start)
    cut_end = min(n_frames, max(cut_start, int(n_frames * min(1.0, frac_start + frac_len))))

    spliced, orig_ms, new_ms = splice_word_cut_waveform(
        stereo, cut_start, cut_end, sr=sr, crossfade_ms=crossfade_ms
    )

    assert spliced.ndim == 2
    assert spliced.shape[1] == 2
    assert spliced.dtype == np.float32
    assert np.all(np.isfinite(spliced))
    assert 0 <= spliced.shape[0] <= n_frames
    assert orig_ms >= 50
    assert new_ms >= 50


@PROP_SETTINGS
@given(
    n_frames=st.integers(min_value=0, max_value=2000),
    fade_ms=st.floats(min_value=0.0, max_value=50.0, allow_nan=False, allow_infinity=False),
    amp=st.floats(min_value=-2.0, max_value=2.0, allow_nan=False, allow_infinity=False),
    sr=st.sampled_from([8000, 24000, 44100, 48000]),
)
def test_prop_apply_fade_edges_stereo_finite_and_shape_preserved(
    n_frames: int,
    fade_ms: float,
    amp: float,
    sr: int,
) -> None:
    buf = np.full((n_frames, 2), amp, dtype=np.float32)
    out = apply_fade_edges_stereo(buf, fade_ms=fade_ms, sr=sr)

    assert out.shape == (n_frames, 2)
    assert out.dtype == np.float32
    assert np.all(np.isfinite(out))
    if n_frames > 0:
        assert float(np.max(np.abs(out))) <= abs(amp) + 1e-4


# =====================================================================
# 2. timeline_ripple_policy
# =====================================================================


@PROP_SETTINGS
@given(
    start1=st.integers(min_value=0, max_value=5000),
    dur1=st.integers(min_value=400, max_value=4000),
    gap=st.integers(min_value=0, max_value=2000),
    dur2=st.integers(min_value=400, max_value=4000),
    delta_ms=st.integers(min_value=1, max_value=3000),
)
def test_prop_shift_line_and_following_round_trip(
    start1: int,
    dur1: int,
    gap: int,
    dur2: int,
    delta_ms: int,
) -> None:
    proj = _make_two_line_project(start1, dur1, gap, dur2)
    sc = proj.acts[0].scenes[0]
    orig_snapshot = [
        (ln.start_ms, ln.end_ms, [(w.start_ms, w.end_ms) for w in ln.words])
        for ln in sc.lines
    ]

    shift_line_and_following_by_ms(proj, "l1", delta_ms)
    for ln in sc.lines:
        assert 0 <= ln.start_ms <= ln.end_ms
        for w in ln.words:
            assert 0 <= w.start_ms <= w.end_ms

    shift_line_and_following_by_ms(proj, "l1", -delta_ms)
    after_snapshot = [
        (ln.start_ms, ln.end_ms, [(w.start_ms, w.end_ms) for w in ln.words])
        for ln in sc.lines
    ]
    assert after_snapshot == orig_snapshot


@PROP_SETTINGS
@given(
    start1=st.integers(min_value=0, max_value=4000),
    dur1=st.integers(min_value=400, max_value=3000),
    gap=st.integers(min_value=0, max_value=2000),
    dur2=st.integers(min_value=400, max_value=3000),
    delta_ms=st.integers(min_value=-5000, max_value=5000),
)
def test_prop_ripple_subsequent_lines_preserves_target_and_monotonic_bounds(
    start1: int,
    dur1: int,
    gap: int,
    dur2: int,
    delta_ms: int,
) -> None:
    proj = _make_two_line_project(start1, dur1, gap, dur2)
    sc = proj.acts[0].scenes[0]
    l1_before = (sc.lines[0].start_ms, sc.lines[0].end_ms)

    ripple_subsequent_lines(proj, "l1", delta_ms)

    assert (sc.lines[0].start_ms, sc.lines[0].end_ms) == l1_before
    l2 = sc.lines[1]
    assert 0 <= l2.start_ms <= l2.end_ms
    for w in l2.words:
        assert 0 <= w.start_ms <= w.end_ms


@PROP_SETTINGS
@given(
    start1=st.integers(min_value=0, max_value=5000),
    dur1=st.integers(min_value=400, max_value=3000),
    offset_ms=st.integers(min_value=-3000, max_value=3000),
    event_dur=st.integers(min_value=0, max_value=4000),
    layer=st.sampled_from([StemLayer.SFX, StemLayer.AMBIENCE, StemLayer.MUSIC]),
    loop_scene=st.booleans(),
)
def test_prop_resolve_event_timeline_window_non_negative_and_ordered(
    start1: int,
    dur1: int,
    offset_ms: int,
    event_dur: int,
    layer: StemLayer,
    loop_scene: bool,
) -> None:
    proj = _make_two_line_project(start1, dur1, 200, 600)
    ev = AnchoredEvent(
        id="ev1",
        name="Efeito Teste",
        asset_path="assets/sfx_library/teste.wav",
        scene_id="sc1",
        anchor_word_id="w1",
        layer=layer,
        offset_ms=offset_ms,
        duration_ms=event_dur,
        loop_scene=loop_scene,
    )
    proj.acts[0].scenes[0].scene_events = [ev]

    s_ms, e_ms = resolve_event_timeline_window(proj, ev)
    assert s_ms >= 0
    assert e_ms >= s_ms


@PROP_SETTINGS
@given(
    n_words=st.integers(min_value=2, max_value=8),
    cut_idx=st.integers(min_value=0, max_value=7),
)
def test_prop_update_tokens_for_cut_keeps_ordered_non_negative_tokens(
    n_words: int,
    cut_idx: int,
) -> None:
    idx = cut_idx % n_words
    words = [
        WordToken(id=f"w{i}", text=f"t{i}", start_ms=i * 300, end_ms=i * 300 + 250)
        for i in range(n_words)
    ]
    target = words[idx]
    kept = update_tokens_for_cut(
        words=words,
        cut_s_ms=target.start_ms,
        cut_e_ms=target.end_ms,
        cut_dur_ms=target.end_ms - target.start_ms,
        line_start_ms=0,
        line_end_ms=n_words * 300,
        is_sel=False,
        target_wid=target.id,
    )
    assert len(kept) == n_words - 1
    assert all(w.id != target.id for w in kept)
    for w in kept:
        assert 0 <= w.start_ms < w.end_ms


# =====================================================================
# 3. loudness_lufs_policy
# =====================================================================


@PROP_SETTINGS
@given(
    n_frames=st.integers(min_value=64, max_value=4410),
    channels=st.sampled_from([1, 2]),
    amp=st.floats(min_value=0.0, max_value=20.0, allow_nan=False, allow_infinity=False),
    freq_hz=st.floats(min_value=120.0, max_value=3000.0, allow_nan=False, allow_infinity=False),
    sr=st.sampled_from([16000, 24000, 44100, 48000]),
)
def test_prop_measure_lufs_never_nan_and_silence_floor(
    n_frames: int,
    channels: int,
    amp: float,
    freq_hz: float,
    sr: int,
) -> None:
    t = np.arange(n_frames, dtype=np.float32) / float(sr)
    mono = (amp * np.sin(2.0 * np.pi * freq_hz * t)).astype(np.float32)
    audio = mono if channels == 1 else np.column_stack([mono, mono]).astype(np.float32)

    lufs = measure_integrated_lufs_for_sr(audio, sr_default=sr)
    assert math.isfinite(lufs)
    if amp == 0.0:
        assert lufs == -70.0


@PROP_SETTINGS
@given(
    n_frames=st.integers(min_value=8000, max_value=12000),
    amp=st.floats(min_value=0.0, max_value=4.0, allow_nan=False, allow_infinity=False),
    target_lufs=st.floats(min_value=-28.0, max_value=-10.0, allow_nan=False, allow_infinity=False),
    ceiling_dbtp=st.floats(min_value=-3.0, max_value=-0.5, allow_nan=False, allow_infinity=False),
)
def test_prop_normalize_lufs_finite_shape_and_gain_direction(
    n_frames: int,
    amp: float,
    target_lufs: float,
    ceiling_dbtp: float,
) -> None:
    sr = 16000
    t = np.arange(n_frames, dtype=np.float32) / float(sr)
    mono = (amp * np.sin(2.0 * np.pi * 1000.0 * t)).astype(np.float32)
    stereo = np.column_stack([mono, mono]).astype(np.float32)

    before_lufs = measure_integrated_lufs_for_sr(stereo, sr_default=sr)
    out, gain_db, final_lufs = normalize_lufs_for_sr(
        stereo, sr_default=sr, target_lufs=target_lufs, ceiling_dbtp=ceiling_dbtp
    )

    assert out.shape == stereo.shape
    assert np.all(np.isfinite(out))
    assert math.isfinite(gain_db)
    assert math.isfinite(final_lufs)

    if before_lufs <= -69.5:
        assert gain_db == 0.0
    else:
        expected_gain = round(target_lufs - before_lufs, 2)
        assert abs(gain_db - expected_gain) <= 0.02
        if target_lufs > before_lufs + 0.2:
            assert gain_db > 0.0
        elif target_lufs < before_lufs - 0.2:
            assert gain_db < 0.0


# =====================================================================
# 4. command_parser_policy
# =====================================================================


@PROP_SETTINGS
@given(text=st.text(min_size=0, max_size=120))
def test_prop_nfkd_normalization_is_idempotent_and_safe(text: str) -> None:
    n1 = _normalize_text(text)
    n2 = _normalize_text(n1)
    assert n1 == n2

    c1 = collapse_normalized(text)
    c2 = collapse_normalized(c1)
    assert c1 == c2
    assert "  " not in c1


@PROP_SETTINGS
@given(
    prefix=st.sampled_from(["sfx", "ambiente", "música", "cortar silêncio", "pausa"]),
    arg=st.text(min_size=0, max_size=60),
)
def test_prop_extract_after_prefix_and_offset_parser_never_raise(
    prefix: str,
    arg: str,
) -> None:
    cmd = f"{prefix} {arg}"
    extracted = extract_after_prefix(cmd, [prefix])
    assert extracted is not None
    assert isinstance(extracted, str)

    offset_ms, entry_mode, cleaned = _parse_offset_and_entry_mode(cmd)
    assert isinstance(offset_ms, int)
    assert entry_mode in ("RIPPLE", "OVERLAP")
    assert isinstance(cleaned, str)


# =====================================================================
# 5. undo_coalesce_policy e dialogue_migration_policy
# =====================================================================


@PROP_SETTINGS
@given(
    domain=st.text(alphabet=st.characters(min_codepoint=97, max_codepoint=122), min_size=1, max_size=12),
    target_id=st.text(alphabet=st.characters(min_codepoint=48, max_codepoint=122), min_size=1, max_size=12),
    field_group=st.text(alphabet=st.characters(min_codepoint=97, max_codepoint=122), min_size=0, max_size=10),
    t0=st.floats(min_value=0.0, max_value=1e7, allow_nan=False, allow_infinity=False),
    dt=st.floats(min_value=-1000.0, max_value=2000.0, allow_nan=False, allow_infinity=False),
    window=st.floats(min_value=0.0, max_value=1500.0, allow_nan=False, allow_infinity=False),
)
def test_prop_undo_coalesce_window_and_key_invariants(
    domain: str,
    target_id: str,
    field_group: str,
    t0: float,
    dt: float,
    window: float,
) -> None:
    key = build_undo_coalesce_key(domain, target_id, field_group)
    assert key != ""
    t1 = t0 + dt

    same_key_result = should_coalesce_undo(key, t0, key, t1, window_ms=window)
    expected = 0.0 <= (t1 - t0) <= window
    assert same_key_result is expected

    other_key = key + "_other"
    assert should_coalesce_undo(key, t0, other_key, t1, window_ms=window) is False
    assert should_coalesce_undo("", t0, key, t1, window_ms=window) is False
    assert should_coalesce_undo(key, t0, "", t1, window_ms=window) is False


@PROP_SETTINGS
@given(
    emotion=st.sampled_from([
        None,
        "",
        "NEUTRO",
        "SUSSURRANDO",
        "URGENTE",
        "ASSUSTADO",
        "IRONICO",
        "EPICO",
        "MELANCOLICO",
        "SOLENE",
        "CUSTOM_MOOD",
    ]),
    text=st.text(min_size=0, max_size=60),
    speaker=st.sampled_from(["", "Ana", "Ana e Beto", "Locutor"]),
)
def test_prop_dialogue_migration_emotion_cue_is_idempotent(
    emotion: Any,
    text: str,
    speaker: str,
) -> None:
    raw: Dict[str, Any] = {
        "id": "line-prop-1",
        "speaker": speaker,
        "text": text,
        "emotion_cue": emotion,
        "stability_override": 0.4,
        "style_override": 0.6,
    }
    emo_once = migrate_legacy_emotion_in_line_dict(copy.deepcopy(raw))
    emo_twice = migrate_legacy_emotion_in_line_dict(copy.deepcopy(emo_once))
    assert emo_twice == emo_once

    once = migrate_legacy_voice_track_dict(copy.deepcopy(raw))
    twice = migrate_legacy_voice_track_dict(copy.deepcopy(once))
    thrice = migrate_legacy_voice_track_dict(copy.deepcopy(twice))

    assert twice["text"] == once["text"]
    assert twice["emotion_cue"] == once["emotion_cue"]
    assert twice["speakers"] == once["speakers"]
    assert twice["voice_tracks"] == once["voice_tracks"]
    assert thrice == twice
    if emotion not in (None, "") and str(emotion).strip().upper() not in ("", "NEUTRO"):
        assert once["emotion_cue"] == "NEUTRO"
        assert once["stability_override"] is None
        assert once["style_override"] is None
        if not text.strip().startswith("[") and "//" not in text:
            assert once["text"].startswith("[")


# =====================================================================
# 6. selection_policy
# =====================================================================


@PROP_SETTINGS
@given(
    n_lines=st.integers(min_value=1, max_value=8),
    words_per_line=st.integers(min_value=1, max_value=8),
    line_idx=st.integers(min_value=0, max_value=7),
    anchor_w=st.integers(min_value=0, max_value=7),
    focus_w=st.integers(min_value=0, max_value=7),
    probe_g=st.integers(min_value=-1, max_value=9),
    probe_w=st.integers(min_value=-1, max_value=9),
)
def test_prop_word_selection_order_membership_and_clear(
    n_lines: int,
    words_per_line: int,
    line_idx: int,
    anchor_w: int,
    focus_w: int,
    probe_g: int,
    probe_w: int,
) -> None:
    flat = _make_flat_lines(n_lines, words_per_line)
    li = line_idx % n_lines
    aw = anchor_w % words_per_line
    fw = focus_w % words_per_line
    ln = flat[li]["line"]

    sel = {
        "kind": "words",
        "line_id": ln.id,
        "anchor_word_id": ln.words[aw].id,
        "focus_word_id": ln.words[fw].id,
    }
    res = resolve_selection(flat, sel)
    assert res is not None
    assert res["a"] == min(aw, fw)
    assert res["b"] == max(aw, fw)
    assert res["a"] <= res["b"]
    assert res["start_ms"] <= res["end_ms"]

    expected_inside = (probe_g == li) and (res["a"] <= probe_w <= res["b"])
    assert is_inside_selection(flat, probe_g, probe_w, res) is expected_inside

    assert resolve_selection(flat, None) is None
    assert is_inside_selection(flat, probe_g, probe_w, None) is False
    assert build_selection_context_info(flat, None, False) == ([], None)


@PROP_SETTINGS
@given(
    n_lines=st.integers(min_value=1, max_value=8),
    anchor_g=st.integers(min_value=0, max_value=7),
    focus_g=st.integers(min_value=0, max_value=7),
    probe_g=st.integers(min_value=-1, max_value=9),
    probe_w=st.integers(min_value=0, max_value=5),
)
def test_prop_line_selection_order_membership_and_context(
    n_lines: int,
    anchor_g: int,
    focus_g: int,
    probe_g: int,
    probe_w: int,
) -> None:
    flat = _make_flat_lines(n_lines, words_per_line=3)
    ag = anchor_g % n_lines
    fg = focus_g % n_lines

    sel = {
        "kind": "lines",
        "anchor_line_id": flat[ag]["line"].id,
        "focus_line_id": flat[fg]["line"].id,
    }
    res = resolve_selection(flat, sel)
    assert res is not None
    assert res["ga"] == min(ag, fg)
    assert res["gb"] == max(ag, fg)
    assert res["ga"] <= res["gb"]
    assert res["start_ms"] <= res["end_ms"]
    assert len(res["line_ids"]) == res["gb"] - res["ga"] + 1

    expected_inside = res["ga"] <= probe_g <= res["gb"]
    assert is_inside_selection(flat, probe_g, probe_w, res) is expected_inside

    ids, ctx = build_selection_context_info(flat, res, expected_inside)
    if expected_inside:
        assert ids == res["line_ids"]
        assert ctx is not None and ctx["kind"] == "lines"
    else:
        assert ids == [] and ctx is None


@PROP_SETTINGS
@given(
    n_words=st.integers(min_value=1, max_value=10),
    word_idx=st.integers(min_value=0, max_value=9),
    step=st.integers(min_value=-5, max_value=5),
)
def test_prop_compute_word_selection_step_clamps_within_bounds(
    n_words: int,
    word_idx: int,
    step: int,
) -> None:
    flat = _make_flat_lines(1, words_per_line=n_words)
    ln = flat[0]["line"]
    wi = word_idx % n_words

    final_w, final_sel, existed = compute_word_selection_step(
        None, ln.id, ln.words, wi, step
    )
    assert existed is False
    assert 0 <= final_w < n_words
    res = resolve_selection(flat, final_sel)
    assert res is not None
    assert res["a"] <= res["b"]
