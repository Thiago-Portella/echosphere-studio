# Role: controller
"""Ponte dinâmica para resolução em runtime de símbolos monkeypatcháveis na fachada."""

from __future__ import annotations

import sys
from typing import Any

from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog
from ui_wx.focus_guard import is_auto_repeat, schedule_safe_focus

_FACADE_MODULE = "ui_wx.dialogs.voice_catalog_dialog"


def _resolve_facade_attr(attr_name: str, fallback: Any) -> Any:
    mod = sys.modules.get(_FACADE_MODULE)
    return getattr(mod, attr_name, fallback) if mod is not None else fallback


def facade_schedule_safe_focus(win: Any, delay_ms: int = 30, select_all: bool = False) -> None:
    fn = _resolve_facade_attr("schedule_safe_focus", schedule_safe_focus)
    fn(win, delay_ms=delay_ms, select_all=select_all)


def facade_is_auto_repeat(event: Any) -> bool:
    fn = _resolve_facade_attr("is_auto_repeat", is_auto_repeat)
    return bool(fn(event))


def get_cycle_dropdown_dialog_cls() -> Any:
    return _resolve_facade_attr("CycleDropdownDialog", CycleDropdownDialog)
