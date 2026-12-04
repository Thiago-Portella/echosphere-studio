# Role: controller
"""Ações de geração ElevenLabs (fala, trecho selecionado, lote e coro)."""

from __future__ import annotations

from typing import Any, List, Optional, Tuple

from ui_wx.controller import GenJob
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog, CycleDropdownItem
from ui_wx.panels.script import generation_policy as gen_pol
from ui_wx.script_text import get_line_speakers


def _job_from_spec(spec: dict) -> GenJob:
    return GenJob(**spec)


def trigger_generation(panel: Any, force_new: bool = False) -> None:
    cur_line = panel.current_line
    if not cur_line:
        return
    resolved = panel.resolve_selection(panel.selection)
    inside = panel.is_inside_selection(panel.current_global_idx, panel.word_idx, resolved)

    if resolved and inside:
        if resolved["kind"] == "words":
            sw = resolved["line"].words
            seg_speakers = get_line_speakers(resolved["line"])
            if len(seg_speakers) > 1:
                panel._open_speaker_dropdown_for_generation(
                    line=resolved["line"],
                    segment=(sw[resolved["a"]].id, sw[resolved["b"]].id, resolved["text"]),
                    force_new=force_new,
                )
                return
            target_spk = seg_speakers[0] if seg_speakers else resolved["line"].speaker
            panel.controller.record_client_action(
                "SELECTION_GENERATE",
                f'Regenerar trecho "{resolved["text"]}"',
                {
                    "kind": "words", "line_id": resolved["line"].id,
                    "start_word_id": sw[resolved["a"]].id, "end_word_id": sw[resolved["b"]].id,
                    "force_new_take": force_new, "speaker": target_spk,
                },
            )
            spec = gen_pol.build_segment_job_spec(
                resolved["line"].id, target_spk, sw[resolved["a"]].id, sw[resolved["b"]].id, resolved["text"], force_new,
            )
            panel.controller.enqueue_generation([_job_from_spec(spec)])
            return

        if resolved["kind"] == "lines":
            line_ids = resolved["line_ids"]
            panel.controller.record_client_action(
                "SELECTION_GENERATE", f"Gerar {len(line_ids)} falas em lote",
                {"kind": "lines", "line_ids": line_ids, "force_new_take": force_new},
            )
            jobs: List[GenJob] = []
            for lid in line_ids:
                info = panel.controller.find_line_info(lid)
                ln = info["line"] if info else None
                spk = getattr(ln, "last_generated_speaker", None) or (get_line_speakers(ln)[0] if ln else "NARRADOR")
                jobs.append(_job_from_spec(gen_pol.build_line_job_spec(lid, spk, force_new, auto_play=False, job_id=f"batch-{lid}")))
            panel.controller.enqueue_generation(jobs)
            return

    effective_speakers = get_line_speakers(cur_line)
    if len(effective_speakers) > 1:
        panel._open_speaker_dropdown_for_generation(line=cur_line, segment=None, force_new=force_new)
        return

    target_spk = (
        (getattr(cur_line, "last_generated_speaker", None) or effective_speakers[0] or cur_line.speaker or "NARRADOR")
        if force_new
        else (effective_speakers[0] if effective_speakers else (cur_line.speaker or "NARRADOR"))
    )
    if force_new:
        panel.controller.record_client_action("VOICE_TAKE_FORCE_NEW", f"Novo take solicitado para {target_spk}", {"line_id": cur_line.id, "speaker": target_spk})
    else:
        panel.controller.record_client_action("VOICE_SYNTHESIS_REQUEST", f"Síntese de voz solicitada para {target_spk}", {"line_id": cur_line.id, "speaker": target_spk, "force_new_take": False})
    panel.controller.enqueue_generation([_job_from_spec(gen_pol.build_line_job_spec(cur_line.id, target_spk, force_new, auto_play=True))])


def open_speaker_dropdown_for_generation(
    panel: Any,
    line: Any,
    segment: Optional[Tuple[str, str, str]],
    force_new: bool,
) -> None:
    speakers = get_line_speakers(line)
    last_spk = getattr(line, "last_generated_speaker", None) or speakers[0]
    cast_labels = {spk: panel.get_speaker_cast_label(spk) for spk in speakers}
    init_idx, item_specs = gen_pol.build_chorus_speaker_dropdown_specs(speakers, last_spk, force_new, cast_labels)
    items = [CycleDropdownItem(**s) for s in item_specs]

    def _on_sel(it: CycleDropdownItem) -> None:
        if it.id == "__ALL_SPEAKERS__":
            specs = gen_pol.build_chorus_all_speakers_job_specs(line.id, speakers, segment, force_new)
            action_kind = "VOICE_CHORUS_FORCE_NEW" if force_new else "VOICE_CHORUS_SYNTHESIS"
            panel.controller.record_client_action(
                action_kind, f"Geração em lote para todos os {len(speakers)} personagens do coro",
                {"line_id": line.id, "speakers": speakers, "force_new": force_new},
            )
            panel.controller.enqueue_generation([_job_from_spec(s) for s in specs])
            return
        if segment:
            sw_id, ew_id, seg_txt = segment
            spec = gen_pol.build_segment_job_spec(line.id, it.id, sw_id, ew_id, seg_txt, force_new, job_id=f"seg-{line.id}-{it.id}")
        else:
            spec = gen_pol.build_line_job_spec(line.id, it.id, force_new, auto_play=True, job_id=f"line-{line.id}-{it.id}")
        panel.controller.enqueue_generation([_job_from_spec(spec)])

    dlg = CycleDropdownDialog(
        panel, controller=panel.controller, title=f"Escolher Personagem da Fala ({line.speaker})",
        items=items, initial_selected_idx=init_idx, origin_element_id="script-timeline-focus-zone",
        origin_control=panel.list_ctrl, on_select=_on_sel,
    )
    dlg.ShowModal()
    dlg.Destroy()
