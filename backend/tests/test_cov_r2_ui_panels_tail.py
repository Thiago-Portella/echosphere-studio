from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock

import pytest
import wx

from backend.models.project import PluginInstance, PluginParameter, StemLayer
from ui_wx.panels import mixer_actions
from ui_wx.panels.script import (
    key_audio_timing_handler,
    search_and_jump_actions,
    vst_playback_and_hygiene_actions,
)
from ui_wx.panels.script.waveform_canvas import WaveformCanvas
from ui_wx.panels.vst_rack import vst_chain_actions, vst_param_actions
from ui_wx.panels.vst_rack_panel import VstRackPanel
from ui_wx.panels.vst_rack_targets import VstTargetItem

_WX_APP: Optional[wx.App] = None


def _ensure_wx_app() -> wx.App:
    global _WX_APP
    app = wx.GetApp()
    if app is None:
        _WX_APP = wx.App(False)
        app = _WX_APP
    return app


def _make_key_event(
    key_code: int,
    *,
    ctrl: bool = False,
    shift: bool = False,
    alt: bool = False,
    auto_repeat: bool = False,
) -> SimpleNamespace:
    skipped: List[bool] = []
    return SimpleNamespace(
        GetKeyCode=lambda: key_code,
        ControlDown=lambda: ctrl,
        ShiftDown=lambda: shift,
        AltDown=lambda: alt,
        IsAutoRepeat=lambda: auto_repeat,
        Skip=lambda: skipped.append(True),
        _skipped=skipped,
    )


def _make_word(wid: str, text: str, start_ms: int, end_ms: int) -> SimpleNamespace:
    return SimpleNamespace(id=wid, text=text, start_ms=start_ms, end_ms=end_ms)


def _make_line(
    lid: str,
    speaker: str,
    text: str,
    start_ms: int = 0,
    end_ms: int = 1000,
    words: Optional[List[Any]] = None,
    voice_tracks: Optional[List[Any]] = None,
    chorus_alignment_mode: str = "ORIGINAL",
    hygiene_mode: str = "INHERIT",
) -> SimpleNamespace:
    return SimpleNamespace(
        id=lid,
        speaker=speaker,
        text=text,
        start_ms=start_ms,
        end_ms=end_ms,
        words=words if words is not None else [_make_word(f"{lid}_w0", "Ola", start_ms, start_ms + 500), _make_word(f"{lid}_w1", "mundo", start_ms + 500, end_ms)],
        voice_tracks=voice_tracks if voice_tracks is not None else [],
        chorus_alignment_mode=chorus_alignment_mode,
        hygiene_mode=hygiene_mode,
    )


def _make_plugin(
    instance_id: str = "inst-1",
    name: str = "CompPro",
    bypassed: bool = False,
    params: Optional[List[PluginParameter]] = None,
) -> PluginInstance:
    if params is None:
        params = [
            PluginParameter(
                id="gain",
                name="Ganho",
                value=0.0,
                min_value=-24.0,
                max_value=24.0,
                step=1.0,
                fine_step=0.1,
                unit="dB",
                category="Principais",
                default_value=0.0,
            ),
            PluginParameter(
                id="freq",
                name="Frequência",
                value=1000.0,
                min_value=20.0,
                max_value=20000.0,
                step=100.0,
                fine_step=10.0,
                unit="Hz",
                category="Frequências",
                default_value=1000.0,
            ),
            PluginParameter(
                id="mix",
                name="Mixagem",
                value=50.0,
                min_value=0.0,
                max_value=100.0,
                step=5.0,
                fine_step=1.0,
                unit="%",
                category="Saída",
                default_value=50.0,
            ),
        ]
    return PluginInstance(
        instance_id=instance_id,
        plugin_id=name.lower(),
        name=name,
        category="Dinâmica",
        bypassed=bypassed,
        parameters=params,
    )


# ---------------------------------------------------------------------------
# 1. ui_wx/panels/mixer_actions.py
# ---------------------------------------------------------------------------


def _make_mixer_panel(selected_idx: int = 0) -> SimpleNamespace:
    stems = {
        layer: SimpleNamespace(
            name=f"Camada {layer.value}",
            gain_db=0.0,
            pan=0.0,
            muted=False,
            solo=False,
            ducking=SimpleNamespace(enabled=False),
        )
        for layer in mixer_actions.STEM_ORDER
    }
    project = SimpleNamespace(
        stems=stems,
        is_playing=False,
        cursor_ms=250,
        settings=SimpleNamespace(master_gain_db=-1.0),
    )
    announcements: List[str] = []
    silenced: List[bool] = []
    playbacks: List[Dict[str, Any]] = []
    controller = SimpleNamespace(
        project=project,
        announce=lambda msg: announcements.append(msg),
        silence_announcer=lambda: silenced.append(True),
        start_playback=lambda **kw: playbacks.append(kw),
    )
    switched: List[tuple[str, bool]] = []
    top_frame = SimpleNamespace(switch_to_panel=lambda name, announce=True: switched.append((name, announce)))
    synced: List[bool] = []
    selected_history: List[int] = []

    panel = SimpleNamespace(
        controller=controller,
        selected_idx=selected_idx,
        vertical_inspection_mode=False,
        list_ctrl=object(),
        sync_from_project=lambda: synced.append(True),
        GetTopLevelParent=lambda: top_frame,
        _announcements=announcements,
        _silenced=silenced,
        _playbacks=playbacks,
        _switched=switched,
        _synced=synced,
        _selected_history=selected_history,
    )
    panel.select_layer_index = lambda idx: selected_history.append(idx)
    panel.announce_current_layer = lambda prefix="": mixer_actions.announce_current_layer(panel, prefix)
    panel.adjust_selected_gain = lambda d: mixer_actions.adjust_selected_gain(panel, d)
    panel.adjust_selected_pan = lambda d: mixer_actions.adjust_selected_pan(panel, d)
    panel.toggle_ducking = lambda: mixer_actions.toggle_ducking(panel)
    panel.toggle_mute = lambda: mixer_actions.toggle_mute(panel)
    panel.toggle_solo = lambda: mixer_actions.toggle_solo(panel)
    panel.open_ducking_config_dialog = lambda: mixer_actions.open_ducking_config_dialog(panel)
    panel.toggle_vertical_inspection = lambda: mixer_actions.toggle_vertical_inspection(panel)
    panel.open_layer_dropdown = lambda: mixer_actions.open_layer_dropdown(panel)
    panel.announce_mix_health = lambda: announcements.append("HEALTH_OK")
    return panel


def test_mixer_actions_gain_pan_toggles_and_master_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    panel = _make_mixer_panel(selected_idx=0)
    panel.selected_layer = mixer_actions.STEM_ORDER[0]

    calls: List[Any] = []
    fake_bm = SimpleNamespace(
        StemUpdateRequest=lambda **kw: SimpleNamespace(**kw),
        update_stem_parameters=lambda req: (calls.append(req), {"spoken": ""})[1],
    )
    monkeypatch.setattr(mixer_actions, "bm", fake_bm)
    monkeypatch.setattr(mixer_actions, "_dep", lambda name, fallback: fake_bm if name == "bm" else fallback)

    # Ganho normal + auto playback
    mixer_actions.adjust_selected_gain(panel, 1.5)
    assert len(calls) == 1 and calls[-1].gain_db == 1.5
    assert panel._silenced and len(panel._playbacks) == 1

    # Ganho atingindo teto máximo
    panel.controller.project.stems[panel.selected_layer].gain_db = mixer_actions.MAX_STEM_GAIN_DB - 0.5
    panel.controller.project.is_playing = True
    mixer_actions.adjust_selected_gain(panel, 2.0)
    assert "máximo" in panel._announcements[-1]

    # Ganho atingindo piso mínimo
    panel.controller.project.stems[panel.selected_layer].gain_db = mixer_actions.MIN_STEM_GAIN_DB + 0.5
    mixer_actions.adjust_selected_gain(panel, -5.0)
    assert "mínimo" in panel._announcements[-1]

    # Pan, Ducking, Mute, Solo na camada normal
    mixer_actions.adjust_selected_pan(panel, 0.25)
    assert "Pan:" in panel._announcements[-1]
    mixer_actions.toggle_ducking(panel)
    assert "Auto-Ducking Ativado" in panel._announcements[-1]
    mixer_actions.toggle_mute(panel)
    assert "Mute Ativado" in panel._announcements[-1]
    mixer_actions.toggle_solo(panel)
    assert "Solo Ativado" in panel._announcements[-1]

    # Inspeção vertical alterna nos dois sentidos
    mixer_actions.toggle_vertical_inspection(panel)
    assert panel.vertical_inspection_mode is True
    assert "Inspeção Vertical ativado" in panel._announcements[-1]
    mixer_actions.toggle_vertical_inspection(panel)
    assert panel.vertical_inspection_mode is False
    assert "Modo Padrão do Mixer" in panel._announcements[-1]

    # Master Bus: redireciona ganho/mute e bloqueia pan/ducking/solo/dialog
    master_calls: List[Any] = []
    monkeypatch.setattr(
        mixer_actions,
        "_dep",
        lambda name, fallback: (
            (lambda p, d: master_calls.append(("gain", d)))
            if name == "adjust_master_bus_gain"
            else ((lambda p: master_calls.append(("mono", True))) if name == "toggle_master_mono_check" else fallback)
        ),
    )
    panel.selected_idx = len(mixer_actions.STEM_ORDER)
    mixer_actions.adjust_selected_gain(panel, 1.0)
    mixer_actions.toggle_mute(panel)
    assert master_calls == [("gain", 1.0), ("mono", True)]

    mixer_actions.adjust_selected_pan(panel, 0.1)
    assert "Master Bus não possui controle de Pan" in panel._announcements[-1]
    mixer_actions.toggle_ducking(panel)
    assert "Auto-Ducking não se aplica ao Master Bus" in panel._announcements[-1]
    mixer_actions.toggle_solo(panel)
    assert "Solo não se aplica ao Master Bus" in panel._announcements[-1]
    mixer_actions.open_ducking_config_dialog(panel)
    assert "Configuração de Auto-Ducking não se aplica" in panel._announcements[-1]


def test_mixer_actions_dialogs_keys_and_context_menu(monkeypatch: pytest.MonkeyPatch) -> None:
    _ensure_wx_app()
    panel = _make_mixer_panel(selected_idx=0)
    panel.selected_layer = mixer_actions.STEM_ORDER[0]

    # Dialogs (DuckingConfigDialog e CycleDropdownDialog)
    opened: List[str] = []

    class _FakeDuckDlg:
        def __init__(self, **kw: Any) -> None:
            opened.append(f"duck:{kw['layer'].value}")

        def ShowModal(self) -> int:
            return wx.ID_OK

        def Destroy(self) -> None:
            opened.append("duck:destroy")

    class _FakeCycleDlg:
        def __init__(self, **kw: Any) -> None:
            opened.append(f"cycle:{len(kw['items'])}")
            self._on_select = kw["on_select"]
            self._items = kw["items"]

        def ShowModal(self) -> int:
            self._on_select(self._items[-1])
            return wx.ID_OK

        def Destroy(self) -> None:
            opened.append("cycle:destroy")

    monkeypatch.setattr(
        mixer_actions,
        "_dep",
        lambda name, fallback: (
            _FakeDuckDlg
            if name == "DuckingConfigDialog"
            else (_FakeCycleDlg if name == "CycleDropdownDialog" else ((lambda *a: False) if name == "handle_mixer_pro_key" else fallback))
        ),
    )

    mixer_actions.open_ducking_config_dialog(panel)
    mixer_actions.open_layer_dropdown(panel)
    assert "duck:destroy" in opened and "cycle:destroy" in opened
    assert panel._selected_history[-1] == len(mixer_actions.STEM_ORDER)

    # Atalhos de teclado
    actions_called: List[Any] = []
    panel.open_layer_dropdown = lambda: actions_called.append("open_layer_dd")
    panel.open_ducking_config_dialog = lambda: actions_called.append("open_duck_dlg")
    panel.toggle_ducking = lambda: actions_called.append("toggle_duck")
    panel.toggle_vertical_inspection = lambda: actions_called.append("toggle_vert")
    panel.toggle_mute = lambda: actions_called.append("toggle_mute")
    panel.toggle_solo = lambda: actions_called.append("toggle_solo")
    panel.adjust_selected_gain = lambda d: actions_called.append(("gain", d))
    panel.adjust_selected_pan = lambda d: actions_called.append(("pan", d))
    panel.announce_current_layer = lambda: actions_called.append("announce_layer")

    # Auto-repeat em letra é ignorado
    mixer_actions.handle_mixer_key_down(panel, _make_key_event(ord("M"), auto_repeat=True))
    assert actions_called == []

    # ESC volta ao roteiro
    mixer_actions.handle_mixer_key_down(panel, _make_key_event(wx.WXK_ESCAPE))
    assert panel._switched[-1] == ("SCRIPT", False)

    # L, Shift+L, Ctrl+L, D, Shift+D, I, M, S, H
    mixer_actions.handle_mixer_key_down(panel, _make_key_event(ord("L")))
    mixer_actions.handle_mixer_key_down(panel, _make_key_event(ord("L"), shift=True))
    mixer_actions.handle_mixer_key_down(panel, _make_key_event(ord("L"), ctrl=True))
    mixer_actions.handle_mixer_key_down(panel, _make_key_event(ord("D")))
    mixer_actions.handle_mixer_key_down(panel, _make_key_event(ord("D"), shift=True))
    mixer_actions.handle_mixer_key_down(panel, _make_key_event(ord("I")))
    mixer_actions.handle_mixer_key_down(panel, _make_key_event(ord("M")))
    mixer_actions.handle_mixer_key_down(panel, _make_key_event(ord("S")))
    mixer_actions.handle_mixer_key_down(panel, _make_key_event(ord("H")))
    assert "open_layer_dd" in actions_called
    assert "toggle_duck" in actions_called and "open_duck_dlg" in actions_called
    assert "toggle_vert" in actions_called and "toggle_mute" in actions_called and "toggle_solo" in actions_called
    assert "HEALTH_OK" in panel._announcements

    # Modo padrão: Setas Cima/Baixo mudam camada; Esquerda/Direita mudam ganho
    panel.selected_idx = 0
    mixer_actions.handle_mixer_key_down(panel, _make_key_event(wx.WXK_DOWN))
    assert panel.selected_idx == 1 and "announce_layer" in actions_called
    mixer_actions.handle_mixer_key_down(panel, _make_key_event(wx.WXK_RIGHT, shift=True))
    assert ("gain", 0.5) in actions_called

    # Modo inspeção vertical: Cima/Baixo = ganho; Esquerda/Direita = pan
    panel.vertical_inspection_mode = True
    mixer_actions.handle_mixer_key_down(panel, _make_key_event(wx.WXK_UP))
    mixer_actions.handle_mixer_key_down(panel, _make_key_event(wx.WXK_LEFT, shift=True))
    assert ("gain", 1.5) in actions_called
    assert ("pan", -0.02) in actions_called

    # Tecla desconhecida faz Skip()
    ev_skip = _make_key_event(ord("Z"))
    mixer_actions.handle_mixer_key_down(panel, ev_skip)
    assert ev_skip._skipped == [True]

    # Menu de contexto em painel wx real com PopupMenu interceptado
    frame = wx.Frame(None)
    try:
        real_panel = wx.Panel(frame)
        real_panel.adjust_selected_gain = lambda d: actions_called.append(("ctx_gain", d))
        real_panel.toggle_mute = lambda: None
        real_panel.toggle_solo = lambda: None
        real_panel.toggle_ducking = lambda: None
        real_panel.open_ducking_config_dialog = lambda: None
        real_panel.toggle_vertical_inspection = lambda: None
        real_panel.announce_mix_health = lambda: None
        popped_counts: List[int] = []
        real_panel.PopupMenu = lambda m: (popped_counts.append(m.GetMenuItemCount()), True)[1]
        mixer_actions.show_mixer_context_menu(real_panel, MagicMock())
        assert popped_counts == [10]
    finally:
        frame.Destroy()


# ---------------------------------------------------------------------------
# 2. ui_wx/panels/script/waveform_canvas.py
# ---------------------------------------------------------------------------


def test_waveform_canvas_focus_click_and_paint(monkeypatch: pytest.MonkeyPatch) -> None:
    _ensure_wx_app()
    frame = wx.Frame(None, size=(400, 120))
    try:
        ln = _make_line("l1", "Ana", "Ola mundo novo", words=[
            _make_word("w0", "Ola", 0, 300),
            _make_word("w1", "mundo", 300, 600),
            _make_word("w2", "novo", 600, 900),
        ])
        info_box: Dict[str, Any] = {"info": None}
        ctrl = SimpleNamespace(
            find_line_info=lambda: info_box["info"],
            project=SimpleNamespace(selected_word_id="w1"),
        )
        clicked: List[int] = []
        canvas = WaveformCanvas(frame, ctrl, on_word_clicked=lambda idx: clicked.append(idx))
        canvas.SetSize((300, 78))

        assert canvas.AcceptsFocus() is False
        assert canvas.AcceptsFocusFromKeyboard() is False

        # Clique sem linha ativa não dispara callback
        canvas._on_left_down(SimpleNamespace(GetX=lambda: 50))
        assert clicked == []

        # Clique com linha sem palavras não dispara callback
        info_box["info"] = {"line": SimpleNamespace(words=[])}
        canvas._on_left_down(SimpleNamespace(GetX=lambda: 50))
        assert clicked == []

        # Clique com 3 palavras mapeia corretamente
        info_box["info"] = {"line": ln}
        canvas._on_left_down(SimpleNamespace(GetX=lambda: 10))
        canvas._on_left_down(SimpleNamespace(GetX=lambda: 150))
        canvas._on_left_down(SimpleNamespace(GetX=lambda: 295))
        assert clicked == [0, 1, 2]

        # Pintura usando wx.MemoryDC substituindo AutoBufferedPaintDC
        bmp = wx.Bitmap(300, 78)
        drawn_texts: List[str] = []

        class _ProxyDC:
            def __init__(self, _win: Any) -> None:
                self._dc = wx.MemoryDC(bmp)

            def SetBackground(self, brush: Any) -> None:
                self._dc.SetBackground(brush)

            def Clear(self) -> None:
                self._dc.Clear()

            def SetBrush(self, b: Any) -> None:
                self._dc.SetBrush(b)

            def SetPen(self, p: Any) -> None:
                self._dc.SetPen(p)

            def DrawRoundedRectangle(self, *a: Any) -> None:
                self._dc.DrawRoundedRectangle(*a)

            def DrawLine(self, *a: Any) -> None:
                self._dc.DrawLine(*a)

            def SetTextForeground(self, c: Any) -> None:
                self._dc.SetTextForeground(c)

            def DrawText(self, txt: str, x: int, y: int) -> None:
                drawn_texts.append(txt)
                self._dc.DrawText(txt, x, y)

        monkeypatch.setattr(wx, "AutoBufferedPaintDC", _ProxyDC)
        # Sem info
        info_box["info"] = None
        canvas._on_paint(MagicMock())
        assert drawn_texts == []

        # Com palavras (incluindo palavra selecionada w1 e não selecionadas w0, w2)
        info_box["info"] = {"line": ln}
        canvas._on_paint(MagicMock())
        assert drawn_texts == ["Ola", "mundo", "novo"]
    finally:
        frame.Destroy()


# ---------------------------------------------------------------------------
# 3. ui_wx/panels/script/key_audio_timing_handler.py
# ---------------------------------------------------------------------------


def _make_script_timing_panel(line: Any, word_idx: int = 0) -> SimpleNamespace:
    announcements: List[str] = []
    silenced: List[bool] = []
    actions: List[tuple] = []
    playbacks: List[Dict[str, Any]] = []
    moved_words: List[int] = []
    refreshed: List[bool] = []
    synced: List[bool] = []
    debounced: List[Any] = []
    project = SimpleNamespace(
        is_recording=False,
        is_playing=False,
        selected_word_id=None,
        selection_start_ms=0,
        selection_end_ms=0,
    )
    controller = SimpleNamespace(
        project=project,
        audio_engine=SimpleNamespace(
            refresh_active_playback_or_preview=MagicMock(),
            adjust_line_dramatic_pause=MagicMock(),
        ),
        announce=lambda msg: announcements.append(msg),
        silence_announcer=lambda: silenced.append(True),
        record_client_action=lambda kind, desc, meta=None: actions.append((kind, desc, meta)),
        start_playback=lambda **kw: playbacks.append(kw),
        _notify_state_change=lambda: actions.append(("NOTIFY", "", None)),
    )
    panel = SimpleNamespace(
        controller=controller,
        word_idx=word_idx,
        selection=None,
        sync_from_project=lambda: synced.append(True),
        _refresh_ui=lambda: refreshed.append(True),
        _schedule_debounced_preview=lambda fn: debounced.append(fn),
        move_to_word=lambda idx: moved_words.append(idx),
        trigger_contextual_space_playback=lambda loop=False, ctrl=False: (actions.append(("SPACE", loop, ctrl)), True)[1],
        set_exit_anchor_point_at_cursor=lambda: actions.append(("EXIT_ANCHOR", "", None)),
        _open_markers_dropdown=lambda: actions.append(("MARKERS_DD", "", None)),
        _open_chorus_dropdown=lambda: actions.append(("CHORUS_DD", "", None)),
        focus_vst_for_line=lambda select_painter=False: actions.append(("VST_LINE", select_painter, None)),
        focus_vst_for_character=lambda select_painter=False: actions.append(("VST_CHAR", select_painter, None)),
        _open_quality_dropdown=lambda: actions.append(("QUAL_DD", "", None)),
        cycle_quality_mode=lambda direction=1: actions.append(("QUAL_CYCLE", direction, None)),
        _open_hygiene_dropdown=lambda: actions.append(("HYG_DD", "", None)),
        cycle_line_hygiene=lambda direction=1: actions.append(("HYG_CYCLE", direction, None)),
        _announcements=announcements,
        _silenced=silenced,
        _actions=actions,
        _playbacks=playbacks,
        _moved_words=moved_words,
        _debounced=debounced,
    )
    return panel


def _ctx(
    line: Any,
    *,
    key_code: int = 0,
    ch: str = "",
    ctrl: bool = False,
    alt: bool = False,
    shift: bool = False,
    is_repeat: bool = False,
    resolved: Any = None,
    inside: bool = False,
) -> Dict[str, Any]:
    words = line.words if line else []
    return {
        "key_code": key_code,
        "ch": ch,
        "ctrl": ctrl,
        "alt": alt,
        "shift": shift,
        "is_repeat": is_repeat,
        "cur_line": line,
        "cur_scene": SimpleNamespace(id="sc-1"),
        "cur_word": words[0] if words else None,
        "words": words,
        "resolved": resolved,
        "inside": inside,
    }


def test_key_audio_timing_volume_timing_recording_and_chorus(monkeypatch: pytest.MonkeyPatch) -> None:
    line = _make_line(
        "l1",
        "Ana",
        "Ola mundo",
        voice_tracks=[SimpleNamespace(enabled=True), SimpleNamespace(enabled=True)],
    )
    panel = _make_script_timing_panel(line, word_idx=0)

    vol_reqs: List[Any] = []
    time_reqs: List[Any] = []
    rec_calls: List[str] = []
    chorus_reqs: List[Any] = []
    preview_cuts: List[str] = []

    monkeypatch.setattr(key_audio_timing_handler.bm, "ScriptAdjustVolumeRequest", lambda **kw: SimpleNamespace(**kw))
    monkeypatch.setattr(
        key_audio_timing_handler.bm,
        "adjust_script_volume",
        lambda req: (vol_reqs.append(req), {"hit_limit": True, "limit_spoken": "Limite +24 dB"})[1],
    )
    monkeypatch.setattr(key_audio_timing_handler.bm, "ScriptAdjustTimingRequest", lambda **kw: SimpleNamespace(**kw))
    monkeypatch.setattr(
        key_audio_timing_handler.bm,
        "adjust_script_timing",
        lambda req: (time_reqs.append(req), {"hit_limit": True, "limit_spoken": "Limite pausa"})[1],
    )
    monkeypatch.setattr(key_audio_timing_handler.bm, "ScriptRecordStartRequest", lambda **kw: SimpleNamespace(**kw))
    monkeypatch.setattr(
        key_audio_timing_handler.bm,
        "start_mic_recording",
        lambda req: (rec_calls.append(f"start:{req.is_overdub}"), {"ok": True, "spoken": ""})[1],
    )
    monkeypatch.setattr(key_audio_timing_handler.bm, "ScriptRecordStopRequest", lambda **kw: SimpleNamespace(**kw))
    monkeypatch.setattr(
        key_audio_timing_handler.bm,
        "stop_mic_recording",
        lambda req: (rec_calls.append("stop"), {"ok": True, "spoken": ""})[1],
    )
    monkeypatch.setattr(key_audio_timing_handler.bm, "LineChorusAlignRequest", lambda **kw: SimpleNamespace(**kw))
    monkeypatch.setattr(
        key_audio_timing_handler.bm,
        "align_line_chorus",
        lambda req: (chorus_reqs.append(req), {"ok": True, "spoken": ""})[1],
    )
    monkeypatch.setattr(
        key_audio_timing_handler.bm.state.audio_engine,
        "find_line_by_id",
        lambda proj, lid: (None, line),
    )
    monkeypatch.setattr(key_audio_timing_handler.bm, "preview_cut", lambda word_id: preview_cuts.append(word_id))

    # Alt+Up com seleção de palavras
    resolved_words = {"kind": "words", "line": line, "a": 0, "b": 1}
    assert key_audio_timing_handler.handle_audio_timing_key(
        panel, _ctx(line, key_code=wx.WXK_UP, alt=True, shift=True, resolved=resolved_words, inside=True)
    )
    assert vol_reqs[-1].delta_db == 3.0 and vol_reqs[-1].selection_kind == "words"
    assert "Limite +24 dB" in panel._announcements[-1]

    # Alt+Down com seleção de falas
    resolved_lines = {"kind": "lines", "line_ids": ["l1", "l2"]}
    assert key_audio_timing_handler.handle_audio_timing_key(
        panel, _ctx(line, key_code=wx.WXK_DOWN, alt=True, resolved=resolved_lines, inside=True)
    )
    assert vol_reqs[-1].delta_db == -1.0 and vol_reqs[-1].selection_kind == "lines"

    # Alt+Right na primeira palavra chama adjust_script_timing
    assert key_audio_timing_handler.handle_audio_timing_key(
        panel, _ctx(line, key_code=wx.WXK_RIGHT, alt=True, shift=True)
    )
    assert time_reqs[-1].delta_ms == 500
    assert "Limite pausa" in panel._announcements[-1]

    # Alt+Left em word_idx >= 1 usa adjust_contextual_word_or_line_timing
    import backend.services.workstation_pro_service as wps

    word_timing_calls: List[int] = []
    monkeypatch.setattr(
        wps,
        "adjust_contextual_word_or_line_timing",
        lambda proj, eng, lid, wid, dms, auto_preview=True: (word_timing_calls.append(dms), {"hit_limit": False})[1],
    )
    panel.word_idx = 1
    assert key_audio_timing_handler.handle_audio_timing_key(panel, _ctx(line, key_code=wx.WXK_LEFT, alt=True))
    assert word_timing_calls == [-100]
    panel.word_idx = 0

    # Gravação R (iniciar overdub e parar)
    assert key_audio_timing_handler.handle_audio_timing_key(panel, _ctx(line, ch="r", shift=True))
    assert rec_calls[-1] == "start:True"
    panel.controller.project.is_recording = True
    assert key_audio_timing_handler.handle_audio_timing_key(panel, _ctx(line, ch="r"))
    assert rec_calls[-1] == "stop"

    # Coro A (Ctrl+A abre dropdown; A cicla com seleção de palavras; < 2 faixas avisa)
    assert key_audio_timing_handler.handle_audio_timing_key(panel, _ctx(line, ch="a", ctrl=True))
    assert ("CHORUS_DD", "", None) in panel._actions

    panel.selection = {"kind": "words"}
    assert key_audio_timing_handler.handle_audio_timing_key(
        panel, _ctx(line, ch="a", resolved=resolved_words, inside=True)
    )
    assert chorus_reqs[-1].technique == "PHRASES"
    assert panel.controller.project.selection_end_ms == line.words[1].end_ms

    line_single = _make_line("l2", "Beto", "Sozinho", voice_tracks=[SimpleNamespace(enabled=True)])
    assert key_audio_timing_handler.handle_audio_timing_key(panel, _ctx(line_single, ch="a"))
    assert "requer 2 ou mais personagens" in panel._announcements[-1]


def test_key_audio_timing_navigation_and_shortcuts(monkeypatch: pytest.MonkeyPatch) -> None:
    line = _make_line(
        "l1",
        "Ana",
        "Um dois tres",
        words=[
            _make_word("w0", "Um", 0, 200),
            _make_word("w1", "dois", 200, 400),
            _make_word("w2", "tres", 400, 600),
        ],
        voice_tracks=[SimpleNamespace(enabled=True), SimpleNamespace(enabled=True)],
    )
    panel = _make_script_timing_panel(line, word_idx=0)

    # Space
    assert key_audio_timing_handler.handle_audio_timing_key(panel, _ctx(line, key_code=wx.WXK_SPACE, shift=True, ctrl=True))
    assert ("SPACE", True, True) in panel._actions

    # Alt+L auto_level_project_dialogues
    import backend.services.workstation_pro_service as wps

    monkeypatch.setattr(wps, "auto_level_project_dialogues", lambda proj, eng, scope="SCENE": {"spoken": "Nivelado"})
    assert key_audio_timing_handler.handle_audio_timing_key(panel, _ctx(line, ch="l", alt=True))
    assert panel._announcements[-1] == "Nivelado"

    # J no início (parado anuncia; tocando reinicia)
    assert key_audio_timing_handler.handle_audio_timing_key(panel, _ctx(line, ch="j"))
    assert "Início da fala: Um" in panel._announcements[-1]
    panel.controller.project.is_playing = True
    assert key_audio_timing_handler.handle_audio_timing_key(panel, _ctx(line, ch="j"))
    assert len(panel._playbacks) == 1

    # J no meio recua 2 palavras
    panel.word_idx = 2
    assert key_audio_timing_handler.handle_audio_timing_key(panel, _ctx(line, ch="j"))
    assert panel._moved_words[-1] == 0

    # L com seleção de palavras e >=2 faixas dispara word comping
    import ui_wx.studio_pro_actions as spa

    comped: List[tuple] = []
    monkeypatch.setattr(spa, "trigger_script_word_comping", lambda p, ln, a, b: comped.append((ln.id, a, b)))
    resolved_w = {"kind": "words", "line": line, "a": 0, "b": 1}
    assert key_audio_timing_handler.handle_audio_timing_key(panel, _ctx(line, ch="l", resolved=resolved_w, inside=True))
    assert comped == [("l1", "w0", "w1")]

    # L sem seleção avança 2 palavras e no fim anuncia
    panel.word_idx = 0
    assert key_audio_timing_handler.handle_audio_timing_key(panel, _ctx(line, ch="l"))
    assert panel._moved_words[-1] == 2
    panel.word_idx = 2
    assert key_audio_timing_handler.handle_audio_timing_key(panel, _ctx(line, ch="l"))
    assert "Fim da fala: tres" in panel._announcements[-1]

    # Alt+E, E, P, S, Shift+S, Q, Ctrl+Q, D, Ctrl+D
    preview_cuts: List[str] = []
    monkeypatch.setattr(key_audio_timing_handler.bm, "preview_cut", lambda word_id: preview_cuts.append(word_id))
    assert key_audio_timing_handler.handle_audio_timing_key(panel, _ctx(line, ch="e", alt=True))
    assert key_audio_timing_handler.handle_audio_timing_key(panel, _ctx(line, ch="e"))
    assert key_audio_timing_handler.handle_audio_timing_key(panel, _ctx(line, ch="p"))
    assert key_audio_timing_handler.handle_audio_timing_key(panel, _ctx(line, ch="s"))
    assert key_audio_timing_handler.handle_audio_timing_key(panel, _ctx(line, ch="s", shift=True))
    assert key_audio_timing_handler.handle_audio_timing_key(panel, _ctx(line, ch="q", shift=True))
    assert key_audio_timing_handler.handle_audio_timing_key(panel, _ctx(line, ch="q", ctrl=True))
    assert key_audio_timing_handler.handle_audio_timing_key(panel, _ctx(line, ch="d"))
    assert key_audio_timing_handler.handle_audio_timing_key(panel, _ctx(line, ch="d", ctrl=True))
    assert preview_cuts == ["w0"]
    assert ("VST_LINE", True, None) in panel._actions
    assert ("VST_CHAR", True, None) in panel._actions
    assert ("QUAL_CYCLE", -1, None) in panel._actions
    assert ("QUAL_DD", "", None) in panel._actions
    assert ("HYG_CYCLE", 1, None) in panel._actions
    assert ("HYG_DD", "", None) in panel._actions

    # Tecla não mapeada retorna False
    assert key_audio_timing_handler.handle_audio_timing_key(panel, _ctx(line, ch="z")) is False


# ---------------------------------------------------------------------------
# 4. ui_wx/panels/script/vst_playback_and_hygiene_actions.py
# ---------------------------------------------------------------------------


def test_vst_playback_and_hygiene_actions(monkeypatch: pytest.MonkeyPatch) -> None:
    line = _make_line("l1", "Ana", "Ola mundo", start_ms=100, end_ms=900)
    announcements: List[str] = []
    playbacks: List[Dict[str, Any]] = []
    paused: List[bool] = []
    recorded: List[Any] = []
    spatial_opened: List[bool] = []
    refreshed: List[bool] = []
    synced: List[bool] = []
    undo_pushed: List[str] = []
    auto_saved: List[bool] = []

    is_playing_box = {"v": False}
    controller = SimpleNamespace(
        project=SimpleNamespace(cursor_ms=50),
        state=SimpleNamespace(
            audio_engine=object(),
            push_undo=lambda lbl: undo_pushed.append(lbl),
            auto_save=lambda: auto_saved.append(True),
        ),
        is_currently_playing=lambda: is_playing_box["v"],
        pause_playback=lambda: paused.append(True),
        start_playback=lambda **kw: playbacks.append(kw),
        record_client_action=lambda k, d, m=None: recorded.append((k, d, m)),
        announce=lambda msg: announcements.append(msg),
    )

    vst_calls: List[Any] = []
    vst_panel = SimpleNamespace(
        set_target=lambda tt, tid, select_plugin_id=None, announce=False: vst_calls.append((tt, tid, select_plugin_id)),
        focus_main_control=lambda: vst_calls.append("focus"),
        current_target=SimpleNamespace(label="Fala Ana"),
        current_chain=[SimpleNamespace(name="EQ")],
        current_plugin=SimpleNamespace(name="EQ"),
        available_targets=[],
    )
    frame_box: Dict[str, Any] = {
        "frame": SimpleNamespace(
            vst_panel=vst_panel,
            switch_to_panel=lambda name, announce=False: vst_calls.append(("switch", name)),
        )
    }

    sel_box: Dict[str, Any] = {"resolved": None, "inside": False, "sel_info": None}
    panel = SimpleNamespace(
        controller=controller,
        current_line=line,
        current_word=line.words[1],
        word_idx=1,
        current_global_idx=0,
        flat_lines=[{"line": line}],
        selection=None,
        list_ctrl=object(),
        GetTopLevelParent=lambda: frame_box["frame"],
        _open_spatial_dropdown=lambda: spatial_opened.append(True),
        resolve_selection=lambda s: sel_box["resolved"],
        is_inside_selection=lambda gi, wi, r: sel_box["inside"],
        _sync_controller_selection_context=lambda: sel_box["sel_info"],
        sync_from_project=lambda: synced.append(True),
        _refresh_ui=lambda: refreshed.append(True),
    )
    panel._open_vst_target = lambda tt, tid, em, sp: vst_playback_and_hygiene_actions.open_vst_target(panel, tt, tid, em, sp)
    panel.cycle_line_hygiene = lambda direction=1, explicit_mode=None: vst_playback_and_hygiene_actions.cycle_line_hygiene(panel, direction, explicit_mode)

    # open_vst_target com cadeia preenchida
    vst_playback_and_hygiene_actions.open_vst_target(panel, "LINE", "l1", "Vazia.", True)
    assert "1 plugins ativos (EQ)" in announcements[-1]

    # open_vst_target com cadeia vazia + herança
    vst_panel.current_chain = []
    import ui_wx.panels.vst_rack_targets as vrt

    monkeypatch.setattr(vrt, "find_inherited_active_target", lambda *a, **kw: (0, SimpleNamespace(label="Bus Vozes")))
    vst_playback_and_hygiene_actions.open_vst_target(panel, "LINE", "l1", "Vazia.", False)
    assert "Camada superior ativa em Bus Vozes" in announcements[-1]

    # open_vst_target sem vst_panel no frame cai no spatial dropdown
    frame_box["frame"] = SimpleNamespace()
    vst_playback_and_hygiene_actions.open_vst_target(panel, "LINE", "l1", "Vazia.", True)
    assert spatial_opened == [True]

    # focus_vst_for_character e focus_vst_for_line com e sem linha ativa
    frame_box["frame"] = SimpleNamespace(vst_panel=vst_panel, switch_to_panel=lambda *a, **kw: None)
    vst_playback_and_hygiene_actions.focus_vst_for_character(panel)
    sel_box["sel_info"] = {"kind": "lines", "count": 3}
    vst_playback_and_hygiene_actions.focus_vst_for_line(panel)
    sel_box["sel_info"] = {"kind": "words", "word_count": 2}
    vst_playback_and_hygiene_actions.focus_vst_for_line(panel)
    panel.current_line = None
    vst_playback_and_hygiene_actions.focus_vst_for_character(panel)
    vst_playback_and_hygiene_actions.focus_vst_for_line(panel)
    assert "Nenhuma fala ativa" in announcements[-1]
    panel.current_line = line

    # trigger_contextual_space_playback: pausando
    is_playing_box["v"] = True
    assert vst_playback_and_hygiene_actions.trigger_contextual_space_playback(panel) is True
    assert paused == [True]
    is_playing_box["v"] = False

    # Ctrl+Space contínuo na palavra atual
    assert vst_playback_and_hygiene_actions.trigger_contextual_space_playback(panel, ctrl=True) is True
    assert playbacks[-1]["mode"] == "CONTINUOUS" and playbacks[-1]["cursor_ms"] == line.words[1].start_ms

    # Seleção de palavras dentro
    sel_box["resolved"] = {"kind": "words", "line": line, "a": 0, "b": 1, "start_ms": 100, "end_ms": 900, "text": "Ola mundo"}
    sel_box["inside"] = True
    assert vst_playback_and_hygiene_actions.trigger_contextual_space_playback(panel, loop=True) is True
    assert playbacks[-1]["mode"] == "LINE_ONLY" and playbacks[-1]["loop"] is True

    # Seleção de falas dentro
    sel_box["resolved"] = {"kind": "lines", "ga": 0, "gb": 0, "start_ms": 100, "end_ms": 900}
    assert vst_playback_and_hygiene_actions.trigger_contextual_space_playback(panel) is True
    assert playbacks[-1]["mode"] == "CONTINUOUS"

    # Fora da seleção -> fala atual
    sel_box["inside"] = False
    assert vst_playback_and_hygiene_actions.trigger_contextual_space_playback(panel) is True
    assert playbacks[-1]["mode"] == "LINE_ONLY"

    # Diálogos de automação e metadados de publicação
    import ui_wx.dialogs.automation_keyframe_dialog as akd
    import ui_wx.dialogs.publication_metadata_dialog as pmd

    class _DummyModal:
        def __init__(self, *a: Any, **kw: Any) -> None:
            pass

        def ShowModal(self) -> int:
            return wx.ID_OK

        def Destroy(self) -> None:
            pass

    monkeypatch.setattr(akd, "AutomationKeyframeDialog", _DummyModal)
    monkeypatch.setattr(pmd, "PublicationMetadataDialog", _DummyModal)
    vst_playback_and_hygiene_actions.open_automation_keyframe_dialog(panel)
    vst_playback_and_hygiene_actions.open_publication_metadata_dialog(panel)
    assert len(synced) == 1 and len(refreshed) == 1

    # cycle_line_hygiene e open_hygiene_dropdown
    import backend.services.studio_pro_service as sps

    monkeypatch.setattr(
        sps,
        "cycle_or_set_line_hygiene",
        lambda proj, eng, line_id, mode=None, direction=1: {"ok": True, "spoken": f"Higiene {mode or direction}"},
    )
    vst_playback_and_hygiene_actions.cycle_line_hygiene(panel, direction=1)
    assert undo_pushed == ["Ajustar higiene vocal"] and auto_saved == [True]
    assert announcements[-1] == "Higiene 1"

    class _FakeHygDD:
        def __init__(self, *a: Any, **kw: Any) -> None:
            self._on_select = kw["on_select"]
            self._items = kw["items"]

        def ShowModal(self) -> int:
            self._on_select(self._items[0])
            return wx.ID_OK

        def Destroy(self) -> None:
            pass

    monkeypatch.setattr(vst_playback_and_hygiene_actions, "CycleDropdownDialog", _FakeHygDD)
    vst_playback_and_hygiene_actions.open_hygiene_dropdown(panel)
    assert "Higiene " in announcements[-1]


# ---------------------------------------------------------------------------
# 5. ui_wx/panels/script/search_and_jump_actions.py
# ---------------------------------------------------------------------------


def test_search_and_jump_actions_complete_flow(monkeypatch: pytest.MonkeyPatch) -> None:
    l0 = _make_line("l0", "Ana", "Primeira fala", start_ms=0, end_ms=1000, words=[_make_word("w0", "Primeira", 0, 500), _make_word("w1", "fala", 500, 1000)])
    l1 = _make_line("l1", "Beto", "Segunda fala", start_ms=1500, end_ms=2500, words=[_make_word("w2", "Segunda", 1500, 2000), _make_word("w3", "fala", 2000, 2500)])
    l2 = _make_line("l2", "Ana", "Terceira fala", start_ms=3000, end_ms=4000, words=[_make_word("w4", "Terceira", 3000, 3500), _make_word("w5", "fala", 3500, 4000)])
    flat = [{"line": l0}, {"line": l1}, {"line": l2}]

    announcements: List[str] = []
    moved_global: List[int] = []
    moved_word: List[int] = []
    applied_sel: List[Any] = []
    announced_lines: List[tuple] = []

    panel = SimpleNamespace(
        controller=SimpleNamespace(announce=lambda m: announcements.append(m)),
        flat_lines=flat,
        current_line=l0,
        cached_search_matches=[],
        cached_search_idx=0,
        selection=None,
        list_ctrl=object(),
        GetTopLevelParent=lambda: None,
        global_index_of=lambda lid: next((i for i, f in enumerate(flat) if f["line"].id == lid), -1),
        move_to_word=lambda wi: moved_word.append(wi),
        apply_selection=lambda sel, reason: applied_sel.append((sel, reason)),
        announce_line_at=lambda gi, prefix="": announced_lines.append((gi, prefix)),
    )

    def _move_to_global(gi: int) -> None:
        moved_global.append(gi)
        panel.current_line = flat[gi]["line"]

    panel.move_to_global = _move_to_global
    panel.jump_to_search_result = lambda m, announce=True: search_and_jump_actions.jump_to_search_result(panel, m, announce=announce)
    panel.select_all_lines_for_speaker = lambda s: search_and_jump_actions.select_all_lines_for_speaker(panel, s)
    panel.jump_direct = lambda t: search_and_jump_actions.jump_direct(panel, t)

    # Sem busca recente
    search_and_jump_actions.navigate_search_occurrences(panel, 1)
    assert "Nenhuma busca recente" in announcements[-1]

    # Diálogo de busca unificada disparando _on_jump e _on_select_speaker
    matches = [
        {"line_id": "l1", "word_idx": 1, "speaker": "Beto", "preview": "fala"},
        {"global_index": 2, "word_idx": 0, "speaker": "Ana", "text": "Terceira"},
    ]

    class _FakeSearchDlg:
        def __init__(self, **kw: Any) -> None:
            self.filtered_matches = matches
            self._on_jump = kw["on_jump"]
            self._on_select_speaker = kw["on_select_speaker"]

        def ShowModal(self) -> int:
            self._on_jump(matches[0])
            self._on_select_speaker("Ana")
            return wx.ID_OK

        def Destroy(self) -> None:
            pass

    monkeypatch.setattr(search_and_jump_actions, "UnifiedSearchDialog", _FakeSearchDlg)
    search_and_jump_actions.open_unified_search_dialog(panel)
    assert moved_global[0] == 1 and moved_word[0] == 1
    assert panel.cached_search_idx == 0 and len(panel.cached_search_matches) == 2
    assert applied_sel[-1][0]["line_ids"] == ["l0", "l2"]
    assert "2 falas de Ana selecionadas" in announcements[-1]

    # Personagem inexistente
    search_and_jump_actions.select_all_lines_for_speaker(panel, "Inexistente")
    assert "Nenhuma fala encontrada" in announcements[-1]

    # Navegação F3 / Shift+F3
    search_and_jump_actions.navigate_search_occurrences(panel, 1)
    assert "Ocorrência 2 de 2: Ana" in announcements[-1]
    search_and_jump_actions.navigate_search_occurrences(panel, -1)
    assert "Ocorrência 1 de 2: Beto" in announcements[-1]

    # Diálogo de salto direto por fala e por tempo
    class _FakeJumpDlg:
        def __init__(self, **kw: Any) -> None:
            self._on_jump = kw["on_jump"]

        def ShowModal(self) -> int:
            self._on_jump({"mode": "line", "line_ordinal": 2})
            self._on_jump({"mode": "time", "seconds": 3.6})
            return wx.ID_OK

        def Destroy(self) -> None:
            pass

    monkeypatch.setattr(search_and_jump_actions, "JumpDirectDialog", _FakeJumpDlg)
    search_and_jump_actions.open_jump_direct_dialog(panel)
    assert announced_lines[-2] == (1, "Salto direto para fala 2: ")
    assert announced_lines[-1] == (2, "Salto direto para 3.6s: ")
    assert moved_word[-1] == 1

    # Salto direto com roteiro vazio
    panel.flat_lines = []
    search_and_jump_actions.jump_direct(panel, {"mode": "line", "line_ordinal": 1})
    assert announcements[-1] == "Roteiro vazio."


# ---------------------------------------------------------------------------
# 6, 7, 8. vst_rack_panel.py, vst_param_actions.py, vst_chain_actions.py
# ---------------------------------------------------------------------------


def _make_vst_controller(chain: Optional[List[PluginInstance]] = None) -> SimpleNamespace:
    plug_list = chain if chain is not None else [_make_plugin()]
    announcements: List[str] = []
    silenced: List[bool] = []
    focus_changes: List[tuple] = []
    stems = {
        layer: SimpleNamespace(
            name=f"Bus {layer.value}",
            fx_chain=plug_list if layer == StemLayer.VOICES else [],
        )
        for layer in (StemLayer.VOICES, StemLayer.SFX, StemLayer.AMBIENCE, StemLayer.MUSIC)
    }
    project = SimpleNamespace(
        stems=stems,
        acts=[],
        scenes=[],
        voice_cast=[],
        active_scene_id=None,
        selected_scene_id=None,
        selected_line_id=None,
    )
    return SimpleNamespace(
        project=project,
        selected_line_ids=[],
        available_plugins=[
            {"id": "comp", "name": "CompPro", "description": "Compressor"},
            {"id": "eq", "name": "EqPro", "description": "Equalizador"},
        ],
        refresh_catalogs=lambda: None,
        is_currently_playing=lambda: False,
        announce=lambda m: announcements.append(m),
        silence_announcer=lambda: silenced.append(True),
        record_focus_change=lambda eid, panel_name: focus_changes.append((eid, panel_name)),
        _announcements=announcements,
        _silenced=silenced,
        _focus_changes=focus_changes,
    )


def _stub_target_chain_resolver(monkeypatch: pytest.MonkeyPatch, ctrl: SimpleNamespace) -> None:
    import ui_wx.panels.vst_rack_targets as vrt

    def _resolve(tt: str, tid: Optional[str], layer: Optional[StemLayer]) -> tuple[Optional[List[PluginInstance]], str]:
        if tt == "BUS":
            bus = ctrl.project.stems.get(layer or StemLayer.VOICES)
            return (bus.fx_chain if bus else []), ""
        return [], ""

    monkeypatch.setattr(vrt.bm, "_resolve_target_fx_chain", _resolve)


def test_vst_rack_panel_real_widget_and_choices(monkeypatch: pytest.MonkeyPatch) -> None:
    _ensure_wx_app()
    frame = wx.Frame(None)
    try:
        ctrl = _make_vst_controller()
        _stub_target_chain_resolver(monkeypatch, ctrl)
        panel = VstRackPanel(frame, ctrl)

        # Propriedades principais e filtragem de categorias
        assert panel.current_layer == StemLayer.VOICES
        assert panel.current_plugin is not None and panel.current_plugin.name == "CompPro"
        panel.selected_category_idx = 0  # TODOS
        assert len(panel.filtered_parameters) == 3
        # Categoria Saída/Mix inclui "Saída"
        out_idx = panel.choice_cat.FindString("Saída/Mix")
        if out_idx != wx.NOT_FOUND:
            panel.selected_category_idx = out_idx
            assert [p.id for p in panel.filtered_parameters] == ["mix"]

        # Foco e eventos de seleção de choice e lista
        panel.focus_main_control()
        assert ("vst-rack-focus-zone", "VST_RACK") in ctrl._focus_changes

        panel.choice_layer.SetSelection(0)
        panel._on_choice_layer(MagicMock())
        panel.choice_plugin.SetSelection(0)
        panel._on_choice_plugin(MagicMock())
        panel.choice_cat.SetSelection(0)
        panel._on_choice_cat(MagicMock())

        ev_list = SimpleNamespace(GetIndex=lambda: 1, Skip=MagicMock())
        panel._updating_ui = False
        panel._on_param_selected(ev_list)
        assert panel.selected_param_idx == 1
        assert ev_list.Skip.called

        # _on_list_focus chama record_focus_change
        ev_focus = SimpleNamespace(Skip=MagicMock())
        panel._on_list_focus(ev_focus)
        assert ev_focus.Skip.called
    finally:
        frame.Destroy()


def test_vst_param_actions_adjust_bypass_probe_eq_reset_details(monkeypatch: pytest.MonkeyPatch) -> None:
    _ensure_wx_app()
    frame = wx.Frame(None)
    try:
        plugin = _make_plugin()
        ctrl = _make_vst_controller(chain=[plugin])
        _stub_target_chain_resolver(monkeypatch, ctrl)
        ctrl.selected_line_ids = ["l1", "l2"]
        panel = VstRackPanel(frame, ctrl)
        panel.selected_category_idx = 0  # TODOS
        panel.selected_param_idx = 0  # gain (-24..24, step 1.0, fine 0.1)

        # selected_line_ids_for_target
        tgt_line = VstTargetItem("LINE", "l1", "Fala 1", "Ana", StemLayer.VOICES)
        tgt_bus = VstTargetItem("BUS", "voices", "Bus Vozes", "", StemLayer.VOICES)
        assert vst_param_actions.selected_line_ids_for_target(panel, tgt_line) == ["l1", "l2"]
        assert vst_param_actions.selected_line_ids_for_target(panel, tgt_bus) is None

        # Mock facade bm
        playing_box = {"v": False}
        refreshed_audio: List[Any] = []
        updated_vals: List[float] = []

        def _update_param(req: Any) -> Dict[str, Any]:
            updated_vals.append(req.value)
            for p in plugin.parameters:
                if p.id == req.param_id:
                    p.value = req.value
            return {"ok": True}

        def _bypass(req: Any) -> Dict[str, Any]:
            plugin.bypassed = req.bypassed
            return {"ok": True, "spoken": ""}

        fake_bm = SimpleNamespace(
            PluginParamUpdateRequest=lambda **kw: SimpleNamespace(**kw),
            update_plugin_param=_update_param,
            VstBypassRequest=lambda **kw: SimpleNamespace(**kw),
            bypass_plugin=_bypass,
            VstProbeCompressionRequest=lambda **kw: SimpleNamespace(**kw),
            probe_compression=lambda req: {"spoken": "GR -3.2 dB"},
            VstProbeEqSoloRequest=lambda **kw: SimpleNamespace(**kw),
            probe_eq_solo=lambda req: {"spoken": f"EQ solo {req.freq_hz:.0f} Hz"},
            VstResetParamRequest=lambda **kw: SimpleNamespace(**kw),
            reset_plugin_param=lambda req: {"spoken": f"Reset {'all' if req.reset_all else req.param_id}"},
            state=SimpleNamespace(
                audio_engine=SimpleNamespace(
                    is_timeline_playing=lambda: playing_box["v"],
                    refresh_active_playback_or_preview=lambda proj, line_id=None: refreshed_audio.append(line_id),
                )
            ),
        )
        monkeypatch.setattr(vst_param_actions, "_facade_bm", lambda: fake_bm)

        # Ajuste parado (normal, fino, grosso e limite máximo)
        panel.adjust_current_parameter(1)
        assert updated_vals[-1] == 1.0 and ctrl._announcements[-1] == "1 dB"
        panel.adjust_current_parameter(1, fine=True)
        assert updated_vals[-1] == 1.1
        plugin.parameters[0].value = 23.0
        panel.adjust_current_parameter(1, coarse=True)
        assert updated_vals[-1] == 24.0 and "(máximo)" in ctrl._announcements[-1]

        # Ajuste durante reprodução: silêncio cirúrgico no meio e anúncio nos limites
        playing_box["v"] = True
        plugin.parameters[0].value = 0.0
        panel.adjust_current_parameter(1)
        assert ctrl._silenced and len(refreshed_audio) == 1
        plugin.parameters[0].value = -23.5
        panel.adjust_current_parameter(-1)
        assert "Limite mínimo:" in ctrl._announcements[-1]

        # Bypass, Sonda GR, Solo de banda EQ (liga/desliga), Reset individual e total, Detalhes
        panel.toggle_bypass()
        assert plugin.bypassed is True and "Bypass ativado" in ctrl._announcements[-1]
        panel.announce_gain_reduction_probe()
        assert ctrl._announcements[-1] == "GR -3.2 dB"

        panel.selected_param_idx = 1  # freq 1000 Hz
        panel.toggle_eq_band_solo()
        assert panel.soloed_band_param_id == "freq" and "EQ solo 1000 Hz" in ctrl._announcements[-1]
        panel.toggle_eq_band_solo()
        assert panel.soloed_band_param_id is None and "Solo de banda desativado" in ctrl._announcements[-1]

        panel.reset_current_parameter(reset_all=False)
        assert ctrl._announcements[-1] == "Reset freq"
        panel.reset_current_parameter(reset_all=True)
        assert ctrl._announcements[-1] == "Reset all"

        panel.announce_parameter_details()
        assert "Plugin: CompPro" in ctrl._announcements[-1] and "Frequência" in ctrl._announcements[-1]

        # Cadeia vazia trata chamadas sem erro
        ctrl.project.stems[StemLayer.VOICES].fx_chain.clear()
        panel.sync_from_project()
        panel.toggle_bypass()
        assert "Nenhum plugin selecionado." in ctrl._announcements[-1]
        panel.reset_current_parameter()
        assert "Nenhum plugin selecionado." in ctrl._announcements[-1]
    finally:
        frame.Destroy()


def test_vst_chain_actions_add_remove_clear_reorder_and_presets(monkeypatch: pytest.MonkeyPatch) -> None:
    _ensure_wx_app()
    frame = wx.Frame(None)
    try:
        p1 = _make_plugin("inst-1", "CompPro")
        p2 = _make_plugin("inst-2", "EqPro")
        ctrl = _make_vst_controller(chain=[p1])
        _stub_target_chain_resolver(monkeypatch, ctrl)
        panel = VstRackPanel(frame, ctrl)

        def _add(req: Any) -> Dict[str, Any]:
            ctrl.project.stems[req.layer].fx_chain.append(p2)
            return {"ok": True, "spoken": ""}

        def _remove(req: Any) -> Dict[str, Any]:
            ch = ctrl.project.stems[req.layer].fx_chain
            ctrl.project.stems[req.layer].fx_chain = [x for x in ch if x.instance_id != req.instance_id]
            return {"ok": True, "spoken": ""}

        def _reorder(req: Any) -> Dict[str, Any]:
            return {"ok": True, "new_index": 0, "spoken": "Reordenado para posição 1."}

        fake_bm = SimpleNamespace(
            AddPluginRequest=lambda **kw: SimpleNamespace(**kw),
            add_plugin_to_layer=_add,
            VstRemovePluginRequest=lambda **kw: SimpleNamespace(**kw),
            remove_plugin_from_layer=_remove,
            VstReorderPluginRequest=lambda **kw: SimpleNamespace(**kw),
            reorder_plugin_in_layer=_reorder,
        )

        class _FakeAddDD:
            def __init__(self, **kw: Any) -> None:
                self._on_select = kw["on_select"]
                self._items = kw["items"]

            def ShowModal(self) -> int:
                self._on_select(self._items[1])
                return wx.ID_OK

            def Destroy(self) -> None:
                pass

        class _FakePresetsDlg:
            def __init__(self, **kw: Any) -> None:
                self.applied_spoken = "Preset Rádio aplicado."

            def ShowModal(self) -> int:
                return wx.ID_OK

            def Destroy(self) -> None:
                pass

        focused_after: List[Any] = []
        monkeypatch.setattr(
            vst_chain_actions,
            "_facade_symbol",
            lambda name, default: (
                fake_bm
                if name == "bm"
                else (
                    _FakeAddDD
                    if name == "CycleDropdownDialog"
                    else (
                        _FakePresetsDlg
                        if name == "FxChainPresetsDialog"
                        else ((lambda c: focused_after.append(c)) if name == "schedule_safe_focus" else default)
                    )
                )
            ),
        )

        # Abrir dropdown de catálogo insere p2
        panel.open_add_plugin_dropdown()
        assert len(panel.current_chain) == 2
        assert "EqPro inserido na cadeia." in ctrl._announcements[-1]

        # Reordenar plugin
        panel.reorder_current_plugin(-1)
        assert ctrl._announcements[-1] == "Reordenado para posição 1."

        # Remover plugin atual
        panel.remove_current_plugin()
        assert len(panel.current_chain) == 1
        assert "Selecionado agora:" in ctrl._announcements[-1]

        # Limpar cadeia inteira e chamar limpar novamente com cadeia vazia
        panel.clear_current_chain()
        assert len(panel.current_chain) == 0
        assert "1 plugins removidos" in ctrl._announcements[-1]
        panel.clear_current_chain()
        assert "Nenhum plugin nesta camada para limpar." in ctrl._announcements[-1]

        # Remover sem plugin e sem camada superior herdada
        monkeypatch.setattr(vst_chain_actions, "find_inherited_active_target", lambda *a, **kw: None)
        panel.remove_current_plugin()
        assert "nem em camadas superiores" in ctrl._announcements[-1]

        # Reordenar sem plugin
        panel.reorder_current_plugin(1)
        assert "Nenhum plugin selecionado para reordenar." in ctrl._announcements[-1]

        # Presets dialog
        panel.open_fx_presets_dialog(focus_save_input=True)
        assert ctrl._announcements[-1] == "Preset Rádio aplicado."
        assert focused_after == [panel.list_ctrl]
    finally:
        frame.Destroy()
