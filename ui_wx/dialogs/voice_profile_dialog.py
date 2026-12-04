# Role: controller
"""Construtor Estruturado de Perfil de Voz em wxPython."""

from __future__ import annotations

import json
import logging
from typing import Any, Callable, Dict, List, Optional
import wx

import backend.main as bm
from ui_wx.controller import StudioController
from ui_wx.dialogs.voice_profile_controls import VoiceProfileControlsMixin
from ui_wx.focus_guard import bind_dialog_safe_close, is_auto_repeat, schedule_safe_focus
from ui_wx.script_text import format_speaker_group_short
from ui_wx.voice_profile import (
    build_default_voice_profile,
    build_natural_prompt_from_voice_profile,
    compute_voice_profile_progress,
    normalize_voice_profile,
)

_LOGGER = logging.getLogger(__name__)


class VoiceProfileBuilderDialog(VoiceProfileControlsMixin, wx.Dialog):
    """Diálogo Nativo do Construtor de Perfil de Voz (5 Seções + Prompt Automático)."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        target_speaker: str = "NARRADOR",
        initial_profile: Optional[Dict[str, Any]] = None,
        origin_control: Optional[wx.Window] = None,
        on_apply: Optional[Callable[[Dict[str, Any], str, str, str], None]] = None,
        origin_element_id: Optional[str] = None,
        origin_panel: Optional[str] = None,
    ) -> None:
        super().__init__(
            parent,
            title=f"Construtor de Perfil de Voz — {target_speaker}",
            size=(860, 640),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.controller = controller
        self.target_speaker = (target_speaker or "NARRADOR").strip().upper()
        self.origin_control = origin_control
        self.on_apply = on_apply
        self.origin_panel: str = origin_panel or getattr(controller, "active_panel", "SCRIPT") or "SCRIPT"
        self.origin_element_id: str = (
            origin_element_id
            or getattr(controller, "active_element_id", "script-timeline-focus-zone")
            or "script-timeline-focus-zone"
        )
        self._close_announce_msg: str = "Construtor de Perfil de Voz fechado."

        self.storage_key = f"echosphere_voice_profile_{self.target_speaker}"
        self.profile_state: Dict[str, Any] = self._load_initial_state(initial_profile)
        self._field_controls: Dict[str, Any] = {}
        self._checklist_options: Dict[str, List[str]] = {}

        self._build_ui()
        self._restore_origin_close = bind_dialog_safe_close(
            self,
            origin_control=self.origin_control,
            origin_element_id=self.origin_element_id,
            controller=self.controller,
            origin_panel=self.origin_panel,
            on_close_cb=lambda: self.controller.announce(self._close_announce_msg) if self._close_announce_msg else None,
        )
        self._sync_controls_from_state()

        prog = compute_voice_profile_progress(self.profile_state)
        self.controller.record_focus_change("voice-profile-search-input", self.origin_panel)
        spk_short = format_speaker_group_short(self.target_speaker)
        self.controller.announce(
            f"Perfil de Voz de {spk_short}: {prog['answered']} de {prog['total']} categorias ({prog['pct']}%)."
        )
        schedule_safe_focus(self.search_input)

    def _load_initial_state(self, initial_profile: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        if initial_profile and isinstance(initial_profile, dict) and len(initial_profile) > 0:
            return normalize_voice_profile(initial_profile)
        cast = self.controller.project.voice_cast.get(self.target_speaker)
        if cast and getattr(cast, "voice_profile", None):
            vp = getattr(cast, "voice_profile")
            if isinstance(vp, dict) and vp:
                return normalize_voice_profile(vp)
        raw = self.controller.read_draft(self.storage_key)
        if raw:
            try:
                return normalize_voice_profile(json.loads(raw))
            except Exception as exc:
                self.controller.record_client_action("VOICE_PROFILE_DRAFT_ERROR", f"Falha ao ler rascunho de perfil: {exc}")
        return build_default_voice_profile()

    def _save_draft_state(self) -> None:
        try:
            self.controller.write_draft(self.storage_key, json.dumps(self.profile_state, ensure_ascii=False))
        except Exception as exc:
            self.controller.record_client_action("VOICE_PROFILE_DRAFT_SAVE_ERROR", f"Falha ao gravar rascunho de perfil: {exc}")
        prog = compute_voice_profile_progress(self.profile_state)
        res = build_natural_prompt_from_voice_profile(self.profile_state)
        self.lbl_progress.SetLabel(
            f"Progresso: {prog['answered']}/{prog['total']} ({prog['pct']}%) | "
            f"Prompt gerado ({len(res['prompt'])} chars): {res['prompt'][:110]}..."
        )

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code, rep = event.GetKeyCode(), is_auto_repeat(event)
        if code == wx.WXK_ESCAPE:
            if not rep:
                self._cancel()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            focused = wx.Window.FindFocus()
            if isinstance(focused, wx.Button) and focused is not getattr(self, "btn_apply", None):
                event.Skip()
                return
            if event.ControlDown():
                if not rep:
                    self.apply_profile_and_close()
                return
        event.Skip()

    def apply_profile_and_close(self) -> None:
        res = build_natural_prompt_from_voice_profile(self.profile_state)
        bm.update_voice_profile(
            bm.ElevenLabsVoiceProfileUpdateRequest(
                speaker=self.target_speaker,
                profile=self.profile_state,
                active_panel="VOICE_EXPLORER",
            )
        )
        if self.on_apply:
            self.on_apply(self.profile_state, res["prompt"], res["inferredGender"], res["inferredAge"])
        self._close_announce_msg = (
            f"Perfil de voz aplicado para {self.target_speaker}. "
            f"Prompt em inglês preenchido ({len(res['prompt'])} caracteres)."
        )
        self._restore_origin_close()
        self.EndModal(wx.ID_OK) if self.IsModal() else self.Close()

    def _cancel(self) -> None:
        self._close_announce_msg = "Construtor de Perfil de Voz fechado."
        self._restore_origin_close()
        self.EndModal(wx.ID_CANCEL) if self.IsModal() else self.Close()
