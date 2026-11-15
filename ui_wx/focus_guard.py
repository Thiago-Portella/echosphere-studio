# Role: adapter
"""Guarda segura de foco assíncrono e conversão de keycodes wxPython para nomes legíveis."""

from __future__ import annotations

from typing import Dict, Optional
import wx

_WXK_NAME_MAP: Dict[int, str] = {
    wx.WXK_RETURN: "Enter",
    wx.WXK_NUMPAD_ENTER: "NumpadEnter",
    wx.WXK_ESCAPE: "Escape",
    wx.WXK_SPACE: "Space",
    wx.WXK_TAB: "Tab",
    wx.WXK_BACK: "Backspace",
    wx.WXK_DELETE: "Delete",
    wx.WXK_UP: "ArrowUp",
    wx.WXK_DOWN: "ArrowDown",
    wx.WXK_LEFT: "ArrowLeft",
    wx.WXK_RIGHT: "ArrowRight",
    wx.WXK_HOME: "Home",
    wx.WXK_END: "End",
    wx.WXK_PAGEUP: "PageUp",
    wx.WXK_PAGEDOWN: "PageDown",
    wx.WXK_INSERT: "Insert",
    wx.WXK_F1: "F1",
    wx.WXK_F2: "F2",
    wx.WXK_F3: "F3",
    wx.WXK_F4: "F4",
    wx.WXK_F5: "F5",
    wx.WXK_F6: "F6",
    wx.WXK_F7: "F7",
    wx.WXK_F8: "F8",
    wx.WXK_F9: "F9",
    wx.WXK_F10: "F10",
    wx.WXK_F11: "F11",
    wx.WXK_F12: "F12",
}


def is_window_alive(win: Optional[wx.Window]) -> bool:
    """Retorna True somente se o ponteiro C++ wx.Window ainda está vivo e não sendo destruído."""
    if win is None:
        return False
    try:
        return bool(win) and not win.IsBeingDeleted()
    except RuntimeError:
        return False


def safe_focus(win: Optional[wx.Window], select_all: bool = False) -> None:
    """Move o foco com segurança ignorando janelas já destruídas."""
    if not is_window_alive(win):
        return
    try:
        win.SetFocus()  # type: ignore[union-attr]
        if select_all and hasattr(win, "SelectAll"):
            win.SelectAll()  # type: ignore[union-attr]
    except Exception:
        pass


def schedule_safe_focus(
    win: Optional[wx.Window], delay_ms: int = 30, select_all: bool = False
) -> None:
    """Agenda foco assíncrono protegido contra destruição prévia do widget ou ausência de wx.App."""
    if not is_window_alive(win):
        return
    try:
        if wx.App.Get() is not None:
            wx.CallLater(delay_ms, safe_focus, win, select_all)
        else:
            safe_focus(win, select_all=select_all)
    except Exception:
        pass


def wx_keycode_to_name(code: int) -> str:
    """Converte código inteiro wx.WXK_* em nome simbólico legível pela telemetria."""
    if code in _WXK_NAME_MAP:
        return _WXK_NAME_MAP[code]
    if 32 <= code <= 126:
        return chr(code).upper()
    return f"Key_{code}"
