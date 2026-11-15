# Role: controller
from __future__ import annotations

from typing import TYPE_CHECKING, List, Optional
import wx

from backend.main import (
    SceneCreateRequest,
    SceneDeleteRequest,
    SceneMergeRequest,
    SceneReorderRequest,
    SceneSplitRequest,
    SceneUpdateRequest,
    api_create_scene,
    api_delete_scene,
    api_merge_scenes,
    api_reorder_scene,
    api_split_scene,
    api_update_scene,
)
from backend.models.project import Scene, SpatialPreset
from ui_wx.focus_guard import safe_focus, schedule_safe_focus

if TYPE_CHECKING:
    from ui_wx.controller import StudioController


class SceneEditPropsDialog(wx.Dialog):
    """Sub-diálogo acessível (F2 / E) para editar Título, Ambiente Acústico e Crossfade da Cena."""

    ENV_OPTIONS: List[str] = [
        "Quarto Neutro",
        "Estúdio Seco (Booth)",
        "Sala de Estar",
        "Salão Amplo (Hall)",
        "Caverna / Subterrâneo",
        "Rua / Exterior Aberto",
        "Interior de Veículo",
        "Catedral / Igreja",
    ]

    def __init__(self, parent: wx.Window, controller: StudioController, scene: Scene) -> None:
        super().__init__(
            parent,
            title=f"Editar Propriedades da Cena — {scene.title}",
            size=(520, 290),
            style=wx.DEFAULT_DIALOG_STYLE,
        )
        self.ctrl = controller
        self.scene = scene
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
        cur_p_idx = self.presets.index(cur_env) if cur_env in self.presets else 0
        self.choice_env.SetSelection(cur_p_idx)
        row_env.Add(self.choice_env, 1, wx.EXPAND)
        root.Add(row_env, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        row_xfade = wx.BoxSizer(wx.HORIZONTAL)
        row_xfade.Add(wx.StaticText(self, label="&Crossfade entre Cenas (ms):"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        self.txt_xfade = wx.TextCtrl(self, value=str(int(getattr(scene, "crossfade_ms", 1200) or 1200)))
        self.txt_xfade.SetName("Crossfade entre Cenas em milissegundos")
        row_xfade.Add(self.txt_xfade, 1, wx.EXPAND)
        root.Add(row_xfade, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        btn_row = wx.BoxSizer(wx.HORIZONTAL)
        btn_ok = wx.Button(self, wx.ID_OK, "&Salvar (Enter)")
        btn_cancel = wx.Button(self, wx.ID_CANCEL, "&Cancelar (Esc)")
        btn_ok.SetDefault()
        btn_row.Add(btn_ok, 0, wx.RIGHT, 8)
        btn_row.Add(btn_cancel, 0)
        root.Add(btn_row, 0, wx.ALL | wx.ALIGN_RIGHT, 10)

        self.SetSizer(root)
        self.CentreOnParent()
        schedule_safe_focus(self.txt_title, select_all=True)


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

        self.ctrl.record_telemetry(
            "FOCUS_CHANGE",
            f"Gerenciador Estrutural de Cenas aberto ({len(self.scenes)} cenas)",
            active_element_id="scene-manager-list",
        )
        self.ctrl.announce(
            f"Gerenciador de Cenas ({len(self.scenes)} cenas). "
            f"Setas navegam, Enter vai para a cena, Insert cria nova cena, D divide a cena na fala atual, "
            f"M funde cenas, F2 edita título e crossfade, Alt+Cima e Baixo reordenam, Delete exclui.",
            assertive=False,
        )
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
        self.scenes = (
            list(self.ctrl.project.acts[0].scenes)
            if self.ctrl.project.acts and self.ctrl.project.acts[0].scenes
            else []
        )
        target_id = preserve_scene_id or self.selected_scene_id
        self.list_ctrl.Freeze()
        try:
            new_sel = 0
            if self.list_ctrl.GetItemCount() == len(self.scenes):
                for idx, sc in enumerate(self.scenes):
                    self.list_ctrl.SetItem(idx, 0, str(idx + 1))
                    self.list_ctrl.SetItem(idx, 1, sc.title)
                    self.list_ctrl.SetItem(idx, 2, f"{len(sc.lines)} falas")
                    self.list_ctrl.SetItem(idx, 3, f"{len(sc.scene_events)} efeitos")
                    env_desc = str(getattr(sc.environment_preset, "value", sc.environment_preset) or "Quarto Neutro")
                    self.list_ctrl.SetItem(idx, 4, env_desc)
                    self.list_ctrl.SetItem(idx, 5, f"{getattr(sc, 'crossfade_ms', 1200)} ms")
                    if target_id and sc.id == target_id:
                        new_sel = idx
            else:
                self.list_ctrl.DeleteAllItems()
                for idx, sc in enumerate(self.scenes):
                    row = self.list_ctrl.InsertItem(idx, str(idx + 1))
                    self.list_ctrl.SetItem(row, 1, sc.title)
                    self.list_ctrl.SetItem(row, 2, f"{len(sc.lines)} falas")
                    self.list_ctrl.SetItem(row, 3, f"{len(sc.scene_events)} efeitos")
                    env_desc = str(getattr(sc.environment_preset, "value", sc.environment_preset) or "Quarto Neutro")
                    self.list_ctrl.SetItem(row, 4, env_desc)
                    self.list_ctrl.SetItem(row, 5, f"{getattr(sc, 'crossfade_ms', 1200)} ms")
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
        code = event.GetKeyCode()
        ctrl = event.ControlDown()
        shift = event.ShiftDown()
        if code == wx.WXK_ESCAPE:
            self._close_cancel()
            return
        if ctrl and not shift and code == ord("Z"):
            res = self.ctrl.undo()
            self.refresh_scenes()
            self.ctrl.announce(res.get("spoken", "Desfeito."), assertive=True)
            return
        if (ctrl and not shift and code == ord("Y")) or (ctrl and shift and code == ord("Z")):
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
        code = event.GetKeyCode()
        ctrl = event.ControlDown()
        shift = event.ShiftDown()
        alt = event.AltDown()

        if code == wx.WXK_DOWN and not alt and not ctrl:
            self._move_selection(1)
            return
        if code == wx.WXK_UP and not alt and not ctrl:
            self._move_selection(-1)
            return
        if (alt and code == wx.WXK_UP) or code == ord("["):
            self._reorder_selected_scene(-1)
            return
        if (alt and code == wx.WXK_DOWN) or code == ord("]"):
            self._reorder_selected_scene(1)
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._jump_and_close()
            return
        if code == wx.WXK_INSERT:
            self._create_new_scene(before=shift)
            return
        if code == ord("D") and not ctrl:
            self._split_at_current_line()
            return
        if code == ord("M") and not ctrl:
            self._merge_selected_scene()
            return
        if code in (wx.WXK_F2, ord("E")) and not ctrl:
            self._edit_selected_scene()
            return
        if code in (wx.WXK_DELETE, wx.WXK_BACK):
            self._delete_selected_scene()
            return
        event.Skip()

    def _create_new_scene(self, before: bool = False) -> None:
        sc = self._current_scene()
        next_num = len(self.scenes) + 1
        res = api_create_scene(
            SceneCreateRequest(
                title=f"Cena {next_num}",
                anchor_scene_id=sc.id if sc else None,
                position="before" if before else "after",
                active_panel="SCRIPT",
            )
        )
        new_id = res.get("scene_id")
        self.refresh_scenes(preserve_scene_id=new_id)
        self.ctrl.announce(res.get("spoken", "Nova cena criada."), assertive=True)

    def _split_at_current_line(self) -> None:
        res = api_split_scene(
            SceneSplitRequest(
                line_id=self.current_line_id,
                active_panel="SCRIPT",
            )
        )
        new_id = res.get("new_scene_id")
        self.refresh_scenes(preserve_scene_id=new_id)
        self.ctrl.announce(res.get("spoken", "Cena dividida."), assertive=True)

    def _merge_selected_scene(self) -> None:
        sc = self._current_scene()
        if not sc:
            return
        res = api_merge_scenes(
            SceneMergeRequest(
                scene_id=sc.id,
                active_panel="SCRIPT",
            )
        )
        self.refresh_scenes(preserve_scene_id=res.get("scene_id"))
        self.ctrl.announce(res.get("spoken", "Cenas fundidas."), assertive=True)

    def _reorder_selected_scene(self, direction: int) -> None:
        sc = self._current_scene()
        if not sc:
            return
        res = api_reorder_scene(
            SceneReorderRequest(
                scene_id=sc.id,
                direction=direction,
                active_panel="SCRIPT",
            )
        )
        self.refresh_scenes(preserve_scene_id=sc.id)
        self.ctrl.announce(res.get("spoken", "Cena reordenada."), assertive=True)

    def _edit_selected_scene(self) -> None:
        sc = self._current_scene()
        if not sc:
            return
        dlg = SceneEditPropsDialog(self, self.ctrl, sc)
        if dlg.ShowModal() == wx.ID_OK:
            new_title = dlg.txt_title.GetValue().strip() or sc.title
            env_idx = max(0, dlg.choice_env.GetSelection())
            new_env = dlg.presets[env_idx]
            try:
                new_xfade = max(0, int(dlg.txt_xfade.GetValue().strip()))
            except ValueError:
                new_xfade = sc.crossfade_ms
            res = api_update_scene(
                SceneUpdateRequest(
                    scene_id=sc.id,
                    title=new_title,
                    environment_preset=new_env,
                    crossfade_ms=new_xfade,
                    active_panel="SCRIPT",
                )
            )
            self.refresh_scenes(preserve_scene_id=sc.id)
            dlg.Destroy()
            self.list_ctrl.SetFocus()
            self.ctrl.announce(res.get("spoken", "Cena atualizada."), assertive=True)
            return
        dlg.Destroy()
        self.list_ctrl.SetFocus()

    def _delete_selected_scene(self) -> None:
        sc = self._current_scene()
        if not sc:
            return
        res = api_delete_scene(
            SceneDeleteRequest(
                scene_id=sc.id,
                active_panel="SCRIPT",
            )
        )
        self.refresh_scenes(preserve_scene_id=res.get("next_scene_id"))
        self.ctrl.announce(res.get("spoken", "Cena excluída."), assertive=True)

    def _jump_and_close(self) -> None:
        sc = self._current_scene()
        if not sc:
            self._close_cancel()
            return
        self.jumped_scene_id = sc.id
        if self.IsModal():
            self.EndModal(wx.ID_OK)
        else:
            self.Close()
        self._restore_origin()

    def _close_cancel(self) -> None:
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Close()
        self._restore_origin()
        self.ctrl.announce("Gerenciador de cenas fechado.", assertive=True)

    def _restore_origin(self) -> None:
        self.ctrl.record_telemetry(
            "FOCUS_CHANGE",
            "Gerenciador de Cenas fechado; foco restaurado ao Roteiro Vivo",
            active_element_id="script-timeline-focus-zone",
        )
        safe_focus(self.origin_control)

    def _on_context_menu(self, _event: wx.ContextMenuEvent) -> None:
        sc = self._current_scene()
        if not sc:
            return
        menu = wx.Menu()
        id_go = wx.NewIdRef()
        id_new = wx.NewIdRef()
        id_split = wx.NewIdRef()
        id_merge = wx.NewIdRef()
        id_edit = wx.NewIdRef()
        id_up = wx.NewIdRef()
        id_dn = wx.NewIdRef()
        id_del = wx.NewIdRef()

        menu.Append(id_go, "Ir para Esta Cena\tEnter")
        menu.Append(id_new, "Criar Nova Cena Depois\tInsert")
        menu.Append(id_split, "Dividir Cena na Fala Atual\tD")
        menu.Append(id_merge, "Fundir com Próxima Cena\tM")
        menu.Append(id_edit, "Editar Título, Ambiente e Crossfade...\tF2")
        menu.AppendSeparator()
        menu.Append(id_up, "Mover Cena para Cima\tAlt+Seta Cima")
        menu.Append(id_dn, "Mover Cena para Baixo\tAlt+Seta Baixo")
        menu.AppendSeparator()
        menu.Append(id_del, "Excluir Cena\tDelete")

        self.Bind(wx.EVT_MENU, lambda _e: self._jump_and_close(), id=id_go)
        self.Bind(wx.EVT_MENU, lambda _e: self._create_new_scene(before=False), id=id_new)
        self.Bind(wx.EVT_MENU, lambda _e: self._split_at_current_line(), id=id_split)
        self.Bind(wx.EVT_MENU, lambda _e: self._merge_selected_scene(), id=id_merge)
        self.Bind(wx.EVT_MENU, lambda _e: self._edit_selected_scene(), id=id_edit)
        self.Bind(wx.EVT_MENU, lambda _e: self._reorder_selected_scene(-1), id=id_up)
        self.Bind(wx.EVT_MENU, lambda _e: self._reorder_selected_scene(1), id=id_dn)
        self.Bind(wx.EVT_MENU, lambda _e: self._delete_selected_scene(), id=id_del)

        self.PopupMenu(menu)
        menu.Destroy()
