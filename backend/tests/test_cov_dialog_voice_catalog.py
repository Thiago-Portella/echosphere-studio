"""Testes unitários de cobertura para os módulos de ui_wx/dialogs/voice_catalog/."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional, Tuple
import wx

import backend.main as bm
import ui_wx.dialogs.voice_catalog.community_paging_mixin as paging_mod
import ui_wx.dialogs.voice_catalog.community_search_mixin as search_mod
import ui_wx.dialogs.voice_catalog.design_tab_mixin as design_mod
import ui_wx.dialogs.voice_catalog.facade_bridge as bridge_mod
import ui_wx.dialogs.voice_catalog.filter_dropdown_mixin as filter_mod
import ui_wx.dialogs.voice_catalog.global_shortcuts as shortcuts_mod
import ui_wx.dialogs.voice_catalog.post_assign_mixin as post_mod
from ui_wx.dialogs.voice_catalog.catalog_defaults import (
    DEFAULT_COMMUNITY_VOICES,
    DEFAULT_DESIGN_SAMPLE_TEXT,
    DESIGN_AGE_OPTIONS,
    DESIGN_GENDER_OPTIONS,
)
from ui_wx.dialogs.voice_catalog.community_input_mixin import CommunityInputMixin
from ui_wx.dialogs.voice_catalog.community_list_mixin import CommunityListMixin
from ui_wx.dialogs.voice_catalog.community_paging_mixin import CommunityPagingMixin
from ui_wx.dialogs.voice_catalog.community_search_mixin import CommunitySearchMixin
from ui_wx.dialogs.voice_catalog.design_tab_mixin import DesignTabMixin
from ui_wx.dialogs.voice_catalog.filter_dropdown_mixin import FilterDropdownMixin
from ui_wx.dialogs.voice_catalog.my_voices_input_mixin import MyVoicesInputMixin
from ui_wx.dialogs.voice_catalog.my_voices_mixin import MyVoicesMixin
from ui_wx.dialogs.voice_catalog.post_assign_mixin import PostAssignMixin
from ui_wx.dialogs.voice_catalog.voice_label_policy import (
    _format_age_pt,
    _format_gender_pt,
    _format_origin_short_pt,
    ensure_min_design_sample_length,
)


class _FakeController:
    def __init__(self) -> None:
        self.announcements: List[str] = []
        self.actions: List[Tuple[str, str, Dict[str, Any]]] = []
        self.focus_changes: List[Tuple[str, str]] = []
        self.silenced: int = 0
        self.state_notified: int = 0
        self.catalogs_refreshed: int = 0
        self.enqueued_jobs: List[List[Any]] = []
        self.voice_catalog_items: List[Dict[str, Any]] = []
        self.project: Any = SimpleNamespace(acts=[])

    def announce(self, text: str) -> None:
        self.announcements.append(text)

    def record_client_action(self, action_type: str, summary: str, payload: Dict[str, Any]) -> None:
        self.actions.append((action_type, summary, payload))

    def record_focus_change(self, element_id: str, panel: str) -> None:
        self.focus_changes.append((element_id, panel))

    def silence_announcer(self) -> None:
        self.silenced += 1

    def _notify_state_change(self) -> None:
        self.state_notified += 1

    def refresh_catalogs(self) -> None:
        self.catalogs_refreshed += 1

    def enqueue_generation(self, jobs: List[Any]) -> None:
        self.enqueued_jobs.append(list(jobs))


class _FakeButton:
    def __init__(self) -> None:
        self.label: str = ""
        self.enabled: bool = False

    def SetLabel(self, text: str) -> None:
        self.label = text

    def Enable(self, flag: bool = True) -> None:
        self.enabled = flag


class _FakeTextCtrl:
    def __init__(self, value: str = "") -> None:
        self.value = value
        self.change_calls: List[str] = []

    def GetValue(self) -> str:
        return self.value

    def SetValue(self, value: str) -> None:
        self.value = value

    def ChangeValue(self, value: str) -> None:
        self.value = value
        self.change_calls.append(value)


class _FakeChoice:
    def __init__(self, selection: int = 0) -> None:
        self.selection = selection

    def SetSelection(self, idx: int) -> None:
        self.selection = idx

    def GetSelection(self) -> int:
        return self.selection


class _FakeTimer:
    def __init__(self) -> None:
        self.running = False
        self.started_ms: List[int] = []
        self.stopped = 0

    def IsRunning(self) -> bool:
        return self.running

    def StartOnce(self, ms: int) -> None:
        self.running = True
        self.started_ms.append(ms)

    def Stop(self) -> None:
        self.running = False
        self.stopped += 1


class _FakeListCtrl:
    def __init__(self) -> None:
        self.rows: List[Dict[int, str]] = []
        self.states: Dict[int, int] = {}
        self.ensured: List[int] = []
        self.frozen = 0
        self.thawed = 0

    def Freeze(self) -> None:
        self.frozen += 1

    def Thaw(self) -> None:
        self.thawed += 1

    def GetItemCount(self) -> int:
        return len(self.rows)

    def DeleteAllItems(self) -> None:
        self.rows.clear()
        self.states.clear()

    def InsertItem(self, idx: int, label: str) -> int:
        self.rows.insert(idx, {0: label})
        return idx

    def SetItem(self, row: int, col: int, text: str) -> None:
        self.rows[row][col] = text

    def SetItemState(self, row: int, state: int, _mask: int) -> None:
        self.states[row] = state

    def EnsureVisible(self, row: int) -> None:
        self.ensured.append(row)


class _FakeNotebook:
    def __init__(self) -> None:
        self.selection = 0

    def SetSelection(self, idx: int) -> None:
        self.selection = idx


class _FakeKeyEvent:
    def __init__(
        self,
        key_code: int,
        unicode_key: int = 0,
        ctrl: bool = False,
        alt: bool = False,
        shift: bool = False,
        auto_repeat: bool = False,
    ) -> None:
        self._code = key_code
        self._uni = unicode_key
        self._ctrl = ctrl
        self._alt = alt
        self._shift = shift
        self._rep = auto_repeat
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

    def Skip(self) -> None:
        self.skipped = True


class _FakeMenu:
    def __init__(self) -> None:
        self.items: List[Tuple[int, str]] = []
        self.separators = 0
        self.destroyed = False
        self._next_id = 100

    def Append(self, _wx_id: int, label: str) -> int:
        item_id = self._next_id
        self._next_id += 1
        self.items.append((item_id, label))
        return item_id

    def AppendSeparator(self) -> None:
        self.separators += 1

    def Destroy(self) -> None:
        self.destroyed = True


class _FakeCatalogDialog(
    CommunityPagingMixin,
    CommunityInputMixin,
    CommunitySearchMixin,
    CommunityListMixin,
    FilterDropdownMixin,
    MyVoicesInputMixin,
    MyVoicesMixin,
    DesignTabMixin,
    PostAssignMixin,
):
    """Dublê completo que compõe os mixins reais sem criar janelas Win32."""

    def __init__(self, alive: bool = True) -> None:
        self._alive = alive
        self._shown = False
        self._modal = False
        self._focused: Any = None
        self._active_tab = "COMMUNITY"
        self.controller = _FakeController()
        self.target_speaker = "MARCOS"
        self.target_line_id: Optional[str] = "line-1"
        self.current_voice_id: str = "v-2"
        self.notebook = _FakeNotebook()

        self.btn_comm_load_more: Optional[_FakeButton] = _FakeButton()
        self.comm_voices: List[Dict[str, Any]] = []
        self.comm_selected_idx = 0
        self.comm_page = 0
        self.comm_page_size = 3
        self.comm_has_more = True
        self.comm_total_count = 0
        self._comm_loading_more = False
        self._comm_debounce_timer = _FakeTimer()
        self.comm_search_input = _FakeTextCtrl("")
        self.comm_list_ctrl = _FakeListCtrl()
        self.comm_gender_idx = 0
        self.comm_age_idx = 0
        self.comm_lang_idx = 0
        self.comm_cat_idx = 0
        self.comm_sort_idx = 0
        self.comm_gender_choice = _FakeChoice(0)
        self.comm_age_choice = _FakeChoice(0)
        self.comm_lang_choice = _FakeChoice(0)
        self.comm_cat_choice = _FakeChoice(0)
        self.comm_sort_choice = _FakeChoice(0)

        self.my_voices: List[Dict[str, Any]] = []
        self.my_selected_idx = 0
        self.my_search_input = _FakeTextCtrl("")
        self.my_list_ctrl = _FakeListCtrl()
        self.my_gender_idx = 0
        self.my_age_idx = 0
        self.my_lang_idx = 1
        self.my_cat_idx = 0
        self.my_sort_idx = 0
        self.my_gender_choice = _FakeChoice(0)
        self.my_age_choice = _FakeChoice(0)
        self.my_cat_choice = _FakeChoice(0)
        self.my_sort_choice = _FakeChoice(0)

        self.design_prompt_input = _FakeTextCtrl("")
        self.design_sample_input = _FakeTextCtrl("")
        self.design_name_input = _FakeTextCtrl("")
        self.design_gender_idx = 0
        self.design_age_idx = 0
        self.design_gender_choice = _FakeChoice(0)
        self.design_age_choice = _FakeChoice(0)
        self.design_takes: List[Dict[str, Any]] = []
        self.design_selected_take_idx = 0
        self.design_takes_list = _FakeListCtrl()

        self._suppress_search_text_event = False
        self.focus_comm_calls = 0
        self.focus_my_calls = 0
        self.focus_search_calls: List[Tuple[Optional[str], bool]] = []
        self.closed_calls: List[bool] = []
        self.bound_menu_handlers: Dict[int, Callable[[Any], None]] = {}
        self.popup_menus: List[_FakeMenu] = []

    def __bool__(self) -> bool:
        return self._alive

    def IsShown(self) -> bool:
        return self._shown

    def IsModal(self) -> bool:
        return self._modal

    def FindFocus(self) -> Any:
        return self._focused

    def _active_tab_code(self) -> str:
        return self._active_tab

    def _focus_comm_list(self) -> None:
        self.focus_comm_calls += 1
        self._focused = self.comm_list_ctrl

    def _focus_my_list(self) -> None:
        self.focus_my_calls += 1
        self._focused = self.my_list_ctrl

    def _focus_search_input_for_active_tab(
        self, initial_text: Optional[str] = None, announce: bool = True
    ) -> None:
        self.focus_search_calls.append((initial_text, announce))

    def _close_dialog(self, silent: bool = False) -> None:
        self.closed_calls.append(silent)

    def Bind(self, _event_type: Any, handler: Callable[[Any], None], item_id: int) -> None:
        self.bound_menu_handlers[item_id] = handler

    def PopupMenu(self, menu: _FakeMenu) -> None:
        self.popup_menus.append(menu)


def _sample_comm_voice(idx: int, favorited: bool = False) -> Dict[str, Any]:
    return {
        "voice_id": f"comm-{idx}",
        "name": f"Voz Comunidade {idx}",
        "public_owner_id": f"owner-{idx}",
        "gender": "male" if idx % 2 == 0 else "female",
        "age": "young" if idx % 2 == 0 else "old",
        "language": "pt",
        "accent": "Brasileiro",
        "description": f"Descrição detalhada da voz {idx}",
        "preview_url": f"https://example.invalid/comm-{idx}.mp3",
        "is_favorited": favorited,
    }


def _sample_my_voice(idx: int, favorited: bool = False) -> Dict[str, Any]:
    return {
        "voice_id": f"v-{idx}",
        "voice_name": f"Narrador {idx} (Estúdio)",
        "public_owner_id": f"pub-{idx}",
        "gender": "female" if idx % 2 == 0 else "male",
        "age": "middle_aged",
        "category": "generated" if idx % 2 == 0 else "premade",
        "accent": "Paulista",
        "use_case": "Narração",
        "description": f"Timbre limpo {idx}",
        "is_favorited": favorited,
    }


# ---------------------------------------------------------------------------
# 1. CommunityPagingMixin
# ---------------------------------------------------------------------------


def test_community_paging_update_ui_and_guards() -> None:
    dlg = _FakeCatalogDialog()
    dlg.btn_comm_load_more = None
    dlg._update_comm_pagination_ui()

    dlg.btn_comm_load_more = _FakeButton()
    dlg.comm_voices = [_sample_comm_voice(1), _sample_comm_voice(2)]
    dlg.comm_has_more = True
    dlg.comm_page = 1
    dlg._update_comm_pagination_ui()
    assert "+3" in dlg.btn_comm_load_more.label
    assert "Pág. 2" in dlg.btn_comm_load_more.label
    assert dlg.btn_comm_load_more.enabled is True

    dlg.comm_has_more = False
    dlg._update_comm_pagination_ui()
    assert dlg.btn_comm_load_more.label == "Fim da Lista (2 vozes)"

    dlg._comm_loading_more = True
    assert dlg.load_more_comm_voices() is False

    dlg._comm_loading_more = False
    assert dlg.load_more_comm_voices(announce_res=True) is False
    assert any("Fim da lista da Comunidade" in m for m in dlg.controller.announcements)
    assert dlg.controller.actions[-1][0] == "COMMUNITY_VOICES_PAGE_END"


def test_community_paging_load_more_sync_dedup_and_multipage_retry(monkeypatch) -> None:
    dlg = _FakeCatalogDialog()
    dlg.comm_voices = [_sample_comm_voice(1), _sample_comm_voice(2)]
    dlg.comm_has_more = True
    dlg.comm_page = 0
    calls: List[int] = []

    def _fake_get_comm(**kwargs: Any) -> Dict[str, Any]:
        p = int(kwargs["page"])
        calls.append(p)
        if p == 1:
            return {"items": [_sample_comm_voice(1), _sample_comm_voice(2)], "has_more": True, "page": 1, "total_count": 10}
        return {"voices": [_sample_comm_voice(3), _sample_comm_voice(4)], "has_more": True, "page": 2, "total_count": 10}

    monkeypatch.setattr(bm, "get_community_voices", _fake_get_comm)

    ok = dlg.load_more_comm_voices(announce_res=True, sync=True)
    assert ok is True
    assert calls == [1, 2]
    assert [v["voice_id"] for v in dlg.comm_voices] == ["comm-1", "comm-2", "comm-3", "comm-4"]
    assert dlg.comm_selected_idx == 2
    assert dlg.comm_page == 2
    assert dlg.comm_total_count == 10
    assert dlg.focus_comm_calls == 1
    assert dlg.controller.actions[-1][0] == "COMMUNITY_VOICES_LOAD_MORE"
    assert any("Carregadas mais 2 vozes" in m for m in dlg.controller.announcements)


def test_community_paging_load_more_sync_error_and_empty_end(monkeypatch) -> None:
    dlg = _FakeCatalogDialog()
    dlg.comm_voices = [_sample_comm_voice(1)]
    dlg.comm_has_more = True

    def _boom(**_kwargs: Any) -> Dict[str, Any]:
        raise RuntimeError("offline")

    monkeypatch.setattr(bm, "get_community_voices", _boom)

    ok = dlg.load_more_comm_voices(announce_res=True, sync=True)
    assert ok is False
    assert dlg.comm_has_more is False
    assert dlg._comm_loading_more is False
    assert dlg.controller.actions[-1][0] == "COMMUNITY_VOICES_PAGE_END"
    assert any("não há mais páginas" in m for m in dlg.controller.announcements)


def test_community_paging_load_more_async_worker_and_dead_dialog(monkeypatch) -> None:
    dlg = _FakeCatalogDialog()
    dlg._shown = True
    dlg.comm_voices = [_sample_comm_voice(1)]
    dlg.comm_has_more = True
    pending: List[Callable[[], None]] = []

    class _SyncThread:
        def __init__(self, target: Callable[[], None], daemon: bool = True) -> None:
            self._target = target

        def start(self) -> None:
            self._target()

    monkeypatch.setattr(paging_mod.threading, "Thread", _SyncThread)
    monkeypatch.setattr(paging_mod.wx, "CallAfter", lambda fn: pending.append(fn))
    monkeypatch.setattr(
        bm,
        "get_community_voices",
        lambda **_kw: {"items": [_sample_comm_voice(2)], "has_more": False, "page": 1, "total_count": 2},
    )

    started = dlg.load_more_comm_voices(announce_res=True, sync=None)
    assert started is True
    assert any("Carregando página 2" in m for m in dlg.controller.announcements)
    assert len(pending) == 1
    pending.pop(0)()
    assert len(dlg.comm_voices) == 2
    assert dlg.comm_has_more is False

    # Cenário de erro no worker + diálogo destruído antes do callback
    dlg2 = _FakeCatalogDialog(alive=True)
    dlg2._shown = True
    dlg2.comm_voices = [_sample_comm_voice(1)]
    dlg2.comm_has_more = True
    monkeypatch.setattr(bm, "get_community_voices", lambda **_kw: (_ for _ in ()).throw(RuntimeError("boom")))
    assert dlg2.load_more_comm_voices(announce_res=False, sync=False) is True
    dlg2._alive = False
    pending.pop(0)()
    assert dlg2._comm_loading_more is False


def test_community_paging_next_and_prev_blocks(monkeypatch) -> None:
    dlg = _FakeCatalogDialog()
    dlg.comm_page_size = 2
    dlg.comm_voices = [_sample_comm_voice(i) for i in range(4)]
    dlg.comm_selected_idx = 0

    assert dlg.next_comm_page_or_load_more(sync=True) is True
    assert dlg.comm_selected_idx == 2
    assert dlg.controller.actions[-1][0] == "COMMUNITY_VOICES_NEXT_BLOCK"

    assert dlg.prev_comm_page_block() is True
    assert dlg.comm_selected_idx == 0
    assert dlg.controller.actions[-1][0] == "COMMUNITY_VOICES_PREV_BLOCK"

    # Já no primeiro bloco -> anuncia início da lista e retorna False
    assert dlg.prev_comm_page_block() is False
    assert any("Primeira página" in m for m in dlg.controller.announcements)

    # Sem vozes no prev_comm_page_block
    dlg_empty = _FakeCatalogDialog()
    assert dlg_empty.prev_comm_page_block() is False
    assert any("Nenhuma voz encontrada na Comunidade" in m for m in dlg_empty.controller.announcements)

    # Último bloco chama load_more_comm_voices
    dlg.comm_selected_idx = 2
    dlg.comm_has_more = True
    monkeypatch.setattr(
        bm,
        "get_community_voices",
        lambda **_kw: {"items": [_sample_comm_voice(5)], "has_more": False, "page": 2, "total_count": 5},
    )
    assert dlg.next_comm_page_or_load_more(sync=True) is True
    assert dlg.comm_selected_idx == 4


# ---------------------------------------------------------------------------
# 2. CommunityInputMixin
# ---------------------------------------------------------------------------


def test_community_input_context_menu_binds_all_actions(monkeypatch) -> None:
    dlg = _FakeCatalogDialog()
    monkeypatch.setattr(wx, "Menu", _FakeMenu)
    called: List[str] = []
    monkeypatch.setattr(dlg, "_preview_comm_voice", lambda: called.append("preview"))
    monkeypatch.setattr(dlg, "_announce_comm_voice_details", lambda idx: called.append(f"details:{idx}"))
    monkeypatch.setattr(dlg, "toggle_active_tab_favorite", lambda: called.append("fav"))
    monkeypatch.setattr(
        dlg, "_add_comm_voice", lambda as_layer=False, synthesize_now=False: called.append(f"add:{as_layer}:{synthesize_now}")
    )
    monkeypatch.setattr(dlg, "next_comm_page_or_load_more", lambda: called.append("more"))
    monkeypatch.setattr(dlg, "prev_comm_page_block", lambda: called.append("prev"))
    monkeypatch.setattr(dlg, "open_quick_filter_dialog", lambda: called.append("filt"))
    monkeypatch.setattr(dlg, "cycle_active_tab_sort", lambda step=1: called.append(f"sort:{step}"))
    monkeypatch.setattr(dlg, "reset_active_tab_filters", lambda: called.append("clear"))
    monkeypatch.setattr(dlg, "_focus_search_input_for_active_tab", lambda: called.append("search"))

    dlg._on_comm_context_menu(None)
    assert len(dlg.popup_menus) == 1
    assert dlg.popup_menus[0].destroyed is True
    assert len(dlg.bound_menu_handlers) == 12
    for handler in dlg.bound_menu_handlers.values():
        handler(None)
    assert called == [
        "preview",
        "details:0",
        "fav",
        "add:False:False",
        "add:False:True",
        "add:True:False",
        "more",
        "prev",
        "filt",
        "sort:1",
        "clear",
        "search",
    ]


def test_community_input_key_down_navigation_paging_and_actions(monkeypatch) -> None:
    dlg = _FakeCatalogDialog()
    dlg.comm_voices = [_sample_comm_voice(i) for i in range(3)]
    dlg._populate_comm_list()
    events_log: List[str] = []

    monkeypatch.setattr(dlg, "next_comm_page_or_load_more", lambda: events_log.append("next_page"))
    monkeypatch.setattr(dlg, "prev_comm_page_block", lambda: events_log.append("prev_page"))
    monkeypatch.setattr(dlg, "load_more_comm_voices", lambda announce_res=True: events_log.append(f"load_more:{announce_res}"))
    monkeypatch.setattr(dlg, "_preview_comm_voice", lambda: events_log.append("preview"))
    monkeypatch.setattr(dlg, "_announce_comm_voice_details", lambda idx: events_log.append(f"details:{idx}"))
    monkeypatch.setattr(dlg, "_search_comm_voices", lambda announce_res=True: events_log.append(f"search:{announce_res}"))
    monkeypatch.setattr(
        dlg, "_add_comm_voice", lambda as_layer=False, synthesize_now=False: events_log.append(f"add:{as_layer}:{synthesize_now}")
    )

    # Atalhos de paginação (F6, Shift+F6, Alt+PageDown/Up, Alt+Left/Right/M) e auto-repeat ignorado
    dlg._on_comm_key_down(_FakeKeyEvent(wx.WXK_F6))
    dlg._on_comm_key_down(_FakeKeyEvent(wx.WXK_F6, shift=True))
    dlg._on_comm_key_down(_FakeKeyEvent(wx.WXK_F6, auto_repeat=True))
    dlg._on_comm_key_down(_FakeKeyEvent(wx.WXK_PAGEDOWN, alt=True))
    dlg._on_comm_key_down(_FakeKeyEvent(wx.WXK_PAGEUP, ctrl=True))
    dlg._on_comm_key_down(_FakeKeyEvent(wx.WXK_LEFT, alt=True))
    dlg._on_comm_key_down(_FakeKeyEvent(ord("M"), alt=True))
    assert events_log == ["next_page", "prev_page", "next_page", "prev_page", "prev_page", "next_page"]

    # Navegação a partir do campo de busca move foco para a lista
    dlg._focused = dlg.comm_search_input
    dlg._on_comm_key_down(_FakeKeyEvent(wx.WXK_DOWN))
    assert dlg.focus_comm_calls == 1
    assert dlg.comm_selected_idx == 1

    # Fim da lista com comm_has_more=True dispara load_more
    dlg.comm_selected_idx = 2
    dlg.comm_has_more = True
    dlg._on_comm_key_down(_FakeKeyEvent(wx.WXK_DOWN))
    assert "load_more:True" in events_log

    # Fim da lista com auto_repeat não recarrega
    prev_len = len(events_log)
    dlg._on_comm_key_down(_FakeKeyEvent(wx.WXK_DOWN, auto_repeat=True))
    assert len(events_log) == prev_len

    # Fim da lista com comm_has_more=False anuncia fim e grava telemetria
    dlg.comm_has_more = False
    dlg._on_comm_key_down(_FakeKeyEvent(wx.WXK_PAGEDOWN))
    assert dlg.controller.actions[-1][0] == "COMMUNITY_VOICES_PAGE_END"

    # Home / End / Left / Right fora da busca
    dlg._focused = dlg.comm_list_ctrl
    dlg._on_comm_key_down(_FakeKeyEvent(wx.WXK_HOME))
    assert dlg.comm_selected_idx == 0
    dlg._on_comm_key_down(_FakeKeyEvent(wx.WXK_END))
    assert dlg.comm_selected_idx == 2
    dlg._on_comm_key_down(_FakeKeyEvent(wx.WXK_LEFT))
    assert "Voz Comunidade 2" in dlg.controller.announcements[-1]

    # Espaço na busca com texto faz Skip; fora da busca faz preview
    dlg._focused = dlg.comm_search_input
    dlg.comm_search_input.SetValue("mago")
    ev_space_search = _FakeKeyEvent(wx.WXK_SPACE)
    dlg._on_comm_key_down(ev_space_search)
    assert ev_space_search.skipped is True

    dlg._focused = dlg.comm_list_ctrl
    dlg._on_comm_key_down(_FakeKeyEvent(wx.WXK_SPACE))
    assert "preview" in events_log

    # H e Alt+H leem detalhes
    dlg._on_comm_key_down(_FakeKeyEvent(ord("H")))
    dlg._focused = dlg.comm_search_input
    dlg._on_comm_key_down(_FakeKeyEvent(ord("h"), alt=True))
    assert events_log.count("details:2") == 2

    # Enter na busca com timer ativo interrompe timer e executa busca imediata
    dlg._comm_debounce_timer.StartOnce(300)
    dlg._on_comm_key_down(_FakeKeyEvent(wx.WXK_RETURN))
    assert dlg._comm_debounce_timer.running is False
    assert "search:True" in events_log

    # Enter com Shift/Ctrl adiciona voz
    dlg._on_comm_key_down(_FakeKeyEvent(wx.WXK_NUMPAD_ENTER, shift=True, ctrl=True))
    assert "add:True:True" in events_log

    # Backspace e type-ahead fora da busca encaminham para campo de busca
    dlg._focused = dlg.comm_list_ctrl
    dlg.comm_search_input.SetValue("abc")
    dlg._on_comm_key_down(_FakeKeyEvent(wx.WXK_BACK))
    dlg._on_comm_key_down(_FakeKeyEvent(ord("Z"), unicode_key=ord("Z"), shift=True))
    dlg._on_comm_key_down(_FakeKeyEvent(ord("k"), unicode_key=ord("k")))
    assert dlg.focus_search_calls == [("ab", False), ("abcZ", False), ("abck", False)]

    # Lista vazia em setas e Home
    dlg.comm_voices = []
    dlg._on_comm_key_down(_FakeKeyEvent(wx.WXK_DOWN))
    dlg._on_comm_key_down(_FakeKeyEvent(wx.WXK_HOME))
    assert dlg.controller.announcements[-1].startswith("Nenhuma voz encontrada")

    # Tecla não tratada chama Skip
    ev_other = _FakeKeyEvent(wx.WXK_F12)
    dlg._on_comm_key_down(ev_other)
    assert ev_other.skipped is True


# ---------------------------------------------------------------------------
# 3. FilterDropdownMixin
# ---------------------------------------------------------------------------


def test_filter_dropdown_quick_filters_reset_sort_and_dropdowns(monkeypatch) -> None:
    dlg = _FakeCatalogDialog()
    dlg.my_voices = [_sample_my_voice(1)]
    dlg.comm_voices = [_sample_comm_voice(1)]
    search_calls: List[str] = []

    monkeypatch.setattr(
        dlg,
        "_search_my_voices",
        lambda q="", refresh=False, announce_res=False, preserve_current_voice=False: search_calls.append(
            f"my:{q}:{announce_res}:{preserve_current_voice}"
        ),
    )
    monkeypatch.setattr(
        dlg,
        "_search_comm_voices",
        lambda announce_res=False: search_calls.append(f"comm:{announce_res}"),
    )

    class _FakeVoiceFilterDialog:
        def __init__(self, _parent: Any, **kwargs: Any) -> None:
            self.kwargs = kwargs
            self.destroyed = False

        def ShowModal(self) -> int:
            self.kwargs["on_apply"](1, 1, 0, 1, 1)
            return wx.ID_OK

        def Destroy(self) -> None:
            self.destroyed = True

    monkeypatch.setattr(filter_mod, "VoiceFilterDialog", _FakeVoiceFilterDialog)

    # Filtros rápidos em MY_VOICES e COMMUNITY
    dlg._active_tab = "MY_VOICES"
    dlg.open_quick_filter_dialog()
    assert (dlg.my_gender_idx, dlg.my_age_idx, dlg.my_lang_idx, dlg.my_cat_idx, dlg.my_sort_idx) == (1, 1, 0, 1, 1)
    assert dlg.controller.actions[-1][0] == "VOICE_FILTERS_APPLIED"

    dlg._active_tab = "COMMUNITY"
    dlg._comm_debounce_timer.StartOnce(300)
    dlg.open_quick_filter_dialog()
    assert dlg._comm_debounce_timer.running is False
    assert (dlg.comm_gender_idx, dlg.comm_age_idx, dlg.comm_lang_idx, dlg.comm_cat_idx, dlg.comm_sort_idx) == (1, 1, 0, 1, 1)

    # Reset de filtros nas duas abas
    dlg._active_tab = "MY_VOICES"
    dlg.my_search_input.SetValue("teste")
    dlg.reset_active_tab_filters()
    assert dlg.my_gender_idx == 0 and dlg.my_lang_idx == 1
    assert dlg.my_search_input.GetValue() == ""
    assert dlg.controller.actions[-1][0] == "VOICE_FILTERS_RESET"

    dlg._active_tab = "COMMUNITY"
    dlg.comm_search_input.SetValue("mago")
    dlg.reset_active_tab_filters()
    assert dlg.comm_gender_idx == 0 and dlg.comm_lang_idx == 0
    assert dlg.comm_search_input.GetValue() == ""
    assert any("Português Brasil" in m for m in dlg.controller.announcements)

    # Ciclagem de ordenação bidirecional
    dlg._active_tab = "MY_VOICES"
    dlg.cycle_active_tab_sort(step=1)
    assert dlg.my_sort_idx == 1
    assert dlg.controller.actions[-1][0] == "VOICE_SORT_CHANGED"

    dlg._active_tab = "COMMUNITY"
    dlg.cycle_active_tab_sort(step=-1)
    assert dlg.comm_sort_idx >= 1
    assert any("Ordenação na Comunidade" in m for m in dlg.controller.announcements)

    # Dropdowns Ctrl+Tecla (sort, gênero, categoria, design gênero/idade)
    picked_titles: List[str] = []

    class _FakeDropdown:
        def __init__(self, _parent: Any, **kwargs: Any) -> None:
            self.kwargs = kwargs
            picked_titles.append(kwargs["title"])

        def ShowModal(self) -> int:
            items = self.kwargs["items"]
            target = items[1] if len(items) > 1 else items[0]
            self.kwargs["on_select"](target)
            return wx.ID_OK

        def Destroy(self) -> None:
            pass

    monkeypatch.setattr(filter_mod, "get_cycle_dropdown_dialog_cls", lambda: _FakeDropdown)
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: None))

    dlg._active_tab = "MY_VOICES"
    dlg.open_sort_dropdown()
    dlg._open_gender_dropdown_my()
    dlg._open_cat_dropdown_my()
    assert dlg.my_sort_idx == 1 and dlg.my_gender_idx == 1 and dlg.my_cat_idx == 1

    dlg._active_tab = "COMMUNITY"
    dlg.open_sort_dropdown()
    dlg._open_gender_dropdown_comm()
    dlg._open_cat_dropdown_comm()
    assert dlg.comm_sort_idx == 1 and dlg.comm_gender_idx == 1 and dlg.comm_cat_idx == 1

    dlg._open_gender_dropdown_design()
    dlg._open_age_dropdown_design()
    assert dlg.design_gender_idx == 1 and dlg.design_age_idx == 1
    assert any(DESIGN_GENDER_OPTIONS[1]["label"] in m for m in dlg.controller.announcements)
    assert any(DESIGN_AGE_OPTIONS[1]["label"] in m for m in dlg.controller.announcements)
    assert len(picked_titles) == 8


# ---------------------------------------------------------------------------
# 4. MyVoicesInputMixin
# ---------------------------------------------------------------------------


def test_my_voices_input_context_menu_and_keys(monkeypatch) -> None:
    dlg = _FakeCatalogDialog()
    dlg.my_voices = [_sample_my_voice(i) for i in range(4)]
    dlg._populate_my_list()
    monkeypatch.setattr(wx, "Menu", _FakeMenu)

    called: List[str] = []
    monkeypatch.setattr(dlg, "_preview_my_voice", lambda: called.append("preview"))
    monkeypatch.setattr(dlg, "_announce_my_voice_details", lambda idx: called.append(f"details:{idx}"))
    monkeypatch.setattr(dlg, "toggle_active_tab_favorite", lambda: called.append("fav"))
    monkeypatch.setattr(dlg, "delete_selected_my_voice", lambda: called.append("del"))
    monkeypatch.setattr(dlg, "_assign_my_voice", lambda synthesize_now=False: called.append(f"assign:{synthesize_now}"))
    monkeypatch.setattr(dlg, "_append_my_voice_layer", lambda: called.append("layer"))
    monkeypatch.setattr(dlg, "open_quick_filter_dialog", lambda: called.append("filt"))
    monkeypatch.setattr(dlg, "cycle_active_tab_sort", lambda step=1: called.append(f"sort:{step}"))
    monkeypatch.setattr(dlg, "reset_active_tab_filters", lambda: called.append("clear"))
    monkeypatch.setattr(dlg, "_focus_search_input_for_active_tab", lambda initial_text=None, announce=True: called.append(f"search:{initial_text}:{announce}"))

    dlg._on_my_context_menu(None)
    assert len(dlg.bound_menu_handlers) == 11
    for h in dlg.bound_menu_handlers.values():
        h(None)
    assert called[:7] == ["preview", "details:0", "fav", "del", "assign:False", "assign:True", "layer"]

    called.clear()
    dlg._focused = dlg.my_list_ctrl
    dlg._on_my_key_down(_FakeKeyEvent(wx.WXK_DELETE))
    dlg._on_my_key_down(_FakeKeyEvent(wx.WXK_DELETE, auto_repeat=True))
    assert called == ["del"]

    # Navegação a partir do campo de busca move foco para lista
    dlg._focused = dlg.my_search_input
    dlg._on_my_key_down(_FakeKeyEvent(wx.WXK_PAGEDOWN))
    assert dlg.focus_my_calls == 1
    assert dlg.my_selected_idx == 3

    dlg._focused = dlg.my_list_ctrl
    dlg._on_my_key_down(_FakeKeyEvent(wx.WXK_HOME))
    assert dlg.my_selected_idx == 0
    dlg._on_my_key_down(_FakeKeyEvent(wx.WXK_END))
    assert dlg.my_selected_idx == 3
    dlg._on_my_key_down(_FakeKeyEvent(wx.WXK_RIGHT))
    assert "Narrador 3" in dlg.controller.announcements[-1]

    # Espaço na busca com texto faz Skip; fora da busca faz preview
    dlg._focused = dlg.my_search_input
    dlg.my_search_input.SetValue("narrador")
    ev_sp = _FakeKeyEvent(wx.WXK_SPACE)
    dlg._on_my_key_down(ev_sp)
    assert ev_sp.skipped is True

    dlg._focused = dlg.my_list_ctrl
    dlg._on_my_key_down(_FakeKeyEvent(wx.WXK_SPACE))
    dlg._on_my_key_down(_FakeKeyEvent(ord("h")))
    dlg._on_my_key_down(_FakeKeyEvent(wx.WXK_RETURN))
    dlg._on_my_key_down(_FakeKeyEvent(wx.WXK_RETURN, ctrl=True))
    dlg._on_my_key_down(_FakeKeyEvent(wx.WXK_NUMPAD_ENTER, shift=True))
    assert called[1:] == ["preview", "details:3", "assign:False", "assign:True", "layer"]

    # Backspace e type-ahead
    called.clear()
    dlg.my_search_input.SetValue("ab")
    dlg._on_my_key_down(_FakeKeyEvent(wx.WXK_BACK))
    dlg._on_my_key_down(_FakeKeyEvent(ord("X"), unicode_key=ord("X"), shift=True))
    assert called == ["search:a:False", "search:abX:False"]

    # Lista vazia e tecla não tratada
    dlg.my_voices = []
    dlg._on_my_key_down(_FakeKeyEvent(wx.WXK_UP))
    dlg._on_my_key_down(_FakeKeyEvent(wx.WXK_END))
    assert "Nenhuma voz encontrada" in dlg.controller.announcements[-1]
    ev_unhandled = _FakeKeyEvent(wx.WXK_F11)
    dlg._on_my_key_down(ev_unhandled)
    assert ev_unhandled.skipped is True


# ---------------------------------------------------------------------------
# 5. CommunitySearchMixin
# ---------------------------------------------------------------------------


def test_community_search_sync_async_debounce_and_fallback(monkeypatch) -> None:
    dlg = _FakeCatalogDialog()
    dlg.comm_search_input.SetValue("mago")

    # Texto suprimido não dispara nada
    dlg._suppress_search_text_event = True
    dlg._on_comm_search_text(None)
    assert dlg._comm_debounce_timer.started_ms == []
    dlg._suppress_search_text_event = False

    # Janela visível usa debounce de 300ms
    dlg._shown = True
    dlg._on_comm_search_text(None)
    assert dlg._comm_debounce_timer.started_ms == [300]

    # Busca síncrona quando oculta + filtro ativo e has_more=True
    dlg._shown = False
    dlg.comm_gender_idx = 1
    dlg.comm_age_idx = 1
    dlg.comm_cat_idx = 1
    monkeypatch.setattr(
        bm,
        "get_community_voices",
        lambda **_kw: {"items": [_sample_comm_voice(1)], "has_more": True, "page": 0, "total_count": 20},
    )
    dlg._on_comm_search_text(None)
    assert len(dlg.comm_voices) == 1
    assert dlg.comm_has_more is True

    dlg._search_comm_voices(announce_res=True)
    assert any("Filtro:" in m and "há mais páginas" in m for m in dlg.controller.announcements)

    # Resultado vazio anuncia mensagem de filtro vazio
    monkeypatch.setattr(bm, "get_community_voices", lambda **_kw: {"items": [], "has_more": False, "page": 0})
    dlg._search_comm_voices(announce_res=True)
    assert dlg.comm_voices == []
    assert any("Nenhuma voz encontrada na Comunidade" in m for m in dlg.controller.announcements)

    # Erro na API cai no fallback DEFAULT_COMMUNITY_VOICES
    monkeypatch.setattr(bm, "get_community_voices", lambda **_kw: (_ for _ in ()).throw(RuntimeError("net err")))
    dlg._search_comm_voices(announce_res=False)
    assert len(dlg.comm_voices) == len(DEFAULT_COMMUNITY_VOICES)

    # Disparo assíncrono via debounce timer (sucesso + erro + diálogo morto)
    pending: List[Callable[[], None]] = []

    class _SyncThread:
        def __init__(self, target: Callable[[], None], daemon: bool = True) -> None:
            self._target = target

        def start(self) -> None:
            self._target()

    monkeypatch.setattr(search_mod.threading, "Thread", _SyncThread)
    monkeypatch.setattr(search_mod.wx, "CallAfter", lambda fn: pending.append(fn))
    monkeypatch.setattr(
        bm,
        "get_community_voices",
        lambda **_kw: {"voices": [_sample_comm_voice(9)], "has_more": False, "page": 0, "total_count": 1},
    )
    dlg._on_comm_debounce_timer(None)
    assert len(pending) == 1
    pending.pop(0)()
    assert dlg.comm_voices[0]["voice_id"] == "comm-9"

    # Worker com exceção e diálogo destruído antes de aplicar UI
    monkeypatch.setattr(bm, "get_community_voices", lambda **_kw: (_ for _ in ()).throw(RuntimeError("fail")))
    dlg._trigger_comm_search_async(announce_res=True)
    dlg._alive = False
    pending.pop(0)()
    assert dlg.comm_voices[0]["voice_id"] == "comm-9"


# ---------------------------------------------------------------------------
# 6. Módulos complementares: voice_label_policy, facade_bridge, global_shortcuts,
#    MyVoicesMixin, CommunityListMixin, DesignTabMixin e PostAssignMixin
# ---------------------------------------------------------------------------


def test_voice_label_policy_and_facade_bridge(monkeypatch) -> None:
    padded = ensure_min_design_sample_length("Oi")
    assert len(padded) >= 110
    assert ensure_min_design_sample_length("") == ensure_min_design_sample_length(DEFAULT_DESIGN_SAMPLE_TEXT)
    assert len(ensure_min_design_sample_length("A" * 1200)) == 950

    assert _format_gender_pt("female") == "Feminino"
    assert _format_gender_pt("male") == "Masculino"
    assert _format_gender_pt("neutral") == "Neutro"
    assert _format_gender_pt("") == "Voz"

    assert _format_age_pt("young") == "Jovem"
    assert _format_age_pt("middle_aged") == "Meia-idade"
    assert _format_age_pt("elderly") == "Idoso"
    assert _format_age_pt("mature") == "Maduro"
    assert _format_age_pt("") == "Adulto"

    assert _format_origin_short_pt("generated") == "Minha Voz"
    assert _format_origin_short_pt("premade") == "Oficial"
    assert _format_origin_short_pt("professional") == "Biblioteca Pro"
    assert _format_origin_short_pt("community") == "Comunidade"
    assert _format_origin_short_pt("") == "Catálogo"

    # facade_bridge resolve atributo da fachada quando carregada
    called_focus: List[Tuple[Any, int, bool]] = []
    fake_facade = SimpleNamespace(
        schedule_safe_focus=lambda w, delay_ms=30, select_all=False: called_focus.append((w, delay_ms, select_all)),
        is_auto_repeat=lambda _ev: True,
        CycleDropdownDialog="FAKE_CLS",
    )
    monkeypatch.setitem(bridge_mod.sys.modules, bridge_mod._FACADE_MODULE, fake_facade)
    bridge_mod.facade_schedule_safe_focus("win", delay_ms=15, select_all=True)
    assert called_focus == [("win", 15, True)]
    assert bridge_mod.facade_is_auto_repeat(_FakeKeyEvent(wx.WXK_SPACE)) is True
    assert bridge_mod.get_cycle_dropdown_dialog_cls() == "FAKE_CLS"


def test_global_shortcuts_routes_all_tabs(monkeypatch) -> None:
    dlg = _FakeCatalogDialog()
    monkeypatch.setattr(shortcuts_mod, "facade_is_auto_repeat", lambda ev: ev.IsAutoRepeat())
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: None))
    trace: List[str] = []

    monkeypatch.setattr(dlg, "_open_profile_builder", lambda: trace.append("profile"))
    monkeypatch.setattr(dlg, "_open_gender_dropdown_my", lambda: trace.append("g_my"))
    monkeypatch.setattr(dlg, "_open_gender_dropdown_comm", lambda: trace.append("g_comm"))
    monkeypatch.setattr(dlg, "_open_gender_dropdown_design", lambda: trace.append("g_des"))
    monkeypatch.setattr(dlg, "_open_cat_dropdown_my", lambda: trace.append("c_my"))
    monkeypatch.setattr(dlg, "_open_cat_dropdown_comm", lambda: trace.append("c_comm"))
    monkeypatch.setattr(dlg, "_open_age_dropdown_design", lambda: trace.append("a_des"))
    monkeypatch.setattr(dlg, "open_quick_filter_dialog", lambda: trace.append("qfilt"))
    monkeypatch.setattr(dlg, "reset_active_tab_filters", lambda: trace.append("reset"))
    monkeypatch.setattr(dlg, "_search_my_voices", lambda *a, **kw: trace.append("s_my"))
    monkeypatch.setattr(dlg, "_search_comm_voices", lambda *a, **kw: trace.append("s_comm"))
    monkeypatch.setattr(dlg, "toggle_active_tab_favorite", lambda: trace.append("fav"))
    monkeypatch.setattr(dlg, "open_sort_dropdown", lambda: trace.append("sort_dd"))
    monkeypatch.setattr(dlg, "cycle_active_tab_sort", lambda step=1: trace.append(f"sort:{step}"))
    monkeypatch.setattr(dlg, "next_comm_page_or_load_more", lambda: trace.append("comm_next"))
    monkeypatch.setattr(dlg, "prev_comm_page_block", lambda: trace.append("comm_prev"))
    monkeypatch.setattr(dlg, "_generate_design_takes", lambda: trace.append("gen_des"))
    monkeypatch.setattr(dlg, "_focus_design_takes_list", lambda: trace.append("focus_takes"))
    monkeypatch.setattr(dlg, "_populate_design_takes", lambda: trace.append("pop_takes"))

    ev_rep = _FakeKeyEvent(wx.WXK_F2, auto_repeat=True)
    shortcuts_mod.handle_catalog_char_hook(dlg, ev_rep)
    assert ev_rep.skipped is True

    shortcuts_mod.handle_catalog_char_hook(dlg, _FakeKeyEvent(wx.WXK_ESCAPE))
    assert dlg.closed_calls == [False]

    shortcuts_mod.handle_catalog_char_hook(dlg, _FakeKeyEvent(ord("2"), alt=True))
    assert dlg.notebook.selection == 1

    shortcuts_mod.handle_catalog_char_hook(dlg, _FakeKeyEvent(ord("P"), ctrl=True))
    assert "profile" in trace

    dlg._active_tab = "MY_VOICES"
    for ev in (
        _FakeKeyEvent(wx.WXK_F4),
        _FakeKeyEvent(wx.WXK_F2),
        _FakeKeyEvent(wx.WXK_F2, ctrl=True),
        _FakeKeyEvent(wx.WXK_F3),
        _FakeKeyEvent(wx.WXK_F3, ctrl=True),
        _FakeKeyEvent(wx.WXK_F5),
        _FakeKeyEvent(wx.WXK_F7),
        _FakeKeyEvent(wx.WXK_F8),
        _FakeKeyEvent(wx.WXK_F8, ctrl=True),
    ):
        shortcuts_mod.handle_catalog_char_hook(dlg, ev)

    dlg._active_tab = "COMMUNITY"
    for ev in (
        _FakeKeyEvent(wx.WXK_F2),
        _FakeKeyEvent(wx.WXK_F2, ctrl=True),
        _FakeKeyEvent(wx.WXK_F3),
        _FakeKeyEvent(wx.WXK_F3, ctrl=True),
        _FakeKeyEvent(wx.WXK_F5),
        _FakeKeyEvent(wx.WXK_F6),
        _FakeKeyEvent(wx.WXK_F6, shift=True),
        _FakeKeyEvent(wx.WXK_PAGEUP, ctrl=True),
        _FakeKeyEvent(ord("M"), alt=True),
    ):
        shortcuts_mod.handle_catalog_char_hook(dlg, ev)

    dlg._active_tab = "DESIGN"
    dlg.design_takes = [{"generated_voice_id": "g1", "duration_secs": 2.5}]
    for ev in (
        _FakeKeyEvent(wx.WXK_F2),
        _FakeKeyEvent(wx.WXK_F2, ctrl=True),
        _FakeKeyEvent(wx.WXK_F3, shift=True),
        _FakeKeyEvent(wx.WXK_F3, ctrl=True),
        _FakeKeyEvent(wx.WXK_F6),
        _FakeKeyEvent(ord("G")),
        _FakeKeyEvent(wx.WXK_DOWN),
    ):
        shortcuts_mod.handle_catalog_char_hook(dlg, ev)

    assert "s_my" in trace and "s_comm" in trace and "gen_des" in trace and "focus_takes" in trace


def test_my_voices_community_list_design_and_post_assign(monkeypatch) -> None:
    dlg = _FakeCatalogDialog()
    dlg.my_voices = [_sample_my_voice(1, favorited=True), _sample_my_voice(2)]
    dlg.comm_voices = [_sample_comm_voice(1, favorited=True)]

    # MyVoicesMixin: busca com preservação da voz atual (quando sort != recent), detalhes, preview, assign, append layer
    monkeypatch.setattr(
        bm,
        "search_elevenlabs_voices",
        lambda **_kw: {"items": [_sample_my_voice(1), _sample_my_voice(2)]},
    )
    dlg.my_sort_idx = 0
    dlg._search_my_voices("", announce_res=False, preserve_current_voice=True)
    assert dlg.my_selected_idx == 0  # ordenação "recent" sempre foca o topo
    dlg.my_sort_idx = 1
    dlg._search_my_voices("", announce_res=True, preserve_current_voice=True)
    assert dlg.my_selected_idx == 1  # current_voice_id == "v-2" preservado fora de "recent"
    dlg._announce_my_voice_details(1)
    assert dlg.controller.actions[-1][0] == "VOICE_DETAILS_READ"

    monkeypatch.setattr(bm, "preview_elevenlabs_voice", lambda _req: {"ok": True})
    dlg._preview_my_voice()
    assert dlg.controller.silenced == 1

    monkeypatch.setattr(bm, "update_elevenlabs_cast", lambda _req: {"spoken": "Voz escalada!"})
    dlg._assign_my_voice(synthesize_now=False)
    assert dlg.controller.state_notified == 1
    assert "Voz escalada!" in dlg.controller.announcements

    monkeypatch.setattr(bm, "api_append_voice_layer", lambda _req: {"spoken": "Camada adicionada!"})
    dlg._append_my_voice_layer()
    assert "Camada adicionada!" in dlg.controller.announcements

    # CommunityListMixin: detalhes, preview e add_comm_voice
    dlg._populate_comm_list()
    dlg._announce_comm_voice_details(0)
    monkeypatch.setattr(bm, "preview_community_voice", lambda _req: {"ok": True})
    dlg._preview_comm_voice()
    monkeypatch.setattr(bm, "add_community_voice", lambda _req: {"ok": True, "voice_id": "comm-1", "spoken": "Adicionada!"})
    dlg._add_comm_voice(as_layer=True)
    assert "Camada adicionada!" in dlg.controller.announcements

    # PostAssignMixin: favorito, delete e pós-troca (CURRENT_LINE, ALL_SPEAKER_LINES, KEEP)
    line_obj = SimpleNamespace(id="line-1", speaker="MARCOS", audio_path="take.wav", voice_tracks=[])
    dlg.controller.project = SimpleNamespace(acts=[SimpleNamespace(scenes=[SimpleNamespace(lines=[line_obj])])])
    monkeypatch.setattr(bm, "toggle_elevenlabs_voice_favorite", lambda _req: {"is_favorited": True, "spoken": "Favoritada!"})
    dlg._active_tab = "MY_VOICES"
    assert dlg.toggle_active_tab_favorite()["is_favorited"] is True
    dlg._active_tab = "COMMUNITY"
    assert dlg.toggle_active_tab_favorite()["is_favorited"] is True

    monkeypatch.setattr(bm, "delete_elevenlabs_voice", lambda _req: {"ok": True, "spoken": "Removida!"})
    assert dlg.delete_selected_my_voice()["ok"] is True

    dlg._execute_post_voice_change_action("CURRENT_LINE", "Voz X (Studio)")
    dlg._execute_post_voice_change_action("ALL_SPEAKER_LINES", "Voz X")
    dlg._execute_post_voice_change_action("KEEP", "Voz X")
    assert len(dlg.controller.enqueued_jobs) == 2

    class _FakeRegenDlg:
        def __init__(self, *_a: Any, **_kw: Any) -> None:
            self.chosen_action = "KEEP"

        def ShowModal(self) -> int:
            return wx.ID_OK

        def Destroy(self) -> None:
            pass

    monkeypatch.setattr(post_mod, "VoiceChangeRegenDialog", _FakeRegenDlg)
    dlg._modal = True
    assert dlg._maybe_prompt_post_voice_change("Voz Y", synthesize_now=False) is True

    # DesignTabMixin: validação curta, geração, navegação de takes, preview e salvamento
    dlg.design_prompt_input.SetValue("curto")
    dlg._generate_design_takes()
    assert any("pelo menos 10 caracteres" in m for m in dlg.controller.announcements)

    monkeypatch.setattr(design_mod, "is_window_alive", lambda _w: True)
    monkeypatch.setattr(design_mod, "safe_focus", lambda *_a, **_kw: None)
    monkeypatch.setattr(design_mod, "facade_schedule_safe_focus", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        bm,
        "generate_voice_design_previews",
        lambda _req: {
            "previews": [
                {"generated_voice_id": "g1", "duration_secs": 3.2, "label": "Take 1"},
                {"generated_voice_id": "g2", "duration_ms": 4500},
            ],
            "spoken": "Takes prontos.",
        },
    )
    dlg.design_prompt_input.SetValue("Voz masculina grave e serena de estúdio")
    dlg._generate_design_takes()
    assert len(dlg.design_takes) == 2
    dlg._on_design_takes_key_down(_FakeKeyEvent(wx.WXK_DOWN))
    assert dlg.design_selected_take_idx == 1

    monkeypatch.setattr(bm, "preview_voice_design", lambda _req: {"ok": True})
    dlg._on_design_takes_key_down(_FakeKeyEvent(wx.WXK_SPACE))
    dlg._on_design_takes_key_down(_FakeKeyEvent(wx.WXK_RETURN))

    monkeypatch.setattr(bm, "save_voice_design", lambda _req: {"spoken": "Voz salva!"})
    dlg._modal = False
    dlg._on_design_name_key_down(_FakeKeyEvent(wx.WXK_RETURN))
    assert dlg.controller.catalogs_refreshed == 1
    assert "Voz salva!" in dlg.controller.announcements
