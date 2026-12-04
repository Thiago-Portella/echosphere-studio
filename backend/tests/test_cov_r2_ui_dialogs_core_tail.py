"""Testes unitários de cobertura para diálogos e núcleo wxPython (R2 tail)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional
import pytest
import wx

import backend.main as bm
from backend.models.project import AnchoredEvent, DialogueLine, Scene, StemLayer, WordToken
from ui_wx import focus_guard as fg_mod
from ui_wx import nvda_speaker as nvda_mod
from ui_wx.controller import PANEL_ORDER, StudioController
from ui_wx.dialogs.publication_metadata_dialog import PublicationMetadataDialog
from ui_wx.dialogs.scene_edit_props_dialog import SceneEditPropsDialog
from ui_wx.dialogs.scene_events_dialog import SceneEventsManagerDialog
from ui_wx.dialogs.scene_manager_dialog import SceneManagerDialog
from ui_wx.dialogs.voice_catalog_dialog import VoiceCatalogDialog
from ui_wx.dialogs.voice_profile_dialog import VoiceProfileBuilderDialog
from ui_wx.dialogs.voice_tracks_dialog import VoiceTracksDialog
from ui_wx.main_frame import EchosphereMainFrame, keycode_to_name

_WX_APP: Optional[wx.App] = None


def _ensure_wx_app() -> wx.App:
    global _WX_APP
    existing = wx.App.Get()
    if existing is not None:
        _WX_APP = existing
        return existing
    _WX_APP = wx.App(False)
    return _WX_APP


class _FakeKeyEvent:
    def __init__(
        self,
        code: int,
        unicode_key: int = 0,
        ctrl: bool = False,
        alt: bool = False,
        shift: bool = False,
        repeat: bool = False,
    ) -> None:
        self._code = code
        self._unicode = unicode_key if unicode_key else (code if 32 <= code <= 126 else wx.WXK_NONE)
        self._ctrl = ctrl
        self._alt = alt
        self._shift = shift
        self._repeat = repeat
        self.skipped = False

    def GetKeyCode(self) -> int:
        return self._code

    def GetUnicodeKey(self) -> int:
        return self._unicode

    def ControlDown(self) -> bool:
        return self._ctrl

    def AltDown(self) -> bool:
        return self._alt

    def ShiftDown(self) -> bool:
        return self._shift

    def IsAutoRepeat(self) -> bool:
        return self._repeat

    def Skip(self, skip: bool = True) -> None:
        self.skipped = skip


class _FakeCloseEvent:
    def __init__(self) -> None:
        self.skipped = False

    def Skip(self, skip: bool = True) -> None:
        self.skipped = skip


class _FakeBookEvent:
    def __init__(self, sel: int) -> None:
        self._sel = sel
        self.skipped = False

    def GetSelection(self) -> int:
        return self._sel

    def Skip(self, skip: bool = True) -> None:
        self.skipped = skip


class _FakeController:
    def __init__(self, project: Any = None) -> None:
        self.project = project or bm.state.project
        self.state = bm.state
        self.audio_engine = bm.state.audio_engine
        self.active_panel = "SCRIPT"
        self.active_element_id = "script-timeline-focus-zone"
        self.voice_catalog_items: List[Dict[str, Any]] = []
        self.announcements: List[str] = []
        self.focus_changes: List[Any] = []
        self.telemetry_events: List[Any] = []
        self.client_actions: List[Any] = []
        self.silenced = 0
        self.state_notified = 0
        self.catalogs_refreshed = 0
        self.drafts: Dict[str, str] = {}
        self.raise_on_focus = False
        self.raise_on_write_draft = False

    def announce(self, message: str, priority: str = "assertive", assertive: Optional[bool] = None) -> str:
        self.announcements.append(message)
        return message

    def silence_announcer(self) -> None:
        self.silenced += 1

    def record_focus_change(self, element_id: str, panel: Optional[str] = None) -> None:
        if self.raise_on_focus:
            raise RuntimeError("focus telemetry fail")
        self.focus_changes.append((element_id, panel))

    def record_telemetry(
        self,
        category: str,
        summary: str,
        active_element_id: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
        panel: Optional[str] = None,
    ) -> None:
        self.telemetry_events.append((category, summary, active_element_id, details, panel))

    def record_client_action(
        self,
        category: str,
        summary: str,
        details: Optional[Dict[str, Any]] = None,
        panel: Optional[str] = None,
    ) -> None:
        self.client_actions.append((category, summary, details, panel))

    def _notify_state_change(self) -> None:
        self.state_notified += 1

    def refresh_catalogs(self) -> None:
        self.catalogs_refreshed += 1

    def read_draft(self, key: str) -> Optional[str]:
        return self.drafts.get(key)

    def write_draft(self, key: str, value: str) -> None:
        if self.raise_on_write_draft:
            raise OSError("disk full")
        self.drafts[key] = value

    def find_line_info(self, line_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        for act in self.project.acts:
            for sc in act.scenes:
                for ln in sc.lines:
                    if ln.id == line_id:
                        return {"scene": sc, "line": ln}
        return None


def _make_sample_scene_and_line() -> tuple[Scene, DialogueLine, AnchoredEvent]:
    w1 = WordToken(id="w-cov-1", text="Olha", start_ms=0, end_ms=400)
    w2 = WordToken(id="w-cov-2", text="agora", start_ms=400, end_ms=900)
    line = DialogueLine(
        id="ln-cov-1",
        speaker="NARRADOR",
        text="Olha agora",
        start_ms=0,
        duration_ms=900,
        words=[w1, w2],
        voice_tracks=[
            {"id": "trk-1", "label": "NARRADOR (Take 1)", "source": "elevenlabs", "enabled": True, "gain_db": 0.0, "pan": 0.0},
            {"id": "trk-2", "label": "CORO (Take 2)", "source": "elevenlabs", "enabled": False, "gain_db": -3.0, "pan": 0.3},
        ],
        active_track_id="trk-1",
        take_mode="SIMULTANEOUS",
    )
    ev = AnchoredEvent(
        id="ev-cov-1",
        name="Trovão Distante",
        asset_path="thunder.wav",
        layer=StemLayer.SFX,
        anchor_word_id="w-cov-1",
        end_anchor_word_id="w-cov-2",
        offset_ms=-500,
        volume_db=-2.0,
        pan=-0.25,
    )
    scene = Scene(id="sc-cov-1", title="Cena Teste Cobertura", lines=[line], scene_events=[ev])
    return scene, line, ev


# ---------------------------------------------------------------------------
# 1. focus_guard.py
# ---------------------------------------------------------------------------


def test_focus_guard_helpers_and_typeahead(monkeypatch: pytest.MonkeyPatch) -> None:
    _ensure_wx_app()
    frame = wx.Frame(None, title="FocusGuardHost")
    try:
        assert fg_mod.is_window_alive(None) is False
        assert fg_mod.is_window_alive(frame) is True

        class _BrokenWin:
            def __bool__(self) -> bool:
                raise RuntimeError("deleted C++ object")

            def IsBeingDeleted(self) -> bool:
                return False

        assert fg_mod.is_window_alive(_BrokenWin()) is False  # type: ignore[arg-type]

        txt = wx.TextCtrl(frame, value="abc")
        fg_mod.safe_focus(txt, select_all=True)
        fg_mod.safe_focus(None)

        class _BadFocus:
            def IsBeingDeleted(self) -> bool:
                return False

            def SetFocus(self) -> None:
                raise RuntimeError("cannot focus")

        fg_mod.safe_focus(_BadFocus())

        scheduled: List[Any] = []
        monkeypatch.setattr(wx, "CallLater", lambda ms, fn, *a: scheduled.append((ms, fn, a)))
        fg_mod.schedule_safe_focus(txt, delay_ms=25, select_all=True)
        assert scheduled and scheduled[0][0] == 25

        monkeypatch.setattr(wx.App, "Get", staticmethod(lambda: None))
        fg_mod.schedule_safe_focus(txt, delay_ms=10, select_all=False)

        assert fg_mod.is_auto_repeat(_FakeKeyEvent(ord("A"), repeat=True)) is True
        assert fg_mod.is_auto_repeat(_FakeKeyEvent(ord("A"), repeat=False)) is False
        assert fg_mod.is_auto_repeat(object()) is False

        assert fg_mod.wx_keycode_to_name(wx.WXK_RETURN) == "Enter"
        assert fg_mod.wx_keycode_to_name(ord("a"), preserve_ascii_case=False) == "A"
        assert fg_mod.wx_keycode_to_name(ord("a"), preserve_ascii_case=True) == "a"
        assert fg_mod.wx_keycode_to_name(231) == "ç"
        assert fg_mod.wx_keycode_to_name(99999, unicode_key=ord("é")) == "é"
        assert fg_mod.wx_keycode_to_name(99999, unicode_key=0) == ""

        ev_tab = _FakeKeyEvent(wx.WXK_TAB)
        ev_a = _FakeKeyEvent(ord("A"))
        fg_mod.allow_tab_in_char(ev_tab)  # type: ignore[arg-type]
        fg_mod.allow_tab_in_char(ev_a)  # type: ignore[arg-type]
        assert ev_tab.skipped is True
        assert ev_a.skipped is False

        assert fg_mod.normalize_nfkd_text("Árvore Ç") == "arvore c"

        dlg = wx.Dialog(frame, title="CloseGuard")
        ctrl = _FakeController()
        ctrl.raise_on_focus = True
        closed_cb_hits: List[int] = []
        try:
            restore = fg_mod.bind_dialog_safe_close(
                dlg,
                origin_control=txt,
                origin_element_id="orig-1",
                controller=ctrl,
                origin_panel="SCRIPT",
                on_close_cb=lambda: closed_cb_hits.append(1),
            )
            restore()
            restore()
            assert closed_cb_hits == [1]
        finally:
            dlg.Destroy()

        chk = wx.CheckListBox(frame, choices=["Água", "Árvore", "Bola", "Casa", "Dado", "Elefante"])
        ctrl_ta = _FakeController()
        fg_mod.attach_list_typeahead(chk, controller=ctrl_ta, title="Opções", page_step=2)
        chk.SetSelection(0)
        chk.Check(1, True)

        ev_pgdn = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
        ev_pgdn.SetKeyCode(wx.WXK_PAGEDOWN)
        chk.ProcessEvent(ev_pgdn)
        assert chk.GetSelection() == 2

        ev_pgup = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
        ev_pgup.SetKeyCode(wx.WXK_PAGEUP)
        chk.ProcessEvent(ev_pgup)
        assert chk.GetSelection() == 0

        ev_char_a = wx.KeyEvent(wx.wxEVT_CHAR)
        ev_char_a.SetKeyCode(ord("a"))
        ev_char_a.SetUnicodeKey(ord("a"))
        chk.ProcessEvent(ev_char_a)
        assert chk.GetSelection() == 1
        assert any("marcado" in m for m in ctrl_ta.announcements)

        ev_char_z = wx.KeyEvent(wx.wxEVT_CHAR)
        ev_char_z.SetKeyCode(ord("b"))
        ev_char_z.SetUnicodeKey(ord("b"))
        chk.ProcessEvent(ev_char_z)
        assert chk.GetSelection() == 2
    finally:
        frame.Destroy()


# ---------------------------------------------------------------------------
# 2. nvda_speaker.py
# ---------------------------------------------------------------------------


def test_nvda_speaker_smart_ducking_silence_and_history(tmp_path: Path) -> None:
    captions: List[str] = []
    tel_events: List[Dict[str, Any]] = []

    class _Tel:
        def record_event(self, payload: Dict[str, Any]) -> None:
            tel_events.append(payload)

    class _FakeDll:
        def __init__(self) -> None:
            self.calls: List[Any] = []

        def nvdaController_cancelSpeech(self) -> int:
            self.calls.append(("cancel",))
            return 0

        def nvdaController_speakText(self, text: str) -> int:
            self.calls.append(("speak", text))
            return 0

        def nvdaController_brailleMessage(self, text: str) -> int:
            self.calls.append(("braille", text))
            return 0

    spk = nvda_mod.NvdaSpeaker(base_dir=tmp_path, telemetry=_Tel(), on_caption_change=captions.append)
    fake_dll = _FakeDll()
    spk._nvda_dll = fake_dll

    spk.set_context(active_panel="MIXER", cursor_ms=1250, is_playing=True, smart_ducking=True, sapi_fallback=True, speech_rate=1.5)
    assert spk.active_panel == "MIXER"
    assert spk.cursor_ms == 1250
    assert spk.sapi_fallback_enabled is True
    assert spk.speech_rate == 1.5

    # Smart ducking preserva prefixo de personagem, abreviação, item numerado e decimais
    assert spk.apply_smart_ducking("NARRADOR: Primeira frase. Segunda frase.") == "NARRADOR: Primeira frase. Segunda frase."
    assert spk.apply_smart_ducking("Dr. Silva chegou. Detalhe extra.") == "Dr. Silva chegou."
    assert spk.apply_smart_ducking("1. Item principal. Detalhe extra.") == "1. Item principal."
    assert spk.apply_smart_ducking("Atraso 0.27s aplicado.") == "Atraso 0.27s aplicado."
    assert spk.apply_smart_ducking("Sem ponto final") == "Sem ponto final"

    assert spk.announce("   ") == ""
    out = spk.announce("Ação concluída. Detalhe extra.", priority="assertive")
    assert out == "Ação concluída."
    assert ("cancel",) in fake_dll.calls
    assert ("speak", "Ação concluída.") in fake_dll.calls
    assert tel_events[-1]["details"]["smart_ducked"] is True
    assert captions[-1] == "Ação concluída."

    # Testa limite de 200 itens no histórico
    spk.set_context(is_playing=False)
    for i in range(205):
        spk.announce(f"Msg {i}", priority="polite")
    assert len(spk.history) == 200

    spk.silence()
    assert spk.last_announcement == ""
    assert captions[-1] == ""


# ---------------------------------------------------------------------------
# 3. controller.py
# ---------------------------------------------------------------------------


def test_studio_controller_core_methods(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _ensure_wx_app()
    notified: List[int] = []
    dispatched: List[int] = []
    ctrl = StudioController(
        app_state=bm.state,
        on_state_change=lambda: notified.append(1),
        ui_dispatch=lambda fn: (dispatched.append(1), fn()),
    )
    ctrl.speaker._nvda_dll = None

    ran: List[int] = []
    ctrl._dispatch_ui(lambda: ran.append(1))
    assert dispatched == [1] and ran == [1]

    # Fallback quando ui_dispatch falha
    ctrl.ui_dispatch = lambda _fn: (_ for _ in ()).throw(RuntimeError("boom"))
    monkeypatch.setattr(wx, "CallAfter", lambda fn: ran.append(2) or fn())
    ctrl._dispatch_ui(lambda: ran.append(3))
    assert 3 in ran

    # _notify_state_change e _on_caption_change toleram erro no callback
    ctrl.on_state_change = lambda: (_ for _ in ()).throw(RuntimeError("ui dead"))
    ctrl._notify_state_change()
    ctrl._on_caption_change("legenda")
    ctrl.on_state_change = lambda: notified.append(2)

    assert ctrl.project is bm.state.project
    assert ctrl.audio_engine is bm.state.audio_engine

    ctrl.set_active_panel("INVALID_PANEL")
    assert ctrl.active_panel == "SCRIPT"
    ctrl.set_active_panel("MIXER", announce_switch=True)
    assert ctrl.active_panel == "MIXER"
    ctrl.cycle_panel(1)
    assert ctrl.active_panel == PANEL_ORDER[(PANEL_ORDER.index("MIXER") + 1) % len(PANEL_ORDER)]

    ctrl._drafts_path = tmp_path / "drafts.json"
    ctrl.write_draft("cov_key", "valor_teste")
    assert ctrl.read_draft("cov_key") == "valor_teste"
    ctrl.clear_draft("cov_key")
    assert ctrl.read_draft("cov_key") is None

    ctrl.silence_announcer()
    ctrl.record_telemetry("TEST_CAT", "Resumo teste")
    ctrl.record_key_press("A", code="KeyA")
    ctrl.record_focus_change("zone-1", "SCRIPT")
    ctrl.record_client_action("ACT", "Resumo ação")
    assert isinstance(ctrl.get_all_scenes(), list)
    assert isinstance(ctrl.get_flat_lines(), list)
    assert isinstance(ctrl.find_selected_word_text(), str)
    assert isinstance(ctrl.is_currently_playing(), bool)
    assert ctrl.get_queue_status_text() == "" or isinstance(ctrl.get_queue_status_text(), str)
    assert isinstance(ctrl.announce_queue_status(), str)
    assert isinstance(ctrl.list_projects(), list)


# ---------------------------------------------------------------------------
# 4. main_frame.py
# ---------------------------------------------------------------------------


def test_main_frame_lifecycle_and_delegations(monkeypatch: pytest.MonkeyPatch) -> None:
    _ensure_wx_app()
    ctrl = StudioController(app_state=bm.state)
    ctrl.speaker._nvda_dll = None

    # Evita timers/CallLater reais ficarem pendentes após Destroy
    monkeypatch.setattr(wx, "CallLater", lambda _ms, _fn, *_a: None)
    frame = EchosphereMainFrame(None, controller=ctrl, debug_mode=True)
    try:
        assert keycode_to_name(ord("a")) == "a"
        assert keycode_to_name(wx.WXK_ESCAPE) == "Escape"

        frame._logger_debug("mensagem de teste %s", 1)
        frame._initial_focus()
        assert frame._compute_project_fingerprint()

        frame.switch_to_panel("MIXER", announce=False)
        assert ctrl.active_panel == "MIXER"
        frame.cycle_panel(1)
        assert ctrl.active_panel == "VST_RACK"
        frame._focus_panel_primary_control("SCRIPT", announce=True)

        book_ev = _FakeBookEvent(1)
        frame._on_notebook_page_changed(book_ev)  # type: ignore[arg-type]
        assert book_ev.skipped is True

        assert isinstance(frame._is_focus_in_modal_dialog(None, None), bool)
        assert isinstance(frame._is_focus_in_text_input(None), bool)

        # Valida _on_close sem fechar o AppState global compartilhado pelo pytest
        monkeypatch.setattr(ctrl.state, "close", lambda: None)
        close_ev = _FakeCloseEvent()
        frame._on_close(close_ev)  # type: ignore[arg-type]
        assert close_ev.skipped is True
        assert not frame.timer.IsRunning()
    finally:
        if frame.timer.IsRunning():
            frame.timer.Stop()
        frame.Destroy()


# ---------------------------------------------------------------------------
# 5. publication_metadata_dialog.py
# ---------------------------------------------------------------------------


def test_publication_metadata_dialog_save_cancel_and_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    _ensure_wx_app()
    parent = wx.Frame(None)
    ctrl = _FakeController()
    monkeypatch.setattr("ui_wx.dialogs.publication_metadata_dialog.schedule_safe_focus", lambda *_a, **_k: None)
    monkeypatch.setattr(ctrl.state, "auto_save", lambda: None)
    monkeypatch.setattr(ctrl.state, "push_undo", lambda _lbl: None)

    dlg = PublicationMetadataDialog(parent, ctrl, origin_control=parent)
    try:
        assert PublicationMetadataDialog._parse_int("Ep 12", 1) == 12
        assert PublicationMetadataDialog._parse_int("sem numero", 2026) == 2026

        dlg.txt_title.SetValue("Obra Cobertura")
        dlg.txt_author.SetValue("Autor Teste")
        dlg.txt_episode.SetValue("4")
        dlg.txt_year.SetValue("2027")
        dlg.chk_embed.SetValue(True)

        closed_codes: List[int] = []
        monkeypatch.setattr(dlg, "Close", lambda: closed_codes.append(1))
        dlg._on_save()
        assert ctrl.project.title == "Obra Cobertura"
        assert ctrl.state_notified == 1
        assert closed_codes == [1]

        # Restauração idempotente
        dlg._on_window_close(_FakeCloseEvent())  # type: ignore[arg-type]

        # Atalhos Escape, Ctrl+S e Enter
        saved_hits: List[int] = []
        cancel_hits: List[int] = []
        monkeypatch.setattr(dlg, "_on_save", lambda _e=None: saved_hits.append(1))
        monkeypatch.setattr(dlg, "_on_cancel", lambda _e=None: cancel_hits.append(1))

        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_ESCAPE))  # type: ignore[arg-type]
        dlg._on_char_hook(_FakeKeyEvent(ord("S"), ctrl=True))  # type: ignore[arg-type]
        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: dlg.txt_title))
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_RETURN))  # type: ignore[arg-type]
        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: dlg.txt_synopsis))
        ev_syn = _FakeKeyEvent(wx.WXK_RETURN)
        dlg._on_char_hook(ev_syn)  # type: ignore[arg-type]
        assert ev_syn.skipped is True
        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: dlg.btn_cancel))
        ev_btn = _FakeKeyEvent(wx.WXK_RETURN)
        dlg._on_char_hook(ev_btn)  # type: ignore[arg-type]
        assert ev_btn.skipped is True

        assert cancel_hits == [1]
        assert saved_hits == [1, 1]
    finally:
        dlg.Destroy()
        parent.Destroy()


# ---------------------------------------------------------------------------
# 6. scene_edit_props_dialog.py
# ---------------------------------------------------------------------------


def test_scene_edit_props_dialog_fields_keys_and_browse_ir(monkeypatch: pytest.MonkeyPatch) -> None:
    _ensure_wx_app()
    parent = wx.Frame(None)
    ctrl = _FakeController()
    scene, _, _ = _make_sample_scene_and_line()
    scene.environment_preset = "Ambiente Customizado"  # type: ignore[assignment]
    monkeypatch.setattr(fg_mod, "schedule_safe_focus", lambda *_a, **_k: None)

    dlg = SceneEditPropsDialog(parent, ctrl, scene, origin_control=parent)
    try:
        assert dlg.presets[0] == "Ambiente Customizado"
        assert dlg.txt_title.GetValue() == scene.title

        closed_codes: List[int] = []
        monkeypatch.setattr(dlg, "Close", lambda: closed_codes.append(1))

        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: dlg.txt_title))
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_RETURN))  # type: ignore[arg-type]
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_ESCAPE))  # type: ignore[arg-type]
        assert len(closed_codes) == 2

        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: dlg.choice_env))
        ev_choice = _FakeKeyEvent(wx.WXK_RETURN)
        dlg._on_char_hook(ev_choice)  # type: ignore[arg-type]
        assert ev_choice.skipped is True

        class _FakeFileDlg:
            def __init__(self, *_a: Any, **_k: Any) -> None:
                pass

            def __enter__(self) -> "_FakeFileDlg":
                return self

            def __exit__(self, *_a: Any) -> None:
                pass

            def ShowModal(self) -> int:
                return wx.ID_OK

            def GetPath(self) -> str:
                return "C:\\ir\\hall.wav"

        monkeypatch.setattr(wx, "FileDialog", _FakeFileDlg)
        dlg._on_browse_ir(SimpleNamespace())  # type: ignore[arg-type]
        assert dlg.txt_custom_ir.GetValue() == "C:\\ir\\hall.wav"
        assert any("hall.wav" in m for m in ctrl.announcements)
    finally:
        dlg.Destroy()
        parent.Destroy()


# ---------------------------------------------------------------------------
# 7. voice_profile_dialog.py
# ---------------------------------------------------------------------------


def test_voice_profile_dialog_drafts_apply_and_cancel(monkeypatch: pytest.MonkeyPatch) -> None:
    _ensure_wx_app()
    parent = wx.Frame(None)
    ctrl = _FakeController()
    ctrl.drafts["echosphere_voice_profile_NARRADOR"] = "{json_invalido"
    monkeypatch.setattr("ui_wx.dialogs.voice_profile_dialog.schedule_safe_focus", lambda *_a, **_k: None)

    applied: List[Any] = []
    dlg = VoiceProfileBuilderDialog(
        parent,
        ctrl,
        target_speaker="NARRADOR",
        origin_control=parent,
        on_apply=lambda prof, prompt, g, a: applied.append((prof, prompt, g, a)),
    )
    try:
        assert any(act[0] == "VOICE_PROFILE_DRAFT_ERROR" for act in ctrl.client_actions)

        ctrl.raise_on_write_draft = True
        dlg._save_draft_state()
        assert any(act[0] == "VOICE_PROFILE_DRAFT_SAVE_ERROR" for act in ctrl.client_actions)
        ctrl.raise_on_write_draft = False
        dlg._save_draft_state()
        assert "echosphere_voice_profile_NARRADOR" in ctrl.drafts

        monkeypatch.setattr(bm, "update_voice_profile", lambda _req: {"ok": True})
        monkeypatch.setattr(dlg, "Close", lambda: None)
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_RETURN, ctrl=True))  # type: ignore[arg-type]
        assert len(applied) == 1

        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_ESCAPE))  # type: ignore[arg-type]
        assert dlg._close_announce_msg == "Construtor de Perfil de Voz fechado."
    finally:
        dlg.Destroy()
        parent.Destroy()


# ---------------------------------------------------------------------------
# 8. scene_manager_dialog.py
# ---------------------------------------------------------------------------


def test_scene_manager_dialog_navigation_and_close(monkeypatch: pytest.MonkeyPatch) -> None:
    _ensure_wx_app()
    parent = wx.Frame(None)
    sc1, ln1, _ = _make_sample_scene_and_line()
    sc2 = Scene(id="sc-cov-2", title="Cena Dois", lines=[], scene_events=[])
    fake_proj = SimpleNamespace(
        acts=[SimpleNamespace(scenes=[sc1, sc2])],
        selected_scene_id=sc1.id,
        selected_line_id=ln1.id,
        voice_cast={},
    )
    ctrl = _FakeController(project=fake_proj)
    monkeypatch.setattr("ui_wx.dialogs.scene_manager_dialog.schedule_safe_focus", lambda *_a, **_k: None)

    dlg = SceneManagerDialog(parent, ctrl, initial_scene_id=sc1.id, origin_control=parent)
    try:
        assert len(dlg.scenes) == 2
        assert dlg._current_scene().id == sc1.id  # type: ignore[union-attr]

        # Reutilização de linhas quando contagem não muda
        dlg.refresh_scenes(preserve_scene_id=sc2.id)
        assert dlg.selected_scene_id == sc2.id

        dlg._move_selection(1)
        assert dlg.selected_scene_id == sc1.id

        ev_tab = _FakeKeyEvent(wx.WXK_TAB)
        dlg._on_list_char(ev_tab)  # type: ignore[arg-type]
        assert ev_tab.skipped is True

        monkeypatch.setattr(dlg, "Close", lambda: None)
        dlg._jump_and_close()
        assert dlg.jumped_scene_id == sc1.id

        dlg.scenes = []
        assert dlg._current_scene() is None
        dlg._jump_and_close()
        assert any("fechado" in m.lower() for m in ctrl.announcements)
    finally:
        dlg.Destroy()
        parent.Destroy()


# ---------------------------------------------------------------------------
# 9. scene_events_dialog.py
# ---------------------------------------------------------------------------


def test_scene_events_dialog_anchor_speech_and_close(monkeypatch: pytest.MonkeyPatch) -> None:
    _ensure_wx_app()
    parent = wx.Frame(None)
    sc, ln, ev = _make_sample_scene_and_line()
    fake_proj = SimpleNamespace(
        acts=[SimpleNamespace(scenes=[sc])],
        selected_scene_id=sc.id,
        selected_line_id=ln.id,
        voice_cast={},
    )
    ctrl = _FakeController(project=fake_proj)
    monkeypatch.setattr("ui_wx.dialogs.scene_events_dialog.schedule_safe_focus", lambda *_a, **_k: None)

    dlg = SceneEventsManagerDialog(parent, ctrl, scene_id=sc.id, initial_event_id=ev.id, origin_control=parent)
    try:
        assert dlg.current_event is not None
        assert dlg.current_event.id == ev.id
        short_txt = dlg.format_event_speech(ev, 0)
        detail_txt = dlg.format_event_details_speech(ev, 0)
        assert "Trovão Distante" in short_txt
        assert "agora" in detail_txt

        # Evento sem anchor_word_id cai no início da cena
        ev_scene_only = AnchoredEvent(
            id="ev-cov-2",
            name="Chuva",
            asset_path="rain.wav",
            layer=StemLayer.AMBIENCE,
            anchor_word_id=None,
        )
        lid, wid, spk, wtxt = dlg._resolve_event_anchor_info(ev_scene_only)
        assert lid == ln.id and wid == "w-cov-1" and spk == "NARRADOR" and wtxt == "Olha"

        ev_tab = _FakeKeyEvent(wx.WXK_TAB)
        dlg._on_list_char(ev_tab)  # type: ignore[arg-type]
        assert ev_tab.skipped is True

        monkeypatch.setattr(dlg, "Close", lambda: None)
        dlg._jump_to_selected_and_close()
        assert dlg.jump_target is not None and dlg.jump_target[0] == ev.id

        dlg._on_window_close(_FakeCloseEvent())  # type: ignore[arg-type]
        dlg.filtered_events = []
        assert dlg.current_event is None
        dlg._jump_to_selected_and_close()
    finally:
        dlg.Destroy()
        parent.Destroy()


# ---------------------------------------------------------------------------
# 10. voice_tracks_dialog.py
# ---------------------------------------------------------------------------


def test_voice_tracks_dialog_navigation_and_shortcuts(monkeypatch: pytest.MonkeyPatch) -> None:
    _ensure_wx_app()
    parent = wx.Frame(None)
    sc, ln, _ = _make_sample_scene_and_line()
    fake_proj = SimpleNamespace(
        acts=[SimpleNamespace(scenes=[sc])],
        selected_scene_id=sc.id,
        selected_line_id=ln.id,
        voice_cast={},
    )
    ctrl = _FakeController(project=fake_proj)
    monkeypatch.setattr("ui_wx.dialogs.voice_tracks_dialog.schedule_safe_focus", lambda *_a, **_k: None)

    dlg = VoiceTracksDialog(parent, ctrl, line_id=ln.id, origin_control=parent)
    try:
        assert dlg.list_ctrl.GetItemCount() == 2
        dlg.move_selection(1)
        assert dlg.selected_idx == 1
        dlg.announce_track_details()
        assert any("CORO" in m or "Take 2" in m for m in ctrl.announcements)

        hits: List[str] = []
        monkeypatch.setattr(dlg, "action_toggle_track", lambda: hits.append("toggle"))
        monkeypatch.setattr(dlg, "action_set_primary", lambda: hits.append("primary"))
        monkeypatch.setattr(dlg, "action_adjust_gain", lambda step: hits.append(f"gain:{step}"))
        monkeypatch.setattr(dlg, "action_adjust_pan", lambda step: hits.append(f"pan:{step}"))
        monkeypatch.setattr(dlg, "action_toggle_mode", lambda: hits.append("mode"))
        monkeypatch.setattr(dlg, "action_spread_stereo", lambda reverse=False: hits.append(f"spread:{reverse}"))
        monkeypatch.setattr(dlg, "action_open_track_vst", lambda: hits.append("vst"))
        monkeypatch.setattr(dlg, "action_preview_solo", lambda: hits.append("solo"))
        monkeypatch.setattr(dlg, "action_delete_track", lambda: hits.append("delete"))
        monkeypatch.setattr(dlg, "_close_dialog", lambda: hits.append("close"))

        for ev in (
            _FakeKeyEvent(wx.WXK_UP),
            _FakeKeyEvent(wx.WXK_SPACE),
            _FakeKeyEvent(wx.WXK_RETURN),
            _FakeKeyEvent(wx.WXK_RIGHT, shift=True),
            _FakeKeyEvent(ord("["), unicode_key=ord("[")),
            _FakeKeyEvent(ord(","), unicode_key=ord(",")),
            _FakeKeyEvent(ord("."), unicode_key=ord("."), shift=True),
            _FakeKeyEvent(ord("M"), unicode_key=ord("m")),
            _FakeKeyEvent(ord("E"), unicode_key=ord("e"), shift=True),
            _FakeKeyEvent(ord("V"), unicode_key=ord("v")),
            _FakeKeyEvent(ord("P"), unicode_key=ord("p")),
            _FakeKeyEvent(ord("H"), unicode_key=ord("h")),
            _FakeKeyEvent(wx.WXK_DELETE),
        ):
            dlg._on_key_down(ev)  # type: ignore[arg-type]

        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_ESCAPE))  # type: ignore[arg-type]
        assert "toggle" in hits
        assert "primary" in hits
        assert "gain:3.0" in hits
        assert "gain:-1.0" in hits
        assert "pan:-0.1" in hits
        assert "pan:0.2" in hits
        assert "mode" in hits
        assert "spread:True" in hits
        assert "vst" in hits
        assert "solo" in hits
        assert "delete" in hits
        assert "close" in hits
    finally:
        dlg.Destroy()
        parent.Destroy()


# ---------------------------------------------------------------------------
# 11-14. voice_catalog_dialog.py + my_voices_mixin.py + community_list_mixin.py + design_tab_mixin.py
# ---------------------------------------------------------------------------


def test_voice_catalog_dialog_my_voices_community_and_design_mixins(monkeypatch: pytest.MonkeyPatch) -> None:
    _ensure_wx_app()
    parent = wx.Frame(None)
    sc, ln, _ = _make_sample_scene_and_line()
    fake_proj = SimpleNamespace(
        acts=[SimpleNamespace(scenes=[sc])],
        selected_scene_id=sc.id,
        selected_line_id=ln.id,
        voice_cast={"NARRADOR": SimpleNamespace(voice_id="v-1", voice_name="Voz Um")},
    )
    ctrl = _FakeController(project=fake_proj)
    sample_my_voices = [
        {"voice_id": "v-1", "voice_name": "Voz Um (PT)", "gender": "male", "age": "middle_aged", "category": "premade", "is_favorited": True, "description": "Grave e firme", "accent": "brasileiro", "use_case": "Narração"},
        {"voice_id": "v-2", "voice_name": "Voz Dois", "gender": "female", "age": "young", "category": "cloned", "is_favorited": False, "description": "Suave"},
    ]
    sample_comm_voices = [
        {"voice_id": "cv-1", "name": "Comunidade Um", "gender": "female", "age": "young", "language": "pt", "accent": "BR", "description": "Clara", "public_owner_id": "owner-1", "preview_url": "http://ex/1.mp3", "is_favorited": True},
        {"voice_id": "cv-2", "name": "Comunidade Dois", "gender": "male", "age": "old", "language": "pt", "accent": "PT", "description": "Sábia", "public_owner_id": "owner-2", "preview_url": "http://ex/2.mp3"},
    ]
    ctrl.voice_catalog_items = list(sample_my_voices)

    monkeypatch.setattr("ui_wx.dialogs.voice_catalog_dialog.schedule_safe_focus", lambda *_a, **_k: None)
    monkeypatch.setattr("ui_wx.dialogs.voice_catalog.design_tab_mixin.facade_schedule_safe_focus", lambda *_a, **_k: None)
    monkeypatch.setattr(bm, "search_elevenlabs_voices", lambda **_k: {"items": list(sample_my_voices)})
    monkeypatch.setattr(bm, "preview_elevenlabs_voice", lambda _req: {"ok": True})
    monkeypatch.setattr(bm, "update_elevenlabs_cast", lambda _req: {"spoken": "Voz escalada."})
    monkeypatch.setattr(bm, "api_append_voice_layer", lambda _req: {"spoken": "Camada adicionada."})
    monkeypatch.setattr(bm, "preview_community_voice", lambda _req: {"ok": True})
    monkeypatch.setattr(bm, "add_community_voice", lambda _req: {"voice_id": "cv-1", "spoken": "Voz da comunidade adicionada."})
    monkeypatch.setattr(
        bm,
        "generate_voice_design_previews",
        lambda _req: {
            "spoken": "3 takes prontos.",
            "previews": [
                {"generated_voice_id": "gen-1", "label": "Take 1", "duration_secs": 3.2},
                {"generated_voice_id": "gen-2", "label": "Take 2", "duration_secs": 2.8},
            ],
        },
    )
    monkeypatch.setattr(bm, "preview_voice_design", lambda _req: {"ok": True})
    monkeypatch.setattr(bm, "save_voice_design", lambda _req: {"spoken": "Voz criada salva."})

    dlg = VoiceCatalogDialog(parent, ctrl, target_speaker="NARRADOR", target_line_id=ln.id, origin_control=parent)
    try:
        monkeypatch.setattr(dlg, "_maybe_prompt_post_voice_change", lambda *_a, **_k: False)
        monkeypatch.setattr(dlg, "Close", lambda: None)

        # --- VoiceCatalogDialog navegação entre abas e foco ---
        assert dlg._active_tab_code() == "MY_VOICES"
        dlg._focus_my_list()
        dlg._focus_comm_list()
        dlg._focus_search_input_for_active_tab(initial_text="grave")
        assert dlg.my_search_input.GetValue() == "grave"
        dlg._focus_search_input_for_active_tab(initial_text=None, announce=True)
        dlg._announce_tab_entry("COMMUNITY")
        dlg._announce_tab_entry("DESIGN")
        dlg._focus_active_tab("DESIGN")

        # --- MyVoicesMixin ---
        dlg._select_my_row(1)
        assert dlg.my_selected_idx == 1
        assert "Voz Dois" in dlg._format_my_voice_lean(1)
        assert "Nenhuma voz" in dlg._format_my_voice_lean(99)
        dlg._announce_my_voice(0)
        dlg._announce_my_voice(99)
        dlg._announce_my_voice_details(0)
        dlg._announce_my_voice_details(99)
        dlg._on_my_gender_choice(SimpleNamespace())  # type: ignore[arg-type]
        dlg._on_my_age_choice(SimpleNamespace())  # type: ignore[arg-type]
        dlg._on_my_cat_choice(SimpleNamespace())  # type: ignore[arg-type]
        dlg._on_my_sort_choice(SimpleNamespace())  # type: ignore[arg-type]
        dlg._preview_my_voice()
        assert ctrl.silenced >= 1

        # Fallback quando search_elevenlabs_voices lança TypeError
        monkeypatch.setattr(bm, "search_elevenlabs_voices", lambda **_k: (_ for _ in ()).throw(TypeError("bad sig")))
        monkeypatch.setattr(bm.state.elevenlabs, "search_voice_catalog", lambda *_a, **_k: {"items": []})
        dlg._search_my_voices("nada", announce_res=True)
        assert dlg.my_voices == []
        dlg._preview_my_voice()

        # Restaura vozes para testar escalação e camada
        dlg.my_voices = list(sample_my_voices)
        dlg.my_selected_idx = 0
        dlg._closed_handled = False
        dlg._assign_my_voice(synthesize_now=False)
        dlg._closed_handled = False
        dlg._append_my_voice_layer()
        assert any("Camada adicionada" in m for m in ctrl.announcements)

        # --- CommunityListMixin ---
        dlg.comm_voices = list(sample_comm_voices)
        dlg.comm_has_more = True
        dlg._populate_comm_list()
        dlg._select_comm_row(1)
        assert "carrega mais" in dlg._format_comm_voice_lean(1)
        assert "Nenhuma voz" in dlg._format_comm_voice_lean(99)
        dlg._announce_comm_voice(0)
        dlg._announce_comm_voice(99)
        dlg._announce_comm_voice_details(0)
        dlg._announce_comm_voice_details(99)
        monkeypatch.setattr(dlg, "_search_comm_voices", lambda announce_res=False: None)
        dlg._on_comm_gender_choice(SimpleNamespace())  # type: ignore[arg-type]
        dlg._on_comm_age_choice(SimpleNamespace())  # type: ignore[arg-type]
        dlg._on_comm_lang_choice(SimpleNamespace())  # type: ignore[arg-type]
        dlg._on_comm_cat_choice(SimpleNamespace())  # type: ignore[arg-type]
        dlg._on_comm_sort_choice(SimpleNamespace())  # type: ignore[arg-type]
        dlg._preview_comm_voice()
        dlg._closed_handled = False
        dlg._add_comm_voice(as_layer=False)
        dlg._closed_handled = False
        dlg._add_comm_voice(as_layer=True)

        # --- DesignTabMixin ---
        dlg._on_design_gender_choice(SimpleNamespace())  # type: ignore[arg-type]
        dlg._on_design_age_choice(SimpleNamespace())  # type: ignore[arg-type]
        assert "Nenhum exemplo" in dlg._format_design_take_announcement(0)
        dlg.design_prompt_input.SetValue("curto")
        dlg._generate_design_takes()
        assert any("pelo menos 10 caracteres" in m for m in ctrl.announcements)

        dlg.design_prompt_input.SetValue("Deep resonant narrator voice for radio drama")
        dlg.design_sample_input.SetValue("Teste curto")
        dlg._on_design_key_down(_FakeKeyEvent(wx.WXK_RETURN))  # type: ignore[arg-type]
        assert len(dlg.design_takes) == 2

        dlg._on_design_takes_key_down(_FakeKeyEvent(wx.WXK_DOWN))  # type: ignore[arg-type]
        assert dlg.design_selected_take_idx == 1
        dlg._on_design_takes_key_down(_FakeKeyEvent(wx.WXK_SPACE))  # type: ignore[arg-type]
        dlg._on_design_takes_key_down(_FakeKeyEvent(wx.WXK_RETURN))  # type: ignore[arg-type]
        dlg.design_name_input.SetValue("Narrador Sombrio")
        dlg._closed_handled = False
        dlg._on_design_name_key_down(_FakeKeyEvent(wx.WXK_RETURN))  # type: ignore[arg-type]
        assert ctrl.catalogs_refreshed >= 1

        # Fechamento via _on_window_close
        dlg._closed_handled = False
        dlg._on_window_close(_FakeCloseEvent())  # type: ignore[arg-type]
        assert dlg._closed_handled is True
    finally:
        if dlg._comm_debounce_timer.IsRunning():
            dlg._comm_debounce_timer.Stop()
        dlg.Destroy()
        parent.Destroy()
