# Role: controller
"""Ações de ciclagem e dropdown pesquisável (Pre-Roll, Modo, Camada, Fade-In/Out)."""

from __future__ import annotations

import sys
from typing import Any, List, Optional

from backend.main import SfxEventUpdateRequest, update_anchored_sfx_event
from backend.models.project import StemLayer
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog, CycleDropdownItem
from ui_wx.focus_guard import schedule_safe_focus


def _facade_attr(name: str, fallback: Any) -> Any:
    facade = sys.modules.get("ui_wx.dialogs.scene_events_dialog")
    return getattr(facade, name, fallback) if facade is not None else fallback


def show_cycle_dropdown(
    dlg: Any,
    title: str,
    items: List[CycleDropdownItem],
    init_idx: int,
    on_select: Any,
    spoken_msg: Optional[List[str]] = None,
) -> None:
    dd_cls = _facade_attr("CycleDropdownDialog", CycleDropdownDialog)
    dd = dd_cls(
        parent=dlg.GetTopLevelParent(), controller=dlg.ctrl, title=title, items=items,
        initial_selected_idx=init_idx, origin_element_id="scene-events-manager-list",
        origin_control=dlg.list_ctrl, on_select=on_select,
    )
    dd.ShowModal()
    dd.Destroy()
    _facade_attr("schedule_safe_focus", schedule_safe_focus)(dlg.list_ctrl)
    if spoken_msg:
        dlg.ctrl.announce(spoken_msg[0], assertive=True)


def open_offset_dropdown(dlg: Any) -> None:
    ev = dlg._current_event()
    if not ev:
        return
    item_cls = _facade_attr("CycleDropdownItem", CycleDropdownItem)
    upd_fn = _facade_attr("update_anchored_sfx_event", update_anchored_sfx_event)
    req_cls = _facade_attr("SfxEventUpdateRequest", SfxEventUpdateRequest)
    opts = dlg.PREROLL_OPTIONS
    cur_off = int(getattr(ev, "offset_ms", 0) or 0)
    cur_idx = min(range(len(opts)), key=lambda i: abs(opts[i][0] - cur_off))
    items = [
        item_cls(id=str(ms), label=lbl, description=f"Antecedência de {ms / 1000.0:+.1f}s em relação à palavra ancorada", is_current=(i == cur_idx))
        for i, (ms, lbl) in enumerate(opts)
    ]
    spoken_msg: List[str] = []

    def _on_sel(it: CycleDropdownItem) -> None:
        new_off = int(it.id)
        upd_fn(req_cls(event_id=ev.id, offset_ms=new_off, auto_preview=True, active_panel="SCRIPT"))
        dlg.refresh_events(preserve_event_id=ev.id)
        spoken_msg.append(f"Antecedência de {ev.name} definida para {new_off / 1000.0:+.1f}s.")

    dlg._show_cycle_dropdown(f"Antecedência / Pre-Roll — {ev.name}", items, cur_idx, _on_sel, spoken_msg)


def cycle_offset_selected(dlg: Any, step: int) -> None:
    ev = dlg._current_event()
    if not ev:
        return
    opts = dlg.PREROLL_OPTIONS
    cur_off = int(getattr(ev, "offset_ms", 0) or 0)
    cur_idx = min(range(len(opts)), key=lambda i: abs(opts[i][0] - cur_off))
    new_off = opts[(cur_idx + step) % len(opts)][0]
    upd_fn = _facade_attr("update_anchored_sfx_event", update_anchored_sfx_event)
    req_cls = _facade_attr("SfxEventUpdateRequest", SfxEventUpdateRequest)
    upd_fn(req_cls(event_id=ev.id, offset_ms=new_off, auto_preview=True, active_panel="SCRIPT"))
    dlg.refresh_events(preserve_event_id=ev.id)
    updated = dlg._current_event()
    if updated:
        dlg.ctrl.announce(f"Antecedência de {updated.name}: {new_off / 1000.0:+.1f}s.", assertive=True)


def open_entry_mode_dropdown(dlg: Any) -> None:
    ev = dlg._current_event()
    if not ev:
        return
    item_cls = _facade_attr("CycleDropdownItem", CycleDropdownItem)
    upd_fn = _facade_attr("update_anchored_sfx_event", update_anchored_sfx_event)
    req_cls = _facade_attr("SfxEventUpdateRequest", SfxEventUpdateRequest)
    cur_mode = str(getattr(ev, "entry_mode", "RIPPLE") or "RIPPLE").upper()
    options = [
        ("RIPPLE", "Abrir Espaço na Linha do Tempo (Ripple)"),
        ("OVERLAP", "Sobrepor à Fala Anterior (Overlap)"),
    ]
    items = [item_cls(id=code, label=lbl, description=lbl, is_current=(code == cur_mode)) for code, lbl in options]

    def _on_sel(it: CycleDropdownItem) -> None:
        upd_fn(req_cls(event_id=ev.id, entry_mode=it.id, auto_preview=False, active_panel="SCRIPT"))
        dlg.refresh_events(preserve_event_id=ev.id)
        updated = dlg._current_event()
        if updated:
            dlg.ctrl.announce(f"Modo de entrada de {updated.name}: {it.label}.", assertive=True)

    dlg._show_cycle_dropdown(f"Modo de Entrada — {ev.name}", items, 0 if cur_mode == "RIPPLE" else 1, _on_sel)


def cycle_layer_selected(dlg: Any, step: int) -> None:
    ev = dlg._current_event()
    if not ev:
        return
    order = [StemLayer.SFX, StemLayer.AMBIENCE, StemLayer.MUSIC]
    cur_idx = order.index(ev.layer) if ev.layer in order else 0
    next_layer = order[(cur_idx + step) % len(order)]
    upd_fn = _facade_attr("update_anchored_sfx_event", update_anchored_sfx_event)
    req_cls = _facade_attr("SfxEventUpdateRequest", SfxEventUpdateRequest)
    upd_fn(req_cls(event_id=ev.id, layer=next_layer, auto_preview=False, active_panel="SCRIPT"))
    dlg.refresh_events(preserve_event_id=ev.id)
    updated = dlg._current_event()
    if updated:
        dlg.ctrl.announce(f"Camada alterada para {updated.layer.value}: {updated.name}.", assertive=True)


def open_layer_dropdown(dlg: Any) -> None:
    ev = dlg._current_event()
    if not ev:
        return
    item_cls = _facade_attr("CycleDropdownItem", CycleDropdownItem)
    upd_fn = _facade_attr("update_anchored_sfx_event", update_anchored_sfx_event)
    req_cls = _facade_attr("SfxEventUpdateRequest", SfxEventUpdateRequest)
    layer_specs = [
        (StemLayer.SFX, "SFX", "SFX — Efeito Sonoro Pontual", "Efeito sonoro pontual ancorado a palavras ou cenas"),
        (StemLayer.AMBIENCE, "AMBIENCE", "AMBIENCE — Ambiência Contínua em Loop", "Ambiência de fundo contínua em repetição suave"),
        (StemLayer.MUSIC, "MUSIC", "MUSIC — Trilha Musical com Auto-Ducking", "Trilha sonora musical sujeita a atenuação automática sob a voz"),
    ]
    cur_idx = next((i for i, (l_enum, _, _, _) in enumerate(layer_specs) if ev.layer == l_enum), 0)
    items = [item_cls(id=val, label=lbl, description=desc, is_current=(i == cur_idx)) for i, (_, val, lbl, desc) in enumerate(layer_specs)]
    spoken_msg: List[str] = []

    def _on_sel(it: CycleDropdownItem) -> None:
        target_l = next((l for l in StemLayer if l.value == it.id), StemLayer.SFX)
        upd_fn(req_cls(event_id=ev.id, layer=target_l, active_panel="SCRIPT"))
        dlg.refresh_events(preserve_event_id=ev.id)
        spoken_msg.append(f"Camada definida para {target_l.value}.")

    dlg._show_cycle_dropdown(f"Camada de Destino — {ev.name}", items, cur_idx, _on_sel, spoken_msg)


def _cycle_fade(dlg: Any, direction: int, is_out: bool) -> None:
    ev = dlg._current_event()
    if not ev:
        return
    presets = dlg.FADE_OUT_PRESETS if is_out else dlg.FADE_IN_PRESETS
    field = "fade_out_ms" if is_out else "fade_in_ms"
    label = "Fade-out" if is_out else "Fade-in"
    raw = getattr(ev, field, 0)
    cur_fade = int(raw if raw is not None else 0)
    cur_idx = min(range(len(presets)), key=lambda i: abs(presets[i] - cur_fade))
    new_val = presets[(cur_idx + direction + len(presets)) % len(presets)]
    upd_fn = _facade_attr("update_anchored_sfx_event", update_anchored_sfx_event)
    req_cls = _facade_attr("SfxEventUpdateRequest", SfxEventUpdateRequest)
    upd_fn(req_cls(event_id=ev.id, active_panel="SCRIPT", **{field: new_val}))
    dlg.refresh_events(preserve_event_id=ev.id)
    updated = dlg._current_event()
    if updated:
        dlg.ctrl.announce(f"{label} de {updated.name}: {new_val}ms ({new_val / 1000.0:.2f}s).", assertive=True)


def _open_fade_dropdown(dlg: Any, is_out: bool) -> None:
    ev = dlg._current_event()
    if not ev:
        return
    item_cls = _facade_attr("CycleDropdownItem", CycleDropdownItem)
    upd_fn = _facade_attr("update_anchored_sfx_event", update_anchored_sfx_event)
    req_cls = _facade_attr("SfxEventUpdateRequest", SfxEventUpdateRequest)
    presets = dlg.FADE_OUT_PRESETS if is_out else dlg.FADE_IN_PRESETS
    field = "fade_out_ms" if is_out else "fade_in_ms"
    raw = getattr(ev, field, 0)
    cur_fade = int(raw if raw is not None else 0)
    cur_idx = min(range(len(presets)), key=lambda i: abs(presets[i] - cur_fade))
    zero_lbl = "0ms (Sem fade-out)" if is_out else "0ms (Sem fade-in)"
    desc = "Tempo de rampa suave na saída/término do áudio" if is_out else "Tempo de rampa suave na entrada do áudio"
    items = [
        item_cls(id=str(v), label=f"{v}ms ({v / 1000.0:.2f}s)" if v > 0 else zero_lbl, description=desc, is_current=(i == cur_idx))
        for i, v in enumerate(presets)
    ]
    spoken_msg: List[str] = []
    spoken_lbl = "Fade-out" if is_out else "Fade-in"

    def _on_sel(it: CycleDropdownItem) -> None:
        new_fade = int(it.id)
        upd_fn(req_cls(event_id=ev.id, active_panel="SCRIPT", **{field: new_fade}))
        dlg.refresh_events(preserve_event_id=ev.id)
        spoken_msg.append(f"{spoken_lbl} de {ev.name} definido para {new_fade}ms.")

    title = f"Fade-Out (Saída) — {ev.name}" if is_out else f"Fade-In (Entrada) — {ev.name}"
    dlg._show_cycle_dropdown(title, items, cur_idx, _on_sel, spoken_msg)


def cycle_fade_in_selected(dlg: Any, direction: int) -> None:
    _cycle_fade(dlg, direction, is_out=False)


def cycle_fade_out_selected(dlg: Any, direction: int) -> None:
    _cycle_fade(dlg, direction, is_out=True)


def open_fade_in_dropdown(dlg: Any) -> None:
    _open_fade_dropdown(dlg, is_out=False)


def open_fade_out_dropdown(dlg: Any) -> None:
    _open_fade_dropdown(dlg, is_out=True)
