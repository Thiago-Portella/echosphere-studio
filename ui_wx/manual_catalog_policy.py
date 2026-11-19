# Role: policy
"""Política pura de normalização, busca ranqueada e formatação do Manual Interativo."""

from __future__ import annotations

from typing import List, Tuple
import unicodedata

from ui_wx.manual_topics_extra import HOWTO_TOPICS_PART2
from ui_wx.manual_topics_howto import HOWTO_TOPICS, MANUAL_CATEGORIES, ManualTopic
from ui_wx.manual_topics_panels import PANEL_REFERENCE_TOPICS

MANUAL_TOPICS: Tuple[ManualTopic, ...] = HOWTO_TOPICS + HOWTO_TOPICS_PART2 + PANEL_REFERENCE_TOPICS


def normalize_manual_query(text: str) -> str:
    """Normaliza texto removendo acentos (NFKD), colapsando espaços e convertendo para minúsculas."""
    nfkd = unicodedata.normalize("NFKD", text or "")
    plain = "".join(c for c in nfkd if not unicodedata.combining(c))
    return " ".join(plain.lower().split())


def _score_topic(topic: ManualTopic, terms: List[str]) -> int:
    title_n = normalize_manual_query(topic.title)
    short_n = normalize_manual_query(topic.shortcut_summary)
    keys_n = normalize_manual_query(topic.keywords)
    cmd_n = normalize_manual_query(topic.example_command)
    body_n = normalize_manual_query(f"{topic.steps_spoken} {topic.details_text}")
    haystack = f"{title_n} {short_n} {keys_n} {cmd_n} {body_n}"

    if not all(term in haystack for term in terms):
        return 0

    score = 0
    for term in terms:
        if term in title_n:
            score += 12
        if term in short_n or term in cmd_n:
            score += 8
        if term in keys_n:
            score += 5
        if term in body_n:
            score += 2
    return score


def search_manual_topics(query: str = "", category: str = "ALL") -> List[ManualTopic]:
    """Filtra tópicos por categoria e consulta normalizada NFKD ordenada por relevância."""
    cat_code = (category or "ALL").strip().upper()
    candidates = [
        topic
        for topic in MANUAL_TOPICS
        if cat_code == "ALL" or topic.category.upper() == cat_code
    ]

    norm_q = normalize_manual_query(query)
    if not norm_q:
        return candidates

    raw_terms = [t for t in norm_q.split() if len(t) >= 2 or t.isdigit()]
    terms = raw_terms or [norm_q]

    scored: List[Tuple[int, int, ManualTopic]] = []
    for idx, topic in enumerate(candidates):
        sc = _score_topic(topic, terms)
        if sc > 0:
            scored.append((-sc, idx, topic))

    scored.sort(key=lambda item: (item[0], item[1]))
    return [item[2] for item in scored]


def format_topic_for_speech(topic: ManualTopic, index: int, total: int) -> str:
    """Formata anúncio objetivo de navegação para o leitor de telas NVDA."""
    pos = f"{index + 1} de {total}: " if total > 0 else ""
    return f"{pos}{topic.title}. Atalho: {topic.shortcut_summary}."


def format_topic_full_explanation(topic: ManualTopic) -> str:
    """Formata explicação completa falada sob demanda (Enter / Ouvir Explicação)."""
    cmd_note = f" Exemplo de comando: {topic.example_command}." if topic.example_command else ""
    return f"{topic.title}. Atalhos: {topic.shortcut_summary}. {topic.steps_spoken}{cmd_note}"
