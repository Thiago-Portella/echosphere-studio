# Role: controller
"""Testes 1-a-1 da Spec 0008: Área de Transferência de SFX, Crossfade na Mesma Camada e Loop Sem Cliques."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import List

import numpy as np
import pytest
import soundfile as sf
import wx

import backend.main as bm
from backend.engine.loop_crossfade_policy import render_seamless_loop
from backend.models.project import ProjectModel, SpatialPreset, StemLayer
from ui_wx.clipboard_sfx_helper import set_clipboard_fallback_for_test
from ui_wx.controller import StudioController
from ui_wx.dialogs.add_sfx_file_dialog import AddSfxFileDialog
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog
from ui_wx.dialogs.scene_events_dialog import SceneEventsManagerDialog
from ui_wx.main_frame import EchosphereMainFrame


@pytest.fixture(scope="module")
def wx_app() -> wx.App:
    app = wx.App.Get()
    return wx.App(redirect=False) if app is None else app


@pytest.fixture(scope="module")
def studio_env(wx_app: wx.App):
    orig = copy.deepcopy(bm.state.project.model_dump())
    orig_path, orig_undo, orig_redo = bm.state.current_project_path, copy.deepcopy(bm.state.undo_stack), copy.deepcopy(bm.state.redo_stack)
    bm.state.open_project("demo")
    bm.state.current_project_path = None
    ctrl = StudioController(app_state=bm.state)
    ctrl.run_generation_sync = True
    frame = EchosphereMainFrame(parent=None, controller=ctrl, debug_mode=True)
    yield frame, ctrl
    try:
        frame.Destroy()
        wx.YieldIfNeeded()
    except Exception:
        pass
    set_clipboard_fallback_for_test(None)
    bm.state.project, bm.state.current_project_path = ProjectModel.model_validate(orig), orig_path
    bm.state.undo_stack, bm.state.redo_stack = orig_undo, orig_redo


def _write_test_wav(path: Path, freq_hz: float = 330.0, dur_s: float = 0.5, sr: int = 44100) -> Path:
    t = np.linspace(0.0, dur_s, int(sr * dur_s), endpoint=False, dtype=np.float32)
    sf.write(str(path), (0.45 * np.sin(2.0 * np.pi * freq_hz * t)).astype(np.float32), sr)
    return path


def _snap_imported() -> set[Path]:
    imp = Path(bm.state.base_dir) / "assets" / "sfx_imported"
    return set(imp.glob("*")) if imp.exists() else set()


def _clean_new_imported(before: set[Path]) -> None:
    imp = Path(bm.state.base_dir) / "assets" / "sfx_imported"
    if imp.exists():
        for p in set(imp.glob("*")) - before:
            try:
                p.unlink()
            except Exception:
                pass


def _recent_telemetry_categories(limit: int = 25) -> List[str]:
    rows = bm.state.telemetry.get_timeline(last_n=limit)
    return [str(r.get("category") or "") for r in reversed(rows)]


def _recent_focus_targets(limit: int = 10) -> List[str]:
    rows = bm.state.telemetry.get_timeline(last_n=limit, category="FOCUS_CHANGE")
    return [str(r.get("active_element_id") or "") for r in reversed(rows)]


def _key(panel, code: int, ctrl: bool = False, shift: bool = False, alt: bool = False) -> bool:
    return panel.handle_key_event(code, shift=shift, ctrl=ctrl, alt=alt, is_repeat=False)


def _mgr_key(mgr: SceneEventsManagerDialog, code: int, ctrl: bool = False, shift: bool = False, alt: bool = False) -> None:
    ev = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
    ev.SetKeyCode(code)
    ev.SetControlDown(ctrl)
    ev.SetShiftDown(shift)
    ev.SetAltDown(alt)
    mgr._on_list_key_down(ev)


def test_spec0008_concrete_usage_example(tmp_path: Path) -> None:
    """Exemplo Concreto de Uso literal da Spec 0008: cópia, colagem com importação e loop equal-power."""
    before = _snap_imported()
    orig = copy.deepcopy(bm.state.project.model_dump())
    prev_tel = bm.state.telemetry.enabled
    bm.state.telemetry.enabled = True
    bm.state.open_project("demo")
    bm.state.current_project_path = None
    try:
        sc0 = bm.state.project.acts[0].scenes[0]
        w_orig, w_dst = sc0.lines[0].words[0], sc0.lines[1].words[0]
        ext_wav = _write_test_wav(tmp_path / "impacto_teste.wav", freq_hz=260.0, dur_s=0.45)
        src_evt = bm.anchor_sfx(bm.AnchorSfxRequest(file_path=str(ext_wav), custom_name="Impacto Teste", word_id=w_orig.id, layer=StemLayer.SFX, gain_db=-3.0, pan=0.25, offset_ms=-400))
        assert src_evt["ok"] is True

        copy_res = bm.copy_anchored_sfx_event(bm.SfxCopyRequest(event_id=src_evt["event"]["id"]))
        assert copy_res["ok"] is True and "SFX_COPIED" in _recent_telemetry_categories()
        paste_res = bm.paste_sfx_at_cursor(bm.SfxPasteRequest(word_id=w_dst.id, clipboard_text=copy_res["clipboard_payload"], auto_preview=False))
        assert paste_res["ok"] is True and paste_res["event"]["gain_db"] == pytest.approx(-3.0) and paste_res["event"]["pan"] == pytest.approx(0.25)
        assert "SFX_PASTED" in _recent_telemetry_categories()

        ext_wav2 = _write_test_wav(tmp_path / "trovao_colado.wav", freq_hz=120.0, dur_s=0.5)
        res_file = bm.paste_sfx_at_cursor(bm.SfxPasteRequest(word_id=w_dst.id, file_path=str(ext_wav2), auto_preview=False))
        assert res_file["ok"] is True and "sfx_imported" in res_file["event"]["asset_path"].replace("\\", "/")
        assert Path(res_file["event"]["asset_path"]).exists()

        sr = 44100
        looped = render_seamless_loop(np.ones((sr, 2), dtype=np.float32) * 0.4, int(sr * 2.5), sample_rate=sr, crossfade_ms=200)
        assert looped.shape == (int(sr * 2.5), 2) and looped.dtype == np.float32 and np.all(np.isfinite(looped))
    finally:
        bm.state.telemetry.enabled = prev_tel
        bm.state.project = ProjectModel.model_validate(orig)
        _clean_new_imported(before)


def test_spec0008_scenario1_paste_external_wav_and_import_to_workspace(studio_env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Cenário 1: Ctrl+V com arquivo externo abre AddSfxFileDialog pré-preenchido; confirmação/paste_sfx_at_cursor importa e ancora."""
    frame, ctrl = studio_env
    before = _snap_imported()
    bm.state.open_project("demo")
    bm.state.current_project_path = None
    sp = frame.script_panel
    sp.sync_from_project()
    set_clipboard_fallback_for_test("")
    opened_paths: list[str] = []
    orig_init = AddSfxFileDialog.__init__
    monkeypatch.setattr(AddSfxFileDialog, "__init__", lambda s, *a, **kw: (opened_paths.append(str(kw.get("initial_file_path") or "")), orig_init(s, *a, **kw))[1])
    monkeypatch.setattr(AddSfxFileDialog, "ShowModal", lambda s: (s._close_with(wx.ID_CANCEL), wx.ID_CANCEL)[1])
    try:
        wav_ext = _write_test_wav(tmp_path / "porta_rangendo.wav", freq_hz=410.0, dur_s=0.4)
        set_clipboard_fallback_for_test(str(wav_ext))
        target_wid = sp.current_word.id
        ev_before = len(sp.current_scene.scene_events)

        assert _key(sp, ord("V"), ctrl=True) is True
        assert opened_paths == [str(wav_ext)]
        assert len(sp.current_scene.scene_events) == ev_before

        paste_res = bm.paste_sfx_at_cursor(bm.SfxPasteRequest(word_id=target_wid, file_path=str(wav_ext), auto_preview=True))
        assert paste_res["ok"] is True
        assert len(sp.current_scene.scene_events) == ev_before + 1
        created = sp.current_scene.scene_events[-1]
        assert created.anchor_word_id == target_wid and created.layer == StemLayer.SFX
        assert "sfx_imported" in created.asset_path.replace("\\", "/") and Path(created.asset_path).exists()
        assert "SFX_PASTED" in _recent_telemetry_categories()
    finally:
        set_clipboard_fallback_for_test(None)
        bm.state.open_project("demo")
        _clean_new_imported(before)


def test_spec0008_scenario2_copy_full_sfx_with_vst_and_paste_clone(studio_env, tmp_path: Path) -> None:
    """Cenário 2: Ctrl+C -> Ctrl+V preserva todos os atributos e clona cadeia fx_chain independente (e no Gerenciador)."""
    frame, ctrl = studio_env
    bm.state.open_project("demo")
    bm.state.current_project_path = None
    sp = frame.script_panel
    sp.sync_from_project()
    set_clipboard_fallback_for_test("")
    try:
        sc0 = ctrl.get_all_scenes()[0]
        w_src, w_dst = sc0.lines[0].words[0], sc0.lines[1].words[-1]
        wav_file = _write_test_wav(tmp_path / "impacto_vst.wav", freq_hz=310.0, dur_s=0.4)
        orig_id = bm.anchor_sfx(
            bm.AnchorSfxRequest(
                file_path=str(wav_file), custom_name="Impacto VST", word_id=w_src.id,
                layer=StemLayer.AMBIENCE, spatial_preset=SpatialPreset.LEFT_FAR,
                gain_db=-4.5, pan=-0.35, offset_ms=-800, entry_mode="OVERLAP", loop_scene=True,
            )
        )["event"]["id"]
        bm.update_anchored_sfx_event(bm.SfxEventUpdateRequest(event_id=orig_id, pan_end=0.45, fade_in_ms=150, fade_out_ms=650, end_anchor_word_id=w_dst.id, auto_preview=False))
        plug_meta = bm.state.audio_engine.vst_host.scan_available_plugins()[0]
        assert bm.add_plugin_to_layer(bm.AddPluginRequest(plugin_id=plug_meta["plugin_id"], target_type="EVENT", target_id=orig_id, active_panel="VST_RACK"))["ok"] is True
        orig_ev = next(e for e in sc0.scene_events if e.id == orig_id)
        orig_inst_id = orig_ev.fx_chain[0].instance_id

        sp.sync_from_project()
        sp.move_to_global(0)
        sp.move_to_word(0)
        assert _key(sp, ord("C"), ctrl=True) is True
        assert "SFX_COPIED" in _recent_telemetry_categories()

        sp.move_to_global(1)
        sp.move_to_word(len(sc0.lines[1].words) - 1)
        assert _key(sp, ord("V"), ctrl=True) is True
        clones = [e for e in sc0.scene_events if e.anchor_word_id == w_dst.id and e.id != orig_id]
        assert len(clones) == 1
        c = clones[0]
        assert c.gain_db == pytest.approx(-4.5) and c.pan == pytest.approx(-0.35) and c.pan_end == pytest.approx(0.45)
        assert c.spatial_preset == SpatialPreset.LEFT_FAR and c.layer == StemLayer.AMBIENCE
        assert c.offset_ms == -800 and c.entry_mode == "OVERLAP" and c.loop_scene is True
        assert c.fade_in_ms == 150 and c.fade_out_ms == 650 and c.end_anchor_word_id is None
        assert len(c.fx_chain) == 1 and c.fx_chain[0].plugin_id == plug_meta["plugin_id"] and c.fx_chain[0].instance_id != orig_inst_id

        mgr = SceneEventsManagerDialog(parent=frame, controller=ctrl, scene=sc0, initial_event_id=c.id)
        try:
            _mgr_key(mgr, ord("C"), ctrl=True)
            before_cnt = len(sc0.scene_events)
            _mgr_key(mgr, ord("V"), ctrl=True)
            assert len(sc0.scene_events) == before_cnt + 1
        finally:
            mgr.Destroy()
    finally:
        set_clipboard_fallback_for_test(None)
        bm.state.open_project("demo")


def test_spec0008_scenario3_copy_no_sfx_hint_and_ctrl_shift_c_text(studio_env, monkeypatch: pytest.MonkeyPatch) -> None:
    """Cenário 3: Ctrl+C sem efeito orienta Ctrl+Shift+C (e gera ANOMALY); Ctrl+Shift+C copia texto; Ctrl+V texto abre InsertLines."""
    frame, ctrl = studio_env
    bm.state.open_project("demo")
    bm.state.current_project_path = None
    sp = frame.script_panel
    sp.sync_from_project()
    set_clipboard_fallback_for_test("")
    insert_calls: List[tuple[str, str | None]] = []
    monkeypatch.setattr(sp, "open_insert_lines_dialog", lambda pos="after", initial_text=None: insert_calls.append((pos, initial_text)))
    try:
        sc0 = ctrl.get_all_scenes()[0]
        sc0.scene_events.clear()
        sp.sync_from_project()
        ctrl.speaker.last_announcement = ""
        assert _key(sp, ord("C"), ctrl=True) is True
        assert "ctrl+shift+c" in ctrl.speaker.last_announcement.lower() and "ANOMALY" in _recent_telemetry_categories()

        assert _key(sp, ord("C"), ctrl=True, shift=True) is True
        assert "copiado" in ctrl.speaker.last_announcement.lower() and "SCRIPT_TEXT_COPIED" in _recent_telemetry_categories()

        set_clipboard_fallback_for_test("ELENA: O vento uiva lá fora.")
        assert _key(sp, ord("V"), ctrl=True) is True
        assert insert_calls == [("after", "ELENA: O vento uiva lá fora.")]

        set_clipboard_fallback_for_test("")
        assert _key(sp, ord("V"), ctrl=True) is True
        assert "ANOMALY" in _recent_telemetry_categories(limit=5)
    finally:
        set_clipboard_fallback_for_test(None)
        bm.state.open_project("demo")


def test_spec0008_scenario4_v_exclusive_voice_catalog_and_ctrl_shift_v_prefilled(studio_env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Cenário 4: V abre Catálogo de Vozes; Ctrl+V nunca abre Catálogo; Ctrl+Shift+V abre AddSfxFileDialog com foco de retorno no Roteiro."""
    frame, _ = studio_env
    before = _snap_imported()
    bm.state.open_project("demo")
    bm.state.current_project_path = None
    sp = frame.script_panel
    sp.sync_from_project()
    set_clipboard_fallback_for_test("")
    voice_calls, add_inits = [], []
    monkeypatch.setattr(sp, "open_voice_catalog_dialog", lambda initial_tab="MY_VOICES": voice_calls.append(initial_tab))
    orig_init = AddSfxFileDialog.__init__
    monkeypatch.setattr(AddSfxFileDialog, "__init__", lambda s, *a, **kw: (add_inits.append((kw.get("initial_file_path"), kw.get("origin_element_id"))), orig_init(s, *a, **kw))[1])
    monkeypatch.setattr(AddSfxFileDialog, "ShowModal", lambda s: (s._close_with(wx.ID_CANCEL), wx.ID_CANCEL)[1])
    try:
        assert _key(sp, ord("V")) is True and voice_calls == ["MY_VOICES"]
        wav_ext = _write_test_wav(tmp_path / "dialogo_sfx.wav", freq_hz=440.0, dur_s=0.35)
        set_clipboard_fallback_for_test(str(wav_ext))
        assert _key(sp, ord("V"), ctrl=True) is True and len(voice_calls) == 1

        set_clipboard_fallback_for_test(str(wav_ext))
        assert _key(sp, ord("V"), ctrl=True, shift=True) is True
        assert add_inits == [(str(wav_ext), "script-timeline-focus-zone"), (str(wav_ext), "script-timeline-focus-zone")]
        assert _recent_focus_targets(limit=3)[0] == "script-timeline-focus-zone"
    finally:
        set_clipboard_fallback_for_test(None)
        bm.state.open_project("demo")
        _clean_new_imported(before)


def test_spec0008_scenario5_same_layer_ambience_auto_crossfade(tmp_path: Path) -> None:
    """Cenário 5: Ambiências/músicas consecutivas na mesma camada fazem auto-crossfade; OVERLAP ou camada diferente não."""
    orig = copy.deepcopy(bm.state.project.model_dump())
    bm.state.open_project("demo")
    bm.state.current_project_path = None
    try:
        sc0 = bm.state.project.acts[0].scenes[0]
        sc0.scene_events.clear()
        sc0.crossfade_ms = 1200
        w0, w_later = sc0.lines[0].words[0], sc0.lines[-1].words[0]
        w0.start_ms, w0.end_ms, sc0.lines[0].start_ms, sc0.lines[0].end_ms = 0, 500, 0, 500
        w_later.start_ms, w_later.end_ms, sc0.lines[-1].start_ms, sc0.lines[-1].end_ms = 5000, 5600, 5000, 5600
        wav1, wav2, wav_m = _write_test_wav(tmp_path / "amb1.wav", 150.0, 0.4), _write_test_wav(tmp_path / "amb2.wav", 210.0, 0.4), _write_test_wav(tmp_path / "mus1.wav", 330.0, 0.4)

        ev1 = bm.anchor_sfx(bm.AnchorSfxRequest(file_path=str(wav1), word_id=w0.id, layer=StemLayer.AMBIENCE))["event"]
        ev2 = bm.anchor_sfx(bm.AnchorSfxRequest(file_path=str(wav2), word_id=w_later.id, layer=StemLayer.AMBIENCE, entry_mode="RIPPLE"))["event"]
        bm.anchor_sfx(bm.AnchorSfxRequest(file_path=str(wav_m), word_id=w_later.id, layer=StemLayer.MUSIC, entry_mode="RIPPLE"))

        o1, o2 = next(e for e in sc0.scene_events if e.id == ev1["id"]), next(e for e in sc0.scene_events if e.id == ev2["id"])
        s1, e1 = bm.state.audio_engine.resolve_event_timeline_window(bm.state.project, o1)
        s2, _ = bm.state.audio_engine.resolve_event_timeline_window(bm.state.project, o2)
        assert s2 > s1 and e1 == s2 + min(sc0.crossfade_ms, 2500)
        o2.entry_mode = "OVERLAP"
        assert bm.state.audio_engine.resolve_event_timeline_window(bm.state.project, o1)[1] > e1
    finally:
        bm.state.project = ProjectModel.model_validate(orig)


def test_spec0008_scenario6_alt_e_selector_for_multiple_backgrounds(studio_env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Cenário 6: Alt+E abre CycleDropdownDialog com origin script-timeline-focus-zone quando há 2+ fundos; gera ANOMALY sem fundos."""
    frame, ctrl = studio_env
    bm.state.open_project("demo")
    bm.state.current_project_path = None
    sp = frame.script_panel
    sp.sync_from_project()
    try:
        sc0 = ctrl.get_all_scenes()[0]
        sc0.scene_events.clear()
        assert _key(sp, ord("E"), alt=True) is True
        assert "ANOMALY" in _recent_telemetry_categories(limit=5)

        w_start, w_exit = sc0.lines[0].words[0], sc0.lines[-1].words[0]
        ev_amb_id = bm.anchor_sfx(bm.AnchorSfxRequest(file_path=str(_write_test_wav(tmp_path / "amb_f.wav", 140.0, 0.4)), custom_name="Chuva Forte", word_id=w_start.id, layer=StemLayer.AMBIENCE))["event"]["id"]
        ev_mus_id = bm.anchor_sfx(bm.AnchorSfxRequest(file_path=str(_write_test_wav(tmp_path / "mus_f.wav", 280.0, 0.4)), custom_name="Piano Sombrio", word_id=w_start.id, layer=StemLayer.MUSIC))["event"]["id"]

        seen_origins, items_lbls = [], []
        orig_cd_init = CycleDropdownDialog.__init__
        monkeypatch.setattr(CycleDropdownDialog, "__init__", lambda s, *a, **kw: (seen_origins.append(kw.get("origin_element_id")), items_lbls.extend([it.label for it in kw.get("items", [])]), orig_cd_init(s, *a, **kw))[2])
        monkeypatch.setattr(CycleDropdownDialog, "ShowModal", lambda s: (setattr(s, "selected_item", s.all_items[1]), wx.ID_OK)[1])

        sp.sync_from_project()
        sp.move_to_global(len(sc0.lines) - 1)
        sp.move_to_word(0)
        assert _key(sp, ord("E"), alt=True) is True
        wx.YieldIfNeeded()
        assert len(items_lbls) == 2 and seen_origins == ["script-timeline-focus-zone"]
        assert next(e for e in sc0.scene_events if e.id == ev_amb_id).end_anchor_word_id is None
        assert next(e for e in sc0.scene_events if e.id == ev_mus_id).end_anchor_word_id == w_exit.id

        sp.move_to_global(len(sc0.lines) - 1)
        sp.move_to_word(0)
        assert _key(sp, ord("E"), alt=True) is True
        wx.YieldIfNeeded()
        assert next(e for e in sc0.scene_events if e.id == ev_mus_id).end_anchor_word_id is None
    finally:
        bm.state.open_project("demo")


def test_spec0008_scenario7_seamless_equal_power_loop_and_r_toggle(studio_env, tmp_path: Path) -> None:
    """Cenário 7: Loop equal-power (incluindo audition com offset_ms>=0 e loop_scene=True) + NaN/Inf e tecla R no Gerenciador."""
    frame, ctrl = studio_env
    bm.state.open_project("demo")
    bm.state.current_project_path = None
    try:
        sr = 44100
        dirty = np.stack([np.linspace(0.2, 0.8, sr, dtype=np.float32)] * 2, axis=1)
        dirty[500, 0], dirty[501, 1], dirty[502, 0] = np.nan, np.inf, -np.inf
        out = render_seamless_loop(dirty, int(sr * 2.4), sample_rate=sr, crossfade_ms=200)
        assert out.shape == (int(sr * 2.4), 2) and out.dtype == np.float32 and np.all(np.isfinite(out))

        const_loop = render_seamless_loop(np.ones((sr, 2), dtype=np.float32) * 0.5, int(sr * 2.2), sample_rate=sr, crossfade_ms=200)
        assert float(np.max(np.abs(np.diff(const_loop[:, 0])))) < 1e-4

        sc0 = ctrl.get_all_scenes()[0]
        wav_sfx = _write_test_wav(tmp_path / "fogueira_sfx.wav", 180.0, 0.3)
        res_aud = bm.state.audio_engine.render_audition_in_place(bm.state.project, {"name": "Fogueira", "file_path": str(wav_sfx), "sync_point_ms": 0, "duration_ms": 300}, word_id=sc0.lines[0].words[0].id, offset_ms=0, layer=StemLayer.SFX, loop_scene=True)
        assert res_aud["ok"] is True

        ev_id = bm.anchor_sfx(bm.AnchorSfxRequest(file_path=str(wav_sfx), custom_name="Fogueira SFX", word_id=sc0.lines[0].words[0].id, layer=StemLayer.SFX))["event"]["id"]
        ev_obj = next(e for e in sc0.scene_events if e.id == ev_id)
        mgr = SceneEventsManagerDialog(parent=frame, controller=ctrl, scene=sc0, initial_event_id=ev_id)
        try:
            _mgr_key(mgr, ord("R"))
            assert ev_obj.loop_scene is True and "ativada" in ctrl.speaker.last_announcement.lower()
            _mgr_key(mgr, ord("R"))
            assert ev_obj.loop_scene is False and "desativada" in ctrl.speaker.last_announcement.lower()
        finally:
            mgr.Destroy()
    finally:
        bm.state.open_project("demo")


def test_sfx_workflow_bugfixes_regression(studio_env, tmp_path: Path) -> None:
    """Regressão dos bugs de SFX, Ambiência e Música antes do sound design do roteiro."""
    from backend.models.project import AutomationKeyframe, VoiceTrack
    from ui_wx.dialogs.generate_sfx_dialog import GenerateSfxDialog

    frame, ctrl = studio_env
    bm.state.open_project("demo")
    bm.state.current_project_path = None
    try:
        sc0 = bm.state.project.acts[0].scenes[0]
        assert len(sc0.lines) >= 2 and sc0.lines[1].words
        ln0, ln1 = sc0.lines[0], sc0.lines[1]
        w_line1_first = ln1.words[0]

        # 1. Pre-composicao multi-faixa e fidelidade de audition (pan_end + keyframe + FX)
        sr_t = 44100
        lead_s, body_s = int(sr_t * 0.30), int(sr_t * 0.50)
        t_imp = np.linspace(0.0, 0.50, body_s, endpoint=False, dtype=np.float32)
        sfx_wave = np.concatenate([
            np.zeros(lead_s, dtype=np.float32),
            (0.80 * np.sin(2.0 * np.pi * 240.0 * t_imp)).astype(np.float32),
        ])
        wav_sfx = tmp_path / "impacto_porta.wav"
        sf.write(str(wav_sfx), sfx_wave, sr_t)
        wav_v1 = _write_test_wav(tmp_path / "coro_v1.wav", 440.0, 0.6)
        wav_v2 = _write_test_wav(tmp_path / "coro_v2.wav", 660.0, 0.6)
        ln1.audio_path = str(wav_v1)
        ln1.voice_tracks = [
            VoiceTrack(id="trk-c1", speaker=ln1.speaker, audio_path=str(wav_v1), audio_file_path=str(wav_v1), enabled=True, gain_db=0.0, duration_ms=600),
            VoiceTrack(id="trk-c2", speaker="CORO_2", audio_path=str(wav_v2), audio_file_path=str(wav_v2), enabled=True, gain_db=-3.0, duration_ms=600),
        ]
        ev_res = bm.anchor_sfx(
            bm.AnchorSfxRequest(
                file_path=str(wav_sfx),
                custom_name="Impacto Porta",
                word_id=w_line1_first.id,
                layer=StemLayer.SFX,
                offset_ms=0,
            )
        )
        assert ev_res["ok"] is True
        ev_id = ev_res["event"]["id"]
        ev_obj = next(e for e in sc0.scene_events if e.id == ev_id)
        assert ev_obj.sync_point_ms >= 200
        ev_obj.automation_keyframes = [
            AutomationKeyframe(id="kf-pan-1", anchor_word_id=w_line1_first.id, offset_ms=0, gain_db=-12.0, pan=0.8)
        ]

        upd_res = bm.state.audio_engine.update_anchored_event(
            bm.state.project,
            ev_id,
            pan=-0.7,
            pan_end=0.7,
            loop_scene=True,
            auto_preview=True,
        )
        assert upd_res["ok"] is True
        assert upd_res["event"]["pan_end"] == pytest.approx(0.7)

        # 2. LINE_ONLY preserva pre-impacto (sync_point_ms > 0) em SFX na 1a palavra sem mover cursor_ms
        bm.state.project.selected_line_id = ln1.id
        bm.state.project.selected_word_id = ln1.words[0].id
        play_res = bm.state.audio_engine.play_story_from_cursor(
            bm.state.project,
            mode="LINE_ONLY",
            line_id=ln1.id,
            word_id=ln1.words[0].id,
        )
        assert play_res["ok"] is True
        assert play_res["played_duration_ms"] >= 600 + min(1500, ev_obj.sync_point_ms) - 10
        assert bm.state.project.cursor_ms == ln1.words[0].start_ms

        # 3. /ambiente e /musica sem offset vinculam anchor_word_id ao cursor
        bm.state.project.selected_line_id = ln1.id
        bm.state.project.selected_word_id = ln1.words[-1].id
        res_amb = bm.state.cmd_parser.execute("/ambiente chuva", bm.state.project)
        assert res_amb["ok"] is True
        assert res_amb["event"]["anchor_word_id"] == ln1.words[-1].id

        res_mus = bm.state.cmd_parser.execute("/musica suspense", bm.state.project)
        assert res_mus["ok"] is True
        assert res_mus["event"] is not None
        assert res_mus["event"]["anchor_word_id"] == ln1.words[-1].id

        # 4. Ganhos padrao por camada em AddSfxFileDialog e campos de retorno em GenerateSfxDialog
        assert AddSfxFileDialog.DEFAULT_LAYER_GAIN == {
            StemLayer.SFX: -2.0,
            StemLayer.AMBIENCE: -14.0,
            StemLayer.MUSIC: -8.0,
        }
        gen_dlg = GenerateSfxDialog(
            parent=frame,
            controller=ctrl,
            anchor_at_cursor=True,
        )
        try:
            assert gen_dlg.anchored_event is None and gen_dlg.generated_event is None
        finally:
            gen_dlg.Destroy()

        # 5. Preservacao/realocacao de end_anchor_word_id e automation_keyframes
        if len(ln1.words) >= 2:
            ev_obj.end_anchor_word_id = ln1.words[-1].id
            ev_obj.end_line_id = ln1.id
            ev_obj.automation_keyframes = [
                AutomationKeyframe(id="kf-end", anchor_word_id=ln1.words[-1].id, offset_ms=0, gain_db=-4.0, pan=0.0)
            ]
            bm.state.elevenlabs.update_line_text(
                bm.state.project,
                ln1.id,
                f"{ln1.words[0].text} mudanca",
            )
            valid_line1_ids = {w.id for w in ln1.words}
            assert ev_obj.end_anchor_word_id in valid_line1_ids
            assert all(kf.anchor_word_id in valid_line1_ids for kf in ev_obj.automation_keyframes)

            # Exclusao de fala realoca end_anchor_word_id para palavra vizinha e remove keyframes orfaos
            if ln0.words and ln1.words:
                ev_obj.anchor_word_id = ln0.words[0].id
                ev_obj.end_anchor_word_id = ln1.words[0].id
                ev_obj.end_line_id = ln1.id
                ev_obj.automation_keyframes = [
                    AutomationKeyframe(id="kf-del-stay", anchor_word_id=ln0.words[0].id, offset_ms=0, gain_db=-2.0, pan=0.0),
                    AutomationKeyframe(id="kf-del-orphan", anchor_word_id=ln1.words[0].id, offset_ms=0, gain_db=-5.0, pan=0.0),
                ]
                del_res = bm.delete_lines_from_project(bm.state.project, [ln1.id], audio_engine=bm.state.audio_engine)
                assert del_res["ok"] is True
                remaining_ids = {w.id for ln in sc0.lines for w in ln.words}
                assert ev_obj.end_anchor_word_id in remaining_ids or ev_obj.end_anchor_word_id is None
                assert all(kf.anchor_word_id in remaining_ids for kf in ev_obj.automation_keyframes)

            # Divisao de cena limpa/preserva referencias quando o alvo muda de cena
            if len(sc0.lines) >= 2 and sc0.lines[0].words and sc0.lines[1].words:
                split_ln0, split_ln1 = sc0.lines[0], sc0.lines[1]
                ev_obj.anchor_word_id = split_ln0.words[0].id
                ev_obj.end_anchor_word_id = split_ln1.words[0].id
                ev_obj.end_line_id = split_ln1.id
                ev_obj.automation_keyframes = [
                    AutomationKeyframe(id="kf-stay", anchor_word_id=split_ln0.words[0].id, offset_ms=0, gain_db=-2.0, pan=0.0),
                    AutomationKeyframe(id="kf-moved", anchor_word_id=split_ln1.words[0].id, offset_ms=0, gain_db=-6.0, pan=0.2),
                ]
                split_res = bm.api_split_scene(bm.SceneSplitRequest(line_id=split_ln1.id, active_panel="SCRIPT"))
                assert split_res["ok"] is True
                sc_stay = bm.state.project.acts[0].scenes[0]
                ev_after_split = next(e for e in sc_stay.scene_events if e.id == ev_id)
                stay_word_ids = {w.id for ln in sc_stay.lines for w in ln.words}
                assert ev_after_split.end_anchor_word_id is None
                assert all(kf.anchor_word_id in stay_word_ids for kf in ev_after_split.automation_keyframes)
    finally:
        bm.state.open_project("demo")
