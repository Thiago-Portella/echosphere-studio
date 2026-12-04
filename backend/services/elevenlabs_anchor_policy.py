# Role: policy
"""Política pura de preservação de âncoras SFX e realocação proporcional de tokens."""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Sequence, Set, Tuple

from backend.models.project import DialogueLine, ProjectModel, Scene, WordToken


def _iter_target_scenes(scene: Scene, project: Optional[ProjectModel]) -> List[Scene]:
    if project is None:
        return [scene]
    scenes = [sc for act in (getattr(project, "acts", None) or []) for sc in (getattr(act, "scenes", None) or [])]
    return scenes or [scene]


def _norm_word(txt: str) -> str:
    return re.sub(r"[^\w]", "", (txt or "").lower())


def _rel_pos(idx: int, total: int) -> float:
    return float(idx) / float(total - 1) if total > 1 else 0.0


def collect_scene_anchored_word_ids(scene: Scene, project: Optional[ProjectModel] = None) -> Set[str]:
    """Coleta todos os IDs de palavras ancoradas em eventos e keyframes de automação."""
    anchored_ids: Set[str] = set()
    for sc in _iter_target_scenes(scene, project):
        for ev in getattr(sc, "scene_events", None) or []:
            if ev.anchor_word_id:
                anchored_ids.add(ev.anchor_word_id)
            if getattr(ev, "end_anchor_word_id", None):
                anchored_ids.add(ev.end_anchor_word_id)
            for kf in getattr(ev, "automation_keyframes", None) or []:
                if getattr(kf, "anchor_word_id", None):
                    anchored_ids.add(kf.anchor_word_id)
    return anchored_ids


def _pick_closest_indices(
    candidates: Sequence[int],
    cand_total: int,
    targets: Sequence[int],
    targ_total: int,
    limit: int,
) -> List[int]:
    """Seleciona até `limit` índices de `candidates` mais próximos em posição relativa de `targets`."""
    remaining = list(candidates)
    chosen: List[int] = []
    for t_idx in targets:
        if len(chosen) >= limit or not remaining:
            break
        t_rel = _rel_pos(t_idx, targ_total)
        best = min(remaining, key=lambda c: (abs(_rel_pos(c, cand_total) - t_rel), c))
        chosen.append(best)
        remaining.remove(best)
    return chosen


def match_word_ids_prioritizing_anchors(
    old_words: Sequence[WordToken],
    new_texts: Sequence[str],
    anchored_ids: Set[str],
    id_prefix: str,
) -> List[str]:
    """Casa novos tokens com `old_words` priorizando explicitamente `old_w.id in anchored_ids`."""
    n_old, n_new = len(old_words), len(new_texts)
    matched_by_new: Dict[int, str] = {}
    used_old: Set[int] = set()

    old_by_norm: Dict[str, List[int]] = {}
    for oi, ow in enumerate(old_words):
        key = _norm_word(ow.text)
        if key:
            old_by_norm.setdefault(key, []).append(oi)

    new_by_norm: Dict[str, List[int]] = {}
    for ni, n_txt in enumerate(new_texts):
        key = _norm_word(n_txt)
        if key:
            new_by_norm.setdefault(key, []).append(ni)

    for key, new_idxs in new_by_norm.items():
        old_idxs = old_by_norm.get(key)
        if not old_idxs:
            continue
        if len(old_idxs) == len(new_idxs):
            pairs = list(zip(old_idxs, new_idxs))
        elif len(new_idxs) < len(old_idxs):
            old_anch = [o for o in old_idxs if old_words[o].id in anchored_ids]
            old_plain = [o for o in old_idxs if old_words[o].id not in anchored_ids]
            if len(old_anch) >= len(new_idxs):
                chosen_old = _pick_closest_indices(old_anch, n_old, new_idxs, n_new, len(new_idxs))
            else:
                chosen_old = list(old_anch)
                need = len(new_idxs) - len(chosen_old)
                if need > 0 and old_plain:
                    chosen_old.extend(_pick_closest_indices(old_plain, n_old, new_idxs, n_new, need))
            pairs = list(zip(sorted(chosen_old), new_idxs))
        else:
            old_anch = [o for o in old_idxs if old_words[o].id in anchored_ids]
            old_plain = [o for o in old_idxs if old_words[o].id not in anchored_ids]
            avail_new = list(new_idxs)
            chosen_new: List[int] = []
            for o_idx in old_anch + old_plain:
                if not avail_new:
                    break
                o_rel = _rel_pos(o_idx, n_old)
                best_n = min(avail_new, key=lambda ni: (abs(_rel_pos(ni, n_new) - o_rel), ni))
                chosen_new.append(best_n)
                avail_new.remove(best_n)
            pairs = list(zip(old_idxs, sorted(chosen_new)))

        for oi, ni in pairs:
            matched_by_new[ni] = old_words[oi].id
            used_old.add(oi)

    for ni in range(n_new):
        if ni not in matched_by_new and ni < n_old and ni not in used_old:
            cand = old_words[ni]
            if cand.id in anchored_ids or n_new == n_old:
                matched_by_new[ni] = cand.id
                used_old.add(ni)

    used_ids: Set[str] = set(matched_by_new.values())
    result_ids: List[str] = []
    for idx in range(n_new):
        assigned = matched_by_new.get(idx)
        if not assigned:
            base = f"{id_prefix}{idx + 1}"
            cand_id = base
            bump = 1
            while cand_id in used_ids:
                bump += 1
                cand_id = f"{base}-{bump}"
            assigned = cand_id
            used_ids.add(assigned)
        result_ids.append(assigned)
    return result_ids


def relocate_lost_word_anchors(
    scene: Scene,
    old_words: Sequence[WordToken],
    new_tokens: Sequence[WordToken],
    anchored_ids: Optional[Set[str]] = None,
    fallback_start: Optional[str] = None,
    fallback_end: Optional[str] = None,
    project: Optional[ProjectModel] = None,
) -> None:
    """Realoca proporcionalmente âncoras e keyframes cujos WordToken IDs deixaram de existir."""
    new_ids = {tok.id for tok in new_tokens}
    lost_map: Dict[str, int] = {
        w.id: idx
        for idx, w in enumerate(old_words)
        if w.id not in new_ids and (anchored_ids is None or w.id in anchored_ids)
    }
    if not lost_map:
        return

    total_old = max(1, len(old_words))

    def _map_id(old_id: str, fallback: Optional[str]) -> Optional[str]:
        if new_tokens:
            old_idx = lost_map[old_id]
            new_idx = (
                min(len(new_tokens) - 1, round(old_idx * (len(new_tokens) - 1) / (total_old - 1)))
                if total_old > 1
                else 0
            )
            return new_tokens[new_idx].id
        return fallback

    for sc in _iter_target_scenes(scene, project):
        for ev in getattr(sc, "scene_events", None) or []:
            if ev.anchor_word_id in lost_map:
                mapped = _map_id(ev.anchor_word_id, fallback_start)
                if mapped:
                    ev.anchor_word_id = mapped
            if getattr(ev, "end_anchor_word_id", None) in lost_map:
                mapped_end = _map_id(str(ev.end_anchor_word_id), fallback_end)
                ev.end_anchor_word_id = mapped_end
                if not mapped_end:
                    ev.end_line_id = None
            kfs = list(getattr(ev, "automation_keyframes", None) or [])
            if kfs:
                updated_kfs = []
                for kf in kfs:
                    if kf.anchor_word_id in lost_map:
                        mapped_kf = _map_id(kf.anchor_word_id, fallback_start)
                        if mapped_kf:
                            updated_kfs.append(kf.model_copy(update={"anchor_word_id": mapped_kf}))
                    else:
                        updated_kfs.append(kf)
                ev.automation_keyframes = updated_kfs


def build_aligned_word_tokens(
    line_id: str,
    line_start_ms: int,
    old_words: Sequence[WordToken],
    word_timings_rel_ms: Sequence[Tuple[str, int, int]],
    anchored_ids: Set[str],
) -> List[WordToken]:
    """Constrói lista de `WordToken` preservando IDs ancorados sem mutar a fala nem a cena."""
    texts = [w_txt for w_txt, _, _ in word_timings_rel_ms]
    token_ids = match_word_ids_prioritizing_anchors(old_words, texts, anchored_ids, f"{line_id}-w-")
    return [
        WordToken(
            id=tok_id,
            text=w_txt,
            start_ms=line_start_ms + rel_s,
            end_ms=line_start_ms + rel_e,
            confidence=0.99,
            deleted=False,
        )
        for tok_id, (w_txt, rel_s, rel_e) in zip(token_ids, word_timings_rel_ms)
    ]


def apply_word_timings_preserving_anchors(
    scene: Scene,
    line: DialogueLine,
    word_timings_rel_ms: Sequence[Tuple[str, int, int]],
    project: Optional[ProjectModel] = None,
) -> List[WordToken]:
    """Atualiza `line.words` priorizando IDs ancorados e realoca proporcionalmente âncoras perdidas."""
    old_words = list(line.words)
    anchored_ids = collect_scene_anchored_word_ids(scene, project=project)
    new_tokens = build_aligned_word_tokens(line.id, line.start_ms, old_words, word_timings_rel_ms, anchored_ids)
    relocate_lost_word_anchors(scene, old_words, new_tokens, anchored_ids=anchored_ids, project=project)
    line.words = new_tokens
    return new_tokens
