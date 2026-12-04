# Role: controller
"""Delegação de seleção em 2 níveis, formatação de anúncios NVDA e movimentação de cursor."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import backend.main as bm
from ui_wx.panels.script import script_formatting_policy as fmt_pol
from ui_wx.panels.script import selection_policy as sel_pol


class ScriptSelectionSpeechMixin:
    """Mixin de seleção, formatação de anúncios e navegação rápida de cursor."""

    def global_index_of(self, line_id: Optional[str]) -> int:
        return sel_pol.global_index_of(self.flat_lines, line_id)

    def resolve_selection(self, sel: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        return sel_pol.resolve_selection(self.flat_lines, sel)

    def is_inside_selection(self, g: int, w: int, res: Optional[Dict[str, Any]] = None) -> bool:
        resolved = res if res is not None else self.resolve_selection(self.selection)
        return sel_pol.is_inside_selection(self.flat_lines, g, w, resolved)

    def selection_note(self, before_inside: bool, after_inside: bool) -> str:
        return sel_pol.selection_note(self.resolve_selection(self.selection), before_inside, after_inside)

    def _sync_controller_selection_context(self) -> Optional[Dict[str, Any]]:
        resolved = self.resolve_selection(self.selection)
        inside = self.is_inside_selection(self.current_global_idx, self.word_idx, resolved)
        ids, info = sel_pol.build_selection_context_info(self.flat_lines, resolved, inside)
        self.controller.selected_line_ids = ids
        self.controller.active_selection_info = info
        return self.controller.active_selection_info

    def apply_selection(self, next_sel: Optional[Dict[str, Any]], telemetry_category: str) -> Optional[Dict[str, Any]]:
        self.selection = next_sel
        res = self.resolve_selection(next_sel)
        self._sync_controller_selection_context()
        if res:
            bm.set_script_selection(bm.ScriptSelectionRequest(start_ms=int(res["start_ms"]), end_ms=int(res["end_ms"]), clear=False))
            if res["kind"] == "words":
                summary = f'Seleção de palavras: "{res["text"]}" ({res["b"] - res["a"] + 1} palavras)'
            else:
                line_ids = res.get("line_ids")
                line_count = len(line_ids) if line_ids is not None else (res["gb"] - res["ga"] + 1)
                summary = f"Seleção de falas: {line_count} falas"
            self.controller.record_client_action(telemetry_category, summary, {"kind": res["kind"], "start_ms": res["start_ms"], "end_ms": res["end_ms"]}, panel="SCRIPT")
        else:
            bm.set_script_selection(bm.ScriptSelectionRequest(clear=True))
        self._refresh_ui()
        return res

    def describe_selection(self, res: Optional[Dict[str, Any]]) -> str:
        return sel_pol.describe_selection(res)

    def describe_word_selection_short(self, res: Optional[Dict[str, Any]], edge_word_text: str, is_home_end: bool = False) -> str:
        return sel_pol.describe_word_selection_short(res, edge_word_text, is_home_end=is_home_end)

    def get_anchored_events_for_word(self, word_id: Optional[str]) -> List[Any]:
        sc = self.current_scene
        return [e for e in sc.scene_events if e.anchor_word_id == word_id] if (word_id and sc) else []

    def get_speaker_cast_label(self, speaker: str) -> str:
        return fmt_pol.resolve_cast_voice_label(self.controller.project.voice_cast, speaker)

    def get_editor_notes_spoken(self, ln: Any) -> str:
        return fmt_pol.get_editor_notes_spoken(ln)

    def format_credits_status_short(self, res: Dict[str, Any]) -> str:
        return fmt_pol.format_credits_status_short(res)

    def get_line_track_notes(self, ln: Any) -> str:
        return fmt_pol.get_line_track_notes(ln)

    def line_announcement(self, ln: Any, idx_in_scene: int, total_in_scene: int, scene: Optional[Any], prev_line: Optional[Any] = None) -> str:
        spk_key = ln.speaker.upper()
        voice = self.get_speaker_cast_label(ln.speaker)
        msg, spoken_voice = fmt_pol.format_line_announcement(
            ln, idx_in_scene, total_in_scene, scene, voice, self.last_voice_by_speaker.get(spk_key), prev_line=prev_line,
        )
        self.last_voice_by_speaker[spk_key] = spoken_voice
        return msg

    def line_details(self, ln: Any, idx_in_scene: int, total_in_scene: int, scene: Optional[Any]) -> str:
        voice = self.get_speaker_cast_label(ln.speaker)
        self.last_voice_by_speaker[ln.speaker.upper()] = voice
        return fmt_pol.format_line_details(
            ln, idx_in_scene, total_in_scene, scene, voice,
            self.controller.project.voice_cast,
            getattr(self.controller.project.settings, "default_hygiene_mode", "SMOOTH"),
        )

    def word_announcement(self, w_idx: int) -> str:
        return fmt_pol.format_word_announcement(self.current_line, self.current_scene, w_idx)

    def move_to_global(self, g: int) -> None:
        flat = self.flat_lines
        if not (0 <= g < len(flat)):
            return
        f = flat[g]
        self.scene_idx, self.line_idx, self.word_idx, self.marker_idx = f["s_idx"], f["l_idx"], 0, -1
        first_w = f["line"].words[0] if f["line"].words else None
        self.controller.select_word_cursor(first_w.id if first_w else "", first_w.start_ms if first_w else f["line"].start_ms, f["line"].id, f["scene"].id)
        self._sync_controller_selection_context()
        self._refresh_ui()

    def move_to_word(self, w_idx: int) -> None:
        ln, sc = self.current_line, self.current_scene
        if not ln or not sc or not (0 <= w_idx < len(ln.words)):
            return
        self.word_idx = w_idx
        w = ln.words[w_idx]
        self.controller.select_word_cursor(w.id, w.start_ms, ln.id, sc.id)
        self._sync_controller_selection_context()
        self._refresh_word_banner_and_strip()

    def announce_line_at(self, g: int, prefix: str = "", suffix: str = "", prev_line: Optional[Any] = None) -> None:
        flat = self.flat_lines
        if not (0 <= g < len(flat)):
            return
        f = flat[g]
        self.controller.announce(f"{prefix}{self.line_announcement(f['line'], f['l_idx'], len(f['scene'].lines), f['scene'], prev_line)}{suffix}")
