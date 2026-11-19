# Role: policy
"""Testes da Spec 0014 Onda 2: Vozes, Faixas/Coro, Silêncio Cirúrgico e Sincronia do Manual."""

from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional
import pytest
import wx

import backend.main as bm
from backend.models.project import ProjectModel, VoiceTrack
from ui_wx.controller import PANEL_HELP, StudioController
import ui_wx.focus_guard as fg_mod
import ui_wx.dialogs.voice_catalog_dialog as vcd_mod
from ui_wx.dialogs.voice_catalog_dialog import VoiceCatalogDialog
import ui_wx.dialogs.voice_filter_dialog as vfd_mod
from ui_wx.dialogs.voice_filter_dialog import VoiceFilterDialog
import ui_wx.dialogs.voice_profile_dialog as vpd_mod
from ui_wx.dialogs.voice_profile_dialog import VoiceProfileBuilderDialog
import ui_wx.dialogs.voice_regen_dialog as vrd_mod
from ui_wx.dialogs.voice_regen_dialog import VoiceChangeRegenDialog
import ui_wx.dialogs.voice_tracks_dialog as vtd_mod
from ui_wx.dialogs.voice_tracks_dialog import VoiceTracksDialog
from ui_wx.main_frame import EchosphereMainFrame
from ui_wx.manual_topics_panels import PANEL_REFERENCE_TOPICS
from ui_wx.panels.vst_rack_targets import show_vst_context_menu


@pytest.fixture(scope="module")
def wx_app() -> wx.App:
    return wx.App.Get() or wx.App(redirect=False)


@pytest.fixture()
def studio_env(wx_app: wx.App):
    orig_dump = copy.deepcopy(bm.state.project.model_dump())
    orig_path = bm.state.current_project_path
    orig_undo, orig_redo = copy.deepcopy(bm.state.undo_stack), copy.deepcopy(bm.state.redo_stack)
    last_proj_file = bm.BASE_DIR / "data" / "last_project.json"
    orig_last_proj = last_proj_file.read_bytes() if last_proj_file.exists() else None

    bm.state.open_project("demo")
    bm.state.current_project_path = None
    bm.state.undo_stack.clear()
    bm.state.redo_stack.clear()

    ctrl = StudioController(app_state=bm.state)
    ctrl.run_generation_sync = True
    frame = EchosphereMainFrame(parent=None, controller=ctrl, debug_mode=True)
    yield frame, ctrl

    try:
        if hasattr(frame, "timer") and frame.timer.IsRunning():
            frame.timer.Stop()
        frame.Destroy()
        wx.YieldIfNeeded()
    except wx.PyDeadObjectError as exc:
        import logging
        logging.getLogger(__name__).debug("Janela já destruída no teardown: %s", exc)
    bm.state.project = ProjectModel.model_validate(orig_dump)
    bm.state.current_project_path = orig_path
    bm.state.undo_stack, bm.state.redo_stack = orig_undo, orig_redo
    if orig_last_proj is not None:
        last_proj_file.write_bytes(orig_last_proj)
    elif last_proj_file.exists():
        last_proj_file.unlink(missing_ok=True)


def _key_event(evt_type: int, key_code: int, *, unicode_key: int = 0, ctrl: bool = False, shift: bool = False) -> wx.KeyEvent:
    evt = wx.KeyEvent(evt_type)
    evt.SetKeyCode(key_code)
    if unicode_key:
        evt.SetUnicodeKey(unicode_key)
    evt.SetControlDown(ctrl)
    evt.SetShiftDown(shift)
    evt.ResumePropagation(0)
    return evt


def test_voice_profile_dialog_origin_typeahead_page_nav_and_no_dup_telemetry(studio_env, monkeypatch: pytest.MonkeyPatch) -> None:
    frame, ctrl = studio_env
    origin = wx.TextCtrl(frame)
    scheduled: List[Any] = []
    focus_logs: List[tuple] = []
    key_logs: List[Any] = []
    spoken: List[str] = []

    monkeypatch.setattr(vpd_mod, "schedule_safe_focus", lambda win, delay_ms=30, select_all=False: scheduled.append(win))
    monkeypatch.setattr(fg_mod, "schedule_safe_focus", lambda win, delay_ms=30, select_all=False: scheduled.append(win))
    monkeypatch.setattr(ctrl, "record_focus_change", lambda el, panel: focus_logs.append((el, panel)))
    monkeypatch.setattr(ctrl, "record_key_press", lambda *a, **k: key_logs.append(a))
    monkeypatch.setattr(ctrl, "announce", lambda msg, **k: spoken.append(msg) or msg)
    monkeypatch.setattr(bm, "update_voice_profile", lambda req: {"ok": True})

    ctrl.active_panel = "SCRIPT"
    ctrl.active_element_id = "script-timeline-focus-zone"
    dlg = VoiceProfileBuilderDialog(
        frame, ctrl, target_speaker="NARRADOR",
        origin_control=origin, origin_element_id="script-timeline-focus-zone", origin_panel="SCRIPT",
    )
    try:
        assert dlg.origin_panel == "SCRIPT"
        assert dlg.origin_element_id == "script-timeline-focus-zone"
        assert dlg.search_input in scheduled

        # Nenhuma telemetria duplicada em _on_char_hook e IsAutoRepeat bloqueado em Escape/Space
        dlg._on_char_hook(_key_event(wx.wxEVT_CHAR_HOOK, wx.WXK_DOWN))
        assert key_logs == []

        clb: wx.CheckListBox = dlg._field_controls["textura"]
        assert clb.GetCount() >= 6
        clb.SetSelection(0)

        # PageDown / PageUp em CheckListBox
        spoken.clear()
        clb.GetEventHandler().ProcessEvent(_key_event(wx.wxEVT_KEY_DOWN, wx.WXK_PAGEDOWN))
        assert clb.GetSelection() == 5
        assert any(clb.GetString(5) in s for s in spoken)
        clb.GetEventHandler().ProcessEvent(_key_event(wx.wxEVT_KEY_DOWN, wx.WXK_PAGEUP))
        assert clb.GetSelection() == 0

        # Type-ahead NFKD sem acento encontra opção acentuada (ex.: "Áspera" -> "aspera")
        target_idx = next(i for i in range(clb.GetCount()) if "spera" in clb.GetString(i).lower())
        spoken.clear()
        for ch in "aspera":
            clb.GetEventHandler().ProcessEvent(_key_event(wx.wxEVT_CHAR, ord(ch), unicode_key=ord(ch)))
        assert clb.GetSelection() == target_idx
        assert any(clb.GetString(target_idx) in s for s in spoken)

        # Tab liberado em CheckListBox e auto-repeat bloqueado no Espaço
        tab_evt = _key_event(wx.wxEVT_CHAR, wx.WXK_TAB)
        clb.GetEventHandler().ProcessEvent(tab_evt)
        assert tab_evt.GetSkipped() is True

        before_checked = clb.IsChecked(target_idx)
        monkeypatch.setattr(vpd_mod, "is_auto_repeat", lambda _e: True)
        dlg._on_checklistbox_key("textura", "Textura da voz", _key_event(wx.wxEVT_KEY_DOWN, wx.WXK_SPACE))
        dlg._on_char_hook(_key_event(wx.wxEVT_CHAR_HOOK, wx.WXK_ESCAPE))
        assert clb.IsChecked(target_idx) is before_checked
        assert dlg._restore_origin_close is not None

        # EVT_CLOSE restaura origem SCRIPT e chama schedule_safe_focus(origin)
        monkeypatch.setattr(vpd_mod, "is_auto_repeat", lambda _e: False)
        scheduled.clear()
        focus_logs.clear()
        dlg.GetEventHandler().ProcessEvent(wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW))
        assert origin in scheduled
        assert ("script-timeline-focus-zone", "SCRIPT") in focus_logs
    finally:
        dlg.Destroy()

    # Origem explícita VOICE_DESIGN também preservada no aplicar
    dlg2 = VoiceProfileBuilderDialog(
        frame, ctrl, target_speaker="NARRADOR",
        origin_control=origin, origin_element_id="voice-design-prompt-input", origin_panel="VOICE_DESIGN",
    )
    try:
        scheduled.clear()
        focus_logs.clear()
        dlg2.apply_profile_and_close()
        assert origin in scheduled
        assert ("voice-design-prompt-input", "VOICE_DESIGN") in focus_logs
    finally:
        dlg2.Destroy()
        origin.Destroy()


def test_voice_catalog_dialog_focus_dropdowns_choice_nav_regen_and_autorepeat(studio_env, monkeypatch: pytest.MonkeyPatch) -> None:
    frame, ctrl = studio_env
    origin = wx.TextCtrl(frame)
    scheduled: List[Any] = []
    focus_logs: List[tuple] = []
    spoken: List[str] = []

    monkeypatch.setattr(vcd_mod, "schedule_safe_focus", lambda win, delay_ms=30, select_all=False: scheduled.append(win))
    monkeypatch.setattr(ctrl, "record_focus_change", lambda el, panel: focus_logs.append((el, panel)))
    monkeypatch.setattr(ctrl, "announce", lambda msg, **k: spoken.append(msg) or msg)

    dlg = VoiceCatalogDialog(
        frame, ctrl, target_speaker="NARRADOR", initial_tab="MY_VOICES",
        origin_element_id="script-timeline-focus-zone", origin_control=origin, origin_panel="SCRIPT",
    )
    try:
        assert dlg.my_search_input in scheduled
        monkeypatch.setattr(dlg, "_trigger_comm_search_async", lambda announce_res=True: None)
        monkeypatch.setattr(dlg, "_search_comm_voices", lambda announce_res=True: None)

        # Ctrl+F2 e Ctrl+F3 em COMMUNITY e DESIGN abrem CycleDropdownDialog com títulos distintos
        opened_dropdowns: List[str] = []

        class _StubDropdown:
            def __init__(self, parent, controller, title, **kwargs):
                opened_dropdowns.append(title)

            def ShowModal(self) -> int:
                return wx.ID_CANCEL

            def Destroy(self) -> None:
                pass

        monkeypatch.setattr(vcd_mod, "CycleDropdownDialog", _StubDropdown)

        scheduled.clear()
        dlg.notebook.SetSelection(1)
        wx.YieldIfNeeded()
        assert dlg._active_tab_code() == "COMMUNITY"
        assert dlg.comm_search_input in scheduled
        dlg._on_char_hook(_key_event(wx.wxEVT_CHAR_HOOK, wx.WXK_F2, ctrl=True))
        dlg._on_char_hook(_key_event(wx.wxEVT_CHAR_HOOK, wx.WXK_F3, ctrl=True))
        assert any("Gênero" in t and "Comunidade" in t for t in opened_dropdowns)
        assert any("Estilo" in t and "Comunidade" in t for t in opened_dropdowns)

        opened_dropdowns.clear()
        dlg.notebook.SetSelection(2)
        wx.YieldIfNeeded()
        assert dlg._active_tab_code() == "DESIGN"
        dlg._on_char_hook(_key_event(wx.wxEVT_CHAR_HOOK, wx.WXK_F2, ctrl=True))
        dlg._on_char_hook(_key_event(wx.wxEVT_CHAR_HOOK, wx.WXK_F3, ctrl=True))
        assert any("Gênero" in t and "Voice Design" in t for t in opened_dropdowns)
        assert any("Idade" in t and "Voice Design" in t for t in opened_dropdowns)

        # Em DESIGN, foco em wx.Choice / wx.TextCtrl não tem Up/Down ou G roubados
        dlg.design_takes = [{"generated_voice_id": "g1", "preview_url": "", "duration_secs": 2.0}]
        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: dlg.design_gender_choice))
        up_evt = _key_event(wx.wxEVT_CHAR_HOOK, wx.WXK_DOWN)
        dlg._on_char_hook(up_evt)
        assert up_evt.GetSkipped() is True

        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: dlg.design_prompt_input))
        g_evt = _key_event(wx.wxEVT_CHAR_HOOK, ord("G"))
        dlg._on_char_hook(g_evt)
        assert g_evt.GetSkipped() is True

        # IsAutoRepeat bloqueia ações/toggles em _on_char_hook e nas listas
        fav_calls: List[str] = []
        del_calls: List[str] = []
        monkeypatch.setattr(dlg, "toggle_active_tab_favorite", lambda: fav_calls.append("fav"))
        monkeypatch.setattr(dlg, "delete_selected_my_voice", lambda: del_calls.append("del"))
        dlg.notebook.SetSelection(0)
        wx.YieldIfNeeded()
        monkeypatch.setattr(vcd_mod, "is_auto_repeat", lambda _e: True)
        dlg._on_char_hook(_key_event(wx.wxEVT_CHAR_HOOK, wx.WXK_F7))
        dlg._on_my_key_down(_key_event(wx.wxEVT_KEY_DOWN, wx.WXK_DELETE))
        assert fav_calls == [] and del_calls == []
        monkeypatch.setattr(vcd_mod, "is_auto_repeat", lambda _e: False)

        # Quando _maybe_prompt_post_voice_change retorna True, spoken_res não cancela anúncio pós-troca
        dlg.my_voices = [{"voice_id": "v1", "voice_name": "Voz Nova"}]
        dlg.my_selected_idx = 0
        monkeypatch.setattr(bm, "update_elevenlabs_cast", lambda req: {"ok": True, "spoken": "CAST_RAW_NO_CANCEL"})
        monkeypatch.setattr(dlg, "_maybe_prompt_post_voice_change", lambda vname, synthesize_now=False: spoken.append("REGEN_PROMPT") or True)
        spoken.clear()
        dlg._assign_my_voice(synthesize_now=False)
        assert "REGEN_PROMPT" in spoken
        assert "CAST_RAW_NO_CANCEL" not in spoken

        # EVT_CLOSE após reset de _closed_handled restaura origin_panel e schedule_safe_focus(origin)
        dlg._closed_handled = False
        scheduled.clear()
        focus_logs.clear()
        dlg.GetEventHandler().ProcessEvent(wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW))
        assert origin in scheduled
        assert ("script-timeline-focus-zone", "SCRIPT") in focus_logs
    finally:
        dlg.Destroy()
        origin.Destroy()


def test_voice_filter_and_regen_dialogs_nfkd_page_nav_no_dup_telemetry_and_close(studio_env, monkeypatch: pytest.MonkeyPatch) -> None:
    frame, ctrl = studio_env
    origin = wx.TextCtrl(frame)
    scheduled_vfd: List[Any] = []
    scheduled_vrd: List[Any] = []
    key_logs: List[Any] = []
    spoken: List[str] = []

    monkeypatch.setattr(vfd_mod, "schedule_safe_focus", lambda win, delay_ms=30, select_all=False: scheduled_vfd.append(win))
    monkeypatch.setattr(vrd_mod, "schedule_safe_focus", lambda win, delay_ms=30, select_all=False: scheduled_vrd.append(win))
    monkeypatch.setattr(ctrl, "record_key_press", lambda *a, **k: key_logs.append(a))
    monkeypatch.setattr(ctrl, "announce", lambda msg, **k: spoken.append(msg) or msg)

    dlg_f = VoiceFilterDialog(frame, ctrl, "MY_VOICES", 0, 0, 0, 0, 0, sort_idx=0, origin_control=origin)
    try:
        # PageDown / PageUp e type-ahead NFKD em idioma ("ingles" -> "Inglês", "port" -> "Português")
        lang_lb = dlg_f.lang_listbox
        lang_lb.SetSelection(0)
        spoken.clear()
        lang_lb.GetEventHandler().ProcessEvent(_key_event(wx.wxEVT_KEY_DOWN, wx.WXK_PAGEDOWN))
        assert lang_lb.GetSelection() == min(lang_lb.GetCount() - 1, 5)
        assert any("Idioma:" in s for s in spoken)

        en_idx = next(i for i in range(lang_lb.GetCount()) if "ingl" in lang_lb.GetString(i).lower())
        spoken.clear()
        for ch in "ingles":
            lang_lb.GetEventHandler().ProcessEvent(_key_event(wx.wxEVT_CHAR, ord(ch), unicode_key=ord(ch)))
        assert lang_lb.GetSelection() == en_idx
        assert any(lang_lb.GetString(en_idx) in s for s in spoken)

        pt_idx = next(i for i in range(lang_lb.GetCount()) if "port" in lang_lb.GetString(i).lower())
        spoken.clear()
        for ch in "port":
            lang_lb.GetEventHandler().ProcessEvent(_key_event(wx.wxEVT_CHAR, ord(ch), unicode_key=ord(ch)))
        assert lang_lb.GetSelection() == pt_idx
        assert any(lang_lb.GetString(pt_idx) in s for s in spoken)

        # Sem record_key_press duplicado em _on_char_hook e EVT_CLOSE seguro
        dlg_f._on_char_hook(_key_event(wx.wxEVT_CHAR_HOOK, wx.WXK_DOWN))
        assert key_logs == []
        scheduled_vfd.clear()
        dlg_f.GetEventHandler().ProcessEvent(wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW))
        assert origin in scheduled_vfd
    finally:
        dlg_f.Destroy()

    dlg_r = VoiceChangeRegenDialog(frame, ctrl, "NARRADOR", "Voz X", 3, origin_control=origin)
    try:
        dlg_r._on_char_hook(_key_event(wx.wxEVT_CHAR_HOOK, wx.WXK_DOWN))
        assert key_logs == []
        tab_evt = _key_event(wx.wxEVT_CHAR, wx.WXK_TAB)
        dlg_r.listbox.GetEventHandler().ProcessEvent(tab_evt)
        assert tab_evt.GetSkipped() is True

        dlg_r.listbox.SetSelection(0)
        dlg_r.listbox.GetEventHandler().ProcessEvent(_key_event(wx.wxEVT_KEY_DOWN, wx.WXK_PAGEDOWN))
        assert dlg_r.listbox.GetSelection() == 2

        scheduled_vrd.clear()
        dlg_r.GetEventHandler().ProcessEvent(wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW))
        assert origin in scheduled_vrd
    finally:
        dlg_r.Destroy()
        origin.Destroy()


def test_voice_tracks_dialog_char_tab_delete_only_gain_limit_ok_guard_and_close(studio_env, monkeypatch: pytest.MonkeyPatch) -> None:
    frame, ctrl = studio_env
    line = ctrl.get_all_scenes()[0].lines[0]
    line.voice_tracks = [
        VoiceTrack(id="trk-1", speaker=line.speaker, is_primary=True, enabled=True, gain_db=0.0),
        VoiceTrack(id="trk-2", speaker=line.speaker, is_primary=False, enabled=True, gain_db=0.0),
    ]
    origin = wx.TextCtrl(frame)
    scheduled: List[Any] = []
    spoken: List[str] = []

    monkeypatch.setattr(vtd_mod, "schedule_safe_focus", lambda win, delay_ms=30, select_all=False: scheduled.append(win))
    monkeypatch.setattr(ctrl, "announce", lambda msg, **k: spoken.append(msg) or msg)
    monkeypatch.setattr(ctrl, "silence_announcer", lambda: None)

    dlg = VoiceTracksDialog(frame, ctrl, line_id=line.id, origin_control=origin)
    try:
        # EVT_CHAR no list_ctrl bloqueia letras e preserva Tab
        evt_a = _key_event(wx.wxEVT_CHAR, ord("a"), unicode_key=ord("a"))
        evt_tab = _key_event(wx.wxEVT_CHAR, wx.WXK_TAB)
        dlg.list_ctrl.GetEventHandler().ProcessEvent(evt_a)
        dlg.list_ctrl.GetEventHandler().ProcessEvent(evt_tab)
        assert evt_a.GetSkipped() is False
        assert evt_tab.GetSkipped() is True

        # WXK_BACK não exclui; apenas WXK_DELETE exclui (respeitando IsAutoRepeat)
        deleted: List[str] = []
        monkeypatch.setattr(bm, "delete_voice_track", lambda line_id, track_id: deleted.append(track_id) or {"ok": True, "spoken": "Faixa removida."})
        dlg._on_key_down(_key_event(wx.wxEVT_KEY_DOWN, wx.WXK_BACK))
        assert deleted == []
        monkeypatch.setattr(vtd_mod, "is_auto_repeat", lambda _e: True)
        dlg._on_key_down(_key_event(wx.wxEVT_KEY_DOWN, wx.WXK_DELETE))
        assert deleted == []
        monkeypatch.setattr(vtd_mod, "is_auto_repeat", lambda _e: False)
        dlg._on_key_down(_key_event(wx.wxEVT_KEY_DOWN, wx.WXK_DELETE))
        assert deleted == ["trk-1"]

        # action_adjust_gain: apenas 1 fala no limite (vinda do backend, sem dupla fala)
        monkeypatch.setattr(
            bm, "set_voice_track_gain",
            lambda req: {"ok": True, "gain_db": 24.0, "hit_limit": True, "limit_spoken": "Volume máximo (+24.0 dB) atingido."},
        )
        spoken.clear()
        dlg.action_adjust_gain(1.0)
        assert spoken == ["Volume máximo (+24.0 dB) atingido."]

        # Mutações só anunciam sucesso se backend retornar ok=True
        monkeypatch.setattr(bm, "toggle_voice_track", lambda req: {"ok": False, "spoken": "Erro toggle"})
        monkeypatch.setattr(bm, "set_primary_voice_track", lambda req: {"ok": False, "spoken": "Erro primary"})
        monkeypatch.setattr(bm, "set_voice_track_mode", lambda req: {"ok": False, "spoken": "Erro mode"})
        monkeypatch.setattr(bm, "set_voice_track_pan", lambda req: {"ok": False, "spoken": "Erro pan"})
        monkeypatch.setattr(bm, "delete_voice_track", lambda line_id, track_id: {"ok": False, "spoken": "Erro delete"})
        actions_logs: List[str] = []
        monkeypatch.setattr(ctrl, "record_client_action", lambda name, *a, **k: actions_logs.append(name))

        spoken.clear()
        dlg.action_toggle_track()
        dlg.action_set_primary()
        dlg.action_toggle_mode()
        dlg.action_adjust_pan(0.1)
        dlg.action_delete_track()
        assert actions_logs == []
        assert all(s.startswith("Erro ") for s in spoken) and len(spoken) == 5

        # EVT_CLOSE restaura foco e action_open_track_vst evita anúncio extra de fechamento
        scheduled.clear()
        spoken.clear()
        dlg.GetEventHandler().ProcessEvent(wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW))
        assert origin in scheduled
        assert "fechado" in spoken[-1].lower()
    finally:
        dlg.Destroy()

    dlg_vst = VoiceTracksDialog(frame, ctrl, line_id=line.id, origin_control=origin)
    try:
        spoken.clear()
        dlg_vst.action_open_track_vst()
        assert dlg_vst.open_vst_for_track_target_id is not None
        assert dlg_vst._closed_handled is True
        assert not any("fechado" in s.lower() for s in spoken)
    finally:
        dlg_vst.Destroy()
        origin.Destroy()


def test_controller_no_duplicate_announcements_and_manual_vst_shortcut_sync(studio_env, monkeypatch: pytest.MonkeyPatch) -> None:
    frame, ctrl = studio_env
    spoken: List[str] = []
    monkeypatch.setattr(ctrl, "announce", lambda msg, **k: spoken.append(msg) or msg)
    monkeypatch.setattr(bm, "api_create_new_project", lambda req: {"ok": True, "filename": "fake.db", "spoken": "Criado X"})
    monkeypatch.setattr(bm, "api_open_project", lambda req: {"ok": True, "spoken": "Aberto X"})
    monkeypatch.setattr(bm, "api_save_project", lambda req: {"ok": True, "spoken": "Salvo X"})
    monkeypatch.setattr(bm, "run_natural_command", lambda req: {"ok": True, "spoken": "Paleta X"})

    spoken.clear()
    ctrl.create_new_project("X")
    ctrl.open_project(title="X")
    ctrl.save_project("X")
    ctrl.execute_natural_command("/versao")
    assert spoken == ["Criado X", "Aberto X", "Salvo X", "Paleta X"]

    # Verificação de sincronia do PANEL_HELP e manual_topics_panels.py
    assert "J volta 2 palavras e L avança 2 palavras" in PANEL_HELP["SCRIPT"]
    assert "Alt+L aplica Auto-Level" in PANEL_HELP["SCRIPT"] and "Alt+V edita Expressão" in PANEL_HELP["SCRIPT"]
    assert "W abre Automação Elástica" in PANEL_HELP["SCRIPT"] and "D/Shift+D/Ctrl+D" in PANEL_HELP["SCRIPT"]
    assert "F9 Pré-Voo" in PANEL_HELP["SCRIPT"] and "Ctrl+Shift+Z Histórico" in PANEL_HELP["SCRIPT"]
    assert "Canal 5 Master Bus" in PANEL_HELP["MIXER"] and "Tecla B alterna comparação A/B" in PANEL_HELP["MIXER"]
    assert "Shift+H abre o Inspetor de Anomalias" in PANEL_HELP["MIXER"] and "Menu Ajuda H" in PANEL_HELP["MIXER"]
    assert "A, Ctrl+A ou Insert" in PANEL_HELP["VST_RACK"] and "Shift+B alterna comparação A/B" in PANEL_HELP["VST_RACK"]

    by_id = {t.id: t for t in PANEL_REFERENCE_TOPICS}
    assert "F9" in by_id["ref-global"].details_text and "Ctrl+Shift+Z" in by_id["ref-global"].details_text
    assert "Alt+L" in by_id["ref-script-nav"].details_text and "Alt+V" in by_id["ref-script-nav"].details_text
    assert "Comping" in by_id["ref-script-nav"].details_text and "Overdub" in by_id["ref-script-nav"].details_text
    assert "Editor Cirúrgico" in by_id["ref-sfx-dialog"].details_text
    assert "Ctrl+F2" in by_id["ref-voices-dialogs"].details_text and "Ctrl+F3" in by_id["ref-voices-dialogs"].details_text
    assert "Shift+B" in by_id["ref-mixer-vst-settings"].details_text and "Menu H" in by_id["ref-mixer-vst-settings"].details_text

    # Menu de contexto do Rack VST reflete Shift+B e A / Ctrl+A / Insert
    captured_menus: List[List[str]] = []

    class _FakeVstPanel:
        def __getattr__(self, _name: str):
            return lambda *a, **k: None

        def Bind(self, *a, **k) -> None:
            pass

        def PopupMenu(self, menu: wx.Menu) -> bool:
            captured_menus.append([it.GetItemLabel() for it in menu.GetMenuItems() if not it.IsSeparator()])
            return True

    show_vst_context_menu(_FakeVstPanel())
    assert len(captured_menus) == 1
    labels = "\n".join(captured_menus[0])
    assert "\tShift+B" in labels
    assert "\tA / Ctrl+A / Insert" in labels
    assert "\tCtrl+Tab" in labels
    assert "\tL / Ctrl+L" in labels

    # Manual em markdown e manual_topics_extra sem atalhos obsoletos/proibidos
    from pathlib import Path
    from ui_wx.manual_topics_extra import HOWTO_TOPICS_PART2
    from ui_wx.dialogs.user_manual_dialog import UserManualDialog
    from ui_wx.dialogs.publication_metadata_dialog import PublicationMetadataDialog
    import ui_wx.dialogs.user_manual_dialog as umd_mod
    import ui_wx.dialogs.publication_metadata_dialog as pmd_mod

    manual_md = Path("docs/MANUAL.md").read_text(encoding="utf-8")
    assert "Delete` (ou `Backspace`)" not in manual_md
    assert "Tab troca plugin" not in manual_md
    assert "Ctrl+F1" not in manual_md
    extra_by_id = {t.id: t for t in HOWTO_TOPICS_PART2}
    assert "Ctrl+Tab abre a lista pesquisável" in extra_by_id["howto-mixer-ducking-vst"].details_text

    sched_targets: List[Any] = []
    monkeypatch.setattr(umd_mod, "schedule_safe_focus", lambda w, **_kw: sched_targets.append(w))
    monkeypatch.setattr(pmd_mod, "schedule_safe_focus", lambda w, **_kw: sched_targets.append(w))
    origin_w = wx.TextCtrl(frame)
    try:
        um = UserManualDialog(frame, ctrl, origin_control=origin_w)
        try:
            read_calls: List[bool] = []
            monkeypatch.setattr(um, "read_selected_topic", lambda: read_calls.append(True))
            um.choice_category.SetFocus()
            ev_ret = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
            ev_ret.SetKeyCode(wx.WXK_RETURN)
            um._on_char_hook(ev_ret)
            assert ev_ret.GetSkipped() is True and read_calls == []
            um._finalize_close()
            assert origin_w in sched_targets
        finally:
            um.Destroy()

        sched_targets.clear()
        pm = PublicationMetadataDialog(frame, ctrl, origin_control=origin_w)
        try:
            save_calls: List[bool] = []
            monkeypatch.setattr(pm, "_on_save", lambda *_a: save_calls.append(True))
            pm.choice_hygiene.SetFocus()
            ev_ret2 = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
            ev_ret2.SetKeyCode(wx.WXK_RETURN)
            pm._on_char_hook(ev_ret2)
            assert ev_ret2.GetSkipped() is True and save_calls == []
            pm.ProcessEvent(wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW))
            assert origin_w in sched_targets
        finally:
            pm.Destroy()
    finally:
        origin_w.Destroy()
