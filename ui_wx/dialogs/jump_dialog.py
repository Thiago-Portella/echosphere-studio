# Role: controller
"""Diálogo de Salto Direto no Roteiro Vivo (Ctrl+G).

Permite saltar diretamente para:
- Número ordinal da fala (1 a N)
- Tempo específico em segundos ou minutos:segundos (ex.: 45s, 01:30, 12.5)

Garante foco inicial com 30ms e restauração do controle de origem com acessibilidade NVDA.
"""

from __future__ import annotations

import logging
import math
import re
from typing import TYPE_CHECKING, Any, Callable, Dict, Optional
import wx

from ui_wx.focus_guard import is_auto_repeat, schedule_safe_focus

if TYPE_CHECKING:
    from ui_wx.controller import StudioController

_LOGGER = logging.getLogger(__name__)
_SEC_SUFFIX_RE = re.compile(r"^\s*([+-]?[0-9]+(?:[.,][0-9]+)?)\s*(?:segs|seg|s)\s*$")
_DEC_NUM_RE = re.compile(r"^\s*([+-]?[0-9]+[.,][0-9]+)\s*$")


def _build_time_target(total_secs: float, label: str) -> Optional[Dict[str, Any]]:
    if not math.isfinite(total_secs) or total_secs < 0.0:
        return None
    ms_f = total_secs * 1000.0
    if not math.isfinite(ms_f):
        return None
    ms = int(ms_f)
    return {"mode": "time", "time_ms": ms, "seconds": ms / 1000.0, "label": label}


def parse_jump_target(text: str) -> Optional[Dict[str, Any]]:
    """Converte a entrada do usuário em um alvo de salto por linha ordinal ou tempo em ms."""
    s = (text or "").strip().lower()
    if not s:
        return None

    # Caso 1: Minutos e segundos (ex.: 01:30, 2:15.5, 00:01:45)
    if ":" in s:
        parts = s.split(":")
        try:
            vals = [float(p.replace(",", ".")) for p in parts]
            if any((not math.isfinite(v) or v < 0.0) for v in vals):
                return None
            if len(vals) == 2:
                mins, secs = vals
                return _build_time_target(mins * 60.0 + secs, f"{mins:.0f}m{secs:.1f}s")
            if len(vals) == 3:
                hrs, mins, secs = vals
                return _build_time_target(hrs * 3600.0 + mins * 60.0 + secs, f"{hrs:.0f}h{mins:.0f}m{secs:.1f}s")
        except (ValueError, OverflowError) as exc:
            _LOGGER.debug("Alvo de tempo com ':' inválido (%s): %s", s, exc)
            return None
        return None

    # Caso 2: Sufixo em segundos (ex.: 45s, 12.5s, 12,5s, 0.5seg)
    m_sec = _SEC_SUFFIX_RE.match(s)
    if m_sec:
        try:
            secs = float(m_sec.group(1).replace(",", "."))
            return _build_time_target(secs, f"{secs:.1f}s")
        except (ValueError, OverflowError) as exc:
            _LOGGER.debug("Alvo em segundos inválido (%s): %s", s, exc)
            return None
    if s.endswith("s") or s.endswith("seg") or s.endswith("segs"):
        return None

    # Caso 3: Número decimal sem sufixo (ex.: 12.5, 12,5) -> segundos
    if "." in s or "," in s:
        m_dec = _DEC_NUM_RE.match(s)
        if not m_dec:
            return None
        try:
            secs = float(m_dec.group(1).replace(",", "."))
            return _build_time_target(secs, f"{secs:.1f}s")
        except (ValueError, OverflowError) as exc:
            _LOGGER.debug("Alvo decimal inválido (%s): %s", s, exc)
            return None

    # Caso 4: Inteiro puro (ex.: 15) -> ordinal da fala (1 a N)
    try:
        ord_val = int(s)
        return {"mode": "line", "line_ordinal": ord_val, "label": f"fala {ord_val}"}
    except (ValueError, OverflowError) as exc:
        _LOGGER.debug("Alvo ordinal inválido (%s): %s", s, exc)
        return None


class JumpDirectDialog(wx.Dialog):
    """Diálogo nativo wxPython para salto direto por número de fala ou tempo (Ctrl+G)."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        on_jump: Optional[Callable[[Dict[str, Any]], None]] = None,
        origin_element_id: str = "script-timeline-focus-zone",
        origin_control: Optional[wx.Window] = None,
    ) -> None:
        super().__init__(
            parent,
            title="Salto Direto no Roteiro (Ctrl+G)",
            size=(560, 240),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.controller = controller
        self.on_jump = on_jump
        self.origin_element_id = origin_element_id
        self.origin_control = origin_control
        self._origin_restored = False

        self._build_ui()
        self.CentreOnParent()

        self.controller.record_telemetry(
            "FOCUS_CHANGE",
            "JumpDirectDialog aberto",
            active_element_id="jump-dialog-input",
        )
        self.controller.announce(
            "Salto Direto no Roteiro aberto. Digite o número ordinal da fala ou tempo em segundos e pressione Enter.",
            assertive=False,
        )
        schedule_safe_focus(self.txt_input)

    def _focus_input(self) -> None:
        schedule_safe_focus(self.txt_input, delay_ms=0)

    def parse_target(self, text: str) -> Optional[Dict[str, Any]]:
        target = parse_jump_target(text)
        if target and target.get("mode") == "line":
            total_lines = len(self.controller.get_flat_lines())
            if total_lines > 0:
                target["line_ordinal"] = max(1, min(total_lines, target["line_ordinal"]))
        return target

    def _build_ui(self) -> None:
        root_sizer = wx.BoxSizer(wx.VERTICAL)

        lbl_desc = wx.StaticText(
            self,
            label="&Digite o número ordinal da fala (1 a N) ou tempo em segundos (ex.: 45s, 01:30 ou 12.5):",
        )
        root_sizer.Add(lbl_desc, 0, wx.ALL | wx.EXPAND, 12)

        self.txt_input = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER)
        self.txt_input.SetName("Número da Fala ou Tempo para Salto Direto")
        root_sizer.Add(self.txt_input, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 12)

        btn_sizer = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_cancel = wx.Button(self, wx.ID_CANCEL, label="&Cancelar (Escape)")
        self.btn_jump = wx.Button(self, wx.ID_OK, label="&Saltar Agora (Enter)")
        self.btn_jump.SetDefault()

        btn_sizer.AddStretchSpacer(1)
        btn_sizer.Add(self.btn_cancel, 0, wx.RIGHT, 8)
        btn_sizer.Add(self.btn_jump, 0)
        root_sizer.Add(btn_sizer, 0, wx.EXPAND | wx.ALL, 12)

        self.SetSizer(root_sizer)

        self.txt_input.Bind(wx.EVT_TEXT_ENTER, self._on_enter)
        self.btn_jump.Bind(wx.EVT_BUTTON, self._on_jump_click)
        self.btn_cancel.Bind(wx.EVT_BUTTON, self._on_cancel_click)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self.Bind(wx.EVT_CLOSE, self._on_window_close)

    def _on_enter(self, _event: wx.CommandEvent) -> None:
        self._do_jump()

    def _on_jump_click(self, _event: wx.CommandEvent) -> None:
        self._do_jump()

    def _do_jump(self) -> None:
        raw_val = self.txt_input.GetValue().strip()
        parsed = self.parse_target(raw_val)
        if not parsed:
            self.controller.announce(
                f"Formato de salto inválido: '{raw_val}'. Digite um número de fala (ex.: 15) ou tempo (ex.: 45s ou 01:30)."
            )
            return

        if self.on_jump:
            self.on_jump(parsed)

        self._restore_origin_focus()
        if self.IsModal():
            self.EndModal(wx.ID_OK)
        else:
            self.Close()

    def _on_cancel_click(self, _event: wx.CommandEvent) -> None:
        self.controller.announce("Salto direto cancelado.")
        self._restore_origin_focus()
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Close()

    def _on_window_close(self, event: wx.CloseEvent) -> None:
        self._restore_origin_focus()
        event.Skip()

    def _restore_origin_focus(self) -> None:
        if getattr(self, "_origin_restored", False):
            return
        self._origin_restored = True
        self.controller.record_focus_change(self.origin_element_id)
        schedule_safe_focus(self.origin_control)

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code, is_rep = event.GetKeyCode(), is_auto_repeat(event)
        if code == wx.WXK_ESCAPE:
            if not is_rep:
                self._on_cancel_click(event)
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not event.ControlDown() and not event.AltDown():
            focused = wx.Window.FindFocus()
            if isinstance(focused, wx.Choice) or (isinstance(focused, wx.Button) and focused is not getattr(self, "btn_jump", None)):
                event.Skip()
                return
            if not is_rep:
                self._do_jump()
            return
        event.Skip()
