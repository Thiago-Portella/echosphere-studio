"""Testes da Spec 0014 Onda 2 — Painéis Principais, Guarda de Foco e Acessibilidade NVDA."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, List
import pytest
import wx

import backend.main as bm
from backend.models.project import ProjectModel, StemLayer
from ui_wx.controller import StudioController
from ui_wx.focus_guard import (
    allow_tab_in_char,
    attach_list_typeahead,
    bind_dialog_safe_close,
    is_auto_repeat,
    wx_keycode_to_name,
)
from ui_wx.main_frame import EchosphereMainFrame, keycode_to_name


@pytest.fixture(scope="module")
def wx_app() -> wx.App:
    return wx.App.Get() or wx.App(redirect=False)


@pytest.fixture(scope="module")
def studio_env(wx_app: wx.App):
    """Preserva estado global, projeto e last_project durante toda a suíte wx."""
    orig_dump = copy.deepcopy(bm.state.project.model_dump())
    orig_path = bm.state.current_project_path
    orig_undo = copy.deepcopy(bm.state.undo_stack)
    orig_redo = copy.deepcopy(bm.state.redo_stack)
    last_proj_file = bm.BASE_DIR / "data" / "last_project.json"
    orig_last_proj = last_proj_file.read_bytes() if last_proj_file.exists() else None

    bm.state.open_project("demo")
    bm.state.current_project_path = None
    bm.state.undo_stack.clear()
    bm.state.redo_stack.clear()
    bm.state.telemetry.set_enabled(True, reason="Spec0014 Wave2 Panels NVDA")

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
    bm.state.undo_stack = orig_undo
    bm.state.redo_stack = orig_redo
    if orig_last_proj is not None:
        last_proj_file.write_bytes(orig_last_proj)
    elif last_proj_file.exists():
        last_proj_file.unlink(missing_ok=True)


def _key_event(
    code: int,
    *,
    evt_type: int = wx.wxEVT_KEY_DOWN,
    ctrl: bool = False,
    shift: bool = False,
    alt: bool = False,
    repeat: bool = False,
    uni: int | None = None,
) -> Any:
    """Cria evento falso compatível com wx.KeyEvent e controle explícito de IsAutoRepeat."""
    return type(
        "_Evt",
        (),
        {
            "GetEventType": lambda _s: evt_type,
            "GetKeyCode": lambda _s: code,
            "GetUnicodeKey": lambda _s: (code if uni is None else uni),
            "ControlDown": lambda _s: ctrl,
            "ShiftDown": lambda _s: shift,
            "AltDown": lambda _s: alt,
            "IsAutoRepeat": lambda _s: repeat,
            "GetEventObject": lambda _s: None,
            "Skip": lambda _s: setattr(_s, "_skipped", True),
            "_skipped": False,
        },
    )()


def test_focus_guard_helpers_keycodes_close_and_typeahead(studio_env, monkeypatch: pytest.MonkeyPatch) -> None:
    frame, ctrl = studio_env
    assert wx_keycode_to_name(wx.WXK_NUMPAD0) == "Numpad0"
    assert wx_keycode_to_name(wx.WXK_NUMPAD_ADD) == "NumpadAdd"
    assert wx_keycode_to_name(wx.WXK_NUMPAD_DIVIDE) == "NumpadDivide"
    assert keycode_to_name(wx.WXK_NUMPAD_MULTIPLY) == "NumpadMultiply"
    assert keycode_to_name(ord("ç")) == "ç"
    assert keycode_to_name(wx.WXK_NONE, unicode_key=ord("—")) == "—"
    assert wx_keycode_to_name(430) == ""

    assert is_auto_repeat(type("_NoRepeatAttr", (), {})()) is False
    assert is_auto_repeat(_key_event(ord("A"), repeat=True)) is True

    # allow_tab_in_char deixa Tab passar e bloqueia letras comuns
    ev_tab = wx.KeyEvent(wx.wxEVT_CHAR)
    ev_tab.SetKeyCode(wx.WXK_TAB)
    allow_tab_in_char(ev_tab)
    assert ev_tab.GetSkipped() is True

    ev_a = wx.KeyEvent(wx.wxEVT_CHAR)
    ev_a.SetKeyCode(ord("a"))
    allow_tab_in_char(ev_a)
    assert ev_a.GetSkipped() is False

    # bind_dialog_safe_close restaura foco e origin_panel no EVT_CLOSE de forma idempotente
    import ui_wx.focus_guard as fg

    scheduled: List[Any] = []
    focus_calls: List[tuple[str, Any]] = []
    monkeypatch.setattr(fg, "schedule_safe_focus", lambda w, delay_ms=30, select_all=False: scheduled.append((w, delay_ms)))
    monkeypatch.setattr(ctrl, "record_focus_change", lambda el, panel=None: focus_calls.append((el, panel)))

    origin = wx.TextCtrl(frame)
    dlg = wx.Dialog(frame, title="Teste Safe Close")
    try:
        ctrl.active_panel = "MIXER"
        restore = bind_dialog_safe_close(
            dlg,
            origin_control=origin,
            origin_element_id="mixer-focus-zone",
            controller=ctrl,
            origin_panel="SCRIPT",
        )
        dlg.ProcessEvent(wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW))
        restore()  # Segunda chamada deve ser no-op idempotente
        assert scheduled == [(origin, 30)]
        assert focus_calls == [("mixer-focus-zone", "SCRIPT")]
    finally:
        dlg.Destroy()
        origin.Destroy()

    # attach_list_typeahead: NFKD + ciclagem + PageUp/PageDown + Tab livre
    clb = wx.CheckListBox(frame, choices=["Áudio Principal", "Época Antiga", "Zumbido", "Ambiente", "Voz", "Eco", "Sino"])
    spoken: List[str] = []
    monkeypatch.setattr(ctrl, "announce", lambda msg, **_kw: spoken.append(msg))
    try:
        attach_list_typeahead(clb, controller=ctrl, title="Filtro")
        clb.SetSelection(0)

        ch_a = wx.KeyEvent(wx.wxEVT_CHAR)
        ch_a.SetKeyCode(ord("a"))
        ch_a.SetUnicodeKey(ord("a"))
        clb.GetEventHandler().ProcessEvent(ch_a)
        assert clb.GetSelection() == 3  # Próximo item começando com 'A' após índice 0 ("Ambiente")

        ch_e = wx.KeyEvent(wx.wxEVT_CHAR)
        ch_e.SetKeyCode(ord("e"))
        ch_e.SetUnicodeKey(ord("e"))
        clb.GetEventHandler().ProcessEvent(ch_e)
        assert clb.GetSelection() in (1, 5)  # "Época Antiga" ou "Eco" via NFKD

        kd_pgdn = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
        kd_pgdn.SetKeyCode(wx.WXK_PAGEDOWN)
        clb.SetSelection(0)
        clb.GetEventHandler().ProcessEvent(kd_pgdn)
        assert clb.GetSelection() == 5
        assert spoken and "Eco" in spoken[-1]

        kd_pgup = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
        kd_pgup.SetKeyCode(wx.WXK_PAGEUP)
        clb.GetEventHandler().ProcessEvent(kd_pgup)
        assert clb.GetSelection() == 0

        ch_tab = wx.KeyEvent(wx.wxEVT_CHAR)
        ch_tab.SetKeyCode(wx.WXK_TAB)
        clb.GetEventHandler().ProcessEvent(ch_tab)
        assert ch_tab.GetSkipped() is True
    finally:
        clb.Destroy()


def test_nvda_speaker_smart_ducking_wave2(studio_env) -> None:
    _frame, ctrl = studio_env
    ctrl.speaker.set_context(is_playing=True, smart_ducking=True)
    try:
        coro = "Coro (CARLOS e mais 2): Vamos juntos! Não parem agora."
        assert ctrl.speaker.apply_smart_ducking(coro) == coro

        dr = "Dr. Silva: Respire fundo. Tudo ficará bem."
        assert ctrl.speaker.apply_smart_ducking(dr) == dr

        dr_tag = "[whispers] Dr. Silva: Fale baixo. Alguém pode ouvir."
        assert ctrl.speaker.apply_smart_ducking(dr_tag) == dr_tag

        item_2d = "12. Ponto de Restauração: backup_1. Dica extra."
        assert ctrl.speaker.apply_smart_ducking(item_2d) == "12. Ponto de Restauração: backup_1."

        dec_2d = "Tempo 12.34s. Detalhe secundário omitido."
        assert ctrl.speaker.apply_smart_ducking(dec_2d) == "Tempo 12.34s."

        dec_sp = "Tempo 12. 50s. Detalhe secundário omitido."
        assert ctrl.speaker.apply_smart_ducking(dec_sp) == "Tempo 12. 50s."

        warn = "Aviso: disco cheio. Libere espaço."
        assert ctrl.speaker.apply_smart_ducking(warn) == "Aviso: disco cheio."
    finally:
        ctrl.speaker.set_context(is_playing=False, smart_ducking=True)


def test_main_frame_focus_space_menu_and_alt_c_wave2(studio_env, monkeypatch: pytest.MonkeyPatch) -> None:
    frame, ctrl = studio_env

    # 1. Menu Ajuda corrigido para (H) em vez de (M)
    mb = frame.GetMenuBar()
    help_menu = mb.GetMenu(mb.GetMenuCount() - 1)
    help_labels = [it.GetItemLabelText() + " | " + it.GetItemLabel() for it in help_menu.GetMenuItems()]
    assert any("Resumo de Saúde" in lb and "(H)" in lb and "(M)" not in lb for lb in help_labels)

    # 2. Em SETTINGS, não roubar foco de botão interno
    frame.switch_to_panel("SETTINGS", announce=False)
    btn_act = frame.settings_panel.btn_activate
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: btn_act))
    steal_calls: List[bool] = []
    monkeypatch.setattr(frame.settings_panel.list_ctrl, "SetFocus", lambda: steal_calls.append(True))
    ev_space = _key_event(wx.WXK_SPACE, evt_type=wx.wxEVT_CHAR_HOOK)
    frame._on_char_hook(ev_space)
    assert steal_calls == []
    assert ev_space._skipped is True

    # 3. Em SCRIPT, Alt+A (MenuBar) e F10 não roubam foco para script_panel.list_ctrl
    frame.switch_to_panel("SCRIPT", announce=False)
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: None))
    script_steal: List[bool] = []
    monkeypatch.setattr(frame.script_panel.list_ctrl, "SetFocus", lambda: script_steal.append(True))
    ev_alt_a = _key_event(ord("A"), evt_type=wx.wxEVT_CHAR_HOOK, alt=True)
    frame._on_char_hook(ev_alt_a)
    assert script_steal == []
    assert ev_alt_a._skipped is True

    ev_f10 = _key_event(wx.WXK_F10, evt_type=wx.wxEVT_CHAR_HOOK)
    frame._on_char_hook(ev_f10)
    assert script_steal == []
    assert ev_f10._skipped is True

    # 4. Em MIXER / VST_RACK, Space sobre wx.CheckBox / wx.Button / wx.Choice não dispara playback global
    pb_calls: List[bool] = []
    monkeypatch.setattr(frame.script_panel, "trigger_contextual_space_playback", lambda **_kw: pb_calls.append(True) or True)
    for pnl, wid in (("MIXER", frame.mixer_panel.chk_ducking), ("VST_RACK", frame.vst_panel.btn_bypass), ("VST_RACK", frame.vst_panel.choice_layer)):
        frame.switch_to_panel(pnl, announce=False)
        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda w=wid: w))
        ev_sp = _key_event(wx.WXK_SPACE, evt_type=wx.wxEVT_CHAR_HOOK)
        frame._on_char_hook(ev_sp)
        assert pb_calls == []
        assert ev_sp._skipped is True

    # Sobre a list_ctrl do MIXER, Space dispara playback normalmente
    frame.switch_to_panel("MIXER", announce=False)
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: frame.mixer_panel.list_ctrl))
    frame._on_char_hook(_key_event(wx.WXK_SPACE, evt_type=wx.wxEVT_CHAR_HOOK))
    assert pb_calls == [True]

    # 5. Alt+C via MenuBar em MIXER restaura foco e painel MIXER ao cancelar
    import ui_wx.main_frame as mf_mod

    restored_focus: List[Any] = []
    monkeypatch.setattr(mf_mod, "schedule_safe_focus", lambda w, **_kw: restored_focus.append(w))
    monkeypatch.setattr(frame.script_panel, "open_scene_manager_dialog", lambda **_kw: False)
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: frame.mixer_panel.list_ctrl))
    frame.switch_to_panel("MIXER", announce=False)
    frame.open_scene_manager_dialog()
    assert ctrl.active_panel == "MIXER"
    assert frame.mixer_panel.list_ctrl in restored_focus


def test_script_panel_wave2_fixes(studio_env, monkeypatch: pytest.MonkeyPatch) -> None:
    frame, ctrl = studio_env
    sp = frame.script_panel
    frame.switch_to_panel("SCRIPT", announce=False)
    sp.sync_from_project()
    sp.move_to_global(0)

    # 1. Shift+Delete com seleção de falas nunca apaga falas selecionadas
    sp.handle_key_event(wx.WXK_DOWN, shift=True)
    assert sp.selection and sp.selection["kind"] == "lines"
    with monkeypatch.context() as mp:
        del_calls: List[Any] = []
        sfx_rem_calls: List[bool] = []
        mp.setattr(sp, "delete_lines_with_ripple", lambda ids: del_calls.append(ids))
        mp.setattr(sp, "remove_anchored_sfx_at_cursor", lambda: sfx_rem_calls.append(True))
        assert sp.handle_key_event(wx.WXK_DELETE, shift=True) is True
        assert del_calls == []
        assert sfx_rem_calls == [True]
    sp.handle_key_event(wx.WXK_ESCAPE)

    # 2. W exige not ctrl and not shift and not alt
    auto_calls: List[bool] = []
    monkeypatch.setattr(sp, "open_automation_keyframe_dialog", lambda: auto_calls.append(True))
    assert sp.handle_key_event(ord("W"), unicode_key=ord("w"), ctrl=True) is False
    assert sp.handle_key_event(ord("W"), unicode_key=ord("w"), shift=True) is False
    assert sp.handle_key_event(ord("W"), unicode_key=ord("w"), alt=True) is False
    assert sp.handle_key_event(ord("W"), unicode_key=ord("w")) is True
    assert auto_calls == [True]

    # 3. is_repeat ignorado em Alt+Left/Right, Escape e comping L
    timing_calls: List[bool] = []
    monkeypatch.setattr(bm, "adjust_script_timing", lambda req: timing_calls.append(True) or {"ok": True})
    assert sp.handle_key_event(wx.WXK_RIGHT, alt=True, is_repeat=True) is True
    assert sp.handle_key_event(wx.WXK_LEFT, alt=True, is_repeat=True) is True
    assert timing_calls == []

    # 4. Ctrl+Espaço na palavra 0 usa cur_line.start_ms (não cur_word.start_ms)
    ln = sp.current_line
    assert ln is not None and ln.words
    orig_line_start, orig_w0_start = ln.start_ms, ln.words[0].start_ms
    started: List[int] = []
    monkeypatch.setattr(ctrl, "is_currently_playing", lambda: False)
    monkeypatch.setattr(ctrl, "start_playback", lambda cursor_ms=0, **_kw: started.append(cursor_ms))
    try:
        ln.start_ms = 1000
        ln.words[0].start_ms = 2500
        sp.word_idx = 0
        sp.selection = None
        sp.trigger_contextual_space_playback(loop=False, ctrl=True)
        assert started == [1000]
    finally:
        ln.start_ms = orig_line_start
        ln.words[0].start_ms = orig_w0_start

    # 5. Anúncio apenas após retorno ok do backend (falha em delete/cut_word não anuncia sucesso nem limpa seleção)
    spoken_log: List[str] = []
    monkeypatch.setattr(ctrl, "announce", lambda msg, **_kw: spoken_log.append(msg))
    sp.selection = {"kind": "lines", "anchor_line_id": ln.id, "focus_line_id": ln.id}
    monkeypatch.setattr(bm, "api_delete_script_lines", lambda req: {"ok": False, "spoken": "Falha ao apagar."})
    sp.delete_lines_with_ripple([ln.id])
    assert spoken_log == ["Falha ao apagar."]
    assert sp.selection is not None
    sp.selection = None

    # Corte de palavra com falha no backend
    w0_id = ln.words[0].id
    sp.selection = {"kind": "words", "line_id": ln.id, "anchor_word_id": w0_id, "focus_word_id": w0_id}
    spoken_log.clear()
    monkeypatch.setattr(bm, "cut_word", lambda **_kw: {"ok": False, "spoken": "Corte recusado."})
    sp.handle_key_event(wx.WXK_DELETE)
    assert spoken_log == ["Corte recusado."]
    assert sp.selection is not None
    sp.selection = None

    # 6. F3 não dispara anúncio síncrono duplo, e Shift+V / cycle_quality_mode / R anunciam apenas após backend
    spoken_log.clear()
    sp.cached_search_matches = [
        {"global_index": 0, "line_id": ln.id, "speaker": ln.speaker, "preview": "trecho 1"},
        {"global_index": 1, "line_id": sp.flat_lines[1]["line"].id, "speaker": sp.flat_lines[1]["line"].speaker, "preview": "trecho 2"},
    ]
    sp.cached_search_idx = 0
    sp.navigate_search_occurrences(1)
    assert len(spoken_log) == 1
    assert "Ocorrência 2 de 2" in spoken_log[0]

    spoken_log.clear()
    monkeypatch.setattr(bm, "update_elevenlabs_cast", lambda req: {"ok": True, "spoken": "Voz alternada via backend."})
    sp.handle_key_event(ord("V"), unicode_key=ord("v"), shift=True)
    assert spoken_log == ["Voz alternada via backend."]

    spoken_log.clear()
    monkeypatch.setattr(bm, "start_mic_recording", lambda req: {"ok": False, "spoken": "Microfone indisponível."})
    sp.handle_key_event(ord("R"), unicode_key=ord("r"))
    assert spoken_log == ["Microfone indisponível."]

    spoken_log.clear()
    monkeypatch.setattr(bm, "update_elevenlabs_config", lambda req: {"ok": False, "spoken": "Erro no motor."})
    sp.cycle_quality_mode(1)
    assert spoken_log == ["Erro no motor."]


def test_mixer_panel_master_bus_tab_and_repeat_wave2(studio_env, monkeypatch: pytest.MonkeyPatch) -> None:
    frame, ctrl = studio_env
    mixer = frame.mixer_panel
    frame.switch_to_panel("MIXER", announce=False)

    # 1. EVT_CHAR na lista libera WXK_TAB
    ev_tab = wx.KeyEvent(wx.wxEVT_CHAR)
    ev_tab.SetKeyCode(wx.WXK_TAB)
    mixer.list_ctrl.GetEventHandler().ProcessEvent(ev_tab)
    assert ev_tab.GetSkipped() is True

    # 2. WXK_DOWN navega até índice 4 (Master Bus) e usa padrão X de 5
    mixer.selected_idx = 0
    mixer.sync_from_project()
    mixer.announce_current_layer()
    assert "(1 de 5)" in ctrl.speaker.last_announcement

    for expected in (1, 2, 3, 4):
        mixer._on_key_down(_key_event(wx.WXK_DOWN))
        assert mixer.selected_idx == expected
    assert "Master Bus (5 de 5)" in ctrl.speaker.last_announcement

    # 3. btn_duck_cfg desabilitado no Master Bus
    assert not mixer.btn_duck_cfg.IsEnabled()
    assert not mixer.btn_solo.IsEnabled()
    assert not mixer.chk_ducking.IsEnabled()

    # 4. Ganho, Mute (Mono Check), Vertical e Teto dBTP bidirecional no Master Bus
    st = ctrl.project.settings
    orig_gain, orig_mono, orig_ceil = st.master_gain_db, st.master_mono_check, st.master_ceiling_dbtp
    music_orig_gain = ctrl.project.stems[StemLayer.MUSIC].gain_db
    try:
        st.master_gain_db = 11.0
        mixer.adjust_selected_gain(1.5)
        assert st.master_gain_db == 12.0
        assert ctrl.project.stems[StemLayer.MUSIC].gain_db == music_orig_gain
        assert ctrl.speaker.last_announcement == "+12.0 dB (máximo)."

        st.master_gain_db = -23.5
        mixer._on_key_down(_key_event(wx.WXK_LEFT))
        assert st.master_gain_db == -24.0
        assert ctrl.speaker.last_announcement == "-24.0 dB (mínimo)."

        # Modo vertical Up/Down ajusta ganho do Master Bus
        mixer.vertical_inspection_mode = True
        mixer._on_key_down(_key_event(wx.WXK_UP))
        assert st.master_gain_db == -22.5
        mixer.vertical_inspection_mode = False

        # Mute no Master alterna Mono Check
        before_mono = bool(st.master_mono_check)
        mixer.toggle_mute()
        assert bool(st.master_mono_check) is (not before_mono)

        # Ciclagem bidirecional D / Shift+D no teto dBTP
        st.master_ceiling_dbtp = -1.0
        mixer._on_key_down(_key_event(ord("D")))
        assert abs(st.master_ceiling_dbtp - (-2.0)) < 1e-4
        mixer._on_key_down(_key_event(ord("D"), shift=True))
        assert abs(st.master_ceiling_dbtp - (-1.0)) < 1e-4

        # IsAutoRepeat ignorado em toggles
        mono_now = bool(st.master_mono_check)
        mixer._on_key_down(_key_event(ord("M"), repeat=True))
        assert bool(st.master_mono_check) is mono_now
    finally:
        st.master_gain_db = orig_gain
        st.master_mono_check = orig_mono
        st.master_ceiling_dbtp = orig_ceil
        mixer.vertical_inspection_mode = False
        mixer.selected_idx = 0
        mixer.sync_from_project()


def test_vst_rack_panel_tab_insert_delete_focus_and_repeat_wave2(studio_env, monkeypatch: pytest.MonkeyPatch) -> None:
    frame, ctrl = studio_env
    vst = frame.vst_panel
    frame.switch_to_panel("VST_RACK", announce=False)

    # 1. EVT_CHAR libera Tab e EVT_KEY_DOWN não sequestra Tab/Shift+Tab
    ev_tab_char = wx.KeyEvent(wx.wxEVT_CHAR)
    ev_tab_char.SetKeyCode(wx.WXK_TAB)
    vst.list_ctrl.GetEventHandler().ProcessEvent(ev_tab_char)
    assert ev_tab_char.GetSkipped() is True

    cycled_plug: List[int] = []
    dropdown_plug: List[bool] = []
    monkeypatch.setattr(vst, "cycle_plugin", lambda d: cycled_plug.append(d))
    monkeypatch.setattr(vst, "open_plugin_chain_dropdown", lambda: dropdown_plug.append(True))

    ev_tab_kd = _key_event(wx.WXK_TAB)
    vst._on_key_down(ev_tab_kd)
    assert ev_tab_kd._skipped is True
    assert cycled_plug == []

    ev_shift_tab_kd = _key_event(wx.WXK_TAB, shift=True)
    vst._on_key_down(ev_shift_tab_kd)
    assert ev_shift_tab_kd._skipped is True
    assert cycled_plug == []

    vst._on_key_down(_key_event(wx.WXK_TAB, ctrl=True))
    assert dropdown_plug == [True]

    # 2. A, Ctrl+A e Insert abrem inserção de plugin
    add_calls: List[bool] = []
    monkeypatch.setattr(vst, "open_add_plugin_dropdown", lambda: add_calls.append(True))
    vst._on_key_down(_key_event(ord("A")))
    vst._on_key_down(_key_event(ord("A"), ctrl=True))
    vst._on_key_down(_key_event(wx.WXK_INSERT))
    assert len(add_calls) == 3

    # 3. Backspace nunca exclui; apenas WXK_DELETE exclui
    rem_calls: List[bool] = []
    monkeypatch.setattr(vst, "remove_current_plugin", lambda: rem_calls.append(True))
    vst._on_key_down(_key_event(wx.WXK_BACK))
    assert rem_calls == []
    vst._on_key_down(_key_event(wx.WXK_DELETE))
    assert rem_calls == [True]

    # 4. IsAutoRepeat ignorado em ações/toggles
    vst._on_key_down(_key_event(wx.WXK_DELETE, repeat=True))
    vst._on_key_down(_key_event(ord("A"), repeat=True))
    assert len(rem_calls) == 1 and len(add_calls) == 3

    # 5. open_fx_presets_dialog usa schedule_safe_focus após fechar
    import ui_wx.panels.vst_rack_panel as vrp

    sched_vst: List[Any] = []
    monkeypatch.setattr(vrp, "schedule_safe_focus", lambda w, **_kw: sched_vst.append(w))
    monkeypatch.setattr(
        vrp,
        "FxChainPresetsDialog",
        lambda *_a, **_kw: type("_FDlg", (), {"ShowModal": lambda _s: wx.ID_CANCEL, "Destroy": lambda _s: None})(),
    )
    vst.open_fx_presets_dialog(focus_save_input=False)
    assert vst.list_ctrl in sched_vst


def test_settings_panel_tab_api_key_focus_and_repeat_wave2(studio_env, monkeypatch: pytest.MonkeyPatch) -> None:
    frame, ctrl = studio_env
    settings = frame.settings_panel
    frame.switch_to_panel("SETTINGS", announce=False)

    # 1. EVT_CHAR libera Tab
    ev_tab = wx.KeyEvent(wx.wxEVT_CHAR)
    ev_tab.SetKeyCode(wx.WXK_TAB)
    settings.list_ctrl.GetEventHandler().ProcessEvent(ev_tab)
    assert ev_tab.GetSkipped() is True

    # 2. _prompt_api_key restaura foco com announce=False (sem cortar confirmação)
    import ui_wx.panels.settings_panel as sp_mod

    focus_args: List[tuple[bool, bool]] = []
    monkeypatch.setattr(
        settings,
        "focus_main_control",
        lambda announce=True, deferred=False: focus_args.append((announce, deferred)),
    )
    monkeypatch.setattr(
        bm,
        "update_elevenlabs_config",
        lambda req: {"ok": True, "spoken": "Chave ElevenLabs configurada."},
    )
    monkeypatch.setattr(
        wx,
        "PasswordEntryDialog",
        lambda *_a, **_kw: type(
            "_PDlg",
            (),
            {"ShowModal": lambda _s: wx.ID_OK, "GetValue": lambda _s: "sk_test_key_123", "Destroy": lambda _s: None},
        )(),
    )
    settings._prompt_api_key()
    assert focus_args == [(False, True)]
    assert ctrl.speaker.last_announcement == "Chave ElevenLabs configurada."

    # 3. IsAutoRepeat ignorado em Enter/Space/Left/Right
    act_calls: List[int] = []
    monkeypatch.setattr(settings, "activate_selected", lambda direction=1: act_calls.append(direction))
    settings._on_key_down(_key_event(wx.WXK_RETURN, repeat=True))
    settings._on_key_down(_key_event(wx.WXK_SPACE, repeat=True))
    settings._on_key_down(_key_event(wx.WXK_RIGHT, repeat=True))
    assert act_calls == []
    _ = sp_mod


def test_mixer_horizontal_arrows_allow_continuous_gain_repeat(studio_env, monkeypatch: pytest.MonkeyPatch) -> None:
    frame, _ctrl = studio_env
    mixer = frame.mixer_panel
    frame.switch_to_panel("MIXER", announce=False)
    mixer.vertical_inspection_mode = False
    mixer.selected_idx = 0
    gains: List[float] = []
    monkeypatch.setattr(mixer, "adjust_selected_gain", lambda delta: gains.append(delta))
    mixer._on_key_down(_key_event(wx.WXK_LEFT, repeat=True))
    mixer._on_key_down(_key_event(wx.WXK_RIGHT, repeat=True))
    assert gains == [-1.5, 1.5]
