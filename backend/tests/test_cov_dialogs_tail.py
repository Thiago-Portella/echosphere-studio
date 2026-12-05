"""Testes unitários de cobertura e regressão para diálogos finais de ui_wx/dialogs/."""
from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, Dict, List
import pytest
import wx

from backend.models.project import StemLayer
from ui_wx.dialogs import scene_manager_actions as sma
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog, CycleDropdownItem
from ui_wx.dialogs.ducking_config_dialog import DuckingConfigDialog
from ui_wx.dialogs.voice_filter_dialog import VoiceFilterDialog
from ui_wx.dialogs.voice_profile_controls import VoiceProfileControlsMixin
from ui_wx.dialogs.voice_tracks_actions import VoiceTracksActionsMixin


_WX_APP: wx.App | None = None


def _ensure_app() -> wx.App:
    global _WX_APP
    app = wx.GetApp()
    if app is None:
        _WX_APP = wx.App(False)
        app = _WX_APP
    return app


class _FakeKeyEvent:
    def __init__(
        self,
        code: int,
        *,
        ctrl: bool = False,
        shift: bool = False,
        alt: bool = False,
        repeat: bool = False,
    ) -> None:
        self._code = code
        self._ctrl = ctrl
        self._shift = shift
        self._alt = alt
        self._repeat = repeat
        self.skipped = False

    def GetKeyCode(self) -> int:
        return self._code

    def ControlDown(self) -> bool:
        return self._ctrl

    def ShiftDown(self) -> bool:
        return self._shift

    def AltDown(self) -> bool:
        return self._alt

    def IsAutoRepeat(self) -> bool:
        return self._repeat

    def Skip(self) -> None:
        self.skipped = True


class _FakeController:
    def __init__(self, project: Any = None) -> None:
        self.project = project
        self.announced: List[str] = []
        self.silenced = 0
        self.actions: List[tuple] = []
        self.focus_changes: List[tuple] = []
        self.telemetry: List[tuple] = []
        self.state_notified = 0
        self.audio_engine = SimpleNamespace(invalidate_mix_cache=lambda: None)
        self.state = SimpleNamespace(auto_save=lambda reason="": None)

    def announce(self, text: str, assertive: bool = False) -> None:
        self.announced.append(text)

    def silence_announcer(self) -> None:
        self.silenced += 1

    def record_client_action(self, kind: str, msg: str, data: Dict[str, Any] | None = None) -> None:
        self.actions.append((kind, msg, data or {}))

    def record_focus_change(self, element_id: str, panel: str = "") -> None:
        self.focus_changes.append((element_id, panel))

    def record_telemetry(self, kind: str, msg: str, **kwargs: Any) -> None:
        self.telemetry.append((kind, msg, kwargs))

    def _notify_state_change(self) -> None:
        self.state_notified += 1

    def undo(self) -> Dict[str, Any]:
        spoken = "Ação desfeita."
        self.announce(spoken, assertive=True)
        return {"ok": True, "spoken": spoken}

    def redo(self) -> Dict[str, Any]:
        spoken = "Ação refeita."
        self.announce(spoken, assertive=True)
        return {"ok": True, "spoken": spoken}


class _DummyProfileDialog(wx.Dialog, VoiceProfileControlsMixin):
    def __init__(self, parent: wx.Window, controller: _FakeController) -> None:
        super().__init__(parent, title="Perfil Teste", size=(600, 400))
        self.controller = controller
        self.profile_state: Dict[str, Any] = {}
        self._field_controls: Dict[str, Any] = {}
        self._checklist_options: Dict[str, List[str]] = {}
        self.draft_saved = 0
        self.applied = False
        self.cancelled = False
        self._build_ui()

    def _save_draft_state(self) -> None:
        self.draft_saved += 1

    def apply_profile_and_close(self) -> None:
        self.applied = True

    def _cancel(self) -> None:
        self.cancelled = True

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        event.Skip()


def test_voice_profile_controls_filtering_sliders_choices_checklist_and_import(monkeypatch: pytest.MonkeyPatch) -> None:
    _ensure_app()
    frame = wx.Frame(None)
    ctrl = _FakeController()
    dlg = _DummyProfileDialog(frame, ctrl)
    try:
        # Sincronia inicial com estado populado
        dlg.profile_state = {"idade": 35, "clareza": 80, "autoridade": 65, "observacoes": "Tom quente"}
        dlg._sync_controls_from_state()
        assert dlg.draft_saved >= 1

        # Sliders com anúncios específicos
        for fid, val, expected_substr in (
            ("idade", 42, "42 anos"),
            ("clareza", 90, "90%"),
            ("autoridade", 75, "75%"),
        ):
            dlg._on_slider_change(fid, fid.title(), SimpleNamespace(GetInt=lambda v=val: v))
            assert dlg.profile_state[fid] == val
            assert any(expected_substr in a for a in ctrl.announced)

        # Choice e textarea
        dlg._on_choice_change("genero", "Gênero", SimpleNamespace(GetString=lambda: "Masculino"))
        assert dlg.profile_state["genero"] == "Masculino"
        dlg._on_choice_change("genero", "Gênero", SimpleNamespace(GetString=lambda: ""))
        assert any("Nenhuma selecionada" in a for a in ctrl.announced)

        dlg._on_textarea_change("observacoes", SimpleNamespace(GetString=lambda: "Ressonância grave"))
        assert dlg.profile_state["observacoes"] == "Ressonância grave"

        # Filtro de checklists e toggle por Espaço (incluindo auto-repeat ignorado)
        first_clb_fid = next(iter(dlg._checklist_options))
        clb = dlg._field_controls[first_clb_fid]
        clb.SetSelection(0)
        dlg._on_checklistbox_key(first_clb_fid, "Campo", _FakeKeyEvent(wx.WXK_SPACE, repeat=True))
        assert not clb.IsChecked(0)
        dlg._on_checklistbox_key(first_clb_fid, "Campo", _FakeKeyEvent(wx.WXK_SPACE))
        assert clb.IsChecked(0)
        assert clb.GetString(0) in dlg.profile_state[first_clb_fid]
        dlg._on_checklistbox_toggle(first_clb_fid, "Campo", SimpleNamespace(GetInt=lambda: 0))
        skip_evt = _FakeKeyEvent(wx.WXK_DOWN)
        dlg._on_checklistbox_key(first_clb_fid, "Campo", skip_evt)
        assert skip_evt.skipped

        dlg.search_input.SetValue("a")
        dlg._on_filter_change(SimpleNamespace())
        assert any("Filtro 'a'" in a for a in ctrl.announced)

        # Diálogos auxiliares (Resumo, JSON, Importar válido/inválido e Limpar)
        class _FakeMsgDlg:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass
            def __enter__(self) -> "_FakeMsgDlg":
                return self
            def __exit__(self, *args: Any) -> None:
                return None
            def ShowModal(self) -> int:
                return wx.ID_OK

        monkeypatch.setattr(wx, "MessageDialog", _FakeMsgDlg)
        dlg._show_summary_dialog()
        dlg._show_json_dialog()
        assert any("Resumo do perfil de voz gerado." in a for a in ctrl.announced)
        assert any("JSON do perfil de voz gerado." in a for a in ctrl.announced)

        class _FakeEntryDlg:
            value = json.dumps({"idade": 50})
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass
            def __enter__(self) -> "_FakeEntryDlg":
                return self
            def __exit__(self, *args: Any) -> None:
                return None
            def ShowModal(self) -> int:
                return wx.ID_OK
            def GetValue(self) -> str:
                return self.value

        monkeypatch.setattr(wx, "TextEntryDialog", _FakeEntryDlg)
        dlg._show_import_dialog()
        assert any("importado com sucesso" in a for a in ctrl.announced)

        _FakeEntryDlg.value = "{json-invalido"
        dlg._show_import_dialog()
        assert any("JSON inválido" in a for a in ctrl.announced)

        dlg._clear_all()
        assert any("restaurados para o padrão" in a for a in ctrl.announced)
    finally:
        dlg.Destroy()
        frame.Destroy()


def test_cycle_dropdown_dialog_search_navigation_confirm_and_cancel() -> None:
    _ensure_app()
    frame = wx.Frame(None)
    ctrl = _FakeController()
    chosen_items: List[CycleDropdownItem] = []
    items = [
        CycleDropdownItem(id="a", label="Áudio Principal", description="Faixa limpa", is_current=True),
        CycleDropdownItem(id="b", label="Bateria Pesada", description="Percussão"),
        CycleDropdownItem(id="c", label="Chuva Suave", description=""),
    ]
    dlg = CycleDropdownDialog(frame, ctrl, "Camadas", items, initial_selected_idx=0, on_select=chosen_items.append)
    try:
        assert dlg.selected_idx == 0
        dlg._announce_current_details()
        assert any("Faixa limpa" in a for a in ctrl.announced)

        # Navegação com wrap e sem wrap
        dlg.move_selection(1, wrap=True)
        assert dlg.selected_idx == 1
        dlg.move_selection(-5, wrap=False)
        assert dlg.selected_idx == 0
        dlg._on_key_down(_FakeKeyEvent(wx.WXK_DOWN))
        assert dlg.selected_idx == 1
        dlg._on_key_down(_FakeKeyEvent(wx.WXK_PAGEDOWN))
        assert dlg.selected_idx == 2
        dlg._announce_current_details()
        assert any("Sem descrição adicional" in a for a in ctrl.announced)

        # Pesquisa com normalização NFKD e sem resultado
        dlg.search_input.SetValue("audio")
        dlg._on_search_text(SimpleNamespace())
        assert len(dlg.filtered_items) == 1
        assert dlg.filtered_items[0].id == "a"

        dlg.search_input.SetValue("inexistente_xyz")
        dlg._on_search_text(SimpleNamespace())
        assert dlg.filtered_items == []
        dlg.move_selection(1)
        dlg._announce_current()
        dlg._announce_current_details()
        assert any("Nenhuma opção encontrada" in a for a in ctrl.announced)

        # Limpar filtro, selecionar via listbox e confirmar via char_hook
        dlg.search_input.SetValue("")
        dlg._on_search_text(SimpleNamespace())
        dlg.listbox.SetSelection(1)
        dlg._on_listbox_select(SimpleNamespace())
        assert dlg.selected_idx == 1

        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_F1))
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_RETURN))
        assert len(chosen_items) == 1
        assert chosen_items[0].id == "b"

        # Cancelamento por Escape
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_ESCAPE))
        assert any("fechado" in a for a in ctrl.announced)
    finally:
        dlg.Destroy()
        frame.Destroy()


def test_ducking_config_dialog_all_params_reset_and_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    _ensure_app()
    frame = wx.Frame(None)
    duck_state = SimpleNamespace(
        enabled=True,
        reduction_db=-12.0,
        threshold_db=-32.0,
        attack_ms=40.0,
        release_ms=350.0,
        spectral_voice_priority=True,
    )
    bus = SimpleNamespace(name="Ambiência", ducking=duck_state)
    project = SimpleNamespace(stems={StemLayer.AMBIENCE: bus})
    ctrl = _FakeController(project=project)
    calls: List[Any] = []

    def _fake_update(req: Any) -> Dict[str, Any]:
        calls.append(req)
        if req.ducking_enabled is not None:
            duck_state.enabled = req.ducking_enabled
        if req.ducking_reduction_db is not None:
            duck_state.reduction_db = req.ducking_reduction_db
        if req.ducking_threshold_db is not None:
            duck_state.threshold_db = req.ducking_threshold_db
        if req.ducking_attack_ms is not None:
            duck_state.attack_ms = req.ducking_attack_ms
        if req.ducking_release_ms is not None:
            duck_state.release_ms = req.ducking_release_ms
        if req.ducking_spectral is not None:
            duck_state.spectral_voice_priority = req.ducking_spectral
        return {"ok": True}

    monkeypatch.setattr("ui_wx.dialogs.ducking_config_dialog.update_stem_parameters", _fake_update)
    dlg = DuckingConfigDialog(frame, ctrl, StemLayer.AMBIENCE)
    try:
        # 0: enabled (bool) -> Space alterna
        dlg._on_key_down(_FakeKeyEvent(wx.WXK_SPACE))
        assert duck_state.enabled is False

        # 1: reduction_db (float) -> Space apenas anuncia; Right/Shift+Left/Ctrl+Right ajustam
        dlg._on_key_down(_FakeKeyEvent(wx.WXK_DOWN))
        assert dlg.selected_index == 1
        prev_calls = len(calls)
        dlg._on_key_down(_FakeKeyEvent(wx.WXK_SPACE))
        assert len(calls) == prev_calls
        dlg._on_key_down(_FakeKeyEvent(wx.WXK_RIGHT))
        assert duck_state.reduction_db == -11.0
        dlg._on_key_down(_FakeKeyEvent(wx.WXK_LEFT, shift=True))
        assert duck_state.reduction_db == -11.5

        # 2: threshold_db, 3: attack_ms, 4: release_ms, 5: spectral_voice_priority
        dlg._on_key_down(_FakeKeyEvent(wx.WXK_DOWN))
        dlg._on_key_down(_FakeKeyEvent(wx.WXK_RIGHT, ctrl=True))
        assert duck_state.threshold_db == -29.0

        dlg._on_key_down(_FakeKeyEvent(wx.WXK_DOWN))
        dlg._on_key_down(_FakeKeyEvent(wx.WXK_RIGHT))
        assert duck_state.attack_ms == 50.0

        dlg._on_key_down(_FakeKeyEvent(wx.WXK_DOWN))
        dlg._on_key_down(_FakeKeyEvent(wx.WXK_LEFT))
        assert duck_state.release_ms == 300.0

        dlg._on_key_down(_FakeKeyEvent(wx.WXK_DOWN))
        dlg._on_key_down(_FakeKeyEvent(wx.WXK_SPACE))
        assert duck_state.spectral_voice_priority is False

        # Seta cima, Reset (R) e fechamento por char_hook
        dlg._on_key_down(_FakeKeyEvent(wx.WXK_UP))
        assert dlg.selected_index == 4
        dlg._on_key_down(_FakeKeyEvent(ord("R")))
        assert duck_state.enabled is True
        assert duck_state.reduction_db == -12.0
        assert duck_state.spectral_voice_priority is True

        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_ESCAPE))
        assert any("padrão de fábrica" in a for a in ctrl.announced)
    finally:
        dlg.Destroy()
        frame.Destroy()


class _DummyTracksDialog(VoiceTracksActionsMixin):
    def __init__(self, ctrl: _FakeController, line: Any, tracks: List[Dict[str, Any]]) -> None:
        self.controller = ctrl
        self._line = line
        self._tracks = tracks
        self.selected_idx = 0
        self.selected_line_ids = [line.id] if line else []
        self._optimistic_gains: Dict[str, float] = {}
        self.open_vst_for_track_target_id = None
        self._closed_handled = False
        self.origin_element_id = "script-list"
        self.origin_panel = "SCRIPT"
        self.origin_control = None
        self.refreshed = 0
        self.closed = False

    def _get_current_line(self) -> Any:
        return self._line

    def _get_tracks(self, line: Any) -> List[Dict[str, Any]]:
        return self._tracks if line else []

    def _get_track_gain_db(self, trk: Dict[str, Any]) -> float:
        return float(trk.get("gain_db", 0.0))

    def _refresh_tracks_list(self) -> None:
        self.refreshed += 1

    def IsModal(self) -> bool:
        return False

    def Close(self) -> None:
        self.closed = True


def test_voice_tracks_actions_all_mutations_silence_and_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    import backend.main as bm

    ctrl = _FakeController()
    line = SimpleNamespace(id="L1", take_mode="SIMULTANEOUS")
    tracks = [
        {"id": "T1", "label": "Voz A", "enabled": True, "gain_db": 0.0, "pan": 0.0},
        {"id": "T2", "label": "Voz B", "enabled": True, "gain_db": -3.0, "pan": 0.5},
    ]
    dlg = _DummyTracksDialog(ctrl, line, tracks)

    monkeypatch.setattr(bm, "toggle_voice_track", lambda req: {"ok": True, "spoken": "Alternada"})
    dlg.action_toggle_track()
    assert ctrl.announced[-1] == "Alternada"

    monkeypatch.setattr(bm, "toggle_voice_track", lambda req: {"ok": False})
    dlg.action_toggle_track()
    assert "Não foi possível" in ctrl.announced[-1]

    monkeypatch.setattr(bm, "set_primary_voice_track", lambda req: {"ok": True, "spoken": "Principal ok"})
    dlg.action_set_primary()
    assert ctrl.announced[-1] == "Principal ok"

    monkeypatch.setattr(bm, "set_voice_track_mode", lambda req: {"ok": True, "spoken": "Modo exclusivo"})
    dlg.action_toggle_mode()
    assert ctrl.announced[-1] == "Modo exclusivo"

    # Ajuste de ganho em silêncio cirúrgico (sem anunciar quando não bate limite)
    before_ann = len(ctrl.announced)
    monkeypatch.setattr(bm, "set_voice_track_gain", lambda req: {"ok": True, "gain_db": 1.0, "hit_limit": False})
    dlg.action_adjust_gain(1.0)
    assert ctrl.silenced == 1
    assert len(ctrl.announced) == before_ann
    assert dlg._optimistic_gains["T1"] == 1.0

    # Quando bate limite, anuncia o limit_spoken
    monkeypatch.setattr(bm, "set_voice_track_gain", lambda req: {"ok": True, "gain_db": 24.0, "hit_limit": True, "limit_spoken": "Teto +24 dB"})
    dlg.action_adjust_gain(3.0)
    assert ctrl.announced[-1] == "Teto +24 dB"

    # Pan em silêncio cirúrgico e erro
    monkeypatch.setattr(bm, "set_voice_track_pan", lambda req: {"ok": True, "hit_limit": True, "limit_spoken": "Centro"})
    dlg.action_adjust_pan(0.1)
    assert ctrl.announced[-1] == "Centro"

    # Auto-espalhamento estéreo com 2 faixas e com 1 faixa
    monkeypatch.setattr(bm, "set_voice_track_pan", lambda req: {"ok": True, "spoken": "Espalhado"})
    dlg.action_spread_stereo(reverse=True)
    assert ctrl.announced[-1] == "Espalhado"

    # Preview solo silencia anunciador
    preview_calls: List[Any] = []
    monkeypatch.setattr(bm, "preview_voice_track", lambda req: preview_calls.append(req))
    dlg.action_preview_solo()
    assert len(preview_calls) == 1

    # Delete faixa quando há 2, depois bloqueio quando resta 1
    monkeypatch.setattr(bm, "delete_voice_track", lambda line_id, track_id: {"ok": True, "spoken": "Removida"})
    dlg.action_delete_track()
    assert ctrl.announced[-1] == "Removida"

    dlg._tracks = [tracks[0]]
    dlg.action_spread_stereo()
    assert "requer 2 ou mais faixas" in ctrl.announced[-1]
    dlg.action_delete_track()
    assert "única faixa" in ctrl.announced[-1]

    # Abrir VST e fechamento
    dlg.action_open_track_vst()
    assert dlg.open_vst_for_track_target_id == "L1::T1"
    assert dlg.closed is True

    dlg._closed_handled = False
    dlg._close_dialog()
    assert any("fechado" in a for a in ctrl.announced)


def test_scene_manager_actions_crud_shortcuts_and_edit_props(monkeypatch: pytest.MonkeyPatch) -> None:
    ctrl = _FakeController()
    sc1 = SimpleNamespace(
        id="S1", title="Abertura", crossfade_ms=500, reverb_wet_pct=20.0,
        spillover_tail_ms=800, intro_preroll_ms=0, outro_postroll_ms=0,
        custom_ir_path=None, music_bridge=False,
    )
    calls: List[str] = []

    dlg = SimpleNamespace(
        ctrl=ctrl,
        scenes=[sc1],
        current_line_id="L1",
        list_ctrl=None,
        _current_scene=lambda: sc1,
        refresh_scenes=lambda preserve_scene_id=None: calls.append(f"refresh:{preserve_scene_id}"),
        _close_cancel=lambda: calls.append("cancel"),
        _move_selection=lambda d: calls.append(f"move:{d}"),
        _reorder_selected_scene=lambda d: calls.append(f"reorder:{d}"),
        _jump_and_close=lambda: calls.append("jump"),
        _create_new_scene=lambda before=False: calls.append(f"create:{before}"),
        _split_at_current_line=lambda: calls.append("split"),
        _merge_selected_scene=lambda: calls.append("merge"),
        _edit_selected_scene=lambda: calls.append("edit"),
        _delete_selected_scene=lambda: calls.append("delete"),
    )

    # Char hook: Escape, Ctrl+Z, Ctrl+Y, Ctrl+Shift+Z
    sma.handle_scene_char_hook(dlg, _FakeKeyEvent(wx.WXK_ESCAPE))
    sma.handle_scene_char_hook(dlg, _FakeKeyEvent(ord("Z"), ctrl=True))
    sma.handle_scene_char_hook(dlg, _FakeKeyEvent(ord("Y"), ctrl=True))
    sma.handle_scene_char_hook(dlg, _FakeKeyEvent(ord("Z"), ctrl=True, shift=True))
    assert "cancel" in calls
    assert any("desfeita" in a.lower() for a in ctrl.announced)
    assert any("refeita" in a.lower() for a in ctrl.announced)

    # List key down: setas, reorder, enter, insert, D, M, F2, Delete
    for evt in (
        _FakeKeyEvent(wx.WXK_DOWN),
        _FakeKeyEvent(wx.WXK_UP),
        _FakeKeyEvent(wx.WXK_UP, alt=True),
        _FakeKeyEvent(ord("]")),
        _FakeKeyEvent(wx.WXK_RETURN),
        _FakeKeyEvent(wx.WXK_INSERT, shift=True),
        _FakeKeyEvent(ord("D")),
        _FakeKeyEvent(ord("M")),
        _FakeKeyEvent(wx.WXK_F2),
        _FakeKeyEvent(wx.WXK_DELETE),
    ):
        sma.handle_scene_list_key_down(dlg, evt)
    for expected in ("move:1", "move:-1", "reorder:-1", "reorder:1", "jump", "create:True", "split", "merge", "edit", "delete"):
        assert expected in calls

    # Funções CRUD reais com stubs de API (limpa fachada para garantir roteamento ao módulo de ações)
    monkeypatch.setattr(sma, "_facade_attr", lambda _name, fallback: fallback)
    monkeypatch.setattr(sma, "api_create_scene", lambda req: {"scene_id": "S2", "spoken": "Criada S2"})
    monkeypatch.setattr(sma, "api_split_scene", lambda req: {"new_scene_id": "S3", "spoken": "Dividida S3"})
    monkeypatch.setattr(sma, "api_merge_scenes", lambda req: {"scene_id": "S1", "spoken": "Fundida S1"})
    monkeypatch.setattr(sma, "api_reorder_scene", lambda req: {"spoken": "Reordenada"})
    monkeypatch.setattr(sma, "api_delete_scene", lambda req: {"next_scene_id": "S2", "spoken": "Excluída"})
    monkeypatch.setattr(sma, "api_update_scene", lambda req: {"spoken": "Atualizada"})
    monkeypatch.setattr(sma, "schedule_safe_focus", lambda *_a, **_kw: None)

    sma.create_new_scene(dlg, before=True)
    sma.split_at_current_line(dlg)
    sma.merge_selected_scene(dlg)
    sma.reorder_selected_scene(dlg, -1)
    sma.delete_selected_scene(dlg)
    assert "refresh:S2" in calls and "refresh:S3" in calls

    # Edição de propriedades com valores válidos e reverb inválido (fallback seguro)
    class _FakeEditDlg:
        presets = ["STUDIO", "CAVE"]
        def __init__(self, *_a: Any, **_kw: Any) -> None:
            self.txt_title = SimpleNamespace(GetValue=lambda: "Caverna Escura")
            self.choice_env = SimpleNamespace(GetSelection=lambda: 1)
            self.txt_xfade = SimpleNamespace(GetValue=lambda: "1200")
            self.txt_reverb_wet = SimpleNamespace(GetValue=lambda: "invalido")
            self.txt_spillover = SimpleNamespace(GetValue=lambda: "1500")
            self.txt_intro_pre = SimpleNamespace(GetValue=lambda: "300")
            self.txt_outro_post = SimpleNamespace(GetValue=lambda: "400")
            self.txt_custom_ir = SimpleNamespace(GetValue=lambda: "ir/caverna.wav")
            self.chk_music_bridge = SimpleNamespace(GetValue=lambda: True)
            self.destroyed = False
        def ShowModal(self) -> int:
            return wx.ID_OK
        def Destroy(self) -> None:
            self.destroyed = True

    monkeypatch.setattr(sma, "SceneEditPropsDialog", _FakeEditDlg)
    sma.edit_selected_scene(dlg)
    assert sc1.reverb_wet_pct == 20.0
    assert sc1.spillover_tail_ms == 1500
    assert sc1.intro_preroll_ms == 300
    assert sc1.outro_postroll_ms == 400
    assert sc1.custom_ir_path == "ir/caverna.wav"
    assert sc1.music_bridge is True


def test_command_palette_executor_all_routes(monkeypatch: pytest.MonkeyPatch) -> None:
    from ui_wx.dialogs.command_palette_executor import execute_palette_command

    deferred: List[tuple] = []
    monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: deferred.append((fn, a, kw)))

    hub_calls: List[tuple] = []
    natural_calls: List[str] = []
    manual_calls: List[str] = []
    export_calls: List[bool] = []
    exit_calls: List[bool] = []

    parent = SimpleNamespace(
        open_user_manual_dialog=lambda q: manual_calls.append(q),
        open_export_dialog=lambda: export_calls.append(True),
        script_panel=SimpleNamespace(set_exit_anchor_point_at_cursor=lambda: exit_calls.append(True)),
    )

    def _make_dlg() -> Any:
        return SimpleNamespace(
            executed_command="",
            closed_code=None,
            on_open_voice_hub=lambda tab, q: hub_calls.append((tab, q)),
            controller=SimpleNamespace(execute_natural_command=lambda cmd: natural_calls.append(cmd)),
            origin_element_id="script-list",
            origin_control=None,
            _finish_close=lambda code: None,
            GetParent=lambda: parent,
            GetTopLevelParent=lambda: parent,
        )

    for cmd in (
        "/criar voz narrador grave",
        "/comunidade brasileiro",
        "/buscar vozes comunidade jovem",
        "/vozes maria",
        "/manual atalhos",
        "/exportar",
        "/parar musica",
        "/gerar sfx trovao distante",
        "/pausa +500ms",
    ):
        dlg = _make_dlg()
        execute_palette_command(dlg, cmd)
        assert dlg.executed_command == cmd

    assert ("DESIGN", "narrador grave") in hub_calls
    assert ("COMMUNITY", "brasileiro") in hub_calls
    assert ("COMMUNITY", "jovem") in hub_calls
    assert ("MY_VOICES", "maria") in hub_calls
    assert "/pausa +500ms" in natural_calls
    assert len(deferred) == 4


def test_voice_filter_dialog_navigation_tab_reset_apply_and_cancel() -> None:
    _ensure_app()
    frame = wx.Frame(None)
    ctrl = _FakeController()
    applied: List[tuple] = []
    dlg = VoiceFilterDialog(
        frame, ctrl, "COMMUNITY", 0, 0, 0, 0, default_lang_idx=0, sort_idx=0,
        on_apply=lambda *args: applied.append(args),
    )
    try:
        from backend.services.voice_catalog_policy import GENDER_FILTERS
        dlg._on_list_key_down(_FakeKeyEvent(wx.WXK_DOWN), dlg.gender_listbox, "Gênero", GENDER_FILTERS)
        assert dlg.gender_listbox.GetSelection() == 1
        dlg._on_list_key_down(_FakeKeyEvent(wx.WXK_HOME), dlg.gender_listbox, "Gênero", GENDER_FILTERS)
        assert dlg.gender_listbox.GetSelection() == 0
        dlg._on_list_key_down(_FakeKeyEvent(wx.WXK_END), dlg.gender_listbox, "Gênero", GENDER_FILTERS)
        assert dlg.gender_listbox.GetSelection() == len(GENDER_FILTERS) - 1

        # Tab avança entre listas e Shift+Tab na primeira lista dá Skip
        tab_evt = _FakeKeyEvent(wx.WXK_TAB)
        dlg._on_list_key_down(tab_evt, dlg.gender_listbox, "Gênero", GENDER_FILTERS)
        assert any("Filtro 2 de 5" in a for a in ctrl.announced)
        back_evt = _FakeKeyEvent(wx.WXK_TAB, shift=True)
        dlg._on_list_key_down(back_evt, dlg.gender_listbox, "Gênero", GENDER_FILTERS)
        assert back_evt.skipped

        # F3 reseta e aplica
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_F3))
        assert len(applied) == 1
        assert applied[0][0] == 0

        # Cancelar com Escape
        dlg._closed_handled = False
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_ESCAPE))
        assert dlg._closed_handled is True
    finally:
        dlg.Destroy()
        frame.Destroy()


def test_voice_change_regen_dialog_keys_digits_and_cancel() -> None:
    from ui_wx.dialogs.voice_regen_dialog import VoiceChangeRegenDialog

    _ensure_app()
    frame = wx.Frame(None)
    ctrl = _FakeController()
    dlg = VoiceChangeRegenDialog(frame, ctrl, "NARRADOR", "Voz Nova", speaker_lines_count=4)
    try:
        dlg._on_key_down(_FakeKeyEvent(wx.WXK_DOWN))
        assert dlg.listbox.GetSelection() == 1
        dlg._on_key_down(_FakeKeyEvent(wx.WXK_END))
        assert dlg.listbox.GetSelection() == 2
        dlg._on_key_down(_FakeKeyEvent(wx.WXK_HOME))
        assert dlg.listbox.GetSelection() == 0

        # Atalho numérico 3 confirma ALL_SPEAKER_LINES
        dlg._on_key_down(_FakeKeyEvent(ord("3")))
        assert dlg.chosen_action == "ALL_SPEAKER_LINES"

        # Escape redefine para KEEP
        dlg._closed_handled = False
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_ESCAPE))
        assert dlg.chosen_action == "KEEP"
    finally:
        dlg.Destroy()
        frame.Destroy()


def test_automation_keyframe_dialog_apply_preview_remove_and_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    from ui_wx.dialogs import automation_keyframe_dialog as akd

    _ensure_app()
    frame = wx.Frame(None)
    kf1 = SimpleNamespace(
        id="KF1", ramp_ms=1000, curve="S_CURVE",
        target_gain_db=-12.0, target_pan=-0.5, lowpass_hz=1200.0, highpass_hz=120.0,
    )
    ev1 = SimpleNamespace(id="EV1", name="Chuva", layer=StemLayer.AMBIENCE, automation_keyframes=[kf1])
    project = SimpleNamespace(selected_word_id="W1", selected_line_id="L1", stems={})
    ctrl = _FakeController(project=project)
    ctrl.find_selected_word_text = lambda: "trovão"
    ctrl.state = SimpleNamespace(
        push_undo=lambda label: None,
        auto_save=lambda: None,
        audio_engine=SimpleNamespace(),
    )

    previews: List[tuple] = []
    removed: List[tuple] = []
    monkeypatch.setattr(akd, "find_scene_events_at_cursor", lambda _p: [ev1])
    monkeypatch.setattr(
        akd,
        "upsert_event_automation_keyframe",
        lambda *_a, **_kw: {"ok": True, "spoken": "Automação aplicada."},
    )
    monkeypatch.setattr(
        akd,
        "preview_automation_ramp",
        lambda _p, _eng, eid, kid: previews.append((eid, kid)),
    )
    monkeypatch.setattr(
        akd,
        "remove_event_automation_keyframe",
        lambda _p, _eng, eid, kid: (removed.append((eid, kid)), {"ok": True, "spoken": "Ponto removido."})[1],
    )

    dlg = akd.AutomationKeyframeDialog(frame, ctrl)
    try:
        assert dlg.list_kfs.GetCount() == 1
        assert "LPF 1200Hz" in dlg.list_kfs.GetString(0)

        # Conversão numérica com vírgula e inválido
        dlg.txt_pan.SetValue("-0,25")
        dlg.txt_lpf.SetValue("invalido")
        assert dlg._opt_float(dlg.txt_pan) == -0.25
        assert dlg._opt_float(dlg.txt_lpf) is None

        # Pré-escuta silencia anunciador
        dlg.list_kfs.SetSelection(0)
        dlg._on_preview()
        assert ctrl.silenced == 1
        assert previews == [("EV1", "KF1")]

        # Remoção com seleção e sem seleção (refresh limpa seleção anterior)
        dlg.list_kfs.SetSelection(0)
        dlg._on_remove()
        assert removed == [("EV1", "KF1")]
        dlg.list_kfs.SetSelection(wx.NOT_FOUND)
        dlg._on_remove()
        assert any("Selecione um ponto" in a for a in ctrl.announced)

        # Aplicar e fechar via char_hook
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_RETURN, ctrl=True))
        assert any("Automação aplicada." in a for a in ctrl.announced)
        dlg._origin_restored = False
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_ESCAPE))
        assert any("Editor de automação fechado." in a for a in ctrl.announced)
    finally:
        dlg.Destroy()
        frame.Destroy()


def test_fx_chain_presets_dialog_nav_save_delete_apply_and_cancel(monkeypatch: pytest.MonkeyPatch) -> None:
    from ui_wx.dialogs import fx_presets_dialog as fpd

    _ensure_app()
    frame = wx.Frame(None)
    bus = SimpleNamespace(name="Vozes")
    project = SimpleNamespace(stems={StemLayer.VOICES: bus})
    ctrl = _FakeController(project=project)

    presets_store = [
        {"id": "p1", "name": "Rádio Antigo", "factory": True, "plugins": [{"id": "eq"}], "description": "Banda estreita"},
        {"id": "p2", "name": "Meu Preset", "factory": False, "plugins": [], "description": "Custom"},
    ]
    saved_names: List[str] = []
    deleted_ids: List[str] = []
    applied_ids: List[str] = []

    monkeypatch.setattr(fpd, "list_vst_chain_presets", lambda: {"presets": list(presets_store)})

    def _fake_save(req: Any) -> Dict[str, Any]:
        saved_names.append(req.name)
        presets_store.append({"id": "p3", "name": req.name, "factory": False, "plugins": [], "description": ""})
        return {"ok": True, "spoken": f"Salvo {req.name}"}

    def _fake_delete(req: Any) -> Dict[str, Any]:
        deleted_ids.append(req.preset_id)
        return {"ok": True, "spoken": "Preset removido."}

    def _fake_apply(req: Any) -> Dict[str, Any]:
        applied_ids.append(req.preset_id)
        return {"ok": True, "spoken": "Preset aplicado!"}

    monkeypatch.setattr(fpd, "save_vst_chain_preset", _fake_save)
    monkeypatch.setattr(fpd, "delete_vst_chain_preset", _fake_delete)
    monkeypatch.setattr(fpd, "apply_vst_chain_preset", _fake_apply)

    dlg = fpd.FxChainPresetsDialog(frame, ctrl, StemLayer.VOICES)
    try:
        assert dlg.list_ctrl.GetItemCount() == 2
        dlg._on_list_key_down(_FakeKeyEvent(wx.WXK_DOWN))
        assert dlg.selected_index == 1
        dlg._on_list_key_down(_FakeKeyEvent(ord("H")))
        assert any("Preset do Usuário" in a for a in ctrl.announced)
        dlg._on_list_key_down(_FakeKeyEvent(wx.WXK_HOME))
        assert dlg.selected_index == 0
        dlg._on_list_key_down(_FakeKeyEvent(wx.WXK_END))
        assert dlg.selected_index == 1

        # Salvar com nome vazio gera nome automático
        dlg.txt_name.SetValue("")
        dlg._on_char_hook(_FakeKeyEvent(ord("S"), ctrl=True))
        assert len(saved_names) == 1
        assert "Cadeia Vozes" in saved_names[0]

        # Excluir e aplicar
        dlg._on_list_key_down(_FakeKeyEvent(wx.WXK_DELETE))
        assert len(deleted_ids) == 1

        dlg._on_list_key_down(_FakeKeyEvent(wx.WXK_RETURN))
        assert len(applied_ids) == 1
        assert dlg.applied_spoken == "Preset aplicado!"

        # Cancelar com Escape
        dlg._origin_restored = False
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_ESCAPE))
        assert any("Presets de cadeia fechado." in a for a in ctrl.announced)
    finally:
        dlg.Destroy()
        frame.Destroy()


def test_sfx_surgical_editor_dialog_parse_preview_save_and_cancel() -> None:
    import numpy as np
    from ui_wx.dialogs.sfx_surgical_dialog import SfxSurgicalEditorDialog

    _ensure_app()
    frame = wx.Frame(None)
    played: List[Any] = []
    audio_buf = np.ones((8000, 2), dtype=np.float32) * 0.25
    ctrl = _FakeController()
    ctrl.active_panel = "SCRIPT"
    ctrl.audio_engine = SimpleNamespace(
        sr=16000,
        _load_wav_cached=lambda path: audio_buf if path else None,
        _play_buffer_nonblocking=lambda buf, **kw: played.append((buf.shape, kw)),
        invalidate_mix_cache=lambda: None,
    )
    ctrl.state = SimpleNamespace(push_undo=lambda _lbl: None, auto_save=lambda reason="": None)
    ev = SimpleNamespace(
        id="EV1", name="Trovão", asset_path="trovao.wav",
        trim_start_ms=10, trim_end_ms=400, sync_point_ms=50,
        pitch_semitones=0.0, speed_ratio=1.0, reverse=False,
        fade_curve="S_CURVE", sidechain_duck_db=0.0, fade_in_ms=20, fade_out_ms=40,
    )

    dlg = SfxSurgicalEditorDialog(frame, ctrl, ev)
    try:
        dlg.txt_pitch.SetValue("+2,5")
        dlg.txt_speed.SetValue("1,25")
        dlg.txt_sidechain.SetValue("-99")  # clamped em -24.0
        dlg.txt_trim_start.SetValue("invalido")
        dlg.chk_reverse.SetValue(True)
        parsed = dlg._parse_values()
        assert parsed["trim_start_ms"] == 0
        assert parsed["pitch_semitones"] == 2.5
        assert parsed["speed_ratio"] == 1.25
        assert parsed["sidechain_duck_db"] == -24.0
        assert parsed["reverse"] is True

        # Prévia silenciosa com áudio e com áudio indisponível
        dlg._preview_surgical()
        assert ctrl.silenced == 1
        assert len(played) == 1

        ev.asset_path = ""
        dlg._preview_surgical()
        assert any("indisponível para prévia" in a for a in ctrl.announced)

        # Salvar via Enter e cancelar via Escape
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_RETURN))
        assert ev.pitch_semitones == 2.5
        assert ev.reverse is True

        dlg._origin_restored = False
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_ESCAPE))
        assert dlg._origin_restored is True
    finally:
        dlg.Destroy()
        frame.Destroy()


def test_preflight_anomaly_and_line_voice_expression_dialogs() -> None:
    from ui_wx.dialogs.studio_diagnostics_dialogs import LineVoiceExpressionDialog, PreflightAndAnomalyDialog

    _ensure_app()
    frame = wx.Frame(None)
    settings = SimpleNamespace(pronunciation_lexicon={"Echosphere": "Eco-sfir"})
    ctrl = _FakeController(project=SimpleNamespace(settings=settings))
    ctrl.active_panel = "SCRIPT"
    ctrl.state = SimpleNamespace(push_undo=lambda _lbl: None, auto_save=lambda reason="": None)

    items = [
        {"severity": "ERRO", "kind": "CLIP", "spoken": "Pico acima de 0 dB na fala 1"},
        {"severity": "AVISO", "kind": "SILENCE", "spoken": "Silêncio longo na fala 2"},
    ]
    pre_dlg = PreflightAndAnomalyDialog(frame, ctrl, "Pré-Voo", items)
    try:
        pre_dlg._on_sel(SimpleNamespace(GetIndex=lambda: 1))
        assert any("2 de 2" in a for a in ctrl.announced)
        pre_dlg._on_key(_FakeKeyEvent(wx.WXK_RETURN))
        assert pre_dlg.jump_item == items[0]
        pre_dlg._on_hook(_FakeKeyEvent(wx.WXK_ESCAPE))
    finally:
        pre_dlg.Destroy()

    act_trk = SimpleNamespace(cache_hash="hash_trk")
    line = SimpleNamespace(
        speaker="MARIA", stability_override=0.5, style_override=0.2,
        speed_override=1.0, cache_hash="hash_line",
        get_active_track=lambda: act_trk,
    )
    expr_dlg = LineVoiceExpressionDialog(frame, ctrl, line)
    try:
        expr_dlg.txt_stability.SetValue("0,85")
        expr_dlg.txt_style.SetValue("invalido")
        expr_dlg.txt_speed.SetValue("1.50")  # clamped em 1.20
        expr_dlg.txt_lexicon.SetValue("NVDA = Ene Vê Dê Á\nlinha_sem_igual\nVoz = Vóz")
        expr_dlg._on_hook(_FakeKeyEvent(wx.WXK_RETURN, ctrl=True))
        assert line.stability_override == 0.5
        assert line.style_override == 0.2
        assert line.cache_hash == "hash_line"

        expr_dlg.txt_style.SetValue("")
        expr_dlg._on_hook(_FakeKeyEvent(wx.WXK_RETURN, ctrl=True))
        assert line.stability_override == 0.85
        assert line.style_override is None
        assert line.speed_override == 1.2
        assert line.cache_hash is None
        assert act_trk.cache_hash is None
        assert settings.pronunciation_lexicon == {"NVDA": "Ene Vê Dê Á", "Voz": "Vóz"}
        expr_dlg._on_hook(_FakeKeyEvent(wx.WXK_ESCAPE))
    finally:
        expr_dlg.Destroy()
        frame.Destroy()


def test_command_palette_dialog_navigation_tab_autocomplete_exec_and_cancel(monkeypatch: pytest.MonkeyPatch) -> None:
    from ui_wx.dialogs import command_palette_dialog as cpd

    _ensure_app()
    frame = wx.Frame(None)
    ctrl = _FakeController()
    executed: List[str] = []
    monkeypatch.setattr(cpd, "execute_palette_command", lambda _d, raw: executed.append(raw))

    dlg = cpd.CommandPaletteDialog(frame, ctrl)
    try:
        assert len(dlg.filtered) > 0
        dlg._on_key_down(_FakeKeyEvent(wx.WXK_DOWN))
        assert dlg.selected_idx == 1
        dlg._on_list_key_down(_FakeKeyEvent(wx.WXK_UP))
        assert dlg.selected_idx == 0

        # Tab autocompleta sugestão
        tab_evt = _FakeKeyEvent(wx.WXK_TAB)
        tab_evt.GetEventObject = lambda: dlg.cmd_input
        dlg._on_key_down(tab_evt)
        assert dlg.cmd_input.GetValue() == dlg.filtered[0]["cmd"]

        # Filtro reduz sugestões e lista seleciona item
        dlg.cmd_input.SetValue("volume")
        dlg._on_text_change(SimpleNamespace())
        assert len(dlg.filtered) >= 1
        dlg.suggestions_list.SetSelection(0)
        dlg._on_list_select(SimpleNamespace())

        # Enter executa via char_hook
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_RETURN))
        assert executed == ["volume"]

        # Cancelar com Escape
        dlg._origin_restored = False
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_ESCAPE))
        assert any("Paleta de comandos fechada." in a for a in ctrl.announced)
    finally:
        dlg.Destroy()
        frame.Destroy()


def test_add_sfx_file_dialog_suggest_layer_preview_audition_and_anchor(monkeypatch: pytest.MonkeyPatch) -> None:
    from ui_wx.dialogs import add_sfx_file_dialog as asd

    _ensure_app()
    frame = wx.Frame(None)
    ctrl = _FakeController()
    monkeypatch.setattr(asd.state.sfx_librarian, "list_builtin_stems", lambda limit=60: [
        {"id": "st1", "name": "Chuva", "category": "Ambiência", "file_path": "chuva_loop.wav"},
    ])
    monkeypatch.setattr(asd.state.sfx_librarian, "inspect_audio_file", lambda _p: {"duration_ms": 5000})
    monkeypatch.setattr(asd, "preview_sfx_isolated", lambda req: {"ok": False, "spoken": "Falha preview"})
    monkeypatch.setattr(asd, "audition_sfx_in_place", lambda req: {"ok": False, "spoken": "Falha audição"})
    monkeypatch.setattr(asd, "anchor_sfx", lambda req: {"ok": True, "event": {"id": "E1"}, "spoken": "Ancorado!"})

    dlg = asd.AddSfxFileDialog(frame, ctrl, word_id="W1", initial_file_path="musica_tema.wav")
    try:
        # Sugestão automática para música -> índice 2
        assert dlg.choice_layer.GetSelection() == 2
        dlg._apply_suggested_layer("chuva_ambiente.wav")
        assert dlg.choice_layer.GetSelection() == 1
        dlg._apply_suggested_layer("passo_curto.wav")
        assert dlg.choice_layer.GetSelection() == 0

        # Selecionar stem interno
        dlg.choice_builtin.SetSelection(1)
        dlg.txt_name.SetValue("")
        dlg._on_builtin_pick(SimpleNamespace())
        assert dlg.txt_path.GetValue() == "chuva_loop.wav"
        assert dlg.txt_name.GetValue() == "Chuva"

        # Preview e audition silenciam anunciador e reportam erro
        dlg._on_preview()
        assert any("Falha preview" in a for a in ctrl.announced)
        dlg._on_audition()
        assert any("Falha audição" in a for a in ctrl.announced)
        assert ctrl.silenced == 2

        # Ancorar com sucesso via Enter
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_RETURN))
        assert dlg.anchored_event == {"id": "E1"}
        assert any("Ancorado!" in a for a in ctrl.announced)

        # Cancelar com Escape
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_ESCAPE))
    finally:
        dlg.Destroy()
        frame.Destroy()


def test_export_project_dialog_subtitles_typeahead_and_sync_export(monkeypatch: pytest.MonkeyPatch) -> None:
    from ui_wx.dialogs.export_dialog import ExportProjectDialog

    _ensure_app()
    frame = wx.Frame(None)
    exported: List[Dict[str, Any]] = []
    project = SimpleNamespace(
        title="Minha História",
        selected_scene_id="S1",
        settings=SimpleNamespace(embed_chapters_on_export=True),
    )
    ctrl = _FakeController(project=project)
    ctrl.active_panel = "SCRIPT"
    ctrl.run_generation_sync = True
    ctrl.export_project = lambda payload: (exported.append(payload), {"spoken": "Master exportado!"})[1]
    monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: fn(*a, **kw))

    dlg = ExportProjectDialog(frame, ctrl)
    try:
        assert dlg.choice_rate is dlg.choice_sr
        assert dlg.subtitles_checklist is dlg.clb_subtitles
        dlg.clb_subtitles.SetSelection(0)
        dlg._on_subtitles_key_down(_FakeKeyEvent(wx.WXK_SPACE))
        assert dlg.clb_subtitles.IsChecked(0) is False
        dlg._on_subtitles_key_down(_FakeKeyEvent(wx.WXK_PAGEDOWN))
        assert dlg.clb_subtitles.GetSelection() >= 1

        char_evt = _FakeKeyEvent(ord("S"))
        char_evt.GetUnicodeKey = lambda: ord("S")
        dlg._on_subtitles_char(char_evt)

        opts = dlg.get_export_options()
        assert opts["scene_id"] == "S1"

        # Exportação síncrona com sucesso
        dlg._do_export()
        assert len(exported) == 1
        assert any("Master exportado!" in a for a in ctrl.announced)
    finally:
        dlg.Destroy()
        frame.Destroy()


def test_unified_search_and_user_manual_dialogs() -> None:
    from ui_wx.dialogs.unified_search_dialog import UnifiedSearchDialog
    from ui_wx.dialogs.user_manual_dialog import UserManualDialog

    _ensure_app()
    frame = wx.Frame(None)
    line1 = SimpleNamespace(id="L1", speaker="ANA", text="Chuva forte lá fora", words=[], editor_comment="Nota")
    scene1 = SimpleNamespace(id="S1", title="Cena 1", lines=[line1], events=[])
    act1 = SimpleNamespace(id="A1", title="Ato 1", scenes=[scene1])
    proj = SimpleNamespace(acts=[act1])
    ctrl = _FakeController(project=proj)

    jumped: List[Dict[str, Any]] = []
    speakers_sel: List[str] = []
    sdlg = UnifiedSearchDialog(
        frame, ctrl, on_jump=jumped.append, on_select_speaker=speakers_sel.append, initial_query="chuva",
    )
    try:
        assert len(sdlg.filtered_matches) >= 1
        assert sdlg.txt_search is sdlg.txt_query
        assert sdlg.list_results is sdlg.results_list
        sdlg._on_query_key_down(_FakeKeyEvent(wx.WXK_DOWN))
        sdlg._on_results_key_down(_FakeKeyEvent(wx.WXK_UP))
        sdlg._on_item_selected(SimpleNamespace(GetIndex=lambda: 0, Skip=lambda: None))
        sdlg._on_jump_click()
        assert len(jumped) == 1
        sdlg._on_select_speaker_click()
        assert speakers_sel == ["ANA"]
        sdlg._on_close_click()
    finally:
        sdlg.Destroy()

    mdlg = UserManualDialog(frame, ctrl, initial_query="volume")
    try:
        assert len(mdlg.filtered_topics) >= 1
        mdlg._on_search_key_down(_FakeKeyEvent(wx.WXK_DOWN))
        mdlg._on_list_key_down(_FakeKeyEvent(wx.WXK_HOME))
        mdlg._on_list_key_down(_FakeKeyEvent(wx.WXK_END))
        mdlg._on_list_key_down(_FakeKeyEvent(wx.WXK_RIGHT))
        mdlg._on_list_key_down(_FakeKeyEvent(wx.WXK_SPACE))
        assert mdlg.copy_selected_command() is True
        assert mdlg.last_copied_text != ""
        mdlg.txt_search.SetValue("zzzinexistentezzz")
        mdlg._apply_filters(announce_count=True)
        assert mdlg.filtered_topics == []
        assert mdlg.copy_selected_command() is False
        mdlg._close_dialog()
    finally:
        mdlg.Destroy()
        frame.Destroy()






