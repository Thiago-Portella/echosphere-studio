# Role: service
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple


class TelemetrySimulatorCmds:
    """Módulo especialista para atalhos alternativos, volumes, tempos, seleções e exclusões."""

    @staticmethod
    def handle_alt_shortcuts(
        k_lower: str, panel: str, project: Any, audio_engine: Any,
        sel_line_anchor: Optional[int], sel_line_focus: Optional[int],
        sel_word_anchor: Optional[int], sel_word_focus: Optional[int], sel_word_line_id: Optional[str],
    ) -> Tuple[bool, str, str, str]:
        if not k_lower.startswith("alt+"):
            return False, "", panel, ""
        panel_map = {"1": "SCRIPT", "2": "SCRIPT", "3": "MIXER", "4": "VST_RACK", "5": "SETTINGS"}
        panel_num = k_lower.replace("alt+", "")
        if panel_num in panel_map:
            new_p = panel_map[panel_num]
            return True, f"Painel {new_p} ativado.", new_p, f"panel-{new_p.lower()}-focus"
        if panel_num in ("arrowup", "up", "arrowdown", "down", "shift+arrowup", "shift+up", "shift+arrowdown", "shift+down"):
            delta_db = (3.0 if "shift" in panel_num else 1.0) * (1.0 if "up" in panel_num else -1.0)
            from backend.main import ScriptAdjustVolumeRequest, adjust_script_volume
            sel_kind, s_wid, e_wid, l_ids = "none", None, None, None
            if sel_line_anchor is not None and sel_line_focus is not None and project and hasattr(project, "acts"):
                flat = [ln for a in project.acts for sc in a.scenes for ln in sc.lines]
                if flat:
                    lo, hi = min(sel_line_anchor, sel_line_focus), max(sel_line_anchor, sel_line_focus)
                    sel_kind, l_ids = "lines", [ln.id for ln in flat[lo : hi + 1]]
            elif sel_word_anchor is not None and sel_word_focus is not None and sel_word_line_id and audio_engine and project:
                _, w_ln = audio_engine.find_line_by_id(project, sel_word_line_id)
                if w_ln and w_ln.words:
                    lo, hi = min(sel_word_anchor, sel_word_focus), max(sel_word_anchor, sel_word_focus)
                    sel_kind, s_wid, e_wid = "words", w_ln.words[lo].id, w_ln.words[hi].id
            res = adjust_script_volume(ScriptAdjustVolumeRequest(
                line_id=getattr(project, "selected_line_id", None) if project else None,
                word_id=getattr(project, "selected_word_id", None) if project else None,
                delta_db=delta_db, selection_kind=sel_kind, start_word_id=s_wid, end_word_id=e_wid,
                line_ids=l_ids, active_panel=panel, auto_preview=False,
            ))
            return True, res.get("limit_spoken") if res.get("hit_limit") else "", panel, ""
        if panel_num in ("arrowleft", "left", "arrowright", "right", "shift+arrowleft", "shift+left", "shift+arrowright", "shift+right"):
            delta_ms = (500 if "shift" in panel_num else 100) * (1 if "right" in panel_num else -1)
            from backend.main import ScriptAdjustTimingRequest, adjust_script_timing
            res = adjust_script_timing(ScriptAdjustTimingRequest(
                line_id=getattr(project, "selected_line_id", None) if project else None,
                delta_ms=delta_ms, auto_preview=False, active_panel=panel,
            ))
            return True, res.get("limit_spoken") if res.get("hit_limit") else "", panel, ""
        if panel_num in ("c",):
            return True, "Gerenciador de Cenas aberto. Use Setas para navegar, Insert para nova cena, D para dividir, M para fundir, Alt+Cima/Baixo para reordenar e Enter para ir à cena.", panel, "scene-manager-list"
        return False, "", panel, ""

    @staticmethod
    def handle_deletions(
        k_lower: str, project: Any, audio_engine: Any, app_state: Any, panel: str,
        sel_line_anchor: Optional[int], sel_line_focus: Optional[int],
    ) -> Tuple[bool, str, Optional[int], Optional[int]]:
        if panel == "VST_RACK" and k_lower in ("delete", "backspace", "ctrl+delete", "control+delete", "ctrl+backspace", "control+backspace"):
            from backend.models.project import StemLayer
            from backend.main import VstRemovePluginRequest, remove_plugin_from_layer
            if project and hasattr(project, "stems"):
                voices_bus = project.stems.get(StemLayer.VOICES)
                chain = voices_bus.fx_chain if voices_bus else []
                if k_lower in ("ctrl+delete", "control+delete") and chain:
                    cnt = len(chain)
                    for p in list(reversed(chain)):
                        remove_plugin_from_layer(VstRemovePluginRequest(layer=StemLayer.VOICES, instance_id=p.instance_id, active_panel="VST_RACK"))
                    return True, f"{cnt} plugins removidos da camada VOICES.", sel_line_anchor, sel_line_focus
                if chain:
                    res = remove_plugin_from_layer(VstRemovePluginRequest(layer=StemLayer.VOICES, instance_id=chain[0].instance_id, active_panel="VST_RACK"))
                    return True, res.get("spoken", "Plugin removido da cadeia."), sel_line_anchor, sel_line_focus
            return True, "Nenhum plugin na cadeia desta camada nem em camadas superiores para remover.", sel_line_anchor, sel_line_focus
        if k_lower in ("ctrl+backspace", "control+backspace", "delete", "backspace") and sel_line_anchor is not None and sel_line_focus is not None and project and hasattr(project, "acts"):
            from backend.main import delete_lines_from_project
            flat = [ln for a in project.acts for sc in a.scenes for ln in sc.lines]
            lo, hi = min(sel_line_anchor, sel_line_focus), max(sel_line_anchor, sel_line_focus)
            t_ids = [ln.id for ln in flat[lo : hi + 1]]
            if app_state and hasattr(app_state, "push_undo") and t_ids:
                app_state.push_undo("Exclusão de fala" if len(t_ids) == 1 else f"Exclusão de {len(t_ids)} falas")
            res = delete_lines_from_project(project, t_ids, audio_engine)
            return True, res.get("spoken", "Fala apagada."), None, None
        if k_lower in ("ctrl+backspace", "control+backspace") and project and hasattr(project, "acts"):
            from backend.main import delete_lines_from_project
            t_ids = [project.selected_line_id] if getattr(project, "selected_line_id", None) else []
            if app_state and hasattr(app_state, "push_undo") and t_ids:
                app_state.push_undo("Exclusão de fala")
            res = delete_lines_from_project(project, t_ids, audio_engine)
            return True, res.get("spoken", "Fala apagada."), None, None
        if k_lower in ("shift+delete", "shift+del"):
            from backend.main import SfxRemoveRequest, remove_anchored_sfx
            res = remove_anchored_sfx(SfxRemoveRequest(
                word_id=getattr(project, "selected_word_id", None) if project else None,
                scene_id=getattr(project, "selected_scene_id", None) if project else None,
                active_panel=panel,
            ))
            return True, res.get("spoken", ""), sel_line_anchor, sel_line_focus
        if k_lower in ("delete", "backspace") and audio_engine and project:
            res = audio_engine.delete_word_or_selection_with_ripple(project)
            return True, res.get("spoken", ""), sel_line_anchor, sel_line_focus
        return False, "", sel_line_anchor, sel_line_focus

    @staticmethod
    def handle_shift_arrows(
        k_lower: str, audio_engine: Any, project: Any,
        sel_l_anc: Optional[int], sel_l_foc: Optional[int],
        sel_w_anc: Optional[int], sel_w_foc: Optional[int], sel_w_lid: Optional[str],
    ) -> Tuple[bool, str, Optional[int], Optional[int], Optional[int], Optional[int], Optional[str]]:
        if k_lower in ("shift+arrowright", "shift+right", "shift+arrowleft", "shift+left"):
            step_dir = 1 if "right" in k_lower else -1
            if audio_engine and project:
                _, line, _ = audio_engine.find_word_by_id(project, project.selected_word_id)
                if line is None:
                    _, line = audio_engine.find_line_by_id(project, project.selected_line_id)
                if line and line.words:
                    cur_idx = next((i for i, w in enumerate(line.words) if w.id == project.selected_word_id), 0)
                    if sel_w_anc is None or sel_w_lid != line.id:
                        sel_w_anc, sel_w_foc, sel_w_lid = cur_idx, cur_idx, line.id
                    sel_w_foc = max(0, min(len(line.words) - 1, (sel_w_foc or 0) + step_dir))
                    lo, hi = min(sel_w_anc, sel_w_foc), max(sel_w_anc, sel_w_foc)
                    span = line.words[lo : hi + 1]
                    project.selected_word_id = line.words[sel_w_foc].id
                    project.selected_line_id = line.id
                    project.cursor_ms = line.words[sel_w_foc].start_ms
                    project.selection_start_ms, project.selection_end_ms = span[0].start_ms, span[-1].end_ms
                    label = "palavra" if len(span) == 1 else "palavras"
                    return True, f'Selecionado: "{" ".join(w.text for w in span)}" ({len(span)} {label})', sel_l_anc, sel_l_foc, sel_w_anc, sel_w_foc, sel_w_lid
            return True, "Seleção de palavras estendida.", sel_l_anc, sel_l_foc, sel_w_anc, sel_w_foc, sel_w_lid
        if k_lower in ("shift+arrowdown", "shift+down", "shift+arrowup", "shift+up") and project and hasattr(project, "acts"):
            flat = [ln for a in project.acts for sc in a.scenes for ln in sc.lines]
            if flat:
                cur_idx = next((i for i, ln in enumerate(flat) if ln.id == project.selected_line_id), 0)
                if sel_l_anc is None:
                    sel_l_anc, sel_l_foc = cur_idx, cur_idx
                sel_l_foc = max(0, min(len(flat) - 1, (sel_l_foc or 0) + (1 if "down" in k_lower else -1)))
                lo, hi = min(sel_l_anc, sel_l_foc), max(sel_l_anc, sel_l_foc)
                focus_ln = flat[sel_l_foc]
                project.selected_line_id = focus_ln.id
                project.cursor_ms = focus_ln.start_ms
                if focus_ln.words:
                    project.selected_word_id = focus_ln.words[0].id
                n_sel = hi - lo + 1
                return True, "1 fala selecionada" if n_sel == 1 else f"{n_sel} falas selecionadas", sel_l_anc, sel_l_foc, sel_w_anc, sel_w_foc, sel_w_lid
        return False, "", sel_l_anc, sel_l_foc, sel_w_anc, sel_w_foc, sel_w_lid

    @staticmethod
    def inspect_line_info(audio_engine: Any, project: Any) -> str:
        line = None
        if audio_engine and project and getattr(project, "selected_line_id", None):
            _, line = audio_engine.find_line_by_id(project, project.selected_line_id)
        if line is None:
            return "Nenhuma fala selecionada."
        spk_k = (line.speakers[0] if line.speakers else line.speaker or "").strip().upper()
        cast = project.voice_cast.get(spk_k) if (project and spk_k) else None
        v_name = cast.voice_name if cast else "voz padrão"
        tag_m = re.match(r"^\s*((?:\[[^\]]*\]\s*)+)", line.text or "")
        tags = re.findall(r"\[([^\]]*)\]", tag_m.group(1)) if tag_m else []
        tags_txt = ", ".join(tags) if tags else "nenhuma"
        return f"Fala de {line.speaker}. Voz: {v_name}. Volume: {float(getattr(line, 'gain_db', 0.0) or 0.0):+.1f} dB. Tags de instrução: {tags_txt}."
