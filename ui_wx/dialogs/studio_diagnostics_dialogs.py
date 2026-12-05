# Role: controller
"""Diálogos profissionais de Pré-Voo (F9), Anomalias (Shift+H), Expressão/Pronúncia (Alt+V) e Bíblia."""

from __future__ import annotations

import logging
import math
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple
import wx

from ui_wx.focus_guard import allow_tab_in_char, bind_dialog_safe_close, is_auto_repeat, schedule_safe_focus

if TYPE_CHECKING:
    from ui_wx.controller import StudioController

_LOGGER = logging.getLogger(__name__)


class PreflightAndAnomalyDialog(wx.Dialog):
    """Lista navegável de anomalias de mixagem ou pendências pré-voo com salto direto no Enter."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        title: str,
        items: List[Dict[str, Any]],
        origin_control: Optional[wx.Window] = None,
    ) -> None:
        super().__init__(parent, title=title, size=(820, 440), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.ctrl = controller
        self.items = list(items)
        self.origin_control = origin_control
        self.jump_item: Optional[Dict[str, Any]] = None

        root = wx.BoxSizer(wx.VERTICAL)
        lbl = wx.StaticText(self, label="Setas navegam os pontos encontrados | Enter salta para a fala/palavra | Esc fecha")
        root.Add(lbl, 0, wx.ALL | wx.EXPAND, 8)

        self.list_ctrl = wx.ListCtrl(self, style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN | wx.WANTS_CHARS)
        self.list_ctrl.SetName(title)
        self.list_ctrl.InsertColumn(0, "Gravidade", width=110)
        self.list_ctrl.InsertColumn(1, "Tipo", width=180)
        self.list_ctrl.InsertColumn(2, "Descrição e Localização", width=490)
        for idx, it in enumerate(self.items):
            r = self.list_ctrl.InsertItem(idx, str(it.get("severity", "AVISO")))
            self.list_ctrl.SetItem(r, 1, str(it.get("kind", "")))
            self.list_ctrl.SetItem(r, 2, str(it.get("spoken", "")))
        if self.items:
            self.list_ctrl.Select(0)
            self.list_ctrl.Focus(0)
        root.Add(self.list_ctrl, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

        btns = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_jump = wx.Button(self, wx.ID_OK, "&Ir para o Ponto (Enter)")
        self.btn_close = wx.Button(self, wx.ID_CANCEL, "&Fechar (Esc)")
        btns.AddStretchSpacer(1)
        btns.Add(self.btn_jump, 0, wx.RIGHT, 8)
        btns.Add(self.btn_close, 0)
        root.Add(btns, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)
        self.SetSizer(root)
        self.CentreOnParent()

        self.list_ctrl.Bind(wx.EVT_LIST_ITEM_SELECTED, self._on_sel)
        self.list_ctrl.Bind(wx.EVT_KEY_DOWN, self._on_key)
        self.list_ctrl.Bind(wx.EVT_CHAR, allow_tab_in_char)
        self.btn_jump.Bind(wx.EVT_BUTTON, lambda _e: self._accept())
        self.btn_close.Bind(wx.EVT_BUTTON, lambda _e: self._close())
        self.Bind(wx.EVT_CHAR_HOOK, self._on_hook)
        self._restore_origin_focus = bind_dialog_safe_close(
            self, origin_control=self.origin_control, origin_element_id="origin-panel", controller=self.ctrl,
        )

        self.ctrl.record_focus_change("preflight-anomaly-list", self.ctrl.active_panel)
        first = self.items[0].get("spoken", "") if self.items else "Nenhum problema encontrado."
        self.ctrl.announce(f"{title}: {len(self.items)} item(ns). {first}", assertive=False)
        schedule_safe_focus(self.list_ctrl)

    def _on_sel(self, event: wx.ListEvent) -> None:
        idx = event.GetIndex()
        if 0 <= idx < len(self.items):
            self.ctrl.announce(f"{idx + 1} de {len(self.items)}: {self.items[idx].get('spoken', '')}")

    def _on_key(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not event.AltDown() and not event.ControlDown():
            if not is_auto_repeat(event):
                self._accept()
            return
        event.Skip()

    def _on_hook(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_ESCAPE and not is_auto_repeat(event):
            self._close()
            return
        event.Skip()

    def _accept(self) -> None:
        idx = self.list_ctrl.GetFirstSelected()
        if 0 <= idx < len(self.items):
            self.jump_item = self.items[idx]
        self.EndModal(wx.ID_OK) if self.IsModal() else self.Close()
        self._restore_origin_focus()

    def _close(self) -> None:
        self.EndModal(wx.ID_CANCEL) if self.IsModal() else self.Close()
        self._restore_origin_focus()


class LineVoiceExpressionDialog(wx.Dialog):
    """Edita Expressividade/Velocidade da Fala atual (Alt+V) e Dicionário de Pronúncia Fonética."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        line: Any,
        origin_control: Optional[wx.Window] = None,
    ) -> None:
        super().__init__(
            parent,
            title=f"Direção Expressiva da Fala & Léxico Fonético — {line.speaker}",
            size=(640, 460),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.ctrl = controller
        self.line = line
        self.origin_control = origin_control
        self._build_ui()
        self.CentreOnParent()
        self.ctrl.record_focus_change("line-expression-dialog", "SCRIPT")
        self.ctrl.announce(
            f"Direção expressiva de {line.speaker}. Ajuste estabilidade, estilo, velocidade ou pronúncia fonética. Enter quebra linha no dicionário; Ctrl+Enter aplica.",
            assertive=False,
        )
        schedule_safe_focus(self.txt_stability, select_all=True)

    def _build_ui(self) -> None:
        root = wx.BoxSizer(wx.VERTICAL)
        grid = wx.FlexGridSizer(rows=3, cols=2, vgap=8, hgap=10)
        grid.AddGrowableCol(1, 1)

        stab = "" if self.line.stability_override is None else f"{float(self.line.stability_override):.2f}"
        sty = "" if self.line.style_override is None else f"{float(self.line.style_override):.2f}"
        spd = "" if getattr(self.line, "speed_override", None) is None else f"{float(self.line.speed_override):.2f}"

        self.txt_stability = wx.TextCtrl(self, value=stab)
        self.txt_style = wx.TextCtrl(self, value=sty)
        self.txt_speed = wx.TextCtrl(self, value=spd)
        for lbl, ctrl, nm in (
            ("&Estabilidade Override (0.0 a 1.0, vazio=elenco):", self.txt_stability, "Estabilidade da fala"),
            ("E&xpressividade / Estilo Override (0.0 a 1.0):", self.txt_style, "Estilo da fala"),
            ("&Velocidade da Fala (0.70 a 1.20):", self.txt_speed, "Velocidade da fala"),
        ):
            ctrl.SetName(nm)
            grid.Add(wx.StaticText(self, label=lbl), 0, wx.ALIGN_CENTER_VERTICAL)
            grid.Add(ctrl, 1, wx.EXPAND)
        root.Add(grid, 0, wx.ALL | wx.EXPAND, 10)

        root.Add(wx.StaticText(self, label="&Dicionário de Pronúncia Fonética do Projeto (um termo = pronúncia por linha):"), 0, wx.LEFT | wx.RIGHT | wx.EXPAND, 10)
        lex_lines = [f"{k}={v}" for k, v in (getattr(self.ctrl.project.settings, "pronunciation_lexicon", None) or {}).items()]
        self.txt_lexicon = wx.TextCtrl(self, value="\n".join(lex_lines), style=wx.TE_MULTILINE)
        self.txt_lexicon.SetName("Dicionário de Pronúncia Fonética")
        root.Add(self.txt_lexicon, 1, wx.ALL | wx.EXPAND, 10)

        btns = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_ok = wx.Button(self, wx.ID_OK, "&Aplicar (Ctrl+Enter)")
        self.btn_cancel = wx.Button(self, wx.ID_CANCEL, "&Cancelar (Esc)")
        btns.AddStretchSpacer(1)
        btns.Add(self.btn_ok, 0, wx.RIGHT, 8)
        btns.Add(self.btn_cancel, 0)
        root.Add(btns, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)
        self.SetSizer(root)

        self.btn_ok.Bind(wx.EVT_BUTTON, lambda _e: self._apply())
        self.btn_cancel.Bind(wx.EVT_BUTTON, lambda _e: self._cancel())
        self.Bind(wx.EVT_CHAR_HOOK, self._on_hook)
        self._restore_origin_focus = bind_dialog_safe_close(
            self, origin_control=self.origin_control, origin_element_id="script-timeline-focus-zone",
            controller=self.ctrl, origin_panel="SCRIPT",
        )

    def _parse_opt_float(self, ctrl: wx.TextCtrl, lo: float, hi: float) -> Tuple[bool, Optional[float]]:
        raw = ctrl.GetValue().strip().replace(",", ".")
        if not raw:
            return True, None
        try:
            val = float(raw)
        except ValueError as exc:
            _LOGGER.warning("Valor inválido no campo numérico da fala (%s): %s", raw, exc)
            return False, None
        if not math.isfinite(val):
            return False, None
        return True, round(max(lo, min(hi, val)), 2)

    def _apply(self) -> None:
        parsed_vals: List[Optional[float]] = []
        for ctrl, lo, hi, lbl in (
            (self.txt_stability, 0.0, 1.0, "Estabilidade"),
            (self.txt_style, 0.0, 1.0, "Expressividade / Estilo"),
            (self.txt_speed, 0.7, 1.2, "Velocidade da fala"),
        ):
            ok, val = self._parse_opt_float(ctrl, lo, hi)
            if not ok:
                self.ctrl.announce(f"Valor inválido em {lbl}. Informe um número entre {lo:.2f} e {hi:.2f} ou deixe vazio.", assertive=True)
                schedule_safe_focus(ctrl, select_all=True)
                return
            parsed_vals.append(val)
        new_stab, new_sty, new_spd = parsed_vals
        self.ctrl.state.push_undo(f"Direção vocal e léxico em {self.line.speaker}")
        prev_vals = (self.line.stability_override, self.line.style_override, getattr(self.line, "speed_override", None))
        self.line.stability_override, self.line.style_override, self.line.speed_override = new_stab, new_sty, new_spd
        if (new_stab, new_sty, new_spd) != prev_vals:
            self.line.cache_hash = None
            act_trk = self.line.get_active_track() if hasattr(self.line, "get_active_track") else None
            if act_trk is not None: act_trk.cache_hash = None
            self.ctrl.audio_engine.invalidate_mix_cache()
        lex: Dict[str, str] = {}
        for row in self.txt_lexicon.GetValue().splitlines():
            if "=" in row:
                k, v = row.split("=", 1)
                if k.strip() and v.strip(): lex[k.strip()] = v.strip()
        self.ctrl.project.settings.pronunciation_lexicon = lex
        self.ctrl.state.auto_save(reason="LINE_EXPRESSION")
        self.ctrl.announce(f"Expressão de {self.line.speaker} e {len(lex)} termo(s) fonético(s) salvos.", assertive=True)
        self.EndModal(wx.ID_OK) if self.IsModal() else self.Close()
        self._restore_origin_focus()

    def _cancel(self) -> None:
        self.EndModal(wx.ID_CANCEL) if self.IsModal() else self.Close()
        self._restore_origin_focus()

    def _on_hook(self, event: wx.KeyEvent) -> None:
        code, is_rep = event.GetKeyCode(), is_auto_repeat(event)
        if code == wx.WXK_ESCAPE:
            if not is_rep: self._cancel()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not event.AltDown():
            focused = wx.Window.FindFocus()
            if event.ControlDown():
                if isinstance(focused, wx.Button) and focused is self.btn_cancel:
                    event.Skip(); return
                if not is_rep: self._apply()
                return
            if focused is self.txt_lexicon or isinstance(focused, wx.Choice) or (isinstance(focused, wx.Button) and focused is not self.btn_ok):
                event.Skip(); return
            if not is_rep: self._apply()
            return
        event.Skip()
