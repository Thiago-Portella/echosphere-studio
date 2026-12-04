"""Testes unitários de cobertura para rotas finais do backend."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import numpy as np
import pytest
import soundfile as sf

from backend.models.project import (
    Act,
    AnchoredEvent,
    DialogueLine,
    ProjectModel,
    Scene,
    SpatialPreset,
    StemLayer,
    VoiceTrack,
    WordToken,
)
from backend.routes import command_diagnostic_routes as cdr
from backend.routes import live_state as state
from backend.routes import project_undo_service as pus
from backend.routes import script_editing_routes as ser
from backend.routes import sfx_operations_service as sos
from backend.routes import spatial_peaks_service as sps
from backend.routes.schemas_project_audio import (
    BugFlagRequest,
    PublicationMetadataRequest,
    TelemetryToggleRequest,
)
from backend.routes.schemas_script_tracks import (
    AnalyzeMarkersRequest,
    BatchCleanupRequest,
    CommandRequest,
    LineHygieneRequest,
    ScriptDeleteLinesRequest,
    ScriptSelectionRequest,
)
from backend.routes.schemas_sfx import SfxRemoveRequest, SpatialUpdateRequest


def _make_sample_project(wav_path: Path | None = None) -> ProjectModel:
    w1 = WordToken(id="w1", text="Olá", start_ms=0, end_ms=400)
    w2 = WordToken(id="w2", text="mundo", start_ms=400, end_ms=900)
    trk = VoiceTrack(
        id="t1",
        speaker="ANA",
        audio_file_path=str(wav_path) if wav_path else None,
        enabled=True,
    )
    ln1 = DialogueLine(
        id="l1",
        speaker="ANA",
        text="Olá mundo",
        start_ms=0,
        end_ms=900,
        audio_path=str(wav_path) if wav_path else None,
        words=[w1, w2],
        voice_tracks=[trk],
        active_track_id="t1",
    )
    ln2 = DialogueLine(
        id="l2",
        speaker="CARLOS",
        text="Tudo bem",
        start_ms=1000,
        end_ms=1800,
        words=[WordToken(id="w3", text="Tudo", start_ms=1000, end_ms=1400)],
    )
    ev1 = AnchoredEvent(
        id="ev1",
        name="Porta",
        layer=StemLayer.SFX,
        asset_path=str(wav_path) if wav_path else "porta.wav",
        anchor_word_id="w1",
        pushed_ripple_ms=200,
    )
    sc = Scene(id="sc1", title="Cena 1", lines=[ln1, ln2], scene_events=[ev1])
    act = Act(id="act1", title="Ato 1", scenes=[sc])
    from backend.models.project import StemBusConfig
    return ProjectModel(
        id="proj_cov_r2_routes",
        title="Teste Rotas R2",
        acts=[act],
        stems={
            StemLayer.VOICES: StemBusConfig(layer=StemLayer.VOICES, name="Vozes"),
            StemLayer.AMBIENCE: StemBusConfig(layer=StemLayer.AMBIENCE, name="Ambiência"),
            StemLayer.MUSIC: StemBusConfig(layer=StemLayer.MUSIC, name="Música"),
        },
        selected_scene_id="sc1",
        selected_line_id="l1",
        selected_word_id="w1",
    )


def test_project_undo_coalesced_abort_and_empty_stacks(monkeypatch: pytest.MonkeyPatch) -> None:
    orig_proj = state.project
    orig_undo = list(state.undo_stack)
    orig_redo = list(state.redo_stack)
    try:
        state.project = _make_sample_project()
        state.undo_stack = []
        state.redo_stack = []
        monkeypatch.setattr(state, "auto_save", lambda *_a, **_kw: None)
        monkeypatch.setattr(state, "_sync_undo_redo_to_sqlite", lambda: None)

        # Pilhas vazias retornam ok=False
        empty_u = pus.execute_project_undo_or_redo(is_redo=False)
        empty_r = pus.execute_project_undo_or_redo(is_redo=True)
        assert empty_u["ok"] is False and "Nada para desfazer" in empty_u["spoken"]
        assert empty_r["ok"] is False and "Nada para refazer" in empty_r["spoken"]

        # Transação não-coalescida e abort
        tx1 = pus.begin_coalesced_undo("Ação 1", coalesce_key="k1")
        assert tx1["coalesced"] is False
        assert pus.abort_coalesced_undo(tx1) is True

        # Transação coalescida e abort restaura rótulo anterior
        pus.begin_coalesced_undo("Rótulo Original", coalesce_key="k_same")
        tx2 = pus.begin_coalesced_undo("Rótulo Novo", coalesce_key="k_same")
        assert tx2["coalesced"] is True
        assert pus.abort_coalesced_undo(tx2) is False
        assert state.undo_stack[-1]["label"] == "Rótulo Original"

        # Undo e Redo completos
        res_u = pus.execute_project_undo_or_redo(is_redo=False)
        assert res_u["ok"] is True and res_u["redo_count"] == 1
        res_r = pus.execute_project_undo_or_redo(is_redo=True)
        assert res_r["ok"] is True and res_r["undo_count"] == 1
    finally:
        state.project = orig_proj
        state.undo_stack = orig_undo
        state.redo_stack = orig_redo


def test_sfx_operations_resolve_and_remove_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    orig_proj = state.project
    try:
        wav = tmp_path / "som.wav"
        sf.write(wav, np.zeros((1600, 2), dtype=np.float32), 16000)

        # resolve_sfx_candidate: caminho válido, caminho ausente, sfx_id ausente e nada informado
        cand, err = sos.resolve_sfx_candidate(file_path=str(wav), custom_name="Som Limpo")
        assert err is None and cand is not None
        bad_cand, bad_err = sos.resolve_sfx_candidate(file_path=str(tmp_path / "inexistente.wav"))
        assert bad_cand is None and bad_err is not None
        none_cand, none_err = sos.resolve_sfx_candidate()
        assert none_cand is None and "Informe um arquivo" in (none_err or "")

        monkeypatch.setattr(state.sfx_librarian, "get_by_id", lambda *_a, **_kw: None)
        monkeypatch.setattr(state.sfx_librarian, "search", lambda *_a, **_kw: [{"id": "id_fb", "name": "Fallback"}])
        fb_cand, fb_err = sos.resolve_sfx_candidate(sfx_id="id_fb", custom_name="Renomeado")
        assert fb_err is None and fb_cand is not None and fb_cand["name"] == "Renomeado"

        # remove_anchored_sfx_impl sem cenas
        state.project = ProjectModel(id="p_empty", title="Vazio", acts=[])
        res_no_scene = sos.remove_anchored_sfx_impl(SfxRemoveRequest())
        assert res_no_scene["ok"] is False and "Nenhuma cena ativa" in res_no_scene["spoken"]

        # Remoção sem match na palavra e remoção real por event_id com ripple reclaim
        state.project = _make_sample_project(wav)
        monkeypatch.setattr(state, "auto_save", lambda *_a, **_kw: None)
        res_none = sos.remove_anchored_sfx_impl(SfxRemoveRequest(word_id="w2"))
        assert res_none["ok"] is False and "Nenhum efeito" in res_none["spoken"]

        res_ok = sos.remove_anchored_sfx_impl(SfxRemoveRequest(event_id="ev1"))
        assert res_ok["ok"] is True and res_ok["removed_count"] == 1
        assert state.project.acts[0].scenes[0].scene_events == []
    finally:
        state.project = orig_proj


def test_script_editing_and_command_diagnostic_routes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    orig_proj = state.project
    try:
        wav = tmp_path / "fala.wav"
        t = np.linspace(0, 0.5, 8000, dtype=np.float32)
        sf.write(wav, np.column_stack([np.sin(2 * np.pi * 220 * t), np.sin(2 * np.pi * 220 * t)]), 16000)
        state.project = _make_sample_project(wav)
        monkeypatch.setattr(state, "auto_save", lambda *_a, **_kw: None)

        # Seleção invertida (start > end), só start, só end, nenhum e clear
        r1 = ser.set_script_selection(ScriptSelectionRequest(start_ms=500, end_ms=100))
        assert r1["selection_start_ms"] == 100 and r1["selection_end_ms"] == 500
        r_clr = ser.set_script_selection(ScriptSelectionRequest(clear=True))
        assert r_clr["selection_start_ms"] is None
        r_start = ser.set_script_selection(start_ms=200)
        assert "Início de seleção" in r_start["spoken"]
        state.project.selection_start_ms = None
        r_end = ser.set_script_selection(end_ms=300)
        assert "Fim de seleção" in r_end["spoken"]
        state.project.selection_end_ms = None
        r_none = ser.set_script_selection()
        assert "Nenhum ponto" in r_none["spoken"]

        # Batch cleanup com falha (rollback) e Raio-X sem áudio vs com áudio
        monkeypatch.setattr(state.audio_engine, "batch_cleanup", lambda *_a, **_kw: {"ok": False, "spoken": "Nada para limpar"})
        r_bc = ser.api_batch_cleanup(BatchCleanupRequest(action="trim_silences"))
        assert r_bc["ok"] is False

        r_xray = ser.analyze_script_markers(AnalyzeMarkersRequest(line_id="l1"))
        assert r_xray["ok"] is True
        r_xray_miss = ser.analyze_script_markers(AnalyzeMarkersRequest(line_id="l2"))
        assert r_xray_miss["ok"] is False

        # Delete lines com ID inválido e com ID válido
        r_del_bad = ser.api_delete_script_lines(ScriptDeleteLinesRequest(line_id="nao_existe"))
        assert r_del_bad["ok"] is False
        r_del_ok = ser.api_delete_script_lines(ScriptDeleteLinesRequest(line_id="l2"))
        assert r_del_ok["ok"] is True

        # Command & diagnostic routes
        r_hyg = cdr.api_set_line_hygiene(LineHygieneRequest(line_id="l1", direction=1))
        assert "project" in r_hyg
        r_meta = cdr.api_update_publication_metadata(PublicationMetadataRequest(author="Autor X", album="Série Y"))
        assert r_meta["ok"] is True
        r_cmd = cdr.run_natural_command(CommandRequest(command="/ajuda"))
        assert r_cmd["ok"] is True

        monkeypatch.setattr(state.diag_daemon, "start", lambda **_kw: None)
        monkeypatch.setattr(state.diag_daemon, "stop", lambda: None)
        r_t1 = cdr.toggle_agent_diagnostic(TelemetryToggleRequest(enabled=True, reason="teste"))
        r_t0 = cdr.toggle_agent_diagnostic(TelemetryToggleRequest(enabled=False, reason="teste"))
        assert "ativado" in r_t1["spoken"] and "desativado" in r_t0["spoken"]

        r_bug = cdr.flag_user_bug(BugFlagRequest(note="Bug de teste", active_panel="SCRIPT"))
        assert r_bug["ok"] is True
        assert "events" in cdr.get_agent_diagnostic_timeline(last_n=5)
        assert "project" in cdr.get_agent_diagnostic_snapshot()
        assert isinstance(cdr.get_agent_diagnostic_summary(), dict)
    finally:
        state.project = orig_proj


def test_spatial_peaks_service_cache_and_apply_spatial(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    orig_proj = state.project
    try:
        wav = tmp_path / "peak.wav"
        t = np.linspace(0, 0.2, 3200, dtype=np.float32)
        sf.write(wav, np.column_stack([0.5 * np.sin(2 * np.pi * 100 * t), 0.5 * np.sin(2 * np.pi * 100 * t)]), 16000)
        state.project = _make_sample_project(wav)
        monkeypatch.setattr(state, "auto_save", lambda *_a, **_kw: None)
        sps.clear_peaks_cache()

        # Fala inexistente e fala sem áudio
        assert sps.get_line_peaks_impl("inexistente")["ok"] is False
        assert sps.get_line_peaks_impl("l2")["ok"] is False

        # Fala com áudio popula cache e segundo hit usa cache
        p1 = sps.get_line_peaks_impl("l1", buckets=60)
        p2 = sps.get_line_peaks_impl("l1", buckets=60)
        assert p1["ok"] is True and len(p1["peaks"]) == 60
        assert p2["peaks"] == p1["peaks"]

        # Aplicar pintura acústica empilhada e limpar pintura acústica
        non_center = next(p for p in SpatialPreset if p != SpatialPreset.CENTER_CLOSE)
        r_sp = sps.apply_spatial_impl(SpatialUpdateRequest(line_id="l1", preset=non_center, stack=True))
        assert r_sp["ok"] is True
        r_clr = sps.apply_spatial_impl(SpatialUpdateRequest(line_id="l1", preset=SpatialPreset.CENTER_CLOSE, clear=True))
        assert r_clr["ok"] is True
    finally:
        sps.clear_peaks_cache()
        state.project = orig_proj


def test_vst_core_routes_reorder_reset_and_probes(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.routes import vst_core_routes as vcr
    from backend.routes.schemas_elevenlabs_vst import (
        VstProbeCompressionRequest,
        VstProbeEqSoloRequest,
        VstReorderPluginRequest,
        VstResetParamRequest,
    )

    orig_proj = state.project
    try:
        state.project = _make_sample_project()
        monkeypatch.setattr(state, "auto_save", lambda *_a, **_kw: None)
        monkeypatch.setattr(state.audio_engine, "_play_buffer_nonblocking", lambda *_a, **_kw: None)

        # Cadeia vazia
        assert vcr.reorder_plugin_in_layer(VstReorderPluginRequest(layer=StemLayer.VOICES, instance_id="x", direction=1))["ok"] is False
        assert vcr.reset_plugin_param(VstResetParamRequest(layer=StemLayer.VOICES, instance_id="x", reset_all=True))["ok"] is False

        # Adiciona 2 plugins na camada VOICES
        p1 = state.audio_engine.vst_host.create_plugin_instance("echosphere_eq3")
        p2 = state.audio_engine.vst_host.create_plugin_instance("echosphere_comp")
        chain = state.project.stems[StemLayer.VOICES].fx_chain
        chain[:] = [p1, p2]

        # Reorder plugin ausente, fora dos limites e válido
        assert vcr.reorder_plugin_in_layer(VstReorderPluginRequest(layer=StemLayer.VOICES, instance_id="inexistente", direction=1))["ok"] is False
        assert vcr.reorder_plugin_in_layer(VstReorderPluginRequest(layer=StemLayer.VOICES, instance_id=p1.instance_id, direction=-1))["ok"] is False
        r_move = vcr.reorder_plugin_in_layer(VstReorderPluginRequest(layer=StemLayer.VOICES, instance_id=p1.instance_id, direction=1))
        assert r_move["ok"] is True and r_move["new_index"] == 1

        # Reset total e individual
        assert vcr.reset_plugin_param(VstResetParamRequest(layer=StemLayer.VOICES, instance_id="inexistente", reset_all=True))["ok"] is False
        r_rst_all = vcr.reset_plugin_param(VstResetParamRequest(layer=StemLayer.VOICES, instance_id=p2.instance_id, reset_all=True))
        assert r_rst_all["ok"] is True
        if p2.parameters:
            r_rst_one = vcr.reset_plugin_param(VstResetParamRequest(layer=StemLayer.VOICES, instance_id=p2.instance_id, param_id=p2.parameters[0].id, reset_all=False))
            assert r_rst_one["ok"] is True

        # Sonda de compressão e EQ Band Solo (com stem string fallback)
        r_comp = vcr.probe_compression(VstProbeCompressionRequest(stem="VOICES"))
        assert r_comp["ok"] is True and "probe_audio_b64" in r_comp
        r_eq = vcr.probe_eq_solo(VstProbeEqSoloRequest(stem="AMBIENCE", freq_hz=1000.0, q=2.0))
        assert r_eq["ok"] is True and "probe_audio_b64" in r_eq
    finally:
        state.project = orig_proj

