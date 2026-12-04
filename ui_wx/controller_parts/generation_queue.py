# Role: service
"""Gerenciamento e consulta da fila de geração de áudio em segundo plano."""

from __future__ import annotations

import threading
from typing import Any, List

from ui_wx.controller_parts.panel_catalog import GenJob


def enqueue_generation(controller: Any, jobs: List[GenJob]) -> None:
    if not jobs:
        return
    with controller._gen_lock:
        was_idle = controller.gen_active is None and len(controller.gen_queue) == 0
        if was_idle:
            controller.gen_done_count = 0
            controller.gen_batch_total = 0
        controller.gen_queue.extend(jobs)
        controller.gen_batch_total += len(jobs)
        position = controller.gen_batch_total - controller.gen_done_count

    if len(jobs) == 1:
        j = jobs[0]
        if was_idle:
            if j.kind == "segment":
                controller.announce(
                    f'Gerando o trecho "{j.segment_text}" de {j.label}. Pode continuar navegando.'
                )
            elif j.force_new:
                controller.announce(
                    f"Gerando novo take de {j.label} em segundo plano. Pode continuar navegando."
                )
            else:
                controller.announce(
                    f"Gerando voz de {j.label} em segundo plano (verificando cache). Pode continuar navegando."
                )
        else:
            controller.announce(f"{j.label} na fila de geração, posição {position}.")
    else:
        controller.announce(
            f"{len(jobs)} falas na fila de geração. Pode continuar navegando; um bipe avisa cada fala pronta. Tecla U informa o andamento."
        )

    controller.record_client_action(
        "GENERATION_QUEUE_ENQUEUED",
        f"{len(jobs)} item(ns) adicionados à fila de geração",
        {
            "line_ids": [j.line_id for j in jobs],
            "kinds": [j.kind for j in jobs],
            "queue_size": len(controller.gen_queue),
        },
    )
    controller._notify_state_change()

    if controller.run_generation_sync:
        controller._process_gen_queue_worker()
    else:
        threading.Thread(target=controller._process_gen_queue_worker, daemon=True).start()


def announce_queue_status(controller: Any) -> str:
    with controller._gen_lock:
        active = controller.gen_active
        pending = len(controller.gen_queue)
        total = controller.gen_batch_total
        current = controller.gen_done_count + 1
    if active is None and pending == 0:
        msg = "Fila de geração vazia."
    else:
        lbl = active.label if active else "aguardando"
        seg = " (trecho)" if active and active.kind == "segment" else ""
        tail = f"Faltam {pending} na fila." if pending > 0 else "É o último da fila."
        msg = f"Gerando {current} de {total}: {lbl}{seg}. {tail}"
    controller.announce(msg)
    controller.record_client_action(
        "GENERATION_QUEUE_STATUS",
        msg,
        {"pending": pending, "active_line_id": active.line_id if active else None},
    )
    return msg


def get_queue_status_text(controller: Any) -> str:
    with controller._gen_lock:
        active = controller.gen_active
        pending = len(controller.gen_queue)
        done = controller.gen_done_count
        total = max(controller.gen_batch_total, done + 1)
    if active is not None:
        tail = f" (+{pending} na fila)" if pending else ""
        return f"Gerando {done + 1} de {total}: {active.label}{tail}"
    return "Fila de geração vazia"
