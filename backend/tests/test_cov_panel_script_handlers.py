from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional
from unittest.mock import MagicMock

import pytest
import wx

import backend.main as bm
from backend.models.project import AnchoredEvent, DialogueLine, Scene, SpatialPreset, StemLayer, VoiceTrack, WordToken
from ui_wx.panels.script import context_menu_actions as ctx_act
from ui_wx.panels.script import generation_actions as gen_act
from ui_wx.panels.script import key_audio_timing_handler as key_aud
from ui_wx.panels.script import key_editing_dialogs_handler as key_edt
from ui_wx.panels.script import key_nav_selection_handler as key_nav
from ui_wx.panels.script import line_dialog_actions as dlg_act
from ui_wx.panels.script import line_edit_actions as edt_act
from ui_wx.panels.script import scene_events_and_manager_actions as scn_act
from ui_wx.panels.script import search_and_jump_actions as srch_act
from ui_wx.panels.script import voice_and_quality_actions as vq_act
from ui_wx.panels.script import vst_playback_and_hygiene_actions as vst_act
from ui_wx.panels.script.script_actions_mixin import ScriptActionsMixin
from ui_wx.panels.script.timeline_view_sync import ScriptTimelineViewMixin
from ui_wx.panels.script.waveform_canvas import WaveformCanvas


_WX_APP_REF: Optional[wx.App] = None


def _ensure_wx_app() -> wx.App:
    global _WX_APP_REF
    app = wx.GetApp()
    if app is None:
        app = wx.App(False)
    _WX_APP_REF = app
    return app


def _make_sample_scenes() -> List[Scene]:
    w1 = WordToken(id="w1", text="Olá", start_ms=0, end_ms=400)
    w2 = WordToken(id="w2", text="mundo", start_ms=400, end_ms=900)
    w3 = WordToken(id="w3", text="bonito", start_ms=900, end_ms=1400)
    l1 = DialogueLine(
        id="l1",
        speaker="ANA",
        text="[calm] Olá mundo bonito",
        start_ms=0,
        end_ms=1400,
        words=[w1, w2, w3],
        editor_notes=["Falar suave"],
        voice_tracks=[
            VoiceTrack(id="t1", speaker="ANA", label="ANA", enabled=True),
            VoiceTrack(id="t2", speaker="JOAO", label="JOAO", enabled=True),
        ],
    )
    w4 = WordToken(id="w4", text="Seguindo", start_ms=1500, end_ms=2100)
    w5 = WordToken(id="w5", text="agora", start_ms=2100, end_ms=2600)
    l2 = DialogueLine(
        id="l2",
        speaker="JOAO",
        text="Seguindo agora",
        start_ms=1500,
        end_ms=2600,
        words=[w4, w5],
        editor_notes=[],
    )
    ev1 = AnchoredEvent(
        id="ev1",
        name="Chuva",
        asset_path="assets/sfx_library/rain.wav",
        layer=StemLayer.AMBIENCE,
        start_ms=0,
        duration_ms=2000,
        anchor_word_id="w2",
        gain_db=-6.0,
        offset_ms=-1500,
    )
    ev2 = AnchoredEvent(
        id="ev2",
        name="Trovão",
        asset_path="assets/sfx_library/thunder.wav",
        layer=StemLayer.SFX,
        start_ms=500,
        duration_ms=800,
        anchor_word_id=None,
        gain_db=1.5,
        offset_ms=500,
    )
    s1 = Scene(id="s1", title="Cena 1", environment_preset="FLORESTA", lines=[l1, l2], scene_events=[ev1, ev2])

    w6 = WordToken(id="w6", text="Nova", start_ms=3000, end_ms=3400)
    l3 = DialogueLine(id="l3", speaker="ANA", text="Nova", start_ms=3000, end_ms=3400, words=[w6], editor_notes=["Nota cena 2"])
    s2 = Scene(id="s2", title="Cena 2", environment_preset="CAVERNA", lines=[l3], scene_events=[])
    return [s1, s2]


class _FakeController:
    def __init__(self, scenes: Optional[List[Scene]] = None) -> None:
        self._scenes = scenes if scenes is not None else _make_sample_scenes()
        self.announced: List[str] = []
        self.silenced: int = 0
        self.client_actions: List[tuple] = []
        self.focus_changes: List[tuple] = []
        self.playback_calls: List[Dict[str, Any]] = []
        self.paused: int = 0
        self.enqueued: List[Any] = []
        self.state_notified: int = 0
        self.queue_announced: int = 0
        self.telemetry_records: List[tuple] = []
        self.selected_line_ids: List[str] = []
        self.active_panel: str = "SCRIPT"
        self.spatial_presets: List[Dict[str, str]] = []
        self.playing: bool = False
        self.audio_engine = MagicMock()
        self.state = SimpleNamespace(
            push_undo=MagicMock(),
            auto_save=MagicMock(),
            audio_engine=self.audio_engine,
        )
        self.project = SimpleNamespace(
            is_recording=False,
            is_playing=False,
            cursor_ms=0,
            selected_scene_id=self._scenes[0].id if self._scenes else "",
            selected_line_id=self._scenes[0].lines[0].id if self._scenes and self._scenes[0].lines else "",
            selected_word_id=self._scenes[0].lines[0].words[0].id if self._scenes and self._scenes[0].lines and self._scenes[0].lines[0].words else "",
            selection_start_ms=0,
            selection_end_ms=0,
            settings=SimpleNamespace(elevenlabs_quality_mode="DRAFT_FLASH"),
        )

    def get_all_scenes(self) -> List[Scene]:
        return self._scenes

    def get_flat_lines(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for s_idx, sc in enumerate(self._scenes):
            for l_idx, ln in enumerate(sc.lines):
                out.append({"s_idx": s_idx, "l_idx": l_idx, "scene": sc, "line": ln})
        return out

    def find_line_info(self, line_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        target = line_id or self.project.selected_line_id
        for f in self.get_flat_lines():
            if f["line"].id == target:
                return f
        return None

    def announce(self, text: str, **_kw: Any) -> None:
        self.announced.append(text)

    def silence_announcer(self) -> None:
        self.silenced += 1

    def record_client_action(self, kind: str, desc: str, payload: Optional[Dict[str, Any]] = None) -> None:
        self.client_actions.append((kind, desc, payload or {}))

    def record_focus_change(self, element_id: str, panel_name: str) -> None:
        self.focus_changes.append((element_id, panel_name))

    def record_telemetry(self, kind: str, desc: str) -> None:
        self.telemetry_records.append((kind, desc))

    def select_word_cursor(self, word_id: str, cursor_ms: int, line_id: str, scene_id: str) -> None:
        self.project.selected_word_id = word_id
        self.project.cursor_ms = cursor_ms
        self.project.selected_line_id = line_id
        self.project.selected_scene_id = scene_id

    def start_playback(self, **kwargs: Any) -> None:
        self.playback_calls.append(kwargs)

    def pause_playback(self) -> None:
        self.paused += 1
        self.playing = False

    def is_currently_playing(self) -> bool:
        return self.playing

    def enqueue_generation(self, jobs: List[Any]) -> None:
        self.enqueued.extend(jobs)

    def _notify_state_change(self) -> None:
        self.state_notified += 1

    def announce_queue_status(self) -> None:
        self.queue_announced += 1

    def _dispatch_ui(self, fn: Callable[[], Any]) -> None:
        fn()


class _FakeScriptPanel(ScriptActionsMixin):
    def __init__(self, controller: Optional[_FakeController] = None) -> None:
        self.controller = controller or _FakeController()
        self.scene_idx = 0
        self.line_idx = 0
        self.word_idx = 0
        self.marker_idx = -1
        self.selection: Optional[Dict[str, Any]] = None
        self.pending_anchor: Optional[Dict[str, str]] = None
        self.cached_search_matches: List[Dict[str, Any]] = []
        self.cached_search_idx = 0
        self.list_ctrl = MagicMock()
        self._top_frame = SimpleNamespace()
        self.refreshed = 0
        self.synced = 0
        self.announced_lines: List[tuple] = []
        self.bound_menu_callbacks: List[Callable[[Any], Any]] = []
        self.popup_called = 0
        self.debounced_cbs: List[Callable[[], Any]] = []

    @property
    def all_scenes(self) -> List[Scene]:
        return self.controller.get_all_scenes()

    @property
    def flat_lines(self) -> List[Dict[str, Any]]:
        return self.controller.get_flat_lines()

    @property
    def current_scene(self) -> Optional[Scene]:
        scs = self.all_scenes
        return scs[min(len(scs) - 1, max(0, self.scene_idx))] if scs else None

    @property
    def current_line(self) -> Optional[DialogueLine]:
        sc = self.current_scene
        return sc.lines[min(len(sc.lines) - 1, max(0, self.line_idx))] if (sc and sc.lines) else None

    @property
    def current_word(self) -> Optional[WordToken]:
        ln = self.current_line
        return ln.words[min(len(ln.words) - 1, max(0, self.word_idx))] if (ln and ln.words) else None

    @property
    def current_global_idx(self) -> int:
        ln = self.current_line
        return self.global_index_of(ln.id) if ln else -1

    def global_index_of(self, line_id: Optional[str]) -> int:
        for i, f in enumerate(self.flat_lines):
            if f["line"].id == line_id:
                return i
        return -1

    def move_to_global(self, g_idx: int) -> None:
        f = self.flat_lines[g_idx]
        self.scene_idx = f["s_idx"]
        self.line_idx = f["l_idx"]
        self.word_idx = 0
        ln = f["line"]
        w = ln.words[0] if ln.words else None
        self.controller.select_word_cursor(w.id if w else "", w.start_ms if w else ln.start_ms, ln.id, f["scene"].id)

    def move_to_word(self, w_idx: int) -> None:
        self.word_idx = w_idx
        ln = self.current_line
        sc = self.current_scene
        if ln and sc and 0 <= w_idx < len(ln.words):
            w = ln.words[w_idx]
            self.controller.select_word_cursor(w.id, w.start_ms, ln.id, sc.id)

    def resolve_selection(self, sel: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not sel:
            return None
        if sel.get("kind") == "words":
            ln = next((f["line"] for f in self.flat_lines if f["line"].id == sel["line_id"]), None)
            if not ln:
                return None
            ids = [w.id for w in ln.words]
            ia = ids.index(sel["anchor_word_id"])
            ib = ids.index(sel["focus_word_id"])
            a, b = min(ia, ib), max(ia, ib)
            return {
                "kind": "words",
                "line": ln,
                "a": a,
                "b": b,
                "text": " ".join(w.text for w in ln.words[a : b + 1]),
                "start_ms": ln.words[a].start_ms,
                "end_ms": ln.words[b].end_ms,
            }
        if sel.get("kind") == "lines":
            ga = self.global_index_of(sel["anchor_line_id"])
            gb = self.global_index_of(sel["focus_line_id"])
            lo, hi = min(ga, gb), max(ga, gb)
            line_ids = sel.get("line_ids") or [self.flat_lines[i]["line"].id for i in range(lo, hi + 1)]
            return {
                "kind": "lines",
                "ga": lo,
                "gb": hi,
                "line_ids": line_ids,
                "start_ms": self.flat_lines[lo]["line"].start_ms,
                "end_ms": self.flat_lines[hi]["line"].end_ms,
            }
        return None

    def is_inside_selection(self, g_idx: int, w_idx: int, resolved: Optional[Dict[str, Any]]) -> bool:
        if not resolved:
            return False
        if resolved["kind"] == "words":
            return self.global_index_of(resolved["line"].id) == g_idx and resolved["a"] <= w_idx <= resolved["b"]
        return resolved["ga"] <= g_idx <= resolved["gb"]

    def apply_selection(self, sel: Optional[Dict[str, Any]], _kind: str) -> Optional[Dict[str, Any]]:
        self.selection = sel
        return self.resolve_selection(sel)

    def selection_note(self, was_in: bool, now_in: bool) -> str:
        if not was_in and now_in:
            return " (dentro da seleção)"
        if was_in and not now_in:
            return " (fora da seleção)"
        return ""

    def describe_selection(self, res: Optional[Dict[str, Any]]) -> str:
        if not res:
            return "vazia"
        return f"{len(res['line_ids'])} falas" if res["kind"] == "lines" else f'"{res["text"]}"'

    def describe_word_selection_short(self, res: Optional[Dict[str, Any]], w_text: str, is_home_end: bool = False) -> str:
        return f"sel:{w_text}:{'he' if is_home_end else 'step'}"

    def word_announcement(self, w_idx: int) -> str:
        ln = self.current_line
        return ln.words[w_idx].text if ln and 0 <= w_idx < len(ln.words) else ""

    def announce_line_at(self, g_idx: int, prefix: str = "", suffix: str = "", prev_line: Any = None) -> None:
        self.announced_lines.append((g_idx, prefix, suffix))
        f = self.flat_lines[g_idx]
        self.controller.announce(f"{prefix}{f['line'].speaker}: {f['line'].text}{suffix}")

    def line_details(self, line: DialogueLine, idx: int, total: int, scene: Scene) -> str:
        return f"Detalhes {line.speaker} ({idx + 1}/{total}) em {scene.title}"

    def format_credits_status_short(self, res: Dict[str, Any]) -> str:
        return f"Créditos: {res.get('remaining', 100)}"

    def get_speaker_cast_label(self, spk: str) -> str:
        return f"Voz({spk})"

    def _sync_controller_selection_context(self) -> Optional[Dict[str, Any]]:
        res = self.resolve_selection(self.selection)
        if not res:
            return None
        if res["kind"] == "lines":
            return {"kind": "lines", "count": len(res["line_ids"])}
        return {"kind": "words", "word_count": res["b"] - res["a"] + 1}

    def _refresh_ui(self) -> None:
        self.refreshed += 1

    def sync_from_project(self) -> None:
        self.synced += 1

    def _schedule_debounced_preview(self, cb: Callable[[], Any]) -> None:
        self.debounced_cbs.append(cb)
        cb()

    def GetTopLevelParent(self) -> Any:
        return self._top_frame

    def Bind(self, _evt: Any, handler: Callable[[Any], Any], source: Any = None) -> None:
        self.bound_menu_callbacks.append(handler)

    def PopupMenu(self, _menu: Any) -> bool:
        self.popup_called += 1
        return True


def _ctx_for(panel: _FakeScriptPanel, key_code: int, ch: str = "", ctrl: bool = False, alt: bool = False, shift: bool = False, is_repeat: bool = False) -> Dict[str, Any]:
    cur_line = panel.current_line
    cur_scene = panel.current_scene
    resolved = panel.resolve_selection(panel.selection)
    cur_g = panel.current_global_idx
    return {
        "key_code": key_code,
        "ch": ch,
        "ctrl": ctrl,
        "alt": alt,
        "shift": shift,
        "is_repeat": is_repeat,
        "cur_line": cur_line,
        "cur_scene": cur_scene,
        "cur_word": panel.current_word,
        "words": cur_line.words if cur_line else [],
        "lines": cur_scene.lines if cur_scene else [],
        "flat": panel.flat_lines,
        "cur_g": cur_g,
        "resolved": resolved,
        "inside": panel.is_inside_selection(cur_g, panel.word_idx, resolved),
    }


def test_key_audio_timing_volume_timing_and_critical_silence(monkeypatch: pytest.MonkeyPatch) -> None:
    panel = _FakeScriptPanel()
    vol_calls: List[Any] = []
    monkeypatch.setattr(bm, "adjust_script_volume", lambda req: (vol_calls.append(req), {"hit_limit": True, "limit_spoken": "Limite +24 dB"})[1])
    monkeypatch.setattr(bm, "adjust_script_timing", lambda req: {"hit_limit": False})

    assert key_aud.handle_audio_timing_key(panel, _ctx_for(panel, wx.WXK_UP, alt=True, shift=True)) is True
    assert panel.controller.silenced == 1
    assert vol_calls[-1].delta_db == 3.0
    assert panel.controller.announced[-1] == "Limite +24 dB"
    assert panel.controller.state_notified == 1

    panel.selection = {"kind": "words", "line_id": "l1", "anchor_word_id": "w1", "focus_word_id": "w2"}
    assert key_aud.handle_audio_timing_key(panel, _ctx_for(panel, wx.WXK_DOWN, alt=True)) is True
    assert vol_calls[-1].selection_kind == "words"
    assert vol_calls[-1].delta_db == -1.0

    panel.selection = {"kind": "lines", "anchor_line_id": "l1", "focus_line_id": "l2"}
    assert key_aud.handle_audio_timing_key(panel, _ctx_for(panel, wx.WXK_UP, alt=True)) is True
    assert vol_calls[-1].selection_kind == "lines"

    panel.selection = None
    assert key_aud.handle_audio_timing_key(panel, _ctx_for(panel, wx.WXK_RIGHT, alt=True)) is True
    assert panel.controller.silenced == 4
    assert panel.synced == 1

    import backend.services.workstation_pro_service as wps

    monkeypatch.setattr(wps, "adjust_contextual_word_or_line_timing", lambda *a, **kw: {"hit_limit": True, "limit_spoken": "Limite pausa"})
    panel.word_idx = 1
    assert key_aud.handle_audio_timing_key(panel, _ctx_for(panel, wx.WXK_LEFT, alt=True, shift=True)) is True
    assert panel.controller.announced[-1] == "Limite pausa"


def test_key_audio_timing_recording_chorus_j_l_p_s_q_d_e(monkeypatch: pytest.MonkeyPatch) -> None:
    panel = _FakeScriptPanel()
    monkeypatch.setattr(bm, "start_mic_recording", lambda req: {"ok": True, "spoken": "Gravando agora"})
    monkeypatch.setattr(bm, "stop_mic_recording", lambda req: {"ok": True, "spoken": "Parado"})
    monkeypatch.setattr(bm, "align_line_chorus", lambda req: {"ok": True, "spoken": f"Coro {req.technique}"})
    preview_called: List[str] = []
    monkeypatch.setattr(bm, "preview_cut", lambda word_id: preview_called.append(word_id))
    import backend.services.workstation_pro_service as wps
    monkeypatch.setattr(wps, "auto_level_project_dialogues", lambda *a, **kw: {"spoken": "Nivelado"})

    assert key_aud.handle_audio_timing_key(panel, _ctx_for(panel, ord("R"), ch="r")) is True
    assert panel.controller.announced[-1] == "Gravando agora"

    panel.controller.project.is_recording = True
    assert key_aud.handle_audio_timing_key(panel, _ctx_for(panel, ord("R"), ch="r", shift=True)) is True
    assert panel.controller.announced[-1] == "Parado"

    assert key_aud.handle_audio_timing_key(panel, _ctx_for(panel, ord("A"), ch="a")) is True
    assert "Coro PHRASES" in panel.controller.announced[-1]

    panel.current_line.voice_tracks = []
    assert key_aud.handle_audio_timing_key(panel, _ctx_for(panel, ord("A"), ch="a")) is True
    assert "apenas 1 faixa" in panel.controller.announced[-1]

    assert key_aud.handle_audio_timing_key(panel, _ctx_for(panel, ord("L"), ch="l", alt=True)) is True
    assert panel.controller.announced[-1] == "Nivelado"

    assert key_aud.handle_audio_timing_key(panel, _ctx_for(panel, ord("J"), ch="j")) is True
    assert "Início da fala" in panel.controller.announced[-1]
    assert key_aud.handle_audio_timing_key(panel, _ctx_for(panel, ord("L"), ch="l")) is True
    assert panel.word_idx == 2
    assert key_aud.handle_audio_timing_key(panel, _ctx_for(panel, ord("L"), ch="l")) is True
    assert "Fim da fala" in panel.controller.announced[-1]
    assert key_aud.handle_audio_timing_key(panel, _ctx_for(panel, ord("J"), ch="j")) is True
    assert panel.word_idx == 0

    sil_before = panel.controller.silenced
    assert key_aud.handle_audio_timing_key(panel, _ctx_for(panel, ord("P"), ch="p")) is True
    assert panel.controller.silenced == sil_before + 1
    assert preview_called == ["w1"]

    called: List[str] = []
    panel.focus_vst_for_line = lambda select_painter=False: called.append(f"vst_line:{select_painter}")
    panel.focus_vst_for_character = lambda select_painter=False: called.append(f"vst_char:{select_painter}")
    panel.cycle_quality_mode = lambda direction=1: called.append(f"q:{direction}")
    panel._open_quality_dropdown = lambda: called.append("q_dd")
    panel.cycle_line_hygiene = lambda direction=1: called.append(f"d:{direction}")
    panel._open_hygiene_dropdown = lambda: called.append("d_dd")
    panel._open_markers_dropdown = lambda: called.append("e_dd")
    panel.set_exit_anchor_point_at_cursor = lambda: called.append("alt_e")

    key_aud.handle_audio_timing_key(panel, _ctx_for(panel, ord("S"), ch="s"))
    key_aud.handle_audio_timing_key(panel, _ctx_for(panel, ord("S"), ch="s", shift=True))
    key_aud.handle_audio_timing_key(panel, _ctx_for(panel, ord("Q"), ch="q"))
    key_aud.handle_audio_timing_key(panel, _ctx_for(panel, ord("Q"), ch="q", ctrl=True))
    key_aud.handle_audio_timing_key(panel, _ctx_for(panel, ord("D"), ch="d", shift=True))
    key_aud.handle_audio_timing_key(panel, _ctx_for(panel, ord("D"), ch="d", ctrl=True))
    key_aud.handle_audio_timing_key(panel, _ctx_for(panel, ord("E"), ch="e"))
    key_aud.handle_audio_timing_key(panel, _ctx_for(panel, ord("E"), ch="e", alt=True))
    assert called == ["vst_line:True", "vst_char:True", "q:1", "q_dd", "d:-1", "d_dd", "e_dd", "alt_e"]


def test_key_editing_dialogs_handler_all_shortcuts(monkeypatch: pytest.MonkeyPatch) -> None:
    panel = _FakeScriptPanel()
    monkeypatch.setattr(bm, "cut_word", lambda **kw: {"ok": True})
    monkeypatch.setattr(bm, "update_elevenlabs_cast", lambda req: {"spoken": f"Cast {req.speaker}"})
    monkeypatch.setattr(bm, "get_elevenlabs_status", lambda **kw: {"remaining": 900})
    monkeypatch.setattr(key_edt, "handle_script_paste", lambda p, open_dialog=False: True)
    monkeypatch.setattr(key_edt, "handle_script_copy_sfx", lambda p: True)
    monkeypatch.setattr(key_edt, "handle_script_copy_text", lambda p: True)

    events: List[str] = []
    panel.delete_lines_with_ripple = lambda ids: events.append(f"del:{ids}")
    panel.remove_anchored_sfx_at_cursor = lambda: events.append("rem_sfx")
    panel.open_jump_direct_dialog = lambda: events.append("jump")
    panel.trigger_generation = lambda force_new=False: events.append(f"gen:{force_new}")
    panel.open_voice_catalog_dialog = lambda initial_tab="MY_VOICES": events.append(f"cat:{initial_tab}")
    panel.open_scene_manager_dialog = lambda: events.append("scene_mgr")
    panel.open_insert_lines_dialog = lambda pos="after": events.append(f"ins:{pos}")
    panel.announce_line_comment = lambda: events.append("comment")
    panel.open_voice_tracks_dialog = lambda: events.append("tracks")
    panel.open_unified_search_dialog = lambda: events.append("search")
    panel.navigate_search_occurrences = lambda d=1: events.append(f"f3:{d}")
    panel.open_speaker_edit_dialog = lambda: events.append("edit_spk")
    panel.open_line_edit_dialog = lambda: events.append("edit_ln")
    panel.open_paste_script_dialog = lambda: events.append("paste_dlg")
    panel.open_automation_keyframe_dialog = lambda: events.append("auto")
    panel.open_publication_metadata_dialog = lambda: events.append("meta")
    panel.merge_current_or_selected_lines = lambda: events.append("merge")

    assert key_edt.handle_editing_dialogs_key(panel, _ctx_for(panel, wx.WXK_BACK, ctrl=True)) is True
    assert key_edt.handle_editing_dialogs_key(panel, _ctx_for(panel, wx.WXK_DELETE, shift=True)) is True
    assert key_edt.handle_editing_dialogs_key(panel, _ctx_for(panel, wx.WXK_DELETE)) is True
    panel.selection = {"kind": "words", "line_id": "l1", "anchor_word_id": "w1", "focus_word_id": "w2"}
    assert key_edt.handle_editing_dialogs_key(panel, _ctx_for(panel, wx.WXK_DELETE)) is True
    assert panel.selection is None

    for args in [
        (ord("G"), "g", True, False, False),
        (ord("G"), "g", False, False, True),
        (ord("V"), "v", True, False, False),
        (ord("V"), "v", False, False, True),
        (ord("V"), "v", False, False, False),
        (ord("B"), "b", False, False, False),
        (ord("C"), "c", True, False, False),
        (ord("C"), "c", True, False, True),
        (ord("C"), "c", False, False, False),
        (ord("C"), "c", False, True, False),
        (wx.WXK_INSERT, "", False, False, True),
        (ord("H"), "h", False, False, False),
        (ord("H"), "h", False, False, True),
        (ord("U"), "u", False, False, False),
        (ord("L"), "l", False, False, True),
        (ord("F"), "f", True, False, False),
        (wx.WXK_F3, "", False, False, True),
        (ord("F"), "f", False, False, True),
        (ord("F"), "f", False, False, False),
        (ord("N"), "n", False, False, False),
        (ord("W"), "w", False, False, False),
        (ord("M"), "m", False, True, False),
        (ord("M"), "m", True, False, False),
    ]:
        kc, ch, ct, al, sh = args
        assert key_edt.handle_editing_dialogs_key(panel, _ctx_for(panel, kc, ch=ch, ctrl=ct, alt=al, shift=sh)) is True

    assert "del:['l1']" in events
    assert "rem_sfx" in events
    assert "jump" in events
    assert "gen:True" in events
    assert "cat:MY_VOICES" in events
    assert "cat:COMMUNITY" in events
    assert "scene_mgr" in events
    assert "ins:before" in events
    assert "comment" in events
    assert "tracks" in events
    assert "search" in events
    assert "f3:-1" in events
    assert "edit_spk" in events
    assert "edit_ln" in events
    assert "paste_dlg" in events
    assert "auto" in events
    assert "meta" in events
    assert "merge" in events
    assert panel.controller.queue_announced == 1


def test_key_nav_selection_handler_two_level_selection_and_navigation() -> None:
    panel = _FakeScriptPanel()
    assert key_nav.handle_nav_selection_key(panel, _ctx_for(panel, wx.WXK_RIGHT, shift=True)) is True
    assert panel.selection and panel.selection["kind"] == "words"
    assert key_nav.handle_nav_selection_key(panel, _ctx_for(panel, wx.WXK_END, shift=True)) is True
    assert panel.word_idx == 2
    assert key_nav.handle_nav_selection_key(panel, _ctx_for(panel, wx.WXK_ESCAPE)) is True
    assert panel.selection is None
    assert "Seleção removida" in panel.controller.announced[-1]
    assert key_nav.handle_nav_selection_key(panel, _ctx_for(panel, wx.WXK_ESCAPE)) is True
    assert "Nenhuma seleção ativa" in panel.controller.announced[-1]

    assert key_nav.handle_nav_selection_key(panel, _ctx_for(panel, wx.WXK_DOWN, shift=True)) is True
    assert panel.selection and panel.selection["kind"] == "lines"
    assert key_nav.handle_nav_selection_key(panel, _ctx_for(panel, wx.WXK_END, ctrl=True, shift=True)) is True
    assert key_nav.handle_nav_selection_key(panel, _ctx_for(panel, wx.WXK_ESCAPE)) is True

    panel.move_to_global(0)
    assert key_nav.handle_nav_selection_key(panel, _ctx_for(panel, wx.WXK_DOWN, ctrl=True)) is True
    assert panel.scene_idx == 1
    assert key_nav.handle_nav_selection_key(panel, _ctx_for(panel, wx.WXK_UP, ctrl=True)) is True
    assert panel.scene_idx == 0

    assert key_nav.handle_nav_selection_key(panel, _ctx_for(panel, wx.WXK_UP)) is True
    assert "Início do Roteiro" in panel.controller.announced[-1]
    assert key_nav.handle_nav_selection_key(panel, _ctx_for(panel, wx.WXK_DOWN)) is True
    assert panel.line_idx == 1
    assert key_nav.handle_nav_selection_key(panel, _ctx_for(panel, wx.WXK_DOWN)) is True
    assert panel.scene_idx == 1
    assert key_nav.handle_nav_selection_key(panel, _ctx_for(panel, wx.WXK_DOWN)) is True
    assert "Fim do Roteiro" in panel.controller.announced[-1]

    panel.move_to_global(0)
    assert key_nav.handle_nav_selection_key(panel, _ctx_for(panel, wx.WXK_END, ctrl=True)) is True
    assert panel.line_idx == 1
    assert key_nav.handle_nav_selection_key(panel, _ctx_for(panel, wx.WXK_HOME)) is True
    assert panel.word_idx == 0
    assert key_nav.handle_nav_selection_key(panel, _ctx_for(panel, wx.WXK_RIGHT, ctrl=True)) is True
    assert panel.word_idx == 1
    assert key_nav.handle_nav_selection_key(panel, _ctx_for(panel, wx.WXK_RIGHT, ctrl=True)) is True
    assert "Fim da fala" in panel.controller.announced[-1]

    assert key_nav.handle_nav_selection_key(panel, _ctx_for(panel, wx.WXK_TAB)) is True
    assert panel.marker_idx == 0
    assert key_nav.handle_nav_selection_key(panel, _ctx_for(panel, wx.WXK_TAB, shift=True)) is True
    assert panel.marker_idx == 1


def test_generation_voice_quality_and_scene_event_actions(monkeypatch: pytest.MonkeyPatch) -> None:
    panel = _FakeScriptPanel()
    panel.move_to_global(1)  # JOAO (único speaker)
    gen_act.trigger_generation(panel, force_new=False)
    assert len(panel.controller.enqueued) == 1
    assert panel.controller.enqueued[-1].line_id == "l2"

    panel.selection = {"kind": "words", "line_id": "l2", "anchor_word_id": "w4", "focus_word_id": "w5"}
    gen_act.trigger_generation(panel, force_new=True)
    assert len(panel.controller.enqueued) == 2

    panel.selection = {"kind": "lines", "anchor_line_id": "l1", "focus_line_id": "l2"}
    gen_act.trigger_generation(panel, force_new=False)
    assert len(panel.controller.enqueued) == 4

    # Dropdown de coro em open_speaker_dropdown_for_generation
    class _StubDropdown:
        def __init__(self, *a: Any, on_select: Any = None, items: Any = None, **kw: Any) -> None:
            self._on_select = on_select
            self._items = items or []
        def ShowModal(self) -> int:
            if self._on_select and self._items:
                self._on_select(self._items[0])
            return wx.ID_OK
        def Destroy(self) -> None:
            pass

    monkeypatch.setattr(gen_act, "CycleDropdownDialog", _StubDropdown)
    panel.move_to_global(0)
    panel.current_line.speaker = "ANA + JOAO"
    gen_act.open_speaker_dropdown_for_generation(panel, panel.current_line, None, force_new=False)
    assert len(panel.controller.enqueued) >= 5

    # voice_and_quality_actions
    monkeypatch.setattr(bm, "update_elevenlabs_config", lambda req: {"ok": True, "spoken": f"Qualidade {req.quality_mode}"})
    monkeypatch.setattr(bm, "apply_spatial", lambda req: {"spoken": f"Espacial {req.preset.value}"})
    monkeypatch.setattr(bm, "align_line_chorus", lambda req: {"spoken": f"Alinhado {req.technique}"})
    monkeypatch.setattr(vq_act, "CycleDropdownDialog", _StubDropdown)

    class _StubTracksDlg:
        def __init__(self, *a: Any, **kw: Any) -> None:
            self.open_vst_for_track_target_id = "l1::t1"
        def ShowModal(self) -> int:
            return wx.ID_OK
        def Destroy(self) -> None:
            pass

    class _StubCatalogDlg:
        def __init__(self, *a: Any, **kw: Any) -> None:
            pass
        def ShowModal(self) -> int:
            return wx.ID_OK
        def Destroy(self) -> None:
            pass

    monkeypatch.setattr(vq_act, "VoiceTracksDialog", _StubTracksDlg)
    monkeypatch.setattr(vq_act, "VoiceCatalogDialog", _StubCatalogDlg)
    opened_vst: List[tuple] = []
    panel._open_vst_target = lambda tt, tid, msg, select_painter=False: opened_vst.append((tt, tid, select_painter))

    vq_act.open_voice_tracks_dialog(panel)
    assert opened_vst == [("TRACK", "l1::t1", True)]
    vq_act.open_voice_catalog_dialog(panel, initial_tab="COMMUNITY")
    vq_act.cycle_quality_mode(panel, direction=1)
    assert "Qualidade STUDIO_V3" in panel.controller.announced[-1]
    vq_act.open_quality_dropdown(panel)
    vq_act.open_spatial_dropdown(panel)
    vq_act.open_chorus_dropdown(panel)

    # scene_events_and_manager_actions
    l_idx, ln, w_idx, w = scn_act.resolve_scene_event_target(panel.current_scene, panel.current_scene.scene_events[0])
    assert (l_idx, ln.id, w_idx, w.id) == (0, "l1", 1, "w2")
    scn_act.focus_scene_event(panel, 0)
    assert "Chuva" in panel.controller.announced[-1]
    scn_act.focus_scene_event(panel, 1)
    assert "Trovão" in panel.controller.announced[-1]

    monkeypatch.setattr(bm, "remove_anchored_sfx", lambda req: {"ok": True, "spoken": "SFX removido"})
    scn_act.remove_anchored_sfx_at_cursor(panel)
    assert panel.marker_idx == -1
    assert panel.controller.announced[-1] == "SFX removido"

    class _StubEventsDlg:
        def __init__(self, *a: Any, **kw: Any) -> None:
            self.open_vst_for_event_id = "ev1"
            self.jump_target = None
            self.selected_index = 0
        def ShowModal(self) -> int:
            return wx.ID_OK
        def Destroy(self) -> None:
            pass

    class _StubSceneMgrDlg:
        def __init__(self, *a: Any, **kw: Any) -> None:
            self.jumped_scene_id = "s2"
        def ShowModal(self) -> int:
            return wx.ID_OK
        def Destroy(self) -> None:
            pass

    vst_mock = SimpleNamespace(select_event_target=MagicMock(), focus_main_control=MagicMock())
    panel._top_frame = SimpleNamespace(switch_to_panel=MagicMock(), vst_panel=vst_mock)
    monkeypatch.setattr(scn_act, "SceneEventsManagerDialog", _StubEventsDlg)
    monkeypatch.setattr(scn_act, "SceneManagerDialog", _StubSceneMgrDlg)
    scn_act.open_markers_dropdown(panel)
    vst_mock.select_event_target.assert_called_once_with("ev1", announce=True)

    panel.controller.active_panel = "MIXER"
    assert scn_act.open_scene_manager_dialog(panel) is True
    assert panel.controller.project.selected_scene_id == "s2"


def test_line_dialogs_edits_search_jump_vst_hygiene_and_context_menu(monkeypatch: pytest.MonkeyPatch) -> None:
    panel = _FakeScriptPanel()
    monkeypatch.setattr(bm, "insert_script_lines", lambda req: {"ok": True, "spoken": "Inserido", "inserted_line_ids": ["l2"]})
    monkeypatch.setattr(bm, "update_script_line", lambda req: {"ok": True, "spoken": "Fala atualizada"})
    monkeypatch.setattr(bm, "paste_script", lambda req: {"ok": True, "spoken": "Roteiro colado"})

    class _StubInsertDlg:
        def __init__(self, *a: Any, on_done: Any = None, **kw: Any) -> None:
            self._on_done = on_done
        def ShowModal(self) -> int:
            self._on_done("after", "ANA: Oi", True)
            return wx.ID_OK
        def Destroy(self) -> None:
            pass

    class _StubLineEditDlg:
        def __init__(self, *a: Any, on_done: Any = None, **kw: Any) -> None:
            self._on_done = on_done
        def ShowModal(self) -> int:
            self._on_done("Novo texto", False)
            return wx.ID_OK
        def Destroy(self) -> None:
            pass

    class _StubSpkDlg:
        def __init__(self, *a: Any, on_done: Any = None, **kw: Any) -> None:
            self._on_done = on_done
        def ShowModal(self) -> int:
            self._on_done("MARIA")
            return wx.ID_OK
        def Destroy(self) -> None:
            pass

    class _StubPasteDlg:
        def __init__(self, *a: Any, on_done: Any = None, **kw: Any) -> None:
            self._on_done = on_done
        def ShowModal(self) -> int:
            self._on_done("ANA: Olá", "s1")
            return wx.ID_OK
        def Destroy(self) -> None:
            pass

    monkeypatch.setattr(dlg_act, "InsertLinesDialog", _StubInsertDlg)
    monkeypatch.setattr(dlg_act, "LineEditDialog", _StubLineEditDlg)
    monkeypatch.setattr(dlg_act, "SpeakerEditDialog", _StubSpkDlg)
    monkeypatch.setattr(dlg_act, "PasteScriptDialog", _StubPasteDlg)

    dlg_act.open_insert_lines_dialog(panel)
    dlg_act.open_line_edit_dialog(panel)
    dlg_act.open_speaker_edit_dialog(panel)
    dlg_act.open_paste_script_dialog(panel)
    assert len(panel.controller.enqueued) == 1
    assert "Roteiro colado" in panel.controller.announced[-1]

    # line_edit_actions
    edt_act.announce_line_comment(panel)
    assert "Falar suave" in panel.controller.announced[-1]
    panel.selection = {"kind": "lines", "anchor_line_id": "l1", "focus_line_id": "l2"}
    edt_act.announce_line_comment(panel)
    assert "Comentários na seleção" in panel.controller.announced[-1]

    monkeypatch.setattr(bm, "api_delete_script_lines", lambda req: {"ok": True})
    edt_act.delete_lines_with_ripple(panel, ["l1"])
    assert "Fala de ANA apagada" in panel.controller.announced[-1]

    monkeypatch.setattr(bm, "ScriptMergeLinesRequest", lambda **kw: SimpleNamespace(**kw), raising=False)
    monkeypatch.setattr(bm, "api_merge_script_lines", lambda req: {"ok": True, "merged_line_id": "l1", "spoken": "Unidas"}, raising=False)
    edt_act.merge_current_or_selected_lines(panel)
    assert panel.controller.announced[-1] == "Unidas"

    # search_and_jump_actions
    srch_act.navigate_search_occurrences(panel, 1)
    assert "Nenhuma busca recente" in panel.controller.announced[-1]
    panel.cached_search_matches = [
        {"global_index": 0, "word_idx": 1, "speaker": "ANA", "preview": "mundo"},
        {"global_index": 2, "word_idx": 0, "speaker": "ANA", "preview": "Nova"},
    ]
    panel.cached_search_idx = 0
    srch_act.navigate_search_occurrences(panel, 1)
    assert panel.scene_idx == 1
    assert "Ocorrência 2 de 2" in panel.controller.announced[-1]

    srch_act.select_all_lines_for_speaker(panel, "ANA")
    assert "2 falas de ANA selecionadas" in panel.controller.announced[-1]
    srch_act.select_all_lines_for_speaker(panel, "INEXISTENTE")
    assert "Nenhuma fala encontrada" in panel.controller.announced[-1]

    srch_act.jump_direct(panel, {"mode": "line", "line_ordinal": 2})
    assert panel.line_idx == 1
    srch_act.jump_direct(panel, {"mode": "time", "seconds": 0.5})
    assert panel.line_idx == 0 and panel.word_idx == 1

    # vst_playback_and_hygiene_actions
    panel.selection = None
    assert vst_act.trigger_contextual_space_playback(panel, loop=False, ctrl=False) is True
    assert panel.controller.playback_calls[-1]["mode"] == "LINE_ONLY"
    assert vst_act.trigger_contextual_space_playback(panel, loop=True, ctrl=True) is True
    assert panel.controller.playback_calls[-1]["mode"] == "CONTINUOUS"
    panel.controller.playing = True
    assert vst_act.trigger_contextual_space_playback(panel) is True
    assert panel.controller.paused == 1

    vst_stub = SimpleNamespace(
        set_target=MagicMock(),
        focus_main_control=MagicMock(),
        current_target=SimpleNamespace(label="Fala ANA", target_type="LINE", target_id="l1", speaker="ANA", layer=StemLayer.VOICES),
        current_chain=[SimpleNamespace(name="Comp", plugin_id="comp")],
        current_plugin=SimpleNamespace(name="Comp"),
        available_targets=[],
    )
    panel._top_frame = SimpleNamespace(vst_panel=vst_stub, switch_to_panel=MagicMock())
    vst_act.focus_vst_for_line(panel, select_painter=True)
    assert "1 plugins ativos" in panel.controller.announced[-1]
    vst_act.focus_vst_for_character(panel, select_painter=False)
    assert vst_stub.set_target.call_count == 2

    import backend.services.studio_pro_service as sps
    monkeypatch.setattr(sps, "cycle_or_set_line_hygiene", lambda *a, **kw: {"ok": True, "spoken": "Higiene Studio"})
    vst_act.cycle_line_hygiene(panel, direction=1)
    assert panel.controller.announced[-1] == "Higiene Studio"

    # context_menu_actions + ScriptActionsMixin dispatch
    _ensure_wx_app()
    ctx_act.show_script_context_menu(panel, MagicMock())
    assert panel.popup_called == 1
    assert len(panel.bound_menu_callbacks) >= 20

    raw_evt = MagicMock()
    assert panel.handle_key_event(wx.WXK_F12, raw_event=raw_evt) is False
    raw_evt.Skip.assert_called_once()


def test_waveform_canvas_and_timeline_view_sync_real_wx() -> None:
    _ensure_wx_app()
    ctrl = _FakeController()
    frame = wx.Frame(None)
    try:
        clicked: List[int] = []
        wf = WaveformCanvas(frame, ctrl, on_word_clicked=lambda idx: clicked.append(idx))
        assert wf.AcceptsFocus() is False
        assert wf.AcceptsFocusFromKeyboard() is False
        wf.SetSize((300, 78))
        mouse_evt = SimpleNamespace(GetX=lambda: 150)
        wf._on_left_down(mouse_evt)
        assert clicked == [1]

        class _TestTimelinePanel(ScriptTimelineViewMixin, wx.Panel):
            def __init__(self, parent: wx.Window) -> None:
                wx.Panel.__init__(self, parent)
                self._init_timeline_state(ctrl)

            def _on_key_down(self, event: wx.KeyEvent) -> None:
                event.Skip()

            def _on_context_menu(self, event: wx.ContextMenuEvent) -> None:
                event.Skip()

            def global_index_of(self, line_id: Optional[str]) -> int:
                for i, f in enumerate(self.flat_lines):
                    if f["line"].id == line_id:
                        return i
                return -1

            def move_to_word(self, w_idx: int) -> None:
                self.word_idx = w_idx

            def move_to_global(self, g_idx: int) -> None:
                f = self.flat_lines[g_idx]
                self.scene_idx, self.line_idx, self.word_idx = f["s_idx"], f["l_idx"], 0

            def resolve_selection(self, sel: Any) -> Any:
                return None

            def describe_selection(self, res: Any) -> str:
                return ""

            def get_speaker_cast_label(self, spk: str) -> str:
                return f"Voz-{spk}"

            def line_announcement(self, ln: Any, idx: int, total: int, sc: Any) -> str:
                return f"{ln.speaker}: {ln.text}"

        tp = _TestTimelinePanel(frame)
        assert tp.list_ctrl.GetItemCount() == 3
        tp.focus_main_control()
        assert ctrl.focus_changes[-1] == ("script-timeline-focus-zone", "SCRIPT")
        tp._on_waveform_word_clicked(2)
        assert tp.word_idx == 2
        assert "bonito" in ctrl.announced[-1]

        list_evt = SimpleNamespace(GetIndex=lambda: 1)
        tp._on_mouse_item_selected(list_evt)
        assert tp.line_idx == 1

        char_evt_alpha = SimpleNamespace(GetKeyCode=lambda: ord("a"), ControlDown=lambda: False, AltDown=lambda: False, Skip=MagicMock())
        tp._on_char_block_typeahead(char_evt_alpha)
        char_evt_alpha.Skip.assert_not_called()

        char_evt_ctrl = SimpleNamespace(GetKeyCode=lambda: ord("a"), ControlDown=lambda: True, AltDown=lambda: False, Skip=MagicMock())
        tp._on_char_block_typeahead(char_evt_ctrl)
        char_evt_ctrl.Skip.assert_called_once()

        called_deb: List[bool] = []
        tp._schedule_debounced_preview(lambda: called_deb.append(True))
        assert called_deb == [True]
    finally:
        frame.Destroy()
