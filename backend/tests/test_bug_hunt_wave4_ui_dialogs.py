"""Testes TDD da Onda 4 (subtask_05): Diálogos UI & Rack VST (NVDA, not alt, Pan, EQ Solo, CallAfter atômico)."""

from __future__ import annotations

import gc
import threading
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional, Tuple
from unittest.mock import MagicMock

import pytest
import wx

import backend.main as bm
from backend.models.project import StemLayer
from ui_wx.controller import StudioController
import ui_wx.dialogs.generate_sfx_dialog as gen_mod
from ui_wx import studio_pro_actions
from ui_wx.dialogs import scene_manager_actions
from ui_wx.dialogs.scene_events import event_inplace_actions, event_list_navigation
from ui_wx.dialogs.voice_tracks_dialog import VoiceTracksDialog
from ui_wx.panels import mixer_actions
from ui_wx.panels.vst_rack import vst_param_actions


@pytest.fixture(scope="module")
def wx_app() -> wx.App:
    return wx.App.Get() or wx.App(False)


@pytest.fixture()
def host_frame(wx_app: wx.App):
    _ = wx_app
    frame = wx.Frame(None, title="Wave4DialogTestHost")
    try:
        yield frame
    finally:
        if frame:
            frame.Destroy()
        wx.YieldIfNeeded()


class _KeyEv:
    def __init__(
        self,
        code: int,
        *,
        ctrl: bool = False,
        shift: bool = False,
        alt: bool = False,
        repeat: bool = False,
    ) -> None:
        self._code = code
        self._ctrl = ctrl
        self._shift = shift
        self._alt = alt
        self._repeat = repeat
        self.skipped = False

    def GetKeyCode(self) -> int:
        return self._code

    def GetUnicodeKey(self) -> int:
        return self._code if 32 <= self._code <= 126 else wx.WXK_NONE

    def ControlDown(self) -> bool:
        return self._ctrl

    def ShiftDown(self) -> bool:
        return self._shift

    def AltDown(self) -> bool:
        return self._alt

    def IsAutoRepeat(self) -> bool:
        return self._repeat

    def Skip(self, skip: bool = True) -> None:
        self.skipped = bool(skip)


# ---------------------------------------------------------------------------
# 1. scene_manager_actions: sem fala duplicada em Undo/Redo e guarda not alt
# ---------------------------------------------------------------------------


def test_scene_manager_undo_redo_does_not_duplicate_announcement() -> None:
    announcements: List[Tuple[str, bool]] = []
    refreshed: List[bool] = []

    class _Ctrl:
        def announce(self, msg: str, assertive: bool = True) -> str:
            announcements.append((msg, assertive))
            return msg

        def undo(self) -> Dict[str, Any]:
            self.announce("Desfeito: cena renomeada.", assertive=True)
            return {"ok": True, "spoken": "Desfeito: cena renomeada."}

        def redo(self) -> Dict[str, Any]:
            self.announce("Refeito: cena renomeada.", assertive=True)
            return {"ok": True, "spoken": "Refeito: cena renomeada."}

    dlg = SimpleNamespace(
        ctrl=_Ctrl(),
        refresh_scenes=lambda: refreshed.append(True),
        _close_cancel=MagicMock(),
    )

    scene_manager_actions.handle_scene_char_hook(dlg, _KeyEv(ord("Z"), ctrl=True))
    assert announcements == [("Desfeito: cena renomeada.", True)]
    assert len(refreshed) == 1

    announcements.clear()
    scene_manager_actions.handle_scene_char_hook(dlg, _KeyEv(ord("Y"), ctrl=True))
    assert announcements == [("Refeito: cena renomeada.", True)]
    assert len(refreshed) == 2

    announcements.clear()
    scene_manager_actions.handle_scene_char_hook(dlg, _KeyEv(ord("Z"), ctrl=True, shift=True))
    assert announcements == [("Refeito: cena renomeada.", True)]
    assert len(refreshed) == 3

    # Fallback só deve anunciar quando ctrl.undo()/redo() não retornou "spoken"
    dlg_fallback = SimpleNamespace(
        ctrl=SimpleNamespace(
            announce=lambda msg, assertive=True: announcements.append((msg, assertive)),
            undo=lambda: {"ok": True, "spoken": ""},
            redo=lambda: {"ok": True},
        ),
        refresh_scenes=lambda: refreshed.append(True),
        _close_cancel=MagicMock(),
    )
    announcements.clear()
    scene_manager_actions.handle_scene_char_hook(dlg_fallback, _KeyEv(ord("Z"), ctrl=True))
    assert announcements == [("Desfeito.", True)]

    announcements.clear()
    scene_manager_actions.handle_scene_char_hook(dlg_fallback, _KeyEv(ord("Y"), ctrl=True))
    assert announcements == [("Refeito.", True)]


def test_scene_manager_list_key_down_ignores_alt_mnemonics() -> None:
    dlg = SimpleNamespace(
        _move_selection=MagicMock(),
        _reorder_selected_scene=MagicMock(),
        _jump_and_close=MagicMock(),
        _create_new_scene=MagicMock(),
        _split_at_current_line=MagicMock(),
        _merge_selected_scene=MagicMock(),
        _edit_selected_scene=MagicMock(),
        _delete_selected_scene=MagicMock(),
    )

    for code in (wx.WXK_INSERT, ord("D"), ord("M"), ord("E"), wx.WXK_F2, wx.WXK_DELETE):
        ev = _KeyEv(code, alt=True)
        scene_manager_actions.handle_scene_list_key_down(dlg, ev)
        assert ev.skipped is True, f"Tecla {code} com Alt deveria ter feito Skip()"

    dlg._create_new_scene.assert_not_called()
    dlg._split_at_current_line.assert_not_called()
    dlg._merge_selected_scene.assert_not_called()
    dlg._edit_selected_scene.assert_not_called()
    dlg._delete_selected_scene.assert_not_called()

    # Sem Alt, os mesmos atalhos continuam funcionando normalmente
    scene_manager_actions.handle_scene_list_key_down(dlg, _KeyEv(wx.WXK_INSERT))
    scene_manager_actions.handle_scene_list_key_down(dlg, _KeyEv(ord("D")))
    scene_manager_actions.handle_scene_list_key_down(dlg, _KeyEv(ord("M")))
    scene_manager_actions.handle_scene_list_key_down(dlg, _KeyEv(ord("E")))
    scene_manager_actions.handle_scene_list_key_down(dlg, _KeyEv(wx.WXK_DELETE))
    dlg._create_new_scene.assert_called_once_with(before=False)
    dlg._split_at_current_line.assert_called_once()
    dlg._merge_selected_scene.assert_called_once()
    dlg._edit_selected_scene.assert_called_once()
    dlg._delete_selected_scene.assert_called_once()


# ---------------------------------------------------------------------------
# 2. event_list_navigation: guarda not alt nos atalhos de tecla simples
# ---------------------------------------------------------------------------


def test_event_list_navigation_ignores_alt_mnemonics() -> None:
    dlg = SimpleNamespace(
        filtered_events=[],
        selected_index=0,
        ctrl=SimpleNamespace(announce=MagicMock()),
        txt_filter=MagicMock(),
        _move_selection=MagicMock(),
        _jump_to_selected_and_close=MagicMock(),
        _toggle_context_playback_selected=MagicMock(),
        _toggle_mute_selected=MagicMock(),
        _adjust_gain_selected=MagicMock(),
        _nudge_offset_ms_selected=MagicMock(),
        _open_surgical_editor_selected=MagicMock(),
        _adjust_pan_selected=MagicMock(),
        _open_offset_dropdown=MagicMock(),
        _cycle_offset_selected=MagicMock(),
        _open_entry_mode_dropdown=MagicMock(),
        _toggle_entry_mode_selected=MagicMock(),
        _open_layer_dropdown=MagicMock(),
        _cycle_layer_selected=MagicMock(),
        _open_fade_in_dropdown=MagicMock(),
        _cycle_fade_in_selected=MagicMock(),
        _open_fade_out_dropdown=MagicMock(),
        _cycle_fade_out_selected=MagicMock(),
        _toggle_loop_selected=MagicMock(),
        _open_exit_point_dropdown=MagicMock(),
        _open_add_file_dialog=MagicMock(),
        _open_generate_sfx_dialog=MagicMock(),
        _open_vst_for_selected=MagicMock(),
        _preview_selected=MagicMock(),
        _current_event=MagicMock(return_value=None),
        format_event_details_speech=MagicMock(return_value=""),
        _delete_selected=MagicMock(),
    )

    alt_blocked_codes = (
        ord(","),
        ord("<"),
        ord("."),
        ord(">"),
        ord("O"),
        ord("M"),
        ord("L"),
        ord("P"),
        wx.WXK_DELETE,
    )
    for code in alt_blocked_codes:
        ev = _KeyEv(code, alt=True)
        event_list_navigation.on_list_key_down(dlg, ev)
        assert ev.skipped is True, f"Tecla {code} com Alt não deveria ser interceptada"

    dlg._adjust_pan_selected.assert_not_called()
    dlg._cycle_offset_selected.assert_not_called()
    dlg._toggle_entry_mode_selected.assert_not_called()
    dlg._cycle_layer_selected.assert_not_called()
    dlg._preview_selected.assert_not_called()
    dlg._delete_selected.assert_not_called()

    # Sem Alt, todos os atalhos continuam ativos
    event_list_navigation.on_list_key_down(dlg, _KeyEv(ord(",")))
    event_list_navigation.on_list_key_down(dlg, _KeyEv(ord(".")))
    event_list_navigation.on_list_key_down(dlg, _KeyEv(ord("O")))
    event_list_navigation.on_list_key_down(dlg, _KeyEv(ord("M")))
    event_list_navigation.on_list_key_down(dlg, _KeyEv(ord("L")))
    event_list_navigation.on_list_key_down(dlg, _KeyEv(ord("P")))
    event_list_navigation.on_list_key_down(dlg, _KeyEv(wx.WXK_DELETE))
    assert dlg._adjust_pan_selected.call_count == 2
    dlg._cycle_offset_selected.assert_called_once_with(1)
    dlg._toggle_entry_mode_selected.assert_called_once()
    dlg._cycle_layer_selected.assert_called_once_with(1)
    dlg._preview_selected.assert_called_once()
    dlg._delete_selected.assert_called_once()


# ---------------------------------------------------------------------------
# 3. event_inplace_actions.adjust_pan_selected: anuncia limite, silêncio fora
# ---------------------------------------------------------------------------


def test_adjust_pan_selected_announces_on_limit_and_stays_silent_otherwise(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    announcements: List[Tuple[str, bool]] = []
    silenced: List[bool] = []
    refreshed: List[Optional[str]] = []
    debounced: List[str] = []

    ev_obj = SimpleNamespace(id="ev-pan-1", name="Trovão", pan=-1.0)
    ctrl = SimpleNamespace(
        silence_announcer=lambda: silenced.append(True),
        announce=lambda msg, assertive=True: announcements.append((msg, assertive)),
    )
    dlg = SimpleNamespace(
        ctrl=ctrl,
        _current_event=lambda: ev_obj,
        refresh_events=lambda preserve_event_id=None: refreshed.append(preserve_event_id),
        _schedule_debounced_preview=lambda eid: debounced.append(eid),
    )

    responses = [
        {"ok": True, "hit_limit": None, "limit_spoken": ""},
        {"ok": True, "hit_limit": "MIN", "limit_spoken": "Limite esquerdo atingido (-1.0)."},
        {"ok": True, "hit_limit": "MAX", "limit_spoken": ""},
        {"ok": True, "hit_limit": True, "limit_spoken": ""},
    ]
    idx = {"i": 0}

    def _fake_upd(req: Any) -> Dict[str, Any]:
        _ = req
        out = responses[idx["i"]]
        idx["i"] += 1
        return out

    monkeypatch.setattr(event_inplace_actions, "update_anchored_sfx_event", _fake_upd)
    monkeypatch.setattr(event_inplace_actions, "SfxEventUpdateRequest", lambda **kw: SimpleNamespace(**kw))
    import ui_wx.dialogs.scene_events_dialog as ev_facade

    monkeypatch.setattr(ev_facade, "update_anchored_sfx_event", _fake_upd)
    monkeypatch.setattr(ev_facade, "SfxEventUpdateRequest", lambda **kw: SimpleNamespace(**kw))

    # Caso 1: fora do limite -> silêncio cirúrgico absoluto
    event_inplace_actions.adjust_pan_selected(dlg, -0.1)
    assert len(silenced) == 1
    assert announcements == []
    assert refreshed[-1] == "ev-pan-1"

    # Caso 2: limite esquerdo com limit_spoken explícito -> anuncia ao NVDA
    event_inplace_actions.adjust_pan_selected(dlg, -0.1)
    assert announcements == [("Limite esquerdo atingido (-1.0).", True)]

    # Caso 3: limite direito (hit_limit="MAX") mesmo sem limit_spoken -> anuncia fallback de limite direito
    announcements.clear()
    event_inplace_actions.adjust_pan_selected(dlg, 0.1)
    assert len(announcements) == 1
    assert "direito" in announcements[0][0].lower() or "+1.0" in announcements[0][0]

    # Caso 4: hit_limit=True genérico com delta negativo -> anuncia limite esquerdo
    announcements.clear()
    event_inplace_actions.adjust_pan_selected(dlg, -0.1)
    assert len(announcements) == 1
    assert "esquerdo" in announcements[0][0].lower() or "-1.0" in announcements[0][0]


# ---------------------------------------------------------------------------
# 4. vst_param_actions.toggle_eq_band_solo: transport_stop antes do anúncio
# ---------------------------------------------------------------------------


def test_toggle_eq_band_solo_stops_transport_before_announcing_restore(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    call_order: List[str] = []
    plugin = SimpleNamespace(instance_id="inst-eq", name="GEQ", plugin_id="geq")
    param = SimpleNamespace(id="freq_mid", name="Frequência Média", value=1200.0, unit="Hz", category="Frequências")

    fake_bm = SimpleNamespace(
        VstProbeEqSoloRequest=lambda **kw: SimpleNamespace(**kw),
        probe_eq_solo=lambda req: (call_order.append("probe_eq_solo"), {"ok": True, "spoken": "Solo ativo."})[1],
        transport_stop=lambda: call_order.append("transport_stop") or {"ok": True},
    )
    monkeypatch.setattr(vst_param_actions, "_facade_bm", lambda: fake_bm)
    monkeypatch.setattr(vst_param_actions, "build_vst_solo_context", lambda _p, _pl: {"layer": "VOICES"})

    panel = SimpleNamespace(
        current_plugin=plugin,
        current_parameter=param,
        current_layer=StemLayer.VOICES,
        soloed_band_param_id=None,
        _soloed_band_context=None,
        sync_from_project=lambda: call_order.append("sync"),
        controller=SimpleNamespace(
            announce=lambda msg, **_kw: call_order.append(f"announce:{msg}"),
        ),
    )

    # 1ª chamada: ativa o solo
    vst_param_actions.toggle_eq_band_solo(panel)
    assert panel.soloed_band_param_id == "freq_mid"
    assert "probe_eq_solo" in call_order
    assert "transport_stop" not in call_order

    # 2ª chamada: desativa o solo -> deve interromper reprodução antes de anunciar restauração
    call_order.clear()
    vst_param_actions.toggle_eq_band_solo(panel)
    assert panel.soloed_band_param_id is None
    assert panel._soloed_band_context is None
    assert "transport_stop" in call_order
    stop_idx = call_order.index("transport_stop")
    ann_idx = next(i for i, item in enumerate(call_order) if item.startswith("announce:") and "Espectro completo restaurado" in item)
    assert stop_idx < ann_idx


# ---------------------------------------------------------------------------
# 5. GenerateSfxDialog: callback único e atômico via wx.CallAfter na UI thread
# ---------------------------------------------------------------------------


def test_generate_sfx_dialog_single_atomic_callafter_on_success_and_destroyed_guard(
    host_frame: wx.Frame, monkeypatch: pytest.MonkeyPatch
) -> None:
    prev_proj = bm.state.project
    prev_path = bm.state.current_project_path
    bm.state.open_project("demo")
    bm.state.current_project_path = None
    ctrl = StudioController(app_state=bm.state)
    ctrl.run_generation_sync = False

    scheduled: List[Callable[[], None]] = []
    monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: scheduled.append(lambda: fn(*a, **kw)))

    class _SyncWorkerThread:
        def __init__(self, target: Callable[[], None], daemon: bool = True) -> None:
            self._target = target
            self.daemon = daemon

        def start(self) -> None:
            self._target()

    monkeypatch.setattr(gen_mod.threading, "Thread", _SyncWorkerThread)

    real_ev = {"id": "ev-atomic-1", "name": "Chuva Atômica", "layer": "SFX"}
    monkeypatch.setattr(
        ctrl,
        "generate_sfx",
        lambda _p: {"ok": True, "anchored_event": real_ev, "spoken": "SFX atômico pronto."},
    )

    try:
        # A) Caminho feliz assíncrono: apenas 1 wx.CallAfter agendado, estado só muda dentro dele
        success_payloads: List[Dict[str, Any]] = []
        announced: List[str] = []
        orig_announce = ctrl.announce
        monkeypatch.setattr(ctrl, "announce", lambda msg, *a, **kw: (announced.append(msg), orig_announce(msg, *a, **kw))[1])

        dlg = gen_mod.GenerateSfxDialog(
            host_frame, ctrl, initial_prompt="Chuva forte", on_success=lambda r: success_payloads.append(r)
        )
        try:
            closed_calls: List[str] = []
            monkeypatch.setattr(dlg, "IsModal", lambda: False)
            monkeypatch.setattr(dlg, "Close", lambda: closed_calls.append("closed"))
            announced.clear()
            scheduled.clear()

            dlg._on_generate_click(wx.CommandEvent())

            # Worker NÃO deve mutar self.anchored_event nem agendar múltiplos CallAfters
            assert len(scheduled) == 1, f"Esperado 1 único wx.CallAfter atômico, obtido {len(scheduled)}"
            assert dlg.anchored_event is None
            assert dlg.generated_event is None
            assert dlg.is_generating is True
            assert success_payloads == []

            # Execução do callback único na UI thread conclui tudo atomicamente
            scheduled[0]()
            assert dlg.is_generating is False
            assert dlg.anchored_event == real_ev
            assert dlg.generated_event == real_ev
            assert len(success_payloads) == 1
            assert any("SFX atômico pronto." in m for m in announced)
            assert closed_calls == ["closed"]
        finally:
            if dlg:
                dlg.Destroy()

        # B) Janela destruída antes do CallAfter executar: nada vaza nem explode
        scheduled.clear()
        success_payloads.clear()
        announced.clear()
        dlg_dead = gen_mod.GenerateSfxDialog(
            host_frame, ctrl, initial_prompt="Trovão", on_success=lambda r: success_payloads.append(r)
        )
        dlg_dead._on_generate_click(wx.CommandEvent())
        assert len(scheduled) == 1
        announced.clear()
        dlg_dead.Destroy()
        wx.YieldIfNeeded()

        scheduled[0]()
        assert success_payloads == []
        assert announced == []

        # C) Caminho de falha assíncrono também usa 1 único wx.CallAfter atômico
        scheduled.clear()
        announced.clear()
        monkeypatch.setattr(ctrl, "generate_sfx", lambda _p: {"ok": False, "spoken": "Cota esgotada."})
        dlg_err = gen_mod.GenerateSfxDialog(host_frame, ctrl, initial_prompt="Vento")
        try:
            announced.clear()
            dlg_err._on_generate_click(wx.CommandEvent())
            assert len(scheduled) == 1
            assert dlg_err.is_generating is True
            scheduled[0]()
            assert dlg_err.is_generating is False
            assert dlg_err.btn_generate.IsEnabled() is True
            assert dlg_err.btn_cancel.IsEnabled() is True
            assert any("Cota esgotada." in m for m in announced)
        finally:
            if dlg_err:
                dlg_err.Destroy()
    finally:
        bm.state.project = prev_proj
        bm.state.current_project_path = prev_path
        gc.collect()


# ---------------------------------------------------------------------------
# 6. Bug 3 (Varredura de Convergência Final): guardas not alt / not ctrl em 5 módulos
# ---------------------------------------------------------------------------


def test_mixer_actions_key_down_ignores_alt_and_ctrl_arrows() -> None:
    for vertical_mode in (False, True):
        panel = SimpleNamespace(
            vertical_inspection_mode=vertical_mode,
            selected_idx=1,
            adjust_selected_gain=MagicMock(),
            adjust_selected_pan=MagicMock(),
            sync_from_project=MagicMock(),
            announce_current_layer=MagicMock(),
            GetTopLevelParent=lambda: SimpleNamespace(),
            controller=SimpleNamespace(announce=MagicMock()),
        )
        for code in (wx.WXK_UP, wx.WXK_DOWN, wx.WXK_LEFT, wx.WXK_RIGHT):
            for mods in ({"alt": True}, {"ctrl": True}, {"alt": True, "ctrl": True}):
                ev = _KeyEv(code, **mods)
                mixer_actions.handle_mixer_key_down(panel, ev)
                assert ev.skipped is True, f"vertical={vertical_mode}, code={code}, mods={mods} deve fazer Skip()"
        panel.adjust_selected_gain.assert_not_called()
        panel.adjust_selected_pan.assert_not_called()
        panel.sync_from_project.assert_not_called()
        panel.announce_current_layer.assert_not_called()
        assert panel.selected_idx == 1

    # Sem Ctrl/Alt continua funcionando normalmente em ambos os modos
    p_std = SimpleNamespace(
        vertical_inspection_mode=False,
        selected_idx=1,
        adjust_selected_gain=MagicMock(),
        adjust_selected_pan=MagicMock(),
        sync_from_project=MagicMock(),
        announce_current_layer=MagicMock(),
        GetTopLevelParent=lambda: SimpleNamespace(),
        controller=SimpleNamespace(announce=MagicMock()),
    )
    mixer_actions.handle_mixer_key_down(p_std, _KeyEv(wx.WXK_DOWN))
    assert p_std.selected_idx == 2
    mixer_actions.handle_mixer_key_down(p_std, _KeyEv(wx.WXK_RIGHT))
    p_std.adjust_selected_gain.assert_called_once_with(1.5)

    p_vert = SimpleNamespace(
        vertical_inspection_mode=True,
        selected_idx=1,
        adjust_selected_gain=MagicMock(),
        adjust_selected_pan=MagicMock(),
        sync_from_project=MagicMock(),
        announce_current_layer=MagicMock(),
        GetTopLevelParent=lambda: SimpleNamespace(),
        controller=SimpleNamespace(announce=MagicMock()),
    )
    mixer_actions.handle_mixer_key_down(p_vert, _KeyEv(wx.WXK_UP))
    p_vert.adjust_selected_gain.assert_called_once_with(1.5)
    mixer_actions.handle_mixer_key_down(p_vert, _KeyEv(wx.WXK_LEFT))
    p_vert.adjust_selected_pan.assert_called_once_with(-0.10)


def test_studio_pro_actions_master_enter_ignores_alt_and_ctrl(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: List[str] = []

    class _SpyDropdown:
        def __init__(self, *_a: Any, **_kw: Any) -> None:
            opened.append("dropdown")

        def ShowModal(self) -> int:
            return wx.ID_CANCEL

        def Destroy(self) -> None:
            pass

    monkeypatch.setattr(studio_pro_actions, "CycleDropdownDialog", _SpyDropdown)
    mixer = SimpleNamespace(
        selected_idx=4,
        list_ctrl="mixer_list",
        sync_from_project=MagicMock(),
        announce_current_layer=MagicMock(),
        GetTopLevelParent=lambda: SimpleNamespace(),
        controller=SimpleNamespace(
            project=SimpleNamespace(
                target_lufs=-16.0,
                settings=SimpleNamespace(master_ceiling_dbtp=-1.0),
            ),
            audio_engine=SimpleNamespace(),
            announce=MagicMock(),
        ),
    )

    for code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
        assert studio_pro_actions.handle_mixer_pro_key(mixer, code, False, False, True) is False
        assert studio_pro_actions.handle_mixer_pro_key(mixer, code, True, False, False) is False
        assert studio_pro_actions.handle_mixer_pro_key(mixer, code, True, False, True) is False
    assert opened == []

    # Sem Ctrl/Alt (e Ctrl+D) continua abrindo o dropdown do Master
    assert studio_pro_actions.handle_mixer_pro_key(mixer, wx.WXK_RETURN, False, False, False) is True
    assert studio_pro_actions.handle_mixer_pro_key(mixer, ord("D"), True, False, False) is True
    assert len(opened) == 2


def test_voice_tracks_dialog_key_down_ignores_alt_and_ctrl_on_nav_space_enter() -> None:
    dlg = SimpleNamespace(
        move_selection=MagicMock(),
        action_toggle_track=MagicMock(),
        action_set_primary=MagicMock(),
        action_adjust_gain=MagicMock(),
        action_adjust_pan=MagicMock(),
        action_toggle_mode=MagicMock(),
        action_spread_stereo=MagicMock(),
        action_open_track_vst=MagicMock(),
        action_preview_solo=MagicMock(),
        announce_track_details=MagicMock(),
        action_delete_track=MagicMock(),
    )

    for code in (wx.WXK_DOWN, wx.WXK_UP, wx.WXK_SPACE, wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
        for mods in ({"alt": True}, {"ctrl": True}, {"alt": True, "ctrl": True}):
            ev = _KeyEv(code, **mods)
            VoiceTracksDialog._on_key_down(dlg, ev)
            assert ev.skipped is True, f"VoiceTracksDialog code={code}, mods={mods} deve fazer Skip()"

    dlg.move_selection.assert_not_called()
    dlg.action_toggle_track.assert_not_called()
    dlg.action_set_primary.assert_not_called()

    # Sem Ctrl/Alt continua funcionando normalmente
    VoiceTracksDialog._on_key_down(dlg, _KeyEv(wx.WXK_DOWN))
    VoiceTracksDialog._on_key_down(dlg, _KeyEv(wx.WXK_SPACE))
    VoiceTracksDialog._on_key_down(dlg, _KeyEv(wx.WXK_RETURN))
    dlg.move_selection.assert_called_once_with(1)
    dlg.action_toggle_track.assert_called_once()
    dlg.action_set_primary.assert_called_once()


def test_event_list_navigation_ignores_alt_and_ctrl_on_space_home_end_enter_and_filter() -> None:
    dlg = SimpleNamespace(
        filtered_events=[SimpleNamespace(id="ev-1"), SimpleNamespace(id="ev-2")],
        selected_index=0,
        list_ctrl="list_ctrl_stub",
        ctrl=SimpleNamespace(announce=MagicMock()),
        txt_filter=MagicMock(),
        _move_selection=MagicMock(),
        _jump_to_selected_and_close=MagicMock(),
        _toggle_context_playback_selected=MagicMock(),
        _toggle_mute_selected=MagicMock(),
        _adjust_gain_selected=MagicMock(),
        _nudge_offset_ms_selected=MagicMock(),
        _open_surgical_editor_selected=MagicMock(),
        _adjust_pan_selected=MagicMock(),
        _open_offset_dropdown=MagicMock(),
        _cycle_offset_selected=MagicMock(),
        _open_entry_mode_dropdown=MagicMock(),
        _toggle_entry_mode_selected=MagicMock(),
        _open_layer_dropdown=MagicMock(),
        _cycle_layer_selected=MagicMock(),
        _open_fade_in_dropdown=MagicMock(),
        _cycle_fade_in_selected=MagicMock(),
        _open_fade_out_dropdown=MagicMock(),
        _cycle_fade_out_selected=MagicMock(),
        _toggle_loop_selected=MagicMock(),
        _open_exit_point_dropdown=MagicMock(),
        _open_add_file_dialog=MagicMock(),
        _open_generate_sfx_dialog=MagicMock(),
        _open_vst_for_selected=MagicMock(),
        _preview_selected=MagicMock(),
        _current_event=MagicMock(return_value=None),
        format_event_details_speech=MagicMock(return_value=""),
        _delete_selected=MagicMock(),
    )

    # on_list_key_down: Alt+Space não pode mutar nem tocar; Alt/Ctrl+Home/End/Enter devem fazer Skip()
    ev_alt_space = _KeyEv(wx.WXK_SPACE, alt=True)
    event_list_navigation.on_list_key_down(dlg, ev_alt_space)
    assert ev_alt_space.skipped is True

    for code in (wx.WXK_HOME, wx.WXK_END, wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
        for mods in ({"alt": True}, {"ctrl": True}, {"alt": True, "ctrl": True}):
            ev = _KeyEv(code, **mods)
            event_list_navigation.on_list_key_down(dlg, ev)
            assert ev.skipped is True, f"on_list_key_down code={code}, mods={mods} deve fazer Skip()"

    dlg._toggle_mute_selected.assert_not_called()
    dlg._toggle_context_playback_selected.assert_not_called()
    dlg._move_selection.assert_not_called()
    dlg._jump_to_selected_and_close.assert_not_called()

    # on_filter_key_down: Alt+Down/Up/Return/NumpadEnter devem fazer Skip()
    for code in (wx.WXK_DOWN, wx.WXK_UP, wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
        ev = _KeyEv(code, alt=True)
        event_list_navigation.on_filter_key_down(dlg, ev)
        assert ev.skipped is True, f"on_filter_key_down code={code} com Alt deve fazer Skip()"

    dlg._move_selection.assert_not_called()
    dlg._jump_to_selected_and_close.assert_not_called()

    # Sem Alt (e Ctrl+Space para contexto), o comportamento legítimo permanece intacto
    event_list_navigation.on_list_key_down(dlg, _KeyEv(wx.WXK_SPACE, ctrl=True))
    event_list_navigation.on_list_key_down(dlg, _KeyEv(wx.WXK_SPACE))
    event_list_navigation.on_list_key_down(dlg, _KeyEv(wx.WXK_END))
    event_list_navigation.on_list_key_down(dlg, _KeyEv(wx.WXK_RETURN))
    dlg._toggle_context_playback_selected.assert_called_once()
    dlg._toggle_mute_selected.assert_called_once()
    dlg._move_selection.assert_called_once_with(0)
    assert dlg.selected_index == 1
    dlg._jump_to_selected_and_close.assert_called_once()


def test_scene_manager_list_key_down_ignores_alt_ctrl_brackets_enter_and_preserves_alt_reorder() -> None:
    dlg = SimpleNamespace(
        _move_selection=MagicMock(),
        _reorder_selected_scene=MagicMock(),
        _jump_and_close=MagicMock(),
        _create_new_scene=MagicMock(),
        _split_at_current_line=MagicMock(),
        _merge_selected_scene=MagicMock(),
        _edit_selected_scene=MagicMock(),
        _delete_selected_scene=MagicMock(),
    )

    for code in (ord("["), ord("]"), wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
        for mods in ({"alt": True}, {"ctrl": True}, {"alt": True, "ctrl": True}):
            ev = _KeyEv(code, **mods)
            scene_manager_actions.handle_scene_list_key_down(dlg, ev)
            assert ev.skipped is True, f"SceneManager code={code}, mods={mods} deve fazer Skip()"

    dlg._reorder_selected_scene.assert_not_called()
    dlg._jump_and_close.assert_not_called()

    # Alt+Up e Alt+Down continuam reordenando cenas; [ / ] e Enter sem Ctrl/Alt também continuam
    scene_manager_actions.handle_scene_list_key_down(dlg, _KeyEv(wx.WXK_UP, alt=True))
    scene_manager_actions.handle_scene_list_key_down(dlg, _KeyEv(wx.WXK_DOWN, alt=True))
    scene_manager_actions.handle_scene_list_key_down(dlg, _KeyEv(ord("[")))
    scene_manager_actions.handle_scene_list_key_down(dlg, _KeyEv(ord("]")))
    scene_manager_actions.handle_scene_list_key_down(dlg, _KeyEv(wx.WXK_RETURN))
    assert dlg._reorder_selected_scene.call_args_list == [
        ((-1,), {}),
        ((1,), {}),
        ((-1,), {}),
        ((1,), {}),
    ]
    dlg._jump_and_close.assert_called_once()
