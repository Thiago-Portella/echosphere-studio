# Role: controller
"""Painel 1: Roteiro Vivo & Direção de Diálogo (`Alt+1`) em wxPython.

Fachada enxuta que reexporta constantes, `WaveformCanvas` e `ScriptTimelinePanel`,
delegando visualização, seleção, formatação, teclado e ações aos submódulos em `ui_wx/panels/script/`.
"""

from __future__ import annotations

from typing import List
import wx

from ui_wx.controller import StudioController
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownItem
from ui_wx.panels.script.cursor_selection_delegate import ScriptSelectionSpeechMixin
from ui_wx.panels.script.script_actions_mixin import ScriptActionsMixin
from ui_wx.panels.script.script_constants import (
    CHORUS_ALIGN_OPTION_SPECS,
    DEFAULT_SPATIAL_PRESETS,
    MARKER_NAMES,
    QUALITY_OPTION_SPECS,
)
from ui_wx.panels.script.timeline_view_sync import ScriptTimelineViewMixin
from ui_wx.panels.script.waveform_canvas import WaveformCanvas

QUALITY_OPTIONS: List[CycleDropdownItem] = [
    CycleDropdownItem(id=oid, label=lbl, description=desc)
    for oid, lbl, desc in QUALITY_OPTION_SPECS
]

CHORUS_ALIGN_OPTIONS: List[CycleDropdownItem] = [
    CycleDropdownItem(id=oid, label=lbl, description=desc)
    for oid, lbl, desc in CHORUS_ALIGN_OPTION_SPECS
]


class ScriptTimelinePanel(
    ScriptTimelineViewMixin,
    ScriptSelectionSpeechMixin,
    ScriptActionsMixin,
    wx.Panel,
):
    """Aba 1 (`Alt+1`): Roteiro Vivo & Direção de Diálogo."""

    def __init__(self, parent: wx.Window, controller: StudioController) -> None:
        wx.Panel.__init__(self, parent)
        self._init_timeline_state(controller)


__all__ = [
    "QUALITY_OPTIONS",
    "CHORUS_ALIGN_OPTIONS",
    "DEFAULT_SPATIAL_PRESETS",
    "MARKER_NAMES",
    "WaveformCanvas",
    "ScriptTimelinePanel",
]
