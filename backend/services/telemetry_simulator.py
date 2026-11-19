# Role: service
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional, Tuple
from backend.services.telemetry_simulator_keys import TelemetrySimulatorKeys
from backend.services.telemetry_simulator_cmds import TelemetrySimulatorCmds


class TelemetrySimulator:
    """Orquestrador de execução de passos da simulação de diagnósticos."""

    def __init__(
        self,
        record_callback: Callable[[Dict[str, Any], bool], Any],
        flag_bug_callback: Optional[Callable[[str, str, int, Dict[str, Any]], Any]] = None,
    ) -> None:
        self.record_callback = record_callback
        self.flag_bug_callback = flag_bug_callback

    def run(
        self,
        project: Any,
        audio_engine: Any,
        command_parser: Any,
        steps: List[Dict[str, Any]],
        scenario_name: str = "Simulação de Diagnóstico",
        app_state: Any = None,
        trace_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        if app_state is None and command_parser and hasattr(command_parser, "app_state"):
            app_state = command_parser.app_state

        results, all_anomalies, spoken_transcript = [], [], []
        current_focus = "script-timeline-focus-zone"
        sel_w_anc, sel_w_foc, sel_w_lid = None, None, None
        sel_l_anc, sel_l_foc = None, None
        sim_sfx_idx = -1

        for idx, step in enumerate(steps, start=1):
            action = str(step.get("action") or step.get("step_type") or "KEY").upper()
            key, cmd = step.get("key") or step.get("key_combo"), step.get("command") or step.get("command_text")
            target_id = step.get("target_id") if step.get("target_id") is not None else step.get("active_element_id")
            panel, anomalies, spoken = step.get("active_panel") or "SCRIPT", [], ""

            if target_id is not None:
                if str(target_id).strip().lower() in ("", "body", "document.body", "null"):
                    msg = f"ALERTA DE FOCO ÓRFÃO no passo {idx}: elemento '{target_id}'"
                    anomalies.append(msg); all_anomalies.append(msg)
                    self._record_anomaly(msg, panel, project, step, idx)
                else:
                    current_focus = target_id

            if action in ("KEY", "KEY_PRESS"):
                k_lower = str(key or "").strip().lower()
                h_nav, spk_nav = TelemetrySimulatorKeys.handle_navigation_and_transport(k_lower, step, project, audio_engine)
                if h_nav:
                    spoken = spk_nav
                elif k_lower in ("tab", "shift+tab", "ctrl+tab", "control+tab"):
                    _, spoken, current_focus, sim_sfx_idx = TelemetrySimulatorKeys.handle_anchored_sfx_and_cycles(k_lower, current_focus, project, sim_sfx_idx)
                elif k_lower in ("ctrl+z", "control+z", "ctrl+y", "control+y", "ctrl+shift+z", "control+shift+z"):
                    _, spoken = TelemetrySimulatorKeys.handle_undo_redo(k_lower, app_state)
                elif k_lower.startswith("alt+"):
                    h_alt, spk_alt, panel, new_foc = TelemetrySimulatorCmds.handle_alt_shortcuts(
                        k_lower, panel, project, audio_engine, sel_l_anc, sel_l_foc, sel_w_anc, sel_w_foc, sel_w_lid
                    )
                    if h_alt:
                        spoken = spk_alt
                        if new_foc: current_focus = new_foc
                    else:
                        anomalies.append(f"Tecla '{key}' não tratada (<100ms sem resposta)")
                        all_anomalies.append(anomalies[-1])
                        self._record_anomaly(anomalies[-1], panel, project, step, idx, key=key)
                elif k_lower in ("ctrl+backspace", "control+backspace", "ctrl+delete", "control+delete", "shift+delete", "shift+del", "delete", "backspace"):
                    _, spoken, sel_l_anc, sel_l_foc = TelemetrySimulatorCmds.handle_deletions(k_lower, project, audio_engine, app_state, panel, sel_l_anc, sel_l_foc)
                elif k_lower in ("f12",):
                    note = str(step.get("note", "Marcador de simulação"))
                    c_ms = getattr(project, "cursor_ms", 0) if project else 0
                    p_snap = project.model_dump() if (project and hasattr(project, "model_dump")) else {}
                    if self.flag_bug_callback:
                        evt_bug = self.flag_bug_callback(note, panel, c_ms, p_snap)
                        summary_txt = getattr(evt_bug, "summary", f"MARCADOR DE BUG DO USUÁRIO (F12): {note}")
                    else:
                        summary_txt = f"MARCADOR DE BUG DO USUÁRIO (F12): {note}"
                    spoken = f"Marcador de Bug F12 gravado para o Agente de IA: {summary_txt}"
                elif k_lower in ("home", "end", "ctrl+home", "control+home", "ctrl+end", "control+end", "shift+home", "shift+end", "ctrl+shift+home", "control+shift+home", "ctrl+shift+end", "control+shift+end"):
                    spoken, sel_l_anc, sel_l_foc, sel_w_anc, sel_w_foc, sel_w_lid = self._handle_home_end(k_lower, step, project, sel_l_anc, sel_l_foc, sel_w_anc, sel_w_foc, sel_w_lid)
                elif k_lower in ("escape", "esc"):
                    spoken, current_focus, panel = self._handle_escape(current_focus, project, panel)
                    sel_w_anc, sel_w_foc, sel_l_anc, sel_l_foc = None, None, None, None
                elif k_lower.startswith("shift+arrow") or k_lower in ("shift+right", "shift+left", "shift+down", "shift+up"):
                    _, spoken, sel_l_anc, sel_l_foc, sel_w_anc, sel_w_foc, sel_w_lid = TelemetrySimulatorCmds.handle_shift_arrows(
                        k_lower, audio_engine, project, sel_l_anc, sel_l_foc, sel_w_anc, sel_w_foc, sel_w_lid
                    )
                elif k_lower in ("a", "ctrl+a", "control+a", "shift+a") and panel == "VST_RACK":
                    if k_lower == "shift+a":
                        spoken = "Próximo plugin inserido na cadeia VST."
                    else:
                        current_focus = "cycle-dropdown-search-input"
                        spoken = "Inserir Plugin do Catálogo aberto. Digite para filtrar ou Enter para inserir."
                elif k_lower in ("a", "shift+a"):
                    spoken = self._handle_chorus_align(k_lower, panel, audio_engine, project, app_state)
                elif k_lower in ("ctrl+a", "control+a"):
                    current_focus = "cycle-dropdown-search-input"
                    spoken = "Menu de Sotaque aberto. Digite para filtrar opções ou use setas e Enter." if panel == "COMMUNITY_VOICES" else "Menu de Alinhamento de Coro aberto. Digite para filtrar 3 opções (Técnica 1 Frases, Técnica 3 Sub-blocos, Original) ou use setas e Enter."
                elif k_lower in ("u",):
                    spoken = "Fila de geração vazia."
                elif k_lower in ("h",):
                    current_focus = "script-timeline-focus-zone"
                    spoken = TelemetrySimulatorCmds.inspect_line_info(audio_engine, project)
                elif k_lower in ("insert", "shift+insert") and panel == "VST_RACK":
                    current_focus = "cycle-dropdown-search-input"
                    spoken = "Inserir Plugin do Catálogo aberto. Digite para filtrar ou Enter para inserir."
                elif k_lower in ("insert", "shift+insert"):
                    current_focus = "insert-lines-textarea"
                    line = audio_engine.find_line_by_id(project, project.selected_line_id)[1] if (audio_engine and project and getattr(project, "selected_line_id", None)) else None
                    spoken = f"Inserir falas {'antes' if k_lower.startswith('shift+') else 'depois'} da fala de {line.speaker if line else 'NARRADOR'}. Digite o roteiro e pressione Ctrl+Enter para confirmar ou Escape para cancelar."
                elif k_lower == "v":
                    current_focus = "voice-catalog-search-input"
                    spoken = "Hub de Vozes ElevenLabs aberto (0 créditos). Aba 1: Minhas Vozes Salvas."
                elif k_lower in ("ctrl+1", "control+1", "ctrl+2", "control+2", "ctrl+3", "control+3") and panel in ("VOICE_EXPLORER", "VOICE_DESIGN", "SCRIPT"):
                    idx_tab = "1" if "1" in k_lower else ("2" if "2" in k_lower else "3")
                    map_tab = {"1": ("voice-catalog-search-input", "Aba 1: Minhas Vozes Salvas ativada."), "2": ("community-voice-search-input", "Aba 2: Biblioteca da Comunidade ativada."), "3": ("voice-design-prompt-input", "Aba 3: Criar Voz por Prompt (Voice Design) ativada.")}
                    current_focus, spoken = map_tab[idx_tab]
                elif k_lower in ("f6", "ctrl+p", "control+p") and (panel in ("VOICE_EXPLORER", "VOICE_DESIGN") or current_focus in ("voice-design-prompt-input", "voice-design-sample-text-input")):
                    current_focus = "voice-profile-search-input"
                    spoken = "Construtor de Perfil de Voz aberto (5 seções, 14 atributos). Use Tab para navegar entre os campos, Setas e Espaço nas listas de seleção e Ctrl+Enter para aplicar ao Prompt."
                else:
                    anomalies.append(f"Tecla '{key}' não tratada (<100ms sem resposta)")
                    all_anomalies.append(anomalies[-1])
                    self._record_anomaly(anomalies[-1], panel, project, step, idx, key=key)

            elif action in ("CMD", "COMMAND"):
                cmd_clean = str(cmd or "").strip()
                spoken = "" if not cmd_clean else (command_parser.execute(cmd_clean, project).get("spoken", "") if (command_parser and project) else f"Comando '{cmd_clean}' executado.")
            elif action in ("FOCUS", "FOCUS_CHANGE"):
                if target_id and target_id.lower() not in ("", "body", "document.body", "null"):
                    spoken, current_focus = f"Foco direcionado para #{target_id}.", target_id
            else:
                anomalies.append(f"Ação '{action}' não suportada pelo simulador")
                all_anomalies.append(anomalies[-1])
                self._record_anomaly(anomalies[-1], panel, project, step, idx)

            if spoken: spoken_transcript.append(spoken)
            step_res = {"step": idx, "action": action, "key": key, "command": cmd, "spoken": spoken, "active_element_id": current_focus, "focus_after": current_focus, "cursor_ms_after": getattr(project, "cursor_ms", 0) if project else 0, "anomalies": anomalies}
            results.append(step_res)
            if step.get("record_in_flight_recorder", True):
                evt_trace = step.get("trace_id") or trace_id
                self.record_callback({"category": "SIMULATION_STEP", "source": "SIMULATOR", "trace_id": evt_trace, "active_panel": panel, "active_element_id": current_focus, "key_combo": key, "nvda_spoken_text": spoken, "cursor_ms": getattr(project, "cursor_ms", 0) if project else 0, "summary": f"Simulação [{action}]: {key or cmd or target_id} -> {spoken}", "details": {"step": step, "result": step_res}}, True)

        return {"status": "ok", "ok": True, "scenario_name": scenario_name, "total_steps": len(steps), "results": results, "spoken_transcript": spoken_transcript, "anomalies_detected": len(all_anomalies), "anomalies": all_anomalies, "final_cursor_ms": getattr(project, "cursor_ms", 0) if project else 0, "final_focused_element_id": current_focus}

    def _record_anomaly(self, msg: str, panel: str, project: Any, step: Dict[str, Any], idx: int, key: Optional[str] = None) -> None:
        self.record_callback({"category": "ANOMALY", "source": "SIMULATOR", "active_panel": panel, "key_combo": key, "cursor_ms": getattr(project, "cursor_ms", 0) if project else 0, "summary": f"ALERTA DE ANOMALIA: {msg}", "details": {"step": step, "step_index": idx}}, True)

    def _handle_escape(self, current_focus: str, project: Any, panel: str = "SCRIPT") -> Tuple[str, str, str]:
        if current_focus == "voice-profile-search-input":
            return "Construtor de Perfil de Voz fechado. De volta ao campo de Prompt do Voice Design.", "voice-design-prompt-input", panel
        if panel == "VST_RACK" and current_focus != "cycle-dropdown-search-input":
            return "De volta ao Roteiro Vivo.", "script-timeline-focus-zone", "SCRIPT"
        if current_focus in ("insert-lines-textarea", "cycle-dropdown-search-input", "cmd-palette-input"):
            current_focus = "vst-rack-focus-zone" if panel == "VST_RACK" else "script-timeline-focus-zone"
        had_sel = bool(project and getattr(project, "selection_start_ms", None) is not None and getattr(project, "selection_end_ms", None) is not None)
        if project is not None:
            project.selection_start_ms, project.selection_end_ms = None, None
        return ("Seleção removida." if had_sel else "Nenhuma seleção ativa."), current_focus, panel

    def _handle_chorus_align(self, k_lower: str, panel: str, audio_engine: Any, project: Any, app_state: Any) -> str:
        if panel == "SCRIPT" and audio_engine and project and getattr(project, "selected_line_id", None):
            if app_state and hasattr(app_state, "push_undo"):
                app_state.push_undo(f"Alinhar coro ({project.selected_line_id})")
            res = audio_engine.align_multi_track_chorus(project, line_id=project.selected_line_id, direction=-1 if k_lower == "shift+a" else 1, auto_play=False)
            if not res.get("ok") and app_state and getattr(app_state, "undo_stack", None):
                app_state.undo_stack.pop()
            return res.get("spoken", "Alinhamento de coro alternado.")
        return "Alinhamento de coro alternado."

    def _handle_home_end(self, k_lower: str, step: Dict[str, Any], project: Any, sel_l_anc: Optional[int], sel_l_foc: Optional[int], sel_w_anc: Optional[int], sel_w_foc: Optional[int], sel_w_lid: Optional[str]) -> Tuple[str, Optional[int], Optional[int], Optional[int], Optional[int], Optional[str]]:
        raw_mods = [str(m).lower() for m in (step.get("modifiers") or [])]
        is_ctrl = bool(step.get("ctrl")) or ("ctrl" in k_lower) or ("control" in k_lower) or ("ctrl" in raw_mods) or ("control" in raw_mods)
        is_shift = bool(step.get("shift")) or ("shift" in k_lower) or ("shift" in raw_mods)
        is_end = k_lower.endswith("end")
        if not (project and hasattr(project, "acts")):
            return "", sel_l_anc, sel_l_foc, sel_w_anc, sel_w_foc, sel_w_lid
        all_scenes = [sc for a in project.acts for sc in a.scenes]
        cur_sc = next((sc for sc in all_scenes if sc.id == project.selected_scene_id), None) or (all_scenes[0] if all_scenes else None)
        cur_ln = next((ln for ln in cur_sc.lines if ln.id == project.selected_line_id), cur_sc.lines[0] if (cur_sc and cur_sc.lines) else None) if cur_sc else None
        if is_ctrl and is_shift and cur_sc and cur_sc.lines and cur_ln:
            flat = [ln for sc in all_scenes for ln in sc.lines]
            cur_g = next((i for i, ln in enumerate(flat) if ln.id == cur_ln.id), 0)
            if sel_l_anc is None: sel_l_anc = cur_g
            target_ln = cur_sc.lines[-1] if is_end else cur_sc.lines[0]
            sel_l_foc = next((i for i, ln in enumerate(flat) if ln.id == target_ln.id), cur_g)
            lo, hi = min(sel_l_anc, sel_l_foc), max(sel_l_anc, sel_l_foc)
            project.selected_scene_id, project.selected_line_id = cur_sc.id, target_ln.id
            if target_ln.words:
                w_tgt = target_ln.words[-1] if is_end else target_ln.words[0]
                project.selected_word_id, project.cursor_ms = w_tgt.id, w_tgt.start_ms
            else: project.cursor_ms = target_ln.start_ms
            project.selection_start_ms, project.selection_end_ms = flat[lo].start_ms, flat[hi].end_ms
            n_sel = hi - lo + 1
            return f"{'Fim da ' if is_end else 'Início da '}{cur_sc.title}. {target_ln.speaker}: {target_ln.text} — {'1 fala selecionada' if n_sel == 1 else f'{n_sel} falas selecionadas'}.", sel_l_anc, sel_l_foc, sel_w_anc, sel_w_foc, sel_w_lid
        if is_ctrl and cur_sc and cur_sc.lines:
            target_ln = cur_sc.lines[-1] if is_end else cur_sc.lines[0]
            target_idx = (len(cur_sc.lines) - 1) if is_end else 0
            project.selected_scene_id, project.selected_line_id = cur_sc.id, target_ln.id
            if target_ln.words:
                w_tgt = target_ln.words[-1] if is_end else target_ln.words[0]
                project.selected_word_id, project.cursor_ms = w_tgt.id, w_tgt.start_ms
            else: project.cursor_ms = target_ln.start_ms
            return f"{'Fim da ' if is_end else 'Início da '}{cur_sc.title}. {target_ln.speaker}: {target_ln.text} ({target_idx + 1} de {len(cur_sc.lines)}).", sel_l_anc, sel_l_foc, sel_w_anc, sel_w_foc, sel_w_lid
        if is_shift and cur_ln and cur_ln.words:
            cur_w = next((i for i, w in enumerate(cur_ln.words) if w.id == project.selected_word_id), 0)
            if sel_w_anc is None or sel_w_lid != cur_ln.id: sel_w_anc, sel_w_lid = cur_w, cur_ln.id
            sel_w_foc = (len(cur_ln.words) - 1) if is_end else 0
            lo, hi = min(sel_w_anc, sel_w_foc), max(sel_w_anc, sel_w_foc)
            span = cur_ln.words[lo : hi + 1]
            w_tgt = cur_ln.words[sel_w_foc]
            project.selected_word_id, project.cursor_ms = w_tgt.id, w_tgt.start_ms
            project.selection_start_ms, project.selection_end_ms = span[0].start_ms, span[-1].end_ms
            return f'{w_tgt.text} — seleção: "{" ".join(w.text for w in span)}" ({len(span)} {"palavra" if len(span) == 1 else "palavras"})', sel_l_anc, sel_l_foc, sel_w_anc, sel_w_foc, sel_w_lid
        if cur_ln and cur_ln.words:
            w_tgt = cur_ln.words[-1] if is_end else cur_ln.words[0]
            project.selected_word_id, project.cursor_ms = w_tgt.id, w_tgt.start_ms
            anchored = [e.name for e in (cur_sc.scene_events if cur_sc else []) if e.anchor_word_id == w_tgt.id]
            anc_str = f". Âncora ativa: {', '.join(anchored)}" if anchored else ""
            return f"{w_tgt.text}{anc_str}", sel_l_anc, sel_l_foc, sel_w_anc, sel_w_foc, sel_w_lid
        return "", sel_l_anc, sel_l_foc, sel_w_anc, sel_w_foc, sel_w_lid
