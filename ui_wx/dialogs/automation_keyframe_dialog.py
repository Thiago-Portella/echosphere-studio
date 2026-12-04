# Role: controller
"""Diálogo Acessível de Automação Elástica por Palavra (`W`)."""

from __future__ import annotations

from copy import deepcopy
import logging
from typing import TYPE_CHECKING, Any, Optional
import wx

from backend.services.studio_pro_service import (
    find_scene_events_at_cursor, preview_automation_ramp,
    remove_event_automation_keyframe, upsert_event_automation_keyframe,
)
from ui_wx.focus_guard import allow_tab_in_char, is_auto_repeat, schedule_safe_focus

if TYPE_CHECKING:
    from ui_wx.controller import StudioController

_LOGGER = logging.getLogger(__name__)


class AutomationKeyframeDialog(wx.Dialog):
    """Permite criar, editar, remover e pré-escutar keyframes elásticos ancorados em palavras."""

    def __init__(
        self, parent: wx.Window, controller: StudioController,
        origin_element_id: str = "script-timeline-focus-zone", origin_control: Optional[wx.Window] = None,
    ) -> None:
        super().__init__(parent, title="Automação Elástica por Palavra (W)", size=(680, 520), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.controller, self.origin_element_id, self.origin_control = controller, origin_element_id, origin_control
        self._origin_restored = False
        self.events = find_scene_events_at_cursor(self.controller.project)
        self._build_ui()
        self.CentreOnParent()
        self.controller.record_telemetry("FOCUS_CHANGE", "AutomationKeyframeDialog aberto", active_element_id="automation-event-choice")
        self.controller.announce(
            "Automação Elástica por Palavra aberta. Escolha o evento, volume, pan, filtro e rampa. "
            "Pressione P para ouvir 2 segundos antes e depois da rampa em silêncio.",
            assertive=False,
        )
        schedule_safe_focus(self.choice_event)

    def _build_ui(self) -> None:
        root = wx.BoxSizer(wx.VERTICAL)
        word_txt = self.controller.find_selected_word_text() or "palavra atual"
        lbl_top = wx.StaticText(self, label=f'Ancorando automação na palavra "{word_txt}" (move automaticamente com Ripple):')
        root.Add(lbl_top, 0, wx.ALL | wx.EXPAND, 8)

        grid = wx.FlexGridSizer(rows=7, cols=2, vgap=8, hgap=10)
        grid.AddGrowableCol(1, 1)

        ev_labels = [f"{ev.name} ({getattr(ev.layer, 'value', ev.layer)})" for ev in self.events] or ["Nenhum evento na cena"]
        self.choice_event = wx.Choice(self, choices=ev_labels)
        self.choice_event.SetName("Evento Sonoro Alvo")
        self.choice_event.SetSelection(0)
        grid.Add(wx.StaticText(self, label="&Evento Alvo:"), 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(self.choice_event, 1, wx.EXPAND)

        def _add_text_field(label: str, name: str, initial: str = "") -> wx.TextCtrl:
            ctrl = wx.TextCtrl(self, value=initial)
            ctrl.SetName(name)
            grid.Add(wx.StaticText(self, label=label), 0, wx.ALIGN_CENTER_VERTICAL)
            grid.Add(ctrl, 1, wx.EXPAND)
            return ctrl

        self.txt_gain = _add_text_field("&Volume Alvo (dB):", "Volume Alvo em dB (vazio para manter)", "-14.0")
        self.txt_pan = _add_text_field("P&an Alvo (-1 a +1):", "Pan Alvo de -1.0 a +1.0 (vazio para manter)")
        self.txt_lpf = _add_text_field("Filtro &Low-Pass (Hz):", "Filtro Low-Pass Oclusão em Hz (80 a 20000)")
        self.txt_hpf = _add_text_field("Filtro &High-Pass (Hz):", "Filtro High-Pass Corte Grave em Hz (20 a 4000)")
        self.txt_ramp = _add_text_field("Duração da &Rampa (ms):", "Duração da Rampa em milissegundos", "1000")

        self.choice_curve = wx.Choice(self, choices=["S_CURVE (Suave Cosseno)", "LINEAR (Reta)"])
        self.choice_curve.SetName("Tipo de Curva da Rampa")
        self.choice_curve.SetSelection(0)
        grid.Add(wx.StaticText(self, label="&Curva da Transição:"), 0, wx.ALIGN_CENTER_VERTICAL)
        grid.Add(self.choice_curve, 1, wx.EXPAND)

        root.Add(grid, 0, wx.ALL | wx.EXPAND, 10)

        root.Add(wx.StaticText(self, label="Pontos de Automação no Evento (Delete remove selecionado):"), 0, wx.LEFT | wx.RIGHT, 10)
        self.list_kfs = wx.ListBox(self, size=(-1, 110), style=wx.LB_SINGLE | wx.WANTS_CHARS)
        self.list_kfs.SetName("Lista de Pontos de Automação do Evento")
        root.Add(self.list_kfs, 1, wx.ALL | wx.EXPAND, 10)

        btns = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_preview = wx.Button(self, label="&Pré-escutar Rampa ±2s (P)")
        self.btn_remove = wx.Button(self, label="&Remover Ponto (Del)")
        self.btn_save = wx.Button(self, wx.ID_OK, label="&Aplicar Automação (Enter)")
        self.btn_cancel = wx.Button(self, wx.ID_CANCEL, label="&Fechar (Esc)")
        self.btn_save.SetDefault()
        for b in (self.btn_preview, self.btn_remove):
            btns.Add(b, 0, wx.RIGHT, 6)
        btns.AddStretchSpacer(1)
        btns.Add(self.btn_cancel, 0, wx.RIGHT, 6)
        btns.Add(self.btn_save, 0)
        root.Add(btns, 0, wx.ALL | wx.EXPAND, 10)
        self.SetSizer(root)

        self.choice_event.Bind(wx.EVT_CHOICE, lambda _e: self._refresh_kfs())
        self.list_kfs.Bind(wx.EVT_CHAR, allow_tab_in_char)
        self.btn_preview.Bind(wx.EVT_BUTTON, self._on_preview)
        self.btn_remove.Bind(wx.EVT_BUTTON, self._on_remove)
        self.btn_save.Bind(wx.EVT_BUTTON, self._on_apply)
        self.btn_cancel.Bind(wx.EVT_BUTTON, self._on_close)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self.Bind(wx.EVT_CLOSE, self._on_window_close)
        self._refresh_kfs()

    def _current_event(self) -> Any:
        if not self.events:
            return None
        idx = max(0, min(len(self.events) - 1, self.choice_event.GetSelection()))
        return self.events[idx]

    def _refresh_kfs(self) -> None:
        self.list_kfs.Clear()
        ev = self._current_event()
        if not ev:
            return
        for idx, kf in enumerate(getattr(ev, "automation_keyframes", None) or [], start=1):
            parts = [f"#{idx} ({kf.ramp_ms}ms, {kf.curve})"]
            if kf.target_gain_db is not None: parts.append(f"Vol {kf.target_gain_db:+.1f} dB")
            if kf.target_pan is not None: parts.append(f"Pan {int(round(kf.target_pan * 100))}%")
            if kf.lowpass_hz is not None: parts.append(f"LPF {int(round(kf.lowpass_hz))}Hz")
            if kf.highpass_hz is not None: parts.append(f"HPF {int(round(kf.highpass_hz))}Hz")
            self.list_kfs.Append(" | ".join(parts))

    @staticmethod
    def _opt_float(txt: wx.TextCtrl) -> Optional[float]:
        raw = txt.GetValue().strip().replace(",", ".")
        if not raw:
            return None
        try:
            return float(raw)
        except ValueError as exc:
            _LOGGER.debug("Valor numérico ignorado no diálogo de automação: %s", exc)
            return None

    def _field_kwargs(self, ev_id: str) -> dict:
        ramp_val = self._opt_float(self.txt_ramp)
        return {
            "event_id": ev_id, "word_id": self.controller.project.selected_word_id,
            "line_id": self.controller.project.selected_line_id,
            "ramp_ms": int(ramp_val) if ramp_val is not None else 1000,
            "curve": "LINEAR" if self.choice_curve.GetSelection() == 1 else "S_CURVE",
            "target_gain_db": self._opt_float(self.txt_gain), "target_pan": self._opt_float(self.txt_pan),
            "lowpass_hz": self._opt_float(self.txt_lpf), "highpass_hz": self._opt_float(self.txt_hpf),
        }

    def _apply_current_fields(self, auto_preview: bool = False) -> Optional[dict]:
        ev = self._current_event()
        if not ev:
            self.controller.announce("Nenhum evento ancorado na cena atual.")
            return None
        saved_redo = self.controller.state.push_undo("Automação elástica em evento")
        res = upsert_event_automation_keyframe(
            self.controller.project, self.controller.state.audio_engine, **self._field_kwargs(ev.id), auto_preview=auto_preview,
        )
        if res.get("ok"):
            self.controller.state.auto_save()
            self._refresh_kfs()
        else:
            self.controller.state.rollback_last_undo(saved_redo)
        return res

    def _on_preview(self, _event: Optional[Any] = None) -> None:
        ev = self._current_event()
        if not ev:
            return
        self.controller.silence_announcer()
        proj = self.controller.project
        temp_proj = proj.model_copy(deep=True) if hasattr(proj, "model_copy") else deepcopy(proj)
        try:
            res = upsert_event_automation_keyframe(
                temp_proj, self.controller.state.audio_engine, **self._field_kwargs(ev.id), auto_preview=False,
            )
            if not res.get("ok"): return
            kfs = getattr(ev, "automation_keyframes", None) or []
            sel = self.list_kfs.GetSelection()
            fallback_kf = kfs[sel].id if 0 <= sel < len(kfs) else (kfs[-1].id if kfs else None)
            kf_id = (res.get("keyframe") or {}).get("id") or fallback_kf
            preview_automation_ramp(temp_proj, self.controller.state.audio_engine, ev.id, kf_id)
        finally:
            inv = getattr(self.controller.state.audio_engine, "invalidate_mix_cache", None)
            if callable(inv): inv()

    def _on_remove(self, _event: Optional[Any] = None) -> None:
        ev = self._current_event()
        kfs = list(getattr(ev, "automation_keyframes", None) or []) if ev else []
        sel = self.list_kfs.GetSelection()
        if not ev or not (0 <= sel < len(kfs)):
            self.controller.announce("Selecione um ponto de automação na lista para remover.")
            return
        saved_redo = self.controller.state.push_undo("Remover ponto de automação")
        res = remove_event_automation_keyframe(self.controller.project, self.controller.state.audio_engine, ev.id, kfs[sel].id)
        if res.get("ok"):
            self.controller.state.auto_save()
        else:
            self.controller.state.rollback_last_undo(saved_redo)
        self._refresh_kfs()
        self.controller.announce(res.get("spoken") or "Ponto removido.")

    def _on_apply(self, _event: Optional[Any] = None) -> None:
        res = self._apply_current_fields(auto_preview=False)
        self._close_and_restore(wx.ID_OK, res.get("spoken", "") if res else "")

    def _on_close(self, _event: Optional[Any] = None) -> None:
        self._close_and_restore(wx.ID_CANCEL, "Editor de automação fechado.")

    def _on_window_close(self, event: wx.CloseEvent) -> None:
        self._restore_origin_focus()
        event.Skip()

    def _restore_origin_focus(self) -> None:
        if getattr(self, "_origin_restored", False):
            return
        self._origin_restored = True
        schedule_safe_focus(self.origin_control)
        self.controller.record_focus_change(self.origin_element_id)

    def _close_and_restore(self, code: int, spoken: str) -> None:
        self.EndModal(code) if self.IsModal() else self.Close()
        self._restore_origin_focus()
        if spoken:
            self.controller.announce(spoken)

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code, focused, is_rep = event.GetKeyCode(), wx.Window.FindFocus(), is_auto_repeat(event)
        if code == wx.WXK_ESCAPE:
            if not is_rep:
                self._on_close()
            return
        if code == ord("P") and not isinstance(focused, wx.TextCtrl) and not event.ControlDown() and not event.AltDown():
            if not is_rep:
                self._on_preview()
            return
        if code == wx.WXK_DELETE and focused is self.list_kfs:
            if not is_rep:
                self._on_remove()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not event.AltDown():
            if isinstance(focused, wx.Choice) and not event.ControlDown():
                event.Skip(); return
            if isinstance(focused, wx.Button) and focused is not getattr(self, "btn_save", None):
                event.Skip(); return
            if (event.ControlDown() or not isinstance(focused, (wx.Button, wx.Choice)) or focused is getattr(self, "btn_save", None)) and not is_rep:
                self._on_apply()
            return
        event.Skip()
