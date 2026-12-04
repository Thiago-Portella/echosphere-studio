# Role: controller
"""Atualização de título, barra de status, sincronização de estado e pulso de timer."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING
import wx

from backend.version import APP_VERSION
from ui_wx.controller import PANEL_LABELS, PANEL_ORDER
from ui_wx.focus_guard import is_window_alive

if TYPE_CHECKING:
    from ui_wx.main_frame import EchosphereMainFrame


def compute_project_fingerprint(frame: EchosphereMainFrame) -> str:
    try:
        proj = frame.controller.project
        scenes = frame.controller.get_all_scenes()
        lines_count = sum(len(s.lines) for s in scenes)
        return f"{proj.id}:{proj.title}:{len(scenes)}:{lines_count}:{proj.selected_line_id}"
    except Exception as exc:
        frame._logger_debug("Erro ao calcular assinatura do projeto: %s", exc)
        return ""


def update_title_and_statusbar(frame: EchosphereMainFrame) -> None:
    proj = frame.controller.project
    sc = frame.script_panel.current_scene
    ln = frame.script_panel.current_line
    wd = frame.script_panel.current_word
    panel_label = PANEL_LABELS.get(frame.controller.active_panel, frame.controller.active_panel)
    frame.SetTitle(f"{proj.title} — Echosphere Studio v{APP_VERSION} (wxPython Nativo)")
    if frame.statusbar:
        frame.statusbar.SetStatusText(f"Projeto: {proj.title} ({sc.title if sc else 'Cena 1'})", 0)
        frame.statusbar.SetStatusText(f"Painel: {panel_label}", 1)
        if ln and wd:
            frame.statusbar.SetStatusText(
                f'Cursor: {ln.speaker} | Palavra "{wd.text}" ({frame.script_panel.word_idx + 1}/{len(ln.words)})',
                2,
            )
        else:
            frame.statusbar.SetStatusText("Cursor: Vazio", 2)
        pb_status = "TOCANDO" if proj.is_playing else "PAUSADO"
        pos_ms = frame.controller.estimate_playhead_ms() or proj.cursor_ms
        frame.statusbar.SetStatusText(f"Transporte: {pb_status} ({pos_ms / 1000.0:.2f}s)", 3)
        frame.statusbar.SetStatusText(frame.controller.get_queue_status_text(), 4)


def on_controller_state_change(frame: EchosphereMainFrame) -> None:
    if not frame:
        return
    target_panel = frame.controller.active_panel
    if target_panel in PANEL_ORDER:
        target_idx = PANEL_ORDER.index(target_panel)
        if frame.notebook.GetSelection() != target_idx:
            frame._changing_notebook_programmatically = True
            try:
                frame.notebook.SetSelection(target_idx)
            finally:
                frame._changing_notebook_programmatically = False
            frame._focus_panel_primary_control(target_panel, announce=False)
    frame._last_project_fingerprint = frame._compute_project_fingerprint()
    frame.script_panel.sync_from_project()
    frame.mixer_panel.sync_from_project()
    frame.vst_panel.sync_from_project()
    settings_panel = getattr(frame, "settings_panel", None)
    if settings_panel is not None and is_window_alive(settings_panel) and hasattr(settings_panel, "sync_from_project"):
        settings_panel.sync_from_project()
    frame._update_title_and_statusbar()


def on_timer_tick(frame: EchosphereMainFrame, _event: wx.TimerEvent) -> None:
    was_playing = bool(frame.controller.project.is_playing)
    if frame.controller.is_currently_playing():
        est = frame.controller.estimate_playhead_ms()
        if est is not None:
            frame.controller.playhead_ms = est
        frame.script_panel.waveform.Refresh()
        frame._update_title_and_statusbar()
    elif was_playing:
        frame.controller._sync_speaker_context()
        frame.script_panel.waveform.Refresh()
        frame._update_title_and_statusbar()
    fp = frame._compute_project_fingerprint()
    if fp != frame._last_project_fingerprint:
        frame._last_project_fingerprint = fp
        frame._on_controller_state_change()
    s = frame.controller.project.settings
    if s.auto_save_enabled and s.auto_save_interval_sec > 0:
        now = time.monotonic()
        if now - frame._last_autosave_ts >= float(s.auto_save_interval_sec):
            frame._last_autosave_ts = now
            frame.controller.sync_autosave_state()


def switch_to_panel(frame: EchosphereMainFrame, panel_id: str, announce: bool = True) -> None:
    if panel_id not in PANEL_ORDER:
        return
    idx = PANEL_ORDER.index(panel_id)
    if frame.controller.active_panel == panel_id and frame.notebook.GetSelection() == idx:
        frame._focus_panel_primary_control(panel_id, announce=announce)
        return
    frame._changing_notebook_programmatically = True
    try:
        frame.notebook.SetSelection(idx)
    finally:
        frame._changing_notebook_programmatically = False
    frame.controller.set_active_panel(panel_id, announce_switch=announce)
    frame._focus_panel_primary_control(panel_id, announce=False)
    frame._update_title_and_statusbar()
