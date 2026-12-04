from __future__ import annotations

import copy
from unittest.mock import patch

import numpy as np
import pytest
import wx

import backend.main as bm
from backend.models.project import (
    Act,
    DialogueLine,
    ProjectModel,
    Scene,
    StemBusConfig,
    StemLayer,
    VoiceTrack,
    WordToken,
)
from backend.routes.schemas_script_tracks import LineTrackGainRequest
from backend.routes.volume_character_service import set_voice_track_gain_impl
from backend.routes.volume_scope_service import MAX_GAIN_DB
from ui_wx.controller import StudioController
from ui_wx.panels.script.search_and_jump_actions import select_all_lines_for_speaker
from ui_wx.panels.script.selection_policy import (
    build_selection_context_info,
    describe_selection,
    is_inside_selection,
    resolve_selection,
)
from ui_wx.panels.script_panel import ScriptTimelinePanel
from ui_wx.panels.vst_rack_panel import VstRackPanel


@pytest.fixture(scope="module")
def wx_app():
    app = wx.GetApp()
    created = False
    if app is None:
        app = wx.App(False)
        created = True
    yield app
    if created:
        app.Destroy()


@pytest.fixture()
def isolated_app_state():
    orig_project = copy.deepcopy(bm.state.project)
    orig_undo = copy.deepcopy(bm.state.undo_stack)
    orig_redo = copy.deepcopy(bm.state.redo_stack)
    try:
        yield bm.state
    finally:
        bm.state.project = orig_project
        bm.state.undo_stack[:] = orig_undo
        bm.state.redo_stack[:] = orig_redo


def _make_line(line_id: str, speaker: str, text: str, start_ms: int, end_ms: int, gain_db: float = 0.0) -> DialogueLine:
    trk = VoiceTrack(
        id=f"trk-{line_id}",
        label=f"Voz {speaker}",
        speaker=speaker,
        gain_db=gain_db,
    )
    return DialogueLine(
        id=line_id,
        speaker=speaker,
        speakers=[speaker],
        text=text,
        start_ms=start_ms,
        end_ms=end_ms,
        gain_db=gain_db,
        active_track_id=trk.id,
        voice_tracks=[trk],
        words=[WordToken(id=f"w-{line_id}-1", text=text, start_ms=start_ms, end_ms=end_ms)],
    )


def _band_energy(audio: np.ndarray, sr: int, f_lo: float, f_hi: float) -> float:
    mono = audio.mean(axis=1) if audio.ndim == 2 else audio
    spec = np.abs(np.fft.rfft(mono.astype(np.float64))) ** 2
    freqs = np.fft.rfftfreq(len(mono), d=1.0 / float(sr))
    mask = (freqs >= f_lo) & (freqs <= f_hi)
    return float(np.sum(spec[mask]))


def test_bug_053_select_all_lines_for_speaker_excludes_interleaved_speakers(wx_app, isolated_app_state) -> None:
    line_a1 = _make_line("ln-a1", "A", "Primeira", 0, 1000)
    line_b1 = _make_line("ln-b1", "B", "Intercalada", 1000, 2000)
    line_a2 = _make_line("ln-a2", "A", "Segunda", 2000, 3000)
    scene = Scene(id="sc-53", title="Cena 53", lines=[line_a1, line_b1, line_a2])
    isolated_app_state.project = ProjectModel(
        id="proj-53",
        title="Teste BUG-053",
        acts=[Act(id="act-53", title="Ato 1", scenes=[scene])],
        selected_scene_id="sc-53",
        selected_line_id="ln-a1",
    )

    frame = wx.Frame(None)
    try:
        ctrl = StudioController(app_state=isolated_app_state)
        announcements: list[str] = []
        ctrl.announce = lambda msg, interrupt=True: announcements.append(str(msg))
        panel = ScriptTimelinePanel(frame, ctrl)
        panel.sync_from_project()

        select_all_lines_for_speaker(panel, "A")

        resolved = panel.resolve_selection(panel.selection)
        assert resolved is not None
        assert resolved["line_ids"] == ["ln-a1", "ln-a2"]
        assert ctrl.selected_line_ids == ["ln-a1", "ln-a2"]
        assert panel.is_inside_selection(0, 0) is True
        assert panel.is_inside_selection(1, 0) is False
        assert panel.is_inside_selection(2, 0) is True
        assert panel.describe_selection(resolved) == "2 falas selecionadas"

        ids_ctx, info_ctx = build_selection_context_info(panel.flat_lines, resolved, inside=True)
        assert ids_ctx == ["ln-a1", "ln-a2"]
        assert info_ctx is not None
        assert info_ctx["count"] == 2
        assert info_ctx["first_line_id"] == "ln-a1"

        # Seleção contígua tradicional (sem line_ids explícito) preserva o intervalo inteiro
        contig = resolve_selection(
            panel.flat_lines,
            {"kind": "lines", "anchor_line_id": "ln-a1", "focus_line_id": "ln-a2"},
        )
        assert contig is not None
        assert contig["line_ids"] == ["ln-a1", "ln-b1", "ln-a2"]
        assert is_inside_selection(panel.flat_lines, 1, 0, contig) is True
        assert describe_selection(contig) == "3 falas selecionadas"
    finally:
        frame.Destroy()


def test_bug_054_dsp_dispatch_respects_reaeq_reverb_and_surflfo_semantic_params(isolated_app_state) -> None:
    host = isolated_app_state.audio_engine.vst_host
    sr = int(host.sr)
    n = sr
    t = np.arange(n, dtype=np.float32) / float(sr)
    rng = np.random.default_rng(123)
    mono_sig = (
        0.25 * np.sin(2.0 * np.pi * 250.0 * t)
        + 0.25 * np.sin(2.0 * np.pi * 6000.0 * t)
        + 0.08 * rng.normal(0.0, 1.0, size=n).astype(np.float32)
    ).astype(np.float32)
    stereo_sig = np.column_stack([mono_sig, mono_sig]).astype(np.float32)

    # 1. ReaEQ: low_mid_gain_db altera energia em torno de 250 Hz
    inst_eq_cut = host.create_plugin_instance("vst3.reaeq")
    inst_eq_boost = host.create_plugin_instance("vst3.reaeq")
    for p in inst_eq_cut.parameters:
        if p.id == "low_mid_gain_db":
            p.value = -12.0
    for p in inst_eq_boost.parameters:
        if p.id == "low_mid_gain_db":
            p.value = 12.0
    out_eq_cut, _ = host.process_chain_with_auto_gain(stereo_sig, [inst_eq_cut])
    out_eq_boost, _ = host.process_chain_with_auto_gain(stereo_sig, [inst_eq_boost])
    assert not np.allclose(out_eq_cut, out_eq_boost)
    assert _band_energy(out_eq_boost, sr, 200.0, 300.0) > _band_energy(out_eq_cut, sr, 200.0, 300.0) * 2.0

    # 2. native.story_reverb e vst3.reaverbate: damping / dampen_pct atenua altas frequências na cauda
    impulse_hf = np.zeros((sr, 2), dtype=np.float32)
    burst_len = int(0.04 * sr)
    burst_t = np.arange(burst_len, dtype=np.float32) / float(sr)
    burst = (0.6 * np.sin(2.0 * np.pi * 7000.0 * burst_t)).astype(np.float32)
    impulse_hf[:burst_len, 0] = burst
    impulse_hf[:burst_len, 1] = burst

    for pid, param_name in (("native.story_reverb", "damping"), ("vst3.reaverbate", "dampen_pct")):
        inst_bright = host.create_plugin_instance(pid)
        inst_dark = host.create_plugin_instance(pid)
        for inst, damp_val in ((inst_bright, 0.0), (inst_dark, 100.0)):
            for p in inst.parameters:
                if p.id == param_name:
                    p.value = damp_val
                elif p.id in ("wet_mix",):
                    p.value = 80.0
                elif p.id in ("room_size", "room_size_pct"):
                    p.value = 85.0
        out_bright, _ = host.process_chain_with_auto_gain(impulse_hf, [inst_bright])
        out_dark, _ = host.process_chain_with_auto_gain(impulse_hf, [inst_dark])
        tail_slice = slice(int(0.05 * sr), int(0.25 * sr))
        assert not np.allclose(out_bright[tail_slice], out_dark[tail_slice])
        assert _band_energy(out_dark[tail_slice], sr, 4000.0, 12000.0) < _band_energy(
            out_bright[tail_slice], sr, 4000.0, 12000.0
        )

    # 3. nyquist.surf-lfo: foam_bright_hz altera brilho acima de 2 kHz
    silence = np.zeros((sr, 2), dtype=np.float32)
    inst_surf_lo = host.create_plugin_instance("nyquist.surf-lfo")
    inst_surf_hi = host.create_plugin_instance("nyquist.surf-lfo")
    for inst, hz in ((inst_surf_lo, 600.0), (inst_surf_hi, 5500.0)):
        for p in inst.parameters:
            if p.id == "foam_bright_hz":
                p.value = hz
            elif p.id == "mix_pct":
                p.value = 80.0
    out_surf_lo, _ = host.process_chain_with_auto_gain(silence, [inst_surf_lo])
    out_surf_hi, _ = host.process_chain_with_auto_gain(silence, [inst_surf_hi])
    assert not np.allclose(out_surf_lo, out_surf_hi)
    assert _band_energy(out_surf_hi, sr, 2000.0, 6000.0) > _band_energy(out_surf_lo, sr, 2000.0, 6000.0) * 3.0


def test_bug_055_set_voice_track_gain_autosaves_when_only_secondary_lines_change(isolated_app_state) -> None:
    line_1 = _make_line("ln-55-1", "NARRADOR", "No limite.", 0, 1000, gain_db=MAX_GAIN_DB)
    line_2 = _make_line("ln-55-2", "NARRADOR", "Normal.", 1000, 2000, gain_db=0.0)
    scene = Scene(id="sc-55", title="Cena 55", lines=[line_1, line_2])
    isolated_app_state.project = ProjectModel(
        id="proj-55",
        title="Teste BUG-055",
        acts=[Act(id="act-55", title="Ato 1", scenes=[scene])],
        selected_scene_id="sc-55",
        selected_line_id="ln-55-1",
    )

    with patch.object(isolated_app_state, "auto_save") as mock_auto_save:
        resp = set_voice_track_gain_impl(
            LineTrackGainRequest(
                line_id="ln-55-1",
                delta_db=3.0,
                line_ids=["ln-55-1", "ln-55-2"],
                auto_preview=False,
            )
        )
        assert resp["ok"] is True
        assert line_1.gain_db == pytest.approx(MAX_GAIN_DB)
        assert line_2.gain_db == pytest.approx(3.0)
        assert line_2.voice_tracks[0].gain_db == pytest.approx(3.0)
        assert mock_auto_save.call_count == 1

    # Quando todas as falas selecionadas já estão no limite, não deve disparar auto_save nem undo extra
    line_2.gain_db = MAX_GAIN_DB
    line_2.voice_tracks[0].gain_db = MAX_GAIN_DB
    undo_before = len(isolated_app_state.undo_stack)
    with patch.object(isolated_app_state, "auto_save") as mock_auto_save_noop:
        resp_noop = set_voice_track_gain_impl(
            LineTrackGainRequest(
                line_id="ln-55-1",
                delta_db=3.0,
                line_ids=["ln-55-1", "ln-55-2"],
                auto_preview=False,
            )
        )
        assert resp_noop["ok"] is True
        assert mock_auto_save_noop.call_count == 0
        assert len(isolated_app_state.undo_stack) == undo_before


def test_bug_056_vst_rack_clears_soloed_band_on_plugin_target_and_chain_changes(wx_app, isolated_app_state) -> None:
    line = _make_line("ln-56", "NARRADOR", "Teste de rack.", 0, 1000)
    scene = Scene(id="sc-56", title="Cena 56", lines=[line])
    host = isolated_app_state.audio_engine.vst_host
    p1 = host.create_plugin_instance("native.vocal_clarity_eq")
    p2 = host.create_plugin_instance("vst3.gband")
    proj = ProjectModel(
        id="proj-56",
        title="Teste BUG-056",
        acts=[Act(id="act-56", title="Ato 1", scenes=[scene])],
        selected_scene_id="sc-56",
        selected_line_id="ln-56",
        stems={StemLayer.VOICES: StemBusConfig(layer=StemLayer.VOICES, name="Vozes", fx_chain=[p1, p2])},
    )
    isolated_app_state.project = proj

    frame = wx.Frame(None)
    try:
        ctrl = StudioController(app_state=isolated_app_state)
        announcements: list[str] = []
        ctrl.announce = lambda msg, interrupt=True: announcements.append(str(msg))
        panel = VstRackPanel(frame, ctrl)
        panel.sync_from_project()

        # Seleciona explicitamente o parâmetro low_cut_hz no primeiro plugin
        low_cut_idx = next(i for i, p in enumerate(panel.filtered_parameters) if p.id == "low_cut_hz")
        panel.selected_param_idx = low_cut_idx
        panel.sync_from_project()

        with patch.object(bm, "probe_eq_solo", return_value={"ok": True, "spoken": "Solo ativo."}):
            panel.toggle_eq_band_solo()
        assert panel.soloed_band_param_id == "low_cut_hz"

        # 1. Trocar plugin limpa soloed_band_param_id e não exibe marcação fantasma no segundo plugin
        panel.cycle_plugin(1)
        assert panel.soloed_band_param_id is None
        for row in range(panel.list_ctrl.GetItemCount()):
            assert "[SOLO EQ ATIVO]" not in panel.list_ctrl.GetItemText(row, 1)
        announcements.clear()
        panel.announce_current_parameter()
        assert all("[Solo de Banda Ativo]" not in msg for msg in announcements)

        # 2. Trocar alvo limpa soloed_band_param_id
        panel.soloed_band_param_id = "low_cut_hz"
        panel.cycle_target(1)
        assert panel.soloed_band_param_id is None

        # 3. Remover plugin limpa soloed_band_param_id
        panel.set_target("BUS", "voices", announce=False)
        panel.soloed_band_param_id = "low_cut_hz"
        panel.remove_current_plugin()
        assert panel.soloed_band_param_id is None
        for row in range(panel.list_ctrl.GetItemCount()):
            assert "[SOLO EQ ATIVO]" not in panel.list_ctrl.GetItemText(row, 1)

        # 4. Limpar cadeia limpa soloed_band_param_id
        panel.soloed_band_param_id = "low_cut_hz"
        panel.clear_current_chain()
        assert panel.soloed_band_param_id is None
    finally:
        frame.Destroy()
