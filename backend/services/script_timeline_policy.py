# Role: policy
"""Políticas puras de linha do tempo do Roteiro Vivo, limpeza de âncoras de eventos e classificação de Undo da paleta `/`."""

from __future__ import annotations

import unicodedata
from typing import List, Optional, Set, Tuple

from backend.models.project import AnchoredEvent, DialogueLine, ProjectModel, Scene, StemLayer

READONLY_CMD_ACTIONS = frozenset(
    {
        "READONLY",
        "INFO",
        "HELP",
        "OPEN_USER_MANUAL",
        "APP_VERSION",
        "LINE_COMMENT_READ",
        "PLUGINS_LISTED",
        "ELEVENLABS_QUOTA",
        "COMMUNITY_VOICES_SEARCHED",
        "VOICE_CATALOG_FILTER",
        "OPEN_VOICE_TRACKS",
        "PROJECT_LISTED",
        "PROJECT_BACKUPS_LISTED",
        "AUTOSAVE_STATUS",
        "PREFLIGHT_DONE",
        "BUG_FLAGGED",
        "VOICE_DESIGN_GENERATED",
        "VOICE_DESIGN_HELP",
        "EXPORTED",
        "ORPHAN_TAKES_PURGED",
    }
)

SELF_PERSISTED_CMD_ACTIONS = frozenset(
    {
        "PROJECT_OPENED",
        "PROJECT_SAVED",
        "PROJECT_CREATED",
        "PROJECT_BACKUP_RESTORED",
        "SCENE_CREATED",
        "SCENE_UPDATED",
        "SCENE_SPLIT",
        "SCENE_MERGED",
        "LEXICON_UPDATED",
        "PREROLL_UPDATED",
        "MASTER_UPDATED",
        "AUTO_LEVEL_DONE",
        "CHORUS_SPREAD_APPLIED",
        "PROJECT_CONSOLIDATED",
        "PLUGIN_ADDED",
        "PLUGIN_BYPASSED",
        "PLUGIN_REMOVED",
        "SPATIAL_PRESET_APPLIED",
        "AUTOSAVE_CONFIG",
    }
)


def compute_safe_ripple_reclaim_ms(
    project: ProjectModel,
    line_id: str,
    requested_reclaim_ms: int,
) -> int:
    """Limita o recuo de Pre-Roll para jamais invadir prev_ln.end_ms nem start_ms < 0."""
    if requested_reclaim_ms <= 0:
        return 0
    flat_lines = [ln for act in project.acts for sc in act.scenes for ln in sc.lines]
    idx = next((i for i, ln in enumerate(flat_lines) if ln.id == line_id), -1)
    if idx < 0:
        return 0
    prev_end = max(0, int(flat_lines[idx - 1].end_ms)) if idx > 0 else 0
    max_reclaim = max(0, int(flat_lines[idx].start_ms) - prev_end)
    return min(int(requested_reclaim_ms), max_reclaim)


def shift_line_timing(ln: DialogueLine, delta_ms: int) -> None:
    """Desloca timestamps da fala, palavras, faixas de voz (incluindo unaligned) e marcadores acústicos."""
    ln.start_ms = max(0, ln.start_ms + delta_ms)
    ln.end_ms = max(ln.start_ms + 200, ln.end_ms + delta_ms)
    shifted_ids: Set[int] = set()
    for w in ln.words:
        w.start_ms = max(0, w.start_ms + delta_ms)
        w.end_ms = max(w.start_ms + 40, w.end_ms + delta_ms)
        shifted_ids.add(id(w))
    for trk in ln.voice_tracks:
        for w in (*trk.words, *getattr(trk, "unaligned_words", ())):
            if id(w) in shifted_ids:
                continue
            w.start_ms = max(0, w.start_ms + delta_ms)
            w.end_ms = max(w.start_ms + 40, w.end_ms + delta_ms)
            shifted_ids.add(id(w))
    for mk in ln.acoustic_markers:
        mk.start_ms = max(0, mk.start_ms + delta_ms)
        mk.end_ms = max(mk.start_ms + 40, mk.end_ms + delta_ms)


def clear_dangling_event_refs(
    project: ProjectModel,
    removed_word_ids: Set[str],
    removed_line_ids: Set[str],
) -> None:
    """Limpa end_anchor_word_id, end_line_id e keyframes órfãos em todas as cenas do projeto."""
    for act in project.acts:
        for sc in act.scenes:
            for ev in sc.scene_events:
                end_w = getattr(ev, "end_anchor_word_id", None)
                end_l = getattr(ev, "end_line_id", None)
                if (
                    (end_w is not None and (end_w in removed_word_ids or end_w in removed_line_ids))
                    or (end_l is not None and end_l in removed_line_ids)
                ):
                    ev.end_anchor_word_id = None
                    ev.end_line_id = None
                if getattr(ev, "automation_keyframes", None):
                    ev.automation_keyframes = [
                        kf
                        for kf in ev.automation_keyframes
                        if kf.anchor_word_id not in removed_word_ids
                        and getattr(kf, "anchor_line_id", None) not in removed_line_ids
                    ]


def relocate_or_prune_events_for_deleted_line(
    del_sc: Scene,
    del_id: str,
    del_word_ids: Set[str],
) -> int:
    """Realoca AMBIENCE/MUSIC ancorados na fala removida na mesma cena e remove SFX pontuais, retornando pushed_ripple_ms a recuar."""
    reclaim_pushed_ms = 0
    if not del_sc.scene_events:
        return 0
    del_idx_in_sc = next((i for i, ln in enumerate(del_sc.lines) if ln.id == del_id), -1)
    relocate_word_id: Optional[str] = None
    relocated_forward = False
    for fwd_i in range(del_idx_in_sc + 1, len(del_sc.lines)):
        if del_sc.lines[fwd_i].words:
            relocate_word_id = del_sc.lines[fwd_i].words[0].id
            relocated_forward = True
            break
    if relocate_word_id is None:
        for back_i in range(del_idx_in_sc - 1, -1, -1):
            if del_sc.lines[back_i].words:
                relocate_word_id = del_sc.lines[back_i].words[0].id
                break
    kept_events: List[AnchoredEvent] = []
    for ev in del_sc.scene_events:
        if ev.anchor_word_id in del_word_ids or ev.anchor_word_id == del_id:
            if ev.layer in (StemLayer.AMBIENCE, StemLayer.MUSIC):
                ev.anchor_word_id = relocate_word_id
                if not relocated_forward:
                    pushed = int(getattr(ev, "pushed_ripple_ms", 0) or 0)
                    if pushed > 0:
                        reclaim_pushed_ms += pushed
                        ev.pushed_ripple_ms = 0
                kept_events.append(ev)
            else:
                pushed = int(getattr(ev, "pushed_ripple_ms", 0) or 0)
                if pushed > 0:
                    reclaim_pushed_ms += pushed
            continue
        kept_events.append(ev)
    del_sc.scene_events = kept_events
    return reclaim_pushed_ms


def normalize_command_for_undo(raw_command: str) -> str:
    """Normaliza comando da paleta em NFKD sem acentos, sem tags e em minúsculas."""
    import re as _re

    cleaned_tags = _re.sub(r"\s+", " ", _re.sub(r"\[[^\]]*\]", " ", raw_command or "")).strip()
    base = cleaned_tags.lstrip("/").strip()
    decomposed = unicodedata.normalize("NFKD", base)
    return " ".join("".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower().split())


def classify_natural_command(cmd_norm: str) -> Tuple[bool, bool]:
    """Retorna `(is_readonly, is_self_undo)` para comando já normalizado via NFKD."""
    if not cmd_norm:
        return True, False
    ro_exact = {
        "ajuda", "help", "socorro", "comandos", "exemplos", "manual", "guia", "como fazer",
        "versao", "version", "sobre", "about", "build", "projetos", "projeto", "listar projetos",
        "meus projetos", "ver projetos", "status", "inspecionar", "listar", "backups", "backup",
        "listar backups", "pontos de restauracao", "versoes", "plugins", "listar plugins",
        "ver plugins", "comentario", "comentarios", "ler comentario", "ler comentarios", "nota",
        "notas", "comentario da fala", "pre-voo", "pre voo", "diagnostico", "preflight",
        "validar projeto", "camadas", "gerenciar camadas", "takes", "autosave", "auto save",
        "auto-save", "salvamento automatico", "saldo", "credito", "creditos", "quota",
        "elevenlabs status", "ver saldo", "ver credito", "ver creditos", "ver quota",
        "exportar", "renderizar",
    }
    ro_prefixes = (
        "ajuda ", "help ", "manual ", "guia ", "como fazer ", "plugins ", "listar plugins ",
        "comunidade", "vozes comunidade", "buscar comunidade", "shared voices", "biblioteca vozes",
        "buscar vozes", "buscar voz", "procurar vozes", "procurar voz", "marcar bug", "bug ",
        "status ", "inspecionar ", "listar ", "saldo ", "credito ", "creditos ", "quota ",
        "elevenlabs status ", "exportar ", "renderizar ",
    )
    as_prefixes = ("autosave", "auto save", "auto-save", "salvamento automatico")
    is_as_status = any(cmd_norm == p or cmd_norm.startswith(p + " ") for p in as_prefixes) and "status" in cmd_norm
    if cmd_norm in ro_exact or cmd_norm.startswith(ro_prefixes) or is_as_status:
        return True, False
    is_new_proj = (
        cmd_norm == "novo"
        or cmd_norm.startswith("novo projeto")
        or (cmd_norm.startswith("novo ") and not cmd_norm.startswith("novo take"))
    )
    is_scene_self = (
        cmd_norm in ("cena", "cena renomear", "renomear cena")
        or cmd_norm.startswith(
            ("cena ", "nova cena", "dividir cena", "fundir cena", "renomear cena ")
        )
    )
    is_pro_self = (
        cmd_norm in ("nivelar", "nivelar vozes", "auto level", "autolevel", "mono", "checagem mono", "master mono")
        or cmd_norm.startswith(("nivelar ", "auto level ", "pronuncia ", "preroll ", "pre-roll ", "pre roll "))
    )
    is_pan_self = (
        cmd_norm in ("espalhar", "palco", "separar vozes", "pan coro")
        or cmd_norm.startswith(("espalhar ", "palco ", "separar vozes ", "pan coro "))
    )
    other_self = (
        cmd_norm == "salvar"
        or cmd_norm.startswith(
            (
                "salvar ", "telemetria", "debug", "modo debug", "biblioteca", "pasta sfx",
                "limpar orfaos", "purgar orfaos", "limpar takes", "expurgar takes", "abrir",
            )
        )
    )
    return False, (is_new_proj or is_scene_self or is_pro_self or is_pan_self or other_self)
