# Role: controller
"""Ações de edição, menu de contexto e fechamento do Gerenciador de Faixas de Voz."""

from __future__ import annotations

import sys
from typing import Any, Dict, List, Optional, Tuple
import wx

import backend.main as bm
from ui_wx.dialogs.voice_tracks_formatting import CONTEXT_MENU_ITEMS, clamp_gain_db, clamp_pan
from ui_wx.focus_guard import is_auto_repeat, schedule_safe_focus


def _facade_schedule_safe_focus(win: Any, delay_ms: int = 30, select_all: bool = False) -> None:
    mod = sys.modules.get("ui_wx.dialogs.voice_tracks_dialog")
    fn = getattr(mod, "schedule_safe_focus", schedule_safe_focus) if mod is not None else schedule_safe_focus
    fn(win, delay_ms=delay_ms, select_all=select_all)


def _facade_is_auto_repeat(event: Any) -> bool:
    mod = sys.modules.get("ui_wx.dialogs.voice_tracks_dialog")
    fn = getattr(mod, "is_auto_repeat", is_auto_repeat) if mod is not None else is_auto_repeat
    return bool(fn(event))


class VoiceTracksActionsMixin:
    """Mixin com mutações de faixa, pré-escuta, menu de contexto e fechamento."""

    def _require_line_tracks(self) -> Optional[Tuple[Any, List[Dict[str, Any]], Dict[str, Any]]]:
        line = self._get_current_line()
        tracks = self._get_tracks(line)
        if not line or not tracks:
            return None
        self.selected_idx = max(0, min(len(tracks) - 1, int(self.selected_idx)))
        return line, tracks, tracks[self.selected_idx]

    def _commit_refresh(self) -> None:
        self._refresh_tracks_list()
        self.controller._notify_state_change()

    def action_toggle_track(self) -> None:
        ctx = self._require_line_tracks()
        if not ctx:
            return
        line, _tracks, trk = ctx
        new_enabled = not bool(trk.get("enabled", True))
        label = trk.get("label") or trk.get("name") or "Faixa"
        res = bm.toggle_voice_track(bm.LineTrackToggleRequest(line_id=line.id, track_id=str(trk.get("id"))))
        if not res.get("ok"):
            self.controller.announce(res.get("spoken") or "Não foi possível alterar o estado da faixa.")
            return
        self.controller.record_client_action("VOICE_TRACK_TOGGLE", f"Alternou ativação da faixa {label}: {new_enabled}", {"track_id": trk.get("id"), "enabled": new_enabled})
        self._commit_refresh()
        self.controller.announce(res.get("spoken") or f"Faixa {label} {'ativada' if new_enabled else 'desativada'}.")

    def action_set_primary(self) -> None:
        ctx = self._require_line_tracks()
        if not ctx:
            return
        line, _tracks, trk = ctx
        is_exclusive = getattr(line, "take_mode", "SIMULTANEOUS") in ("EXCLUSIVE", "TAKE_EXCLUSIVE")
        label = trk.get("label") or trk.get("name") or "Faixa"
        res = bm.set_primary_voice_track(bm.LineTrackPrimaryRequest(line_id=line.id, track_id=str(trk.get("id"))))
        if not res.get("ok"):
            self.controller.announce(res.get("spoken") or "Não foi possível definir a faixa principal.")
            return
        msg = f"Take {label} definido como ativo exclusivo." if is_exclusive else (res.get("spoken") or f"Faixa {label} definida como voz principal da fala.")
        self.controller.record_client_action("VOICE_TRACK_PRIMARY", msg, {"track_id": trk.get("id")})
        self._commit_refresh()
        self.controller.announce(msg)

    def action_toggle_mode(self) -> None:
        line = self._get_current_line()
        if not line:
            return
        is_exclusive = getattr(line, "take_mode", "SIMULTANEOUS") in ("EXCLUSIVE", "TAKE_EXCLUSIVE")
        target_mode = "SIMULTANEOUS" if is_exclusive else "EXCLUSIVE"
        res = bm.set_voice_track_mode(bm.LineTrackModeRequest(line_id=line.id, take_mode=target_mode))
        if not res.get("ok"):
            self.controller.announce(res.get("spoken") or "Não foi possível alternar o modo de faixas.")
            return
        msg = res.get("spoken") or ("Modo de faixas alterado para Camadas Simultâneas." if target_mode == "SIMULTANEOUS" else "Modo de faixas alterado para Take Exclusivo.")
        self.controller.record_client_action("VOICE_TAKE_MODE_TOGGLE", msg, {"take_mode": target_mode})
        self._commit_refresh()
        self.controller.announce(msg)

    def action_adjust_gain(self, delta_db: float) -> None:
        """Ajusta volume da faixa com Silêncio Cirúrgico do NVDA (fala apenas no limite retornado pelo backend)."""
        ctx = self._require_line_tracks()
        if not ctx:
            return
        line, _tracks, trk = ctx
        tid = str(trk.get("id", ""))
        cur_gain = self._get_track_gain_db(trk)
        self.controller.silence_announcer()
        batch_ids = self.selected_line_ids if len(self.selected_line_ids) > 1 else None
        res = bm.set_voice_track_gain(bm.LineTrackGainRequest(line_id=line.id, track_id=tid, delta_db=delta_db, line_ids=batch_ids, auto_preview=True))
        if not res.get("ok"):
            self._optimistic_gains.pop(tid, None)
            self.controller.announce(res.get("spoken") or "Não foi possível ajustar o volume da faixa.")
            return
        next_gain = float(res["gain_db"]) if isinstance(res.get("gain_db"), (int, float)) else clamp_gain_db(cur_gain, delta_db)
        self._optimistic_gains[tid] = next_gain
        self.controller.record_client_action("VOICE_TRACK_GAIN", f"Ajuste de volume: {delta_db:+.1f} dB ({next_gain:.1f} dB)", {"track_id": tid, "delta_db": delta_db, "gain_db": next_gain, "hit_limit": bool(res.get("hit_limit"))})
        if res.get("hit_limit") and res.get("limit_spoken"):
            self.controller.announce(res["limit_spoken"])
        self._commit_refresh()

    def action_adjust_pan(self, delta_pan: float) -> None:
        """Ajusta Pan da faixa com Escuta Crítica (Silêncio do NVDA + pré-escuta; fala só nos limites e centro)."""
        ctx = self._require_line_tracks()
        if not ctx:
            return
        line, _tracks, trk = ctx
        tid = str(trk.get("id", ""))
        next_pan = clamp_pan(float(trk.get("pan") or 0.0), delta_pan)
        self.controller.silence_announcer()
        batch_ids = self.selected_line_ids if len(self.selected_line_ids) > 1 else None
        res = bm.set_voice_track_pan(bm.LineTrackPanRequest(line_id=line.id, track_id=tid, delta_pan=delta_pan, line_ids=batch_ids, auto_preview=True, update_cast=False))
        if not res.get("ok"):
            self.controller.announce(res.get("spoken") or "Não foi possível ajustar o pan da faixa.")
            return
        self.controller.record_client_action("VOICE_TRACK_PAN", f"Ajuste de pan: {next_pan:.2f}", {"track_id": tid, "pan": next_pan, "line_ids": self.selected_line_ids})
        if res.get("hit_limit") and res.get("limit_spoken"):
            self.controller.announce(res["limit_spoken"])
        self._commit_refresh()

    def action_spread_stereo(self, reverse: bool = False) -> None:
        """Cicla modos de Auto-Espalhamento Estéreo nas faixas da fala ou seleção atual."""
        ctx = self._require_line_tracks()
        if not ctx:
            return
        line, tracks, _trk = ctx
        if len(tracks) < 2:
            self.controller.announce("O auto-espalhamento estéreo requer 2 ou mais faixas nesta fala.")
            return
        mode = "CYCLE_REV" if reverse else "CYCLE"
        batch_ids = self.selected_line_ids if len(self.selected_line_ids) > 1 else None
        res = bm.set_voice_track_pan(bm.LineTrackPanRequest(line_id=line.id, spread_mode=mode, line_ids=batch_ids, auto_preview=True, update_cast=False))
        if not res.get("ok"):
            self.controller.announce(res.get("spoken") or "Não foi possível aplicar o espalhamento estéreo.")
            return
        self.controller.record_client_action("VOICE_TRACK_SPREAD", f"Espalhamento estéreo ({mode}) na fala {line.id}", {"line_id": line.id, "mode": mode, "line_ids": self.selected_line_ids})
        self._commit_refresh()
        if res.get("spoken"):
            self.controller.announce(res["spoken"])

    def action_open_track_vst(self) -> None:
        """Abre o Rack VST focado exclusivamente na faixa de voz selecionada."""
        ctx = self._require_line_tracks()
        if not ctx:
            return
        line, _tracks, trk = ctx
        tid = str(trk.get("id", ""))
        self.open_vst_for_track_target_id = f"{line.id}::{tid}"
        self._closed_handled = True
        self.controller.record_client_action("VOICE_TRACK_OPEN_VST", f"Abrindo Rack VST da faixa {trk.get('label', tid)}", {"target_id": self.open_vst_for_track_target_id})
        self.EndModal(wx.ID_OK) if self.IsModal() else self.Close()

    def action_delete_track(self) -> None:
        ctx = self._require_line_tracks()
        if not ctx:
            return
        line, tracks, trk = ctx
        if len(tracks) <= 1:
            self.controller.announce("Não é possível remover a única faixa de voz da fala.")
            return
        tid = str(trk.get("id", ""))
        label = trk.get("label") or trk.get("name") or "Faixa"
        res = bm.delete_voice_track(line_id=line.id, track_id=tid)
        if not res.get("ok"):
            self.controller.announce(res.get("spoken") or "Não foi possível remover a faixa.")
            return
        self.selected_idx = max(0, self.selected_idx - 1)
        self.controller.record_client_action("VOICE_TRACK_DELETE", f"Faixa removida: {label}", {"track_id": tid})
        self._commit_refresh()
        self.controller.announce(res.get("spoken") or f"Faixa {label} removida da fala.")

    def action_preview_solo(self) -> None:
        ctx = self._require_line_tracks()
        if not ctx:
            return
        line, _tracks, trk = ctx
        tid = str(trk.get("id", ""))
        label = trk.get("label") or trk.get("name") or "Faixa"
        self.controller.silence_announcer()
        self.controller.record_client_action("VOICE_TRACK_SOLO_PREVIEW", f"Preview solo da faixa {label}", {"track_id": tid})
        bm.preview_voice_track(bm.LineTrackPreviewRequest(line_id=line.id, track_id=tid))

    def _on_context_menu(self, _event: wx.ContextMenuEvent) -> None:
        handlers = {
            "toggle": self.action_toggle_track,
            "primary": self.action_set_primary,
            "mode": self.action_toggle_mode,
            "spread": lambda: self.action_spread_stereo(False),
            "vst": self.action_open_track_vst,
            "vol_up": lambda: self.action_adjust_gain(1.0),
            "vol_down": lambda: self.action_adjust_gain(-1.0),
            "solo": self.action_preview_solo,
            "delete": self.action_delete_track,
        }
        menu = wx.Menu()
        for label, key in CONTEXT_MENU_ITEMS:
            if label == "---":
                menu.AppendSeparator()
                continue
            item = menu.Append(wx.ID_ANY, label)
            self.Bind(wx.EVT_MENU, lambda _e, fn=handlers[key]: fn(), item)
        self.PopupMenu(menu)
        menu.Destroy()

    def _finalize_close(self) -> None:
        if self._closed_handled:
            return
        self._closed_handled = True
        self.controller.record_focus_change(self.origin_element_id, self.origin_panel)
        _facade_schedule_safe_focus(self.origin_control)
        self.controller.announce("Gerenciador de camadas de voz fechado.")

    def _on_window_close(self, event: wx.CloseEvent) -> None:
        self._finalize_close()
        event.Skip()

    def _close_dialog(self) -> None:
        self._finalize_close()
        self.EndModal(wx.ID_CANCEL) if self.IsModal() else self.Close()
