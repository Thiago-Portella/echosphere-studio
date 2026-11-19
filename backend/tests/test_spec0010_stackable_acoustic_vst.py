# Role: controller
"""Testes automatizados da Spec 0010: Pintura Acústica Empilhável e Unificação como Plugin VST."""

from __future__ import annotations

import copy
import gc
from pathlib import Path
from typing import Generator, List
import numpy as np
import pytest
import soundfile as sf
import wx

import backend.main as bm
from backend.engine.export_service import ExportDelivery, ExportFormat, ExportScope, ExportService
from backend.engine.spatial_stack_policy import ACOUSTIC_PAINTER_PLUGIN_ID, get_instance_preset_tag
from backend.models.project import DialogueLine, ProjectModel, SpatialPreset, StemLayer
from backend.services.command_parser import NaturalCommandParser
from ui_wx.controller import StudioController
from ui_wx.main_frame import EchosphereMainFrame


@pytest.fixture
def isolated_project(tmp_path: Path) -> Generator[Path, None, None]:
    orig_dump = copy.deepcopy(bm.state.project.model_dump())
    orig_path = bm.state.current_project_path
    orig_undo = copy.deepcopy(bm.state.undo_stack)
    orig_redo = copy.deepcopy(bm.state.redo_stack)
    try:
        bm.state.open_project("demo")
        bm.state.current_project_path = None
        bm.state.undo_stack.clear()
        bm.state.redo_stack.clear()
        yield tmp_path
    finally:
        bm.state.project = ProjectModel.model_validate(orig_dump)
        bm.state.current_project_path = orig_path
        bm.state.undo_stack = orig_undo
        bm.state.redo_stack = orig_redo


def _write_test_tone(path: Path, sr: int = 44100, sec: float = 1.2) -> None:
    n = int(sr * sec)
    t = np.arange(n, dtype=np.float32) / float(sr)
    tone = (0.28 * np.sin(2.0 * np.pi * 1000.0 * t) + 0.14 * np.sin(2.0 * np.pi * 6500.0 * t)).astype(np.float32)
    sf.write(str(path), np.column_stack([tone, tone]).astype(np.float32), sr)


def test_concrete_usage_example_from_behaviour_spec(isolated_project: Path) -> None:
    """Exemplo Concreto literal da Behaviour Spec 0010 com default stack=True."""
    bm.state.open_project("demo")
    line = bm.state.project.acts[0].scenes[0].lines[0]
    res1 = bm.apply_spatial(bm.SpatialUpdateRequest(line_id=line.id, preset=SpatialPreset.PHONE_RADIO))
    res2 = bm.apply_spatial(bm.SpatialUpdateRequest(line_id=line.id, preset=SpatialPreset.MOVE_LEFT_TO_RIGHT))
    assert res1["ok"] is True and res2["ok"] is True
    assert "PHONE_RADIO" in res2["stacked_presets"]
    assert "MOVE_LEFT_TO_RIGHT" in res2["stacked_presets"]
    assert len([p for p in line.fx_chain if p.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID]) == 2


def test_scenario_1_stacked_dsp_renders_phone_filter_and_stereo_movement_and_preserves_past(isolated_project: Path) -> None:
    """Cenário 1: Empilhar telefone + movimento altera espectro, panorâmica e ExportService."""
    tone_wav = isolated_project / "voice_tone.wav"
    _write_test_tone(tone_wav, sr=bm.state.audio_engine.sr, sec=1.2)
    scene = bm.state.project.acts[0].scenes[0]
    line1, line2 = scene.lines[0], scene.lines[1]
    line1.speaker, line1.audio_path = "ANA", str(tone_wav)
    line1.voice_tracks.clear()
    line2.speaker, line2.spatial_preset, line2.audio_path = "ANA", SpatialPreset.CENTER_CLOSE, str(tone_wav)
    line2.fx_chain.clear()
    line2.voice_tracks.clear()

    bm.apply_spatial(bm.SpatialUpdateRequest(line_id=line1.id, preset=SpatialPreset.LEFT_CLOSE, speaker="ANA"))
    bm.apply_spatial(bm.SpatialUpdateRequest(line_id=line2.id, preset=SpatialPreset.PHONE_RADIO, speaker="ANA"))
    bm.apply_spatial(bm.SpatialUpdateRequest(line_id=line2.id, preset=SpatialPreset.MOVE_LEFT_TO_RIGHT, speaker="ANA"))
    assert len([p for p in line1.fx_chain if p.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID]) == 1
    assert [get_instance_preset_tag(p) for p in line2.fx_chain if p.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID] == ["PHONE_RADIO", "MOVE_LEFT_TO_RIGHT"]

    raw, _ = sf.read(str(tone_wav), dtype="float32")
    processed, _ = bm.state.audio_engine.vst_host.process_chain_with_auto_gain(raw, line2.fx_chain)
    assert processed.dtype == np.float32
    assert np.all(np.isfinite(processed))

    n = processed.shape[0]
    assert float(np.sqrt(np.mean(processed[: n // 4, 0] ** 2))) > float(np.sqrt(np.mean(processed[: n // 4, 1] ** 2))) * 1.4
    assert float(np.sqrt(np.mean(processed[-n // 4 :, 1] ** 2))) > float(np.sqrt(np.mean(processed[-n // 4 :, 0] ** 2))) * 1.4
    freqs = np.fft.rfftfreq(n, 1.0 / bm.state.audio_engine.sr)
    hi = freqs > 5000.0
    assert float(np.max(np.abs(np.fft.rfft(processed[:, 0] + processed[:, 1]))[hi])) < float(np.max(np.abs(np.fft.rfft(raw[:, 0]))[hi])) * 0.45

    mix_buf = bm.state.audio_engine.precompose_line_monitoring_buffer(bm.state.project, line2)
    assert mix_buf.shape[0] == raw.shape[0] and np.all(np.isfinite(mix_buf))

    line2.start_ms, line2.end_ms = 0, 1200
    scene.lines = [line2]
    bm.state.project.acts = [bm.state.project.acts[0]]
    bm.state.project.acts[0].scenes = [scene]
    bm.state.project.selected_scene_id = scene.id
    exp_res = ExportService(sample_rate=bm.state.audio_engine.sr).export_project(
        bm.state.project,
        bm.state.audio_engine,
        scope=ExportScope.CURRENT_SCENE,
        delivery=ExportDelivery.ISOLATED_CHARACTERS,
        audio_format=ExportFormat.WAV_24,
        export_subtitles=False,
        output_dir=str(isolated_project / "exp"),
    )
    assert exp_res["ok"] is True
    exp_sig, exp_sr = sf.read(str(next(Path(f["path"]) for f in exp_res["files"] if f["type"] == "CHARACTER_TRACK")), dtype="float32")
    n_voice = min(exp_sig.shape[0], int(exp_sr * 1.2))
    seg = exp_sig[:n_voice]
    q = max(1, n_voice // 4)
    assert float(np.sqrt(np.mean(seg[-q:, 1] ** 2))) > float(np.sqrt(np.mean(seg[-q:, 0] ** 2))) * 1.4


def test_scenario_2_and_3_wx_shortcuts_s_vst_rack_and_single_alt_s_list(isolated_project: Path, monkeypatch) -> None:
    """Cenário 3: Ctrl+Shift+S removido, Alt+S única lista, S->LINE e Shift+S->CHARACTER com 1 anúncio."""
    app = wx.App.Get() or wx.App(redirect=False)
    ctrl = StudioController(app_state=bm.state)
    frame = EchosphereMainFrame(parent=None, controller=ctrl, debug_mode=True)
    announcements: List[str] = []
    orig_announce = ctrl.announce
    monkeypatch.setattr(ctrl, "announce", lambda msg, **kw: (announcements.append(msg), orig_announce(msg, **kw)))
    try:
        frame.switch_to_panel("SCRIPT", announce=False)
        sp = frame.script_panel
        cur_line = sp.current_line
        assert cur_line is not None
        dropdown_calls: List[str] = []
        monkeypatch.setattr(sp, "_open_spatial_dropdown", lambda: dropdown_calls.append("alt_s"))
        assert sp.handle_key_event(ord("S"), shift=True, ctrl=True, alt=False) is False
        assert sp.handle_key_event(ord("S"), shift=False, ctrl=False, alt=True) is False
        assert dropdown_calls == []

        announcements.clear()
        assert sp.handle_key_event(ord("S"), shift=False, ctrl=False, alt=False) is True
        assert ctrl.active_panel == "VST_RACK"
        assert frame.vst_panel.current_target.target_type == "LINE"
        assert frame.vst_panel.current_target.target_id == cur_line.id
        assert len(announcements) == 1

        frame.switch_to_panel("SCRIPT", announce=False)
        announcements.clear()
        assert sp.handle_key_event(ord("S"), shift=True, ctrl=False, alt=False) is True
        assert ctrl.active_panel == "VST_RACK"
        assert frame.vst_panel.current_target.target_type == "CHARACTER"
        assert frame.vst_panel.current_target.target_id.upper() == cur_line.speaker.upper()
        assert len(announcements) == 1

        # Aplica preset espacial de fábrica direto do Rack VST e remove em seguida (Spec 0012)
        res_preset = bm.apply_vst_chain_preset(
            bm.VstPresetApplyRequest(preset_id="factory.spatial_move_left_to_right", layer=StemLayer.VOICES, target_type="LINE", target_id=cur_line.id, replace_existing=False)
        )
        assert res_preset["ok"] is True
        assert any(p.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID for p in cur_line.fx_chain)
    finally:
        if getattr(frame, "timer", None) is not None and frame.timer.IsRunning():
            frame.timer.Stop()
        frame.Destroy()
        wx.YieldIfNeeded()
        del frame, ctrl
        gc.collect()


def test_scenario_4_command_parser_stacks_multiple_spatial_effects(isolated_project: Path) -> None:
    """Paleta / combina telefone + movimento na mesma fala sem perder efeitos com 'voz normal'."""
    parser = NaturalCommandParser(
        audio_engine=bm.state.audio_engine, sfx_librarian=bm.state.sfx_librarian,
        telemetry=bm.state.telemetry, elevenlabs=bm.state.elevenlabs, app_state=bm.state,
    )
    line = bm.state.project.acts[0].scenes[0].lines[0]
    bm.state.project.selected_line_id = line.id
    res = parser.execute("/empilhar voz normal no telefone + mover esquerda -> direita 3s", bm.state.project)
    assert res["ok"] is True
    assert set(res["stacked_presets"]) >= {"MOVE_LEFT_TO_RIGHT", "PHONE_RADIO"}
    painters = [p for p in line.fx_chain if p.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID]
    assert len(painters) == 2


def test_scenario_5_clearing_spatial_preserves_other_vst_plugins(isolated_project: Path) -> None:
    """Cenário 2: CENTER_CLOSE / clear=True remove apenas pintores acústicos mantendo compressor."""
    line = bm.state.project.acts[0].scenes[0].lines[0]
    bm.add_plugin_to_layer(bm.AddPluginRequest(layer=StemLayer.VOICES, plugin_id="native.studio_compressor", target_type="LINE", target_id=line.id))
    bm.apply_spatial(bm.SpatialUpdateRequest(line_id=line.id, preset=SpatialPreset.CAVE_ECHO))
    bm.apply_spatial(bm.SpatialUpdateRequest(line_id=line.id, preset=SpatialPreset.PHONE_RADIO))
    assert len(line.fx_chain) == 3

    res_clear = bm.apply_spatial(bm.SpatialUpdateRequest(line_id=line.id, preset=SpatialPreset.CENTER_CLOSE, stack=False, clear=True))
    assert res_clear["ok"] is True
    assert res_clear["stacked_presets"] == ["CENTER_CLOSE"]
    remaining_ids = [p.plugin_id for p in line.fx_chain]
    assert remaining_ids == ["native.studio_compressor"]


def test_scenario_4_behaviour_spec_vst_rack_direct_plugin_and_auto_gain_false(isolated_project: Path) -> None:
    """Cenário 4 da Behaviour Spec: inserção direta em Alt+4, 8 parâmetros, categorias e auto_gain_match=False."""
    line = bm.state.project.acts[0].scenes[0].lines[0]
    line.fx_chain.clear()
    add_res = bm.add_plugin_to_layer(bm.AddPluginRequest(layer=StemLayer.VOICES, plugin_id=ACOUSTIC_PAINTER_PLUGIN_ID, target_type="LINE", target_id=line.id, active_panel="VST_RACK"))
    assert add_res["ok"] is True
    assert "Auto-Gain Match desativado" in add_res["spoken"]
    assert line.fx_explicitly_set is True
    assert line.spatial_explicitly_set is True
    inst = line.fx_chain[0]
    assert inst.auto_gain_match is False
    pmap = {p.id: p for p in inst.parameters}
    assert {"phone_radio_pct", "occlusion_pct", "cave_echo_pct", "pan_start_pct", "pan_end_pct", "distance_start_pct", "distance_end_pct", "wet_mix"} <= set(pmap)
    assert {p.category for p in inst.parameters} >= {"Frequências", "Espaço", "Saída/Mix"}

    pmap["phone_radio_pct"].value, pmap["occlusion_pct"].value, pmap["cave_echo_pct"].value = 100.0, 100.0, 80.0
    pmap["pan_start_pct"].value, pmap["pan_end_pct"].value = -80.0, 80.0
    tone_wav = isolated_project / "rack.wav"
    _write_test_tone(tone_wav, sr=bm.state.audio_engine.sr, sec=0.6)
    raw, _ = sf.read(str(tone_wav), dtype="float32")
    out, comp_db = bm.state.audio_engine.vst_host.process_chain_with_auto_gain(raw, line.fx_chain)
    assert out.dtype == np.float32
    assert np.all(np.isfinite(out))
    assert comp_db == 0.0
    assert float(np.sqrt(np.mean(out ** 2))) < float(np.sqrt(np.mean(raw ** 2))) * 0.6


def test_scenario_5_behaviour_spec_past_immutability_three_lines(isolated_project: Path) -> None:
    """Cenário 5 da Behaviour Spec: 3 falas de VIAJANTE; empilhar na Fala 3 preserva Falas 1 e 2."""
    scene = bm.state.project.acts[0].scenes[0]
    scene.lines = [
        DialogueLine(id="l-v1", speaker="VIAJANTE", text="Fala 1.", start_ms=0, end_ms=900, spatial_preset=SpatialPreset.RIGHT_CLOSE, spatial_explicitly_set=True),
        DialogueLine(id="l-v2", speaker="VIAJANTE", text="Fala 2.", start_ms=1000, end_ms=1900, spatial_preset=SpatialPreset.RIGHT_CLOSE),
        DialogueLine(id="l-v3", speaker="VIAJANTE", text="Fala 3.", start_ms=2000, end_ms=2900, spatial_preset=SpatialPreset.RIGHT_CLOSE),
    ]
    bm.apply_spatial(bm.SpatialUpdateRequest(line_id="l-v3", preset=SpatialPreset.PHONE_RADIO, speaker="VIAJANTE"))
    bm.apply_spatial(bm.SpatialUpdateRequest(line_id="l-v3", preset=SpatialPreset.MOVE_LEFT_TO_RIGHT, speaker="VIAJANTE"))

    assert scene.lines[0].spatial_preset == SpatialPreset.RIGHT_CLOSE
    assert scene.lines[0].fx_chain == []
    assert scene.lines[1].spatial_preset == SpatialPreset.RIGHT_CLOSE
    assert scene.lines[1].fx_chain == []
    assert [get_instance_preset_tag(p) for p in scene.lines[2].fx_chain if p.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID] == ["RIGHT_CLOSE", "PHONE_RADIO", "MOVE_LEFT_TO_RIGHT"]
    assert [get_instance_preset_tag(p) for p in bm.state.project.voice_cast["VIAJANTE"].fx_chain if p.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID] == ["PHONE_RADIO", "MOVE_LEFT_TO_RIGHT"]


def test_chorus_stereo_spread_presets_and_independent_track_separation(isolated_project: Path) -> None:
    """Valida chorus_spread_pct no Pintor Acústico, 4 presets de palco e separação real L/R na renderização."""
    from backend.models.project import VoiceTrack

    wav_a = isolated_project / "voice_josefa.wav"
    wav_b = isolated_project / "voice_renata.wav"
    sr = bm.state.audio_engine.sr
    n = int(sr * 0.5)
    t = np.arange(n, dtype=np.float32) / float(sr)
    sig_a = (0.3 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
    sig_b = (0.3 * np.sin(2.0 * np.pi * 880.0 * t)).astype(np.float32)
    sf.write(str(wav_a), np.column_stack([sig_a, sig_a]), sr)
    sf.write(str(wav_b), np.column_stack([sig_b, sig_b]), sr)

    scene = bm.state.project.acts[0].scenes[0]
    solo_line = DialogueLine(id="l-solo-j", speaker="JOSEFA", text="Fala solo.", start_ms=0, end_ms=500, pan=0.0)
    chorus_line = DialogueLine(
        id="l-chorus-jr",
        speaker="JOSEFA, RENATA",
        speakers=["JOSEFA", "RENATA"],
        text="Fala em dueto.",
        start_ms=800,
        end_ms=1300,
        is_multi_track=True,
        voice_tracks=[
            VoiceTrack(id="t-j", speaker="JOSEFA", label="JOSEFA", audio_file_path=str(wav_a), enabled=True, pan=0.0),
            VoiceTrack(id="t-r", speaker="RENATA", label="RENATA", audio_file_path=str(wav_b), enabled=True, pan=0.0),
        ],
    )
    scene.lines = [solo_line, chorus_line]
    bm.state.project.selected_line_id = chorus_line.id

    # 1. Aplica preset de Palco Dueto/Coro Amplo (±75% Esq/Dir)
    res_p = bm.apply_vst_chain_preset(
        bm.VstPresetApplyRequest(preset_id="factory.spatial_chorus_stage_75", layer=StemLayer.VOICES, target_type="LINE", target_id=chorus_line.id)
    )
    assert res_p["ok"] is True
    assert any(p.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID for p in chorus_line.fx_chain)
    assert any(pm.id == "chorus_spread_pct" and abs(pm.value - 75.0) < 1e-4 for pl in chorus_line.fx_chain if pl.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID for pm in pl.parameters)

    # Verifica que na renderização full_mix a faixa de JOSEFA (t-j) e a de RENATA (t-r) ficaram separadas
    voice_bus, _, _ = bm.state.audio_engine.render_full_mix(bm.state.project)
    s0 = int(sr * (chorus_line.start_ms / 1000.0)) + 200
    s1 = s0 + 4096
    seg = voice_bus[s0:s1]
    fft_l = np.abs(np.fft.rfft(seg[:, 0]))
    fft_r = np.abs(np.fft.rfft(seg[:, 1]))
    freqs = np.fft.rfftfreq(seg.shape[0], 1.0 / sr)
    idx_440 = int(np.argmin(np.abs(freqs - 440.0)))
    idx_880 = int(np.argmin(np.abs(freqs - 880.0)))
    assert fft_l[idx_440] > fft_r[idx_440] * 3.0
    assert fft_r[idx_880] > fft_l[idx_880] * 3.0

    # 2. Aplica preset Invertido (±45% Dir/Esq) e verifica inversão dos canais
    res_inv = bm.apply_vst_chain_preset(
        bm.VstPresetApplyRequest(preset_id="factory.spatial_chorus_stage_inv_45", layer=StemLayer.VOICES, target_type="LINE", target_id=chorus_line.id)
    )
    assert res_inv["ok"] is True
    voice_bus_inv, _, _ = bm.state.audio_engine.render_full_mix(bm.state.project)
    seg_inv = voice_bus_inv[s0:s1]
    fft_l_inv = np.abs(np.fft.rfft(seg_inv[:, 0]))
    fft_r_inv = np.abs(np.fft.rfft(seg_inv[:, 1]))
    assert fft_r_inv[idx_440] > fft_l_inv[idx_440] * 1.8
    assert fft_l_inv[idx_880] > fft_r_inv[idx_880] * 1.8

    # 3. Aplica preset Centralizado e valida volta ao centro
    res_c = bm.apply_vst_chain_preset(
        bm.VstPresetApplyRequest(preset_id="factory.spatial_chorus_center", layer=StemLayer.VOICES, target_type="LINE", target_id=chorus_line.id)
    )
    assert res_c["ok"] is True
    voice_bus_c, _, _ = bm.state.audio_engine.render_full_mix(bm.state.project)
    seg_c = voice_bus_c[s0:s1]
    assert abs(float(np.sqrt(np.mean(seg_c[:, 0] ** 2))) - float(np.sqrt(np.mean(seg_c[:, 1] ** 2)))) < 0.02

    # 4. Comando natural '/palco' e preservação de voice_cast solo
    parser = NaturalCommandParser(bm.state.audio_engine, bm.state.sfx_librarian, bm.state.telemetry, bm.state.elevenlabs, bm.state)
    res_cmd = parser.execute("/palco", bm.state.project)
    assert res_cmd["ok"] is True
    assert chorus_line.voice_tracks[0].pan < 0.0 and chorus_line.voice_tracks[1].pan > 0.0
    assert bm.state.project.voice_cast.get("JOSEFA") is None or bm.state.project.voice_cast["JOSEFA"].pan == 0.0
    assert solo_line.pan == 0.0
