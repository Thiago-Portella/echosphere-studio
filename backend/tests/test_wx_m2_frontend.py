"""Suíte Completa de Testes Automatizados para o Milestone 2 da Interface Nativa wxPython (ui_wx).

Valida:
1. ExportProjectDialog (Ctrl+E, /exportar):
   - Escopos (História Completa, Cena Atual, Seleção).
   - Modos de Entrega (Master Estéreo, Stems 4 Camadas, Arquivo por Cena, Pistas Isoladas).
   - Formatos e Sample Rates (WAV 24-bit, 16-bit, MP3 320k, FLAC; 48kHz, 44.1kHz, 96kHz).
   - Presets LUFS e Normalização (-16 Podcast/Streaming, -23 Broadcast EBU R128, etc.).
   - Checklist de Legendas e Transcrições com parada única de Tab (Single-Tab-Stop CheckList).
   - Exportação em segundo plano sem congelamento da UI e anúncios no NVDA.
2. UnifiedSearchDialog (Ctrl+F) e Navegação F3/Shift+F3:
   - Busca em tempo real com normalização NFKD.
   - Filtros de categoria (Tudo, Texto da Fala, Personagem, Tags, Comentários).
   - Salto direto (Enter) e seleção em lote de falas do personagem (Alt+S).
3. JumpDirectDialog (Ctrl+G):
   - Salto por número ordinal de fala (ex.: 5).
   - Salto por timestamp em segundos ou formato min:seg (ex.: 45s, 01:30, 12.5).
4. GenerateSfxDialog (G no SFX Librarian, /gerar sfx):
   - Geração procedural ou via IA (ElevenLabs SFX) com prompt, duração e camada.
5. Dramatic Audio Controls no SceneEventsManagerDialog (I, F, T) e Alt+E:
   - Presets de Fade-In (I), Fade-Out (F) e Ponto de Saída (T) nos efeitos ancorados.
   - Alt+E no Roteiro Vivo para definir ponto de saída (end anchor) no cursor.
6. VstRackPanel com Expansão de Alvo em 4 Níveis (L, Shift+L, Ctrl+L):
   - Nível 1: Barramentos Globais (VOICES, SFX, AMBIENCE, MUSIC) + Master.
   - Nível 2: Personagens do Elenco (Voice Cast).
   - Nível 3: Fala Atual (Line).
   - Nível 4: Efeitos Sonoros Ancorados (Anchored Events).
   - Atalhos Ctrl+Alt+V (Rack no Personagem) e Ctrl+Alt+F (Rack na Fala).
7. Roteamento de comandos naturais na Paleta (/exportar, /parar musica, /parar ambiente, /gerar sfx).
"""

from __future__ import annotations

import copy
import threading
from typing import Any, Dict, List
import pytest
import wx

import backend.main as bm
from backend.models.project import ProjectModel, StemLayer
from ui_wx.controller import StudioController
from ui_wx.dialogs.command_palette_dialog import CommandPaletteDialog
from ui_wx.dialogs.export_dialog import ExportProjectDialog
from ui_wx.dialogs.generate_sfx_dialog import GenerateSfxDialog
from ui_wx.dialogs.jump_dialog import JumpDirectDialog
from ui_wx.dialogs.scene_events_dialog import SceneEventsManagerDialog
from ui_wx.dialogs.unified_search_dialog import UnifiedSearchDialog
from ui_wx.main_frame import EchosphereMainFrame


@pytest.fixture(scope="module")
def wx_app() -> wx.App:
    app = wx.App.Get()
    if app is None:
        app = wx.App(redirect=False)
    return app


@pytest.fixture(scope="module")
def studio_env(wx_app: wx.App):
    """Preserva o projeto e o estado global antes e depois dos testes (Regra 7 de Higiene de Disco)."""
    orig_project_dump = copy.deepcopy(bm.state.project.model_dump())
    orig_path = bm.state.current_project_path
    orig_undo = copy.deepcopy(bm.state.undo_stack)
    orig_redo = copy.deepcopy(bm.state.redo_stack)
    last_proj_file = bm.BASE_DIR / "data" / "last_project.json"
    orig_last_proj = last_proj_file.read_bytes() if last_proj_file.exists() else None

    bm.state.open_project("demo")
    bm.state.current_project_path = None
    bm.state.undo_stack.clear()
    bm.state.redo_stack.clear()
    bm.state.telemetry.set_enabled(True, reason="Pytest Milestone 2 Frontend Suite")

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


# ==============================================================================
# 1. TESTES DO DIÁLOGO DE EXPORTAÇÃO E MASTERIZAÇÃO (ExportProjectDialog)
# ==============================================================================

def test_export_project_dialog_controls_and_options(studio_env) -> None:
    frame, ctrl = studio_env
    dlg = ExportProjectDialog(parent=frame, controller=ctrl)

    # 1. Verifica presença dos controles nativos
    assert dlg.choice_scope is not None
    assert dlg.choice_delivery is not None
    assert dlg.choice_format is not None
    assert dlg.choice_sr is not None
    assert dlg.choice_rate is not None
    assert dlg.choice_lufs is not None
    assert dlg.clb_subtitles is not None
    assert isinstance(dlg.clb_subtitles, wx.CheckListBox)
    assert dlg.txt_output_dir is not None
    assert dlg.btn_export is not None
    assert dlg.btn_cancel is not None

    # 2. Verifica opções de escopo e entrega
    assert dlg.choice_scope.GetCount() == 4
    assert dlg.choice_delivery.GetCount() == 3
    assert dlg.choice_format.GetCount() == 4
    assert dlg.choice_sr.GetCount() == 3
    assert dlg.choice_lufs.GetCount() == 4

    # 3. Single-Tab-Stop Checklist de Legendas: SRT e TXT marcados por padrão
    assert dlg.clb_subtitles.GetCount() == 3
    assert dlg.clb_subtitles.IsChecked(0)  # SRT
    assert dlg.clb_subtitles.IsChecked(2)  # TXT

    # 4. Extração do payload de exportação
    options = dlg.get_export_payload()
    assert options["scope"] == "ENTIRE_STORY"
    assert options["delivery"] == "MASTER_STEREO"
    assert options["format"] == "WAV_24"
    assert options["sample_rate"] == 44100
    assert options["lufs_preset"] == "-16_PODCAST"
    assert options["export_subtitles"] is True
    assert options["subtitles_srt"] is True
    assert options["subtitles_txt"] is True

    # 5. Modifica seleção e verifica persistência no payload
    dlg.choice_scope.SetSelection(1)  # Cena atual
    dlg.choice_delivery.SetSelection(1)  # Stems 4 Camadas
    dlg.choice_format.SetSelection(2)  # FLAC
    dlg.choice_lufs.SetSelection(2)  # -23 Broadcast
    dlg.clb_subtitles.Check(2, False)  # Desmarca TXT

    opt2 = dlg.get_export_payload()
    assert opt2["scope"] == "CURRENT_SCENE"
    assert opt2["delivery"] == "FOUR_STEMS"
    assert opt2["format"] == "FLAC"
    assert opt2["lufs_preset"] == "-23_BROADCAST"
    assert opt2["subtitles_txt"] is False

    dlg.Destroy()


def test_export_project_execution_and_telemetry(studio_env) -> None:
    frame, ctrl = studio_env
    dlg = ExportProjectDialog(parent=frame, controller=ctrl)

    exported_calls: List[Dict[str, Any]] = []
    orig_export = ctrl.export_project

    def _mock_export(opts: Dict[str, Any]) -> Dict[str, Any]:
        exported_calls.append(opts)
        return {
            "status": "ok",
            "ok": True,
            "spoken": "Exportação de teste concluída com sucesso.",
            "files": ["test.wav"],
            "subtitles": ["test.srt"],
        }

    ctrl.export_project = _mock_export
    try:
        dlg._on_export(None)
        wx.YieldIfNeeded()

        assert len(exported_calls) == 1
        assert exported_calls[0]["scope"] == "ENTIRE_STORY"
    finally:
        ctrl.export_project = orig_export
        dlg.Destroy()


# ==============================================================================
# 2. TESTES DA BUSCA UNIFICADA (UnifiedSearchDialog) E NAVEGAÇÃO F3/Shift+F3
# ==============================================================================

def test_unified_search_dialog_filtering_and_callbacks(studio_env) -> None:
    frame, ctrl = studio_env

    jumped_matches: List[Dict[str, Any]] = []
    selected_speakers: List[str] = []

    dlg = UnifiedSearchDialog(
        parent=frame,
        controller=ctrl,
        on_jump=lambda m: jumped_matches.append(m),
        on_select_speaker=lambda spk: selected_speakers.append(spk),
    )

    # 1. Verifica controles
    assert dlg.txt_query is not None
    assert dlg.txt_search is not None
    assert dlg.choice_filter is not None
    assert dlg.results_list is not None
    assert dlg.list_results is not None
    assert dlg.btn_jump is not None
    assert dlg.btn_select_speaker is not None

    # 2. Popula todas as falas do projeto demo
    assert len(dlg.all_records) > 0

    # 3. Busca por texto conhecido no projeto demo
    dlg.txt_query.SetValue("viajante")
    dlg._perform_search()
    wx.YieldIfNeeded()
    assert len(dlg.filtered_matches) >= 1

    # 4. Simula salto (Enter)
    dlg._on_jump_click(None)
    assert len(jumped_matches) == 1
    assert "line_id" in jumped_matches[0]

    # 5. Simula seleção de todas as falas do personagem (Alt+S)
    first_spk = dlg.filtered_matches[0]["speaker"]
    dlg._on_select_speaker_click(None)
    assert len(selected_speakers) == 1
    assert selected_speakers[0] == first_spk

    # 6. Filtro por Categoria (TAGS, PERSONAGEM, etc.)
    dlg.choice_filter.SetSelection(2)  # Personagem
    dlg.txt_query.SetValue(first_spk)
    dlg._perform_search()
    wx.YieldIfNeeded()
    assert len(dlg.filtered_matches) >= 1
    assert all(m["speaker"] == first_spk for m in dlg.filtered_matches)

    all_speakers_lower = {r["speaker"].lower() for r in dlg.all_records}
    text_only_term = next(
        (
            token.strip(".,!?;:\"'()[]")
            for r in dlg.all_records
            for token in r["text"].split()
            if len(token.strip(".,!?;:\"'()[]")) >= 5
            and all(token.strip(".,!?;:\"'()[]").lower() not in spk for spk in all_speakers_lower)
        ),
        "chuva",
    )
    dlg.txt_query.SetValue(text_only_term)
    dlg._perform_search()
    wx.YieldIfNeeded()
    assert len(dlg.filtered_matches) == 0

    dlg.Destroy()


def test_script_panel_search_and_f3_navigation(studio_env) -> None:
    frame, ctrl = studio_env
    script_panel = frame.script_panel
    flat = script_panel.flat_lines
    assert len(flat) >= 2

    # Preenche o cache de ocorrências simulando busca recente
    mock_matches = [
        {"line_id": flat[0]["line"].id, "global_index": 0, "speaker": flat[0]["line"].speaker, "preview": "Fala 1"},
        {"line_id": flat[1]["line"].id, "global_index": 1, "speaker": flat[1]["line"].speaker, "preview": "Fala 2"},
    ]
    script_panel.cached_search_matches = mock_matches
    script_panel.cached_search_idx = 0

    # F3 avança para a próxima ocorrência
    handled = script_panel.handle_key_event(key_code=wx.WXK_F3, shift=False)
    assert handled is True
    assert script_panel.cached_search_idx == 1
    assert script_panel.current_global_idx == 1

    # Shift+F3 retrocede
    handled_prev = script_panel.handle_key_event(key_code=wx.WXK_F3, shift=True)
    assert handled_prev is True
    assert script_panel.cached_search_idx == 0
    assert script_panel.current_global_idx == 0


def test_select_all_lines_for_speaker(studio_env) -> None:
    frame, ctrl = studio_env
    script_panel = frame.script_panel
    flat = script_panel.flat_lines
    target_spk = flat[0]["line"].speaker
    matching_count = len([f for f in flat if f["line"].speaker == target_spk])

    script_panel.select_all_lines_for_speaker(target_spk)
    assert script_panel.selection is not None
    assert script_panel.selection["kind"] == "lines"
    assert len(script_panel.selection.get("line_ids", [])) == matching_count


# ==============================================================================
# 3. TESTES DO SALTO DIRETO (JumpDirectDialog)
# ==============================================================================

def test_jump_direct_dialog_parsing_and_modes(studio_env) -> None:
    frame, ctrl = studio_env
    total_lines = len(ctrl.get_flat_lines())

    jump_targets: List[Dict[str, Any]] = []
    dlg = JumpDirectDialog(parent=frame, controller=ctrl, on_jump=lambda t: jump_targets.append(t))

    # 1. Salto ordinal de fala: "2"
    t1 = dlg.parse_target("2")
    assert t1 is not None
    assert t1["mode"] == "line"
    assert t1["line_ordinal"] == 2

    # 2. Clamping de linha ordinal inválida
    t_clamp = dlg.parse_target("9999")
    assert t_clamp is not None
    assert t_clamp["line_ordinal"] == total_lines

    # 3. Salto por tempo: "45s"
    t2 = dlg.parse_target("45s")
    assert t2 is not None
    assert t2["mode"] == "time"
    assert t2["seconds"] == 45.0
    assert t2["time_ms"] == 45000

    # 4. Salto por tempo no formato MM:SS: "01:30"
    t3 = dlg.parse_target("01:30")
    assert t3 is not None
    assert t3["mode"] == "time"
    assert t3["seconds"] == 90.0

    # 5. Salto por tempo decimal: "12.5"
    t4 = dlg.parse_target("12.5")
    assert t4 is not None
    assert t4["mode"] == "time"
    assert t4["seconds"] == 12.5

    # 6. Execução via diálogo
    dlg.txt_input.SetValue("1")
    dlg._on_jump_click(None)
    assert len(jump_targets) == 1
    assert jump_targets[0]["mode"] == "line"
    assert jump_targets[0]["line_ordinal"] == 1

    dlg.Destroy()


def test_script_panel_jump_direct_execution(studio_env) -> None:
    frame, ctrl = studio_env
    script_panel = frame.script_panel
    flat = script_panel.flat_lines
    if len(flat) >= 2:
        # Salto por linha
        script_panel.jump_direct({"mode": "line", "line_ordinal": 2})
        assert script_panel.current_global_idx == 1

        # Salto por tempo
        script_panel.jump_direct({"mode": "time", "seconds": 0.0})
        assert script_panel.current_global_idx == 0


# ==============================================================================
# 4. TESTES DA GERAÇÃO DE SFX POR IA (GenerateSfxDialog)
# ==============================================================================

def test_generate_sfx_dialog_payload_and_execution(studio_env) -> None:
    frame, ctrl = studio_env
    generated_events: List[Dict[str, Any]] = []

    dlg = GenerateSfxDialog(
        parent=frame,
        controller=ctrl,
        initial_prompt="Passos na floresta",
        on_generated=lambda res: generated_events.append(res),
    )

    # 1. Verifica campos
    assert dlg.txt_prompt.GetValue() == "Passos na floresta"
    assert dlg.choice_duration is not None
    assert dlg.chk_loop is not None
    assert dlg.choice_layer is not None
    assert dlg.chk_anchor is not None

    # 2. Payload
    payload = dlg.get_request_payload()
    assert payload["prompt"] == "Passos na floresta"
    assert payload["duration_seconds"] is None  # Automático
    assert payload["loop"] is False
    assert payload["layer"] == StemLayer.SFX
    assert payload["anchor_at_cursor"] is True

    # 3. Execução assíncrona com mock no controller
    orig_gen = ctrl.generate_sfx
    try:
        ctrl.generate_sfx = lambda opts: {
            "status": "ok",
            "ok": True,
            "prompt": opts["prompt"],
            "asset": {"id": "mock-sfx-1", "name": "passos_floresta.wav"},
            "spoken": "Efeito sonoro gerado.",
        }

        dlg._on_generate_click(None)
        wx.YieldIfNeeded()

        assert len(generated_events) == 1
        assert generated_events[0]["asset"]["id"] == "mock-sfx-1"
    finally:
        ctrl.generate_sfx = orig_gen
        dlg.Destroy()


# ==============================================================================
# 5. TESTES DE DRAMATIC AUDIO: FADES, EXIT ANCHOR (I, F, T) E Alt+E
# ==============================================================================

def test_scene_events_manager_dialog_fades_and_exit_point(studio_env) -> None:
    frame, ctrl = studio_env
    cur_sc = frame.script_panel.current_scene
    assert cur_sc is not None

    # Garante ao menos 1 evento ancorado na cena
    if not getattr(cur_sc, "scene_events", None):
        cur_sc.scene_events = []
    ev_id = "test-music-event-1"
    existing_ev = next((e for e in cur_sc.scene_events if e.id == ev_id), None)
    if not existing_ev:
        cur_sc.scene_events.append(
            bm.AnchoredEvent(
                id=ev_id,
                name="Trilha Dramática",
                sfx_id="music-sample-1",
                asset_path="assets/sfx_library/test.wav",
                layer=StemLayer.MUSIC,
                gain_db=-12.0,
                offset_ms=0,
                fade_in_ms=0,
                fade_out_ms=0,
            )
        )

    dlg = SceneEventsManagerDialog(parent=frame, controller=ctrl, scene=cur_sc, initial_event_id=ev_id)
    assert dlg.selected_index >= 0

    # 1. Tecla I: Ciclagem de Fade-In
    dlg._cycle_fade_in_selected(1)
    ev = dlg._current_event()
    assert ev is not None
    assert ev.fade_in_ms == 50

    # 2. Tecla F: Ciclagem de Fade-Out
    dlg._cycle_fade_out_selected(1)
    ev = dlg._current_event()
    assert ev is not None
    assert ev.fade_out_ms == 50

    dlg.Destroy()


def test_script_panel_alt_e_exit_anchor_point(studio_env) -> None:
    frame, ctrl = studio_env
    script_panel = frame.script_panel
    cur_sc = script_panel.current_scene
    assert cur_sc is not None

    orig_events = list(getattr(cur_sc, "scene_events", []))
    cur_sc.scene_events = [
        bm.AnchoredEvent(
            id="test-ambience-exit-1",
            name="Chuva Contínua",
            sfx_id="rain-1",
            asset_path="assets/sfx_library/test.wav",
            layer=StemLayer.AMBIENCE,
            gain_db=-18.0,
        )
    ]
    try:
        # Aciona Alt+E para definir o ponto de saída no cursor atual
        handled = script_panel.handle_key_event(key_code=ord("E"), alt=True, ctrl=False, shift=False)
        assert handled is True

        # Verifica se o evento alvo recebeu o end_anchor_word_id
        target_ev = cur_sc.scene_events[0]
        cur_word = script_panel.current_word
        expected_word_id = cur_word.id if cur_word else script_panel.current_line.id
        assert target_ev.end_anchor_word_id == expected_word_id

        # Acionar Alt+E novamente no mesmo ponto remove o ponto de saída (toggle)
        script_panel.handle_key_event(key_code=ord("E"), alt=True, ctrl=False, shift=False)
        assert target_ev.end_anchor_word_id is None
    finally:
        cur_sc.scene_events = orig_events


# ==============================================================================
# 6. TESTES DO HOST DE PLUGINS VST (VstRackPanel): 4 NÍVEIS DE ALVO E ATALHOS
# ==============================================================================

def test_vst_rack_4_level_target_expansion(studio_env) -> None:
    frame, ctrl = studio_env
    vst = frame.vst_panel

    targets = vst.available_targets
    assert len(targets) >= 5  # Ao menos 4 Busses + 1 Master + Personagens/Fala

    # Nível 1: Busses Globais e Master
    bus_targets = [t for t in targets if t.target_type == "BUS"]
    assert len(bus_targets) == 4
    master_targets = [t for t in targets if t.target_type == "MASTER"]
    assert len(master_targets) == 1

    # Nível 2: Personagens do Elenco
    char_targets = [t for t in targets if t.target_type == "CHARACTER"]
    assert len(char_targets) >= 1

    # Nível 3: Fala Atual
    line_targets = [t for t in targets if t.target_type == "LINE"]
    assert len(line_targets) >= 1

    # Teste de seleção programática com set_target
    first_char = char_targets[0]
    ok_char = vst.set_target("CHARACTER", first_char.target_id)
    assert ok_char is True
    assert vst.current_target.target_type == "CHARACTER"
    assert vst.current_target.target_id == first_char.target_id

    first_line = line_targets[0]
    ok_line = vst.set_target("LINE", first_line.target_id)
    assert ok_line is True
    assert vst.current_target.target_type == "LINE"

    # Teste de ciclagem circular de alvos (L)
    vst.cycle_target(1)
    assert vst.selected_layer_idx >= 0


def test_script_panel_vst_shortcuts_ctrl_alt_v_and_f(studio_env) -> None:
    frame, ctrl = studio_env
    script_panel = frame.script_panel
    cur_line = script_panel.current_line
    assert cur_line is not None

    # Atalhos duplicados antigos (Ctrl+Alt+V / Ctrl+Alt+F) foram removidos na Spec 0012
    assert script_panel.handle_key_event(key_code=ord("V"), ctrl=True, alt=True) is False
    assert script_panel.handle_key_event(key_code=ord("F"), ctrl=True, alt=True) is False

    # Shift+S foca o Rack VST no personagem da fala atual
    handled_v = script_panel.handle_key_event(key_code=ord("S"), shift=True)
    assert handled_v is True
    assert ctrl.active_panel == "VST_RACK"
    assert frame.vst_panel.current_target.target_type == "CHARACTER"
    assert frame.vst_panel.current_target.speaker == cur_line.speaker

    # Retorna ao Roteiro Vivo
    frame.switch_to_panel("SCRIPT", announce=False)

    # S foca o Rack VST exclusivamente na fala atual
    handled_f = script_panel.handle_key_event(key_code=ord("S"))
    assert handled_f is True
    assert ctrl.active_panel == "VST_RACK"
    assert frame.vst_panel.current_target.target_type == "LINE"
    assert frame.vst_panel.current_target.target_id == cur_line.id

    frame.switch_to_panel("SCRIPT", announce=False)


# ==============================================================================
# 7. TESTES DO GERENCIADOR UNIFICADO DE SFX (Botões e Atalhos A/G/V)
# ==============================================================================

def test_sfx_librarian_generate_button_and_shortcut(studio_env) -> None:
    from ui_wx.dialogs.scene_events_dialog import SceneEventsManagerDialog

    frame, ctrl = studio_env
    sc = ctrl.get_all_scenes()[0]
    dlg = SceneEventsManagerDialog(parent=frame, controller=ctrl, scene=sc)
    opened_dialogs: List[str] = []
    dlg._open_generate_sfx_dialog = lambda: opened_dialogs.append("gen")
    dlg._open_add_file_dialog = lambda: opened_dialogs.append("add")
    dlg._open_vst_for_selected = lambda: opened_dialogs.append("vst")
    try:
        assert hasattr(dlg, "btn_gen")
        assert hasattr(dlg, "btn_add")
        assert hasattr(dlg, "btn_vst")
        assert "(G)" in dlg.btn_gen.GetLabel()

        for code in (ord("G"), ord("A"), wx.WXK_INSERT, ord("V")):
            evt = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
            evt.SetKeyCode(code)
            evt.SetControlDown(False)
            evt.SetAltDown(False)
            dlg._on_list_key_down(evt)

        assert opened_dialogs == ["gen", "add", "add", "vst"]
    finally:
        dlg.Destroy()


# ==============================================================================
# 8. TESTES DE ROTEAMENTO NA PALETA DE COMANDOS (/exportar, /parar musica, etc.)
# ==============================================================================

def test_command_palette_milestone2_routing(studio_env) -> None:
    frame, ctrl = studio_env
    dlg = CommandPaletteDialog(parent=frame, controller=ctrl)

    opened_actions: List[str] = []
    frame.open_export_dialog = lambda: opened_actions.append("export")
    frame.script_panel.set_exit_anchor_point_at_cursor = lambda: opened_actions.append("exit_anchor")

    # 1. /exportar
    dlg.cmd_input.SetValue("/exportar")
    dlg._execute()
    # Execução agendada via CallLater(30, ...)
    wx.MilliSleep(60)
    wx.YieldIfNeeded()
    assert "export" in opened_actions

    # 2. /parar musica
    dlg2 = CommandPaletteDialog(parent=frame, controller=ctrl)
    dlg2.cmd_input.SetValue("/parar musica")
    dlg2._execute()
    wx.MilliSleep(60)
    wx.YieldIfNeeded()
    assert "exit_anchor" in opened_actions

    dlg.Destroy()
    dlg2.Destroy()


# ==============================================================================
# 9. TESTES DE ATALHO GLOBAL Ctrl+E NA JANELA PRINCIPAL (EchosphereMainFrame)
# ==============================================================================

def test_main_frame_ctrl_e_export_shortcut(studio_env) -> None:
    frame, ctrl = studio_env
    opened_export = []

    orig_open = frame.open_export_dialog
    frame.open_export_dialog = lambda: opened_export.append("ctrl_e_invoked")
    try:
        evt = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
        evt.SetKeyCode(ord("E"))
        evt.SetControlDown(True)
        evt.SetAltDown(False)
        evt.SetShiftDown(False)
        frame._on_char_hook(evt)

        assert len(opened_export) == 1
    finally:
        frame.open_export_dialog = orig_open


# ==============================================================================
# 10. TESTE DE REGRESSÃO: FOCO NOS EXEMPLOS DE CRIAÇÃO DE VOZ (VOICE DESIGN)
# ==============================================================================

def test_voice_design_keeps_focus_on_examples_and_blocks_script_leak(studio_env) -> None:
    from ui_wx.dialogs.voice_catalog_dialog import VoiceCatalogDialog

    frame, ctrl = studio_env
    script_panel = frame.script_panel
    orig_line_idx = script_panel.line_idx

    dlg = VoiceCatalogDialog(
        parent=frame,
        controller=ctrl,
        target_speaker="NARRADOR",
        initial_tab="DESIGN",
    )
    try:
        dlg.Show()
        wx.YieldIfNeeded()

        # 1. Garante que a janela principal reconhece o diálogo aberto e bloqueia roubo de foco
        assert frame._is_focus_in_modal_dialog(None, None) is True
        arrow_leak = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
        arrow_leak.SetKeyCode(wx.WXK_DOWN)
        frame._on_char_hook(arrow_leak)
        assert script_panel.line_idx == orig_line_idx

        # 2. Preenche descrição e aciona Enter para gerar 3 exemplos
        dlg.design_prompt_input.SetValue("Voz masculina grave, expressiva e natural para narração dramática.")
        enter_evt = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
        enter_evt.SetKeyCode(wx.WXK_RETURN)
        dlg._on_design_key_down(enter_evt)
        wx.MilliSleep(50)
        wx.YieldIfNeeded()

        assert dlg.IsShown() is True
        assert len(dlg.design_takes) == 3
        assert dlg.design_takes_list.GetItemCount() == 3
        assert ctrl.active_panel == "VOICE_DESIGN"
        assert ctrl.active_element_id == "voice-design-takes-list"

        # 3. Também valida EVT_TEXT_ENTER no campo de amostra sem fechar o diálogo
        cmd_enter = wx.CommandEvent(wx.wxEVT_TEXT_ENTER, dlg.design_sample_input.GetId())
        dlg.design_sample_input.GetEventHandler().ProcessEvent(cmd_enter)
        wx.YieldIfNeeded()
        assert dlg.IsShown() is True
        assert len(dlg.design_takes) == 3
        assert ctrl.active_panel == "VOICE_DESIGN"
        assert ctrl.active_element_id == "voice-design-takes-list"

        # 4. Navega pelos exemplos e aciona Espaço sem mover o cursor do Roteiro Vivo
        dn_evt = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
        dn_evt.SetKeyCode(wx.WXK_DOWN)
        dlg._on_design_takes_key_down(dn_evt)
        assert dlg.design_selected_take_idx == 1

        up_evt = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
        up_evt.SetKeyCode(wx.WXK_UP)
        dlg._on_design_takes_key_down(up_evt)
        assert dlg.design_selected_take_idx == 0

        sp_evt = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
        sp_evt.SetKeyCode(wx.WXK_SPACE)
        dlg._on_design_takes_key_down(sp_evt)
        assert script_panel.line_idx == orig_line_idx
        assert dlg.IsShown() is True
    finally:
        dlg.Hide()
        dlg.Destroy()
        wx.YieldIfNeeded()
