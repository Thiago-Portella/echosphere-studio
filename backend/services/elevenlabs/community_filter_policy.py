# Role: policy
"""Políticas puras de normalização, inferência de perfil, filtragem e favoritos da comunidade."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Dict, List, Set

from backend.services.voice_catalog_policy import COMMUNITY_VOICE_SORT_OPTIONS, sort_community_voices

USE_CASE_MAP: Dict[str, str] = {
    "narrative": "narrative_story",
    "characters": "characters_animation",
    "conversational": "conversational",
    "news": "informative_educational",
}

_YOUNG_PROFILE_TOKENS: Set[str] = {
    "cria", "crian", "crianc", "crianca", "criancas",
    "infan", "infant", "infanti", "infantil",
    "menin", "menina", "meninas", "menino", "meninos",
    "garot", "garota", "garotas", "garoto", "garotos",
    "jove", "jovem", "jovens",
}
_OLD_PROFILE_TOKENS: Set[str] = {"idos", "idoso", "idosa", "idosos", "anci", "anciao", "ancia"}
_PROFILE_TOKENS: Set[str] = _YOUNG_PROFILE_TOKENS | _OLD_PROFILE_TOKENS | {
    "feminino", "feminina", "mulher", "masculino", "masculina", "homem", "voz", "de", "para",
}
_FEMALE_HINT_TOKENS: Set[str] = {
    "menina", "meninas", "garota", "garotas", "feminino", "feminina", "mulher", "idosa", "ancia",
}
_MALE_HINT_TOKENS: Set[str] = {
    "menino", "meninos", "garoto", "garotos", "masculino", "masculina", "homem", "idoso", "anciao",
}


def normalize_community_text(text: str) -> str:
    """Remove diacríticos e normaliza texto de filtro da biblioteca comunitária."""
    nfkd = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(c for c in nfkd if not unicodedata.combining(c)).lower().strip()


@dataclass(frozen=True)
class CommunityQueryCriteria:
    """Critérios normalizados e inferência de perfil para busca comunitária."""

    search_clean: str
    norm_query: str
    query_tokens: List[str]
    norm_gender: str
    norm_age: str
    norm_accent: str
    norm_language: str
    norm_category: str
    sort_mode: str
    api_sort: str
    inferred_api_age: str
    inferred_api_gender: str
    is_pure_profile_query: bool


def parse_community_query(
    search: str = "",
    gender: str = "",
    age: str = "",
    accent: str = "",
    language: str = "",
    category: str = "",
    sort_by: str = "recent",
) -> CommunityQueryCriteria:
    """Normaliza filtros em português e infere parâmetros de idade/gênero para a API."""
    search_clean = (search or "").strip()
    norm_query = normalize_community_text(search_clean)
    norm_gender = normalize_community_text(gender)
    if norm_gender in ("masculino", "male", "homem"):
        norm_gender = "male"
    elif norm_gender in ("feminino", "female", "mulher"):
        norm_gender = "female"

    norm_age = normalize_community_text(age)
    if norm_age in ("jovem", "young", "crianca", "infantil"):
        norm_age = "young"
    elif norm_age in ("idoso", "idosa", "anciao", "ancia", "old"):
        norm_age = "old"
    elif norm_age in ("adulto", "adulta", "middle_aged", "middle aged"):
        norm_age = "middle_aged"

    sort_mode = (sort_by or "recent").strip().lower()
    api_sort_map = {opt["id"]: opt.get("api_sort", "created_date") for opt in COMMUNITY_VOICE_SORT_OPTIONS}
    api_sort = api_sort_map.get(sort_mode, "created_date")

    query_tokens = [t for t in re.split(r"\s+", norm_query) if t]
    inferred_api_age = norm_age
    inferred_api_gender = norm_gender
    if not inferred_api_age:
        if any(t in _YOUNG_PROFILE_TOKENS for t in query_tokens):
            inferred_api_age = "young"
        elif any(t in _OLD_PROFILE_TOKENS for t in query_tokens):
            inferred_api_age = "old"
    if not inferred_api_gender:
        if any(t in _FEMALE_HINT_TOKENS for t in query_tokens):
            inferred_api_gender = "female"
        elif any(t in _MALE_HINT_TOKENS for t in query_tokens):
            inferred_api_gender = "male"

    return CommunityQueryCriteria(
        search_clean=search_clean,
        norm_query=norm_query,
        query_tokens=query_tokens,
        norm_gender=norm_gender,
        norm_age=norm_age,
        norm_accent=normalize_community_text(accent),
        norm_language=normalize_community_text(language),
        norm_category=normalize_community_text(category),
        sort_mode=sort_mode,
        api_sort=api_sort,
        inferred_api_age=inferred_api_age,
        inferred_api_gender=inferred_api_gender,
        is_pure_profile_query=bool(query_tokens) and all(t in _PROFILE_TOKENS for t in query_tokens),
    )


def filter_curated_community_voices(
    catalog: List[Dict[str, Any]],
    criteria: CommunityQueryCriteria,
    page: int,
    page_size: int,
) -> tuple[List[Dict[str, Any]], int, bool]:
    """Filtra, ordena e pagina o catálogo curado local de vozes da comunidade."""
    filtered: List[Dict[str, Any]] = []
    for item in catalog:
        item_age_norm = normalize_community_text(item.get("age", ""))
        item_gender_norm = normalize_community_text(item.get("gender", ""))
        age_synonyms = ""
        if item_age_norm == "young":
            age_synonyms = "jovem crianca infantil menina menino garota garoto"
        elif item_age_norm == "old":
            age_synonyms = "idoso idosa anciao ancia"
        elif "middle" in item_age_norm:
            age_synonyms = "adulto adulta"
        gender_synonyms = "feminino feminina mulher" if item_gender_norm == "female" else "masculino masculina homem"

        if criteria.norm_query:
            searchable = (
                f"{normalize_community_text(item['name'])} {normalize_community_text(item.get('description', ''))} "
                f"{normalize_community_text(item.get('accent', ''))} {age_synonyms} {gender_synonyms}"
            )
            if criteria.norm_query not in searchable and not all(t in searchable for t in criteria.query_tokens):
                continue
        if criteria.norm_gender and criteria.norm_gender != item_gender_norm:
            continue
        if criteria.norm_age and criteria.norm_age not in item_age_norm:
            continue
        if criteria.norm_accent and criteria.norm_accent not in normalize_community_text(item.get("accent", "")):
            continue
        if criteria.norm_language and criteria.norm_language != "all":
            if criteria.norm_language not in normalize_community_text(item.get("language", "")):
                continue
        if criteria.norm_category:
            mapped_uc = USE_CASE_MAP.get(criteria.norm_category, criteria.norm_category)
            item_cat = normalize_community_text(item.get("category", ""))
            item_uc = normalize_community_text(item.get("use_case", ""))
            if (
                criteria.norm_category not in item_cat
                and mapped_uc not in item_uc
                and criteria.norm_category not in item_uc
            ):
                continue
        filtered.append(dict(item))

    filtered = sort_community_voices(filtered, sort_by=criteria.sort_mode)
    total_count = len(filtered)
    start_idx = max(0, page) * page_size
    end_idx = start_idx + page_size
    return filtered[start_idx:end_idx], total_count, end_idx < total_count


def apply_community_favorite_flags(
    items: List[Dict[str, Any]],
    account_favorited_ids: Set[str],
    local_favorites: Set[str] | Dict[str, Any],
    local_unfavorited: Set[str],
) -> None:
    """Atualiza `is_favorited` em memória considerando conta, favoritos locais e remoção."""
    for it in items:
        vid_c = str(it.get("voice_id") or "")
        if vid_c in local_unfavorited:
            it["is_favorited"] = False
        else:
            it["is_favorited"] = bool(
                vid_c in local_favorites
                or vid_c in account_favorited_ids
                or it.get("is_added_by_user")
                or it.get("is_bookmarked")
            )
