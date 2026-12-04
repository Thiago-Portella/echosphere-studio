# Role: test
"""Testes de contratos negativos de UI/NVDA, foco seguro e limites extremos de volume (Onda 3)."""

from __future__ import annotations

import copy
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple
import pytest
import wx

import backend.main as bm
from backend.models.project import ProjectModel
from ui_wx.controller import StudioController
from ui_wx.dialogs.add_sfx_file_dialog import AddSfxFileDialog
from ui_wx.dialogs.export_dialog import ExportProjectDialog
from ui_wx.dialogs.jump_dialog import JumpDirectDialog, parse_jump_target
from ui_wx.dialogs.project_dialogs import InsertLinesDialog
from ui_wx.focus_guard import is_window_alive, safe_focus, schedule_safe_focus
from ui_wx.main_frame import EchosphereMainFrame


@pytest.fixture(scope="module")
def wx_app() -> wx.App:
    return wx.App.Get() or wx.App(redirect=False)


@pytest.fixture(scope="module")
def studio_env(wx_app: wx.App):
    orig_dump = copy.deepcopy(bm.state.project.model_dump())
    orig_path = bm.state.current_project_path
    orig_undo, orig_redo = copy.deepcopy(bm.state.undo_stack), copy.deepcopy(bm.state.redo_stack)
    last_proj_file = bm.BASE_DIR / "data" / "last_project.json"
    orig_last_proj = last_proj_file.read_bytes() if last_proj_file.exists() else None

    bm.state.open_project("demo")
    bm.state.current_project_path = None
    bm.state.undo_stack.clear()
    bm.state.redo_stack.clear()
    bm.state.telemetry.set_enabled(True, reason="Hardening Negative UI Contracts")

    ctrl = StudioController(app_state=bm.state)
    ctrl.run_generation_sync = True
    frame = EchosphereMainFrame(parent=None, controller=ctrl, debug_mode=True)
    yield frame, ctrl

    if is_window_alive(frame):
        frame.Destroy()
        wx.YieldIfNeeded()
    bm.state.project = ProjectModel.model_validate(orig_dump)
    bm.state.current_project_path = orig_path
    bm.state.undo_stack, bm.state.redo_stack = orig_undo, orig_redo
    if orig_last_proj is not None:
        last_proj_file.write_bytes(orig_last_proj)
    elif last_proj_file.exists():
        last_proj_file.unlink(missing_ok=True)


def _capture_nvda_calls(
    ctrl: StudioController, monkeypatch: pytest.MonkeyPatch
) -> Tuple[List[str], List[bool]]:
    spoken: List[str] = []
    silenced: List[bool] = []
    orig_announce = ctrl.speaker.announce
    orig_silence = ctrl.speaker.silence

    def _spy_announce(message: str, *args: Any, **kwargs: Any) -> str:
        spoken.append(str(message))
        return orig_announce(message, *args, **kwargs)

    def _spy_silence() -> None:
        silenced.append(True)
        orig_silence()

    monkeypatch.setattr(ctrl.speaker, "announce", _spy_announce)
    monkeypatch.setattr(ctrl.speaker, "silence", _spy_silence)
    return spoken, silenced


def test_jump_dialog_rejects_empty_and_non_numeric_with_nvda_feedback(
    studio_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    frame, ctrl = studio_env
    spoken, _ = _capture_nvda_calls(ctrl, monkeypatch)
    jumps: List[Dict[str, Any]] = []
    dlg = JumpDirectDialog(frame, ctrl, on_jump=jumps.append, origin_control=frame)
    try:
        for bad_raw in ("", "   ", "abc"):
            spoken.clear()
            dlg.txt_input.SetValue(bad_raw)
            dlg._do_jump()
            assert jumps == []
            assert is_window_alive(dlg)
            assert any("inválido" in msg.lower() for msg in spoken)
    finally:
        dlg.Destroy()
        wx.YieldIfNeeded()


def test_jump_dialog_handles_negative_and_extreme_time_without_crash(
    studio_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    frame, ctrl = studio_env
    spoken, _ = _capture_nvda_calls(ctrl, monkeypatch)
    total_lines = len(ctrl.get_flat_lines())
    assert total_lines > 0

    neg_parsed = parse_jump_target("-5")
    assert neg_parsed is not None and neg_parsed["mode"] == "line"

    extreme_parsed = parse_jump_target("99:99:99")
    assert extreme_parsed is not None and extreme_parsed["mode"] == "time"
    assert extreme_parsed["time_ms"] == (99 * 3600 + 99 * 60 + 99) * 1000

    received: List[Dict[str, Any]] = []
    dlg = JumpDirectDialog(frame, ctrl, on_jump=received.append, origin_control=frame)
    try:
        clamped_neg = dlg.parse_target("-5")
        assert clamped_neg is not None
        assert 1 <= clamped_neg["line_ordinal"] <= total_lines

        spoken.clear()
        dlg.txt_input.SetValue("-5")
        dlg._do_jump()
        assert len(received) == 1
        assert received[0]["mode"] == "line"
    finally:
        if is_window_alive(dlg):
            dlg.Destroy()
            wx.YieldIfNeeded()

    received_extreme: List[Dict[str, Any]] = []
    dlg2 = JumpDirectDialog(frame, ctrl, on_jump=received_extreme.append, origin_control=frame)
    try:
        dlg2.txt_input.SetValue("99:99:99")
        dlg2._do_jump()
        assert len(received_extreme) == 1
        assert received_extreme[0]["mode"] == "time"
        assert received_extreme[0]["time_ms"] > 0
    finally:
        if is_window_alive(dlg2):
            dlg2.Destroy()
            wx.YieldIfNeeded()


def test_add_sfx_file_dialog_rejects_empty_missing_and_non_audio_paths(
    studio_env, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    frame, ctrl = studio_env
    spoken, _ = _capture_nvda_calls(ctrl, monkeypatch)
    non_audio = tmp_path / "notas_roteiro.txt"
    non_audio.write_text("isto nao e um arquivo de audio", encoding="utf-8")
    missing_file = tmp_path / "nao_existe_audio.wav"

    dlg = AddSfxFileDialog(frame, ctrl, origin_control=frame)
    try:
        # 1) Caminho vazio
        spoken.clear()
        dlg.txt_path.SetValue("")
        dlg.choice_builtin.SetSelection(0)
        dlg._on_anchor()
        assert dlg.anchored_event is None
        assert is_window_alive(dlg)
        assert any("arquivo de áudio" in m.lower() for m in spoken)

        # 2) Arquivo inexistente
        spoken.clear()
        dlg.txt_path.SetValue(str(missing_file))
        dlg._on_anchor()
        assert dlg.anchored_event is None
        assert is_window_alive(dlg)
        assert len(spoken) >= 1
        assert any(
            kw in spoken[-1].lower()
            for kw in ("não encontrado", "inexistente", "falha", "arquivo", "not found")
        )

        # 3) Extensão não-áudio
        spoken.clear()
        dlg.txt_path.SetValue(str(non_audio))
        dlg._on_anchor()
        assert dlg.anchored_event is None
        assert is_window_alive(dlg)
        assert len(spoken) >= 1
        assert any(
            kw in spoken[-1].lower()
            for kw in ("formato", "extens", "suportad", "inválid", "falha", "áudio", "audio")
        )
    finally:
        if is_window_alive(dlg):
            dlg.Destroy()
            wx.YieldIfNeeded()


def test_insert_lines_dialog_rejects_empty_and_comments_only_without_mutating_project(
    studio_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    frame, ctrl = studio_env
    spoken, _ = _capture_nvda_calls(ctrl, monkeypatch)
    scene = ctrl.get_all_scenes()[0]
    anchor = scene.lines[0]
    before_count = len(scene.lines)

    # Caso 1: texto vazio ou somente espaços bloqueado no próprio diálogo
    submitted: List[Tuple[str, str, bool]] = []
    dlg = InsertLinesDialog(
        frame,
        controller=ctrl,
        anchor_line=anchor,
        line_idx_in_scene=0,
        total_in_scene=len(scene.lines),
        position="after",
        origin_control=frame,
        on_done=lambda p, t, g: submitted.append((p, t, g)),
    )
    try:
        for blank in ("", "   \n\t  "):
            spoken.clear()
            dlg.textarea.SetValue(blank)
            dlg._submit(False)
            assert submitted == []
            assert is_window_alive(dlg)
            assert any("nenhuma fala" in m.lower() for m in spoken)
    finally:
        if is_window_alive(dlg):
            dlg.Destroy()
            wx.YieldIfNeeded()

    # Caso 2: somente comentários e espaços — callback real da rota rejeita sem mutar projeto
    backend_results: List[Dict[str, Any]] = []

    def _on_done_real(pos: str, txt: str, _gen: bool) -> None:
        res = bm.insert_script_lines(
            bm.ScriptInsertLinesRequest(
                anchor_line_id=anchor.id,
                position=pos,
                script_text=txt,
                active_panel="SCRIPT",
            )
        )
        backend_results.append(res)
        if res.get("spoken"):
            ctrl.announce(res["spoken"])

    dlg_comments = InsertLinesDialog(
        frame,
        controller=ctrl,
        anchor_line=anchor,
        line_idx_in_scene=0,
        total_in_scene=len(scene.lines),
        position="after",
        origin_control=frame,
        on_done=_on_done_real,
    )
    try:
        spoken.clear()
        dlg_comments.textarea.SetValue("   // apenas comentario 1\n   // apenas comentario 2   \n")
        dlg_comments._submit(False)
        assert len(backend_results) == 1
        assert backend_results[0]["ok"] is False
        assert len(ctrl.get_all_scenes()[0].lines) == before_count
        assert any("nenhuma fala" in m.lower() for m in spoken)
    finally:
        if is_window_alive(dlg_comments):
            dlg_comments.Destroy()
            wx.YieldIfNeeded()


def test_export_dialog_empty_and_invalid_output_dir_preserves_accessible_feedback(
    studio_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    frame, ctrl = studio_env
    spoken, _ = _capture_nvda_calls(ctrl, monkeypatch)

    # 1) Diretório vazio cai no fallback seguro default_export_dir
    dlg_empty = ExportProjectDialog(frame, ctrl, origin_control=frame)
    try:
        dlg_empty.txt_output_dir.SetValue("   ")
        payload = dlg_empty.get_export_payload()
        assert payload["output_dir"].startswith("exports/")
    finally:
        if is_window_alive(dlg_empty):
            dlg_empty.Destroy()
            wx.YieldIfNeeded()

    # 2) Diretório inválido gera erro controlado com anúncio acessível no NVDA (sem crash)
    dlg_invalid = ExportProjectDialog(frame, ctrl, origin_control=frame)
    try:
        invalid_dir = "Z:\\<>|?*\\caminho_invalido_echosphere"
        dlg_invalid.txt_output_dir.SetValue(invalid_dir)

        def _failing_export(payload_in: Dict[str, Any]) -> Dict[str, Any]:
            assert payload_in["output_dir"] == invalid_dir
            raise OSError("Caminho de destino inválido para exportação.")

        monkeypatch.setattr(ctrl, "export_project", _failing_export)
        spoken.clear()
        dlg_invalid._on_export()
        deadline = time.monotonic() + 0.1
        while time.monotonic() < deadline:
            wx.YieldIfNeeded()
            time.sleep(0.01)

        assert dlg_invalid.is_exporting is False
        assert any("iniciando exportação" in m.lower() for m in spoken)
        assert any("erro durante a exportação" in m.lower() for m in spoken)
    finally:
        if is_window_alive(dlg_invalid):
            dlg_invalid.Destroy()
            wx.YieldIfNeeded()


def test_focus_guard_is_safe_for_none_and_destroyed_windows(studio_env) -> None:
    frame, _ = studio_env
    assert is_window_alive(None) is False
    assert safe_focus(None) is None
    assert schedule_safe_focus(None, delay_ms=5) is None

    widget = wx.TextCtrl(frame, value="temporario")
    assert is_window_alive(widget) is True

    timer_errors: List[Any] = []
    orig_hook = sys.excepthook
    sys.excepthook = lambda et, ev, tb: timer_errors.append((et, ev))
    try:
        # Agenda foco e destrói antes do timer disparar
        schedule_safe_focus(widget, delay_ms=10, select_all=True)
        widget.Destroy()
        wx.YieldIfNeeded()

        assert is_window_alive(widget) is False
        assert safe_focus(widget, select_all=True) is None
        assert schedule_safe_focus(widget, delay_ms=5) is None

        deadline = time.monotonic() + 0.06
        while time.monotonic() < deadline:
            wx.YieldIfNeeded()
            time.sleep(0.01)
    finally:
        sys.excepthook = orig_hook

    assert timer_errors == []


def test_script_volume_adjust_keeps_nvda_silent_midrange_and_announces_limits(
    studio_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    frame, ctrl = studio_env
    panel = frame.script_panel
    panel.sync_from_project()
    cur_line = panel.current_line
    assert cur_line is not None

    # Evita IO de preview de áudio durante teste determinístico de fala/silêncio
    monkeypatch.setattr(
        bm.state.audio_engine,
        "refresh_active_playback_or_preview",
        lambda *args, **kwargs: {},
    )
    spoken, silenced = _capture_nvda_calls(ctrl, monkeypatch)

    speaker_name = (cur_line.speaker or "NARRADOR").strip().upper()

    def _set_speaker_gain(val_db: float) -> None:
        for act in ctrl.project.acts:
            for sc in act.scenes:
                for ln in sc.lines:
                    if (ln.speaker or "").strip().upper() == speaker_name:
                        ln.gain_db = val_db
                        for trk in ln.voice_tracks:
                            trk.gain_db = val_db
        for member in ctrl.project.voice_cast.values():
            if (member.speaker or "").strip().upper() == speaker_name:
                member.gain_db = val_db

    # Garante ponto inicial neutro (0.0 dB) na fala, faixas de voz e elenco do personagem
    _set_speaker_gain(0.0)

    # 1) Ajuste intermediário (+1.0 dB via Alt+ArrowUp): silêncio cirúrgico absoluto no NVDA
    spoken.clear()
    silenced.clear()
    consumed = panel.handle_key_event(key_code=wx.WXK_UP, alt=True)
    assert consumed is True
    assert len(silenced) >= 1
    assert spoken == []
    assert pytest.approx(cur_line.gain_db, abs=1e-3) == 1.0

    # 2) Bater no teto máximo (+24.0 dB): anuncia limite atingido
    _set_speaker_gain(24.0)

    spoken.clear()
    silenced.clear()
    consumed_max = panel.handle_key_event(key_code=wx.WXK_UP, alt=True)
    assert consumed_max is True
    assert len(silenced) >= 1
    assert len(spoken) >= 1
    assert "24" in spoken[-1] or "máximo" in spoken[-1].lower() or "teto" in spoken[-1].lower()

    # 3) Bater no piso mínimo (-60.0 dB): anuncia limite atingido
    _set_speaker_gain(-60.0)

    spoken.clear()
    silenced.clear()
    consumed_min = panel.handle_key_event(key_code=wx.WXK_DOWN, alt=True)
    assert consumed_min is True
    assert len(silenced) >= 1
    assert len(spoken) >= 1
    assert "-60" in spoken[-1] or "mínimo" in spoken[-1].lower() or "piso" in spoken[-1].lower()
