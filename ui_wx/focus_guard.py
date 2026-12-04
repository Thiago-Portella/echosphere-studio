# Role: adapter
"""Guarda segura de foco assíncrono, fechamento de diálogos, type-ahead NFKD e keycodes."""

from __future__ import annotations

import logging
import time
import unicodedata
from typing import Any, Callable, Dict, Optional
import wx

_LOGGER = logging.getLogger(__name__)

_WXK_NAME_MAP: Dict[int, str] = {
    wx.WXK_RETURN: "Enter", wx.WXK_NUMPAD_ENTER: "NumpadEnter", wx.WXK_ESCAPE: "Escape",
    wx.WXK_SPACE: "Space", wx.WXK_NUMPAD_SPACE: "NumpadSpace", wx.WXK_TAB: "Tab", wx.WXK_NUMPAD_TAB: "NumpadTab",
    wx.WXK_BACK: "Backspace", wx.WXK_DELETE: "Delete", wx.WXK_NUMPAD_DELETE: "NumpadDelete",
    wx.WXK_UP: "ArrowUp", wx.WXK_DOWN: "ArrowDown", wx.WXK_LEFT: "ArrowLeft", wx.WXK_RIGHT: "ArrowRight",
    wx.WXK_HOME: "Home", wx.WXK_END: "End", wx.WXK_PAGEUP: "PageUp", wx.WXK_PAGEDOWN: "PageDown",
    wx.WXK_INSERT: "Insert", wx.WXK_MENU: "Menu",
    wx.WXK_NUMPAD_UP: "NumpadUp", wx.WXK_NUMPAD_DOWN: "NumpadDown",
    wx.WXK_NUMPAD_LEFT: "NumpadLeft", wx.WXK_NUMPAD_RIGHT: "NumpadRight",
    wx.WXK_NUMPAD_HOME: "NumpadHome", wx.WXK_NUMPAD_END: "NumpadEnd",
    wx.WXK_NUMPAD_PAGEUP: "NumpadPageUp", wx.WXK_NUMPAD_PAGEDOWN: "NumpadPageDown",
    wx.WXK_NUMPAD_INSERT: "NumpadInsert",
    wx.WXK_NUMPAD0: "Numpad0", wx.WXK_NUMPAD1: "Numpad1", wx.WXK_NUMPAD2: "Numpad2",
    wx.WXK_NUMPAD3: "Numpad3", wx.WXK_NUMPAD4: "Numpad4", wx.WXK_NUMPAD5: "Numpad5",
    wx.WXK_NUMPAD6: "Numpad6", wx.WXK_NUMPAD7: "Numpad7", wx.WXK_NUMPAD8: "Numpad8", wx.WXK_NUMPAD9: "Numpad9",
    wx.WXK_ADD: "NumpadAdd", wx.WXK_NUMPAD_ADD: "NumpadAdd",
    wx.WXK_SUBTRACT: "NumpadSubtract", wx.WXK_NUMPAD_SUBTRACT: "NumpadSubtract",
    wx.WXK_MULTIPLY: "NumpadMultiply", wx.WXK_NUMPAD_MULTIPLY: "NumpadMultiply",
    wx.WXK_DIVIDE: "NumpadDivide", wx.WXK_NUMPAD_DIVIDE: "NumpadDivide",
    wx.WXK_DECIMAL: "NumpadDecimal", wx.WXK_NUMPAD_DECIMAL: "NumpadDecimal",
    wx.WXK_SEPARATOR: "NumpadSeparator", wx.WXK_NUMPAD_SEPARATOR: "NumpadSeparator",
    wx.WXK_NUMPAD_EQUAL: "NumpadEqual",
    wx.WXK_NUMPAD_F1: "NumpadF1", wx.WXK_NUMPAD_F2: "NumpadF2",
    wx.WXK_NUMPAD_F3: "NumpadF3", wx.WXK_NUMPAD_F4: "NumpadF4",
    wx.WXK_F1: "F1", wx.WXK_F2: "F2", wx.WXK_F3: "F3", wx.WXK_F4: "F4",
    wx.WXK_F5: "F5", wx.WXK_F6: "F6", wx.WXK_F7: "F7", wx.WXK_F8: "F8",
    wx.WXK_F9: "F9", wx.WXK_F10: "F10", wx.WXK_F11: "F11", wx.WXK_F12: "F12",
}


def is_window_alive(win: Optional[wx.Window]) -> bool:
    """Retorna True somente se o ponteiro C++ wx.Window ainda está vivo e não sendo destruído."""
    if win is None:
        return False
    try:
        if not bool(win):
            return False
        is_del = getattr(win, "IsBeingDeleted", None)
        return not is_del() if callable(is_del) else True
    except RuntimeError as exc:
        _LOGGER.debug("Janela destruída consultada: %s", exc)
        return False


def safe_focus(win: Optional[Any], select_all: bool = False) -> None:
    """Move o foco com segurança ignorando janelas já destruídas."""
    if not is_window_alive(win):
        return
    try:
        win.SetFocus()
        if select_all and hasattr(win, "SelectAll"):
            win.SelectAll()
    except Exception as exc:
        _LOGGER.debug("Ignorando foco em janela indisponível: %s", exc)


def schedule_safe_focus(win: Optional[wx.Window], delay_ms: int = 30, select_all: bool = False) -> None:
    """Agenda foco assíncrono protegido contra destruição prévia do widget ou ausência de wx.App."""
    if not is_window_alive(win):
        return
    try:
        if wx.App.Get() is not None:
            wx.CallLater(delay_ms, safe_focus, win, select_all)
        else:
            safe_focus(win, select_all=select_all)
    except Exception as exc:
        _LOGGER.debug("Falha ao agendar foco seguro: %s", exc)


def is_auto_repeat(event: Any) -> bool:
    """Verifica com segurança se um evento de teclado (real ou mock) é auto-repeat."""
    fn = getattr(event, "IsAutoRepeat", None)
    return bool(callable(fn) and fn())


def wx_keycode_to_name(code: int, unicode_key: int = 0, preserve_ascii_case: bool = False) -> str:
    """Converte keycode wx.WXK_* e unicode_key em nome simbólico legível pela telemetria."""
    if code in _WXK_NAME_MAP:
        return _WXK_NAME_MAP[code]
    if 32 <= code <= 126:
        return chr(code) if preserve_ascii_case else chr(code).upper()
    if 160 <= code <= 255:
        ch = chr(code)
        return ch if ch.isprintable() else ""
    if unicode_key >= 32 and unicode_key != wx.WXK_NONE:
        ch_u = chr(unicode_key)
        if ch_u.isprintable() and not ch_u.isspace():
            return ch_u
    return ""


def allow_tab_in_char(event: wx.KeyEvent) -> None:
    """Permite Tab/Shift+Tab sair de ListCtrl/ListBox bloqueando busca incremental nativa."""
    if event.GetKeyCode() == wx.WXK_TAB:
        event.Skip()


def bind_dialog_safe_close(
    dlg: wx.Dialog,
    origin_control: Optional[wx.Window] = None,
    origin_element_id: Optional[str] = None,
    controller: Optional[Any] = None,
    origin_panel: Optional[str] = None,
    on_close_cb: Optional[Callable[[], None]] = None,
    delay_ms: int = 30,
) -> Callable[[], None]:
    """Vincula EVT_CLOSE e devolve restaurador idempotente via schedule_safe_focus(30ms)."""
    captured_panel = origin_panel if origin_panel is not None else getattr(controller, "active_panel", None)
    state_flag = {"done": False}

    def _restore() -> None:
        if state_flag["done"]:
            return
        state_flag["done"] = True
        if on_close_cb is not None:
            on_close_cb()
        if controller is not None and origin_element_id:
            try:
                controller.record_focus_change(origin_element_id, captured_panel)
            except Exception as exc:
                _LOGGER.debug("Falha ao registrar FOCUS_CHANGE no fechamento: %s", exc)
        schedule_safe_focus(origin_control, delay_ms=delay_ms)

    def _on_evt_close(event: wx.CloseEvent) -> None:
        _restore()
        event.Skip()

    dlg.Bind(wx.EVT_CLOSE, _on_evt_close)
    return _restore


def normalize_nfkd_text(text: str) -> str:
    """Normaliza string removendo diacríticos (NFKD) em minúsculas para type-ahead."""
    decomposed = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn").casefold()


def attach_list_typeahead(
    ctrl: wx.ControlWithItems,
    controller: Optional[Any] = None,
    title: str = "",
    on_select: Optional[Callable[[int], None]] = None,
    timeout_ms: int = 700,
    page_step: int = 5,
    announce_page: bool = True,
) -> None:
    """Adiciona type-ahead NFKD + PageUp/PageDown + Tab livre em wx.ListBox/wx.CheckListBox."""
    buf: Dict[str, Any] = {"text": "", "ts": 0.0}

    def _notify(idx: int) -> None:
        if on_select is not None:
            on_select(idx)
            return
        if controller is None:
            return
        count, label = ctrl.GetCount(), ctrl.GetString(idx)
        pfx = f"{title}: " if title else ""
        chk = (" (marcado)" if ctrl.IsChecked(idx) else " (desmarcado)") if isinstance(ctrl, wx.CheckListBox) else ""
        controller.announce(f"{pfx}{label}{chk} ({idx + 1} de {count}).")

    def _select_idx(idx: int, notify: bool = True) -> None:
        ctrl.SetSelection(idx)
        if hasattr(ctrl, "EnsureVisible"):
            ctrl.EnsureVisible(idx)
        if notify:
            _notify(idx)

    def _on_key_down(event: wx.KeyEvent) -> None:
        code, count = event.GetKeyCode(), ctrl.GetCount()
        if code in (wx.WXK_PAGEUP, wx.WXK_PAGEDOWN) and not event.ControlDown() and not event.AltDown() and count > 0:
            cur = max(0, ctrl.GetSelection())
            nxt = max(0, cur - page_step) if code == wx.WXK_PAGEUP else min(count - 1, cur + page_step)
            _select_idx(nxt, notify=announce_page)
            return
        event.Skip()

    def _on_char(event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        if code == wx.WXK_TAB or event.ControlDown() or event.AltDown():
            event.Skip()
            return
        uni = event.GetUnicodeKey() or code
        ch = chr(uni) if uni and uni >= 32 and uni != wx.WXK_NONE else ""
        if not ch or not ch.isalnum():
            event.Skip()
            return
        count = ctrl.GetCount()
        if count <= 0:
            return
        now = time.monotonic()
        if (now - buf["ts"]) * 1000.0 > float(timeout_ms):
            buf["text"] = ""
        buf["ts"] = now
        norm_ch = normalize_nfkd_text(ch)
        if not norm_ch:
            return
        cur = max(0, ctrl.GetSelection())
        cand = norm_ch if buf["text"] == norm_ch else (buf["text"] + norm_ch)
        buf["text"] = cand
        start = (cur + 1) % count if len(cand) == 1 else cur
        order = [((start + i) % count) for i in range(count)]
        match_idx = next((i for i in order if normalize_nfkd_text(ctrl.GetString(i)).startswith(cand)), None)
        if match_idx is None and len(cand) > 1:
            buf["text"] = norm_ch
            order = [(((cur + 1) + i) % count) for i in range(count)]
            match_idx = next((i for i in order if normalize_nfkd_text(ctrl.GetString(i)).startswith(norm_ch)), None)
        if match_idx is not None:
            _select_idx(match_idx, notify=True)

    ctrl.Bind(wx.EVT_KEY_DOWN, _on_key_down)
    ctrl.Bind(wx.EVT_CHAR, _on_char)
