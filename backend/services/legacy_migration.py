# Role: policy
"""
Migração de campos legados de projetos `.echo.json`.

A antiga ciclagem de "dramaturgia" (`DialogueLine.emotion_cue`) foi substituída por
tags de instrução/áudio escritas diretamente no texto da fala (ex.: `[whispers]`, `[sad]`),
interpretadas nativamente pelos modelos Eleven v4. Este módulo converte falas legadas
para o novo formato de forma pura (sem efeitos colaterais além do próprio dicionário).
"""
from __future__ import annotations

from typing import Any, Dict

# Mapeamento das antigas emoções (IDs em português) para Audio Tags em inglês
LEGACY_EMOTION_TO_AUDIO_TAG: Dict[str, str] = {
    "SUSSURRANDO": "whispers",
    "URGENTE": "urgent",
    "ASSUSTADO": "scared",
    "IRONICO": "sarcastic",
    "EPICO": "epic",
    "MELANCOLICO": "sad",
    "SOLENE": "solemn",
}


def legacy_emotion_to_tag(emotion_id: str) -> str:
    """Converte um ID legado de emoção em uma Audio Tag (sem colchetes)."""
    key = str(emotion_id or "").strip().upper()
    return LEGACY_EMOTION_TO_AUDIO_TAG.get(key, key.lower())


def migrate_legacy_emotion_in_line_dict(data: Any) -> Any:
    """
    Se o dicionário de uma DialogueLine trouxer `emotion_cue` diferente de NEUTRO,
    prefixa `[tag] ` no texto (somente se o texto ainda não começar com uma tag `[`),
    zera `emotion_cue` para "NEUTRO" e limpa `stability_override` / `style_override`
    (que eram preenchidos pelos presets da antiga ciclagem).
    """
    if not isinstance(data, dict):
        return data
    emo = data.get("emotion_cue")
    if emo in (None, "") or str(emo).strip().upper() in ("", "NEUTRO"):
        return data
    tag = legacy_emotion_to_tag(str(emo))
    text = data.get("text")
    if isinstance(text, str) and tag:
        if not text.strip().startswith("["):
            data["text"] = f"[{tag}] {text.strip()}" if text.strip() else f"[{tag}]"
    data["emotion_cue"] = "NEUTRO"
    data["stability_override"] = None
    data["style_override"] = None
    return data
