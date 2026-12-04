# Role: controller
"""Diálogos do Gerenciador Estrutural de Cenas (`Alt+C`) e Propriedades da Cena (`F2`/`E`)."""

from __future__ import annotations

from typing import TYPE_CHECKING, List, Optional
import wx

from backend.main import (
    SceneCreateRequest, SceneDeleteRequest, SceneMergeRequest, SceneReorderRequest,
    SceneSplitRequest, SceneUpdateRequest, api_create_scene, api_delete_scene,
    api_merge_scenes, api_reorder_scene, api_split_scene, api_update_scene,
)
from backend.models.project import Scene
from ui_wx.dialogs import scene_manager_actions as _actions
from ui_wx.dialogs.scene_edit_props_dialog import SceneEditPropsDialog
from ui_wx.focus_guard import bind_dialog_safe_close, is_auto_repeat, schedule_safe_focus

if TYPE_CHECKING:
    from ui_wx.controller import StudioController

__all__ = [
    "SceneEditPropsDialog", "SceneManagerDialog", "Scene",
    "SceneCreateRequest", "SceneDeleteRequest", "SceneMergeRequest", "SceneReorderRequest",
    "SceneSplitRequest", "SceneUpdateRequest", "api_create_scene", "api_delete_scene",
    "api_merge_scenes", "api_reorder_scene", "api_split_scene", "api_update_scene",
    "bind_dialog_safe_close", "is_auto_repeat", "schedule_safe_focus",
]


class SceneManagerDialog(wx.Dialog):
    """Gerenciador Estrutural de Cenas (Alt+C no Roteiro Vivo / Menu Roteiro)."""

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
            parent, title="Gerenciador Estrutural de Cenas (Alt+C)",
            size=(860, 480), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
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
            "FOCUS_CHANGE", f"Gerenciador Estrutural de Cenas aberto ({len(self.scenes)} cenas)",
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
        self.list_ctrl = wx.ListCtrl(self, style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN | wx.WANTS_CHARS)
        self.list_ctrl.SetName("Lista de Cenas do Projeto")
        for idx, (title, width) in enumerate((
            ("#", 45), ("Título da Cena", 260), ("Falas", 80),
            ("Efeitos", 80), ("Ambiente Acústico", 220), ("Crossfade", 100),
        )):
            self.list_ctrl.InsertColumn(idx, title, width=width)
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
        for btn, cb in (
            (self.btn_go, self._jump_and_close),
            (self.btn_new, lambda: self._create_new_scene(before=False)),
            (self.btn_split, self._split_at_current_line),
            (self.btn_merge, self._merge_selected_scene),
            (self.btn_edit, self._edit_selected_scene),
            (self.btn_del, self._delete_selected_scene),
            (self.btn_close, self._close_cancel),
        ):
            btn.Bind(wx.EVT_BUTTON, lambda _e, fn=cb: fn())
            btn_row.Add(btn, 0, wx.RIGHT, 6)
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
        _actions.handle_scene_char_hook(self, event)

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
        _actions.handle_scene_list_key_down(self, event)

    def _create_new_scene(self, before: bool = False) -> None:
        _actions.create_new_scene(self, before=before)

    def _split_at_current_line(self) -> None:
        _actions.split_at_current_line(self)

    def _merge_selected_scene(self) -> None:
        _actions.merge_selected_scene(self)

    def _reorder_selected_scene(self, direction: int) -> None:
        _actions.reorder_selected_scene(self, direction)

    def _edit_selected_scene(self) -> None:
        _actions.edit_selected_scene(self)

    def _delete_selected_scene(self) -> None:
        _actions.delete_selected_scene(self)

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
        _actions.show_scene_context_menu(self)
