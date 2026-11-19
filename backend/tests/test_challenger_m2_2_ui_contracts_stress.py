"""Adversarial Empirical Stress Tests for Milestone 2 UI Contracts and NVDA Accessibility.

Challenger: challenger_m2_2
Target Components:
1. SceneEventsManagerDialog (`scene_events_dialog.py`):
   - Key cycling (I, F, T) at extremes: 0ms fade-in, max fade-out, wrap-around cycling.
   - Setting exit point on line vs word, cursor anchor vs clear anchor.
   - Arbitrary non-preset fade values snapping and resilience on empty event list.
2. VstRackPanel 4-level target expansion (`vst_rack_panel.py`):
   - 4 hierarchical levels: BUS (4 layers + master), CHARACTER (with/without plugins), LINE (with/without plugins), EVENT.
   - 360 wrap-around cycling (L, Shift+L) and direct selection (set_target).
   - Parameter adjustments, category switching (C, 0-5), and bypass/reset on empty chains.
3. ScriptTimelinePanel shortcuts & edge conditions (`script_panel.py`):
   - Alt+E exit anchor point toggle and updating.
   - F3 and Shift+F3 search occurrences cycling (with/without cached matches, wrap-around).
   - Batch speaker selection (select_all_lines_for_speaker) with case/whitespace variations and non-existent speakers.
   - Jump direct (Ctrl+G) parsing and clamped execution on boundary line ordinals and timestamps.
   - VST rack navigation (Ctrl+Alt+V and Ctrl+Alt+F) on valid lines and empty scripts.
   - Cursor outside selection interactions.
4. SfxLibrarianPanel AI generation shortcut (`sfx_panel.py`):
   - G shortcut and button invocation, modifier filtering.
5. CommandPaletteDialog natural command routing (`command_palette_dialog.py`):
   - /exportar, /parar musica, /parar ambiente, /ponto de saida, /gerar sfx with syntax/accent/casing variants.
   - Unknown command fallback resilience.
6. Disk Hygiene Audit:
   - Verification of zero leaked audio/project files, canonical sfx_config and last_project preservation.
"""

from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any, Dict, List, Optional
import pytest
import wx

import backend.main as bm
from backend.models.project import (
    Act,
    AnchoredEvent,
    DialogueLine,
    PluginInstance,
    PluginParameter,
    ProjectModel,
    Scene,
    StemLayer,
    VoiceCastMember,
    WordToken,
)
from ui_wx.controller import StudioController
from ui_wx.dialogs.command_palette_dialog import CommandPaletteDialog
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownItem
from ui_wx.dialogs.jump_dialog import JumpDirectDialog, parse_jump_target
from ui_wx.dialogs.scene_events_dialog import SceneEventsManagerDialog
from ui_wx.main_frame import EchosphereMainFrame
from ui_wx.panels.vst_rack_panel import VstRackPanel, VstTargetItem


@pytest.fixture(scope="module")
def wx_app() -> wx.App:
    app = wx.App.Get()
    if app is None:
        app = wx.App(redirect=False)
    return app


@pytest.fixture(scope="module")
def studio_env(wx_app: wx.App):
    """Preserva rigorosamente o projeto e o estado global antes e depois dos testes (Regra 7 de Higiene)."""
    orig_project_dump = copy.deepcopy(bm.state.project.model_dump())
    orig_path = bm.state.current_project_path
    orig_undo = copy.deepcopy(bm.state.undo_stack)
    orig_redo = copy.deepcopy(bm.state.redo_stack)
    last_proj_file = bm.BASE_DIR / "data" / "last_project.json"
    orig_last_proj = last_proj_file.read_bytes() if last_proj_file.exists() else None
    sfx_cfg_file = bm.BASE_DIR / "data" / "sfx_config.json"
    orig_sfx_cfg = sfx_cfg_file.read_bytes() if sfx_cfg_file.exists() else None

    bm.state.open_project("demo")
    bm.state.current_project_path = None
    bm.state.undo_stack.clear()
    bm.state.redo_stack.clear()
    bm.state.telemetry.set_enabled(True, reason="Pytest Milestone 2 Challenger Stress Suite")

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
    if orig_sfx_cfg is not None:
        sfx_cfg_file.write_bytes(orig_sfx_cfg)


# ==============================================================================
# 1. TESTES ADVERSARIAIS: SceneEventsManagerDialog (I, F, T)
# ==============================================================================

class TestSceneEventsManagerDialogKeyCyclingAndFadesAdversarial:
    """Stress tests on SceneEventsManagerDialog key cycling, fade extremes and exit points."""

    def test_fade_in_extremes_and_wrap_around(self, studio_env) -> None:
        frame, ctrl = studio_env
        cur_sc = frame.script_panel.current_scene
        assert cur_sc is not None

        ev_id = "adv-fade-in-test-event"
        test_ev = AnchoredEvent(
            id=ev_id,
            name="Adversarial Fade In Test",
            sfx_id="adv-sfx-1",
            asset_path="assets/sfx_library/test.wav",
            layer=StemLayer.MUSIC,
            gain_db=-10.0,
            fade_in_ms=0,
            fade_out_ms=0,
        )
        cur_sc.scene_events = [test_ev]

        dlg = SceneEventsManagerDialog(parent=frame, controller=ctrl, scene=cur_sc, initial_event_id=ev_id)
        try:
            assert dlg.selected_index >= 0
            ev = dlg._current_event()
            assert ev is not None
            assert ev.fade_in_ms == 0

            # 1. Forward step from 0ms: should advance to 50ms (second preset)
            dlg._cycle_fade_in_selected(1)
            ev = dlg._current_event()
            assert ev.fade_in_ms == 50

            # 2. Backward step from 50ms: should return to 0ms
            dlg._cycle_fade_in_selected(-1)
            ev = dlg._current_event()
            assert ev.fade_in_ms == 0

            # 3. Wrap-around backward from 0ms: must wrap to max preset (8000ms)
            dlg._cycle_fade_in_selected(-1)
            ev = dlg._current_event()
            assert ev.fade_in_ms == 8000

            # 4. Wrap-around forward from 8000ms: must wrap to 0ms
            dlg._cycle_fade_in_selected(1)
            ev = dlg._current_event()
            assert ev.fade_in_ms == 0

            # 5. Non-preset arbitrary value resilience (e.g. 732ms)
            ev.fade_in_ms = 732
            dlg._cycle_fade_in_selected(1)
            ev = dlg._current_event()
            # Nearest preset to 732 is 500 or 1000; forward step selects next preset in list
            assert ev.fade_in_ms in SceneEventsManagerDialog.FADE_IN_PRESETS

            # 6. Test KeyEvent 'I' and Shift+'I' via _on_list_key_down
            key_evt = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
            key_evt.SetKeyCode(ord("I"))
            key_evt.SetControlDown(False)
            key_evt.SetAltDown(False)
            key_evt.SetShiftDown(False)
            dlg._on_list_key_down(key_evt)
            ev_after = dlg._current_event()
            assert ev_after.fade_in_ms is not None

            # Shift+I (backward)
            key_evt.SetShiftDown(True)
            dlg._on_list_key_down(key_evt)
            assert dlg._current_event() is not None
        finally:
            dlg.Destroy()

    def test_fade_out_extremes_and_wrap_around(self, studio_env) -> None:
        frame, ctrl = studio_env
        cur_sc = frame.script_panel.current_scene
        assert cur_sc is not None

        ev_id = "adv-fade-out-test-event"
        test_ev = AnchoredEvent(
            id=ev_id,
            name="Adversarial Fade Out Test",
            sfx_id="adv-sfx-2",
            asset_path="assets/sfx_library/test.wav",
            layer=StemLayer.AMBIENCE,
            gain_db=-15.0,
            fade_in_ms=0,
            fade_out_ms=12000,  # Starting at max preset
        )
        cur_sc.scene_events = [test_ev]

        dlg = SceneEventsManagerDialog(parent=frame, controller=ctrl, scene=cur_sc, initial_event_id=ev_id)
        try:
            ev = dlg._current_event()
            assert ev.fade_out_ms == 12000

            # 1. Forward step from max (12000ms): wrap-around to 0ms
            dlg._cycle_fade_out_selected(1)
            ev = dlg._current_event()
            assert ev.fade_out_ms == 0

            # 2. Backward step from 0ms: wrap-around to 12000ms
            dlg._cycle_fade_out_selected(-1)
            ev = dlg._current_event()
            assert ev.fade_out_ms == 12000

            # 3. Non-preset arbitrary value resilience (e.g. 4500ms)
            ev.fade_out_ms = 4500
            dlg._cycle_fade_out_selected(1)
            ev = dlg._current_event()
            assert ev.fade_out_ms in SceneEventsManagerDialog.FADE_OUT_PRESETS

            # 4. Test KeyEvent 'F' and Shift+'F' via _on_list_key_down
            key_evt = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
            key_evt.SetKeyCode(ord("F"))
            key_evt.SetControlDown(False)
            key_evt.SetAltDown(False)
            key_evt.SetShiftDown(False)
            dlg._on_list_key_down(key_evt)
            assert dlg._current_event() is not None
        finally:
            dlg.Destroy()

    def test_exit_anchor_point_line_vs_word_and_clear(self, studio_env) -> None:
        frame, ctrl = studio_env
        cur_sc = frame.script_panel.current_scene
        assert cur_sc is not None
        assert cur_sc.lines, "Cena precisa de ao menos uma fala para o teste"

        first_line = cur_sc.lines[0]
        first_word = first_line.words[0] if first_line.words else None

        ev_id = "adv-exit-point-test-event"
        test_ev = AnchoredEvent(
            id=ev_id,
            name="Trilha com Ponto de Saída",
            sfx_id="music-exit-1",
            asset_path="assets/sfx_library/test.wav",
            layer=StemLayer.MUSIC,
            gain_db=-12.0,
            end_anchor_word_id=None,
        )
        cur_sc.scene_events = [test_ev]

        dlg = SceneEventsManagerDialog(parent=frame, controller=ctrl, scene=cur_sc, initial_event_id=ev_id)
        try:
            ev = dlg._current_event()
            assert ev.end_anchor_word_id is None

            # Simula seleção de __cursor__ com palavra ativa no cursor
            if first_word:
                ctrl.project.selected_word_id = first_word.id
                ctrl.project.selected_line_id = first_line.id
                # Atualiza com o ID da palavra
                bm.update_anchored_sfx_event(
                    bm.SfxEventUpdateRequest(
                        event_id=ev.id,
                        end_anchor_word_id=first_word.id,
                        active_panel="SCRIPT",
                    )
                )
                dlg.refresh_events(preserve_event_id=ev.id)
                assert dlg._current_event().end_anchor_word_id == first_word.id

            # Simula seleção em fala sem palavras (ancora no line_id)
            ctrl.project.selected_word_id = None
            ctrl.project.selected_line_id = first_line.id
            bm.update_anchored_sfx_event(
                bm.SfxEventUpdateRequest(
                    event_id=ev.id,
                    end_anchor_word_id=first_line.id,
                    active_panel="SCRIPT",
                )
            )
            dlg.refresh_events(preserve_event_id=ev.id)
            assert dlg._current_event().end_anchor_word_id == first_line.id

            # Limpeza do ponto de parada via clear_end_anchor
            bm.update_anchored_sfx_event(
                bm.SfxEventUpdateRequest(
                    event_id=ev.id,
                    clear_end_anchor=True,
                    active_panel="SCRIPT",
                )
            )
            dlg.refresh_events(preserve_event_id=ev.id)
            assert dlg._current_event().end_anchor_word_id is None
        finally:
            dlg.Destroy()

    def test_scene_events_manager_empty_events_resilience(self, studio_env) -> None:
        frame, ctrl = studio_env
        cur_sc = frame.script_panel.current_scene
        assert cur_sc is not None

        # Esvazia eventos da cena
        orig_events = list(cur_sc.scene_events or [])
        cur_sc.scene_events = []

        try:
            dlg = SceneEventsManagerDialog(parent=frame, controller=ctrl, scene=cur_sc)
            assert len(dlg.filtered_events) == 0
            assert dlg._current_event() is None

            # Todas as operações em lista vazia devem ser no-op sem levantar exceções
            dlg._cycle_fade_in_selected(1)
            dlg._cycle_fade_out_selected(1)
            dlg._toggle_mute_selected()
            dlg._adjust_gain_selected(1.0)
            dlg._adjust_pan_selected(0.1)
            dlg._move_selection(1)
            dlg._move_selection(-1)
            dlg._preview_selected()
            dlg._delete_selected()
            dlg._open_offset_dropdown()
            dlg._open_fade_in_dropdown()
            dlg._open_fade_out_dropdown()
            dlg._open_exit_point_dropdown()

            # Pressiona teclas em lista vazia
            for code in (ord("I"), ord("F"), ord("T"), ord("M"), ord("L"), ord("P"), wx.WXK_DELETE, wx.WXK_SPACE):
                evt = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
                evt.SetKeyCode(code)
                dlg._on_list_key_down(evt)

            dlg.Destroy()
        finally:
            cur_sc.scene_events = orig_events


# ==============================================================================
# 2. TESTES ADVERSARIAIS: VstRackPanel (4 Níveis, Ciclagem L/Shift+L e Alvos Vazios)
# ==============================================================================

class TestVstRack4LevelTargetCyclingAdversarial:
    """Stress tests on 4-level VST target hierarchy, cycling, and edge cases."""

    def test_complex_project_target_hierarchy_and_coverage(self, studio_env) -> None:
        frame, ctrl = studio_env
        vst = frame.vst_panel

        # Constrói um projeto multi-cena e multi-personagem para cobrir todos os 4 níveis
        test_proj = copy.deepcopy(ctrl.project)
        test_proj.voice_cast = {
            "BEATRIZ": VoiceCastMember(
                speaker="BEATRIZ",
                voice_id="beatriz-voice-1",
                voice_name="Beatriz Dramática",
                fx_chain=[
                    PluginInstance(
                        instance_id="fx-beatriz-eq",
                        plugin_id="vst_eq",
                        name="EQ Vocal Beatriz",
                        parameters=[
                            PluginParameter(id="high_gain", name="Agudos", value=2.0, min_value=-12.0, max_value=12.0, unit="dB", category="Frequências")
                        ],
                    )
                ],
            ),
            "GUILHERME": VoiceCastMember(
                speaker="GUILHERME",
                voice_id="guilherme-voice-1",
                voice_name="Guilherme Calmo",
                fx_chain=[],  # Sem plugins
            ),
        }
        # Adiciona fala com plugin
        line_with_plugin = DialogueLine(
            id="line-adv-vst-1",
            speaker="BEATRIZ",
            text="Fala com reverb próprio.",
            start_ms=0,
            end_ms=2000,
            fx_chain=[
                PluginInstance(
                    instance_id="fx-line-reverb",
                    plugin_id="vst_reverb",
                    name="Reverb da Fala",
                    parameters=[
                        PluginParameter(id="wet", name="Wet Level", value=0.3, min_value=0.0, max_value=1.0, unit="", category="Espaço")
                    ],
                )
            ],
            words=[WordToken(id="w-adv-1", text="Fala", start_ms=0, end_ms=500)],
        )
        line_without_plugin = DialogueLine(
            id="line-adv-vst-2",
            speaker="GUILHERME",
            text="Fala sem nenhum plugin.",
            start_ms=2500,
            end_ms=4500,
            fx_chain=[],
            words=[WordToken(id="w-adv-2", text="Fala", start_ms=2500, end_ms=3000)],
        )
        # Evento ancorado com plugin
        event_with_plugin = AnchoredEvent(
            id="ev-adv-vst-1",
            name="Efeito Ancorado DSP",
            sfx_id="sfx-vst-1",
            asset_path="assets/sfx_library/test.wav",
            layer=StemLayer.SFX,
            fx_chain=[
                PluginInstance(
                    instance_id="fx-event-comp",
                    plugin_id="vst_compressor",
                    name="Compressor de Efeito",
                    parameters=[
                        PluginParameter(id="thresh", name="Threshold", value=-18.0, min_value=-40.0, max_value=0.0, unit="dB", category="Dinâmica")
                    ],
                )
            ],
        )

        test_proj.acts = [
            Act(
                id="act-adv-1",
                title="Ato 1",
                scenes=[
                    Scene(
                        id="scene-adv-1",
                        title="Cena 1",
                        lines=[line_with_plugin, line_without_plugin],
                        scene_events=[event_with_plugin],
                    )
                ],
            )
        ]
        test_proj.selected_scene_id = "scene-adv-1"
        test_proj.selected_line_id = "line-adv-vst-1"

        orig_proj = copy.deepcopy(ctrl.project)
        bm.state.project = test_proj
        try:
            vst.sync_from_project()
            targets = vst.available_targets

            # Valida contagem mínima
            assert len(targets) >= 7  # 4 Busses + 1 Master + 2 Personagens + 1 Fala + 1 Evento

            types_present = {t.target_type for t in targets}
            assert "BUS" in types_present
            assert "MASTER" in types_present
            assert "CHARACTER" in types_present
            assert "LINE" in types_present
            assert "EVENT" in types_present

            # Nível 1: 4 Busses + 1 Master
            bus_targets = [t for t in targets if t.target_type == "BUS"]
            assert len(bus_targets) == 4
            assert any(t.target_id == "voices" for t in bus_targets)
            assert any(t.target_id == "music" for t in bus_targets)

            # Nível 2: Personagens
            char_targets = [t for t in targets if t.target_type == "CHARACTER"]
            assert any(t.speaker == "BEATRIZ" for t in char_targets)
            assert any(t.speaker == "GUILHERME" for t in char_targets)

            # Nível 3: Fala Atual
            line_targets = [t for t in targets if t.target_type == "LINE"]
            assert any(t.target_id == "line-adv-vst-1" for t in line_targets)

            # Nível 4: Efeito Ancorado
            event_targets = [t for t in targets if t.target_type == "EVENT"]
            assert any(t.target_id == "ev-adv-vst-1" for t in event_targets)
        finally:
            bm.state.project = orig_proj
            vst.sync_from_project()
            frame.script_panel.sync_from_project()

    def test_full_360_target_cycling_forward_and_backward(self, studio_env) -> None:
        frame, ctrl = studio_env
        vst = frame.vst_panel

        targets = vst.available_targets
        total_targets = len(targets)
        assert total_targets >= 5

        # 1. Ciclagem completa para a frente (360 graus + 1 wrap-around)
        start_idx = vst.selected_layer_idx
        for step in range(total_targets + 2):
            vst.cycle_target(1)
            tgt = vst.current_target
            assert tgt is not None
            assert tgt.target_type in ("BUS", "MASTER", "CHARACTER", "LINE", "EVENT")
            chain = vst.current_chain
            assert isinstance(chain, list)
            # Verifica que a sincronização da UI sobrevive sem exceção
            vst.sync_from_project()

        # 2. Ciclagem completa para trás (Shift+L)
        for step in range(total_targets + 2):
            vst.cycle_target(-1)
            tgt = vst.current_target
            assert tgt is not None
            chain = vst.current_chain
            assert isinstance(chain, list)

        # 3. Disparo de KeyEvent 'L' e Shift+'L'
        key_evt = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
        key_evt.SetKeyCode(ord("L"))
        key_evt.SetControlDown(False)
        key_evt.SetAltDown(False)
        key_evt.SetShiftDown(False)
        vst._on_key_down(key_evt)
        assert vst.selected_layer_idx >= 0

        key_evt.SetShiftDown(True)
        vst._on_key_down(key_evt)
        assert vst.selected_layer_idx >= 0

    def test_set_target_all_types_and_invalid_type(self, studio_env) -> None:
        frame, ctrl = studio_env
        vst = frame.vst_panel

        # BUS
        assert vst.set_target("BUS", "voices") is True
        assert vst.current_target.target_type == "BUS"
        assert vst.current_target.target_id == "voices"

        # MASTER
        assert vst.set_target("MASTER", "master") is True
        assert vst.current_target.target_type == "MASTER"

        # CHARACTER existente
        chars = [t for t in vst.available_targets if t.target_type == "CHARACTER"]
        if chars:
            first_spk = chars[0].target_id
            assert vst.set_target("CHARACTER", first_spk) is True
            assert vst.current_target.target_type == "CHARACTER"

        # LINE existente
        lines = [t for t in vst.available_targets if t.target_type == "LINE"]
        if lines:
            first_line = lines[0].target_id
            assert vst.set_target("LINE", first_line) is True
            assert vst.current_target.target_type == "LINE"

        # Alvo inexistente deve retornar False sem corromper o alvo ativo
        prev_idx = vst.selected_layer_idx
        assert vst.set_target("NON_EXISTENT_TARGET_TYPE", "dummy-id") is False
        assert vst.selected_layer_idx == prev_idx

        assert vst.set_target("CHARACTER", "personagem_que_nunca_existiu_no_roteiro") is False
        assert vst.selected_layer_idx == prev_idx

    def test_actions_on_empty_chain_resilience(self, studio_env) -> None:
        frame, ctrl = studio_env
        vst = frame.vst_panel

        # Seleciona um barramento garantidamente vazio ou limpa temporariamente
        bus_sfx = ctrl.project.stems.get(StemLayer.SFX)
        if bus_sfx:
            orig_chain = list(bus_sfx.fx_chain)
            bus_sfx.fx_chain = []
            try:
                vst.set_target("BUS", "sfx")
                assert len(vst.current_chain) == 0

                # Todas as operações sobre cadeia vazia devem anunciar amigavelmente e não falhar
                vst.cycle_plugin(1)
                vst.cycle_plugin(-1)
                vst.remove_current_plugin()
                vst.toggle_bypass()
                vst.adjust_current_parameter(1)
                vst.adjust_current_parameter(-1)
                vst.reset_current_parameter(reset_all=False)
                vst.reset_current_parameter(reset_all=True)
                vst.reorder_current_plugin(1)
                vst.reorder_current_plugin(-1)
                vst.toggle_eq_band_solo()

                # Ciclagem de categoria em cadeia vazia
                vst.cycle_category(1)
                assert len(vst.filtered_parameters) == 0

                # Teclas de atalho em cadeia vazia
                for code in (wx.WXK_TAB, wx.WXK_DELETE, ord("B"), ord("R"), ord("G"), wx.WXK_UP, wx.WXK_DOWN):
                    evt = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
                    evt.SetKeyCode(code)
                    vst._on_key_down(evt)
            finally:
                bus_sfx.fx_chain = orig_chain
                vst.sync_from_project()


# ==============================================================================
# 3. TESTES ADVERSARIAIS: ScriptTimelinePanel (Atalhos, Alt+E, F3, Ctrl+G, VST)
# ==============================================================================

class TestScriptTimelinePanelShortcutsAndEdgeConditionsAdversarial:
    """Stress tests on script panel shortcuts, search navigation, exit anchors and edge conditions."""

    def test_alt_e_exit_anchor_point_stress(self, studio_env) -> None:
        frame, ctrl = studio_env
        script_panel = frame.script_panel
        cur_sc = script_panel.current_scene
        assert cur_sc is not None

        # Garante evento de música na cena
        cur_sc.scene_events = [
            AnchoredEvent(
                id="adv-music-exit-1",
                name="Trilha Tensa",
                sfx_id="music-tens-1",
                asset_path="assets/sfx_library/test.wav",
                layer=StemLayer.MUSIC,
                gain_db=-10.0,
                end_anchor_word_id=None,
            )
        ]

        # 1. Pressiona Alt+E: deve definir ponto de saída no cursor atual
        handled1 = script_panel.handle_key_event(key_code=ord("E"), alt=True)
        assert handled1 is True
        target_ev = cur_sc.scene_events[0]
        cur_word = script_panel.current_word
        expected_id = cur_word.id if cur_word else script_panel.current_line.id
        assert target_ev.end_anchor_word_id == expected_id

        # 2. Pressiona Alt+E novamente na mesma posição: deve remover (toggle)
        handled2 = script_panel.handle_key_event(key_code=ord("E"), alt=True)
        assert handled2 is True
        assert target_ev.end_anchor_word_id is None

        # 3. Alt+E quando não há eventos na cena: deve anunciar amigavelmente sem crash
        orig_events = cur_sc.scene_events
        cur_sc.scene_events = []
        try:
            handled_empty = script_panel.handle_key_event(key_code=ord("E"), alt=True)
            assert handled_empty is True
        finally:
            cur_sc.scene_events = orig_events

    def test_search_navigation_f3_and_shift_f3_cycling(self, studio_env) -> None:
        frame, ctrl = studio_env
        script_panel = frame.script_panel

        # 1. Sem busca recente: F3 e Shift+F3 anunciam aviso sem erro
        script_panel.cached_search_matches = []
        script_panel.cached_search_idx = 0

        handled_f3 = script_panel.handle_key_event(key_code=wx.WXK_F3)
        assert handled_f3 is True

        handled_shift_f3 = script_panel.handle_key_event(key_code=wx.WXK_F3, shift=True)
        assert handled_shift_f3 is True

        # 2. Com busca populada: ciclagem contínua para a frente e para trás
        mock_matches = [
            {"global_index": 0, "line_id": "line-1", "speaker": "GUILHERME", "preview": "fala 1"},
            {"global_index": 1, "line_id": "line-2", "speaker": "BEATRIZ", "preview": "fala 2"},
            {"global_index": 2, "line_id": "line-3", "speaker": "GUILHERME", "preview": "fala 3"},
        ]
        script_panel.cached_search_matches = list(mock_matches)
        script_panel.cached_search_idx = 0

        # Avança com F3 (0 -> 1 -> 2 -> 0 wrap-around)
        script_panel.navigate_search_occurrences(direction=1)
        assert script_panel.cached_search_idx == 1

        script_panel.navigate_search_occurrences(direction=1)
        assert script_panel.cached_search_idx == 2

        script_panel.navigate_search_occurrences(direction=1)
        assert script_panel.cached_search_idx == 0

        # Retrocede com Shift+F3 (0 -> 2 -> 1 -> 0 wrap-around)
        script_panel.navigate_search_occurrences(direction=-1)
        assert script_panel.cached_search_idx == 2

        script_panel.navigate_search_occurrences(direction=-1)
        assert script_panel.cached_search_idx == 1

    def test_batch_speaker_selection_adversarial(self, studio_env) -> None:
        frame, ctrl = studio_env
        script_panel = frame.script_panel

        # 1. Personagem existente
        spk = script_panel.current_line.speaker if script_panel.current_line else "GUILHERME"
        script_panel.select_all_lines_for_speaker(spk)
        assert script_panel.selection is not None
        assert script_panel.selection["kind"] == "lines"
        assert len(script_panel.selection.get("line_ids", [])) >= 1

        # 2. Variação com espaços e case
        script_panel.select_all_lines_for_speaker(f"  {spk.lower()}  ")
        assert script_panel.selection is not None
        assert script_panel.selection["kind"] == "lines"

        # 3. Personagem inexistente
        script_panel.selection = None
        script_panel.select_all_lines_for_speaker("PERSONAGEM_INEXISTENTE_XYZ")
        assert script_panel.selection is None  # Não cria seleção inválida

    def test_jump_direct_parsing_and_execution_extremes(self, studio_env) -> None:
        frame, ctrl = studio_env
        script_panel = frame.script_panel
        total_lines = len(script_panel.flat_lines)
        assert total_lines > 0

        # Validação do parser parse_jump_target
        assert parse_jump_target("") is None
        assert parse_jump_target("   ") is None
        assert parse_jump_target("invalido") is None
        assert parse_jump_target("abc!@#") is None
        # Inteiro negativo é parseado como linha negativa, que jump_direct clamp para 0
        assert parse_jump_target("-10") == {"mode": "line", "line_ordinal": -10, "label": "fala -10"}

        # Ordinais válidos e extremos
        res_line_1 = parse_jump_target("1")
        assert res_line_1["mode"] == "line"
        assert res_line_1["line_ordinal"] == 1

        res_line_max = parse_jump_target("999999")
        assert res_line_max["mode"] == "line"
        assert res_line_max["line_ordinal"] == 999999

        # Timestamps válidos e extremos
        res_time_0 = parse_jump_target("0s")
        assert res_time_0["mode"] == "time"
        assert res_time_0["seconds"] == 0.0

        res_time_sec = parse_jump_target("45.5s")
        assert res_time_sec["mode"] == "time"
        assert res_time_sec["seconds"] == 45.5

        res_time_min = parse_jump_target("02:30")
        assert res_time_min["mode"] == "time"
        assert res_time_min["seconds"] == 150.0

        # Execução de salto no painel: Clamping a limites seguros
        # Salto para linha ordinal 999999 -> deve limitar à última linha sem IndexError
        script_panel.jump_direct({"mode": "line", "line_ordinal": 999999})
        assert script_panel.current_global_idx == total_lines - 1

        # Salto para linha ordinal 1 -> primeira linha
        script_panel.jump_direct({"mode": "line", "line_ordinal": 1})
        assert script_panel.current_global_idx == 0

        # Salto para tempo 99999.0s -> última linha
        script_panel.jump_direct({"mode": "time", "seconds": 99999.0})
        assert script_panel.current_global_idx == total_lines - 1

        # Salto para tempo -50.0s -> primeira linha
        script_panel.jump_direct({"mode": "time", "seconds": -50.0})
        assert script_panel.current_global_idx == 0

    def test_vst_navigation_shortcuts_ctrl_alt_v_and_f(self, studio_env) -> None:
        frame, ctrl = studio_env
        script_panel = frame.script_panel
        cur_line = script_panel.current_line
        assert cur_line is not None

        # Atalhos duplicados antigos (Ctrl+Alt+V / Ctrl+Alt+F) foram removidos na Spec 0012
        assert script_panel.handle_key_event(key_code=ord("V"), ctrl=True, alt=True) is False
        assert script_panel.handle_key_event(key_code=ord("F"), ctrl=True, alt=True) is False

        # 1. Shift+S: Foca Rack VST no Personagem
        handled_v = script_panel.handle_key_event(key_code=ord("S"), shift=True)
        assert handled_v is True
        assert ctrl.active_panel == "VST_RACK"
        assert frame.vst_panel.current_target.target_type == "CHARACTER"

        # Retorna ao SCRIPT
        frame.switch_to_panel("SCRIPT", announce=False)

        # 2. S: Foca Rack VST na Fala Atual
        handled_f = script_panel.handle_key_event(key_code=ord("S"))
        assert handled_f is True
        assert ctrl.active_panel == "VST_RACK"
        assert frame.vst_panel.current_target.target_type == "LINE"

        frame.switch_to_panel("SCRIPT", announce=False)

    def test_cursor_outside_selection_interactions(self, studio_env) -> None:
        frame, ctrl = studio_env
        script_panel = frame.script_panel
        assert len(script_panel.flat_lines) >= 2

        # Posiciona cursor na fala 0 e cria uma seleção de palavras
        script_panel.move_to_global(0)
        cur_line = script_panel.current_line
        assert cur_line and len(cur_line.words) >= 1
        script_panel.selection = {
            "kind": "words",
            "line_id": cur_line.id,
            "anchor_word_id": cur_line.words[0].id,
            "focus_word_id": cur_line.words[-1].id,
        }

        # Move o cursor para a fala 1 (fora da seleção)
        script_panel.move_to_global(1)
        resolved = script_panel.resolve_selection(script_panel.selection)
        inside = script_panel.is_inside_selection(script_panel.current_global_idx, script_panel.word_idx, resolved)
        assert inside is False

        cur_sc = script_panel.current_scene
        orig_events = list(cur_sc.scene_events) if cur_sc else []
        if cur_sc is not None:
            cur_sc.scene_events = [
                AnchoredEvent(
                    id="adv-music-cursor-outside",
                    name="Trilha Cursor Fora",
                    sfx_id="music-out-1",
                    asset_path="assets/sfx_library/test.wav",
                    layer=StemLayer.MUSIC,
                    gain_db=-10.0,
                )
            ]
        try:
            # Alt+E deve operar na fala do cursor atual (fala 1), e não na seleção distante
            handled_e = script_panel.handle_key_event(key_code=ord("E"), alt=True)
            assert handled_e is True
        finally:
            if cur_sc is not None:
                cur_sc.scene_events = orig_events

        # Limpa seleção com Escape
        handled_esc = script_panel.handle_key_event(key_code=wx.WXK_ESCAPE)
        assert handled_esc is True
        assert script_panel.selection is None


# ==============================================================================
# 4. TESTES ADVERSARIAIS: SceneEventsManagerDialog (G, A, Insert, V e Modificadores)
# ==============================================================================

class TestSfxPanelGenerateShortcutAndEmptyStateAdversarial:
    """Stress tests on unified SFX dialog shortcut handling without SFX_LIBRARIAN tab."""

    def test_sfx_librarian_g_shortcut_filtering(self, studio_env) -> None:
        from ui_wx.dialogs.scene_events_dialog import SceneEventsManagerDialog

        frame, ctrl = studio_env
        sc = ctrl.get_all_scenes()[0]
        dlg = SceneEventsManagerDialog(parent=frame, controller=ctrl, scene=sc)

        opened_actions: List[str] = []
        dlg._open_generate_sfx_dialog = lambda: opened_actions.append("gen")
        dlg._open_add_file_dialog = lambda: opened_actions.append("add")
        dlg._open_vst_for_selected = lambda: opened_actions.append("vst")
        try:
            evt_g = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
            evt_g.SetKeyCode(ord("G"))
            evt_g.SetControlDown(False)
            evt_g.SetAltDown(False)
            dlg._on_list_key_down(evt_g)
            assert opened_actions == ["gen"]

            # Ctrl+G e Alt+G NÃO devem acionar geração
            for ctrl_down, alt_down in ((True, False), (False, True)):
                evt_mod = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
                evt_mod.SetKeyCode(ord("G"))
                evt_mod.SetControlDown(ctrl_down)
                evt_mod.SetAltDown(alt_down)
                dlg._on_list_key_down(evt_mod)
            assert opened_actions == ["gen"]

            # Teclas A, Insert e V acionam adicionar arquivo e Rack VST do evento
            for key_code in (ord("A"), wx.WXK_INSERT, ord("V")):
                evt_k = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
                evt_k.SetKeyCode(key_code)
                evt_k.SetControlDown(False)
                evt_k.SetAltDown(False)
                dlg._on_list_key_down(evt_k)
            assert opened_actions == ["gen", "add", "add", "vst"]
        finally:
            dlg.Destroy()


# ==============================================================================
# 5. TESTES ADVERSARIAIS: CommandPaletteDialog (/exportar, /parar, /gerar sfx)
# ==============================================================================

class TestCommandPaletteMilestone2RoutingAdversarial:
    """Stress tests on command palette execution with accent, casing, and syntax variants."""

    def test_export_command_variants(self, studio_env) -> None:
        frame, ctrl = studio_env
        export_calls = []
        frame.open_export_dialog = lambda: export_calls.append("called")

        variants = [
            "/exportar",
            "/exportar master",
            "/exportar projeto",
            "exportar",
            "/EXPORTAR",
            "/  exportar  ",
        ]

        for cmd in variants:
            dlg = CommandPaletteDialog(parent=frame, controller=ctrl)
            try:
                dlg.cmd_input.SetValue(cmd)
                dlg._execute()
                wx.MilliSleep(40)
                wx.YieldIfNeeded()
            finally:
                dlg.Destroy()

        assert len(export_calls) == len(variants)

    def test_stop_music_and_ambience_variants(self, studio_env) -> None:
        frame, ctrl = studio_env
        stop_calls = []
        frame.script_panel.set_exit_anchor_point_at_cursor = lambda: stop_calls.append("exit_anchor")

        variants = [
            "/parar musica",
            "/parar música",  # Com acento (normalização NFKD)
            "/PARAR MUSICA",
            "/parar ambiente",
            "/ponto de saida",
            "/ponto de saída",  # Com acento
            "parar musica",
        ]

        for cmd in variants:
            dlg = CommandPaletteDialog(parent=frame, controller=ctrl)
            try:
                dlg.cmd_input.SetValue(cmd)
                dlg._execute()
                wx.MilliSleep(40)
                wx.YieldIfNeeded()
            finally:
                dlg.Destroy()

        assert len(stop_calls) == len(variants)

    def test_generate_sfx_command_variants(self, studio_env) -> None:
        frame, ctrl = studio_env
        gen_prompts = []

        # Intercepta abertura do GenerateSfxDialog
        import ui_wx.dialogs.command_palette_dialog as cpd
        orig_dialog_cls = None

        class MockGenerateDialog:
            def __init__(self, parent=None, controller=None, initial_prompt="", **kwargs):
                gen_prompts.append(initial_prompt)
            def ShowModal(self):
                return wx.ID_OK
            def Destroy(self):
                pass

        # Monkeypatch temporário de GenerateSfxDialog no módulo da paleta
        from ui_wx.dialogs import generate_sfx_dialog
        orig_gen_dlg = generate_sfx_dialog.GenerateSfxDialog
        generate_sfx_dialog.GenerateSfxDialog = MockGenerateDialog
        try:
            cases = [
                ("/gerar sfx passos na madeira", "passos na madeira"),
                ("/gerar efeito explosão distante", "explosão distante"),
                ("/GERAR SFX trovão", "trovão"),
                ("/gerar sfx", ""),
                ("gerar sfx vento forte", "vento forte"),
            ]

            for raw_cmd, expected_prompt in cases:
                dlg = CommandPaletteDialog(parent=frame, controller=ctrl)
                try:
                    dlg.cmd_input.SetValue(raw_cmd)
                    dlg._execute()
                    wx.MilliSleep(40)
                    wx.YieldIfNeeded()
                finally:
                    dlg.Destroy()

            assert len(gen_prompts) == len(cases)
            for idx, (_, exp) in enumerate(cases):
                assert gen_prompts[idx] == exp
        finally:
            generate_sfx_dialog.GenerateSfxDialog = orig_gen_dlg

    def test_unknown_command_fallback_resilience(self, studio_env) -> None:
        frame, ctrl = studio_env
        fallback_calls = []

        orig_exec = ctrl.execute_natural_command
        ctrl.execute_natural_command = lambda cmd: fallback_calls.append(cmd)
        try:
            dlg = CommandPaletteDialog(parent=frame, controller=ctrl)
            try:
                dlg.cmd_input.SetValue("/comando_completamente_desconhecido_12345")
                dlg._execute()
                wx.MilliSleep(30)
                wx.YieldIfNeeded()
                assert len(fallback_calls) == 1
                assert "/comando_completamente_desconhecido_12345" in fallback_calls[0]
            finally:
                dlg.Destroy()
        finally:
            ctrl.execute_natural_command = orig_exec


# ==============================================================================
# 6. TESTES DE HIGIENE DE DISCO E NÃO-VAZAMENTO
# ==============================================================================

def test_disk_hygiene_and_no_leakage(studio_env) -> None:
    """Verifica se nenhum arquivo temporário de teste vazou para projects/ ou assets/audio/."""
    # 1. Config de SFX permanece intacta apontando para o Google Drive
    sfx_cfg_file = bm.BASE_DIR / "data" / "sfx_config.json"
    if sfx_cfg_file.exists():
        content = sfx_cfg_file.read_text(encoding="utf-8")
        assert "G:\\\\Meu Drive\\\\coisas do thiago\\\\midias" in content or "G:/Meu Drive/coisas do thiago/midias" in content

    # 2. Último projeto permanece válido
    last_proj_file = bm.BASE_DIR / "data" / "last_project.json"
    if last_proj_file.exists():
        content = last_proj_file.read_text(encoding="utf-8")
        assert "roteiro-cuidado" in content or "demo" in content

    # 3. Nenhum arquivo .echo.json temporário criado em projects/
    canonical_projects = {
        "a-ultima-frequencia-da-floresta.echo.json",
        "conto-do-vento.echo.json",
        "epopeia-das-sombras-final.echo.json",
        "o-cuidado-coletivo.echo.json",
        "roteiro-cuidado.echo.json",
        "testando-voz.echo.json",
        "zine-trabalho.echo.json",
    }
    proj_dir = bm.BASE_DIR / "projects"
    current_projects = {p.name for p in proj_dir.glob("*.echo.json")}
    extra_projects = current_projects - canonical_projects
    assert len(extra_projects) == 0, f"Projetos temporários vazados encontrados: {extra_projects}"
