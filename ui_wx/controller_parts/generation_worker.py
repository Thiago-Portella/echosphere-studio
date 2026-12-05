# Role: service
"""Trabalhador em segundo plano da fila de síntese ElevenLabs."""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

import backend.main as bm
from ui_wx.controller_parts.panel_catalog import GenJob

_LOGGER = logging.getLogger(__name__)


def process_gen_queue_worker(controller: Any) -> None:
    batch_project_id = getattr(controller.project, "id", None)
    while True:
        with controller._gen_lock:
            if controller.gen_active is not None:
                return
            if not controller.gen_queue:
                controller.gen_done_count = 0
                controller.gen_batch_total = 0
                controller._dispatch_ui(controller._notify_state_change)
                return
            job = controller.gen_queue.pop(0)
            current_project_id = getattr(controller.project, "id", None)
            job_project_id = (
                job.get("project_id")
                if isinstance(job, dict)
                else getattr(job, "project_id", None)
            )
            expected_project_id = job_project_id if job_project_id is not None else batch_project_id
            if expected_project_id is not None and current_project_id != expected_project_id:
                controller.gen_queue.clear()
                controller.gen_done_count = 0
                controller.gen_batch_total = 0
                controller._dispatch_ui(controller._notify_state_change)
                return
            controller.gen_active = job

        controller._dispatch_ui(controller._notify_state_change)

        started_project_id = expected_project_id if expected_project_id is not None else getattr(controller.project, "id", None)

        ok = False
        spoken = ""
        try:
            if getattr(controller.project, "id", None) != started_project_id:
                with controller._gen_lock:
                    controller.gen_active = None
                    controller.gen_queue.clear()
                    controller.gen_done_count = 0
                    controller.gen_batch_total = 0
                controller._dispatch_ui(controller._notify_state_change)
                return
            if job.kind == "segment":
                res = bm.regenerate_elevenlabs_segment(
                    bm.ElevenLabsRegenerateSegmentRequest(
                        line_id=job.line_id,
                        start_word_id=job.start_word_id or "",
                        end_word_id=job.end_word_id or "",
                        force_new_take=job.force_new,
                        speaker=job.speaker,
                        active_panel="SCRIPT",
                    )
                )
            else:
                res = bm.generate_elevenlabs_line(
                    bm.ElevenLabsGenerateLineRequest(
                        line_id=job.line_id,
                        force_new_take=job.force_new,
                        auto_play=False,
                        active_panel="SCRIPT",
                        speaker=job.speaker,
                    )
                )
            ok = bool(res.get("ok"))
            if not ok:
                spoken = res.get("spoken") or f"Falha ao gerar {job.label}."
        except Exception as exc:
            _LOGGER.warning("Exceção na fila de geração (%s): %s", job.line_id, exc)
            ok = False
            spoken = f"Falha ao gerar {job.label}."

        same_project = getattr(controller.project, "id", None) == started_project_id
        with controller._gen_lock:
            controller.gen_active = None
            if not same_project:
                controller.gen_queue.clear()
                controller.gen_done_count = 0
                controller.gen_batch_total = 0
                controller._dispatch_ui(controller._notify_state_change)
                return
            controller.gen_done_count += 1
            remaining = len(controller.gen_queue)

        info = controller.find_line_info(job.line_id)
        if ok:
            pos = f" (fala {info['l_idx'] + 1})" if info else ""
            spoken = (
                f"Trecho de {job.label} pronto{pos}."
                if job.kind == "segment"
                else f"{job.label} pronta{pos}."
            )
            if remaining > 0:
                spoken += f" Faltam {remaining}."

        def _finish_job_ui(
            ok_val: bool = ok,
            spoken_val: str = spoken,
            job_val: GenJob = job,
            rem_val: int = remaining,
            info_val: Optional[Dict[str, Any]] = info,
            proj_id_val: Any = started_project_id,
        ) -> None:
            if getattr(controller.project, "id", None) != proj_id_val:
                controller._notify_state_change()
                return
            if controller.project.settings.earcons_enabled:
                try:
                    bm.api_play_earcon(bm.EarconRequest(kind="marker" if ok_val else "clip"))
                except Exception as exc:
                    _LOGGER.debug("Erro ao reproduzir earcon da fila: %s", exc)
            controller.announce(spoken_val, priority="polite")
            controller.record_client_action(
                "GENERATION_QUEUE_ITEM_DONE" if ok_val else "GENERATION_QUEUE_ITEM_FAILED",
                spoken_val,
                {
                    "line_id": job_val.line_id,
                    "kind": job_val.kind,
                    "force_new_take": job_val.force_new,
                    "remaining": rem_val,
                },
            )
            if (
                ok_val
                and job_val.auto_play
                and rem_val == 0
                and getattr(controller.project, "id", None) == proj_id_val
                and controller.project.selected_line_id == job_val.line_id
                and not controller.project.is_playing
                and info_val
            ):
                ln = info_val["line"]
                dur = max(200, ln.end_ms - ln.start_ms)
                controller.start_playback(
                    cursor_ms=ln.start_ms,
                    duration_ms=dur,
                    mode="LINE_ONLY",
                    line_id=ln.id,
                    word_id=ln.words[0].id if ln.words else None,
                )
            controller._notify_state_change()

        controller._dispatch_ui(_finish_job_ui)
