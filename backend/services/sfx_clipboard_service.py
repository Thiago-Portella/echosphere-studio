# Role: service
"""Serviço de área de transferência de efeitos sonoros, importação segura e clonagem completa."""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import shutil
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.models.project import AnchoredEvent, AutomationKeyframe, PluginInstance, ProjectModel, SpatialPreset, StemLayer

_LOGGER = logging.getLogger(__name__)
CLIPBOARD_SFX_PREFIX = "ECHOSPHERE_SFX_EVENT_V1:"
SUPPORTED_AUDIO_EXTS = {".wav", ".mp3", ".ogg", ".flac", ".aiff", ".aif", ".m4a"}


def _safe_stem(name: str) -> str:
    cleaned = "".join(ch if (ch.isalnum() or ch in ("-", "_")) else "_" for ch in (name or "sfx"))
    return ("_".join(p for p in cleaned.split("_") if p) or "sfx")[:48]


def _audition_event(project: ProjectModel, audio_engine: Any, evt: AnchoredEvent) -> None:
    if evt.muted or not evt.asset_path:
        return
    audio_engine.render_audition_in_place(
        project=project,
        candidate_sfx={"name": evt.name, "file_path": evt.asset_path, "sync_point_ms": evt.sync_point_ms, "duration_ms": evt.duration_ms},
        word_id=evt.anchor_word_id, offset_ms=evt.offset_ms, layer=evt.layer, spatial_preset=evt.spatial_preset,
        gain_db=evt.gain_db, pan=evt.pan, pan_end=getattr(evt, "pan_end", None),
        loop_scene=evt.loop_scene, fx_chain=evt.fx_chain, event=evt,
    )


def extract_audio_paths_from_text(raw_text: Optional[str]) -> List[str]:
    """Extrai caminhos de arquivos de áudio existentes a partir de texto da área de transferência."""
    text = (raw_text or "").strip()
    if not text or text.startswith(CLIPBOARD_SFX_PREFIX):
        return []
    found: List[str] = []
    for line in text.splitlines():
        cand = line.strip().strip('"').strip("'")
        if cand:
            p = Path(cand)
            if p.suffix.lower() in SUPPORTED_AUDIO_EXTS and p.exists() and p.is_file():
                found.append(str(p.resolve()))
    return found


def import_external_sfx_to_workspace(file_path: str | Path, base_dir: Path) -> str:
    """Copia áudio externo para `assets/sfx_imported/<stem>_<sha1_8><ext>` preservando o original."""
    src = Path(file_path)
    src = (Path(base_dir) / src).resolve() if not src.is_absolute() else src.resolve()
    if not src.exists() or not src.is_file():
        raise FileNotFoundError(f"Arquivo de áudio não encontrado: {src}")
    ext = src.suffix.lower()
    if ext not in SUPPORTED_AUDIO_EXTS:
        raise ValueError(f"Formato de áudio não suportado ({ext}): {src.name}")

    root = Path(base_dir).resolve()
    for sub in ("sfx_imported", "sfx_library", "elevenlabs_sfx_cache"):
        if src.is_relative_to((root / "assets" / sub).resolve()):
            return str(src)

    digest = hashlib.sha1()
    with src.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    dest_dir = root / "assets" / "sfx_imported"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_path = (dest_dir / f"{_safe_stem(src.stem)}_{digest.hexdigest()[:8]}{ext}").resolve()
    if not dest_path.exists():
        shutil.copy2(str(src), str(dest_path))
    return str(dest_path)


def serialize_sfx_clipboard(event: AnchoredEvent) -> str:
    """Serializa um AnchoredEvent completo (incluindo fx_chain) para o clipboard."""
    return CLIPBOARD_SFX_PREFIX + json.dumps(event.model_dump(mode="json"), ensure_ascii=False, separators=(",", ":"))


def deserialize_sfx_clipboard(text: Optional[str]) -> Optional[Dict[str, Any]]:
    """Extrai o dicionário de AnchoredEvent se o texto iniciar com o marcador do Echosphere."""
    raw = (text or "").strip()
    if not raw.startswith(CLIPBOARD_SFX_PREFIX):
        return None
    try:
        parsed = json.loads(raw[len(CLIPBOARD_SFX_PREFIX) :].strip())
        return parsed if isinstance(parsed, dict) and parsed.get("asset_path") else None
    except (json.JSONDecodeError, ValueError, TypeError) as exc:
        _LOGGER.debug("Clipboard SFX inválido ignorado: %s", exc)
        return None


def _resolve_target_word_id(project: ProjectModel, word_id: Optional[str], scene_id: Optional[str]) -> Optional[str]:
    target_wid = word_id or project.selected_word_id
    if not target_wid and scene_id:
        for act in project.acts:
            for sc in act.scenes:
                if sc.id == scene_id and sc.lines and sc.lines[0].words:
                    return sc.lines[0].words[0].id
    return target_wid


def _clone_keyframes(project: ProjectModel, audio_engine: Any, src_data: Dict[str, Any], cloned: AnchoredEvent) -> List[AutomationKeyframe]:
    raw_kfs = src_data.get("automation_keyframes") or []
    if not raw_kfs:
        return []
    dst_sc, dst_ln, _ = audio_engine.find_word_by_id(project, cloned.anchor_word_id)
    dst_wids = {w.id for ln in dst_sc.lines for w in ln.words} if dst_sc else set()
    dst_lids = {ln.id for ln in dst_sc.lines} if dst_sc else set()
    src_wid = src_data.get("anchor_word_id")
    _, src_ln, _ = audio_engine.find_word_by_id(project, src_wid) if src_wid else (None, None, None)
    src_lid = src_ln.id if src_ln else None
    out: List[AutomationKeyframe] = []
    for raw_kf in raw_kfs:
        kf = raw_kf.model_dump() if hasattr(raw_kf, "model_dump") else (copy.deepcopy(raw_kf) if isinstance(raw_kf, dict) else None)
        if not isinstance(kf, dict):
            continue
        kf["id"] = f"kf-{uuid.uuid4().hex[:6]}"
        kf_wid, kf_lid = kf.get("anchor_word_id"), kf.get("anchor_line_id")
        if cloned.anchor_word_id and kf_wid and (kf_wid == src_wid or kf_wid not in dst_wids):
            kf["anchor_word_id"] = cloned.anchor_word_id
            kf["anchor_line_id"] = dst_ln.id if dst_ln else kf_lid
        elif not kf_wid and kf_lid and dst_ln and (kf_lid == src_lid or kf_lid not in dst_lids):
            kf["anchor_line_id"] = dst_ln.id
        out.append(AutomationKeyframe.model_validate(kf))
    return out


def clone_anchored_event_to_word(
    project: ProjectModel,
    audio_engine: Any,
    source_event_dict: Dict[str, Any],
    word_id: Optional[str] = None,
    scene_id: Optional[str] = None,
    auto_preview: bool = True,
) -> Tuple[Optional[AnchoredEvent], str]:
    """Clona um efeito ancorado completo na palavra alvo preservando parâmetros cirúrgicos, automação e cadeia VST."""
    src_data = copy.deepcopy(dict(source_event_dict or {}))
    asset_path = str(src_data.get("asset_path") or "").strip()
    if not asset_path:
        return None, "Evento copiado não possui arquivo de áudio válido."
    try: layer = StemLayer(src_data.get("layer", "SFX"))
    except ValueError: layer = StemLayer.SFX
    try: spatial = SpatialPreset(src_data.get("spatial_preset", "CENTER_CLOSE"))
    except ValueError: spatial = SpatialPreset.CENTER_CLOSE

    target_wid = _resolve_target_word_id(project, word_id, scene_id)
    cloned = audio_engine.anchor_sfx_to_word(
        project,
        {
            "name": str(src_data.get("name") or "Efeito Copiado"),
            "file_path": asset_path,
            "sync_point_ms": int(src_data.get("sync_point_ms", 0) or 0),
            "duration_ms": int(src_data.get("duration_ms", 1500) or 1500),
        },
        word_id=target_wid, layer=layer, spatial_preset=spatial,
        gain_db=float(src_data.get("gain_db", -2.0)),
        offset_ms=int(src_data.get("offset_ms", 0) or 0),
        entry_mode=str(src_data.get("entry_mode") or "RIPPLE"),
        loop_scene=bool(src_data.get("loop_scene", layer in (StemLayer.AMBIENCE, StemLayer.MUSIC))),
    )
    cloned.pan = float(src_data.get("pan", 0.0) or 0.0)
    cloned.pan_end = src_data.get("pan_end")
    cloned.fade_in_ms = int(src_data.get("fade_in_ms", cloned.fade_in_ms) or 0)
    cloned.fade_out_ms = int(src_data.get("fade_out_ms", cloned.fade_out_ms) or 0)
    cloned.muted = bool(src_data.get("muted", False))
    cloned.trim_start_ms = max(0, int(src_data.get("trim_start_ms") or 0))
    cloned.trim_end_ms = max(0, int(src_data.get("trim_end_ms") or 0))
    cloned.pitch_semitones = float(src_data.get("pitch_semitones") or 0.0)
    raw_speed = src_data.get("speed_ratio")
    cloned.speed_ratio = float(raw_speed) if raw_speed is not None and float(raw_speed) > 0 else 1.0
    cloned.reverse = bool(src_data.get("reverse", False))
    cloned.fade_curve = str(src_data.get("fade_curve") or "S_CURVE")
    cloned.sidechain_duck_db = float(src_data.get("sidechain_duck_db") or 0.0)

    cloned.fx_chain = [
        PluginInstance.model_validate({**(p.model_dump() if hasattr(p, "model_dump") else copy.deepcopy(p)), "instance_id": f"vst-{uuid.uuid4().hex[:6]}"})
        for p in (src_data.get("fx_chain") or [])
        if isinstance(p, dict) or hasattr(p, "model_dump")
    ]
    cloned.automation_keyframes = _clone_keyframes(project, audio_engine, src_data, cloned)
    cloned.end_anchor_word_id = None
    cloned.end_line_id = None
    audio_engine.invalidate_mix_cache()
    if auto_preview:
        _audition_event(project, audio_engine, cloned)

    _, _, word = audio_engine.find_word_by_id(project, cloned.anchor_word_id)
    w_label = word.text if word else "início da cena"
    plug_note = f" com {len(cloned.fx_chain)} plugin(s)" if cloned.fx_chain else ""
    return cloned, f"Efeito '{cloned.name}' colado na palavra '{w_label}'{plug_note}."


def paste_from_clipboard_payload(
    project: ProjectModel, audio_engine: Any, sfx_librarian: Any, base_dir: Path,
    word_id: Optional[str] = None, scene_id: Optional[str] = None,
    file_paths: Optional[List[str]] = None, raw_text: Optional[str] = None, auto_preview: bool = True,
) -> Dict[str, Any]:
    """Resolve prioridade de colagem: evento clonado -> arquivo(s) de áudio -> falha tipada."""
    cloned_dict = deserialize_sfx_clipboard(raw_text)
    if cloned_dict is not None:
        cloned, spoken = clone_anchored_event_to_word(
            project, audio_engine, cloned_dict, word_id=word_id, scene_id=scene_id, auto_preview=auto_preview
        )
        if cloned is None:
            return {"ok": False, "kind": "CLONE", "spoken": spoken}
        return {"ok": True, "kind": "CLONE", "event": cloned.model_dump(), "spoken": spoken}

    candidates = [p for p in (file_paths or []) if str(p or "").strip()] or extract_audio_paths_from_text(raw_text)
    target_wid = _resolve_target_word_id(project, word_id, scene_id)
    last_evt: Optional[AnchoredEvent] = None
    imported_paths: List[str] = []
    for src_p in candidates:
        p_obj = Path(str(src_p).strip().strip('"').strip("'"))
        if p_obj.suffix.lower() not in SUPPORTED_AUDIO_EXTS or not p_obj.exists():
            continue
        dest_p = import_external_sfx_to_workspace(p_obj, base_dir)
        meta = sfx_librarian.inspect_audio_file(dest_p)
        last_evt = audio_engine.anchor_sfx_to_word(
            project, meta, word_id=target_wid,
            layer=StemLayer.SFX, spatial_preset=SpatialPreset.CENTER_CLOSE,
            gain_db=-2.0, offset_ms=0, entry_mode="RIPPLE", loop_scene=False,
        )
        imported_paths.append(dest_p)

    if last_evt is not None:
        if auto_preview:
            _audition_event(project, audio_engine, last_evt)
        _, _, word = audio_engine.find_word_by_id(project, last_evt.anchor_word_id)
        w_label = word.text if word else "início da cena"
        spoken = (
            f"'{last_evt.name}' colado e importado para a palavra '{w_label}'."
            if len(imported_paths) == 1
            else f"{len(imported_paths)} arquivos de áudio colados e ancorados na palavra '{w_label}'."
        )
        return {"ok": True, "kind": "AUDIO_FILE", "event": last_evt.model_dump(), "imported_paths": imported_paths, "spoken": spoken}

    return {"ok": False, "kind": "EMPTY", "spoken": "Nenhum arquivo de áudio ou efeito sonoro copiado na área de transferência."}
