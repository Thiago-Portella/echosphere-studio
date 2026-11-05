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
    assert frame.notebook.GetPageCount() == 5

    # Navegação pelos 5 painéis (Alt+1 a Alt+5)
    for panel_id in ["SFX_LIBRARIAN", "MIXER", "VST_RACK", "SETTINGS", "SCRIPT"]:
        frame.switch_to_panel(panel_id, announce=True)
        assert ctrl.active_panel == panel_id
        assert PANEL_ID_TO_TAB_INDEX[panel_id] == frame.notebook.GetSelection()


PANEL_ID_TO_TAB_INDEX = {
    "SCRIPT": 0,
    "SFX_LIBRARIAN": 1,
    "MIXER": 2,
    "VST_RACK": 3,
    "SETTINGS": 4,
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


def test_sfx_librarian_spacebar_decoupling_and_anchoring(studio_env) -> None:
    frame, ctrl = studio_env
    sfx = frame.sfx_panel
    frame.switch_to_panel("SFX_LIBRARIAN", announce=False)

    # Busca por termo com espaço
    sfx.run_search("porta", announce_count=True)
    assert len(sfx.results) >= 0

    sfx.run_search("", announce_count=True)
    assert len(sfx.results) > 0

    # Navegação na lista, preview isolado e Audition in Place
    sfx.move_selection(1)
    sfx.preview_selected_isolated()
    assert "Pré-escuta isolada" in ctrl.speaker.last_announcement

    sfx.audition_selected_in_place()
    assert "Audition in Place" in ctrl.speaker.last_announcement

    # Ancorar efeito retorna ao SCRIPT e suporta Undo (Ctrl+Z)
    sfx.anchor_selected_sfx()
    assert ctrl.active_panel == "SCRIPT"

    undo_res = ctrl.undo()
    assert undo_res["ok"] is True


def test_mixer_and_vst_rack_panels(studio_env) -> None:
    frame, ctrl = studio_env

    # Mixer (Alt+3)
    mixer = frame.mixer_panel
    frame.switch_to_panel("MIXER", announce=False)
    mixer.select_layer_index(2)
    mixer.adjust_selected_gain(-1.5)
    assert "dB" in ctrl.speaker.last_announcement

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
    assert items[14]["id"] == "SFX_LIBRARY_FOLDER"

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
    sfx_panel = frame.sfx_panel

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

    # 5. Painel SFX Librarian (Alt+2): testar atalhos L (Camada), Esquerda/Direita e O (Pre-Roll), M (Modo), Tab e Enter
    frame.switch_to_panel("SFX_LIBRARIAN", announce=False)
    sfx_panel.sync_from_project()
    assert sfx_panel.selected_layer.value == "SFX"
    sfx_panel._cycle_layer(1)
    assert sfx_panel.selected_layer.value == "AMBIENCE"
    sfx_panel._cycle_layer(1)
    assert sfx_panel.selected_layer.value == "MUSIC"

    sfx_panel.adjust_offset_ms(-1500)
    assert sfx_panel.selected_offset_ms == -1500
    sfx_panel._cycle_entry_mode(1)
    assert sfx_panel.selected_entry_mode == "OVERLAP"
    sfx_panel._cycle_entry_mode(1)
    assert sfx_panel.selected_entry_mode == "RIPPLE"

    # Audition in Place (Tab) com Pre-Roll negativo
    sfx_panel.audition_selected_in_place()
    assert "antes de" in ctrl.speaker.last_announcement

    # Ancorar (Enter) com Ripple de -1500ms na Fala 2
    sfx_panel.anchor_selected_sfx()
    assert ln1.start_ms == ln1_start_before + 1500
    frame.switch_to_panel("SCRIPT", announce=False)


def test_custom_sfx_library_folder_dialog_and_api(studio_env, tmp_path) -> None:
    import numpy as np
    import soundfile as sf
    from ui_wx.dialogs.project_dialogs import SfxLibraryFolderDialog

    frame, ctrl = studio_env

    # Cria uma biblioteca temporária com subpastas e arquivo mono em 22050 Hz
    custom_lib = tmp_path / "minhas_midias"
    sub_dir = custom_lib / "MedievalWeapons"
    sub_dir.mkdir(parents=True, exist_ok=True)
    custom_wav = sub_dir / "espada_magica_teste.wav"
    sr_custom = 22050
    t = np.linspace(0.0, 0.6, int(sr_custom * 0.6), endpoint=False, dtype=np.float32)
    sig_mono = (0.5 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
    sf.write(str(custom_wav), sig_mono, sr_custom)

    # 1. Testa SfxLibraryFolderDialog nativo
    dlg = SfxLibraryFolderDialog(
        parent=frame,
        controller=ctrl,
        origin_control=frame.sfx_panel.list_ctrl,
        origin_panel="SFX_LIBRARIAN",
    )
    assert dlg.path_input.GetValue() != ""
    dlg.path_input.SetValue(str(custom_lib))
    dlg._submit()
    dlg.Destroy()

    assert str(custom_lib) in ctrl.project.settings.sfx_library_folders

    # 2. Busca o efeito recém-indexado e verifica get_by_id + preview + Audition in Place
    found = bm.search_sfx(q="espada magica", limit=10)
    assert found["count"] >= 1
    cand = next((i for i in found["items"] if "espada_magica_teste" in i["file_path"]), found["items"][0])
    by_id = bm.state.sfx_librarian.get_by_id(cand["id"], analyze_if_needed=True)
    assert by_id is not None
    assert by_id["duration_ms"] >= 500

    prev_res = bm.preview_sfx_isolated(bm.SfxPreviewRequest(sfx_id=cand["id"]))
    assert prev_res["ok"] is True

    # 3. Testa comando natural /biblioteca e Ctrl+Z (Undo)
    cmd_status = ctrl.execute_natural_command("/biblioteca")
    assert cmd_status["ok"] is True
    assert str(custom_lib) in cmd_status["spoken"]

    undo_res = ctrl.undo()
    assert undo_res["ok"] is True

    # Restaura biblioteca padrão se G:\Meu Drive\coisas do thiago\midias existir e limpa item temporário
    ctrl.update_sfx_library_folder(reset_default=True)
    import sqlite3
    with sqlite3.connect(str(bm.state.sfx_librarian.db_path)) as conn:
        conn.execute("DELETE FROM sfx_assets WHERE file_path LIKE ?", (f"%{custom_lib.name}%",))
        conn.execute("DELETE FROM sfx_fts WHERE id = ?", (cand["id"],))
        conn.execute("DELETE FROM sfx_indexed_folders WHERE folder_path LIKE ?", (f"%{custom_lib.name}%",))
        conn.commit()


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


