# Role: controller
"""Mixin de ações pós-troca de voz, favoritos e remoção de vozes da conta."""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

import backend.main as bm
from ui_wx.controller import GenJob
from ui_wx.dialogs.voice_regen_dialog import VoiceChangeRegenDialog


class PostAssignMixin:
    """Favoritar, remover vozes da conta e regenerar falas após escalar nova voz."""

    def toggle_active_tab_favorite(self) -> Dict[str, Any]:
        tab = self._active_tab_code()
        if tab == "MY_VOICES":
            if not self.my_voices:
                self.controller.announce("Nenhuma voz selecionada para favoritar ou remover da conta.")
                return {"ok": False}
            idx = max(0, min(len(self.my_voices) - 1, self.my_selected_idx))
            v = self.my_voices[idx]
            vid = str(v.get("voice_id", ""))
            res = bm.toggle_elevenlabs_voice_favorite(
                bm.ElevenLabsVoiceFavoriteToggleRequest(
                    voice_id=vid,
                    voice_name=str(v.get("voice_name", "")),
                    public_owner_id=str(v.get("public_owner_id", "")),
                    tab="MY_VOICES",
                    active_panel="VOICE_EXPLORER",
                )
            )
            self._search_my_voices(self.my_search_input.GetValue(), announce_res=False)
            if self.my_voices:
                new_idx = next((i for i, item in enumerate(self.my_voices) if item.get("voice_id") == vid), min(idx, len(self.my_voices) - 1))
                self._select_my_row(new_idx)
            spoken = str(res.get("spoken") or "").strip()
            if spoken:
                self.controller.announce(spoken)
            return res
        if tab == "COMMUNITY":
            if not self.comm_voices:
                self.controller.announce("Nenhuma voz selecionada na Comunidade para favoritar.")
                return {"ok": False}
            idx = max(0, min(len(self.comm_voices) - 1, self.comm_selected_idx))
            v = self.comm_voices[idx]
            res = bm.toggle_elevenlabs_voice_favorite(
                bm.ElevenLabsVoiceFavoriteToggleRequest(
                    voice_id=str(v.get("voice_id", "")),
                    voice_name=str(v.get("name", "")),
                    public_owner_id=str(v.get("public_owner_id") or v.get("public_user_id") or "pub-owner"),
                    tab="COMMUNITY",
                    active_panel="COMMUNITY_VOICES",
                )
            )
            v["is_favorited"] = bool(res.get("is_favorited", False))
            self._populate_comm_list()
            self._search_my_voices(self.my_search_input.GetValue(), announce_res=False)
            spoken = str(res.get("spoken") or "").strip()
            if spoken:
                self.controller.announce(spoken)
            return res
        return {"ok": False}

    def delete_selected_my_voice(self) -> Dict[str, Any]:
        if not self.my_voices:
            self.controller.announce("Nenhuma voz selecionada para remover da conta.")
            return {"ok": False}
        idx = max(0, min(len(self.my_voices) - 1, self.my_selected_idx))
        v = self.my_voices[idx]
        res = bm.delete_elevenlabs_voice(
            bm.ElevenLabsVoiceDeleteRequest(
                voice_id=str(v.get("voice_id", "")),
                voice_name=str(v.get("voice_name", "")),
                active_panel="VOICE_EXPLORER",
            )
        )
        self._search_my_voices(self.my_search_input.GetValue(), announce_res=False)
        if self.my_voices:
            self._select_my_row(min(idx, len(self.my_voices) - 1))
        spoken = str(res.get("spoken") or "").strip()
        if spoken:
            self.controller.announce(spoken)
        return res

    def _get_speaker_lines_and_generated_count(self) -> Tuple[List[Any], int]:
        """Retorna (todas_as_falas_do_personagem, quantidade_com_audio_ja_gerado)."""
        all_spk_lines: List[Any] = []
        gen_count = 0
        for act in getattr(self.controller.project, "acts", []):
            for sc in getattr(act, "scenes", []):
                for ln in getattr(sc, "lines", []):
                    ln_spk = str(getattr(ln, "speaker", "") or "").strip().upper()
                    tracks = getattr(ln, "voice_tracks", None) or []
                    in_tracks = any(str(getattr(t, "speaker", "")).strip().upper() == self.target_speaker for t in tracks)
                    if ln_spk == self.target_speaker or in_tracks:
                        all_spk_lines.append(ln)
                        has_audio = bool(getattr(ln, "audio_path", None)) or any(
                            bool(getattr(t, "audio_path", None))
                            for t in tracks
                            if str(getattr(t, "speaker", "")).strip().upper() == self.target_speaker
                        )
                        if has_audio:
                            gen_count += 1
        return all_spk_lines, gen_count

    def _execute_post_voice_change_action(self, action: str, voice_name: str) -> None:
        all_spk_lines, _ = self._get_speaker_lines_and_generated_count()
        short_vname = voice_name.split("(")[0].split("[")[0].strip() or voice_name
        if action == "CURRENT_LINE":
            target_lid = self.target_line_id or (all_spk_lines[0].id if all_spk_lines else None)
            if target_lid:
                self.controller.record_client_action(
                    "VOICE_CHANGE_REGEN_CURRENT",
                    f"Regenerando fala atual ({target_lid}) de {self.target_speaker} com {short_vname}",
                    {"speaker": self.target_speaker, "line_id": target_lid, "voice_name": short_vname},
                )
                self.controller.enqueue_generation([GenJob(id=f"gen-{target_lid}", kind="line", line_id=target_lid, speaker=self.target_speaker, force_new=False, label=self.target_speaker, auto_play=True)])
        elif action == "ALL_SPEAKER_LINES" and all_spk_lines:
            self.controller.record_client_action(
                "VOICE_CHANGE_REGEN_ALL",
                f"Regenerando todas as {len(all_spk_lines)} falas de {self.target_speaker} com {short_vname}",
                {"speaker": self.target_speaker, "line_ids": [ln.id for ln in all_spk_lines], "voice_name": short_vname},
            )
            jobs = [GenJob(id=f"spk-regen-{ln.id}", kind="line", line_id=ln.id, speaker=self.target_speaker, force_new=False, label=self.target_speaker, auto_play=False) for ln in all_spk_lines]
            self.controller.enqueue_generation(jobs)
        else:
            self.controller.record_client_action(
                "VOICE_CHANGE_KEEP_AUDIO",
                f"Nova voz {short_vname} atribuída a {self.target_speaker} mantendo áudios atuais",
                {"speaker": self.target_speaker, "voice_name": short_vname},
            )
            self.controller.announce(f"Voz {short_vname} escalada para {self.target_speaker}. Áudios atuais mantidos (pressione G numa fala quando quiser regenerar).")

    def _maybe_prompt_post_voice_change(self, voice_name: str, synthesize_now: bool = False) -> bool:
        if synthesize_now:
            self._execute_post_voice_change_action("CURRENT_LINE", voice_name)
            return True
        all_spk_lines, gen_count = self._get_speaker_lines_and_generated_count()
        if gen_count > 0 and self.IsModal():
            short_vname = voice_name.split("(")[0].split("[")[0].strip() or voice_name
            dlg = VoiceChangeRegenDialog(
                self,
                controller=self.controller,
                speaker=self.target_speaker,
                voice_name=short_vname,
                speaker_lines_count=len(all_spk_lines),
                has_current_line=bool(self.target_line_id),
                origin_control=self.FindFocus() or self.my_list_ctrl,
            )
            dlg.ShowModal()
            chosen = dlg.chosen_action
            dlg.Destroy()
            self._execute_post_voice_change_action(chosen, voice_name)
            return True
        return False
