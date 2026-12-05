# Role: adapter
"""Adaptadores de ações profissionais da Janela Principal, Mixer e Salto de Cursor."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List
import wx

from backend.services.echopack_archive_service import (
    export_portable_echopack,
    import_cast_bible_from_project,
    import_portable_echopack,
)
from backend.services.workstation_pro_service import (
    comp_selected_words_from_take,
    inspect_mix_anomalies,
    run_preflight_check,
    toggle_ab_comparison_slot,
    update_master_bus_config,
)
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog, CycleDropdownItem
from ui_wx.dialogs.studio_diagnostics_dialogs import PreflightAndAnomalyDialog
from ui_wx.focus_guard import schedule_safe_focus

if TYPE_CHECKING:
    from ui_wx.main_frame import EchosphereMainFrame


def jump_script_cursor_to_issue(frame: EchosphereMainFrame, item: Dict[str, Any]) -> None:
    """Salta o foco para a cena, fala e palavra indicadas por uma anomalia ou pendência."""
    proj = frame.controller.project
    target_sc = item.get("scene_id") or proj.selected_scene_id
    target_ln = item.get("line_id") or proj.selected_line_id
    target_w = item.get("word_id") or proj.selected_word_id
    scenes = [sc for act in getattr(proj, "acts", []) for sc in getattr(act, "scenes", [])]
    matched_sc = next((sc for sc in scenes if sc.id == target_sc), None)
    matched_ln = next((ln for ln in getattr(matched_sc, "lines", []) if ln.id == target_ln), None) if matched_sc else None
    if matched_sc is None or matched_ln is None:
        frame.controller.announce("Alvo não encontrado no roteiro atual.", assertive=True)
        return
    ms = int(item.get("timestamp_ms", proj.cursor_ms) or proj.cursor_ms)
    frame.switch_to_panel("SCRIPT", announce=False)
    frame.controller.select_word_cursor(target_w or "", ms, target_ln, target_sc)
    frame.script_panel.sync_from_project()
    frame.script_panel.focus_main_control()
    frame.controller.announce(f"Cursor movido para: {item.get('spoken', 'ponto selecionado')}", assertive=True)


def open_preflight_dialog(frame: EchosphereMainFrame) -> None:
    res = run_preflight_check(frame.controller.project, frame.controller.audio_engine, frame.controller.state.base_dir)
    items = res.get("items", [])
    if not items:
        frame.controller.announce(res["spoken"], assertive=True)
        return
    dlg = PreflightAndAnomalyDialog(frame, frame.controller, "Validador Pré-Voo (F9)", items, origin_control=wx.Window.FindFocus())
    rc = dlg.ShowModal()
    target = dlg.jump_item
    dlg.Destroy()
    if rc == wx.ID_OK and target:
        jump_script_cursor_to_issue(frame, target)


def open_mix_anomalies_dialog(frame: Any) -> None:
    res = inspect_mix_anomalies(frame.controller.project, frame.controller.audio_engine)
    items = res.get("items", [])
    if not items:
        frame.controller.announce(res["spoken"], assertive=True)
        return
    dlg = PreflightAndAnomalyDialog(frame, frame.controller, "Inspetor de Anomalias da Mixagem (Shift+H)", items, origin_control=wx.Window.FindFocus())
    rc = dlg.ShowModal()
    target = dlg.jump_item
    dlg.Destroy()
    if rc == wx.ID_OK and target and hasattr(frame, "switch_to_panel"):
        jump_script_cursor_to_issue(frame, target)


def open_undo_history_dialog(frame: EchosphereMainFrame) -> None:
    st = frame.controller.state
    u_stack = list(getattr(st, "undo_stack", []) or [])
    r_stack = list(getattr(st, "redo_stack", []) or [])
    if not u_stack and not r_stack:
        frame.controller.announce("Histórico de desfazer e refazer vazio.", assertive=True)
        return
    items: List[CycleDropdownItem] = []
    for idx, entry in enumerate(reversed(r_stack)):
        lbl = entry.get("label") if isinstance(entry, dict) else getattr(entry, "label", f"Passo {idx + 1}")
        items.append(CycleDropdownItem(id=f"redo:{idx + 1}", label=f"Refazer {idx + 1} passo(s): {lbl}", description="Avançar estado refazendo", is_current=False))
    for idx, entry in enumerate(reversed(u_stack)):
        lbl = entry.get("label") if isinstance(entry, dict) else getattr(entry, "label", f"Passo {len(u_stack) - idx}")
        items.append(CycleDropdownItem(id=f"undo:{idx + 1}", label=f"Desfazer {idx + 1} passo(s): {lbl}", description="Voltar até este estado", is_current=(idx == 0)))

    def _on_sel(it: CycleDropdownItem) -> None:
        kind, raw_n = it.id.split(":", 1)
        for _ in range(int(raw_n)):
            if kind == "redo": frame.controller.redo()
            else: frame.controller.undo()
        frame._on_controller_state_change()

    init_idx = len(r_stack) if u_stack else 0
    dlg = CycleDropdownDialog(
        parent=frame, controller=frame.controller, title="Histórico Desfazer / Refazer (Ctrl+Shift+Z)",
        items=items, initial_selected_idx=init_idx, origin_element_id="main-frame", origin_control=wx.Window.FindFocus(), on_select=_on_sel,
    )
    dlg.ShowModal()
    dlg.Destroy()


def open_import_cast_bible_dialog(frame: EchosphereMainFrame) -> None:
    projects = [p for p in frame.controller.list_projects() if p.get("id") != frame.controller.project.id]
    if not projects:
        frame.controller.announce("Nenhum outro projeto salvo para importar Bíblia de Elenco.", assertive=True)
        return
    items = [CycleDropdownItem(id=str(p.get("id") or p.get("filename")), label=str(p.get("title", "Projeto")), description=f"{p.get('line_count', 0)} falas") for p in projects]

    def _on_sel(it: CycleDropdownItem) -> None:
        ps = frame.controller.state.project_service
        if it.id in ("demo", "proj-echosphere-demo"):
            src = ps.demo_gen.ensure_demo_assets_and_project()
        else:
            loaded = ps.project_repo.load_project(it.id)
            src = loaded[0] if isinstance(loaded, tuple) else loaded
        if src:
            frame.controller.state.push_undo("Importar Bíblia de Elenco")
            res = import_cast_bible_from_project(frame.controller.project, src)
            frame.controller.audio_engine.invalidate_mix_cache()
            frame.controller.state.auto_save(reason="CAST_BIBLE")
            frame.controller.announce(res["spoken"], assertive=True)
            frame._on_controller_state_change()

    dlg = CycleDropdownDialog(
        parent=frame, controller=frame.controller, title="Importar Bíblia de Elenco de Outro Episódio",
        items=items, initial_selected_idx=0, origin_element_id="main-frame", origin_control=wx.Window.FindFocus(), on_select=_on_sel,
    )
    dlg.ShowModal()
    dlg.Destroy()


def export_echopack_dialog(frame: EchosphereMainFrame) -> None:
    origin_ctrl = wx.Window.FindFocus()
    with wx.FileDialog(frame, "Exportar Pacote Portátil (.echopack)", wildcard="Echosphere Pack (*.echopack)|*.echopack", style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as fd:
        if fd.ShowModal() == wx.ID_OK:
            res = export_portable_echopack(frame.controller.project, frame.controller.state.base_dir, Path(fd.GetPath()))
            frame.controller.announce(res["spoken"], assertive=True)
    schedule_safe_focus(origin_ctrl)


def import_echopack_dialog(frame: EchosphereMainFrame) -> None:
    origin_ctrl = wx.Window.FindFocus()
    with wx.FileDialog(frame, "Importar Pacote Portátil (.echopack)", wildcard="Echosphere Pack (*.echopack)|*.echopack", style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as fd:
        if fd.ShowModal() == wx.ID_OK:
            res = import_portable_echopack(Path(fd.GetPath()), frame.controller.state.base_dir, frame.controller.state.project_service)
            if res.get("ok") and res.get("project"):
                st = frame.controller.state
                if hasattr(st, "activate_imported_project"):
                    st.activate_imported_project(res["project"])
                else:
                    st.project = res["project"]
                    st.current_project_path = st.project_service.current_project_path
                    frame.controller.audio_engine.invalidate_mix_cache()
                frame._on_controller_state_change()
            frame.controller.announce(res["spoken"], assertive=True)
    schedule_safe_focus(origin_ctrl)


def adjust_master_bus_gain(mixer: Any, delta_db: float) -> None:
    """Ajusta o ganho do Canal 5 (Master Bus) em -24..+12 dB com silêncio cirúrgico e anúncio de limites."""
    st = mixer.controller.project.settings
    cur = float(getattr(st, "master_gain_db", 0.0) or 0.0)
    new_gain = max(-24.0, min(12.0, round(cur + delta_db, 1)))
    hit_floor = new_gain <= -24.0 and delta_db < 0
    hit_ceiling = new_gain >= 12.0 and delta_db > 0
    if abs(new_gain - cur) <= 1e-4:
        if hit_floor or hit_ceiling:
            mixer.controller.announce(f"{new_gain:+.1f} dB ({'máximo' if hit_ceiling else 'mínimo'}).")
        return
    mixer.controller.silence_announcer()
    update_master_bus_config(mixer.controller.project, mixer.controller.audio_engine, gain_db=new_gain)
    mixer.sync_from_project()
    if not mixer.controller.project.is_playing:
        mixer.controller.start_playback(cursor_ms=mixer.controller.project.cursor_ms, mode="CONTINUOUS")
    if hit_floor or hit_ceiling:
        mixer.controller.announce(f"{new_gain:+.1f} dB ({'máximo' if hit_ceiling else 'mínimo'}).")


def toggle_master_mono_check(mixer: Any) -> None:
    """Alterna verificação Mono/Estéreo do Canal 5 (Master Bus)."""
    st = mixer.controller.project.settings
    res = update_master_bus_config(mixer.controller.project, mixer.controller.audio_engine, mono_check=not bool(getattr(st, "master_mono_check", False)))
    mixer.sync_from_project()
    mixer.controller.announce(res["spoken"], assertive=True)


def handle_mixer_pro_key(mixer: Any, code: int, ctrl: bool, shift: bool, alt: bool) -> bool:
    """Trata Master Bus (5ª linha), Mono Check, A/B e Inspetor de Anomalias (Shift+H) no Mixer."""
    if (code == wx.WXK_END or code == ord("5")) and not ctrl and not alt:
        mixer.selected_idx = 4; mixer.sync_from_project(); mixer.announce_current_layer(); return True
    if code == ord("H") and shift and not ctrl and not alt:
        open_mix_anomalies_dialog(mixer.GetTopLevelParent()); return True
    if code == ord("B") and not ctrl and not alt:
        res = toggle_ab_comparison_slot(mixer.controller.project, mixer.controller.audio_engine, "MIXER")
        mixer.sync_from_project(); mixer.controller.announce(res["spoken"], assertive=True); return True
    if mixer.selected_idx == 4:
        st = mixer.controller.project.settings
        if code in (wx.WXK_LEFT, wx.WXK_RIGHT) and not ctrl and not alt:
            adjust_master_bus_gain(mixer, (0.5 if shift else 1.5) * (1.0 if code == wx.WXK_RIGHT else -1.0)); return True
        if code == ord("M") and not ctrl and not alt:
            toggle_master_mono_check(mixer); return True
        if code == ord("D") and not ctrl and not alt:
            ceils = (-1.0, -2.0, -0.3)
            cur = float(getattr(st, "master_ceiling_dbtp", -1.0) or -1.0)
            nxt = ceils[(min(range(len(ceils)), key=lambda i: abs(ceils[i] - cur)) + (-1 if shift else 1)) % len(ceils)]
            res = update_master_bus_config(mixer.controller.project, mixer.controller.audio_engine, ceiling_dbtp=nxt)
            mixer.sync_from_project(); mixer.controller.announce(res["spoken"], assertive=True); return True
        if (code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not ctrl and not alt) or (code == ord("D") and ctrl and not shift and not alt):
            presets = [(-16.0, -1.0, "Podcast / Web Stereo (-16 LUFS, -1.0 dBTP)"), (-14.0, -1.0, "Streaming Alto (-14 LUFS, -1.0 dBTP)"), (-23.0, -2.0, "Broadcast EBU R128 (-23 LUFS, -2.0 dBTP)"), (-16.0, -0.3, "Master Quente (-16 LUFS, -0.3 dBTP)")]
            items = [CycleDropdownItem(id=f"{lu}|{tp}", label=lbl, description=f"Alvo {lu:.1f} LUFS / Teto {tp:.1f} dBTP", is_current=(abs(mixer.controller.project.target_lufs - lu) < 0.2 and abs(float(st.master_ceiling_dbtp) - tp) < 0.2)) for lu, tp, lbl in presets]
            cur_i = next((i for i, x in enumerate(items) if x.is_current), 0)
            def _pick_master(it: CycleDropdownItem) -> None:
                lu_s, tp_s = it.id.split("|", 1)
                res_m = update_master_bus_config(mixer.controller.project, mixer.controller.audio_engine, target_lufs=float(lu_s), ceiling_dbtp=float(tp_s))
                mixer.sync_from_project(); mixer.controller.announce(res_m["spoken"], assertive=True)
            dlg = CycleDropdownDialog(mixer, mixer.controller, "Alvo LUFS e Teto True-Peak do Master", items, initial_selected_idx=cur_i, origin_element_id="mixer-layers-list", origin_control=mixer.list_ctrl, on_select=_pick_master)
            dlg.ShowModal(); dlg.Destroy(); return True
    return False


def trigger_script_word_comping(script_panel: Any, cur_line: Any, start_word_id: str, end_word_id: str) -> None:
    """Executa comping direto (2 takes) ou abre seletor de take doador (3+ takes)."""
    all_tracks = list(getattr(cur_line, "voice_tracks", []) or [])
    tracks = [t for t in all_tracks if (getattr(t, "audio_file_path", None) or getattr(t, "audio_path", None))]
    if len(tracks) < 2:
        script_panel.controller.announce("Esta fala precisa de 2 ou mais takes para comping.", assertive=True)
        return
    primary = cur_line.get_active_track() if hasattr(cur_line, "get_active_track") else tracks[0]
    donors = [t for t in tracks if not primary or t.id != primary.id] or tracks[1:]
    if len(donors) == 1:
        res = comp_selected_words_from_take(script_panel.controller.project, script_panel.controller.audio_engine, cur_line.id, donors[0].id, start_word_id, end_word_id, auto_preview=True)
        script_panel.sync_from_project(); script_panel.controller.announce(res["spoken"])
        return
    items = [CycleDropdownItem(id=t.id, label=f"Take doador: {t.label}", description=f"{t.speaker or cur_line.speaker} ({t.duration_ms} ms)", is_current=(i == 0)) for i, t in enumerate(donors)]
    def _pick_donor(it: CycleDropdownItem) -> None:
        res_c = comp_selected_words_from_take(script_panel.controller.project, script_panel.controller.audio_engine, cur_line.id, it.id, start_word_id, end_word_id, auto_preview=True)
        script_panel.sync_from_project(); script_panel.controller.announce(res_c["spoken"], assertive=True)
    dlg = CycleDropdownDialog(script_panel, script_panel.controller, "Escolher Take Doador para Comping", items, initial_selected_idx=0, origin_element_id="script-timeline-focus-zone", origin_control=script_panel.list_ctrl, on_select=_pick_donor)
    dlg.ShowModal(); dlg.Destroy()
