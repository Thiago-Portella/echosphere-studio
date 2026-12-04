# Role: policy
"""Políticas puras de construção de especificações de geração ElevenLabs."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple


def build_segment_job_spec(
    line_id: str,
    speaker: str,
    start_word_id: str,
    end_word_id: str,
    segment_text: str,
    force_new: bool,
    job_id: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "id": job_id or f"seg-{line_id}",
        "kind": "segment",
        "line_id": line_id,
        "speaker": speaker,
        "force_new": force_new,
        "start_word_id": start_word_id,
        "end_word_id": end_word_id,
        "segment_text": segment_text,
        "label": speaker,
        "auto_play": False,
    }


def build_line_job_spec(
    line_id: str,
    speaker: str,
    force_new: bool,
    auto_play: bool,
    job_id: Optional[str] = None,
) -> Dict[str, Any]:
    prefix = "retake" if force_new else "line"
    return {
        "id": job_id or f"{prefix}-{line_id}",
        "kind": "line",
        "line_id": line_id,
        "speaker": speaker,
        "force_new": force_new,
        "label": speaker,
        "auto_play": auto_play,
    }


def build_chorus_speaker_dropdown_specs(
    speakers: List[str],
    last_spk: str,
    force_new: bool,
    cast_labels: Dict[str, str],
) -> Tuple[int, List[Dict[str, Any]]]:
    init_idx = (speakers.index(last_spk) + 1) if last_spk in speakers else 0
    all_desc = "Gerar Novo Take para todo o coro" if force_new else "Gerar vozes de todo o coro"
    item_specs: List[Dict[str, Any]] = [
        {
            "id": "__ALL_SPEAKERS__",
            "label": f"Todos os personagens da fala ({', '.join(speakers)})",
            "description": all_desc,
            "is_current": False,
        }
    ]
    for spk in speakers:
        item_specs.append(
            {
                "id": spk,
                "label": spk,
                "description": f"Voz: {cast_labels.get(spk, 'Voz Padrão')}",
                "is_current": (spk == last_spk),
            }
        )
    return init_idx, item_specs


def build_chorus_all_speakers_job_specs(
    line_id: str,
    speakers: List[str],
    segment: Optional[Tuple[str, str, str]],
    force_new: bool,
) -> List[Dict[str, Any]]:
    specs: List[Dict[str, Any]] = []
    for spk in speakers:
        if segment:
            sw_id, ew_id, seg_txt = segment
            specs.append(
                build_segment_job_spec(
                    line_id=line_id,
                    speaker=spk,
                    start_word_id=sw_id,
                    end_word_id=ew_id,
                    segment_text=seg_txt,
                    force_new=force_new,
                    job_id=f"seg-{line_id}-{spk}",
                )
            )
        else:
            specs.append(
                build_line_job_spec(
                    line_id=line_id,
                    speaker=spk,
                    force_new=force_new,
                    auto_play=False,
                    job_id=f"line-{line_id}-{spk}",
                )
            )
    return specs
