# Role: policy
"""Políticas puras de construção de texto de amostra e prompt do Construtor de Perfil de Voz."""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

from backend.services.elevenlabs.community_catalog_data import DEFAULT_VOICE_DESIGN_SAMPLE_TEXT
from backend.services.elevenlabs.profile_lexicon_audience import PT_TO_EN_LISTENER, PT_TO_EN_NEGATIVE
from backend.services.elevenlabs.profile_lexicon_basic import (
    PT_TO_EN_EMOTION,
    PT_TO_EN_INTONATION,
    PT_TO_EN_LANGUAGE,
    PT_TO_EN_RHYTHM,
    PT_TO_EN_TEXTURE,
)
from backend.services.elevenlabs.profile_lexicon_persona import PT_TO_EN_ARCHETYPE, PT_TO_EN_CONTEXT
from backend.services.elevenlabs.voice_profile_pt_policy import (
    build_voice_profile_prompt_pt,
    truncate_voice_profile_prompt,
)

_MINOR_TOKENS = ("crian", "infantil", "menina", "menino", "mirim", "10", "8", "9", "11", "12", "13", "14", "15", "16", "17")
_CLASSIF_MINOR_TOKENS = ("infantil", "crian", "menina", "menino", "mirim")
_NUMERIC_STR_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$")


def ensure_voice_design_sample_text(raw_text: str) -> str:
    """Garante texto de amostra entre 105 e 950 caracteres (API exige 100 <= len <= 1000)."""
    cleaned = (raw_text or "").strip() or DEFAULT_VOICE_DESIGN_SAMPLE_TEXT
    if len(cleaned) < 105:
        padding = (
            " As palavras ecoaram suavemente pelo ambiente enquanto todos ouviam com atenção "
            "cada detalhe daquela conversa tão especial para a nossa história."
        )
        cleaned = f"{cleaned}{padding}".strip()
        while len(cleaned) < 105:
            cleaned = f"{cleaned} {DEFAULT_VOICE_DESIGN_SAMPLE_TEXT}".strip()
    if len(cleaned) > 950:
        cleaned = cleaned[:950].rsplit(" ", 1)[0] or cleaned[:950]
    return cleaned


def _ascii_lower(raw: Any) -> str:
    return unicodedata.normalize("NFKD", str(raw or "")).encode("ascii", "ignore").decode("ascii").lower().strip()


def translate_profile_term(raw: str, mapping: Dict[str, str]) -> str:
    """Traduz termo PT do Construtor de Perfil de Voz com fallback sem parênteses."""
    norm_key = _ascii_lower(raw)
    if norm_key in mapping:
        return mapping[norm_key]
    stripped_raw = re.sub(r"\s*\([^)]*\)", "", str(raw or "")).strip()
    stripped_key = _ascii_lower(stripped_raw)
    return mapping.get(stripped_key, stripped_raw.lower())


def _translate_items(value: Any, mapping: Dict[str, str]) -> List[str]:
    if isinstance(value, list):
        return [translate_profile_term(str(x), mapping) for x in value if str(x).strip()]
    if isinstance(value, str) and value.strip():
        return [translate_profile_term(value, mapping)]
    return []


def _parse_bounded_int(raw: Any) -> Optional[int]:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return max(0, min(100, int(round(raw))))
    if isinstance(raw, str) and raw.strip().isdigit():
        return max(0, min(100, int(raw.strip())))
    return None


def _parse_bounded_float_int(raw: Any) -> Optional[int]:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return max(0, min(100, int(round(float(raw)))))
    if isinstance(raw, str):
        text = raw.strip()
        if _NUMERIC_STR_RE.match(text):
            return max(0, min(100, int(round(float(text)))))
    return None


def _resolve_gender_and_age(
    parsed_json: Dict[str, Any],
    fallback_gender: Optional[str],
    fallback_age: Optional[str],
) -> Tuple[Optional[int], bool, str, str, str, str]:
    raw_age = parsed_json.get("idade") if "idade" in parsed_json else parsed_json.get("age")
    num_age = _parse_bounded_int(raw_age)
    j_classif = str(parsed_json.get("tipo_voz_classif") or parsed_json.get("classificacao") or "").strip()
    j_gender = str(parsed_json.get("genero") or parsed_json.get("gender") or fallback_gender or "").strip().lower()

    is_minor = bool(
        (num_age is not None and num_age < 18)
        or (isinstance(raw_age, str) and any(tok in raw_age.lower() for tok in _MINOR_TOKENS))
        or any(tok in j_classif.lower() for tok in _CLASSIF_MINOR_TOKENS)
    )
    classif_low = _ascii_lower(j_classif)
    inferred_gender = ""
    if classif_low in ("masculina", "transmasculina") or j_gender in ("masculino", "male", "homem", "menino"):
        inferred_gender = "male"
        g_pt = j_classif.lower() if j_classif and classif_low != "infantil" else "masculina"
        g_en = "transmasculine male" if classif_low == "transmasculina" else "male"
    elif classif_low in ("feminina", "transfeminina") or j_gender in ("feminino", "female", "mulher", "menina"):
        inferred_gender = "female"
        g_pt = j_classif.lower() if j_classif and classif_low != "infantil" else "feminina"
        g_en = "transfeminine female" if classif_low == "transfeminina" else "female"
    elif classif_low == "androgina":
        g_pt, g_en = "andrógina", "androgynous"
    elif classif_low in ("neutra", "nao binaria"):
        g_pt, g_en = j_classif.lower(), "gender-neutral"
    elif j_classif and classif_low != "infantil":
        g_pt, g_en = j_classif.lower(), "expressive"
    else:
        g_pt, g_en = "feminina", "female"

    if is_minor or (num_age is not None and num_age < 30):
        inferred_age = "young"
    elif num_age is not None and num_age >= 60:
        inferred_age = "old"
    else:
        inferred_age = fallback_age if fallback_age in ("young", "middle_aged", "old") else "middle_aged"
    return num_age, is_minor, inferred_gender, inferred_age, g_pt, g_en


def _clarity_phrase(c_val: int) -> str:
    if c_val <= 25:
        return f"muffled and slurred articulation ({c_val}% clarity)"
    if c_val <= 50:
        return f"soft, relaxed diction ({c_val}% clarity)"
    if c_val <= 79:
        return f"clear and articulate diction ({c_val}% clarity)"
    return f"crisp, crystal-clear, and highly articulate diction ({c_val}% clarity)"


def _authority_phrase(a_val: int) -> str:
    if a_val <= 25:
        return f"hesitant and diffident vocal posture ({a_val}% authority)"
    if a_val <= 45:
        return f"understated and serene vocal presence ({a_val}% authority)"
    if a_val <= 69:
        return f"balanced and confident vocal presence ({a_val}% authority)"
    if a_val <= 89:
        return f"firm and authoritative vocal delivery ({a_val}% authority)"
    return f"commanding, deeply authoritative, and unwavering vocal presence ({a_val}% authority)"


def build_voice_profile_prompt(
    parsed_json: Dict[str, Any],
    fallback_gender: Optional[str] = None,
    fallback_age: Optional[str] = None,
    include_negatives: bool = True,
    lang: str = "en",
) -> Tuple[str, str, str]:
    """Converte os 14 campos do Construtor de Perfil de Voz em prompt natural + gênero/idade inferidos."""
    num_age, is_minor, inferred_gender, inferred_age, g_pt, g_en = _resolve_gender_and_age(
        parsed_json, fallback_gender, fallback_age
    )
    if lang == "pt":
        return build_voice_profile_prompt_pt(parsed_json, num_age, is_minor, g_pt), inferred_gender, inferred_age

    parts: List[str] = []
    if is_minor:
        safe_g = "male" if inferred_gender == "male" else "female" if inferred_gender == "female" else "androgynous"
        parts.append(f"Young adult {safe_g} voice with a high-pitched, light, bright, crystalline, and gentle youthful timbre")
    elif num_age is not None:
        prefix = "Young adult" if num_age < 30 else "Mature" if num_age >= 60 else "Adult"
        parts.append(f"{prefix} {g_en} voice around {num_age} years old")
    else:
        parts.append(f"Adult {g_en} voice")

    j_lang = str(parsed_json.get("idioma_nativo") or parsed_json.get("idioma") or "Português (Brasil)").strip()
    parts.append(translate_profile_term(j_lang, PT_TO_EN_LANGUAGE) if j_lang else "native Brazilian Portuguese speaker")

    arq_list = _translate_items(parsed_json.get("arquetipo"), PT_TO_EN_ARCHETYPE)
    if arq_list:
        parts.append(f"evoking the persona of a {' and '.join(arq_list)}")
    tex_list = _translate_items(parsed_json.get("textura"), PT_TO_EN_TEXTURE)
    if tex_list:
        parts.append(f"with a {', '.join(tex_list)} vocal texture")

    c_val = _parse_bounded_float_int(parsed_json.get("clareza"))
    if c_val is not None:
        parts.append(_clarity_phrase(c_val))

    j_rhythm = str(parsed_json.get("ritmo") or "").strip()
    if j_rhythm:
        parts.append(f"speaking at a {translate_profile_term(j_rhythm, PT_TO_EN_RHYTHM)} pace")
    inton_list = _translate_items(parsed_json.get("entonacao"), PT_TO_EN_INTONATION)
    if inton_list:
        parts.append(f"with {', '.join(inton_list)} intonation")

    a_val = _parse_bounded_float_int(parsed_json.get("autoridade"))
    if a_val is not None:
        parts.append(_authority_phrase(a_val))

    emo_list = _translate_items(parsed_json.get("emocoes"), PT_TO_EN_EMOTION)
    if emo_list:
        parts.append(f"conveying {', '.join(emo_list)}")

    j_context = str(parsed_json.get("contexto_uso") or "").strip()
    j_ouvinte = str(parsed_json.get("ouvinte") or "").strip()
    context_en = translate_profile_term(j_context, PT_TO_EN_CONTEXT) if j_context else ""
    listener_en = translate_profile_term(j_ouvinte, PT_TO_EN_LISTENER) if j_ouvinte else ""
    if context_en and listener_en:
        parts.append(f"ideal for {context_en} aimed at {listener_en}")
    elif context_en:
        parts.append(f"ideal for {context_en}")
    elif listener_en:
        parts.append(f"aimed at {listener_en}")

    j_obs = str(parsed_json.get("observacoes") or "").strip()
    if j_obs:
        parts.append(j_obs.rstrip(". "))
    if include_negatives:
        neg_list = _translate_items(parsed_json.get("negativas"), PT_TO_EN_NEGATIVE)
        if neg_list:
            parts.append(f"strictly avoiding sounding {', '.join(neg_list)}")
    return truncate_voice_profile_prompt(", ".join(parts) + "."), inferred_gender, inferred_age
