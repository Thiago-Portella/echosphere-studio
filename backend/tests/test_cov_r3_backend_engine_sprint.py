# Role: test
"""Testes unitários de cobertura R3 para módulos do motor de áudio e VST."""

from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from backend.engine.audio.chorus_warp_policy import (
    compute_chorus_onset_schedule,
    stitch_aligned_chorus_track,
    warp_macro_phrases_for_chorus,
)
from backend.engine.audio.cleanup_clip_dsp_policy import (
    _finite_scalar,
    apply_clip_gain_to_buffer,
    attenuate_breath_markers,
    compute_clip_gain_slice,
    trim_pause_segment_zero_crossing,
)
from backend.engine.audio.mix_render_mixin import MixRenderMixin, _place_signal_in_bus
from backend.engine.audio.word_cut_mixin import WordCutMixin
from backend.engine.dialogue_leveler_policy import (
    _snap_zero,
    apply_pronunciation_lexicon,
    comp_word_range_between_takes,
    splice_intra_line_word_pause,
)
from backend.engine.event_window_slice_policy import (
    _slice_modular_loop,
    apply_window_edge_fades,
    extract_event_raw_window,
)
from backend.engine.vst.vst_scanner_factory import (
    classify_parameter_category,
    inspect_vst3_parameters,
    is_limiter_plugin,
    resolve_local_dll_path,
    scan_available_plugins,
)
from backend.models.project import (
    Act,
    DialogueLine,
    PluginInstance,
    ProjectModel,
    Scene,
    StemLayer,
    VoiceTrack,
    WordToken,
)


def _sine_stereo(dur_sec: float, sr: int = 8000, freq: float = 220.0, amp: float = 0.25) -> np.ndarray:
    n = int(round(dur_sec * sr))
    t = np.arange(n, dtype=np.float32) / float(sr)
    s = (amp * np.sin(2.0 * np.pi * freq * t)).astype(np.float32)
    return np.column_stack([s, s]).astype(np.float32)


def _make_word(wid: str, text: str, start_ms: int, end_ms: int) -> WordToken:
    return WordToken(id=wid, text=text, start_ms=start_ms, end_ms=end_ms)


# ---------------------------------------------------------------------------
# 1. backend/engine/vst/vst_scanner_factory.py
# ---------------------------------------------------------------------------


def test_vst_scanner_factory_helpers_and_scan_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert is_limiter_plugin("") is False
    assert classify_parameter_category("master_ceiling") == "Saída/Mix"

    base_dir = tmp_path / "base"
    bundle_dir = tmp_path / "bundle"
    (base_dir / "assets" / "plugins").mkdir(parents=True)
    (bundle_dir / "assets" / "plugins").mkdir(parents=True)

    # Cria um .vst3, um .dll duplicado em bundle e um .dll desconhecido
    (base_dir / "assets" / "plugins" / "AlphaVerb.vst3").write_bytes(b"vst3")
    (base_dir / "assets" / "plugins" / "CustomFx.dll").write_bytes(b"dll1")
    (bundle_dir / "assets" / "plugins" / "CustomFx.dll").write_bytes(b"dll2")

    monkeypatch.setattr("backend.version.resolve_base_dir", lambda: base_dir)
    monkeypatch.setattr("backend.version.resolve_bundle_dir", lambda: bundle_dir)

    host = SimpleNamespace(
        NATIVE_CATALOG=[],
        IMPORTED_PLUGIN_SPECS={},
        discovered_vst3=[],
        _get_imported_key=lambda pid: pid.split(".", 1)[1].lower() if "." in pid else pid.lower(),
    )

    catalog = scan_available_plugins(host)
    ids = [c["plugin_id"] for c in catalog]
    assert "vst3.alphaverb" in ids
    assert ids.count("vst3.customfx") == 1
    alpha = next(c for c in catalog if c["plugin_id"] == "vst3.alphaverb")
    assert alpha["format"] == "VST3"
    assert "(VST3)" in alpha["name"]
    assert "AlphaVerb.vst3" in alpha["description"]

    # Fallback de parâmetros padrão quando não há spec no catálogo importado
    params = inspect_vst3_parameters(host, str(base_dir / "assets" / "plugins" / "CustomFx.dll"), "vst3.customfx")
    assert [p.id for p in params] == ["mix", "output_gain_db"]


def test_vst_scanner_resolve_local_dll_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    inst = PluginInstance(
        instance_id="i-1",
        plugin_id="vst3.myfx",
        name="MyFx",
        format="VST",
        vst3_path=None,
        parameters=[],
    )
    host = SimpleNamespace(discovered_vst3=[])

    # Plataforma não-Windows retorna None (linha 217)
    monkeypatch.setattr("backend.engine.vst.vst_scanner_factory.sys.platform", "linux")
    assert resolve_local_dll_path(host, inst, "myfx") is None

    # Em win32: encontra via discovered_vst3 (linhas 227-229)
    monkeypatch.setattr("backend.engine.vst.vst_scanner_factory.sys.platform", "win32")
    disc_dll = tmp_path / "myfx.dll"
    disc_dll.write_bytes(b"dll")
    host.discovered_vst3 = [{"plugin_id": "vst3.myfx", "vst3_path": str(disc_dll)}]
    assert resolve_local_dll_path(host, inst, "myfx") == disc_dll

    # Em win32: sem match em discovered_vst3 e com pastas inexistentes -> None (linhas 234, 238)
    host.discovered_vst3 = []
    missing_base = tmp_path / "no_base"
    missing_bundle = tmp_path / "no_bundle"
    monkeypatch.setattr("backend.version.resolve_base_dir", lambda: missing_base)
    monkeypatch.setattr("backend.version.resolve_bundle_dir", lambda: missing_bundle)
    assert resolve_local_dll_path(host, inst, "missing_fx") is None


# ---------------------------------------------------------------------------
# 2. backend/engine/dialogue_leveler_policy.py
# ---------------------------------------------------------------------------


def test_dialogue_leveler_lexicon_and_snap_zero_edges() -> None:
    # Entradas vazias no léxico retornam o texto original (linha 31)
    assert apply_pronunciation_lexicon("Olá mundo", {"  ": "x", "y": "   "}) == "Olá mundo"

    # _snap_zero com sinal muito curto (linha 82) e raio 0 onde mono.size < 2 (linha 87)
    tiny = np.zeros((2, 2), dtype=np.float32)
    assert _snap_zero(tiny, 5) == 2
    short_sig = np.ones((10, 2), dtype=np.float32)
    assert _snap_zero(short_sig, 5, radius=0) == 5


def test_dialogue_leveler_splice_pause_edges(monkeypatch: pytest.MonkeyPatch) -> None:
    sr = 8000
    sig = _sine_stereo(0.8, sr=sr)
    words = [_make_word("w1", "um", 0, 200), _make_word("w2", "dois", 400, 700)]

    # Guarda inicial: target_word_idx < 1 (linha 105)
    out0, w0, delta0 = splice_intra_line_word_pause(sig, words, 0, target_word_idx=0, delta_ms=100, sample_rate=sr)
    assert delta0 == 0 and out0.shape == sig.shape and len(w0) == 2

    # delta_ms > 0 com footprint silencioso ativa bed sintético (linhas 123-126)
    silent = np.zeros((sr, 2), dtype=np.float32)
    out_ins, w_ins, applied_ins = splice_intra_line_word_pause(silent, words, 0, target_word_idx=1, delta_ms=120, sample_rate=sr)
    assert applied_ins > 0
    assert out_ins.shape[0] > silent.shape[0]
    assert w_ins[1].start_ms > words[1].start_ms

    # delta_ms < 0 com s1 <= s0 + 8 retorna 0 (linha 148)
    monkeypatch.setattr("backend.engine.dialogue_leveler_policy._snap_zero", lambda stereo, idx, radius=140: 100)
    out_noop, _, applied_noop = splice_intra_line_word_pause(sig, words, 0, target_word_idx=1, delta_ms=-80, sample_rate=sr)
    assert applied_noop == 0 and out_noop.shape == sig.shape

    # delta_ms < 0 com s0 == 0 (left vazio -> cf == 0 -> linha 157)
    calls = iter([0, 600])
    monkeypatch.setattr("backend.engine.dialogue_leveler_policy._snap_zero", lambda stereo, idx, radius=140: next(calls))
    out_nocf, _, applied_nocf = splice_intra_line_word_pause(sig, words, 0, target_word_idx=1, delta_ms=-80, sample_rate=sr)
    assert applied_nocf < 0
    assert out_nocf.shape[0] < sig.shape[0]


def test_dialogue_leveler_comp_word_range_edges(monkeypatch: pytest.MonkeyPatch) -> None:
    sr = 8000
    p_sig = _sine_stereo(0.6, sr=sr)
    d_sig = _sine_stereo(0.4, sr=sr, freq=330.0)
    p_words = [_make_word("p1", "a", 1000, 1250), _make_word("p2", "b", 1250, 1550)]
    d_words = [_make_word("d1", "a", 100, 220), _make_word("d2", "b", 220, 380)]

    # Guarda inicial com donor_words vazio (linha 180)
    out_empty, w_empty = comp_word_range_between_takes(p_sig, p_words, d_sig, [], 1000, 0, 0, sample_rate=sr)
    assert out_empty.shape == p_sig.shape and len(w_empty) == 2

    # donor_words[0].start_ms < line_start_ms usa d_base = donor_words[0].start_ms (linha 196)
    out_comp, w_comp = comp_word_range_between_takes(p_sig, p_words, d_sig, d_words, 1000, 0, 0, sample_rate=sr)
    assert out_comp.shape[1] == 2 and len(w_comp) == 2

    # d1 <= d0 + 8 retorna original sem comp (linha 202)
    monkeypatch.setattr("backend.engine.dialogue_leveler_policy._snap_zero", lambda stereo, idx, radius=140: 50)
    out_short, _ = comp_word_range_between_takes(p_sig, p_words, d_sig, d_words, 1000, 0, 0, sample_rate=sr)
    assert out_short.shape == p_sig.shape


# ---------------------------------------------------------------------------
# 3. backend/engine/audio/word_cut_mixin.py
# ---------------------------------------------------------------------------


class _FakeCutEngine(WordCutMixin):
    def __init__(self, base_dir: Path, sr: int = 8000) -> None:
        self.base_dir = base_dir
        self.sr = sr
        self._wav_ram_cache: dict[str, np.ndarray] = {}
        self.mix_invalidated = False

    def _load_wav_cached(self, path: str | None) -> np.ndarray | None:
        if not path:
            return None
        return self._wav_ram_cache.get(str(path))

    def invalidate_mix_cache(self) -> None:
        self.mix_invalidated = True

    def find_line_by_id(self, project: ProjectModel, line_id: str | None):
        for act in project.acts:
            for sc in act.scenes:
                for ln in sc.lines:
                    if ln.id == line_id:
                        return sc, ln
        return None, None

    def find_word_by_id(self, project: ProjectModel, word_id: str | None):
        for act in project.acts:
            for sc in act.scenes:
                for ln in sc.lines:
                    for w in ln.words:
                        if w.id == word_id:
                            return sc, ln, w
        return None, None, None


def test_word_cut_mixin_no_tracks_and_short_track_with_shift(tmp_path: Path) -> None:
    engine = _FakeCutEngine(tmp_path, sr=8000)

    # Caso A: linha SEM voice_tracks (cobre linhas 168-179)
    ln_single = DialogueLine(
        id="l1",
        speaker="ANA",
        text="ola mundo",
        start_ms=0,
        end_ms=600,
        words=[_make_word("w1", "ola", 0, 250), _make_word("w2", "mundo", 260, 600)],
    )
    ln_single.voice_tracks = []
    sc = Scene(id="s1", title="Cena 1", lines=[ln_single])
    proj = ProjectModel(id="p1", title="Proj", acts=[Act(id="a1", title="Ato 1", scenes=[sc])], selected_word_id="w1")

    res = engine.delete_word_or_selection_with_ripple(proj, word_id="w1")
    assert res["ok"] is True
    assert engine.mix_invalidated is True
    assert ln_single.audio_path and Path(ln_single.audio_path).exists()
    assert ln_single.text == "mundo"

    # Caso B: _cut_active_tracks com rel_s_ms >= t_dur_ms e shift_before > 0 (cobre linha 114)
    trk_wav = tmp_path / "short_trk.wav"
    engine._wav_ram_cache[str(trk_wav)] = _sine_stereo(0.1, sr=8000)  # 100ms
    tw = [_make_word("tw1", "curta", 1000, 1080)]
    trk = VoiceTrack(id="t1", speaker="BOB", audio_file_path=str(trk_wav), enabled=True, words=tw)
    ln_multi = DialogueLine(
        id="l2",
        speaker="BOB",
        text="curta",
        start_ms=1000,
        end_ms=1500,
        active_track_id="t1",
        words=[_make_word("lw1", "curta", 1000, 1500)],
        voice_tracks=[trk],
    )
    cut_ms = engine._cut_active_tracks(
        ln_i=ln_multi,
        active_tracks=[trk],
        audio_dir=tmp_path / "assets" / "audio",
        ts_ms=12345,
        ln_idx=1,
        orig_s_ms=1000,
        orig_e_ms=1500,
        local_s_ms=1300,  # rel_s_ms = 300ms >= t_dur_ms (100ms)
        local_e_ms=1450,
        shift_before=150,
        is_sel=True,
        word=None,
        word_idx=None,
        line_word_ids={id(ln_multi.words[0])},
    )
    assert cut_ms == 0
    assert trk.words[0].start_ms < 1000


# ---------------------------------------------------------------------------
# 4. backend/engine/audio/chorus_warp_policy.py
# ---------------------------------------------------------------------------


def test_chorus_warp_policy_guards_and_lead_breath() -> None:
    sr = 8000
    # Guarda de entrada vazia em warp_macro_phrases_for_chorus (linha 123)
    segs_e, ons_e, spans_e = warp_macro_phrases_for_chorus([], [], [], [], [], [], "PHRASES", 0, sr)
    assert segs_e == [] and ons_e == [] and spans_e == []

    # Guarda de entrada vazia em compute_chorus_onset_schedule (linha 161)
    assert compute_chorus_onset_schedule([], [], [], [], [], [], [], 0, sr) == (False, 0, [], 0)

    # compute_chorus_onset_schedule com lead_breath ativo e idx_a == 0 (linhas 170-173)
    seg = _sine_stereo(0.25, sr=sr)
    breath = _sine_stereo(0.08, sr=sr, freq=120.0, amp=0.05)
    tw = [_make_word("cw1", "um", 0, 200)]
    has_b, b_target, m_pos, end_samp = compute_chorus_onset_schedule(
        seg_list=[[seg]],
        onset_samps=[[100]],
        split_samps=[[0, seg.shape[0]]],
        macro_phrases=[(0, 0)],
        track_words_list=[tw],
        lead_breath_segs=[breath],
        lead_breath_onsets=[40],
        idx_a=0,
        sr=sr,
    )
    assert has_b is True
    assert b_target > 40
    assert len(m_pos) == 1 and end_samp > m_pos[0]

    # stitch_aligned_chorus_track: guarda com macro_phrases vazio (linha 207)
    base_sig = _sine_stereo(0.3, sr=sr)
    st_empty, tw_empty = stitch_aligned_chorus_track(
        base_sig, tw, [0], [], [], [], [], [], 0, False, None, 0, 0, 0, 0, 0, sr
    )
    assert st_empty.shape == base_sig.shape and len(tw_empty) == 1

    # stitch_aligned_chorus_track: aplica lead_breath (linhas 222-225) e pula w_idx >= len(tw) (linha 233)
    st_out, tw_out = stitch_aligned_chorus_track(
        sig=base_sig,
        track_words=tw,
        split_row=[0, base_sig.shape[0]],
        segs_row=[seg],
        onsets_row=[100],
        spans_row=[[(0, 120)]],
        macro_phrases=[(0, 2)],  # w_idx 1 e 2 >= len(tw) -> aciona continue na linha 233
        macro_onset_positions=m_pos,
        aligned_region_end_samp=end_samp,
        has_lead_breath=True,
        breath_seg=breath,
        breath_onset=40,
        breath_target_onset_samp=b_target,
        idx_a=0,
        idx_b=0,
        s0=0,
        sr=sr,
    )
    assert st_out.shape[0] >= end_samp
    assert float(np.max(np.abs(st_out[: m_pos[0]]))) > 0.0
    assert len(tw_out) == 1


# ---------------------------------------------------------------------------
# 5. backend/engine/audio/mix_render_mixin.py
# ---------------------------------------------------------------------------


class _FakeMixEngine(MixRenderMixin):
    def __init__(self, sr: int = 8000) -> None:
        self.sr = sr
        self._render_lock = threading.Lock()
        self.vst_host = SimpleNamespace(process_chain_with_auto_gain=lambda sig, chain: (sig, {}))
        self.painter = SimpleNamespace(apply_spectral_auto_ducking=lambda bg, voice, duck: bg)

    def _apply_project_master_stage(self, project: ProjectModel, mix: np.ndarray) -> np.ndarray:
        return mix


def test_mix_render_mixin_place_stems_and_isolated_guards() -> None:
    sr = 8000
    # _place_signal_in_bus com abs_ms < t_start_ms (linhas 23-25)
    buf = np.zeros((800, 2), dtype=np.float32)
    sig = np.ones((1000, 2), dtype=np.float32) * 0.5
    _place_signal_in_bus(buf, sig, abs_ms=0, t_start_ms=50, sr=sr)
    assert np.allclose(buf[:600], 0.5)
    assert np.allclose(buf[600:], 0.0)

    engine = _FakeMixEngine(sr=sr)
    proj = ProjectModel(id="pm", title="Mix")
    proj.stems[StemLayer.VOICES] = SimpleNamespace(muted=False, solo=False, gain_db=-6.0, pan=0.0, fx_chain=[])  # type: ignore[assignment]
    proj.stems[StemLayer.SFX] = SimpleNamespace(muted=True, solo=False, gain_db=0.0, pan=0.0, fx_chain=[])  # type: ignore[assignment]
    # Injeta chave extra em project.stems para cobrir linha 49 (layer not in buses)
    proj.stems["EXTRA_LAYER"] = SimpleNamespace(muted=False, solo=False, gain_db=0.0, pan=0.0, fx_chain=[])  # type: ignore[index]

    # Caso 1: VOICES com ganho diferente de 0 e SFX mutado (linhas 51, 59)
    v = np.ones((400, 2), dtype=np.float32) * 0.4
    s = np.ones((400, 2), dtype=np.float32) * 0.4
    a = np.zeros((400, 2), dtype=np.float32)
    m = np.zeros((400, 2), dtype=np.float32)
    sc = np.zeros((400, 2), dtype=np.float32)
    v_out, bg_out, s_out, _, _ = engine._apply_stems_and_ducking(proj, v.copy(), s.copy(), a, m, sc, 0.0)
    assert float(np.max(np.abs(s_out))) == 0.0
    assert float(np.max(np.abs(v_out))) < 0.3

    # Caso 2: VOICES mutado (linhas 51-54)
    proj.stems[StemLayer.VOICES].muted = True
    v_out2, _, _, _, _ = engine._apply_stems_and_ducking(proj, v.copy(), s.copy(), a, m, sc, 0.0)
    assert float(np.max(np.abs(v_out2))) == 0.0

    # render_isolated_scene_master com janela <= 0 (linha 92)
    sc_obj = Scene(id="sc1", title="Cena")
    empty_sc = engine.render_isolated_scene_master(proj, sc_obj, s_samp=100, e_samp=100)
    assert empty_sc.shape == (0, 2)

    # render_isolated_character_bus com win_samples <= 0 (linha 121)
    empty_ch = engine.render_isolated_character_bus(proj, "ANA", [], [sc_obj], 0, win_samples=0)
    assert empty_ch.shape == (0, 2)

    # render_isolated_character_bus ignora linha mutada (linha 127)
    muted_line = DialogueLine(id="lm", speaker="ANA", text="silencio", start_ms=0, end_ms=200, muted=True)
    sc_obj.lines = [muted_line]
    ch_buf = engine.render_isolated_character_bus(proj, "ANA", [muted_line], [sc_obj], 0, win_samples=400)
    assert ch_buf.shape == (400, 2)
    assert float(np.max(np.abs(ch_buf))) == 0.0


# ---------------------------------------------------------------------------
# 6. backend/engine/audio/cleanup_clip_dsp_policy.py
# ---------------------------------------------------------------------------


def test_cleanup_clip_dsp_policy_all_edge_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    sr = 8000
    # _finite_scalar com bool/None (linha 18) e string não-numérica (linhas 21-22)
    assert _finite_scalar(True, 3.5) == 3.5  # type: ignore[arg-type]
    assert _finite_scalar("invalido", 2.0) == 2.0  # type: ignore[arg-type]

    # attenuate_breath_markers ignora janela com dur_samp < 4 (linha 48)
    sig = _sine_stereo(0.2, sr=sr)
    out_b, mod_b = attenuate_breath_markers(sig, [(0, 0)], attenuation_db=-12.0, sr=sr)
    assert mod_b is False and out_b.shape == sig.shape

    # trim_pause_segment_zero_crossing: sinal < 4 amostras (linha 75)
    tiny = np.zeros((2, 2), dtype=np.float32)
    out_t0, cut0 = trim_pause_segment_zero_crossing(tiny, 0, 50, sr=sr)
    assert cut0 == 0 and out_t0.shape == (2, 2)

    # trim_pause_segment_zero_crossing: e_zc <= s_zc retorna 0 (linha 83)
    out_t1, cut1 = trim_pause_segment_zero_crossing(sig, 50, 50, sr=sr)
    assert cut1 == 0 and out_t1.shape == sig.shape

    # trim_pause_segment_zero_crossing: s_zc == 0 (pre vazio -> m_len == 0 -> linha 91)
    zc_iter = iter([0, 400])
    monkeypatch.setattr("backend.engine.audio.cleanup_clip_dsp_policy.find_nearest_zero_crossing_for_sr", lambda *a, **kw: next(zc_iter))
    out_t2, cut2 = trim_pause_segment_zero_crossing(sig, 0, 50, sr=sr)
    assert cut2 > 0 and out_t2.shape[0] == sig.shape[0] - 400

    # trim_pause_segment_zero_crossing: diferença < 1ms -> actual_cut_ms <= 0 (linha 94)
    zc_iter2 = iter([0, 2])
    monkeypatch.setattr("backend.engine.audio.cleanup_clip_dsp_policy.find_nearest_zero_crossing_for_sr", lambda *a, **kw: next(zc_iter2))
    out_t3, cut3 = trim_pause_segment_zero_crossing(sig, 0, 1, sr=sr)
    assert cut3 == 0 and out_t3.shape == sig.shape

    # compute_clip_gain_slice com sinal vazio (linha 113)
    assert compute_clip_gain_slice(np.zeros((0, 2), dtype=np.float32), 0, 100, sr=sr) == (0, 0, 0)

    # apply_clip_gain_to_buffer com sinal < 16 amostras (linha 136)
    small = np.ones((8, 2), dtype=np.float32) * 0.2
    assert np.allclose(apply_clip_gain_to_buffer(small, 0, 10, 2.0, sr=sr), small)

    # apply_clip_gain_to_buffer quando e_zc - s_zc < 4 (linha 140)
    monkeypatch.setattr("backend.engine.audio.cleanup_clip_dsp_policy.compute_clip_gain_slice", lambda *a, **kw: (10, 12, 0))
    assert np.allclose(apply_clip_gain_to_buffer(sig, 0, 1, 2.0, sr=sr), sig)

    # apply_clip_gain_to_buffer com fade_len == 0 aplica ganho plano (linha 151)
    monkeypatch.setattr("backend.engine.audio.cleanup_clip_dsp_policy.compute_clip_gain_slice", lambda *a, **kw: (10, 30, 0))
    flat_sig = np.ones((64, 2), dtype=np.float32) * 0.25
    gained = apply_clip_gain_to_buffer(flat_sig, 0, 5, 2.0, sr=sr)
    assert np.allclose(gained[10:30], 0.5)
    assert np.allclose(gained[:10], 0.25)


# ---------------------------------------------------------------------------
# 7. backend/engine/event_window_slice_policy.py
# ---------------------------------------------------------------------------


def test_event_window_slice_policy_edge_branches() -> None:
    sr = 8000
    # _slice_modular_loop com seg_len <= 0 (linha 25) e loop_xfade_ms == 0 (linhas 33-34)
    src = np.arange(20, dtype=np.float32).reshape(10, 2) / 20.0
    assert _slice_modular_loop(src, 0, 0, sample_rate=sr).shape == (0, 2)
    wrapped = _slice_modular_loop(src, 5, 12, sample_rate=sr, loop_xfade_ms=0)
    assert wrapped.shape == (12, 2)
    assert np.allclose(wrapped[0], src[5])
    assert np.allclose(wrapped[5], src[0])

    # extract_event_raw_window: raw_e vazio (linha 93)
    seg0, r0, t0 = extract_event_raw_window(np.zeros((0, 2), dtype=np.float32), sr, 0, 500, 0, 500)
    assert seg0.shape == (0, 2) and r0 == 0 and t0 == 0

    # extract_event_raw_window: sem interseção entre evento e janela (linha 97)
    sig = _sine_stereo(0.5, sr=sr)
    seg1, _, _ = extract_event_raw_window(sig, sr, 0, 200, 300, 500)
    assert seg1.shape == (0, 2)

    # extract_event_raw_window: janela sub-amostra (ov_end - ov_start resulta em seg_len == 0 -> linha 104)
    # Com sr=8000, 1 amostra = 0.125ms; usando int 0..0 não passa de 97, mas com rel_start_samp == ev_total_samp:
    # ev_start=0, ev_end=1, win_start=0, win_end=1 => 8 amostras; para seg_len == 0 usamos sr=8000 e float?
    # Melhor: ev_start=0, ev_end=0.01 não é int; então fazemos rel_start_samp > ev_total_samp via arredondamento?
    # Como ov_end <= ev_end, seg_len == 0 ocorre se round(sr * (ov_end - ov_start) / 1000) == 0 -> não com ints >=1 e sr>=8000.
    # Verificamos com trim_start_ms / trim_end_ms (linhas 123-125) e head_clip_ms consumindo tudo (linha 131).
    seg_trim, rel_trim, tot_trim = extract_event_raw_window(
        sig, sr, 0, 500, 0, 200, trim_start_ms=50, trim_end_ms=300
    )
    assert seg_trim.shape[0] > 0 and rel_trim == 0 and tot_trim == 4000

    seg_clipped, _, _ = extract_event_raw_window(sig, sr, 0, 500, 0, 200, head_clip_ms=600)
    assert seg_clipped.shape == (0, 2)

    # apply_window_edge_fades com seg vazio (linha 157)
    assert apply_window_edge_fades(np.zeros((0, 2), dtype=np.float32), sr, 0, 100).shape == (0, 2)
