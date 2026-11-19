# Role: controller
"""Diálogo Nativo de Gerenciamento de Faixas e Takes da Fala (`Shift+L` / `Alt+T`).
Atalhos: Setas (navega), Espaço (muta), Enter (principal), M (modo), Esq/Dir ou [/] (volume),
,/. (pan com pré-escuta), E/Shift+E (espalhar estéreo), V (Rack VST), Delete (exclui), P (solo), Esc (fecha).
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional
import wx

import backend.main as bm
from ui_wx.controller import StudioController
from ui_wx.focus_guard import allow_tab_in_char, is_auto_repeat, schedule_safe_focus
from ui_wx.script_text import clean_voice_track_label, format_speaker_group_short

MIN_GAIN_DB = -60.0
MAX_GAIN_DB = 24.0


def format_source_type(source_type: Any) -> str:
    return {"elevenlabs": "ElevenLabs TTS", "mic": "Microfone / Overdub", "microphone": "Microfone / Overdub", "imported": "Arquivo Importado", "import": "Arquivo Importado", "demo_synth": "Sintetizador Demo"}.get(str(source_type or "").lower(), "Faixa de Áudio")


def _format_pan_short(pan_val: float, verbose: bool = False) -> str:
    if pan_val == 0:
        return "Centro"
    pct = abs(int(round(pan_val * 100)))
    return f"{pct}% {'à Esquerda' if pan_val < 0 else 'à Direita'}" if verbose else f"{pct}% {'Esq' if pan_val < 0 else 'Dir'}"


class VoiceTracksDialog(wx.Dialog):
    """Gerenciador de Faixas e Takes de Voz da Fala (`Shift+L` / `Alt+T`)."""

    def __init__(self, parent: wx.Window, controller: StudioController, line_id: str, selected_line_ids: Optional[List[str]] = None, origin_element_id: str = "script-timeline-focus-zone", origin_control: Optional[wx.Window] = None) -> None:
        super().__init__(parent, title="Gerenciador de Faixas e Takes da Fala (Shift+L)", size=(780, 460), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.controller = controller
        self.line_id = line_id
        self.selected_line_ids = selected_line_ids or []
        self.origin_element_id = origin_element_id
        self.origin_control = origin_control
        self.origin_panel: str = getattr(controller, "active_panel", "SCRIPT") or "SCRIPT"
        self._closed_handled: bool = False
        self.selected_idx: int = 0
        self._optimistic_gains: Dict[str, float] = {}
        self.open_vst_for_track_target_id: Optional[str] = None
        self._build_ui()
        self._refresh_tracks_list()
        line = self._get_current_line()
        tracks = self._get_tracks(line)
        is_exclusive = (getattr(line, "take_mode", "SIMULTANEOUS") if line else "SIMULTANEOUS") in ("EXCLUSIVE", "TAKE_EXCLUSIVE")
        self.controller.record_focus_change("voice-tracks-listbox", "SCRIPT")
        if tracks:
            spk_short = format_speaker_group_short(line) if line else "Personagem"
            mode_short = "Take Exclusivo" if is_exclusive else "Camadas"
            self.controller.announce(
                f"Faixas de voz de {spk_short} ({len(tracks)} faixas, {mode_short}). "
                f"{self._format_track_short(0, tracks, line)}"
            )
        else:
            self.controller.announce("Nenhuma faixa de áudio encontrada para esta fala.")
        schedule_safe_focus(self.list_ctrl)

    def _get_current_line(self) -> Optional[Any]:
        info = self.controller.find_line_info(self.line_id)
        return info["line"] if info else None

    def _get_tracks(self, line: Optional[Any]) -> List[Dict[str, Any]]:
        if not line:
            return []
        raw_tracks = getattr(line, "voice_tracks", None) or []
        if raw_tracks:
            out: List[Dict[str, Any]] = []
            for t in raw_tracks:
                if hasattr(t, "model_dump"):
                    out.append(t.model_dump())
                elif isinstance(t, dict):
                    out.append(dict(t))
            return out
        return [{"id": getattr(line, "active_track_id", None) or f"trk-primary-{line.id}", "label": f"Voz de {line.speaker}", "speaker": line.speaker, "source_type": "elevenlabs", "enabled": True, "volume": 1.0, "gain_db": float(getattr(line, "gain_db", 0.0) or 0.0), "pan": 0.0, "is_primary": True}]

    def _get_track_gain_db(self, trk: Dict[str, Any]) -> float:
        tid = str(trk.get("id", ""))
        if tid in self._optimistic_gains:
            return self._optimistic_gains[tid]
        gain = trk.get("gain_db")
        if isinstance(gain, (int, float)) and math.isfinite(gain):
            return float(gain)
        vol = trk.get("volume")
        if isinstance(vol, (int, float)) and math.isfinite(vol):
            return 20.0 * math.log10(max(float(vol), 1e-4))
        return 0.0

    def _build_ui(self) -> None:
        sizer = wx.BoxSizer(wx.VERTICAL)

        self.lbl_header = wx.StaticText(
            self,
            label="Faixas de Voz e Takes da Fala (Espaço=Ativar/Mutar, Enter=Principal, M=Modo, Esq/Dir=Volume, P=Solo):",
        )
        sizer.Add(self.lbl_header, 0, wx.ALL | wx.EXPAND, 10)

        self.list_ctrl = wx.ListCtrl(
            self,
            style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN | wx.WANTS_CHARS,
            name="Faixas de Voz da Fala",
        )
        self.list_ctrl.InsertColumn(0, "#", width=42)
        self.list_ctrl.InsertColumn(1, "Faixa / Personagem", width=210)
        self.list_ctrl.InsertColumn(2, "Fonte", width=130)
        self.list_ctrl.InsertColumn(3, "Papel", width=120)
        self.list_ctrl.InsertColumn(4, "Estado", width=90)
        self.list_ctrl.InsertColumn(5, "Volume (dB)", width=90)
        self.list_ctrl.InsertColumn(6, "Pan", width=80)
        sizer.Add(self.list_ctrl, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        btn_sizer = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_toggle = wx.Button(self, label="&Ativar/Mutar (Espaço)")
        self.btn_primary = wx.Button(self, label="&Principal (Enter)")
        self.btn_mode = wx.Button(self, label="Alternar &Modo (M)")
        self.btn_spread = wx.Button(self, label="&Espalhar Estéreo (E)")
        self.btn_vst = wx.Button(self, label="Rack &VST da Faixa (V)")
        self.btn_solo = wx.Button(self, label="Preview &Solo (P)")
        self.btn_delete = wx.Button(self, label="E&xcluir Faixa (Delete)")
        self.btn_close = wx.Button(self, wx.ID_CANCEL, label="&Fechar (Escape)")

        btn_sizer.Add(self.btn_toggle, 0, wx.RIGHT, 6)
        btn_sizer.Add(self.btn_primary, 0, wx.RIGHT, 6)
        btn_sizer.Add(self.btn_mode, 0, wx.RIGHT, 6)
        btn_sizer.Add(self.btn_spread, 0, wx.RIGHT, 6)
        btn_sizer.Add(self.btn_vst, 0, wx.RIGHT, 6)
        btn_sizer.Add(self.btn_solo, 0, wx.RIGHT, 6)
        btn_sizer.Add(self.btn_delete, 0, wx.RIGHT, 6)
        btn_sizer.AddStretchSpacer(1)
        btn_sizer.Add(self.btn_close, 0)
        sizer.Add(btn_sizer, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        self.SetSizer(sizer)
        self.CentreOnParent()

        self.list_ctrl.Bind(wx.EVT_KEY_DOWN, self._on_key_down)
        self.list_ctrl.Bind(wx.EVT_CHAR, allow_tab_in_char)
        self.list_ctrl.Bind(wx.EVT_CONTEXT_MENU, self._on_context_menu)
        self.btn_toggle.Bind(wx.EVT_BUTTON, lambda _e: self.action_toggle_track())
        self.btn_primary.Bind(wx.EVT_BUTTON, lambda _e: self.action_set_primary())
        self.btn_mode.Bind(wx.EVT_BUTTON, lambda _e: self.action_toggle_mode())
        self.btn_spread.Bind(wx.EVT_BUTTON, lambda _e: self.action_spread_stereo(False))
        self.btn_vst.Bind(wx.EVT_BUTTON, lambda _e: self.action_open_track_vst())
        self.btn_solo.Bind(wx.EVT_BUTTON, lambda _e: self.action_preview_solo())
        self.btn_delete.Bind(wx.EVT_BUTTON, lambda _e: self.action_delete_track())
        self.btn_close.Bind(wx.EVT_BUTTON, lambda _e: self._close_dialog())
        self.Bind(wx.EVT_CLOSE, self._on_window_close)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)

    def _refresh_tracks_list(self) -> None:
        line = self._get_current_line()
        tracks = self._get_tracks(line)
        take_mode = getattr(line, "take_mode", "SIMULTANEOUS") if line else "SIMULTANEOUS"
        is_exclusive = take_mode in ("EXCLUSIVE", "TAKE_EXCLUSIVE")
        active_track_id = getattr(line, "active_track_id", None) if line else None

        self.list_ctrl.Freeze()
        try:
            same_count = self.list_ctrl.GetItemCount() == len(tracks)
            if not same_count:
                self.list_ctrl.DeleteAllItems()
            for idx, trk in enumerate(tracks):
                is_primary = bool(trk.get("is_primary") or trk.get("id") == active_track_id)
                role = ("Take Ativo" if is_exclusive else "Voz Principal") if is_primary else "Camada"
                state_lbl = "Ativa" if trk.get("enabled", True) else "Muda"
                gain_val = self._get_track_gain_db(trk)
                pan_str = _format_pan_short(float(trk.get("pan") or 0.0), verbose=False)
                row = idx if same_count else self.list_ctrl.InsertItem(idx, str(idx + 1))
                if same_count:
                    self.list_ctrl.SetItem(row, 0, str(idx + 1))
                self.list_ctrl.SetItem(row, 1, str(trk.get("label") or trk.get("name") or "Sem nome"))
                self.list_ctrl.SetItem(row, 2, format_source_type(trk.get("source_type")))
                self.list_ctrl.SetItem(row, 3, role)
                self.list_ctrl.SetItem(row, 4, state_lbl)
                self.list_ctrl.SetItem(row, 5, f"{gain_val:+.1f} dB")
                self.list_ctrl.SetItem(row, 6, pan_str)

            if tracks:
                self.selected_idx = max(0, min(len(tracks) - 1, self.selected_idx))
                self.list_ctrl.SetItemState(
                    self.selected_idx,
                    wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED,
                    wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED,
                )
                self.list_ctrl.EnsureVisible(self.selected_idx)
        finally:
            self.list_ctrl.Thaw()

    def _format_track_short(self, idx: int, tracks: List[Dict[str, Any]], line: Optional[Any]) -> str:
        trk = tracks[idx]
        take_mode = getattr(line, "take_mode", "SIMULTANEOUS") if line else "SIMULTANEOUS"
        is_exclusive = take_mode in ("EXCLUSIVE", "TAKE_EXCLUSIVE")
        is_primary = bool(trk.get("is_primary") or trk.get("id") == getattr(line, "active_track_id", None))
        short_label = clean_voice_track_label(str(trk.get("label") or trk.get("name") or "Sem nome"))
        gain_val = self._get_track_gain_db(trk)
        extras: List[str] = []
        if not trk.get("enabled", True):
            extras.append("Muda")
        if is_primary:
            extras.append("Take Ativo" if is_exclusive else "Principal")
        pan_val = float(trk.get("pan") or 0.0)
        if abs(pan_val) >= 0.005:
            extras.append(f"Pan {_format_pan_short(pan_val, verbose=False)}")
        raw_src = str(trk.get("source_type") or "").lower()
        if raw_src and raw_src != "elevenlabs":
            extras.append(format_source_type(raw_src))
        tail = f", {', '.join(extras)}" if extras else ""
        return f"{idx + 1} de {len(tracks)}: {short_label}, {gain_val:+.1f} dB{tail}."

    def announce_track(self, idx: int) -> None:
        line = self._get_current_line()
        tracks = self._get_tracks(line)
        if not (0 <= idx < len(tracks)):
            return
        self.controller.announce(self._format_track_short(idx, tracks, line))

    def announce_track_details(self) -> None:
        line = self._get_current_line()
        tracks = self._get_tracks(line)
        if not (0 <= self.selected_idx < len(tracks)):
            return
        trk = tracks[self.selected_idx]
        take_mode = getattr(line, "take_mode", "SIMULTANEOUS") if line else "SIMULTANEOUS"
        is_exclusive = take_mode in ("EXCLUSIVE", "TAKE_EXCLUSIVE")
        is_primary = bool(trk.get("is_primary") or trk.get("id") == getattr(line, "active_track_id", None))
        primary_note = (" [Take Ativo]" if is_exclusive else " [Voz Principal]") if is_primary else " [Camada]"
        status_note = "Ativa" if trk.get("enabled", True) else "Muda / Desativada"
        gain_val = self._get_track_gain_db(trk)
        pan_str = _format_pan_short(float(trk.get("pan") or 0.0), verbose=True)
        src = format_source_type(trk.get("source_type"))
        label = trk.get("label") or trk.get("name") or "Sem nome"
        self.controller.announce(
            f"Faixa {self.selected_idx + 1} de {len(tracks)}: {label} [{src}]{primary_note}. "
            f"Estado: {status_note}. Volume: {gain_val:+.1f} dB. Pan: {pan_str}."
        )

    def move_selection(self, delta: int) -> None:
        line = self._get_current_line()
        tracks = self._get_tracks(line)
        if not tracks:
            return
        next_idx = max(0, min(len(tracks) - 1, self.selected_idx + delta))
        self.selected_idx = next_idx
        self._refresh_tracks_list()
        self.announce_track(next_idx)
        self.controller.record_client_action(
            "VOICE_TRACK_NAVIGATE",
            f"Navegou para faixa {next_idx + 1}",
            {"track_id": tracks[next_idx].get("id")},
        )

    def action_toggle_track(self) -> None:
        line = self._get_current_line()
        tracks = self._get_tracks(line)
        if not line or not tracks:
            return
        trk = tracks[self.selected_idx]
        new_enabled = not bool(trk.get("enabled", True))
        label = trk.get("label") or trk.get("name") or "Faixa"
        res = bm.toggle_voice_track(bm.LineTrackToggleRequest(line_id=line.id, track_id=str(trk.get("id"))))
        if not res.get("ok"):
            self.controller.announce(res.get("spoken") or "Não foi possível alterar o estado da faixa.")
            return
        self.controller.record_client_action("VOICE_TRACK_TOGGLE", f"Alternou ativação da faixa {label}: {new_enabled}", {"track_id": trk.get("id"), "enabled": new_enabled})
        self._refresh_tracks_list()
        self.controller._notify_state_change()
        self.controller.announce(res.get("spoken") or f"Faixa {label} {'ativada' if new_enabled else 'desativada'}.")

    def action_set_primary(self) -> None:
        line = self._get_current_line()
        tracks = self._get_tracks(line)
        if not line or not tracks:
            return
        trk = tracks[self.selected_idx]
        take_mode = getattr(line, "take_mode", "SIMULTANEOUS")
        is_exclusive = take_mode in ("EXCLUSIVE", "TAKE_EXCLUSIVE")
        label = trk.get("label") or trk.get("name") or "Faixa"
        res = bm.set_primary_voice_track(bm.LineTrackPrimaryRequest(line_id=line.id, track_id=str(trk.get("id"))))
        if not res.get("ok"):
            self.controller.announce(res.get("spoken") or "Não foi possível definir a faixa principal.")
            return
        msg = f"Take {label} definido como ativo exclusivo." if is_exclusive else (res.get("spoken") or f"Faixa {label} definida como voz principal da fala.")
        self.controller.record_client_action("VOICE_TRACK_PRIMARY", msg, {"track_id": trk.get("id")})
        self._refresh_tracks_list()
        self.controller._notify_state_change()
        self.controller.announce(msg)

    def action_toggle_mode(self) -> None:
        line = self._get_current_line()
        if not line:
            return
        take_mode = getattr(line, "take_mode", "SIMULTANEOUS")
        is_exclusive = take_mode in ("EXCLUSIVE", "TAKE_EXCLUSIVE")
        target_mode = "SIMULTANEOUS" if is_exclusive else "EXCLUSIVE"
        res = bm.set_voice_track_mode(bm.LineTrackModeRequest(line_id=line.id, take_mode=target_mode))
        if not res.get("ok"):
            self.controller.announce(res.get("spoken") or "Não foi possível alternar o modo de faixas.")
            return
        msg = res.get("spoken") or ("Modo de faixas alterado para Camadas Simultâneas." if target_mode == "SIMULTANEOUS" else "Modo de faixas alterado para Take Exclusivo.")
        self.controller.record_client_action("VOICE_TAKE_MODE_TOGGLE", msg, {"take_mode": target_mode})
        self._refresh_tracks_list()
        self.controller._notify_state_change()
        self.controller.announce(msg)

    def action_adjust_gain(self, delta_db: float) -> None:
        """Ajusta volume da faixa com Silêncio Cirúrgico do NVDA (fala apenas no limite retornado pelo backend)."""
        line = self._get_current_line()
        tracks = self._get_tracks(line)
        if not line or not tracks:
            return
        trk = tracks[self.selected_idx]
        tid = str(trk.get("id", ""))
        cur_gain = self._get_track_gain_db(trk)
        self.controller.silence_announcer()
        batch_ids = self.selected_line_ids if len(self.selected_line_ids) > 1 else None
        res = bm.set_voice_track_gain(bm.LineTrackGainRequest(line_id=line.id, track_id=tid, delta_db=delta_db, line_ids=batch_ids, auto_preview=True))
        if not res.get("ok"):
            self._optimistic_gains.pop(tid, None)
            self.controller.announce(res.get("spoken") or "Não foi possível ajustar o volume da faixa.")
            return
        next_gain = float(res["gain_db"]) if isinstance(res.get("gain_db"), (int, float)) else max(MIN_GAIN_DB, min(MAX_GAIN_DB, cur_gain + delta_db))
        self._optimistic_gains[tid] = next_gain
        self.controller.record_client_action("VOICE_TRACK_GAIN", f"Ajuste de volume: {delta_db:+.1f} dB ({next_gain:.1f} dB)", {"track_id": tid, "delta_db": delta_db, "gain_db": next_gain, "hit_limit": bool(res.get("hit_limit"))})
        if res.get("hit_limit") and res.get("limit_spoken"):
            self.controller.announce(res["limit_spoken"])
        self._refresh_tracks_list()
        self.controller._notify_state_change()

    def action_adjust_pan(self, delta_pan: float) -> None:
        """Ajusta Pan da faixa com Escuta Crítica (Silêncio do NVDA + pré-escuta; fala só nos limites e centro)."""
        line = self._get_current_line()
        tracks = self._get_tracks(line)
        if not line or not tracks:
            return
        trk = tracks[self.selected_idx]
        tid = str(trk.get("id", ""))
        cur_pan = round(float(trk.get("pan") or 0.0), 2)
        next_pan = max(-1.0, min(1.0, round(cur_pan + delta_pan, 2)))
        self.controller.silence_announcer()
        batch_ids = self.selected_line_ids if len(self.selected_line_ids) > 1 else None
        res = bm.set_voice_track_pan(bm.LineTrackPanRequest(line_id=line.id, track_id=tid, delta_pan=delta_pan, line_ids=batch_ids, auto_preview=True, update_cast=False))
        if not res.get("ok"):
            self.controller.announce(res.get("spoken") or "Não foi possível ajustar o pan da faixa.")
            return
        self.controller.record_client_action("VOICE_TRACK_PAN", f"Ajuste de pan: {next_pan:.2f}", {"track_id": tid, "pan": next_pan, "line_ids": self.selected_line_ids})
        if res.get("hit_limit") and res.get("limit_spoken"):
            self.controller.announce(res["limit_spoken"])
        self._refresh_tracks_list()
        self.controller._notify_state_change()

    def action_spread_stereo(self, reverse: bool = False) -> None:
        """Cicla modos de Auto-Espalhamento Estéreo nas faixas da fala ou seleção atual."""
        line = self._get_current_line()
        tracks = self._get_tracks(line)
        if not line or not tracks:
            return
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
        self._refresh_tracks_list()
        self.controller._notify_state_change()
        if res.get("spoken"):
            self.controller.announce(res["spoken"])

    def action_open_track_vst(self) -> None:
        """Abre o Rack VST focado exclusivamente na faixa de voz selecionada."""
        line = self._get_current_line()
        tracks = self._get_tracks(line)
        if not line or not tracks:
            return
        trk = tracks[self.selected_idx]
        tid = str(trk.get("id", ""))
        self.open_vst_for_track_target_id = f"{line.id}::{tid}"
        self._closed_handled = True
        self.controller.record_client_action("VOICE_TRACK_OPEN_VST", f"Abrindo Rack VST da faixa {trk.get('label', tid)}", {"target_id": self.open_vst_for_track_target_id})
        self.EndModal(wx.ID_OK) if self.IsModal() else self.Close()

    def action_delete_track(self) -> None:
        line = self._get_current_line()
        tracks = self._get_tracks(line)
        if not line or not tracks:
            return
        if len(tracks) <= 1:
            self.controller.announce("Não é possível remover a única faixa de voz da fala.")
            return
        trk = tracks[self.selected_idx]
        tid = str(trk.get("id", ""))
        label = trk.get("label") or trk.get("name") or "Faixa"
        res = bm.delete_voice_track(line_id=line.id, track_id=tid)
        if not res.get("ok"):
            self.controller.announce(res.get("spoken") or "Não foi possível remover a faixa.")
            return
        self.selected_idx = max(0, self.selected_idx - 1)
        self.controller.record_client_action("VOICE_TRACK_DELETE", f"Faixa removida: {label}", {"track_id": tid})
        self._refresh_tracks_list()
        self.controller._notify_state_change()
        self.controller.announce(res.get("spoken") or f"Faixa {label} removida da fala.")

    def action_preview_solo(self) -> None:
        line = self._get_current_line()
        tracks = self._get_tracks(line)
        if not line or not tracks:
            return
        trk = tracks[self.selected_idx]
        tid = str(trk.get("id", ""))
        label = trk.get("label") or trk.get("name") or "Faixa"
        self.controller.silence_announcer()
        self.controller.record_client_action("VOICE_TRACK_SOLO_PREVIEW", f"Preview solo da faixa {label}", {"track_id": tid})
        bm.preview_voice_track(bm.LineTrackPreviewRequest(line_id=line.id, track_id=tid))

    def _on_context_menu(self, _event: wx.ContextMenuEvent) -> None:
        menu = wx.Menu()
        m_toggle = menu.Append(wx.ID_ANY, "Ativar / Mutar Faixa\tEspaço")
        m_primary = menu.Append(wx.ID_ANY, "Definir como Voz Principal / Take Ativo\tEnter")
        m_mode = menu.Append(wx.ID_ANY, "Alternar Modo (Simultâneo / Exclusivo)\tM")
        m_spread = menu.Append(wx.ID_ANY, "Espalhar Vozes em Palco Estéreo\tE")
        m_vst = menu.Append(wx.ID_ANY, "Abrir Plugins VST desta Faixa\tV")
        menu.AppendSeparator()
        m_vol_up = menu.Append(wx.ID_ANY, "Aumentar Volume (+1 dB)\t]")
        m_vol_down = menu.Append(wx.ID_ANY, "Diminuir Volume (-1 dB)\t[")
        m_solo = menu.Append(wx.ID_ANY, "Ouvir Preview Solo\tP")
        menu.AppendSeparator()
        m_del = menu.Append(wx.ID_ANY, "Excluir Faixa\tDelete")

        self.Bind(wx.EVT_MENU, lambda _e: self.action_toggle_track(), m_toggle)
        self.Bind(wx.EVT_MENU, lambda _e: self.action_set_primary(), m_primary)
        self.Bind(wx.EVT_MENU, lambda _e: self.action_toggle_mode(), m_mode)
        self.Bind(wx.EVT_MENU, lambda _e: self.action_spread_stereo(False), m_spread)
        self.Bind(wx.EVT_MENU, lambda _e: self.action_open_track_vst(), m_vst)
        self.Bind(wx.EVT_MENU, lambda _e: self.action_adjust_gain(1.0), m_vol_up)
        self.Bind(wx.EVT_MENU, lambda _e: self.action_adjust_gain(-1.0), m_vol_down)
        self.Bind(wx.EVT_MENU, lambda _e: self.action_preview_solo(), m_solo)
        self.Bind(wx.EVT_MENU, lambda _e: self.action_delete_track(), m_del)

        self.PopupMenu(menu)
        menu.Destroy()

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        if code == wx.WXK_ESCAPE:
            if not is_auto_repeat(event):
                self._close_dialog()
            return
        event.Skip()

    def _on_key_down(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        uni = event.GetUnicodeKey()
        ch = chr(uni).lower() if uni != wx.WXK_NONE and 32 <= uni <= 126 else ""
        shift = event.ShiftDown()
        ctrl = event.ControlDown()
        alt = event.AltDown()
        rep = is_auto_repeat(event)

        if code == wx.WXK_DOWN:
            self.move_selection(1)
            return
        if code == wx.WXK_UP:
            self.move_selection(-1)
            return
        if code == wx.WXK_SPACE:
            if not rep:
                self.action_toggle_track()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            if not rep:
                self.action_set_primary()
            return
        if ch == "m" and not ctrl and not alt:
            if not rep:
                self.action_toggle_mode()
            return
        if ch == "e" and not ctrl and not alt:
            if not rep:
                self.action_spread_stereo(reverse=shift)
            return
        if ch == "v" and not ctrl and not alt:
            if not rep:
                self.action_open_track_vst()
            return
        if (code in (wx.WXK_LEFT, wx.WXK_RIGHT) or ch in ("[", "]")) and not ctrl and not alt:
            step = 3.0 if shift else 1.0
            is_down = code == wx.WXK_LEFT or ch == "["
            self.action_adjust_gain(-step if is_down else step)
            return
        if ch in (",", ".", "<", ">") and not ctrl and not alt:
            step = 0.2 if shift else 0.1
            is_left = ch in (",", "<")
            self.action_adjust_pan(-step if is_left else step)
            return
        if code == wx.WXK_DELETE and not ctrl and not alt:
            if not rep:
                self.action_delete_track()
            return
        if ch == "p" and not ctrl and not alt:
            if not rep:
                self.action_preview_solo()
            return
        if ch == "h" and not ctrl and not alt:
            if not rep:
                self.announce_track_details()
            return
        event.Skip()

    def _finalize_close(self) -> None:
        if self._closed_handled:
            return
        self._closed_handled = True
        self.controller.record_focus_change(self.origin_element_id, self.origin_panel)
        schedule_safe_focus(self.origin_control)
        self.controller.announce("Gerenciador de camadas de voz fechado.")

    def _on_window_close(self, event: wx.CloseEvent) -> None:
        self._finalize_close()
        event.Skip()

    def _close_dialog(self) -> None:
        self._finalize_close()
        self.EndModal(wx.ID_CANCEL) if self.IsModal() else self.Close()
