# Role: controller
"""Diálogos do Gerenciador Estrutural de Cenas (`Alt+C`) e Propriedades da Cena (`F2`/`E`)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, List, Optional
import wx

from backend.main import (
    SceneCreateRequest, SceneDeleteRequest, SceneMergeRequest, SceneReorderRequest,
    SceneSplitRequest, SceneUpdateRequest, api_create_scene, api_delete_scene,
    api_merge_scenes, api_reorder_scene, api_split_scene, api_update_scene,
)
from backend.models.project import Scene
from ui_wx.focus_guard import bind_dialog_safe_close, is_auto_repeat, schedule_safe_focus

if TYPE_CHECKING:
    from ui_wx.controller import StudioController


class SceneEditPropsDialog(wx.Dialog):
    """Sub-diálogo acessível (F2 / E) para editar Título, Acústica IR, Pontes e Crossfade da Cena."""

    ENV_OPTIONS: List[str] = [
        "Quarto Neutro", "Estúdio Seco (Booth)", "Sala de Estar", "Salão Amplo (Hall)",
        "Caverna / Subterrâneo", "Rua / Exterior Aberto", "Interior de Veículo", "Catedral / Igreja",
    ]

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        scene: Scene,
        origin_control: Optional[wx.Window] = None,
        origin_element_id: str = "scene-manager-list",
    ) -> None:
        super().__init__(parent, title=f"Editar Propriedades da Cena — {scene.title}", size=(580, 410), style=wx.DEFAULT_DIALOG_STYLE)
        self.ctrl, self.scene = controller, scene
        self.origin_control, self.origin_element_id = origin_control, origin_element_id
        cur_env = str(getattr(scene.environment_preset, "value", scene.environment_preset) or "Quarto Neutro")
        self.presets = list(self.ENV_OPTIONS)
        if cur_env not in self.presets:
            self.presets.insert(0, cur_env)

        root = wx.BoxSizer(wx.VERTICAL)
        row_title = wx.BoxSizer(wx.HORIZONTAL)
        row_title.Add(wx.StaticText(self, label="&Título da Cena:"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        self.txt_title = wx.TextCtrl(self, value=scene.title)
        self.txt_title.SetName("Título da Cena")
        row_title.Add(self.txt_title, 1, wx.EXPAND)
        root.Add(row_title, 0, wx.ALL | wx.EXPAND, 10)

        row_env = wx.BoxSizer(wx.HORIZONTAL)
        row_env.Add(wx.StaticText(self, label="&Ambiente Acústico:"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        self.choice_env = wx.Choice(self, choices=self.presets)
        self.choice_env.SetName("Ambiente Acústico da Cena")
        self.choice_env.SetSelection(self.presets.index(cur_env) if cur_env in self.presets else 0)
        row_env.Add(self.choice_env, 1, wx.EXPAND)
        root.Add(row_env, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        row_xfade = wx.BoxSizer(wx.HORIZONTAL)
        row_xfade.Add(wx.StaticText(self, label="&Crossfade entre Cenas (ms):"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        raw_xf = getattr(scene, "crossfade_ms", None)
        self.txt_xfade = wx.TextCtrl(self, value=str(1200 if raw_xf is None else int(raw_xf)))
        self.txt_xfade.SetName("Crossfade entre Cenas em milissegundos")
        row_xfade.Add(self.txt_xfade, 1, wx.EXPAND)
        root.Add(row_xfade, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        row_rev = wx.BoxSizer(wx.HORIZONTAL)
        row_rev.Add(wx.StaticText(self, label="&Reverb IR (%):"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        raw_wet = getattr(scene, "reverb_wet_pct", None)
        self.txt_reverb_wet = wx.TextCtrl(self, value=f"{float(18.0 if raw_wet is None else raw_wet):.0f}")
        self.txt_reverb_wet.SetName("Porcentagem de Reverb por Convolução da Cena")
        row_rev.Add(self.txt_reverb_wet, 1, wx.EXPAND)
        row_rev.Add(wx.StaticText(self, label="Cauda IR (ms):"), 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT | wx.RIGHT, 8)
        raw_sp = getattr(scene, "spillover_tail_ms", None)
        self.txt_spillover = wx.TextCtrl(self, value=str(800 if raw_sp is None else int(raw_sp)))
        self.txt_spillover.SetName("Cauda de Spillover de Reverb em milissegundos")
        row_rev.Add(self.txt_spillover, 1, wx.EXPAND)
        self.chk_music_bridge = wx.CheckBox(self, label="Ponte &Musical")
        self.chk_music_bridge.SetValue(bool(getattr(scene, "music_bridge", False)))
        row_rev.Add(self.chk_music_bridge, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 10)
        root.Add(row_rev, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

        row_ir = wx.BoxSizer(wx.HORIZONTAL)
        row_ir.Add(wx.StaticText(self, label="IR &WAV Próprio:"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        self.txt_custom_ir = wx.TextCtrl(self, value=str(getattr(scene, "custom_ir_path", None) or ""))
        self.txt_custom_ir.SetName("Caminho de arquivo WAV para Resposta ao Impulso personalizada")
        row_ir.Add(self.txt_custom_ir, 1, wx.EXPAND)
        self.btn_browse_ir = wx.Button(self, label="&Escolher...")
        self.btn_browse_ir.Bind(wx.EVT_BUTTON, self._on_browse_ir)
        row_ir.Add(self.btn_browse_ir, 0, wx.LEFT, 8)
        root.Add(row_ir, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

        row_roll = wx.BoxSizer(wx.HORIZONTAL)
        row_roll.Add(wx.StaticText(self, label="&Intro Cena (ms):"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        self.txt_intro_pre = wx.TextCtrl(self, value=str(int(getattr(scene, "intro_preroll_ms", 0) or 0)))
        self.txt_intro_pre.SetName("Pré-roll de introdução antes da 1ª fala em ms")
        row_roll.Add(self.txt_intro_pre, 1, wx.EXPAND)
        row_roll.Add(wx.StaticText(self, label="&Outro Cena (ms):"), 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT | wx.RIGHT, 8)
        self.txt_outro_post = wx.TextCtrl(self, value=str(int(getattr(scene, "outro_postroll_ms", 0) or 0)))
        self.txt_outro_post.SetName("Post-roll de saída após última fala em ms")
        row_roll.Add(self.txt_outro_post, 1, wx.EXPAND)
        root.Add(row_roll, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

        btn_row = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_ok = wx.Button(self, wx.ID_OK, "&Salvar (Enter)")
        self.btn_cancel = wx.Button(self, wx.ID_CANCEL, "&Cancelar (Esc)")
        self.btn_ok.SetDefault()
        btn_row.Add(self.btn_ok, 0, wx.RIGHT, 8)
        btn_row.Add(self.btn_cancel, 0)
        root.Add(btn_row, 0, wx.ALL | wx.ALIGN_RIGHT, 10)

        self.SetSizer(root)
        self.CentreOnParent()
        self.btn_ok.Bind(wx.EVT_BUTTON, lambda _e: self._close_with(wx.ID_OK))
        self.btn_cancel.Bind(wx.EVT_BUTTON, lambda _e: self._close_with(wx.ID_CANCEL))
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self._restore_origin_focus = bind_dialog_safe_close(
            self, origin_control=self.origin_control, origin_element_id=self.origin_element_id,
            controller=self.ctrl, origin_panel="SCRIPT",
        )
        self.ctrl.record_focus_change("scene-edit-props-title", "SCRIPT")
        self.ctrl.announce(
            f"Propriedades da cena {scene.title} abertas. Edite título, ambiente acústico, crossfade e reverb IR. Enter salva, Escape cancela.",
            assertive=False,
        )
        schedule_safe_focus(self.txt_title, select_all=True)

    def _close_with(self, code: int) -> None:
        self.EndModal(code) if self.IsModal() else self.Close()
        self._restore_origin_focus()

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code, is_rep = event.GetKeyCode(), is_auto_repeat(event)
        if code == wx.WXK_ESCAPE:
            if not is_rep:
                self._close_with(wx.ID_CANCEL)
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not event.ControlDown() and not event.AltDown():
            focused = wx.Window.FindFocus()
            if isinstance(focused, wx.Choice) or (isinstance(focused, wx.Button) and focused is not self.btn_ok):
                event.Skip()
                return
            if not is_rep:
                self._close_with(wx.ID_OK)
            return
        event.Skip()

    def _on_browse_ir(self, _event: wx.CommandEvent) -> None:
        with wx.FileDialog(self, "Selecionar arquivo IR (.wav)", wildcard="Áudio WAV (*.wav)|*.wav", style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as fd:
            if fd.ShowModal() == wx.ID_OK:
                picked = fd.GetPath()
                self.txt_custom_ir.SetValue(picked)
                self.ctrl.announce(f"Arquivo IR selecionado: {Path(picked).name}.", assertive=True)
        schedule_safe_focus(self.txt_custom_ir)


class SceneManagerDialog(wx.Dialog):
    """
    Gerenciador Estrutural de Cenas (Alt+C no Roteiro Vivo / Menu Roteiro):
    - Setas Cima/Baixo: navega pelas cenas do projeto
    - Enter: salta o Roteiro Vivo para a cena selecionada e fecha
    - Insert / Shift+Insert: cria nova cena depois / antes da cena selecionada
    - D: divide a cena atual na fala em que o cursor do Roteiro Vivo está posicionado
    - M: funde a cena selecionada com a cena adjacente
    - F2 (ou E): edita Título, Ambiente Acústico e Crossfade da cena
    - Alt+Seta Cima / Alt+Seta Baixo (ou [ / ]): reordena a cena para cima ou para baixo
    - Delete: exclui a cena selecionada (se houver mais de 1 cena)
    """

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        initial_scene_id: Optional[str] = None,
        current_scene_id: Optional[str] = None,
        current_line_id: Optional[str] = None,
        origin_element_id: str = "script-timeline-focus-zone",
        origin_control: Optional[wx.Window] = None,
    ) -> None:
        super().__init__(
            parent,
            title="Gerenciador Estrutural de Cenas (Alt+C)",
            size=(860, 480),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.ctrl = controller
        self.selected_scene_id: Optional[str] = initial_scene_id or current_scene_id or controller.project.selected_scene_id
        self.current_line_id: Optional[str] = current_line_id or controller.project.selected_line_id
        self.origin_element_id = origin_element_id
        self.origin_control: Optional[wx.Window] = origin_control
        self.scenes: List[Scene] = []
        self.selected_index: int = 0
        self.jumped_scene_id: Optional[str] = None
        self._build_ui()
        self.refresh_scenes(preserve_scene_id=self.selected_scene_id)
        self.CentreOnParent()
        self._restore_origin = bind_dialog_safe_close(
            self, origin_control=self.origin_control, origin_element_id=self.origin_element_id,
            controller=self.ctrl, origin_panel="SCRIPT",
        )

        self.ctrl.record_telemetry(
            "FOCUS_CHANGE",
            f"Gerenciador Estrutural de Cenas aberto ({len(self.scenes)} cenas)",
            active_element_id="scene-manager-list",
        )
        first_sc = self._current_scene()
        first_txt = f" {self.format_scene_speech(first_sc, self.selected_index)}" if first_sc else ""
        self.ctrl.announce(f"Gerenciador de Cenas ({len(self.scenes)} cenas).{first_txt}", assertive=False)
        schedule_safe_focus(self.list_ctrl)

    def _build_ui(self) -> None:
        root = wx.BoxSizer(wx.VERTICAL)

        self.lbl_header = wx.StaticText(
            self,
            label="Estrutura de Cenas do Projeto [Insert=Nova | D=Dividir na Fala | M=Fundir | F2=Editar | Alt+Cima/Baixo=Reordenar | Del=Excluir]",
        )
        root.Add(self.lbl_header, 0, wx.ALL | wx.EXPAND, 8)

        self.list_ctrl = wx.ListCtrl(
            self,
            style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN | wx.WANTS_CHARS,
        )
        self.list_ctrl.SetName("Lista de Cenas do Projeto")
        self.list_ctrl.InsertColumn(0, "#", width=45)
        self.list_ctrl.InsertColumn(1, "Título da Cena", width=260)
        self.list_ctrl.InsertColumn(2, "Falas", width=80)
        self.list_ctrl.InsertColumn(3, "Efeitos", width=80)
        self.list_ctrl.InsertColumn(4, "Ambiente Acústico", width=220)
        self.list_ctrl.InsertColumn(5, "Crossfade", width=100)

        self.list_ctrl.Bind(wx.EVT_KEY_DOWN, self._on_list_key_down)
        self.list_ctrl.Bind(wx.EVT_CHAR, self._on_list_char)
        self.list_ctrl.Bind(wx.EVT_CONTEXT_MENU, self._on_context_menu)
        root.Add(self.list_ctrl, 1, wx.ALL | wx.EXPAND, 8)

        btn_row = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_go = wx.Button(self, wx.ID_OK, "Ir para &Cena (Enter)")
        self.btn_new = wx.Button(self, wx.ID_ANY, "&Nova Cena (Insert)")
        self.btn_split = wx.Button(self, wx.ID_ANY, "&Dividir na Fala Atual (D)")
        self.btn_merge = wx.Button(self, wx.ID_ANY, "&Fundir com Próxima (M)")
        self.btn_edit = wx.Button(self, wx.ID_ANY, "&Editar (F2)")
        self.btn_del = wx.Button(self, wx.ID_ANY, "E&xcluir (Del)")
        self.btn_close = wx.Button(self, wx.ID_CANCEL, "&Fechar (Esc)")

        self.btn_go.Bind(wx.EVT_BUTTON, lambda _e: self._jump_and_close())
        self.btn_new.Bind(wx.EVT_BUTTON, lambda _e: self._create_new_scene(before=False))
        self.btn_split.Bind(wx.EVT_BUTTON, lambda _e: self._split_at_current_line())
        self.btn_merge.Bind(wx.EVT_BUTTON, lambda _e: self._merge_selected_scene())
        self.btn_edit.Bind(wx.EVT_BUTTON, lambda _e: self._edit_selected_scene())
        self.btn_del.Bind(wx.EVT_BUTTON, lambda _e: self._delete_selected_scene())
        self.btn_close.Bind(wx.EVT_BUTTON, lambda _e: self._close_cancel())

        for b in (self.btn_go, self.btn_new, self.btn_split, self.btn_merge, self.btn_edit, self.btn_del, self.btn_close):
            btn_row.Add(b, 0, wx.RIGHT, 6)
        root.Add(btn_row, 0, wx.ALL | wx.ALIGN_RIGHT, 8)

        self.SetSizer(root)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)

    def refresh_scenes(self, preserve_scene_id: Optional[str] = None) -> None:
        self.scenes = list(self.ctrl.project.acts[0].scenes) if self.ctrl.project.acts and self.ctrl.project.acts[0].scenes else []
        target_id = preserve_scene_id or self.selected_scene_id
        self.list_ctrl.Freeze()
        try:
            new_sel = 0
            reuse = self.list_ctrl.GetItemCount() == len(self.scenes)
            if not reuse:
                self.list_ctrl.DeleteAllItems()
            for idx, sc in enumerate(self.scenes):
                row = idx if reuse else self.list_ctrl.InsertItem(idx, str(idx + 1))
                env_desc = str(getattr(sc.environment_preset, "value", sc.environment_preset) or "Quarto Neutro")
                vals = (str(idx + 1), sc.title, f"{len(sc.lines)} falas", f"{len(sc.scene_events)} efeitos", env_desc, f"{getattr(sc, 'crossfade_ms', 1200)} ms")
                for ci, val in enumerate(vals):
                    if reuse or ci > 0:
                        self.list_ctrl.SetItem(row, ci, val)
                if target_id and sc.id == target_id:
                    new_sel = idx
            if self.scenes:
                self.selected_index = max(0, min(new_sel, len(self.scenes) - 1))
                self.selected_scene_id = self.scenes[self.selected_index].id
                self.list_ctrl.Select(self.selected_index)
                self.list_ctrl.Focus(self.selected_index)
        finally:
            self.list_ctrl.Thaw()

    def _current_scene(self) -> Optional[Scene]:
        if not self.scenes:
            return None
        return self.scenes[max(0, min(self.selected_index, len(self.scenes) - 1))]

    def format_scene_speech(self, sc: Scene, index: Optional[int] = None) -> str:
        pos = f"{index + 1} de {len(self.scenes)}: " if index is not None else ""
        env_desc = str(getattr(sc.environment_preset, "value", sc.environment_preset) or "Quarto Neutro")
        return (
            f"{pos}{sc.title} — {len(sc.lines)} falas, {len(sc.scene_events)} efeitos ancorados, "
            f"Ambiente: {env_desc}, Crossfade: {getattr(sc, 'crossfade_ms', 1200)}ms."
        )

    def _on_list_char(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_TAB:
            event.Skip()

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code, ctrl, shift, is_rep = event.GetKeyCode(), event.ControlDown(), event.ShiftDown(), event.IsAutoRepeat()
        if code == wx.WXK_ESCAPE:
            if not is_rep:
                self._close_cancel()
            return
        if ctrl and not shift and code == ord("Z"):
            if not is_rep:
                res = self.ctrl.undo()
                self.refresh_scenes()
                self.ctrl.announce(res.get("spoken", "Desfeito."), assertive=True)
            return
        if (ctrl and not shift and code == ord("Y")) or (ctrl and shift and code == ord("Z")):
            if not is_rep:
                res = self.ctrl.redo()
                self.refresh_scenes()
                self.ctrl.announce(res.get("spoken", "Refeito."), assertive=True)
            return
        event.Skip()

    def _move_selection(self, step: int) -> None:
        if not self.scenes:
            return
        self.selected_index = (self.selected_index + step) % len(self.scenes)
        sc = self.scenes[self.selected_index]
        self.selected_scene_id = sc.id
        self.list_ctrl.Select(self.selected_index)
        self.list_ctrl.Focus(self.selected_index)
        self.ctrl.announce(self.format_scene_speech(sc, self.selected_index), assertive=True)

    def _on_list_key_down(self, event: wx.KeyEvent) -> None:
        code, ctrl, shift, alt = event.GetKeyCode(), event.ControlDown(), event.ShiftDown(), event.AltDown()
        if event.IsAutoRepeat() and (code not in (wx.WXK_UP, wx.WXK_DOWN) or alt):
            return

        if code == wx.WXK_DOWN and not alt and not ctrl:
            self._move_selection(1); return
        if code == wx.WXK_UP and not alt and not ctrl:
            self._move_selection(-1); return
        if (alt and code == wx.WXK_UP) or code == ord("["):
            self._reorder_selected_scene(-1); return
        if (alt and code == wx.WXK_DOWN) or code == ord("]"):
            self._reorder_selected_scene(1); return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._jump_and_close(); return
        if code == wx.WXK_INSERT:
            self._create_new_scene(before=shift); return
        if code == ord("D") and not ctrl:
            self._split_at_current_line(); return
        if code == ord("M") and not ctrl:
            self._merge_selected_scene(); return
        if code in (wx.WXK_F2, ord("E")) and not ctrl:
            self._edit_selected_scene(); return
        if code == wx.WXK_DELETE:
            self._delete_selected_scene(); return
        event.Skip()

    def _create_new_scene(self, before: bool = False) -> None:
        sc = self._current_scene()
        res = api_create_scene(SceneCreateRequest(
            title=f"Cena {len(self.scenes) + 1}", anchor_scene_id=sc.id if sc else None,
            position="before" if before else "after", active_panel="SCRIPT",
        ))
        self.refresh_scenes(preserve_scene_id=res.get("scene_id"))
        self.ctrl.announce(res.get("spoken", "Nova cena criada."), assertive=True)

    def _split_at_current_line(self) -> None:
        res = api_split_scene(SceneSplitRequest(line_id=self.current_line_id, active_panel="SCRIPT"))
        self.refresh_scenes(preserve_scene_id=res.get("new_scene_id"))
        self.ctrl.announce(res.get("spoken", "Cena dividida."), assertive=True)

    def _merge_selected_scene(self) -> None:
        sc = self._current_scene()
        if not sc:
            return
        res = api_merge_scenes(SceneMergeRequest(scene_id=sc.id, active_panel="SCRIPT"))
        self.refresh_scenes(preserve_scene_id=res.get("scene_id"))
        self.ctrl.announce(res.get("spoken", "Cenas fundidas."), assertive=True)

    def _reorder_selected_scene(self, direction: int) -> None:
        sc = self._current_scene()
        if not sc:
            return
        res = api_reorder_scene(SceneReorderRequest(scene_id=sc.id, direction=direction, active_panel="SCRIPT"))
        self.refresh_scenes(preserve_scene_id=sc.id)
        self.ctrl.announce(res.get("spoken", "Cena reordenada."), assertive=True)

    def _edit_selected_scene(self) -> None:
        sc = self._current_scene()
        if not sc:
            return
        dlg = SceneEditPropsDialog(self, self.ctrl, sc, origin_control=self.list_ctrl)
        if dlg.ShowModal() == wx.ID_OK:
            new_title = dlg.txt_title.GetValue().strip() or sc.title
            new_env = dlg.presets[max(0, dlg.choice_env.GetSelection())]
            parse_i = lambda raw, prev, hi: max(0, min(hi, int(raw.strip()))) if raw.strip().lstrip("-").isdigit() else prev
            new_xfade = parse_i(dlg.txt_xfade.GetValue(), sc.crossfade_ms, 60000)
            try:
                new_wet = max(0.0, min(100.0, float(dlg.txt_reverb_wet.GetValue().replace(",", ".").strip())))
            except ValueError:
                new_wet = float(getattr(sc, "reverb_wet_pct", 18.0) or 18.0)
            res = api_update_scene(SceneUpdateRequest(scene_id=sc.id, title=new_title, environment_preset=new_env, crossfade_ms=new_xfade, active_panel="SCRIPT"))
            sc.reverb_wet_pct = new_wet
            raw_sp = getattr(sc, "spillover_tail_ms", None)
            sc.spillover_tail_ms = parse_i(dlg.txt_spillover.GetValue(), 800 if raw_sp is None else int(raw_sp), 5000)
            sc.intro_preroll_ms = parse_i(dlg.txt_intro_pre.GetValue(), int(getattr(sc, "intro_preroll_ms", 0) or 0), 30000)
            sc.outro_postroll_ms = parse_i(dlg.txt_outro_post.GetValue(), int(getattr(sc, "outro_postroll_ms", 0) or 0), 30000)
            sc.custom_ir_path = dlg.txt_custom_ir.GetValue().strip() or None
            sc.music_bridge = bool(dlg.chk_music_bridge.GetValue())
            self.ctrl.audio_engine.invalidate_mix_cache()
            if hasattr(self.ctrl, "state") and hasattr(self.ctrl.state, "auto_save"):
                self.ctrl.state.auto_save(reason="SCENE_PROPS")
            self.ctrl.record_telemetry("STATE_MUTATION", "Propriedades de cena e acústica IR atualizadas", details={"scene_id": sc.id})
            self.refresh_scenes(preserve_scene_id=sc.id)
            dlg.Destroy()
            schedule_safe_focus(self.list_ctrl)
            self.ctrl.announce(res.get("spoken", "Cena atualizada."), assertive=True)
            return
        dlg.Destroy()
        schedule_safe_focus(self.list_ctrl)

    def _delete_selected_scene(self) -> None:
        sc = self._current_scene()
        if not sc:
            return
        res = api_delete_scene(SceneDeleteRequest(scene_id=sc.id, active_panel="SCRIPT"))
        self.refresh_scenes(preserve_scene_id=res.get("next_scene_id"))
        self.ctrl.announce(res.get("spoken", "Cena excluída."), assertive=True)

    def _jump_and_close(self) -> None:
        sc = self._current_scene()
        if not sc:
            self._close_cancel()
            return
        self.jumped_scene_id = sc.id
        self.EndModal(wx.ID_OK) if self.IsModal() else self.Close()
        self._restore_origin()

    def _close_cancel(self) -> None:
        self.EndModal(wx.ID_CANCEL) if self.IsModal() else self.Close()
        self._restore_origin()
        self.ctrl.announce("Gerenciador de cenas fechado.", assertive=True)

    def _on_context_menu(self, _event: wx.ContextMenuEvent) -> None:
        sc = self._current_scene()
        if not sc:
            return
        menu = wx.Menu()
        entries = (
            ("Ir para Esta Cena\tEnter", self._jump_and_close),
            ("Criar Nova Cena Depois\tInsert", lambda: self._create_new_scene(before=False)),
            ("Dividir Cena na Fala Atual\tD", self._split_at_current_line),
            ("Fundir com Próxima Cena\tM", self._merge_selected_scene),
            ("Editar Título, Ambiente e Crossfade...\tF2", self._edit_selected_scene),
            None,
            ("Mover Cena para Cima\tAlt+Seta Cima", lambda: self._reorder_selected_scene(-1)),
            ("Mover Cena para Baixo\tAlt+Seta Baixo", lambda: self._reorder_selected_scene(1)),
            None,
            ("Excluir Cena\tDelete", self._delete_selected_scene),
        )
        for entry in entries:
            if entry is None:
                menu.AppendSeparator()
            else:
                lbl, cb = entry
                mid = wx.NewIdRef()
                menu.Append(mid, lbl)
                self.Bind(wx.EVT_MENU, lambda _e, fn=cb: fn(), id=mid)
        self.PopupMenu(menu)
        menu.Destroy()
