# Role: controller
"""Testes de engenharia e propriedades (Spec 0014 — Onda 3: Políticas Puras DSP e Acústica)."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pytest
from hypothesis import given, settings, strategies as st
from scipy import signal

from backend.engine.biquad_envelope_dsp import (
    apply_dynamic_pan_trajectory,
    apply_iir_compressor,
    apply_iir_noise_gate,
    apply_peaking_biquad,
)
from backend.engine.dialogue_hygiene_policy import apply_realtime_dialogue_hygiene
from backend.engine.dialogue_leveler_policy import (
    comp_word_range_between_takes,
    splice_intra_line_word_pause,
)
from backend.engine.dsp_analyzer import DspAnalyzer, apply_true_peak_limiter, measure_true_peak
from backend.engine.elastic_automation_policy import (
    apply_elastic_automation_to_signal,
    resolve_event_keyframes_ms,
)
from backend.engine.loop_crossfade_policy import render_seamless_loop
from backend.engine.mix_anomaly_inspector_policy import (
    apply_master_bus_stage,
    scan_mix_anomalies_and_preflight,
)
from backend.engine.room_tone_policy import extract_room_tone_footprint, generate_room_tone_fill
from backend.engine.scene_convolution_policy import (
    apply_distance_air_absorption,
    apply_scene_ir_convolution,
    build_synthetic_scene_ir,
)
from backend.engine.sfx_surgical_dsp_policy import (
    apply_surgical_sfx_transform,
    build_sfx_sidechain_duck_envelope,
)
from backend.engine.spatial_painter import SpatialPainter
from backend.engine.spatial_stack_policy import process_acoustic_painter_plugin
from backend.models.project import (
    Act,
    AnchoredEvent,
    DialogueLine,
    DuckingProfile,
    ProjectModel,
    Scene,
    SpatialPreset,
    WordToken,
)


def _tone(sr: int = 44100, dur_s: float = 0.5, freq: float = 440.0, amp: float = 0.3, ch: int = 2) -> np.ndarray:
    n = int(sr * dur_s)
    t = np.arange(n, dtype=np.float32) / float(sr)
    wave = (amp * np.sin(2.0 * np.pi * freq * t)).astype(np.float32)
    if ch == 0:
        return wave
    return np.column_stack([wave for _ in range(ch)]).astype(np.float32)


@pytest.mark.parametrize("shape_kind", ["1d", "n1", "n4"])
def test_task1_safe_coercion_mono_n1_and_multichannel_with_nonfinite(shape_kind: str) -> None:
    sr = 44100
    base = _tone(sr=sr, dur_s=0.15, freq=350.0, amp=0.35, ch=0)
    base[5] = np.nan
    base[12] = np.inf
    base[20] = -np.inf
    if shape_kind == "1d":
        buf: np.ndarray = base
    elif shape_kind == "n1":
        buf = base[:, None]
    else:
        buf = np.column_stack([base, -base, base * 0.5, base * 0.2]).astype(np.float32)

    dsp = DspAnalyzer(sample_rate=sr)
    painter = SpatialPainter(sample_rate=sr)
    ir = build_synthetic_scene_ir("Quarto Neutro", sr)
    words = [WordToken(id="w1", text="Um", start_ms=10, end_ms=70), WordToken(id="w2", text="Dois", start_ms=80, end_ms=140)]

    outputs: list[Any] = [
        apply_iir_compressor(buf, sr=sr),
        apply_iir_noise_gate(buf, sr=sr),
        apply_peaking_biquad(buf, sr=sr, gain_db=3.0),
        apply_dynamic_pan_trajectory(buf, pan_start=-0.5, pan_end=0.5),
        dsp.apply_true_peak_limiter(buf, ceiling_dbtp=-1.0, fs=sr),
        dsp.apply_eq_band_solo(buf, center_hz=1000.0),
        painter.apply_spatial_preset(buf, SpatialPreset.LEFT_FAR),
        painter.apply_spectral_auto_ducking(buf, buf, DuckingProfile(enabled=True)),
        process_acoustic_painter_plugin(buf, {"phone_radio_pct": 40.0, "pan_start_pct": -50.0}, sr),
        apply_elastic_automation_to_signal(buf, sr, 0.0, 0.0, None, [{"rel_ms": 20, "ramp_ms": 40, "curve": "LINEAR", "target_gain_db": -6.0, "target_pan": 0.5, "lowpass_hz": 2000.0, "highpass_hz": 150.0}]),
        apply_distance_air_absorption(buf, 60.0, sr),
        apply_scene_ir_convolution(buf, ir, 0.35, sample_rate=sr, tail_samples=441),
        apply_surgical_sfx_transform(buf, sample_rate=sr, fade_in_ms=5, fade_out_ms=10),
        build_sfx_sidechain_duck_envelope(buf, sample_rate=sr, duck_db=-6.0),
        render_seamless_loop(buf, int(sr * 0.3), sample_rate=sr, crossfade_ms=40),
        apply_realtime_dialogue_hygiene(buf, sr, words, 0, "CLEAN", auto_room_tone=True),
        splice_intra_line_word_pause(buf, words, 0, 1, 50, sr)[0],
        comp_word_range_between_takes(buf, words, buf, words, 0, 0, 1, sr, donor_line_start_ms=0)[0],
        extract_room_tone_footprint(buf, sr=sr),
        generate_room_tone_fill(buf, 1024, sr=sr),
        apply_master_bus_stage(buf, gain_db=0.0, ceiling_dbtp=-1.0, mono_check=False, sample_rate=sr),
    ]
    for arr in outputs:
        assert isinstance(arr, np.ndarray)
        assert arr.dtype == np.float32
        assert np.all(np.isfinite(arr))
        if shape_kind in ("n1", "n4"):
            assert arr.ndim == 2 and arr.shape[1] in (1, 2)

    assert isinstance(dsp.find_nearest_zero_crossing(buf, 100), int)
    assert all(math.isfinite(float(x)) for x in dsp.detect_sync_point_ms(buf, sr))
    assert math.isfinite(dsp.measure_integrated_lufs(buf, sr))
    assert all(math.isfinite(float(x)) for x in dsp.measure_true_peak(buf, sr))
    assert dsp.analyze_semantic_xray(buf, "l1") is not None
    health = dsp.measure_mix_health(buf, buf)
    assert math.isfinite(health["integrated_lufs"])

    proj = ProjectModel(acts=[Act(id="a1", title="A1", scenes=[Scene(id="s1", title="S1", lines=[DialogueLine(id="l1", speaker="A", text="Oi", start_ms=0, end_ms=150, words=words)])])])
    rep = scan_mix_anomalies_and_preflight(proj, buf, buf, buf, sr, set())
    assert "mix_anomalies" in rep


def test_task2_true_peak_limiter_blockwise_isolation_and_noise_gate_open_start_hold_hysteresis() -> None:
    sr = 44100
    # 8 segundos a 0.25 com um único pico de +2.5 em t=4.0s
    sig = np.full((sr * 8, 2), 0.25, dtype=np.float32)
    sig[sr * 4, :] = 2.5
    lim = apply_true_peak_limiter(sig, fs=sr, ceiling_dbtp=-1.0)
    _, tp_db = measure_true_peak(lim, sr)
    assert tp_db <= -0.95
    # Trechos distantes (> 1s do pico) devem permanecer intocados sem atenuação global do episódio!
    assert np.allclose(lim[: sr * 2], 0.25, atol=1e-5)
    assert np.allclose(lim[sr * 6 :], 0.25, atol=1e-5)

    # Noise Gate inicia aberto quando já há fala na amostra 0
    t = np.arange(int(sr * 0.6), dtype=np.float32) / float(sr)
    s_open = (0.4 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
    s_open_st = np.column_stack([s_open, s_open])
    gated_open = apply_iir_noise_gate(s_open_st, sr=sr, threshold_db=-25.0, reduction_db=-24.0, attack_ms=20.0, release_ms=80.0, hold_ms=50.0)
    assert abs(float(gated_open[10, 0]) - float(s_open_st[10, 0])) < 1e-3

    # Hold mantém gate aberto após queda abrupta durante hold_ms e histerese evita chatter
    step_down = np.zeros((int(sr * 0.5), 2), dtype=np.float32)
    step_down[: int(sr * 0.1)] = 0.4 * np.sin(2.0 * np.pi * 440.0 * t[: int(sr * 0.1)])[:, None]
    # Nível intermediário dentro da zona de histerese [-28, -22] dBFS (~0.06)
    step_down[int(sr * 0.1) : int(sr * 0.16)] = 0.06 * np.sin(2.0 * np.pi * 440.0 * t[: int(sr * 0.06)])[:, None]
    g_hold = apply_iir_noise_gate(step_down, sr=sr, threshold_db=-22.0, reduction_db=-24.0, attack_ms=2.0, release_ms=40.0, hold_ms=60.0, hysteresis_db=6.0)
    # Na faixa intermediária [0.10..0.15s], histerese + hold mantêm aberto
    rms_mid = float(np.sqrt(np.mean(g_hold[int(sr * 0.11) : int(sr * 0.14)] ** 2)))
    rms_in_mid = float(np.sqrt(np.mean(step_down[int(sr * 0.11) : int(sr * 0.14)] ** 2)))
    assert rms_mid > rms_in_mid * 0.9


@given(
    ceiling=st.floats(min_value=-4.0, max_value=-0.5, allow_nan=False, allow_infinity=False),
    amp=st.floats(min_value=1.0, max_value=4.0, allow_nan=False, allow_infinity=False),
)
@settings(max_examples=12, deadline=None)
def test_task2_property_true_peak_limiter_never_exceeds_ceiling(ceiling: float, amp: float) -> None:
    sr = 24000
    t = np.arange(sr // 2, dtype=np.float32) / float(sr)
    sq = (amp * np.sign(np.sin(2.0 * np.pi * 600.0 * t))).astype(np.float32)
    st_sq = np.column_stack([sq, sq])
    lim = apply_true_peak_limiter(st_sq, fs=sr, ceiling_dbtp=ceiling)
    _, tp_db = measure_true_peak(lim, sr)
    assert tp_db <= ceiling + 0.06


@given(pan=st.floats(min_value=-1.0, max_value=1.0, allow_nan=False, allow_infinity=False))
@settings(max_examples=20, deadline=None)
def test_task3_property_unified_pan_constant_power_minus_3db_center(pan: float) -> None:
    unit = np.ones((256, 2), dtype=np.float32)
    out = apply_dynamic_pan_trajectory(unit, pan_start=pan, pan_end=pan, gain_db=0.0)
    l_val = float(out[128, 0])
    r_val = float(out[128, 1])
    assert math.isclose(l_val * l_val + r_val * r_val, 1.0, rel_tol=1e-4, abs_tol=1e-4)
    assert l_val <= 1.0001 and r_val <= 1.0001


def test_task3_pan_center_and_elastic_automation_no_16db_boost_and_no_filter_clicks() -> None:
    unit = np.ones((256, 2), dtype=np.float32)
    center = apply_dynamic_pan_trajectory(unit, pan_start=0.0, pan_end=0.0, gain_db=0.0)
    assert math.isclose(float(center[0, 0]), math.sqrt(0.5), rel_tol=1e-4)
    assert math.isclose(float(center[0, 1]), math.sqrt(0.5), rel_tol=1e-4)

    sr = 44100
    tone = _tone(sr=sr, dur_s=1.2, freq=500.0, amp=0.5, ch=2)
    # base_pan=+1.0 movendo para -1.0 não pode gerar +16.5 dB de boost!
    kfs_pan = [
        {"rel_ms": 100, "ramp_ms": 400, "curve": "S_CURVE", "target_gain_db": 0.0, "target_pan": -1.0, "lowpass_hz": None, "highpass_hz": None},
    ]
    panned = apply_elastic_automation_to_signal(tone, sr, 0.0, 1.0, None, kfs_pan)
    assert float(np.max(np.abs(panned))) <= 0.501

    # Filtro variável cruzando bypass (20000 -> 500 -> 20000 Hz e 20 -> 1500 -> 20 Hz) sem clique nas fronteiras
    dc_plus_sine = _tone(sr=sr, dur_s=1.0, freq=220.0, amp=0.4, ch=2)
    kfs_flt = [
        {"rel_ms": 100, "ramp_ms": 200, "curve": "LINEAR", "target_gain_db": None, "target_pan": None, "lowpass_hz": 500.0, "highpass_hz": 1200.0},
        {"rel_ms": 500, "ramp_ms": 200, "curve": "LINEAR", "target_gain_db": None, "target_pan": None, "lowpass_hz": 20000.0, "highpass_hz": 20.0},
    ]
    filtered = apply_elastic_automation_to_signal(dc_plus_sine, sr, 0.0, 0.0, None, kfs_flt)
    max_step = float(np.max(np.abs(np.diff(filtered, axis=0))))
    assert max_step < 0.05


def test_task4_causal_ducking_preserves_tail_and_handles_antiphase_voice() -> None:
    sr = 44100
    painter = SpatialPainter(sample_rate=sr)
    bg = _tone(sr=sr, dur_s=3.0, freq=440.0, amp=0.4, ch=2)

    # Voz curta (1.0s) num fundo longo (3.0s) entrando apenas após 0.4s em antifase (L=-R)
    voice_short = np.zeros((sr * 1, 2), dtype=np.float32)
    t_v = np.arange(int(sr * 0.6), dtype=np.float32) / float(sr)
    sig_v = (0.6 * np.sin(2.0 * np.pi * 300.0 * t_v)).astype(np.float32)
    voice_short[int(sr * 0.4) :, 0] = sig_v
    voice_short[int(sr * 0.4) :, 1] = -sig_v  # Antifase!

    prof = DuckingProfile(enabled=True, reduction_db=-12.0, threshold_db=-24.0, attack_ms=15.0, release_ms=120.0, spectral_voice_priority=False)
    ducked = painter.apply_spectral_auto_ducking(bg, voice_short, prof)
    assert ducked.shape == bg.shape  # Não truncou os 2s finais!
    # Antes da voz (t < 0.38s), fundo permanece intocado (causalidade)
    assert np.allclose(ducked[: int(sr * 0.38)], bg[: int(sr * 0.38)], atol=1e-5)
    # Durante voz em antifase (t em 0.6..0.9s), ducking atuou mesmo com L=-R!
    rms_during = float(np.sqrt(np.mean(ducked[int(sr * 0.6) : int(sr * 0.9)] ** 2)))
    rms_bg = float(np.sqrt(np.mean(bg[int(sr * 0.6) : int(sr * 0.9)] ** 2)))
    assert rms_during < rms_bg * 0.45
    # Após release completo (t > 2.0s), cauda preservada idêntica ao original
    assert np.allclose(ducked[int(sr * 2.0) :], bg[int(sr * 2.0) :], atol=1e-5)

    # Sidechain de SFX causal sem vazamento antecipado (> 15ms antes do impacto)
    sfx = np.zeros((sr * 2, 2), dtype=np.float32)
    sfx[sr : sr + int(sr * 0.1)] = _tone(sr=sr, dur_s=0.1, freq=120.0, amp=0.6, ch=2)
    env = build_sfx_sidechain_duck_envelope(sfx, sample_rate=sr, duck_db=-10.0, attack_ms=10, release_ms=200)
    assert np.allclose(env[: int(sr * 0.985)], 1.0, atol=1e-5)
    assert float(np.min(env[sr : sr + int(sr * 0.15)])) < 0.55


def test_task5_convolution_consistent_length_and_partitioned_equivalence() -> None:
    sr = 44100
    ir = build_synthetic_scene_ir("Salao Amplo (Hall)", sr)
    dry_short = _tone(sr=sr, dur_s=0.2, freq=300.0, amp=0.3, ch=2)
    tail = 4410

    out_zero_wet = apply_scene_ir_convolution(dry_short, ir, wet_send_ratio=0.0, sample_rate=sr, tail_samples=tail)
    out_none_ir = apply_scene_ir_convolution(dry_short, np.zeros((0, 2), dtype=np.float32), wet_send_ratio=0.4, sample_rate=sr, tail_samples=tail)
    assert out_zero_wet.shape == (dry_short.shape[0] + tail, 2)
    assert out_none_ir.shape == (dry_short.shape[0] + tail, 2)

    # Sinal longo (> 2 blocos de 65536) comparado com fftconvolve completo
    dry_long = _tone(sr=sr, dur_s=3.5, freq=330.0, amp=0.15, ch=2)
    part_out = apply_scene_ir_convolution(dry_long, ir, wet_send_ratio=0.25, predelay_ms=10, sample_rate=sr, tail_samples=2205)
    delay = int(sr * 0.010)
    ref = np.zeros((dry_long.shape[0] + 2205, 2), dtype=np.float32)
    ref[: dry_long.shape[0]] = dry_long
    for ch in range(2):
        full_c = signal.fftconvolve(dry_long[:, ch], ir[:, ch], mode="full")
        span = ref.shape[0] - delay
        ref[delay:, ch] += (full_c[:span] * 0.25).astype(np.float32)
    assert part_out.shape == ref.shape
    assert float(np.max(np.abs(part_out - ref))) < 1e-4


def test_task6_loop_crossfade_headroom_no_hard_clip_at_099() -> None:
    sr = 44100
    hot = _tone(sr=sr, dur_s=0.5, freq=220.0, amp=0.96, ch=2)
    looped = render_seamless_loop(hot, int(sr * 1.4), sample_rate=sr, crossfade_ms=100)
    assert looped.shape == (int(sr * 1.4), 2)
    assert np.all(np.isfinite(looped))
    assert float(np.max(np.abs(looped))) < 0.985


def test_task7_hygiene_no_33hz_tremor_and_continuous_room_tone() -> None:
    sr = 44100
    n = int(sr * 1.5)
    t = np.arange(n, dtype=np.float32) / float(sr)
    sig = np.zeros((n, 2), dtype=np.float32)
    # Palavra no início e piso tonal contínuo no fim; grande lacuna digital de 0.30s..1.10s
    sig[: int(sr * 0.25)] = (0.3 * np.sin(2.0 * np.pi * 300.0 * t[: int(sr * 0.25)]))[:, None]
    sig[int(sr * 1.2) :] = (0.004 * np.sin(2.0 * np.pi * 110.0 * t[int(sr * 1.2) :]))[:, None]
    words = [WordToken(id="w1", text="Alô", start_ms=0, end_ms=240)]

    cleaned = apply_realtime_dialogue_hygiene(sig, sr, words, 0, "SMOOTH", auto_room_tone=True)
    gap = cleaned[int(sr * 0.35) : int(sr * 1.05)]
    # Subdivide em blocos de 10ms (3x menor que 30ms): nenhum bloco deve cair perto de 0 (tremor de 33Hz)
    win_10ms = int(sr * 0.010)
    rms_blocks = [float(np.sqrt(np.mean(gap[k : k + win_10ms] ** 2))) for k in range(0, gap.shape[0] - win_10ms, win_10ms)]
    assert min(rms_blocks) > 0.0005
    assert max(rms_blocks) / max(min(rms_blocks), 1e-9) < 3.0


def test_task8_leveler_room_tone_pause_and_comping_donor_start_and_span() -> None:
    sr = 44100
    # Take limpo apenas com baixa frequência (200 Hz) para provar que pausa não injeta ruído branco agudo
    t = np.arange(sr, dtype=np.float32) / float(sr)
    clean_take = (0.2 * np.sin(2.0 * np.pi * 200.0 * t)).astype(np.float32)
    clean_take[int(sr * 0.4) : int(sr * 0.55)] = 0.002 * np.sin(2.0 * np.pi * 120.0 * t[int(sr * 0.4) : int(sr * 0.55)])
    take_st = np.column_stack([clean_take, clean_take])
    words = [WordToken(id="w1", text="Um", start_ms=0, end_ms=400), WordToken(id="w2", text="Dois", start_ms=550, end_ms=980)]

    spliced, updated_w, applied_ms = splice_intra_line_word_pause(take_st, words, 0, 1, 250, sr)
    assert applied_ms >= 240 and updated_w[1].start_ms > words[1].start_ms
    inserted = spliced[int(sr * 0.55) : int(sr * 0.75), 0]
    sos_hi = signal.butter(2, 3000.0, btype="highpass", fs=sr, output="sos")
    hi_rms = float(np.sqrt(np.mean(signal.sosfilt(sos_hi, inserted) ** 2)))
    assert hi_rms < 1e-4

    # Comping com donor_line.start_ms = 5000 e pausa de 300ms antes da primeira palavra doador (5300ms)
    primary = _tone(sr=sr, dur_s=1.0, freq=220.0, amp=0.2, ch=2)
    p_words = [WordToken(id="pw1", text="A", start_ms=100, end_ms=450), WordToken(id="pw2", text="B", start_ms=500, end_ms=900)]
    donor = np.zeros((int(sr * 1.2), 2), dtype=np.float32)
    # 0..300ms do doador é silêncio; palavra doadora "A" está em 300..800ms (0.5 amp)
    donor[int(sr * 0.3) : int(sr * 0.85)] = _tone(sr=sr, dur_s=0.55, freq=520.0, amp=0.5, ch=2)
    d_words = [WordToken(id="dw1", text="A", start_ms=5300, end_ms=5800), WordToken(id="dw2", text="B", start_ms=5850, end_ms=6100)]

    comped, comp_words = comp_word_range_between_takes(
        primary, p_words, donor, d_words, line_start_ms=100, start_word_idx=0, end_word_idx=0, sample_rate=sr, donor_line_start_ms=5000
    )
    # Trecho substituído deve conter energia do segmento 300..800ms do doador (não zeros de 0..300ms)
    assert float(np.sqrt(np.mean(comped[: int(sr * 0.3)] ** 2))) > 0.25
    expected_dur_ms = int(round((comped.shape[0] / float(sr)) * 1000.0))
    # O deslocamento da palavra seguinte deve acompanhar o delta físico real do buffer
    delta_audio_ms = int(round(((comped.shape[0] - primary.shape[0]) / float(sr)) * 1000.0))
    assert abs((comp_words[1].end_ms - p_words[1].end_ms) - delta_audio_ms) <= 2
    assert expected_dur_ms > 0


def test_task9_mix_anomaly_inspector_no_false_positive_at_limiter_ceiling() -> None:
    sr = 44100
    hot = _tone(sr=sr, dur_s=1.0, freq=320.0, amp=1.3, ch=2)
    for ceiling_db in (-0.1, -1.0, -2.0):
        limited = apply_master_bus_stage(hot, gain_db=0.0, ceiling_dbtp=ceiling_db, mono_check=False, sample_rate=sr)
        proj = ProjectModel(
            acts=[Act(id="a1", title="A1", scenes=[Scene(id="s1", title="S1", lines=[DialogueLine(id="l1", speaker="A", text="Oi", start_ms=0, end_ms=1000)])])]
        )
        proj.settings.master_ceiling_dbtp = ceiling_db
        rep = scan_mix_anomalies_and_preflight(proj, limited * 0.5, limited * 0.1, limited, sr, set())
        clip_items = [x for x in rep["mix_anomalies"] if x["kind"] == "CLIPPING_PEAK"]
        assert clip_items == [], f"Falso positivo CLIPPING_PEAK em ceiling={ceiling_db}"

    # Pico real acima do ceiling continua sendo detectado
    proj_over = ProjectModel(
        acts=[Act(id="a1", title="A1", scenes=[Scene(id="s1", title="S1", lines=[DialogueLine(id="l1", speaker="A", text="Oi", start_ms=0, end_ms=1000)])])]
    )
    proj_over.settings.master_ceiling_dbtp = -1.0
    rep_over = scan_mix_anomalies_and_preflight(proj_over, hot * 0.4, hot * 0.1, _tone(sr=sr, dur_s=0.5, amp=0.96), sr, set())
    assert any(x["kind"] == "CLIPPING_PEAK" for x in rep_over["mix_anomalies"])
