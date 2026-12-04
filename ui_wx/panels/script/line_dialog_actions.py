# Role: controller
"""Diálogos de inserção, edição de texto, edição de personagem e colagem de roteiro."""

from __future__ import annotations

from typing import Any, List, Optional

import backend.main as bm
from ui_wx.controller import GenJob
from ui_wx.dialogs.project_dialogs import (
    InsertLinesDialog,
    LineEditDialog,
    PasteScriptDialog,
    SpeakerEditDialog,
)
from ui_wx.script_text import get_line_speakers


def open_insert_lines_dialog(
    panel: Any, position: str = "after", initial_text: Optional[str] = None
) -> None:
    cur_line = panel.current_line
    cur_scene = panel.current_scene
    if not cur_line or not cur_scene:
        return

    def _on_insert(pos: str, script_text: str, generate_now: bool) -> None:
        res = bm.insert_script_lines(
            bm.ScriptInsertLinesRequest(
                anchor_line_id=cur_line.id,
                position=pos,
                script_text=script_text,
                active_panel="SCRIPT",
            )
        )
        if res.get("spoken"):
            panel.controller.announce(res["spoken"])
        panel.controller.record_client_action(
            "SCRIPT_LINES_INSERTED" if res.get("ok") else "ANOMALY",
            res.get("spoken") or "Inserção de falas",
            {
                "anchor_line_id": cur_line.id,
                "position": pos,
                "inserted_line_ids": res.get("inserted_line_ids", []),
            },
        )
        panel.sync_from_project()
        if res.get("ok") and generate_now and res.get("inserted_line_ids"):
            ids: List[str] = res["inserted_line_ids"]
            jobs: List[GenJob] = []
            for lid in ids:
                info = panel.controller.find_line_info(lid)
                ln = info["line"] if info else None
                spk = get_line_speakers(ln)[0] if ln else "NARRADOR"
                jobs.append(
                    GenJob(
                        id=f"ins-{lid}",
                        kind="line",
                        line_id=lid,
                        speaker=spk,
                        force_new=False,
                        label=spk,
                        auto_play=False,
                    )
                )
            panel.controller.enqueue_generation(jobs)

    dlg = InsertLinesDialog(
        panel,
        controller=panel.controller,
        anchor_line=cur_line,
        line_idx_in_scene=panel.line_idx,
        total_in_scene=len(cur_scene.lines),
        position=position,
        origin_control=panel.list_ctrl,
        on_done=_on_insert,
        initial_text=initial_text,
    )
    dlg.ShowModal()
    dlg.Destroy()


def open_line_edit_dialog(panel: Any) -> None:
    cur_line = panel.current_line
    if not cur_line:
        return

    def _on_edit(new_text: str, synthesize_now: bool) -> None:
        res = bm.update_script_line(
            bm.LineTextUpdateRequest(
                line_id=cur_line.id,
                text=new_text,
                synthesize_now=synthesize_now,
                active_panel="SCRIPT",
                clear_missing_editor_notes=True,
            )
        )
        panel.sync_from_project()
        if res.get("spoken"):
            panel.controller.announce(res["spoken"])

    dlg = LineEditDialog(
        panel,
        controller=panel.controller,
        line=cur_line,
        origin_control=panel.list_ctrl,
        on_done=_on_edit,
    )
    dlg.ShowModal()
    dlg.Destroy()


def open_speaker_edit_dialog(panel: Any) -> None:
    cur_line = panel.current_line
    if not cur_line:
        return

    def _on_spk(new_speaker: str) -> None:
        res = bm.update_script_line(
            bm.LineTextUpdateRequest(
                line_id=cur_line.id, speaker=new_speaker, synthesize_now=False, active_panel="SCRIPT",
            )
        )
        panel.sync_from_project()
        if res.get("spoken"):
            panel.controller.announce(res["spoken"])

    dlg = SpeakerEditDialog(
        panel,
        controller=panel.controller,
        line=cur_line,
        origin_control=panel.list_ctrl,
        on_done=_on_spk,
    )
    dlg.ShowModal()
    dlg.Destroy()


def open_paste_script_dialog(panel: Any) -> None:
    cur_scene = panel.current_scene
    if not cur_scene:
        return

    def _on_paste(script_text: str, scene_id: str) -> None:
        res = bm.paste_script(bm.ScriptPasteRequest(script_text=script_text, scene_id=scene_id))
        if res.get("spoken"):
            panel.controller.announce(res["spoken"])
        panel.sync_from_project()

    dlg = PasteScriptDialog(
        panel,
        controller=panel.controller,
        scene_id=cur_scene.id,
        scene_title=cur_scene.title,
        origin_control=panel.list_ctrl,
        on_done=_on_paste,
    )
    dlg.ShowModal()
    dlg.Destroy()
