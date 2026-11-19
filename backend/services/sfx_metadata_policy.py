# Role: policy
"""Políticas puras de metadados semânticos e alocação determinística de IDs do SfxLibrarianService."""

from __future__ import annotations

import hashlib
import unicodedata
from typing import Any, Dict, List, Mapping, Set, Tuple

SEMANTIC_TAGS_MAP: Dict[str, List[str]] = {
    "door": ["porta", "rangido", "madeira", "terror", "suspense", "abertura"],
    "creak": ["rangido", "velho", "madeira", "tensao", "step"],
    "heavy": ["pesado", "grande", "forte", "grave", "impacto"],
    "footstep": ["passo", "passos", "andar", "caminhada", "piso", "pe"],
    "rain": ["chuva", "agua", "tempestade", "pingo", "clima", "ambiente"],
    "thunder": ["trovao", "raio", "relampago", "tempestade", "estrondo"],
    "drone": ["atmosfera", "clima", "tensao", "zumbido", "fundo", "suspense"],
    "ambience": ["ambiente", "fundo", "atmosfera", "cena", "som ambiente"],
    "music": ["musica", "trilha", "melodia", "piano", "tema", "harmonia"],
    "piano": ["piano", "tecla", "melodia", "triste", "drama", "musica"],
    "scream": ["grito", "berro", "susto", "panico", "horror", "terror"],
    "knife": ["faca", "lamina", "espada", "corte", "metal"],
    "gun": ["tiro", "arma", "disparo", "pistola", "acao"],
    "wind": ["vento", "ventania", "uivo", "brisa", "ar"],
    "fire": ["fogo", "fogueira", "chama", "incendio", "lareira"],
    "clock": ["relogio", "tique-taque", "tempo", "alarme"],
    "glass": ["vidro", "quebra", "estilhaco", "copo", "janela"],
    "car": ["carro", "motor", "veiculo", "buzina", "freio"],
    "heart": ["coracao", "batimento", "pulso", "medo"],
}

SUPPORTED_AUDIO_EXTS: Set[str] = {".wav", ".mp3", ".ogg", ".flac", ".aiff", ".aif", ".m4a"}


def _strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch)).lower()


def _infer_category_and_tags(stem: str, parent_hint: str = "") -> Tuple[str, str]:
    tokens = _strip_accents(stem.replace("_", " ").replace("-", " ")).split()
    if parent_hint:
        tokens.extend(_strip_accents(parent_hint).split())
    tags = set(tokens)
    for en_key, pt_syns in SEMANTIC_TAGS_MAP.items():
        if en_key in tokens or any(pt in tokens for pt in pt_syns):
            tags.add(en_key)
            tags.update(pt_syns)
    lower = _strip_accents(stem + " " + parent_hint)
    if any(w in lower for w in ("ambience", "ambiente", "rain", "wind", "drone", "city", "forest")):
        category = "Ambiente"
    elif any(w in lower for w in ("music", "musica", "piano", "score", "theme", "trilha")):
        category = "Música"
    else:
        category = "Efeitos"
    return category, " ".join(sorted(tags))


def compute_sfx_id(
    stem: str,
    resolved_path: str,
    existing_by_path: Mapping[str, Dict[str, Any]],
    existing_by_id: Mapping[str, Dict[str, Any]],
    *,
    force_disambiguate: bool = False,
) -> str:
    """Aloca ID estável `sfx-<stem>` para nomes únicos e desambigua colisões por hash determinístico do caminho."""
    existing_item = existing_by_path.get(resolved_path)
    if existing_item and existing_item.get("id"):
        return str(existing_item["id"])

    base_id = f"sfx-{stem.lower()}"
    holder = existing_by_id.get(base_id)
    has_holder_collision = holder is not None and str(holder.get("file_path") or "") != resolved_path
    if not force_disambiguate and not has_holder_collision:
        return base_id

    norm_key = resolved_path.replace("\\", "/").lower()
    digest = hashlib.sha1(norm_key.encode("utf-8")).hexdigest()[:8]
    candidate = f"{base_id}-{digest}"
    suffix = 2
    while candidate in existing_by_id and str(existing_by_id[candidate].get("file_path") or "") != resolved_path:
        candidate = f"{base_id}-{digest}-{suffix}"
        suffix += 1
    return candidate


def rank_sfx_items(items: List[Dict[str, Any]], query: str = "", limit: int = 50) -> List[Dict[str, Any]]:
    """Ordena e filtra itens SFX em memória por correspondência de tokens normalizados."""
    q_norm = _strip_accents((query or "").strip())
    if not q_norm:
        ordered = sorted(items, key=lambda item: (item["name"].lower(), item["id"]))
        return [dict(it) for it in ordered[:limit]]
    tokens = [t.rstrip("*") for t in q_norm.replace('"', "").replace("'", "").split() if t.strip("*")]
    if not tokens:
        return []
    scored: List[Tuple[int, Dict[str, Any]]] = []
    for item in items:
        hay_name = _strip_accents(item["name"])
        hay_all = _strip_accents(f"{item['name']} {item['category']} {item['tags']}")
        if all(tok in hay_all for tok in tokens):
            score = 2 if all(tok in hay_name for tok in tokens) else 1
            scored.append((score, item))
    scored.sort(key=lambda pair: (-pair[0], pair[1]["name"].lower(), pair[1]["id"]))
    return [dict(pair[1]) for pair in scored[:limit]]
