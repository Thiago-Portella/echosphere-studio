# Role: controller
"""Manipulador de teclado: reprodução, volume, timing, gravação, VST, qualidade, coro e higiene."""

from __future__ import annotations

from typing import Any, Dict, List, Optional
import wx

import backend.main as bm


def _handle_volume_and_timing(panel: Any, ctx: Dict[str, Any]) -> bool:
    key_code, ctrl, alt, shift, is_repeat = ctx["key_code"], ctx["ctrl"], ctx["alt"], ctx["shift"], ctx["is_repeat"]
    cur_line, cur_word, resolved, inside = ctx["cur_line"], ctx["cur_word"], ctx["resolved"], ctx["inside"]

    if alt and not ctrl and key_code in (wx.WXK_UP, wx.WXK_DOWN):
        if is_repeat or not cur_line:
            return True
        delta_db = (3.0 if shift else 1.0) * (1.0 if key_code == wx.WXK_UP else -1.0)
        sel_kind, sw_id, ew_id, line_ids = "none", None, None, None
        if resolved and inside:
            if resolved["kind"] == "words":
                sel_kind = "words"
                sw_id, ew_id = resolved["line"].words[resolved["a"]].id, resolved["line"].words[resolved["b"]].id
            elif resolved["kind"] == "lines":
                sel_kind, line_ids = "lines", resolved["line_ids"]
        panel.controller.silence_announcer()
        panel.controller.record_client_action(
            "VOLUME_ADJUST",
            f"Ajuste de volume no Roteiro Vivo: {delta_db:+.1f} dB ({sel_kind})",
            {"line_id": cur_line.id, "word_id": cur_word.id if cur_word else None, "delta_db": delta_db, "selection_kind": sel_kind, "start_word_id": sw_id, "end_word_id": ew_id, "line_ids": line_ids},
        )
        use_deb = bool(wx.GetApp() and wx.GetApp().IsMainLoopRunning())
        res = bm.adjust_script_volume(bm.ScriptAdjustVolumeRequest(
            line_id=cur_line.id, word_id=cur_word.id if cur_word else None, delta_db=delta_db,
            selection_kind=sel_kind, start_word_id=sw_id, end_word_id=ew_id, line_ids=line_ids, active_panel="SCRIPT", auto_preview=not use_deb,
        ))
        if res.get("hit_limit") and res.get("limit_spoken"):
            panel.controller.announce(res["limit_spoken"])
        if use_deb and not res.get("hit_limit"):
            lid_p, wid_p = cur_line.id, (cur_word.id if cur_word else None)
            panel._schedule_debounced_preview(lambda: panel.controller.audio_engine.refresh_active_playback_or_preview(panel.controller.project, line_id=lid_p, word_id=wid_p, start_word_id=sw_id, end_word_id=ew_id))
        panel.controller._notify_state_change()
        return True

    if alt and not ctrl and key_code in (wx.WXK_LEFT, wx.WXK_RIGHT):
        if is_repeat or not cur_line:
            return True
        delta_ms = (500 if shift else 100) * (1 if key_code == wx.WXK_RIGHT else -1)
        sel_line_ids: Optional[List[str]] = resolved["line_ids"] if (resolved and inside and resolved["kind"] == "lines") else None
        use_deb = bool(wx.GetApp() and wx.GetApp().IsMainLoopRunning())
        panel.controller.silence_announcer()
        if panel.word_idx >= 1 and cur_word and not sel_line_ids:
            from backend.services.workstation_pro_service import adjust_contextual_word_or_line_timing
            res = adjust_contextual_word_or_line_timing(panel.controller.project, panel.controller.audio_engine, cur_line.id, cur_word.id, delta_ms, auto_preview=not use_deb)
            if use_deb and not res.get("hit_limit"):
                lid_p, wid_p = cur_line.id, cur_word.id
                panel._schedule_debounced_preview(lambda: panel.controller.audio_engine.refresh_active_playback_or_preview(panel.controller.project, line_id=lid_p, word_id=wid_p))
        else:
            res = bm.adjust_script_timing(bm.ScriptAdjustTimingRequest(line_id=cur_line.id, delta_ms=delta_ms, line_ids=sel_line_ids, auto_preview=not use_deb, active_panel="SCRIPT"))
            if use_deb and not res.get("hit_limit"):
                lid_p = cur_line.id
                panel._schedule_debounced_preview(lambda: panel.controller.audio_engine.adjust_line_dramatic_pause(panel.controller.project, line_id=lid_p, delta_ms=0, auto_preview=True))
        if res.get("hit_limit") and res.get("limit_spoken"):
            panel.controller.announce(res["limit_spoken"])
        panel.sync_from_project()
        panel.controller._notify_state_change()
        return True

    return False


def _handle_recording_and_chorus(panel: Any, ctx: Dict[str, Any]) -> bool:
    ch, ctrl, alt, shift, is_repeat = ctx["ch"], ctx["ctrl"], ctx["alt"], ctx["shift"], ctx["is_repeat"]
    cur_line, cur_scene, resolved, inside = ctx["cur_line"], ctx["cur_scene"], ctx["resolved"], ctx["inside"]

    if ch == "r" and not ctrl and not alt:
        if is_repeat or not cur_line:
            return True
        is_overdub = bool(shift)
        if not panel.controller.project.is_recording:
            res = bm.start_mic_recording(bm.ScriptRecordStartRequest(line_id=cur_line.id, scene_id=cur_scene.id if cur_scene else None, is_overdub=is_overdub, monitor_existing=is_overdub, as_layer=is_overdub))
            if res.get("ok", True):
                panel.controller.record_client_action("OVERDUB_RECORD_START" if is_overdub else "RECORD_START", f"{'Overdub' if is_overdub else 'Gravação'} iniciada: {cur_line.speaker}", {"line_id": cur_line.id, "is_overdub": is_overdub})
                panel.controller.announce(res.get("spoken") or ("Iniciando Overdub: gravando nova camada com reprodução das vozes existentes..." if is_overdub else "Gravando linha..."))
            elif res.get("spoken"):
                panel.controller.announce(res["spoken"])
        else:
            res = bm.stop_mic_recording(bm.ScriptRecordStopRequest(line_id=cur_line.id))
            if res.get("ok", True):
                panel.controller.record_client_action("RECORD_STOP", f"Gravação finalizada: {cur_line.speaker}", {"line_id": cur_line.id})
                panel.controller.announce(res.get("spoken") or "Gravação finalizada. Áudio alinhado.")
            elif res.get("spoken"):
                panel.controller.announce(res["spoken"])
        panel._refresh_ui()
        return True

    if ch == "a" and not alt:
        if is_repeat or not cur_line:
            return True
        if ctrl:
            panel._open_chorus_dropdown()
            return True
        tracks = getattr(cur_line, "voice_tracks", None) or []
        if len([t for t in tracks if getattr(t, "enabled", True)]) < 2:
            panel.controller.announce("Esta fala possui apenas 1 faixa de voz ativa. O alinhamento de coro requer 2 ou mais personagens com voz gerada.")
            return True
        cycle_ids = ["PHRASES", "SUBBLOCKS", "ORIGINAL"]
        curr_mode = (getattr(cur_line, "chorus_alignment_mode", None) or "ORIGINAL").upper()
        if curr_mode not in cycle_ids:
            curr_mode = "ORIGINAL"
        step = -1 if shift else 1
        next_mode = cycle_ids[(cycle_ids.index(curr_mode) + step) % len(cycle_ids)]
        lbl_map = {"PHRASES": "Técnica 1 (Frases e Pontuação)", "SUBBLOCKS": "Técnica 3 (Sub-blocos de 2 a 3 palavras)", "ORIGINAL": "Sem Alinhamento (Takes Originais)"}
        is_word_sel = bool(resolved and inside and resolved["kind"] == "words")
        sw_id = resolved["line"].words[resolved["a"]].id if is_word_sel else None
        ew_id = resolved["line"].words[resolved["b"]].id if is_word_sel else None
        panel.controller.record_client_action("CHORUS_ALIGN_REQUEST", f"Alinhar coro ({next_mode}) na fala {cur_line.id}", {"line_id": cur_line.id, "technique": next_mode, "direction": step, "start_word_id": sw_id, "end_word_id": ew_id})
        res = bm.align_line_chorus(bm.LineChorusAlignRequest(line_id=cur_line.id, technique=next_mode, direction=step, start_word_id=sw_id, end_word_id=ew_id, auto_play=False, active_panel="SCRIPT"))
        if is_word_sel and panel.selection and panel.selection.get("kind") == "words":
            _, updated_line = bm.state.audio_engine.find_line_by_id(panel.controller.project, cur_line.id)
            if updated_line and updated_line.words:
                a_idx = max(0, min(len(updated_line.words) - 1, int(resolved["a"])))
                b_idx = max(a_idx, min(len(updated_line.words) - 1, int(resolved["b"])))
                panel.controller.project.selection_start_ms = updated_line.start_ms if a_idx == 0 else updated_line.words[a_idx].start_ms
                panel.controller.project.selection_end_ms = updated_line.words[b_idx].end_ms
        panel._refresh_ui()
        if res.get("spoken") or res.get("ok"):
            panel.controller.announce(res.get("spoken") or f"Alinhamento de coro atualizado: {lbl_map.get(next_mode, next_mode)}.")
        return True

    return False


def handle_audio_timing_key(panel: Any, ctx: Dict[str, Any]) -> bool:
    key_code, ch = ctx["key_code"], ctx["ch"]
    ctrl, alt, shift, is_repeat = ctx["ctrl"], ctx["alt"], ctx["shift"], ctx["is_repeat"]
    cur_line, cur_scene, cur_word = ctx["cur_line"], ctx["cur_scene"], ctx["cur_word"]
    words, resolved, inside = ctx["words"], ctx["resolved"], ctx["inside"]

    if key_code == wx.WXK_SPACE and not alt:
        if is_repeat:
            return True
        return panel.trigger_contextual_space_playback(loop=bool(shift), ctrl=bool(ctrl))
    if _handle_volume_and_timing(panel, ctx):
        return True
    if ch == "l" and alt and not ctrl and not shift and not is_repeat:
        from backend.services.workstation_pro_service import auto_level_project_dialogues
        res = auto_level_project_dialogues(panel.controller.project, panel.controller.audio_engine, scope="SCENE")
        panel.sync_from_project()
        panel.controller.announce(res["spoken"])
        return True
    if ch == "j" and not ctrl and not alt:
        if not words or not cur_line or not cur_scene:
            return True
        if panel.word_idx == 0:
            if panel.controller.project.is_playing:
                panel.controller.start_playback(cursor_ms=words[0].start_ms, mode="LINE_ONLY", line_id=cur_line.id, word_id=words[0].id)
            else:
                panel.controller.announce(f"Início da fala: {words[0].text}")
            return True
        prev_w = max(0, panel.word_idx - 2)
        panel.move_to_word(prev_w)
        panel.controller.start_playback(cursor_ms=words[prev_w].start_ms, mode="LINE_ONLY", line_id=cur_line.id, word_id=words[prev_w].id)
        return True
    if ch == "l" and not shift and not ctrl and not alt:
        if not words or not cur_line or not cur_scene:
            return True
        if resolved and inside and resolved["kind"] == "words" and len(getattr(cur_line, "voice_tracks", []) or []) >= 2:
            if is_repeat:
                return True
            from ui_wx.studio_pro_actions import trigger_script_word_comping
            trigger_script_word_comping(panel, cur_line, words[resolved["a"]].id, words[resolved["b"]].id)
            return True
        if panel.word_idx >= len(words) - 1:
            panel.controller.announce(f"Fim da fala: {words[-1].text}")
            return True
        next_w = min(len(words) - 1, panel.word_idx + 2)
        panel.move_to_word(next_w)
        panel.controller.start_playback(cursor_ms=words[next_w].start_ms, mode="LINE_ONLY", line_id=cur_line.id, word_id=words[next_w].id)
        return True
    if ch == "e" and alt and not ctrl:
        if not is_repeat:
            panel.set_exit_anchor_point_at_cursor()
        return True
    if ch == "e" and not shift and not ctrl and not alt:
        if is_repeat:
            return True
        if cur_word:
            panel.controller.project.selected_word_id = cur_word.id
        panel._open_markers_dropdown()
        return True
    if ch == "p" and not ctrl and not alt:
        if not is_repeat and cur_word:
            panel.controller.silence_announcer()
            bm.preview_cut(word_id=cur_word.id)
        return True
    if _handle_recording_and_chorus(panel, ctx):
        return True
    if ch == "s" and not ctrl and not alt:
        if not is_repeat and cur_line:
            (panel.focus_vst_for_character if shift else panel.focus_vst_for_line)(select_painter=True)
        return True
    if ch == "q" and not alt:
        if is_repeat:
            return True
        panel._open_quality_dropdown() if ctrl else panel.cycle_quality_mode(direction=-1 if shift else 1)
        return True
    if ch == "d" and not alt:
        if not is_repeat and cur_line:
            panel._open_hygiene_dropdown() if ctrl else panel.cycle_line_hygiene(direction=-1 if shift else 1)
        return True
    return False
