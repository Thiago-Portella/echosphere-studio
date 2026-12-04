# Role: controller
"""Editor cirúrgico não-destrutivo de efeito sonoro ancorado (`E` / `F2` em `Alt+2`)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Optional
import wx

from backend.engine.sfx_surgical_dsp_policy import VALID_FADE_CURVES, apply_surgical_sfx_transform
from backend.models.project import AnchoredEvent
from ui_wx.focus_guard import is_auto_repeat, schedule_safe_focus

if TYPE_CHECKING:
    from ui_wx.controller import StudioController


class SfxSurgicalEditorDialog(wx.Dialog):
    """Edita Trim Start/End, Sync Point, Pitch, Velocidade, Reverse, Curva de Fade e Sidechain."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        event: AnchoredEvent,
        origin_control: Optional[wx.Window] = None,
        origin_element_id: str = "scene-events-manager-list",
    ) -> None:
        super().__init__(
            parent,
            title=f"Editor Cirúrgico do Efeito — {event.name}",
            size=(620, 470),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.ctrl = controller
        self.event = event
        self.origin_control = origin_control
        self.origin_element_id = origin_element_id
        self._origin_restored = False
        self._build_ui()
        self.CentreOnParent()
        self.ctrl.record_focus_change("sfx-surgical-editor-dialog", "SCRIPT")
        self.ctrl.announce(
            f"Editor cirúrgico de {event.name}. Tab navega campos, P ouve prévia silenciosa, Enter salva.",
            assertive=False,
        )
        schedule_safe_focus(self.txt_trim_start, select_all=True)

    def _build_ui(self) -> None:
        root = wx.BoxSizer(wx.VERTICAL)
        grid = wx.FlexGridSizer(rows=8, cols=2, vgap=8, hgap=10)
        grid.AddGrowableCol(1, 1)

        def _row(label: str, ctrl: wx.Control, name: str) -> None:
            ctrl.SetName(name)
            grid.Add(wx.StaticText(self, label=label), 0, wx.ALIGN_CENTER_VERTICAL)
            grid.Add(ctrl, 1, wx.EXPAND)

        ev = self.event
        self.txt_trim_start = wx.TextCtrl(self, value=str(int(getattr(ev, "trim_start_ms", 0) or 0)))
        self.txt_trim_end = wx.TextCtrl(self, value=str(int(getattr(ev, "trim_end_ms", 0) or 0)))
        self.txt_sync_ms = wx.TextCtrl(self, value=str(int(getattr(ev, "sync_point_ms", 0) or 0)))
        self.txt_pitch = wx.TextCtrl(self, value=f"{float(getattr(ev, 'pitch_semitones', 0.0) or 0.0):.1f}")
        self.txt_speed = wx.TextCtrl(self, value=f"{float(getattr(ev, 'speed_ratio', 1.0) or 1.0):.2f}")
        self.chk_reverse = wx.CheckBox(self, label="Inverter Áudio (&Reverse)")
        self.chk_reverse.SetValue(bool(getattr(ev, "reverse", False)))
        cur_curve = str(getattr(ev, "fade_curve", "S_CURVE") or "S_CURVE").upper()
        self.choice_curve = wx.Choice(self, choices=list(VALID_FADE_CURVES))
        self.choice_curve.SetSelection(list(VALID_FADE_CURVES).index(cur_curve) if cur_curve in VALID_FADE_CURVES else 0)
        self.txt_sidechain = wx.TextCtrl(self, value=f"{float(getattr(ev, 'sidechain_duck_db', 0.0) or 0.0):.1f}")

        _row("Início do Corte / Trim &Start (ms):", self.txt_trim_start, "Início do corte em milissegundos")
        _row("Fim do Corte / Trim &End (ms, 0=fim):", self.txt_trim_end, "Fim do corte em milissegundos")
        _row("Ponto de &Impacto / Sync Point (ms):", self.txt_sync_ms, "Ponto de impacto em milissegundos")
        _row("&Afinação / Pitch (-12 a +12 semitons):", self.txt_pitch, "Afinação em semitons")
        _row("&Velocidade / Time-Stretch (0.5 a 2.0):", self.txt_speed, "Velocidade de reprodução")
        grid.Add(wx.StaticText(self, label="Direção Temporal:"), 0, wx.ALIGN_CENTER_VERTICAL)
        self.chk_reverse.SetName("Inverter Áudio Reverso")
        grid.Add(self.chk_reverse, 1, wx.EXPAND)
        _row("&Curva de Fade-In / Fade-Out:", self.choice_curve, "Curva de desvanecimento")
        _row("Sidechain &Ducking na Trilha (0 a -24 dB):", self.txt_sidechain, "Atenuação lateral na música e ambiência")

        root.Add(grid, 1, wx.ALL | wx.EXPAND, 12)
        btn_row = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_preview = wx.Button(self, wx.ID_ANY, "&Ouvir Prévia (P)")
        self.btn_ok = wx.Button(self, wx.ID_OK, "&Salvar (Enter)")
        self.btn_cancel = wx.Button(self, wx.ID_CANCEL, "&Cancelar (Esc)")
        self.btn_ok.SetDefault()
        btn_row.Add(self.btn_preview, 0, wx.RIGHT, 8)
        btn_row.AddStretchSpacer(1)
        btn_row.Add(self.btn_ok, 0, wx.RIGHT, 8)
        btn_row.Add(self.btn_cancel, 0)
        root.Add(btn_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 12)

        self.SetSizer(root)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self.Bind(wx.EVT_CLOSE, self._on_window_close)
        self.btn_preview.Bind(wx.EVT_BUTTON, lambda _e: self._preview_surgical())
        self.btn_ok.Bind(wx.EVT_BUTTON, lambda _e: self._save_and_close())
        self.btn_cancel.Bind(wx.EVT_BUTTON, lambda _e: self._cancel())

    def _parse_values(self) -> dict[str, Any]:
        def _flt(txt: wx.TextCtrl, default: float, lo: float, hi: float) -> float:
            try:
                return max(lo, min(hi, float(txt.GetValue().replace(",", ".").strip())))
            except ValueError:
                return default

        def _int(txt: wx.TextCtrl, default: int, lo: int, hi: int) -> int:
            try:
                return max(lo, min(hi, int(float(txt.GetValue().replace(",", ".").strip()))))
            except ValueError:
                return default

        return {
            "trim_start_ms": _int(self.txt_trim_start, 0, 0, 3600000),
            "trim_end_ms": _int(self.txt_trim_end, 0, 0, 3600000),
            "sync_point_ms": _int(self.txt_sync_ms, 0, 0, 3600000),
            "pitch_semitones": round(_flt(self.txt_pitch, 0.0, -12.0, 12.0), 2),
            "speed_ratio": round(_flt(self.txt_speed, 1.0, 0.5, 2.0), 3),
            "reverse": bool(self.chk_reverse.GetValue()),
            "fade_curve": VALID_FADE_CURVES[max(0, self.choice_curve.GetSelection())],
            "sidechain_duck_db": round(_flt(self.txt_sidechain, 0.0, -24.0, 0.0), 1),
        }

    def _preview_surgical(self) -> None:
        self.ctrl.silence_announcer()
        eng = self.ctrl.audio_engine
        raw = eng._load_wav_cached(self.event.asset_path) if self.event.asset_path else None
        if raw is None or raw.shape[0] == 0:
            self.ctrl.announce("Arquivo de áudio do efeito indisponível para prévia.", assertive=True)
            return
        vals = self._parse_values()
        raw_fi = getattr(self.event, "fade_in_ms", None)
        raw_fo = getattr(self.event, "fade_out_ms", None)
        buf = apply_surgical_sfx_transform(
            raw,
            sample_rate=int(eng.sr),
            trim_start_ms=vals["trim_start_ms"],
            trim_end_ms=vals["trim_end_ms"],
            reverse=vals["reverse"],
            speed_ratio=vals["speed_ratio"],
            pitch_semitones=vals["pitch_semitones"],
            fade_in_ms=20 if raw_fi is None else int(raw_fi),
            fade_out_ms=80 if raw_fo is None else int(raw_fo),
            fade_curve=vals["fade_curve"],
        )
        if buf.shape[0] > 0:
            eng._play_buffer_nonblocking(buf, abs_start_ms=None, loop=False)

    def _save_and_close(self) -> None:
        vals = self._parse_values()
        self.ctrl.state.push_undo(f"Edição cirúrgica em '{self.event.name}'")
        for k, v in vals.items():
            setattr(self.event, k, v)
        self.ctrl.audio_engine.invalidate_mix_cache()
        self.ctrl.state.auto_save(reason="SFX_SURGICAL")
        self.ctrl.record_telemetry("STATE_MUTATION", f"Ajustes cirúrgicos salvos em '{self.event.name}'", details={"event_id": self.event.id, **vals})
        self.ctrl.announce(
            f"Ajustes cirúrgicos salvos em {self.event.name}: pitch {vals['pitch_semitones']:+.1f} st, velocidade {vals['speed_ratio']:.2f}x.",
            assertive=True,
        )
        self.EndModal(wx.ID_OK) if self.IsModal() else self.Close()
        self._restore_origin_focus()

    def _cancel(self) -> None:
        self.EndModal(wx.ID_CANCEL) if self.IsModal() else self.Close()
        self._restore_origin_focus()

    def _on_window_close(self, event: wx.CloseEvent) -> None:
        self._restore_origin_focus()
        event.Skip()

    def _restore_origin_focus(self) -> None:
        if getattr(self, "_origin_restored", False):
            return
        self._origin_restored = True
        self.ctrl.record_focus_change(self.origin_element_id, self.ctrl.active_panel)
        schedule_safe_focus(self.origin_control)

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code, focused, is_rep = event.GetKeyCode(), wx.Window.FindFocus(), is_auto_repeat(event)
        if code == wx.WXK_ESCAPE:
            if not is_rep:
                self._cancel()
            return
        if code == ord("P") and not isinstance(focused, wx.TextCtrl) and not event.ControlDown() and not event.AltDown():
            if not is_rep:
                self._preview_surgical()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not event.ControlDown() and not event.AltDown():
            if isinstance(focused, wx.Choice) or (isinstance(focused, wx.Button) and focused is not getattr(self, "btn_ok", None)):
                event.Skip()
                return
            if not is_rep:
                self._save_and_close()
            return
        event.Skip()
