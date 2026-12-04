# Role: controller
"""Ações de Rack VST, reprodução contextual com Espaço, automação, metadados e higiene."""

from __future__ import annotations

from typing import Any, Optional

from backend.engine.spatial_stack_policy import ACOUSTIC_PAINTER_PLUGIN_ID
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog, CycleDropdownItem
from ui_wx.script_text import format_speaker_group_short


def open_vst_target(
    panel: Any, target_type: str, target_id: str, empty_msg: str, select_painter: bool
) -> None:
    frame = panel.GetTopLevelParent()
    if not (hasattr(frame, "vst_panel") and hasattr(frame, "switch_to_panel")):
        if select_painter:
            panel._open_spatial_dropdown()
        return
    from ui_wx.panels.vst_rack_targets import find_inherited_active_target

    vst = frame.vst_panel
    plugin_opt = ACOUSTIC_PAINTER_PLUGIN_ID if select_painter else None
    vst.set_target(target_type, target_id, select_plugin_id=plugin_opt, announce=False)
    frame.switch_to_panel("VST_RACK", announce=False)
    vst.focus_main_control()
    tgt, n_plug = vst.current_target, len(vst.current_chain)
    if n_plug:
        p_name = vst.current_plugin.name if vst.current_plugin else ""
        panel.controller.announce(f"Rack VST em {tgt.label}: {n_plug} plugins ativos ({p_name}). Delete remove.")
        return
    inh = find_inherited_active_target(vst.available_targets, tgt, panel.controller, prefer_plugin_id=plugin_opt)
    inh_msg = f" Camada superior ativa em {inh[1].label}: Delete remove dela." if inh else ""
    panel.controller.announce(f"{empty_msg}{inh_msg}")


def focus_vst_for_character(panel: Any, select_painter: bool = False) -> None:
    """Abre o Rack VST focado no processamento vocal do personagem (Ctrl+Alt+V / Shift+S)."""
    cur_line = panel.current_line
    if not cur_line or not cur_line.speaker:
        panel.controller.announce("Nenhuma fala ou personagem ativo para focar o Rack VST.")
        return
    spk_short = format_speaker_group_short(cur_line)
    panel._open_vst_target("CHARACTER", cur_line.speaker, f"Rack VST em {spk_short} (cadeia vazia).", select_painter)


def trigger_contextual_space_playback(
    panel: Any, loop: bool = False, ctrl: bool = False
) -> bool:
    """Executa Play/Pause contextual: toca seleção ativa inteira quando o cursor está dentro dela."""
    if panel.controller.is_currently_playing():
        panel.controller.pause_playback()
        return True
    cur_line, cur_word, flat = panel.current_line, panel.current_word, panel.flat_lines
    resolved = panel.resolve_selection(panel.selection)
    inside = panel.is_inside_selection(panel.current_global_idx, panel.word_idx, resolved)
    if ctrl:
        if resolved and inside:
            start_ms = resolved["line"].start_ms if (resolved.get("kind") == "words" and resolved.get("a") == 0) else int(resolved["start_ms"])
        elif cur_line:
            start_ms = cur_line.start_ms if (not cur_word or panel.word_idx == 0) else cur_word.start_ms
        else:
            start_ms = panel.controller.project.cursor_ms
        panel.controller.start_playback(
            cursor_ms=start_ms,
            mode="CONTINUOUS",
            line_id=cur_line.id if cur_line else None,
            word_id=cur_word.id if cur_word else None,
            loop=loop,
        )
        return True
    if resolved and inside:
        if resolved["kind"] == "words":
            first_word = resolved["line"].words[resolved["a"]]
            start_ms = resolved["line"].start_ms if resolved["a"] == 0 else resolved["start_ms"]
            panel.controller.record_client_action(
                "SELECTION_PLAY",
                f'Reproduzindo seleção "{resolved["text"]}"{" em loop" if loop else ""}',
                {"start_ms": start_ms, "end_ms": resolved["end_ms"], "loop": loop},
            )
            panel.controller.start_playback(
                cursor_ms=start_ms,
                duration_ms=max(50, resolved["end_ms"] - start_ms),
                mode="LINE_ONLY",
                line_id=resolved["line"].id,
                word_id=first_word.id if first_word else None,
                loop=loop,
            )
        else:
            first_f = flat[resolved["ga"]]
            line_ids = resolved.get("line_ids")
            line_count = len(line_ids) if line_ids is not None else (resolved["gb"] - resolved["ga"] + 1)
            panel.controller.record_client_action(
                "SELECTION_PLAY",
                f'Reproduzindo {line_count} falas selecionadas{" em loop" if loop else ""}',
                {"start_ms": resolved["start_ms"], "end_ms": resolved["end_ms"], "loop": loop},
            )
            panel.controller.start_playback(
                cursor_ms=resolved["start_ms"],
                duration_ms=max(50, resolved["end_ms"] - resolved["start_ms"]),
                mode="CONTINUOUS",
                line_id=first_f["line"].id,
                word_id=first_f["line"].words[0].id if first_f["line"].words else None,
                loop=loop,
            )
        return True
    if cur_line:
        start_ms = cur_line.start_ms if (not cur_word or panel.word_idx == 0) else cur_word.start_ms
        panel.controller.start_playback(
            cursor_ms=start_ms,
            mode="LINE_ONLY",
            line_id=cur_line.id,
            word_id=cur_word.id if cur_word else None,
            loop=loop,
        )
    return True


def focus_vst_for_line(panel: Any, select_painter: bool = False) -> None:
    """Abre o Rack VST focado na seleção ativa ou na fala atual (Ctrl+Alt+F / S)."""
    cur_line = panel.current_line
    if not cur_line:
        panel.controller.announce("Nenhuma fala ativa para focar o Rack VST.")
        return
    sel_info = panel._sync_controller_selection_context()
    spk_short = format_speaker_group_short(cur_line)
    if sel_info and sel_info.get("kind") == "lines" and int(sel_info.get("count", 0)) > 1:
        empty_msg = f"Rack VST na seleção de {sel_info['count']} falas (cadeia vazia)."
    elif sel_info and sel_info.get("kind") == "words":
        empty_msg = f"Rack VST na seleção de {sel_info['word_count']} palavras de {spk_short} (cadeia vazia)."
    else:
        empty_msg = f"Rack VST na fala de {spk_short} (cadeia vazia)."
    panel._open_vst_target("LINE", cur_line.id, empty_msg, select_painter)


def open_automation_keyframe_dialog(panel: Any) -> None:
    from ui_wx.dialogs.automation_keyframe_dialog import AutomationKeyframeDialog
    dlg = AutomationKeyframeDialog(
        panel.GetTopLevelParent(),
        controller=panel.controller,
        origin_element_id="script-timeline-focus-zone",
        origin_control=panel.list_ctrl,
    )
    dlg.ShowModal()
    dlg.Destroy()
    panel.sync_from_project()


def open_publication_metadata_dialog(panel: Any) -> None:
    from ui_wx.dialogs.publication_metadata_dialog import PublicationMetadataDialog
    dlg = PublicationMetadataDialog(
        panel.GetTopLevelParent(),
        controller=panel.controller,
        origin_element_id="script-timeline-focus-zone",
        origin_control=panel.list_ctrl,
    )
    dlg.ShowModal()
    dlg.Destroy()
    panel._refresh_ui()


def cycle_line_hygiene(
    panel: Any, direction: int = 1, explicit_mode: Optional[str] = None
) -> None:
    from backend.services.studio_pro_service import cycle_or_set_line_hygiene
    cur_line = panel.current_line
    if not cur_line:
        return
    panel.controller.state.push_undo("Ajustar higiene vocal")
    res = cycle_or_set_line_hygiene(
        panel.controller.project,
        panel.controller.state.audio_engine,
        line_id=cur_line.id,
        mode=explicit_mode,
        direction=direction,
    )
    if res.get("ok"):
        panel.controller.state.auto_save()
        panel.controller.announce(res["spoken"])
    panel._refresh_ui()


def open_hygiene_dropdown(panel: Any) -> None:
    from backend.engine.dialogue_hygiene_policy import HYGIENE_MODES, normalize_hygiene_mode
    cur_line = panel.current_line
    if not cur_line:
        return
    cur_mode = normalize_hygiene_mode(getattr(cur_line, "hygiene_mode", "INHERIT"))
    init_idx = next((i for i, m in enumerate(HYGIENE_MODES) if m[0] == cur_mode), 0)
    items = [
        CycleDropdownItem(id=m[0], label=m[1], description=m[3], is_current=(m[0] == cur_mode))
        for m in HYGIENE_MODES
    ]
    dlg = CycleDropdownDialog(
        panel,
        controller=panel.controller,
        title="Higiene Acústica da Fala Atual (Ctrl+D)",
        items=items,
        initial_selected_idx=init_idx,
        origin_element_id="script-timeline-focus-zone",
        origin_control=panel.list_ctrl,
        on_select=lambda it: panel.cycle_line_hygiene(explicit_mode=it.id),
    )
    dlg.ShowModal()
    dlg.Destroy()
