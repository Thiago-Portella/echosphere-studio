# Role: policy
"""Política pura de construção do prompt técnico em inglês para ElevenLabs Voice Design."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from ui_wx.voice_profile_parts.profile_state_policy import normalize_nfkd, normalize_voice_profile
from ui_wx.voice_profile_parts.prompt_translation_maps import (
    PT_TO_EN_LANGUAGE,
    PT_TO_EN_RHYTHM,
    PT_TO_EN_TEXTURE,
)


def describe_clarity(clareza: int) -> str:
    if clareza <= 25:
        return f"muffled and slurred articulation ({clareza}% clarity)"
    if clareza <= 50:
        return f"soft, relaxed diction ({clareza}% clarity)"
    if clareza <= 79:
        return f"clear and articulate diction ({clareza}% clarity)"
    return f"crisp, crystal-clear, and highly articulate diction ({clareza}% clarity)"


def describe_authority(autoridade: int) -> str:
    if autoridade <= 25:
        return f"hesitant and diffident vocal posture ({autoridade}% authority)"
    if autoridade <= 45:
        return f"understated and serene vocal presence ({autoridade}% authority)"
    if autoridade <= 69:
        return f"balanced and confident vocal presence ({autoridade}% authority)"
    if autoridade <= 89:
        return f"firm and authoritative vocal delivery ({autoridade}% authority)"
    return f"commanding, deeply authoritative, and unwavering vocal presence ({autoridade}% authority)"


def _translate_term(raw: str, dictionary: Dict[str, str]) -> str:
    key = normalize_nfkd(raw)
    if key in dictionary:
        return dictionary[key]
    stripped = normalize_nfkd(re.sub(r"\s*\([^)]*\)", "", raw))
    if stripped in dictionary:
        return dictionary[stripped]
    return raw.strip().lower()


def build_natural_prompt_from_voice_profile(raw_profile: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    """Gera prompt descritivo em inglês otimizado para ElevenLabs Voice Design."""
    p = normalize_voice_profile(raw_profile)
    classif_lower = normalize_nfkd(p["tipo_voz_classif"])

    inferred_gender = ""
    g_label_en = "expressive"
    if classif_lower in ("masculina", "transmasculina"):
        inferred_gender = "male"
        g_label_en = "transmasculine male" if classif_lower == "transmasculina" else "male"
    elif classif_lower in ("feminina", "transfeminina"):
        inferred_gender = "female"
        g_label_en = "transfeminine female" if classif_lower == "transfeminina" else "female"
    elif classif_lower == "androgina":
        g_label_en = "androgynous"
    elif classif_lower in ("neutra", "nao binaria"):
        g_label_en = "gender-neutral"

    idade = int(p["idade"])
    is_minor = idade < 18 or classif_lower == "infantil"
    if is_minor or idade < 30:
        inferred_age = "young"
    elif idade >= 60:
        inferred_age = "old"
    else:
        inferred_age = "middle_aged"

    parts: List[str] = []
    if is_minor:
        safe_g = "male" if inferred_gender == "male" else "female" if inferred_gender == "female" else "androgynous"
        parts.append(
            f"Young adult {safe_g} voice with a high-pitched, light, bright, crystalline, and gentle youthful timbre"
        )
    elif idade < 30:
        parts.append(f"Young adult {g_label_en} voice around {idade} years old")
    elif idade >= 60:
        parts.append(f"Mature {g_label_en} voice around {idade} years old")
    else:
        parts.append(f"Adult {g_label_en} voice around {idade} years old")

    if p["idioma_nativo"]:
        parts.append(_translate_term(p["idioma_nativo"], PT_TO_EN_LANGUAGE))
    else:
        parts.append("native Brazilian Portuguese speaker")

    if p["arquetipo"]:
        parts.append(f"evoking the persona of {', '.join(p['arquetipo'])}")

    if p["textura"]:
        tex_en = [_translate_term(t, PT_TO_EN_TEXTURE) for t in p["textura"]]
        parts.append(f"with a {', '.join(tex_en)} vocal texture")

    parts.append(describe_clarity(int(p["clareza"])))

    if p["ritmo"]:
        rhythm_en = _translate_term(p["ritmo"], PT_TO_EN_RHYTHM)
        parts.append(f"speaking at a {rhythm_en} pace")

    if p["entonacao"]:
        parts.append(f"with {', '.join(p['entonacao'])} intonation")

    parts.append(describe_authority(int(p["autoridade"])))

    if p["emocoes"]:
        parts.append(f"conveying {', '.join(p['emocoes'])}")

    if p["contexto_uso"] and p["ouvinte"]:
        parts.append(f"ideal for {p['contexto_uso']} aimed at {p['ouvinte']}")
    elif p["contexto_uso"]:
        parts.append(f"ideal for {p['contexto_uso']}")
    elif p["ouvinte"]:
        parts.append(f"aimed at {p['ouvinte']}")

    if p["observacoes"] and p["observacoes"].strip():
        parts.append(p["observacoes"].strip().rstrip("."))

    if p["negativas"]:
        parts.append(f"strictly avoiding sounding {', '.join(p['negativas'])}")

    prompt = ", ".join(parts) + "."
    if len(prompt) > 950:
        sliced = prompt[:947]
        last_space = sliced.rfind(" ")
        prompt = (sliced[:last_space] if last_space > 800 else sliced).rstrip(",; ") + "."

    return {
        "prompt": prompt,
        "inferredGender": inferred_gender,
        "inferredAge": inferred_age,
    }
