# Role: policy
"""Políticas puras de formatação, filtragem e leitura NVDA para eventos ancorados da cena."""

from __future__ import annotations

import unicodedata
from typing import Any, List, Optional, Tuple

FADE_IN_PRESETS: List[int] = [0, 50, 100, 250, 500, 1000, 2000, 3000, 5000, 8000]
FADE_OUT_PRESETS: List[int] = [0, 50, 100, 250, 500, 1000, 2000, 3000, 5000, 8000, 12000]

PREROLL_OPTIONS: List[Tuple[int, str]] = [
    (0, "0.0s (Sincronizado na palavra)"),
    (-500, "-0.5s antes da palavra"),
    (-1000, "-1.0s antes da palavra"),
    (-1500, "-1.5s antes da palavra"),
    (-2000, "-2.0s antes da palavra"),
    (-3000, "-3.0s antes da palavra"),
    (-5000, "-5.0s antes da palavra"),
    (-8000, "-8.0s antes da palavra"),
    (-10000, "-10.0s antes da palavra"),
    (500, "+0.5s depois da palavra"),
    (1000, "+1.0s depois da palavra"),
]


def _norm(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in nfkd if not unicodedata.combining(c)).lower().strip()


def format_pan_label(pan: Optional[float]) -> str:
    pan_pct = int(round((pan or 0.0) * 100))
    if pan_pct == 0:
        return "Centro"
    return f"{abs(pan_pct)}% Esq" if pan_pct < 0 else f"{pan_pct}% Dir"


def format_offset_label(offset_ms: int, for_details: bool = False) -> str:
    if offset_ms == 0:
        return "no ponto da palavra" if for_details else "0.0s (no ponto)"
    return f"antecedência {offset_ms / 1000.0:+.1f}s" if for_details else f"{offset_ms / 1000.0:+.1f}s"


def format_entry_mode_label(entry_mode: Any) -> str:
    return "Ripple" if str(entry_mode or "RIPPLE").upper() != "OVERLAP" else "Sobrepor"


def format_event_row_cells(idx: int, ev: Any, speaker: str, word_text: str) -> Tuple[str, ...]:
    off_ms = int(getattr(ev, "offset_ms", 0) or 0)
    mode_str = format_entry_mode_label(getattr(ev, "entry_mode", "RIPPLE"))
    state_str = ("Mudo" if ev.muted else "Ativo") + (" [Loop]" if getattr(ev, "loop_scene", False) else "")
    layer_val = getattr(ev.layer, "value", str(ev.layer))
    return (
        str(idx + 1),
        ev.name,
        layer_val,
        f"{word_text} ({speaker})",
        f"{ev.gain_db:+.1f} dB",
        format_pan_label(ev.pan),
        format_offset_label(off_ms, for_details=False),
        mode_str,
        state_str,
    )


def build_event_speech(
    ev: Any,
    speaker_short: str,
    word_text: str,
    end_lbl: str = "",
    index: Optional[int] = None,
    total: int = 0,
) -> str:
    pos_str = f"{index + 1} de {total}: " if index is not None else ""
    extras: List[str] = []
    layer_val = getattr(ev.layer, "value", str(ev.layer))
    if layer_val != "SFX":
        extras.append(layer_val)
    if ev.muted:
        extras.append("Mudo")
    if getattr(ev, "loop_scene", False):
        extras.append("Loop")
    pan_pct = int(round((ev.pan or 0.0) * 100))
    if pan_pct != 0:
        extras.append(f"Pan {abs(pan_pct)}% Esq" if pan_pct < 0 else f"Pan {pan_pct}% Dir")
    off_ms = int(getattr(ev, "offset_ms", 0) or 0)
    if off_ms != 0:
        extras.append(f"antecedência {off_ms / 1000.0:+.1f}s")
    if str(getattr(ev, "entry_mode", "RIPPLE")).upper() == "OVERLAP":
        extras.append("Sobrepor")
    if end_lbl:
        extras.append(end_lbl)
    tail = f", {', '.join(extras)}" if extras else ""
    return f"{pos_str}{ev.name}, {ev.gain_db:+.1f} dB, palavra '{word_text}' ({speaker_short}){tail}."


def build_event_details_speech(
    ev: Any,
    speaker: str,
    word_text: str,
    end_str: str = "",
    index: Optional[int] = None,
    total: int = 0,
) -> str:
    pos_str = f"{index + 1} de {total}: " if index is not None else ""
    state_str = ("Mudo" if ev.muted else "Ativo") + (", Loop" if getattr(ev, "loop_scene", False) else "")
    off_ms = int(getattr(ev, "offset_ms", 0) or 0)
    off_str = format_offset_label(off_ms, for_details=True)
    mode_str = format_entry_mode_label(getattr(ev, "entry_mode", "RIPPLE"))
    pan_str = format_pan_label(ev.pan)
    fade_in, fade_out = getattr(ev, "fade_in_ms", 20), getattr(ev, "fade_out_ms", 80)
    layer_val = getattr(ev.layer, "value", str(ev.layer))
    return (
        f"{pos_str}{ev.name} [{layer_val}, {state_str}] — "
        f"Palavra '{word_text}' ({speaker}), Volume {ev.gain_db:+.1f} dB, Pan {pan_str}, "
        f"{off_str} ({mode_str}), Fade {fade_in}ms/{fade_out}ms{end_str}."
    )


def event_matches_query(ev: Any, speaker: str, word_text: str, query_norm: str) -> bool:
    if not query_norm:
        return True
    layer_val = getattr(ev.layer, "value", str(ev.layer))
    return query_norm in _norm(f"{ev.name} {layer_val} {speaker} {word_text}")
