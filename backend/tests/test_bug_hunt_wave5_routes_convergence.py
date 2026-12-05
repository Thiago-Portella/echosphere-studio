# Role: policy
"""Testes TDD da Wave 5 — Convergência de rotas (Bug A: pintor espacial em STEM/BUS/MASTER/EVENT; Bug C: rollback de Undo em exceções)."""

from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pytest

import backend.main as backend_main
from backend.engine.spatial_stack_policy import ACOUSTIC_PAINTER_PLUGIN_ID
from backend.models.project import (
    Act,
    AnchoredEvent,
    DialogueLine,
    PluginInstance,
    ProjectModel,
    Scene,
    SpatialPreset,
    StemBusConfig,
    StemLayer,
    VoiceCastMember,
    VoiceTrack,
    WordToken,
)
from backend.routes.command_diagnostic_routes import (
    api_set_line_hygiene,
    api_update_publication_metadata,
    run_natural_command,
)
from backend.routes.elevenlabs_community_synth_routes import (
    add_community_voice,
    api_append_voice_layer,
    generate_elevenlabs_line,
)
from backend.routes.elevenlabs_voice_routes import (
    save_voice_design,
    update_elevenlabs_cast,
    update_elevenlabs_config,
    update_voice_profile,
)
from backend.routes.project_audio_routes import api_update_autosave_config
from backend.routes.project_storage_routes import api_consolidate_project_media
from backend.routes.schemas_elevenlabs_vst import (
    AddPluginRequest,
    ElevenLabsAppendLayerRequest,
    ElevenLabsCastUpdateRequest,
    ElevenLabsCommunityAddRequest,
    ElevenLabsConfigRequest,
    ElevenLabsGenerateLineRequest,
    ElevenLabsVoiceDesignSaveRequest,
    ElevenLabsVoiceProfileUpdateRequest,
    VstClearChainRequest,
    VstPresetApplyRequest,
    VstRemovePluginRequest,
)
from backend.routes.schemas_project_audio import (
    AutoSaveConfigRequest,
    PublicationMetadataRequest,
)
from backend.routes.schemas_script_tracks import (
    AnalyzeMarkersRequest,
    BatchCleanupRequest,
    CommandRequest,
    LineChorusAlignRequest,
    LineHygieneRequest,
    LineTextUpdateRequest,
    SceneCreateRequest,
    ScriptAdjustTimingRequest,
    ScriptImportRequest,
    ScriptRecordStopRequest,
)
from backend.routes.schemas_sfx import (
    AutomationKeyframeRequest,
    SfxEventUpdateRequest,
    SfxPasteRequest,
)
from backend.routes.scenes_routes import api_create_scene
from backend.routes.script_editing_routes import (
    analyze_script_markers,
    api_batch_cleanup,
    update_script_line,
)
from backend.routes.script_timing_record_routes import (
    adjust_script_timing,
    import_audio_to_script,
    stop_mic_recording,
)
from backend.routes.sfx_clipboard_gen_routes import (
    api_remove_automation_keyframe,
    api_upsert_automation_keyframe,
    paste_sfx_at_cursor,
    update_anchored_sfx_event,
)
from backend.routes.tracks_routes import align_line_chorus
from backend.routes.vst_core_routes import clear_plugin_chain
from backend.routes.vst_plugins_service import (
    add_plugin_to_layer_impl,
    remove_plugin_from_layer_impl,
)
from backend.routes.vst_presets_service import apply_vst_chain_preset_impl


def _painter(inst_id: str) -> PluginInstance:
    return PluginInstance(instance_id=inst_id, plugin_id=ACOUSTIC_PAINTER_PLUGIN_ID, name="Pintura Acústica")


def _build_bug_a_state() -> Tuple[Any, ProjectModel]:
    trk = VoiceTrack(
        id="trk-1",
        speaker="ANA",
        enabled=True,
        spatial_preset=SpatialPreset.CAVE_ECHO.value,
        fx_chain=[_painter("inst-trk-painter")],
        fx_explicitly_set=True,
    )
    ln = DialogueLine(
        id="ln-1",
        speaker="ANA",
        speakers=["ANA"],
        text="Fala com ambiente proprio",
        start_ms=0,
        end_ms=1000,
        audio_path="assets/audio/fake.wav",
        spatial_preset=SpatialPreset.CAVE_ECHO,
        fx_chain=[_painter("inst-line-painter")],
        fx_explicitly_set=True,
        voice_tracks=[trk],
        active_track_id="trk-1",
        words=[WordToken(id="w-1", text="Fala", start_ms=0, end_ms=500)],
    )
    ev = AnchoredEvent(
        id="ev-1",
        name="Porta",
        asset_path="assets/sfx/porta.wav",
        anchor_word_id="w-1",
        layer=StemLayer.SFX,
        fx_chain=[_painter("inst-ev-painter")],
    )
    sc = Scene(id="sc-1", title="Cena 1", environment_preset="Quarto Neutro", lines=[ln], scene_events=[ev])
    proj = ProjectModel(
        id="proj-w5-bug-a",
        title="Wave5 Bug A",
        selected_scene_id="sc-1",
        selected_line_id="ln-1",
        selected_word_id="w-1",
        acts=[Act(id="act-1", title="Ato 1", scenes=[sc])],
        voice_cast={
            "ANA": VoiceCastMember(
                speaker="ANA",
                voice_id="v-ana",
                voice_name="Ana",
                spatial_preset=SpatialPreset.CAVE_ECHO,
                fx_chain=[],
            ),
        },
        master_fx_chain=[_painter("inst-master-painter")],
        stems={
            StemLayer.VOICES: StemBusConfig(
                layer=StemLayer.VOICES,
                name="Vozes",
                fx_chain=[_painter("inst-stem-painter")],
            ),
            StemLayer.SFX: StemBusConfig(
                layer=StemLayer.SFX,
                name="SFX",
                fx_chain=[_painter("inst-bus-painter")],
            ),
        },
    )

    class _FakeEleven:
        def _find_line_and_scene(self, p: ProjectModel, lid: str) -> Tuple[Any, Any]:
            for act in p.acts:
                for scene in act.scenes:
                    for item in scene.lines:
                        if item.id == lid:
                            return scene, item
            return None, None

    st = SimpleNamespace(
        project=proj,
        elevenlabs=_FakeEleven(),
        audio_engine=SimpleNamespace(invalidate_mix_cache=lambda: None),
        telemetry=SimpleNamespace(record_event=lambda ev: None),
        push_undo=lambda label: [],
        auto_save=lambda: None,
    )
    return st, proj


@pytest.mark.parametrize(
    ("target_type", "target_id", "layer", "inst_id"),
    [
        ("STEM", "VOICES", StemLayer.VOICES, "inst-stem-painter"),
        ("BUS", "SFX", StemLayer.SFX, "inst-bus-painter"),
        ("MASTER", None, None, "inst-master-painter"),
        ("EVENT", "ev-1", StemLayer.SFX, "inst-ev-painter"),
    ],
)
@pytest.mark.parametrize("op", ["remove", "clear"])
def test_bug_a_removing_or_clearing_painter_on_non_line_target_preserves_active_line_spatial(
    monkeypatch: pytest.MonkeyPatch,
    target_type: str,
    target_id: Optional[str],
    layer: Optional[StemLayer],
    inst_id: str,
    op: str,
) -> None:
    st, proj = _build_bug_a_state()
    monkeypatch.setattr(backend_main, "state", st)

    if op == "remove":
        res = remove_plugin_from_layer_impl(
            VstRemovePluginRequest(
                target_type=target_type,
                target_id=target_id,
                layer=layer,
                instance_id=inst_id,
            )
        )
    else:
        res = clear_plugin_chain(
            VstClearChainRequest(
                target_type=target_type,
                target_id=target_id,
                layer=layer,
            )
        )

    assert res["ok"] is True
    ln = proj.acts[0].scenes[0].lines[0]
    assert ln.spatial_preset == SpatialPreset.CAVE_ECHO
    assert [p.plugin_id for p in ln.voice_tracks[0].fx_chain] == [ACOUSTIC_PAINTER_PLUGIN_ID]
    assert ln.voice_tracks[0].spatial_preset == SpatialPreset.CAVE_ECHO.value
    assert proj.voice_cast["ANA"].spatial_preset == SpatialPreset.CAVE_ECHO


def test_bug_a_removing_painter_on_line_still_resets_line_spatial(monkeypatch: pytest.MonkeyPatch) -> None:
    st, proj = _build_bug_a_state()
    monkeypatch.setattr(backend_main, "state", st)

    res = remove_plugin_from_layer_impl(
        VstRemovePluginRequest(target_type="LINE", target_id="ln-1", instance_id="inst-line-painter")
    )
    assert res["ok"] is True
    ln = proj.acts[0].scenes[0].lines[0]
    assert ln.spatial_preset == SpatialPreset.CENTER_CLOSE
    assert ln.voice_tracks[0].fx_chain == []
    assert ln.voice_tracks[0].spatial_preset == SpatialPreset.CENTER_CLOSE.value


class _UndoProbeState:
    def __init__(self, tmp_path: Path) -> None:
        self._lock = threading.RLock()
        self.base_dir = tmp_path
        ln = DialogueLine(
            id="ln-1",
            speaker="ANA",
            speakers=["ANA"],
            text="Ola mundo",
            start_ms=0,
            end_ms=1000,
            audio_path="assets/audio/line1.wav",
            words=[WordToken(id="w-1", text="Ola", start_ms=0, end_ms=500)],
        )
        ev = AnchoredEvent(id="ev-1", name="Chuva", asset_path="chuva.wav", anchor_word_id="w-1", layer=StemLayer.AMBIENCE)
        sc = Scene(id="sc-1", title="Cena 1", environment_preset="Quarto Neutro", lines=[ln], scene_events=[ev])
        self.project = ProjectModel(
            id="proj-w5-undo",
            title="Wave5 Undo",
            selected_scene_id="sc-1",
            selected_line_id="ln-1",
            selected_word_id="w-1",
            acts=[Act(id="act-1", title="Ato 1", scenes=[sc])],
        )
        self.undo_stack: List[Dict[str, Any]] = [{"label": "BaseUndo", "snapshot": {}}]
        self.redo_stack: List[Dict[str, Any]] = [{"label": "BaseRedo", "snapshot": {}}]
        self._last_undo_coalesce: Tuple[Optional[str], float] = (None, 0.0)
        self.rollback_calls: List[Tuple[Any, Any]] = []
        self.auto_saves: int = 0
        self.saved_projects: int = 0
        self.telemetry = SimpleNamespace(record_event=lambda ev: None)
        self.sfx_librarian = SimpleNamespace()
        self.whisper = SimpleNamespace()
        self.project_service = SimpleNamespace(
            snapshot_repo=SimpleNamespace(update_latest_undo_label=lambda pid, lbl: None),
            update_autosave_config=self._boom("update_autosave_config"),
        )
        self.cmd_parser = SimpleNamespace(execute=self._boom("cmd_parser.execute"))
        self.audio_engine = SimpleNamespace(
            is_overdub=False,
            update_anchored_event=self._boom("update_anchored_event"),
            adjust_line_dramatic_pause=self._boom("adjust_line_dramatic_pause"),
            stop_recording=self._boom("stop_recording"),
            import_audio_file=self._boom("import_audio_file"),
            batch_cleanup=self._boom("batch_cleanup"),
            align_multi_track_chorus=self._boom("align_multi_track_chorus"),
            find_line_by_id=lambda p, lid: (p.acts[0].scenes[0], p.acts[0].scenes[0].lines[0]),
            _load_wav_cached=lambda path: np.zeros((100, 2), dtype=np.float32),
            dsp=SimpleNamespace(analyze_semantic_xray=self._boom("analyze_semantic_xray")),
            invalidate_mix_cache=lambda: None,
        )
        self.elevenlabs = SimpleNamespace(
            _find_line_and_scene=lambda p, lid: (p.acts[0].scenes[0], p.acts[0].scenes[0].lines[0]),
            update_line_text=self._boom("update_line_text"),
            set_api_key=self._boom("set_api_key"),
            toggle_quality_mode=self._boom("toggle_quality_mode"),
            cycle_speaker_voice=self._boom("cycle_speaker_voice"),
            create_designed_voice=self._boom("create_designed_voice"),
            update_speaker_voice_profile=self._boom("update_speaker_voice_profile"),
            add_community_voice_to_account=self._boom("add_community_voice_to_account"),
            append_voice_layer=self._boom("append_voice_layer"),
            generate_dialogue_line=self._boom("generate_dialogue_line"),
        )

    @staticmethod
    def _boom(tag: str) -> Any:
        def _raiser(*args: Any, **kwargs: Any) -> Any:
            raise RuntimeError(f"boom:{tag}")
        return _raiser

    def push_undo(
        self,
        label: str,
        snapshot_override: Optional[Dict[str, Any]] = None,
        coalesce_key: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        saved = list(self.redo_stack)
        self.undo_stack.append({"label": label, "snapshot": {}})
        self.redo_stack.clear()
        self._last_undo_coalesce = (coalesce_key, 1.0) if coalesce_key else (None, 0.0)
        return saved

    def rollback_last_undo(self, saved_redo: Any = None, expected_label: Any = None) -> bool:
        self.rollback_calls.append((saved_redo, expected_label))
        if not self.undo_stack:
            return False
        if expected_label is not None and self.undo_stack[-1].get("label") != expected_label:
            return False
        self.undo_stack.pop()
        if saved_redo is not None:
            self.redo_stack = list(saved_redo)
        return True

    def auto_save(self) -> None:
        self.auto_saves += 1

    def save_project(self) -> None:
        self.saved_projects += 1


def _assert_undo_rolled_back(probe: _UndoProbeState) -> None:
    assert [e["label"] for e in probe.undo_stack] == ["BaseUndo"]
    assert [e["label"] for e in probe.redo_stack] == ["BaseRedo"]
    assert len(probe.rollback_calls) == 1
    assert probe.auto_saves == 0
    assert probe.saved_projects == 0


def test_bug_c_coalesced_routes_abort_undo_on_exception(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1) update_anchored_sfx_event
    st1 = _UndoProbeState(tmp_path)
    monkeypatch.setattr(backend_main, "state", st1)
    with pytest.raises(RuntimeError, match="boom:update_anchored_event"):
        update_anchored_sfx_event(SfxEventUpdateRequest(event_id="ev-1", delta_gain_db=2.0))
    _assert_undo_rolled_back(st1)

    # 2) adjust_script_timing
    st2 = _UndoProbeState(tmp_path)
    monkeypatch.setattr(backend_main, "state", st2)
    with pytest.raises(RuntimeError, match="boom:adjust_line_dramatic_pause"):
        adjust_script_timing(ScriptAdjustTimingRequest(line_id="ln-1", delta_ms=200))
    _assert_undo_rolled_back(st2)


def test_bug_c_sfx_clipboard_and_automation_routes_rollback_on_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import backend.routes.sfx_clipboard_gen_routes as sfx_mod
    import backend.services.studio_pro_service as pro_mod

    # paste_sfx_at_cursor
    st1 = _UndoProbeState(tmp_path)
    monkeypatch.setattr(backend_main, "state", st1)
    monkeypatch.setattr(sfx_mod, "paste_from_clipboard_payload", _UndoProbeState._boom("paste_sfx"))
    with pytest.raises(RuntimeError, match="boom:paste_sfx"):
        paste_sfx_at_cursor(SfxPasteRequest(clipboard_text="{}"))
    _assert_undo_rolled_back(st1)

    # api_upsert_automation_keyframe
    st2 = _UndoProbeState(tmp_path)
    monkeypatch.setattr(backend_main, "state", st2)
    monkeypatch.setattr(pro_mod, "upsert_event_automation_keyframe", _UndoProbeState._boom("upsert_auto"))
    with pytest.raises(RuntimeError, match="boom:upsert_auto"):
        api_upsert_automation_keyframe(AutomationKeyframeRequest(event_id="ev-1", target_gain_db=-6.0))
    _assert_undo_rolled_back(st2)

    # api_remove_automation_keyframe
    st3 = _UndoProbeState(tmp_path)
    monkeypatch.setattr(backend_main, "state", st3)
    monkeypatch.setattr(pro_mod, "remove_event_automation_keyframe", _UndoProbeState._boom("remove_auto"))
    with pytest.raises(RuntimeError, match="boom:remove_auto"):
        api_remove_automation_keyframe("ev-1", "kf-1")
    _assert_undo_rolled_back(st3)


def test_bug_c_script_timing_record_and_editing_routes_rollback_on_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # stop_mic_recording
    st1 = _UndoProbeState(tmp_path)
    monkeypatch.setattr(backend_main, "state", st1)
    with pytest.raises(RuntimeError, match="boom:stop_recording"):
        stop_mic_recording(ScriptRecordStopRequest(line_id="ln-1"))
    _assert_undo_rolled_back(st1)

    # import_audio_to_script
    st2 = _UndoProbeState(tmp_path)
    monkeypatch.setattr(backend_main, "state", st2)
    with pytest.raises(RuntimeError, match="boom:import_audio_file"):
        import_audio_to_script(ScriptImportRequest(file_path="fake.wav", line_id="ln-1"))
    _assert_undo_rolled_back(st2)

    # api_batch_cleanup
    st3 = _UndoProbeState(tmp_path)
    monkeypatch.setattr(backend_main, "state", st3)
    with pytest.raises(RuntimeError, match="boom:batch_cleanup"):
        api_batch_cleanup(BatchCleanupRequest(line_id="ln-1"))
    _assert_undo_rolled_back(st3)

    # analyze_script_markers
    st4 = _UndoProbeState(tmp_path)
    monkeypatch.setattr(backend_main, "state", st4)
    with pytest.raises(RuntimeError, match="boom:analyze_semantic_xray"):
        analyze_script_markers(AnalyzeMarkersRequest(line_id="ln-1"))
    _assert_undo_rolled_back(st4)

    # update_script_line (erro em update_line_text)
    st5 = _UndoProbeState(tmp_path)
    monkeypatch.setattr(backend_main, "state", st5)
    with pytest.raises(RuntimeError, match="boom:update_line_text"):
        update_script_line(LineTextUpdateRequest(line_id="ln-1", text="Novo texto"))
    _assert_undo_rolled_back(st5)


def test_bug_c_elevenlabs_routes_rollback_on_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cases = [
        ("boom:set_api_key", lambda: update_elevenlabs_config(ElevenLabsConfigRequest(api_key="sk_test"))),
        ("boom:toggle_quality_mode", lambda: update_elevenlabs_config(ElevenLabsConfigRequest(quality_mode="FAST"))),
        ("boom:cycle_speaker_voice", lambda: update_elevenlabs_cast(ElevenLabsCastUpdateRequest(speaker="ANA"))),
        (
            "boom:create_designed_voice",
            lambda: save_voice_design(ElevenLabsVoiceDesignSaveRequest(generated_voice_id="gv-1", voice_name="Voz")),
        ),
        (
            "boom:update_speaker_voice_profile",
            lambda: update_voice_profile(ElevenLabsVoiceProfileUpdateRequest(speaker="ANA", profile={"age": "adult"})),
        ),
        (
            "boom:add_community_voice_to_account",
            lambda: add_community_voice(
                ElevenLabsCommunityAddRequest(public_owner_id="own-1", voice_id="v-1", new_name="Comunidade")
            ),
        ),
        (
            "boom:append_voice_layer",
            lambda: api_append_voice_layer(
                ElevenLabsAppendLayerRequest(line_id="ln-1", voice_id="v-2", voice_name="Camada")
            ),
        ),
        (
            "boom:generate_dialogue_line",
            lambda: generate_elevenlabs_line(ElevenLabsGenerateLineRequest(line_id="ln-1")),
        ),
    ]
    for pattern, call_fn in cases:
        st = _UndoProbeState(tmp_path)
        monkeypatch.setattr(backend_main, "state", st)
        with pytest.raises(RuntimeError, match=pattern):
            call_fn()
        _assert_undo_rolled_back(st)


def test_bug_c_storage_tracks_command_and_audio_routes_rollback_on_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import backend.services.media_consolidator as mc_mod
    import backend.services.studio_pro_service as pro_mod

    # api_consolidate_project_media
    st1 = _UndoProbeState(tmp_path)
    monkeypatch.setattr(backend_main, "state", st1)
    monkeypatch.setattr(
        mc_mod.MediaConsolidator,
        "consolidate_project_media",
        _UndoProbeState._boom("consolidate_project_media"),
    )
    with pytest.raises(RuntimeError, match="boom:consolidate_project_media"):
        api_consolidate_project_media()
    _assert_undo_rolled_back(st1)

    # align_line_chorus
    st2 = _UndoProbeState(tmp_path)
    monkeypatch.setattr(backend_main, "state", st2)
    with pytest.raises(RuntimeError, match="boom:align_multi_track_chorus"):
        align_line_chorus(LineChorusAlignRequest(line_id="ln-1"))
    _assert_undo_rolled_back(st2)

    # api_set_line_hygiene
    st3 = _UndoProbeState(tmp_path)
    monkeypatch.setattr(backend_main, "state", st3)
    monkeypatch.setattr(pro_mod, "cycle_or_set_line_hygiene", _UndoProbeState._boom("hygiene"))
    with pytest.raises(RuntimeError, match="boom:hygiene"):
        api_set_line_hygiene(LineHygieneRequest(line_id="ln-1"))
    _assert_undo_rolled_back(st3)

    # api_update_publication_metadata
    st4 = _UndoProbeState(tmp_path)
    monkeypatch.setattr(backend_main, "state", st4)
    monkeypatch.setattr(pro_mod, "update_publication_metadata", _UndoProbeState._boom("pub_meta"))
    with pytest.raises(RuntimeError, match="boom:pub_meta"):
        api_update_publication_metadata(PublicationMetadataRequest(title="Novo"))
    _assert_undo_rolled_back(st4)

    # run_natural_command
    st5 = _UndoProbeState(tmp_path)
    monkeypatch.setattr(backend_main, "state", st5)
    with pytest.raises(RuntimeError, match="boom:cmd_parser.execute"):
        run_natural_command(CommandRequest(command="/pausa +200ms"))
    _assert_undo_rolled_back(st5)

    # api_update_autosave_config
    st6 = _UndoProbeState(tmp_path)
    monkeypatch.setattr(backend_main, "state", st6)
    with pytest.raises(RuntimeError, match="boom:update_autosave_config"):
        api_update_autosave_config(AutoSaveConfigRequest(enabled=True, interval_sec=30))
    _assert_undo_rolled_back(st6)


def _assert_undo_untouched(probe: _UndoProbeState) -> None:
    assert [e["label"] for e in probe.undo_stack] == ["BaseUndo"]
    assert [e["label"] for e in probe.redo_stack] == ["BaseRedo"]
    assert probe.auto_saves == 0
    assert probe.saved_projects == 0


def test_convergence_add_plugin_no_undo_pollution_on_create_or_resolve_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import backend.routes.vst_plugins_service as vst_plug_mod

    # 1) Exceção em create_plugin_instance não deve tocar undo_stack/redo_stack
    st1 = _UndoProbeState(tmp_path)
    st1.audio_engine.vst_host = SimpleNamespace(create_plugin_instance=_UndoProbeState._boom("create_plugin_instance"))
    monkeypatch.setattr(backend_main, "state", st1)
    with pytest.raises(RuntimeError, match="boom:create_plugin_instance"):
        add_plugin_to_layer_impl(AddPluginRequest(plugin_id="fake.plug", target_type="LINE", target_id="ln-1"))
    _assert_undo_untouched(st1)

    # 2) Exceção em resolve_target_fx_chain não deve tocar undo_stack/redo_stack
    st2 = _UndoProbeState(tmp_path)
    st2.audio_engine.vst_host = SimpleNamespace(
        create_plugin_instance=lambda pid: PluginInstance(instance_id="inst-ok", plugin_id=pid, name="OK")
    )
    monkeypatch.setattr(backend_main, "state", st2)
    monkeypatch.setattr(vst_plug_mod, "resolve_target_fx_chain", _UndoProbeState._boom("resolve_target_fx_chain"))
    with pytest.raises(RuntimeError, match="boom:resolve_target_fx_chain"):
        add_plugin_to_layer_impl(AddPluginRequest(plugin_id="fake.plug", target_type="LINE", target_id="ln-1"))
    _assert_undo_untouched(st2)


def test_convergence_apply_vst_preset_no_undo_pollution_on_plugin_or_override_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import backend.routes.vst_presets_service as vst_pre_mod
    from backend.models.project import PluginParameter

    # 1) Exceção em create_plugin_instance dentro do loop do preset
    st1 = _UndoProbeState(tmp_path)
    st1.audio_engine.vst_host = SimpleNamespace(create_plugin_instance=_UndoProbeState._boom("preset_create_plugin"))
    monkeypatch.setattr(backend_main, "state", st1)
    monkeypatch.setattr(
        vst_pre_mod,
        "load_all_fx_presets",
        lambda: [{"id": "user.bad1", "name": "Bad1", "plugins": [{"plugin_id": "p.bad"}]}],
    )
    with pytest.raises(RuntimeError, match="boom:preset_create_plugin"):
        apply_vst_chain_preset_impl(VstPresetApplyRequest(preset_id="user.bad1", target_type="LINE", target_id="ln-1"))
    _assert_undo_untouched(st1)

    # 2) Exceção em conversão float(param_overrides[param.id])
    st2 = _UndoProbeState(tmp_path)
    st2.audio_engine.vst_host = SimpleNamespace(
        create_plugin_instance=lambda pid: PluginInstance(
            instance_id="inst-p",
            plugin_id=pid,
            name="P",
            parameters=[PluginParameter(id="gain", name="Ganho", value=0.0, min_value=-12.0, max_value=12.0, unit="dB")],
        )
    )
    monkeypatch.setattr(backend_main, "state", st2)
    monkeypatch.setattr(
        vst_pre_mod,
        "load_all_fx_presets",
        lambda: [{"id": "user.bad2", "name": "Bad2", "plugins": [{"plugin_id": "p.ok", "params": {"gain": "not-a-float"}}]}],
    )
    with pytest.raises(ValueError):
        apply_vst_chain_preset_impl(VstPresetApplyRequest(preset_id="user.bad2", target_type="LINE", target_id="ln-1"))
    _assert_undo_untouched(st2)


def test_convergence_create_scene_no_undo_pollution_on_parse_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    st = _UndoProbeState(tmp_path)
    st.whisper = SimpleNamespace(parse_raw_script_into_lines=_UndoProbeState._boom("parse_raw_script_into_lines"))
    monkeypatch.setattr(backend_main, "state", st)
    with pytest.raises(RuntimeError, match="boom:parse_raw_script_into_lines"):
        api_create_scene(SceneCreateRequest(title="Cena Nova", initial_speaker="ANA", initial_text="Teste"))
    _assert_undo_untouched(st)
