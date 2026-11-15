# Role: policy
"""Testes TDD da Onda 1 (Spec 0001):
1. Cache LRU de WAVs em RAM com teto em bytes (`LruWavCache`).
2. Cache granular de mixagem por Cena (`SceneMixCache`) com invalidação seletiva.
3. Bridge C ABI (`VSTPluginMain` 64-bit) para DLLs VST2 locais e Compressor/Gate com envelope IIR real (`attack_ms`/`release_ms`) + Biquads.
4. Extração e preenchimento de Room Tone em cortes/pausas de gravações (`mic`/`file`) vs. silêncio puro em vozes sintéticas (`elevenlabs`).
5. Trajetória de Pan Inicial -> Pan Final (`pan_end`) no `SpatialPainter`, `AnchoredEvent` e `NaturalCommandParser`.
"""

from __future__ import annotations

from pathlib import Path
import numpy as np
import soundfile as sf

from backend.engine.biquad_envelope_dsp import (
    apply_dynamic_pan_trajectory,
    apply_iir_compressor,
    apply_iir_noise_gate,
    apply_peaking_biquad,
)
from backend.engine.lru_wav_cache import LruWavCache
from backend.engine.room_tone_policy import (
    extract_room_tone_footprint,
    generate_room_tone_fill,
    should_apply_room_tone,
)
from backend.engine.scene_mix_cache import SceneMixCache
from backend.engine.spatial_painter import SpatialPainter
from backend.engine.vst2_native_bridge import Vst2NativeBridge
from backend.models.project import (
    Act,
    AnchoredEvent,
    DialogueLine,
    ProjectModel,
    Scene,
    SpatialPreset,
    StemLayer,
    VoiceTrack,
    WordToken,
)


def test_scenario_1_lru_wav_cache_eviction_and_stereo_resample(tmp_path: Path) -> None:
    """Cenário 1 (Spec 0001): Evicção determinística no LruWavCache respeitando max_bytes."""
    sr = 44100
    mono_22k = (0.25 * np.sin(np.linspace(0, 20 * np.pi, 22050, dtype=np.float32))).astype(np.float32)
    wav1 = tmp_path / "one.wav"
    wav2 = tmp_path / "two.wav"
    wav3 = tmp_path / "three.wav"
    sf.write(str(wav1), mono_22k, 22050)
    sf.write(str(wav2), mono_22k, 22050)
    sf.write(str(wav3), mono_22k, 22050)

    # 1 segundo estéreo float32 @ 44.1kHz = 44100 * 2 * 4 = 352.800 bytes
    # Com teto de 800.000 bytes, cabem no máximo 2 arquivos simultâneos
    cache = LruWavCache(target_sr=sr, max_bytes=800_000)
    buf1 = cache.load(str(wav1))
    assert buf1 is not None
    assert buf1.ndim == 2 and buf1.shape[1] == 2
    assert abs(buf1.shape[0] - 44100) <= 2

    buf2 = cache.load(str(wav2))
    assert buf2 is not None
    assert len(cache) == 2
    assert cache.current_bytes <= 800_000

    # Tocar no wav1 torna wav2 o menos recentemente usado (LRU)
    _ = cache.get(str(wav1))
    buf3 = cache.load(str(wav3))
    assert buf3 is not None
    assert cache.current_bytes <= 800_000
    assert str(wav1) in cache
    assert str(wav3) in cache
    assert str(wav2) not in cache
    del cache[str(wav1)]
    assert str(wav1) not in cache


def test_scenario_2_scene_mix_cache_selective_invalidation() -> None:
    """Cenário 2 (Spec 0001): Editar a Cena 2 mantém o cache da Cena 1 intacto."""
    sc1 = Scene(
        id="sc-1",
        title="Cena 1",
        lines=[DialogueLine(id="l-1", speaker="NARRADOR", text="Olá", start_ms=0, end_ms=1000, gain_db=0.0)],
    )
    sc2 = Scene(
        id="sc-2",
        title="Cena 2",
        lines=[DialogueLine(id="l-2", speaker="NARRADOR", text="Mundo", start_ms=1200, end_ms=2200, gain_db=0.0)],
    )
    proj = ProjectModel(id="p-test", title="Teste", acts=[Act(id="a-1", title="Ato 1", scenes=[sc1, sc2])])

    sc_cache = SceneMixCache(max_scenes=16)
    sig1 = sc_cache.compute_scene_signature(proj, sc1)
    sig2 = sc_cache.compute_scene_signature(proj, sc2)

    dummy_voice = np.ones((4410, 2), dtype=np.float32) * 0.1
    dummy_sfx = np.zeros((4410, 2), dtype=np.float32)
    dummy_amb = np.zeros((4410, 2), dtype=np.float32)
    dummy_mus = np.zeros((4410, 2), dtype=np.float32)

    sc_cache.put("sc-1", sig1, dummy_voice, dummy_sfx, dummy_amb, dummy_mus)
    sc_cache.put("sc-2", sig2, dummy_voice, dummy_sfx, dummy_amb, dummy_mus)

    # Modifica apenas a Cena 2
    sc2.lines[0].gain_db = 3.0
    new_sig1 = sc_cache.compute_scene_signature(proj, sc1)
    new_sig2 = sc_cache.compute_scene_signature(proj, sc2)

    assert sc_cache.get("sc-1", new_sig1) is not None
    assert sc_cache.get("sc-2", new_sig2) is None


def test_scenario_3_iir_envelope_compressor_and_vst2_native_bridge() -> None:
    """Cenário 3 (Spec 0001): Envelope temporal real (attack_ms lento vs rápido) e Bridge VST2 64-bit."""
    sr = 44100
    # Sinal com degrau abrupto: 50ms baixo (-30 dBFS) seguido de 100ms alto (-1 dBFS)
    n_low = int(sr * 0.05)
    n_high = int(sr * 0.10)
    t_low = np.linspace(0, 0.05, n_low, endpoint=False, dtype=np.float32)
    t_high = np.linspace(0, 0.10, n_high, endpoint=False, dtype=np.float32)
    sig_mono = np.concatenate([
        0.03 * np.sin(2 * np.pi * 440 * t_low),
        0.89 * np.sin(2 * np.pi * 440 * t_high),
    ]).astype(np.float32)
    sig = np.column_stack([sig_mono, sig_mono])

    fast_out = apply_iir_compressor(
        sig, sr=sr, threshold_db=-18.0, ratio=6.0, attack_ms=1.0, release_ms=120.0, makeup_db=0.0
    )
    slow_out = apply_iir_compressor(
        sig, sr=sr, threshold_db=-18.0, ratio=6.0, attack_ms=80.0, release_ms=120.0, makeup_db=0.0
    )

    assert not np.any(np.isnan(fast_out)) and not np.any(np.isnan(slow_out))
    # Nos primeiros 8ms após o degrau, o compressor com ataque lento (80ms) deixa passar mais energia
    # do transiente inicial do que o compressor de ataque instantâneo (1ms)
    window_8ms = int(sr * 0.008)
    rms_fast_transient = float(np.sqrt(np.mean(fast_out[n_low : n_low + window_8ms] ** 2)))
    rms_slow_transient = float(np.sqrt(np.mean(slow_out[n_low : n_low + window_8ms] ** 2)))
    assert rms_slow_transient > rms_fast_transient

    # Testa Peaking Biquad e Gate IIR
    eq_out = apply_peaking_biquad(sig, sr=sr, freq_hz=1000.0, gain_db=4.0, q=1.0)
    gate_out = apply_iir_noise_gate(sig, sr=sr, threshold_db=-20.0, reduction_db=-18.0, attack_ms=2.0, release_ms=60.0)
    assert eq_out.shape == sig.shape and not np.any(np.isnan(eq_out))
    assert gate_out.shape == sig.shape and not np.any(np.isnan(gate_out))

    # Testa carregamento nativo VST2 64-bit em assets/plugins/gband.dll
    dll_path = Path(__file__).resolve().parent.parent.parent / "assets" / "plugins" / "gband.dll"
    if dll_path.exists():
        bridge = Vst2NativeBridge(sample_rate=sr)
        vst_out = bridge.process_dll(dll_path, sig[:2048], normalized_params=[0.3, 0.7, 1.0])
        assert vst_out is not None
        assert vst_out.shape == (2048, 2)
        assert not np.any(np.isnan(vst_out))


def test_scenario_4_room_tone_extraction_and_fill_policy() -> None:
    """Cenário 4 (Spec 0001): Room Tone extraído em takes mic/file e 0.0 em takes elevenlabs."""
    sr = 44100
    rng = np.random.default_rng(42)
    # 500ms de fala com 200ms de piso de sala (-50 dBFS) no início
    room_floor = (rng.normal(0.0, 0.003, size=(int(sr * 0.2), 2))).astype(np.float32)
    voice_burst = (0.4 * np.sin(np.linspace(0, 100 * np.pi, int(sr * 0.3), dtype=np.float32)))[:, None]
    voice_stereo = np.hstack([voice_burst, voice_burst]).astype(np.float32)
    mic_take = np.vstack([room_floor, voice_stereo])

    line_mic = DialogueLine(
        id="l-mic",
        speaker="ATOR",
        text="Fala gravada",
        start_ms=0,
        end_ms=500,
        generation_source="MIC_RECORDING",
        is_recorded=True,
        voice_tracks=[VoiceTrack(id="t-1", source_type="mic", enabled=True)],
    )
    line_tts = DialogueLine(
        id="l-tts",
        speaker="NARRADOR",
        text="Fala sintética",
        start_ms=0,
        end_ms=500,
        generation_source="ELEVENLABS",
        is_recorded=False,
    )

    assert should_apply_room_tone(line_mic, auto_room_tone_enabled=True) is True
    assert should_apply_room_tone(line_tts, auto_room_tone_enabled=True) is False
    assert should_apply_room_tone(line_mic, auto_room_tone_enabled=False) is False

    footprint = extract_room_tone_footprint(mic_take, sr=sr)
    assert footprint.shape[1] == 2
    fill = generate_room_tone_fill(footprint, target_samples=int(sr * 0.25), sr=sr)
    assert fill.shape == (int(sr * 0.25), 2)
    fill_rms = float(np.sqrt(np.mean(fill ** 2)))
    assert 0.0005 < fill_rms < 0.02


def test_scenario_5_dynamic_pan_trajectory_left_to_right() -> None:
    """Cenário 5 (Spec 0001): Trajetória de Pan Inicial (-0.8) até Pan Final (+0.8)."""
    sr = 44100
    n = sr  # 1 segundo
    t = np.linspace(0, 1.0, n, endpoint=False, dtype=np.float32)
    mono = (0.5 * np.sin(2 * np.pi * 300 * t)).astype(np.float32)
    stereo = np.column_stack([mono, mono])

    panned = apply_dynamic_pan_trajectory(stereo, pan_start=-0.8, pan_end=0.8, gain_db=0.0)
    assert panned.shape == stereo.shape

    head = panned[: int(sr * 0.15)]
    tail = panned[-int(sr * 0.15) :]
    head_l = float(np.sqrt(np.mean(head[:, 0] ** 2)))
    head_r = float(np.sqrt(np.mean(head[:, 1] ** 2)))
    tail_l = float(np.sqrt(np.mean(tail[:, 0] ** 2)))
    tail_r = float(np.sqrt(np.mean(tail[:, 1] ** 2)))

    assert head_l > head_r * 2.0
    assert tail_r > tail_l * 2.0

    painter = SpatialPainter(sample_rate=sr)
    painted = painter.apply_spatial_preset(
        stereo, SpatialPreset.CENTER_CLOSE, pan=-0.8, gain_db=0.0, pan_end=0.8
    )
    p_head_l = float(np.sqrt(np.mean(painted[:4000, 0] ** 2)))
    p_head_r = float(np.sqrt(np.mean(painted[:4000, 1] ** 2)))
    p_tail_l = float(np.sqrt(np.mean(painted[-4000:, 0] ** 2)))
    p_tail_r = float(np.sqrt(np.mean(painted[-4000:, 1] ** 2)))
    assert p_head_l > p_head_r
    assert p_tail_r > p_tail_l

    # Testa comando na Paleta: '/sfx passos pan -0.8 a +0.8'
    import copy
    import backend.main as bm

    proj_copy = copy.deepcopy(bm.state.project)
    res_cmd = bm.state.cmd_parser.execute("/sfx passos pan -0.8 a +0.8", proj_copy)
    assert res_cmd["ok"] is True
    ev_dict = res_cmd["event"]
    assert abs(float(ev_dict["pan"]) - (-0.8)) < 1e-3
    assert abs(float(ev_dict["pan_end"]) - 0.8) < 1e-3


def test_scenario_6_noise_gate_attack_ms_and_pan_mono_preservation() -> None:
    """Valida attack_ms real no Noise Gate e preservação de mono no Pan Trajectory."""
    sr = 44100
    n = sr // 2
    # Sinal que começa silencioso e sobe abruptamente
    t = np.linspace(0, 0.5, n, dtype=np.float32)
    step_sig = np.zeros(n, dtype=np.float32)
    step_sig[n // 4 :] = 0.5 * np.sin(2 * np.pi * 440 * t[n // 4 :])

    # Gate com ataque ultrarrápido (0.5ms) vs ataque lento (150ms)
    fast_gate = apply_iir_noise_gate(step_sig, sr=sr, threshold_db=-30.0, reduction_db=-24.0, attack_ms=0.5, release_ms=50.0)
    slow_gate = apply_iir_noise_gate(step_sig, sr=sr, threshold_db=-30.0, reduction_db=-24.0, attack_ms=150.0, release_ms=50.0)

    # Logo após a subida, o gate rápido deve deixar passar mais energia que o lento
    probe_start = n // 4
    probe_end = probe_start + int(sr * 0.02)
    fast_rms = float(np.sqrt(np.mean(fast_gate[probe_start:probe_end] ** 2)))
    slow_rms = float(np.sqrt(np.mean(slow_gate[probe_start:probe_end] ** 2)))
    assert fast_rms > slow_rms * 1.5

    # Testa preservação de mono na trajetória de pan
    mono_in = np.sin(2 * np.pi * 200 * t).astype(np.float32)
    mono_panned = apply_dynamic_pan_trajectory(mono_in, pan_start=-0.5, pan_end=0.5, gain_db=0.0)
    assert mono_panned.ndim == 1
    assert mono_panned.shape == mono_in.shape


def test_scenario_7_nyquist_dsp_parameters_responsiveness() -> None:
    """Valida sensibilidade matemática dos 4 plugins Nyquist aos seus parâmetros."""
    from backend.engine.vst_host import VstHostEngine

    vst = VstHostEngine(sample_rate=44100)
    # Testa Repair Channel com blend_pct diferente
    broken = np.zeros((4410, 2), dtype=np.float32)
    broken[:, 0] = np.sin(np.linspace(0, 10, 4410))
    p1 = vst.create_plugin_instance("nyquist.repair_channel")
    for p in p1.parameters:
        if p.id == "blend_pct":
            p.value = 10.0
    out_low = vst._process_single_plugin(broken, p1)

    p2 = vst.create_plugin_instance("nyquist.repair_channel")
    for p in p2.parameters:
        if p.id == "blend_pct":
            p.value = 100.0
    out_high = vst._process_single_plugin(broken, p2)
    assert not np.allclose(out_low, out_high)

    # Testa StudioFadeOut com high_cut_sweep_hz diferente
    noise = np.random.default_rng(42).normal(0.0, 0.2, (8820, 2)).astype(np.float32)
    f1 = vst.create_plugin_instance("nyquist.studiofadeout")
    for p in f1.parameters:
        if p.id == "high_cut_sweep_hz":
            p.value = 500.0
    out_dark = vst._process_single_plugin(noise, f1)

    f2 = vst.create_plugin_instance("nyquist.studiofadeout")
    for p in f2.parameters:
        if p.id == "high_cut_sweep_hz":
            p.value = 9000.0
    out_bright = vst._process_single_plugin(noise, f2)
    assert not np.allclose(out_dark, out_bright)


def test_scenario_8_export_four_stems_shared_gain(tmp_path: Path) -> None:
    """Valida que ExportDelivery.FOUR_STEMS não amplifica ambiência sutis isoladamente."""
    from backend.engine.export_service import ExportDelivery, ExportFormat, ExportScope, ExportService, LufsPreset

    service = ExportService(sample_rate=44100)

    class MockEngine:
        def __init__(self) -> None:
            self.sr = 44100
            n = 44100 * 2
            # Voz alta (-18 LUFS) e ambiência muito suave (-50 LUFS)
            v = np.column_stack([np.sin(np.linspace(0, 200, n)), np.sin(np.linspace(0, 200, n))]) * 0.4
            amb = np.random.default_rng(1).normal(0.0, 0.002, (n, 2)).astype(np.float32)
            self._cached_voice_bus = v.astype(np.float32)
            self._cached_amb_bus = amb
            self._cached_sfx_bus = np.zeros_like(amb)
            self._cached_music_bus = np.zeros_like(amb)
            self.vst_host = None
            self.painter = None

        def render_full_mix(self, proj: Any) -> Any:
            bg = self._cached_amb_bus + self._cached_sfx_bus + self._cached_music_bus
            return self._cached_voice_bus, bg, {}

    proj = ProjectModel(id="proj_1", title="StemsTest")
    act = Act(id="act_1", title="A1")
    sc = Scene(id="sc_1", title="S1")
    sc.lines.append(DialogueLine(id="l1", speaker="Ana", text="Olá", start_ms=0, end_ms=1800))
    act.scenes.append(sc)
    proj.acts.append(act)

    res = service.export_project(
        project=proj,
        audio_engine=MockEngine(),
        scope=ExportScope.ENTIRE_STORY,
        delivery=ExportDelivery.FOUR_STEMS,
        audio_format=ExportFormat.WAV_24,
        lufs_preset=LufsPreset.PODCAST_16,
        export_subtitles=False,
        output_dir=str(tmp_path),
    )
    assert res["ok"] is True
    amb_entry = next(f for f in res["files"] if f.get("stem_name") == "stem_ambience")
    # A ambiência deve permanecer em nível sutil e não explodir em -16 LUFS
    assert amb_entry["lufs"] < -30.0

