# Role: service
from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional, Tuple


class TelemetrySimulatorKeys:
    """Módulo especialista no processamento e reflexo acústico de teclas na simulação."""

    @staticmethod
    def handle_navigation_and_transport(
        k_lower: str,
        step: Dict[str, Any],
        project: Any,
        audio_engine: Any,
    ) -> Tuple[bool, str]:
        if k_lower in ("space", " "):
            raw_mods = step.get("modifiers") or []
            ctrl = bool(step.get("ctrl")) or ("ctrl" in [str(m).lower() for m in raw_mods])
            if audio_engine and project:
                res = audio_engine.play_story_from_cursor(project, mode="CONTINUOUS" if ctrl else "LINE_ONLY")
                return True, res.get("spoken", "")
            return True, "Reproduzindo áudio."

        if k_lower in ("p",):
            if audio_engine and project:
                audio_engine.preview_cut_boundary_microloop(project)
            return True, ""

        if k_lower in ("arrowdown", "down"):
            if project and hasattr(project, "acts"):
                scenes = [sc for act in project.acts for sc in act.scenes]
                for s_idx, sc in enumerate(scenes):
                    for l_idx, ln in enumerate(sc.lines):
                        if ln.id == project.selected_line_id:
                            if l_idx + 1 < len(sc.lines):
                                nxt = sc.lines[l_idx + 1]
                                project.selected_line_id, project.cursor_ms = nxt.id, nxt.start_ms
                                project.selected_word_id = nxt.words[0].id if nxt.words else None
                                return True, f"Fala de {nxt.speaker}: {nxt.text}"
                            for nxt_sc in scenes[s_idx + 1 :]:
                                project.selected_scene_id = nxt_sc.id
                                if nxt_sc.lines:
                                    nxt = nxt_sc.lines[0]
                                    project.selected_line_id, project.cursor_ms = nxt.id, nxt.start_ms
                                    project.selected_word_id = nxt.words[0].id if nxt.words else None
                                    return True, f"Entrando na {nxt_sc.title}. Fala de {nxt.speaker}: {nxt.text}"
                            return True, ""
                if project.acts and project.acts[0].scenes and project.acts[0].scenes[0].lines:
                    ln0 = project.acts[0].scenes[0].lines[0]
                    project.selected_line_id = ln0.id
                    project.cursor_ms = ln0.start_ms
                    return True, f"Fala de {ln0.speaker}: {ln0.text}"
            return True, ""

        if k_lower in ("arrowup", "up"):
            if project and hasattr(project, "acts"):
                scenes = [sc for act in project.acts for sc in act.scenes]
                for s_idx, sc in enumerate(scenes):
                    for l_idx, ln in enumerate(sc.lines):
                        if ln.id == project.selected_line_id:
                            if l_idx > 0:
                                prev_ln = sc.lines[l_idx - 1]
                                project.selected_line_id, project.cursor_ms = prev_ln.id, prev_ln.start_ms
                                project.selected_word_id = prev_ln.words[0].id if prev_ln.words else None
                                return True, f"Fala de {prev_ln.speaker}: {prev_ln.text}"
                            for prev_sc in reversed(scenes[:s_idx]):
                                project.selected_scene_id = prev_sc.id
                                if prev_sc.lines:
                                    prev_ln = prev_sc.lines[-1]
                                    project.selected_line_id, project.cursor_ms = prev_ln.id, prev_ln.start_ms
                                    project.selected_word_id = prev_ln.words[0].id if prev_ln.words else None
                                    return True, f"Retornando à {prev_sc.title}. Fala de {prev_ln.speaker}: {prev_ln.text}"
                            return True, ""
            return True, ""

        if k_lower in ("arrowright", "right", "arrowleft", "left"):
            is_right = "right" in k_lower
            if audio_engine and project:
                sc, line, _ = audio_engine.find_word_by_id(project, project.selected_word_id)
                if line and line.words:
                    cur_idx = next((i for i, w in enumerate(line.words) if w.id == project.selected_word_id), 0)
                    tgt_idx = min(len(line.words) - 1, cur_idx + 1) if is_right else max(0, cur_idx - 1)
                    target_w = line.words[tgt_idx]
                    project.selected_word_id = target_w.id
                    project.cursor_ms = target_w.start_ms
                    anchored = [e.name for e in (sc.scene_events if sc else []) if e.anchor_word_id == target_w.id]
                    sfx_note = f". Âncora ativa: {', '.join(anchored)}" if anchored else ""
                    return True, f"{target_w.text}{sfx_note}"
            return True, ""

        return False, ""

    @staticmethod
    def handle_anchored_sfx_and_cycles(
        k_lower: str,
        current_focus: str,
        project: Any,
        sim_sfx_idx: int,
    ) -> Tuple[bool, str, str, int]:
        if k_lower in ("tab", "shift+tab"):
            if current_focus == "voice-profile-search-input":
                return True, "Navegando entre campos do Construtor de Perfil de Voz.", current_focus, sim_sfx_idx
            if current_focus == "vst-rack-focus-zone" or current_focus.startswith("panel-vst_rack"):
                from backend.models.project import StemLayer
                chain = (project.stems.get(StemLayer.VOICES).fx_chain if (project and hasattr(project, "stems") and project.stems.get(StemLayer.VOICES)) else [])
                if not chain:
                    return True, "Cadeia vazia. Pressione A, Ctrl+A ou Insert para inserir um plugin.", current_focus, sim_sfx_idx
                return True, f"Plugin 1 de {len(chain)}: {chain[0].name}.", current_focus, sim_sfx_idx
            if project and hasattr(project, "acts"):
                all_scenes = [sc for a in project.acts for sc in a.scenes]
                cur_sc = next((sc for sc in all_scenes if sc.id == project.selected_scene_id), None) or (all_scenes[0] if all_scenes else None)
                events = (getattr(cur_sc, "scene_events", None) or []) if cur_sc else []
                if not events:
                    return True, "Nenhum efeito sonoro ancorado nesta cena. Use a tecla E numa palavra para ancorar um efeito.", current_focus, sim_sfx_idx
                is_shift = k_lower.startswith("shift+")
                new_idx = (len(events) - 1 if sim_sfx_idx <= 0 else sim_sfx_idx - 1) if is_shift else (0 if sim_sfx_idx < 0 else (sim_sfx_idx + 1) % len(events))
                ev = events[new_idx]
                gain_db = float(getattr(ev, "gain_db", 0.0) or 0.0)
                found_ln = None
                found_w = None
                if cur_sc and getattr(ev, "anchor_word_id", None):
                    for ln in cur_sc.lines:
                        for w in ln.words:
                            if w.id == ev.anchor_word_id:
                                found_ln, found_w = ln, w
                                break
                        if found_w:
                            break
                if found_ln and found_w:
                    project.selected_scene_id = cur_sc.id
                    project.selected_line_id = found_ln.id
                    project.selected_word_id = found_w.id
                    project.cursor_ms = found_w.start_ms
                    txt = f'Efeito Ancorado {new_idx + 1} de {len(events)}: {ev.name} na palavra "{found_w.text}" ({found_ln.speaker}, volume {gain_db:+.1f} dB).'
                    return True, txt, current_focus, new_idx
                txt = f"Efeito Ancorado {new_idx + 1} de {len(events)}: {ev.name} na cena (volume {gain_db:+.1f} dB)."
                return True, txt, current_focus, new_idx
            return True, "", current_focus, sim_sfx_idx

        if k_lower in ("ctrl+tab", "control+tab"):
            if project and hasattr(project, "acts"):
                all_scenes = [sc for a in project.acts for sc in a.scenes]
                cur_sc = next((sc for sc in all_scenes if sc.id == project.selected_scene_id), None) or (all_scenes[0] if all_scenes else None)
                events = (getattr(cur_sc, "scene_events", None) or []) if cur_sc else []
                if not events:
                    return True, "Nenhum efeito sonoro ancorado nesta cena. Use a tecla E numa palavra para ancorar um efeito.", current_focus, sim_sfx_idx
                return True, f"Efeitos Sonoros Ancorados na Cena ({len(events)} opções). Digite para pesquisar ou use setas e Enter.", "cycle-dropdown-search-input", sim_sfx_idx
            return True, "", current_focus, sim_sfx_idx

        return False, "", current_focus, sim_sfx_idx

    @staticmethod
    def handle_undo_redo(k_lower: str, app_state: Any) -> Tuple[bool, str]:
        if k_lower in ("ctrl+z", "control+z"):
            if app_state and hasattr(app_state, "undo_stack") and app_state.undo_stack:
                entry = app_state.undo_stack.pop()
                if not hasattr(app_state, "redo_stack"):
                    app_state.redo_stack = []
                app_state.redo_stack.append({"label": entry["label"], "snapshot": copy.deepcopy(app_state.project.model_dump())})
                from backend.models.project import ProjectModel
                app_state.project = ProjectModel.model_validate(entry["snapshot"])
                if hasattr(app_state, "audio_engine") and app_state.audio_engine:
                    app_state.audio_engine.invalidate_mix_cache()
                if hasattr(app_state, "_sync_undo_redo_to_sqlite"):
                    app_state._sync_undo_redo_to_sqlite()
                if hasattr(app_state, "auto_save"):
                    app_state.auto_save()
                return True, f"Desfeito: {entry['label']}."
            return True, "Nada para desfazer."

        if k_lower in ("ctrl+y", "control+y", "ctrl+shift+z", "control+shift+z"):
            if app_state and hasattr(app_state, "redo_stack") and app_state.redo_stack:
                entry = app_state.redo_stack.pop()
                if not hasattr(app_state, "undo_stack"):
                    app_state.undo_stack = []
                app_state.undo_stack.append({"label": entry["label"], "snapshot": copy.deepcopy(app_state.project.model_dump())})
                from backend.models.project import ProjectModel
                app_state.project = ProjectModel.model_validate(entry["snapshot"])
                if hasattr(app_state, "audio_engine") and app_state.audio_engine:
                    app_state.audio_engine.invalidate_mix_cache()
                if hasattr(app_state, "_sync_undo_redo_to_sqlite"):
                    app_state._sync_undo_redo_to_sqlite()
                if hasattr(app_state, "auto_save"):
                    app_state.auto_save()
                return True, f"Refeito: {entry['label']}."
            return True, "Nada para refazer."

        return False, ""
