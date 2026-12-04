# Role: controller
"""Ponte dinâmica de foco e fechamento para preservar monkeypatches na fachada `project_dialogs`."""

from __future__ import annotations

import sys
from typing import Any, Callable, Optional
import wx

from ui_wx.focus_guard import (
    bind_dialog_safe_close,
    is_auto_repeat as _fg_is_auto_repeat,
    schedule_safe_focus as _fg_schedule_safe_focus,
)

_FACADE_MOD_NAME = "ui_wx.dialogs.project_dialogs"


def schedule_focus(win: Optional[wx.Window], delay_ms: int = 30, select_all: bool = False) -> None:
    """Resolve `schedule_safe_focus` via fachada para respeitar monkeypatches em testes."""
    facade = sys.modules.get(_FACADE_MOD_NAME)
    fn = getattr(facade, "schedule_safe_focus", _fg_schedule_safe_focus) if facade is not None else _fg_schedule_safe_focus
    if select_all:
        fn(win, delay_ms=delay_ms, select_all=select_all)
    else:
        fn(win, delay_ms=delay_ms)


def check_auto_repeat(event: Any) -> bool:
    """Resolve `is_auto_repeat` via fachada para respeitar monkeypatches em testes."""
    facade = sys.modules.get(_FACADE_MOD_NAME)
    fn = getattr(facade, "is_auto_repeat", _fg_is_auto_repeat) if facade is not None else _fg_is_auto_repeat
    return bool(fn(event))


def bind_project_dialog_close(
    dlg: wx.Dialog,
    origin_control: Optional[wx.Window],
    controller: Any,
    origin_element_id: str = "script-timeline-focus-zone",
    origin_panel: str = "SCRIPT",
) -> Callable[[], None]:
    """Vincula fechamento seguro restaurando o foco pela ponte dinâmica sem agendamento duplo."""
    def _on_close_restore() -> None:
        schedule_focus(origin_control)

    return bind_dialog_safe_close(
        dlg,
        origin_control=None,
        origin_element_id=origin_element_id,
        controller=controller,
        origin_panel=origin_panel,
        on_close_cb=_on_close_restore,
    )
