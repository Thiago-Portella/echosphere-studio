"""Cobertura >= 95% para Studio Pro Actions, MainFrame Parts e Clipboard SFX Helper."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional
import pytest
import wx

import backend.main as bm
from backend.models.project import StemLayer
from ui_wx import clipboard_sfx_helper as clip_mod
from ui_wx import studio_pro_actions as pro_mod
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownItem
from ui_wx.main_frame_parts import dialog_launchers as dl_mod
from ui_wx.main_frame_parts import key_hook_router as kh_mod
from ui_wx.main_frame_parts import status_sync as ss_mod


@pytest.fixture(scope="module")
def wx_app() -> wx.App:
    app = wx.App.Get()
    if app is None:
        app = wx.App(redirect=False)
    return app


class _FakeDialog:
    """Dublê de diálogo modal que opcionalmente dispara on_select/on_apply."""

    next_rc: int = wx.ID_OK
    next_jump_item: Optional[Dict[str, Any]] = None
    next_anchored_event: Optional[Dict[str, Any]] = None
    next_selected_item: Optional[CycleDropdownItem] = None
    trigger_on_select_idx: Optional[int] = None
    trigger_on_apply: Optional[tuple[Dict[str, Any], str, str, str]] = None
    instances: List["_FakeDialog"] = []

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.args = args
        self.kwargs = kwargs
        self.destroyed = False
        self.shown = False
        self.jump_item = self.__class__.next_jump_item
        self.anchored_event = self.__class__.next_anchored_event
        self.selected_item = self.__class__.next_selected_item
        self.__class__.instances.append(self)

    def ShowModal(self) -> int:
        self.shown = True
        on_select = self.kwargs.get("on_select")
        items = self.kwargs.get("items") or (self.args[3] if len(self.args) > 3 and isinstance(self.args[3], list) else [])
        idx = self.__class__.trigger_on_select_idx
        if on_select and idx is not None and 0 <= idx < len(items):
            on_select(items[idx])
        on_apply = self.kwargs.get("on_apply")
        if on_apply and self.__class__.trigger_on_apply is not None:
            on_apply(*self.__class__.trigger_on_apply)
        return self.__class__.next_rc

    def Destroy(self) -> None:
        self.destroyed = True


class _FakeFileDialog:
    next_rc: int = wx.ID_OK
    next_path: str = "backup.echo.json"

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.args = args
        self.kwargs = kwargs

    def __enter__(self) -> "_FakeFileDialog":
        return self

    def __exit__(self, *_exc: Any) -> None:
        return None

    def ShowModal(self) -> int:
        return self.__class__.next_rc

    def GetPath(self) -> str:
        return self.__class__.next_path


class _FakeStatusBar:
    def __init__(self) -> None:
        self.slots: Dict[int, str] = {}

    def SetStatusText(self, text: str, idx: int = 0) -> None:
        self.slots[idx] = text


class _FakeNotebook:
    def __init__(self, selection: int = 0) -> None:
        self._sel = selection

    def GetSelection(self) -> int:
        return self._sel

    def SetSelection(self, idx: int) -> None:
        self._sel = idx


class _FakeKeyEvent:
    def __init__(
        self,
        key_code: int,
        ctrl: bool = False,
        shift: bool = False,
        alt: bool = False,
        unicode_key: int = 0,
        event_obj: Any = None,
    ) -> None:
        self._code = key_code
        self._ctrl = ctrl
        self._shift = shift
        self._alt = alt
        self._uni = unicode_key
        self._obj = event_obj
        self.skipped = False

    def GetKeyCode(self) -> int:
        return self._code

    def ControlDown(self) -> bool:
        return self._ctrl

    def ShiftDown(self) -> bool:
        return self._shift

    def AltDown(self) -> bool:
        return self._alt

    def GetUnicodeKey(self) -> int:
        return self._uni

    def GetEventObject(self) -> Any:
        return self._obj

    def Skip(self) -> None:
        self.skipped = True


def _make_stub_frame(tmp_path: Path) -> Any:
    announcements: List[str] = []
    actions: List[Dict[str, Any]] = []
    perf_samples: List[tuple[str, float]] = []
    undo_calls: List[str] = []
    redo_calls: List[str] = []
    playback_calls: List[Dict[str, Any]] = []
    focus_calls: List[tuple[str, bool]] = []
    switch_calls: List[tuple[str, bool]] = []
    cycle_calls: List[int] = []
    key_presses: List[Dict[str, Any]] = []

    word = SimpleNamespace(id="w-1", text="olá")
    line = SimpleNamespace(id="ln-1", speaker="ANA", text="olá mundo", words=[word])
    scene = SimpleNamespace(id="sc-1", title="Cena Abertura", lines=[line], scene_events=[])
    act = SimpleNamespace(id="act-1", title="Ato 1", scenes=[scene])

    project = SimpleNamespace(
        id="proj-1",
        title="Episódio Piloto",
        acts=[act],
        selected_scene_id="sc-1",
        selected_line_id="ln-1",
        selected_word_id="w-1",
        cursor_ms=2500,
        is_playing=False,
        target_lufs=-16.0,
        settings=SimpleNamespace(
            master_gain_db=0.0,
            master_mono_check=False,
            master_ceiling_dbtp=-1.0,
            auto_save_enabled=True,
            auto_save_interval_sec=1.0,
        ),
    )

    state = SimpleNamespace(
        base_dir=tmp_path,
        project=project,
        undo_stack=[{"label": "Editar fala"}],
        redo_stack=[{"label": "Cortar palavra"}],
        telemetry=SimpleNamespace(
            record_perf_sample=lambda name, dt, max_tick_ms=0.0: perf_samples.append((name, dt))
        ),
        project_service=SimpleNamespace(
            current_project_path=tmp_path / "proj-1.echo.json",
            project_repo=SimpleNamespace(load_project=lambda pid: (SimpleNamespace(id=pid, cast=[]), pid)),
            demo_gen=SimpleNamespace(ensure_demo_assets_and_project=lambda: SimpleNamespace(id="proj-echosphere-demo", cast=[])),
            open_project=lambda pid: (SimpleNamespace(id=pid, cast=[]), None),
            export_project_to_json_file=lambda proj, path: path,
        ),
        push_undo=lambda lbl: undo_calls.append(f"push:{lbl}"),
        auto_save=lambda reason="": actions.append({"category": "AUTO_SAVE", "reason": reason}),
    )

    audio_engine = SimpleNamespace(
        invalidate_calls=0,
        invalidate_mix_cache=lambda: setattr(audio_engine, "invalidate_calls", audio_engine.invalidate_calls + 1),
    )

    controller = SimpleNamespace(
        project=project,
        state=state,
        audio_engine=audio_engine,
        active_panel="SCRIPT",
        active_element_id="script-list",
        playhead_ms=0,
        announcements=announcements,
        actions=actions,
        perf_samples=perf_samples,
        undo_calls=undo_calls,
        redo_calls=redo_calls,
        playback_calls=playback_calls,
        key_presses=key_presses,
        silenced=0,
        autosave_synced=0,
        opened_projects=[],
        saved_count=0,
        bug_flags=[],
        telemetry_toggles=0,
        select_word_calls=[],
        announce=lambda msg, priority="assertive", assertive=None: announcements.append(msg),
        silence_announcer=lambda: setattr(controller, "silenced", controller.silenced + 1),
        record_client_action=lambda cat, summ, det=None: actions.append({"category": cat, "summary": summ}),
        record_key_press=lambda **kw: key_presses.append(kw),
        select_word_cursor=lambda wid, ms, lid, sid: controller.select_word_calls.append((wid, ms, lid, sid)),
        undo=lambda: undo_calls.append("undo"),
        redo=lambda: redo_calls.append("redo"),
        list_projects=lambda: [
            {"id": "proj-1", "title": "Atual"},
            {"id": "proj-2", "title": "Episódio 2", "line_count": 12},
        ],
        start_playback=lambda **kw: playback_calls.append(kw),
        set_active_panel=lambda pid, announce_switch=True: setattr(controller, "active_panel", pid),
        open_project=lambda p: controller.opened_projects.append(p),
        save_project=lambda: setattr(controller, "saved_count", controller.saved_count + 1),
        flag_user_bug=lambda note: controller.bug_flags.append(note),
        toggle_telemetry=lambda: setattr(controller, "telemetry_toggles", controller.telemetry_toggles + 1),
        get_all_scenes=lambda: [scene],
        estimate_playhead_ms=lambda: 1250,
        get_queue_status_text=lambda: "Fila vazia",
        is_currently_playing=lambda: project.is_playing,
        _sync_speaker_context=lambda: actions.append({"category": "SYNC_SPEAKER"}),
        sync_autosave_state=lambda: setattr(controller, "autosave_synced", controller.autosave_synced + 1),
    )

    waveform = SimpleNamespace(refreshes=0, Refresh=lambda: setattr(waveform, "refreshes", waveform.refreshes + 1))

    script_panel = SimpleNamespace(
        current_scene=scene,
        current_line=line,
        current_word=word,
        word_idx=0,
        list_ctrl="script_list_ctrl",
        waveform=waveform,
        sync_calls=0,
        focus_calls=0,
        voice_catalog_calls=[],
        scene_manager_jump=False,
        markers_opened=0,
        pub_meta_opened=0,
        handle_key_result=True,
        handled_keys=[],
        space_playback_calls=[],
        sync_from_project=lambda: setattr(script_panel, "sync_calls", script_panel.sync_calls + 1),
        focus_main_control=lambda: setattr(script_panel, "focus_calls", script_panel.focus_calls + 1),
        open_voice_catalog_dialog=lambda **kw: script_panel.voice_catalog_calls.append(kw),
        open_scene_manager_dialog=lambda **kw: script_panel.scene_manager_jump,
        _open_markers_dropdown=lambda: setattr(script_panel, "markers_opened", script_panel.markers_opened + 1),
        open_publication_metadata_dialog=lambda: setattr(script_panel, "pub_meta_opened", script_panel.pub_meta_opened + 1),
        handle_key_event=lambda **kw: (script_panel.handled_keys.append(kw), script_panel.handle_key_result)[1],
        trigger_contextual_space_playback=lambda **kw: script_panel.space_playback_calls.append(kw),
    )

    mixer_panel = SimpleNamespace(sync_calls=0, sync_from_project=lambda: setattr(mixer_panel, "sync_calls", mixer_panel.sync_calls + 1))
    vst_panel = SimpleNamespace(sync_calls=0, sync_from_project=lambda: setattr(vst_panel, "sync_calls", vst_panel.sync_calls + 1))
    settings_panel = SimpleNamespace(
        list_ctrl="settings_list_ctrl",
        handle_key_result=True,
        handled_keys=[],
        handle_key_event=lambda **kw: (settings_panel.handled_keys.append(kw), settings_panel.handle_key_result)[1],
    )

    frame = SimpleNamespace(
        controller=controller,
        script_panel=script_panel,
        mixer_panel=mixer_panel,
        vst_panel=vst_panel,
        settings_panel=settings_panel,
        notebook=_FakeNotebook(0),
        statusbar=_FakeStatusBar(),
        title="",
        _changing_notebook_programmatically=False,
        _last_project_fingerprint="",
        _last_autosave_ts=0.0,
        state_change_calls=0,
        switch_calls=switch_calls,
        focus_calls=focus_calls,
        cycle_calls=cycle_calls,
        dialogs_opened=[],
        SetTitle=lambda t: setattr(frame, "title", t),
        _logger_debug=lambda *a: None,
        switch_to_panel=lambda pid, announce=True: (
            switch_calls.append((pid, announce)),
            setattr(controller, "active_panel", pid),
        ),
        cycle_panel=lambda delta: cycle_calls.append(delta),
        _focus_panel_primary_control=lambda pid, announce=True: focus_calls.append((pid, announce)),
        _on_controller_state_change=lambda: setattr(frame, "state_change_calls", frame.state_change_calls + 1),
        _update_title_and_statusbar=lambda: ss_mod.update_title_and_statusbar(frame),
        _compute_project_fingerprint=lambda: ss_mod.compute_project_fingerprint(frame),
        _is_focus_in_modal_dialog=lambda foc, obj=None: False,
        _is_focus_in_text_input=lambda foc: False,
        _record_key_dispatch_perf=lambda kn, t0: kh_mod.record_key_dispatch_perf(frame, kn, t0),
        open_user_manual_dialog=lambda: frame.dialogs_opened.append("manual"),
        announce_context_help=lambda: frame.dialogs_opened.append("help"),
        _open_unified_sfx_manager=lambda: frame.dialogs_opened.append("sfx_mgr"),
        open_panel_dropdown=lambda: frame.dialogs_opened.append("panel_dd"),
        open_new_project_dialog=lambda: frame.dialogs_opened.append("new_proj"),
        open_project_dialog=lambda: frame.dialogs_opened.append("open_proj"),
        open_export_dialog=lambda: frame.dialogs_opened.append("export"),
        open_voice_profile_builder=lambda: frame.dialogs_opened.append("voice_prof"),
        open_command_palette=lambda: frame.dialogs_opened.append("palette"),
    )
    return frame


# ---------------------------------------------------------------------------
# 1. studio_pro_actions.py
# ---------------------------------------------------------------------------


def test_studio_pro_actions_preflight_anomalies_history_cast_and_echopack(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    frame = _make_stub_frame(tmp_path)
    _FakeDialog.instances.clear()
    monkeypatch.setattr(pro_mod, "PreflightAndAnomalyDialog", _FakeDialog)
    monkeypatch.setattr(pro_mod, "CycleDropdownDialog", _FakeDialog)
    monkeypatch.setattr(pro_mod, "schedule_safe_focus", lambda _ctrl: None)
    monkeypatch.setattr(wx, "FileDialog", _FakeFileDialog)
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: None))

    # Preflight vazio e com salto
    monkeypatch.setattr(pro_mod, "run_preflight_check", lambda *_a: {"items": [], "spoken": "Tudo certo."})
    pro_mod.open_preflight_dialog(frame)
    assert frame.controller.announcements[-1] == "Tudo certo."

    monkeypatch.setattr(
        pro_mod,
        "run_preflight_check",
        lambda *_a: {"items": [{"scene_id": "sc-1", "line_id": "ln-1", "word_id": "w-1", "timestamp_ms": 900, "spoken": "Clip"}], "spoken": "1 item"},
    )
    _FakeDialog.next_rc = wx.ID_OK
    _FakeDialog.next_jump_item = {"scene_id": "sc-1", "line_id": "ln-1", "word_id": "w-1", "timestamp_ms": 900, "spoken": "Clip"}
    pro_mod.open_preflight_dialog(frame)
    assert frame.controller.select_word_calls[-1] == ("w-1", 900, "ln-1", "sc-1")
    assert "Cursor movido para: Clip" == frame.controller.announcements[-1]

    # Anomalias vazio e com salto
    monkeypatch.setattr(pro_mod, "inspect_mix_anomalies", lambda *_a: {"items": [], "spoken": "Mix limpa."})
    pro_mod.open_mix_anomalies_dialog(frame)
    assert frame.controller.announcements[-1] == "Mix limpa."

    monkeypatch.setattr(pro_mod, "inspect_mix_anomalies", lambda *_a: {"items": [{"spoken": "Pico"}], "spoken": "1"})
    _FakeDialog.next_jump_item = {"spoken": "Pico"}
    pro_mod.open_mix_anomalies_dialog(frame)
    assert "Cursor movido para: Pico" == frame.controller.announcements[-1]

    # Undo/Redo history vazio e com seleção de redo e undo
    frame.controller.state.undo_stack = []
    frame.controller.state.redo_stack = []
    pro_mod.open_undo_history_dialog(frame)
    assert "vazio" in frame.controller.announcements[-1]

    frame.controller.state.undo_stack = [{"label": "Ação 1"}]
    frame.controller.state.redo_stack = [{"label": "Ação R1"}]
    _FakeDialog.trigger_on_select_idx = 0
    pro_mod.open_undo_history_dialog(frame)
    assert "redo" in frame.controller.redo_calls
    _FakeDialog.trigger_on_select_idx = 1
    pro_mod.open_undo_history_dialog(frame)
    assert "undo" in frame.controller.undo_calls

    # Importar Bíblia de Elenco
    monkeypatch.setattr(pro_mod, "import_cast_bible_from_project", lambda *_a: {"spoken": "Elenco importado."})
    _FakeDialog.trigger_on_select_idx = 0
    pro_mod.open_import_cast_bible_dialog(frame)
    assert frame.controller.announcements[-1] == "Elenco importado."
    assert frame.controller.audio_engine.invalidate_calls >= 1

    frame.controller.list_projects = lambda: [{"id": "proj-1", "title": "Só atual"}]
    pro_mod.open_import_cast_bible_dialog(frame)
    assert "Nenhum outro projeto" in frame.controller.announcements[-1]

    # Exportar e importar echopack
    _FakeFileDialog.next_rc = wx.ID_OK
    _FakeFileDialog.next_path = str(tmp_path / "ep.echopack")
    monkeypatch.setattr(pro_mod, "export_portable_echopack", lambda *_a: {"spoken": "Pacote exportado."})
    pro_mod.export_echopack_dialog(frame)
    assert frame.controller.announcements[-1] == "Pacote exportado."

    new_proj = SimpleNamespace(id="proj-imp", title="Importado")
    monkeypatch.setattr(
        pro_mod,
        "import_portable_echopack",
        lambda *_a: {"ok": True, "project": new_proj, "spoken": "Pacote importado."},
    )
    pro_mod.import_echopack_dialog(frame)
    assert frame.controller.state.project is new_proj
    assert frame.controller.announcements[-1] == "Pacote importado."


def test_studio_pro_actions_mixer_keys_and_word_comping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    frame = _make_stub_frame(tmp_path)
    monkeypatch.setattr(pro_mod, "CycleDropdownDialog", _FakeDialog)
    monkeypatch.setattr(
        pro_mod,
        "update_master_bus_config",
        lambda proj, _eng, gain_db=None, mono_check=None, ceiling_dbtp=None, target_lufs=None: (
            setattr(proj.settings, "master_gain_db", gain_db if gain_db is not None else proj.settings.master_gain_db),
            setattr(proj.settings, "master_mono_check", mono_check if mono_check is not None else proj.settings.master_mono_check),
            setattr(proj.settings, "master_ceiling_dbtp", ceiling_dbtp if ceiling_dbtp is not None else proj.settings.master_ceiling_dbtp),
            {"spoken": "Master atualizado."},
        )[-1],
    )
    monkeypatch.setattr(pro_mod, "toggle_ab_comparison_slot", lambda *_a: {"spoken": "Slot B ativo."})
    monkeypatch.setattr(pro_mod, "inspect_mix_anomalies", lambda *_a: {"items": [], "spoken": "Sem anomalias."})

    mixer = SimpleNamespace(
        controller=frame.controller,
        selected_idx=0,
        list_ctrl="mixer_list",
        sync_calls=0,
        announced_layer=0,
        sync_from_project=lambda: setattr(mixer, "sync_calls", mixer.sync_calls + 1),
        announce_current_layer=lambda: setattr(mixer, "announced_layer", mixer.announced_layer + 1),
        GetTopLevelParent=lambda: frame,
    )

    assert pro_mod.handle_mixer_pro_key(mixer, ord("5"), False, False, False) is True
    assert mixer.selected_idx == 4
    assert pro_mod.handle_mixer_pro_key(mixer, ord("H"), False, True, False) is True
    assert pro_mod.handle_mixer_pro_key(mixer, ord("B"), False, False, False) is True
    assert frame.controller.announcements[-1] == "Slot B ativo."

    # Ajuste de ganho no Master até bater no teto (+12 dB) e piso (-24 dB)
    frame.controller.project.settings.master_gain_db = 11.5
    assert pro_mod.handle_mixer_pro_key(mixer, wx.WXK_RIGHT, False, False, False) is True
    assert "máximo" in frame.controller.announcements[-1]
    assert len(frame.controller.playback_calls) == 1

    frame.controller.project.settings.master_gain_db = -23.8
    assert pro_mod.handle_mixer_pro_key(mixer, wx.WXK_LEFT, False, True, False) is True
    assert "mínimo" in frame.controller.announcements[-1]

    # Mono check, ciclo de teto e dropdown LUFS
    assert pro_mod.handle_mixer_pro_key(mixer, ord("M"), False, False, False) is True
    assert frame.controller.project.settings.master_mono_check is True
    assert pro_mod.handle_mixer_pro_key(mixer, ord("D"), False, False, False) is True
    _FakeDialog.trigger_on_select_idx = 1
    assert pro_mod.handle_mixer_pro_key(mixer, wx.WXK_RETURN, False, False, False) is True
    assert frame.controller.announcements[-1] == "Master atualizado."
    assert pro_mod.handle_mixer_pro_key(mixer, ord("X"), False, False, False) is False

    # Comping: < 2 takes, 2 takes (direto), 3 takes (seletor)
    comp_calls: List[str] = []
    monkeypatch.setattr(
        pro_mod,
        "comp_selected_words_from_take",
        lambda _p, _e, _lid, tid, *_rest, **_kw: (comp_calls.append(tid), {"spoken": f"Comp {tid}"})[1],
    )
    t1 = SimpleNamespace(id="t1", label="Take 1", speaker="ANA", duration_ms=1000, audio_file_path="a.wav")
    t2 = SimpleNamespace(id="t2", label="Take 2", speaker="ANA", duration_ms=1100, audio_file_path="b.wav")
    t3 = SimpleNamespace(id="t3", label="Take 3", speaker="ANA", duration_ms=1200, audio_file_path="c.wav")

    sp = SimpleNamespace(
        controller=frame.controller,
        list_ctrl="script_list",
        sync_from_project=lambda: None,
    )
    line_one = SimpleNamespace(id="ln-1", speaker="ANA", voice_tracks=[t1], get_active_track=lambda: t1)
    pro_mod.trigger_script_word_comping(sp, line_one, "w1", "w2")
    assert "2 ou mais takes" in frame.controller.announcements[-1]

    line_two = SimpleNamespace(id="ln-1", speaker="ANA", voice_tracks=[t1, t2], get_active_track=lambda: t1)
    pro_mod.trigger_script_word_comping(sp, line_two, "w1", "w2")
    assert comp_calls == ["t2"]

    line_three = SimpleNamespace(id="ln-1", speaker="ANA", voice_tracks=[t1, t2, t3], get_active_track=lambda: t1)
    _FakeDialog.trigger_on_select_idx = 1
    pro_mod.trigger_script_word_comping(sp, line_three, "w1", "w2")
    assert comp_calls == ["t2", "t3"]


# ---------------------------------------------------------------------------
# 2. dialog_launchers.py
# ---------------------------------------------------------------------------


def test_dialog_launchers_all_launchers_and_announcements(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    frame = _make_stub_frame(tmp_path)
    _FakeDialog.instances.clear()
    _FakeDialog.trigger_on_select_idx = 1
    _FakeDialog.trigger_on_apply = ({}, "Adult male voice", "male", "middle_aged")
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: None))
    monkeypatch.setattr(wx, "FileDialog", _FakeFileDialog)
    monkeypatch.setattr(dl_mod, "CycleDropdownDialog", _FakeDialog)
    monkeypatch.setattr(dl_mod, "CommandPaletteDialog", _FakeDialog)
    monkeypatch.setattr(dl_mod, "NewProjectDialog", _FakeDialog)
    monkeypatch.setattr(dl_mod, "OpenProjectDialog", _FakeDialog)
    monkeypatch.setattr(dl_mod, "ImportAudioDialog", _FakeDialog)
    monkeypatch.setattr(dl_mod, "VoiceProfileBuilderDialog", _FakeDialog)
    monkeypatch.setattr(dl_mod, "schedule_safe_focus", lambda _c: None)
    monkeypatch.setattr(
        dl_mod,
        "_resolve",
        lambda name, fb: _FakeDialog if name in ("ExportProjectDialog", "UserManualDialog") else fb,
    )

    dl_mod.open_panel_dropdown(frame)
    assert frame.switch_calls[-1] == ("MIXER", True)

    dl_mod.open_command_palette(frame)
    dl_mod.open_new_project_dialog(frame)
    dl_mod.open_project_dialog(frame)
    dl_mod.open_export_dialog(frame)

    _FakeFileDialog.next_rc = wx.ID_OK
    _FakeFileDialog.next_path = str(tmp_path / "meu.echo.json")
    dl_mod.export_project_backup_dialog(frame)
    assert "Backup exportado em: meu.echo.json." == frame.controller.announcements[-1]

    dl_mod.import_project_backup_dialog(frame)
    assert frame.controller.opened_projects[-1] == str(tmp_path / "meu.echo.json")

    frame.controller.active_panel = "MIXER"
    frame.script_panel.scene_manager_jump = False
    dl_mod.open_scene_manager_dialog(frame)
    assert frame.controller.active_panel == "MIXER"

    dl_mod.open_import_audio_dialog(frame)
    orig_line = frame.script_panel.current_line
    frame.script_panel.current_line = None
    before = len(_FakeDialog.instances)
    dl_mod.open_import_audio_dialog(frame)
    assert len(_FakeDialog.instances) == before
    frame.script_panel.current_line = orig_line

    dl_mod.open_voice_profile_builder(frame)
    assert frame.script_panel.voice_catalog_calls[-1]["initial_tab"] == "DESIGN"
    assert frame.script_panel.voice_catalog_calls[-1]["initial_prompt"] == "Adult male voice"

    dl_mod.open_unified_sfx_manager(frame)
    assert frame.script_panel.markers_opened == 1

    dl_mod.open_user_manual_dialog(frame, initial_query="ducking")
    dl_mod.announce_context_help(frame)
    assert "Shift+F1" in frame.controller.announcements[-1]

    dl_mod.announce_version_info(frame)
    assert "versão" in frame.controller.announcements[-1]

    # Exercita _resolve real sem monkeypatch
    monkeypatch.undo()
    assert dl_mod._resolve("NonExistentAttrForTest", "fallback_val") == "fallback_val"


# ---------------------------------------------------------------------------
# 3. key_hook_router.py
# ---------------------------------------------------------------------------


def test_key_hook_router_modal_text_perf_and_all_hotkeys(
    wx_app: wx.App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    frame = _make_stub_frame(tmp_path)
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: None))
    monkeypatch.setattr(kh_mod, "_resolve", lambda _n, fb: fb)
    monkeypatch.setattr(kh_mod, "safe_focus", lambda _c: None)

    # Verifica is_focus_in_modal_dialog e is_focus_in_text_input com controles wx leves
    top_frame = wx.Frame(None)
    try:
        txt = wx.TextCtrl(top_frame)
        dlg = wx.Dialog(top_frame)
        try:
            child_btn = wx.Button(dlg)
            assert kh_mod.is_focus_in_text_input(txt) is True
            assert kh_mod.is_focus_in_text_input(child_btn) is False
            assert kh_mod.is_focus_in_modal_dialog(child_btn) is True
            assert kh_mod.is_focus_in_modal_dialog(txt) is False
        finally:
            dlg.Destroy()
    finally:
        top_frame.Destroy()
        wx.YieldIfNeeded()

    # Perf sample >= 20ms
    kh_mod.record_key_dispatch_perf(frame, "F9", 0.0)
    assert any(name == "KEY_F9" for name, _ in frame.controller.perf_samples)

    # Tecla modificadora isolada -> Skip
    ev_mod = _FakeKeyEvent(wx.WXK_CONTROL)
    kh_mod.handle_main_frame_char_hook(frame, ev_mod)  # type: ignore[arg-type]
    assert ev_mod.skipped is True

    # Ctrl+Shift+Z abre histórico
    opened_hist: List[bool] = []
    monkeypatch.setattr(pro_mod, "open_undo_history_dialog", lambda _f: opened_hist.append(True))
    kh_mod.handle_main_frame_char_hook(frame, _FakeKeyEvent(ord("Z"), ctrl=True, shift=True))  # type: ignore[arg-type]
    assert opened_hist == [True]

    # F12 bug flag
    kh_mod.handle_main_frame_char_hook(frame, _FakeKeyEvent(wx.WXK_F12))  # type: ignore[arg-type]
    assert len(frame.controller.bug_flags) == 1

    # Foco em modal -> Skip
    frame._is_focus_in_modal_dialog = lambda *_a: True
    ev_modal = _FakeKeyEvent(ord("A"))
    kh_mod.handle_main_frame_char_hook(frame, ev_modal)  # type: ignore[arg-type]
    assert ev_modal.skipped is True
    frame._is_focus_in_modal_dialog = lambda *_a: False

    # F1 / Shift+F1, Ctrl+Shift+D, Alt+M, Alt+1..5, F6 / Shift+F6 / Ctrl+F6
    kh_mod.handle_main_frame_char_hook(frame, _FakeKeyEvent(wx.WXK_F1))  # type: ignore[arg-type]
    kh_mod.handle_main_frame_char_hook(frame, _FakeKeyEvent(wx.WXK_F1, shift=True))  # type: ignore[arg-type]
    assert frame.dialogs_opened[-2:] == ["help", "manual"]

    kh_mod.handle_main_frame_char_hook(frame, _FakeKeyEvent(ord("D"), ctrl=True, shift=True))  # type: ignore[arg-type]
    assert frame.controller.telemetry_toggles == 1

    kh_mod.handle_main_frame_char_hook(frame, _FakeKeyEvent(ord("M"), alt=True))  # type: ignore[arg-type]
    assert frame.script_panel.pub_meta_opened == 1

    kh_mod.handle_main_frame_char_hook(frame, _FakeKeyEvent(ord("2"), alt=True))  # type: ignore[arg-type]
    assert frame.dialogs_opened[-1] == "sfx_mgr"
    kh_mod.handle_main_frame_char_hook(frame, _FakeKeyEvent(ord("3"), alt=True))  # type: ignore[arg-type]
    assert frame.controller.active_panel == "MIXER"

    kh_mod.handle_main_frame_char_hook(frame, _FakeKeyEvent(wx.WXK_F6))  # type: ignore[arg-type]
    kh_mod.handle_main_frame_char_hook(frame, _FakeKeyEvent(wx.WXK_F6, shift=True))  # type: ignore[arg-type]
    kh_mod.handle_main_frame_char_hook(frame, _FakeKeyEvent(wx.WXK_F6, ctrl=True))  # type: ignore[arg-type]
    assert frame.cycle_calls == [1, -1]
    assert frame.dialogs_opened[-1] == "panel_dd"

    # F9, Ctrl+Z/Y/S/N/O/E/P, '/' e F10
    preflight_called: List[bool] = []
    monkeypatch.setattr(pro_mod, "open_preflight_dialog", lambda _f: preflight_called.append(True))
    kh_mod.handle_main_frame_char_hook(frame, _FakeKeyEvent(wx.WXK_F9))  # type: ignore[arg-type]
    assert preflight_called == [True]

    for ch in ("Z", "Y", "S", "N", "O", "E", "P"):
        kh_mod.handle_main_frame_char_hook(frame, _FakeKeyEvent(ord(ch), ctrl=True))  # type: ignore[arg-type]
    assert frame.controller.saved_count == 1
    assert {"new_proj", "open_proj", "export", "voice_prof"}.issubset(set(frame.dialogs_opened))

    kh_mod.handle_main_frame_char_hook(frame, _FakeKeyEvent(ord("/")))  # type: ignore[arg-type]
    assert frame.dialogs_opened[-1] == "palette"

    ev_f10 = _FakeKeyEvent(wx.WXK_F10)
    kh_mod.handle_main_frame_char_hook(frame, ev_f10)  # type: ignore[arg-type]
    assert ev_f10.skipped is True

    # Painel SCRIPT: Alt não mapeado faz Skip; Space despacha para script_panel
    frame.controller.active_panel = "SCRIPT"
    ev_alt_x = _FakeKeyEvent(ord("X"), alt=True)
    kh_mod.handle_main_frame_char_hook(frame, ev_alt_x)  # type: ignore[arg-type]
    assert ev_alt_x.skipped is True

    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: frame))
    kh_mod.handle_main_frame_char_hook(frame, _FakeKeyEvent(wx.WXK_SPACE))  # type: ignore[arg-type]
    assert len(frame.script_panel.handled_keys) == 1

    # Painel SETTINGS: Tab na lista faz Skip; tecla normal despacha para settings_panel
    frame.controller.active_panel = "SETTINGS"
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: frame.settings_panel.list_ctrl))
    ev_tab = _FakeKeyEvent(wx.WXK_TAB)
    kh_mod.handle_main_frame_char_hook(frame, ev_tab)  # type: ignore[arg-type]
    assert ev_tab.skipped is True

    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: frame))
    kh_mod.handle_main_frame_char_hook(frame, _FakeKeyEvent(wx.WXK_DOWN))  # type: ignore[arg-type]
    assert len(frame.settings_panel.handled_keys) == 1

    # Painel MIXER: Espaço aciona reprodução contextual
    frame.controller.active_panel = "MIXER"
    kh_mod.handle_main_frame_char_hook(frame, _FakeKeyEvent(wx.WXK_SPACE, shift=True))  # type: ignore[arg-type]
    assert frame.script_panel.space_playback_calls[-1] == {"loop": True, "ctrl": False}


# ---------------------------------------------------------------------------
# 4. status_sync.py
# ---------------------------------------------------------------------------


def test_status_sync_fingerprint_statusbar_state_change_timer_and_switch(tmp_path: Path) -> None:
    frame = _make_stub_frame(tmp_path)

    fp = ss_mod.compute_project_fingerprint(frame)
    assert fp == "proj-1:Episódio Piloto:1:1:ln-1"

    orig_get_scenes = frame.controller.get_all_scenes
    frame.controller.get_all_scenes = lambda: (_ for _ in ()).throw(RuntimeError("boom"))
    assert ss_mod.compute_project_fingerprint(frame) == ""
    frame.controller.get_all_scenes = orig_get_scenes

    ss_mod.update_title_and_statusbar(frame)
    assert "Episódio Piloto" in frame.title
    assert 'Palavra "olá"' in frame.statusbar.slots[2]

    frame.script_panel.current_word = None
    ss_mod.update_title_and_statusbar(frame)
    assert frame.statusbar.slots[2] == "Cursor: Vazio"

    frame.controller.active_panel = "MIXER"
    ss_mod.on_controller_state_change(frame)
    assert frame.notebook.GetSelection() == 1
    assert frame.script_panel.sync_calls >= 1
    assert frame.mixer_panel.sync_calls >= 1
    assert frame.vst_panel.sync_calls >= 1

    # Timer tick: tocando -> pausou -> mudança de fingerprint -> autosave
    frame.controller.project.is_playing = True
    ss_mod.on_timer_tick(frame, None)  # type: ignore[arg-type]
    assert frame.controller.playhead_ms == 1250
    assert frame.script_panel.waveform.refreshes == 1
    assert frame.controller.autosave_synced == 1

    frame.controller.is_currently_playing = lambda: False
    frame._last_project_fingerprint = "old-fp"
    frame._last_autosave_ts = 0.0
    ss_mod.on_timer_tick(frame, None)  # type: ignore[arg-type]
    assert frame.controller.autosave_synced == 2
    assert frame.state_change_calls >= 1

    # on_controller_state_change com frame falso retorna cedo
    ss_mod.on_controller_state_change(None)  # type: ignore[arg-type]

    # switch_to_panel inválido, já selecionado e troca válida
    ss_mod.switch_to_panel(frame, "INEXISTENTE")
    frame.controller.active_panel = "MIXER"
    frame.notebook.SetSelection(1)
    ss_mod.switch_to_panel(frame, "MIXER", announce=False)
    assert frame.focus_calls[-1] == ("MIXER", False)

    ss_mod.switch_to_panel(frame, "VST_RACK", announce=True)
    assert frame.notebook.GetSelection() == 2
    assert frame.controller.active_panel == "VST_RACK"


# ---------------------------------------------------------------------------
# 5. clipboard_sfx_helper.py
# ---------------------------------------------------------------------------


def test_clipboard_sfx_helper_all_flows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    try:
        clip_mod.set_clipboard_fallback_for_test("texto teste")
        assert clip_mod.write_clipboard_text("novo") is True
        assert clip_mod.read_clipboard_payload() == ([], "novo")

        # Testa leitura/gravação via TheClipboard simulado
        clip_mod.set_clipboard_fallback_for_test(None)

        class _FakeClipboard:
            def __init__(self) -> None:
                self.opened = False
                self.text = ""
                self.files: List[str] = []

            def Open(self) -> bool:
                self.opened = True
                return True

            def Close(self) -> None:
                self.opened = False

            def SetData(self, obj: Any) -> None:
                self.text = obj.GetText()

            def Flush(self) -> None:
                return None

            def IsSupported(self, fmt: Any) -> bool:
                return True

            def GetData(self, obj: Any) -> bool:
                if hasattr(obj, "AddFile"):
                    for f in self.files:
                        obj.AddFile(f)
                    return bool(self.files)
                obj.SetText(self.text)
                return bool(self.text)

        fake_cb = _FakeClipboard()
        fake_cb.files = [str(tmp_path / "som.wav")]
        monkeypatch.setattr(wx, "TheClipboard", fake_cb)
        assert clip_mod.write_clipboard_text("ola") is True
        files_out, text_out = clip_mod.read_clipboard_payload()
        assert files_out == [str(tmp_path / "som.wav")]
        assert text_out == "ola"

        # Fallback quando TheClipboard lança exceção
        monkeypatch.setattr(wx, "TheClipboard", SimpleNamespace(Open=lambda: (_ for _ in ()).throw(RuntimeError("no cb"))))
        assert clip_mod.write_clipboard_text("fallback_mem") is False
        assert clip_mod.read_clipboard_payload() == ([], "fallback_mem")

        # Handlers de ScriptPanel
        frame = _make_stub_frame(tmp_path)
        ev1 = SimpleNamespace(
            id="ev-1",
            name="Chuva",
            layer=StemLayer.AMBIENCE,
            muted=False,
            anchor_word_id="w-1",
            end_anchor_word_id=None,
        )
        ev2 = SimpleNamespace(
            id="ev-2",
            name="Música",
            layer=StemLayer.MUSIC,
            muted=False,
            anchor_word_id="w-1",
            end_anchor_word_id="w-1",
        )
        scene = frame.script_panel.current_scene
        line = frame.script_panel.current_line
        word = frame.script_panel.current_word
        inserted_texts: List[str] = []
        refreshed = [0]

        panel = SimpleNamespace(
            controller=frame.controller,
            current_scene=scene,
            current_line=line,
            current_word=word,
            list_ctrl="script_list",
            selection=None,
            resolve_selection=lambda sel: sel,
            GetTopLevelParent=lambda: frame,
            sync_from_project=lambda: refreshed.__setitem__(0, refreshed[0] + 1),
            open_insert_lines_dialog=lambda _pos, initial_text="": inserted_texts.append(initial_text),
            _refresh_ui=lambda: refreshed.__setitem__(0, refreshed[0] + 1),
        )

        # Ctrl+C SFX
        monkeypatch.setattr(
            bm,
            "copy_anchored_sfx_event",
            lambda req: {"ok": True, "clipboard_payload": f"{clip_mod.CLIPBOARD_SFX_PREFIX}ev1", "spoken": "SFX copiado."},
        )
        assert clip_mod.handle_script_copy_sfx(panel) is True
        assert frame.controller.announcements[-1] == "SFX copiado."

        # Ctrl+Shift+C texto: palavras, linhas, linha atual e vazio
        panel.selection = {"kind": "words", "words": [SimpleNamespace(text="bom"), SimpleNamespace(text="dia")]}
        clip_mod.handle_script_copy_text(panel)
        assert "copiado" in frame.controller.announcements[-1]

        panel.selection = {"kind": "lines", "lines": [SimpleNamespace(speaker="ANA", text="[sad] Oi")]}
        clip_mod.handle_script_copy_text(panel)
        assert "copiado" in frame.controller.announcements[-1]

        panel.selection = None
        clip_mod.handle_script_copy_text(panel)
        assert "copiado" in frame.controller.announcements[-1]

        panel.current_line = None
        clip_mod.handle_script_copy_text(panel)
        assert "Nenhum texto" in frame.controller.announcements[-1]
        panel.current_line = line

        # Ctrl+V: diálogo de arquivo, clone SFX, texto de diálogo e vazio
        _FakeDialog.next_rc = wx.ID_OK
        _FakeDialog.next_anchored_event = {"id": "ev-new"}
        monkeypatch.setattr(clip_mod, "AddSfxFileDialog", _FakeDialog)
        clip_mod.handle_script_paste(panel, open_dialog=True, files_override=["som.wav"])
        assert refreshed[0] >= 1

        monkeypatch.setattr(
            bm,
            "paste_sfx_at_cursor",
            lambda req: {"ok": True, "event": {"id": "ev-clone"}, "spoken": "Clone colado."},
        )
        clip_mod.handle_script_paste(panel, files_override=[], text_override=f"{clip_mod.CLIPBOARD_SFX_PREFIX}abc")
        assert frame.controller.announcements[-1] == "Clone colado."

        clip_mod.handle_script_paste(panel, files_override=[], text_override="ANA: Olá mundo")
        assert inserted_texts == ["ANA: Olá mundo"]

        clip_mod.handle_script_paste(panel, files_override=[], text_override="   ")
        assert "Área de transferência vazia" in frame.controller.announcements[-1]

        # SceneEventsManagerDialog copy/paste
        dlg_refreshed: List[str] = []
        dlg_stub = SimpleNamespace(
            ctrl=SimpleNamespace(
                announce=frame.controller.announce,
                record_telemetry=lambda cat, summ, active_element_id="": frame.controller.actions.append({"category": cat}),
            ),
            current_event=None,
            scene_id="sc-1",
            refresh_events=lambda preserve_event_id="": dlg_refreshed.append(preserve_event_id),
        )
        clip_mod.handle_scene_events_copy(dlg_stub)
        assert "Nenhum efeito selecionado" in frame.controller.announcements[-1]

        dlg_stub.current_event = ev1
        clip_mod.handle_scene_events_copy(dlg_stub)
        assert frame.controller.announcements[-1] == "SFX copiado."

        clip_mod.handle_scene_events_paste(dlg_stub, files_override=[], text_override="sem audio")
        assert "Nenhum efeito copiado" in frame.controller.announcements[-1]

        clip_mod.handle_scene_events_paste(dlg_stub, files_override=[], text_override=f"{clip_mod.CLIPBOARD_SFX_PREFIX}x")
        assert dlg_refreshed == ["ev-clone"]

        # Alt+E: sem candidatos, 1 candidato (marcar e limpar), 2+ candidatos (CycleDropdownDialog)
        scene.scene_events = []
        clip_mod.handle_alt_e_exit_point(panel)
        assert "Nenhum fundo musical" in frame.controller.announcements[-1]

        monkeypatch.setattr(bm, "update_anchored_sfx_event", lambda req: {"ok": True})
        scene.scene_events = [ev1]
        clip_mod.handle_alt_e_exit_point(panel)
        assert "ancorado na palavra 'olá'" in frame.controller.announcements[-1]

        ev1.end_anchor_word_id = "w-1"
        clip_mod.handle_alt_e_exit_point(panel)
        assert "Ponto de saída removido" in frame.controller.announcements[-1]

        scene.scene_events = [ev1, ev2]
        _FakeDialog.next_rc = wx.ID_OK
        _FakeDialog.next_selected_item = CycleDropdownItem(id="1", label="Música")
        monkeypatch.setattr(clip_mod, "CycleDropdownDialog", _FakeDialog)
        clip_mod.handle_alt_e_exit_point(panel)
        assert "Ponto de saída removido de 'Música'" in frame.controller.announcements[-1]
    finally:
        clip_mod.set_clipboard_fallback_for_test(None)
