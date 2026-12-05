# Role: controller
"""Ações in-place de edição, pré-escuta com debounce e reprodução de contexto da cena."""

from __future__ import annotations

import logging
import sys
from typing import Any

import wx

from backend.main import (
    SfxEventUpdateRequest,
    SfxRemoveRequest,
    remove_anchored_sfx,
    update_anchored_sfx_event,
)
from ui_wx.focus_guard import is_window_alive

_LOGGER = logging.getLogger(__name__)
_TIMER_STOP_ERRORS = (getattr(wx, "PyDeadObjectError", RuntimeError), RuntimeError)


def _facade_attr(name: str, fallback: Any) -> Any:
    facade = sys.modules.get("ui_wx.dialogs.scene_events_dialog")
    return getattr(facade, name, fallback) if facade is not None else fallback


def toggle_loop_selected(dlg: Any) -> None:
    ev = dlg._current_event()
    if not ev:
        return
    new_loop = not bool(getattr(ev, "loop_scene", False))
    upd_fn = _facade_attr("update_anchored_sfx_event", update_anchored_sfx_event)
    req_cls = _facade_attr("SfxEventUpdateRequest", SfxEventUpdateRequest)
    res = upd_fn(req_cls(event_id=ev.id, loop_scene=new_loop, auto_preview=False, active_panel="SCRIPT"))
    if res.get("ok"):
        dlg.refresh_events(preserve_event_id=ev.id)
        lbl = "ativada (crossfade contínuo na cena)" if new_loop else "desativada (reprodução única)"
        dlg.ctrl.announce(f"Repetição em loop {lbl} para '{ev.name}'.", assertive=True)
    else:
        dlg.ctrl.announce(res.get("spoken", "Falha ao alternar loop."), assertive=True)


def toggle_mute_selected(dlg: Any) -> None:
    ev = dlg._current_event()
    if not ev:
        return
    upd_fn = _facade_attr("update_anchored_sfx_event", update_anchored_sfx_event)
    req_cls = _facade_attr("SfxEventUpdateRequest", SfxEventUpdateRequest)
    res = upd_fn(req_cls(event_id=ev.id, muted=not bool(ev.muted), active_panel="SCRIPT"))
    dlg.refresh_events(preserve_event_id=ev.id)
    updated = dlg._current_event()
    if updated:
        state_lbl = "Mudo (Silenciado)" if updated.muted else "Ativo"
        dlg.ctrl.announce(f"{updated.name}: {state_lbl}.", assertive=True)
    else:
        dlg.ctrl.announce(res.get("spoken", "Estado atualizado."), assertive=True)


def schedule_debounced_preview(dlg: Any, event_id: str) -> None:
    upd_fn = _facade_attr("update_anchored_sfx_event", update_anchored_sfx_event)
    req_cls = _facade_attr("SfxEventUpdateRequest", SfxEventUpdateRequest)
    app = wx.GetApp()
    if app is None or not app.IsMainLoopRunning():
        upd_fn(req_cls(event_id=event_id, auto_preview=True, active_panel="SCRIPT"))
        return
    if dlg._preview_timer is not None:
        try:
            dlg._preview_timer.Stop()
        except _TIMER_STOP_ERRORS as exc:
            _LOGGER.debug("Temporizador de pré-escuta indisponível ao reagendar: %s", exc)
    def _run_preview(eid: str = event_id) -> None:
        if not is_window_alive(dlg):
            return
        upd_fn(req_cls(event_id=eid, auto_preview=True, active_panel="SCRIPT"))

    dlg._preview_timer = wx.CallLater(50, _run_preview)


def cancel_debounced_preview(dlg: Any) -> None:
    if dlg._preview_timer is not None:
        try:
            dlg._preview_timer.Stop()
        except _TIMER_STOP_ERRORS as exc:
            _LOGGER.debug("Temporizador de pré-escuta já encerrado ao cancelar: %s", exc)
        dlg._preview_timer = None


def toggle_context_playback_selected(dlg: Any) -> None:
    if dlg.ctrl.is_currently_playing():
        dlg.ctrl.pause_playback()
        return
    ev = dlg._current_event()
    if not ev:
        dlg.ctrl.announce("Nenhum efeito selecionado para reproduzir em contexto.", assertive=True)
        return
    lid, wid, _, _ = dlg._resolve_event_anchor_info(ev)
    ev_start_ms, _ = dlg.ctrl.audio_engine.resolve_event_timeline_window(dlg.ctrl.project, ev)
    dlg.ctrl.start_playback(cursor_ms=ev_start_ms, mode="CONTINUOUS", line_id=lid, word_id=wid)


def adjust_gain_selected(dlg: Any, delta_db: float) -> None:
    """Cala o NVDA durante o ajuste de volume, falando apenas nos limites (-60 / +24 dB)."""
    ev = dlg._current_event()
    if not ev:
        return
    dlg.ctrl.silence_announcer()
    use_deb = bool(wx.GetApp() and wx.GetApp().IsMainLoopRunning())
    upd_fn = _facade_attr("update_anchored_sfx_event", update_anchored_sfx_event)
    req_cls = _facade_attr("SfxEventUpdateRequest", SfxEventUpdateRequest)
    res = upd_fn(req_cls(event_id=ev.id, delta_gain_db=delta_db, auto_preview=not use_deb, active_panel="SCRIPT"))
    dlg.refresh_events(preserve_event_id=ev.id)
    if use_deb and not res.get("hit_limit"):
        dlg._schedule_debounced_preview(ev.id)
    if res.get("hit_limit") and res.get("limit_spoken"):
        dlg.ctrl.announce(res["limit_spoken"], assertive=True)


def adjust_pan_selected(dlg: Any, delta_pan: float, is_end: bool = False) -> None:
    """Cala o NVDA durante o ajuste de pan, falando apenas ao atingir os limites (-1.0 / +1.0)."""
    ev = dlg._current_event()
    if not ev:
        return
    dlg.ctrl.silence_announcer()
    use_deb = bool(wx.GetApp() and wx.GetApp().IsMainLoopRunning())
    upd_fn = _facade_attr("update_anchored_sfx_event", update_anchored_sfx_event)
    req_cls = _facade_attr("SfxEventUpdateRequest", SfxEventUpdateRequest)
    req = req_cls(
        event_id=ev.id, delta_pan_end=delta_pan if is_end else None,
        delta_pan=None if is_end else delta_pan, auto_preview=not use_deb, active_panel="SCRIPT",
    )
    res = upd_fn(req) or {}
    dlg.refresh_events(preserve_event_id=ev.id)
    hit_limit = res.get("hit_limit") if isinstance(res, dict) else None
    limit_spoken = (res.get("limit_spoken") or "") if isinstance(res, dict) else ""
    if use_deb and not hit_limit:
        dlg._schedule_debounced_preview(ev.id)
    if hit_limit or limit_spoken:
        msg = limit_spoken or (
            "Limite esquerdo atingido (-1.0)."
            if (hit_limit == "MIN" or (hit_limit != "MAX" and delta_pan < 0))
            else "Limite direito atingido (+1.0)."
        )
        dlg.ctrl.announce(msg, assertive=True)


def adjust_offset_selected(dlg: Any, delta_ms: int) -> None:
    ev = dlg._current_event()
    if not ev:
        return
    upd_fn = _facade_attr("update_anchored_sfx_event", update_anchored_sfx_event)
    req_cls = _facade_attr("SfxEventUpdateRequest", SfxEventUpdateRequest)
    res = upd_fn(req_cls(event_id=ev.id, delta_offset_ms=delta_ms, auto_preview=True, active_panel="SCRIPT"))
    dlg.refresh_events(preserve_event_id=ev.id)
    updated = dlg._current_event()
    if updated:
        off_s = updated.offset_ms / 1000.0
        mode_s = "abrindo espaço com Ripple" if updated.entry_mode != "OVERLAP" else "sobrepondo fala anterior"
        dlg.ctrl.announce(f"Antecedência de {updated.name}: {off_s:+.1f}s ({mode_s}).", assertive=True)
    else:
        dlg.ctrl.announce(res.get("spoken", "Antecedência ajustada."), assertive=True)


def nudge_offset_ms_selected(dlg: Any, delta_ms: int) -> None:
    ev = dlg._current_event()
    if not ev:
        return
    dlg.ctrl.silence_announcer()
    use_deb = bool(wx.GetApp() and wx.GetApp().IsMainLoopRunning())
    new_off = int(getattr(ev, "offset_ms", 0) or 0) + int(delta_ms)
    upd_fn = _facade_attr("update_anchored_sfx_event", update_anchored_sfx_event)
    req_cls = _facade_attr("SfxEventUpdateRequest", SfxEventUpdateRequest)
    upd_fn(req_cls(event_id=ev.id, offset_ms=new_off, auto_preview=not use_deb, active_panel="SCRIPT"))
    dlg.refresh_events(preserve_event_id=ev.id)
    if use_deb:
        dlg._schedule_debounced_preview(ev.id)


def toggle_entry_mode_selected(dlg: Any) -> None:
    ev = dlg._current_event()
    if not ev:
        return
    cur_mode = str(getattr(ev, "entry_mode", "RIPPLE") or "RIPPLE").upper()
    next_mode = "OVERLAP" if cur_mode != "OVERLAP" else "RIPPLE"
    upd_fn = _facade_attr("update_anchored_sfx_event", update_anchored_sfx_event)
    req_cls = _facade_attr("SfxEventUpdateRequest", SfxEventUpdateRequest)
    upd_fn(req_cls(event_id=ev.id, entry_mode=next_mode, auto_preview=False, active_panel="SCRIPT"))
    dlg.refresh_events(preserve_event_id=ev.id)
    updated = dlg._current_event()
    if updated:
        mode_desc = "Abrir Espaço na Timeline (Ripple)" if updated.entry_mode == "RIPPLE" else "Sobrepor na Fala Anterior (Overlap)"
        dlg.ctrl.announce(f"Modo de entrada de {updated.name}: {mode_desc}.", assertive=True)


def preview_selected(dlg: Any) -> None:
    ev = dlg._current_event()
    if not ev:
        return
    dlg.ctrl.silence_announcer()
    upd_fn = _facade_attr("update_anchored_sfx_event", update_anchored_sfx_event)
    req_cls = _facade_attr("SfxEventUpdateRequest", SfxEventUpdateRequest)
    upd_fn(req_cls(event_id=ev.id, auto_preview=True, active_panel="SCRIPT"))


def delete_selected(dlg: Any) -> None:
    ev = dlg._current_event()
    if not ev:
        return
    rm_fn = _facade_attr("remove_anchored_sfx", remove_anchored_sfx)
    rm_req_cls = _facade_attr("SfxRemoveRequest", SfxRemoveRequest)
    res = rm_fn(rm_req_cls(event_id=ev.id, scene_id=dlg.scene_id, active_panel="SCRIPT"))
    dlg.refresh_events()
    spoken = res.get("spoken", "Efeito removido.")
    if dlg.filtered_events:
        nxt = dlg._current_event()
        if nxt:
            spoken += f" Agora em: {dlg.format_event_speech(nxt, dlg.selected_index)}"
    else:
        spoken += " Nenhum efeito restante na cena."
    dlg.ctrl.announce(spoken, assertive=True)
