# Role: service
"""Serviço de empacotamento portátil (.echopack) e importação da Bíblia de Elenco entre episódios."""

from __future__ import annotations

from copy import deepcopy
import json, logging, re, shutil, zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.models.project import PluginInstance, ProjectModel, StemBusConfig, StemLayer


def record_pro_mutation(project: ProjectModel, undo_label: Optional[str], action_name: str, summary: str, payload: Optional[Dict[str, Any]] = None, save: bool = True) -> Optional[List[Dict[str, Any]]]:
    """Registra histórico de desfazer, salva projeto ativo e emite telemetria na caixa-preta."""
    saved_redo: Optional[List[Dict[str, Any]]] = None
    try:
        from backend.main import state as app_state
        if getattr(app_state, "project", None) is project:
            if undo_label: saved_redo = app_state.push_undo(undo_label)
            if save: app_state.auto_save()
        tel = getattr(app_state, "telemetry", None)
        if tel is not None:
            tel.record_event({"category": "STATE_MUTATION", "source": "BACKEND", "summary": f"[{action_name}] {summary}", "details": payload or {}})
    except Exception as exc:
        logging.getLogger(__name__).warning("Falha ao registrar mutação profissional (%s): %s", action_name, exc)
    return saved_redo


def toggle_ab_comparison_impl(project: ProjectModel, audio_engine: Any, scope_key: str, action: str = "TOGGLE", target_chain: Optional[List[PluginInstance]] = None) -> Dict[str, Any]:
    """Salva e alterna estados A/B no Mixer ou em uma cadeia de efeitos VST alvo."""
    slots = dict(getattr(project.settings, "ab_slots", None) or {})
    entry = dict(slots.get(scope_key) or {"active": "A", "A": None, "B": None})
    is_chain = target_chain is not None

    def _capture() -> Dict[str, Any]:
        base_snap = {"stems": {k.value: v.model_dump() for k, v in project.stems.items()}, "master_gain_db": project.settings.master_gain_db, "master_ceiling_dbtp": project.settings.master_ceiling_dbtp, "master_mono_check": project.settings.master_mono_check, "master_fx_chain": [p.model_dump() for p in project.master_fx_chain]}
        if is_chain: base_snap["target_chain"] = [p.model_dump() for p in target_chain]
        return base_snap

    def _apply(snap: Dict[str, Any]) -> None:
        if is_chain and "target_chain" in snap:
            target_chain[:] = [PluginInstance.model_validate(deepcopy(x)) for x in (snap.get("target_chain") or [])]
            return
        for k_str, v_dict in (snap.get("stems") or {}).items():
            layer = StemLayer(k_str)
            if layer in project.stems: project.stems[layer] = StemBusConfig.model_validate(deepcopy(v_dict))
        project.settings.master_gain_db = float(snap.get("master_gain_db", 0.0))
        project.settings.master_ceiling_dbtp = float(snap.get("master_ceiling_dbtp", -1.0))
        project.settings.master_mono_check = bool(snap.get("master_mono_check", False))
        project.master_fx_chain = [PluginInstance.model_validate(deepcopy(x)) for x in (snap.get("master_fx_chain") or [])]

    cur_slot = "B" if entry.get("active") == "B" else "A"
    target_slot = "B" if action == "SAVE_B" else ("B" if cur_slot == "A" else "A")
    undo_lbl = f"Comparação A/B ({scope_key}) → Slot {target_slot}"
    saved_redo = record_pro_mutation(project, undo_lbl, "AB_COMPARISON_PREPARE", f"Preparando A/B ({scope_key})", {"scope": scope_key}, save=False)
    try:
        entry[cur_slot] = _capture()
        if action == "SAVE_B": entry["B"], entry["active"] = _capture(), "B"
        else:
            if entry.get(target_slot) is None: entry[target_slot] = deepcopy(entry[cur_slot])
            _apply(entry[target_slot])
            entry["active"] = target_slot
    except Exception:
        from backend.main import state as app_state
        if getattr(app_state, "project", None) is project and hasattr(app_state, "rollback_last_undo"):
            app_state.rollback_last_undo(saved_redo, expected_label=undo_lbl)
        raise
    slots[scope_key] = entry
    project.settings.ab_slots = slots
    audio_engine.invalidate_mix_cache()
    spoken = f"Comparação A/B ({scope_key}): Slot {entry['active']} ativo."
    record_pro_mutation(project, None, "AB_COMPARISON_TOGGLE", spoken, {"scope": scope_key, "active_slot": entry["active"]})
    return {"ok": True, "active_slot": entry["active"], "spoken": spoken}


def handle_lexicon_or_preroll_command(project: ProjectModel, audio_engine: Any, cmd: str, low: str, app_state: Any = None) -> Optional[Dict[str, Any]]:
    """Processa comandos de barra '/pronuncia' e '/preroll' mantendo estado e cache sincronizados."""
    def _push_and_commit(undo_lbl: str, action: str, summary: str, payload: Optional[Dict[str, Any]] = None) -> None:
        if app_state is not None and hasattr(app_state, "auto_save"):
            app_state.auto_save()
            record_pro_mutation(project, None, action, summary, payload, save=False)
        else:
            record_pro_mutation(project, None, action, summary, payload, save=True)

    def _begin_undo(undo_lbl: str, action: str, summary: str) -> None:
        if app_state is not None and hasattr(app_state, "push_undo"): app_state.push_undo(undo_lbl)
        else: record_pro_mutation(project, undo_lbl, action, summary, save=False)

    if low.startswith("pronuncia ") and "=" in cmd:
        term, repl = cmd.split(" ", 1)[1].split("=", 1)
        t_clean, r_clean = term.strip(), repl.strip()
        _begin_undo(f"Pronúncia '{t_clean}'='{r_clean}'", "LEXICON_UPDATE_START", f"Preparando pronúncia '{t_clean}'")
        lex = dict(project.settings.pronunciation_lexicon or {})
        lex[t_clean] = r_clean
        project.settings.pronunciation_lexicon = lex
        audio_engine.invalidate_mix_cache()
        _push_and_commit(f"Pronúncia '{t_clean}'='{r_clean}'", "LEXICON_UPDATED", f"Pronúncia '{t_clean}'='{r_clean}'")
        return {"ok": True, "action": "LEXICON_UPDATED", "spoken": f"Pronúncia cadastrada: '{t_clean}' soará como '{r_clean}'."}
    if low.startswith(("preroll ", "pre-roll ", "pre roll ")):
        m = re.search(r"([0-9]+(?:[.,][0-9]+)?)\s*(ms|s)?", low)
        if not m: return None
        val = float(m.group(1).replace(",", "."))
        clamped = max(0, min(5000, int(round(val if m.group(2) == "ms" or (m.group(2) is None and val >= 20.0) else val * 1000.0))))
        _begin_undo(f"Pré-roll contínuo ({clamped} ms)", "PREROLL_UPDATE_START", f"Preparando pré-roll {clamped} ms")
        project.settings.continuous_preroll_ms = clamped
        _push_and_commit(f"Pré-roll contínuo ({clamped} ms)", "PREROLL_UPDATED", f"Pré-roll {clamped} ms", {"continuous_preroll_ms": clamped})
        return {"ok": True, "action": "PREROLL_UPDATED", "continuous_preroll_ms": clamped, "spoken": f"Pré-roll contínuo ajustado para {clamped} ms ({clamped / 1000.0:.1f}s)."}
    return None


def import_cast_bible_from_project(target_project: ProjectModel, source_project: ProjectModel) -> Dict[str, Any]:
    """Importa elenco, perfis vocais F6, cadeias VST, léxico e ajustes de stems de outro episódio."""
    copied_cast = 0
    for key, member in (source_project.voice_cast or {}).items():
        target_project.voice_cast[key] = deepcopy(member)
        copied_cast += 1
    src_lex = dict(getattr(source_project.settings, "pronunciation_lexicon", None) or {})
    cur_lex = dict(getattr(target_project.settings, "pronunciation_lexicon", None) or {})
    cur_lex.update(src_lex)
    target_project.settings.pronunciation_lexicon = cur_lex
    for layer, bus in (source_project.stems or {}).items():
        if layer in target_project.stems: target_project.stems[layer] = deepcopy(bus)
    if source_project.master_fx_chain: target_project.master_fx_chain = deepcopy(source_project.master_fx_chain)
    spoken = f"Bíblia de Elenco importada de '{source_project.title}': {copied_cast} voz(es) e {len(src_lex)} termo(s) fonético(s)."
    return {"ok": True, "cast_count": copied_cast, "lexicon_count": len(src_lex), "spoken": spoken}


def export_portable_echopack(project: ProjectModel, base_dir: Path, output_zip_path: Path) -> Dict[str, Any]:
    """Empacota manifesto JSON do projeto e todas as mídias referenciadas em arquivo .echopack."""
    base, out_zip = Path(base_dir).resolve(), Path(output_zip_path).resolve()
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    cloned, packed_files = deepcopy(project), {}

    def _stage_path(raw: str | None, prefix: str) -> str | None:
        if not raw: return raw
        p = Path(raw)
        src = p if p.is_absolute() else (base / p)
        if not src.exists(): return raw
        src_key = str(src.resolve())
        if src_key in packed_files: return packed_files[src_key]
        rel = f"media/{prefix}_{len(packed_files)}_{src.name}"
        packed_files[src_key] = rel
        return rel

    for act in cloned.acts:
        for sc in act.scenes:
            if sc.custom_ir_path: sc.custom_ir_path = _stage_path(sc.custom_ir_path, "ir")
            for ln in sc.lines:
                ln.audio_path = _stage_path(ln.audio_path, "voice")
                for trk in ln.voice_tracks:
                    trk.audio_file_path = _stage_path(trk.audio_file_path, "track")
                    if getattr(trk, "unaligned_audio_path", None):
                        trk.unaligned_audio_path = _stage_path(trk.unaligned_audio_path, "unaligned")
            for ev in sc.scene_events:
                ev.asset_path = _stage_path(ev.asset_path, ev.layer.value.lower()) or ""

    with zipfile.ZipFile(str(out_zip), "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("project.echo.json", json.dumps(cloned.model_dump(), ensure_ascii=False, indent=2))
        for src_abs, arc_rel in packed_files.items():
            zf.write(src_abs, arcname=arc_rel)
    spoken = f"Pacote portátil '{out_zip.name}' criado com {len(packed_files)} arquivo(s) de mídia."
    return {"ok": True, "path": str(out_zip), "media_count": len(packed_files), "spoken": spoken}


def import_portable_echopack(zip_path: Path, base_dir: Path, project_service: Any) -> Dict[str, Any]:
    """Extrai pacote .echopack para pasta dedicada e registra projeto no repositório ativo."""
    zpath = Path(zip_path).resolve()
    if not zpath.exists():
        return {"ok": False, "spoken": f"Pacote '{zpath.name}' não encontrado."}

    base = Path(base_dir).resolve()
    with zipfile.ZipFile(str(zpath), "r") as zf:
        if "project.echo.json" not in zf.namelist():
            return {"ok": False, "spoken": f"Pacote '{zpath.name}' inválido: manifesto ausente."}
        manifest = json.loads(zf.read("project.echo.json").decode("utf-8"))
        proj = ProjectModel.model_validate(manifest)

        # Sanitiza proj.id ANTES de checar colisão contra existing_ids para evitar sobrescrita pós-sanitização.
        safe_proj_id = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(proj.id or "pack")).strip("_") or "pack"
        proj.id = safe_proj_id
        repo = getattr(project_service, "project_repo", None)
        target_slug: Optional[str] = None
        if repo is not None:
            existing_ids = {str(r["id"]) for r in repo.list_projects_metadata()}
            target_slug = repo.allocate_unique_slug(proj.title or proj.id)
            if proj.id in existing_ids or proj.id == "proj-echosphere-demo":
                base_id = re.sub(r"[^a-zA-Z0-9_-]+", "_", f"proj-{target_slug}").strip("_") or "pack"
                cand_id, idx = base_id, 2
                while cand_id in existing_ids or cand_id == "proj-echosphere-demo":
                    cand_id, idx = f"{base_id}-{idx}", idx + 1
                proj.id = safe_proj_id = cand_id
                target_slug = repo.allocate_unique_slug(proj.title or proj.id, exclude_project_id=proj.id)
        projects_root = (base / "projects").resolve()
        media_dir = (projects_root / f"pack_{safe_proj_id}_media").resolve()
        if not media_dir.is_relative_to(projects_root):
            return {"ok": False, "spoken": "Identificador de projeto inválido no pacote .echopack."}
        media_dir.mkdir(parents=True, exist_ok=True)
        extracted_map: Dict[str, str] = {}
        used_targets: set[str] = set()
        for info in zf.infolist():
            if info.filename.startswith("media/") and not info.is_dir():
                src_p = Path(info.filename)
                fname = src_p.name
                if not fname:
                    continue
                target = media_dir / fname
                suffix_idx = 2
                while str(target).lower() in used_targets or target.exists():
                    target = media_dir / f"{src_p.stem}_{suffix_idx}{src_p.suffix}"
                    suffix_idx += 1
                used_targets.add(str(target).lower())
                with zf.open(info) as src_f, open(target, "wb") as dst_f:
                    shutil.copyfileobj(src_f, dst_f)
                try: extracted_map[info.filename] = str(target.relative_to(base)).replace("\\", "/")
                except ValueError: extracted_map[info.filename] = str(target)

    for act in proj.acts:
        for sc in act.scenes:
            sc.custom_ir_path = extracted_map.get(sc.custom_ir_path or "", sc.custom_ir_path)
            for ln in sc.lines:
                ln.audio_path = extracted_map.get(ln.audio_path or "", ln.audio_path)
                for trk in ln.voice_tracks:
                    trk.audio_file_path = extracted_map.get(trk.audio_file_path or "", trk.audio_file_path)
                    if getattr(trk, "unaligned_audio_path", None) in extracted_map:
                        trk.unaligned_audio_path = extracted_map[trk.unaligned_audio_path]
            for ev in sc.scene_events:
                ev.asset_path = extracted_map.get(ev.asset_path, ev.asset_path)

    if hasattr(project_service, "clear_legacy_acoustic_markers"):
        project_service.clear_legacy_acoustic_markers(proj)
    if repo is not None:
        saved_slug = repo.save_project(proj, slug=target_slug)
        vpath = project_service._virtual_project_path(saved_slug) if hasattr(project_service, "_virtual_project_path") else (base / "projects" / f"{saved_slug}.echo.json").resolve()
        project_service.current_project_path = vpath
        if hasattr(project_service, "save_last_project_pointer"): project_service.save_last_project_pointer(proj, vpath)
    elif hasattr(project_service, "save_project"):
        if hasattr(project_service, "current_project_path"): project_service.current_project_path = None
        res_save = project_service.save_project(proj)
        if isinstance(res_save, tuple) and res_save:
            vpath = res_save[0]
            if hasattr(project_service, "current_project_path"): project_service.current_project_path = vpath
            if hasattr(project_service, "save_last_project_pointer"): project_service.save_last_project_pointer(proj, vpath)
    else:
        raise AttributeError("project_service deve expor project_repo.save_project ou save_project")

    spoken = f"Pacote portátil '{proj.title}' importado com {len(extracted_map)} mídia(s)."
    return {"ok": True, "project": proj, "media_count": len(extracted_map), "spoken": spoken}
