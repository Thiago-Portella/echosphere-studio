# Role: service
"""Serviço orquestrador profissional: Master, inspetor, pré-voo, Auto-Level, micro-pausa, comping e A/B."""

from __future__ import annotations

from pathlib import Path
import time
from typing import Any, Dict, List, Optional, Set
import soundfile as sf

from backend.engine.dialogue_leveler_policy import comp_word_range_between_takes, compute_dramatic_auto_level_gain, splice_intra_line_word_pause
from backend.engine.mix_anomaly_inspector_policy import scan_mix_anomalies_and_preflight
from backend.models.project import DialogueLine, PluginInstance, ProjectModel, SpatialPreset
from backend.services.echopack_archive_service import record_pro_mutation, toggle_ab_comparison_impl


def _collect_existing_paths(project: ProjectModel, base_dir: Path) -> Set[str]:
    candidates: List[str] = []
    for act in project.acts:
        for sc in act.scenes:
            for ln in sc.lines:
                if ln.audio_path: candidates.append(ln.audio_path)
                for trk in ln.voice_tracks:
                    if trk.audio_file_path: candidates.append(trk.audio_file_path)
            for ev in sc.scene_events:
                if ev.asset_path: candidates.append(ev.asset_path)
    return {raw for raw in candidates if (Path(raw) if Path(raw).is_absolute() else (base_dir / Path(raw))).exists()}


def update_master_bus_config(
    project: ProjectModel, audio_engine: Any, gain_db: Optional[float] = None,
    ceiling_dbtp: Optional[float] = None, target_lufs: Optional[float] = None, mono_check: Optional[bool] = None,
) -> Dict[str, Any]:
    """Atualiza ganho, teto True-Peak, alvo LUFS e verificação Mono do canal Master."""
    record_pro_mutation(project, "Alteração Master Bus", "MASTER_BUS_UPDATE_START", "Preparando Master Bus", save=False)
    st = project.settings
    if gain_db is not None: st.master_gain_db = round(max(-24.0, min(12.0, float(gain_db))), 1)
    if ceiling_dbtp is not None: st.master_ceiling_dbtp = round(max(-6.0, min(-0.1, float(ceiling_dbtp))), 1)
    if target_lufs is not None: project.target_lufs = round(max(-30.0, min(-9.0, float(target_lufs))), 1)
    if mono_check is not None: st.master_mono_check = bool(mono_check)
    audio_engine.invalidate_mix_cache()
    mono_lbl = "MONO ATIVO" if st.master_mono_check else "Estéreo"
    spoken = f"Master Bus: {st.master_gain_db:+.1f} dB, teto {st.master_ceiling_dbtp:.1f} dBTP, alvo {project.target_lufs:.1f} LUFS ({mono_lbl})."
    record_pro_mutation(project, None, "MASTER_BUS_UPDATED", spoken, {"gain_db": st.master_gain_db, "mono": st.master_mono_check})
    return {
        "ok": True, "master_gain_db": st.master_gain_db, "master_ceiling_dbtp": st.master_ceiling_dbtp,
        "target_lufs": project.target_lufs, "master_mono_check": st.master_mono_check, "spoken": spoken,
    }


def _ensure_mix_buffers(project: ProjectModel, audio_engine: Any) -> tuple[Any, Any, Any]:
    v_bus = getattr(audio_engine, "_cached_voice_bus", None)
    bg_bus = getattr(audio_engine, "_cached_bg_bus", None)
    m_bus = getattr(audio_engine, "_cached_mix_master", None)
    if getattr(audio_engine, "_mix_dirty", True) or v_bus is None or bg_bus is None or m_bus is None:
        v_bus, bg_bus, _ = audio_engine.render_full_mix(project)
        m_bus = getattr(audio_engine, "_cached_mix_master", v_bus + bg_bus)
    return v_bus, bg_bus, m_bus


def inspect_mix_anomalies(project: ProjectModel, audio_engine: Any) -> Dict[str, Any]:
    """Analisa picos, antifase e mascaramento voz-fundo gerando pontos navegáveis."""
    v_bus, bg_bus, m_bus = _ensure_mix_buffers(project, audio_engine)
    existing = _collect_existing_paths(project, Path(audio_engine.base_dir))
    res = scan_mix_anomalies_and_preflight(project, v_bus, bg_bus, m_bus, int(audio_engine.sr), existing)
    items = res["mix_anomalies"]
    spoken = f"Inspetor de Mixagem: {len(items)} ponto(s) de atenção." if items else "Mixagem limpa: sem picos ou antifase."
    return {"ok": True, "items": items, "count": len(items), "spoken": spoken}


def run_preflight_check(project: ProjectModel, audio_engine: Any, base_dir: Path) -> Dict[str, Any]:
    """Executa varredura Pré-Voo (F9) de falas em rascunho, assets ausentes e elenco."""
    v_bus, bg_bus, m_bus = _ensure_mix_buffers(project, audio_engine)
    existing = _collect_existing_paths(project, Path(base_dir))
    res = scan_mix_anomalies_and_preflight(project, v_bus, bg_bus, m_bus, int(audio_engine.sr), existing)
    items = res["preflight_issues"]
    spoken = f"Pré-Voo: {len(items)} pendência(s) encontrada(s)." if items else "Pré-Voo aprovado: projeto pronto para exportação."
    return {"ok": True, "items": items, "count": len(items), "spoken": spoken}


def auto_level_project_dialogues(
    project: ProjectModel, audio_engine: Any, scope: str = "SCENE", target_lufs: float = -18.0, line_ids: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Alinha presença vocal preservando sussurros, gritos e distância."""
    sc_upper, id_set = str(scope or "SCENE").upper(), set(line_ids or [])
    all_scenes = [sc for act in project.acts for sc in act.scenes]
    sel_exists = bool(project.selected_scene_id and any(sc.id == project.selected_scene_id for sc in all_scenes))
    target_lines: List[DialogueLine] = [
        ln for sc in all_scenes
        if not (sc_upper == "SCENE" and sel_exists and sc.id != project.selected_scene_id)
        for ln in sc.lines if not getattr(ln, "muted", False) and (not id_set or ln.id in id_set)
    ]
    pending_updates: List[tuple[DialogueLine, float, float]] = []
    for ln in target_lines:
        sig = audio_engine.precompose_line_monitoring_buffer(project, ln)
        if sig is None or sig.size == 0:
            continue
        rep = audio_engine.dsp.measure_mix_health(sig, sig * 0.0)
        lufs = float(rep.get("integrated_lufs", rep.get("lufs_integrated", -24.0)))
        dist = 75.0 if ln.spatial_preset in (SpatialPreset.LEFT_FAR, SpatialPreset.RIGHT_FAR, SpatialPreset.OUTSIDE_ROOM) else 0.0
        new_gain = compute_dramatic_auto_level_gain(lufs, target_lufs, ln.text, distance_pct=dist, current_gain_db=ln.gain_db)
        delta_db = round(new_gain - float(ln.gain_db), 2)
        if abs(delta_db) >= 0.2:
            pending_updates.append((ln, new_gain, delta_db))
    adjusted = len(pending_updates)
    if adjusted:
        record_pro_mutation(project, "Auto-Level Dramático", "AUTO_LEVEL_START", f"Nivelando {adjusted} falas", save=False)
        for ln, new_gain, delta_db in pending_updates:
            spks = {s.strip().upper() for s in (getattr(ln, "speakers", None) or []) if s and s.strip()}
            trk_spks = {(t.speaker or "").strip().upper() for t in ln.voice_tracks if (t.speaker or "").strip()}
            enabled_trks = [t for t in ln.voice_tracks if t.enabled]
            if (len(spks) > 1 or len(trk_spks) > 1) and enabled_trks:
                # Preserva balanço relativo das faixas em coro sem sobrescrever line.gain_db.
                for trk in enabled_trks:
                    trk.gain_db = round(max(-60.0, min(24.0, float(trk.gain_db) + delta_db)), 2)
                    trk.spatial_explicitly_set = True
            else:
                ln.gain_db = new_gain
                for trk in enabled_trks:
                    trk.gain_db = new_gain
    audio_engine.invalidate_mix_cache()
    spoken = f"Auto-Level Dramático concluído: {adjusted} fala(s) nivelada(s) para {target_lufs:.1f} LUFS."
    if adjusted: record_pro_mutation(project, None, "AUTO_LEVEL_VOICES", spoken, {"adjusted": adjusted})
    return {"ok": True, "adjusted_count": adjusted, "evaluated_count": len(target_lines), "spoken": spoken}


def _shift_subsequent_lines(project: ProjectModel, current_line_id: str, delta_ms: int) -> None:
    if delta_ms == 0:
        return
    passed = False
    for act in project.acts:
        for sc in act.scenes:
            for fl in sc.lines:
                if fl.id == current_line_id:
                    passed = True
                    continue
                if passed:
                    fl.start_ms = max(0, fl.start_ms + delta_ms)
                    fl.end_ms = max(fl.start_ms + 50, fl.end_ms + delta_ms)
                    seen: Set[int] = set()
                    for fw in fl.words:
                        fw.start_ms = max(fl.start_ms, fw.start_ms + delta_ms)
                        fw.end_ms = max(fw.start_ms + 20, fw.end_ms + delta_ms)
                        seen.add(id(fw))
                    for trk in fl.voice_tracks:
                        for tw in (*trk.words, *getattr(trk, "unaligned_words", ())):
                            if id(tw) not in seen:
                                tw.start_ms = max(fl.start_ms, tw.start_ms + delta_ms)
                                tw.end_ms = max(tw.start_ms + 20, tw.end_ms + delta_ms)
                                seen.add(id(tw))
                    for mk in fl.acoustic_markers:
                        mk.start_ms = max(fl.start_ms, mk.start_ms + delta_ms)
                        mk.end_ms = max(mk.start_ms + 20, mk.end_ms + delta_ms)


def _delegate_line_pause(
    project: ProjectModel, audio_engine: Any, line_id: str, delta_ms: int, auto_preview: bool,
) -> Dict[str, Any]:
    before_snap = project.model_dump()
    res = audio_engine.adjust_line_dramatic_pause(project, line_id=line_id, delta_ms=delta_ms, auto_preview=auto_preview)
    no_op = bool(res.get("hit_limit") and int(res.get("shift_ms", 0) or 0) == 0)
    if res.get("ok") and not no_op:
        from backend.main import state as app_state
        if getattr(app_state, "project", None) is project:
            app_state.push_undo("Ajuste de pausa dramática da fala", snapshot_override=before_snap)
        record_pro_mutation(project, None, "LINE_DRAMATIC_PAUSE", res.get("spoken", ""), {"line_id": line_id, "shift_ms": res.get("shift_ms", 0)})
    return res


def adjust_contextual_word_or_line_timing(
    project: ProjectModel, audio_engine: Any, line_id: str, word_id: Optional[str], delta_ms: int, auto_preview: bool = True,
) -> Dict[str, Any]:
    """Ajusta pausa interna antes da 2ª+ palavra ou delega pausa da fala se estiver na 1ª palavra."""
    _, ln = audio_engine.find_line_by_id(project, line_id)
    if ln is None:
        return {"ok": False, "spoken": "Fala não encontrada."}
    w_idx = next((i for i, w in enumerate(ln.words) if w.id == word_id), 0)
    if w_idx <= 0 or len(ln.words) < 2:
        return _delegate_line_pause(project, audio_engine, line_id, delta_ms, auto_preview)
    raw_audio = audio_engine._load_wav_cached(ln.audio_path) if ln.audio_path else None
    if raw_audio is None or raw_audio.shape[0] < 32:
        return _delegate_line_pause(project, audio_engine, line_id, delta_ms, auto_preview)

    merged, new_words, applied_ms = splice_intra_line_word_pause(raw_audio, ln.words, ln.start_ms, w_idx, delta_ms, int(audio_engine.sr))
    if applied_ms == 0:
        limit_msg = "Limite mínimo de pausa entre palavras atingido."
        return {"ok": True, "applied_ms": 0, "hit_limit": True, "limit_spoken": limit_msg, "spoken": limit_msg}
    record_pro_mutation(project, "Micro-pausa entre palavras", "INTRA_WORD_PAUSE_START", f"Fala {ln.id}", save=False)
    dest = Path(audio_engine.base_dir) / "assets" / "audio" / f"take_{ln.id}_wpause_{int(time.time() * 1000)}.wav"
    dest.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(dest), merged, int(audio_engine.sr))
    audio_engine._wav_ram_cache[str(dest)] = merged
    old_end_ms = ln.end_ms
    ln.audio_path, ln.cache_hash, ln.words = str(dest), None, new_words
    ln.end_ms = ln.start_ms + int(round((merged.shape[0] / float(audio_engine.sr)) * 1000.0))
    act_trk = ln.get_active_track() if hasattr(ln, "get_active_track") else None
    if act_trk:
        act_trk.audio_file_path, act_trk.cache_hash = str(dest), None
        act_trk.words, act_trk.duration_ms = [w.model_copy() for w in new_words], ln.end_ms - ln.start_ms
    _shift_subsequent_lines(project, ln.id, ln.end_ms - old_end_ms)
    audio_engine.invalidate_mix_cache()
    spoken = f"Pausa antes de '{new_words[w_idx].text}' ajustada ({applied_ms:+d} ms)."
    record_pro_mutation(project, None, "INTRA_WORD_PAUSE", spoken, {"line_id": ln.id, "applied_ms": applied_ms})
    if auto_preview and w_idx < len(new_words):
        s0 = max(0, int(audio_engine.sr * (max(0, new_words[w_idx - 1].start_ms - ln.start_ms) / 1000.0)))
        s1 = min(merged.shape[0], int(audio_engine.sr * ((new_words[w_idx].end_ms - ln.start_ms + 180) / 1000.0)))
        if s1 > s0 + 64: audio_engine._play_buffer_nonblocking(merged[s0:s1].copy(), abs_start_ms=None, loop=False)
    return {"ok": True, "applied_ms": applied_ms, "mode": "INTRA_WORD_PAUSE", "spoken": spoken}


def comp_selected_words_from_take(
    project: ProjectModel, audio_engine: Any, line_id: str, donor_track_id: Optional[str], start_word_id: str, end_word_id: str, auto_preview: bool = True,
) -> Dict[str, Any]:
    """Costura apenas o trecho de palavras selecionado usando áudio do take doador."""
    _, ln = audio_engine.find_line_by_id(project, line_id)
    if ln is None or len(ln.voice_tracks) < 2:
        return {"ok": False, "spoken": "Esta fala precisa de 2 ou mais takes para fazer comping."}
    primary = ln.get_active_track() or ln.voice_tracks[0]
    others = [t for t in ln.voice_tracks if t.id != primary.id]
    donor = next((t for t in others if donor_track_id and t.id == donor_track_id), others[0] if others else None)
    if donor is None or not primary.audio_file_path or not donor.audio_file_path:
        return {"ok": False, "spoken": "Take doador sem arquivo de áudio válido."}
    p_audio, d_audio = audio_engine._load_wav_cached(primary.audio_file_path), audio_engine._load_wav_cached(donor.audio_file_path)
    if p_audio is None or d_audio is None:
        return {"ok": False, "spoken": "Falha ao carregar takes do disco."}

    record_pro_mutation(project, "Comping de trecho", "WORD_COMPING_START", f"Fala {ln.id}", save=False)
    a = next((i for i, w in enumerate(ln.words) if w.id == start_word_id), 0)
    b = next((i for i, w in enumerate(ln.words) if w.id == end_word_id), a)
    merged, new_words = comp_word_range_between_takes(p_audio, ln.words, d_audio, donor.words or ln.words, ln.start_ms, min(a, b), max(a, b), int(audio_engine.sr))
    dest = Path(audio_engine.base_dir) / "assets" / "audio" / f"take_{ln.id}_comp_{int(time.time() * 1000)}.wav"
    dest.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(dest), merged, int(audio_engine.sr))
    audio_engine._wav_ram_cache[str(dest)] = merged
    old_end = ln.end_ms
    ln.audio_path, ln.cache_hash, ln.words = str(dest), None, new_words
    ln.end_ms = ln.start_ms + int(round((merged.shape[0] / float(audio_engine.sr)) * 1000.0))
    primary.audio_file_path, primary.cache_hash, primary.words = str(dest), None, [w.model_copy() for w in new_words]
    primary.duration_ms = max(50, ln.end_ms - ln.start_ms)
    _shift_subsequent_lines(project, ln.id, ln.end_ms - old_end)
    audio_engine.invalidate_mix_cache()
    spoken = f"Comping aplicado com trecho de '{donor.label}'."
    record_pro_mutation(project, None, "WORD_COMPING_APPLIED", spoken, {"line_id": ln.id, "donor": donor.label})
    if auto_preview: audio_engine.play_story_from_cursor(project, cursor_ms=ln.start_ms, mode="LINE_ONLY", line_id=ln.id)
    return {"ok": True, "donor_label": donor.label, "spoken": spoken}


def toggle_ab_comparison_slot(project: ProjectModel, audio_engine: Any, scope_key: str, action: str = "TOGGLE", target_chain: Optional[List[PluginInstance]] = None) -> Dict[str, Any]:
    """Salva e alterna estados A/B no Mixer ou na cadeia de efeitos VST ativa."""
    return toggle_ab_comparison_impl(project, audio_engine, scope_key, action=action, target_chain=target_chain)
