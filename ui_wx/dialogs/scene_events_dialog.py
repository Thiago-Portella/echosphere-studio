# Role: controller
"""Gerenciador e Editor In-Place de Efeitos Sonoros Ancorados na Cena em wxPython."""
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
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog, CycleDropdownItem
from ui_wx.focus_guard import safe_focus, schedule_safe_focus

if TYPE_CHECKING:
    from ui_wx.controller import StudioController


def _norm(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in nfkd if not unicodedata.combining(c)).lower().strip()


class SceneEventsManagerDialog(wx.Dialog):
    FADE_IN_PRESETS: List[int] = [0, 50, 100, 250, 500, 1000, 2000, 3000, 5000, 8000]
    FADE_OUT_PRESETS: List[int] = [0, 50, 100, 250, 500, 1000, 2000, 3000, 5000, 8000, 12000]

    PREROLL_OPTIONS: List[Tuple[int, str]] = [
        (0, "0.0s (Sincronizado na palavra)"), (-500, "-0.5s antes da palavra"),
        (-1000, "-1.0s antes da palavra"), (-1500, "-1.5s antes da palavra"),
        (-2000, "-2.0s antes da palavra"), (-3000, "-3.0s antes da palavra"),
        (-5000, "-5.0s antes da palavra"), (-8000, "-8.0s antes da palavra"),
        (-10000, "-10.0s antes da palavra"), (500, "+0.5s depois da palavra"),
        (1000, "+1.0s depois da palavra"),
    ]

    def __init__(
        self, parent: wx.Window, controller: StudioController,
        scene_id: Optional[str] = None, scene: Optional[Scene] = None,
        initial_event_id: Optional[str] = None, origin_element_id: str = "script-timeline-focus-zone",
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
        self.open_vst_for_event_id: Optional[str] = None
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
            f"A ou Insert adiciona arquivo de áudio, G gera SFX com IA, V abre Plugins VST do efeito, "
            f"Setas navegam, Enter vai à palavra, Espaço muta, Esquerda/Direita ajusta volume em silêncio, Del remove.",
            assertive=False,
        )
        schedule_safe_focus(self.list_ctrl)

    def _focus_list_initial(self) -> None:
        schedule_safe_focus(self.list_ctrl, delay_ms=0)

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
            style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN | wx.WANTS_CHARS,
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
        self.btn_add = wx.Button(self, wx.ID_ANY, "&Adicionar Arquivo... (A)")
        self.btn_gen = wx.Button(self, wx.ID_ANY, "&Gerar SFX IA... (G)")
        self.btn_vst = wx.Button(self, wx.ID_ANY, "Plugins &VST (V)")
        self.btn_jump = wx.Button(self, wx.ID_OK, "Ir para &Palavra (Enter)")
        self.btn_preview = wx.Button(self, wx.ID_ANY, "Ouvir no &Contexto (P)")
        self.btn_mute = wx.Button(self, wx.ID_ANY, "Ativar/&Mutar (Espaço)")
        self.btn_mode = wx.Button(self, wx.ID_ANY, "Alternar &Ripple/Sobrepor (M)")
        self.btn_delete = wx.Button(self, wx.ID_ANY, "&Remover Efeito (Del)")
        self.btn_close = wx.Button(self, wx.ID_CANCEL, "&Fechar (Esc)")
        for btn, fn in (
            (self.btn_add, self._open_add_file_dialog), (self.btn_gen, self._open_generate_sfx_dialog),
            (self.btn_vst, self._open_vst_for_selected), (self.btn_jump, self._jump_to_selected_and_close),
            (self.btn_preview, self._preview_selected), (self.btn_mute, self._toggle_mute_selected),
            (self.btn_mode, self._toggle_entry_mode_selected), (self.btn_delete, self._delete_selected),
            (self.btn_close, self._close_cancel),
        ):
            btn.Bind(wx.EVT_BUTTON, lambda _e, cb=fn: cb())
            btn_row.Add(btn, 0, wx.RIGHT, 4)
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
            new_sel = 0
            if self.list_ctrl.GetItemCount() == len(self.filtered_events):
                for idx, ev in enumerate(self.filtered_events):
                    _, _, spk, w_txt = self._resolve_event_anchor_info(ev)
                    pan_pct = int(round((ev.pan or 0.0) * 100))
                    pan_str = "Centro" if pan_pct == 0 else (f"{abs(pan_pct)}% Esq" if pan_pct < 0 else f"{pan_pct}% Dir")
                    off_ms = int(getattr(ev, "offset_ms", 0) or 0)
                    off_str = "0.0s (no ponto)" if off_ms == 0 else f"{off_ms / 1000.0:+.1f}s"
                    mode_str = "Ripple" if str(getattr(ev, "entry_mode", "RIPPLE")).upper() != "OVERLAP" else "Sobrepor"
                    state_str = "Mudo" if ev.muted else "Ativo"

                    self.list_ctrl.SetItem(idx, 0, str(idx + 1))
                    self.list_ctrl.SetItem(idx, 1, ev.name)
                    self.list_ctrl.SetItem(idx, 2, ev.layer.value)
                    self.list_ctrl.SetItem(idx, 3, f"{w_txt} ({spk})")
                    self.list_ctrl.SetItem(idx, 4, f"{ev.gain_db:+.1f} dB")
                    self.list_ctrl.SetItem(idx, 5, pan_str)
                    self.list_ctrl.SetItem(idx, 6, off_str)
                    self.list_ctrl.SetItem(idx, 7, mode_str)
                    self.list_ctrl.SetItem(idx, 8, state_str)
                    if target_id and ev.id == target_id:
                        new_sel = idx
            else:
                self.list_ctrl.DeleteAllItems()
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

    @property
    def current_event(self) -> Optional[AnchoredEvent]:
        return self._current_event()

    def format_event_speech(self, ev: AnchoredEvent, index: Optional[int] = None) -> str:
        _, _, spk, w_txt = self._resolve_event_anchor_info(ev)
        pos_str = f"{index + 1} de {len(self.filtered_events)}: " if index is not None else ""
        state_str = "Mudo" if ev.muted else "Ativo"
        off_ms = int(getattr(ev, "offset_ms", 0) or 0)
        off_str = "no ponto da palavra" if off_ms == 0 else f"antecedência {off_ms / 1000.0:+.1f}s"
        mode_str = "Ripple" if str(getattr(ev, "entry_mode", "RIPPLE")).upper() != "OVERLAP" else "Sobrepor"
        pan_pct = int(round((ev.pan or 0.0) * 100))
        pan_str = "" if pan_pct == 0 else (f", Pan {abs(pan_pct)}% Esq" if pan_pct < 0 else f", Pan {pan_pct}% Dir")
        fade_in = getattr(ev, "fade_in_ms", 20)
        fade_out = getattr(ev, "fade_out_ms", 80)
        fade_str = f", Fade {fade_in}ms/{fade_out}ms"
        end_str = ""
        end_w_id = getattr(ev, "end_anchor_word_id", None)
        if end_w_id:
            _, end_ln, end_w = self.ctrl.audio_engine.find_word_by_id(self.ctrl.project, end_w_id)
            end_spk = getattr(end_ln, "speaker", "") if end_ln else ""
            if end_w:
                end_str = f", Saída na palavra '{end_w.text}' ({end_spk})"
            else:
                end_str = f", Saída em '{end_w_id}'"
        return (
            f"{pos_str}{ev.name} [{ev.layer.value}, {state_str}] — "
            f"Palavra '{w_txt}' ({spk}), Volume {ev.gain_db:+.1f} dB{pan_str}, {off_str} ({mode_str}){fade_str}{end_str}."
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
            self.ctrl.announce("Filtrar eventos da cena.", assertive=True)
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
            self._move_selection(1); return
        if code == wx.WXK_UP and not ctrl and not alt:
            self._move_selection(-1); return
        if code == wx.WXK_HOME:
            if self.filtered_events:
                self.selected_index = 0; self._move_selection(0)
            return
        if code == wx.WXK_END:
            if self.filtered_events:
                self.selected_index = len(self.filtered_events) - 1; self._move_selection(0)
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._jump_to_selected_and_close(); return
        if code == wx.WXK_SPACE and not ctrl:
            self._toggle_mute_selected(); return
        if code in (wx.WXK_LEFT, ord("[")) and not ctrl and not alt:
            self._adjust_gain_selected(-3.0 if shift else -1.0); return
        if code in (wx.WXK_RIGHT, ord("]")) and not ctrl and not alt:
            self._adjust_gain_selected(3.0 if shift else 1.0); return
        if code in (ord(","), ord("<")) and not ctrl:
            self._adjust_pan_selected(-0.1, is_end=shift); return
        if code in (ord("."), ord(">")) and not ctrl:
            self._adjust_pan_selected(0.1, is_end=shift); return
        if code == ord("O"):
            if ctrl: self._open_offset_dropdown()
            else: self._cycle_offset_selected(-1 if shift else 1)
            return
        if code == ord("M"):
            if ctrl: self._open_entry_mode_dropdown()
            else: self._toggle_entry_mode_selected()
            return
        if code == ord("L"):
            if ctrl: self._open_layer_dropdown()
            else: self._cycle_layer_selected(-1 if shift else 1)
            return
        if code == ord("I") and not alt:
            if ctrl: self._open_fade_in_dropdown()
            else: self._cycle_fade_in_selected(-1 if shift else 1)
            return
        if code == ord("F"):
            if ctrl and not shift:
                self.txt_filter.SetFocus(); self.txt_filter.SelectAll()
                self.ctrl.announce("Filtrar eventos da cena.", assertive=True); return
            if ctrl and shift:
                self._open_fade_out_dropdown(); return
            if not ctrl and not alt:
                self._cycle_fade_out_selected(-1 if shift else 1); return
        if code == ord("T") and not alt:
            self._open_exit_point_dropdown(); return
        if code in (ord("A"), wx.WXK_INSERT) and not ctrl and not alt:
            self._open_add_file_dialog(); return
        if code == ord("G") and not ctrl and not alt:
            self._open_generate_sfx_dialog(); return
        if code == ord("V") and not ctrl and not alt:
            self._open_vst_for_selected(); return
        if code == ord("P") and not ctrl:
            self._preview_selected(); return
        if code in (wx.WXK_DELETE, wx.WXK_BACK):
            self._delete_selected(); return
        if code == wx.WXK_TAB and not ctrl:
            self._move_selection(-1 if shift else 1); return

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

    def _adjust_pan_selected(self, delta_pan: float, is_end: bool = False) -> None:
        ev = self._current_event()
        if not ev:
            return
        self.ctrl.silence_announcer()
        req = (
            SfxEventUpdateRequest(event_id=ev.id, delta_pan_end=delta_pan, auto_preview=True, active_panel="SCRIPT")
            if is_end
            else SfxEventUpdateRequest(event_id=ev.id, delta_pan=delta_pan, auto_preview=True, active_panel="SCRIPT")
        )
        update_anchored_sfx_event(req)
        self.refresh_events(preserve_event_id=ev.id)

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
        cur_off = int(getattr(ev, "offset_ms", 0) or 0)
        cur_idx = min(range(len(self.PREROLL_OPTIONS)), key=lambda i: abs(self.PREROLL_OPTIONS[i][0] - cur_off))
        items = [
            CycleDropdownItem(
                id=str(ms),
                label=lbl,
                description=f"Antecedência de {ms / 1000.0:+.1f}s em relação à palavra ancorada",
                is_current=(i == cur_idx),
            )
            for i, (ms, lbl) in enumerate(self.PREROLL_OPTIONS)
        ]
        spoken_msg: List[str] = []

        def _on_sel(it: CycleDropdownItem) -> None:
            new_off = int(it.id)
            update_anchored_sfx_event(
                SfxEventUpdateRequest(
                    event_id=ev.id,
                    offset_ms=new_off,
                    auto_preview=True,
                    active_panel="SCRIPT",
                )
            )
            self.refresh_events(preserve_event_id=ev.id)
            spoken_msg.append(f"Antecedência de {ev.name} definida para {new_off / 1000.0:+.1f}s.")

        dlg = CycleDropdownDialog(
            parent=self.GetTopLevelParent(),
            controller=self.ctrl,
            title=f"Antecedência / Pre-Roll — {ev.name}",
            items=items,
            initial_selected_idx=cur_idx,
            origin_element_id="scene-events-manager-list",
            origin_control=self.list_ctrl,
            on_select=_on_sel,
        )
        dlg.ShowModal()
        dlg.Destroy()
        self.list_ctrl.SetFocus()
        if spoken_msg:
            self.ctrl.announce(spoken_msg[0], assertive=True)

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

    def _cycle_offset_selected(self, step: int) -> None:
        ev = self._current_event()
        if not ev:
            return
        cur_off = int(getattr(ev, "offset_ms", 0) or 0)
        cur_idx = min(range(len(self.PREROLL_OPTIONS)), key=lambda i: abs(self.PREROLL_OPTIONS[i][0] - cur_off))
        next_idx = (cur_idx + step) % len(self.PREROLL_OPTIONS)
        new_off = self.PREROLL_OPTIONS[next_idx][0]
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
            self.ctrl.announce(f"Antecedência de {updated.name}: {new_off / 1000.0:+.1f}s.", assertive=True)

    def _open_entry_mode_dropdown(self) -> None:
        ev = self._current_event()
        if not ev:
            return
        cur_mode = str(getattr(ev, "entry_mode", "RIPPLE") or "RIPPLE").upper()
        options = [
            ("RIPPLE", "Abrir Espaço na Linha do Tempo (Ripple)"),
            ("OVERLAP", "Sobrepor à Fala Anterior (Overlap)"),
        ]
        items = [
            CycleDropdownItem(
                id=code,
                label=lbl,
                description=lbl,
                is_current=(code == cur_mode),
            )
            for code, lbl in options
        ]

        def _on_sel(it: CycleDropdownItem) -> None:
            update_anchored_sfx_event(
                SfxEventUpdateRequest(
                    event_id=ev.id,
                    entry_mode=it.id,
                    auto_preview=False,
                    active_panel="SCRIPT",
                )
            )
            self.refresh_events(preserve_event_id=ev.id)
            updated = self._current_event()
            if updated:
                self.ctrl.announce(f"Modo de entrada de {updated.name}: {it.label}.", assertive=True)

        dlg = CycleDropdownDialog(
            parent=self.GetTopLevelParent(),
            controller=self.ctrl,
            title=f"Modo de Entrada — {ev.name}",
            items=items,
            initial_selected_idx=0 if cur_mode == "RIPPLE" else 1,
            origin_element_id="scene-events-manager-list",
            origin_control=self.list_ctrl,
            on_select=_on_sel,
        )
        dlg.ShowModal()
        dlg.Destroy()
        self.list_ctrl.SetFocus()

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
        if not ev: return
        layer_specs = [
            (StemLayer.SFX, "SFX", "SFX — Efeito Sonoro Pontual", "Efeito sonoro pontual ancorado a palavras ou cenas"),
            (StemLayer.AMBIENCE, "AMBIENCE", "AMBIENCE — Ambiência Contínua em Loop", "Ambiência de fundo contínua em repetição suave"),
            (StemLayer.MUSIC, "MUSIC", "MUSIC — Trilha Musical com Auto-Ducking", "Trilha sonora musical sujeita a atenuação automática sob a voz"),
        ]
        cur_idx = 0
        for i, (l_enum, _, _, _) in enumerate(layer_specs):
            if ev.layer == l_enum:
                cur_idx = i; break
        items = [
            CycleDropdownItem(id=val, label=lbl, description=desc, is_current=(i == cur_idx))
            for i, (_, val, lbl, desc) in enumerate(layer_specs)
        ]
        spoken_msg: List[str] = []

        def _on_sel(it: CycleDropdownItem) -> None:
            target_l = next((l for l in StemLayer if l.value == it.id), StemLayer.SFX)
            update_anchored_sfx_event(
                SfxEventUpdateRequest(
                    event_id=ev.id,
                    layer=target_l,
                    active_panel="SCRIPT",
                )
            )
            self.refresh_events(preserve_event_id=ev.id)
            spoken_msg.append(f"Camada definida para {target_l.value}.")

        dlg = CycleDropdownDialog(
            parent=self.GetTopLevelParent(),
            controller=self.ctrl,
            title=f"Camada de Destino — {ev.name}",
            items=items,
            initial_selected_idx=cur_idx,
            origin_element_id="scene-events-manager-list",
            origin_control=self.list_ctrl,
            on_select=_on_sel,
        )
        dlg.ShowModal()
        dlg.Destroy()
        self.list_ctrl.SetFocus()
        if spoken_msg:
            self.ctrl.announce(spoken_msg[0], assertive=True)

    def _cycle_fade_in_selected(self, direction: int) -> None:
        ev = self._current_event()
        if not ev:
            return
        cur_fade = int(getattr(ev, "fade_in_ms", 0) if getattr(ev, "fade_in_ms", None) is not None else 0)
        cur_idx = min(range(len(self.FADE_IN_PRESETS)), key=lambda i: abs(self.FADE_IN_PRESETS[i] - cur_fade))
        next_idx = (cur_idx + direction + len(self.FADE_IN_PRESETS)) % len(self.FADE_IN_PRESETS)
        new_val = self.FADE_IN_PRESETS[next_idx]
        update_anchored_sfx_event(
            SfxEventUpdateRequest(
                event_id=ev.id,
                fade_in_ms=new_val,
                active_panel="SCRIPT",
            )
        )
        self.refresh_events(preserve_event_id=ev.id)
        updated = self._current_event()
        if updated:
            self.ctrl.announce(f"Fade-in de {updated.name}: {new_val}ms ({new_val / 1000.0:.2f}s).", assertive=True)

    def _cycle_fade_out_selected(self, direction: int) -> None:
        ev = self._current_event()
        if not ev:
            return
        cur_fade = int(getattr(ev, "fade_out_ms", 0) if getattr(ev, "fade_out_ms", None) is not None else 0)
        cur_idx = min(range(len(self.FADE_OUT_PRESETS)), key=lambda i: abs(self.FADE_OUT_PRESETS[i] - cur_fade))
        next_idx = (cur_idx + direction + len(self.FADE_OUT_PRESETS)) % len(self.FADE_OUT_PRESETS)
        new_val = self.FADE_OUT_PRESETS[next_idx]
        update_anchored_sfx_event(
            SfxEventUpdateRequest(
                event_id=ev.id,
                fade_out_ms=new_val,
                active_panel="SCRIPT",
            )
        )
        self.refresh_events(preserve_event_id=ev.id)
        updated = self._current_event()
        if updated:
            self.ctrl.announce(f"Fade-out de {updated.name}: {new_val}ms ({new_val / 1000.0:.2f}s).", assertive=True)

    def _open_fade_in_dropdown(self) -> None:
        ev = self._current_event()
        if not ev: return
        cur_fade = int(getattr(ev, "fade_in_ms", 0) if getattr(ev, "fade_in_ms", None) is not None else 0)
        cur_idx = min(range(len(self.FADE_IN_PRESETS)), key=lambda i: abs(self.FADE_IN_PRESETS[i] - cur_fade))
        items = [
            CycleDropdownItem(id=str(val), label=f"{val}ms ({val / 1000.0:.2f}s)" if val > 0 else "0ms (Sem fade-in)", description="Tempo de rampa suave na entrada do áudio", is_current=(i == cur_idx))
            for i, val in enumerate(self.FADE_IN_PRESETS)
        ]
        spoken_msg: List[str] = []

        def _on_sel(it: CycleDropdownItem) -> None:
            new_fade = int(it.id)
            update_anchored_sfx_event(SfxEventUpdateRequest(event_id=ev.id, fade_in_ms=new_fade, active_panel="SCRIPT"))
            self.refresh_events(preserve_event_id=ev.id)
            spoken_msg.append(f"Fade-in de {ev.name} definido para {new_fade}ms.")

        dlg = CycleDropdownDialog(
            parent=self.GetTopLevelParent(),
            controller=self.ctrl,
            title=f"Fade-In (Entrada) — {ev.name}",
            items=items,
            initial_selected_idx=cur_idx,
            origin_element_id="scene-events-manager-list",
            origin_control=self.list_ctrl,
            on_select=_on_sel,
        )
        dlg.ShowModal()
        dlg.Destroy()
        self.list_ctrl.SetFocus()
        if spoken_msg:
            self.ctrl.announce(spoken_msg[0], assertive=True)

    def _open_fade_out_dropdown(self) -> None:
        ev = self._current_event()
        if not ev: return
        cur_fade = int(getattr(ev, "fade_out_ms", 0) if getattr(ev, "fade_out_ms", None) is not None else 0)
        cur_idx = min(range(len(self.FADE_OUT_PRESETS)), key=lambda i: abs(self.FADE_OUT_PRESETS[i] - cur_fade))
        items = [
            CycleDropdownItem(id=str(val), label=f"{val}ms ({val / 1000.0:.2f}s)" if val > 0 else "0ms (Sem fade-out)", description="Tempo de rampa suave na saída/término do áudio", is_current=(i == cur_idx))
            for i, val in enumerate(self.FADE_OUT_PRESETS)
        ]
        spoken_msg: List[str] = []

        def _on_sel(it: CycleDropdownItem) -> None:
            new_fade = int(it.id)
            update_anchored_sfx_event(SfxEventUpdateRequest(event_id=ev.id, fade_out_ms=new_fade, active_panel="SCRIPT"))
            self.refresh_events(preserve_event_id=ev.id)
            spoken_msg.append(f"Fade-out de {ev.name} definido para {new_fade}ms.")

        dlg = CycleDropdownDialog(
            parent=self.GetTopLevelParent(),
            controller=self.ctrl,
            title=f"Fade-Out (Saída) — {ev.name}",
            items=items,
            initial_selected_idx=cur_idx,
            origin_element_id="scene-events-manager-list",
            origin_control=self.list_ctrl,
            on_select=_on_sel,
        )
        dlg.ShowModal()
        dlg.Destroy()
        self.list_ctrl.SetFocus()
        if spoken_msg:
            self.ctrl.announce(spoken_msg[0], assertive=True)

    def _open_exit_point_dropdown(self) -> None:
        ev = self._current_event()
        if not ev:
            return
        sc = self._find_scene()
        cur_end = getattr(ev, "end_anchor_word_id", None)
        items: List[CycleDropdownItem] = []

        # Opção 1: Remover ponto de parada
        items.append(
            CycleDropdownItem(
                id="__clear__",
                label="Remover ponto de parada (Tocar até o fim natural)",
                description="A trilha ou ambiência tocará até o final natural do áudio ou da cena",
                is_current=(cur_end is None),
            )
        )

        # Opção 2: Parar na palavra sob o cursor do Roteiro Vivo
        cursor_wid = self.ctrl.project.selected_word_id
        cursor_txt = ""
        if cursor_wid:
            _, _, cw = self.ctrl.audio_engine.find_word_by_id(self.ctrl.project, cursor_wid)
            if cw:
                cursor_txt = cw.text
        cursor_label = f"Parar na palavra atual do Roteiro Vivo ('{cursor_txt}')" if cursor_txt else "Parar na palavra atual do Roteiro Vivo"
        items.append(
            CycleDropdownItem(
                id="__cursor__",
                label=cursor_label,
                description="Define o término da reprodução na posição atual do cursor",
                is_current=(cur_end == cursor_wid and cursor_wid is not None),
            )
        )

        # Opções da cena atual: cada fala e palavra
        if sc:
            for ln in sc.lines:
                for w in ln.words:
                    items.append(
                        CycleDropdownItem(
                            id=w.id,
                            label=f"Palavra '{w.text}' ({ln.speaker}, {w.start_ms / 1000.0:.2f}s)",
                            description=f"Fala {ln.id}: {ln.text[:50]}",
                            is_current=(cur_end == w.id),
                        )
                    )

        init_idx = 0
        for i, it in enumerate(items):
            if it.is_current:
                init_idx = i
                break

        spoken_msg: List[str] = []

        def _on_sel(it: CycleDropdownItem) -> None:
            if it.id == "__clear__":
                update_anchored_sfx_event(
                    SfxEventUpdateRequest(
                        event_id=ev.id,
                        clear_end_anchor=True,
                        active_panel="SCRIPT",
                    )
                )
                self.refresh_events(preserve_event_id=ev.id)
                spoken_msg.append(f"Ponto de saída de {ev.name} removido. A trilha tocará até o fim natural.")
            elif it.id == "__cursor__":
                target_wid = self.ctrl.project.selected_word_id
                if not target_wid and sc and sc.lines and sc.lines[0].words:
                    target_wid = sc.lines[0].words[0].id
                if target_wid:
                    update_anchored_sfx_event(
                        SfxEventUpdateRequest(
                            event_id=ev.id,
                            end_anchor_word_id=target_wid,
                            active_panel="SCRIPT",
                        )
                    )
                    self.refresh_events(preserve_event_id=ev.id)
                    spoken_msg.append(f"Ponto de saída de {ev.name} definido na palavra atual.")
            else:
                update_anchored_sfx_event(
                    SfxEventUpdateRequest(
                        event_id=ev.id,
                        end_anchor_word_id=it.id,
                        active_panel="SCRIPT",
                    )
                )
                self.refresh_events(preserve_event_id=ev.id)
                spoken_msg.append(f"Ponto de saída de {ev.name} atualizado: {it.label}.")

        dlg = CycleDropdownDialog(
            parent=self.GetTopLevelParent(),
            controller=self.ctrl,
            title=f"Ponto de Saída (Término) — {ev.name}",
            items=items,
            initial_selected_idx=init_idx,
            origin_element_id="scene-events-manager-list",
            origin_control=self.list_ctrl,
            on_select=_on_sel,
        )
        dlg.ShowModal()
        dlg.Destroy()
        self.list_ctrl.SetFocus()
        if spoken_msg:
            self.ctrl.announce(spoken_msg[0], assertive=True)

    def _preview_selected(self) -> None:
        ev = self._current_event()
        if not ev:
            return
        self.ctrl.silence_announcer()
        update_anchored_sfx_event(
            SfxEventUpdateRequest(
                event_id=ev.id,
                auto_preview=True,
                active_panel="SCRIPT",
            )
        )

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

    def _open_add_file_dialog(self) -> None:
        from ui_wx.dialogs.add_sfx_file_dialog import AddSfxFileDialog
        dlg = AddSfxFileDialog(self, controller=self.ctrl, word_id=getattr(self.ctrl.project, "selected_word_id", None), origin_control=self.list_ctrl)
        if dlg.ShowModal() == wx.ID_OK and isinstance(getattr(dlg, "anchored_event", None), dict):
            self.refresh_events(preserve_event_id=dlg.anchored_event.get("id"))
        dlg.Destroy()
        schedule_safe_focus(self.list_ctrl)

    def _open_generate_sfx_dialog(self) -> None:
        from ui_wx.dialogs.generate_sfx_dialog import GenerateSfxDialog
        dlg = GenerateSfxDialog(self, controller=self.ctrl, origin_control=self.list_ctrl)
        dlg.ShowModal()
        ev = getattr(dlg, "anchored_event", None) or getattr(dlg, "generated_event", None)
        dlg.Destroy()
        self.refresh_events(preserve_event_id=ev.get("id") if isinstance(ev, dict) else None)
        schedule_safe_focus(self.list_ctrl)

    def _open_vst_for_selected(self) -> None:
        ev = self._current_event()
        if not ev:
            self.ctrl.announce("Selecione um efeito ancorado antes de abrir o Rack VST.", assertive=True); return
        self.open_vst_for_event_id = ev.id
        self.EndModal(wx.ID_OK) if self.IsModal() else self.Close()

    def _jump_to_selected_and_close(self) -> None:
        ev = self._current_event()
        if not ev:
            self._close_cancel()
            return
        lid, wid, spk, w_txt = self._resolve_event_anchor_info(ev)
        self.jump_target = (ev.id, lid, wid, f"{ev.name} na palavra '{w_txt}' ({spk})")
        if self.IsModal():
            self.EndModal(wx.ID_OK)
        else:
            self.Close()
        self._restore_origin_focus()

    def _close_cancel(self) -> None:
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Close()
        self._restore_origin_focus()
        self.ctrl.announce("Gerenciador de efeitos da cena fechado.", assertive=True)

    def _restore_origin_focus(self) -> None:
        self.ctrl.record_telemetry(
            "FOCUS_CHANGE",
            "Gerenciador de Efeitos da Cena fechado; foco restaurado ao Roteiro Vivo",
            active_element_id="script-timeline-focus-zone",
        )
        safe_focus(self.origin_control)

    def _on_context_menu(self, _event: wx.ContextMenuEvent) -> None:
        ev = self._current_event()
        if not ev:
            return
        menu = wx.Menu()
        id_add = wx.NewIdRef(); id_gen = wx.NewIdRef(); id_vst = wx.NewIdRef()
        id_jump = wx.NewIdRef(); id_prev = wx.NewIdRef(); id_mute = wx.NewIdRef()
        id_vol_up = wx.NewIdRef(); id_vol_dn = wx.NewIdRef(); id_off = wx.NewIdRef()
        id_mode = wx.NewIdRef(); id_layer = wx.NewIdRef(); id_fade_in = wx.NewIdRef()
        id_fade_out = wx.NewIdRef(); id_exit_pt = wx.NewIdRef(); id_del = wx.NewIdRef()
        menu.Append(id_add, "Adicionar Arquivo de Áudio...\tA / Insert")
        menu.Append(id_gen, "Gerar SFX com ElevenLabs IA...\tG")
        menu.Append(id_vst, "Abrir Rack VST para Este Efeito...\tV")
        menu.AppendSeparator()
        menu.Append(id_jump, "Ir para Palavra Ancorada\tEnter")
        menu.Append(id_prev, "Ouvir no Contexto da Voz\tP")
        menu.AppendSeparator()
        menu.Append(id_mute, ("Desmutar Efeito\tEspaço" if ev.muted else "Mutar Efeito\tEspaço"))
        menu.Append(id_vol_up, "Aumentar Volume (+1 dB)\tSeta Direita")
        menu.Append(id_vol_dn, "Diminuir Volume (-1 dB)\tSeta Esquerda")
        menu.Append(id_off, "Escolher Antecedência (Pre-Roll)...\tCtrl+O")
        menu.Append(id_fade_in, "Ajustar Fade-In...\tI / Ctrl+I")
        menu.Append(id_fade_out, "Ajustar Fade-Out...\tF")
        menu.Append(id_exit_pt, "Definir Ponto de Saída / Término...\tT")
        menu.Append(id_mode, "Alternar Modo Ripple / Sobrepor\tM")
        menu.Append(id_layer, "Escolher Camada (SFX / Ambiência / Música)...\tCtrl+L")
        menu.AppendSeparator()
        menu.Append(id_del, "Remover Efeito Ancorado\tDelete")
        self.Bind(wx.EVT_MENU, lambda _e: self._open_add_file_dialog(), id=id_add)
        self.Bind(wx.EVT_MENU, lambda _e: self._open_generate_sfx_dialog(), id=id_gen)
        self.Bind(wx.EVT_MENU, lambda _e: self._open_vst_for_selected(), id=id_vst)
        self.Bind(wx.EVT_MENU, lambda _e: self._jump_to_selected_and_close(), id=id_jump)
        self.Bind(wx.EVT_MENU, lambda _e: self._preview_selected(), id=id_prev)
        self.Bind(wx.EVT_MENU, lambda _e: self._toggle_mute_selected(), id=id_mute)
        self.Bind(wx.EVT_MENU, lambda _e: self._adjust_gain_selected(1.0), id=id_vol_up)
        self.Bind(wx.EVT_MENU, lambda _e: self._adjust_gain_selected(-1.0), id=id_vol_dn)
        self.Bind(wx.EVT_MENU, lambda _e: self._open_offset_dropdown(), id=id_off)
        self.Bind(wx.EVT_MENU, lambda _e: self._open_fade_in_dropdown(), id=id_fade_in)
        self.Bind(wx.EVT_MENU, lambda _e: self._open_fade_out_dropdown(), id=id_fade_out)
        self.Bind(wx.EVT_MENU, lambda _e: self._open_exit_point_dropdown(), id=id_exit_pt)
        self.Bind(wx.EVT_MENU, lambda _e: self._toggle_entry_mode_selected(), id=id_mode)
        self.Bind(wx.EVT_MENU, lambda _e: self._open_layer_dropdown(), id=id_layer)
        self.Bind(wx.EVT_MENU, lambda _e: self._delete_selected(), id=id_del)
        self.PopupMenu(menu)
        menu.Destroy()
