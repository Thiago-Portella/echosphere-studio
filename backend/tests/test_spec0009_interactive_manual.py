"""Testes automatizados da Spec 0009: Manual Interativo e Guia Completo do Echosphere Studio."""

from __future__ import annotations

import copy
import gc
from pathlib import Path
import re
from typing import List
import pytest
import wx

import backend.main as bm
from backend.models.project import ProjectModel
from ui_wx.controller import StudioController
from ui_wx.dialogs.command_palette_dialog import CommandPaletteDialog
from ui_wx.dialogs.user_manual_dialog import UserManualDialog
from ui_wx.main_frame import EchosphereMainFrame
from ui_wx.manual_catalog_policy import (
    MANUAL_CATEGORIES,
    MANUAL_TOPICS,
    format_topic_for_speech,
    search_manual_topics,
)


@pytest.fixture(scope="module")
def wx_app() -> wx.App:
    app = wx.App.Get()
    if app is None:
        app = wx.App(redirect=False)
    return app


@pytest.fixture(scope="module")
def studio_env(wx_app: wx.App):
    orig_project_dump = copy.deepcopy(bm.state.project.model_dump())
    orig_path = bm.state.current_project_path
    orig_undo = copy.deepcopy(bm.state.undo_stack)
    orig_redo = copy.deepcopy(bm.state.redo_stack)

    bm.state.open_project("demo")
    bm.state.current_project_path = None
    bm.state.undo_stack.clear()
    bm.state.redo_stack.clear()
    bm.state.telemetry.set_enabled(True, reason="Spec 0009 Manual Suite")

    controller = StudioController(app_state=bm.state)
    controller.run_generation_sync = True
    frame = EchosphereMainFrame(parent=None, controller=controller, debug_mode=True)
    yield frame, controller

    try:
        if getattr(frame, "timer", None) is not None and frame.timer.IsRunning():
            frame.timer.Stop()
        frame.Destroy()
        wx.YieldIfNeeded()
    except Exception as _exc:
        _ = _exc

    bm.state.project = ProjectModel.model_validate(orig_project_dump)
    bm.state.current_project_path = orig_path
    bm.state.undo_stack = orig_undo
    bm.state.redo_stack = orig_redo


def _extract_mnemonic(label: str) -> str:
    clean = re.sub(r"\t.*$", "", label or "")
    m = re.search(r"&([A-Za-z0-9À-ÿ])", clean.replace("&&", ""))
    return m.group(1).upper() if m else ""


def test_concrete_usage_example_from_behaviour_spec() -> None:
    """Executa literalmente o Exemplo Concreto de Uso da Behaviour Spec 0009."""
    from ui_wx.manual_catalog_policy import search_manual_topics

    topics = search_manual_topics("musica antes da fala", category="COMO_FAZER")
    assert topics and "Pre-Roll" in topics[0].title


def test_scenario_1_nfkd_search_and_category_filtering() -> None:
    """Cenário 1: Busca normalizada NFKD por objetivos práticos e filtro por categoria."""
    assert len(MANUAL_TOPICS) >= 25
    assert len(MANUAL_CATEGORIES) >= 7

    cut_hits = search_manual_topics("cortar palavra", category="COMO_FAZER")
    assert cut_hits
    assert any("Delete" in t.shortcut_summary for t in cut_hits)

    chorus_hits = search_manual_topics("coro dois personagens")
    assert chorus_hits
    assert any("Shift+L" in t.shortcut_summary for t in chorus_hits)

    duck_hits = search_manual_topics("ducking musica abaixar")
    assert duck_hits
    assert any("D" in t.shortcut_summary for t in duck_hits)

    palette_only = search_manual_topics("", category="PALETA")
    assert palette_only
    assert all(t.category == "PALETA" for t in palette_only)

    speech_text = format_topic_for_speech(palette_only[0], 0, len(palette_only))
    assert "1 de" in speech_text
    assert palette_only[0].title in speech_text


def test_scenario_2_user_manual_dialog_lifecycle_navigation_and_copy(studio_env, monkeypatch) -> None:
    """Cenário 2: Abertura via Shift+F1/Ctrl+F1/Menu, busca, setas, Enter, Caixa-Preta, clipboard e Escape/EVT_CLOSE."""
    frame, ctrl = studio_env
    frame.switch_to_panel("SCRIPT", announce=False)
    sp = frame.script_panel

    opened_calls: List[str] = []
    orig_open = frame.open_user_manual_dialog
    monkeypatch.setattr(frame, "open_user_manual_dialog", lambda initial_query="", initial_category="ALL": opened_calls.append(f"{initial_category}:{initial_query}"))

    # 2a. Shift+F1 em _on_char_hook dispara abertura do Manual Interativo; Ctrl+F1 não abre mais; F1 mantém ajuda rápida
    evt_shift_f1 = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
    evt_shift_f1.SetKeyCode(wx.WXK_F1)
    evt_shift_f1.SetShiftDown(True)
    frame._on_char_hook(evt_shift_f1)

    evt_ctrl_f1 = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
    evt_ctrl_f1.SetKeyCode(wx.WXK_F1)
    evt_ctrl_f1.SetControlDown(True)
    frame._on_char_hook(evt_ctrl_f1)
    assert len(opened_calls) == 1

    evt_f1 = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
    evt_f1.SetKeyCode(wx.WXK_F1)
    frame._on_char_hook(evt_f1)
    assert "Shift+F1" in ctrl.speaker.last_announcement

    # 2b. Item de menu em Ajuda e Diagnóstico dispara open_user_manual_dialog
    mb = frame.GetMenuBar()
    help_menu = mb.GetMenu(mb.FindMenu("Ajuda e Diagnóstico"))
    manual_item = next(it for it in help_menu.GetMenuItems() if "Manual Interativo" in it.GetItemLabelText())
    frame.ProcessEvent(wx.CommandEvent(wx.EVT_MENU.typeId, manual_item.GetId()))
    assert len(opened_calls) == 2
    monkeypatch.setattr(frame, "open_user_manual_dialog", orig_open)

    # 2c. Ciclo completo do UserManualDialog com eventos reais de teclado e Caixa-Preta
    dlg = UserManualDialog(
        parent=frame,
        controller=ctrl,
        origin_element_id="script-timeline-focus-zone",
        origin_control=sp.list_ctrl,
    )
    try:
        assert dlg.topics_list.HasFlag(wx.WANTS_CHARS)
        assert dlg.topics_list.GetItemCount() == len(MANUAL_TOPICS)
        timeline_open = ctrl.state.telemetry.get_timeline(last_n=10, category="FOCUS_CHANGE")
        assert any(ev.get("active_element_id") == "user-manual-search" for ev in timeline_open)

        dlg.txt_search.SetValue("pre-roll antes da fala")
        dlg._apply_filters(announce_count=True)
        assert dlg.topics_list.GetItemCount() >= 1
        assert "encontrado" in ctrl.speaker.last_announcement.lower()

        # Navegação por setas na lista quando há mais de 1 tópico
        dlg.txt_search.SetValue("")
        dlg._apply_filters(announce_count=False)
        key_down = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
        key_down.SetKeyCode(wx.WXK_DOWN)
        dlg._on_list_key_down(key_down)
        assert dlg.selected_idx == 1

        # Volta para busca de pre-roll e pressiona Enter via _on_char_hook
        dlg.txt_search.SetValue("pre-roll antes da fala")
        dlg._apply_filters(announce_count=False)
        key_enter = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
        key_enter.SetKeyCode(wx.WXK_RETURN)
        dlg._on_char_hook(key_enter)
        assert len(ctrl.speaker.last_announcement) > 20
        assert "Pre-Roll" in ctrl.speaker.last_announcement or "antes" in ctrl.speaker.last_announcement.lower()

        copied = dlg.copy_selected_command()
        assert copied is True
        assert "Copiado" in ctrl.speaker.last_announcement
        assert len(dlg.last_copied_text.strip()) > 0

        key_esc = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
        key_esc.SetKeyCode(wx.WXK_ESCAPE)
        dlg._on_char_hook(key_esc)
        assert "fechado" in ctrl.speaker.last_announcement.lower()
        timeline_close = ctrl.state.telemetry.get_timeline(last_n=10, category="FOCUS_CHANGE")
        assert timeline_close[-1].get("active_element_id") == "script-timeline-focus-zone"
    finally:
        if dlg:
            dlg.Destroy()

        # 2c-extra. Movimentação sem duplicação de fala, Home/End/PageUp/PageDown, lista vazia e auto-repeat
        spoken_events: List[str] = []
        orig_announce = ctrl.announce
        monkeypatch.setattr(ctrl, "announce", lambda text, **kw: (spoken_events.append(text), orig_announce(text, **kw)))

        dlg_nav = UserManualDialog(
            parent=frame,
            controller=ctrl,
            origin_element_id="script-timeline-focus-zone",
            origin_control=sp.list_ctrl,
        )
        try:
            # Abertura emite apenas 1 anúncio inicial (sem anúncio espúrio de "1 de 26" antes)
            assert len(spoken_events) == 1
            assert "Manual Interativo aberto" in spoken_events[0]

            # Navegação no campo de busca com Down/Up emite exatamente 1 anúncio por tecla
            spoken_events.clear()
            for kc in (wx.WXK_DOWN, wx.WXK_DOWN, wx.WXK_UP):
                ev = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
                ev.SetKeyCode(kc)
                dlg_nav._on_search_key_down(ev)
            assert len(spoken_events) == 3
            assert dlg_nav.selected_idx == 1

            # PageDown, PageUp, End e Home na lista de tópicos emitem 1 anúncio cada
            spoken_events.clear()
            for kc, expected_idx in (
                (wx.WXK_PAGEDOWN, 6),
                (wx.WXK_PAGEUP, 1),
                (wx.WXK_END, len(MANUAL_TOPICS) - 1),
                (wx.WXK_HOME, 0),
            ):
                ev = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
                ev.SetKeyCode(kc)
                dlg_nav._on_list_key_down(ev)
                assert dlg_nav.selected_idx == expected_idx
            assert len(spoken_events) == 4

            # Seleção programática não dispara duplicação mesmo se EVT_LIST_ITEM_SELECTED for emitido
            spoken_events.clear()
            dlg_nav.move_selection(1)
            assert len(spoken_events) == 1

            # Filtro emite exatamente 1 anúncio consolidado (sem colisão com Select(0))
            spoken_events.clear()
            dlg_nav.txt_search.SetValue("ducking")
            dlg_nav._apply_filters(announce_count=True)
            assert len(spoken_events) == 1
            assert "tópico(s)" in spoken_events[0]

            # Lista vazia anuncia feedback orientativo nas setas
            spoken_events.clear()
            dlg_nav.txt_search.SetValue("termo_inexistente_xyz_999")
            dlg_nav._apply_filters(announce_count=True)
            assert len(spoken_events) == 1
            assert "Nenhum tópico encontrado" in spoken_events[0]
            spoken_events.clear()
            ev_empty = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
            ev_empty.SetKeyCode(wx.WXK_DOWN)
            dlg_nav._on_list_key_down(ev_empty)
            assert len(spoken_events) == 1
            assert "Nenhum tópico encontrado" in spoken_events[0]

            # Restaura filtro válido e valida bloqueio de auto-repeat no Enter
            dlg_nav.txt_search.SetValue("")
            dlg_nav._apply_filters(announce_count=False)
            spoken_events.clear()
            ev_repeat = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
            ev_repeat.SetKeyCode(wx.WXK_RETURN)
            monkeypatch.setattr(ev_repeat, "IsAutoRepeat", lambda: True)
            dlg_nav._on_char_hook(ev_repeat)
            assert len(spoken_events) == 0

            # Rastreamento de foco entre os controles internos
            dlg_nav._on_child_focus(wx.FocusEvent(), "user-manual-category")
            dlg_nav._on_child_focus(wx.FocusEvent(), "user-manual-topics-list")
            dlg_nav._on_child_focus(wx.FocusEvent(), "user-manual-details", reset_caret=True)
            focus_hist = [ev.get("active_element_id") for ev in ctrl.state.telemetry.get_timeline(last_n=10, category="FOCUS_CHANGE")]
            assert "user-manual-category" in focus_hist
            assert "user-manual-topics-list" in focus_hist
            assert "user-manual-details" in focus_hist
        finally:
            monkeypatch.setattr(ctrl, "announce", orig_announce)
            dlg_nav.Destroy()

    # 2d. Fechamento via wx.EVT_CLOSE (botão X) também restaura telemetria e foco
    dlg_x = UserManualDialog(
        parent=frame,
        controller=ctrl,
        origin_element_id="script-timeline-focus-zone",
        origin_control=sp.list_ctrl,
    )
    try:
        dlg_x._on_window_close(wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW))
        timeline_x = ctrl.state.telemetry.get_timeline(last_n=10, category="FOCUS_CHANGE")
        assert timeline_x[-1].get("active_element_id") == "script-timeline-focus-zone"
    finally:
        dlg_x.Destroy()

    frame.announce_context_help()
    assert "Shift+F1" in ctrl.speaker.last_announcement


def test_scenario_3_palette_and_parser_manual_command(studio_env, monkeypatch) -> None:
    """Cenário 3: Comandos /manual, /guia e /como fazer no parser natural e na CommandPaletteDialog."""
    frame, ctrl = studio_env

    res_manual = ctrl.execute_natural_command("/manual")
    assert res_manual["ok"] is True
    assert res_manual["action"] == "OPEN_USER_MANUAL"
    assert "Shift+F1" in res_manual["spoken"]

    res_guia = ctrl.execute_natural_command("/guia coro")
    assert res_guia["ok"] is True
    assert res_guia["action"] == "OPEN_USER_MANUAL"
    assert res_guia["query"] == "coro"

    res_howto = ctrl.execute_natural_command("/como  fazer   musica antes da fala")
    assert res_howto["ok"] is True
    assert res_howto["action"] == "OPEN_USER_MANUAL"
    assert "Pre-Roll" in res_howto["spoken"] or "antes" in res_howto["spoken"].lower()

    dispatched: List[str] = []
    monkeypatch.setattr(frame, "open_user_manual_dialog", lambda q="", cat="ALL": dispatched.append(q))
    for cmd_txt, expected_q in (("/manual", ""), ("/guia ducking", "ducking"), ("/como  fazer pre-roll", "pre-roll")):
        pal = CommandPaletteDialog(parent=frame, controller=ctrl, origin_control=frame.script_panel.list_ctrl)
        try:
            pal.cmd_input.SetValue(cmd_txt)
            pal._on_text_change(None)
            if cmd_txt == "/manual":
                assert any("/manual" in item["cmd"] for item in pal.filtered)
            pal._execute()
            wx.YieldIfNeeded()
        finally:
            pal.Destroy()
        assert dispatched[-1] == expected_q


def test_scenario_4_external_manual_markdown_completeness() -> None:
    """Cenário 4: Presença e completude das seções principais em docs/MANUAL.md."""
    manual_path = Path("docs/MANUAL.md")
    assert manual_path.exists(), "docs/MANUAL.md deve existir na pasta docs/"
    txt = manual_path.read_text(encoding="utf-8")

    for required_heading in (
        "Manual Completo do Echosphere Studio",
        "Visão Geral Rápida",
        "Guia Prático: Como Fazer",
        "Referência Completa de Atalhos",
        "Paleta de Comandos",
    ):
        assert required_heading in txt, f"Seção obrigatória ausente em docs/MANUAL.md: {required_heading}"

    for key_shortcut in ("Shift+F1", "Alt+1", "Alt+2", "Alt+3", "Alt+4", "Alt+5", "Alt+C", "Shift+L", "Ctrl+P", "Ctrl+E"):
        assert key_shortcut in txt, f"Atalho essencial ausente em docs/MANUAL.md: {key_shortcut}"


def test_mnemonic_uniqueness_in_menubar_and_manual_dialog(studio_env) -> None:
    """Garante zero colisões de mnemônicos (&) na barra de menus principal e no UserManualDialog."""
    frame, ctrl = studio_env
    mb = frame.GetMenuBar()
    top_mnemonics: List[str] = []
    for idx in range(mb.GetMenuCount()):
        top_mn = _extract_mnemonic(mb.GetMenuLabel(idx))
        if top_mn:
            assert top_mn not in top_mnemonics, f"Colisão de mnemônico na barra superior: &{top_mn}"
            top_mnemonics.append(top_mn)
        menu = mb.GetMenu(idx)
        seen_items: List[str] = []
        for item in menu.GetMenuItems():
            if item.IsSeparator():
                continue
            mn = _extract_mnemonic(item.GetItemLabel())
            if mn:
                assert mn not in seen_items, f"Colisão de mnemônico &{mn} no menu '{mb.GetMenuLabel(idx)}': '{item.GetItemLabel()}'"
                seen_items.append(mn)

    dlg = UserManualDialog(parent=frame, controller=ctrl, origin_control=frame.script_panel.list_ctrl)
    try:
        dlg_mnemonics: List[str] = []
        for child in dlg.GetChildren():
            if isinstance(child, (wx.StaticText, wx.Button)):
                mn = _extract_mnemonic(child.GetLabel())
                if mn:
                    assert mn not in dlg_mnemonics, f"Colisão de mnemônico &{mn} no UserManualDialog: '{child.GetLabel()}'"
                    dlg_mnemonics.append(mn)
    finally:
        dlg.Destroy()
