# Role: policy
"""Testes TDD da Wave 4 (Grupo B — Serviços, Comandos, Coro/Timing, Rotas com Rollback e Cache Atômico)."""

from __future__ import annotations

import math
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Tuple

import numpy as np
import pytest
import soundfile as sf

import backend.main as backend_main
from backend.models.project import (
    Act,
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
from backend.routes.elevenlabs_voice_routes import update_elevenlabs_config
from backend.routes.project_audio_routes import configure_split_monitoring
from backend.routes.schemas_elevenlabs_vst import (
    ElevenLabsConfigRequest,
    VstBypassRequest,
    VstClearChainRequest,
    VstRemovePluginRequest,
    VstReorderPluginRequest,
    VstResetParamRequest,
)
from backend.routes.schemas_project_audio import SplitMonitoringRequest
from backend.routes.schemas_script_tracks import LineTrackPanRequest
from backend.routes.schemas_sfx import SfxGenerateRequest
from backend.routes.sfx_clipboard_gen_routes import generate_sfx_endpoint
from backend.routes.track_pan_service import apply_pan_to_line_track, set_voice_track_pan_impl
from backend.routes.vst_core_routes import (
    clear_plugin_chain,
    reorder_plugin_in_layer,
    reset_plugin_param,
)
from backend.routes.vst_plugins_service import bypass_plugin_impl, remove_plugin_from_layer_impl
from backend.services.commands.cut_eq_commands import handle_cut_eq_command
from backend.services.echopack_archive_service import toggle_ab_comparison_impl
from backend.services.elevenlabs.dialogue_gen_prep_service import DialogueGenPrep
from backend.services.elevenlabs.dialogue_gen_synth_service import execute_dialogue_synthesis
from backend.services.workstation_pro_service import (
    adjust_contextual_word_or_line_timing,
    auto_level_project_dialogues,
)


def _tone_stereo(sr: int = 44100, dur_s: float = 0.6, freq: float = 220.0, amp: float = 0.25) -> np.ndarray:
    t = np.linspace(0.0, dur_s, int(sr * dur_s), endpoint=False, dtype=np.float32)
    sig = (amp * np.sin(2.0 * math.pi * freq * t)).astype(np.float32)
    return np.column_stack([sig, sig]).astype(np.float32)


def _make_base_project() -> ProjectModel:
    ln = DialogueLine(
        id="ln-1",
        speaker="ANA",
        speakers=["ANA"],
        text="Ola mundo",
        start_ms=1000,
        end_ms=2000,
        words=[
            WordToken(id="w-1", text="Ola", start_ms=1000, end_ms=1400),
            WordToken(id="w-2", text="mundo", start_ms=1500, end_ms=2000),
        ],
    )
    sc = Scene(id="sc-1", title="Cena 1", environment_preset="Quarto Neutro", lines=[ln])
    return ProjectModel(
        id="proj-w4-t2",
        title="Wave4 Services",
        selected_scene_id="sc-1",
        selected_line_id="ln-1",
        selected_word_id="w-1",
        acts=[Act(id="act-1", title="Ato 1", scenes=[sc])],
        voice_cast={"ANA": VoiceCastMember(speaker="ANA", voice_id="v-ana", voice_name="Ana")},
    )


def test_bug1_cut_command_restores_selection_when_ripple_cut_fails() -> None:
    proj = _make_base_project()
    proj.selection_start_ms = 1111
    proj.selection_end_ms = 1444
    line = proj.acts[0].scenes[0].lines[0]

    class _FailEngine:
        def delete_word_or_selection_with_ripple(self, project: ProjectModel) -> Dict[str, Any]:
            assert project.selection_start_ms == 1500
            assert project.selection_end_ms == 2000
            return {"ok": False, "spoken": "Falha simulada no corte."}

    parser = SimpleNamespace(
        audio_engine=_FailEngine(),
        _resolve_context=lambda p: (p.acts[0].scenes[0], line, line.words[0]),
    )
    res = handle_cut_eq_command(parser, "/cortar 500ms", "cortar 500ms", proj)
    assert res is not None and res["ok"] is False
    assert proj.selection_start_ms == 1111
    assert proj.selection_end_ms == 1444

    class _RaiseEngine:
        def delete_word_or_selection_with_ripple(self, project: ProjectModel) -> Dict[str, Any]:
            raise RuntimeError("Erro inesperado no corte")

    parser_raise = SimpleNamespace(
        audio_engine=_RaiseEngine(),
        _resolve_context=lambda p: (p.acts[0].scenes[0], line, line.words[0]),
    )
    with pytest.raises(RuntimeError, match="Erro inesperado no corte"):
        handle_cut_eq_command(parser_raise, "/cortar 500ms", "cortar 500ms", proj)
    assert proj.selection_start_ms == 1111
    assert proj.selection_end_ms == 1444


def test_bug2a_auto_level_chorus_preserves_relative_balance_without_overwriting_line_gain() -> None:
    trk_a = VoiceTrack(id="t-a", speaker="ANA", gain_db=-4.0, enabled=True, spatial_explicitly_set=False)
    trk_b = VoiceTrack(id="t-b", speaker="BRUNO", gain_db=2.0, enabled=True, spatial_explicitly_set=False)
    trk_off = VoiceTrack(id="t-off", speaker="CARLOS", gain_db=-10.0, enabled=False, spatial_explicitly_set=False)
    chorus_line = DialogueLine(
        id="ln-chorus",
        speaker="ANA, BRUNO",
        speakers=["ANA", "BRUNO"],
        text="Vamos juntos agora!",
        start_ms=0,
        end_ms=1000,
        gain_db=1.5,
        voice_tracks=[trk_a, trk_b, trk_off],
        active_track_id="t-a",
    )
    sc = Scene(id="sc-1", title="Cena Coro", environment_preset="Quarto Neutro", lines=[chorus_line])
    proj = ProjectModel(
        id="proj-chorus-al",
        title="Coro AutoLevel",
        selected_scene_id="sc-1",
        acts=[Act(id="act-1", title="Ato 1", scenes=[sc])],
    )

    class _FakeAudioEngine:
        def __init__(self) -> None:
            self.invalidated = False
            self.dsp = SimpleNamespace(measure_mix_health=lambda s, bg: {"integrated_lufs": -24.0})

        def precompose_line_monitoring_buffer(self, p: ProjectModel, ln: DialogueLine) -> np.ndarray:
            return _tone_stereo(dur_s=0.2, amp=0.1)

        def invalidate_mix_cache(self) -> None:
            self.invalidated = True

    eng = _FakeAudioEngine()
    res = auto_level_project_dialogues(proj, eng, scope="SCENE", target_lufs=-18.0)
    assert res["ok"] is True and res["adjusted_count"] == 1
    assert chorus_line.gain_db == pytest.approx(1.5)
    assert trk_a.spatial_explicitly_set is True
    assert trk_b.spatial_explicitly_set is True
    assert trk_off.spatial_explicitly_set is False
    assert trk_off.gain_db == pytest.approx(-10.0)
    # Diferença relativa de 6.0 dB entre trk_b e trk_a deve ser preservada após delta de +6.0 dB.
    assert trk_a.gain_db == pytest.approx(2.0, abs=0.05)
    assert trk_b.gain_db == pytest.approx(8.0, abs=0.05)
    assert (trk_b.gain_db - trk_a.gain_db) == pytest.approx(6.0, abs=0.05)


def test_bug2b_adjust_word_timing_shifts_subsequent_lines_by_real_end_delta(tmp_path: Path) -> None:
    sr = 44100
    wav_path = tmp_path / "line1.wav"
    # Áudio real tem 1000ms, mas ln1.end_ms está defasado em 1800ms (start_ms=1000 -> old_end_ms=1800).
    sig = _tone_stereo(sr=sr, dur_s=1.0, freq=220.0, amp=0.2)
    sf.write(str(wav_path), sig, sr)

    ln1 = DialogueLine(
        id="ln-1",
        speaker="ANA",
        text="Ola mundo",
        start_ms=1000,
        end_ms=1800,
        audio_path=str(wav_path),
        words=[
            WordToken(id="w-1", text="Ola", start_ms=1000, end_ms=1300),
            WordToken(id="w-2", text="mundo", start_ms=1450, end_ms=1800),
        ],
    )
    ln2 = DialogueLine(
        id="ln-2",
        speaker="BRUNO",
        text="Depois",
        start_ms=1900,
        end_ms=2500,
        words=[WordToken(id="w-3", text="Depois", start_ms=1900, end_ms=2500)],
    )
    sc = Scene(id="sc-1", title="Cena Timing", environment_preset="Quarto Neutro", lines=[ln1, ln2])
    proj = ProjectModel(id="proj-timing", title="Timing", acts=[Act(id="act-1", title="Ato 1", scenes=[sc])])

    class _TimingEngine:
        def __init__(self) -> None:
            self.sr = sr
            self.base_dir = tmp_path
            self._wav_ram_cache: Dict[str, np.ndarray] = {}

        def find_line_by_id(self, p: ProjectModel, lid: str) -> Tuple[Any, Any]:
            for act in p.acts:
                for scene in act.scenes:
                    for item in scene.lines:
                        if item.id == lid:
                            return scene, item
            return None, None

        def _load_wav_cached(self, path: str) -> np.ndarray:
            data, _ = sf.read(path, dtype="float32", always_2d=True)
            return data

        def invalidate_mix_cache(self) -> None:
            return None

        def _play_buffer_nonblocking(self, *args: Any, **kwargs: Any) -> None:
            return None

    old_end = ln1.end_ms
    orig_ln2_start = ln2.start_ms
    eng = _TimingEngine()
    res = adjust_contextual_word_or_line_timing(proj, eng, line_id="ln-1", word_id="w-2", delta_ms=200, auto_preview=False)
    assert res["ok"] is True
    real_end_delta = ln1.end_ms - old_end
    # Áudio tinha 1000ms + 200ms = 1200ms -> ln1.end_ms = 2200 -> delta real = +400ms (não +200ms).
    assert real_end_delta >= 390
    assert ln2.start_ms == orig_ln2_start + real_end_delta
    assert ln2.start_ms >= ln1.end_ms


def test_bug3_toggle_ab_comparison_rolls_back_undo_when_apply_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    proj = _make_base_project()
    # Injeta slot B corrompido (PluginInstance inválido) para forçar exceção dentro de _apply.
    proj.settings.ab_slots = {
        "MIXER": {
            "active": "A",
            "A": None,
            "B": {"stems": {}, "master_fx_chain": ["INVALID_PLUGIN_ENTRY"]},
        }
    }

    undo_stack: List[Dict[str, Any]] = [{"label": "Base", "snapshot": {}}]
    redo_stack: List[Dict[str, Any]] = [{"label": "RedoBase", "snapshot": {}}]
    rollback_calls: List[Any] = []

    class _FakeState:
        def __init__(self) -> None:
            self.project = proj
            self.telemetry = None
            self.undo_stack = undo_stack
            self.redo_stack = redo_stack

        def push_undo(self, label: str) -> List[Dict[str, Any]]:
            saved = list(self.redo_stack)
            self.undo_stack.append({"label": label, "snapshot": {}})
            self.redo_stack.clear()
            return saved

        def rollback_last_undo(self, saved_redo: Any = None, expected_label: Any = None) -> bool:
            rollback_calls.append((saved_redo, expected_label))
            self.undo_stack.pop()
            if saved_redo is not None:
                self.redo_stack = list(saved_redo)
            return True

        def auto_save(self) -> None:
            return None

    fake_state = _FakeState()
    monkeypatch.setattr(backend_main, "state", fake_state)
    fake_engine = SimpleNamespace(invalidate_mix_cache=lambda: None)

    with pytest.raises(Exception):
        toggle_ab_comparison_impl(proj, fake_engine, "MIXER", action="TOGGLE")

    assert len(fake_state.undo_stack) == 1
    assert fake_state.undo_stack[0]["label"] == "Base"
    assert len(fake_state.redo_stack) == 1
    assert fake_state.redo_stack[0]["label"] == "RedoBase"
    assert len(rollback_calls) == 1


def test_bug4_update_elevenlabs_config_aborts_and_rolls_back_when_set_api_key_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proj = _make_base_project()
    calls: List[str] = []

    class _FakeElevenLabs:
        def set_api_key(self, key: str, project: ProjectModel, active_panel: str = "SETTINGS") -> Dict[str, Any]:
            calls.append("set_api_key")
            return {"ok": False, "spoken": "Chave inválida."}

        def toggle_quality_mode(self, *args: Any, **kwargs: Any) -> Dict[str, Any]:
            calls.append("toggle_quality_mode")
            return {"ok": True, "spoken": "Modo alterado."}

    undo_stack: List[Dict[str, Any]] = []
    redo_stack: List[Dict[str, Any]] = [{"label": "PrevRedo", "snapshot": {}}]
    saved_flags: List[bool] = []

    class _FakeState:
        def __init__(self) -> None:
            self.project = proj
            self.elevenlabs = _FakeElevenLabs()
            self.undo_stack = undo_stack
            self.redo_stack = redo_stack

        def push_undo(self, label: str) -> List[Dict[str, Any]]:
            saved = list(self.redo_stack)
            self.undo_stack.append({"label": label, "snapshot": {}})
            self.redo_stack.clear()
            return saved

        def rollback_last_undo(self, saved_redo: Any = None, expected_label: Any = None) -> bool:
            self.undo_stack.pop()
            if saved_redo is not None:
                self.redo_stack = list(saved_redo)
            return True

        def auto_save(self) -> None:
            saved_flags.append(True)

    fake_state = _FakeState()
    monkeypatch.setattr(backend_main, "state", fake_state)

    req = ElevenLabsConfigRequest(api_key="bad-key", quality_mode="MASTER_V3", active_panel="SETTINGS")
    res = update_elevenlabs_config(req)

    assert res["ok"] is False
    assert calls == ["set_api_key"]
    assert len(fake_state.undo_stack) == 0
    assert len(fake_state.redo_stack) == 1
    assert saved_flags == []


def test_bug5_configure_split_monitoring_pushes_undo_and_rolls_back_on_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proj = _make_base_project()
    proj.settings.split_monitoring_enabled = False

    class _FakeAudioEngine:
        def __init__(self, should_fail: bool = False) -> None:
            self.should_fail = should_fail

        def set_split_monitoring(self, enabled: bool, main_device_id: Any = None, monitor_device_id: Any = None) -> Dict[str, Any]:
            if self.should_fail:
                raise RuntimeError("Dispositivo monitor indisponível")
            return {"status": "ok", "split_monitoring_enabled": enabled}

    class _FakeState:
        def __init__(self, should_fail: bool = False) -> None:
            self.project = proj
            self.audio_engine = _FakeAudioEngine(should_fail=should_fail)
            self.telemetry = SimpleNamespace(record_event=lambda ev: None)
            self.undo_stack: List[Dict[str, Any]] = []
            self.redo_stack: List[Dict[str, Any]] = [{"label": "R1", "snapshot": {}}]
            self.auto_saved = 0

        def push_undo(self, label: str) -> List[Dict[str, Any]]:
            saved = list(self.redo_stack)
            self.undo_stack.append({"label": label, "snapshot": self.project.model_dump()})
            self.redo_stack.clear()
            return saved

        def rollback_last_undo(self, saved_redo: Any = None, expected_label: Any = None) -> bool:
            self.undo_stack.pop()
            if saved_redo is not None:
                self.redo_stack = list(saved_redo)
            return True

        def auto_save(self) -> None:
            self.auto_saved += 1

    # Caso 1: sucesso deve empurrar Undo ANTES da mutação (snapshot guarda False).
    ok_state = _FakeState(should_fail=False)
    monkeypatch.setattr(backend_main, "state", ok_state)
    res = configure_split_monitoring(SplitMonitoringRequest(enabled=True, main_device_id=0, monitor_device_id=1))
    assert res["status"] == "ok"
    assert proj.settings.split_monitoring_enabled is True
    assert len(ok_state.undo_stack) == 1
    assert ok_state.undo_stack[0]["snapshot"]["settings"]["split_monitoring_enabled"] is False
    assert ok_state.auto_saved == 1

    # Caso 2: falha deve reverter o flag e fazer rollback do Undo sem auto_save.
    proj.settings.split_monitoring_enabled = False
    fail_state = _FakeState(should_fail=True)
    monkeypatch.setattr(backend_main, "state", fail_state)
    with pytest.raises(RuntimeError, match="Dispositivo monitor indisponível"):
        configure_split_monitoring(SplitMonitoringRequest(enabled=True, main_device_id=0, monitor_device_id=99))
    assert proj.settings.split_monitoring_enabled is False
    assert len(fail_state.undo_stack) == 0
    assert len(fail_state.redo_stack) == 1
    assert fail_state.auto_saved == 0


def test_bug6_dialogue_synth_speed_override_is_atomic_and_leaves_no_partial_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj = _make_base_project()
    scene = proj.acts[0].scenes[0]
    line = scene.lines[0]
    cast = proj.voice_cast["ANA"]
    cache_dir = tmp_path / "elevenlabs_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    wav_final = cache_dir / "hash_speed_atomic.wav"

    prep = DialogueGenPrep(
        scene=scene,
        line=line,
        target_spk="ANA",
        norm_speaker="ANA",
        cast=cast,
        model_id="eleven_flash_v2_5",
        credit_mult=0.5,
        stability=0.5,
        style=0.35,
        similarity=0.75,
        synth_text="Ola mundo",
        previous_text=None,
        next_text=None,
        take_seed=0,
        spd_ov=1.35,
        cache_hash="hash_speed_atomic",
        cache_key="hash_speed_atomic",
        wav_cache_path=wav_final,
        cache_hit=False,
        word_timings_rel_ms=[("Ola", 0, 400), ("mundo", 450, 900)],
        audio_duration_ms=900,
    )

    written_targets: List[Path] = []
    meta_saved: List[str] = []

    class _FakeSvc:
        def __init__(self) -> None:
            self._api_key = "sk_fake_test_key"
            self.cache_dir = cache_dir
            self._session_api_calls = 0
            self._session_credits_used = 0.0
            self.telemetry = SimpleNamespace(record_event=lambda ev: None)

        def _is_test_runtime(self) -> bool:
            return True

        def _call_elevenlabs_with_timestamps(self, **kwargs: Any) -> Tuple[bool, int, List[Tuple[str, int, int]], str]:
            out_p = Path(kwargs["out_wav_path"])
            written_targets.append(out_p)
            sf.write(str(out_p), _tone_stereo(sr=22050, dur_s=0.4, amp=0.2), 22050)
            return True, 400, [("Ola", 0, 180), ("mundo", 200, 400)], ""

        def _save_cache_meta_by_key(self, key: str, meta: Dict[str, Any]) -> None:
            meta_saved.append(key)

    # Caso 1: se apply_surgical_sfx_transform falhar, wav_final NÃO deve existir nem sobrar temporários.
    import backend.engine.sfx_surgical_dsp_policy as dsp_pol

    def _boom(*args: Any, **kwargs: Any) -> np.ndarray:
        raise RuntimeError("Falha simulada no speed override")

    monkeypatch.setattr(dsp_pol, "apply_surgical_sfx_transform", _boom)
    svc_fail = _FakeSvc()
    with pytest.raises(RuntimeError, match="Falha simulada no speed override"):
        execute_dialogue_synthesis(svc_fail, prep, force_new_take=False, active_panel="SCRIPT")

    assert not wav_final.exists()
    assert list(cache_dir.glob("*.tmp*")) == []
    assert meta_saved == []
    assert written_targets and written_targets[0] != wav_final

    # Caso 2: quando sucede, publica wav_final atomicamente com duração ajustada e sem temporários sobrando.
    monkeypatch.undo()
    written_targets.clear()
    svc_ok = _FakeSvc()
    synth_res, err = execute_dialogue_synthesis(svc_ok, prep, force_new_take=False, active_panel="SCRIPT")
    assert err is None and synth_res is not None
    assert wav_final.exists()
    assert list(cache_dir.glob("*.tmp*")) == []
    assert synth_res.wav_cache_path == wav_final
    assert meta_saved == ["hash_speed_atomic"]
    assert synth_res.audio_duration_ms < 400


def test_bug2a_auto_level_solo_line_still_updates_line_and_enabled_track() -> None:
    trk = VoiceTrack(id="t-solo", speaker="ANA", gain_db=0.0, enabled=True)
    solo_line = DialogueLine(
        id="ln-solo",
        speaker="ANA",
        speakers=["ANA"],
        text="Fala solo normal",
        start_ms=0,
        end_ms=800,
        gain_db=0.0,
        voice_tracks=[trk],
        active_track_id="t-solo",
    )
    sc = Scene(id="sc-1", title="Cena Solo", environment_preset="Quarto Neutro", lines=[solo_line])
    proj = ProjectModel(
        id="proj-solo-al",
        title="Solo AutoLevel",
        selected_scene_id="sc-1",
        acts=[Act(id="act-1", title="Ato 1", scenes=[sc])],
    )

    class _SoloEng:
        dsp = SimpleNamespace(measure_mix_health=lambda s, bg: {"integrated_lufs": -24.0})

        def precompose_line_monitoring_buffer(self, p: ProjectModel, ln: DialogueLine) -> np.ndarray:
            return _tone_stereo(dur_s=0.2, amp=0.1)

        def invalidate_mix_cache(self) -> None:
            return None

    res = auto_level_project_dialogues(proj, _SoloEng(), scope="SCENE", target_lufs=-18.0)
    assert res["ok"] is True and res["adjusted_count"] == 1
    assert solo_line.gain_db == pytest.approx(6.0, abs=0.05)
    assert trk.gain_db == pytest.approx(6.0, abs=0.05)


def _make_plugin(inst_id: str, plugin_id: str, name: str, param_val: float = 0.7) -> PluginInstance:
    return PluginInstance(
        instance_id=inst_id,
        plugin_id=plugin_id,
        name=name,
        parameters=[
            PluginParameter(
                id="mix",
                name="Mix",
                value=param_val,
                min_value=0.0,
                max_value=1.0,
                unit="%",
            )
        ],
    )


def _build_stem_isolation_state() -> Any:
    line_fx = [_make_plugin("inst-line-orig", "eq_basic", "EQ Fala", 0.3)]
    track_fx = [_make_plugin("inst-trk-orig", "comp_basic", "Comp Faixa", 0.4)]
    cast_fx = [_make_plugin("inst-cast-orig", "reverb_basic", "Reverb Elenco", 0.5)]
    stem_fx = [
        _make_plugin("inst-stem-1", "delay_stem", "Delay Stem", 0.8),
        _make_plugin("inst-stem-2", "lim_stem", "Limiter Stem", 0.9),
    ]
    trk = VoiceTrack(
        id="trk-1",
        speaker="ANA",
        enabled=True,
        fx_chain=track_fx,
        fx_explicitly_set=True,
    )
    ln = DialogueLine(
        id="ln-1",
        speaker="ANA",
        speakers=["ANA"],
        text="Fala protegida",
        start_ms=0,
        end_ms=1000,
        fx_chain=line_fx,
        fx_explicitly_set=True,
        voice_tracks=[trk],
        active_track_id="trk-1",
    )
    sc = Scene(id="sc-1", title="Cena 1", environment_preset="Quarto Neutro", lines=[ln])
    proj = ProjectModel(
        id="proj-stem-iso",
        title="Stem Isolation",
        selected_scene_id="sc-1",
        selected_line_id="ln-1",
        acts=[Act(id="act-1", title="Ato 1", scenes=[sc])],
        voice_cast={
            "ANA": VoiceCastMember(speaker="ANA", voice_id="v-ana", voice_name="Ana", fx_chain=cast_fx),
        },
        stems={
            StemLayer.VOICES: StemBusConfig(layer=StemLayer.VOICES, name="Vozes", fx_chain=stem_fx),
        },
    )

    class _FakeVstHost:
        def create_plugin_instance(self, plugin_id: str) -> PluginInstance:
            return _make_plugin("inst-default", plugin_id, "Default", 0.25)

    class _FakeEleven:
        def _find_line_and_scene(self, p: ProjectModel, lid: str) -> Tuple[Any, Any]:
            for act in p.acts:
                for scene in act.scenes:
                    for item in scene.lines:
                        if item.id == lid:
                            return scene, item
            return None, None

    return SimpleNamespace(
        project=proj,
        elevenlabs=_FakeEleven(),
        audio_engine=SimpleNamespace(vst_host=_FakeVstHost(), invalidate_mix_cache=lambda: None),
        telemetry=SimpleNamespace(record_event=lambda ev: None),
        push_undo=lambda label: [],
        auto_save=lambda: None,
    )


def test_conv_bug1_vst_stem_operations_do_not_overwrite_line_track_or_cast_fx(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _assert_voice_chains_intact(proj: ProjectModel) -> None:
        ln = proj.acts[0].scenes[0].lines[0]
        assert [p.instance_id for p in ln.fx_chain] == ["inst-line-orig"]
        assert [p.instance_id for p in ln.voice_tracks[0].fx_chain] == ["inst-trk-orig"]
        assert [p.instance_id for p in proj.voice_cast["ANA"].fx_chain] == ["inst-cast-orig"]

    # 1) bypass_plugin_impl com target_type="STEM"
    st_bypass = _build_stem_isolation_state()
    monkeypatch.setattr(backend_main, "state", st_bypass)
    res_bp = bypass_plugin_impl(
        VstBypassRequest(
            layer=StemLayer.VOICES,
            target_type="STEM",
            target_id="VOICES",
            instance_id="inst-stem-1",
            bypassed=True,
        )
    )
    assert res_bp["ok"] is True
    assert st_bypass.project.stems[StemLayer.VOICES].fx_chain[0].bypassed is True
    _assert_voice_chains_intact(st_bypass.project)

    # 2) reorder_plugin_in_layer com target_type="STEM"
    st_reorder = _build_stem_isolation_state()
    monkeypatch.setattr(backend_main, "state", st_reorder)
    res_ro = reorder_plugin_in_layer(
        VstReorderPluginRequest(
            layer=StemLayer.VOICES,
            target_type="STEM",
            target_id="VOICES",
            instance_id="inst-stem-1",
            direction=1,
        )
    )
    assert res_ro["ok"] is True
    assert [p.instance_id for p in st_reorder.project.stems[StemLayer.VOICES].fx_chain] == [
        "inst-stem-2",
        "inst-stem-1",
    ]
    _assert_voice_chains_intact(st_reorder.project)

    # 3) reset_plugin_param com target_type="STEM"
    st_reset = _build_stem_isolation_state()
    monkeypatch.setattr(backend_main, "state", st_reset)
    res_rs = reset_plugin_param(
        VstResetParamRequest(
            layer=StemLayer.VOICES,
            target_type="STEM",
            target_id="VOICES",
            instance_id="inst-stem-1",
            param_id="mix",
        )
    )
    assert res_rs["ok"] is True
    assert st_reset.project.stems[StemLayer.VOICES].fx_chain[0].parameters[0].value == pytest.approx(0.25)
    _assert_voice_chains_intact(st_reset.project)

    # 4) remove_plugin_from_layer_impl com target_type="STEM"
    st_remove = _build_stem_isolation_state()
    monkeypatch.setattr(backend_main, "state", st_remove)
    res_rm = remove_plugin_from_layer_impl(
        VstRemovePluginRequest(
            layer=StemLayer.VOICES,
            target_type="STEM",
            target_id="VOICES",
            instance_id="inst-stem-1",
        )
    )
    assert res_rm["ok"] is True
    assert [p.instance_id for p in st_remove.project.stems[StemLayer.VOICES].fx_chain] == ["inst-stem-2"]
    _assert_voice_chains_intact(st_remove.project)

    # 5) clear_plugin_chain com target_type="STEM"
    st_clear = _build_stem_isolation_state()
    monkeypatch.setattr(backend_main, "state", st_clear)
    res_cl = clear_plugin_chain(
        VstClearChainRequest(
            layer=StemLayer.VOICES,
            target_type="STEM",
            target_id="VOICES",
        )
    )
    assert res_cl["ok"] is True
    assert st_clear.project.stems[StemLayer.VOICES].fx_chain == []
    _assert_voice_chains_intact(st_clear.project)


def test_conv_bug2_chorus_track_pan_and_spread_do_not_contaminate_line_pan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trk_a = VoiceTrack(id="trk-a", speaker="ANA", pan=0.0, enabled=True, spatial_explicitly_set=False)
    trk_b = VoiceTrack(id="trk-b", speaker="BRUNO", pan=0.0, enabled=True, spatial_explicitly_set=False)
    chorus_line = DialogueLine(
        id="ln-chorus",
        speaker="ANA, BRUNO",
        speakers=["ANA", "BRUNO"],
        text="Em uníssono",
        start_ms=0,
        end_ms=1000,
        pan=0.15,
        spatial_explicitly_set=False,
        voice_tracks=[trk_a, trk_b],
        active_track_id="trk-a",
    )
    solo_trk = VoiceTrack(id="trk-solo", speaker="CARLA", pan=0.0, enabled=True, spatial_explicitly_set=False)
    solo_line = DialogueLine(
        id="ln-solo",
        speaker="CARLA",
        speakers=["CARLA"],
        text="Sozinha",
        start_ms=1200,
        end_ms=2000,
        pan=0.0,
        spatial_explicitly_set=False,
        voice_tracks=[solo_trk],
        active_track_id="trk-solo",
    )
    sc = Scene(id="sc-1", title="Cena Pan", environment_preset="Quarto Neutro", lines=[chorus_line, solo_line])
    proj = ProjectModel(
        id="proj-pan-chorus",
        title="Pan Coro",
        selected_scene_id="sc-1",
        acts=[Act(id="act-1", title="Ato 1", scenes=[sc])],
    )

    class _FakeEleven:
        def _find_line_and_scene(self, p: ProjectModel, lid: str) -> Tuple[Any, Any]:
            for act in p.acts:
                for scene in act.scenes:
                    for item in scene.lines:
                        if item.id == lid:
                            return scene, item
            return None, None

    fake_state = SimpleNamespace(
        project=proj,
        elevenlabs=_FakeEleven(),
        audio_engine=SimpleNamespace(
            invalidate_mix_cache=lambda: None,
            is_timeline_playing=lambda: False,
            refresh_active_playback_or_preview=lambda *a, **k: None,
        ),
        telemetry=SimpleNamespace(record_event=lambda ev: None),
        push_undo=lambda label: [],
        auto_save=lambda: None,
    )
    monkeypatch.setattr(backend_main, "state", fake_state)

    # Ajuste direto em faixa do coro NÃO deve contaminar line.pan nem line.spatial_explicitly_set.
    apply_pan_to_line_track(chorus_line, trk_a, -0.65, mark_explicit=True)
    assert trk_a.pan == pytest.approx(-0.65)
    assert trk_a.spatial_explicitly_set is True
    assert chorus_line.pan == pytest.approx(0.15)
    assert chorus_line.spatial_explicitly_set is False

    # Spread mode no coro posiciona faixas (-0.45 / +0.45) sem sobrescrever chorus_line.pan.
    res_spread = set_voice_track_pan_impl(
        LineTrackPanRequest(line_id="ln-chorus", spread_mode="STAGE_45", auto_preview=False)
    )
    assert res_spread["ok"] is True
    assert trk_a.pan == pytest.approx(-0.45)
    assert trk_b.pan == pytest.approx(0.45)
    assert chorus_line.pan == pytest.approx(0.15)
    assert chorus_line.spatial_explicitly_set is False

    # Em fala solo, comportamento original de sincronizar line.pan e spatial_explicitly_set permanece intacto.
    apply_pan_to_line_track(solo_line, solo_trk, 0.55, mark_explicit=True)
    assert solo_trk.pan == pytest.approx(0.55)
    assert solo_line.pan == pytest.approx(0.55)
    assert solo_line.spatial_explicitly_set is True


def test_conv_bug3_generate_sfx_endpoint_rolls_back_undo_when_anchor_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proj = _make_base_project()
    undo_stack: List[Dict[str, Any]] = [{"label": "BaseUndo", "snapshot": {}}]
    redo_stack: List[Dict[str, Any]] = [{"label": "BaseRedo", "snapshot": {}}]
    rollback_calls: List[Tuple[Any, Any]] = []
    auto_saves: List[bool] = []

    class _FakeEleven:
        def generate_sound_effect(self, **kwargs: Any) -> Dict[str, Any]:
            return {
                "ok": True,
                "file_path": "assets/elevenlabs_sfx_cache/trovao.wav",
                "cache_hash": "hash-trovao",
                "asset_meta": {"id": "sfx-trovao", "name": "Trovão", "file_path": "trovao.wav"},
                "spoken": "Efeito gerado.",
            }

    class _FailAnchorEngine:
        def anchor_sfx_to_word(self, *args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("Palavra alvo indisponível para ancoragem")

    class _FakeState:
        def __init__(self) -> None:
            self.project = proj
            self.elevenlabs = _FakeEleven()
            self.sfx_librarian = SimpleNamespace()
            self.audio_engine = _FailAnchorEngine()
            self.telemetry = SimpleNamespace(record_event=lambda ev: None)
            self.undo_stack = undo_stack
            self.redo_stack = redo_stack

        def push_undo(self, label: str) -> List[Dict[str, Any]]:
            saved = list(self.redo_stack)
            self.undo_stack.append({"label": label, "snapshot": {}})
            self.redo_stack.clear()
            return saved

        def rollback_last_undo(self, saved_redo: Any = None, expected_label: Any = None) -> bool:
            rollback_calls.append((saved_redo, expected_label))
            self.undo_stack.pop()
            if saved_redo is not None:
                self.redo_stack = list(saved_redo)
            return True

        def auto_save(self) -> None:
            auto_saves.append(True)

    fake_state = _FakeState()
    monkeypatch.setattr(backend_main, "state", fake_state)

    with pytest.raises(RuntimeError, match="Palavra alvo indisponível"):
        generate_sfx_endpoint(SfxGenerateRequest(prompt="trovão distante", anchor_at_cursor=True))

    assert len(fake_state.undo_stack) == 1
    assert fake_state.undo_stack[0]["label"] == "BaseUndo"
    assert len(fake_state.redo_stack) == 1
    assert fake_state.redo_stack[0]["label"] == "BaseRedo"
    assert len(rollback_calls) == 1
    assert rollback_calls[0][1] == "Ancoragem de efeito gerado 'trovão distante'"
    assert auto_saves == []
