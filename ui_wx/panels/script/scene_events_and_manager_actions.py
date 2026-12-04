# Role: controller
"""Ações de eventos sonoros ancorados, ponto de saída e gerenciador de cenas."""

from __future__ import annotations

from typing import Any, Optional, Tuple
import wx

import backend.main as bm
from ui_wx.clipboard_sfx_helper import handle_alt_e_exit_point
from ui_wx.dialogs.scene_events_dialog import SceneEventsManagerDialog
from ui_wx.dialogs.scene_manager_dialog import SceneManagerDialog


def resolve_scene_event_target(
    cur_scene: Any, ev: Any
) -> Tuple[Optional[int], Optional[Any], Optional[int], Optional[Any]]:
    """Localiza a fala e palavra na cena correspondentes ao anchor_word_id de um AudioEvent."""
    anchor_wid = getattr(ev, "anchor_word_id", None)
    if not cur_scene or not anchor_wid:
        return None, None, None, None
    for l_idx, ln in enumerate(cur_scene.lines):
        for w_idx, w in enumerate(ln.words):
            if w.id == anchor_wid:
                return l_idx, ln, w_idx, w
    return None, None, None, None


def focus_scene_event(panel: Any, ev_idx: int) -> None:
    cur_scene = panel.current_scene
    events = (getattr(cur_scene, "scene_events", None) or []) if cur_scene else []
    if not cur_scene or not (0 <= ev_idx < len(events)):
        return
    panel.marker_idx = ev_idx
    ev = events[ev_idx]
    l_idx, ln, w_idx, w = panel._resolve_scene_event_target(cur_scene, ev)
    gain_db = float(getattr(ev, "gain_db", 0.0) or 0.0)
    offset_ms = int(getattr(ev, "offset_ms", 0) or 0)
    offset_str = (
        f", iniciando {abs(offset_ms) / 1000.0:.1f}s antes"
        if offset_ms < 0
        else (f", +{offset_ms / 1000.0:.1f}s depois" if offset_ms > 0 else "")
    )
    if ln is not None and w is not None and l_idx is not None and w_idx is not None:
        panel.line_idx = l_idx
        panel.word_idx = w_idx
        panel.controller.select_word_cursor(w.id, w.start_ms, ln.id, cur_scene.id)
        panel._refresh_ui()
        panel.controller.announce(
            f'Efeito Ancorado {ev_idx + 1} de {len(events)}: {ev.name} na palavra "{w.text}" ({ln.speaker}{offset_str}, volume {gain_db:+.1f} dB).'
        )
    else:
        panel.controller.announce(
            f"Efeito Ancorado {ev_idx + 1} de {len(events)}: {ev.name} na cena{offset_str} (volume {gain_db:+.1f} dB)."
        )


def remove_anchored_sfx_at_cursor(panel: Any) -> None:
    cur_word = panel.current_word
    cur_scene = panel.current_scene
    events = (getattr(cur_scene, "scene_events", None) or []) if cur_scene else []
    target_event_id: Optional[str] = None
    if 0 <= panel.marker_idx < len(events):
        focused_ev = events[panel.marker_idx]
        ev_wid = getattr(focused_ev, "anchor_word_id", None)
        if ev_wid is None or (cur_word and ev_wid == cur_word.id):
            target_event_id = focused_ev.id
    res = bm.remove_anchored_sfx(
        bm.SfxRemoveRequest(
            word_id=cur_word.id if cur_word else None,
            scene_id=cur_scene.id if cur_scene else None,
            event_id=target_event_id,
            active_panel="SCRIPT",
        )
    )
    if res.get("spoken"):
        panel.controller.announce(res["spoken"])
    if res.get("ok"):
        panel.marker_idx = -1
        panel.sync_from_project()


def open_markers_dropdown(panel: Any) -> None:
    cur_scene = panel.current_scene
    if not cur_scene:
        panel.controller.announce("Nenhuma cena ativa no momento.")
        return
    events = getattr(cur_scene, "scene_events", None) or []
    cur_word = panel.current_word
    init_ev_id: Optional[str] = None
    if 0 <= panel.marker_idx < len(events):
        init_ev_id = events[panel.marker_idx].id
    elif cur_word:
        ev_match = next((ev for ev in events if getattr(ev, "anchor_word_id", None) == cur_word.id), None)
        if ev_match:
            init_ev_id = ev_match.id

    dlg = SceneEventsManagerDialog(
        panel,
        controller=panel.controller,
        scene=cur_scene,
        initial_event_id=init_ev_id,
        origin_element_id="script-timeline-focus-zone",
        origin_control=panel.list_ctrl,
    )
    rc = dlg.ShowModal()
    open_vst_ev_id = getattr(dlg, "open_vst_for_event_id", None)
    jump_target = getattr(dlg, "jump_target", None)
    sel_idx = getattr(dlg, "selected_index", getattr(dlg, "selected_idx", 0))
    dlg.Destroy()
    panel.sync_from_project()
    if rc == wx.ID_OK and open_vst_ev_id:
        frame = panel.GetTopLevelParent()
        if hasattr(frame, "switch_to_panel") and hasattr(frame, "vst_panel"):
            frame.switch_to_panel("VST_RACK", announce=False)
            frame.vst_panel.select_event_target(open_vst_ev_id, announce=True)
            frame.vst_panel.focus_main_control()
        return
    if rc == wx.ID_OK and jump_target is not None:
        cur_events = getattr(panel.current_scene, "scene_events", None) or []
        target_ev_id = jump_target[0] if isinstance(jump_target, (tuple, list)) and jump_target else None
        real_idx = next((i for i, e in enumerate(cur_events) if e.id == target_ev_id), -1) if target_ev_id else -1
        focus_idx = real_idx if real_idx >= 0 else sel_idx
        if 0 <= focus_idx < len(cur_events):
            panel._focus_scene_event(focus_idx)


def open_scene_manager_dialog(
    panel: Any,
    origin_control: Optional[wx.Window] = None,
    origin_element_id: Optional[str] = None,
) -> bool:
    cur_scene = panel.current_scene
    cur_line = panel.current_line
    orig_ctrl = origin_control if origin_control is not None else panel.list_ctrl
    orig_elem = origin_element_id or "script-timeline-focus-zone"
    dlg = SceneManagerDialog(
        panel,
        controller=panel.controller,
        current_scene_id=cur_scene.id if cur_scene else None,
        current_line_id=cur_line.id if cur_line else None,
        origin_element_id=orig_elem,
        origin_control=orig_ctrl,
    )
    rc = dlg.ShowModal()
    jumped_sc_id = getattr(dlg, "jumped_scene_id", None)
    dlg.Destroy()
    jumped = bool(rc == wx.ID_OK and jumped_sc_id)
    if jumped:
        panel.controller.project.selected_scene_id = jumped_sc_id
        all_scs = getattr(panel, "all_scenes", None) or panel.controller.get_all_scenes()
        sc_obj = next((s for s in all_scs if s.id == jumped_sc_id), None)
        if sc_obj and sc_obj.lines:
            first_ln = sc_obj.lines[0]
            first_w = first_ln.words[0] if first_ln.words else None
            panel.controller.select_word_cursor(
                first_w.id if first_w else "",
                first_w.start_ms if first_w else first_ln.start_ms,
                first_ln.id,
                sc_obj.id,
            )
        frame = panel.GetTopLevelParent()
        if panel.controller.active_panel != "SCRIPT" and hasattr(frame, "switch_to_panel"):
            frame.switch_to_panel("SCRIPT", announce=False)
    panel.sync_from_project()
    panel.controller._notify_state_change()
    return jumped


def set_exit_anchor_point_at_cursor(panel: Any) -> None:
    """Define ou alterna o ponto de saída (Alt+E) com seletor automático se houver 2+ fundos."""
    handle_alt_e_exit_point(panel)
