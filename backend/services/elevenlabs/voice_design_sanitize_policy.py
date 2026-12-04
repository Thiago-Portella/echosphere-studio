# Role: policy
"""Políticas puras de recuperação JSON, sanitização etária e fallback seguro de Voice Design."""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from backend.services.elevenlabs.voice_profile_prompt_policy import build_voice_profile_prompt

_JSON_LIKE_KEYS = (
    '"idade"', '"age"', '"tipo_voz', '"classificacao"', '"idioma_nativo"',
    '"textura"', '"clareza"', '"ritmo"', '"entonacao"', '"emocoes"',
    '"autoridade"', '"arquetipo"', '"negativas"', '"contexto_uso"',
    '"ouvinte"', '"observacoes"',
)

_MINOR_REPLACEMENTS: List[Tuple[str, str]] = [
    (
        r"\b(voz\s+)?(de\s+)?(uma\s+)?(menina|menininha|garotinha)(\s+crian[çc]a|\s+pequena|\s+curiosa|\s+nova)?\b",
        "voz feminina adulta jovem de timbre agudo, leve e cristalino",
    ),
    (
        r"\b(voz\s+)?(de\s+)?(um\s+)?(menino|menininho|garotinho)(\s+crian[çc]a|\s+pequeno|\s+curioso|\s+novo)?\b",
        "voz masculina adulta jovem de timbre agudo, leve e jovial",
    ),
    (r"\b(voz\s+)?(de\s+)?(crian[çc]as?|criancinhas?|beb[êe]s?)\b", "voz adulta jovem de timbre agudo, cristalino e suave"),
    (r"\b(voz\s+)?(infantil|mirim|infanto[- ]?juvenil)\b", "voz adulta jovem de timbre agudo, leve e cristalino"),
    (r"\bmuito\s+jovem\b", "adulta jovem de timbre agudo e cristalino"),
    (r"\b([1-9]|1[0-7])\s*(anos(\s+de\s+idade)?|years?\s+old|yo)\b", "adulta jovem de timbre agudo"),
    (r'"idade"\s*:\s*([1-9]|1[0-7])\b', "adulta jovem de timbre agudo"),
    (
        r"\b(little\s+girl|young\s+girl|child\s+voice|kid\s+voice|children|child|kids|kid|little\s+boy|young\s+boy|minor|underage|pre-?teen|teenager|teen)\b",
        "young adult with a bright, high-pitched, clear and gentle voice",
    ),
]


def _extract_json_profile(raw: str) -> Optional[Dict[str, Any]]:
    has_json_markers = "{" in raw and any(k in raw for k in _JSON_LIKE_KEYS)
    if not ((raw.startswith("{") and raw.endswith("}")) or has_json_markers):
        return None

    start_brace = raw.find("{")
    end_brace = raw.rfind("}")
    candidates: List[str] = []
    if start_brace >= 0 and end_brace > start_brace:
        candidates.append(raw[start_brace : end_brace + 1])
    if start_brace >= 0:
        fragment = raw[start_brace:].strip()
        repaired = re.sub(r",\s*([}\]])", r"\1", fragment)
        repaired = re.sub(r",\s*$", "", repaired)
        open_brackets = repaired.count("[") - repaired.count("]")
        if open_brackets > 0:
            repaired += "]" * open_brackets
        open_braces = repaired.count("{") - repaired.count("}")
        if open_braces > 0:
            repaired += "}" * open_braces
        candidates.append(repaired)

    for cand_str in candidates:
        try:
            candidate = json.loads(cand_str)
            if isinstance(candidate, dict):
                return candidate
        except json.JSONDecodeError:
            candidate = None

    if has_json_markers:
        extracted: Dict[str, Any] = {}
        for num_key in ("idade", "age", "clareza", "autoridade"):
            m_num = re.search(rf'"{num_key}"\s*:\s*(\d+|"[^"]*")', raw, flags=re.IGNORECASE)
            if m_num:
                val_raw = m_num.group(1).strip('"')
                extracted[num_key] = int(val_raw) if val_raw.isdigit() else val_raw
        for str_key in (
            "tipo_voz_classif", "classificacao", "genero", "gender",
            "idioma_nativo", "idioma", "ritmo", "contexto_uso",
            "ouvinte", "observacoes",
        ):
            m_str = re.search(rf'"{str_key}"\s*:\s*"([^"]*)"', raw, flags=re.IGNORECASE)
            if m_str:
                extracted[str_key] = m_str.group(1).strip()
        for list_key in ("textura", "entonacao", "emocoes", "arquetipo", "negativas"):
            m_list = re.search(rf'"{list_key}"\s*:\s*\[([^\]]*)', raw, flags=re.IGNORECASE)
            if m_list:
                items = re.findall(r'"([^"]+)"', m_list.group(1))
                if items:
                    extracted[list_key] = items
        if extracted:
            return extracted
    return None


def normalize_and_sanitize_voice_design_prompt(
    prompt: str,
    gender: Optional[str] = None,
    age: Optional[str] = None,
    accent: Optional[str] = None,
) -> Tuple[str, str, bool]:
    """Normaliza JSON ou texto livre e sanitiza termos de menoridade para Voice Design."""
    raw = (prompt or "").strip()
    was_sanitized = False
    inferred_gender = (gender or "").strip().lower()
    inferred_age = (age or "").strip().lower()
    inferred_accent = (accent or "").strip()

    parsed_json = _extract_json_profile(raw)
    if parsed_json is not None:
        was_sanitized = True
        desc, json_gender, json_age = build_voice_profile_prompt(
            parsed_json,
            fallback_gender=inferred_gender,
            fallback_age=inferred_age,
            include_negatives=False,
            lang="en",
        )
        if not inferred_gender and json_gender:
            inferred_gender = json_gender
        if not inferred_age and json_age:
            inferred_age = json_age
    else:
        desc = raw

    for pattern, repl in _MINOR_REPLACEMENTS:
        new_desc = re.sub(pattern, repl, desc, flags=re.IGNORECASE)
        if new_desc != desc:
            was_sanitized = True
            desc = new_desc

    extra_tags: List[str] = []
    if inferred_gender and parsed_json is None:
        extra_tags.append(f"Gender: {gender}")
    if inferred_age and parsed_json is None:
        safe_age = "young" if inferred_age in ("child", "kid", "infantil", "criança", "crianca") else age
        extra_tags.append(f"Age: {safe_age}")
    if inferred_accent and parsed_json is None:
        extra_tags.append(f"Accent: {inferred_accent}")
    if extra_tags:
        desc = f"{desc} ({', '.join(extra_tags)})"

    desc = re.sub(r"\s+", " ", desc).strip()
    if len(desc) < 25:
        desc = f"{desc}, voz expressiva com timbre natural, dicção clara e ótima presença acústica em português brasileiro."
    if len(desc) > 950:
        desc = desc[:950].rsplit(" ", 1)[0] or desc[:950]

    if inferred_gender in ("male", "masculino"):
        is_male = True
    elif inferred_gender in ("female", "feminino"):
        is_male = False
    else:
        male_probe = f"{desc.lower()} {raw.lower()}"
        is_male = "masculin" in male_probe or bool(re.search(r"\b(male|man|boy)\b", male_probe))
    safe_gender_en = "male" if is_male else "female"
    safe_retry_prompt = (
        f"Young adult {safe_gender_en} Brazilian Portuguese voice with a gentle Rio de Janeiro accent, "
        "bright, clear, crystalline and welcoming timbre, moderate pace, warm and expressive intonation, "
        "conveying joy, friendliness and enthusiasm for casual conversation and storytelling."
    )
    return desc, safe_retry_prompt, was_sanitized
