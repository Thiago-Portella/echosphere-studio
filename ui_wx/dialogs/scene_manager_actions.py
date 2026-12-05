# Role: controller
"""Ações de teclado, menu de contexto e CRUD do Gerenciador Estrutural de Cenas."""

from __future__ import annotations

import math
import sys
from typing import Any
import wx

from backend.main import (
    SceneCreateRequest, SceneDeleteRequest, SceneMergeRequest, SceneReorderRequest,
    SceneSplitRequest, SceneUpdateRequest, api_create_scene, api_delete_scene,
    api_merge_scenes, api_reorder_scene, api_split_scene, api_update_scene,
)
from ui_wx.dialogs.scene_edit_props_dialog import SceneEditPropsDialog
from ui_wx.focus_guard import is_auto_repeat, schedule_safe_focus


def _facade_attr(name: str, fallback: Any) -> Any:
    facade = sys.modules.get("ui_wx.dialogs.scene_manager_dialog")
    return getattr(facade, name, fallback) if facade is not None else fallback


def handle_scene_char_hook(dlg: Any, event: wx.KeyEvent) -> None:
    code, ctrl, shift = event.GetKeyCode(), event.ControlDown(), event.ShiftDown()
    is_rep = _facade_attr("is_auto_repeat", is_auto_repeat)(event)
    if code == wx.WXK_ESCAPE:
        if not is_rep:
            dlg._close_cancel()
        return
    if ctrl and not shift and code == ord("Z"):
        if not is_rep:
            res = dlg.ctrl.undo()
            dlg.refresh_scenes()
            if not (isinstance(res, dict) and res.get("spoken")):
                dlg.ctrl.announce("Desfeito.", assertive=True)
        return
    if (ctrl and not shift and code == ord("Y")) or (ctrl and shift and code == ord("Z")):
        if not is_rep:
            res = dlg.ctrl.redo()
            dlg.refresh_scenes()
            if not (isinstance(res, dict) and res.get("spoken")):
                dlg.ctrl.announce("Refeito.", assertive=True)
        return
    event.Skip()


def handle_scene_list_key_down(dlg: Any, event: wx.KeyEvent) -> None:
    code, ctrl, shift, alt = event.GetKeyCode(), event.ControlDown(), event.ShiftDown(), event.AltDown()
    if _facade_attr("is_auto_repeat", is_auto_repeat)(event) and (code not in (wx.WXK_UP, wx.WXK_DOWN) or alt):
        return
    if code == wx.WXK_DOWN and not alt and not ctrl:
        dlg._move_selection(1); return
    if code == wx.WXK_UP and not alt and not ctrl:
        dlg._move_selection(-1); return
    if (alt and not ctrl and code == wx.WXK_UP) or (code == ord("[") and not alt and not ctrl):
        dlg._reorder_selected_scene(-1); return
    if (alt and not ctrl and code == wx.WXK_DOWN) or (code == ord("]") and not alt and not ctrl):
        dlg._reorder_selected_scene(1); return
    if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not alt and not ctrl:
        dlg._jump_and_close(); return
    if code == wx.WXK_INSERT and not alt:
        dlg._create_new_scene(before=shift); return
    if code == ord("D") and not ctrl and not alt:
        dlg._split_at_current_line(); return
    if code == ord("M") and not ctrl and not alt:
        dlg._merge_selected_scene(); return
    if code in (wx.WXK_F2, ord("E")) and not ctrl and not alt:
        dlg._edit_selected_scene(); return
    if code == wx.WXK_DELETE and not alt:
        dlg._delete_selected_scene(); return
    event.Skip()


def create_new_scene(dlg: Any, before: bool = False) -> None:
    sc = dlg._current_scene()
    res = _facade_attr("api_create_scene", api_create_scene)(
        _facade_attr("SceneCreateRequest", SceneCreateRequest)(
            title=f"Cena {len(dlg.scenes) + 1}",
            anchor_scene_id=sc.id if sc else None,
            position="before" if before else "after",
            active_panel="SCRIPT",
        )
    )
    dlg.refresh_scenes(preserve_scene_id=res.get("scene_id"))
    dlg.ctrl.announce(res.get("spoken", "Nova cena criada."), assertive=True)


def split_at_current_line(dlg: Any) -> None:
    res = _facade_attr("api_split_scene", api_split_scene)(
        _facade_attr("SceneSplitRequest", SceneSplitRequest)(line_id=dlg.current_line_id, active_panel="SCRIPT")
    )
    dlg.refresh_scenes(preserve_scene_id=res.get("new_scene_id"))
    dlg.ctrl.announce(res.get("spoken", "Cena dividida."), assertive=True)


def merge_selected_scene(dlg: Any) -> None:
    sc = dlg._current_scene()
    if not sc:
        return
    res = _facade_attr("api_merge_scenes", api_merge_scenes)(
        _facade_attr("SceneMergeRequest", SceneMergeRequest)(scene_id=sc.id, active_panel="SCRIPT")
    )
    dlg.refresh_scenes(preserve_scene_id=res.get("scene_id"))
    dlg.ctrl.announce(res.get("spoken", "Cenas fundidas."), assertive=True)


def reorder_selected_scene(dlg: Any, direction: int) -> None:
    sc = dlg._current_scene()
    if not sc:
        return
    res = _facade_attr("api_reorder_scene", api_reorder_scene)(
        _facade_attr("SceneReorderRequest", SceneReorderRequest)(scene_id=sc.id, direction=direction, active_panel="SCRIPT")
    )
    dlg.refresh_scenes(preserve_scene_id=sc.id)
    dlg.ctrl.announce(res.get("spoken", "Cena reordenada."), assertive=True)


def edit_selected_scene(dlg: Any) -> None:
    sc = dlg._current_scene()
    if not sc:
        return
    edit_dlg_cls = _facade_attr("SceneEditPropsDialog", SceneEditPropsDialog)
    focus_fn = _facade_attr("schedule_safe_focus", schedule_safe_focus)
    edit_dlg = edit_dlg_cls(dlg, dlg.ctrl, sc, origin_control=dlg.list_ctrl)
    if edit_dlg.ShowModal() == wx.ID_OK:
        new_title = edit_dlg.txt_title.GetValue().strip() or sc.title
        new_env = edit_dlg.presets[max(0, edit_dlg.choice_env.GetSelection())]
        parse_i = lambda raw, prev, hi: max(0, min(hi, int(raw.strip()))) if raw.strip().lstrip("-").isdigit() else prev
        new_xfade = parse_i(edit_dlg.txt_xfade.GetValue(), sc.crossfade_ms, 60000)
        raw_wet = getattr(sc, "reverb_wet_pct", None)
        fallback_wet = 18.0 if raw_wet is None else float(raw_wet)
        try:
            parsed_wet = float(edit_dlg.txt_reverb_wet.GetValue().replace(",", ".").strip())
            new_wet = max(0.0, min(100.0, parsed_wet)) if math.isfinite(parsed_wet) else fallback_wet
        except ValueError:
            new_wet = fallback_wet
        raw_sp = getattr(sc, "spillover_tail_ms", None)
        new_spillover = parse_i(edit_dlg.txt_spillover.GetValue(), 800 if raw_sp is None else int(raw_sp), 5000)
        new_intro_pre = parse_i(edit_dlg.txt_intro_pre.GetValue(), int(getattr(sc, "intro_preroll_ms", 0) or 0), 30000)
        new_outro_post = parse_i(edit_dlg.txt_outro_post.GetValue(), int(getattr(sc, "outro_postroll_ms", 0) or 0), 30000)
        new_custom_ir = edit_dlg.txt_custom_ir.GetValue().strip() or None
        new_music_bridge = bool(edit_dlg.chk_music_bridge.GetValue())
        res = _facade_attr("api_update_scene", api_update_scene)(
            _facade_attr("SceneUpdateRequest", SceneUpdateRequest)(
                scene_id=sc.id,
                title=new_title,
                environment_preset=new_env,
                crossfade_ms=new_xfade,
                reverb_wet_pct=new_wet,
                spillover_tail_ms=new_spillover,
                intro_preroll_ms=new_intro_pre,
                outro_postroll_ms=new_outro_post,
                custom_ir_path=new_custom_ir,
                music_bridge=new_music_bridge,
                active_panel="SCRIPT",
            )
        )
        if not isinstance(res, dict) or "scene" not in res:
            sc.reverb_wet_pct = new_wet
            sc.spillover_tail_ms = new_spillover
            sc.intro_preroll_ms = new_intro_pre
            sc.outro_postroll_ms = new_outro_post
            sc.custom_ir_path = new_custom_ir
            sc.music_bridge = new_music_bridge
        dlg.ctrl.record_telemetry("STATE_MUTATION", "Propriedades de cena e acústica IR atualizadas", details={"scene_id": sc.id})
        dlg.refresh_scenes(preserve_scene_id=sc.id)
        edit_dlg.Destroy()
        focus_fn(dlg.list_ctrl)
        dlg.ctrl.announce(res.get("spoken", "Cena atualizada."), assertive=True)
        return
    edit_dlg.Destroy()
    focus_fn(dlg.list_ctrl)


def delete_selected_scene(dlg: Any) -> None:
    sc = dlg._current_scene()
    if not sc:
        return
    res = _facade_attr("api_delete_scene", api_delete_scene)(
        _facade_attr("SceneDeleteRequest", SceneDeleteRequest)(scene_id=sc.id, active_panel="SCRIPT")
    )
    dlg.refresh_scenes(preserve_scene_id=res.get("next_scene_id"))
    dlg.ctrl.announce(res.get("spoken", "Cena excluída."), assertive=True)


def show_scene_context_menu(dlg: Any) -> None:
    sc = dlg._current_scene()
    if not sc:
        return
    menu = wx.Menu()
    entries = (
        ("Ir para Esta Cena\tEnter", dlg._jump_and_close),
        ("Criar Nova Cena Depois\tInsert", lambda: dlg._create_new_scene(before=False)),
        ("Dividir Cena na Fala Atual\tD", dlg._split_at_current_line),
        ("Fundir com Próxima Cena\tM", dlg._merge_selected_scene),
        ("Editar Título, Ambiente e Crossfade...\tF2", dlg._edit_selected_scene),
        None,
        ("Mover Cena para Cima\tAlt+Seta Cima", lambda: dlg._reorder_selected_scene(-1)),
        ("Mover Cena para Baixo\tAlt+Seta Baixo", lambda: dlg._reorder_selected_scene(1)),
        None,
        ("Excluir Cena\tDelete", dlg._delete_selected_scene),
    )
    for entry in entries:
        if entry is None:
            menu.AppendSeparator()
        else:
            lbl, cb = entry
            mid = wx.NewIdRef()
            menu.Append(mid, lbl)
            dlg.Bind(wx.EVT_MENU, lambda _e, fn=cb: fn(), id=mid)
    dlg.PopupMenu(menu)
    menu.Destroy()
