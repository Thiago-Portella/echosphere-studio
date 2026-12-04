from __future__ import annotations

import copy
import ctypes
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
import numpy as np
import pytest
import wx

import backend.main as bm
from backend.engine.spatial_painter import SpatialPainter
from backend.engine.vst2_native_bridge import Vst2NativeBridge, _AEffect, _DispatcherProc, _EFF_CLOSE, _VST_MAGIC, _VstEntryProc
from backend.models.project import DuckingProfile, SpatialPreset, StemLayer
from backend.services.voice_favorites_service import delete_voice_from_account
from ui_wx.dialogs.scene_events.event_inplace_actions import schedule_debounced_preview
from ui_wx.dialogs.voice_catalog.community_search_mixin import CommunitySearchMixin
from ui_wx.dialogs.voice_catalog.design_tab_mixin import DesignTabMixin
from ui_wx.dialogs.voice_catalog.my_voices_mixin import MyVoicesMixin
from ui_wx.main_frame_parts.key_hook_router import handle_main_frame_char_hook


def _make_fake_key_event(
    code: int,
    *,
    ctrl: bool = False,
    shift: bool = False,
    alt: bool = False,
    unicode_key: int = 0,
    is_repeat: bool = False,
) -> MagicMock:
    ev = MagicMock()
    ev.GetKeyCode.return_value = code
    ev.ControlDown.return_value = ctrl
    ev.ShiftDown.return_value = shift
    ev.AltDown.return_value = alt
    ev.GetUnicodeKey.return_value = unicode_key
    ev.GetEventObject.return_value = None
    ev.IsAutoRepeat.return_value = is_repeat
    return ev


def test_bug_022_spatial_painter_clamps_nyquist_low_sample_rates() -> None:
    audio = np.sin(np.linspace(0.0, 20.0 * np.pi, 1024, dtype=np.float32))
    voice = np.ones((1024, 2), dtype=np.float32) * 0.5
    profile = DuckingProfile(enabled=True, spectral_voice_priority=True, reduction_db=-12.0, threshold_db=-30.0)

    for sr in (6000, 8000):
        painter = SpatialPainter(sample_rate=sr)
        for preset in (SpatialPreset.PHONE_RADIO, SpatialPreset.LEFT_FAR, SpatialPreset.OUTSIDE_ROOM):
            out = painter.apply_spatial_preset(audio, preset)
            assert out.shape == (1024, 2)
            assert np.all(np.isfinite(out))
        ducked = painter.apply_spectral_auto_ducking(audio, voice, profile)
        assert ducked.shape == (1024, 2)
        assert np.all(np.isfinite(ducked))


def test_bug_023_global_shortcuts_ignore_auto_repeat() -> None:
    frame = MagicMock()
    frame._is_focus_in_modal_dialog.return_value = False
    frame._is_focus_in_text_input.return_value = False
    frame.controller.active_panel = "MIXER"

    cases = [
        _make_fake_key_event(wx.WXK_F1, is_repeat=True),
        _make_fake_key_event(wx.WXK_F1, shift=True, is_repeat=True),
        _make_fake_key_event(ord("1"), alt=True, is_repeat=True),
        _make_fake_key_event(ord("2"), alt=True, is_repeat=True),
        _make_fake_key_event(ord("3"), alt=True, is_repeat=True),
        _make_fake_key_event(wx.WXK_F6, is_repeat=True),
        _make_fake_key_event(wx.WXK_F6, shift=True, is_repeat=True),
        _make_fake_key_event(wx.WXK_F6, ctrl=True, is_repeat=True),
        _make_fake_key_event(ord("Z"), ctrl=True, is_repeat=True),
        _make_fake_key_event(ord("Y"), ctrl=True, is_repeat=True),
        _make_fake_key_event(ord("S"), ctrl=True, is_repeat=True),
        _make_fake_key_event(ord("N"), ctrl=True, is_repeat=True),
        _make_fake_key_event(ord("O"), ctrl=True, is_repeat=True),
        _make_fake_key_event(ord("E"), ctrl=True, is_repeat=True),
        _make_fake_key_event(ord("P"), ctrl=True, is_repeat=True),
        _make_fake_key_event(ord("/"), unicode_key=ord("/"), is_repeat=True),
        _make_fake_key_event(wx.WXK_SPACE, is_repeat=True),
    ]

    with patch("ui_wx.main_frame_parts.key_hook_router.wx.Window.FindFocus", return_value=None):
        for ev in cases:
            handle_main_frame_char_hook(frame, ev)

    frame.open_user_manual_dialog.assert_not_called()
    frame.announce_context_help.assert_not_called()
    frame._open_unified_sfx_manager.assert_not_called()
    frame.switch_to_panel.assert_not_called()
    frame.open_panel_dropdown.assert_not_called()
    frame.cycle_panel.assert_not_called()
    frame.controller.undo.assert_not_called()
    frame.controller.redo.assert_not_called()
    frame.controller.save_project.assert_not_called()
    frame.open_new_project_dialog.assert_not_called()
    frame.open_project_dialog.assert_not_called()
    frame.open_export_dialog.assert_not_called()
    frame.open_voice_profile_builder.assert_not_called()
    frame.open_command_palette.assert_not_called()
    frame.script_panel.trigger_contextual_space_playback.assert_not_called()


def test_bug_028_community_search_out_of_order_and_dead_window() -> None:
    class _DummyCommDialog(CommunitySearchMixin):
        def __init__(self) -> None:
            self.comm_search_input = MagicMock()
            self.comm_gender_idx = 0
            self.comm_age_idx = 0
            self.comm_lang_idx = 0
            self.comm_cat_idx = 0
            self.comm_sort_idx = 0
            self.comm_page_size = 10
            self.applied: list[tuple[str, list]] = []

        def _apply_comm_results(self, q, items, **_kw) -> None:
            self.applied.append((q, list(items)))

    dlg = _DummyCommDialog()
    scheduled_callbacks: list = []
    threads_targets: list = []

    class _SyncThread:
        def __init__(self, target, daemon=True) -> None:
            threads_targets.append(target)

        def start(self) -> None:
            return None

    def _fake_community_search(search="", **_kw):
        vid = "v_new" if search == "segunda" else "v_old"
        return {"items": [{"voice_id": vid}], "has_more": False, "page": 0, "total_count": 1}

    with (
        patch("ui_wx.dialogs.voice_catalog.community_search_mixin.threading.Thread", _SyncThread),
        patch("ui_wx.dialogs.voice_catalog.community_search_mixin.wx.CallAfter", side_effect=scheduled_callbacks.append),
        patch("ui_wx.dialogs.voice_catalog.community_search_mixin.bm.get_community_voices", side_effect=_fake_community_search),
        patch("ui_wx.dialogs.voice_catalog.community_search_mixin.is_window_alive", return_value=True),
    ):
        dlg.comm_search_input.GetValue.return_value = "primeira"
        dlg._trigger_comm_search_async(announce_res=False)
        dlg.comm_search_input.GetValue.return_value = "segunda"
        dlg._trigger_comm_search_async(announce_res=False)

        threads_targets[1]()
        threads_targets[0]()
        for cb in scheduled_callbacks:
            cb()

    assert len(dlg.applied) == 1
    assert dlg.applied[0][0] == "segunda"
    assert dlg.applied[0][1][0]["voice_id"] == "v_new"

    dlg.applied.clear()
    scheduled_callbacks.clear()
    threads_targets.clear()
    with (
        patch("ui_wx.dialogs.voice_catalog.community_search_mixin.threading.Thread", _SyncThread),
        patch("ui_wx.dialogs.voice_catalog.community_search_mixin.wx.CallAfter", side_effect=scheduled_callbacks.append),
        patch("ui_wx.dialogs.voice_catalog.community_search_mixin.bm.get_community_voices", return_value={"items": [{"voice_id": "v_dead"}]}),
        patch("ui_wx.dialogs.voice_catalog.community_search_mixin.is_window_alive", return_value=False),
    ):
        dlg.comm_search_input.GetValue.return_value = "morta"
        dlg._trigger_comm_search_async(announce_res=False)
        threads_targets[0]()
        for cb in scheduled_callbacks:
            cb()

    assert dlg.applied == []


def test_bug_029_vst2_native_bridge_closes_and_blacklists_zero_io_plugin(tmp_path: Path) -> None:
    fake_dll = tmp_path / "zero_io.dll"
    fake_dll.write_bytes(b"MZ")

    opcodes: list[int] = []

    @_DispatcherProc
    def _fake_dispatcher(_ae, opcode, _idx, _val, _ptr, _opt) -> int:
        opcodes.append(int(opcode))
        return 0

    ae = _AEffect()
    ae.magic = _VST_MAGIC
    ae.dispatcher = ctypes.cast(_fake_dispatcher, ctypes.c_void_p).value
    ae.processReplacing = 0x1234
    ae.numInputs = 0
    ae.numOutputs = 2
    ae_ptr = ctypes.pointer(ae)

    bridge = Vst2NativeBridge(sample_rate=44100)
    fake_cdll = SimpleNamespace(VSTPluginMain=ctypes.c_void_p(0x5678))
    audio = np.zeros((256, 2), dtype=np.float32)

    with (
        patch.object(bridge, "_get_dll", return_value=fake_cdll),
        patch("backend.engine.vst2_native_bridge._VstEntryProc", return_value=lambda _cb: ae_ptr),
    ):
        result = bridge.process_dll(fake_dll, audio)

    assert result is None
    assert opcodes == [_EFF_CLOSE]
    assert bridge.is_blacklisted(fake_dll)


def test_bug_030_design_and_my_voices_keep_dialog_open_on_error() -> None:
    class _DummyDesign(DesignTabMixin):
        def __init__(self) -> None:
            self.design_takes = [{"generated_voice_id": "gen_1"}]
            self.design_selected_take_idx = 0
            self.design_name_input = MagicMock()
            self.design_name_input.GetValue.return_value = "Voz Falha"
            self.design_prompt_input = MagicMock()
            self.design_prompt_input.GetValue.return_value = "Deep narrator voice"
            self.target_speaker = "NARRADOR"
            self.controller = MagicMock()
            self._maybe_prompt_post_voice_change = MagicMock()
            self._close_dialog = MagicMock()

    d_dlg = _DummyDesign()
    with patch("ui_wx.dialogs.voice_catalog.design_tab_mixin.bm.save_voice_design", return_value={"ok": False, "spoken": "Erro ao salvar"}):
        d_dlg._save_design_take()

    d_dlg.controller.announce.assert_called_once_with("Erro ao salvar")
    d_dlg._maybe_prompt_post_voice_change.assert_not_called()
    d_dlg._close_dialog.assert_not_called()

    class _DummyMyVoices(MyVoicesMixin):
        def __init__(self) -> None:
            self.my_voices = [{"voice_id": "v_err", "voice_name": "Voz Erro"}]
            self.my_selected_idx = 0
            self.target_speaker = "NARRADOR"
            self.controller = MagicMock()
            self._maybe_prompt_post_voice_change = MagicMock()
            self._close_dialog = MagicMock()

    m_dlg = _DummyMyVoices()
    with patch("ui_wx.dialogs.voice_catalog.my_voices_mixin.bm.update_elevenlabs_cast", return_value={"ok": False, "spoken": "Erro no elenco"}):
        m_dlg._assign_my_voice(synthesize_now=True)

    m_dlg.controller.announce.assert_called_once_with("Erro no elenco")
    m_dlg._maybe_prompt_post_voice_change.assert_not_called()
    m_dlg._close_dialog.assert_not_called()


def test_bug_032_split_monitoring_resamples_to_monitor_stream_sr() -> None:
    eng = bm.state.audio_engine
    prev_sr = eng.sr
    prev_stream_sr = getattr(eng, "_stream_sr", eng.sr)
    prev_mon_sr = getattr(eng, "_monitor_stream_sr", None)
    prev_split = eng.split_monitoring_enabled
    prev_stream = eng._stream
    try:
        eng.sr = 44100
        eng._stream_sr = 44100
        eng._monitor_stream_sr = 48000
        eng.split_monitoring_enabled = True
        eng._stream = SimpleNamespace(active=True)

        stereo = np.zeros((4410, 2), dtype=np.float32)
        monitor = np.ones((4410, 2), dtype=np.float32) * 0.25
        eng._play_buffer_nonblocking(stereo, monitor_buf=monitor)

        assert eng._pb_buffer is not None
        assert eng._monitor_buffer is not None
        assert eng._pb_buffer.shape[0] == 4410
        assert eng._monitor_buffer.shape[0] == 4800
    finally:
        eng.stop_playback()
        eng.sr = prev_sr
        eng._stream_sr = prev_stream_sr
        if prev_mon_sr is None:
            if hasattr(eng, "_monitor_stream_sr"):
                delattr(eng, "_monitor_stream_sr")
        else:
            eng._monitor_stream_sr = prev_mon_sr
        eng.split_monitoring_enabled = prev_split
        eng._stream = prev_stream


def test_bug_033_debounced_preview_skips_when_dialog_destroyed() -> None:
    dlg = SimpleNamespace(_preview_timer=None)
    captured_cb: list = []
    upd_mock = MagicMock()

    def _fake_call_later(_ms, fn):
        captured_cb.append(fn)
        return MagicMock()

    fake_app = MagicMock()
    fake_app.IsMainLoopRunning.return_value = True

    with (
        patch("ui_wx.dialogs.scene_events.event_inplace_actions.wx.GetApp", return_value=fake_app),
        patch("ui_wx.dialogs.scene_events.event_inplace_actions.wx.CallLater", side_effect=_fake_call_later),
        patch("ui_wx.dialogs.scene_events.event_inplace_actions.update_anchored_sfx_event", upd_mock),
        patch("ui_wx.dialogs.scene_events.event_inplace_actions.is_window_alive", return_value=False),
    ):
        schedule_debounced_preview(dlg, "ev-dead")
        assert len(captured_cb) == 1
        captured_cb[0]()

    upd_mock.assert_not_called()
