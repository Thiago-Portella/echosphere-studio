# Role: service
from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional, Tuple

from backend.models.project import ProjectModel
from backend.routes import live_state as state
from backend.routes.spatial_peaks_service import clear_peaks_cache


def begin_coalesced_undo(action_label: str, coalesce_key: Optional[str] = None) -> Dict[str, Any]:
    """Inicia transação de Undo preservando estado prévio para rollback seguro mesmo com coalescência."""
    with state._lock:
        stack = getattr(state, "undo_stack", None) or []
        prev_top = stack[-1] if stack else None
        prev_label = prev_top.get("label") if isinstance(prev_top, dict) else None
        prev_coalesce = getattr(state, "_last_undo_coalesce", (None, 0.0))
        saved_redo = state.push_undo(action_label, coalesce_key=coalesce_key)
        cur_stack = getattr(state, "undo_stack", None) or []
        cur_top = cur_stack[-1] if cur_stack else None
        coalesced = prev_top is not None and cur_top is prev_top
        return {
            "saved_redo": saved_redo,
            "coalesced": coalesced,
            "prev_label": prev_label,
            "prev_coalesce": prev_coalesce,
        }


def abort_coalesced_undo(undo_tx: Dict[str, Any]) -> bool:
    """Reverte apenas entradas novas; em coalescência preserva a entrada válida anterior intacta."""
    saved_redo: Optional[List[Dict[str, Any]]] = undo_tx.get("saved_redo")
    if not undo_tx.get("coalesced"):
        return bool(state.rollback_last_undo(saved_redo))
    with state._lock:
        stack = getattr(state, "undo_stack", None) or []
        prev_label = undo_tx.get("prev_label")
        if stack and prev_label is not None and stack[-1].get("label") != prev_label:
            stack[-1]["label"] = prev_label
            proj_id = state.project.id
            worker = getattr(state, "_persistence_worker", None)
            if worker is not None:
                worker.schedule_undo_op(
                    lambda pid=proj_id, lbl=prev_label: state.project_service.snapshot_repo.update_latest_undo_label(pid, lbl)
                )
            else:
                state.project_service.snapshot_repo.update_latest_undo_label(proj_id, prev_label)
        if saved_redo is not None:
            state.redo_stack = list(saved_redo)
        prev_coalesce: Tuple[Optional[str], float] = undo_tx.get("prev_coalesce", (None, 0.0))
        state._last_undo_coalesce = prev_coalesce
        return False


def execute_project_undo_or_redo(is_redo: bool) -> Dict[str, Any]:
    stack_attr = "redo_stack" if is_redo else "undo_stack"
    other_attr = "undo_stack" if is_redo else "redo_stack"
    empty_msg = "Nada para refazer." if is_redo else "Nada para desfazer."
    category = "PROJECT_REDO" if is_redo else "PROJECT_UNDO"
    prefix = "Refeito" if is_redo else "Desfeito"

    with state._lock:
        src_stack = getattr(state, stack_attr, None)
        if not src_stack:
            other_stack = getattr(state, other_attr, None)
            u_cnt = len(other_stack) if (is_redo and other_stack is not None) else 0
            r_cnt = len(other_stack) if (not is_redo and other_stack is not None) else 0
            return {
                "ok": False,
                "undone_action": None,
                "spoken": empty_msg,
                "project": state.project.model_dump(),
                "undo_count": u_cnt,
                "redo_count": r_cnt,
            }

        entry = src_stack.pop()
        current_snapshot = copy.deepcopy(state.project.model_dump())
        if not hasattr(state, other_attr):
            setattr(state, other_attr, [])
        dst_stack = getattr(state, other_attr)
        dst_stack.append({
            "label": entry["label"],
            "snapshot": current_snapshot,
        })
        if len(dst_stack) > state.max_undo_depth:
            dst_stack.pop(0)

        state.project = ProjectModel.model_validate(entry["snapshot"])
        clear_peaks_cache()
        state.audio_engine.invalidate_mix_cache()
        state._last_undo_coalesce = (None, 0.0)
        state.auto_save()
        state._sync_undo_redo_to_sqlite()
        proj_dump = state.project.model_dump()
        cursor_ms = state.project.cursor_ms
        undo_count = len(state.undo_stack)
        redo_count = len(state.redo_stack)

    spoken = f"{prefix}: {entry['label']}."
    state.telemetry.record_event(
        {
            "category": category,
            "source": "BACKEND",
            "active_panel": "GLOBAL",
            "cursor_ms": cursor_ms,
            "summary": spoken,
            "details": {
                "action": entry["label"],
                "undo_count": undo_count,
                "redo_count": redo_count,
            },
        }
    )
    return {
        "ok": True,
        "undone_action": entry["label"],
        "spoken": spoken,
        "project": proj_dump,
        "undo_count": undo_count,
        "redo_count": redo_count,
    }
