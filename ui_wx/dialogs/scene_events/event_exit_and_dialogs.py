# Role: controller
"""Ponto de saída (Término), subdiálogos (Arquivo/IA/VST/Cirúrgico) e menu de contexto."""

from __future__ import annotations

import sys
from typing import Any, List

import wx

from backend.main import SfxEventUpdateRequest, update_anchored_sfx_event
from ui_wx.clipboard_sfx_helper import handle_scene_events_copy
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownItem
from ui_wx.dialogs.sfx_surgical_dialog import SfxSurgicalEditorDialog
from ui_wx.focus_guard import schedule_safe_focus


def _facade_attr(name: str, fallback: Any) -> Any:
    facade = sys.modules.get("ui_wx.dialogs.scene_events_dialog")
    return getattr(facade, name, fallback) if facade is not None else fallback


def open_exit_point_dropdown(dlg: Any) -> None:
    ev = dlg._current_event()
    if not ev:
        return
    sc = dlg._find_scene()
    cur_end = getattr(ev, "end_anchor_word_id", None)
    item_cls = _facade_attr("CycleDropdownItem", CycleDropdownItem)
    upd_fn = _facade_attr("update_anchored_sfx_event", update_anchored_sfx_event)
    req_cls = _facade_attr("SfxEventUpdateRequest", SfxEventUpdateRequest)
    items: List[CycleDropdownItem] = [
        item_cls(
            id="__clear__",
            label="Remover ponto de parada (Tocar até o fim natural)",
            description="A trilha ou ambiência tocará até o final natural do áudio ou da cena",
            is_current=(cur_end is None),
        )
    ]
    cursor_wid = dlg.ctrl.project.selected_word_id
    cursor_txt = ""
    if cursor_wid:
        _, _, cw = dlg.ctrl.audio_engine.find_word_by_id(dlg.ctrl.project, cursor_wid)
        if cw:
            cursor_txt = cw.text
    cursor_label = f"Parar na palavra atual do Roteiro Vivo ('{cursor_txt}')" if cursor_txt else "Parar na palavra atual do Roteiro Vivo"
    items.append(item_cls(
        id="__cursor__", label=cursor_label,
        description="Define o término da reprodução na posição atual do cursor",
        is_current=(cur_end == cursor_wid and cursor_wid is not None),
    ))
    if sc:
        for ln in sc.lines:
            for w in ln.words:
                items.append(item_cls(
                    id=w.id, label=f"Palavra '{w.text}' ({ln.speaker}, {w.start_ms / 1000.0:.2f}s)",
                    description=f"Fala {ln.id}: {ln.text[:50]}", is_current=(cur_end == w.id),
                ))
    init_idx = next((i for i, it in enumerate(items) if it.is_current), 0)
    spoken_msg: List[str] = []

    def _on_sel(it: CycleDropdownItem) -> None:
        if it.id == "__clear__":
            upd_fn(req_cls(event_id=ev.id, clear_end_anchor=True, active_panel="SCRIPT"))
            dlg.refresh_events(preserve_event_id=ev.id)
            spoken_msg.append(f"Ponto de saída de {ev.name} removido. A trilha tocará até o fim natural.")
        elif it.id == "__cursor__":
            target_wid = dlg.ctrl.project.selected_word_id
            if not target_wid and sc and sc.lines and sc.lines[0].words:
                target_wid = sc.lines[0].words[0].id
            if target_wid:
                upd_fn(req_cls(event_id=ev.id, end_anchor_word_id=target_wid, active_panel="SCRIPT"))
                dlg.refresh_events(preserve_event_id=ev.id)
                spoken_msg.append(f"Ponto de saída de {ev.name} definido na palavra atual.")
        else:
            upd_fn(req_cls(event_id=ev.id, end_anchor_word_id=it.id, active_panel="SCRIPT"))
            dlg.refresh_events(preserve_event_id=ev.id)
            spoken_msg.append(f"Ponto de saída de {ev.name} atualizado: {it.label}.")

    dlg._show_cycle_dropdown(f"Ponto de Saída (Término) — {ev.name}", items, init_idx, _on_sel, spoken_msg)


def open_add_file_dialog(dlg: Any) -> None:
    from ui_wx.dialogs.add_sfx_file_dialog import AddSfxFileDialog

    add_dlg_cls = _facade_attr("AddSfxFileDialog", AddSfxFileDialog)
    sub = add_dlg_cls(dlg, controller=dlg.ctrl, word_id=getattr(dlg.ctrl.project, "selected_word_id", None), origin_control=dlg.list_ctrl)
    if sub.ShowModal() == wx.ID_OK and isinstance(getattr(sub, "anchored_event", None), dict):
        dlg.refresh_events(preserve_event_id=sub.anchored_event.get("id"))
    sub.Destroy()
    _facade_attr("schedule_safe_focus", schedule_safe_focus)(dlg.list_ctrl)


def open_generate_sfx_dialog(dlg: Any) -> None:
    from ui_wx.dialogs.generate_sfx_dialog import GenerateSfxDialog

    gen_dlg_cls = _facade_attr("GenerateSfxDialog", GenerateSfxDialog)
    sub = gen_dlg_cls(dlg, controller=dlg.ctrl, origin_control=dlg.list_ctrl)
    sub.ShowModal()
    ev = getattr(sub, "anchored_event", None) or getattr(sub, "generated_event", None)
    sub.Destroy()
    dlg.refresh_events(preserve_event_id=ev.get("id") if isinstance(ev, dict) else None)
    _facade_attr("schedule_safe_focus", schedule_safe_focus)(dlg.list_ctrl)


def open_vst_for_selected(dlg: Any) -> None:
    ev = dlg._current_event()
    if not ev:
        dlg.ctrl.announce("Selecione um efeito ancorado antes de abrir o Rack VST.", assertive=True)
        return
    dlg.open_vst_for_event_id = ev.id
    dlg.EndModal(wx.ID_OK) if dlg.IsModal() else dlg.Close()


def open_surgical_editor_selected(dlg: Any) -> None:
    ev = dlg._current_event()
    if not ev:
        dlg.ctrl.announce("Selecione um efeito ancorado para editar.", assertive=True)
        return
    editor_cls = _facade_attr("SfxSurgicalEditorDialog", SfxSurgicalEditorDialog)
    sub = editor_cls(dlg, dlg.ctrl, ev, origin_control=dlg.list_ctrl)
    if sub.ShowModal() == wx.ID_OK:
        dlg.refresh_events(preserve_event_id=ev.id)
    sub.Destroy()
    _facade_attr("schedule_safe_focus", schedule_safe_focus)(dlg.list_ctrl)


def show_events_context_menu(dlg: Any) -> None:
    ev = dlg._current_event()
    if not ev:
        return
    copy_fn = _facade_attr("handle_scene_events_copy", handle_scene_events_copy)
    menu = wx.Menu()
    menu_items = [
        ("Adicionar Arquivo de Áudio...\tA / Insert", dlg._open_add_file_dialog),
        ("Gerar SFX com ElevenLabs IA...\tG", dlg._open_generate_sfx_dialog),
        ("Abrir Rack VST para Este Efeito...\tV", dlg._open_vst_for_selected),
        ("Editor Cirúrgico (Trim, Pitch, Velocidade, Reverse)...\tE / F2", dlg._open_surgical_editor_selected),
        None,
        ("Ir para Palavra Ancorada\tEnter", dlg._jump_to_selected_and_close),
        ("Ouvir no Contexto da Voz\tP", dlg._preview_selected),
        None,
        (("Desmutar Efeito\tEspaço" if ev.muted else "Mutar Efeito\tEspaço"), dlg._toggle_mute_selected),
        ("Aumentar Volume (+1 dB)\tSeta Direita", lambda: dlg._adjust_gain_selected(1.0)),
        ("Diminuir Volume (-1 dB)\tSeta Esquerda", lambda: dlg._adjust_gain_selected(-1.0)),
        ("Escolher Antecedência (Pre-Roll)...\tCtrl+O", dlg._open_offset_dropdown),
        ("Ajustar Fade-In...\tI / Ctrl+I", dlg._open_fade_in_dropdown),
        ("Ajustar Fade-Out...\tF", dlg._open_fade_out_dropdown),
        ("Definir Ponto de Saída / Término...\tT", dlg._open_exit_point_dropdown),
        (("Desativar Repetição Contínua (Loop)\tR" if ev.loop_scene else "Ativar Repetição Contínua (Loop)\tR"), dlg._toggle_loop_selected),
        ("Copiar Efeito com Volume e VSTs\tCtrl+C", lambda: copy_fn(dlg)),
        ("Alternar Modo Ripple / Sobrepor\tM", dlg._toggle_entry_mode_selected),
        ("Escolher Camada (SFX / Ambiência / Música)...\tCtrl+L", dlg._open_layer_dropdown),
        None,
        ("Remover Efeito Ancorado\tDelete", dlg._delete_selected),
    ]
    for entry in menu_items:
        if entry is None:
            menu.AppendSeparator()
        else:
            lbl, cb = entry
            mid = wx.NewIdRef()
            menu.Append(mid, lbl)
            dlg.Bind(wx.EVT_MENU, lambda _e, fn=cb: fn(), id=mid)
    dlg.PopupMenu(menu)
    menu.Destroy()
