from __future__ import annotations

import unicodedata
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple
import wx

from backend.main import (
    SfxEventUpdateRequest,
    SfxRemoveRequest,
    remove_anchored_sfx,
    update_anchored_sfx_event,
)
from backend.models.project import AnchoredEvent, Scene, StemLayer
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog

if TYPE_CHECKING:
    from ui_wx.controller import StudioController


def _norm(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in nfkd if not unicodedata.combining(c)).lower().strip()


class SceneEventsManagerDialog(wx.Dialog):
    """
    Gerenciador e Editor In-Place de Efeitos Sonoros Ancorados na Cena (Ctrl+Tab / Shift+E no Roteiro Vivo):
    - Setas Cima/Baixo: navega pelos efeitos ancorados na cena atual
    - Enter: salta o cursor do Roteiro Vivo para a fala/palavra ancorada e fecha
    - Espaço: alterna Ativo / Mudo no efeito selecionado
    - Esquerda / Direita (ou [ / ]): ajusta Volume em dB (-1/+1 dB, Shift = -3/+3 dB) com Silêncio Cirúrgico do NVDA + Audition In-Place
    - , / . (ou < / >): ajusta Pan (-10%/+10%, Shift = 20%)
    - O / Shift+O / Ctrl+O: ajusta Antecedência / Pre-Roll (offset_ms) com atualização automática de Ripple
    - M / Shift+M: alterna Modo de Entrada (Abrir Espaço Ripple <-> Sobrepor na fala anterior)
    - L / Shift+L / Ctrl+L: alterna Camada (SFX, AMBIENCE, MUSIC)
    - P: pré-escuta no contexto da voz (Audition in Place)
    - Delete / Shift+Delete: remove o efeito ancorado (revertendo Ripple)
    - Digite no campo de filtro (Ctrl+F) para filtrar efeitos por nome ou palavra
    """

    PREROLL_OPTIONS: List[Tuple[int, str]] = [
        (0, "0.0s (Sincronizado na palavra)"),
        (-500, "-0.5s antes da palavra"),
        (-1000, "-1.0s antes da palavra"),
        (-1500, "-1.5s antes da palavra"),
        (-2000, "-2.0s antes da palavra"),
        (-3000, "-3.0s antes da palavra"),
        (-5000, "-5.0s antes da palavra"),
        (-8000, "-8.0s antes da palavra"),
        (-10000, "-10.0s antes da palavra"),
        (500, "+0.5s depois da palavra"),
        (1000, "+1.0s depois da palavra"),
    ]

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        scene_id: Optional[str] = None,
        scene: Optional[Scene] = None,
        initial_event_id: Optional[str] = None,
        origin_element_id: str = "script-timeline-focus-zone",
        origin_control: Optional[wx.Window] = None,
    ) -> None:
        super().__init__(
            parent,
            title="Gerenciador de Efeitos Sonoros da Cena (Ctrl+Tab)",
            size=(920, 520),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.ctrl = controller
        self.scene_id = scene_id or (scene.id if scene else controller.project.selected_scene_id) or ""
        self.selected_event_id: Optional[str] = initial_event_id
        self.origin_element_id = origin_element_id
        self.origin_control: Optional[wx.Window] = origin_control
        self.jump_target: Optional[Tuple[str, Optional[str], Optional[str], str]] = None
        self.filtered_events: List[AnchoredEvent] = []
        self.selected_index: int = 0

        self._build_ui()
        self.refresh_events(preserve_event_id=initial_event_id)
        self.CentreOnParent()

        scene = self._find_scene()
        sc_title = scene.title if scene else "Cena"
        self.ctrl.record_telemetry(
            "FOCUS_CHANGE",
            f"Gerenciador de Efeitos da Cena aberto ({sc_title}, {len(self.filtered_events)} efeitos)",
            active_element_id="scene-events-manager-list",
        )
        self.ctrl.announce(
            f"Gerenciador de Efeitos da {sc_title} ({len(self.filtered_events)} efeitos). "
            f"Setas Cima e Baixo navegam, Enter salta para a palavra, Espaço muta, Esquerda e Direita ajustam volume em silêncio, "
            f"O ajusta antecedência, M alterna Ripple ou Sobrepor, L muda camada, P ouve no contexto, Delete remove.",
            assertive=False,
        )
        wx.CallLater(30, self._focus_list_initial)

    def _focus_list_initial(self) -> None:
        if self and self.list_ctrl:
            self.list_ctrl.SetFocus()

    def _find_scene(self) -> Optional[Scene]:
        for act in self.ctrl.project.acts:
            for sc in act.scenes:
                if sc.id == self.scene_id:
                    return sc
        if self.ctrl.project.acts and self.ctrl.project.acts[0].scenes:
            return self.ctrl.project.acts[0].scenes[0]
        return None

    def _resolve_event_anchor_info(self, evt: AnchoredEvent) -> Tuple[Optional[str], Optional[str], str, str]:
        """Retorna (line_id, word_id, speaker, word_text)."""
        if evt.anchor_word_id:
            _, ln, w = self.ctrl.audio_engine.find_word_by_id(self.ctrl.project, evt.anchor_word_id)
            if ln and w:
                return ln.id, w.id, ln.speaker, w.text
        sc = self._find_scene()
        if sc and sc.lines:
            ln0 = sc.lines[0]
            w0 = ln0.words[0] if ln0.words else None
            return ln0.id, (w0.id if w0 else None), ln0.speaker, (w0.text if w0 else "início da cena")
        return None, None, "CENA", "início da cena"

    def _build_ui(self) -> None:
        root = wx.BoxSizer(wx.VERTICAL)

        self.lbl_header = wx.StaticText(
            self,
            label="Efeitos Sonoros, Ambiências e Trilhas Ancorados na Cena",
        )
        root.Add(self.lbl_header, 0, wx.ALL | wx.EXPAND, 8)

        filter_row = wx.BoxSizer(wx.HORIZONTAL)
        lbl_search = wx.StaticText(self, label="&Filtrar efeitos (Ctrl+F):")
        self.txt_filter = wx.TextCtrl(self)
        self.txt_filter.SetName("Filtrar efeitos sonoros da cena")
        self.txt_filter.Bind(wx.EVT_TEXT, self._on_filter_text)
        self.txt_filter.Bind(wx.EVT_KEY_DOWN, self._on_filter_key_down)
        filter_row.Add(lbl_search, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        filter_row.Add(self.txt_filter, 1, wx.EXPAND)
        root.Add(filter_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

        self.list_ctrl = wx.ListCtrl(
            self,
            style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN,
        )
        self.list_ctrl.SetName("Lista de Efeitos Sonoros Ancorados na Cena")
        self.list_ctrl.InsertColumn(0, "#", width=40)
        self.list_ctrl.InsertColumn(1, "Efeito Sonoro", width=210)
        self.list_ctrl.InsertColumn(2, "Camada (L)", width=95)
        self.list_ctrl.InsertColumn(3, "Palavra Âncora", width=155)
        self.list_ctrl.InsertColumn(4, "Volume", width=85)
        self.list_ctrl.InsertColumn(5, "Pan", width=80)
        self.list_ctrl.InsertColumn(6, "Antecedência (O)", width=110)
        self.list_ctrl.InsertColumn(7, "Modo (M)", width=95)
        self.list_ctrl.InsertColumn(8, "Estado", width=70)

        self.list_ctrl.Bind(wx.EVT_KEY_DOWN, self._on_list_key_down)
        self.list_ctrl.Bind(wx.EVT_CHAR, self._on_list_char)
        self.list_ctrl.Bind(wx.EVT_CONTEXT_MENU, self._on_context_menu)
        root.Add(self.list_ctrl, 1, wx.ALL | wx.EXPAND, 8)

        btn_row = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_jump = wx.Button(self, wx.ID_OK, "Ir para &Palavra (Enter)")
        self.btn_preview = wx.Button(self, wx.ID_ANY, "Ouvir no &Contexto (P)")
        self.btn_mute = wx.Button(self, wx.ID_ANY, "Ativar/&Mutar (Espaço)")
        self.btn_mode = wx.Button(self, wx.ID_ANY, "Alternar &Ripple/Sobrepor (M)")
        self.btn_delete = wx.Button(self, wx.ID_ANY, "&Remover Efeito (Del)")
        self.btn_close = wx.Button(self, wx.ID_CANCEL, "&Fechar (Esc)")

        self.btn_jump.Bind(wx.EVT_BUTTON, lambda _e: self._jump_to_selected_and_close())
        self.btn_preview.Bind(wx.EVT_BUTTON, lambda _e: self._preview_selected())
        self.btn_mute.Bind(wx.EVT_BUTTON, lambda _e: self._toggle_mute_selected())
        self.btn_mode.Bind(wx.EVT_BUTTON, lambda _e: self._toggle_entry_mode_selected())
        self.btn_delete.Bind(wx.EVT_BUTTON, lambda _e: self._delete_selected())
        self.btn_close.Bind(wx.EVT_BUTTON, lambda _e: self._close_cancel())

        for b in (self.btn_jump, self.btn_preview, self.btn_mute, self.btn_mode, self.btn_delete, self.btn_close):
            btn_row.Add(b, 0, wx.RIGHT, 6)
        root.Add(btn_row, 0, wx.ALL | wx.ALIGN_RIGHT, 8)

        self.SetSizer(root)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)

    def refresh_events(self, preserve_event_id: Optional[str] = None) -> None:
        scene = self._find_scene()
        all_events = list(getattr(scene, "scene_events", []) or []) if scene else []
        q = _norm(self.txt_filter.GetValue() if hasattr(self, "txt_filter") else "")

        if q:
            filtered: List[AnchoredEvent] = []
            for ev in all_events:
                _, _, spk, w_txt = self._resolve_event_anchor_info(ev)
                hay = _norm(f"{ev.name} {ev.layer.value} {spk} {w_txt}")
                if q in hay:
                    filtered.append(ev)
            self.filtered_events = filtered
        else:
            self.filtered_events = all_events

        target_id = preserve_event_id or self.selected_event_id
        self.list_ctrl.Freeze()
        try:
            self.list_ctrl.DeleteAllItems()
            new_sel = 0
            for idx, ev in enumerate(self.filtered_events):
                _, _, spk, w_txt = self._resolve_event_anchor_info(ev)
                pan_pct = int(round((ev.pan or 0.0) * 100))
                pan_str = "Centro" if pan_pct == 0 else (f"{abs(pan_pct)}% Esq" if pan_pct < 0 else f"{pan_pct}% Dir")
                off_ms = int(getattr(ev, "offset_ms", 0) or 0)
                off_str = "0.0s (no ponto)" if off_ms == 0 else f"{off_ms / 1000.0:+.1f}s"
                mode_str = "Ripple" if str(getattr(ev, "entry_mode", "RIPPLE")).upper() != "OVERLAP" else "Sobrepor"
                state_str = "Mudo" if ev.muted else "Ativo"

                row = self.list_ctrl.InsertItem(idx, str(idx + 1))
                self.list_ctrl.SetItem(row, 1, ev.name)
                self.list_ctrl.SetItem(row, 2, ev.layer.value)
                self.list_ctrl.SetItem(row, 3, f"{w_txt} ({spk})")
                self.list_ctrl.SetItem(row, 4, f"{ev.gain_db:+.1f} dB")
                self.list_ctrl.SetItem(row, 5, pan_str)
                self.list_ctrl.SetItem(row, 6, off_str)
                self.list_ctrl.SetItem(row, 7, mode_str)
                self.list_ctrl.SetItem(row, 8, state_str)
                if target_id and ev.id == target_id:
                    new_sel = idx

            if self.filtered_events:
                self.selected_index = max(0, min(new_sel, len(self.filtered_events) - 1))
                self.selected_event_id = self.filtered_events[self.selected_index].id
                self.list_ctrl.Select(self.selected_index)
                self.list_ctrl.Focus(self.selected_index)
            else:
                self.selected_index = 0
                self.selected_event_id = None
        finally:
            self.list_ctrl.Thaw()

        sc_title = scene.title if scene else "Cena"
        self.lbl_header.SetLabel(
            f"{sc_title} — {len(self.filtered_events)} efeito(s) ancorado(s) "
            f"[Espaço=Mutar | Setas Esq/Dir=Volume dB | O=Antecedência | M=Ripple/Sobrepor | L=Camada | P=Ouvir | Del=Remover]"
        )

    def _current_event(self) -> Optional[AnchoredEvent]:
        if not self.filtered_events:
            return None
        idx = max(0, min(self.selected_index, len(self.filtered_events) - 1))
        return self.filtered_events[idx]

    def format_event_speech(self, ev: AnchoredEvent, index: Optional[int] = None) -> str:
        _, _, spk, w_txt = self._resolve_event_anchor_info(ev)
        pos_str = f"{index + 1} de {len(self.filtered_events)}: " if index is not None else ""
        state_str = "Mudo" if ev.muted else "Ativo"
        off_ms = int(getattr(ev, "offset_ms", 0) or 0)
        off_str = "no ponto da palavra" if off_ms == 0 else f"antecedência {off_ms / 1000.0:+.1f}s"
        mode_str = "Ripple" if str(getattr(ev, "entry_mode", "RIPPLE")).upper() != "OVERLAP" else "Sobrepor"
        pan_pct = int(round((ev.pan or 0.0) * 100))
        pan_str = "" if pan_pct == 0 else (f", Pan {abs(pan_pct)}% Esq" if pan_pct < 0 else f", Pan {pan_pct}% Dir")
        return (
            f"{pos_str}{ev.name} [{ev.layer.value}, {state_str}] — "
            f"Palavra '{w_txt}' ({spk}), Volume {ev.gain_db:+.1f} dB{pan_str}, {off_str} ({mode_str})."
        )

    def _on_filter_text(self, _event: wx.CommandEvent) -> None:
        self.refresh_events()
        if self.filtered_events:
            ev = self.filtered_events[0]
            self.ctrl.announce(self.format_event_speech(ev, 0), assertive=False)
        else:
            self.ctrl.announce("Nenhum efeito ancorado corresponde ao filtro.", assertive=False)

    def _on_filter_key_down(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        if code in (wx.WXK_DOWN, wx.WXK_UP):
            self.list_ctrl.SetFocus()
            self._move_selection(1 if code == wx.WXK_DOWN else -1)
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._jump_to_selected_and_close()
            return
        event.Skip()

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        ctrl = event.ControlDown()
        shift = event.ShiftDown()
        if code == wx.WXK_ESCAPE:
            self._close_cancel()
            return
        if ctrl and not shift and code == ord("F"):
            self.txt_filter.SetFocus()
            self.txt_filter.SelectAll()
            self.ctrl.announce("Campo de filtro de efeitos focado.", assertive=True)
            return
        if ctrl and not shift and code == ord("Z"):
            res = self.ctrl.undo()
            self.refresh_events()
            self.ctrl.announce(res.get("spoken", "Desfeito."), assertive=True)
            return
        if (ctrl and not shift and code == ord("Y")) or (ctrl and shift and code == ord("Z")):
            res = self.ctrl.redo()
            self.refresh_events()
            self.ctrl.announce(res.get("spoken", "Refeito."), assertive=True)
            return
        event.Skip()

    def _on_list_char(self, event: wx.KeyEvent) -> None:
        # Bloqueia EVT_CHAR nativo do ListCtrl para impedir busca incremental do Windows (Regra 1 AGENTS.md)
        if event.GetKeyCode() == wx.WXK_TAB:
            event.Skip()

    def _move_selection(self, step: int) -> None:
        if not self.filtered_events:
            self.ctrl.announce("Nenhum efeito ancorado nesta cena.", assertive=True)
            return
        self.selected_index = (self.selected_index + step) % len(self.filtered_events)
        ev = self.filtered_events[self.selected_index]
        self.selected_event_id = ev.id
        self.list_ctrl.Select(self.selected_index)
        self.list_ctrl.Focus(self.selected_index)
        self.ctrl.announce(self.format_event_speech(ev, self.selected_index), assertive=True)

    def _on_list_key_down(self, event: wx.KeyEvent) -> None:
        if event.IsAutoRepeat() and event.GetKeyCode() in (
            wx.WXK_CONTROL,
            wx.WXK_SHIFT,
            wx.WXK_ALT,
        ):
            return

        code = event.GetKeyCode()
        ctrl = event.ControlDown()
        shift = event.ShiftDown()
        alt = event.AltDown()

        if code == wx.WXK_DOWN and not ctrl and not alt:
            self._move_selection(1)
            return
        if code == wx.WXK_UP and not ctrl and not alt:
            self._move_selection(-1)
            return
        if code == wx.WXK_HOME:
            if self.filtered_events:
                self.selected_index = 0
                self._move_selection(0)
            return
        if code == wx.WXK_END:
            if self.filtered_events:
                self.selected_index = len(self.filtered_events) - 1
                self._move_selection(0)
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._jump_to_selected_and_close()
            return
        if code == wx.WXK_SPACE and not ctrl:
            self._toggle_mute_selected()
            return
        if code in (wx.WXK_LEFT, ord("[")) and not ctrl and not alt:
            self._adjust_gain_selected(-3.0 if shift else -1.0)
            return
        if code in (wx.WXK_RIGHT, ord("]")) and not ctrl and not alt:
            self._adjust_gain_selected(3.0 if shift else 1.0)
            return
        if code in (ord(","), ord("<")) and not ctrl:
            self._adjust_pan_selected(-0.2 if shift else -0.1)
            return
        if code in (ord("."), ord(">")) and not ctrl:
            self._adjust_pan_selected(0.2 if shift else 0.1)
            return
        if code == ord("O"):
            if ctrl:
                self._open_offset_dropdown()
            else:
                self._adjust_offset_selected(500 if shift else -500)
            return
        if code == ord("M") and not ctrl:
            self._toggle_entry_mode_selected()
            return
        if code == ord("L"):
            if ctrl:
                self._open_layer_dropdown()
            else:
                self._cycle_layer_selected(-1 if shift else 1)
            return
        if code == ord("P") and not ctrl:
            self._preview_selected()
            return
        if code in (wx.WXK_DELETE, wx.WXK_BACK):
            self._delete_selected()
            return
        if code == wx.WXK_TAB and not ctrl:
            self._move_selection(-1 if shift else 1)
            return

        event.Skip()

    def _toggle_mute_selected(self) -> None:
        ev = self._current_event()
        if not ev:
            return
        res = update_anchored_sfx_event(
            SfxEventUpdateRequest(
                event_id=ev.id,
                muted=not bool(ev.muted),
                active_panel="SCRIPT",
            )
        )
        self.refresh_events(preserve_event_id=ev.id)
        updated = self._current_event()
        if updated:
            state_lbl = "Mudo (Silenciado)" if updated.muted else "Ativo"
            self.ctrl.announce(f"{updated.name}: {state_lbl}.", assertive=True)
        else:
            self.ctrl.announce(res.get("spoken", "Estado atualizado."), assertive=True)

    def _adjust_gain_selected(self, delta_db: float) -> None:
        """
        Regra 2 AGENTS.md (Silêncio Cirúrgico do Leitor de Telas):
        Calar o NVDA durante o ajuste de volume com Audition In-Place, falando APENAS ao bater no limite (-60 / +24 dB).
        """
        ev = self._current_event()
        if not ev:
            return
        self.ctrl.silence_announcer()
        res = update_anchored_sfx_event(
            SfxEventUpdateRequest(
                event_id=ev.id,
                delta_gain_db=delta_db,
                auto_preview=True,
                active_panel="SCRIPT",
            )
        )
        self.refresh_events(preserve_event_id=ev.id)
        if res.get("hit_limit") and res.get("limit_spoken"):
            self.ctrl.announce(res["limit_spoken"], assertive=True)

    def _adjust_pan_selected(self, delta_pan: float) -> None:
        ev = self._current_event()
        if not ev:
            return
        res = update_anchored_sfx_event(
            SfxEventUpdateRequest(
                event_id=ev.id,
                delta_pan=delta_pan,
                auto_preview=True,
                active_panel="SCRIPT",
            )
        )
        self.refresh_events(preserve_event_id=ev.id)
        updated = self._current_event()
        if updated:
            pan_pct = int(round(updated.pan * 100))
            pan_str = "Centro (0%)" if pan_pct == 0 else (f"{abs(pan_pct)}% Esquerda" if pan_pct < 0 else f"{pan_pct}% Direita")
            self.ctrl.announce(f"Pan de {updated.name}: {pan_str}.", assertive=True)
        else:
            self.ctrl.announce(res.get("spoken", "Pan ajustado."), assertive=True)

    def _adjust_offset_selected(self, delta_ms: int) -> None:
        ev = self._current_event()
        if not ev:
            return
        res = update_anchored_sfx_event(
            SfxEventUpdateRequest(
                event_id=ev.id,
                delta_offset_ms=delta_ms,
                auto_preview=True,
                active_panel="SCRIPT",
            )
        )
        self.refresh_events(preserve_event_id=ev.id)
        updated = self._current_event()
        if updated:
            off_s = updated.offset_ms / 1000.0
            mode_s = "abrindo espaço com Ripple" if updated.entry_mode != "OVERLAP" else "sobrepondo fala anterior"
            self.ctrl.announce(
                f"Antecedência de {updated.name}: {off_s:+.1f}s ({mode_s}).",
                assertive=True,
            )
        else:
            self.ctrl.announce(res.get("spoken", "Antecedência ajustada."), assertive=True)

    def _open_offset_dropdown(self) -> None:
        ev = self._current_event()
        if not ev:
            return
        items = [(str(ms), label) for ms, label in self.PREROLL_OPTIONS]
        cur_id = str(int(getattr(ev, "offset_ms", 0) or 0))
        dlg = CycleDropdownDialog(
            self,
            title=f"Antecedência / Pre-Roll — {ev.name}",
            items=items,
            selected_id=cur_id,
            controller=self.ctrl,
        )
        if dlg.ShowModal() == wx.ID_OK and dlg.selected_id is not None:
            new_off = int(dlg.selected_id)
            update_anchored_sfx_event(
                SfxEventUpdateRequest(
                    event_id=ev.id,
                    offset_ms=new_off,
                    auto_preview=True,
                    active_panel="SCRIPT",
                )
            )
            self.refresh_events(preserve_event_id=ev.id)
            updated = self._current_event()
            if updated:
                self.ctrl.announce(
                    f"Antecedência de {updated.name} definida para {updated.offset_ms / 1000.0:+.1f}s.",
                    assertive=True,
                )
        dlg.Destroy()
        wx.CallLater(30, self._focus_list_initial)

    def _toggle_entry_mode_selected(self) -> None:
        ev = self._current_event()
        if not ev:
            return
        cur_mode = str(getattr(ev, "entry_mode", "RIPPLE") or "RIPPLE").upper()
        next_mode = "OVERLAP" if cur_mode != "OVERLAP" else "RIPPLE"
        update_anchored_sfx_event(
            SfxEventUpdateRequest(
                event_id=ev.id,
                entry_mode=next_mode,
                auto_preview=False,
                active_panel="SCRIPT",
            )
        )
        self.refresh_events(preserve_event_id=ev.id)
        updated = self._current_event()
        if updated:
            mode_desc = (
                "Abrir Espaço na Timeline (Ripple)"
                if updated.entry_mode == "RIPPLE"
                else "Sobrepor na Fala Anterior (Overlap)"
            )
            self.ctrl.announce(f"Modo de entrada de {updated.name}: {mode_desc}.", assertive=True)

    def _cycle_layer_selected(self, step: int) -> None:
        ev = self._current_event()
        if not ev:
            return
        order = [StemLayer.SFX, StemLayer.AMBIENCE, StemLayer.MUSIC]
        cur_idx = order.index(ev.layer) if ev.layer in order else 0
        next_layer = order[(cur_idx + step) % len(order)]
        update_anchored_sfx_event(
            SfxEventUpdateRequest(
                event_id=ev.id,
                layer=next_layer,
                auto_preview=False,
                active_panel="SCRIPT",
            )
        )
        self.refresh_events(preserve_event_id=ev.id)
        updated = self._current_event()
        if updated:
            self.ctrl.announce(f"Camada alterada para {updated.layer.value}: {updated.name}.", assertive=True)

    def _open_layer_dropdown(self) -> None:
        ev = self._current_event()
        if not ev:
            return
        items = [
            (StemLayer.SFX.value, "SFX — Efeito Sonoro Pontual"),
            (StemLayer.AMBIENCE.value, "AMBIENCE — Ambiência Contínua em Loop"),
            (StemLayer.MUSIC.value, "MUSIC — Trilha Musical com Auto-Ducking"),
        ]
        dlg = CycleDropdownDialog(
            self,
            title=f"Camada de Destino — {ev.name}",
            items=items,
            selected_id=ev.layer.value,
            controller=self.ctrl,
        )
        if dlg.ShowModal() == wx.ID_OK and dlg.selected_id:
            target_l = next((l for l in StemLayer if l.value == dlg.selected_id), StemLayer.SFX)
            update_anchored_sfx_event(
                SfxEventUpdateRequest(
                    event_id=ev.id,
                    layer=target_l,
                    active_panel="SCRIPT",
                )
            )
            self.refresh_events(preserve_event_id=ev.id)
            updated = self._current_event()
            if updated:
                self.ctrl.announce(f"Camada definida para {updated.layer.value}.", assertive=True)
        dlg.Destroy()
        wx.CallLater(30, self._focus_list_initial)

    def _preview_selected(self) -> None:
        ev = self._current_event()
        if not ev:
            return
        res = update_anchored_sfx_event(
            SfxEventUpdateRequest(
                event_id=ev.id,
                auto_preview=True,
                active_panel="SCRIPT",
            )
        )
        self.ctrl.announce(f"Ouvindo {ev.name} no contexto da voz.", assertive=True)

    def _delete_selected(self) -> None:
        ev = self._current_event()
        if not ev:
            return
        res = remove_anchored_sfx(
            SfxRemoveRequest(
                event_id=ev.id,
                scene_id=self.scene_id,
                active_panel="SCRIPT",
            )
        )
        self.refresh_events()
        spoken = res.get("spoken", "Efeito removido.")
        if self.filtered_events:
            nxt = self._current_event()
            if nxt:
                spoken += f" Agora em: {self.format_event_speech(nxt, self.selected_index)}"
        else:
            spoken += " Nenhum efeito restante na cena."
        self.ctrl.announce(spoken, assertive=True)

    def _jump_to_selected_and_close(self) -> None:
        ev = self._current_event()
        if not ev:
            self._close_cancel()
            return
        lid, wid, spk, w_txt = self._resolve_event_anchor_info(ev)
        self.jump_target = (ev.id, lid, wid, f"{ev.name} na palavra '{w_txt}' ({spk})")
        self._restore_origin_focus()
        if self.IsModal():
            self.EndModal(wx.ID_OK)
        else:
            self.Close()

    def _close_cancel(self) -> None:
        self._restore_origin_focus()
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Close()

    def _restore_origin_focus(self) -> None:
        self.ctrl.record_telemetry(
            "FOCUS_CHANGE",
            "Gerenciador de Efeitos da Cena fechado; foco restaurado ao Roteiro Vivo",
            active_element_id="script-timeline-focus-zone",
        )
        orig = self.origin_control
        if orig:
            wx.CallLater(30, lambda: orig.SetFocus() if orig else None)

    def _on_context_menu(self, _event: wx.ContextMenuEvent) -> None:
        ev = self._current_event()
        if not ev:
            return
        menu = wx.Menu()
        id_jump = wx.NewIdRef()
        id_prev = wx.NewIdRef()
        id_mute = wx.NewIdRef()
        id_vol_up = wx.NewIdRef()
        id_vol_dn = wx.NewIdRef()
        id_off = wx.NewIdRef()
        id_mode = wx.NewIdRef()
        id_layer = wx.NewIdRef()
        id_del = wx.NewIdRef()

        menu.Append(id_jump, "Ir para Palavra Ancorada\tEnter")
        menu.Append(id_prev, "Ouvir no Contexto da Voz\tP")
        menu.AppendSeparator()
        menu.Append(id_mute, ("Desmutar Efeito\tEspaço" if ev.muted else "Mutar Efeito\tEspaço"))
        menu.Append(id_vol_up, "Aumentar Volume (+1 dB)\tSeta Direita")
        menu.Append(id_vol_dn, "Diminuir Volume (-1 dB)\tSeta Esquerda")
        menu.Append(id_off, "Escolher Antecedência (Pre-Roll)...\tCtrl+O")
        menu.Append(id_mode, "Alternar Modo Ripple / Sobrepor\tM")
        menu.Append(id_layer, "Escolher Camada (SFX / Ambiência / Música)...\tCtrl+L")
        menu.AppendSeparator()
        menu.Append(id_del, "Remover Efeito Ancorado\tDelete")

        self.Bind(wx.EVT_MENU, lambda _e: self._jump_to_selected_and_close(), id=id_jump)
        self.Bind(wx.EVT_MENU, lambda _e: self._preview_selected(), id=id_prev)
        self.Bind(wx.EVT_MENU, lambda _e: self._toggle_mute_selected(), id=id_mute)
        self.Bind(wx.EVT_MENU, lambda _e: self._adjust_gain_selected(1.0), id=id_vol_up)
        self.Bind(wx.EVT_MENU, lambda _e: self._adjust_gain_selected(-1.0), id=id_vol_dn)
        self.Bind(wx.EVT_MENU, lambda _e: self._open_offset_dropdown(), id=id_off)
        self.Bind(wx.EVT_MENU, lambda _e: self._toggle_entry_mode_selected(), id=id_mode)
        self.Bind(wx.EVT_MENU, lambda _e: self._open_layer_dropdown(), id=id_layer)
        self.Bind(wx.EVT_MENU, lambda _e: self._delete_selected(), id=id_del)

        self.PopupMenu(menu)
        menu.Destroy()
