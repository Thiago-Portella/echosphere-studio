# Role: service
from __future__ import annotations

import re
import uuid
from typing import Any, Dict, Optional

from backend.models.project import DialogueLine, ProjectModel, Scene, StemLayer, WordToken
from backend.services.command_parser_policy import _normalize_text, extract_after_prefix


def _recalc_iso_timings(parser: Any, project: ProjectModel) -> None:
    from backend.services.script_timeline_policy import shift_line_timing

    t = 0
    for act in project.acts:
        for sc in act.scenes:
            for ln in sc.lines:
                dur = max(200, ln.end_ms - ln.start_ms)
                gap = int(ln.custom_gap_ms) if (getattr(ln, "timing_explicitly_set", False) and ln.custom_gap_ms is not None) else (0 if t == 0 else 280)
                d = max(0, t + gap) - ln.start_ms
                if d != 0:
                    shift_line_timing(ln, d)
                ln.end_ms, t = ln.start_ms + dur, ln.start_ms + dur
    if getattr(parser, "audio_engine", None) is not None:
        if hasattr(parser.audio_engine, "_sync_line_durations_and_prevent_overlap"):
            parser.audio_engine._sync_line_durations_and_prevent_overlap(project)
        parser.audio_engine.invalidate_mix_cache()


def _split_scene_iso(parser: Any, project: ProjectModel, line_id: Optional[str]) -> Dict[str, Any]:
    tid = line_id or project.selected_line_id
    hit = next(((a, si, li) for a in project.acts for si, sc in enumerate(a.scenes) for li, ln in enumerate(sc.lines) if ln.id == tid), None)
    if hit is None:
        return {"ok": False, "action": "SCENE_SPLIT", "spoken": "Fala atual não encontrada para dividir a cena."}
    act, si, li = hit
    if li <= 0:
        return {"ok": False, "action": "SCENE_SPLIT", "spoken": "Posicione o cursor a partir da segunda fala da cena para dividi-la em duas."}
    src, stay, move = act.scenes[si], act.scenes[si].lines[:li], act.scenes[si].lines[li:]
    m_lids, m_wids = {x.id for x in move}, {w.id for x in move for w in x.words}
    new_id, s_ms, src_ms = f"scene-{uuid.uuid4().hex[:6]}", (move[0].start_ms if move else 0), (src.lines[0].start_ms if src.lines else 0)
    ev_stay, ev_move = [], []
    for ev in src.scene_events:
        if (ev.anchor_word_id and (ev.anchor_word_id in m_wids or ev.anchor_word_id in m_lids)) or (not ev.anchor_word_id and (src_ms + ev.offset_ms) >= s_ms):
            if not ev.anchor_word_id:
                ev.offset_ms = max(0, (src_ms + ev.offset_ms) - s_ms)
            ev.scene_id = new_id
            ev_move.append(ev)
        else:
            ev_stay.append(ev)
    src.lines, src.scene_events = stay, ev_stay
    nsc = Scene(id=new_id, title=f"{src.title} (Parte 2)", environment_preset=src.environment_preset, reverb_wet_pct=src.reverb_wet_pct, custom_ir_path=src.custom_ir_path, crossfade_ms=src.crossfade_ms, lines=move, scene_events=ev_move)
    act.scenes.insert(si + 1, nsc)
    _recalc_iso_timings(parser, project)
    project.selected_scene_id, project.selected_line_id, project.selected_word_id, project.cursor_ms = nsc.id, move[0].id, (move[0].words[0].id if move[0].words else None), move[0].start_ms
    return {"ok": True, "action": "SCENE_SPLIT", "new_scene_id": nsc.id, "spoken": f"Cena dividida! Nova cena '{nsc.title}' criada com {len(move)} fala(s).", "project": project.model_dump()}


def _merge_scenes_iso(parser: Any, project: ProjectModel, scene_id: Optional[str]) -> Dict[str, Any]:
    from backend.routes.scene_ops_service import find_act_for_scene

    sid = scene_id or project.selected_scene_id or (project.acts[0].scenes[0].id if project.acts and project.acts[0].scenes else None)
    act, idx = find_act_for_scene(project, sid)
    if act is None or len(act.scenes) < 2 or idx < 0:
        return {"ok": False, "action": "SCENE_MERGED", "spoken": "O projeto precisa ter pelo menos 2 cenas para fundir."}
    tgt = idx + 1 if idx + 1 < len(act.scenes) else idx - 1
    i1, i2 = (idx, tgt) if idx < tgt else (tgt, idx)
    sc_a, sc_b = act.scenes[i1], act.scenes[i2]
    a_s, b_s = (sc_a.lines[0].start_ms if sc_a.lines else 0), (sc_b.lines[0].start_ms if sc_b.lines else (sc_a.lines[-1].end_ms if sc_a.lines else 0))
    for ev in sc_b.scene_events:
        ev.scene_id = sc_a.id
        if ev.anchor_word_id is None:
            if sc_b.lines and sc_b.lines[0].words:
                ev.anchor_word_id = sc_b.lines[0].words[0].id
            else:
                ev.offset_ms = max(0, (b_s - a_s) + int(ev.offset_ms or 0))
        sc_a.scene_events.append(ev)
    sc_a.lines.extend(sc_b.lines)
    act.scenes.pop(i2)
    _recalc_iso_timings(parser, project)
    project.selected_scene_id = sc_a.id
    return {"ok": True, "action": "SCENE_MERGED", "scene_id": sc_a.id, "spoken": f"Cena '{sc_b.title}' fundida em '{sc_a.title}' ({len(sc_a.lines)} falas no total).", "project": project.model_dump()}


def _create_scene_iso(parser: Any, project: ProjectModel, title: str, anchor_id: Optional[str]) -> Dict[str, Any]:
    from backend.routes.scene_ops_service import find_act_for_scene

    if not project.acts:
        return {"ok": False, "action": "SCENE_CREATED", "spoken": "Nenhum ato encontrado no projeto."}
    act, a_idx = find_act_for_scene(project, anchor_id or project.selected_scene_id)
    ins = (max(0, len(act.scenes) - 1) if a_idx < 0 else a_idx) + 1
    w0 = WordToken(id=f"w-{uuid.uuid4().hex[:6]}", text="Nova cena iniciada.", start_ms=0, end_ms=900)
    ln0 = DialogueLine(id=f"ln-{uuid.uuid4().hex[:6]}", speaker="NARRADOR", speakers=["NARRADOR"], text="Nova cena iniciada.", start_ms=0, end_ms=900, words=[w0])
    nsc = Scene(id=f"scene-{uuid.uuid4().hex[:6]}", title=(title or f"Cena {len(act.scenes) + 1}").strip(), lines=[ln0], scene_events=[])
    act.scenes.insert(ins, nsc)
    _recalc_iso_timings(parser, project)
    project.selected_scene_id, project.selected_line_id, project.selected_word_id, project.cursor_ms = nsc.id, ln0.id, w0.id, ln0.start_ms
    return {"ok": True, "action": "SCENE_CREATED", "scene_id": nsc.id, "scene": nsc.model_dump(), "spoken": f"Cena '{nsc.title}' criada ({ins + 1} de {len(act.scenes)}).", "project": project.model_dump()}


def handle_studio_pro_scene_command(
    parser: Any, cmd: str, low: str, project: ProjectModel
) -> Optional[Dict[str, Any]]:
    if low in ("consolidar", "consolidar projeto", "empacotar projeto") or low.startswith("consolidar "):
        from backend.services.media_consolidator import MediaConsolidator

        res = MediaConsolidator(parser.audio_engine.base_dir).consolidate_project_media(project)
        if parser.app_state is not None:
            parser.app_state.auto_save()
        return {"ok": True, "action": "PROJECT_CONSOLIDATED", **res, "project": project.model_dump()}

    if low in ("limpar takes", "limpar orfaos", "expurgar takes") or low.startswith("limpar takes"):
        from backend.services.media_consolidator import MediaConsolidator

        u_stack = getattr(parser.app_state, "undo_stack", []) if parser.app_state is not None else []
        r_stack = getattr(parser.app_state, "redo_stack", []) if parser.app_state is not None else []
        return {
            "ok": True,
            "action": "ORPHAN_TAKES_PURGED",
            **MediaConsolidator(parser.audio_engine.base_dir).purge_orphan_takes(project, u_stack, r_stack),
        }

    if low == "cena" or low.startswith("cena ") or low.startswith("nova cena") or low.startswith("dividir cena") or low.startswith("fundir cena") or low.startswith("renomear cena"):
        import backend.main as bm

        sc, ln, _ = parser._resolve_context(project)
        is_global = bm.state.project is project
        if low.startswith("dividir cena") or low.startswith("cena dividir"):
            if not is_global:
                return _split_scene_iso(parser, project, ln.id if ln else None)
            res = bm.api_split_scene(bm.SceneSplitRequest(line_id=ln.id if ln else None, active_panel="COMMAND_PALETTE"))
            return {"ok": bool(res.get("ok")), "action": "SCENE_SPLIT", **res}
        if low.startswith("fundir cena") or low.startswith("cena fundir"):
            if not is_global:
                return _merge_scenes_iso(parser, project, sc.id if sc else None)
            res = bm.api_merge_scenes(bm.SceneMergeRequest(scene_id=sc.id if sc else None, active_panel="COMMAND_PALETTE"))
            return {"ok": bool(res.get("ok")), "action": "SCENE_MERGED", **res}
        if low in ("cena renomear", "renomear cena"):
            return {"ok": False, "spoken": "Informe o novo título da cena. Exemplo: /cena renomear A Emboscada"}
        if low.startswith("cena renomear ") or low.startswith("renomear cena "):
            new_t = (extract_after_prefix(cmd, ("cena renomear", "renomear cena")) or "").strip()
            if not sc or not new_t:
                return {"ok": False, "spoken": "Nenhuma cena ativa ou título inválido para renomear."}
            if is_global:
                res = bm.api_update_scene(bm.SceneUpdateRequest(scene_id=sc.id, title=new_t, active_panel="COMMAND_PALETTE"))
                return {"ok": bool(res.get("ok")), "action": "SCENE_UPDATED", "scene_id": sc.id, **res}
            sc.title = new_t
            if getattr(parser, "audio_engine", None) is not None:
                parser.audio_engine.invalidate_mix_cache()
            return {"ok": True, "action": "SCENE_UPDATED", "scene_id": sc.id, "spoken": f"Cena renomeada para '{sc.title}'."}
        title_arg = extract_after_prefix(cmd, ("cena nova", "nova cena", "cena criar", "cena")) or "Nova Cena"
        if not is_global:
            return _create_scene_iso(parser, project, title_arg, sc.id if sc else None)
        res = bm.api_create_scene(bm.SceneCreateRequest(title=title_arg, anchor_scene_id=sc.id if sc else None, position="after", active_panel="COMMAND_PALETTE"))
        return {"ok": bool(res.get("ok")), "action": "SCENE_CREATED", **res}

    if low.startswith(("automacao", "automacao ", "keyframe")):
        from backend.services.studio_pro_service import find_scene_events_at_cursor, remove_event_automation_keyframe, upsert_event_automation_keyframe

        sc, ln, word = parser._resolve_context(project)
        evts = find_scene_events_at_cursor(project)
        if not evts:
            return {"ok": False, "spoken": "Nenhum efeito, ambiência ou música na cena para automatizar."}
        target_ev = next(
            (e for e in evts if (e.layer == StemLayer.MUSIC and any(k in low for k in ("musica", "trilha"))) or (e.layer == StemLayer.AMBIENCE and any(k in low for k in ("ambiente", "ambiencia", "clima"))) or (e.layer == StemLayer.SFX and "sfx" in low)),
            evts[0],
        )
        if "limpar" in low or "remover" in low:
            kfs = list(getattr(target_ev, "automation_keyframes", None) or [])
            if not kfs:
                return {"ok": False, "spoken": f"{target_ev.name} não possui keyframes de automação."}
            res = remove_event_automation_keyframe(project, parser.audio_engine, target_ev.id, kfs[-1].id)
            return {"ok": bool(res.get("ok")), "action": "AUTOMATION_REMOVED", **res}
        m_db = re.search(r"([+-]?\d+(?:\.\d+)?)\s*db\b", low)
        m_hz = re.search(r"(\d+(?:\.\d+)?)\s*hz\b", low)
        m_pan = re.search(r"pan\s*([+-]?\d+(?:\.\d+)?)", low)
        m_ramp = re.search(r"(\d+(?:\.\d+)?)\s*(ms|s|seg)\b", low)
        ramp_ms = int(round(float(m_ramp.group(1)) * (1.0 if m_ramp.group(2) == "ms" else 1000.0))) if m_ramp else 1000
        lp_hz = float(m_hz.group(1)) if m_hz and not any(k in low for k in ("agudo", "high", "corte grave")) else None
        hp_hz = float(m_hz.group(1)) if m_hz and any(k in low for k in ("agudo", "high", "corte grave")) else None
        res = upsert_event_automation_keyframe(
            project,
            parser.audio_engine,
            target_ev.id,
            word_id=word.id if word else None,
            line_id=ln.id if ln else None,
            ramp_ms=ramp_ms,
            curve="LINEAR" if "linear" in low else "S_CURVE",
            target_gain_db=float(m_db.group(1)) if m_db else None,
            target_pan=float(m_pan.group(1)) if m_pan else None,
            lowpass_hz=lp_hz,
            highpass_hz=hp_hz,
        )
        return {"ok": bool(res.get("ok")), "action": "AUTOMATION_UPDATED", **res}

    if low.startswith(("respiracao", "higiene", "roomtone", "room tone")):
        from backend.services.studio_pro_service import cycle_or_set_line_hygiene

        if "roomtone" in low or "room tone" in low:
            enable = not any(w in low for w in ("desligar", "off", "nao", "desativar"))
            project.settings.auto_room_tone_enabled = enable
            parser.audio_engine.invalidate_mix_cache()
            return {"ok": True, "action": "HYGIENE_UPDATED", "spoken": f"Costura de Room Tone {'ativada' if enable else 'desativada'}."}
        mode_arg = next((m for tok, m in (("cru", "OFF"), ("deslig", "OFF"), ("natur", "NATURAL"), ("suav", "SMOOTH"), ("limp", "CLEAN"), ("herd", "INHERIT")) if tok in low), None)
        res = cycle_or_set_line_hygiene(project, parser.audio_engine, mode=mode_arg, apply_to_cast=("personagem" in low))
        return {"ok": bool(res.get("ok")), "action": "HYGIENE_UPDATED", **res}

    if low in ("nivelar", "nivelar vozes", "auto level", "autolevel") or low.startswith(("nivelar ", "auto level ")):
        from backend.services.workstation_pro_service import auto_level_project_dialogues

        scope = "PROJECT" if ("projeto" in low or "historia" in low or "tudo" in low) else "SCENE"
        return {"ok": True, "action": "AUTO_LEVEL_DONE", **auto_level_project_dialogues(project, parser.audio_engine, scope=scope)}

    if low in ("pre-voo", "pre voo", "diagnostico", "preflight", "validar projeto"):
        from backend.services.workstation_pro_service import run_preflight_check

        return {"ok": True, "action": "PREFLIGHT_DONE", **run_preflight_check(project, parser.audio_engine, parser.audio_engine.base_dir)}

    if low in ("mono", "checagem mono", "master mono"):
        from backend.services.workstation_pro_service import update_master_bus_config

        return {"ok": True, "action": "MASTER_UPDATED", **update_master_bus_config(project, parser.audio_engine, mono_check=not bool(project.settings.master_mono_check))}

    if low.startswith(("pronuncia ", "preroll ", "pre-roll ", "pre roll ")):
        from backend.services.echopack_archive_service import handle_lexicon_or_preroll_command

        cmd_res = handle_lexicon_or_preroll_command(project, parser.audio_engine, cmd, low, getattr(parser, "app_state", None))
        if cmd_res is not None:
            return cmd_res

    if low.startswith(("ficha", "metadados")):
        from backend.services.studio_pro_service import update_publication_metadata

        parsed_meta: Dict[str, Any] = {}
        alias_map = {"autor": "author", "diretor": "director", "serie": "series", "episodio": "episode", "ano": "year", "titulo": "title", "sinopse": "synopsis", "copyright": "copyright"}
        for k_raw, v_q, v_u in re.findall(r'([^\s=]+)\s*=\s*(?:"([^"]*)"|([^\s]+))', cmd, flags=re.IGNORECASE):
            val = v_q or v_u
            k_norm = _normalize_text(k_raw)
            if k_norm in alias_map:
                parsed_meta[alias_map[k_norm]] = int(val) if k_norm in ("episodio", "ano") and val.isdigit() else val
        res = update_publication_metadata(project, parsed_meta)
        return {"ok": True, "action": "METADATA_UPDATED", **res}

    return None
