# Role: policy
"""Políticas puras de normalização, progresso e resumo do Construtor de Perfil de Voz."""

from __future__ import annotations

import math
import unicodedata
from typing import Any, Dict, List, Optional

from ui_wx.voice_profile_parts.sections_catalog import VOICE_PROFILE_SECTIONS


def normalize_nfkd(text: str) -> str:
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFKD", str(text))
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return stripped.lower().strip()


def build_default_voice_profile() -> Dict[str, Any]:
    return {
        "idade": 35,
        "tipo_voz_classif": "",
        "idioma_nativo": "",
        "textura": [],
        "clareza": 70,
        "ritmo": "",
        "entonacao": [],
        "negativas": [],
        "emocoes": [],
        "autoridade": 55,
        "arquetipo": [],
        "contexto_uso": "",
        "ouvinte": "",
        "observacoes": "",
    }


def normalize_voice_profile(raw: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    base = build_default_voice_profile()
    if not raw or not isinstance(raw, dict):
        return base

    def to_num(val: Any, fallback: int) -> int:
        if isinstance(val, bool):
            return fallback
        if isinstance(val, (int, float)):
            if not math.isfinite(val):
                return fallback
            return max(0, min(100, int(round(val))))
        if isinstance(val, str):
            stripped = val.strip()
            if stripped and (stripped.isdigit() or (stripped[0] in "+-" and stripped[1:].isdigit())):
                return max(0, min(100, int(stripped)))
        return fallback

    def to_str_list(val: Any) -> List[str]:
        if isinstance(val, list):
            return [str(v).strip() for v in val if str(v).strip()]
        if isinstance(val, str) and val.strip():
            return [s.strip() for s in val.split(",") if s.strip()]
        return []

    return {
        "idade": to_num(raw.get("idade"), base["idade"]),
        "tipo_voz_classif": str(raw.get("tipo_voz_classif") or "").strip(),
        "idioma_nativo": str(raw.get("idioma_nativo") or "").strip(),
        "textura": to_str_list(raw.get("textura")),
        "clareza": to_num(raw.get("clareza"), base["clareza"]),
        "ritmo": str(raw.get("ritmo") or "").strip(),
        "entonacao": to_str_list(raw.get("entonacao")),
        "negativas": to_str_list(raw.get("negativas")),
        "emocoes": to_str_list(raw.get("emocoes")),
        "autoridade": to_num(raw.get("autoridade"), base["autoridade"]),
        "arquetipo": to_str_list(raw.get("arquetipo")),
        "contexto_uso": str(raw.get("contexto_uso") or "").strip(),
        "ouvinte": str(raw.get("ouvinte") or "").strip(),
        "observacoes": str(raw.get("observacoes") or ""),
    }


def count_answered_in_section(section: Dict[str, Any], state: Dict[str, Any]) -> int:
    c = 0
    for f in section["fields"]:
        v = state.get(f["id"])
        ftype = f["type"]
        if ftype == "slider":
            c += 1
        elif ftype == "checkbox" and f.get("multi"):
            if isinstance(v, list) and len(v) > 0:
                c += 1
        elif ftype in ("radio", "combobox"):
            if isinstance(v, str) and v != "":
                c += 1
        elif ftype == "textarea":
            if isinstance(v, str) and v.strip() != "":
                c += 1
    return c


def compute_voice_profile_progress(state: Dict[str, Any]) -> Dict[str, int]:
    total = 0
    answered = 0
    for sec in VOICE_PROFILE_SECTIONS:
        total += len(sec["fields"])
        answered += count_answered_in_section(sec, state)
    pct = int(round((answered / total) * 100)) if total > 0 else 0
    return {"answered": answered, "total": total, "pct": pct}


def generate_voice_profile_json(state: Dict[str, Any]) -> Dict[str, Any]:
    obj: Dict[str, Any] = {}
    for sec in VOICE_PROFILE_SECTIONS:
        for f in sec["fields"]:
            fid = f["id"]
            val = state.get(fid)
            if val is None or val == "":
                continue
            if isinstance(val, str) and not val.strip():
                continue
            if isinstance(val, list) and len(val) == 0:
                continue
            obj[fid] = val
    return obj


def build_voice_profile_summary(state: Dict[str, Any]) -> str:
    prog = compute_voice_profile_progress(state)
    lines = [
        "=== RESUMO DO PERFIL DE VOZ ===",
        f"Total de campos preenchidos: {prog['answered']} de {prog['total']}",
    ]
    for sec in VOICE_PROFILE_SECTIONS:
        sec_lines = []
        for f in sec["fields"]:
            v = state.get(f["id"])
            if (
                v is not None
                and v != ""
                and not (isinstance(v, list) and len(v) == 0)
                and not (isinstance(v, str) and not v.strip())
            ):
                formatted = ", ".join(v) if isinstance(v, list) else str(v)
                sec_lines.append(f"  • {f['label']}: {formatted}")
        if sec_lines:
            lines.append(f"\n── {sec['title']} ──")
            lines.extend(sec_lines)
    return "\n".join(lines)
