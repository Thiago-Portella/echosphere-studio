from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional
from unittest.mock import MagicMock

import pytest
import wx

import backend.main as bm
from backend.models.project import (
    AnchoredEvent,
    DialogueLine,
    PluginInstance,
    PluginParameter,
    Scene,
    StemLayer,
    VoiceTrack,
    WordToken,
)
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownItem
from ui_wx.panels import settings_panel as sp_mod
from ui_wx.panels import vst_rack_panel as vst_mod
from ui_wx.panels import vst_rack_targets as vst_tgt
from ui_wx.panels.settings import settings_actions, settings_dropdowns, settings_theme_audio
from ui_wx.panels.settings_panel import SettingsPanel
from ui_wx.panels.vst_rack import vst_key_handler, vst_navigation_actions
from ui_wx.panels.vst_rack_panel import VstRackPanel


_WX_APP_REF: Optional[wx.App] = None


def _ensure_wx_app() -> wx.App:
    global _WX_APP_REF
    app = wx.GetApp()
    if app is None:
        app = wx.App(False)
    _WX_APP_REF = app
    return app


class _StubDropdownDialog:
    last_title: str = ""
    last_items: List[CycleDropdownItem] = []
    select_idx: int = 0

    def __init__(self, *args: Any, title: str = "", items: Optional[List[CycleDropdownItem]] = None, on_select: Any = None, **kwargs: Any) -> None:
        _StubDropdownDialog.last_title = title
        _StubDropdownDialog.last_items = list(items or [])
        self._on_select = on_select
        self._items = list(items or [])

    def ShowModal(self) -> int:
        if self._on_select and self._items:
            idx = min(len(self._items) - 1, max(0, _StubDropdownDialog.select_idx))
            self._on_select(self._items[idx])
        return wx.ID_OK

    def Destroy(self) -> None:
        pass


class _FakeSettingsController:
    def __init__(self) -> None:
        self.announced: List[str] = []
        self.focus_changes: List[tuple] = []
        self.drafts: Dict[str, str] = {"color-scheme": "system"}
        self.telemetry_toggled = 0
        self.autosave_synced = 0
        self.bugs_flagged: List[str] = []
        self.undo_labels: List[str] = []
        self.state = SimpleNamespace(
            auto_save=MagicMock(),
            push_undo=lambda label="": self.undo_labels.append(str(label)),
        )
        self.project = SimpleNamespace(
            settings=SimpleNamespace(
                agent_diagnostic_enabled=False,
                smart_ducking_announcements=True,
                earcons_enabled=True,
                split_monitoring_enabled=False,
                elevenlabs_api_key_configured=False,
                elevenlabs_quality_mode="DRAFT_FLASH",
                continuous_preroll_ms=0,
                auto_save_enabled=True,
                auto_save_interval_sec=60,
                main_output_device="Headset USB Estúdio",
                monitor_output_device="Padrão do Sistema",
            )
        )

    def announce(self, text: str, **_kw: Any) -> None:
        self.announced.append(text)

    def record_focus_change(self, elem_id: str, panel_name: str) -> None:
        self.focus_changes.append((elem_id, panel_name))

    def read_draft(self, key: str) -> Optional[str]:
        return self.drafts.get(key)

    def write_draft(self, key: str, val: str) -> None:
        self.drafts[key] = val

    def toggle_telemetry(self) -> None:
        self.telemetry_toggled += 1
        self.project.settings.agent_diagnostic_enabled = not self.project.settings.agent_diagnostic_enabled

    def sync_autosave_state(self) -> None:
        self.autosave_synced += 1

    def flag_user_bug(self, reason: str) -> None:
        self.bugs_flagged.append(reason)


class _FakeSettingsPanel:
    def __init__(self, controller: Optional[_FakeSettingsController] = None) -> None:
        self.controller = controller or _FakeSettingsController()
        self.selected_idx = 0
        self.audio_devices: List[Dict[str, Any]] = [
            {"id": 10, "name": "Headset USB Estúdio"},
            {"id": 20, "name": "Interface ASIO"},
        ]
        self.main_device_idx = 0
        self.monitor_device_idx = 0
        self.eleven_status: Dict[str, Any] = {}
        self.backups: List[Dict[str, Any]] = [
            {"backup_id": "bk-1", "filename": "bk1.json"},
            {"backup_id": "bk-2", "filename": "bk2.json"},
        ]
        self.selected_backup_idx = 0
        self._fetching_eleven_bg = False
        self.list_ctrl = MagicMock()
        self._top_frame = SimpleNamespace(switch_to_panel=MagicMock())
        self.populated = 0
        self.synced = 0
        self.themes_applied: List[str] = []
        self.bound_cbs: List[Callable[[Any], Any]] = []
        self.popup_called = 0
        self.selected_rows: List[int] = []
        self.items_model: List[Dict[str, str]] = [
            {"id": "DEBUG_MODE", "title": "Debug", "value": "OFF", "hint": "Enter"},
            {"id": "SMART_DUCKING", "title": "Ducking", "value": "ON", "hint": "Enter"},
            {"id": "EARCONS", "title": "Earcons", "value": "ON", "hint": "Enter"},
            {"id": "SPLIT_MONITORING", "title": "Split", "value": "OFF", "hint": "Enter"},
            {"id": "OUTPUT_DEVICE", "title": "Saída", "value": "Padrão", "hint": "Enter"},
            {"id": "MONITOR_DEVICE", "title": "Monitor", "value": "Padrão", "hint": "Enter"},
            {"id": "ELEVEN_API_KEY", "title": "Chave", "value": "Não", "hint": "Enter"},
            {"id": "ELEVEN_QUALITY", "title": "Qualidade", "value": "Draft", "hint": "Enter"},
            {"id": "ELEVEN_QUOTA", "title": "Cota", "value": "0", "hint": "Enter"},
            {"id": "VISUAL_THEME", "title": "Tema", "value": "Sistema", "hint": "Enter"},
            {"id": "AUTOSAVE_MODE", "title": "Autosave", "value": "60s", "hint": "Enter"},
            {"id": "BACKUP_CYCLE", "title": "Backup", "value": "bk-1", "hint": "Enter"},
            {"id": "BACKUP_RESTORE", "title": "Restaurar", "value": "bk-1", "hint": "Enter"},
            {"id": "FLAG_BUG", "title": "Bug", "value": "F12", "hint": "Enter"},
            {"id": "CONTINUOUS_PREROLL", "title": "Preroll", "value": "0ms", "hint": "Enter"},
        ]

    def _build_items_model(self) -> List[Dict[str, str]]:
        return self.items_model

    def _populate_rows(self) -> None:
        self.populated += 1

    def sync_from_project(self) -> None:
        self.synced += 1

    def focus_main_control(self, announce: bool = True, deferred: bool = False) -> None:
        pass

    def select_row(self, idx: int, announce: bool = True) -> None:
        self.selected_idx = idx
        self.selected_rows.append(idx)

    def announce_current_item(self) -> None:
        it = self.items_model[self.selected_idx]
        self.controller.announce(f"{it['title']}: {it['value']}")

    def apply_visual_theme(self, theme_id: str) -> None:
        self.themes_applied.append(theme_id)

    def _get_autosave_label(self) -> str:
        return "A cada 60s"

    def _get_current_autosave_mode_idx(self) -> int:
        return 1

    def _apply_audio_device_selection(self, is_monitor: bool, idx: int) -> None:
        settings_theme_audio.apply_audio_device_selection(self, is_monitor=is_monitor, idx=idx)

    def _prompt_api_key(self) -> None:
        settings_dropdowns.prompt_elevenlabs_api_key(self)

    def _show_cycle_dropdown(self, title: str, dd_items: List[CycleDropdownItem], cur_idx: int, on_select: Any) -> None:
        settings_dropdowns.show_settings_cycle_dropdown(self, title, dd_items, cur_idx, on_select)

    def activate_selected(self, direction: int = 1) -> None:
        settings_actions.activate_selected_setting(self, direction=direction)

    def open_dropdown_for_selected(self) -> None:
        settings_dropdowns.open_dropdown_for_selected_setting(self)

    def _sync_device_indices_from_settings(self) -> None:
        settings_theme_audio.sync_device_indices_from_settings(self)

    def _refresh_elevenlabs_bg_if_needed(self) -> None:
        settings_theme_audio.refresh_elevenlabs_bg_if_needed(self)

    def GetTopLevelParent(self) -> Any:
        return self._top_frame

    def Bind(self, _evt: Any, handler: Callable[[Any], Any], id: Any = None) -> None:
        self.bound_cbs.append(handler)

    def PopupMenu(self, _menu: Any) -> bool:
        self.popup_called += 1
        return True


def test_settings_actions_all_items_and_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    panel = _FakeSettingsPanel()
    monkeypatch.setattr(bm, "SplitMonitoringRequest", lambda **kw: SimpleNamespace(**kw))
    monkeypatch.setattr(bm, "configure_split_monitoring", lambda req: {"spoken": "Split ok"})
    monkeypatch.setattr(bm, "update_elevenlabs_config", lambda req: {"spoken": "Config Eleven ok"})
    monkeypatch.setattr(bm, "get_elevenlabs_status", lambda **kw: {"spoken": "Cota 500"})
    monkeypatch.setattr(bm, "api_update_autosave_config", lambda req: {"spoken": "Autosave ok"})
    monkeypatch.setattr(bm, "api_restore_project_backup", lambda req: {"spoken": "Backup restaurado ok"})

    class _FakePwdDlg:
        def __init__(self, *a: Any, **kw: Any) -> None:
            pass
        def ShowModal(self) -> int:
            return wx.ID_OK
        def GetValue(self) -> str:
            return "  xi-test-key  "
        def Destroy(self) -> None:
            pass

    fake_wx = SimpleNamespace(
        PasswordEntryDialog=_FakePwdDlg,
        ID_OK=wx.ID_OK,
        Menu=wx.Menu,
        NewIdRef=wx.NewIdRef,
        EVT_MENU=wx.EVT_MENU,
        WXK_UP=wx.WXK_UP,
        WXK_DOWN=wx.WXK_DOWN,
        WXK_LEFT=wx.WXK_LEFT,
        WXK_RIGHT=wx.WXK_RIGHT,
        WXK_HOME=wx.WXK_HOME,
        WXK_END=wx.WXK_END,
        WXK_PAGEUP=wx.WXK_PAGEUP,
        WXK_PAGEDOWN=wx.WXK_PAGEDOWN,
        WXK_ESCAPE=wx.WXK_ESCAPE,
        WXK_RETURN=wx.WXK_RETURN,
        WXK_NUMPAD_ENTER=wx.WXK_NUMPAD_ENTER,
        WXK_SPACE=wx.WXK_SPACE,
    )
    monkeypatch.setattr(sp_mod, "wx", fake_wx)

    for idx in range(len(panel.items_model)):
        panel.selected_idx = idx
        settings_actions.activate_selected_setting(panel, direction=1)

    assert panel.controller.telemetry_toggled == 1
    assert panel.controller.autosave_synced == 2
    assert panel.controller.bugs_flagged == ["Marcador acionado nas Configurações"]
    assert panel.controller.project.settings.continuous_preroll_ms == 1000
    assert panel.themes_applied == ["dark"]

    # Sem backups
    panel.backups = []
    panel.selected_idx = 11
    settings_actions.activate_selected_setting(panel, direction=1)
    assert "Nenhum ponto de restauração" in panel.controller.announced[-1]
    panel.selected_idx = 12
    settings_actions.activate_selected_setting(panel, direction=1)
    assert "Nenhum ponto de restauração disponível para restaurar" in panel.controller.announced[-1]

    # Teclado
    panel.selected_idx = 1
    assert settings_actions.handle_settings_key_event(panel, wx.WXK_RETURN, is_repeat=True) is True
    assert settings_actions.handle_settings_key_event(panel, wx.WXK_DOWN) is True
    assert panel.selected_idx == 2
    assert settings_actions.handle_settings_key_event(panel, wx.WXK_HOME) is True
    assert panel.selected_idx == 0
    assert settings_actions.handle_settings_key_event(panel, wx.WXK_END) is True
    assert panel.selected_idx == 14
    assert settings_actions.handle_settings_key_event(panel, wx.WXK_LEFT) is True
    assert panel.controller.project.settings.continuous_preroll_ms == 0
    assert settings_actions.handle_settings_key_event(panel, ord("H")) is True
    assert settings_actions.handle_settings_key_event(panel, wx.WXK_ESCAPE) is True
    panel._top_frame.switch_to_panel.assert_called_with("SCRIPT", announce=False)
    assert settings_actions.handle_settings_key_event(panel, ord("Z")) is False

    _ensure_wx_app()
    settings_actions.show_settings_context_menu(panel)
    assert panel.popup_called == 1
    assert len(panel.bound_cbs) == 4


def test_settings_dropdowns_and_theme_audio(monkeypatch: pytest.MonkeyPatch) -> None:
    panel = _FakeSettingsPanel()
    monkeypatch.setattr(sp_mod, "CycleDropdownDialog", _StubDropdownDialog)
    monkeypatch.setattr(bm, "SplitMonitoringRequest", lambda **kw: SimpleNamespace(**kw))
    monkeypatch.setattr(bm, "configure_split_monitoring", lambda req: {"spoken": "Disp ok"})
    monkeypatch.setattr(bm, "update_elevenlabs_config", lambda req: {"spoken": f"Q={req.quality_mode}"})
    monkeypatch.setattr(bm, "api_update_autosave_config", lambda req: {"spoken": "Autosave dropdown ok"})
    monkeypatch.setattr(bm, "get_audio_devices", lambda: {"output_devices": [{"id": 10, "name": "Headset USB Estúdio"}]})
    monkeypatch.setattr(bm, "get_elevenlabs_status", lambda **kw: {"ok": True})
    monkeypatch.setattr(bm, "api_list_project_backups", lambda **kw: {"backups": [{"backup_id": "b1"}]})

    _StubDropdownDialog.select_idx = 1
    for item_id in ("OUTPUT_DEVICE", "MONITOR_DEVICE", "ELEVEN_QUALITY", "VISUAL_THEME", "AUTOSAVE_MODE", "BACKUP_CYCLE", "CONTINUOUS_PREROLL", "EARCONS"):
        panel.selected_idx = next(i for i, it in enumerate(panel.items_model) if it["id"] == item_id)
        settings_dropdowns.open_dropdown_for_selected_setting(panel)

    assert panel.main_device_idx == 1
    assert panel.monitor_device_idx == 1
    assert panel.controller.drafts["color-scheme"] == "dark"
    assert panel.selected_backup_idx == 1
    assert panel.controller.project.settings.continuous_preroll_ms == 1000

    settings_theme_audio.sync_settings_from_project(panel)
    assert panel.main_device_idx == 1
    assert panel.monitor_device_idx == 0
    assert panel.backups == [{"backup_id": "b1"}]


def test_settings_panel_real_wx_and_apply_visual_theme(monkeypatch: pytest.MonkeyPatch) -> None:
    _ensure_wx_app()
    ctrl = _FakeSettingsController()
    monkeypatch.setattr(bm, "get_audio_devices", lambda: {"output_devices": [{"id": 1, "name": "Placa Teste"}]})
    monkeypatch.setattr(bm, "get_elevenlabs_status", lambda **kw: {"spoken": "ok"})
    monkeypatch.setattr(bm, "api_list_project_backups", lambda **kw: {"backups": []})

    frame = wx.Frame(None)
    try:
        panel = SettingsPanel(frame, ctrl)
        frame.settings_panel = panel
        assert panel.list_ctrl.GetItemCount() >= 10
        panel.focus_main_control(announce=True, deferred=False)
        assert ctrl.focus_changes[-1] == ("settings-focus-zone", "SETTINGS")
        panel.select_row(2, announce=True)
        assert panel.selected_idx == 2
        assert ctrl.announced

        for theme in ("dark", "light", "system"):
            panel.apply_visual_theme(theme)

        list_evt = SimpleNamespace(GetIndex=lambda: 3, Skip=MagicMock())
        panel._on_item_selected(list_evt)
        assert panel.selected_idx == 3
        list_evt.Skip.assert_called_once()
    finally:
        frame.Destroy()


def _make_vst_plugin(plugin_id: str = "gcomp", name: str = "GComp") -> PluginInstance:
    return PluginInstance(
        instance_id=f"inst-{plugin_id}",
        plugin_id=plugin_id,
        name=name,
        bypassed=False,
        parameters=[
            PluginParameter(id="p1", name="Threshold", value=-12.0, min_value=-60.0, max_value=0.0, unit="dB", category="Dinâmica"),
            PluginParameter(id="p2", name="Output", value=0.0, min_value=-24.0, max_value=12.0, unit="dB", category="Saída"),
        ],
    )


def test_vst_rack_targets_and_inheritance(monkeypatch: pytest.MonkeyPatch) -> None:
    p_comp = _make_vst_plugin("gcomp", "GComp")
    p_eq = _make_vst_plugin("geq", "GEQ")
    w1 = WordToken(id="w1", text="Olá", start_ms=0, end_ms=500)
    l1 = DialogueLine(
        id="l1",
        speaker="ANA",
        text="Olá mundo",
        start_ms=0,
        end_ms=500,
        words=[w1],
        voice_tracks=[
            VoiceTrack(id="t1", speaker="ANA", label="ANA", enabled=True),
            VoiceTrack(id="t2", speaker="JOAO", label="JOAO", enabled=True),
        ],
    )
    ev1 = AnchoredEvent(id="ev1", name="Chuva", asset_path="assets/sfx_library/rain.wav", layer=StemLayer.AMBIENCE, start_ms=0, duration_ms=1000)
    sc1 = Scene(id="s1", title="Cena 1", lines=[l1], scene_events=[ev1])
    act1 = SimpleNamespace(scenes=[sc1])
    proj = SimpleNamespace(
        acts=[act1],
        selected_scene_id="s1",
        selected_line_id="l1",
        voice_cast={"ANA": SimpleNamespace(voice_name="Rachel")},
        stems={
            StemLayer.VOICES: SimpleNamespace(fx_chain=[p_comp]),
            StemLayer.SFX: SimpleNamespace(fx_chain=[]),
            StemLayer.AMBIENCE: SimpleNamespace(fx_chain=[p_eq]),
            StemLayer.MUSIC: SimpleNamespace(fx_chain=[]),
        },
    )
    ctrl = SimpleNamespace(
        project=proj,
        selected_line_ids=["l1"],
        active_selection_info={"kind": "words", "line_id": "l1", "word_count": 2},
        find_line_info=lambda lid: {"line": l1, "scene": sc1} if lid == "l1" else None,
        audio_engine=MagicMock(),
        announce=MagicMock(),
    )

    def _fake_resolve(tt: str, tid: Optional[str], layer: Optional[StemLayer]) -> tuple:
        if tt == "BUS" and tid == "voices":
            return [p_comp], "bus"
        if tt == "BUS" and tid == "ambience":
            return [p_eq], "bus"
        return [], "empty"

    monkeypatch.setattr(bm, "_resolve_target_fx_chain", _fake_resolve)
    targets = vst_tgt.build_available_targets(ctrl)
    types = [t.target_type for t in targets]
    assert "BUS" in types and "MASTER" in types and "CHARACTER" in types and "LINE" in types and "TRACK" in types and "EVENT" in types

    line_tgt = next(t for t in targets if t.target_type == "LINE")
    assert "Seleção: 2 palavras" in line_tgt.label
    inh = vst_tgt.find_inherited_active_target(targets, line_tgt, ctrl, prefer_plugin_id="gcomp")
    assert inh is not None and inh[1].target_type == "BUS" and inh[1].target_id == "voices"

    ev_tgt = next(t for t in targets if t.target_type == "EVENT")
    inh_ev = vst_tgt.find_inherited_active_target(targets, ev_tgt, ctrl, prefer_plugin_id="inexistente")
    assert inh_ev is not None and inh_ev[1].target_id == "ambience"

    # Context menu
    _ensure_wx_app()
    fake_panel = SimpleNamespace(
        toggle_bypass=MagicMock(),
        announce_gain_reduction_probe=MagicMock(),
        toggle_eq_band_solo=MagicMock(),
        announce_parameter_details=MagicMock(),
        reset_current_parameter=MagicMock(),
        reorder_current_plugin=MagicMock(),
        remove_current_plugin=MagicMock(),
        clear_current_chain=MagicMock(),
        open_fx_presets_dialog=MagicMock(),
        open_add_plugin_dropdown=MagicMock(),
        open_plugin_chain_dropdown=MagicMock(),
        open_category_dropdown=MagicMock(),
        open_target_dropdown=MagicMock(),
        return_to_script_panel=MagicMock(),
        Bind=MagicMock(),
        PopupMenu=MagicMock(),
    )
    vst_tgt.show_vst_context_menu(fake_panel)
    fake_panel.PopupMenu.assert_called_once()
    assert fake_panel.Bind.call_count >= 15


def test_vst_key_handler_and_navigation_actions(monkeypatch: pytest.MonkeyPatch) -> None:
    p1 = _make_vst_plugin("gcomp", "GComp")
    p2 = _make_vst_plugin("geq", "GEQ")
    t0 = vst_tgt.VstTargetItem("BUS", "voices", "Bus Vozes", "", StemLayer.VOICES)
    t1 = vst_tgt.VstTargetItem("LINE", "l1", "Fala 1", "", StemLayer.VOICES)
    script_play = MagicMock()
    switch_panel = MagicMock()
    ctrl = SimpleNamespace(
        announced=[],
        announce=lambda msg, **kw: ctrl.announced.append(msg),
        available_plugins=[{"plugin_id": "gcomp"}, {"plugin_id": "geq"}],
        project=SimpleNamespace(),
        audio_engine=MagicMock(),
    )

    panel = SimpleNamespace(
        controller=ctrl,
        available_targets=[t0, t1],
        current_target=t0,
        current_chain=[p1, p2],
        filtered_parameters=p1.parameters,
        selected_layer_idx=0,
        selected_plugin_idx=0,
        selected_category_idx=0,
        selected_param_idx=0,
        catalog_cursor_idx=0,
        _last_announced_param_category=None,
        list_ctrl=MagicMock(),
        GetTopLevelParent=lambda: SimpleNamespace(
            switch_to_panel=switch_panel,
            script_panel=SimpleNamespace(trigger_contextual_space_playback=script_play),
        ),
        sync_from_project=MagicMock(),
        _ensure_visible_category=MagicMock(),
        announce_current_target=MagicMock(),
        announce_current_plugin=MagicMock(),
        announce_current_category=MagicMock(),
        announce_current_parameter=MagicMock(),
        _announce_empty_parameters_or_chain=MagicMock(),
        return_to_script_panel=lambda: vst_key_handler.return_to_script_panel(panel),
        announce_parameter_details=MagicMock(),
        clear_current_chain=MagicMock(),
        remove_current_plugin=MagicMock(),
        reorder_current_plugin=MagicMock(),
        reset_current_parameter=MagicMock(),
        open_fx_presets_dialog=MagicMock(),
        open_target_dropdown=MagicMock(),
        cycle_target=MagicMock(),
        open_plugin_chain_dropdown=MagicMock(),
        open_category_dropdown=MagicMock(),
        cycle_category=MagicMock(),
        adjust_current_parameter=MagicMock(),
        toggle_bypass=MagicMock(),
        announce_gain_reduction_probe=MagicMock(),
        toggle_eq_band_solo=MagicMock(),
        open_add_plugin_dropdown=MagicMock(),
    )

    monkeypatch.setattr(vst_mod, "is_auto_repeat", lambda ev: getattr(ev, "_rep", False))
    monkeypatch.setattr(vst_mod, "CycleDropdownDialog", _StubDropdownDialog)
    import backend.services.workstation_pro_service as wps
    monkeypatch.setattr(wps, "toggle_ab_comparison_slot", lambda *a, **kw: {"spoken": "Slot B ativo"})

    def _ev(code: int, ctrl_k: bool = False, shift_k: bool = False, alt_k: bool = False, rep: bool = False) -> Any:
        return SimpleNamespace(
            GetKeyCode=lambda: code,
            ControlDown=lambda: ctrl_k,
            ShiftDown=lambda: shift_k,
            AltDown=lambda: alt_k,
            Skip=MagicMock(),
            _rep=rep,
        )

    ev_tab = _ev(wx.WXK_TAB)
    vst_key_handler.handle_vst_key_down(panel, ev_tab)
    ev_tab.Skip.assert_called_once()

    vst_key_handler.handle_vst_key_down(panel, _ev(wx.WXK_SPACE, shift_k=True))
    script_play.assert_called_once_with(loop=True, ctrl=False)

    vst_key_handler.handle_vst_key_down(panel, _ev(wx.WXK_ESCAPE))
    switch_panel.assert_called_with("SCRIPT", announce=False)
    assert "De volta ao Roteiro Vivo." in ctrl.announced[-1]

    for ev in [
        _ev(wx.WXK_RETURN),
        _ev(wx.WXK_DELETE),
        _ev(wx.WXK_DELETE, ctrl_k=True),
        _ev(wx.WXK_UP, alt_k=True),
        _ev(ord("R"), shift_k=True),
        _ev(ord("P"), shift_k=True),
        _ev(ord("L")),
        _ev(ord("L"), ctrl_k=True),
        _ev(wx.WXK_TAB, ctrl_k=True),
        _ev(ord("C"), shift_k=True),
        _ev(ord("C"), ctrl_k=True),
        _ev(ord("2")),
        _ev(wx.WXK_DOWN),
        _ev(wx.WXK_LEFT, shift_k=True),
        _ev(wx.WXK_RIGHT),
        _ev(wx.WXK_PAGEUP),
        _ev(wx.WXK_PAGEDOWN),
        _ev(wx.WXK_HOME),
        _ev(wx.WXK_END),
        _ev(ord("H")),
        _ev(ord("B"), shift_k=True),
        _ev(ord("B")),
        _ev(ord("G")),
        _ev(ord("S")),
        _ev(ord("A")),
    ]:
        vst_key_handler.handle_vst_key_down(panel, ev)

    panel.remove_current_plugin.assert_called_once()
    panel.clear_current_chain.assert_called_once()
    panel.reorder_current_plugin.assert_called_once_with(-1)
    panel.reset_current_parameter.assert_called_once_with(reset_all=True)
    panel.open_fx_presets_dialog.assert_called_once_with(focus_save_input=True)
    panel.toggle_bypass.assert_called_once()
    panel.announce_gain_reduction_probe.assert_called_once()
    panel.toggle_eq_band_solo.assert_called_once()
    panel.open_add_plugin_dropdown.assert_called_once()
    assert "Slot B ativo" in ctrl.announced

    # Navigation actions
    _StubDropdownDialog.select_idx = 1
    vst_navigation_actions.cycle_target(panel, 1)
    assert panel.selected_layer_idx == 1
    vst_navigation_actions.open_target_dropdown(panel)
    assert vst_navigation_actions.set_target(panel, "LINE", "l1", select_plugin_id="geq", announce=True) is True
    assert panel.selected_plugin_idx == 1
    assert vst_navigation_actions.set_target(panel, "EVENT", "nope") is False
    vst_navigation_actions.cycle_plugin(panel, 1)
    vst_navigation_actions.open_plugin_chain_dropdown(panel)
    vst_navigation_actions.cycle_category(panel, 1)
    vst_navigation_actions.open_category_dropdown(panel)

    panel.current_chain = []
    vst_navigation_actions.cycle_plugin(panel, 1)
    assert "Cadeia vazia" in ctrl.announced[-1]
    vst_navigation_actions.open_plugin_chain_dropdown(panel)
    assert "Cadeia vazia" in ctrl.announced[-1]


def test_vst_rack_panel_real_wx_instantiation_and_properties(monkeypatch: pytest.MonkeyPatch) -> None:
    _ensure_wx_app()
    p1 = _make_vst_plugin("gcomp", "GComp")
    ctrl = SimpleNamespace(
        project=bm.state.project,
        audio_engine=bm.state.audio_engine,
        available_plugins=[],
        selected_line_ids=[],
        active_selection_info={},
        find_line_info=lambda lid=None: None,
        record_focus_change=MagicMock(),
        announce=MagicMock(),
    )
    monkeypatch.setattr(bm, "_resolve_target_fx_chain", lambda tt, tid, layer: ([p1], "ok") if tt == "BUS" and tid == "voices" else ([], "empty"))
    frame = wx.Frame(None)
    try:
        panel = VstRackPanel(frame, ctrl)
        assert panel.current_target.target_type == "BUS"
        assert panel.current_layer == StemLayer.VOICES
        assert panel.current_plugin is not None and panel.current_plugin.plugin_id == "gcomp"
        assert len(panel.filtered_parameters) == 2
        panel.selected_category_idx = 5  # Saída/Mix
        assert [p.id for p in panel.filtered_parameters] == ["p2"]
        assert panel.current_parameter is not None and panel.current_parameter.id == "p2"
        panel.focus_main_control()
        ctrl.record_focus_change.assert_called_with("vst-rack-focus-zone", "VST_RACK")
    finally:
        frame.Destroy()
