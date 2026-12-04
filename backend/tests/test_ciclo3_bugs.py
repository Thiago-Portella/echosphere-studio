from __future__ import annotations

import base64
import copy
import json
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
import numpy as np
import pytest
import wx

import backend.main as bm
from backend.engine.audio_engine import AudioEngine
from backend.engine.audio.waveform_splice_policy import build_split_monitor_buf
from backend.models.project import Act, DialogueLine, ProjectModel, Scene, WordToken
from backend.services.dpapi_vault import load_api_key_from_config, load_api_key_from_sqlite
from backend.services.elevenlabs.dialogue_gen_synth_service import execute_dialogue_synthesis
from backend.storage.app_kv_repository import SqliteAppKvRepository
from backend.storage.project_repository import SqliteProjectRepository
from backend.storage.sqlite_connection import SqliteConnectionManager
from mcp.telemetry_server.engine_bridge import StudioEngineBridge
from ui_wx.controller import StudioController
from ui_wx.dialogs.voice_catalog.community_paging_mixin import CommunityPagingMixin
from ui_wx.panels.script.line_edit_actions import merge_current_or_selected_lines
from ui_wx.panels.settings.settings_theme_audio import refresh_elevenlabs_bg_if_needed


@pytest.fixture(scope="module")
def wx_app():
    app = wx.GetApp()
    created = False
    if app is None:
        app = wx.App(False)
        created = True
    yield app
    if created:
        app.Destroy()


@pytest.fixture()
def isolated_app_state():
    orig_project = copy.deepcopy(bm.state.project)
    orig_undo = copy.deepcopy(bm.state.undo_stack)
    orig_redo = copy.deepcopy(bm.state.redo_stack)
    orig_api_key = bm.state.elevenlabs._api_key
    try:
        yield bm.state
    finally:
        bm.state.project = orig_project
        bm.state.undo_stack[:] = orig_undo
        bm.state.redo_stack[:] = orig_redo
        bm.state.elevenlabs._api_key = orig_api_key


def _mock_httpx_client_post(return_resp=None, side_effect=None):
    client_inst = MagicMock()
    if side_effect is not None:
        client_inst.post.side_effect = side_effect
    else:
        client_inst.post.return_value = return_resp
    cm = MagicMock()
    cm.__enter__.return_value = client_inst
    cm.__exit__.return_value = False
    return cm


def _make_sample_project(proj_id: str = "proj-c3", title: str = "Projeto Ciclo 3") -> ProjectModel:
    lines = [
        DialogueLine(
            id=f"ln-{i}",
            speaker="NARRADOR",
            text=f"Fala numero {i}",
            start_ms=(i - 1) * 1000,
            end_ms=i * 1000,
            words=[WordToken(id=f"w-{i}-1", text=f"Fala{i}", start_ms=(i - 1) * 1000, end_ms=i * 1000)],
        )
        for i in range(1, 5)
    ]
    scene = Scene(id="sc-1", title="Cena 1", lines=lines)
    return ProjectModel(
        id=proj_id,
        title=title,
        acts=[Act(id="act-1", title="Ato 1", scenes=[scene])],
        selected_scene_id="sc-1",
        selected_line_id="ln-1",
        selected_word_id="w-1-1",
    )


def test_bug_034_dialogue_synthesis_reports_fallback_api_error_note(tmp_path: Path) -> None:
    recorded_events = []
    line = DialogueLine(id="ln-34", speaker="HELENA", text="Olá mundo", start_ms=250, end_ms=1250)
    cast = SimpleNamespace(voice_id="restricted_vid", voice_name="Voz Restrita")
    prep = SimpleNamespace(
        line=line,
        cast=cast,
        norm_speaker="HELENA",
        cache_hash="hash_bug_034",
        cache_key="hash_bug_034",
        wav_cache_path=tmp_path / "hash_bug_034.wav",
        audio_duration_ms=0,
        word_timings_rel_ms=[],
        cache_hit=False,
        model_id="eleven_v3",
        synth_text="Olá mundo",
        previous_text="",
        next_text="",
        stability=0.5,
        similarity=0.75,
        style=0.0,
        take_seed=42,
        credit_mult=1.0,
    )
    calls = [
        (False, 0, [], "HTTP_402:paid_plan_required"),
        (False, 0, [], "HTTP_503:overloaded"),
    ]
    svc = SimpleNamespace(
        cache_dir=tmp_path,
        _api_key="sk_test_034",
        _session_api_calls=0,
        _session_credits_used=0.0,
        _is_test_runtime=lambda: False,
        _call_elevenlabs_with_timestamps=MagicMock(side_effect=calls),
        _format_api_error_message=lambda spk, err: f"Erro para {spk}: {err}",
        telemetry=SimpleNamespace(record_event=lambda ev: recorded_events.append(ev)),
        VOICE_CATALOG=[{"voice_id": "official_vid", "name": "Roger", "is_official_free": True}],
        _get_merged_voice_catalog=lambda: [{"voice_id": "official_vid", "name": "Roger", "category": "premade", "is_official_free": True}],
        _get_default_voice_for_speaker=lambda _spk: ("official_vid", "Roger"),
    )

    synth_res, err_res = execute_dialogue_synthesis(svc, prep, force_new_take=True, active_panel="SCRIPT")

    assert synth_res is None
    assert err_res is not None
    assert err_res["ok"] is False
    assert err_res["api_error_note"] == "HTTP_503:overloaded"
    assert "HTTP_503:overloaded" in err_res["spoken"]
    assert len(recorded_events) == 1
    assert recorded_events[0]["category"] == "ANOMALY"
    assert recorded_events[0]["details"]["api_error_note"] == "HTTP_503:overloaded"


def test_bug_035_decode_audio_rejects_non_audio_payloads_without_writing_wav(
    isolated_app_state, tmp_path: Path
) -> None:
    svc = isolated_app_state.elevenlabs
    svc._api_key = "sk_test_035"

    for idx, bad_bytes in enumerate((b"abc", b"<html>err!</html>")):
        out_wav = tmp_path / f"corrupt_{idx}.wav"
        payload = {"audio_base64": base64.b64encode(bad_bytes).decode("ascii"), "alignment": {}}
        fake_resp = MagicMock(status_code=200, text="ok")
        fake_resp.json.return_value = payload

        with patch("backend.services.elevenlabs.tts_client_alignment_mixin._httpx_mod") as mod_fn:
            mod_fn.return_value.Client.return_value = _mock_httpx_client_post(return_resp=fake_resp)
            api_ok, dur_ms, timings, err = svc._call_elevenlabs_with_timestamps(
                voice_id="vid-1",
                model_id="eleven_v3",
                text="Teste",
                previous_text="",
                next_text="",
                stability=0.5,
                similarity_boost=0.75,
                style=0.0,
                seed=None,
                out_wav_path=out_wav,
            )

        assert api_ok is False
        assert dur_ms == 0
        assert timings == []
        assert err.startswith("EXC:")
        assert not out_wav.exists()


def test_bug_036_voice_design_previews_fail_in_production_on_http_and_timeout(isolated_app_state) -> None:
    svc = isolated_app_state.elevenlabs
    svc._api_key = "sk_test_036"
    proj = _make_sample_project()
    recorded_events = []

    scenarios = [
        {"return_resp": MagicMock(status_code=401, text="invalid_api_key")},
        {"side_effect": httpx.TimeoutException("read timeout")},
    ]
    for kwargs in scenarios:
        recorded_events.clear()
        with (
            patch.object(svc, "_is_test_runtime", return_value=False),
            patch.object(svc.telemetry, "record_event", side_effect=recorded_events.append),
            patch("backend.services.elevenlabs.voice_design_previews_mixin._httpx_mod") as mod_fn,
        ):
            mod_fn.return_value.Client.return_value = _mock_httpx_client_post(**kwargs)
            res = svc.generate_voice_design_previews(
                prompt="Voz grave e serena de narrador documental",
                project=proj,
                active_panel="VOICE_CATALOG",
            )

        assert res["ok"] is False
        assert res["previews"] == []
        assert any(ev.get("category") == "ANOMALY" for ev in recorded_events)

    recorded_events.clear()
    svc._api_key = ""
    with (
        patch.object(svc, "_is_test_runtime", return_value=False),
        patch.object(svc.telemetry, "record_event", side_effect=recorded_events.append),
    ):
        res_no_key = svc.generate_voice_design_previews(
            prompt="Voz grave e serena de narrador documental",
            project=proj,
            active_panel="VOICE_CATALOG",
        )
    assert res_no_key["ok"] is False
    assert res_no_key["previews"] == []
    assert res_no_key["api_error_note"] == "MISSING_API_KEY"
    assert any(ev.get("category") == "ANOMALY" for ev in recorded_events)


def test_bug_037_community_paging_discards_stale_seq_and_destroyed_dialog(wx_app) -> None:
    class _DummyCommunityDialog(CommunityPagingMixin, wx.Dialog):
        def __init__(self) -> None:
            super().__init__(None, title="Dummy Comm")
            self.btn_comm_load_more = wx.Button(self, label="Mais")
            self.comm_voices = [{"voice_id": "v1", "name": "Voz 1"}]
            self.comm_page = 0
            self.comm_page_size = 30
            self.comm_has_more = True
            self.comm_total_count = 60
            self.comm_selected_idx = 0
            self._comm_loading_more = False
            self._comm_search_seq = 1
            self.populated = 0
            self.controller = SimpleNamespace(
                announce=MagicMock(),
                record_client_action=MagicMock(),
            )

        def _comm_query_params(self):
            return {
                "q": "",
                "page_size": 30,
                "gender": "",
                "age": "",
                "language": "",
                "category": "",
                "sort_by": "",
            }

        def _populate_comm_list(self) -> None:
            self.populated += 1

        def _focus_comm_list(self) -> None:
            pass

        def _format_comm_voice_lean(self, _idx: int) -> str:
            return "Voz 1"

    dlg = _DummyCommunityDialog()
    captured_callbacks = []
    done_ev = threading.Event()

    def _capture_call_after(fn, *args, **kwargs):
        captured_callbacks.append(lambda: fn(*args, **kwargs))
        done_ev.set()

    fake_batch = {"items": [{"voice_id": "v2", "name": "Voz Obsoleta"}], "has_more": True, "page": 1, "total_count": 60}
    try:
        with (
            patch("ui_wx.dialogs.voice_catalog.community_paging_mixin.bm.get_community_voices", return_value=fake_batch),
            patch("ui_wx.dialogs.voice_catalog.community_paging_mixin.wx.CallAfter", side_effect=_capture_call_after),
        ):
            assert dlg.load_more_comm_voices(announce_res=False, sync=False) is True
            assert done_ev.wait(timeout=2.0)
            dlg._comm_search_seq += 1
            captured_callbacks.pop()()
            assert len(dlg.comm_voices) == 1
            assert dlg._comm_loading_more is False

            done_ev.clear()
            assert dlg.load_more_comm_voices(announce_res=False, sync=False) is True
            assert done_ev.wait(timeout=2.0)
            stale_cb = captured_callbacks.pop()
            dlg._comm_search_seq += 1
            dlg._comm_loading_more = False
            done_ev.clear()
            assert dlg.load_more_comm_voices(announce_res=False, sync=False) is True
            assert done_ev.wait(timeout=2.0)
            newer_cb = captured_callbacks.pop()
            stale_cb()
            assert dlg._comm_loading_more is True
            newer_cb()
            assert dlg._comm_loading_more is False

            done_ev.clear()
            assert dlg.load_more_comm_voices(announce_res=False, sync=False) is True
            assert done_ev.wait(timeout=2.0)
            cb = captured_callbacks.pop()
        dlg.Destroy()
        wx.YieldIfNeeded()
        cb()
    finally:
        if dlg and not dlg.IsBeingDeleted():
            dlg.Destroy()


def test_bug_038_monitor_pos_scales_preserve_pos_samples_by_sr_ratio(tmp_path: Path) -> None:
    eng = AudioEngine(tmp_path, sample_rate=44100)
    try:
        eng._headless_test_stream_disabled = True
        eng._stream = SimpleNamespace(active=True)
        eng._stream_sr = 44100
        eng._monitor_stream_sr = 48000
        eng.split_monitoring_enabled = True
        buf = np.zeros((88200, 2), dtype=np.float32)

        eng._play_buffer_nonblocking(buf, monitor_buf=buf.copy(), abs_start_ms=0, preserve_pos_samples=44100)

        assert eng._pb_pos == 44100
        assert eng._monitor_pos == 48000
    finally:
        eng.close()


def test_bug_039_split_monitor_delay_uses_src_sr_for_3ms_shift() -> None:
    buf = np.zeros((1000, 2), dtype=np.float32)
    buf[0, 1] = 1.0

    mon = build_split_monitor_buf(buf, src_sr=44100, dst_sr=96000)

    nonzero = np.flatnonzero(mon[:, 1] > 0.5)
    assert nonzero.tolist() == [132]


def test_bug_040_merge_lines_respects_is_inside_selection_and_preserves_selection_on_failure() -> None:
    proj = _make_sample_project()
    scene = proj.acts[0].scenes[0]
    captured_reqs = []

    def _make_panel(inside: bool):
        return SimpleNamespace(
            current_line=scene.lines[2],
            current_scene=scene,
            current_global_idx=2,
            word_idx=0,
            selection={"kind": "lines", "start": 0, "end": 1},
            pending_anchor=(0, 0),
            flat_lines=[{"line": ln} for ln in scene.lines],
            resolve_selection=lambda _sel: {"kind": "lines", "line_ids": ["ln-1", "ln-2"]},
            is_inside_selection=lambda _g, _w, _r: inside,
            sync_from_project=MagicMock(),
            global_index_of=lambda _lid: 2,
            move_to_global=MagicMock(),
            controller=SimpleNamespace(
                selected_line_ids=["ln-1", "ln-2"],
                announce=MagicMock(),
                record_telemetry=MagicMock(),
            ),
        )

    panel_outside = _make_panel(inside=False)

    def _fake_merge_ok(req):
        captured_reqs.append(req)
        return {"ok": True, "merged_line_id": "ln-3", "spoken": "Falas 3 e 4 unidas."}

    with (
        patch("ui_wx.panels.script.line_edit_actions.bm.api_merge_script_lines", side_effect=_fake_merge_ok, create=True),
        patch(
            "ui_wx.panels.script.line_edit_actions.bm.ScriptMergeLinesRequest",
            side_effect=lambda **kw: SimpleNamespace(**kw),
            create=True,
        ),
    ):
        merge_current_or_selected_lines(panel_outside)

    assert len(captured_reqs) == 1
    assert captured_reqs[0].line_id == "ln-3"
    assert captured_reqs[0].line_ids is None
    assert panel_outside.selection == {"kind": "lines", "start": 0, "end": 1}
    assert panel_outside.controller.selected_line_ids == ["ln-1", "ln-2"]

    panel_fail = _make_panel(inside=True)
    with (
        patch(
            "ui_wx.panels.script.line_edit_actions.bm.api_merge_script_lines",
            return_value={"ok": False, "spoken": "Falha ao unir falas."},
            create=True,
        ),
        patch(
            "ui_wx.panels.script.line_edit_actions.bm.ScriptMergeLinesRequest",
            side_effect=lambda **kw: SimpleNamespace(**kw),
            create=True,
        ),
    ):
        merge_current_or_selected_lines(panel_fail)

    assert panel_fail.selection == {"kind": "lines", "start": 0, "end": 1}
    assert panel_fail.controller.selected_line_ids == ["ln-1", "ln-2"]


def test_bug_041_export_project_and_generate_sfx_dispatch_notify_on_ui_thread() -> None:
    dispatched = []
    notified_threads = []
    controller = StudioController(ui_dispatch=lambda fn: dispatched.append(fn))
    controller._notify_state_change = lambda: notified_threads.append(threading.get_ident())

    def _run_in_worker(fn):
        err_box = []

        def _target():
            try:
                fn()
            except Exception as exc:
                err_box.append(exc)

        t = threading.Thread(target=_target)
        t.start()
        t.join(timeout=3.0)
        assert not err_box

    with (
        patch("ui_wx.controller_parts.project_commands.bm.export_project_endpoint", return_value={"ok": True}),
        patch("ui_wx.controller_parts.project_commands.bm.generate_sfx_endpoint", return_value={"ok": True}),
    ):
        _run_in_worker(lambda: controller.export_project({"format": "WAV_24"}))
        _run_in_worker(lambda: controller.generate_sfx({"prompt": "trovão distante"}))

    assert notified_threads == []
    assert len(dispatched) == 2
    for cb in dispatched:
        cb()
    assert len(notified_threads) == 2


def test_bug_042_refresh_elevenlabs_bg_guards_destroyed_panel_and_dispatches_error_reset(wx_app) -> None:
    frame = wx.Frame(None, title="Settings Host")
    panel = wx.Panel(frame)
    panel._fetching_eleven_bg = False
    panel._populate_rows = MagicMock()
    panel.eleven_status = {}

    captured_callbacks = []
    done_ev = threading.Event()

    def _capture_call_after(fn, *args, **kwargs):
        captured_callbacks.append(lambda: fn(*args, **kwargs))
        done_ev.set()

    fake_bm = SimpleNamespace(
        state=SimpleNamespace(
            elevenlabs=SimpleNamespace(has_api_key=lambda: True, _cached_subscription_info=None)
        ),
        get_elevenlabs_status=MagicMock(return_value={"ok": True}),
    )
    fake_wx = SimpleNamespace(CallAfter=_capture_call_after)
    try:
        with (
            patch("ui_wx.panels.settings.settings_theme_audio._facade_symbol", side_effect=lambda name, default: fake_bm if name == "bm" else fake_wx),
        ):
            refresh_elevenlabs_bg_if_needed(panel)
            assert done_ev.wait(timeout=2.0)
            cb = captured_callbacks.pop()
        frame.Destroy()
        wx.YieldIfNeeded()
        cb()
        panel._populate_rows.assert_not_called()
    finally:
        if frame and not frame.IsBeingDeleted():
            frame.Destroy()

    frame2 = wx.Frame(None, title="Settings Host 2")
    panel2 = wx.Panel(frame2)
    panel2._fetching_eleven_bg = False
    panel2._populate_rows = MagicMock()
    done_ev.clear()
    fake_bm_err = SimpleNamespace(
        state=SimpleNamespace(
            elevenlabs=SimpleNamespace(has_api_key=lambda: True, _cached_subscription_info=None)
        ),
        get_elevenlabs_status=MagicMock(side_effect=RuntimeError("network down")),
    )
    try:
        with patch("ui_wx.panels.settings.settings_theme_audio._facade_symbol", side_effect=lambda name, default: fake_bm_err if name == "bm" else fake_wx):
            refresh_elevenlabs_bg_if_needed(panel2)
            assert done_ev.wait(timeout=2.0)
            assert panel2._fetching_eleven_bg is True
            captured_callbacks.pop()()
            assert panel2._fetching_eleven_bg is False
    finally:
        if frame2 and not frame2.IsBeingDeleted():
            frame2.Destroy()

    panel3 = SimpleNamespace(_fetching_eleven_bg=False, _populate_rows=MagicMock())
    done_no_app = threading.Event()

    def _boom_call_after(_fn, *_a, **_kw):
        done_no_app.set()
        raise AssertionError("No wx.App created yet")

    fake_wx_no_app = SimpleNamespace(CallAfter=_boom_call_after, GetApp=lambda: object())
    with patch(
        "ui_wx.panels.settings.settings_theme_audio._facade_symbol",
        side_effect=lambda name, default: fake_bm_err if name == "bm" else fake_wx_no_app,
    ):
        refresh_elevenlabs_bg_if_needed(panel3)
        assert done_no_app.wait(timeout=2.0)


def test_bug_043_engine_bridge_uses_exact_project_load_and_handles_missing_components(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "echosphere.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn_mgr = SqliteConnectionManager(db_path)
    proj_repo = SqliteProjectRepository(conn_mgr)
    kv_repo = SqliteAppKvRepository(conn_mgr)

    proj_other = _make_sample_project(proj_id="alpha-outro", title="Outro Projeto")
    proj_recent = _make_sample_project(proj_id="beta-recente", title="Projeto Mais Recente")
    proj_repo.save_project(proj_other, slug="alpha-outro")
    proj_repo.save_project(proj_recent, slug="beta-recente")
    kv_repo.set_config("last_project", {"project_slug": "alpha", "project_id": "alpha"})

    bridge = StudioEngineBridge(base_dir=tmp_path, ipc_port=1)
    loaded = bridge._load_offline_project()
    assert loaded is not None
    assert loaded.id == "beta-recente"

    kv_repo.set_config("last_project", {"project_slug": "proj-echosphere-demo", "project_id": "proj-echosphere-demo"})
    loaded_demo_skip = bridge._load_offline_project()
    assert loaded_demo_skip is not None
    assert loaded_demo_skip.id == "beta-recente"

    legacy_dir = tmp_path / "legacy_workspace"
    (legacy_dir / "data").mkdir(parents=True, exist_ok=True)
    legacy_proj = _make_sample_project(proj_id="proj-legado-file", title="Projeto Legado")
    legacy_file = legacy_dir / "proj_legado.echo.json"
    legacy_file.write_text(legacy_proj.model_dump_json(), encoding="utf-8")
    (legacy_dir / "data" / "last_project.json").write_text(
        json.dumps({"project_file": str(legacy_file)}),
        encoding="utf-8",
    )
    legacy_bridge = StudioEngineBridge(base_dir=legacy_dir, ipc_port=1)
    loaded_legacy = legacy_bridge._load_offline_project()
    assert loaded_legacy is not None
    assert loaded_legacy.id == "proj-legado-file"

    with (
        patch.object(bridge, "_send_ipc_request", return_value=None),
        patch.object(bridge, "_get_offline_components", return_value=(None, None)),
    ):
        res_key = bridge.inject_input_and_await_trace("Space", panel="SCRIPT", trace_id="tr-043-k")
        res_cmd = bridge.execute_olc_command("/status", trace_id="tr-043-c")

    assert res_key["ok"] is False
    assert res_key["trace_id"] == "tr-043-k"
    assert "error" in res_key
    assert res_cmd["ok"] is False
    assert res_cmd["trace_id"] == "tr-043-c"
    assert "error" in res_cmd


def test_bug_044_dpapi_vault_falls_back_to_legacy_key_when_decrypt_fails(tmp_path: Path) -> None:
    cfg_path = tmp_path / "elevenlabs_config.json"
    cfg_path.write_text(
        json.dumps({"dpapi_encrypted_key": "dpapi:v1:CORROMPIDO", "api_key": "sk_valid_key"}),
        encoding="utf-8",
    )

    with patch("backend.services.dpapi_vault.dpapi_decrypt", return_value=""):
        key_disk = load_api_key_from_config(cfg_path)

    assert key_disk == "sk_valid_key"
    saved_disk = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert saved_disk.get("dpapi_encrypted_key")
    assert "api_key" not in saved_disk

    db_path = tmp_path / "vault.db"
    conn_mgr = SqliteConnectionManager(db_path)
    kv_repo = SqliteAppKvRepository(conn_mgr)
    kv_repo.set_config("elevenlabs_config", {"dpapi_encrypted_key": "dpapi:v1:CORROMPIDO", "api_key": "sk_valid_key"})

    with patch("backend.services.dpapi_vault.dpapi_decrypt", return_value=""):
        key_sql = load_api_key_from_sqlite(kv_repo)

    assert key_sql == "sk_valid_key"
    saved_sql = kv_repo.get_config("elevenlabs_config")
    assert saved_sql and saved_sql.get("dpapi_encrypted_key")
    assert "api_key" not in saved_sql


def test_bug_045_find_line_info_returns_none_for_missing_explicit_line_id(isolated_app_state) -> None:
    proj = _make_sample_project()
    proj.selected_line_id = "ln-invalida"
    isolated_app_state.project = proj
    controller = StudioController()

    assert controller.find_line_info("line-inexistente") is None
    fallback = controller.find_line_info()
    assert fallback is not None
    assert fallback["line"].id == "ln-1"
