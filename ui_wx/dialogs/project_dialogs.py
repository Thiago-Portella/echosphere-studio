# Role: controller
"""Fachada dos Diálogos Nativos de Projeto e Edição de Roteiro no Echosphere Studio."""

from __future__ import annotations

from ui_wx.dialogs.project_dialog_parts.import_audio_dialog import ImportAudioDialog
from ui_wx.dialogs.project_dialog_parts.insert_lines_dialog import InsertLinesDialog
from ui_wx.dialogs.project_dialog_parts.line_edit_dialog import LineEditDialog
from ui_wx.dialogs.project_dialog_parts.new_project_dialog import NewProjectDialog
from ui_wx.dialogs.project_dialog_parts.open_project_dialog import OpenProjectDialog
from ui_wx.dialogs.project_dialog_parts.paste_script_dialog import PasteScriptDialog
from ui_wx.dialogs.project_dialog_parts.speaker_edit_dialog import SpeakerEditDialog
from ui_wx.focus_guard import is_auto_repeat, schedule_safe_focus

__all__ = [
    "ImportAudioDialog",
    "InsertLinesDialog",
    "LineEditDialog",
    "NewProjectDialog",
    "OpenProjectDialog",
    "PasteScriptDialog",
    "SpeakerEditDialog",
    "is_auto_repeat",
    "schedule_safe_focus",
]
