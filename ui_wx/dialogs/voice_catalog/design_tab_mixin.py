# Role: controller
"""Mixin de ações e entrada de teclado da aba Voice Design do Catálogo de Vozes."""

from __future__ import annotations

from typing import Any, Dict
import wx

import backend.main as bm
from ui_wx.dialogs.voice_catalog.catalog_defaults import DESIGN_AGE_OPTIONS, DESIGN_GENDER_OPTIONS
from ui_wx.dialogs.voice_catalog.facade_bridge import facade_is_auto_repeat, facade_schedule_safe_focus
from ui_wx.dialogs.voice_catalog.voice_label_policy import ensure_min_design_sample_length
from ui_wx.dialogs.voice_profile_dialog import VoiceProfileBuilderDialog
from ui_wx.focus_guard import is_window_alive, safe_focus


class DesignTabMixin:
    """Construtor de perfil, geração de takes, pré-escuta e salvamento do Voice Design."""

    def _open_profile_builder(self) -> None:
        def _on_profile_applied(
            _profile: Dict[str, Any],
            generated_prompt: str,
            inferred_gender: str,
            inferred_age: str,
        ) -> None:
            self.design_prompt_input.SetValue(generated_prompt)
            for idx, g in enumerate(DESIGN_GENDER_OPTIONS):
                if g["id"] == inferred_gender:
                    self.design_gender_idx = idx
                    self.design_gender_choice.SetSelection(idx)
                    break
            for idx, a in enumerate(DESIGN_AGE_OPTIONS):
                if a["id"] == inferred_age:
                    self.design_age_idx = idx
                    self.design_age_choice.SetSelection(idx)
                    break

        dlg = VoiceProfileBuilderDialog(
            self,
            controller=self.controller,
            target_speaker=self.target_speaker,
            origin_control=self.design_prompt_input,
            on_apply=_on_profile_applied,
            origin_element_id="voice-design-prompt-input",
            origin_panel="VOICE_DESIGN",
        )
        dlg.ShowModal()
        dlg.Destroy()

    def _on_design_gender_choice(self, _event: wx.CommandEvent) -> None:
        self.design_gender_idx = max(0, self.design_gender_choice.GetSelection())

    def _on_design_age_choice(self, _event: wx.CommandEvent) -> None:
        self.design_age_idx = max(0, self.design_age_choice.GetSelection())

    def _focus_design_takes_list(self) -> None:
        if not is_window_alive(self) or not is_window_alive(self.design_takes_list):
            return
        safe_focus(self.design_takes_list)
        self.controller.record_focus_change("voice-design-takes-list", "VOICE_DESIGN")

    def _format_design_take_announcement(self, idx: int) -> str:
        if not (0 <= idx < len(self.design_takes)):
            return "Nenhum exemplo de voz gerado."
        tk = self.design_takes[idx]
        dur_s = float(tk.get("duration_secs") or (tk.get("duration_ms", 3000) / 1000.0))
        return (
            f"Take {idx + 1} de {len(self.design_takes)} ({dur_s:.1f}s) selecionado. "
            "Pressione Espaço para ouvir ou Enter para salvar."
        )

    def _generate_design_takes(self) -> None:
        prompt = self.design_prompt_input.GetValue().strip()
        if len(prompt) < 10:
            self.controller.announce(
                "Descreva a voz desejada com pelo menos 10 caracteres (ou use Ctrl+P para abrir o Construtor de Perfil)."
            )
            return
        sample = ensure_min_design_sample_length(self.design_sample_input.GetValue())
        self.design_sample_input.SetValue(sample)
        g_id = DESIGN_GENDER_OPTIONS[max(0, self.design_gender_choice.GetSelection())]["id"]
        a_id = DESIGN_AGE_OPTIONS[max(0, self.design_age_choice.GetSelection())]["id"]

        self.controller.announce("Gerando 3 takes de amostra no Voice Design...")
        res = bm.generate_voice_design_previews(
            bm.ElevenLabsVoiceDesignGenerateRequest(
                prompt=prompt,
                preview_text=sample,
                gender=g_id or None,
                age=a_id or None,
                active_panel="VOICE_DESIGN",
            )
        )
        self.design_takes = res.get("previews") or res.get("takes") or []
        self.design_selected_take_idx = 0
        self._populate_design_takes()
        if self.design_takes:
            self._focus_design_takes_list()
            facade_schedule_safe_focus(self.design_takes_list, delay_ms=30)
            base_spoken = str(res.get("spoken") or "").strip()
            take_msg = (
                "Take 1 de 3 selecionado. Pressione Espaço para ouvir, Setas Cima e Baixo "
                "para alternar entre os 3 exemplos, ou Enter para dar nome e salvar."
            )
            self.controller.announce(f"{base_spoken} {take_msg}".strip())
        elif res.get("spoken"):
            self.controller.announce(res["spoken"])

    def _populate_design_takes(self) -> None:
        self.design_takes_list.Freeze()
        try:
            same_count = self.design_takes_list.GetItemCount() == len(self.design_takes)
            if not same_count:
                self.design_takes_list.DeleteAllItems()
            for idx, tk in enumerate(self.design_takes):
                dur_s = float(tk.get("duration_secs") or (tk.get("duration_ms", 3000) / 1000.0))
                row = idx if same_count else self.design_takes_list.InsertItem(idx, str(idx + 1))
                if same_count:
                    self.design_takes_list.SetItem(row, 0, str(idx + 1))
                self.design_takes_list.SetItem(row, 1, str(tk.get("label") or f"Take {idx + 1}"))
                self.design_takes_list.SetItem(row, 2, f"{dur_s:.1f}s")
                self.design_takes_list.SetItem(row, 3, str(tk.get("generated_voice_id", "")))
            if self.design_takes:
                self.design_selected_take_idx = max(0, min(len(self.design_takes) - 1, self.design_selected_take_idx))
                self.design_takes_list.SetItemState(
                    self.design_selected_take_idx,
                    wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED,
                    wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED,
                )
        finally:
            self.design_takes_list.Thaw()

    def _preview_design_take(self) -> None:
        if not self.design_takes:
            return
        tk = self.design_takes[self.design_selected_take_idx]
        self.controller.silence_announcer()
        bm.preview_voice_design(
            bm.ElevenLabsVoiceDesignPreviewRequest(
                generated_voice_id=str(tk.get("generated_voice_id", "")),
                active_panel="VOICE_DESIGN",
            )
        )

    def _save_design_take(self) -> None:
        if not self.design_takes:
            self._generate_design_takes()
            return
        tk = self.design_takes[self.design_selected_take_idx]
        vname = self.design_name_input.GetValue().strip() or f"{self.target_speaker} (Voice Design)"
        res = bm.save_voice_design(
            bm.ElevenLabsVoiceDesignSaveRequest(
                generated_voice_id=str(tk.get("generated_voice_id", "")),
                voice_name=vname,
                voice_description=self.design_prompt_input.GetValue().strip(),
                target_speaker=self.target_speaker,
                active_panel="VOICE_DESIGN",
            )
        )
        spoken_res = res.get("spoken")
        if not res.get("ok", True):
            self.controller.announce(spoken_res or "Falha ao salvar voz desenhada.")
            return
        self.controller.refresh_catalogs()
        prompted = self._maybe_prompt_post_voice_change(vname, synthesize_now=False)
        self.controller._notify_state_change()
        self._close_dialog(silent=True)
        if spoken_res and not prompted:
            self.controller.announce(spoken_res)

    def _on_design_key_down(self, event: wx.KeyEvent) -> None:
        if not event.AltDown() and event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            if not facade_is_auto_repeat(event):
                self._generate_design_takes()
            return
        event.Skip()

    def _on_design_takes_key_down(self, event: wx.KeyEvent) -> None:
        code, ctrl, alt = event.GetKeyCode(), event.ControlDown(), event.AltDown()
        rep = facade_is_auto_repeat(event)
        nav_targets = {
            wx.WXK_DOWN: min(len(self.design_takes) - 1, self.design_selected_take_idx + 1),
            wx.WXK_PAGEDOWN: min(len(self.design_takes) - 1, self.design_selected_take_idx + 1),
            wx.WXK_UP: max(0, self.design_selected_take_idx - 1),
            wx.WXK_PAGEUP: max(0, self.design_selected_take_idx - 1),
            wx.WXK_HOME: 0,
            wx.WXK_END: max(0, len(self.design_takes) - 1),
        }
        if not alt and not ctrl and code in nav_targets and self.design_takes:
            self.design_selected_take_idx = nav_targets[code]
            self._populate_design_takes()
            self.controller.announce(self._format_design_take_announcement(self.design_selected_take_idx))
            return
        if not ctrl and not alt and code in (ord("G"), ord("g")):
            if not rep:
                self._generate_design_takes()
            return
        if not alt and code == wx.WXK_SPACE:
            if not rep:
                self._preview_design_take()
            return
        if not alt and code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            if not rep:
                safe_focus(self.design_name_input, select_all=True)
                self.controller.record_focus_change("voice-design-name-input", "VOICE_DESIGN")
                self.controller.announce(
                    f"Digite o nome para salvar o Take {self.design_selected_take_idx + 1} e pressione Enter."
                )
            return
        event.Skip()

    def _on_design_name_key_down(self, event: wx.KeyEvent) -> None:
        if not event.AltDown() and event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            if not facade_is_auto_repeat(event):
                self._save_design_take()
            return
        event.Skip()
