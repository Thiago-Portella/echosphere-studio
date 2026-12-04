# Role: controller
"""Diálogo acessível (F2 / E) de Propriedades da Cena, Acústica IR, Pontes e Crossfade."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import TYPE_CHECKING, Any, List, Optional
import wx

from backend.models.project import Scene
from ui_wx.focus_guard import bind_dialog_safe_close, is_auto_repeat, schedule_safe_focus

if TYPE_CHECKING:
    from ui_wx.controller import StudioController


def _facade_attr(name: str, fallback: Any) -> Any:
    facade = sys.modules.get("ui_wx.dialogs.scene_manager_dialog")
    return getattr(facade, name, fallback) if facade is not None else fallback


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
        self._restore_origin_focus = _facade_attr("bind_dialog_safe_close", bind_dialog_safe_close)(
            self, origin_control=self.origin_control, origin_element_id=self.origin_element_id,
            controller=self.ctrl, origin_panel="SCRIPT",
        )
        self.ctrl.record_focus_change("scene-edit-props-title", "SCRIPT")
        self.ctrl.announce(
            f"Propriedades da cena {scene.title} abertas. Edite título, ambiente acústico, crossfade e reverb IR. Enter salva, Escape cancela.",
            assertive=False,
        )
        _facade_attr("schedule_safe_focus", schedule_safe_focus)(self.txt_title, select_all=True)

    def _close_with(self, code: int) -> None:
        self.EndModal(code) if self.IsModal() else self.Close()
        self._restore_origin_focus()

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code, is_rep = event.GetKeyCode(), _facade_attr("is_auto_repeat", is_auto_repeat)(event)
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
        _facade_attr("schedule_safe_focus", schedule_safe_focus)(self.txt_custom_ir)
