# Role: policy
"""Políticas puras de ordenação, carimbo de data de salvamento e estado de favorito para o Catálogo de Vozes."""
from __future__ import annotations

import unicodedata
from typing import Any, Dict, List, Set

MY_VOICE_SORT_OPTIONS: List[Dict[str, str]] = [
    {"id": "recent", "label": "Salvas Mais Recentemente Primeiro"},
    {"id": "favorites", "label": "Favoritas / Salvas na Conta Primeiro"},
    {"id": "default", "label": "Padrão (Minhas Criadas -> Oficiais -> Pro)"},
    {"id": "name_asc", "label": "Ordem Alfabética (A–Z)"},
]

COMMUNITY_VOICE_SORT_OPTIONS: List[Dict[str, str]] = [
    {"id": "recent", "label": "Mais Recentes na Comunidade", "api_sort": "created_date"},
    {"id": "popular", "label": "Mais Populares (Mais Clonadas)", "api_sort": "cloned_by_count"},
    {"id": "trending", "label": "Em Alta na Semana (Trending)", "api_sort": "trending"},
    {"id": "name_asc", "label": "Ordem Alfabética (A–Z)", "api_sort": "created_date"},
]

GENDER_FILTERS: List[Dict[str, str]] = [
    {"id": "", "label": "Todos os Gêneros"},
    {"id": "Feminino", "label": "Vozes Femininas"},
    {"id": "Masculino", "label": "Vozes Masculinas"},
    {"id": "Neutro", "label": "Vozes Neutras"},
]

AGE_FILTERS: List[Dict[str, str]] = [
    {"id": "", "label": "Todas as Idades"},
    {"id": "Jovem", "label": "Jovem"},
    {"id": "Adulto", "label": "Adulto / Meia-idade"},
    {"id": "Idoso", "label": "Idoso / Madura"},
]

LANGUAGE_FILTERS: List[Dict[str, str]] = [
    {"id": "pt", "label": "Português (Brasil)"},
    {"id": "all", "label": "Todos os Idiomas"},
    {"id": "en", "label": "Inglês"},
    {"id": "es", "label": "Espanhol"},
]

CATEGORY_FILTERS: List[Dict[str, str]] = [
    {"id": "", "label": "Todas as Origens"},
    {"id": "favorites", "label": "Apenas Minhas Favoritas / Salvas"},
    {"id": "api_free", "label": "Liberadas na API Gratuita (Minhas + Oficiais)"},
    {"id": "generated", "label": "Minhas Vozes Criadas / Clonadas"},
    {"id": "premade", "label": "Vozes Oficiais ElevenLabs"},
    {"id": "professional", "label": "Biblioteca Pro (Requer Plano Pago na API)"},
]

COMMUNITY_CATEGORY_FILTERS: List[Dict[str, str]] = [
    {"id": "", "label": "Todos os Estilos"},
    {"id": "narrative", "label": "Narração & Audiolivros"},
    {"id": "characters", "label": "Personagens & Fantasia"},
    {"id": "conversational", "label": "Conversacional & Podcast"},
    {"id": "news", "label": "Notícias & Informativo"},
]


def normalize_sort_key_text(text: str) -> str:
    """Remove acentos e normaliza texto para ordenação alfabética consistente em português."""
    if not text:
        return ""
    norm = unicodedata.normalize("NFKD", str(text))
    return "".join(c for c in norm if not unicodedata.combining(c)).strip().lower()


def extract_voice_saved_timestamp(
    raw_voice: Dict[str, Any],
    local_favorites_map: Dict[str, int],
) -> int:
    """
    Calcula o carimbo Unix (segundos) em que a voz foi salva/criada/favoritada na conta:
    prioriza o maior valor entre `local_favorites_map[voice_id]`, `favorited_at_unix`,
    `sharing.date_unix` e `created_at_unix`.
    """
    vid = str(raw_voice.get("voice_id") or "").strip()
    local_ts = int(local_favorites_map.get(vid, 0) or 0)
    fav_ts = int(raw_voice.get("favorited_at_unix") or 0)
    created_ts = int(raw_voice.get("created_at_unix") or 0)
    sharing = raw_voice.get("sharing")
    sharing_ts = 0
    orig_id = ""
    if isinstance(sharing, dict):
        sharing_ts = int(sharing.get("date_unix") or 0)
        orig_id = str(sharing.get("original_voice_id") or "").strip()
    orig_local_ts = int(local_favorites_map.get(orig_id, 0) or 0) if orig_id else 0
    return max(local_ts, orig_local_ts, fav_ts, sharing_ts, created_ts, 0)


def is_voice_favorited(
    raw_voice: Dict[str, Any],
    local_favorites_map: Dict[str, int],
    local_unfavorited_ids: Set[str],
) -> bool:
    """
    Determina se uma voz é considerada favorita / salva pelo usuário na conta:
    - Se estiver explicitamente em `local_unfavorited_ids`, retorna False.
    - Se estiver em `local_favorites_map`, retorna True.
    - Caso contrário, verifica se na API da ElevenLabs ela foi marcada como `is_bookmarked`,
      possui `favorited_at_unix`, foi copiada da biblioteca (`sharing.status == 'copied'`)
      ou é uma voz autoral/comunitária salva na conta (`category` em `generated`, `cloned`, `community`, `professional` com timestamp).
    """
    vid = str(raw_voice.get("voice_id") or "").strip()
    sharing = raw_voice.get("sharing")
    orig_id = str(sharing.get("original_voice_id") or "").strip() if isinstance(sharing, dict) else ""

    if vid in local_unfavorited_ids or (orig_id and orig_id in local_unfavorited_ids):
        return False
    if vid in local_favorites_map or (orig_id and orig_id in local_favorites_map):
        return True
    if bool(raw_voice.get("is_bookmarked")) or bool(raw_voice.get("favorited_at_unix")):
        return True
    if isinstance(sharing, dict) and str(sharing.get("status") or "").lower() == "copied":
        return True
    cat = str(raw_voice.get("category") or "").strip().lower()
    if cat in ("generated", "cloned", "community"):
        return True
    if cat == "professional" and int(raw_voice.get("created_at_unix") or raw_voice.get("saved_at_unix") or 0) > 0:
        return True
    return False


def can_delete_voice_from_account(voice_entry: Dict[str, Any]) -> bool:
    """
    Indica se a voz pode ser removida da conta ElevenLabs (`DELETE /v1/voices/{voice_id}`):
    vozes oficiais padrão (`premade`) pertencem à plataforma e só podem ser desfavoritadas localmente;
    vozes salvas da comunidade (`professional`, `community`) ou criadas/clonadas (`generated`, `cloned`) podem ser removidas da conta.
    """
    cat = str(voice_entry.get("category") or "").strip().lower()
    return cat != "premade"


def category_default_rank(voice_entry: Dict[str, Any], curated_ids: Set[str]) -> int:
    """Ordem clássica por categoria: 0=Criadas/Comunidade, 1=Curadas, 2=Oficiais premade, 3=Biblioteca Pro."""
    vid = str(voice_entry.get("voice_id") or "")
    cat = str(voice_entry.get("category") or "premade").strip().lower()
    if cat in ("generated", "cloned", "community"):
        return 0
    if vid in curated_ids:
        return 1
    if cat == "premade":
        return 2
    return 3


def sort_my_voices(
    voices: List[Dict[str, Any]],
    sort_by: str = "recent",
    curated_ids: Set[str] | None = None,
) -> List[Dict[str, Any]]:
    """
    Ordena a lista da aba `Minhas Vozes Salvas` segundo o modo escolhido:
    - `recent` (Padrão): maior `saved_at_unix` primeiro; em caso de empate (ex.: vozes sem timestamp),
      mantém favoritas primeiro e depois a ordem clássica por categoria e nome.
    - `favorites`: todas as vozes marcadas com `is_favorited=True` primeiro (ordenadas pelas mais recentes),
      seguidas das demais.
    - `default`: ordem por categoria (`generated` -> `curated` -> `premade` -> `professional`).
    - `name_asc`: ordem alfabética crescente (`A–Z`) pelo nome limpo da voz.
    """
    mode = (sort_by or "recent").strip().lower()
    c_ids = curated_ids or set()
    indexed = list(enumerate(voices))

    if mode == "name_asc":
        indexed.sort(
            key=lambda pair: (
                normalize_sort_key_text(pair[1].get("voice_name") or pair[1].get("name") or ""),
                pair[0],
            )
        )
    elif mode == "favorites":
        indexed.sort(
            key=lambda pair: (
                0 if pair[1].get("is_favorited") else 1,
                -int(pair[1].get("saved_at_unix") or 0),
                category_default_rank(pair[1], c_ids),
                normalize_sort_key_text(pair[1].get("voice_name") or ""),
                pair[0],
            )
        )
    elif mode == "default":
        indexed.sort(
            key=lambda pair: (
                category_default_rank(pair[1], c_ids),
                pair[0],
            )
        )
    else:
        # "recent": vozes com carimbo de data real mais recente primeiro
        indexed.sort(
            key=lambda pair: (
                0 if int(pair[1].get("saved_at_unix") or 0) > 0 else (1 if pair[1].get("is_favorited") else 2),
                -int(pair[1].get("saved_at_unix") or 0),
                0 if pair[1].get("is_favorited") else 1,
                category_default_rank(pair[1], c_ids),
                pair[0],
            )
        )
    return [item for _, item in indexed]


def sort_community_voices(
    voices: List[Dict[str, Any]],
    sort_by: str = "recent",
) -> List[Dict[str, Any]]:
    """
    Ordena localmente um lote de vozes da `Biblioteca da Comunidade`:
    - `recent`: maior `date_unix` / `saved_at_unix` primeiro.
    - `popular`: maior `cloned_by_count` primeiro.
    - `trending`: preserva a ordem de relevância/trending da API ou desempata por `usage_character_count_7d` / `cloned_by_count`.
    - `name_asc`: ordem alfabética crescente (`A–Z`) pelo nome da voz.
    """
    mode = (sort_by or "recent").strip().lower()
    indexed = list(enumerate(voices))

    if mode == "name_asc":
        indexed.sort(
            key=lambda pair: (
                normalize_sort_key_text(pair[1].get("name") or pair[1].get("voice_name") or ""),
                pair[0],
            )
        )
    elif mode == "popular":
        indexed.sort(
            key=lambda pair: (
                -int(pair[1].get("cloned_by_count") or 0),
                -int(pair[1].get("date_unix") or 0),
                pair[0],
            )
        )
    elif mode == "trending":
        indexed.sort(
            key=lambda pair: (
                -int(pair[1].get("usage_character_count_7d") or 0),
                pair[0],
            )
        )
    else:
        has_any_date = any(int(v.get("date_unix") or 0) > 0 for v in voices)
        if has_any_date:
            indexed.sort(
                key=lambda pair: (
                    -int(pair[1].get("date_unix") or 0),
                    pair[0],
                )
            )
    return [item for _, item in indexed]
