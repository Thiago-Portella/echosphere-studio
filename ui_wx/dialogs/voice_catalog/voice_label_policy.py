# Role: policy
"""Políticas puras de formatação de rótulos e normalização de amostra do Catálogo de Vozes."""

from __future__ import annotations

from ui_wx.dialogs.voice_catalog.catalog_defaults import DEFAULT_DESIGN_SAMPLE_TEXT


def ensure_min_design_sample_length(raw: str) -> str:
    base = (raw or "").strip() or DEFAULT_DESIGN_SAMPLE_TEXT
    if len(base) >= 110:
        return base[:950]
    padding = (
        " As palavras ecoaram suavemente pelo ambiente enquanto todos ouviam com atenção "
        "cada detalhe daquela conversa tão importante para a nossa história."
    )
    return f"{base}{padding}"[:950]


def _format_gender_pt(raw_gender: str) -> str:
    g = (raw_gender or "").strip().lower()
    if g in ("female", "feminino", "feminina", "mulher"):
        return "Feminino"
    if g in ("male", "masculino", "masculina", "homem"):
        return "Masculino"
    if g in ("neutral", "neutro", "neutra"):
        return "Neutro"
    return raw_gender.strip() or "Voz"


def _format_age_pt(raw_age: str) -> str:
    a = (raw_age or "").strip().lower()
    if a in ("young", "jovem"):
        return "Jovem"
    if a in ("middle_aged", "middle aged", "middle-aged"):
        return "Meia-idade"
    if a in ("old", "idoso", "idosa", "senior", "elderly"):
        return "Idoso"
    if a in ("mature", "maduro", "madura"):
        return "Maduro"
    return raw_age.strip() or "Adulto"


def _format_origin_short_pt(category_raw: str) -> str:
    c = (category_raw or "").strip().lower()
    if c in ("generated", "cloned"):
        return "Minha Voz"
    if c == "premade":
        return "Oficial"
    if c == "professional":
        return "Biblioteca Pro"
    if c == "community":
        return "Comunidade"
    return category_raw.strip() or "Catálogo"
