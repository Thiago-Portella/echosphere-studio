# Role: controller
"""Testes TDD (Red -> Green) da Onda 5 (Bug B - Metade 1): guardas Alt/Ctrl em EVT_KEY_DOWN/CHAR_HOOK."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Dict, List
import pytest
import wx

from backend.models.project import StemLayer
from backend.services.voice_catalog_policy import GENDER_FILTERS
from ui_wx.dialogs import ducking_config_dialog as duck_mod
from ui_wx.dialogs import export_dialog as export_mod
from ui_wx.dialogs import fx_presets_dialog as fx_mod
from ui_wx.dialogs import publication_metadata_dialog as pub_meta_mod
from ui_wx.dialogs import studio_diagnostics_dialogs as diag_mod
from ui_wx.dialogs import user_manual_dialog as manual_mod
from ui_wx.dialogs import voice_filter_dialog as vfilter_mod
from ui_wx.dialogs import voice_regen_dialog as vregen_mod


_WX_APP: wx.App | None = None


def _ensure_app() -> wx.App:
    global _WX_APP
    app = wx.GetApp()
    if app is None:
        _WX_APP = wx.App(False)
        app = _WX_APP
    return app


class _FakeKeyEvent:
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

    def ControlDown(self) -> bool:
        return self._ctrl

    def ShiftDown(self) -> bool:
        return self._shift

    def AltDown(self) -> bool:
        return self._alt

    def IsAutoRepeat(self) -> bool:
        return self._repeat

    def Skip(self) -> None:
        self.skipped = True


class _FakeController:
    def __init__(self, project: Any = None) -> None:
        self.project = project
        self.active_panel = "SCRIPT"
        self.active_element_id = "script-list"
        self.announced: List[str] = []
        self.actions: List[tuple] = []
        self.focus_changes: List[tuple] = []
        self.telemetry: List[tuple] = []

    def announce(self, text: str, assertive: bool = False) -> None:
        self.announced.append(text)

    def record_client_action(self, kind: str, msg: str, data: Dict[str, Any] | None = None) -> None:
        self.actions.append((kind, msg, data or {}))

    def record_focus_change(self, element_id: str, panel: str = "") -> None:
        self.focus_changes.append((element_id, panel))

    def record_telemetry(self, kind: str, msg: str, **kwargs: Any) -> None:
        self.telemetry.append((kind, msg, kwargs))


def test_ducking_config_dialog_ignores_alt_and_ctrl_while_preserving_valid_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _ensure_app()
    frame = wx.Frame(None)
    duck_state = SimpleNamespace(
        enabled=True,
        reduction_db=-12.0,
        threshold_db=-32.0,
        attack_ms=40.0,
        release_ms=350.0,
        spectral_voice_priority=True,
    )
    bus = SimpleNamespace(name="Ambiência", ducking=duck_state)
    ctrl = _FakeController(project=SimpleNamespace(stems={StemLayer.AMBIENCE: bus}))
    updates: List[Any] = []

    def _fake_update(req: Any) -> Dict[str, Any]:
        updates.append(req)
        if req.ducking_enabled is not None:
            duck_state.enabled = req.ducking_enabled
        if req.ducking_reduction_db is not None:
            duck_state.reduction_db = req.ducking_reduction_db
        return {"ok": True}

    monkeypatch.setattr(duck_mod, "update_stem_parameters", _fake_update)
    dlg = duck_mod.DuckingConfigDialog(frame, ctrl, StemLayer.AMBIENCE)
    closed: List[bool] = []
    monkeypatch.setattr(dlg, "_close_dialog", lambda: closed.append(True))
    try:
        # Atalhos com Alt ou Ctrl indevidos devem chamar Skip() sem disparar ações
        for evt in (
            _FakeKeyEvent(wx.WXK_DOWN, alt=True),
            _FakeKeyEvent(wx.WXK_DOWN, ctrl=True),
            _FakeKeyEvent(wx.WXK_UP, alt=True),
            _FakeKeyEvent(wx.WXK_UP, ctrl=True),
            _FakeKeyEvent(wx.WXK_LEFT, alt=True),
            _FakeKeyEvent(wx.WXK_RIGHT, alt=True),
            _FakeKeyEvent(wx.WXK_SPACE, alt=True),
            _FakeKeyEvent(wx.WXK_SPACE, ctrl=True),
            _FakeKeyEvent(ord("R"), alt=True),
            _FakeKeyEvent(ord("R"), ctrl=True),
            _FakeKeyEvent(wx.WXK_RETURN, alt=True),
            _FakeKeyEvent(wx.WXK_RETURN, ctrl=True),
            _FakeKeyEvent(wx.WXK_NUMPAD_ENTER, alt=True),
            _FakeKeyEvent(wx.WXK_NUMPAD_ENTER, ctrl=True),
        ):
            dlg._on_key_down(evt)
            assert evt.skipped is True

        assert dlg.selected_index == 0
        assert updates == []
        assert closed == []

        # Teclas normais e Ctrl+Seta (passo grosso intencional) continuam funcionando
        ev_down = _FakeKeyEvent(wx.WXK_DOWN)
        dlg._on_key_down(ev_down)
        assert ev_down.skipped is False
        assert dlg.selected_index == 1

        ev_coarse = _FakeKeyEvent(wx.WXK_RIGHT, ctrl=True)
        dlg._on_key_down(ev_coarse)
        assert ev_coarse.skipped is False
        assert duck_state.reduction_db == -9.0

        ev_enter = _FakeKeyEvent(wx.WXK_RETURN)
        dlg._on_key_down(ev_enter)
        assert ev_enter.skipped is False
        assert closed == [True]
    finally:
        dlg.Destroy()
        frame.Destroy()


def test_fx_presets_dialog_list_ignores_alt_and_ctrl_and_keeps_plain_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _ensure_app()
    frame = wx.Frame(None)
    bus = SimpleNamespace(name="Vozes")
    ctrl = _FakeController(project=SimpleNamespace(stems={StemLayer.VOICES: bus}))
    presets = [
        {"id": "p1", "name": "Rádio", "factory": True, "plugins": [], "description": "D1"},
        {"id": "p2", "name": "Custom", "factory": False, "plugins": [], "description": "D2"},
    ]
    monkeypatch.setattr(fx_mod, "list_vst_chain_presets", lambda: {"presets": list(presets)})
    dlg = fx_mod.FxChainPresetsDialog(frame, ctrl, StemLayer.VOICES)
    actions: List[str] = []
    monkeypatch.setattr(dlg, "_apply_selected_and_close", lambda: actions.append("apply"))
    monkeypatch.setattr(dlg, "_delete_selected", lambda: actions.append("delete"))
    monkeypatch.setattr(dlg, "_announce_current_details", lambda: actions.append("help"))
    try:
        for code in (
            wx.WXK_DOWN,
            wx.WXK_UP,
            wx.WXK_HOME,
            wx.WXK_END,
            wx.WXK_RETURN,
            wx.WXK_NUMPAD_ENTER,
            wx.WXK_DELETE,
            ord("H"),
        ):
            for mods in ({"alt": True}, {"ctrl": True}):
                evt = _FakeKeyEvent(code, **mods)
                dlg._on_list_key_down(evt)
                assert evt.skipped is True

        assert dlg.selected_index == 0
        assert actions == []

        # Teclas normais continuam funcionando
        ev_down = _FakeKeyEvent(wx.WXK_DOWN)
        dlg._on_list_key_down(ev_down)
        assert ev_down.skipped is False
        assert dlg.selected_index == 1

        ev_help = _FakeKeyEvent(ord("H"))
        dlg._on_list_key_down(ev_help)
        assert ev_help.skipped is False
        assert actions == ["help"]

        ev_del = _FakeKeyEvent(wx.WXK_DELETE)
        dlg._on_list_key_down(ev_del)
        assert ev_del.skipped is False
        assert actions == ["help", "delete"]

        ev_ent = _FakeKeyEvent(wx.WXK_RETURN)
        dlg._on_list_key_down(ev_ent)
        assert ev_ent.skipped is False
        assert actions == ["help", "delete", "apply"]
    finally:
        dlg.Destroy()
        frame.Destroy()


def test_preflight_anomaly_dialog_ignores_alt_and_ctrl_enter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _ensure_app()
    frame = wx.Frame(None)
    ctrl = _FakeController()
    dlg = diag_mod.PreflightAndAnomalyDialog(
        frame, ctrl, "Pré-Voo", [{"severity": "AVISO", "kind": "K", "spoken": "Item 1"}]
    )
    accepted: List[bool] = []
    monkeypatch.setattr(dlg, "_accept", lambda: accepted.append(True))
    try:
        for code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            for mods in ({"alt": True}, {"ctrl": True}):
                evt = _FakeKeyEvent(code, **mods)
                dlg._on_key(evt)
                assert evt.skipped is True
        assert accepted == []

        ev_ok = _FakeKeyEvent(wx.WXK_RETURN)
        dlg._on_key(ev_ok)
        assert ev_ok.skipped is False
        assert accepted == [True]
    finally:
        dlg.Destroy()
        frame.Destroy()


def test_voice_filter_dialog_ignores_alt_and_ctrl_in_list_and_char_hook(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _ensure_app()
    frame = wx.Frame(None)
    ctrl = _FakeController()
    dlg = vfilter_mod.VoiceFilterDialog(frame, ctrl, "MY_VOICES", 0, 0, 0, 0, default_lang_idx=0)
    applied: List[bool] = []
    monkeypatch.setattr(dlg, "_apply_and_close", lambda: applied.append(True))
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: dlg.gender_listbox))
    try:
        for code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER, wx.WXK_SPACE):
            for mods in ({"alt": True}, {"ctrl": True}):
                evt_list = _FakeKeyEvent(code, **mods)
                dlg._on_list_key_down(evt_list, dlg.gender_listbox, "Gênero", GENDER_FILTERS)
                assert evt_list.skipped is True

        for code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            for mods in ({"alt": True}, {"ctrl": True}):
                evt_hook = _FakeKeyEvent(code, **mods)
                dlg._on_char_hook(evt_hook)
                assert evt_hook.skipped is True

        assert applied == []

        ev_sp = _FakeKeyEvent(wx.WXK_SPACE)
        dlg._on_list_key_down(ev_sp, dlg.gender_listbox, "Gênero", GENDER_FILTERS)
        assert ev_sp.skipped is False
        assert len(applied) == 1

        ev_ret = _FakeKeyEvent(wx.WXK_RETURN)
        dlg._on_char_hook(ev_ret)
        assert ev_ret.skipped is False
        assert len(applied) == 2
    finally:
        dlg.Destroy()
        frame.Destroy()


def test_voice_regen_dialog_ignores_alt_and_ctrl_on_confirm_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _ensure_app()
    frame = wx.Frame(None)
    ctrl = _FakeController()
    dlg = vregen_mod.VoiceChangeRegenDialog(frame, ctrl, "NARRADOR", "Voz X", speaker_lines_count=2)
    confirmed: List[bool] = []
    monkeypatch.setattr(dlg, "_confirm_selection", lambda: confirmed.append(True))
    try:
        for code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER, wx.WXK_SPACE):
            for mods in ({"alt": True}, {"ctrl": True}):
                evt = _FakeKeyEvent(code, **mods)
                dlg._on_key_down(evt)
                assert evt.skipped is True
        assert confirmed == []

        ev_sp = _FakeKeyEvent(wx.WXK_SPACE)
        dlg._on_key_down(ev_sp)
        assert ev_sp.skipped is False
        assert confirmed == [True]
    finally:
        dlg.Destroy()
        frame.Destroy()


def test_user_manual_dialog_ignores_alt_and_ctrl_in_search_and_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _ensure_app()
    frame = wx.Frame(None)
    ctrl = _FakeController()
    dlg = manual_mod.UserManualDialog(frame, ctrl)
    reads: List[bool] = []
    monkeypatch.setattr(dlg, "read_selected_topic", lambda: reads.append(True))
    try:
        assert len(dlg.filtered_topics) >= 2
        start_idx = dlg.selected_idx
        ann_before = len(ctrl.announced)

        for code in (wx.WXK_DOWN, wx.WXK_UP, wx.WXK_PAGEDOWN, wx.WXK_PAGEUP):
            for mods in ({"alt": True}, {"ctrl": True}):
                evt_s = _FakeKeyEvent(code, **mods)
                dlg._on_search_key_down(evt_s)
                assert evt_s.skipped is True

        for code in (
            wx.WXK_DOWN,
            wx.WXK_UP,
            wx.WXK_PAGEDOWN,
            wx.WXK_PAGEUP,
            wx.WXK_HOME,
            wx.WXK_END,
            wx.WXK_LEFT,
            wx.WXK_RIGHT,
            wx.WXK_SPACE,
        ):
            for mods in ({"alt": True}, {"ctrl": True}):
                evt_l = _FakeKeyEvent(code, **mods)
                dlg._on_list_key_down(evt_l)
                assert evt_l.skipped is True

        assert dlg.selected_idx == start_idx
        assert len(ctrl.announced) == ann_before
        assert reads == []

        # Teclas normais continuam funcionando na busca e na lista
        ev_s_down = _FakeKeyEvent(wx.WXK_DOWN)
        dlg._on_search_key_down(ev_s_down)
        assert ev_s_down.skipped is False
        assert dlg.selected_idx == 1

        ev_l_home = _FakeKeyEvent(wx.WXK_HOME)
        dlg._on_list_key_down(ev_l_home)
        assert ev_l_home.skipped is False
        assert dlg.selected_idx == 0

        ev_l_space = _FakeKeyEvent(wx.WXK_SPACE)
        dlg._on_list_key_down(ev_l_space)
        assert ev_l_space.skipped is False
        assert reads == [True]
    finally:
        dlg.Destroy()
        frame.Destroy()


def test_export_dialog_subtitles_ignores_alt_space_and_ctrl_space() -> None:
    _ensure_app()
    frame = wx.Frame(None)
    proj = SimpleNamespace(
        title="Projeto Teste",
        selected_scene_id="sc-1",
        settings=SimpleNamespace(embed_chapters_on_export=True),
    )
    ctrl = _FakeController(project=proj)
    dlg = export_mod.ExportProjectDialog(frame, ctrl)
    try:
        dlg.clb_subtitles.SetSelection(0)
        initial_checked = dlg.clb_subtitles.IsChecked(0)
        ann_before = len(ctrl.announced)

        for mods in ({"alt": True}, {"ctrl": True}):
            evt = _FakeKeyEvent(wx.WXK_SPACE, **mods)
            dlg._on_subtitles_key_down(evt)
            assert evt.skipped is True
            assert dlg.clb_subtitles.IsChecked(0) is initial_checked
        assert len(ctrl.announced) == ann_before

        # Espaço puro continua alternando a marcação
        ev_plain = _FakeKeyEvent(wx.WXK_SPACE)
        dlg._on_subtitles_key_down(ev_plain)
        assert ev_plain.skipped is False
        assert dlg.clb_subtitles.IsChecked(0) is (not initial_checked)
    finally:
        dlg.Destroy()
        frame.Destroy()


def test_publication_metadata_dialog_ignores_alt_enter_and_preserves_plain_and_ctrl_enter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _ensure_app()
    frame = wx.Frame(None)
    proj = SimpleNamespace(
        title="Obra Teste",
        acts=[],
        voice_cast={},
        settings=SimpleNamespace(
            publication_author="Autor",
            publication_director="Dir",
            publication_series="Serie",
            publication_episode=1,
            publication_year=2026,
            publication_copyright="",
            publication_synopsis="",
            default_hygiene_mode="SMOOTH",
            embed_chapters_on_export=True,
        ),
    )
    ctrl = _FakeController(project=proj)
    dlg = pub_meta_mod.PublicationMetadataDialog(frame, ctrl)
    saves: List[bool] = []
    monkeypatch.setattr(dlg, "_on_save", lambda _e=None: saves.append(True))
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: dlg.txt_title))
    try:
        for code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            evt = _FakeKeyEvent(code, alt=True)
            dlg._on_char_hook(evt)
            assert evt.skipped is True
        assert saves == []

        # Enter normal no campo de linha única salva
        ev_enter = _FakeKeyEvent(wx.WXK_RETURN)
        dlg._on_char_hook(ev_enter)
        assert ev_enter.skipped is False
        assert len(saves) == 1

        # Ctrl+Enter em campo multilinha (sinopse) continua salvando
        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: dlg.txt_synopsis))
        ev_ctrl_enter = _FakeKeyEvent(wx.WXK_RETURN, ctrl=True)
        dlg._on_char_hook(ev_ctrl_enter)
        assert ev_ctrl_enter.skipped is False
        assert len(saves) == 2
    finally:
        dlg.Destroy()
        frame.Destroy()
