# Role: controller
"""Testes de limpeza de Pintura Acústica em falas em coro, sincronia Shift+L e remoção no Rack VST."""

from __future__ import annotations

import copy
import gc
from pathlib import Path
from typing import Generator
import pytest
import wx

import backend.main as bm
from backend.engine.spatial_stack_policy import ACOUSTIC_PAINTER_PLUGIN_ID
from backend.models.project import DialogueLine, ProjectModel, SpatialPreset, StemLayer, VoiceCastMember, VoiceTrack
from backend.services.command_parser import NaturalCommandParser
from ui_wx.controller import StudioController
from ui_wx.main_frame import EchosphereMainFrame


@pytest.fixture
def isolated_chorus_project(tmp_path: Path) -> Generator[Path, None, None]:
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


def _make_chorus_line() -> DialogueLine:
    t1 = VoiceTrack(id="trk-renata", speaker="RENATA", spatial_preset=SpatialPreset.MOVE_LEFT_TO_RIGHT.value, enabled=True)
    t2 = VoiceTrack(id="trk-vicente", speaker="VICENTE", spatial_preset=SpatialPreset.MOVE_LEFT_TO_RIGHT.value, enabled=True)
    return DialogueLine(
        id="line-chorus-1",
        speaker="RENATA, VICENTE",
        speakers=["RENATA", "VICENTE"],
        is_chorus=True,
        last_generated_speaker="VICENTE",
        active_track_id="trk-vicente",
        text="para que elas possam exercer seus direitos como cidadãs.",
        spatial_preset=SpatialPreset.CENTER_CLOSE,
        voice_tracks=[t1, t2],
    )


def test_set_active_track_syncs_last_generated_speaker(isolated_chorus_project: Path) -> None:
    """Definir faixa principal (Shift+L) atualiza last_generated_speaker para o personagem da faixa."""
    line = _make_chorus_line()
    bm.state.project.acts[0].scenes[0].lines = [line]
    res = bm.set_primary_voice_track(bm.LineTrackPrimaryRequest(line_id=line.id, track_id="trk-renata"))
    assert res["ok"] is True
    assert line.active_track_id == "trk-renata"
    assert line.last_generated_speaker == "RENATA"


def test_apply_spatial_center_clears_all_chorus_tracks_and_cast(isolated_chorus_project: Path) -> None:
    """Centro Perto (Alt+S / /pintura centro) zera todas as voice_tracks do coro de uma só vez."""
    line = _make_chorus_line()
    bm.state.project.acts[0].scenes[0].lines = [line]
    bm.state.project.selected_line_id = line.id
    bm.state.project.voice_cast["RENATA"] = VoiceCastMember(speaker="RENATA", voice_id="v1", voice_name="Carol", spatial_preset=SpatialPreset.MOVE_LEFT_TO_RIGHT)
    bm.state.project.voice_cast["VICENTE"] = VoiceCastMember(speaker="VICENTE", voice_id="v2", voice_name="Wesley", spatial_preset=SpatialPreset.MOVE_LEFT_TO_RIGHT)

    res = bm.apply_spatial(bm.SpatialUpdateRequest(line_id=line.id, preset=SpatialPreset.CENTER_CLOSE, speaker="VICENTE", stack=False, clear=True))
    assert res["ok"] is True
    assert all(t.spatial_preset == SpatialPreset.CENTER_CLOSE.value for t in line.voice_tracks)
    assert bm.state.project.voice_cast["RENATA"].spatial_preset == SpatialPreset.CENTER_CLOSE
    assert bm.state.project.voice_cast["VICENTE"].spatial_preset == SpatialPreset.CENTER_CLOSE

    # Também valida via parser de comandos (/posicionar centro)
    line.voice_tracks[0].spatial_preset = SpatialPreset.MOVE_RIGHT_TO_LEFT.value
    parser = NaturalCommandParser(
        audio_engine=bm.state.audio_engine, sfx_librarian=bm.state.sfx_librarian,
        telemetry=bm.state.telemetry, elevenlabs=bm.state.elevenlabs, app_state=bm.state,
    )
    res_cmd = parser.execute("/posicionar centro", bm.state.project)
    assert res_cmd["ok"] is True
    assert all(t.spatial_preset == SpatialPreset.CENTER_CLOSE.value for t in line.voice_tracks)


def test_vst_remove_acoustic_painter_resets_legacy_spatial_preset(isolated_chorus_project: Path) -> None:
    """Remover o último native.acoustic_painter em Alt+4 reseta spatial_preset para CENTER_CLOSE."""
    line = _make_chorus_line()
    bm.state.project.acts[0].scenes[0].lines = [line]
    bm.state.project.selected_line_id = line.id
    bm.apply_spatial(bm.SpatialUpdateRequest(line_id=line.id, preset=SpatialPreset.MOVE_LEFT_TO_RIGHT, speaker="RENATA"))
    painter = next(p for p in line.fx_chain if p.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID)

    res_rm = bm.remove_plugin_from_layer(bm.VstRemovePluginRequest(layer=StemLayer.VOICES, target_type="LINE", target_id=line.id, instance_id=painter.instance_id))
    assert res_rm["ok"] is True
    assert not any(p.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID for p in line.fx_chain)
    assert line.spatial_preset == SpatialPreset.CENTER_CLOSE
    assert all(t.spatial_preset == SpatialPreset.CENTER_CLOSE.value for t in line.voice_tracks)


def test_shift_v_on_chorus_targets_single_speaker_without_composite_cast_entry(isolated_chorus_project: Path, monkeypatch) -> None:
    """Shift+V em fala em coro nunca cria chave composta 'RENATA, VICENTE' no elenco."""
    app = wx.App.Get() or wx.App(redirect=False)
    _ = app
    line = _make_chorus_line()
    bm.state.project.acts[0].scenes[0].lines = [line]
    bm.state.project.selected_line_id = line.id
    bm.state.project.voice_cast.pop("RENATA, VICENTE", None)
    captured_speakers = []
    monkeypatch.setattr(bm, "update_elevenlabs_cast", lambda req: (captured_speakers.append(req.speaker), {"ok": True, "spoken": "ok"})[1])

    ctrl = StudioController(app_state=bm.state)
    frame = EchosphereMainFrame(parent=None, controller=ctrl, debug_mode=True)
    try:
        frame.switch_to_panel("SCRIPT", announce=False)
        assert frame.script_panel.handle_key_event(ord("V"), shift=True, ctrl=False, alt=False) is True
        assert captured_speakers == ["VICENTE"]
        assert "RENATA, VICENTE" not in bm.state.project.voice_cast
    finally:
        if getattr(frame, "timer", None) is not None and frame.timer.IsRunning():
            frame.timer.Stop()
        frame.Destroy()
        wx.YieldIfNeeded()
        del frame, ctrl
        gc.collect()
