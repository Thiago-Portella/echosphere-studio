from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import ctypes
from pathlib import Path
from types import SimpleNamespace
import numpy as np
import pytest
from hypothesis import given, settings, strategies as st

from backend.engine import vst2_native_bridge as bridge_mod
from backend.engine.vst2_native_bridge import Vst2NativeBridge
from backend.engine.vst_dsp_fallbacks_policy import (
    apply_chorus_or_tape,
    apply_gduckdly,
    apply_ggrain_or_grevdly,
    apply_gmonobass_or_basstocenter,
    apply_gmulti_multiband,
    apply_lookahead_limiter,
    apply_lr4_crossover,
    apply_pitch_shift_preserve_duration,
    apply_spatial_pan_equal_power,
    apply_vocalrediso,
    normalize_stereo_f32,
    restore_stereo_shape,
)
from backend.engine.vst_host import VstHostEngine
from backend.models.project import PluginInstance

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
PLUGINS_DIR = REPO_ROOT / "assets" / "plugins"


def _sine_stereo(freq_hz: float, dur_s: float = 0.25, sr: int = 44100, amp: float = 0.4) -> np.ndarray:
    t = np.arange(int(sr * dur_s), dtype=np.float32) / float(sr)
    ch = (amp * np.sin(2.0 * np.pi * freq_hz * t)).astype(np.float32)
    return np.column_stack([ch, ch]).astype(np.float32)


def test_vst2_bridge_mono_output_mirror_and_pdc_delay_compensation(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Valida espelhamento de saída mono (`numOutputs==1`) e compensação exata de `initialDelay` (PDC) via ABI C."""
    fake_dll = tmp_path / "MonoPdcPlugin.dll"
    fake_dll.write_bytes(b"MZ")

    delay_samples = 24
    ring = np.zeros(delay_samples + 4096, dtype=np.float32)
    state_pos = {"w": 0, "cb_sr": 0, "cb_blk": 0, "cb_cando": 0}

    @bridge_mod._DispatcherProc
    def fake_dispatcher(ae_ptr, opcode, _idx, _val, _ptr, _opt):
        if opcode == bridge_mod._EFF_MAINS_CHANGED:
            state_pos["cb_sr"] = bridge_mod._GLOBAL_HOST_CB(ae_ptr, bridge_mod._AUDIO_MASTER_GET_SAMPLE_RATE, 0, 0, None, 0.0)
            state_pos["cb_blk"] = bridge_mod._GLOBAL_HOST_CB(ae_ptr, bridge_mod._AUDIO_MASTER_GET_BLOCK_SIZE, 0, 0, None, 0.0)
            cap_buf = ctypes.create_string_buffer(b"supplyIdle")
            state_pos["cb_cando"] = bridge_mod._GLOBAL_HOST_CB(
                ae_ptr, bridge_mod._AUDIO_MASTER_CAN_DO, 0, 0, ctypes.cast(cap_buf, ctypes.c_void_p), 0.0
            )
        return 1

    @bridge_mod._ProcessReplacingProc
    def fake_process(_ae_ptr, in_ptrs, out_ptrs, n_frames):
        # Escreve apenas no canal 0 (`numOutputs == 1`), deixando `out_ptrs[1]` intocado com zeros
        for i in range(n_frames):
            idx = state_pos["w"]
            ring[idx + delay_samples] = in_ptrs[0][i]
            out_ptrs[0][i] = ring[idx]
            state_pos["w"] += 1

    aeffect = bridge_mod._AEffect()
    aeffect.magic = bridge_mod._VST_MAGIC
    aeffect.dispatcher = ctypes.cast(fake_dispatcher, ctypes.c_void_p).value
    aeffect.processReplacing = ctypes.cast(fake_process, ctypes.c_void_p).value
    aeffect.numParams = 0
    aeffect.numInputs = 1
    aeffect.numOutputs = 1
    aeffect.initialDelay = delay_samples

    FakeEntryProc = ctypes.CFUNCTYPE(ctypes.c_void_p, bridge_mod._AudioMasterCallback)

    @FakeEntryProc
    def fake_entry(_cb):
        return ctypes.addressof(aeffect)

    entry_addr = ctypes.cast(fake_entry, ctypes.c_void_p).value
    bridge = Vst2NativeBridge(sample_rate=48000, block_size=1024)
    monkeypatch.setattr(bridge, "_get_dll", lambda _p: SimpleNamespace(VSTPluginMain=entry_addr))

    sig = np.zeros((1500, 2), dtype=np.float32)
    sig[100, 0] = 0.8
    sig[100, 1] = 0.4  # média mono de entrada = 0.6

    out = bridge.process_dll(fake_dll, sig)
    assert out is not None
    assert out.shape == (1500, 2)
    assert out.dtype == np.float32
    # Canal R deve espelhar L (não ficar zerado!)
    assert np.allclose(out[:, 0], out[:, 1], atol=1e-6)
    # Impulso no índice 100 deve permanecer alinhado no índice 100 após compensação PDC
    assert abs(float(out[100, 0]) - 0.6) < 1e-5
    assert int(np.argmax(np.abs(out[:, 0]))) == 100
    # Callbacks de host devem refletir a instância da ponte
    assert state_pos["cb_sr"] == 48000
    assert state_pos["cb_blk"] == 1024
    assert state_pos["cb_cando"] == 1


def test_host_callback_standard_opcodes() -> None:
    """Valida respostas diretas de `_host_callback` para versão, taxa, bloco e `canDo`."""
    assert bridge_mod._host_callback(None, bridge_mod._AUDIO_MASTER_VERSION, 0, 0, None, 0.0) == 2400
    assert bridge_mod._host_callback(None, bridge_mod._AUDIO_MASTER_GET_SAMPLE_RATE, 0, 0, None, 0.0) >= 8000
    assert bridge_mod._host_callback(None, bridge_mod._AUDIO_MASTER_GET_BLOCK_SIZE, 0, 0, None, 0.0) >= 256
    cap_ok = ctypes.create_string_buffer(b"sendVstTimeInfo")
    cap_gui = ctypes.create_string_buffer(b"sizeWindow")
    assert bridge_mod._host_callback(None, bridge_mod._AUDIO_MASTER_CAN_DO, 0, 0, ctypes.addressof(cap_ok), 0.0) == 1
    assert bridge_mod._host_callback(None, bridge_mod._AUDIO_MASTER_CAN_DO, 0, 0, ctypes.addressof(cap_gui), 0.0) == 0


def test_real_native_dll_smoke_pdc_and_multithread_safety() -> None:
    """Smoke test real com DLLs em `assets/plugins/` (GBand, GComp com PDC=132, GMax e fallback ReaPlugs)."""
    gband = PLUGINS_DIR / "GBand.dll"
    gcomp = PLUGINS_DIR / "GComp.dll"
    reaeq = PLUGINS_DIR / "reaeq.dll"
    assert gband.exists() and gcomp.exists() and reaeq.exists()

    bridge = Vst2NativeBridge(sample_rate=44100, block_size=2048)
    sig = _sine_stereo(440.0, dur_s=0.35, amp=0.6)

    # Execução concorrente protegida por RLock sem corrupção nem crash
    def _worker(dll_p: Path) -> np.ndarray:
        res = bridge.process_dll(dll_p, sig, normalized_params=[0.5, 0.3, 0.7, 0.2])
        assert res is not None
        assert res.shape == sig.shape
        assert np.all(np.isfinite(res))
        return res

    with ThreadPoolExecutor(max_workers=6) as pool:
        outs = list(pool.map(_worker, [gband, gcomp, gband, gcomp, gband, gcomp]))
    assert np.allclose(outs[0], outs[2], atol=1e-6)
    assert np.allclose(outs[1], outs[3], atol=1e-6)

    # ReaPlugs exigem host proprietário: devem retornar None sem travar e cair em blacklist segura
    assert bridge.process_dll(reaeq, sig) is None
    assert bridge.is_blacklisted(reaeq) is True


def test_vst_host_activates_native_dll_and_falls_back_gracefully(monkeypatch: pytest.MonkeyPatch) -> None:
    """Garante que VstHostEngine aciona `vst2_bridge.process_dll` para DLLs locais e faz fallback para DSP Python."""
    host = VstHostEngine(sample_rate=44100)
    host.scan_available_plugins()
    sig = _sine_stereo(440.0, dur_s=0.3, amp=0.5)

    calls: list[str] = []
    orig_process = host.vst2_bridge.process_dll

    def _spy(dll_path: Path, audio: np.ndarray, normalized_params=None):
        calls.append(dll_path.name)
        return orig_process(dll_path, audio, normalized_params)

    monkeypatch.setattr(host.vst2_bridge, "process_dll", _spy)

    # GVST local executa via DLL nativa
    inst_gvst = host.create_plugin_instance("vst3.gband")
    out_dll, _ = host.process_chain_with_auto_gain(sig, [inst_gvst])
    assert any("gband.dll" in c.lower() for c in calls)
    assert out_dll.shape == sig.shape and np.all(np.isfinite(out_dll))

    # ReaPlugs retorna None na ponte C e cai automaticamente no fallback Python sem falhar
    inst_rea = host.create_plugin_instance("vst3.reaeq")
    out_rea, _ = host.process_chain_with_auto_gain(sig, [inst_rea])
    assert out_rea.shape == sig.shape and np.all(np.isfinite(out_rea))
    assert float(np.max(np.abs(out_rea - sig))) > 1e-4


def test_auto_gain_match_defaults_exemptions_and_anti_clip() -> None:
    """Desabilita/ignora auto_gain_match em gates, oclusão e espaciais, e evita clip positivo."""
    host = VstHostEngine(sample_rate=44100)
    exempt_ids = [
        "vst3.ggate", "nyquist.noisegate", "nyquist.trimsilence", "native.noise_gate_debreath",
        "vst3.glow", "vst3.gband", "native.acoustic_painter",
        "vst3.reasurround", "vst3.reasurround2", "nyquist.panlfo2a", "nyquist.panramp",
        "native.master_limiter", "vst3.gmax", "vst3.realimit",
    ]
    for pid in exempt_ids:
        inst = host.create_plugin_instance(pid)
        assert inst.auto_gain_match is False, f"{pid} deveria ter auto_gain_match=False"
        # Mesmo se forçado para True (ex.: projeto legado), process_chain_with_auto_gain deve ignorar boost
        inst.auto_gain_match = True
        sig = _sine_stereo(440.0, dur_s=0.25, amp=0.92)
        out, comp_db = host.process_chain_with_auto_gain(sig, [inst])
        assert comp_db == 0.0
        assert float(np.max(np.abs(out))) <= 1.0 + 1e-5

    # EQ com sinal de pico próximo a 0 dBFS não pode sofrer clip positivo pelo Auto-Gain Match
    eq = host.create_plugin_instance("native.vocal_clarity_eq")
    eq.auto_gain_match = True
    for p in eq.parameters:
        if p.id == "mud_cut_db":
            p.value = -10.0
    hot_sig = _sine_stereo(250.0, dur_s=0.25, amp=0.95)
    out_eq, _ = host.process_chain_with_auto_gain(hot_sig, [eq])
    assert float(np.max(np.abs(out_eq))) <= 1.0 + 1e-5


def test_buffer_normalization_mono_1d_2d_and_multichannel() -> None:
    """Buffers 1D, (N, 1) e (N, 6) devem ser processados sem IndexError e normalizados com segurança."""
    host = VstHostEngine(sample_rate=44100)
    n = 4096
    t = np.arange(n, dtype=np.float32) / 44100.0
    mono_1d = (0.4 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
    mono_2d = mono_1d[:, None]
    multi_6ch = np.column_stack([mono_1d * (0.2 + 0.1 * k) for k in range(6)]).astype(np.float32)
    multi_6ch[10, 0] = np.nan
    multi_6ch[11, 2] = np.inf

    for pid in ("native.vocal_clarity_eq", "native.master_limiter", "vst3.gband", "nyquist.vocalrediso", "vst3.reasurround"):
        inst = host.create_plugin_instance(pid)
        out_1d, _ = host.process_chain_with_auto_gain(mono_1d, [inst])
        out_2d, _ = host.process_chain_with_auto_gain(mono_2d, [inst])
        out_6ch, _ = host.process_chain_with_auto_gain(multi_6ch, [inst])
        assert out_1d.shape == (n,) and out_1d.dtype == np.float32 and np.all(np.isfinite(out_1d))
        assert out_2d.shape == (n, 2) and out_2d.dtype == np.float32 and np.all(np.isfinite(out_2d))
        assert out_6ch.shape == (n, 2) and out_6ch.dtype == np.float32 and np.all(np.isfinite(out_6ch))


def test_fallback_pitch_resample_preserves_duration_and_frequency() -> None:
    """`_pitch_resample` deve mudar a frequência sem `np.mod` e preservando posição temporal."""
    sr = 44100
    t = np.arange(sr, dtype=np.float32) / float(sr)
    sine = (0.4 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
    up = apply_pitch_shift_preserve_duration(sine, sr, 12.0)
    dn = apply_pitch_shift_preserve_duration(sine, sr, -12.0)
    freqs = np.fft.rfftfreq(sr, 1.0 / sr)
    assert abs(freqs[np.argmax(np.abs(np.fft.rfft(up)))] - 880.0) < 25.0
    assert abs(freqs[np.argmax(np.abs(np.fft.rfft(dn)))] - 220.0) < 15.0

    # Pulso apenas na segunda metade (0.6s..0.8s): com -12st continua na segunda metade (não é cortado!)
    burst = np.zeros(sr, dtype=np.float32)
    burst[int(0.6 * sr) : int(0.8 * sr)] = 0.5 * np.sin(2.0 * np.pi * 440.0 * t[int(0.6 * sr) : int(0.8 * sr)])
    burst_dn = apply_pitch_shift_preserve_duration(burst, sr, -12.0)
    assert float(np.sqrt(np.mean(burst_dn[: int(0.45 * sr)] ** 2))) < 1e-4
    assert float(np.sqrt(np.mean(burst_dn[int(0.55 * sr) : int(0.85 * sr)] ** 2))) > 0.05


def test_fallback_gmulti_multiband_3_bands() -> None:
    """`gmulti` deve aplicar compressão independente em graves, médios e agudos."""
    sr = 44100
    low_sig = _sine_stereo(90.0, dur_s=0.35, sr=sr, amp=0.7)
    high_sig = _sine_stereo(5000.0, dur_s=0.35, sr=sr, amp=0.7)

    out_low_comp = apply_gmulti_multiband(low_sig, sr, {"low_comp_db": -36.0, "mid_comp_db": 0.0, "high_comp_db": 0.0, "stereo_width_pct": 100.0})
    out_low_open = apply_gmulti_multiband(low_sig, sr, {"low_comp_db": 0.0, "mid_comp_db": 0.0, "high_comp_db": 0.0, "stereo_width_pct": 100.0})
    assert float(np.sqrt(np.mean(out_low_comp ** 2))) < float(np.sqrt(np.mean(out_low_open ** 2))) * 0.6

    out_high_comp = apply_gmulti_multiband(high_sig, sr, {"low_comp_db": 0.0, "mid_comp_db": 0.0, "high_comp_db": -36.0, "stereo_width_pct": 100.0})
    out_high_open = apply_gmulti_multiband(high_sig, sr, {"low_comp_db": 0.0, "mid_comp_db": 0.0, "high_comp_db": 0.0, "stereo_width_pct": 100.0})
    assert float(np.sqrt(np.mean(out_high_comp ** 2))) < float(np.sqrt(np.mean(out_high_open ** 2))) * 0.6


def test_fallback_vocalrediso_polarity() -> None:
    """`vocalrediso`: positivo isola o centro (Mid) e negativo atenua o centro (Mid)."""
    sr = 44100
    t = np.arange(int(sr * 0.3), dtype=np.float32) / float(sr)
    mid_voice = 0.5 * np.sin(2.0 * np.pi * 600.0 * t)
    side_music = 0.4 * np.sin(2.0 * np.pi * 1500.0 * t)
    stereo = np.column_stack([mid_voice + side_music, mid_voice - side_music]).astype(np.float32)

    isolated = apply_vocalrediso(stereo, sr, {"isolation_strength_pct": 95.0, "low_cut_hz": 120.0, "high_cut_hz": 8000.0})
    removed = apply_vocalrediso(stereo, sr, {"isolation_strength_pct": -95.0, "low_cut_hz": 120.0, "high_cut_hz": 8000.0})

    iso_mid_e = float(np.mean((0.5 * (isolated[:, 0] + isolated[:, 1])) ** 2))
    iso_side_e = float(np.mean((0.5 * (isolated[:, 0] - isolated[:, 1])) ** 2))
    rem_mid_e = float(np.mean((0.5 * (removed[:, 0] + removed[:, 1])) ** 2))
    rem_side_e = float(np.mean((0.5 * (removed[:, 0] - removed[:, 1])) ** 2))

    assert iso_mid_e > iso_side_e * 5.0
    assert rem_side_e > rem_mid_e * 5.0


def test_fallback_gduckdly_smooth_rms_and_ggrain_hanning() -> None:
    """`gduckdly` usa envelope RMS suave e `ggrain`/`grevdly` aplicam janela Hanning sem degraus abruptos."""
    sr = 44100
    n = int(sr * 0.5)
    t = np.arange(n, dtype=np.float32) / float(sr)
    sig = np.zeros((n, 2), dtype=np.float32)
    sig[: n // 2] = 0.6 * np.sin(2.0 * np.pi * 300.0 * t[: n // 2])[:, None]

    ducked = apply_gduckdly(sig, sr, {"delay_ms": 180.0, "duck_threshold_db": -24.0, "duck_amount_db": -18.0, "wet_mix": 60.0})
    # Durante a voz (0.18s..0.24s) o eco deve ser mais atenuado do que após a pausa (0.31s..0.41s)
    echo_during_voice = float(np.sqrt(np.mean((ducked[int(0.18 * sr) : int(0.24 * sr)] - sig[int(0.18 * sr) : int(0.24 * sr)]) ** 2)))
    echo_in_pause = float(np.sqrt(np.mean((ducked[int(0.31 * sr) : int(0.41 * sr)] - sig[int(0.31 * sr) : int(0.41 * sr)]) ** 2)))
    assert echo_in_pause > echo_during_voice * 2.0

    # grevdly com janela Hanning sobreposta evita descontinuidade nas fronteiras dos grãos
    rev = apply_ggrain_or_grevdly(_sine_stereo(220.0, dur_s=0.4, sr=sr, amp=0.5), sr, "grevdly", {"grain_ms": 100.0, "wet_mix": 100.0})
    max_step = float(np.max(np.abs(np.diff(rev, axis=0))))
    assert max_step < 0.08


def test_fallback_chorus_tape_lr4_monobass_and_lookahead_limiter() -> None:
    """Valida interpolação sem salto inicial no chorus/tape, LR4 sem cancelamento de fase e limiter sem hard-clip/boost cego."""
    sr = 44100
    sig = _sine_stereo(440.0, dur_s=0.3, sr=sr, amp=0.5)

    for key in ("gchorus", "gtrichorus", "dualtapedecks"):
        out = apply_chorus_or_tape(sig, sr, key, {"depth_ms": 12.0, "rate_hz": 1.2, "mix": 50.0, "wow_rate_hz": 1.5, "flutter_depth_ms": 4.0, "warmth_pct": 50.0})
        assert out.shape == sig.shape and np.all(np.isfinite(out))
        # Sem salto descontínuo artificial no primeiro sample
        assert abs(float(out[1, 0]) - float(out[0, 0])) < 0.08

    # Crossover Linkwitz-Riley na frequência de corte 140 Hz não pode ter cancelamento de fase!
    sig_fc = _sine_stereo(140.0, dur_s=0.6, sr=sr, amp=0.5)
    mono_bass = apply_gmonobass_or_basstocenter(sig_fc, sr, "gmonobass", {"crossover_hz": 140.0, "sub_gain_db": 0.0})
    rms_in = float(np.sqrt(np.mean(sig_fc[4000:] ** 2)))
    rms_out = float(np.sqrt(np.mean(mono_bass[4000:] ** 2)))
    assert rms_out > rms_in * 0.92

    # ReaLimit não aplica boost cego abs(threshold_db) a sinal baixo
    quiet = _sine_stereo(440.0, dur_s=0.25, sr=sr, amp=0.05)  # ~ -26 dBFS
    out_realimit = apply_lookahead_limiter(quiet, sr, "realimit", {"threshold_db": -18.0, "ceiling_db": -1.0, "release_ms": 50.0})
    assert float(np.max(np.abs(out_realimit))) <= 0.06

    # Limiter com sinal acima do ceiling preserva forma senoidal limpa (sem hard clip quadrado)
    hot = _sine_stereo(440.0, dur_s=0.3, sr=sr, amp=1.6)
    out_lim = apply_lookahead_limiter(hot, sr, "master-limiter", {"ceiling_db": -1.0, "boost_db": 0.0, "release_ms": 60.0})
    ceil_lin = 10.0 ** (-1.0 / 20.0)
    assert float(np.max(np.abs(out_lim))) <= ceil_lin * 1.005
    # Distorção harmônica deve ser muito baixa após estabilização (não é onda quadrada!)
    steady = out_lim[2000:, 0]
    spec = np.abs(np.fft.rfft(steady))
    fund = float(np.max(spec))
    harm = float(np.sqrt(np.sum(spec ** 2) - fund ** 2))
    assert (harm / max(fund, 1e-9)) < 0.15


@given(
    n=st.integers(min_value=64, max_value=2048),
    ch=st.sampled_from([1, 2, 4]),
    amp=st.floats(min_value=0.01, max_value=3.0),
    semitones=st.floats(min_value=-12.0, max_value=12.0),
)
@settings(max_examples=20, deadline=None)
def test_hypothesis_invariants_normalization_pitch_limiter_pan(
    n: int, ch: int, amp: float, semitones: float
) -> None:
    """Propriedades Hypothesis: normalização, pitch, LR4, pan e limiter sempre finitos e dentro do teto."""
    sr = 44100
    t = np.arange(n, dtype=np.float32) / float(sr)
    base = (amp * np.sin(2.0 * np.pi * 330.0 * t)).astype(np.float32)
    buf = base if ch == 1 else np.column_stack([base for _ in range(ch)]).astype(np.float32)

    stereo, was_1d = normalize_stereo_f32(buf)
    assert stereo.shape == (n, 2) and stereo.dtype == np.float32 and np.all(np.isfinite(stereo))
    restored = restore_stereo_shape(stereo, was_1d)
    assert restored.shape == ((n,) if ch == 1 else (n, 2))

    low, high = apply_lr4_crossover(stereo, sr, 180.0)
    assert low.shape == (n, 2) and high.shape == (n, 2) and np.all(np.isfinite(low + high))

    pitched = apply_pitch_shift_preserve_duration(stereo, sr, semitones)
    assert pitched.shape == (n, 2) and np.all(np.isfinite(pitched))

    panned = apply_spatial_pan_equal_power(stereo, sr, "panramp", {"start_pan": -100.0, "end_pan": 100.0})
    assert panned.shape == (n, 2) and float(np.max(np.abs(panned))) <= float(np.max(np.abs(stereo))) + 1e-4

    limited = apply_lookahead_limiter(stereo, sr, "gmax", {"ceiling_db": -1.5, "drive_db": 0.0, "release_ms": 50.0})
    ceil_lin = 10.0 ** (-1.5 / 20.0)
    assert float(np.max(np.abs(limited))) <= ceil_lin * 1.005 + 1e-5
