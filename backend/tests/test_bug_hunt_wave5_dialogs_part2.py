"""Testes TDD da Metade 2 do Bug B: guardas not alt / not ctrl em EVT_KEY_DOWN de 6 diálogos."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple
import pytest
import wx

from ui_wx.dialogs.command_palette_dialog import CommandPaletteDialog
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog, CycleDropdownItem
from ui_wx.dialogs.project_dialog_parts.open_project_dialog import OpenProjectDialog
from ui_wx.dialogs.voice_catalog.community_input_mixin import CommunityInputMixin
from ui_wx.dialogs.voice_catalog.design_tab_mixin import DesignTabMixin
from ui_wx.dialogs.voice_catalog.my_voices_input_mixin import MyVoicesInputMixin


class _FakeKeyEvent:
    def __init__(
        self,
        code: int,
        *,
        ctrl: bool = False,
        alt: bool = False,
        shift: bool = False,
        unicode_key: int = 0,
        repeat: bool = False,
        obj: Any = None,
    ) -> None:
        self._code = code
        self._ctrl = ctrl
        self._alt = alt
        self._shift = shift
        self._uni = unicode_key
        self._rep = repeat
        self._obj = obj
        self.skipped = False

    def GetKeyCode(self) -> int:
        return self._code

    def GetUnicodeKey(self) -> int:
        return self._uni

    def ControlDown(self) -> bool:
        return self._ctrl

    def AltDown(self) -> bool:
        return self._alt

    def ShiftDown(self) -> bool:
        return self._shift

    def IsAutoRepeat(self) -> bool:
        return self._rep

    def GetEventObject(self) -> Any:
        return self._obj

    def Skip(self, skip: bool = True) -> None:
        self.skipped = skip


class _FakeText:
    def __init__(self, value: str = "") -> None:
        self.value = value

    def GetValue(self) -> str:
        return self.value

    def SetValue(self, value: str) -> None:
        self.value = value


class _FakeTimer:
    def __init__(self, running: bool = False) -> None:
        self.running = running

    def IsRunning(self) -> bool:
        return self.running

    def Stop(self) -> None:
        self.running = False


class _FakeController:
    def __init__(self) -> None:
        self.project = SimpleNamespace(id="proj-1")
        self.announcements: List[str] = []
        self.focus_changes: List[Tuple[str, Optional[str]]] = []
        self.actions: List[Tuple[str, str, Dict[str, Any]]] = []
        self.projects_list: List[Dict[str, Any]] = [
            {"id": "proj-1", "title": "Projeto Um", "filename": "p1.json", "line_count": 3},
            {"id": "proj-2", "title": "Projeto Dois", "filename": "p2.json", "line_count": 5},
        ]

    def announce(self, text: str, *_a: Any, **_kw: Any) -> None:
        self.announcements.append(text)

    def record_focus_change(self, element_id: str, panel: Optional[str] = None) -> None:
        self.focus_changes.append((element_id, panel))

    def record_client_action(self, action: str, summary: str, payload: Dict[str, Any]) -> None:
        self.actions.append((action, summary, payload))

    def list_projects(self) -> List[Dict[str, Any]]:
        return list(self.projects_list)


class _DummyMyVoices(MyVoicesInputMixin):
    def __init__(self) -> None:
        self.my_voices = [{"voice_id": "v1"}, {"voice_id": "v2"}, {"voice_id": "v3"}]
        self.my_selected_idx = 1
        self.my_search_input = _FakeText("")
        self.my_list_ctrl = object()
        self._focused: Any = self.my_list_ctrl
        self.calls: List[str] = []

    def FindFocus(self) -> Any:
        return self._focused

    def _focus_my_list(self) -> None:
        self.calls.append("focus_list")

    def _select_my_row(self, idx: int) -> None:
        self.my_selected_idx = idx
        self.calls.append(f"select:{idx}")

    def _announce_my_voice(self, idx: int) -> None:
        self.calls.append(f"announce:{idx}")

    def _preview_my_voice(self) -> None:
        self.calls.append("preview")

    def _assign_my_voice(self, synthesize_now: bool = False) -> None:
        self.calls.append(f"assign:{synthesize_now}")

    def _append_my_voice_layer(self) -> None:
        self.calls.append("layer")

    def delete_selected_my_voice(self) -> None:
        self.calls.append("delete")

    def _announce_my_voice_details(self, idx: int) -> None:
        self.calls.append(f"details:{idx}")

    def _focus_search_input_for_active_tab(self, **_kw: Any) -> None:
        self.calls.append("focus_search")


class _DummyCommunity(CommunityInputMixin):
    def __init__(self) -> None:
        self.controller = _FakeController()
        self.comm_voices = [{"voice_id": "c1"}, {"voice_id": "c2"}, {"voice_id": "c3"}]
        self.comm_selected_idx = 1
        self.comm_has_more = True
        self.comm_page = 0
        self.comm_search_input = _FakeText("")
        self.comm_list_ctrl = object()
        self._comm_debounce_timer = _FakeTimer(False)
        self._focused: Any = self.comm_list_ctrl
        self.calls: List[str] = []

    def FindFocus(self) -> Any:
        return self._focused

    def _focus_comm_list(self) -> None:
        self.calls.append("focus_list")

    def _select_comm_row(self, idx: int) -> None:
        self.comm_selected_idx = idx
        self.calls.append(f"select:{idx}")

    def _announce_comm_voice(self, idx: int) -> None:
        self.calls.append(f"announce:{idx}")

    def _preview_comm_voice(self) -> None:
        self.calls.append("preview")

    def _add_comm_voice(self, as_layer: bool = False, synthesize_now: bool = False) -> None:
        self.calls.append(f"add:{as_layer}:{synthesize_now}")

    def next_comm_page_or_load_more(self) -> None:
        self.calls.append("next_page")

    def prev_comm_page_block(self) -> None:
        self.calls.append("prev_page")

    def load_more_comm_voices(self, announce_res: bool = True) -> None:
        self.calls.append(f"load_more:{announce_res}")

    def _search_comm_voices(self, announce_res: bool = True) -> None:
        self.calls.append(f"search:{announce_res}")

    def _announce_comm_voice_details(self, idx: int) -> None:
        self.calls.append(f"details:{idx}")

    def _format_comm_voice_lean(self, idx: int) -> str:
        return f"voz-{idx}"

    def _focus_search_input_for_active_tab(self, **_kw: Any) -> None:
        self.calls.append("focus_search")


class _DummyDesign(DesignTabMixin):
    def __init__(self) -> None:
        self.controller = _FakeController()
        self.design_takes = [
            {"generated_voice_id": "t1", "duration_secs": 2.0},
            {"generated_voice_id": "t2", "duration_secs": 2.5},
            {"generated_voice_id": "t3", "duration_secs": 3.0},
        ]
        self.design_selected_take_idx = 1
        self.design_name_input = _FakeText("Voz")
        self.calls: List[str] = []

    def _generate_design_takes(self) -> None:
        self.calls.append("generate")

    def _populate_design_takes(self) -> None:
        self.calls.append(f"populate:{self.design_selected_take_idx}")

    def _preview_design_take(self) -> None:
        self.calls.append("preview")

    def _save_design_take(self) -> None:
        self.calls.append("save")


@pytest.fixture(scope="module")
def wx_app():
    app = wx.App.Get() or wx.App(False)
    yield app


@pytest.fixture()
def parent_frame(wx_app):
    frame = wx.Frame(None, title="BugBPart2Host")
    try:
        yield frame
    finally:
        if frame:
            frame.Destroy()


# =====================================================================
# 1. MyVoicesInputMixin
# =====================================================================


def test_my_voices_skips_alt_and_ctrl_on_unintended_shortcuts() -> None:
    dlg = _DummyMyVoices()
    blocked_events = [
        _FakeKeyEvent(wx.WXK_DOWN, alt=True),
        _FakeKeyEvent(wx.WXK_UP, alt=True),
        _FakeKeyEvent(wx.WXK_PAGEDOWN, alt=True),
        _FakeKeyEvent(wx.WXK_PAGEUP, alt=True),
        _FakeKeyEvent(wx.WXK_DOWN, ctrl=True),
        _FakeKeyEvent(wx.WXK_UP, ctrl=True),
        _FakeKeyEvent(wx.WXK_PAGEDOWN, ctrl=True),
        _FakeKeyEvent(wx.WXK_PAGEUP, ctrl=True),
        _FakeKeyEvent(wx.WXK_HOME, alt=True),
        _FakeKeyEvent(wx.WXK_END, alt=True),
        _FakeKeyEvent(wx.WXK_HOME, ctrl=True),
        _FakeKeyEvent(wx.WXK_END, ctrl=True),
        _FakeKeyEvent(wx.WXK_LEFT, alt=True),
        _FakeKeyEvent(wx.WXK_RIGHT, alt=True),
        _FakeKeyEvent(wx.WXK_LEFT, ctrl=True),
        _FakeKeyEvent(wx.WXK_RIGHT, ctrl=True),
        _FakeKeyEvent(wx.WXK_SPACE, alt=True),
        _FakeKeyEvent(wx.WXK_RETURN, alt=True),
        _FakeKeyEvent(wx.WXK_NUMPAD_ENTER, alt=True),
    ]
    for ev in blocked_events:
        dlg._on_my_key_down(ev)
        assert ev.skipped is True, f"Esperava Skip para code={ev.GetKeyCode()} ctrl={ev.ControlDown()} alt={ev.AltDown()}"
    assert dlg.calls == []
    assert dlg.my_selected_idx == 1


def test_my_voices_preserves_normal_and_intentional_ctrl_shortcuts() -> None:
    dlg = _DummyMyVoices()
    dlg._on_my_key_down(_FakeKeyEvent(wx.WXK_DOWN))
    assert dlg.my_selected_idx == 2
    dlg._on_my_key_down(_FakeKeyEvent(wx.WXK_SPACE))
    dlg._on_my_key_down(_FakeKeyEvent(wx.WXK_RETURN))
    dlg._on_my_key_down(_FakeKeyEvent(wx.WXK_RETURN, ctrl=True))
    dlg._on_my_key_down(_FakeKeyEvent(wx.WXK_NUMPAD_ENTER, shift=True))
    assert "preview" in dlg.calls
    assert "assign:False" in dlg.calls
    assert "assign:True" in dlg.calls
    assert "layer" in dlg.calls

    # Ctrl+Space dentro do campo de busca com texto ainda faz preview intencional
    dlg.calls.clear()
    dlg._focused = dlg.my_search_input
    dlg.my_search_input.SetValue("voz")
    ev_ctrl_sp = _FakeKeyEvent(wx.WXK_SPACE, ctrl=True)
    dlg._on_my_key_down(ev_ctrl_sp)
    assert ev_ctrl_sp.skipped is False
    assert dlg.calls == ["preview"]


# =====================================================================
# 2. CommunityInputMixin
# =====================================================================


def test_community_skips_alt_and_unintended_ctrl_while_preserving_paging_and_ctrl_enter() -> None:
    dlg = _DummyCommunity()
    blocked_events = [
        _FakeKeyEvent(wx.WXK_DOWN, alt=True),
        _FakeKeyEvent(wx.WXK_UP, alt=True),
        _FakeKeyEvent(wx.WXK_DOWN, ctrl=True),
        _FakeKeyEvent(wx.WXK_UP, ctrl=True),
        _FakeKeyEvent(wx.WXK_HOME, alt=True),
        _FakeKeyEvent(wx.WXK_END, alt=True),
        _FakeKeyEvent(wx.WXK_HOME, ctrl=True),
        _FakeKeyEvent(wx.WXK_END, ctrl=True),
        _FakeKeyEvent(wx.WXK_LEFT, ctrl=True),
        _FakeKeyEvent(wx.WXK_RIGHT, ctrl=True),
        _FakeKeyEvent(wx.WXK_SPACE, alt=True),
        _FakeKeyEvent(wx.WXK_RETURN, alt=True),
        _FakeKeyEvent(wx.WXK_NUMPAD_ENTER, alt=True),
    ]
    for ev in blocked_events:
        dlg._on_comm_key_down(ev)
        assert ev.skipped is True, f"Esperava Skip para code={ev.GetKeyCode()} ctrl={ev.ControlDown()} alt={ev.AltDown()}"
    assert dlg.calls == []
    assert dlg.comm_selected_idx == 1

    # Atalhos intencionais preservados: Alt+PageDown, Ctrl+PageUp, Alt+Left, Ctrl+Enter, Space, Down
    dlg._on_comm_key_down(_FakeKeyEvent(wx.WXK_PAGEDOWN, alt=True))
    dlg._on_comm_key_down(_FakeKeyEvent(wx.WXK_PAGEUP, ctrl=True))
    dlg._on_comm_key_down(_FakeKeyEvent(wx.WXK_LEFT, alt=True))
    dlg._on_comm_key_down(_FakeKeyEvent(wx.WXK_RETURN, ctrl=True))
    dlg._on_comm_key_down(_FakeKeyEvent(wx.WXK_SPACE))
    dlg._on_comm_key_down(_FakeKeyEvent(wx.WXK_DOWN))
    assert dlg.calls[:5] == ["next_page", "prev_page", "prev_page", "add:False:True", "preview"]
    assert dlg.comm_selected_idx == 2


# =====================================================================
# 3. DesignTabMixin
# =====================================================================


def test_design_tab_skips_alt_and_ctrl_on_unintended_shortcuts(monkeypatch: pytest.MonkeyPatch) -> None:
    import ui_wx.dialogs.voice_catalog.design_tab_mixin as design_mod

    monkeypatch.setattr(design_mod, "safe_focus", lambda *_a, **_kw: None)
    dlg = _DummyDesign()

    # _on_design_key_down
    ev_alt_enter = _FakeKeyEvent(wx.WXK_RETURN, alt=True)
    ev_alt_num = _FakeKeyEvent(wx.WXK_NUMPAD_ENTER, alt=True)
    dlg._on_design_key_down(ev_alt_enter)
    dlg._on_design_key_down(ev_alt_num)
    assert ev_alt_enter.skipped is True
    assert ev_alt_num.skipped is True

    # _on_design_takes_key_down
    for ev in (
        _FakeKeyEvent(wx.WXK_DOWN, alt=True),
        _FakeKeyEvent(wx.WXK_UP, alt=True),
        _FakeKeyEvent(wx.WXK_HOME, alt=True),
        _FakeKeyEvent(wx.WXK_END, alt=True),
        _FakeKeyEvent(wx.WXK_DOWN, ctrl=True),
        _FakeKeyEvent(wx.WXK_UP, ctrl=True),
        _FakeKeyEvent(wx.WXK_SPACE, alt=True),
        _FakeKeyEvent(wx.WXK_RETURN, alt=True),
        _FakeKeyEvent(wx.WXK_NUMPAD_ENTER, alt=True),
    ):
        dlg._on_design_takes_key_down(ev)
        assert ev.skipped is True

    # _on_design_name_key_down
    ev_name_alt = _FakeKeyEvent(wx.WXK_RETURN, alt=True)
    dlg._on_design_name_key_down(ev_name_alt)
    assert ev_name_alt.skipped is True
    assert dlg.calls == []
    assert dlg.design_selected_take_idx == 1

    # Atalhos normais preservados
    dlg._on_design_key_down(_FakeKeyEvent(wx.WXK_RETURN))
    dlg._on_design_takes_key_down(_FakeKeyEvent(wx.WXK_DOWN))
    dlg._on_design_takes_key_down(_FakeKeyEvent(wx.WXK_SPACE))
    dlg._on_design_takes_key_down(_FakeKeyEvent(wx.WXK_RETURN))
    dlg._on_design_name_key_down(_FakeKeyEvent(wx.WXK_RETURN))
    assert "generate" in dlg.calls
    assert dlg.design_selected_take_idx == 2
    assert "preview" in dlg.calls
    assert "save" in dlg.calls


# =====================================================================
# 4. CommandPaletteDialog
# =====================================================================


def test_command_palette_skips_alt_and_ctrl_arrows_and_preserves_plain_arrows(
    parent_frame: wx.Frame, monkeypatch: pytest.MonkeyPatch
) -> None:
    import ui_wx.dialogs.command_palette_dialog as pal_mod

    monkeypatch.setattr(pal_mod, "schedule_safe_focus", lambda *_a, **_kw: None)
    ctrl = _FakeController()
    dlg = CommandPaletteDialog(parent_frame, ctrl)  # type: ignore[arg-type]
    try:
        start_idx = dlg.selected_idx
        for ev in (
            _FakeKeyEvent(wx.WXK_DOWN, alt=True),
            _FakeKeyEvent(wx.WXK_UP, alt=True),
            _FakeKeyEvent(wx.WXK_DOWN, ctrl=True),
            _FakeKeyEvent(wx.WXK_UP, ctrl=True),
        ):
            dlg._on_key_down(ev)
            assert ev.skipped is True
        for ev in (
            _FakeKeyEvent(wx.WXK_DOWN, alt=True),
            _FakeKeyEvent(wx.WXK_UP, alt=True),
            _FakeKeyEvent(wx.WXK_DOWN, ctrl=True),
            _FakeKeyEvent(wx.WXK_UP, ctrl=True),
        ):
            dlg._on_list_key_down(ev)
            assert ev.skipped is True
        assert dlg.selected_idx == start_idx

        ev_down = _FakeKeyEvent(wx.WXK_DOWN)
        dlg._on_key_down(ev_down)
        assert ev_down.skipped is False
        assert dlg.selected_idx == (start_idx + 1) % len(dlg.filtered)

        ev_up = _FakeKeyEvent(wx.WXK_UP)
        dlg._on_list_key_down(ev_up)
        assert ev_up.skipped is False
        assert dlg.selected_idx == start_idx
    finally:
        dlg.Destroy()


# =====================================================================
# 5. CycleDropdownDialog
# =====================================================================


def test_cycle_dropdown_skips_alt_and_ctrl_navigation_and_preserves_plain(
    parent_frame: wx.Frame, monkeypatch: pytest.MonkeyPatch
) -> None:
    import ui_wx.dialogs.cycle_dropdown_dialog as cyc_mod

    monkeypatch.setattr(cyc_mod, "schedule_safe_focus", lambda *_a, **_kw: None)
    ctrl = _FakeController()
    items = [CycleDropdownItem(id=str(i), label=f"Item {i}") for i in range(6)]
    dlg = CycleDropdownDialog(parent_frame, ctrl, "Opções", items, initial_selected_idx=1)  # type: ignore[arg-type]
    try:
        for code in (wx.WXK_DOWN, wx.WXK_UP, wx.WXK_PAGEDOWN, wx.WXK_PAGEUP):
            for kw in ({"alt": True}, {"ctrl": True}):
                ev = _FakeKeyEvent(code, **kw)
                dlg._on_key_down(ev)
                assert ev.skipped is True
        assert dlg.selected_idx == 1

        ev_down = _FakeKeyEvent(wx.WXK_DOWN)
        dlg._on_key_down(ev_down)
        assert ev_down.skipped is False
        assert dlg.selected_idx == 2
    finally:
        dlg.Destroy()


# =====================================================================
# 6. OpenProjectDialog
# =====================================================================


def test_open_project_dialog_skips_alt_and_ctrl_arrows_and_preserves_plain(
    parent_frame: wx.Frame, monkeypatch: pytest.MonkeyPatch
) -> None:
    import ui_wx.dialogs.project_dialog_parts.open_project_dialog as open_mod

    monkeypatch.setattr(open_mod, "schedule_focus", lambda *_a, **_kw: None)
    ctrl = _FakeController()
    dlg = OpenProjectDialog(parent_frame, ctrl)  # type: ignore[arg-type]
    try:
        assert dlg.selected_idx == 0
        for code in (wx.WXK_DOWN, wx.WXK_UP):
            for kw in ({"alt": True}, {"ctrl": True}):
                ev = _FakeKeyEvent(code, **kw)
                dlg._on_key_down(ev)
                assert ev.skipped is True
        assert dlg.selected_idx == 0

        ev_down = _FakeKeyEvent(wx.WXK_DOWN)
        dlg._on_key_down(ev_down)
        assert ev_down.skipped is False
        assert dlg.selected_idx == 1
    finally:
        dlg.Destroy()
