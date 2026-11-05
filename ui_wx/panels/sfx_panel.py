"""Painel 2: Bibliotecário de Efeitos Sonoros (SFX Librarian — Alt+2) em wxPython."""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

import wx

import backend.main as bm
from backend.models.project import SpatialPreset, StemLayer
from ui_wx.controller import StudioController
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog, CycleDropdownItem


class SfxLibrarianPanel(wx.Panel):
    """Bibliotecário de Efeitos Sonoros semântico com busca desacoplada da Barra de Espaço."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        on_return_to_script: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(parent)
        self.SetName("Bibliotecário de Efeitos Sonoros")
        self.controller = controller
        self.on_return_to_script = on_return_to_script

        self.results: List[Dict[str, Any]] = []
        self.selected_idx: int = 0
        self.selected_spatial: SpatialPreset = SpatialPreset.CENTER_CLOSE
        self.selected_layer: StemLayer = StemLayer.SFX
        self.selected_offset_ms: int = 0
        self.selected_entry_mode: str = "RIPPLE"
        self._updating_ui = False

        self._build_ui()
        self.run_search("")

    def _build_ui(self) -> None:
        root_sizer = wx.BoxSizer(wx.VERTICAL)

        self.lbl_context = wx.StaticText(
            self,
            label=(
                "Bibliotecário de Efeitos Sonoros (SFX/Ambiência/Música). "
                "Digite na busca com Espaço natural, Setas Cima/Baixo navegam, Esquerda/Direita ou O ajustam Antecedência (Pre-Roll), "
                "L alterna Camada, M alterna Ripple/Sobrepor, Tab ouve no contexto, Enter ancora."
            ),
        )
        root_sizer.Add(self.lbl_context, 0, wx.ALL | wx.EXPAND, 6)

        top_row = wx.BoxSizer(wx.HORIZONTAL)

        lbl_search = wx.StaticText(self, label="&Buscar efeito sonoro:")
        self.search_input = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER | wx.TE_PROCESS_TAB | wx.WANTS_CHARS)
        self.search_input.SetName("Buscar efeitos sonoros (ex: chuva, passos, trovão, porta)")

        lbl_layer = wx.StaticText(self, label="&Camada (L):")
        self._layer_options = [
            (StemLayer.SFX, "Efeito Sonoro (SFX)"),
            (StemLayer.AMBIENCE, "Ambiência Contínua (Loop)"),
            (StemLayer.MUSIC, "Música de Fundo (Auto-Ducking)"),
        ]
        self.choice_layer = wx.Choice(
            self,
            choices=[lbl for _, lbl in self._layer_options],
        )
        self.choice_layer.SetName("Camada de destino para ancoragem (L)")
        self.choice_layer.SetSelection(0)

        lbl_offset = wx.StaticText(self, label="&Antecedência (O):")
        self._offset_presets = [
            (0, "Na palavra (0.0s)"),
            (-1000, "1.0s antes (-1.0s)"),
            (-2000, "2.0s antes (-2.0s)"),
            (-3000, "3.0s antes (-3.0s)"),
            (-5000, "5.0s antes (-5.0s)"),
            (-10000, "10.0s antes (-10.0s)"),
            (1000, "1.0s depois (+1.0s)"),
        ]
        self.choice_offset = wx.Choice(
            self,
            choices=[lbl for _, lbl in self._offset_presets],
        )
        self.choice_offset.SetName("Antecedência ou Pre-Roll antes da fala (Setas Esquerda/Direita ou O)")
        self.choice_offset.SetSelection(0)

        lbl_mode = wx.StaticText(self, label="&Modo Pre-Roll (M):")
        self._entry_mode_options = [
            ("RIPPLE", "Abrir Espaço com Ripple"),
            ("OVERLAP", "Sobrepor na Fala Anterior"),
        ]
        self.choice_entry_mode = wx.Choice(
            self,
            choices=[lbl for _, lbl in self._entry_mode_options],
        )
        self.choice_entry_mode.SetName("Comportamento ao iniciar antes da fala (M)")
        self.choice_entry_mode.SetSelection(0)

        lbl_spatial = wx.StaticText(self, label="&Posição Espacial:")
        self._spatial_presets = [
            SpatialPreset.CENTER_CLOSE,
            SpatialPreset.LEFT_CLOSE,
            SpatialPreset.RIGHT_CLOSE,
            SpatialPreset.LEFT_FAR,
            SpatialPreset.RIGHT_FAR,
            SpatialPreset.OUTSIDE_ROOM,
            SpatialPreset.CAVE_ECHO,
        ]
        self.choice_spatial = wx.Choice(
            self,
            choices=[p.value for p in self._spatial_presets],
        )
        self.choice_spatial.SetName("Posição espacial 3D para ancoragem")
        self.choice_spatial.SetSelection(0)

        self.btn_choose_folder = wx.Button(self, label="Escolher &Pasta de Áudio (Ctrl+P)")
        self.btn_preview_iso = wx.Button(self, label="Ouvir &Isolado (Ctrl+Espaço)")
        self.btn_audition_place = wx.Button(self, label="Ouvir no &Contexto (Tab)")
        self.btn_anchor = wx.Button(self, label="&Ancorar na Palavra (Enter)")

        top_row.Add(lbl_search, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
        top_row.Add(self.search_input, 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        top_row.Add(self.btn_choose_folder, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        top_row.Add(lbl_layer, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
        top_row.Add(self.choice_layer, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        top_row.Add(lbl_offset, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
        top_row.Add(self.choice_offset, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        top_row.Add(lbl_mode, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
        top_row.Add(self.choice_entry_mode, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        top_row.Add(lbl_spatial, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
        top_row.Add(self.choice_spatial, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        top_row.Add(self.btn_preview_iso, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
        top_row.Add(self.btn_audition_place, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
        top_row.Add(self.btn_anchor, 0, wx.ALIGN_CENTER_VERTICAL)

        root_sizer.Add(top_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)

        self.list_ctrl = wx.ListCtrl(
            self,
            style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN | wx.WANTS_CHARS,
        )
        self.list_ctrl.SetName("Resultados de Efeitos Sonoros")
        self.list_ctrl.InsertColumn(0, "Nome do Efeito Sonoro", width=260)
        self.list_ctrl.InsertColumn(1, "Categoria", width=130)
        self.list_ctrl.InsertColumn(2, "Duração", width=95)
        self.list_ctrl.InsertColumn(3, "Sync Point", width=110)
        self.list_ctrl.InsertColumn(4, "Tags Semânticas", width=420)

        root_sizer.Add(self.list_ctrl, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)

        self.SetSizer(root_sizer)

        self.search_input.Bind(wx.EVT_TEXT, self._on_search_text)
        self.search_input.Bind(wx.EVT_KEY_DOWN, self._on_search_key_down)
        self.search_input.Bind(wx.EVT_SET_FOCUS, self._on_search_focus)

        self.list_ctrl.Bind(wx.EVT_LIST_ITEM_SELECTED, self._on_list_selected)
        self.list_ctrl.Bind(wx.EVT_KEY_DOWN, self._on_list_key_down)
        self.list_ctrl.Bind(wx.EVT_CHAR, lambda evt: None)
        self.list_ctrl.Bind(wx.EVT_CONTEXT_MENU, self._on_context_menu)
        self.list_ctrl.Bind(wx.EVT_SET_FOCUS, self._on_list_focus)

        self.choice_layer.Bind(wx.EVT_CHOICE, self._on_layer_choice)
        self.choice_offset.Bind(wx.EVT_CHOICE, self._on_offset_choice)
        self.choice_entry_mode.Bind(wx.EVT_CHOICE, self._on_entry_mode_choice)
        self.choice_spatial.Bind(wx.EVT_CHOICE, self._on_spatial_choice)
        self.btn_choose_folder.Bind(wx.EVT_BUTTON, lambda evt: self.open_library_folder_dialog())
        self.btn_preview_iso.Bind(wx.EVT_BUTTON, lambda evt: self.preview_selected_isolated())
        self.btn_audition_place.Bind(wx.EVT_BUTTON, lambda evt: self.audition_selected_in_place())
        self.btn_anchor.Bind(wx.EVT_BUTTON, lambda evt: self.anchor_selected_sfx())

    def focus_main_control(self, select_all: bool = True) -> None:
        self._update_context_header()

        def _focus() -> None:
            if not self:
                return
            self.controller.record_focus_change("sfx-search-input", "SFX_LIBRARIAN")
            self.search_input.SetFocus()
            if select_all:
                self.search_input.SelectAll()

        wx.CallLater(30, _focus)

    def _on_search_focus(self, event: wx.FocusEvent) -> None:
        self.controller.record_focus_change("sfx-search-input", "SFX_LIBRARIAN")
        event.Skip()

    def _on_list_focus(self, event: wx.FocusEvent) -> None:
        self.controller.record_focus_change("sfx-results-list", "SFX_LIBRARIAN")
        event.Skip()

    def _layer_label(self, layer: Optional[StemLayer] = None) -> str:
        target = layer or self.selected_layer
        for lyr, lbl in self._layer_options:
            if lyr == target:
                return lbl
        return target.value

    def _entry_mode_label(self, mode: Optional[str] = None) -> str:
        target = (mode or self.selected_entry_mode).upper()
        for code, lbl in self._entry_mode_options:
            if code == target:
                return lbl
        return target

    def _offset_label(self, offset_ms: Optional[int] = None) -> str:
        val = self.selected_offset_ms if offset_ms is None else int(offset_ms)
        if val < 0:
            return f"{abs(val) / 1000.0:.1f}s antes ({self._entry_mode_label()})"
        if val > 0:
            return f"+{val / 1000.0:.1f}s depois"
        return "0.0s (na palavra)"

    def _sync_offset_choice_ui(self) -> None:
        for idx, (ms_val, _) in enumerate(self._offset_presets):
            if ms_val == self.selected_offset_ms:
                self.choice_offset.SetSelection(idx)
                return

    def _update_context_header(self) -> None:
        w_txt = self.controller.find_selected_word_text()
        info = self.controller.find_line_info()
        spk = info["line"].speaker if info else "NARRADOR"
        folders = getattr(self.controller.project.settings, "sfx_library_folders", []) or []
        primary_folder = folders[0] if folders else r"G:\Meu Drive\coisas do thiago\midias"
        self.lbl_context.SetLabel(
            f'Ancorar na palavra "{w_txt}" ({spk}) | Camada: {self._layer_label()} | '
            f'Início: {self._offset_label()} | Espacial: {self.selected_spatial.value} | '
            f'Pasta: {primary_folder}'
        )

    def sync_from_project(self) -> None:
        self._update_context_header()
        if not self.results:
            self.run_search(self.search_input.GetValue())

    def run_search(self, query: str, announce_count: bool = False) -> None:
        resp = bm.search_sfx(q=query)
        self.results = resp.get("items", []) or []
        self.selected_idx = 0
        self._populate_list()
        if announce_count:
            if not self.results:
                self.controller.announce(f"Nenhum efeito sonoro encontrado para: {query}.", priority="polite")
            else:
                first = self.results[0]
                dur_s = round(float(first.get("duration_ms", 1000)) / 1000.0, 1)
                self.controller.announce(
                    f"{len(self.results)} efeitos encontrados. 1 de {len(self.results)}: {first.get('name', '')}, {dur_s} segundos.",
                    priority="polite",
                )

    def _populate_list(self) -> None:
        self._updating_ui = True
        try:
            self.list_ctrl.DeleteAllItems()
            for idx, item in enumerate(self.results):
                row = self.list_ctrl.InsertItem(idx, str(item.get("name", "")))
                self.list_ctrl.SetItem(row, 1, str(item.get("category", "")))
                dur_s = float(item.get("duration_ms", 1000)) / 1000.0
                self.list_ctrl.SetItem(row, 2, f"{dur_s:.1f}s")
                self.list_ctrl.SetItem(row, 3, f"{int(item.get('sync_point_ms', 0))} ms")
                tags = item.get("tags", "")
                if isinstance(tags, list):
                    tags = ", ".join(tags)
                self.list_ctrl.SetItem(row, 4, str(tags))

            if self.results:
                self.selected_idx = max(0, min(self.selected_idx, len(self.results) - 1))
                self.list_ctrl.Select(self.selected_idx)
                self.list_ctrl.Focus(self.selected_idx)
        finally:
            self._updating_ui = False

    def _on_search_text(self, event: wx.CommandEvent) -> None:
        q = self.search_input.GetValue()
        self.run_search(q, announce_count=True)
        event.Skip()

    def _on_search_key_down(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        ctrl = event.ControlDown()
        shift = event.ShiftDown()
        alt = event.AltDown()

        # Regra 1: Na caixa de busca #sfx-search-input, Espaço sem Ctrl digita espaço normalmente
        if code == wx.WXK_SPACE and not ctrl and not alt:
            event.Skip()
            return

        if code == wx.WXK_SPACE and ctrl:
            self.preview_selected_isolated()
            return

        if code == ord("P") and ctrl and not alt:
            self.open_library_folder_dialog(origin_control=self.search_input)
            return

        if code == wx.WXK_DOWN:
            self.move_selection(1)
            return
        if code == wx.WXK_UP:
            self.move_selection(-1)
            return

        if code == wx.WXK_TAB and not ctrl and not alt:
            if not shift:
                self.list_ctrl.SetFocus()
                item = self.current_sfx
                if item:
                    self.controller.announce(
                        f"Lista de resultados ({self.selected_idx + 1} de {len(self.results)}): {item.get('name')}. "
                        "Espaço ouve isolado, Tab faz Audition in Place na fala, Shift+Tab volta à busca, Enter ancora."
                    )
            else:
                self.choice_spatial.SetFocus()
            return

        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self.anchor_selected_sfx()
            return

        if code == wx.WXK_ESCAPE:
            if self.search_input.GetValue():
                self.search_input.SetValue("")
                self.run_search("", announce_count=False)
                self.controller.announce("Busca limpa. Mostrando todos os efeitos sonoros.")
            else:
                self._return_to_script("Voltando ao Roteiro Vivo.")
            return

        event.Skip()

    def _on_list_selected(self, event: wx.ListEvent) -> None:
        if self._updating_ui:
            return
        idx = event.GetIndex()
        if 0 <= idx < len(self.results):
            self.selected_idx = idx
        event.Skip()

    def _on_list_key_down(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        ctrl = event.ControlDown()
        shift = event.ShiftDown()
        alt = event.AltDown()

        if code == wx.WXK_DOWN:
            self.move_selection(1)
            return
        if code == wx.WXK_UP:
            self.move_selection(-1)
            return

        if code == wx.WXK_LEFT and not ctrl and not alt:
            delta_ms = -100 if shift else -500
            self.adjust_offset_ms(delta_ms)
            return

        if code == wx.WXK_RIGHT and not ctrl and not alt:
            delta_ms = 100 if shift else 500
            self.adjust_offset_ms(delta_ms)
            return

        if code == wx.WXK_SPACE:
            self.preview_selected_isolated()
            return

        if code == wx.WXK_TAB and not ctrl and not alt:
            if shift:
                self.focus_main_control(select_all=True)
                self.controller.announce("Campo de busca de efeitos sonoros.")
            else:
                self.audition_selected_in_place()
            return

        if code == ord("L") and not alt:
            if ctrl:
                self._open_layer_dropdown()
            else:
                self._cycle_layer(-1 if shift else 1)
            return

        if code == ord("O") and not alt:
            if ctrl:
                self._open_offset_dropdown()
            else:
                self._cycle_offset_preset(-1 if shift else 1)
            return

        if code == ord("M") and not alt:
            if ctrl:
                self._open_entry_mode_dropdown()
            else:
                self._cycle_entry_mode(-1 if shift else 1)
            return

        if code == ord("S") and not alt:
            if ctrl:
                self._open_spatial_dropdown()
            else:
                self._cycle_spatial(-1 if shift else 1)
            return

        if code == ord("E") and not ctrl and not alt:
            self.focus_main_control(select_all=True)
            self.controller.announce("Campo de busca de efeitos sonoros focado.")
            return

        if code == ord("P") and not alt:
            self.open_library_folder_dialog(origin_control=self.list_ctrl)
            return

        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self.anchor_selected_sfx()
            return

        if code == wx.WXK_ESCAPE:
            self._return_to_script("Voltando ao Roteiro Vivo.")
            return

        event.Skip()

    @property
    def current_sfx(self) -> Optional[Dict[str, Any]]:
        if 0 <= self.selected_idx < len(self.results):
            return self.results[self.selected_idx]
        return None

    def move_selection(self, delta: int) -> None:
        if not self.results:
            self.controller.announce("Nenhum efeito listado.")
            return
        new_idx = max(0, min(len(self.results) - 1, self.selected_idx + delta))
        self.selected_idx = new_idx
        self._updating_ui = True
        try:
            self.list_ctrl.Select(new_idx)
            self.list_ctrl.Focus(new_idx)
            self.list_ctrl.EnsureVisible(new_idx)
        finally:
            self._updating_ui = False
        item = self.results[new_idx]
        dur_s = round(float(item.get("duration_ms", 1000)) / 1000.0, 1)
        self.controller.announce(
            f"{item.get('name')} ({item.get('category')}), {dur_s} segundos ({new_idx + 1} de {len(self.results)})."
        )

    def adjust_offset_ms(self, delta_ms: int) -> None:
        self.selected_offset_ms = max(-30000, min(10000, self.selected_offset_ms + int(delta_ms)))
        self._sync_offset_choice_ui()
        self._update_context_header()
        if self.selected_offset_ms < 0:
            sec = abs(self.selected_offset_ms) / 1000.0
            msg = f"Início antecipado (Pre-Roll): {sec:.1f} segundos antes da palavra ({self._entry_mode_label()})."
        elif self.selected_offset_ms > 0:
            sec = self.selected_offset_ms / 1000.0
            msg = f"Início atrasado: +{sec:.1f} segundos após a palavra."
        else:
            msg = "Início sincronizado exatamente na palavra (0.0 segundos)."
        self.controller.record_client_action(
            "SFX_OFFSET_CHANGED",
            msg,
            {"offset_ms": self.selected_offset_ms, "entry_mode": self.selected_entry_mode},
        )
        self.controller.announce(msg)

    def _on_layer_choice(self, event: wx.CommandEvent) -> None:
        idx = self.choice_layer.GetSelection()
        if 0 <= idx < len(self._layer_options):
            self.selected_layer, lbl = self._layer_options[idx]
            self._update_context_header()
            self.controller.announce(f"Camada de destino selecionada: {lbl}")

    def _cycle_layer(self, direction: int) -> None:
        layers = [lyr for lyr, _ in self._layer_options]
        cur_idx = layers.index(self.selected_layer) if self.selected_layer in layers else 0
        next_idx = (cur_idx + direction) % len(self._layer_options)
        self.selected_layer, lbl = self._layer_options[next_idx]
        self.choice_layer.SetSelection(next_idx)
        self._update_context_header()
        msg = f"Camada de ancoragem: {lbl} ({next_idx + 1} de {len(self._layer_options)})"
        self.controller.record_client_action("SFX_LAYER_CYCLED", msg, {"layer": self.selected_layer.value})
        self.controller.announce(msg)

    def _open_layer_dropdown(self) -> None:
        layers = [lyr for lyr, _ in self._layer_options]
        cur_idx = layers.index(self.selected_layer) if self.selected_layer in layers else 0
        items = [
            CycleDropdownItem(
                id=lyr.value,
                label=lbl,
                description="Loop na cena + Auto-Ducking" if lyr in (StemLayer.AMBIENCE, StemLayer.MUSIC) else "Disparo pontual (One-Shot)",
                is_current=(idx == cur_idx),
                payload=(idx, lyr, lbl),
            )
            for idx, (lyr, lbl) in enumerate(self._layer_options)
        ]

        def _on_pick(chosen: CycleDropdownItem) -> None:
            idx, lyr, lbl = chosen.payload
            self.selected_layer = lyr
            self.choice_layer.SetSelection(idx)
            self._update_context_header()
            self.controller.announce(f"Camada selecionada: {lbl}")

        dlg = CycleDropdownDialog(
            parent=self,
            controller=self.controller,
            title="Camada de Destino (L)",
            items=items,
            initial_selected_idx=cur_idx,
            origin_element_id="sfx-results-list",
            origin_control=self.list_ctrl,
            on_select=_on_pick,
        )
        dlg.ShowModal()
        dlg.Destroy()

    def _on_offset_choice(self, event: wx.CommandEvent) -> None:
        idx = self.choice_offset.GetSelection()
        if 0 <= idx < len(self._offset_presets):
            self.selected_offset_ms, lbl = self._offset_presets[idx]
            self._update_context_header()
            self.controller.announce(f"Antecedência selecionada: {lbl}")

    def _cycle_offset_preset(self, direction: int) -> None:
        vals = [ms for ms, _ in self._offset_presets]
        cur_idx = vals.index(self.selected_offset_ms) if self.selected_offset_ms in vals else 0
        next_idx = (cur_idx + direction) % len(self._offset_presets)
        self.selected_offset_ms, lbl = self._offset_presets[next_idx]
        self.choice_offset.SetSelection(next_idx)
        self._update_context_header()
        msg = f"Antecedência (Pre-Roll): {lbl} ({next_idx + 1} de {len(self._offset_presets)})"
        self.controller.record_client_action("SFX_OFFSET_PRESET_CYCLED", msg, {"offset_ms": self.selected_offset_ms})
        self.controller.announce(msg)

    def _open_offset_dropdown(self) -> None:
        vals = [ms for ms, _ in self._offset_presets]
        cur_idx = vals.index(self.selected_offset_ms) if self.selected_offset_ms in vals else 0
        items = [
            CycleDropdownItem(
                id=str(ms),
                label=lbl,
                description=self._entry_mode_label() if ms < 0 else "Sincronizado na palavra",
                is_current=(idx == cur_idx),
                payload=(idx, ms, lbl),
            )
            for idx, (ms, lbl) in enumerate(self._offset_presets)
        ]

        def _on_pick(chosen: CycleDropdownItem) -> None:
            idx, ms, lbl = chosen.payload
            self.selected_offset_ms = ms
            self.choice_offset.SetSelection(idx)
            self._update_context_header()
            self.controller.announce(f"Antecedência selecionada: {lbl}")

        dlg = CycleDropdownDialog(
            parent=self,
            controller=self.controller,
            title="Antecedência / Pre-Roll (O)",
            items=items,
            initial_selected_idx=cur_idx,
            origin_element_id="sfx-results-list",
            origin_control=self.list_ctrl,
            on_select=_on_pick,
        )
        dlg.ShowModal()
        dlg.Destroy()

    def _on_entry_mode_choice(self, event: wx.CommandEvent) -> None:
        idx = self.choice_entry_mode.GetSelection()
        if 0 <= idx < len(self._entry_mode_options):
            self.selected_entry_mode, lbl = self._entry_mode_options[idx]
            self._update_context_header()
            self.controller.announce(f"Modo Pre-Roll selecionado: {lbl}")

    def _cycle_entry_mode(self, direction: int) -> None:
        modes = [code for code, _ in self._entry_mode_options]
        cur_idx = modes.index(self.selected_entry_mode) if self.selected_entry_mode in modes else 0
        next_idx = (cur_idx + direction) % len(self._entry_mode_options)
        self.selected_entry_mode, lbl = self._entry_mode_options[next_idx]
        self.choice_entry_mode.SetSelection(next_idx)
        self._update_context_header()
        msg = f"Modo de Pre-Roll: {lbl} ({next_idx + 1} de {len(self._entry_mode_options)})"
        self.controller.record_client_action("SFX_ENTRY_MODE_CYCLED", msg, {"entry_mode": self.selected_entry_mode})
        self.controller.announce(msg)

    def _open_entry_mode_dropdown(self) -> None:
        modes = [code for code, _ in self._entry_mode_options]
        cur_idx = modes.index(self.selected_entry_mode) if self.selected_entry_mode in modes else 0
        items = [
            CycleDropdownItem(
                id=code,
                label=lbl,
                description=(
                    "Empurra a fala atual e seguintes para tocar limpo antes da voz"
                    if code == "RIPPLE"
                    else "Toca sob a fala anterior (só empurra se cruzar 0ms)"
                ),
                is_current=(idx == cur_idx),
                payload=(idx, code, lbl),
            )
            for idx, (code, lbl) in enumerate(self._entry_mode_options)
        ]

        def _on_pick(chosen: CycleDropdownItem) -> None:
            idx, code, lbl = chosen.payload
            self.selected_entry_mode = code
            self.choice_entry_mode.SetSelection(idx)
            self._update_context_header()
            self.controller.announce(f"Modo de Pre-Roll selecionado: {lbl}")

        dlg = CycleDropdownDialog(
            parent=self,
            controller=self.controller,
            title="Modo de Entrada Pre-Roll (M)",
            items=items,
            initial_selected_idx=cur_idx,
            origin_element_id="sfx-results-list",
            origin_control=self.list_ctrl,
            on_select=_on_pick,
        )
        dlg.ShowModal()
        dlg.Destroy()

    def _on_spatial_choice(self, event: wx.CommandEvent) -> None:
        idx = self.choice_spatial.GetSelection()
        if 0 <= idx < len(self._spatial_presets):
            self.selected_spatial = self._spatial_presets[idx]
            self._update_context_header()
            self.controller.announce(f"Posição espacial selecionada: {self.selected_spatial.value}")

    def _cycle_spatial(self, direction: int) -> None:
        cur_idx = self._spatial_presets.index(self.selected_spatial)
        next_idx = (cur_idx + direction) % len(self._spatial_presets)
        self.selected_spatial = self._spatial_presets[next_idx]
        self.choice_spatial.SetSelection(next_idx)
        self._update_context_header()
        self.controller.announce(
            f"Posição espacial: {self.selected_spatial.value} ({next_idx + 1} de {len(self._spatial_presets)})"
        )

    def _open_spatial_dropdown(self) -> None:
        cur_idx = self._spatial_presets.index(self.selected_spatial)
        items = [
            CycleDropdownItem(
                id=p.value,
                label=p.value,
                is_current=(idx == cur_idx),
                payload=(idx, p),
            )
            for idx, p in enumerate(self._spatial_presets)
        ]

        def _on_pick(chosen: CycleDropdownItem) -> None:
            idx, p = chosen.payload
            self.selected_spatial = p
            self.choice_spatial.SetSelection(idx)
            self._update_context_header()
            self.controller.announce(f"Posição espacial selecionada: {p.value}")

        dlg = CycleDropdownDialog(
            parent=self,
            controller=self.controller,
            title="Posição Espacial 3D (S)",
            items=items,
            initial_selected_idx=cur_idx,
            origin_element_id="sfx-results-list",
            origin_control=self.list_ctrl,
            on_select=_on_pick,
        )
        dlg.ShowModal()
        dlg.Destroy()

    def _default_gain_for_layer(self) -> float:
        if self.selected_layer == StemLayer.AMBIENCE:
            return -20.0
        if self.selected_layer == StemLayer.MUSIC:
            return -14.0
        return 0.0

    def preview_selected_isolated(self) -> None:
        item = self.current_sfx
        if not item:
            self.controller.announce("Nenhum efeito selecionado para pré-escuta.")
            return
        self.controller.announce(f"Pré-escuta isolada: {item.get('name')}")
        bm.preview_sfx_isolated(bm.SfxPreviewRequest(sfx_id=item["id"]))

    def audition_selected_in_place(self) -> None:
        item = self.current_sfx
        if not item:
            self.controller.announce("Nenhum efeito selecionado.")
            return
        word_id = self.controller.project.selected_word_id
        w_txt = self.controller.find_selected_word_text()
        if self.selected_offset_ms < 0:
            sec = abs(self.selected_offset_ms) / 1000.0
            self.controller.announce(
                f'Audition in Place: {item.get("name")} ({self._layer_label()}) iniciando {sec:.1f}s antes de "{w_txt}".'
            )
        else:
            self.controller.announce(f'Audition in Place: {item.get("name")} na palavra "{w_txt}".')
        bm.audition_sfx_in_place(
            bm.AnchorSfxRequest(
                sfx_id=item["id"],
                word_id=word_id,
                layer=self.selected_layer,
                spatial_preset=self.selected_spatial,
                gain_db=self._default_gain_for_layer(),
                offset_ms=self.selected_offset_ms,
                entry_mode=self.selected_entry_mode,
                loop_scene=(self.selected_layer in (StemLayer.AMBIENCE, StemLayer.MUSIC)),
            )
        )

    def anchor_selected_sfx(self) -> None:
        item = self.current_sfx
        if not item:
            self.controller.announce("Selecione um efeito sonoro para ancorar.")
            return
        word_id = self.controller.project.selected_word_id
        resp = bm.anchor_sfx(
            bm.AnchorSfxRequest(
                sfx_id=item["id"],
                word_id=word_id,
                layer=self.selected_layer,
                spatial_preset=self.selected_spatial,
                gain_db=self._default_gain_for_layer(),
                offset_ms=self.selected_offset_ms,
                entry_mode=self.selected_entry_mode,
                loop_scene=(self.selected_layer in (StemLayer.AMBIENCE, StemLayer.MUSIC)),
            )
        )
        msg = resp.get("spoken") or f"Efeito {item.get('name')} ancorado."
        self._return_to_script(msg)

    def _return_to_script(self, announcement: str) -> None:
        self.controller.announce(announcement)
        if self.on_return_to_script:
            self.on_return_to_script()

    def open_library_folder_dialog(self, origin_control: Optional[wx.Window] = None) -> None:
        from ui_wx.dialogs.project_dialogs import SfxLibraryFolderDialog

        orig = origin_control or self.FindFocus() or self.list_ctrl

        def _after_change(_res: Dict[str, Any]) -> None:
            self._update_context_header()
            self.run_search(self.search_input.GetValue(), announce_count=False)

        dlg = SfxLibraryFolderDialog(
            parent=self,
            controller=self.controller,
            origin_control=orig,
            origin_panel="SFX_LIBRARIAN",
            on_done=_after_change,
        )
        dlg.ShowModal()
        dlg.Destroy()

    def _on_context_menu(self, event: wx.ContextMenuEvent) -> None:
        item = self.current_sfx
        menu = wx.Menu()
        id_iso = wx.NewIdRef()
        id_ctx = wx.NewIdRef()
        id_anchor = wx.NewIdRef()
        id_layer = wx.NewIdRef()
        id_offset = wx.NewIdRef()
        id_mode = wx.NewIdRef()
        id_folder = wx.NewIdRef()
        id_back = wx.NewIdRef()

        if item:
            menu.Append(id_iso, f"Ouvir '{item.get('name')}' Isolado\tEspaço")
            menu.Append(id_ctx, "Ouvir no Contexto da Fala (Audition in Place)\tTab")
            menu.Append(id_anchor, "Ancorar na Palavra Selecionada\tEnter")
            menu.AppendSeparator()
        menu.Append(id_layer, f"Escolher Camada ({self._layer_label()})...\tCtrl+L")
        menu.Append(id_offset, f"Escolher Antecedência / Pre-Roll ({self._offset_label()})...\tCtrl+O")
        menu.Append(id_mode, f"Escolher Modo Pre-Roll ({self._entry_mode_label()})...\tCtrl+M")
        menu.Append(id_folder, "Escolher Pasta da Biblioteca de Áudio...\tCtrl+P")
        menu.AppendSeparator()
        menu.Append(id_back, "Voltar ao Roteiro Vivo\tEsc")

        if item:
            self.Bind(wx.EVT_MENU, lambda e: self.preview_selected_isolated(), id=id_iso)
            self.Bind(wx.EVT_MENU, lambda e: self.audition_selected_in_place(), id=id_ctx)
            self.Bind(wx.EVT_MENU, lambda e: self.anchor_selected_sfx(), id=id_anchor)
        self.Bind(wx.EVT_MENU, lambda e: self._open_layer_dropdown(), id=id_layer)
        self.Bind(wx.EVT_MENU, lambda e: self._open_offset_dropdown(), id=id_offset)
        self.Bind(wx.EVT_MENU, lambda e: self._open_entry_mode_dropdown(), id=id_mode)
        self.Bind(wx.EVT_MENU, lambda e: self.open_library_folder_dialog(self.list_ctrl), id=id_folder)
        self.Bind(wx.EVT_MENU, lambda e: self._return_to_script("Voltando ao Roteiro Vivo."), id=id_back)

        self.PopupMenu(menu)
        menu.Destroy()
