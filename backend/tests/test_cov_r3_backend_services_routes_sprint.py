"""Testes unitários de cobertura para serviços e rotas do backend (Sprint R3)."""

from __future__ import annotations

import copy
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import numpy as np
import pytest

from backend.models.project import (
    AccessibilitySettings,
    Act,
    AnchoredEvent,
    AutomationKeyframe,
    DialogueLine,
    PluginInstance,
    PluginParameter,
    ProjectModel,
    Scene,
    SpatialPreset,
    StemBusConfig,
    StemLayer,
    VoiceCastMember,
    VoiceTrack,
    WordToken,
)
from backend.routes import live_state as state
from backend.routes.schemas_elevenlabs_vst import (
    AddPluginRequest,
    VstBypassRequest,
    VstRemovePluginRequest,
)
from backend.routes.schemas_script_tracks import (
    LineTrackPanRequest,
    ScriptAdjustVolumeRequest,
)
from backend.routes.schemas_sfx import (
    AutomationKeyframeRequest,
    SfxGenerateRequest,
    SfxPasteRequest,
)
from backend.routes.script_lines_service import (
    apply_cast_acoustic_inheritance,
    delete_lines_from_project,
)
from backend.routes.sfx_clipboard_gen_routes import (
    api_preview_automation_ramp,
    api_remove_automation_keyframe,
    api_upsert_automation_keyframe,
    generate_sfx_endpoint,
    paste_sfx_at_cursor,
)
from backend.routes.track_pan_service import (
    resolve_spread_width,
    set_voice_track_pan_impl,
)
from backend.routes.volume_scope_service import (
    adjust_volume_selected_lines,
    adjust_volume_single_line,
    adjust_volume_word_clip,
    apply_gain_to_line_or_speaker,
    ensure_cast_member,
    line_speakers_upper,
)
from backend.routes.vst_plugins_service import (
    _propagate_added_voice_plugin,
    add_plugin_to_layer_impl,
    bypass_plugin_impl,
    remove_plugin_from_layer_impl,
)
from backend.services.agent_telemetry import (
    AgentTelemetryService,
    _supports_snapshot_override,
)
from backend.services.commands.elevenlabs_take_commands import (
    handle_elevenlabs_take_command,
)
from backend.services.commands.plugin_commands import (
    _apply_voice_plugin_target,
    handle_plugin_command,
    match_plugin_in_catalog,
)
from backend.services.elevenlabs.segment_regen_prep_service import (
    _resolve_segment_target_track,
    prepare_segment_regeneration,
)
from backend.services.media_consolidator import MediaConsolidator
from backend.services.project.autosave_config_policy import (
    AUTOSAVE_MODES,
    build_initial_project_model,
    clear_legacy_acoustic_markers,
    format_elapsed_autosave_label,
    resolve_autosave_mode_info,
    select_backup_entry,
    select_target_autosave_mode,
)
from backend.services.sfx_clipboard_service import (
    _audition_event,
    _clone_keyframes,
    _resolve_target_word_id,
    clone_anchored_event_to_word,
    import_external_sfx_to_workspace,
    paste_from_clipboard_payload,
    serialize_sfx_clipboard,
)


def _make_sample_project() -> ProjectModel:
    proj = build_initial_project_model("proj-r3", "Projeto R3")
    sc = proj.acts[0].scenes[0]
    ln1 = sc.lines[0]
    ln1.voice_tracks = [
        VoiceTrack(id="trk-1", label="T1", speaker="NARRADOR", pan=0.0, gain_db=0.0, enabled=True, is_primary=True),
        VoiceTrack(id="trk-2", label="T2", speaker="ANA", pan=0.0, gain_db=0.0, enabled=True, is_primary=False),
    ]
    ln1.active_track_id = "trk-1"
    ln2 = DialogueLine(
        id="line-2",
        speaker="ANA",
        text="Segunda fala.",
        start_ms=1500,
        end_ms=2600,
        words=[
            WordToken(id="line-2-w-1", text="Segunda", start_ms=1500, end_ms=2000),
            WordToken(id="line-2-w-2", text="fala.", start_ms=2000, end_ms=2600),
        ],
        voice_tracks=[
            VoiceTrack(id="trk-21", label="T21", speaker="ANA", pan=0.0, gain_db=0.0, enabled=True, is_primary=True)
        ],
        active_track_id="trk-21",
    )
    sc.lines.append(ln2)
    return proj


def _make_plugin(instance_id: str = "inst-1", plugin_id: str = "gvst.gband", name: str = "GBand") -> PluginInstance:
    return PluginInstance(
        instance_id=instance_id,
        plugin_id=plugin_id,
        name=name,
        parameters=[
            PluginParameter(id="p1", name="Ganho", value=0.0, min_value=-24.0, max_value=24.0, unit="dB")
        ],
    )


# ---------------------------------------------------------------------------
# 1. backend/services/agent_telemetry.py
# ---------------------------------------------------------------------------


def test_agent_telemetry_missing_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _supports_snapshot_override(object()) is False

    retention_called: List[int] = []
    monkeypatch.setattr("backend.services.agent_telemetry._is_test_env", lambda: False)
    monkeypatch.setattr(
        "backend.services.telemetry_sqlite_store.TelemetrySqliteStore.enforce_retention",
        lambda self, max_sessions=100: retention_called.append(max_sessions),
    )

    svc = AgentTelemetryService(tmp_path)
    assert retention_called == [100]

    proj = _make_sample_project()
    svc.register_context(app_state=SimpleNamespace(project=proj))

    ping_res = svc._handle_ipc_command({"action": "ping"})
    assert ping_res["ok"] is True
    assert ping_res["pong"] is True

    unknown_res = svc._handle_ipc_command({"action": "acao_inexistente"})
    assert unknown_res["ok"] is False
    assert "desconhecida" in unknown_res["error"]

    svc.enabled = True
    bug_evt = svc.record_event({"category": "USER_BUG_MARKER", "source": "TEST", "summary": "Bug manual"})
    assert bug_evt is not None
    assert len(svc.user_bug_markers) == 1

    # Excecao em record_perf_sample
    monkeypatch.setattr(
        svc.sqlite_store,
        "insert_perf_sample",
        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("db busy")),
    )
    svc.record_perf_sample("TEST_OP", 12.5)

    # Anomalia de latencia/unhandled em KEY_PRESS
    prev_anomalies = len(svc.detected_anomalies)
    svc.record_event(
        {
            "category": "KEY_PRESS",
            "source": "UI",
            "active_element_id": "script_list",
            "key_combo": "Ctrl+X",
            "summary": "Tecla lenta",
            "details": {"unhandled": True, "latency_ms": 150},
        }
    )
    assert len(svc.detected_anomalies) == prev_anomalies + 1

    # Truncamento acima de 5000 eventos e excecao no insert_event
    svc.events = [bug_evt] * 5000
    monkeypatch.setattr(
        svc.sqlite_store,
        "insert_event",
        lambda *a, **kw: (_ for _ in ()).throw(sqlite3.OperationalError("locked")),
    )
    seq_res = svc._append_event(bug_evt)
    assert seq_res is None
    assert len(svc.events) == 4000
    svc.close()


# ---------------------------------------------------------------------------
# 2. backend/services/sfx_clipboard_service.py
# ---------------------------------------------------------------------------


def test_sfx_clipboard_service_missing_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    proj = _make_sample_project()
    proj.selected_word_id = None
    sc_id = proj.acts[0].scenes[0].id

    audition_calls: List[Any] = []
    fake_engine = SimpleNamespace(
        render_audition_in_place=lambda **kw: audition_calls.append(kw),
        find_word_by_id=lambda p, wid: (
            (p.acts[0].scenes[0], p.acts[0].scenes[0].lines[0], p.acts[0].scenes[0].lines[0].words[0])
            if wid == "line-1-w-1"
            else (None, None, None)
        ),
        anchor_sfx_to_word=lambda p, meta, **kw: AnchoredEvent(
            id="ev-new",
            name=meta.get("name", "SFX"),
            asset_path=meta.get("file_path", ""),
            anchor_word_id=kw.get("word_id") or "line-1-w-1",
            layer=kw.get("layer", StemLayer.SFX),
            spatial_preset=kw.get("spatial_preset", SpatialPreset.CENTER_CLOSE),
        ),
        invalidate_mix_cache=lambda: None,
    )

    muted_ev = AnchoredEvent(id="ev-m", name="M", asset_path="a.wav", anchor_word_id="line-1-w-1", muted=True)
    _audition_event(proj, fake_engine, muted_ev)
    assert audition_calls == []

    # import_external_sfx_to_workspace: inexistente, extensao invalida e ja dentro de assets/sfx_imported
    with pytest.raises(FileNotFoundError):
        import_external_sfx_to_workspace(tmp_path / "missing.wav", tmp_path)

    bad_ext = tmp_path / "doc.txt"
    bad_ext.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError):
        import_external_sfx_to_workspace(bad_ext, tmp_path)

    already_in = tmp_path / "assets" / "sfx_imported" / "ok.wav"
    already_in.parent.mkdir(parents=True, exist_ok=True)
    already_in.write_bytes(b"RIFF0000WAVE")
    assert import_external_sfx_to_workspace(already_in, tmp_path) == str(already_in.resolve())

    # _resolve_target_word_id via scene_id
    assert _resolve_target_word_id(proj, None, sc_id) == "line-1-w-1"

    # _clone_keyframes com item invalido e keyframe ancorado apenas em line_id
    cloned_ev = AnchoredEvent(id="ev-c", name="C", asset_path="a.wav", anchor_word_id="line-1-w-1")
    src_data = {
        "anchor_word_id": "line-1-w-1",
        "automation_keyframes": [
            "invalid-entry",
            {"id": "kf-1", "anchor_word_id": None, "anchor_line_id": "line-other", "target_gain_db": -3.0},
        ],
    }
    kfs = _clone_keyframes(proj, fake_engine, src_data, cloned_ev)
    assert len(kfs) == 1
    assert kfs[0].anchor_line_id == "line-1"

    # clone_anchored_event_to_word sem asset_path
    ev_none, msg_none = clone_anchored_event_to_word(proj, fake_engine, {"name": "Vazio", "asset_path": ""})
    assert ev_none is None
    assert "arquivo de áudio válido" in msg_none

    # paste_from_clipboard_payload: falha no clone (monkeypatch)
    ev_valid = AnchoredEvent(id="ev-v", name="V", asset_path=str(already_in), anchor_word_id="line-1-w-1")
    payload = serialize_sfx_clipboard(ev_valid)
    monkeypatch.setattr(
        "backend.services.sfx_clipboard_service.clone_anchored_event_to_word",
        lambda *a, **kw: (None, "Falha simulada"),
    )
    res_fail_clone = paste_from_clipboard_payload(proj, fake_engine, SimpleNamespace(), tmp_path, raw_text=payload)
    assert res_fail_clone["ok"] is False
    assert res_fail_clone["kind"] == "CLONE"

    # paste_from_clipboard_payload: file_paths invalidos -> EMPTY
    res_empty = paste_from_clipboard_payload(
        proj, fake_engine, SimpleNamespace(), tmp_path, file_paths=[str(bad_ext), str(tmp_path / "nope.wav")]
    )
    assert res_empty["ok"] is False
    assert res_empty["kind"] == "EMPTY"


# ---------------------------------------------------------------------------
# 3. backend/services/project/autosave_config_policy.py
# ---------------------------------------------------------------------------


def test_autosave_config_policy_missing_branches() -> None:
    proj = _make_sample_project()
    proj.settings.auto_save_enabled = True
    proj.settings.auto_save_interval_sec = 999  # nao existe na tabela -> fallback AUTOSAVE_MODES[0]
    assert resolve_autosave_mode_info(proj)["id"] == "IMMEDIATE"

    # enabled=False
    assert select_target_autosave_mode(proj, enabled=False)["id"] == "OFF"
    # interval_sec=28 -> mais proximo de 30
    assert select_target_autosave_mode(proj, enabled=True, interval_sec=28)["id"] == "INTERVAL_30S"
    # sem argumentos -> avanca circularmente
    proj.settings.auto_save_interval_sec = 0
    assert select_target_autosave_mode(proj)["id"] == AUTOSAVE_MODES[1]["id"]

    # format_elapsed_autosave_label com None
    assert format_elapsed_autosave_label(None) == "nenhum nesta sessão"

    # select_backup_entry: vazio, latest e inexistente
    assert select_backup_entry([], "latest") is None
    backups = [{"backup_id": "bk-1", "filename": "bk1.json"}, {"backup_id": "bk-2", "filename": "bk2.json"}]
    assert select_backup_entry(backups, "latest") == backups[0]
    assert select_backup_entry(backups, "nao-existe") is None

    # clear_legacy_acoustic_markers
    proj.acts[0].scenes[0].lines[0].acoustic_markers = ["legacy-marker"]
    clear_legacy_acoustic_markers(proj)
    assert proj.acts[0].scenes[0].lines[0].acoustic_markers == []


# ---------------------------------------------------------------------------
# 4. backend/services/media_consolidator.py
# ---------------------------------------------------------------------------


def test_media_consolidator_missing_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base_dir = tmp_path / "ws"
    base_dir.mkdir()
    mc = MediaConsolidator(base_dir)

    assert mc._resolve_existing("") is None
    outside = tmp_path / "outside.wav"
    outside.write_bytes(b"RIFF")
    assert mc._to_stored_path(outside) == str(outside.resolve())

    # SQLite com scene_events.asset_path preenchido
    db_path = base_dir / "data" / "echosphere.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute("CREATE TABLE projects (stems_json TEXT)")
        conn.execute("CREATE TABLE dialogue_lines (audio_path TEXT, voice_tracks_json TEXT)")
        conn.execute("CREATE TABLE scene_events (asset_path TEXT)")
        conn.execute("CREATE TABLE project_snapshots (payload_json TEXT)")
        conn.execute("INSERT INTO scene_events (asset_path) VALUES (?)", ("assets/audio/take_keep_sql.wav",))
        conn.commit()

    # projects/*.echo.json valido e invalido
    mc.projects_dir.mkdir(parents=True, exist_ok=True)
    (mc.projects_dir / "valid.echo.json").write_text(
        json.dumps({"acts": [{"scenes": [{"lines": [{"audio_path": "assets/audio/take_keep_json.wav"}]}]}]}),
        encoding="utf-8",
    )
    (mc.projects_dir / "broken.echo.json").write_text("{json quebrado", encoding="utf-8")

    # assets/audio com 1 mantido por SQL, 1 mantido por JSON e 1 orfao que falha no shutil.move
    mc.audio_dir.mkdir(parents=True, exist_ok=True)
    (mc.audio_dir / "take_keep_sql.wav").write_bytes(b"123")
    (mc.audio_dir / "take_keep_json.wav").write_bytes(b"123")
    orphan = mc.audio_dir / "take_orphan_fail.wav"
    orphan.write_bytes(b"123456")

    monkeypatch.setattr(
        "backend.services.media_consolidator.shutil.move",
        lambda *a, **kw: (_ for _ in ()).throw(OSError("perm denied")),
    )
    res = mc.purge_orphan_takes()
    assert res["ok"] is True
    assert res["removed_count"] == 0
    assert (mc.audio_dir / "take_keep_sql.wav").exists()
    assert (mc.audio_dir / "take_keep_json.wav").exists()
    assert orphan.exists()


# ---------------------------------------------------------------------------
# 5. backend/services/elevenlabs/segment_regen_prep_service.py
# ---------------------------------------------------------------------------


def test_segment_regen_prep_service_missing_branches(tmp_path: Path) -> None:
    proj = _make_sample_project()
    line = proj.acts[0].scenes[0].lines[0]

    # _resolve_segment_target_track sem voice_tracks
    line_no_trk = DialogueLine(id="l-nt", speaker="NARRADOR", text="Oi", start_ms=0, end_ms=500)
    line_no_trk.voice_tracks = []
    assert _resolve_segment_target_track(line_no_trk, None, None, "NARRADOR") is None

    # fallback para active_trk quando speaker e None e target_spk nao bate
    trk_active = VoiceTrack(id="ta", label="A", speaker="OUTRO", enabled=True, is_primary=True)
    line_act = DialogueLine(id="l-act", speaker="NARRADOR", text="Oi", start_ms=0, end_ms=500, voice_tracks=[trk_active])
    assert _resolve_segment_target_track(line_act, None, trk_active, "DESCONHECIDO") is trk_active

    # fallback para unica track sem speaker quando speaker e informado
    trk_unnamed = VoiceTrack(id="tu", label="U", speaker=None, enabled=True, is_primary=True)
    line_un = DialogueLine(id="l-un", speaker="NARRADOR", text="Oi", start_ms=0, end_ms=500, voice_tracks=[trk_unnamed])
    assert _resolve_segment_target_track(line_un, "ANA", None, "ANA") is trk_unnamed

    # prepare_segment_regeneration: fala nao encontrada
    fake_svc = SimpleNamespace(
        _find_line_and_scene=lambda p, lid: (None, None),
        MODEL_MAP={"DRAFT_FLASH": {"model_id": "m1", "credit_multiplier": 1.0}},
        _api_key="",
        cache_dir=tmp_path,
    )
    prep, err = prepare_segment_regeneration(fake_svc, proj, "inexistente", "w1", "w2", False, None, "SCRIPT")
    assert prep is None and err is not None and err["ok"] is False

    # fallback_full_line quando audio fonte nao existe
    line.voice_tracks = []
    line.audio_path = str(tmp_path / "missing.wav")
    gen_calls: List[Dict[str, Any]] = []
    fake_svc_fb = SimpleNamespace(
        _find_line_and_scene=lambda p, lid: (proj.acts[0].scenes[0], line),
        audio_engine=SimpleNamespace(_load_wav_cached=lambda path: None),
        generate_dialogue_line=lambda p, **kw: (gen_calls.append(kw) or {"ok": True, "ripple_delta_ms": 120}),
        _strip_audio_tags=lambda txt: txt,
    )
    prep_fb, res_fb = prepare_segment_regeneration(
        fake_svc_fb, proj, line.id, "line-1-w-1", "line-1-w-2", False, None, "SCRIPT"
    )
    assert prep_fb is None
    assert res_fb is not None and res_fb["fallback_full_line"] is True
    assert res_fb["delta_ms"] == 120

    # raw_src mono (ndim == 1) + line.audio_path existente sem voice_tracks
    wav_mono = tmp_path / "mono.wav"
    wav_mono.write_bytes(b"RIFF")
    line.audio_path = str(wav_mono)
    import re as _re

    fake_svc_mono = SimpleNamespace(
        _find_line_and_scene=lambda p, lid: (proj.acts[0].scenes[0], line),
        audio_engine=SimpleNamespace(_load_wav_cached=lambda path: np.zeros(128, dtype=np.float32)),
        MODEL_MAP={"DRAFT_FLASH": {"model_id": "m1", "credit_multiplier": 1.0}},
        _LEADING_TAGS_RE=_re.compile(r"^((?:\[[^\]]+\]\s*)+)"),
        compute_line_cache_hash=lambda **kw: "abc123",
        _api_key="",
        cache_dir=tmp_path,
    )
    prep_ok, err_ok = prepare_segment_regeneration(
        fake_svc_mono, proj, line.id, "line-1-w-1", "line-1-w-2", False, None, "SCRIPT"
    )
    assert err_ok is None and prep_ok is not None
    assert prep_ok.raw_src.ndim == 2 and prep_ok.raw_src.shape == (128, 2)


# ---------------------------------------------------------------------------
# 6. backend/services/commands/plugin_commands.py
# ---------------------------------------------------------------------------


def test_plugin_commands_missing_branches() -> None:
    catalog = [
        {"plugin_id": "gvst.gband", "name": "GBand EQ", "description": "Filtro"},
        {"plugin_id": "rea.reacomp", "name": "ReaComp (Compressor)", "description": "Dinâmica"},
    ]
    vst_host = SimpleNamespace(
        scan_available_plugins=lambda: catalog,
        create_plugin_instance=lambda pid: _make_plugin("inst-x", pid, "GBand EQ"),
    )

    # query so com aspas -> None (linha 20)
    assert match_plugin_in_catalog(vst_host, '""') is None
    # match por nome comecando com query + espaco (linha 33)
    assert match_plugin_in_catalog(vst_host, "gband eq")["plugin_id"] == "gvst.gband"
    # match por substring em stem_id (linha 39)
    assert match_plugin_in_catalog(vst_host, "comp")["plugin_id"] == "rea.reacomp"

    proj = _make_sample_project()
    # _apply_voice_plugin_target sem linha (linha 56)
    parser_no_line = SimpleNamespace(_resolve_context=lambda p: (None, None, None))
    assert _apply_voice_plugin_target(parser_no_line, proj, _make_plugin()) is None

    # _apply_voice_plugin_target com speaker case-insensitive no voice_cast e novo speaker (linhas 70-75)
    proj.voice_cast = {"narrador": VoiceCastMember(speaker="narrador", voice_id="v1", voice_name="V1")}
    ln1 = proj.acts[0].scenes[0].lines[0]
    parser_ln1 = SimpleNamespace(_resolve_context=lambda p: (proj.acts[0].scenes[0], ln1, None))
    assert _apply_voice_plugin_target(parser_ln1, proj, _make_plugin()) == "NARRADOR"

    proj.voice_cast.clear()
    assert _apply_voice_plugin_target(parser_ln1, proj, _make_plugin()) == "NARRADOR"
    assert "NARRADOR" in proj.voice_cast

    # handle_plugin_command: camada ausente (linha 132), bypass sem plugins (linha 175) e bypass fallback primeiro plugin (linha 184)
    parser_full = SimpleNamespace(
        audio_engine=SimpleNamespace(vst_host=vst_host, invalidate_mix_cache=lambda: None),
        app_state=SimpleNamespace(auto_save=lambda: None),
        _resolve_context=lambda p: (proj.acts[0].scenes[0], ln1, None),
    )
    proj_no_sfx = copy.deepcopy(proj)
    del proj_no_sfx.stems[StemLayer.SFX]
    res_no_stem = handle_plugin_command(parser_full, "/plugin sfx gband", "plugin sfx gband", proj_no_sfx)
    assert res_no_stem is not None and res_no_stem["ok"] is False

    proj.stems[StemLayer.VOICES].fx_chain.clear()
    res_no_plug = handle_plugin_command(parser_full, "/bypass vozes", "bypass vozes", proj)
    assert res_no_plug is not None and res_no_plug["ok"] is False

    proj.stems[StemLayer.VOICES].fx_chain.append(_make_plugin("i-1", "gvst.gband", "GBand"))
    res_byp_fb = handle_plugin_command(parser_full, "/bypass vozes inexistente", "bypass vozes inexistente", proj)
    assert res_byp_fb is not None and res_byp_fb["ok"] is True
    assert res_byp_fb["instance_id"] == "i-1"


# ---------------------------------------------------------------------------
# 7. backend/services/commands/elevenlabs_take_commands.py
# ---------------------------------------------------------------------------


def test_elevenlabs_take_commands_missing_branches() -> None:
    proj = _make_sample_project()
    ln1 = proj.acts[0].scenes[0].lines[0]

    parser_no_line = SimpleNamespace(
        elevenlabs=SimpleNamespace(),
        audio_engine=SimpleNamespace(invalidate_mix_cache=lambda: None),
        _resolve_context=lambda p: (None, None, None),
    )
    # linha 24, 47, 103, 127
    assert handle_elevenlabs_take_command(parser_no_line, "/personagem ANA", "personagem ana", proj)["ok"] is False
    assert handle_elevenlabs_take_command(parser_no_line, "/nova camada Rachel", "nova camada rachel", proj)["ok"] is False
    assert handle_elevenlabs_take_command(parser_no_line, "/camadas", "camadas", proj)["ok"] is False
    assert handle_elevenlabs_take_command(parser_no_line, "/excluir camada", "excluir camada", proj)["ok"] is False

    parser_with_line = SimpleNamespace(
        elevenlabs=SimpleNamespace(),
        audio_engine=SimpleNamespace(invalidate_mix_cache=lambda: None),
        _resolve_context=lambda p: (proj.acts[0].scenes[0], ln1, None),
    )
    # linha 26: /personagem sem nome
    assert handle_elevenlabs_take_command(parser_with_line, "/personagem ", "personagem ", proj)["ok"] is False

    # linhas 133-138: excluir camada sem argumento remove secundaria; depois com ambas primarias usa [-1]
    res_rem_sec = handle_elevenlabs_take_command(parser_with_line, "/excluir camada", "excluir camada", proj)
    assert res_rem_sec["ok"] is True
    assert res_rem_sec["track_id"] == "trk-2"

    # agora com 2 faixas marcadas como is_primary=True para exercitar linha 138
    ln1.voice_tracks.append(VoiceTrack(id="trk-3", label="T3", speaker="BOB", is_primary=True))
    res_rem_last = handle_elevenlabs_take_command(parser_with_line, "/excluir camada", "excluir camada", proj)
    assert res_rem_last["ok"] is True
    assert res_rem_last["track_id"] == "trk-3"

    # linha 143: excluir camada por indice numerico ("2")
    ln1.voice_tracks.append(VoiceTrack(id="trk-4", label="T4", speaker="CARLA", is_primary=False))
    res_rem_idx = handle_elevenlabs_take_command(parser_with_line, "/excluir camada 2", "excluir camada 2", proj)
    assert res_rem_idx["ok"] is True
    assert res_rem_idx["track_id"] == "trk-4"


# ---------------------------------------------------------------------------
# 8. backend/routes/track_pan_service.py
# ---------------------------------------------------------------------------


def test_track_pan_service_missing_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    proj = _make_sample_project()
    ln1, ln2 = proj.acts[0].scenes[0].lines[0], proj.acts[0].scenes[0].lines[1]

    # resolve_spread_width com modo fixo (linha 35)
    assert resolve_spread_width(ln1, "STAGE_75")[0] == 0.75

    def _find_line(p: ProjectModel, lid: str):
        for act in p.acts:
            for sc in act.scenes:
                for ln in sc.lines:
                    if ln.id == lid:
                        return sc, ln
        return None, None

    monkeypatch.setattr(state, "project", proj)
    monkeypatch.setattr(state.elevenlabs, "_find_line_and_scene", _find_line)
    monkeypatch.setattr(state, "push_undo", lambda *a, **kw: None)
    monkeypatch.setattr(state, "auto_save", lambda: None)
    monkeypatch.setattr(state.audio_engine, "invalidate_mix_cache", lambda: None)
    monkeypatch.setattr(state.audio_engine, "is_timeline_playing", lambda: False)
    monkeypatch.setattr(state.audio_engine, "refresh_active_playback_or_preview", lambda *a, **kw: {})
    monkeypatch.setattr(state.telemetry, "record_event", lambda *a, **kw: None)

    # linha 47: fala nao encontrada
    assert set_voice_track_pan_impl(LineTrackPanRequest(line_id="nope", pan=0.2))["ok"] is False

    # linhas 61 e 66: spread_mode="CENTER" com line_ids contendo ID inexistente
    res_sp = set_voice_track_pan_impl(
        LineTrackPanRequest(line_id=ln1.id, line_ids=[ln1.id, "missing-id"], spread_mode="CENTER", auto_preview=False)
    )
    assert res_sp["ok"] is True
    assert ln1.voice_tracks[0].pan == 0.0

    # linhas 109-110 e 114: busca por speaker inexistente -> False
    res_no_trk = set_voice_track_pan_impl(LineTrackPanRequest(line_id=ln1.id, speaker="FANTASMA", pan=0.3))
    assert res_no_trk["ok"] is False

    # linhas 112 e 122: sem track_id e sem speaker (fallback voice_tracks[0]), sem pan/delta_pan (new_pan = old_pan)
    # linhas 144, 147, 157: multi-line com linha sem voice_tracks, outra linha caindo no fallback de indice e cast case-insensitive
    ln3_empty = DialogueLine(id="line-3", speaker="VAZIA", text="Vazia", start_ms=2700, end_ms=3000, voice_tracks=[])
    proj.acts[0].scenes[0].lines.append(ln3_empty)
    proj.voice_cast = {"narrador": VoiceCastMember(speaker="narrador", voice_id="v1", voice_name="V1")}

    res_fb = set_voice_track_pan_impl(
        LineTrackPanRequest(line_id=ln1.id, line_ids=[ln1.id, ln3_empty.id, ln2.id], auto_preview=False)
    )
    assert res_fb["ok"] is True
    assert proj.voice_cast["narrador"].pan == ln1.voice_tracks[0].pan


# ---------------------------------------------------------------------------
# 9. backend/routes/sfx_clipboard_gen_routes.py
# ---------------------------------------------------------------------------


def test_sfx_clipboard_gen_routes_missing_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    proj = _make_sample_project()
    monkeypatch.setattr(state, "project", proj)
    monkeypatch.setattr(state, "push_undo", lambda *a, **kw: ["saved"])
    rollbacks: List[Any] = []
    autosaves: List[bool] = []
    monkeypatch.setattr(state, "rollback_last_undo", lambda saved: rollbacks.append(saved))
    monkeypatch.setattr(state, "auto_save", lambda: autosaves.append(True))
    monkeypatch.setattr(state.telemetry, "record_event", lambda *a, **kw: None)

    # paste_sfx_at_cursor falhando (linhas 138-140)
    monkeypatch.setattr(
        "backend.routes.sfx_clipboard_gen_routes.paste_from_clipboard_payload",
        lambda *a, **kw: {"ok": False, "kind": "EMPTY", "spoken": "Nada"},
    )
    res_paste = paste_sfx_at_cursor(SfxPasteRequest())
    assert res_paste["ok"] is False
    assert len(rollbacks) == 1

    # generate_sfx_endpoint falhando (linha 158)
    monkeypatch.setattr(
        state.elevenlabs, "generate_sound_effect", lambda **kw: {"ok": False, "spoken": "Erro API"}
    )
    res_gen_fail = generate_sfx_endpoint(SfxGenerateRequest(prompt="chuva"))
    assert res_gen_fail["ok"] is False

    # generate_sfx_endpoint sucesso + anchor_at_cursor=True (linhas 163-171)
    monkeypatch.setattr(
        state.elevenlabs,
        "generate_sound_effect",
        lambda **kw: {"ok": True, "asset_meta": {"id": "sfx-1", "name": "Chuva", "file_path": "a.wav"}, "spoken": "OK"},
    )
    monkeypatch.setattr(
        state.audio_engine,
        "anchor_sfx_to_word",
        lambda p, meta, **kw: AnchoredEvent(id="ev-g1", name="Chuva", asset_path="a.wav", anchor_word_id="line-1-w-1"),
    )
    res_gen_ok = generate_sfx_endpoint(SfxGenerateRequest(prompt="chuva", anchor_at_cursor=True))
    assert res_gen_ok["ok"] is True
    assert res_gen_ok["anchored_event"]["id"] == "ev-g1"

    # api_upsert_automation_keyframe ok=True (linhas 208-209)
    monkeypatch.setattr(
        "backend.services.studio_pro_service.upsert_event_automation_keyframe",
        lambda *a, **kw: {"ok": True, "spoken": "Ponto salvo"},
    )
    res_up = api_upsert_automation_keyframe(AutomationKeyframeRequest(event_id="ev-g1", target_gain_db=-3.0))
    assert res_up["ok"] is True

    # api_remove_automation_keyframe ok=True (linha 224)
    monkeypatch.setattr(
        "backend.services.studio_pro_service.remove_event_automation_keyframe",
        lambda *a, **kw: {"ok": True, "spoken": "Ponto removido"},
    )
    res_rm = api_remove_automation_keyframe("ev-g1", "kf-1")
    assert res_rm["ok"] is True

    # api_preview_automation_ramp (linhas 232-233)
    monkeypatch.setattr(
        "backend.services.studio_pro_service.preview_automation_ramp",
        lambda *a, **kw: {"ok": True, "spoken": "Preview ok"},
    )
    res_pv = api_preview_automation_ramp("ev-g1", "kf-1")
    assert res_pv["ok"] is True


# ---------------------------------------------------------------------------
# 10. backend/routes/script_lines_service.py
# ---------------------------------------------------------------------------


def test_script_lines_service_missing_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    proj = _make_sample_project()
    proj.voice_cast = {
        "ana": VoiceCastMember(speaker="ana", voice_id="v-ana", voice_name="Ana", pan=0.4, gain_db=-2.0)
    }
    monkeypatch.setattr(state, "project", proj)

    # linha 28: case-insensitive cast lookup em apply_cast_acoustic_inheritance
    new_ln = DialogueLine(id="l-new", speaker="ANA", text="Oi", start_ms=0, end_ms=500)
    apply_cast_acoustic_inheritance([new_ln])
    assert new_ln.pan == 0.4
    assert new_ln.gain_db == -2.0

    # linha 73: nenhuma fala correspondente para deletar
    res_none = delete_lines_from_project(proj, ["nao-existe"])
    assert res_none["ok"] is False

    # linhas 110 e 113: delta <= 0 e clamp por min_nxt_start
    proj_rip = _make_sample_project()
    sc_rip = proj_rip.acts[0].scenes[0]
    sc_rip.lines[0].start_ms, sc_rip.lines[0].end_ms = 0, 1000
    sc_rip.lines[1].start_ms, sc_rip.lines[1].end_ms = 1200, 1800
    ln3 = DialogueLine(id="line-3", speaker="BOB", text="Tres", start_ms=1100, end_ms=2000, words=[])
    sc_rip.lines.append(ln3)
    # ao deletar line-2, nxt_ln (line-3) tem start_ms=1100 < del_ln.start_ms=1200 -> delta <= 0 (linha 110)
    # e min_nxt_start = prev_ln.end_ms = 1000 -> clamp (linha 113)
    res_rip = delete_lines_from_project(proj_rip, ["line-2"])
    assert res_rip["ok"] is True
    assert ln3.start_ms == 1000

    # linhas 140-142 e 159: deletar todas as falas de uma cena com 2 cenas e varias falas -> salta para cena 2
    proj_2sc = _make_sample_project()
    sc2 = Scene(
        id="scene-2",
        title="Cena 2",
        lines=[DialogueLine(id="line-s2", speaker="BOB", text="Cena dois", start_ms=3000, end_ms=4000, words=[])],
    )
    proj_2sc.acts[0].scenes.append(sc2)
    res_multi = delete_lines_from_project(proj_2sc, ["line-1", "line-2"])
    assert res_multi["ok"] is True
    assert res_multi["next_scene_id"] == "scene-2"
    assert "2 falas apagadas" in res_multi["spoken"]

    # linhas 124-133: deletar todas as falas do projeto inteiro -> cria placeholder
    res_all = delete_lines_from_project(proj_2sc, ["line-s2"])
    assert res_all["ok"] is True
    assert res_all["next_line_id"] == "line-1"

    # linha 90: linha duplicada no mesmo delete_lines_from_project quando lista original tem IDs repetidos
    proj_dup = _make_sample_project()
    sc_dup = proj_dup.acts[0].scenes[0]
    sc_dup.lines.append(copy.deepcopy(sc_dup.lines[0]))
    res_dup = delete_lines_from_project(proj_dup, ["line-1"])
    assert res_dup["ok"] is True


# ---------------------------------------------------------------------------
# 11. backend/routes/volume_scope_service.py
# ---------------------------------------------------------------------------


def test_volume_scope_service_missing_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    proj = _make_sample_project()
    proj.voice_cast = {"narrador": VoiceCastMember(speaker="narrador", voice_id="v1", voice_name="V1")}
    monkeypatch.setattr(state, "project", proj)
    monkeypatch.setattr(state, "push_undo", lambda *a, **kw: None)
    monkeypatch.setattr(state, "auto_save", lambda: None)
    monkeypatch.setattr(state.audio_engine, "invalidate_mix_cache", lambda: None)
    monkeypatch.setattr(state.audio_engine, "is_timeline_playing", lambda: False)
    monkeypatch.setattr(state.audio_engine, "refresh_active_playback_or_preview", lambda *a, **kw: {"mode": "PREVIEW"})
    monkeypatch.setattr(
        state.audio_engine,
        "apply_word_selection_clip_gain",
        lambda *a, **kw: {"ok": True, "spoken": "Clip aplicado"},
    )
    monkeypatch.setattr(state.telemetry, "record_event", lambda *a, **kw: None)

    # linha 25: ensure_cast_member case-insensitive
    assert ensure_cast_member("NARRADOR").voice_id == "v1"

    # linhas 35-39: line_speakers_upper sem speakers list (vazio e separado por virgula)
    ln_empty_spk = DialogueLine(id="l-e", speaker="X", text="x", start_ms=0, end_ms=100)
    ln_empty_spk.speaker = ""
    ln_empty_spk.speakers = []
    assert line_speakers_upper(ln_empty_spk) == ["NARRADOR"]
    ln_csv_spk = DialogueLine(id="l-c", speaker="ANA, BOB", text="x", start_ms=0, end_ms=100)
    ln_csv_spk.speakers = []
    assert line_speakers_upper(ln_csv_spk) == ["ANA", "BOB"]

    # linha 73: chorus sem matched_tracks para target_speaker
    ln_chorus = DialogueLine(
        id="l-ch", speaker="ANA, BOB", speakers=["ANA", "BOB"], text="x", start_ms=0, end_ms=100, gain_db=-1.5, voice_tracks=[]
    )
    assert apply_gain_to_line_or_speaker(ln_chorus, delta_db=2.0, target_speaker="CARLOS") == (-1.5, -1.5, False)

    # linha 129: adjust_volume_word_clip com auto_preview=True
    ln1 = proj.acts[0].scenes[0].lines[0]
    w_ids = [w.id for w in ln1.words]
    res_clip = adjust_volume_word_clip(
        ScriptAdjustVolumeRequest(line_id=ln1.id, delta_db=1.0, auto_preview=True), ln1, w_ids, 0, 1, 1.0, None
    )
    assert res_clip["preview"]["mode"] == "PREVIEW"

    # linhas 152 e 170: adjust_volume_selected_lines com line_ids vazio (fallback [line]) e auto_preview=True
    res_sel = adjust_volume_selected_lines(
        ScriptAdjustVolumeRequest(line_id=ln1.id, line_ids=[], delta_db=1.0, auto_preview=True), ln1, 1.0, None
    )
    assert res_sel["modified_count"] == 1
    assert res_sel["preview"]["mode"] == "PREVIEW"

    # linha 218: adjust_volume_single_line com auto_preview=True
    res_sgl = adjust_volume_single_line(
        ScriptAdjustVolumeRequest(line_id=ln1.id, delta_db=1.0, auto_preview=True), ln1, ["NARRADOR"], False, 1.0, None
    )
    assert res_sgl["preview"]["mode"] == "PREVIEW"


# ---------------------------------------------------------------------------
# 12. backend/routes/vst_plugins_service.py
# ---------------------------------------------------------------------------


def test_vst_plugins_service_missing_branches(monkeypatch: pytest.MonkeyPatch) -> None:
    proj = _make_sample_project()
    ln1 = proj.acts[0].scenes[0].lines[0]
    monkeypatch.setattr(state, "project", proj)
    monkeypatch.setattr(state, "push_undo", lambda *a, **kw: None)
    monkeypatch.setattr(state, "auto_save", lambda: None)
    monkeypatch.setattr(state.audio_engine, "invalidate_mix_cache", lambda: None)
    monkeypatch.setattr(state.telemetry, "record_event", lambda *a, **kw: None)

    inst = _make_plugin("inst-a", "gvst.gband", "GBand")
    monkeypatch.setattr(state.audio_engine.vst_host, "create_plugin_instance", lambda pid: copy.deepcopy(inst))

    # linha 63: target_type=None, resolve_target_fx_chain retorna (None, "desc") -> cai no append em state.project.stems[eff_layer]
    monkeypatch.setattr("backend.routes.vst_plugins_service.resolve_target_fx_chain", lambda *a, **kw: (None, "Bus"))
    res_add = add_plugin_to_layer_impl(AddPluginRequest(plugin_id="gvst.gband", layer=StemLayer.SFX))
    assert res_add["ok"] is True
    assert any(p.instance_id == "inst-a" for p in proj.stems[StemLayer.SFX].fx_chain)

    # linha 85: _propagate_added_voice_plugin com layer != VOICES -> None
    assert _propagate_added_voice_plugin(StemLayer.MUSIC, inst, None) is None

    # linhas 90, 92, 104: fallback find_line_by_cursor -> acts[0].scenes[0].lines[0] -> voice_tracks[0]
    proj.selected_line_id = None
    ln1.active_track_id = "nao-bate"
    ln1.voice_tracks[0].speaker = "OUTRO_SPK"
    ln1.voice_tracks[1].speaker = "OUTRO_SPK2"
    monkeypatch.setattr(state.audio_engine, "find_line_by_cursor", lambda p, c: (None, None), raising=False)
    spk_res = _propagate_added_voice_plugin(StemLayer.VOICES, inst, None)
    assert spk_res == "NARRADOR"
    assert len(ln1.voice_tracks[0].fx_chain) >= 1

    # linhas 108-109: sem nenhuma linha no projeto mas com speaker explicito
    proj_empty = copy.deepcopy(proj)
    proj_empty.acts = []
    monkeypatch.setattr(state, "project", proj_empty)
    assert _propagate_added_voice_plugin(StemLayer.VOICES, inst, "detetive") == "DETETIVE"
    assert "DETETIVE" in proj_empty.voice_cast

    # restaurar proj para bypass e remove
    monkeypatch.setattr(state, "project", proj)

    # linha 157: bypass_plugin_impl com chain customizada truthy mas target_inst None (lista simulada)
    class _WeirdChain(list):
        def __bool__(self) -> bool:
            return True

        def __getitem__(self, idx: int) -> Any:
            return None

    monkeypatch.setattr("backend.routes.vst_plugins_service.resolve_target_fx_chain", lambda *a, **kw: (_WeirdChain(), "Estranha"))
    res_byp_none = bypass_plugin_impl(VstBypassRequest(layer=StemLayer.VOICES))
    assert res_byp_none["ok"] is False

    # linha 163: bypass_plugin_impl com target_type="LINE" e line_ids
    sync_calls: List[Any] = []
    monkeypatch.setattr(
        "backend.routes.vst_plugins_service.sync_line_fx_chain_to_selected_lines",
        lambda tid, lids: sync_calls.append((tid, lids)),
    )
    chain_real = [copy.deepcopy(inst)]
    monkeypatch.setattr("backend.routes.vst_plugins_service.resolve_target_fx_chain", lambda *a, **kw: (chain_real, "Fala"))
    res_byp_line = bypass_plugin_impl(
        VstBypassRequest(target_type="LINE", target_id=ln1.id, line_ids=[ln1.id, "line-2"], instance_id="inst-a")
    )
    assert res_byp_line["ok"] is True
    assert len(sync_calls) == 1

    # linhas 184, 186, 195: remove_plugin_from_layer_impl por plugin_id, nao encontrado e sync_voice_fx_chain_from_bus
    bus_sync_calls: List[Any] = []
    monkeypatch.setattr(
        "backend.routes.vst_plugins_service.sync_voice_fx_chain_from_bus",
        lambda ch, spk: bus_sync_calls.append(spk),
    )
    res_rm_miss = remove_plugin_from_layer_impl(VstRemovePluginRequest(layer=StemLayer.VOICES, plugin_id="inexistente"))
    assert res_rm_miss["ok"] is False

    res_rm_ok = remove_plugin_from_layer_impl(VstRemovePluginRequest(layer=StemLayer.VOICES, plugin_id="gvst.gband"))
    assert res_rm_ok["ok"] is True
    assert len(bus_sync_calls) == 1
