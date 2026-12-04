# Role: policy
"""Política pura de coalescência temporal de ações contínuas de Undo/Redo (janela 600ms)."""

from __future__ import annotations

import math
from typing import Optional


def build_undo_coalesce_key(domain: str, target_id: str, field_group: str = "") -> str:
    """Gera chave determinística para agrupar edições contínuas no mesmo alvo e grupo de campos."""
    dom = (domain or "").strip().lower()
    tid = (target_id or "").strip()
    fld = (field_group or "").strip().lower()
    if not dom or not tid:
        return ""
    return f"{dom}:{tid}:{fld}" if fld else f"{dom}:{tid}"


def should_coalesce_undo(
    last_key: Optional[str],
    last_ts_ms: float,
    new_key: Optional[str],
    now_ts_ms: float,
    window_ms: float = 600.0,
) -> bool:
    """Retorna True se a nova mutação pertence à mesma janela contínua da última entrada de Undo."""
    if not last_key or not new_key:
        return False
    if str(last_key) != str(new_key):
        return False
    if not (math.isfinite(float(last_ts_ms)) and math.isfinite(float(now_ts_ms)) and math.isfinite(float(window_ms))):
        return False
    elapsed = float(now_ts_ms) - float(last_ts_ms)
    return 0.0 <= elapsed <= max(0.0, float(window_ms))
