# Role: policy
"""Políticas puras de formatação, cálculo de ganho e tabelas de menu para faixas de voz."""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

MIN_GAIN_DB = -60.0
MAX_GAIN_DB = 24.0

_SOURCE_TYPE_MAP: Dict[str, str] = {
    "elevenlabs": "ElevenLabs TTS",
    "mic": "Microfone / Overdub",
    "microphone": "Microfone / Overdub",
    "imported": "Arquivo Importado",
    "import": "Arquivo Importado",
    "demo_synth": "Sintetizador Demo",
}

CONTEXT_MENU_ITEMS: Tuple[Tuple[str, str], ...] = (
    ("Ativar / Mutar Faixa\tEspaço", "toggle"),
    ("Definir como Voz Principal / Take Ativo\tEnter", "primary"),
    ("Alternar Modo (Simultâneo / Exclusivo)\tM", "mode"),
    ("Espalhar Vozes em Palco Estéreo\tE", "spread"),
    ("Abrir Plugins VST desta Faixa\tV", "vst"),
    ("---", ""),
    ("Aumentar Volume (+1 dB)\t]", "vol_up"),
    ("Diminuir Volume (-1 dB)\t[", "vol_down"),
    ("Ouvir Preview Solo\tP", "solo"),
    ("---", ""),
    ("Excluir Faixa\tDelete", "delete"),
)


def format_source_type(source_type: Any) -> str:
    return _SOURCE_TYPE_MAP.get(str(source_type or "").lower(), "Faixa de Áudio")


def _format_pan_short(pan_val: float, verbose: bool = False) -> str:
    if pan_val == 0:
        return "Centro"
    pct = abs(int(round(pan_val * 100)))
    if verbose:
        return f"{pct}% {'à Esquerda' if pan_val < 0 else 'à Direita'}"
    return f"{pct}% {'Esq' if pan_val < 0 else 'Dir'}"


def extract_line_tracks(line: Optional[Any]) -> List[Dict[str, Any]]:
    if not line:
        return []
    raw_tracks = getattr(line, "voice_tracks", None) or []
    if raw_tracks:
        out: List[Dict[str, Any]] = []
        for t in raw_tracks:
            if hasattr(t, "model_dump"):
                out.append(t.model_dump())
            elif isinstance(t, dict):
                out.append(dict(t))
        return out
    return [
        {
            "id": getattr(line, "active_track_id", None) or f"trk-primary-{line.id}",
            "label": f"Voz de {line.speaker}",
            "speaker": line.speaker,
            "source_type": "elevenlabs",
            "enabled": True,
            "volume": 1.0,
            "gain_db": float(getattr(line, "gain_db", 0.0) or 0.0),
            "pan": 0.0,
            "is_primary": True,
        }
    ]


def compute_track_gain_db(trk: Dict[str, Any], optimistic_gains: Dict[str, float]) -> float:
    tid = str(trk.get("id", ""))
    if tid in optimistic_gains:
        return optimistic_gains[tid]
    gain = trk.get("gain_db")
    if isinstance(gain, (int, float)) and math.isfinite(gain):
        return float(gain)
    vol = trk.get("volume")
    if isinstance(vol, (int, float)) and math.isfinite(vol):
        return 20.0 * math.log10(max(float(vol), 1e-4))
    return 0.0


def clamp_gain_db(cur_gain: float, delta_db: float) -> float:
    return max(MIN_GAIN_DB, min(MAX_GAIN_DB, cur_gain + delta_db))


def clamp_pan(cur_pan: float, delta_pan: float) -> float:
    return max(-1.0, min(1.0, round(round(cur_pan, 2) + delta_pan, 2)))


def format_track_row_cells(
    idx: int,
    trk: Dict[str, Any],
    gain_val: float,
    is_exclusive: bool,
    active_track_id: Optional[str],
) -> Tuple[str, str, str, str, str, str, str]:
    is_primary = bool(trk.get("is_primary") or trk.get("id") == active_track_id)
    role = ("Take Ativo" if is_exclusive else "Voz Principal") if is_primary else "Camada"
    state_lbl = "Ativa" if trk.get("enabled", True) else "Muda"
    pan_str = _format_pan_short(float(trk.get("pan") or 0.0), verbose=False)
    return (
        str(idx + 1),
        str(trk.get("label") or trk.get("name") or "Sem nome"),
        format_source_type(trk.get("source_type")),
        role,
        state_lbl,
        f"{gain_val:+.1f} dB",
        pan_str,
    )


def format_track_short_text(
    idx: int,
    total: int,
    short_label: str,
    gain_val: float,
    trk: Dict[str, Any],
    is_exclusive: bool,
    active_track_id: Optional[str],
) -> str:
    is_primary = bool(trk.get("is_primary") or trk.get("id") == active_track_id)
    extras: List[str] = []
    if not trk.get("enabled", True):
        extras.append("Muda")
    if is_primary:
        extras.append("Take Ativo" if is_exclusive else "Principal")
    pan_val = float(trk.get("pan") or 0.0)
    if abs(pan_val) >= 0.005:
        extras.append(f"Pan {_format_pan_short(pan_val, verbose=False)}")
    raw_src = str(trk.get("source_type") or "").lower()
    if raw_src and raw_src != "elevenlabs":
        extras.append(format_source_type(raw_src))
    tail = f", {', '.join(extras)}" if extras else ""
    return f"{idx + 1} de {total}: {short_label}, {gain_val:+.1f} dB{tail}."


def format_track_details_text(
    idx: int,
    total: int,
    trk: Dict[str, Any],
    gain_val: float,
    is_exclusive: bool,
    active_track_id: Optional[str],
) -> str:
    is_primary = bool(trk.get("is_primary") or trk.get("id") == active_track_id)
    primary_note = (" [Take Ativo]" if is_exclusive else " [Voz Principal]") if is_primary else " [Camada]"
    status_note = "Ativa" if trk.get("enabled", True) else "Muda / Desativada"
    pan_str = _format_pan_short(float(trk.get("pan") or 0.0), verbose=True)
    src = format_source_type(trk.get("source_type"))
    label = trk.get("label") or trk.get("name") or "Sem nome"
    return (
        f"Faixa {idx + 1} de {total}: {label} [{src}]{primary_note}. "
        f"Estado: {status_note}. Volume: {gain_val:+.1f} dB. Pan: {pan_str}."
    )
