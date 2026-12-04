# Role: policy
"""Políticas puras de formatação de descrição em português do Perfil de Voz."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional


def truncate_voice_profile_prompt(desc: str) -> str:
    """Limita a descrição gerada a no máximo 950 caracteres sem cortar palavras."""
    if len(desc) > 950:
        return (desc[:947].rsplit(" ", 1)[0] or desc[:947]).rstrip(",; ") + "."
    return desc


def build_voice_profile_prompt_pt(
    parsed_json: Dict[str, Any],
    num_age: Optional[int],
    is_minor: bool,
    g_pt: str,
) -> str:
    """Gera a descrição textual em português para os 14 atributos do perfil vocal."""
    parts: List[str] = []
    if is_minor:
        parts.append(f"Voz {g_pt} adulta jovem brasileira, timbre agudo, leve, cristalino e suave")
    elif num_age is not None:
        faixa = "adulta jovem" if num_age < 30 else "madura" if num_age >= 60 else "adulta"
        parts.append(f"Voz {g_pt} {faixa} brasileira de aproximadamente {num_age} anos, timbre claro e expressivo")
    else:
        parts.append(f"Voz {g_pt} adulta jovem brasileira, timbre claro e expressivo")

    j_lang = str(parsed_json.get("idioma_nativo") or parsed_json.get("idioma") or "Português (Brasil)").strip()
    if j_lang:
        parts.append(f"idioma {re.sub(r'[—\-]+', 'com sotaque', j_lang).strip()}")
    j_tex = parsed_json.get("textura") or []
    if isinstance(j_tex, list) and j_tex:
        tex_str = " e ".join(str(x).strip().lower() for x in j_tex if str(x).strip())
        if tex_str:
            parts.append(f"textura {tex_str}")
    j_rhythm = str(parsed_json.get("ritmo") or "").strip()
    if j_rhythm:
        parts.append(f"ritmo {j_rhythm.lower()}")
    j_inton = parsed_json.get("entonacao") or []
    if isinstance(j_inton, list) and j_inton:
        cleaned = [re.sub(r"\s*\([^)]*\)", "", str(x)).strip().lower() for x in j_inton if str(x).strip()]
        if cleaned:
            parts.append(f"entonação {', '.join(cleaned)}")
    j_emo = parsed_json.get("emocoes") or []
    if isinstance(j_emo, list) and j_emo:
        cleaned_emo = [str(x).strip().lower() for x in j_emo if str(x).strip()]
        if cleaned_emo:
            parts.append(f"transmitindo {', '.join(cleaned_emo)}")
    j_context = str(parsed_json.get("contexto_uso") or "").strip()
    if j_context:
        parts.append(f"para {j_context.lower()} com dicção natural e acolhedora")
    return truncate_voice_profile_prompt(", ".join(parts) + ".")
