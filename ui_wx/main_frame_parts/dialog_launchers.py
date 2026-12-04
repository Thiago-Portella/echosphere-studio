# Role: controller
"""Lançadores de diálogos e anúncios contextuais da janela principal."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING, Any, Dict
import wx

from backend.version import get_version_info
from ui_wx.controller import PANEL_HELP, PANEL_LABELS, PANEL_ORDER
from ui_wx.dialogs.command_palette_dialog import CommandPaletteDialog
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog, CycleDropdownItem
from ui_wx.dialogs.project_dialogs import ImportAudioDialog, NewProjectDialog, OpenProjectDialog
from ui_wx.dialogs.voice_profile_dialog import VoiceProfileBuilderDialog
from ui_wx.focus_guard import schedule_safe_focus

if TYPE_CHECKING:
    from ui_wx.main_frame import EchosphereMainFrame


def _resolve(name: str, fallback: Any) -> Any:
    facade = sys.modules.get("ui_wx.main_frame")
    return getattr(facade, name, fallback) if facade is not None else fallback


def open_panel_dropdown(frame: EchosphereMainFrame) -> None:
    cur_idx = PANEL_ORDER.index(frame.controller.active_panel) if frame.controller.active_panel in PANEL_ORDER else 0
    items = [
        CycleDropdownItem(id=pid, label=PANEL_LABELS[pid], is_current=(pid == frame.controller.active_panel))
        for pid in PANEL_ORDER
    ]
    dlg_cls = _resolve("CycleDropdownDialog", CycleDropdownDialog)
    item_cls = _resolve("CycleDropdownItem", CycleDropdownItem)
    if item_cls is not CycleDropdownItem:
        items = [item_cls(id=pid, label=PANEL_LABELS[pid], is_current=(pid == frame.controller.active_panel)) for pid in PANEL_ORDER]
    dlg = dlg_cls(
        parent=frame,
        controller=frame.controller,
        title="Alternar Painel do Estúdio (Ctrl+F6)",
        items=items,
        initial_selected_idx=cur_idx,
        origin_element_id=frame.controller.active_element_id,
        origin_control=wx.Window.FindFocus(),
        on_select=lambda it: frame.switch_to_panel(it.id, announce=True),
    )
    dlg.ShowModal()
    dlg.Destroy()


def open_command_palette(frame: EchosphereMainFrame) -> None:
    origin_ctrl = wx.Window.FindFocus()
    dlg_cls = _resolve("CommandPaletteDialog", CommandPaletteDialog)
    dlg = dlg_cls(
        parent=frame,
        controller=frame.controller,
        origin_element_id=frame.controller.active_element_id,
        origin_control=origin_ctrl,
        on_open_voice_hub=lambda tab, q: frame.script_panel.open_voice_catalog_dialog(
            initial_tab=tab, initial_query=q, initial_prompt=q
        ),
    )
    dlg.ShowModal()
    dlg.Destroy()
    frame._on_controller_state_change()


def open_new_project_dialog(frame: EchosphereMainFrame) -> None:
    dlg_cls = _resolve("NewProjectDialog", NewProjectDialog)
    dlg = dlg_cls(parent=frame, controller=frame.controller, origin_control=wx.Window.FindFocus())
    dlg.ShowModal()
    dlg.Destroy()
    frame._on_controller_state_change()


def open_project_dialog(frame: EchosphereMainFrame) -> None:
    dlg_cls = _resolve("OpenProjectDialog", OpenProjectDialog)
    dlg = dlg_cls(parent=frame, controller=frame.controller, origin_control=wx.Window.FindFocus())
    dlg.ShowModal()
    dlg.Destroy()
    frame._on_controller_state_change()


def open_export_dialog(frame: EchosphereMainFrame) -> None:
    dlg_cls = _resolve("ExportProjectDialog", None)
    if dlg_cls is None:
        from ui_wx.dialogs.export_dialog import ExportProjectDialog
        dlg_cls = ExportProjectDialog
    dlg = dlg_cls(
        parent=frame,
        controller=frame.controller,
        origin_element_id=frame.controller.active_element_id,
        origin_control=wx.Window.FindFocus(),
    )
    dlg.ShowModal()
    dlg.Destroy()
    frame._on_controller_state_change()


def export_project_backup_dialog(frame: EchosphereMainFrame) -> None:
    from pathlib import Path
    origin_ctrl = wx.Window.FindFocus()
    with wx.FileDialog(
        frame,
        "Exportar Backup de Projeto (.echo.json)",
        wildcard="Projeto Echosphere (*.echo.json)|*.echo.json",
        style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT,
    ) as dlg:
        if dlg.ShowModal() == wx.ID_OK:
            out = frame.controller.state.project_service.export_project_to_json_file(
                frame.controller.project, Path(dlg.GetPath())
            )
            frame.controller.announce(f"Backup exportado em: {out.name}.")
    _resolve("schedule_safe_focus", schedule_safe_focus)(origin_ctrl)


def import_project_backup_dialog(frame: EchosphereMainFrame) -> None:
    origin_ctrl = wx.Window.FindFocus()
    with wx.FileDialog(
        frame,
        "Importar Backup de Projeto (.echo.json)",
        wildcard="Projeto Echosphere (*.echo.json)|*.echo.json",
        style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST,
    ) as dlg:
        if dlg.ShowModal() == wx.ID_OK:
            frame.controller.open_project(dlg.GetPath())
            frame._on_controller_state_change()
    _resolve("schedule_safe_focus", schedule_safe_focus)(origin_ctrl)


def open_scene_manager_dialog(frame: EchosphereMainFrame) -> None:
    origin_ctrl = wx.Window.FindFocus()
    origin_panel = frame.controller.active_panel
    jumped = frame.script_panel.open_scene_manager_dialog(
        origin_control=origin_ctrl,
        origin_element_id=frame.controller.active_element_id,
    )
    if not jumped and origin_panel != "SCRIPT":
        frame.controller.set_active_panel(origin_panel, announce_switch=False)
        _resolve("schedule_safe_focus", schedule_safe_focus)(origin_ctrl)


def open_import_audio_dialog(frame: EchosphereMainFrame) -> None:
    ln = frame.script_panel.current_line
    sc = frame.script_panel.current_scene
    if not ln or not sc:
        return
    dlg_cls = _resolve("ImportAudioDialog", ImportAudioDialog)
    dlg = dlg_cls(
        parent=frame,
        controller=frame.controller,
        line=ln,
        scene_id=sc.id,
        origin_control=wx.Window.FindFocus(),
    )
    dlg.ShowModal()
    dlg.Destroy()
    frame._on_controller_state_change()


def open_voice_profile_builder(frame: EchosphereMainFrame) -> None:
    ln = frame.script_panel.current_line
    spk = ln.speaker if ln else "NARRADOR"
    applied_data: Dict[str, str] = {}

    def _on_profile_applied(
        _profile: Dict[str, Any],
        generated_prompt: str,
        inferred_gender: str,
        inferred_age: str,
    ) -> None:
        applied_data["prompt"] = generated_prompt
        applied_data["gender"] = inferred_gender
        applied_data["age"] = inferred_age

    dlg_cls = _resolve("VoiceProfileBuilderDialog", VoiceProfileBuilderDialog)
    dlg = dlg_cls(
        parent=frame,
        controller=frame.controller,
        target_speaker=spk,
        origin_control=wx.Window.FindFocus(),
        on_apply=_on_profile_applied,
    )
    dlg.ShowModal()
    dlg.Destroy()
    frame._on_controller_state_change()
    if applied_data.get("prompt"):
        frame.script_panel.open_voice_catalog_dialog(
            initial_tab="DESIGN",
            initial_prompt=applied_data["prompt"],
        )


def open_unified_sfx_manager(frame: EchosphereMainFrame) -> None:
    frame.switch_to_panel("SCRIPT", announce=False)
    frame.script_panel._open_markers_dropdown()


def open_user_manual_dialog(frame: EchosphereMainFrame, initial_query: str = "", initial_category: str = "ALL") -> None:
    dlg_cls = _resolve("UserManualDialog", None)
    if dlg_cls is None:
        from ui_wx.dialogs.user_manual_dialog import UserManualDialog
        dlg_cls = UserManualDialog
    dlg = dlg_cls(
        parent=frame,
        controller=frame.controller,
        initial_query=initial_query,
        initial_category=initial_category,
        origin_element_id=frame.controller.active_element_id,
        origin_control=wx.Window.FindFocus(),
    )
    dlg.ShowModal()
    dlg.Destroy()


def announce_context_help(frame: EchosphereMainFrame) -> None:
    panel = frame.controller.active_panel
    msg = PANEL_HELP.get(panel, PANEL_HELP["SCRIPT"])
    frame.controller.announce(f"{msg} Pressione Shift+F1 para abrir o Manual Interativo pesquisável.")


def announce_version_info(frame: EchosphereMainFrame) -> None:
    vinfo = get_version_info()
    msg = (
        f"{vinfo['app_name']} versão {vinfo['version']} "
        f"({vinfo['runtime_mode_label']}, compilado em {vinfo['build_date']})."
    )
    frame.controller.announce(msg)
