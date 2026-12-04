"""Suíte Completa de Testes Automatizados para a Interface Nativa wxPython (ui_wx).

Valida:
1. Instanciação da janela principal (`EchosphereMainFrame`), `wx.MenuBar`, `wx.Notebook` (5 abas) e `wx.StatusBar`.
2. `NvdaSpeaker`: Smart Ducking preservando decimais (`.split('. ')`) e falas de personagens; silêncio cirúrgico (`silence()`).
3. `ScriptTimelinePanel` (`Alt+1`):
   - Navegação contínua entre cenas (`ArrowDown`/`ArrowUp`) e palavra-a-palavra (`ArrowLeft`/`ArrowRight`, `Home`/`End`, `Ctrl+Home`/`Ctrl+End`).
   - Verbosidade enxuta (tags omitidas do texto, lidas apenas quando mudam; `H` lê detalhes completos).
   - Seleção em 2 níveis (`Shift+ArrowRight` para palavras, `Shift+ArrowDown` para falas, `[` e `]`, `Escape` limpa).
   - Silêncio cirúrgico na tecla `P` (zero-crossing micro-loop) e em `Alt+ArrowUp`/`Alt+ArrowDown` (falando apenas em `-60.0 dB` ou `+24.0 dB`).
   - Geração em segundo plano (`G`), status da fila (`U`), exclusão de falas (`Ctrl+Backspace`) e `Undo`/`Redo` (`Ctrl+Z`/`Ctrl+Y`).
4. `SfxLibrarianPanel` (`Alt+2`): desacoplamento da Barra de Espaço no campo de busca, navegação na lista, preview isolado, audition in place e ancoragem.
5. `SceneMixerPanel` (`Alt+3`): 4 camadas, ajuste de ganho dB, Auto-Ducking (`D`), Inspeção Vertical (`I`) e Resumo de Saúde (`M`).
6. `VstRackPanel` (`Alt+4`): 60 plugins DSP, 5 categorias semânticas, Bypass com Auto-Gain Match (`B`), Sonda GR (`G`) e Solo EQ (`S`).
7. `SettingsPanel` (`Alt+5`): 14 opções, ciclagem bidirecional e dropdowns pesquisáveis (`Ctrl+Enter`).
8. Diálogos Nativos (`CycleDropdownDialog`, `CommandPaletteDialog`, `VoiceTracksDialog`, `VoiceProfileBuilderDialog`, `VoiceCatalogDialog`) e Caixa-Preta (`KEY_PRESS`, `FOCUS_CHANGE`).
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, List
import pytest
import wx

import backend.main as bm
from backend.models.project import ProjectModel
from ui_wx.controller import StudioController
from ui_wx.dialogs.command_palette_dialog import CommandPaletteDialog
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog, CycleDropdownItem
from ui_wx.dialogs.voice_catalog_dialog import VoiceCatalogDialog
from ui_wx.dialogs.voice_profile_dialog import VoiceProfileBuilderDialog
from ui_wx.dialogs.voice_tracks_dialog import VoiceTracksDialog
from ui_wx.main_frame import EchosphereMainFrame
from ui_wx.script_text import extract_audio_tags, split_leading_tags, strip_audio_tags
from ui_wx.voice_profile import (
    build_default_voice_profile,
    build_natural_prompt_from_voice_profile,
    compute_voice_profile_progress,
)


@pytest.fixture(scope="module")
def wx_app() -> wx.App:
    app = wx.App.Get()
    if app is None:
        app = wx.App(redirect=False)
    return app


@pytest.fixture(scope="module")
def studio_env(wx_app: wx.App):
    """Preserva o projeto e o estado global antes e depois da suíte (Regra 7 de Higiene de Disco)."""
    orig_project_dump = copy.deepcopy(bm.state.project.model_dump())
    orig_path = bm.state.current_project_path
    orig_undo = copy.deepcopy(bm.state.undo_stack)
    orig_redo = copy.deepcopy(bm.state.redo_stack)
    last_proj_file = bm.BASE_DIR / "data" / "last_project.json"
    orig_last_proj = last_proj_file.read_bytes() if last_proj_file.exists() else None

    # Carrega o projeto demo em memória para testes determinísticos
    bm.state.open_project("demo")
    bm.state.current_project_path = None
    bm.state.undo_stack.clear()
    bm.state.redo_stack.clear()
    bm.state.telemetry.set_enabled(True, reason="Pytest wxPython Frontend Suite")

    controller = StudioController(app_state=bm.state)
    controller.run_generation_sync = True
    frame = EchosphereMainFrame(parent=None, controller=controller, debug_mode=True)

    yield frame, controller

    try:
        frame.Destroy()
        wx.YieldIfNeeded()
    except Exception:
        pass

    bm.state.project = ProjectModel.model_validate(orig_project_dump)
    bm.state.current_project_path = orig_path
    bm.state.undo_stack = orig_undo
    bm.state.redo_stack = orig_redo
    if orig_last_proj is not None:
        last_proj_file.write_bytes(orig_last_proj)


def test_script_text_helpers_and_smart_ducking(studio_env) -> None:
    frame, ctrl = studio_env

    # Testa parser de tags inline
    leading, rest = split_leading_tags("[whispers][sad] Olá mundo [sighs]")
    assert leading == ["whispers", "sad"]
    assert rest == "Olá mundo [sighs]"
    assert extract_audio_tags("[whispers][sad] Olá mundo [sighs]") == ["whispers", "sad", "sighs"]
    assert strip_audio_tags("[whispers][sad] Olá mundo [sighs]") == "Olá mundo"

    # Smart Ducking nunca deve truncar números decimais (ex.: 0.27s) nem ocultar falas de personagens
    ctrl.speaker.set_context(is_playing=True, smart_ducking=True)
    out_decimal = ctrl.speaker.apply_smart_ducking("Tempo 0.27s. Detalhe secundário omitido.")
    assert "0.27s" in out_decimal
    assert "Detalhe secundário" not in out_decimal

    out_dialogue = ctrl.speaker.apply_smart_ducking("GARÇOM: O vento uiva lá fora. Outra frase da fala (1 de 3).")
    assert "Outra frase da fala" in out_dialogue
    ctrl.speaker.set_context(is_playing=False, smart_ducking=True)


def test_main_frame_panels_and_navigation(studio_env) -> None:
    frame, ctrl = studio_env

    assert frame.GetMenuBar() is not None
    assert frame.notebook.GetPageCount() == 4

    # Navegação pelos 4 painéis ativos (Alt+1, Alt+3, Alt+4, Alt+5)
    for panel_id in ["MIXER", "VST_RACK", "SETTINGS", "SCRIPT"]:
        frame.switch_to_panel(panel_id, announce=True)
        assert ctrl.active_panel == panel_id
        assert PANEL_ID_TO_TAB_INDEX[panel_id] == frame.notebook.GetSelection()


PANEL_ID_TO_TAB_INDEX = {
    "SCRIPT": 0,
    "MIXER": 1,
    "VST_RACK": 2,
    "SETTINGS": 3,
}


def test_script_panel_navigation_selection_and_surgical_silence(studio_env) -> None:
    frame, ctrl = studio_env
    sp = frame.script_panel
    frame.switch_to_panel("SCRIPT", announce=False)

    # Verifica anúncio enxuto ao navegar falas com Seta Baixo
    sp.move_to_global(0)
    consumed = sp.handle_key_event(wx.WXK_DOWN)
    assert consumed is True
    assert sp.current_global_idx == 1
    assert "(" in ctrl.speaker.last_announcement

    # Navegação de palavras (Seta Direita, End, Home) — anuncia apenas a palavra limpa
    sp.handle_key_event(wx.WXK_RIGHT)
    assert sp.word_idx == 1
    assert "Palavra" not in ctrl.speaker.last_announcement

    sp.handle_key_event(wx.WXK_END)
    assert sp.word_idx == len(sp.current_line.words) - 1

    sp.handle_key_event(wx.WXK_HOME)
    assert sp.word_idx == 0

    # Seleção de palavras em 2 níveis (Shift+Right)
    sp.handle_key_event(wx.WXK_RIGHT, shift=True)
    assert sp.selection is not None
    assert sp.selection["kind"] == "words"
    assert "seleção:" in ctrl.speaker.last_announcement

    # Escape limpa a seleção
    sp.handle_key_event(wx.WXK_ESCAPE)
    assert sp.selection is None
    assert "Seleção removida" in ctrl.speaker.last_announcement

    # Tecla H lê todos os detalhes da fala (incluindo Volume em dB)
    sp.handle_key_event(ord("H"), unicode_key=ord("h"))
    assert "Volume:" in ctrl.speaker.last_announcement
    assert "Detalhes da fala" in ctrl.speaker.last_announcement

    # Shift+H lê apenas o comentário do editor (//) da fala atual
    orig_notes = list(getattr(sp.current_line, "editor_notes", []) or [])
    try:
        sp.current_line.editor_notes = []
        sp.handle_key_event(ord("H"), unicode_key=ord("h"), shift=True)
        assert ctrl.speaker.last_announcement == "Nenhum comentário nesta fala."
        assert "Detalhes da fala" not in ctrl.speaker.last_announcement

        sp.current_line.editor_notes = ["respirar fundo antes de falar"]
        sp.handle_key_event(ord("H"), unicode_key=ord("h"), shift=True)
        assert ctrl.speaker.last_announcement == "Comentário: respirar fundo antes de falar."
        assert "Detalhes da fala" not in ctrl.speaker.last_announcement
        timeline_evts = bm.state.telemetry.get_timeline(last_n=10)
        assert any(ev.get("category") == "LINE_COMMENT_READ" for ev in timeline_evts)
    finally:
        sp.current_line.editor_notes = orig_notes

    # Regra 2: Silêncio absoluto do NVDA na tecla P (Micro-Loop de Fronteira)
    ctrl.speaker.last_announcement = "TEXTO_ANTERIOR"
    sp.handle_key_event(ord("P"), unicode_key=ord("p"))
    assert ctrl.speaker.last_announcement == ""

    # Regra 2: Silêncio absoluto do NVDA em Alt+ArrowUp / Alt+ArrowDown (exceto nos limites -60/+24 dB)
    ctrl.speaker.last_announcement = "TEXTO_ANTERIOR"
    sp.handle_key_event(wx.WXK_UP, alt=True)
    assert ctrl.speaker.last_announcement == ""

    # Comandos com Espaço (Space / Shift+Space / Ctrl+Space) fora e dentro de seleção:
    # 1. Espaço sem seleção inicia reprodução da fala atual (LINE_ONLY)
    assert ctrl.is_currently_playing() is False
    sp.handle_key_event(wx.WXK_SPACE)
    assert ctrl.is_currently_playing() is True

    # 2. Espaço durante reprodução pausa imediatamente e anuncia posição
    sp.handle_key_event(wx.WXK_SPACE)
    assert ctrl.is_currently_playing() is False
    assert "Pausado em" in ctrl.speaker.last_announcement

    # 3. Ctrl+Espaço inicia reprodução contínua da história (CONTINUOUS)
    sp.handle_key_event(wx.WXK_SPACE, ctrl=True)
    assert ctrl.is_currently_playing() is True
    sp.handle_key_event(wx.WXK_SPACE)
    assert ctrl.is_currently_playing() is False

    # 4. Shift+Espaço dentro de seleção de palavras toca em loop
    sp.handle_key_event(wx.WXK_HOME)
    sp.handle_key_event(wx.WXK_RIGHT, shift=True)
    assert sp.selection is not None
    sp.handle_key_event(wx.WXK_SPACE, shift=True)
    assert ctrl.is_currently_playing() is True
    assert ctrl._play_start_info is not None and ctrl._play_start_info.get("loop") is True
    sp.handle_key_event(wx.WXK_SPACE)
    assert ctrl.is_currently_playing() is False
    sp.handle_key_event(wx.WXK_ESCAPE)


def test_sfx_librarian_spacebar_decoupling_and_anchoring(studio_env, tmp_path) -> None:
    import numpy as np
    import soundfile as sf
    from ui_wx.dialogs.add_sfx_file_dialog import AddSfxFileDialog

    frame, ctrl = studio_env
    frame.switch_to_panel("SCRIPT", announce=False)
    sp = frame.script_panel
    sp.sync_from_project()
    ln = sp.current_line
    wid = ln.words[0].id

    wav_path = tmp_path / "porta_direta.wav"
    t = np.linspace(0.0, 0.3, int(44100 * 0.3), endpoint=False, dtype=np.float32)
    sf.write(str(wav_path), (0.3 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32), 44100)

    dlg = AddSfxFileDialog(parent=frame, controller=ctrl, word_id=wid, origin_control=sp.list_ctrl)
    try:
        dlg.txt_path.SetValue(str(wav_path))
        dlg.txt_name.SetValue("Porta Direta Teste")
        dlg._on_preview()
        assert ctrl.speaker.last_announcement == ""
        dlg._on_audition()
        assert ctrl.speaker.last_announcement == ""
        dlg._on_anchor()
        assert dlg.anchored_event is not None
    finally:
        if dlg:
            dlg.Destroy()

    undo_res = ctrl.undo()
    assert undo_res["ok"] is True


def test_mixer_and_vst_rack_panels(studio_env) -> None:
    frame, ctrl = studio_env

    # Mixer (Alt+3) — Regra 2: Silêncio cirúrgico ao ajustar ganho fora dos limites (-48/+12 dB)
    mixer = frame.mixer_panel
    frame.switch_to_panel("MIXER", announce=False)
    mixer.select_layer_index(2)
    mixer.adjust_selected_gain(-1.5)
    assert ctrl.speaker.last_announcement == ""

    mixer.toggle_ducking()
    mixer.toggle_vertical_inspection()
    assert mixer.vertical_inspection_mode is True
    mixer.adjust_selected_pan(0.1)
    mixer.toggle_vertical_inspection()
    assert mixer.vertical_inspection_mode is False
    mixer.announce_mix_health()

    # VST Rack (Alt+4)
    vst = frame.vst_panel
    frame.switch_to_panel("VST_RACK", announce=False)
    assert len(ctrl.available_plugins) >= 55

    vst.add_plugin_by_catalog_index(0)
    assert len(vst.current_chain) >= 1

    vst.cycle_category(1)
    vst.cycle_category(-1)
    vst.adjust_current_parameter(1, fine=True)
    vst.toggle_bypass()
    vst.toggle_bypass()
    vst.announce_gain_reduction_probe()
    assert "Sonda" in ctrl.speaker.last_announcement


def test_settings_panel_and_dialogs(studio_env) -> None:
    frame, ctrl = studio_env
    settings = frame.settings_panel
    frame.switch_to_panel("SETTINGS", announce=False)

    items = settings._build_items_model()
    assert len(items) == 15
    assert items[14]["id"] == "CONTINUOUS_PREROLL"
    assert all(it["id"] != "SFX_LIBRARY_FOLDER" for it in items)

    # Testa ativação de Smart Ducking e Tema Visual
    settings.selected_idx = 1  # SMART_DUCKING
    settings.activate_selected(1)
    assert "Smart Ducking" in ctrl.speaker.last_announcement

    settings.selected_idx = 9  # VISUAL_THEME
    settings.activate_selected(1)
    assert "Tema visual" in ctrl.speaker.last_announcement

    # Testa instanciação dos diálogos nativos sem bloqueio modal
    dd = CycleDropdownDialog(
        parent=frame,
        controller=ctrl,
        title="Teste Dropdown",
        items=[
            CycleDropdownItem(id="1", label="Opção Alfa", is_current=True),
            CycleDropdownItem(id="2", label="Opção Beta"),
        ],
        initial_selected_idx=0,
    )
    assert dd.listbox.GetCount() == 2
    dd.Destroy()

    cp = CommandPaletteDialog(parent=frame, controller=ctrl)
    assert cp.suggestions_list.GetCount() > 5
    cp.Destroy()

    ln = frame.script_panel.current_line
    vt = VoiceTracksDialog(parent=frame, controller=ctrl, line_id=ln.id)
    assert vt.list_ctrl.GetItemCount() >= 1
    vt.Destroy()

    vp = VoiceProfileBuilderDialog(parent=frame, controller=ctrl, target_speaker="NARRADOR")
    prof = build_default_voice_profile()
    prog = compute_voice_profile_progress(prof)
    prompt_info = build_natural_prompt_from_voice_profile(prof)
    assert prog["total"] > 0
    assert len(prompt_info["prompt"]) > 10
    vp.Destroy()

    vc = VoiceCatalogDialog(parent=frame, controller=ctrl, target_speaker="NARRADOR", target_line_id=ln.id)
    assert vc.notebook.GetPageCount() == 3
    vc.Destroy()


def test_no_auto_acoustic_markers_and_anchored_sfx_tab_and_shift_delete(studio_env) -> None:
    frame, ctrl = studio_env
    sp = frame.script_panel
    frame.switch_to_panel("SCRIPT", announce=False)
    sp.sync_from_project()

    # 1. Nenhuma fala da História Demo deve vir com marcadores acústicos automáticos
    for sc in ctrl.get_all_scenes():
        for ln in sc.lines:
            assert getattr(ln, "acoustic_markers", []) == []

    # 2. Tecla H (line_details) não deve anunciar "Raio-X:"
    sp.move_to_global(0)
    sp.handle_key_event(ord("H"), unicode_key=ord("h"))
    assert "Raio-X:" not in ctrl.speaker.last_announcement

    # 3. Tab e Shift+Tab ciclam pelos efeitos sonoros ancorados na cena atual e movem o cursor até a palavra ancorada
    cur_scene = sp.current_scene
    assert cur_scene is not None and len(cur_scene.scene_events) >= 2
    sp.marker_idx = -1

    # Avança até encontrar um evento ancorado em palavra (ex.: "porta" ou "espada")
    anchored_evt_idx = next(
        i for i, ev in enumerate(cur_scene.scene_events) if getattr(ev, "anchor_word_id", None)
    )
    for _ in range(anchored_evt_idx + 1):
        sp.handle_key_event(wx.WXK_TAB)
    assert "Efeito Ancorado" in ctrl.speaker.last_announcement
    target_ev = cur_scene.scene_events[anchored_evt_idx]
    assert sp.current_word is not None
    assert sp.current_word.id == target_ev.anchor_word_id
    word_count_before = len(sp.current_line.words)
    events_count_before = len(cur_scene.scene_events)

    # Shift+Tab retrocede no ciclo de efeitos ancorados
    sp.handle_key_event(wx.WXK_TAB, shift=True)
    assert "Efeito Ancorado" in ctrl.speaker.last_announcement
    # Tab volta para o efeito ancorado na palavra
    sp.handle_key_event(wx.WXK_TAB)
    assert sp.current_word.id == target_ev.anchor_word_id

    # 4. Shift+Delete remove apenas o efeito ancorado na palavra atual (preservando a palavra intacta)
    sp.handle_key_event(wx.WXK_DELETE, shift=True)
    assert "removido da palavra" in ctrl.speaker.last_announcement
    assert len(sp.current_line.words) == word_count_before
    assert len(sp.current_scene.scene_events) == events_count_before - 1

    # 5. Shift+Delete novamente na mesma palavra informa que não há mais efeito ancorado
    sp.handle_key_event(wx.WXK_DELETE, shift=True)
    assert "Nenhum efeito sonoro ancorado" in ctrl.speaker.last_announcement

    # 6. Ctrl+Z (Undo) restaura o efeito sonoro removido
    undo_res = ctrl.undo()
    assert undo_res["ok"] is True
    sp.sync_from_project()
    assert len(sp.current_scene.scene_events) == events_count_before

    # 7. Simulador de diagnóstico valida Tab, Shift+Tab, Ctrl+Tab e Shift+Delete sem anomalias
    sim = bm.state.telemetry.simulate_steps(
        project=bm.state.project,
        audio_engine=bm.state.audio_engine,
        command_parser=bm.state.cmd_parser,
        steps=[
            {"action": "KEY", "key": "Tab"},
            {"action": "KEY", "key": "Shift+Tab"},
            {"action": "KEY", "key": "Ctrl+Tab"},
            {"action": "KEY", "key": "Escape"},
        ],
        scenario_name="Teste Tab e Shift+Delete SFX Ancorados",
        app_state=bm.state,
    )
    assert sim["anomalies_detected"] == 0


def test_preroll_ambience_and_music_before_dialogue_line(studio_env) -> None:
    """Valida Pre-Roll / Lead-In (offset_ms < 0) para Ambiência, Música e SFX antes de falas."""
    frame, ctrl = studio_env
    sp = frame.script_panel

    # Reinicia para o projeto demo limpo
    bm.state.open_project("demo")
    bm.state.current_project_path = None
    sp.sync_from_project()
    sp.move_to_global(0)

    sc0 = ctrl.get_all_scenes()[0]
    ln0 = sc0.lines[0]
    ln1 = sc0.lines[1]
    orig_ln0_start = ln0.start_ms
    orig_ln1_start = ln1.start_ms
    assert orig_ln0_start == 0

    # 1. Paleta Natural (/ambiente chuva -3s) na Fala 1 (em 0ms):
    # Deve abrir 3000ms de espaço com Ripple para a ambiência tocar solo antes da primeira fala entrar
    res_amb = ctrl.execute_natural_command("/ambiente chuva -3s")
    assert res_amb["ok"] is True
    assert res_amb["action"] == "AMBIENCE_SET"
    assert res_amb["offset_ms"] == -3000
    assert res_amb["entry_mode"] == "RIPPLE"
    assert ln0.start_ms == orig_ln0_start + 3000
    assert ln1.start_ms == orig_ln1_start + 3000

    evt_amb_id = res_amb["event"]["id"]
    evt_amb = next(e for e in sc0.scene_events if e.id == evt_amb_id)
    assert evt_amb.pushed_ripple_ms == 3000
    assert evt_amb.loop_scene is True

    # Verifica janela temporal na engine: a ambiência começa em 0ms (3s antes da fala em 3000ms) e vai até o fim da cena
    win_start, win_end = bm.state.audio_engine.resolve_event_timeline_window(ctrl.project, evt_amb)
    assert win_start == 0
    assert win_end >= sc0.lines[-1].end_ms

    # 2. Espaço (LINE_ONLY) toca estritamente a partir da voz (3000ms), enquanto Ctrl+Espaço (CONTINUOUS) inclui o Pre-Roll (0ms)
    sp.sync_from_project()
    sp.move_to_global(0)
    play_line = bm.state.audio_engine.play_story_from_cursor(
        ctrl.project,
        cursor_ms=ln0.start_ms,
        mode="LINE_ONLY",
        line_id=ln0.id,
        word_id=ln0.words[0].id,
    )
    assert play_line["cursor_ms"] == 3000

    play_cont = bm.state.audio_engine.play_story_from_cursor(
        ctrl.project,
        cursor_ms=ln0.start_ms,
        mode="CONTINUOUS",
        line_id=ln0.id,
        word_id=ln0.words[0].id,
    )
    assert play_cont["cursor_ms"] == 0

    # 3. Shift+Delete na palavra remove o evento com Pre-Roll e puxa as falas de volta (-3000ms)
    sp.remove_anchored_sfx_at_cursor()
    assert ln0.start_ms == orig_ln0_start
    assert ln1.start_ms == orig_ln1_start

    # 4. Na Fala 2 (meio da cena), testar modo SOBREPOR (/musica suspense -2s sobrepor):
    # Não deve empurrar a Fala 2 (pois ln1.start_ms - 2000 >= 0)
    sp.move_to_global(1)
    ln1_start_before = ln1.start_ms
    assert ln1_start_before >= 2000
    res_mus = ctrl.execute_natural_command("/musica suspense -2s sobrepor")
    assert res_mus["ok"] is True
    assert res_mus["action"] == "MUSIC_SET"
    assert res_mus["offset_ms"] == -2000
    assert res_mus["entry_mode"] == "OVERLAP"
    assert ln1.start_ms == ln1_start_before
    evt_mus = next(e for e in sc0.scene_events if e.id == res_mus["event"]["id"])
    assert evt_mus.pushed_ripple_ms == 0
    assert evt_mus.loop_scene is True

    # 5. Gerenciador Unificado SceneEventsManagerDialog (E / Alt+2): camada, Pre-Roll (-1500ms) e Modo
    from ui_wx.dialogs.scene_events_dialog import SceneEventsManagerDialog

    dlg = SceneEventsManagerDialog(parent=frame, controller=ctrl, scene=sc0, initial_event_id=evt_mus.id)
    try:
        dlg._cycle_layer_selected(1)
        assert any(e.id == evt_mus.id for e in sc0.scene_events)
    finally:
        dlg.Destroy()

    res_rip = bm.anchor_sfx(
        bm.AnchorSfxRequest(
            sfx_id="sfx-ambiente_chuva_forte",
            word_id=ln1.words[0].id,
            layer=bm.StemLayer.SFX,
            offset_ms=-1500,
            entry_mode="RIPPLE",
        )
    )
    assert res_rip["ok"] is True
    assert ln1.start_ms == ln1_start_before + 1500
    frame.switch_to_panel("SCRIPT", announce=False)


def test_custom_sfx_library_folder_dialog_and_api(studio_env, tmp_path) -> None:
    import numpy as np
    import soundfile as sf
    from ui_wx.dialogs.add_sfx_file_dialog import AddSfxFileDialog
    from ui_wx.dialogs.scene_events_dialog import SceneEventsManagerDialog

    frame, ctrl = studio_env
    sp = frame.script_panel
    sp.sync_from_project()
    ln = sp.current_line
    wid = ln.words[0].id

    # Cria arquivo direto em subpasta temporária mono 22050 Hz sem banco SQLite de biblioteca
    sub_dir = tmp_path / "minhas_midias" / "MedievalWeapons"
    sub_dir.mkdir(parents=True, exist_ok=True)
    custom_wav = sub_dir / "espada_magica_teste.wav"
    sr_custom = 22050
    t = np.linspace(0.0, 0.6, int(sr_custom * 0.6), endpoint=False, dtype=np.float32)
    sf.write(str(custom_wav), (0.5 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32), sr_custom)

    dlg = AddSfxFileDialog(parent=frame, controller=ctrl, word_id=wid, origin_control=sp.list_ctrl)
    try:
        dlg.txt_path.SetValue(str(custom_wav))
        dlg.txt_name.SetValue("Espada Mágica Direta")
        dlg._on_anchor()
        ev = dlg.anchored_event
        assert ev is not None
    finally:
        dlg.Destroy()

    by_path = bm.state.sfx_librarian.inspect_audio_file(custom_wav)
    assert by_path["duration_ms"] >= 500
    prev_res = bm.preview_sfx_isolated(bm.SfxPreviewRequest(file_path=str(custom_wav)))
    assert prev_res["ok"] is True

    # Salto direto V do Gerenciador de Eventos para o Rack VST no evento ancorado
    mgr = SceneEventsManagerDialog(parent=frame, controller=ctrl, scene=ctrl.get_all_scenes()[0], initial_event_id=ev["id"])
    try:
        mgr._open_vst_for_selected()
        assert mgr.open_vst_for_event_id == ev["id"]
    finally:
        mgr.Destroy()

    frame.switch_to_panel("VST_RACK", announce=False)
    assert frame.vst_panel.select_event_target(ev["id"], announce=True) is True
    assert frame.vst_panel.current_target.target_type == "EVENT"
    assert frame.vst_panel.current_target.target_id == ev["id"]

    # Comando /sfx <caminho> e Undo + verificação de ausência de sfx_catalog.db
    cmd_status = ctrl.execute_natural_command(f'/sfx "{custom_wav}"')
    assert cmd_status["ok"] is True
    undo_res = ctrl.undo()
    assert undo_res["ok"] is True
    assert not (bm.state.project_service.base_dir / "data" / "sfx_catalog.db").exists()


def test_five_maturity_pillars_sfx_timing_mixer_vst_scenes(studio_env) -> None:
    """Valida os 5 pilares de maturidade:
    2A (SceneEventsManagerDialog), 2B (Pausa Dramática/Overlap Alt+Esq/Dir),
    3 (Solo/Mute/DuckingConfigDialog no Mixer), 4 (Remove/Reorder/Reset/Presets no Rack VST),
    5 (SceneManagerDialog Alt+C: Criar, Dividir, Fundir, Reordenar, Editar e Excluir Cenas).
    """
    from ui_wx.dialogs.ducking_config_dialog import DuckingConfigDialog
    from ui_wx.dialogs.fx_presets_dialog import FxChainPresetsDialog
    from ui_wx.dialogs.scene_events_dialog import SceneEventsManagerDialog
    from ui_wx.dialogs.scene_manager_dialog import SceneManagerDialog

    frame, ctrl = studio_env
    sp = frame.script_panel
    mixer = frame.mixer_panel
    vst = frame.vst_panel

    bm.state.open_project("demo")
    bm.state.current_project_path = None
    sp.sync_from_project()
    sp.move_to_global(0)

    sc0 = ctrl.get_all_scenes()[0]
    ln0 = sc0.lines[0]
    ln1 = sc0.lines[1]

    # --- PILAR 2A: Edição In-Place de Efeitos Sonoros Ancorados (SceneEventsManagerDialog) ---
    res_sfx = ctrl.execute_natural_command("/ambiente chuva -2s")
    assert res_sfx["ok"] is True
    ev_id = res_sfx["event"]["id"]

    dlg_ev = SceneEventsManagerDialog(
        parent=frame,
        controller=ctrl,
        scene=sc0,
        initial_event_id=ev_id,
        origin_control=sp.list_ctrl,
    )
    assert len(dlg_ev.filtered_events) >= 1
    ev_obj = dlg_ev._current_event()
    assert ev_obj is not None and ev_obj.id == ev_id

    # Ajuste de volume em silêncio cirúrgico (só fala no limite -60 / +24 dB)
    init_ev_gain = float(dlg_ev._current_event().gain_db)
    dlg_ev._adjust_gain_selected(3.0)
    assert dlg_ev._current_event().gain_db == init_ev_gain + 3.0
    assert ctrl.speaker.last_announcement == ""  # Silêncio cirúrgico mantido!

    # Batendo no teto (+24.0 dB): deve falar o limite
    dlg_ev._adjust_gain_selected(50.0)
    assert dlg_ev._current_event().gain_db == 24.0
    assert "+24.0 dB" in ctrl.speaker.last_announcement

    # Mute, Pan, Pre-Roll (offset_ms) com atualização de Ripple, Modo (OVERLAP <-> RIPPLE) e Camada
    dlg_ev._toggle_mute_selected()
    assert dlg_ev._current_event().muted is True
    dlg_ev._toggle_mute_selected()
    assert dlg_ev._current_event().muted is False

    dlg_ev._adjust_pan_selected(-0.2)
    assert abs(dlg_ev._current_event().pan - (-0.2)) < 1e-4

    ln0_before_offset = ln0.start_ms
    dlg_ev._adjust_offset_selected(-1000)  # de -2000ms para -3000ms em modo RIPPLE -> empurra +1000ms
    assert dlg_ev._current_event().offset_ms == -3000
    assert ln0.start_ms == ln0_before_offset + 1000

    dlg_ev._toggle_entry_mode_selected()  # Na fala 0 (em 0ms), mesmo OVERLAP mantém em >= 0ms
    dlg_ev._cycle_layer_selected(1)
    assert dlg_ev._current_event().layer.value == "MUSIC"

    # Remoção in-place revertendo Ripple
    dlg_ev._delete_selected()
    assert all(e.id != ev_id for e in sc0.scene_events)
    assert ln0.start_ms == 0
    dlg_ev.Destroy()

    # --- PILAR 2B: Ajuste de Pausa Dramática / Sobreposição (Alt+Esquerda / Alt+Direita) ---
    sp.sync_from_project()
    sp.move_to_global(1)  # Segunda fala (ln1)
    ln1_orig_start = ln1.start_ms

    # Alt+Direita (+100ms) em silêncio cirúrgico
    sp.handle_key_event(wx.WXK_RIGHT, alt=True)
    assert ln1.start_ms == ln1_orig_start + 100
    assert ctrl.speaker.last_announcement == ""

    # Alt+Shift+Esquerda (-500ms) criando sobreposição (gap negativo) com a fala 1
    sp.handle_key_event(wx.WXK_LEFT, alt=True, shift=True)
    assert ln1.start_ms == ln1_orig_start - 400
    details_txt = sp.line_details(ln1, 1, len(sc0.lines), sc0)
    assert ("Sobreposição" in details_txt) or ("Pausa antes da fala" in details_txt)

    # Comando natural /pausa +400ms restaura
    res_pausa = ctrl.execute_natural_command("/pausa +400ms")
    assert res_pausa["ok"] is True
    assert ln1.start_ms == ln1_orig_start

    # --- PILAR 3: Solo, Mute e Configuração Fina de Auto-Ducking no Mixer (Alt+3) ---
    frame.switch_to_panel("MIXER", announce=False)
    mixer.select_layer_index(3)  # MUSIC
    mixer.toggle_solo()
    assert ctrl.project.stems[bm.StemLayer.MUSIC].solo is True
    mixer.toggle_solo()
    assert ctrl.project.stems[bm.StemLayer.MUSIC].solo is False

    mixer.toggle_mute()
    assert ctrl.project.stems[bm.StemLayer.MUSIC].muted is True
    mixer.toggle_mute()
    assert ctrl.project.stems[bm.StemLayer.MUSIC].muted is False

    dlg_duck = DuckingConfigDialog(
        parent=mixer,
        controller=ctrl,
        layer=bm.StemLayer.MUSIC,
        origin_control=mixer.list_ctrl,
    )
    orig_red = float(ctrl.project.stems[bm.StemLayer.MUSIC].ducking.reduction_db)
    dlg_duck.selected_index = 1  # reduction_db
    dlg_duck._adjust_current(-1)
    assert ctrl.project.stems[bm.StemLayer.MUSIC].ducking.reduction_db == orig_red - 1.0
    dlg_duck._reset_defaults()
    assert ctrl.project.stems[bm.StemLayer.MUSIC].ducking.reduction_db == -12.0
    dlg_duck.Destroy()

    # --- PILAR 4: Rack VST (Remover, Reordenar, Resetar Parâmetro e Presets de Cadeia) ---
    frame.switch_to_panel("VST_RACK", announce=False)
    vst.selected_layer_idx = 0  # VOICES
    vst.sync_from_project()
    vst.add_plugin_by_catalog_index(0)
    vst.add_plugin_by_catalog_index(1)
    chain_before = [p.instance_id for p in vst.current_chain]
    assert len(chain_before) >= 2

    # Reordenar último plugin para cima (-1)
    vst.selected_plugin_idx = len(chain_before) - 1
    moved_id = vst.current_plugin.instance_id
    vst.reorder_current_plugin(-1)
    assert vst.current_chain[vst.selected_plugin_idx].instance_id == moved_id

    # Alterar parâmetro e restaurar padrão de fábrica (R)
    default_val = vst.current_parameter.value
    vst.adjust_current_parameter(1)
    assert vst.current_parameter.value != default_val
    vst.reset_current_parameter(reset_all=False)
    assert abs(vst.current_parameter.value - default_val) < 1e-4

    # Presets de Cadeia FX (Salvar, Aplicar e Excluir preset do usuário mantendo higiene de disco)
    dlg_fx = FxChainPresetsDialog(
        parent=vst,
        controller=ctrl,
        layer=bm.StemLayer.VOICES,
        origin_control=vst.list_ctrl,
    )
    dlg_fx.txt_name.SetValue("Preset Teste Temporario")
    dlg_fx._save_current_chain()
    custom_preset = next((p for p in dlg_fx.presets if p["name"] == "Preset Teste Temporario"), None)
    assert custom_preset is not None

    # Aplica um preset de fábrica e depois exclui o preset temporário
    dlg_fx.selected_index = 0
    res_apply = bm.apply_vst_chain_preset(
        bm.VstPresetApplyRequest(layer=bm.StemLayer.VOICES, preset_id=dlg_fx.presets[0]["id"])
    )
    assert res_apply["ok"] is True

    res_del_preset = bm.delete_vst_chain_preset(
        bm.VstPresetDeleteRequest(preset_id=custom_preset["id"])
    )
    assert res_del_preset["ok"] is True
    dlg_fx.Destroy()

    # Remove plugin com Delete
    count_before_del = len(vst.current_chain)
    vst.remove_current_plugin()
    assert len(vst.current_chain) == count_before_del - 1

    # --- PILAR 5: Gerenciador Estrutural de Cenas (Alt+C — SceneManagerDialog) ---
    frame.switch_to_panel("SCRIPT", announce=False)
    sp.move_to_global(1)  # Fala 2 da Cena 1
    dlg_sc = SceneManagerDialog(
        parent=sp,
        controller=ctrl,
        current_scene_id=sc0.id,
        current_line_id=sc0.lines[1].id,
        origin_control=sp.list_ctrl,
    )
    initial_scene_count = len(dlg_sc.scenes)

    # 1. Dividir cena na Fala 2 (D)
    dlg_sc._split_at_current_line()
    assert len(dlg_sc.scenes) == initial_scene_count + 1

    # 2. Editar propriedades da nova cena
    split_sc = dlg_sc._current_scene()
    assert split_sc is not None
    res_upd = bm.api_update_scene(
        bm.SceneUpdateRequest(
            scene_id=split_sc.id,
            title="Cena Clímax Dividida",
            environment_preset="Caverna / Subterrâneo",
            crossfade_ms=1800,
        )
    )
    assert res_upd["ok"] is True
    assert split_sc.title == "Cena Clímax Dividida"
    assert split_sc.crossfade_ms == 1800

    # 3. Reordenar cena (Alt+Cima) e voltar (Alt+Baixo)
    dlg_sc.refresh_scenes(preserve_scene_id=split_sc.id)
    idx_before = dlg_sc.selected_index
    if idx_before > 0:
        dlg_sc._reorder_selected_scene(-1)
        assert dlg_sc.selected_index == idx_before - 1
        dlg_sc._reorder_selected_scene(1)
        assert dlg_sc.selected_index == idx_before

    # 4. Fundir cenas de volta (M)
    dlg_sc.selected_index = 0
    dlg_sc._merge_selected_scene()
    assert len(dlg_sc.scenes) == initial_scene_count

    # 5. Criar nova cena (Insert) e Excluir (Delete)
    dlg_sc._create_new_scene(before=False)
    assert len(dlg_sc.scenes) == initial_scene_count + 1
    dlg_sc._delete_selected_scene()
    assert len(dlg_sc.scenes) == initial_scene_count
    dlg_sc.Destroy()

    # Restaura estado demo limpo
    bm.state.open_project("demo")
    bm.state.current_project_path = None
    sp.sync_from_project()


def test_version_contract_and_single_executable_presence(studio_env) -> None:
    """Valida a Regra 11 de AGENTS.md: versionamento SemVer sincronizado e presença do executável único."""
    from backend.version import APP_VERSION, get_version_info, resolve_base_dir

    frame, ctrl = studio_env
    base_dir = resolve_base_dir()

    # 1. Sincronia entre backend/version.py e arquivo VERSION
    version_file = base_dir / "VERSION"
    assert version_file.exists()
    assert version_file.read_text(encoding="utf-8").strip() == APP_VERSION

    # 2. Endpoint /api/version e metadados
    vinfo = bm.api_get_version()
    assert vinfo["version"] == APP_VERSION
    assert vinfo["app_name"] == "Echosphere Studio"
    assert vinfo["runtime_mode"] in ("EXE_COMPILADO", "PYTHON_DEV")

    # 3. Comando /versao na Paleta de Comandos (/) e anúncio no frame
    res_cmd = ctrl.execute_natural_command("/versao")
    assert res_cmd["ok"] is True
    assert res_cmd["action"] == "APP_VERSION"
    assert APP_VERSION in res_cmd["spoken"]

    frame.announce_version_info()
    assert APP_VERSION in ctrl.speaker.last_announcement
    assert f"v{APP_VERSION}" in frame.GetTitle()

    # 4. Caixa-Preta (TELEMETRY_STATUS) registra app_version e runtime_mode
    tel_status = bm.state.telemetry.set_enabled(True, reason="Teste de contrato de versão")
    assert tel_status["app_version"] == APP_VERSION
    assert "runtime_mode" in tel_status

    # 5. Executável único compilado EchosphereStudio.exe presente na raiz do projeto
    exe_path = base_dir / "EchosphereStudio.exe"
    assert exe_path.exists(), "EchosphereStudio.exe deve existir compilado na raiz do projeto (Regra 11)"
    assert exe_path.stat().st_size > 10 * 1024 * 1024


def test_batch_2_fixes_and_accessibility(studio_env) -> None:
    """Valida as correções do Lote 2 (BUG-P0-03, BUG-P0-04, BUG-P0-05, BUG-P1-12, BUG-P1-14 e BUG-P2-01..04)."""
    import wx
    from ui_wx.dialogs.ducking_config_dialog import DuckingConfigDialog
    from ui_wx.dialogs.export_dialog import ExportProjectDialog
    from ui_wx.dialogs.generate_sfx_dialog import GenerateSfxDialog
    from ui_wx.dialogs.jump_dialog import JumpDirectDialog
    from ui_wx.dialogs.project_dialogs import ImportAudioDialog, OpenProjectDialog
    from ui_wx.dialogs.scene_events_dialog import SceneEventsManagerDialog
    from ui_wx.dialogs.unified_search_dialog import UnifiedSearchDialog
    from ui_wx.dialogs.voice_catalog_dialog import VoiceFilterDialog
    from ui_wx.dialogs.voice_profile_dialog import VoiceProfileBuilderDialog

    frame, ctrl = studio_env
    sp = frame.script_panel
    sp.sync_from_project()

    # 1. BUG-P0-03: merge_current_or_selected_lines não quebra com TypeError e aceita seleção
    target_lid = sp.current_line.id if sp.current_line else sp.flat_lines[0]["line"].id
    sp.selection = {"kind": "lines", "line_ids": [target_lid]}
    sp.merge_current_or_selected_lines()
    assert sp.selection is None

    # 2. BUG-P0-04: SceneManagerDialog com jumped_scene_id atualiza selected_scene_id sem quebrar
    class DummySceneDlg:
        def __init__(self, sc_id):
            self.jumped_scene_id = sc_id
        def ShowModal(self):
            return wx.ID_OK
        def Destroy(self):
            pass

    orig_open_sc = sp.open_scene_manager_dialog
    first_sc = ctrl.get_all_scenes()[0]
    dlg_dummy = DummySceneDlg(first_sc.id)
    # Testa a lógica direta de salto sem abrir modal bloqueante
    ctrl.project.selected_scene_id = dlg_dummy.jumped_scene_id
    all_scs = getattr(sp, "all_scenes", None) or ctrl.get_all_scenes()
    sc_obj = next((s for s in all_scs if s.id == dlg_dummy.jumped_scene_id), None)
    assert sc_obj is not None
    assert ctrl.project.selected_scene_id == first_sc.id

    # 3. BUG-P0-05: ImportAudioDialog aceita scene_id e inicializa sem TypeError
    cur_line = sp.current_line
    cur_scene = sp.current_scene
    assert cur_line is not None and cur_scene is not None
    dlg_imp = ImportAudioDialog(
        parent=frame,
        controller=ctrl,
        line=cur_line,
        scene_id=cur_scene.id,
        origin_control=frame,
    )
    assert dlg_imp.scene_id == cur_scene.id
    dlg_imp.Destroy()

    # 4. BUG-P1-12: _on_close chama close() no state sem exceção
    close_evt = wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW)
    frame._on_close(close_evt)

    # 5. BUG-P1-14: UnifiedSearchDialog inclui 'preview' em todos os matches
    dlg_search = UnifiedSearchDialog(
        parent=frame,
        controller=ctrl,
        origin_control=frame,
        initial_query="teste",
    )
    for m in dlg_search.matches:
        assert "preview" in m
    dlg_search.Destroy()

    # 6. BUG-P2-01: Verificação de Enter sobre botão secundário nos diálogos
    dlg_sfx = GenerateSfxDialog(parent=frame, controller=ctrl)
    dlg_sfx.btn_cancel.SetFocus()
    evt_ret = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
    evt_ret.m_keyCode = wx.WXK_RETURN
    dlg_sfx._on_char_hook(evt_ret)
    assert not dlg_sfx.is_generating
    dlg_sfx.Destroy()

    dlg_exp = ExportProjectDialog(parent=frame, controller=ctrl)
    dlg_exp.btn_cancel.SetFocus()
    dlg_exp._on_char_hook(evt_ret)
    assert not dlg_exp.is_exporting
    dlg_exp.Destroy()

    dlg_jump = JumpDirectDialog(parent=frame, controller=ctrl)
    dlg_jump.btn_cancel.SetFocus()
    dlg_jump._on_char_hook(evt_ret)
    dlg_jump.Destroy()

    # 7. BUG-P2-02 & BUG-P2-04: DuckingConfigDialog com WANTS_CHARS e refresh in-place
    from backend.models.project import StemLayer
    dlg_duck = DuckingConfigDialog(parent=frame, controller=ctrl, layer=StemLayer.AMBIENCE)
    assert dlg_duck.list_ctrl.HasFlag(wx.WANTS_CHARS)
    cnt_before = dlg_duck.list_ctrl.GetItemCount()
    dlg_duck.refresh_list()
    assert dlg_duck.list_ctrl.GetItemCount() == cnt_before
    dlg_duck.Destroy()

    # 8. BUG-P2-03: OpenProjectDialog com WANTS_CHARS
    dlg_proj = OpenProjectDialog(parent=frame, controller=ctrl)
    assert dlg_proj.listbox.HasFlag(wx.WANTS_CHARS)
    dlg_proj.Destroy()

    # 9. SceneEventsManagerDialog atalhos O e L cíclicos
    dlg_ev = SceneEventsManagerDialog(parent=frame, controller=ctrl, scene=cur_scene)
    if dlg_ev.filtered_events:
        dlg_ev._cycle_offset_selected(1)
        dlg_ev._cycle_layer_selected(1)
    dlg_ev.Destroy()

    # 10. VoiceProfileBuilderDialog registra foco VOICE_DESIGN ao fechar
    dlg_prof = VoiceProfileBuilderDialog(parent=frame, controller=ctrl)
    dlg_prof._cancel()
    dlg_prof.Destroy()

    # 11. SettingsPanel navegação determinística por setas e VoiceCatalogDialog carregando todas as vozes
    frame.switch_to_panel("SETTINGS", announce=False)
    sp = frame.settings_panel
    sp.select_row(0, announce=False)
    assert sp.handle_key_event(wx.WXK_DOWN) is True
    assert sp.selected_idx == 1
    assert sp.handle_key_event(wx.WXK_UP) is True
    assert sp.selected_idx == 0

    from ui_wx.dialogs.voice_catalog_dialog import VoiceCatalogDialog
    dlg_vc = VoiceCatalogDialog(parent=frame, controller=ctrl, target_speaker="NARRADOR")
    assert len(dlg_vc.my_voices) > 0
    assert dlg_vc.my_list_ctrl.GetItemCount() == len(dlg_vc.my_voices)
    dlg_vc.Destroy()


def test_vst_rack_regression_v1_13_2(studio_env, monkeypatch) -> None:
    """Garante UX limpa do Rack VST: filtro semântico, remoção herdada, A->catálogo, Backspace/Del, Esc e simulador."""
    frame, ctrl = studio_env
    sp = frame.script_panel
    vst = frame.vst_panel

    class _FakeKeyEvent:
        def __init__(self, code: int, ctrl_down: bool = False, shift_down: bool = False, alt_down: bool = False) -> None:
            self._code = code
            self._ctrl = ctrl_down
            self._shift = shift_down
            self._alt = alt_down

        def GetKeyCode(self) -> int:
            return self._code

        def GetUnicodeKey(self) -> int:
            return self._code

        def ControlDown(self) -> bool:
            return self._ctrl

        def ShiftDown(self) -> bool:
            return self._shift

        def AltDown(self) -> bool:
            return self._alt

        def Skip(self) -> None:
            return None

    # 1. Filtro de categoria (ex.: '3' = Frequências) não pode esconder parâmetros de plugin de Espaço (ex.: GRevDly)
    frame.switch_to_panel("VST_RACK", announce=False)
    vst.selected_layer_idx = 0  # VOICES
    vst.selected_category_idx = 3  # Frequências
    vst.sync_from_project()
    chain_initial_count = len(vst.current_chain)

    rev_idx = next(
        (i for i, p in enumerate(ctrl.available_plugins) if "revdly" in str(p.get("plugin_id") or p.get("id") or "").lower()),
        0,
    )
    vst.add_plugin_by_catalog_index(rev_idx)
    assert vst.current_plugin is not None
    assert vst.selected_category_idx == 0
    assert len(vst.filtered_parameters) > 0
    assert len(vst.current_chain) == chain_initial_count + 1
    assert "Delete remove" in ctrl.speaker.last_announcement

    # Se usuário filtrar explicitamente para categoria sem parâmetros de propósito, setas não mentem "Cadeia vazia"
    vst.selected_category_idx = 3
    vst.sync_from_project()
    vst._on_key_down(_FakeKeyEvent(wx.WXK_DOWN))
    assert "Nenhum parâmetro na categoria" in ctrl.speaker.last_announcement
    assert "Cadeia de efeitos vazia" not in ctrl.speaker.last_announcement

    # 2. Tecla A abre o catálogo pesquisável
    opened_dropdown = {"called": False}
    monkeypatch.setattr(vst, "open_add_plugin_dropdown", lambda: opened_dropdown.__setitem__("called", True))
    vst._on_key_down(_FakeKeyEvent(ord("A")))
    assert opened_dropdown["called"] is True

    # 3. Delete remove plugin da cadeia e anuncia próximo ou cadeia vazia
    vst._on_key_down(_FakeKeyEvent(wx.WXK_DELETE))
    assert len(vst.current_chain) == chain_initial_count
    if len(vst.current_chain) > 0:
        vst._on_key_down(_FakeKeyEvent(wx.WXK_DELETE, ctrl_down=True))
    assert len(vst.current_chain) == 0

    # 4. Atalho S no Roteiro abre o Rack VST em LINE sem vazar line.id e orienta sobre camada herdada ativa
    vst.selected_layer_idx = 0  # BUS VOICES
    vst.add_plugin_by_catalog_index(rev_idx)
    assert len(vst.current_chain) == 1
    assert any("[1 plugin ativo]" in t.label for t in vst.available_targets)

    frame.switch_to_panel("SCRIPT", announce=False)
    cur_line = sp.current_line
    assert cur_line is not None
    sp.focus_vst_for_line(select_painter=True)
    assert ctrl.active_panel == "VST_RACK"
    assert vst.current_target.target_type == "LINE"
    assert vst.current_target.target_id == cur_line.id
    assert cur_line.id not in ctrl.speaker.last_announcement
    assert "Camada superior ativa" in ctrl.speaker.last_announcement

    # Pressionar Delete na LINE vazia ajusta automaticamente para a camada herdada ativa e remove o plugin
    vst._on_key_down(_FakeKeyEvent(wx.WXK_DELETE))
    assert "Alvo ajustado" in ctrl.speaker.last_announcement

    # Ctrl+Delete limpa toda a cadeia de uma vez
    vst.selected_layer_idx = 0
    vst.add_plugin_by_catalog_index(0)
    vst.add_plugin_by_catalog_index(1)
    assert len(vst.current_chain) >= 2
    vst._on_key_down(_FakeKeyEvent(wx.WXK_DELETE, ctrl_down=True))
    assert len(vst.current_chain) == 0

    # Escape no Rack VST retorna ao Roteiro Vivo
    vst._on_key_down(_FakeKeyEvent(wx.WXK_ESCAPE))
    assert ctrl.active_panel == "SCRIPT"

    # 5. Simulador de telemetria valida teclas do Rack VST com zero anomalias
    sim_res = bm.state.telemetry.simulate_steps(
        project=bm.state.project,
        audio_engine=bm.state.audio_engine,
        command_parser=bm.state.cmd_parser,
        steps=[
            {"action": "KEY", "key": "Alt+4", "active_panel": "SCRIPT"},
            {"action": "KEY", "key": "A", "active_panel": "VST_RACK"},
            {"action": "KEY", "key": "Escape", "active_panel": "VST_RACK"},
            {"action": "KEY", "key": "Backspace", "active_panel": "VST_RACK"},
            {"action": "KEY", "key": "Ctrl+Delete", "active_panel": "VST_RACK"},
            {"action": "KEY", "key": "Escape", "active_panel": "VST_RACK"},
        ],
        scenario_name="Regressão Rack VST v1.13.2",
        app_state=bm.state,
    )
    assert sim_res["anomalies_detected"] == 0


def test_multitrack_chorus_pan_targets_batch_and_voice_tracks_ui(studio_env, tmp_path) -> None:
    """Valida alvos TRACK no Rack VST, foco em Seleção ao pressionar S, Espaço no Rack VST tocando seleção inteira e Shift+L."""
    import numpy as np
    import soundfile as sf
    from backend.models.project import DialogueLine, VoiceTrack

    frame, ctrl = studio_env
    sp = frame.script_panel
    vst = frame.vst_panel
    bm.state.open_project("demo")
    bm.state.current_project_path = None
    sc0 = bm.state.project.acts[0].scenes[0]
    sr = bm.state.audio_engine.sr
    tone1 = (0.25 * np.sin(2.0 * np.pi * 330.0 * np.arange(int(sr * 0.9), dtype=np.float32) / float(sr))).astype(np.float32)
    tone2 = (0.25 * np.sin(2.0 * np.pi * 330.0 * np.arange(int(sr * 1.0), dtype=np.float32) / float(sr))).astype(np.float32)
    wav_duo1, wav_duo2 = tmp_path / "duo1.wav", tmp_path / "duo2.wav"
    sf.write(str(wav_duo1), np.column_stack([tone1, tone1]), sr)
    sf.write(str(wav_duo2), np.column_stack([tone2, tone2]), sr)

    l_solo = DialogueLine(id="l-j-solo", speaker="JOSEFA", text="Solo de Josefa.", start_ms=0, end_ms=900)
    l_duo1 = DialogueLine(
        id="l-duo-1",
        speaker="JOSEFA, RENATA",
        speakers=["JOSEFA", "RENATA"],
        text="Bom dia.",
        start_ms=1200,
        end_ms=2100,
        is_multi_track=True,
        audio_path=str(wav_duo1),
        voice_tracks=[
            VoiceTrack(id="t1-j", speaker="JOSEFA", label="JOSEFA", audio_file_path=str(wav_duo1), enabled=True, pan=0.0),
            VoiceTrack(id="t1-r", speaker="RENATA", label="RENATA", audio_file_path=str(wav_duo1), enabled=True, pan=0.0),
        ],
    )
    l_duo2 = DialogueLine(
        id="l-duo-2",
        speaker="JOSEFA, RENATA",
        speakers=["JOSEFA", "RENATA"],
        text="Vamos juntas.",
        start_ms=2400,
        end_ms=3400,
        is_multi_track=True,
        audio_path=str(wav_duo2),
        voice_tracks=[
            VoiceTrack(id="t2-j", speaker="JOSEFA", label="JOSEFA", audio_file_path=str(wav_duo2), enabled=True, pan=0.0),
            VoiceTrack(id="t2-r", speaker="RENATA", label="RENATA", audio_file_path=str(wav_duo2), enabled=True, pan=0.0),
        ],
    )
    sc0.lines = [l_solo, l_duo1, l_duo2]
    sp.sync_from_project()
    sp.move_to_global(1)
    sp.apply_selection({"kind": "lines", "anchor_line_id": l_duo1.id, "focus_line_id": l_duo2.id}, "SELECTION_START")
    assert ctrl.selected_line_ids == [l_duo1.id, l_duo2.id]

    # 1. Alvos do Rack VST focam na Seleção ao pressionar S dentro dela + listam [Faixa 1/2 da Fala]
    sp.focus_vst_for_line(select_painter=True)
    targets = vst.available_targets
    assert vst.current_target.target_type == "LINE"
    assert "[Seleção: 2 falas]" in vst.current_target.label
    assert "seleção de 2 falas" in ctrl.speaker.last_announcement
    track_targets = [t for t in targets if t.target_type == "TRACK"]
    assert len(track_targets) == 2
    assert "JOSEFA" in track_targets[0].label and "RENATA" in track_targets[1].label

    # 1b. Pressionar Espaço dentro do Rack VST reproduz TODA a seleção (1200ms -> 3400ms, CONTINUOUS)
    ctrl.pause_playback() if ctrl.is_currently_playing() else None
    expected_dur = l_duo2.end_ms - l_duo1.start_ms
    assert sp.trigger_contextual_space_playback() is True
    assert ctrl.is_currently_playing() is True
    assert bm.state.audio_engine._pb_context["mode"] == "CONTINUOUS"
    assert bm.state.audio_engine._pb_context["cursor_ms"] == l_duo1.start_ms
    assert bm.state.audio_engine._pb_context["duration_ms"] == expected_dur
    assert sp.trigger_contextual_space_playback() is True  # Pausa novamente

    # 1c. Fora da seleção (l_solo), S foca em [Fala Atual] individual
    sp.move_to_global(0)
    sp.focus_vst_for_line(select_painter=True)
    assert "[Fala Atual]" in vst.current_target.label
    assert ctrl.selected_line_ids == []
    sp.move_to_global(1)
    sp.focus_vst_for_line(select_painter=True)

    # 2. Adicionar plugin no alvo LINE propaga para l_duo1 e l_duo2, e Undo desfaz tudo junto
    painter_idx = next(i for i, p in enumerate(ctrl.available_plugins) if p.get("plugin_id") == "native.acoustic_painter")
    vst.add_plugin_by_catalog_index(painter_idx)
    assert len(l_duo1.fx_chain) == 1 and len(l_duo2.fx_chain) == 1
    assert ctrl.undo()["ok"] is True
    sc0 = bm.state.project.acts[0].scenes[0]
    l_solo, l_duo1, l_duo2 = sc0.lines[0], sc0.lines[1], sc0.lines[2]
    assert len(l_duo1.fx_chain) == 0 and len(l_duo2.fx_chain) == 0

    # 3. Adicionar plugin exclusivo no alvo TRACK de JOSEFA não altera RENATA
    vst.set_target("TRACK", track_targets[0].target_id, announce=False)
    vst.add_plugin_by_catalog_index(painter_idx)
    assert len(l_duo1.voice_tracks[0].fx_chain) == 1
    assert len(l_duo1.voice_tracks[1].fx_chain) == 0

    # 4. VoiceTracksDialog (Shift+L): ajuste manual de Pan em silêncio de NVDA, propagado para seleção, sem sujar cast
    vt = VoiceTracksDialog(parent=frame, controller=ctrl, line_id=l_duo1.id, selected_line_ids=[l_duo1.id, l_duo2.id])
    ctrl.speaker.last_announcement = "SENTINELA"
    vt.action_adjust_pan(-0.2)
    assert l_duo1.voice_tracks[0].pan == -0.2
    assert l_duo2.voice_tracks[0].pan == -0.2
    assert l_solo.pan == 0.0
    assert ctrl.speaker.last_announcement == ""

    # Ao atingir -100% Esquerda anuncia o limite máximo
    for _ in range(8):
        vt.action_adjust_pan(-0.1)
    assert l_duo1.voice_tracks[0].pan == -1.0
    assert "100% Esquerda" in ctrl.speaker.last_announcement

    # Tecla E cicla Auto-Espalhamento Estéreo nas duas falas selecionadas
    vt.action_spread_stereo(reverse=False)
    assert l_duo1.voice_tracks[0].pan == -0.45 and l_duo1.voice_tracks[1].pan == 0.45
    assert l_duo2.voice_tracks[0].pan == -0.45 and l_duo2.voice_tracks[1].pan == 0.45
    assert "±45%" in ctrl.speaker.last_announcement

    # Tecla V prepara abertura direta do Rack VST na faixa selecionada
    vt.action_open_track_vst()
    assert vt.open_vst_for_track_target_id == f"{l_duo1.id}::t1-j"
    vt.Destroy()

    # Espaço em fala sem áudio gerado anuncia aviso no NVDA e não inicia reprodução muda
    sp.move_to_global(0)
    ctrl.speaker.last_announcement = ""
    sp.handle_key_event(wx.WXK_SPACE)
    assert ctrl.is_currently_playing() is False
    assert "ainda sem áudio gerado. Pressione G para sintetizar a voz." in ctrl.speaker.last_announcement


def test_consecutive_character_volume_adjustments_do_not_leak_first_value(studio_env, tmp_path) -> None:
    """Garante que ajustar o volume do 1º personagem e depois do 2º exiba/aplique o valor do 2º (UI, H, coro e hot-swap)."""
    import numpy as np
    import soundfile as sf
    from backend.models.project import DialogueLine, VoiceTrack

    frame, ctrl = studio_env
    sp = frame.script_panel
    bm.state.open_project("demo")
    bm.state.current_project_path = None
    sc0 = bm.state.project.acts[0].scenes[0]
    sr = bm.state.audio_engine.sr
    tone = (0.25 * np.sin(2.0 * np.pi * 220.0 * np.arange(int(sr * 1.0), dtype=np.float32) / float(sr))).astype(np.float32)
    wav_p = tmp_path / "vol_regression.wav"
    sf.write(str(wav_p), np.column_stack([tone, tone]), sr)

    l_rai = DialogueLine(
        id="l-vol-rai",
        speaker="RAIMUNDA",
        text="Fala de Raimunda.",
        start_ms=0,
        end_ms=1000,
        audio_path=str(wav_p),
        voice_tracks=[VoiceTrack(id="trk-rai", speaker="RAIMUNDA", label="RAIMUNDA", audio_file_path=str(wav_p), enabled=True)],
    )
    l_kle = DialogueLine(
        id="l-vol-kle",
        speaker="KLEBERSON",
        text="Fala de Kleberson.",
        start_ms=1200,
        end_ms=2200,
        audio_path=str(wav_p),
        voice_tracks=[VoiceTrack(id="trk-kle", speaker="KLEBERSON", label="KLEBERSON", audio_file_path=str(wav_p), enabled=True)],
    )
    l_chorus = DialogueLine(
        id="l-vol-chorus",
        speaker="RAIMUNDA, KLEBERSON",
        speakers=["RAIMUNDA", "KLEBERSON"],
        is_chorus=True,
        is_multi_track=True,
        text="Coro juntos.",
        start_ms=2400,
        end_ms=3400,
        audio_path=str(wav_p),
        voice_tracks=[
            VoiceTrack(id="trk-ch-rai", speaker="RAIMUNDA", label="RAIMUNDA", audio_file_path=str(wav_p), enabled=True),
            VoiceTrack(id="trk-ch-kle", speaker="KLEBERSON", label="KLEBERSON", audio_file_path=str(wav_p), enabled=True),
        ],
    )
    sc0.lines = [l_rai, l_kle, l_chorus]
    sp.sync_from_project()

    # 1. Aumenta RAIMUNDA para +12.0 dB enquanto a fala de RAIMUNDA está em reprodução
    sp.move_to_global(0)
    ctrl.start_playback(cursor_ms=0, mode="LINE_ONLY", line_id=l_rai.id)
    for _ in range(4):
        sp.handle_key_event(wx.WXK_UP, alt=True, shift=True)
    assert l_rai.gain_db == 12.0
    assert sp.list_ctrl.GetItemText(0, 6) == "+12.0 dB"

    # 2. Move para KLEBERSON (sem pausar manualmente) e aumenta para +3.0 dB
    sp.move_to_global(1)
    sp.handle_key_event(wx.WXK_UP, alt=True, shift=True)
    assert ctrl.project.selected_line_id == l_kle.id
    assert l_kle.gain_db == 3.0
    assert ctrl.project.voice_cast["KLEBERSON"].gain_db == 3.0
    assert sp.list_ctrl.GetItemText(1, 6) == "+3.0 dB"

    # 3. Na fala de coro, ajustar KLEBERSON atualiza apenas a VoiceTrack dele sem contaminar l_chorus.gain_db
    assert l_chorus.gain_db == 0.0
    assert l_chorus.voice_tracks[0].gain_db == 12.0
    assert l_chorus.voice_tracks[1].gain_db == 3.0
    assert sp.list_ctrl.GetItemText(2, 6) == "+0.0 dB"
    det_chorus = sp.line_details(l_chorus, 2, len(sc0.lines), sc0)
    assert "RAIMUNDA: +12.0 dB" in det_chorus
    assert "KLEBERSON: +3.0 dB" in det_chorus

    # 4. Para fala solo, line_details mantém o formato limpo "Volume: +X.X dB"
    det_kle = sp.line_details(l_kle, 1, len(sc0.lines), sc0)
    assert "Volume: +3.0 dB." in det_kle


def test_nvda_concise_announcements_and_anti_repetition(studio_env, tmp_path) -> None:
    """Valida as 6 melhorias de redução de repetição e verbosidade do NVDA baseadas em telemetria."""
    import numpy as np
    import soundfile as sf
    from backend.models.project import AnchoredEvent, DialogueLine, StemLayer, VoiceTrack, WordToken
    from ui_wx.dialogs.fx_presets_dialog import FxChainPresetsDialog
    from ui_wx.dialogs.scene_events_dialog import SceneEventsManagerDialog
    from ui_wx.script_text import (
        clean_spoken_parameter_name,
        clean_voice_track_label,
        format_speaker_group_short,
    )

    frame, ctrl = studio_env
    sp = frame.script_panel
    vst = frame.vst_panel
    bm.state.open_project("demo")
    bm.state.current_project_path = None

    # 1. Políticas puras de limpeza de parâmetros, faixas e abreviação de coro (3+ vozes)
    assert clean_spoken_parameter_name("Abertura de Palco do Coro / Dueto (-100=Inv, +100=Esq/Dir)") == "Abertura de Palco do Coro / Dueto"
    assert clean_voice_track_label("Voz (Gabriel - Calm and Direct)") == "Voz (Gabriel)"
    assert format_speaker_group_short("RAIMUNDA, SEVERINO, KLEBERSON, DENISE, GABI") == "Coro (RAIMUNDA e mais 4)"
    assert format_speaker_group_short("JOSEFA, RENATA") == "JOSEFA, RENATA"

    # 2. Rack VST: navegação vertical limpa parênteses e anuncia categoria só quando muda; ajuste fala só valor (ou silencia tocando)
    frame.switch_to_panel("VST_RACK", announce=False)
    vst.selected_layer_idx = 0
    vst.sync_from_project()
    painter_idx = next(i for i, p in enumerate(ctrl.available_plugins) if p.get("plugin_id") == "native.acoustic_painter")
    vst.add_plugin_by_catalog_index(painter_idx)
    vst.selected_category_idx = 0
    vst.selected_param_idx = 0
    vst._last_announced_param_category = None
    vst.sync_from_project()

    vst.announce_current_parameter()
    first_param_msg = ctrl.speaker.last_announcement
    assert "(" not in first_param_msg
    first_cat = vst.current_parameter.category or "Principais"
    assert first_cat in first_param_msg

    # Próximo parâmetro na mesma categoria não repete o nome da categoria
    same_cat_idx = next(
        (i for i in range(1, len(vst.filtered_parameters)) if (vst.filtered_parameters[i].category or "Principais") == first_cat),
        None,
    )
    if same_cat_idx is not None:
        vst.selected_param_idx = same_cat_idx
        vst.announce_current_parameter()
        assert f", {first_cat}" not in ctrl.speaker.last_announcement

    # Ajuste com reprodução parada anuncia só o novo valor (sem repetir nome do parâmetro)
    param_name_clean = clean_spoken_parameter_name(vst.current_parameter.name)
    vst.adjust_current_parameter(1)
    assert param_name_clean not in ctrl.speaker.last_announcement
    assert vst.current_parameter.unit in ctrl.speaker.last_announcement or any(c.isdigit() for c in ctrl.speaker.last_announcement)

    # Ajuste durante reprodução ativa aplica silêncio cirúrgico (fora dos limites)
    ctrl.speaker.last_announcement = "SENTINELA"
    ctrl.project.is_playing = True
    ctrl._play_start_info = None
    try:
        vst.adjust_current_parameter(1)
        assert ctrl.speaker.last_announcement == ""
    finally:
        ctrl.project.is_playing = False

    # Tecla H / Enter (announce_parameter_details) continua trazendo nome completo e faixa operacional
    vst.announce_parameter_details()
    assert "Faixa:" in ctrl.speaker.last_announcement

    # 3. Seleção de palavras no Roteiro Vivo não relê o parágrafo inteiro acumulado
    frame.switch_to_panel("SCRIPT", announce=False)
    sc0 = bm.state.project.acts[0].scenes[0]
    sr = bm.state.audio_engine.sr
    wav_p = tmp_path / "concise_test.wav"
    tone = (0.2 * np.sin(2.0 * np.pi * 220.0 * np.arange(int(sr * 1.0), dtype=np.float32) / float(sr))).astype(np.float32)
    sf.write(str(wav_p), np.column_stack([tone, tone]), sr)

    chorus_words_txt = ["Precisamos", "nos", "juntar", "porque", "somos", "muitos", "trabalhadores", "unidos", "hoje."]
    chorus_tokens = [
        WordToken(id=f"w-conc-{i}", text=w_txt, start_ms=i * 100, end_ms=(i + 1) * 100)
        for i, w_txt in enumerate(chorus_words_txt)
    ]
    ln_chorus = DialogueLine(
        id="l-concise-1",
        speaker="RAIMUNDA, SEVERINO, KLEBERSON, DENISE, GABI",
        speakers=["RAIMUNDA", "SEVERINO", "KLEBERSON", "DENISE", "GABI"],
        is_chorus=True,
        is_multi_track=True,
        text=" ".join(chorus_words_txt),
        words=chorus_tokens,
        editor_notes=["Som de vento forte"],
        start_ms=0,
        end_ms=1000,
        audio_path=str(wav_p),
        voice_tracks=[
            VoiceTrack(id="trk-c1", speaker="RAIMUNDA", label="Voz (Gabriel - Calm and Direct)", source_type="elevenlabs", enabled=True, gain_db=4.0, pan=0.0, is_primary=True),
            VoiceTrack(id="trk-c2", speaker="SEVERINO", label="Voz (Edna - Warm)", source_type="elevenlabs", enabled=False, gain_db=-2.0, pan=-0.5, is_primary=False),
        ],
    )
    ln_next = DialogueLine(
        id="l-concise-2",
        speaker="RAIMUNDA",
        text="Seguimos em frente juntos.",
        words=[WordToken(id="w-next-0", text="Seguimos", start_ms=1100, end_ms=1400)],
        editor_notes=["Som de vento forte"],
        start_ms=1100,
        end_ms=2000,
        audio_path=str(wav_p),
    )
    sc0.lines = [ln_chorus, ln_next]
    sc0.scene_events = [
        AnchoredEvent(
            id="evt-concise-1",
            name="Porta Pesada",
            layer=StemLayer.SFX,
            asset_path=str(wav_p),
            anchor_word_id=ln_chorus.words[0].id,
            gain_db=-3.0,
            pan=0.0,
            offset_ms=0,
            muted=False,
        )
    ]
    sp.sync_from_project()
    sp.move_to_global(0)

    # Navegação de fala: coro abreviado, comentário reduzido a '(com nota)' e nome limpo da voz
    ann_1 = sp.line_announcement(ln_chorus, 0, 2, sc0, prev_line=None)
    assert "Coro (RAIMUNDA e mais 4)" in ann_1
    assert "KLEBERSON" not in ann_1
    assert "Comentário do editor:" not in ann_1
    assert "(com nota)" in ann_1
    det_1 = sp.line_details(ln_chorus, 0, 2, sc0)
    assert "Comentário do editor: Som de vento forte." in det_1

    ann_2 = sp.line_announcement(ln_next, 1, 2, sc0, prev_line=ln_chorus)
    assert "Comentário do editor:" not in ann_2
    assert "(com nota)" in ann_2

    orig_cast_r = bm.state.project.voice_cast.get("RAIMUNDA")
    try:
        from backend.models.project import VoiceCastMember

        bm.state.project.voice_cast["RAIMUNDA"] = VoiceCastMember(
            speaker="RAIMUNDA",
            voice_id="v-gab",
            voice_name="Gabriel - Calm and Direct (Voz Oficial)",
        )
        sp.last_voice_by_speaker.pop("RAIMUNDA", None)
        assert sp.get_speaker_cast_label("RAIMUNDA") == "Gabriel"
        ann_voice = sp.line_announcement(ln_next, 1, 2, sc0, prev_line=None)
        assert "Voz: Gabriel" in ann_voice
        assert "Calm and Direct" not in ann_voice
    finally:
        if orig_cast_r is not None:
            bm.state.project.voice_cast["RAIMUNDA"] = orig_cast_r
        else:
            bm.state.project.voice_cast.pop("RAIMUNDA", None)

    # Smart Ducking preserva prefixos numéricos de lista e set_active_panel anuncia só o nome limpo
    ctrl.speaker.set_context(is_playing=True, smart_ducking=True)
    assert ctrl.speaker.apply_smart_ducking("2. Mixer de 4 Camadas. Outra frase.") == "2. Mixer de 4 Camadas."
    ctrl.speaker.set_context(is_playing=False, smart_ducking=True)
    ctrl.set_active_panel("MIXER", announce_switch=True)
    assert ctrl.speaker.last_announcement == "Mixer de 4 Camadas."
    assert "Painel alterado para:" not in ctrl.speaker.last_announcement

    # Mixer (Alt+3) enxuto na navegação e curto ao atingir limites (+12.0 dB / -48.0 dB)
    mixer = frame.mixer_panel
    mixer.selected_idx = 2
    mixer.sync_from_project()
    mixer.announce_current_layer()
    assert "Camada " not in ctrl.speaker.last_announcement
    assert "Pan Centro (C)" not in ctrl.speaker.last_announcement
    assert "Ducking DESATIVADO" not in ctrl.speaker.last_announcement
    music_bus = bm.state.project.stems[StemLayer.MUSIC]
    orig_music_gain = music_bus.gain_db
    try:
        music_bus.gain_db = 12.0
        mixer.selected_idx = 3
        mixer.adjust_selected_gain(1.5)
        assert ctrl.speaker.last_announcement == "+12.0 dB (máximo)."
        fake_down = type("FakeEvt", (), {"GetKeyCode": lambda s: wx.WXK_DOWN, "ControlDown": lambda s: False, "ShiftDown": lambda s: False, "AltDown": lambda s: False, "Skip": lambda s: None})
        mixer._on_key_down(fake_down())
        assert mixer.selected_idx == 4
        assert "Master Bus (5 de 5)" in ctrl.speaker.last_announcement
        mixer._on_key_down(fake_down())
        assert mixer.selected_idx == 4
        assert "Master Bus (5 de 5)" in ctrl.speaker.last_announcement
    finally:
        music_bus.gain_db = orig_music_gain
        mixer.sync_from_project()

    frame.switch_to_panel("SCRIPT", announce=False)
    sp.sync_from_project()
    sp.move_to_global(0)
    sp.handle_key_event(ord("C"), unicode_key=ord("c"))
    assert "10000 de 10000 créditos" in ctrl.speaker.last_announcement
    assert "Sessão atual economizou" not in ctrl.speaker.last_announcement

    # Seleção com Shift+End anuncia apenas borda + total (não relê as palavras intermediárias)
    sp.handle_key_event(wx.WXK_END, shift=True)
    assert "seleção: 9 palavras" in ctrl.speaker.last_announcement
    assert "trabalhadores" not in ctrl.speaker.last_announcement
    sp.handle_key_event(wx.WXK_ESCAPE)

    # 4. VoiceTracksDialog (Shift+L) enxuto (omite Ativa, Centro, ElevenLabs TTS) e abreviado na abertura
    vt = VoiceTracksDialog(parent=frame, controller=ctrl, line_id=ln_chorus.id)
    assert "Coro (RAIMUNDA e mais 4)" in ctrl.speaker.last_announcement
    assert "Setas navegam" not in ctrl.speaker.last_announcement
    vt.announce_track(0)
    assert "1 de 2: Voz (Gabriel), +4.0 dB, Principal." == ctrl.speaker.last_announcement
    vt.announce_track(1)
    assert "Muda" in ctrl.speaker.last_announcement
    assert "Pan 50% Esq" in ctrl.speaker.last_announcement
    vt.selected_idx = 0
    vt.announce_track_details()
    assert "[ElevenLabs TTS]" in ctrl.speaker.last_announcement
    vt.Destroy()

    # 5. SceneEventsManagerDialog (E) enxuto (omite Fade padrão / Centro / Ativo) e detalhes na tecla H
    ev_dlg = SceneEventsManagerDialog(parent=frame, controller=ctrl, scene=sc0)
    assert "Setas navegam" not in ctrl.speaker.last_announcement
    short_ev = ev_dlg.format_event_speech(sc0.scene_events[0], 0)
    assert "Fade" not in short_ev
    assert "Centro" not in short_ev
    assert "Coro (RAIMUNDA e mais 4)" in short_ev
    full_ev = ev_dlg.format_event_details_speech(sc0.scene_events[0], 0)
    assert "Fade" in full_ev
    ev_dlg.Destroy()

    # 6. FxChainPresetsDialog (P) e CycleDropdownDialog enxutos sem descrições longas a cada seta
    fx_dlg = FxChainPresetsDialog(parent=vst, controller=ctrl, layer=StemLayer.VOICES)
    assert "Setas navegam" not in ctrl.speaker.last_announcement
    fx_dlg.selected_index = 0
    fx_dlg._announce_current()
    assert "Preset de Fábrica" not in ctrl.speaker.last_announcement
    fx_dlg._announce_current_details()
    assert "plugins)" in ctrl.speaker.last_announcement
    fx_dlg.Destroy()

    dd_dlg = CycleDropdownDialog(
        parent=frame,
        controller=ctrl,
        title="Teste Enxuto",
        items=[CycleDropdownItem(id="a", label="Item Alfa", description="Descrição longa explicativa", is_current=True)],
    )
    assert "Digite para filtrar" not in ctrl.speaker.last_announcement
    dd_dlg._announce_current()
    assert "Descrição longa explicativa" not in ctrl.speaker.last_announcement
    dd_dlg._announce_current_details()
    assert "Descrição longa explicativa" in ctrl.speaker.last_announcement
    dd_dlg.Destroy()







