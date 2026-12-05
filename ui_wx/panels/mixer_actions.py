# Role: controller
"""Ações de comando, atalhos de teclado e menu de contexto do SceneMixerPanel."""

from __future__ import annotations

import sys
from typing import Any

import wx

import backend.main as bm
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog, CycleDropdownItem
from ui_wx.dialogs.ducking_config_dialog import DuckingConfigDialog
from ui_wx.focus_guard import is_auto_repeat
from ui_wx.panels.mixer_constants import (
    MAX_STEM_GAIN_DB, MAX_STEM_PAN, MIN_STEM_GAIN_DB, MIN_STEM_PAN, STEM_ORDER, format_layer_announcement, format_pan,
)
from ui_wx.studio_pro_actions import adjust_master_bus_gain, handle_mixer_pro_key, toggle_master_mono_check


def _dep(name: str, fallback: Any) -> Any:
    facade = sys.modules.get("ui_wx.panels.mixer_panel")
    return getattr(facade, name, fallback) if facade is not None else fallback


def announce_current_layer(panel: Any, prefix: str = "") -> None:
    msg = format_layer_announcement(panel.controller.project, panel.selected_idx, panel.selected_layer, prefix=prefix)
    if msg:
        panel.controller.announce(msg)


def adjust_selected_gain(panel: Any, delta_db: float) -> None:
    if panel.selected_idx == len(STEM_ORDER):
        _dep("adjust_master_bus_gain", adjust_master_bus_gain)(panel, delta_db)
        return
    layer = panel.selected_layer
    bus = panel.controller.project.stems.get(layer)
    cur_gain = float(bus.gain_db) if bus else 0.0
    new_gain = max(MIN_STEM_GAIN_DB, min(MAX_STEM_GAIN_DB, round(cur_gain + delta_db, 1)))
    hit_floor = new_gain <= MIN_STEM_GAIN_DB and (cur_gain <= MIN_STEM_GAIN_DB and delta_db < 0 or cur_gain > MIN_STEM_GAIN_DB)
    hit_ceiling = new_gain >= MAX_STEM_GAIN_DB and (cur_gain >= MAX_STEM_GAIN_DB and delta_db > 0 or cur_gain < MAX_STEM_GAIN_DB)
    panel.controller.silence_announcer()
    bm_mod = _dep("bm", bm)
    bm_mod.update_stem_parameters(bm_mod.StemUpdateRequest(layer=layer, gain_db=new_gain, coalesce_undo=True))
    panel.sync_from_project()
    if not panel.controller.project.is_playing:
        panel.controller.start_playback(cursor_ms=panel.controller.project.cursor_ms, mode="CONTINUOUS")
    if hit_floor or hit_ceiling:
        panel.controller.announce(f"{new_gain:+.1f} dB ({'máximo' if hit_ceiling else 'mínimo'}).")


def adjust_selected_pan(panel: Any, delta_pan: float) -> None:
    if panel.selected_idx == len(STEM_ORDER):
        panel.controller.announce("Master Bus não possui controle de Pan (use M para alternar Mono/Estéreo).")
        return
    layer = panel.selected_layer
    bus = panel.controller.project.stems.get(layer)
    cur_pan = float(bus.pan) if bus else 0.0
    new_pan = max(MIN_STEM_PAN, min(MAX_STEM_PAN, round(cur_pan + delta_pan, 2)))
    bm_mod = _dep("bm", bm)
    resp = bm_mod.update_stem_parameters(bm_mod.StemUpdateRequest(layer=layer, pan=new_pan, coalesce_undo=True))
    panel.sync_from_project()
    panel.controller.announce(resp.get("spoken") or f"Pan: {format_pan(new_pan)}")


def toggle_ducking(panel: Any) -> None:
    if panel.selected_idx == len(STEM_ORDER):
        panel.controller.announce("Auto-Ducking não se aplica ao Master Bus.")
        return
    layer = panel.selected_layer
    bus = panel.controller.project.stems.get(layer)
    next_val = not bool(bus.ducking.enabled) if bus else True
    bm_mod = _dep("bm", bm)
    resp = bm_mod.update_stem_parameters(bm_mod.StemUpdateRequest(layer=layer, ducking_enabled=next_val))
    panel.sync_from_project()
    panel.controller.announce(resp.get("spoken") or f"Auto-Ducking {'Ativado' if next_val else 'Desativado'}")


def toggle_mute(panel: Any) -> None:
    if panel.selected_idx == len(STEM_ORDER):
        _dep("toggle_master_mono_check", toggle_master_mono_check)(panel)
        return
    layer = panel.selected_layer
    bus = panel.controller.project.stems.get(layer)
    next_val = not bool(getattr(bus, "muted", False)) if bus else True
    bm_mod = _dep("bm", bm)
    resp = bm_mod.update_stem_parameters(bm_mod.StemUpdateRequest(layer=layer, muted=next_val))
    panel.sync_from_project()
    panel.controller.announce(resp.get("spoken") or f"Mute {'Ativado' if next_val else 'Desativado'}")


def toggle_solo(panel: Any) -> None:
    if panel.selected_idx == len(STEM_ORDER):
        panel.controller.announce("Solo não se aplica ao Master Bus.")
        return
    layer = panel.selected_layer
    bus = panel.controller.project.stems.get(layer)
    next_val = not bool(getattr(bus, "solo", False)) if bus else True
    bm_mod = _dep("bm", bm)
    resp = bm_mod.update_stem_parameters(bm_mod.StemUpdateRequest(layer=layer, solo=next_val))
    panel.sync_from_project()
    panel.controller.announce(resp.get("spoken") or f"Solo {'Ativado' if next_val else 'Desativado'}")


def open_ducking_config_dialog(panel: Any) -> None:
    if panel.selected_idx == len(STEM_ORDER):
        panel.controller.announce("Configuração de Auto-Ducking não se aplica ao Master Bus.")
        return
    dlg_cls = _dep("DuckingConfigDialog", DuckingConfigDialog)
    dlg = dlg_cls(
        parent=panel, controller=panel.controller, layer=panel.selected_layer,
        origin_element_id="mixer-focus-zone", origin_control=panel.list_ctrl,
    )
    dlg.ShowModal(); dlg.Destroy(); panel.sync_from_project()


def toggle_vertical_inspection(panel: Any) -> None:
    panel.vertical_inspection_mode = not panel.vertical_inspection_mode
    if panel.vertical_inspection_mode:
        panel.controller.announce(
            "Modo de Inspeção Vertical ativado: Setas Cima e Baixo ajustam o ganho em dB, Setas Esquerda e Direita ajustam o Pan Estéreo, tecla L troca de camada."
        )
    else:
        panel.controller.announce(
            "Modo Padrão do Mixer ativado: Setas Cima e Baixo selecionam a camada, Setas Esquerda e Direita ajustam o ganho em dB."
        )


def open_layer_dropdown(panel: Any) -> None:
    proj = panel.controller.project
    item_cls = _dep("CycleDropdownItem", CycleDropdownItem)
    dlg_cls = _dep("CycleDropdownDialog", CycleDropdownDialog)
    items = [
        item_cls(
            id=str(idx),
            label=proj.stems[layer].name if layer in proj.stems else layer.value,
            description=f"Ganho atual: {float(proj.stems[layer].gain_db if layer in proj.stems else 0.0):+.1f} dB",
            is_current=(idx == panel.selected_idx),
        )
        for idx, layer in enumerate(STEM_ORDER)
    ] + [
        item_cls(
            id=str(len(STEM_ORDER)), label="Canal 5: Master Bus (Saída Final)",
            description=f"Ganho {float(proj.settings.master_gain_db):+.1f} dB",
            is_current=(panel.selected_idx == len(STEM_ORDER)),
        )
    ]
    dlg = dlg_cls(
        parent=panel.GetTopLevelParent(), controller=panel.controller, title="Camada do Mixer (Ctrl+L)",
        items=items, initial_selected_idx=panel.selected_idx, origin_element_id="mixer-focus-zone",
        origin_control=panel.list_ctrl, on_select=lambda it: panel.select_layer_index(int(it.id)),
    )
    dlg.ShowModal(); dlg.Destroy()


def handle_mixer_key_down(panel: Any, event: wx.KeyEvent) -> None:
    code, ctrl, shift, alt = event.GetKeyCode(), event.ControlDown(), event.ShiftDown(), event.AltDown()
    if _dep("is_auto_repeat", is_auto_repeat)(event) and code not in (wx.WXK_UP, wx.WXK_DOWN, wx.WXK_LEFT, wx.WXK_RIGHT):
        return
    if _dep("handle_mixer_pro_key", handle_mixer_pro_key)(panel, code, ctrl, shift, alt):
        return
    if code == wx.WXK_ESCAPE and not ctrl and not alt:
        frame = panel.GetTopLevelParent()
        if hasattr(frame, "switch_to_panel"):
            frame.switch_to_panel("SCRIPT", announce=False)
            panel.controller.announce("De volta ao Roteiro Vivo.")
        return
    if code == ord("L") and not alt:
        panel.open_layer_dropdown() if ctrl else panel.select_layer_index(panel.selected_idx + (-1 if shift else 1))
        return
    if code == ord("D") and not alt and not ctrl:
        panel.open_ducking_config_dialog() if shift else panel.toggle_ducking()
        return
    if code == ord("I") and not ctrl and not alt:
        panel.toggle_vertical_inspection(); return
    if code == ord("M") and not ctrl and not alt:
        panel.toggle_mute(); return
    if code == ord("S") and not ctrl and not alt:
        panel.toggle_solo(); return
    if code == ord("H") and not ctrl and not alt:
        panel.announce_mix_health(); return
    if not ctrl and not alt:
        if panel.vertical_inspection_mode:
            if code in (wx.WXK_UP, wx.WXK_DOWN):
                panel.adjust_selected_gain((0.5 if shift else 1.5) * (1 if code == wx.WXK_UP else -1)); return
            if code in (wx.WXK_LEFT, wx.WXK_RIGHT):
                panel.adjust_selected_pan((0.02 if shift else 0.10) * (1 if code == wx.WXK_RIGHT else -1)); return
        else:
            if code in (wx.WXK_UP, wx.WXK_DOWN):
                nxt = max(0, panel.selected_idx - 1) if code == wx.WXK_UP else min(len(STEM_ORDER), panel.selected_idx + 1)
                if nxt != panel.selected_idx:
                    panel.selected_idx = nxt; panel.sync_from_project(); panel.announce_current_layer()
                return
            if code in (wx.WXK_LEFT, wx.WXK_RIGHT):
                panel.adjust_selected_gain((0.5 if shift else 1.5) * (1 if code == wx.WXK_RIGHT else -1)); return
    event.Skip()


def show_mixer_context_menu(panel: Any, _event: wx.ContextMenuEvent) -> None:
    menu = wx.Menu()
    entries = (
        ("Aumentar Ganho (+1.5 dB)\tSeta Direita", lambda: panel.adjust_selected_gain(1.5)),
        ("Reduzir Ganho (-1.5 dB)\tSeta Esquerda", lambda: panel.adjust_selected_gain(-1.5)),
        None,
        ("Alternar Mute (Silenciar Camada)\tM", panel.toggle_mute),
        ("Alternar Solo (Isolar Camada)\tS", panel.toggle_solo),
        None,
        ("Alternar Auto-Ducking Espectral\tD", panel.toggle_ducking),
        ("Configurar Parâmetros Finos de Auto-Ducking...\tShift+D", panel.open_ducking_config_dialog),
        ("Alternar Modo de Inspeção Vertical\tI", panel.toggle_vertical_inspection),
        ("Ouvir Resumo de Saúde da Mixagem\tH", panel.announce_mix_health),
    )
    for entry in entries:
        if entry is None:
            menu.AppendSeparator()
        else:
            lbl, cb = entry
            mid = wx.NewIdRef()
            menu.Append(mid, lbl)
            panel.Bind(wx.EVT_MENU, lambda _e, fn=cb: fn(), id=mid)
    panel.PopupMenu(menu)
    menu.Destroy()
