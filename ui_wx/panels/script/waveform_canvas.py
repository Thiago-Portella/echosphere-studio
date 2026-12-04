# Role: controller
"""Painel visual de forma de onda e blocos de palavras do Roteiro Vivo."""

from __future__ import annotations

from typing import Callable
import wx

from ui_wx.controller import StudioController


class WaveformCanvas(wx.Panel):
    """Painel visual de forma de onda e palavras da fala ativa (invisível ao NVDA, clique move o cursor)."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        on_word_clicked: Callable[[int], None],
    ) -> None:
        super().__init__(parent, size=(-1, 78), style=wx.BORDER_NONE)
        self.controller = controller
        self.on_word_clicked = on_word_clicked
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.Bind(wx.EVT_PAINT, self._on_paint)
        self.Bind(wx.EVT_LEFT_DOWN, self._on_left_down)

    def AcceptsFocus(self) -> bool:
        return False

    def AcceptsFocusFromKeyboard(self) -> bool:
        return False

    def _on_left_down(self, event: wx.MouseEvent) -> None:
        info = self.controller.find_line_info()
        if not info:
            return
        ln = info["line"]
        words = ln.words or []
        if not words:
            return
        w_px = max(1, self.GetClientSize().width)
        ratio = max(0.0, min(1.0, event.GetX() / float(w_px)))
        idx = min(len(words) - 1, int(ratio * len(words)))
        self.on_word_clicked(idx)

    def _on_paint(self, _event: wx.PaintEvent) -> None:
        dc = wx.AutoBufferedPaintDC(self)
        sz = self.GetClientSize()
        dc.SetBackground(wx.Brush(wx.Colour(15, 23, 42)))
        dc.Clear()

        info = self.controller.find_line_info()
        if not info:
            return
        ln = info["line"]
        words = ln.words or []
        if not words:
            return

        w_total = max(1, sz.width)
        h_total = max(1, sz.height)
        mid_y = h_total // 2

        n_words = len(words)
        slot_w = w_total / float(n_words)
        sel_word_id = self.controller.project.selected_word_id

        for i, w in enumerate(words):
            x0 = int(i * slot_w)
            x1 = int((i + 1) * slot_w) - 2
            bw = max(8, x1 - x0)
            is_cur = w.id == sel_word_id

            if is_cur:
                dc.SetBrush(wx.Brush(wx.Colour(30, 58, 138)))
                dc.SetPen(wx.Pen(wx.Colour(251, 191, 36), 2))
            else:
                dc.SetBrush(wx.Brush(wx.Colour(30, 41, 59)))
                dc.SetPen(wx.Pen(wx.Colour(51, 65, 85), 1))
            dc.DrawRoundedRectangle(x0 + 1, 6, bw, h_total - 12, 4)

            amp = min(h_total // 3, 8 + ((hash(w.text) % 5) * 3))
            dc.SetPen(wx.Pen(wx.Colour(56, 189, 248) if is_cur else wx.Colour(100, 116, 139), 2))
            dc.DrawLine(x0 + bw // 2, mid_y - amp // 2, x0 + bw // 2, mid_y + amp // 2)

            dc.SetTextForeground(wx.Colour(254, 243, 199) if is_cur else wx.Colour(226, 232, 240))
            dc.DrawText(w.text[:14], x0 + 5, mid_y - 8)
