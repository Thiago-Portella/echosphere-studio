"""Testes diretos da Spec 0007: fluxo unificado de SFX sem catálogo SQLite e topologia Dual-SQLite."""

from __future__ import annotations

import copy
import os
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
import wx

import backend.main as bm
from backend.models.project import ProjectModel, SpatialPreset, StemLayer
from ui_wx.controller import StudioController
from ui_wx.dialogs.add_sfx_file_dialog import AddSfxFileDialog
from ui_wx.dialogs.scene_events_dialog import SceneEventsManagerDialog
from ui_wx.main_frame import EchosphereMainFrame


@pytest.fixture(scope="module")
def wx_app() -> wx.App:
    app = wx.App.Get()
    if app is None:
        app = wx.App(redirect=False)
    return app


@pytest.fixture(scope="module")
def studio_env(wx_app: wx.App):
    orig_dump = copy.deepcopy(bm.state.project.model_dump())
    orig_path = bm.state.current_project_path
    orig_undo = copy.deepcopy(bm.state.undo_stack)
    orig_redo = copy.deepcopy(bm.state.redo_stack)
    bm.state.open_project("demo")
    bm.state.current_project_path = None
    controller = StudioController(app_state=bm.state)
    controller.run_generation_sync = True
    frame = EchosphereMainFrame(parent=None, controller=controller, debug_mode=True)
    yield frame, controller
    try:
        frame.Destroy()
        wx.YieldIfNeeded()
    except Exception:
        pass
    bm.state.project = ProjectModel.model_validate(orig_dump)
    bm.state.current_project_path = orig_path
    bm.state.undo_stack = orig_undo
    bm.state.redo_stack = orig_redo


def _write_test_wav(path: Path, freq_hz: float = 330.0, dur_s: float = 0.4, sr: int = 22050) -> Path:
    t = np.linspace(0.0, dur_s, int(sr * dur_s), endpoint=False, dtype=np.float32)
    sig = (0.45 * np.sin(2.0 * np.pi * freq_hz * t)).astype(np.float32)
    sf.write(str(path), sig, sr)
    return path


def test_spec0007_scenario1_direct_dsp_inspection_and_mtime_cache(tmp_path: Path) -> None:
    """Cenário 1: Inspeção direta em disco com cache em RAM por mtime_ns e zero data/sfx_catalog.db."""
    wav_file = _write_test_wav(tmp_path / "impacto_porta.wav", freq_hz=220.0, dur_s=0.5)
    lib = bm.state.sfx_librarian

    first = lib.inspect_audio_file(wav_file, custom_name="Impacto Pesado")
    assert first["name"] == "Impacto Pesado"
    assert first["duration_ms"] >= 450
    assert first["is_analyzed"] is True
    assert "peak_db" in first and "rms_db" in first

    resolved = str(wav_file.resolve())
    cached_second = lib.inspect_audio_file(wav_file, custom_name="Impacto Cache")
    assert cached_second["name"] == "Impacto Cache"
    assert cached_second["duration_ms"] == first["duration_ms"]
    assert resolved in lib._path_cache

    bad_ext = tmp_path / "texto.txt"
    bad_ext.write_text("nao e audio", encoding="utf-8")
    with pytest.raises(ValueError):
        lib.inspect_audio_file(bad_ext)
    with pytest.raises(FileNotFoundError):
        lib.inspect_audio_file(tmp_path / "inexistente_xyz.wav")

    assert not (bm.state.project_service.base_dir / "data" / "sfx_catalog.db").exists()


def test_spec0007_scenario2_direct_anchor_preroll_and_audition_silence(studio_env, tmp_path: Path) -> None:
    """Cenário 2: Ancoragem direta via caminho em disco com Pre-Roll Ripple e Audition silencioso."""
    frame, ctrl = studio_env
    bm.state.open_project("demo")
    bm.state.current_project_path = None
    frame.script_panel.sync_from_project()

    wav_file = _write_test_wav(tmp_path / "trovao_direto.wav", freq_hz=140.0, dur_s=0.6)
    sc0 = ctrl.get_all_scenes()[0]
    ln1 = sc0.lines[1]
    start_before = ln1.start_ms
    wid = ln1.words[0].id

    try:
        res_aud = bm.audition_sfx_in_place(
            bm.AnchorSfxRequest(
                file_path=str(wav_file),
                custom_name="Trovão Direto",
                word_id=wid,
                layer=StemLayer.SFX,
                spatial_preset=SpatialPreset.CENTER_CLOSE,
                offset_ms=-1200,
                active_panel="SCRIPT",
            )
        )
        assert res_aud["ok"] is True

        dlg = AddSfxFileDialog(parent=frame, controller=ctrl, word_id=wid, origin_control=frame.script_panel.list_ctrl)
        try:
            dlg.txt_path.SetValue(str(wav_file))
            dlg.txt_name.SetValue("Trovão Direto")
            dlg.spin_offset.SetValue(-1200)
            ctrl.speaker.last_announcement = ""
            dlg._on_preview()
            assert ctrl.speaker.last_announcement == ""
            dlg._on_anchor()
            assert dlg.anchored_event is not None
        finally:
            dlg.Destroy()

        assert ln1.start_ms == start_before + 1200
        created = next(e for e in sc0.scene_events if e.id == dlg.anchored_event["id"])
        assert created.asset_path == str(wav_file.resolve())
        assert created.offset_ms == -1200
    finally:
        bm.state.open_project("demo")
        bm.state.current_project_path = None


def test_spec0007_scenario3_vst_event_target_and_float32_processing(studio_env, tmp_path: Path) -> None:
    """Cenário 3: Salto V para VST_RACK selecionando evento ancorado e processamento DSP em float32."""
    frame, ctrl = studio_env
    bm.state.open_project("demo")
    bm.state.current_project_path = None

    wav_file = _write_test_wav(tmp_path / "campainha.wav", freq_hz=660.0, dur_s=0.35)
    sc0 = ctrl.get_all_scenes()[0]
    wid = sc0.lines[0].words[0].id

    try:
        res_anchor = bm.anchor_sfx(
            bm.AnchorSfxRequest(
                file_path=str(wav_file),
                custom_name="Campainha Rack",
                word_id=wid,
                layer=StemLayer.SFX,
                active_panel="SCRIPT",
            )
        )
        assert res_anchor["ok"] is True
        ev_id = res_anchor["event"]["id"]
        evt_obj = next(e for e in sc0.scene_events if e.id == ev_id)

        vst_host = bm.state.audio_engine.vst_host
        catalog = vst_host.scan_available_plugins()
        assert len(catalog) > 0
        plug_meta = catalog[0]
        res_add = bm.add_plugin_to_layer(
            bm.AddPluginRequest(
                plugin_id=plug_meta["plugin_id"],
                target_type="EVENT",
                target_id=ev_id,
                active_panel="VST_RACK",
            )
        )
        assert res_add["ok"] is True
        assert len(evt_obj.fx_chain) == 1

        mgr = SceneEventsManagerDialog(parent=frame, controller=ctrl, scene=sc0, initial_event_id=ev_id)
        try:
            key_evt = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
            key_evt.SetKeyCode(ord("V"))
            mgr._on_list_key_down(key_evt)
            assert mgr.open_vst_for_event_id == ev_id
        finally:
            mgr.Destroy()

        frame.switch_to_panel("VST_RACK", announce=False)
        assert frame.vst_panel.select_event_target(ev_id, announce=True) is True
        assert frame.vst_panel.current_target is not None
        assert frame.vst_panel.current_target.target_type == "EVENT"
        assert frame.vst_panel.current_target.target_id == ev_id
        assert len(frame.vst_panel.current_chain) == 1

        if frame.vst_panel.current_chain[0].parameters:
            before_val = frame.vst_panel.current_chain[0].parameters[0].value
            frame.vst_panel.adjust_current_parameter(1)
            assert len(frame.vst_panel.current_chain) == 1
            assert isinstance(before_val, float)
        frame.vst_panel.toggle_bypass()
        assert frame.vst_panel.current_chain[0].bypassed is True
        frame.vst_panel.toggle_bypass()
        assert frame.vst_panel.current_chain[0].bypassed is False

        cand = bm.state.sfx_librarian.inspect_audio_file(str(wav_file))
        res_aud_fx = bm.state.audio_engine.render_audition_in_place(
            bm.state.project,
            cand,
            word_id=wid,
            offset_ms=-400,
            layer=StemLayer.SFX,
            spatial_preset=SpatialPreset.CENTER_CLOSE,
            gain_db=-2.0,
        )
        assert res_aud_fx["ok"] is True

        buf = np.ones((4096, 2), dtype=np.float32) * 0.25
        processed, _comp_db = vst_host.process_chain_with_auto_gain(buf, evt_obj.fx_chain)
        assert processed.dtype == np.float32
        assert np.all(np.isfinite(processed))
    finally:
        bm.state.open_project("demo")
        bm.state.current_project_path = None
        frame.switch_to_panel("SCRIPT", announce=False)


def test_spec0007_scenario4_unified_ui_commands_and_dual_sqlite(
    studio_env,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cenário 4: Interface unificada sem SFX_LIBRARIAN, comandos naturais, teclas AddSfxFileDialog e doctor Dual-SQLite."""
    frame, ctrl = studio_env
    bm.state.open_project("demo")
    bm.state.current_project_path = None

    try:
        assert frame.notebook.GetPageCount() == 4
        assert not hasattr(frame, "sfx_panel")
        assert all(it["id"] != "SFX_LIBRARY_FOLDER" for it in frame.settings_panel._build_items_model())

        wav_file = _write_test_wav(tmp_path / "passo_madeira.wav", freq_hz=180.0, dur_s=0.3)
        cmd_res = ctrl.execute_natural_command(f'/sfx "{wav_file}" -0.5s')
        assert cmd_res["ok"] is True

        amb_res = ctrl.execute_natural_command("/ambiente chuva -2s")
        assert amb_res["ok"] is True

        bib_res = ctrl.execute_natural_command("/biblioteca")
        assert bib_res["ok"] is False

        wid = ctrl.get_all_scenes()[0].lines[0].words[0].id
        dlg = AddSfxFileDialog(parent=frame, controller=ctrl, word_id=wid)
        try:
            dlg.txt_path.SetValue(str(wav_file))
            dlg.txt_name.SetValue("Passo Teste Tecla")
            dlg.btn_preview.SetFocus()
            wx.YieldIfNeeded()

            enter_evt = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
            enter_evt.SetKeyCode(wx.WXK_RETURN)
            dlg._on_char_hook(enter_evt)
            assert dlg.anchored_event is None

            preview_calls: list[str] = []
            audition_calls: list[str] = []
            monkeypatch.setattr(dlg, "_on_preview", lambda _e=None: preview_calls.append("p"))
            monkeypatch.setattr(dlg, "_on_audition", lambda _e=None: audition_calls.append("a"))

            p_evt = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
            p_evt.SetKeyCode(ord("P"))
            dlg._on_char_hook(p_evt)
            a_evt = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
            a_evt.SetKeyCode(ord("A"))
            dlg._on_char_hook(a_evt)
            assert preview_calls == ["p"]
            assert audition_calls == ["a"]
            assert dlg.anchored_event is None
        finally:
            dlg.Destroy()

        import tools.dev as dev_tool

        fake_root = tmp_path / "doctor_root"
        (fake_root / "data").mkdir(parents=True, exist_ok=True)
        (fake_root / "logs").mkdir(parents=True, exist_ok=True)
        (fake_root / "docs").mkdir(parents=True, exist_ok=True)
        (fake_root / "specs").mkdir(parents=True, exist_ok=True)
        for rel in (
            "specs/0007-direct-sfx-workflow-and-dual-sqlite-proposal.md",
            "specs/0007-direct-sfx-workflow-and-dual-sqlite-behaviour.md",
            "specs/0007-direct-sfx-workflow-and-dual-sqlite-tech.md",
            "docs/ARCHITECTURE.md",
        ):
            (fake_root / rel).write_text("ok", encoding="utf-8")
        (fake_root / "data" / "sfx_catalog.db").write_bytes(b"legacy")

        monkeypatch.setattr(dev_tool, "ROOT_DIR", fake_root)
        doc_errors = dev_tool.check_doctor(fix=False)
        assert isinstance(doc_errors, list)
        assert any("sfx_catalog.db" in err for err in doc_errors)

        from ui_wx.controller import PANEL_ORDER

        assert "SFX_LIBRARIAN" not in PANEL_ORDER
        assert not (bm.state.project_service.base_dir / "data" / "sfx_catalog.db").exists()
    finally:
        bm.state.open_project("demo")
        bm.state.current_project_path = None
