# Role: test
"""Testes unitários de cobertura para motor de áudio, políticas de DSP, transporte e cache LRU."""

from __future__ import annotations

import math
import threading
from collections import deque
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import numpy as np
import pytest
import soundfile as sf

from backend.engine.audio import stream_transport_mixin as stm_mod
from backend.engine.audio.chorus_breath_cut_policy import (
    _extract_leading_breath_and_cut,
    apply_chorus_fade_edges_stereo,
    build_chorus_word_groups,
    build_synced_canonical_words,
    calibrate_track_words_acoustic_onset,
    compute_macro_phrase_splits_and_breaths,
    detect_segment_acoustic_onset_samp,
    find_chorus_quiet_zero_crossing,
    has_clear_acoustic_valley_across_tracks,
)
from backend.engine.audio.stream_transport_mixin import AudioTransportMixin
from backend.engine.audio.waveform_splice_policy import (
    apply_fade_edges_stereo,
    bounded_sample_rate,
    build_split_monitor_buf,
    ensure_finite_stereo_f32,
    find_quiet_zero_crossing,
    finite_ms,
    ms_int,
    resample_for_stream,
    sanitize_sample_index,
    sanitize_word_tokens,
    signed_idx,
    splice_word_cut_waveform,
    synth_fallback_tone,
    synthesize_earcon,
)
from backend.engine.dsp_analyzer import DspAnalyzer
from backend.engine.export_stem_render_adapter import (
    export_four_stems,
    export_isolated_characters,
    render_isolated_character_fallback,
)
from backend.engine.export_types import ExportOptions
from backend.engine.lru_wav_cache import LruWavCache
from backend.models.project import (
    Act,
    DialogueLine,
    PluginInstance,
    ProjectModel,
    Scene,
    SpatialPreset,
    VoiceCastMember,
    VoiceTrack,
    WordToken,
)


def _sine_stereo(sr: int, dur_sec: float, freq: float = 220.0, amp: float = 0.4) -> np.ndarray:
    n = int(sr * dur_sec)
    t = np.linspace(0.0, dur_sec, n, endpoint=False, dtype=np.float32)
    s = (amp * np.sin(2.0 * np.pi * freq * t)).astype(np.float32)
    return np.column_stack([s, s]).astype(np.float32)


def _export_opts(out_sr: int = 44100, mono_check: bool = False) -> ExportOptions:
    return ExportOptions(
        scope_str="ENTIRE_STORY",
        delivery_str="FOUR_STEMS",
        fmt_str="WAV_24",
        preset_key="-16_PODCAST",
        target_lufs=-16.0,
        out_sr=out_sr,
        master_ceil_db=-1.0,
        master_gain_db=0.0,
        master_mono_check=mono_check,
        do_srt=False,
        do_vtt=False,
        do_txt=False,
        do_embed=False,
        ext=".wav",
    )


# ---------------------------------------------------------------------------
# 1. waveform_splice_policy
# ---------------------------------------------------------------------------


def test_waveform_splice_sanitizers_and_scalar_helpers() -> None:
    dirty = np.array([0.5, float("nan"), float("inf"), float("-inf")], dtype=np.float32)
    st = ensure_finite_stereo_f32(dirty)
    assert st.shape == (4, 2)
    assert st.dtype == np.float32
    assert np.all(np.isfinite(st))

    assert bounded_sample_rate(4000) == 8000
    assert bounded_sample_rate(999999) == 384000
    assert bounded_sample_rate(48000) == 48000

    assert sanitize_sample_index(None, max_index=100, default=7) == 7
    assert sanitize_sample_index(True, max_index=100, default=7) == 7
    assert sanitize_sample_index("bad", max_index=100, default=7) == 7
    assert sanitize_sample_index(float("nan"), max_index=100, default=7) == 7
    assert sanitize_sample_index(float("inf"), max_index=100, default=7) == 100
    assert sanitize_sample_index(float("-inf"), max_index=100, default=7) == 0
    assert sanitize_sample_index(42.6, max_index=100, default=0) == 43

    assert finite_ms(float("nan"), default=15.0) == pytest.approx(15.0)
    assert finite_ms(1e12, default=0.0) == pytest.approx(86400000.0)
    assert ms_int(-50.4, default=0) == -50

    assert signed_idx(None, -1) == -1
    assert signed_idx(False, -2) == -2
    assert signed_idx("nope", -3) == -3
    assert signed_idx(float("nan"), -4) == -4
    assert signed_idx(float("inf"), 0) == 10**9
    assert signed_idx(float("-inf"), 0) == -(10**9)
    assert signed_idx(-12.2, 0) == -12

    assert sanitize_word_tokens(None) == []
    raw_obj = SimpleNamespace(id="", text=None, start_ms=-10, end_ms=5, confidence=float("nan"), deleted=False)
    wt = WordToken(id="w1", text="Olá", start_ms=100, end_ms=300)
    cleaned = sanitize_word_tokens([wt, raw_obj], fallback_ms=50)
    assert len(cleaned) == 2
    assert cleaned[0].id == "w1" and cleaned[0] is not wt
    assert cleaned[1].id == "w_1" and cleaned[1].text == "" and cleaned[1].start_ms == 0 and cleaned[1].end_ms == 5


def test_waveform_splice_fades_zero_crossing_resample_monitor_and_tones() -> None:
    sr = 16000
    tone = _sine_stereo(sr, 0.2, freq=200.0, amp=0.5)
    faded = apply_fade_edges_stereo(tone, fade_ms=10.0, sr=sr)
    assert faded.shape == tone.shape
    assert np.max(np.abs(faded[0])) == pytest.approx(0.0, abs=1e-5)
    assert np.max(np.abs(faded[-1])) == pytest.approx(0.0, abs=1e-5)

    no_fade = apply_fade_edges_stereo(tone, fade_ms=0.0, sr=sr)
    assert np.allclose(no_fade, tone)

    # Zero-crossing silencioso: coloca silêncio no meio do sinal
    sig = _sine_stereo(sr, 0.25, freq=300.0, amp=0.6)
    sig[1800:2400] = 0.0
    zc = find_quiet_zero_crossing(sig, target_samp=2000, sr=sr, search_ms=40.0)
    assert 1500 <= zc <= 2600
    assert find_quiet_zero_crossing(np.zeros((2, 2), dtype=np.float32), 0, sr) == 0
    # Janela curta cai no branch else (mono.shape[0] <= win * 2)
    zc_short = find_quiet_zero_crossing(sig[:80], target_samp=40, sr=sr, search_ms=1.0)
    assert 0 <= zc_short <= 80

    # Resample: mesma taxa, taxa diferente comum e razão com denominador grande (>2048)
    same = resample_for_stream(tone, sr, sr)
    assert same.shape == tone.shape
    up = resample_for_stream(tone, 16000, 24000)
    assert up.shape[0] == pytest.approx(int(tone.shape[0] * 1.5), abs=4)
    odd = resample_for_stream(tone, 44100, 44101)
    assert odd.shape[1] == 2 and np.all(np.isfinite(odd))

    # Split monitor adiciona 3ms de atraso apenas no canal direito
    mon = build_split_monitor_buf(tone, sr, sr)
    delay = int(sr * 0.003)
    assert np.allclose(mon[:, 0], tone[:, 0])
    assert np.allclose(mon[:delay, 1], 0.0)
    assert np.allclose(mon[delay:, 1], tone[:-delay, 1])

    # Earcons e tom de contingência
    for kind in ("marker", "boundary", "clipping"):
        ec = synthesize_earcon(kind, sr)
        assert ec.shape == (int(sr * 0.03), 2) and np.all(np.isfinite(ec))
    fb = synth_fallback_tone(sr, dur_sec=0.05, freq_hz=440.0, amp=0.3)
    assert fb.shape == (int(sr * 0.05), 2) and np.max(np.abs(fb)) <= 0.31


def test_splice_word_cut_waveform_all_branches() -> None:
    sr = 16000
    # 1) Buffer vazio
    empty_out, orig_ms, new_ms = splice_word_cut_waveform(np.zeros((0, 2), dtype=np.float32), 0, 10, sr)
    assert empty_out.shape == (int(sr * 0.1), 2)
    assert orig_ms == 50 and new_ms >= 50

    sig = _sine_stereo(sr, 0.5, freq=250.0, amp=0.5)
    # 2) Corte no meio (ambas as partes >= xfade_l)
    mid_out, orig_m, new_m = splice_word_cut_waveform(sig, 2000, 5000, sr, crossfade_ms=10.0)
    assert mid_out.shape[0] < sig.shape[0]
    assert orig_m == 500 and new_m < orig_m

    # 3) Corte deixando bordas curtas (< xfade_l em pelo menos um lado)
    short_out, _, _ = splice_word_cut_waveform(sig, 20, sig.shape[0] - 20, sr, crossfade_ms=20.0)
    assert short_out.shape[1] == 2 and np.all(np.isfinite(short_out))

    # 4) Corte no final (reduz duração preservando amostras finitas)
    tail_out, _, tail_ms = splice_word_cut_waveform(sig, 4000, sig.shape[0], sr, crossfade_ms=10.0)
    assert tail_out.shape[0] < sig.shape[0] and tail_ms < orig_m and np.all(np.isfinite(tail_out))

    # 5) Corte no início (p_cut vazio, post_c > 0 -> aplica fade-in inicial)
    const_sig = np.full((8000, 2), 0.4, dtype=np.float32)
    head_out, _, _ = splice_word_cut_waveform(const_sig, 0, 4000, sr, crossfade_ms=10.0)
    assert head_out.shape[0] <= const_sig.shape[0] - 3500 and np.max(np.abs(head_out[0])) == pytest.approx(0.0, abs=1e-4)

    # 6) Corte total (início a fim produz 10ms de silêncio de segurança)
    all_out, _, _ = splice_word_cut_waveform(const_sig, 0, const_sig.shape[0], sr, crossfade_ms=10.0)
    assert all_out.shape == (max(1, int(sr * 0.01)), 2) and float(np.max(np.abs(all_out))) == 0.0


# ---------------------------------------------------------------------------
# 2. chorus_breath_cut_policy
# ---------------------------------------------------------------------------


def test_chorus_breath_cut_policy_onset_valleys_groups_and_calibration() -> None:
    sr = 16000
    # Cria sinal com silêncio inicial, respiração suave (100ms..260ms), vale e voz forte (360ms..900ms)
    sig = np.zeros((int(sr * 1.2), 2), dtype=np.float32)
    t_breath = np.linspace(0.0, 0.14, int(sr * 0.14), endpoint=False, dtype=np.float32)
    breath = (0.012 * np.sin(2.0 * np.pi * 600.0 * t_breath)).astype(np.float32)
    sig[int(sr * 0.08) : int(sr * 0.08) + breath.size] = np.column_stack([breath, breath])

    t_voice = np.linspace(0.0, 0.5, int(sr * 0.5), endpoint=False, dtype=np.float32)
    voice = (0.35 * np.sin(2.0 * np.pi * 240.0 * t_voice)).astype(np.float32)
    sig[int(sr * 0.38) : int(sr * 0.38) + voice.size] = np.column_stack([voice, voice])

    faded = apply_chorus_fade_edges_stereo(sig[:800], sr, fade_ms=8.0)
    assert faded.shape == (800, 2)

    onset = detect_segment_acoustic_onset_samp(sig, sr, expected_samp=int(sr * 0.35), max_search_ms=600.0)
    assert 0 <= onset < sig.shape[0]

    # find_chorus_quiet_zero_crossing: janela normal, janela curta e buffer minúsculo
    zc = find_chorus_quiet_zero_crossing(sig, sr, 200.0, 380.0)
    assert 0 <= zc <= sig.shape[0]
    assert find_chorus_quiet_zero_crossing(np.zeros((2, 2), dtype=np.float32), sr, 0.0, 100.0) == 0
    zc_tiny = find_chorus_quiet_zero_crossing(sig[:60], sr, 0.0, 2.0)
    assert 0 <= zc_tiny <= 60

    # Extração de respiração inicial
    cut_s, breath_seg, breath_onset = _extract_leading_breath_and_cut(sig, sr, 400, 880, 0)
    assert cut_s > 0
    assert breath_seg is not None and breath_seg.shape[1] == 2
    assert breath_onset >= 0

    # Sem respiração mas com w0_s_ms > 240ms cai no quiet zero-crossing
    clean_sig = np.zeros((int(sr * 1.0), 2), dtype=np.float32)
    clean_sig[int(sr * 0.4) : int(sr * 0.8)] = _sine_stereo(sr, 0.4, amp=0.35)
    cut_clean, b_none, b_zero = _extract_leading_breath_and_cut(clean_sig, sr, 400, 800, 0)
    assert cut_clean > 0 and b_none is None and b_zero == 0

    # w0_s_ms <= 180ms retorna (0, None, 0)
    assert _extract_leading_breath_and_cut(clean_sig, sr, 100, 500, 0) == (0, None, 0)

    # Calibração de ataque acústico: offline synth não altera; com e sem meta_json válido
    w_list = [
        WordToken(id="w1", text="Atenção", start_ms=100, end_ms=700),
        WordToken(id="w2", text="agora", start_ms=760, end_ms=1100),
    ]
    off_res = calibrate_track_words_acoustic_onset(clean_sig, sr, w_list, t_base=0, is_offline_synth=True, has_valid_meta_json=True)
    assert off_res[0].start_ms == 100

    cal_meta = calibrate_track_words_acoustic_onset(clean_sig, sr, w_list, t_base=0, is_offline_synth=False, has_valid_meta_json=True)
    assert cal_meta[0].start_ms >= 300 and cal_meta[0].end_ms >= cal_meta[0].start_ms + 40

    cal_no_meta = calibrate_track_words_acoustic_onset(clean_sig, sr, w_list, t_base=0, is_offline_synth=False, has_valid_meta_json=False)
    assert cal_no_meta[0].start_ms >= 300
    cal_single = calibrate_track_words_acoustic_onset(clean_sig, sr, [w_list[0]], t_base=0, is_offline_synth=False, has_valid_meta_json=False)
    assert cal_single[0].end_ms >= cal_single[0].start_ms + 120

    # has_clear_acoustic_valley_across_tracks e build_chorus_word_groups
    assert has_clear_acoustic_valley_across_tracks(sr, [], [], 0, 0) is True
    assert has_clear_acoustic_valley_across_tracks(sr, [clean_sig], [w_list], 0, -1) is True
    valley_res = has_clear_acoustic_valley_across_tracks(sr, [clean_sig], [w_list], 0, 0)
    assert isinstance(valley_res, bool)

    assert build_chorus_word_groups([], 0, 0, "SUBBLOCKS", sr=sr) == []
    assert build_chorus_word_groups(w_list, 2, 1, "SUBBLOCKS", sr=sr) == []
    groups = build_chorus_word_groups(w_list, 0, 1, "SUBBLOCKS", sr=sr, track_raws=[clean_sig], track_words_list=[w_list], s0=0)
    assert len(groups) >= 1 and groups[0][0] == 0 and groups[-1][1] == 1

    # compute_macro_phrase_splits_and_breaths (vazio, 2 macro-frases e faixa sem palavras)
    empty_splits = compute_macro_phrase_splits_and_breaths([], [], [], 0, 0, 0, 0, sr)
    assert empty_splits == ([], [], [])

    w3 = [
        WordToken(id="w1", text="Um", start_ms=380, end_ms=520),
        WordToken(id="w2", text="dois", start_ms=600, end_ms=760),
        WordToken(id="w3", text="três", start_ms=850, end_ms=1050),
    ]
    splits, b_segs, b_onsets = compute_macro_phrase_splits_and_breaths(
        [sig, clean_sig],
        [w3, []],
        [(0, 0), (1, 2)],
        idx_a=0,
        idx_b=2,
        total_words=3,
        s0=0,
        sr=sr,
    )
    assert len(splits) == 2 and len(splits[0]) == 3
    assert splits[0][0] <= splits[0][1] <= splits[0][2]
    assert splits[1][2] == clean_sig.shape[0]
    assert b_segs[0] is not None and b_onsets[0] >= 0

    # idx_a > 0 e idx_b < total_words - 1 usa _valley_cut_between nas extremidades
    mid_splits, _, _ = compute_macro_phrase_splits_and_breaths(
        [sig], [w3], [(1, 1)], idx_a=1, idx_b=1, total_words=3, s0=0, sr=sr,
    )
    assert 0 <= mid_splits[0][0] <= mid_splits[0][1] <= sig.shape[0]

    # build_synced_canonical_words
    canon_empty = build_synced_canonical_words(w3, [], s0=0)
    assert [w.text for w in canon_empty] == ["Um", "dois", "três"]
    t2_words = [
        WordToken(id="w1", text="Um", start_ms=360, end_ms=650),
        WordToken(id="w2", text="dois", start_ms=590, end_ms=780),
        WordToken(id="w3", text="três", start_ms=830, end_ms=1080),
    ]
    synced = build_synced_canonical_words(w3, [w3, t2_words], s0=0)
    assert synced[0].start_ms == 360
    assert synced[0].end_ms <= 590
    assert synced[2].end_ms == 1080


# ---------------------------------------------------------------------------
# 3. AudioTransportMixin (stream_transport_mixin)
# ---------------------------------------------------------------------------


class _FakeStreamer:
    def __init__(self) -> None:
        self.active_gen: Optional[int] = 1
        self.cancel_count = 0

    def cancel(self) -> None:
        self.cancel_count += 1
        self.active_gen = None

    def is_active(self, gen_id: int) -> bool:
        return self.active_gen == gen_id


class _FakeOutputStream:
    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs
        self.active = False
        self.stopped = False
        self.closed = False

    def start(self) -> None:
        self.active = True

    def stop(self) -> None:
        self.active = False
        self.stopped = True

    def close(self) -> None:
        self.closed = True


class _FakeSoundDevice:
    def __init__(self, fail_sr: Optional[int] = None) -> None:
        self.default = SimpleNamespace(device=(0, 3))
        self.fail_sr = fail_sr
        self.created: List[_FakeOutputStream] = []

    def query_devices(self, device: Optional[int] = None, kind: Optional[str] = None) -> Dict[str, Any]:
        _ = (device, kind)
        return {"default_samplerate": 48000.0}

    def OutputStream(self, **kwargs: Any) -> _FakeOutputStream:
        if self.fail_sr is not None and kwargs.get("samplerate") == self.fail_sr:
            raise RuntimeError("sr não suportada")
        st = _FakeOutputStream(**kwargs)
        self.created.append(st)
        return st


class _DummyTransportHost(AudioTransportMixin):
    def __init__(self, sr: int = 16000) -> None:
        self.sr = sr
        self._stream_sr = sr
        self._pb_lock = threading.Lock()
        self._stream_init_lock = threading.Lock()
        self._pb_buffer: Optional[np.ndarray] = None
        self._pb_pos = 0
        self._pb_loop = False
        self._pb_queue: deque[tuple[np.ndarray, Optional[int]]] = deque()
        self._pb_played_samples = 0
        self._pb_stream_gen = 0
        self._pb_abs_start_ms: Optional[int] = None
        self._pb_context: Any = None
        self._monitor_buffer: Optional[np.ndarray] = None
        self._monitor_pos = 0
        self._stream: Optional[Any] = None
        self._monitor_stream: Optional[Any] = None
        self._recording_stream: Optional[Any] = None
        self.split_monitoring_enabled = False
        self.main_output_device_id: Optional[int] = None
        self.monitor_output_device_id: Optional[int] = None
        self._opened_default_out_dev: Optional[int] = None
        self._headless_test_stream_disabled = True
        self._streamer = _FakeStreamer()


def test_stream_transport_callbacks_queue_loop_and_stop_cursor_sync() -> None:
    host = _DummyTransportHost(sr=1000)
    word1 = WordToken(id="w1", text="Primeiro", start_ms=1000, end_ms=1500)
    word2 = WordToken(id="w2", text="Segundo", start_ms=1500, end_ms=2000)
    line = DialogueLine(id="l1", speaker="ANA", text="Primeiro Segundo", start_ms=1000, end_ms=2000, words=[word1, word2])
    scene = Scene(id="sc1", title="Cena 1", lines=[line])
    proj = ProjectModel(id="p1", title="Teste", acts=[Act(id="a1", title="Ato 1", scenes=[scene])])

    # Sem áudio tocando: callback preenche com zero
    out = np.ones((8, 2), dtype=np.float32)
    host._main_stream_callback(out, 8, None, None)
    assert np.allclose(out, 0.0)
    assert host.get_playback_position_ms() is None
    assert host.is_timeline_playing() is False

    # Reprodução com loop e split-monitoring
    host.split_monitoring_enabled = True
    buf = np.full((6, 2), 0.5, dtype=np.float32)
    host._route_and_play_playback_buffer(buf, proj, abs_start_ms=1000, played_duration_ms=6, loop=True, preserve_pos_samples=2)
    assert host.is_timeline_playing() is True
    assert host.get_playback_position_ms() == 1002

    # Callback principal em loop dá wrap-around no buffer
    loop_out = np.zeros((10, 2), dtype=np.float32)
    host._main_stream_callback(loop_out, 10, None, None)
    assert np.allclose(loop_out, 0.5)

    # Callback de monitoração em loop e depois sem loop (esvazia monitor_buffer)
    mon_out = np.zeros((10, 2), dtype=np.float32)
    host._monitor_stream_callback(mon_out, 10, None, None)
    assert mon_out.shape == (10, 2)
    host._pb_loop = False
    host._monitor_pos = 4
    mon_tail = np.ones((6, 2), dtype=np.float32)
    host._monitor_stream_callback(mon_tail, 6, None, None)
    assert np.allclose(mon_tail[2:], 0.0)
    assert host._monitor_buffer is None

    # Streaming contínuo com enqueue_playback_chunk e avanço de fila
    host._streamer.active_gen = 7
    chunk1 = np.full((500, 2), 0.25, dtype=np.float32)
    chunk2 = np.full((500, 2), 0.75, dtype=np.float32)
    host._play_buffer_nonblocking(chunk1, abs_start_ms=1000, loop=False, stream_gen=7)
    assert host.enqueue_playback_chunk(7, chunk2, chunk_start_ms=1600) is True
    assert host.enqueue_playback_chunk(99, chunk2) is False
    assert host.pending_playback_chunks_count(7) == 1
    assert host.pending_playback_chunks_count(99) == -1

    # Consome 600 amostras (500 do chunk1 + 100 do chunk2)
    stream_out = np.zeros((600, 2), dtype=np.float32)
    host._main_stream_callback(stream_out, 600, None, None)
    assert np.allclose(stream_out[:500], 0.25)
    assert np.allclose(stream_out[500:], 0.75)
    assert host.get_playback_position_ms() == 1700

    # stop_playback sincroniza cursor na palavra "Segundo" (1500..2000)
    stop_res = host.stop_playback(proj)
    assert stop_res["ok"] is True
    assert stop_res["line_id"] == "l1"
    assert stop_res["word_id"] == "w2"
    assert proj.cursor_ms == 1700
    assert proj.selected_word_id == "w2"

    host.close()
    assert host._pb_buffer is None


def test_stream_transport_init_streams_and_split_monitoring(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_sd = _FakeSoundDevice(fail_sr=16000)
    monkeypatch.setattr(stm_mod, "has_sounddevice", lambda: True)
    monkeypatch.setattr(stm_mod, "get_sounddevice", lambda: fake_sd)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)

    host = _DummyTransportHost(sr=16000)
    host._headless_test_stream_disabled = False
    res = host.set_split_monitoring(True, main_device_id=1, monitor_device_id=2)
    assert res["status"] == "ok"
    assert host._stream is not None
    assert host._monitor_stream is not None
    # Como 16000 falhou no mock, caiu para 48000 (default_samplerate do dispositivo)
    assert host._stream_sr == 48000
    assert host._opened_default_out_dev == 3

    host.close()
    assert host._stream is None and host._monitor_stream is None


# ---------------------------------------------------------------------------
# 4. export_stem_render_adapter
# ---------------------------------------------------------------------------


def test_export_four_stems_separated_and_fallback_buses(tmp_path: Path) -> None:
    sr = 16000
    voice_bus = _sine_stereo(sr, 0.5, freq=220.0, amp=0.25)
    sfx_bus = _sine_stereo(sr, 0.5, freq=440.0, amp=0.15)
    amb_bus = _sine_stereo(sr, 0.5, freq=110.0, amp=0.10)
    music_bus = _sine_stereo(sr, 0.5, freq=330.0, amp=0.12)
    dsp = DspAnalyzer(sample_rate=sr)

    written: List[tuple[Path, tuple[int, ...], int]] = []

    def fake_write(path: Path, arr: np.ndarray, fmt: Any, out_sr: int) -> int:
        written.append((path, arr.shape, out_sr))
        path.write_bytes(b"RIFF" + b"\x00" * 32)
        return 36

    # Caso A: motor com barramentos separados e mono check ativo
    engine_sep = SimpleNamespace(_cached_sfx_bus=sfx_bus, _cached_amb_bus=amb_bus, _cached_music_bus=music_bus)
    files_a = export_four_stems(
        engine_sep, voice_bus, sfx_bus, tmp_path, "ep1", 0, voice_bus.shape[0],
        _export_opts(out_sr=sr, mono_check=True), sr, dsp, fake_write,
    )
    assert len(files_a) == 4
    assert {f["stem_name"] for f in files_a} == {"stem_voices", "stem_sfx", "stem_ambience", "stem_music"}
    assert all(f["size_bytes"] == 36 and f["type"] == "STEM" for f in files_a)

    # Caso B: motor mock sem _cached_sfx_bus (usa fallback bg_bus sem somar em dobro)
    engine_simple = SimpleNamespace()
    files_b = export_four_stems(
        engine_simple, voice_bus, sfx_bus, tmp_path, "ep2", 0, voice_bus.shape[0],
        _export_opts(out_sr=sr, mono_check=False), sr, dsp, fake_write,
    )
    assert len(files_b) == 4
    assert len(written) == 8


def test_export_isolated_characters_native_and_fallback(tmp_path: Path) -> None:
    sr = 16000
    wav_a = _sine_stereo(sr, 0.3, freq=260.0, amp=0.3)
    wav_b = _sine_stereo(sr, 0.3, freq=390.0, amp=0.3)

    t1 = VoiceTrack(id="trk-1", speaker="ANA", audio_file_path="ana_t1.wav", enabled=True, time_offset_ms=50)
    t2 = VoiceTrack(id="trk-2", speaker="BRUNO", audio_file_path="bruno_t2.wav", enabled=True)
    line_multi = DialogueLine(
        id="l1",
        speaker="ANA",
        text="Juntos",
        start_ms=100,
        end_ms=500,
        voice_tracks=[t1, t2],
        active_track_id="trk-1",
        fx_chain=[PluginInstance(instance_id="fx1", plugin_id="eq", name="EQ", enabled=True)],
    )
    line_pre = DialogueLine(
        id="l2",
        speaker="ANA",
        text="Antes do recorte",
        start_ms=0,
        end_ms=300,
        audio_path="ana_pre.wav",
    )
    scene = Scene(id="sc1", title="Cena 1", lines=[line_multi, line_pre])
    proj = ProjectModel(
        id="p-iso",
        title="Isolado",
        acts=[Act(id="a1", title="Ato 1", scenes=[scene])],
        voice_cast={
            "ANA": VoiceCastMember(
                speaker="ANA",
                voice_id="v-ana",
                voice_name="Ana",
                fx_chain=[PluginInstance(instance_id="fx-cast", plugin_id="comp", name="Comp", enabled=True)],
            )
        },
    )

    class _FakeVstHost:
        def process_chain_with_auto_gain(self, audio: np.ndarray, chain: Any) -> tuple[np.ndarray, float]:
            _ = chain
            return audio * 0.9, 0.0

    class _FakePainter:
        def apply_spatial_preset(self, audio: np.ndarray, preset: SpatialPreset, pan: float, gain_db: float) -> np.ndarray:
            _ = (preset, pan, gain_db)
            return audio

    class _FallbackEngine:
        vst_host = _FakeVstHost()
        painter = _FakePainter()

        def _load_wav_cached(self, path_s: str) -> Optional[np.ndarray]:
            if path_s in ("ana_t1.wav", "ana_pre.wav"):
                return wav_a
            if path_s == "bruno_t2.wav":
                return wav_b
            return None

    # Testa diretamente o fallback com recorte t_start_ms > abs_ms (line_pre)
    fb_buf = render_isolated_character_fallback(
        proj, _FallbackEngine(), "ANA", [line_multi, line_pre], t_start_ms=50, buf_len_samples=sr, base_sr=sr,
    )
    assert fb_buf.shape == (sr, 2)
    assert float(np.max(np.abs(fb_buf))) > 0.05

    # Testa export_isolated_characters via fallback e via método nativo render_isolated_character_bus
    dsp = DspAnalyzer(sample_rate=sr)

    def write_fn(p: Path, arr: np.ndarray, fmt: Any, out_sr: int) -> int:
        _ = (fmt, out_sr)
        p.write_bytes(arr[:4].tobytes())
        return p.stat().st_size

    out_fb = export_isolated_characters(
        proj, _FallbackEngine(), [scene], [line_multi, line_pre], tmp_path, "fb", 0, sr, _export_opts(out_sr=sr), sr, dsp, write_fn,
    )
    assert {item["speaker"] for item in out_fb} == {"ANA", "BRUNO"}
    assert all(item["type"] == "CHARACTER_TRACK" and item["size_bytes"] > 0 for item in out_fb)

    native_calls: List[str] = []

    class _NativeEngine:
        def render_isolated_character_bus(
            self, project: ProjectModel, char_name: str, active_lines: Any, target_scenes: Any, t_start_ms: int, buf_len_samples: int,
        ) -> np.ndarray:
            _ = (project, active_lines, target_scenes, t_start_ms)
            native_calls.append(char_name)
            return _sine_stereo(sr, buf_len_samples / float(sr), amp=0.2)

    out_nat = export_isolated_characters(
        proj, _NativeEngine(), [scene], [line_multi], tmp_path, "nat", 0, sr, _export_opts(out_sr=sr), sr, dsp, write_fn,
    )
    assert sorted(native_calls) == ["ANA", "BRUNO"]
    assert len(out_nat) == 2


# ---------------------------------------------------------------------------
# 5. LruWavCache
# ---------------------------------------------------------------------------


def test_lru_wav_cache_dict_interface_eviction_readonly_and_disk_loading(tmp_path: Path) -> None:
    # Mínimo de max_bytes é 64 KiB
    cache = LruWavCache(target_sr=16000, max_bytes=1024)
    assert cache.max_bytes == 64 * 1024
    assert len(cache) == 0
    assert (123 in cache) is False  # chave não-str

    # Put com sanitização NaN/Inf, cópia isolada em get/__getitem__ e visão readonly
    a1 = np.full((6000, 2), 0.25, dtype=np.float32)  # 48.000 bytes
    a1[0, 0] = float("nan")
    cache["k1"] = a1
    assert "k1" in cache
    assert list(cache) == ["k1"]
    assert cache.current_bytes == a1.nbytes

    got_copy = cache["k1"]
    assert got_copy[0, 0] == 0.0
    got_copy[1, 0] = 0.99
    assert cache.get("k1")[1, 0] == pytest.approx(0.25)

    ro = cache.get_readonly("k1")
    assert ro is not None and ro.flags.writeable is False
    assert cache.get_readonly("missing") is None

    # Inserir segundo item que excede 64 KiB despeja "k1" por LRU
    a2 = np.full((6000, 2), 0.5, dtype=np.float32)  # 48.000 bytes -> 48k + 48k > 65.536
    cache.put("k2", a2)
    assert "k1" not in cache
    assert "k2" in cache
    assert cache.current_bytes == a2.nbytes

    # Ignora tipos que não sejam np.ndarray
    cache.put("ignored", "not-an-array")  # type: ignore[arg-type]
    assert "ignored" not in cache

    # del e pop
    del cache["k2"]
    assert len(cache) == 0 and cache.current_bytes == 0
    assert cache.pop("missing", None) is None

    # Carregamento do disco: mono com resample (8k -> 16k), 4 canais (trunca para 2), arquivo ausente e corrompido
    mono_wav = tmp_path / "mono_8k.wav"
    sf.write(str(mono_wav), np.linspace(-0.2, 0.2, 800, dtype=np.float32), 8000)

    quad_wav = tmp_path / "quad_16k.wav"
    sf.write(str(quad_wav), np.full((400, 4), 0.1, dtype=np.float32), 16000)

    corrupt_wav = tmp_path / "corrupt.wav"
    corrupt_wav.write_bytes(b"not a valid wav")

    # get_duration_samples antes de carregar (lê cabeçalho + cacheia _dur_cache)
    assert cache.get_duration_samples(None) == 0
    assert cache.get_duration_samples(str(tmp_path / "nao_existe.wav")) == 0
    assert cache.get_duration_samples(str(corrupt_wav)) == 0
    dur_mono = cache.get_duration_samples(str(mono_wav))
    assert dur_mono == 1600
    # Segunda chamada atinge _dur_cache
    assert cache.get_duration_samples(str(mono_wav)) == 1600

    loaded_mono = cache.load(str(mono_wav))
    assert loaded_mono is not None
    assert loaded_mono.shape == (1600, 2)
    assert loaded_mono.dtype == np.float32
    assert cache.get_duration_samples(str(mono_wav)) == 1600

    # load_readonly retorna visão sem escrita em cache hit e miss
    ro_quad = cache.load_readonly(str(quad_wav))
    assert ro_quad is not None and ro_quad.shape == (400, 2) and ro_quad.flags.writeable is False
    assert cache.load_readonly(str(quad_wav)) is ro_quad
    assert cache.load_readonly(None) is None
    assert cache.load(str(corrupt_wav)) is None

    cache.clear()
    assert len(cache) == 0 and cache.current_bytes == 0
