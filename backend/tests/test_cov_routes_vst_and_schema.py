from __future__ import annotations

import base64
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf
from fastapi import HTTPException

from backend import version as version_mod
from backend.engine.spatial_stack_policy import ACOUSTIC_PAINTER_PLUGIN_ID
from backend.models.project import (
    Act,
    AnchoredEvent,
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
from backend.models.schema.dialogue_migration_policy import (
    extract_editor_comments,
    migrate_legacy_voice_track_dict,
    sync_active_track_state,
)
from backend.models.schema.dialogue_track_ops import (
    add_voice_track_to_line,
    remove_voice_track_from_line,
    set_active_track_on_line,
    toggle_track_enabled_on_line,
)
from backend.models.schema.timeline_events import AutomationKeyframe
from backend.routes import app_state as app_state_mod
from backend.routes import live_state as state
from backend.routes.schemas_elevenlabs_vst import (
    AddPluginRequest,
    PluginParamUpdateRequest,
    VstBypassRequest,
    VstPresetApplyRequest,
    VstPresetDeleteRequest,
    VstPresetSaveRequest,
    VstRemovePluginRequest,
)
from backend.routes.schemas_script_tracks import LineTrackGainRequest, ScriptAdjustVolumeRequest
from backend.routes.volume_character_service import (
    adjust_script_volume_impl,
    set_voice_track_gain_impl,
)
from backend.routes.volume_scope_service import MAX_GAIN_DB, MIN_GAIN_DB
from backend.routes.vst_chain_resolver import (
    audio_to_b64_wav,
    resolve_target_fx_chain,
    sync_line_fx_chain_to_selected_lines,
    sync_voice_fx_chain_from_bus,
)
from backend.routes.vst_plugins_service import (
    add_plugin_to_layer_impl,
    bypass_plugin_impl,
    remove_plugin_from_layer_impl,
    update_plugin_param_impl,
)
from backend.routes.vst_presets_service import (
    apply_vst_chain_preset_impl,
    delete_vst_chain_preset_impl,
    get_fx_presets_file,
    load_all_fx_presets,
    save_user_fx_presets,
    save_vst_chain_preset_impl,
)


def _make_sample_project() -> ProjectModel:
    w1 = WordToken(id="l1-w1", text="Ola", start_ms=0, end_ms=400)
    w2 = WordToken(id="l1-w2", text="mundo", start_ms=400, end_ms=900)
    w3 = WordToken(id="l1-w3", text="cruel", start_ms=900, end_ms=1400)
    t1 = VoiceTrack(
        id="trk-1",
        label="Voz Principal (ALICE)",
        speaker="ALICE",
        source_type="elevenlabs",
        enabled=True,
        gain_db=0.0,
        words=[w1, w2, w3],
    )
    l1 = DialogueLine(
        id="line-1",
        speaker="ALICE",
        speakers=["ALICE"],
        text="Ola mundo cruel",
        start_ms=0,
        end_ms=1400,
        words=[w1, w2, w3],
        voice_tracks=[t1],
        active_track_id="trk-1",
    )

    l2 = DialogueLine(
        id="line-2",
        speaker="ALICE",
        speakers=["ALICE"],
        text="Segunda fala",
        start_ms=1500,
        end_ms=2600,
        words=[WordToken(id="l2-w1", text="Segunda", start_ms=1500, end_ms=2000)],
        voice_tracks=[
            VoiceTrack(
                id="trk-2",
                label="Voz Principal (ALICE)",
                speaker="ALICE",
                source_type="elevenlabs",
                enabled=True,
                gain_db=-2.0,
            )
        ],
        active_track_id="trk-2",
    )

    ct1 = VoiceTrack(
        id="trk-c1",
        label="Voz ALICE",
        speaker="ALICE",
        source_type="elevenlabs",
        enabled=True,
        gain_db=1.0,
        pan=-0.4,
    )
    ct2 = VoiceTrack(
        id="trk-c2",
        label="Voz BOB",
        speaker="BOB",
        source_type="elevenlabs",
        enabled=True,
        gain_db=-1.0,
        pan=0.4,
    )
    l3 = DialogueLine(
        id="line-3",
        speaker="ALICE, BOB",
        speakers=["ALICE", "BOB"],
        text="Em coro",
        start_ms=2700,
        end_ms=3900,
        words=[WordToken(id="l3-w1", text="Em", start_ms=2700, end_ms=3200)],
        voice_tracks=[ct1, ct2],
        active_track_id="trk-c1",
        is_multi_track=True,
    )

    ev1 = AnchoredEvent(
        id="ev-1",
        name="Trovao",
        asset_path="assets/sfx/trovao.wav",
        layer=StemLayer.SFX,
        anchor_line_id="line-1",
        anchor_word_id="l1-w1",
        start_ms=0,
        duration_ms=800,
    )
    scene = Scene(id="scene-1", title="Cena 1", lines=[l1, l2, l3], scene_events=[ev1])
    act = Act(id="act-1", title="Ato 1", scenes=[scene])
    return ProjectModel(
        id="proj-test-cov",
        title="Projeto Teste Cobertura",
        selected_act_id="act-1",
        selected_scene_id="scene-1",
        selected_line_id="line-1",
        selected_word_id="l1-w1",
        acts=[act],
        stems={
            StemLayer.VOICES: StemBusConfig(layer=StemLayer.VOICES, name="Vozes"),
            StemLayer.SFX: StemBusConfig(layer=StemLayer.SFX, name="Efeitos"),
        },
        voice_cast={
            "ALICE": VoiceCastMember(speaker="ALICE", voice_id="v-alice", voice_name="Alice"),
            "BOB": VoiceCastMember(speaker="BOB", voice_id="v-bob", voice_name="Bob"),
        },
    )


def _install_sample_project() -> ProjectModel:
    proj = _make_sample_project()
    state.project = proj
    state.undo_stack.clear()
    state.redo_stack.clear()
    return proj


# ---------------------------------------------------------------------------
# backend/version.py
# ---------------------------------------------------------------------------


class TestVersionModule:
    def test_parse_semver_variants(self) -> None:
        assert version_mod.parse_semver("1.18.0") == (1, 18, 0, 0)
        assert version_mod.parse_semver("2.5") == (2, 5, 0, 0)
        assert version_mod.parse_semver("3") == (3, 0, 0, 0)
        assert version_mod.parse_semver("1.2.3.4") == (1, 2, 3, 0)
        assert version_mod.parse_semver("abc") == (0, 0, 0, 0)
        assert version_mod.parse_semver() == version_mod.parse_semver(version_mod.APP_VERSION)

    def test_runtime_mode_dev_and_frozen(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        monkeypatch.delenv("ECHOSPHERE_BASE_DIR", raising=False)
        monkeypatch.setattr(sys, "frozen", False, raising=False)
        assert version_mod.is_frozen_exe() is False
        assert version_mod.get_runtime_mode() == "PYTHON_DEV"
        assert version_mod.get_runtime_mode_label() == "Ambiente de Desenvolvimento Python"
        dev_base = version_mod.resolve_base_dir()
        assert dev_base == Path(version_mod.__file__).resolve().parent.parent
        assert version_mod.resolve_bundle_dir() == dev_base

        # Env override
        env_dir = tmp_path / "custom_base"
        env_dir.mkdir()
        monkeypatch.setenv("ECHOSPHERE_BASE_DIR", str(env_dir))
        assert version_mod.resolve_base_dir() == env_dir.resolve()
        monkeypatch.delenv("ECHOSPHERE_BASE_DIR", raising=False)

        # Frozen exe fora de dist/
        exe_folder = tmp_path / "app_root"
        exe_folder.mkdir()
        fake_exe = exe_folder / "EchosphereStudio.exe"
        fake_exe.write_text("", encoding="utf-8")
        meipass = tmp_path / "meipass"
        meipass.mkdir()
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "executable", str(fake_exe))
        monkeypatch.setattr(sys, "_MEIPASS", str(meipass), raising=False)
        assert version_mod.is_frozen_exe() is True
        assert version_mod.get_runtime_mode() == "EXE_COMPILADO"
        assert version_mod.get_runtime_mode_label() == "Executável Compilado"
        assert version_mod.resolve_base_dir() == exe_folder.resolve()
        assert version_mod.resolve_bundle_dir() == meipass.resolve()

        # Frozen exe dentro de dist/ com pasta projects/ no pai
        dist_parent = tmp_path / "repo_root"
        (dist_parent / "projects").mkdir(parents=True)
        dist_dir = dist_parent / "dist"
        dist_dir.mkdir()
        dist_exe = dist_dir / "EchosphereStudio.exe"
        dist_exe.write_text("", encoding="utf-8")
        monkeypatch.setattr(sys, "executable", str(dist_exe))
        assert version_mod.resolve_base_dir() == dist_parent.resolve()

        info = version_mod.get_version_info()
        assert info["app_name"] == version_mod.APP_NAME
        assert info["version"] == version_mod.APP_VERSION
        assert info["runtime_mode"] == "EXE_COMPILADO"
        assert info["is_frozen_exe"] is True
        assert info["executable_name"] == "EchosphereStudio.exe"
        assert info["base_dir"] == str(dist_parent.resolve())


# ---------------------------------------------------------------------------
# backend/models/schema/project_root.py
# ---------------------------------------------------------------------------


class TestProjectRootSchema:
    def test_scene_strips_bracket_tag_tokens_and_reassigns_anchors(self) -> None:
        w_tag = WordToken(id="w-tag", text="[whispers]", start_ms=0, end_ms=100)
        w_real = WordToken(id="w-real", text="Silencio", start_ms=100, end_ms=500)
        tw_tag = WordToken(id="tw-tag", text="[sigh]", start_ms=0, end_ms=100)
        tw_real = WordToken(id="tw-real", text="Agora", start_ms=100, end_ms=400)
        trk = VoiceTrack(id="t1", speaker="ALICE", words=[tw_tag, tw_real])
        trk2 = VoiceTrack(id="t2", speaker="BOB", words=[WordToken(id="t2-w1", text="Outro", start_ms=0, end_ms=300)])
        line_only_tag = DialogueLine(
            id="ln-only-tag",
            speaker="ALICE",
            text="[laughs]",
            words=[WordToken(id="w-only", text="[laughs]", start_ms=0, end_ms=100)],
        )
        line = DialogueLine(
            id="ln-1",
            speaker="ALICE, BOB",
            speakers=["ALICE", "BOB"],
            text="[whispers] Silencio",
            words=[w_tag, w_real],
            voice_tracks=[trk, trk2],
            active_track_id="t1",
        )
        ev = AnchoredEvent(
            id="ev-a",
            name="Vento",
            asset_path="assets/sfx/vento.wav",
            layer=StemLayer.AMBIENCE,
            anchor_line_id="ln-1",
            anchor_word_id="w-tag",
            end_line_id="ln-only-tag",
            end_anchor_word_id="w-only",
            automation_keyframes=[
                AutomationKeyframe(id="kf-1", anchor_line_id="ln-1", anchor_word_id="tw-tag", param="volume", value=0.5)
            ],
        )
        scene = Scene(id="s1", title="Teste Tags", lines=[line, line_only_tag], scene_events=[ev])

        assert [w.id for w in scene.lines[0].words] == ["w-real"]
        assert [w.id for w in scene.lines[0].voice_tracks[0].words] == ["tw-real"]
        assert scene.lines[1].words == []
        assert scene.scene_events[0].anchor_word_id == "w-real"
        assert scene.scene_events[0].end_anchor_word_id is None
        assert scene.scene_events[0].end_line_id is None
        assert scene.scene_events[0].automation_keyframes[0].anchor_word_id == "tw-real"


# ---------------------------------------------------------------------------
# backend/models/schema/dialogue_migration_policy.py & dialogue_line.py
# ---------------------------------------------------------------------------


class TestDialogueMigrationAndLine:
    def test_extract_editor_comments_strips_comment_words(self) -> None:
        raw = {
            "text": "Boa noite // pausar 2 segundos",
            "editor_notes": [],
            "words": [
                {"id": "w1", "text": "Boa", "start_ms": 0, "end_ms": 200},
                {"id": "w2", "text": "noite", "start_ms": 200, "end_ms": 400},
                {"id": "w3", "text": "//", "start_ms": 400, "end_ms": 500},
                {"id": "w4", "text": "pausar", "start_ms": 500, "end_ms": 700},
            ],
        }
        out = extract_editor_comments(raw)
        assert out["text"] == "Boa noite"
        assert out["editor_notes"] == ["pausar 2 segundos"]
        assert [w["id"] for w in out["words"]] == ["w1", "w2"]
        # Não-dict retorna intacto
        assert extract_editor_comments("texto") == "texto"

    def test_migrate_legacy_voice_track_dict_branches(self) -> None:
        assert migrate_legacy_voice_track_dict("raw") == "raw"

        # Sem voice_tracks, com active_take_id, take_mode SIMULTANEOUS, emotion_cue legado e mic
        data_mic = migrate_legacy_voice_track_dict(
            {
                "id": "ln-legacy",
                "speaker": "ALICE e BOB",
                "text": "Ola",
                "emotion_cue": "SUSSURRANDO",
                "active_take_id": "tk-99",
                "take_mode": "LAYERS",
                "is_recorded": True,
                "gain_db": 6.0,
                "spatial_preset": SpatialPreset.LEFT_CLOSE,
            }
        )
        assert data_mic["active_track_id"] == "tk-99"
        assert data_mic["take_mode_explicit"] == "SIMULTANEOUS"
        assert data_mic["is_multi_track"] is True
        assert data_mic["voice_tracks"][0]["source_type"] == "mic"
        assert data_mic["voice_tracks"][0]["spatial_preset"] == SpatialPreset.LEFT_CLOSE.value
        assert pytest.approx(data_mic["voice_tracks"][0]["volume"], rel=1e-3) == 10.0 ** (6.0 / 20.0)

        # Com voice_tracks pré-existentes sem speaker/audio_path/cache_hash na raiz
        data_existing = migrate_legacy_voice_track_dict(
            {
                "id": "ln-ex",
                "speakers": ["ANA", "CARLOS"],
                "text": "Oi",
                "voice_tracks": [
                    {"id": "t1", "audio_file_path": "a.wav", "cache_hash": "h1"},
                    {"id": "t2", "audio_path": "b.wav"},
                ],
            }
        )
        assert data_existing["speaker"] == "ANA, CARLOS"
        assert data_existing["audio_path"] == "a.wav"
        assert data_existing["cache_hash"] == "h1"
        assert data_existing["voice_tracks"][0]["speaker"] == "ANA"
        assert data_existing["voice_tracks"][1]["speaker"] == "CARLOS"

        # Sem speaker nem speakers -> fallback Locutor
        data_empty = migrate_legacy_voice_track_dict({"id": "ln-empty", "text": "Teste"})
        assert data_empty["speaker"] == "Locutor"
        assert data_empty["speakers"] == ["Locutor"]

    def test_dialogue_line_properties_setattr_and_sync(self) -> None:
        line = DialogueLine(
            id="ln-prop",
            speaker="ALICE",
            text="Texto inicial // nota 1",
            audio_path="root.wav",
            cache_hash="hash-root",
            words=[WordToken(id="w1", text="Texto", start_ms=0, end_ms=300)],
        )
        assert line.editor_notes == ["nota 1"]
        assert line.voice_tracks[0].audio_file_path == "root.wav"
        assert line.voice_tracks[0].cache_hash == "hash-root"
        assert line.active_take_id == line.active_track_id
        line.active_take_id = "custom-id"
        assert line.active_track_id == "custom-id"
        assert line.get_active_track().id == line.voice_tracks[0].id

        # take_mode getter/setter
        assert line.take_mode == "EXCLUSIVE"
        line.take_mode = "SIMULTANEOUS"
        assert line.take_mode == "SIMULTANEOUS"
        assert line.is_multi_track is True
        line.take_mode = "EXCLUSIVE"
        assert line.take_mode == "EXCLUSIVE"
        assert line.is_multi_track is False

        # __setattr__ sincroniza speaker <-> speakers e campos na faixa única
        line.speaker = "MARIA, JOAO"
        assert line.speakers == ["MARIA", "JOAO"]
        line.speakers = ["SOFIA"]
        assert line.speaker == "SOFIA"
        line.audio_path = "novo.wav"
        assert line.voice_tracks[0].audio_file_path == "novo.wav"
        line.cache_hash = "novo-hash"
        assert line.voice_tracks[0].cache_hash == "novo-hash"
        line.words = [WordToken(id="w2", text="Novo", start_ms=0, end_ms=200)]
        assert [w.id for w in line.voice_tracks[0].words] == ["w2"]

        # sync_active_track_state com faixa mic limpa cache_hash e marca is_recorded
        t_mic = VoiceTrack(
            id="t-mic",
            speaker="SOFIA",
            source_type="mic",
            audio_path="mic.wav",
            words=[WordToken(id="wm1", text="Mic", start_ms=0, end_ms=200)],
            enabled=True,
        )
        line_mic = DialogueLine(
            id="ln-mic",
            speaker="SOFIA",
            text="Mic",
            voice_tracks=[t_mic],
            active_track_id="inexistente",
            cache_hash="deve-sumir",
        )
        assert line_mic.active_track_id == "t-mic"
        assert line_mic.audio_path == "mic.wav"
        assert line_mic.cache_hash is None
        assert line_mic.is_recorded is True
        assert line_mic.take_id == "t-mic"

        # get_active_track em lista vazia
        line_mic.voice_tracks = []
        assert line_mic.get_active_track() is None

        # Chamada direta de sync_active_track_state com 2 faixas habilitadas
        stub = SimpleNamespace(
            voice_tracks=[
                VoiceTrack(id="a", enabled=True, audio_file_path="a.wav", cache_hash="ha", words=[]),
                VoiceTrack(id="b", enabled=True, audio_file_path="b.wav", cache_hash="hb", words=[]),
            ],
            active_track_id="a",
            take_mode_explicit=None,
            is_multi_track=False,
            audio_path=None,
            cache_hash=None,
            words=[],
            is_recorded=False,
            take_id=None,
        )
        sync_active_track_state(stub, lambda k, v: setattr(stub, k, v))
        assert stub.is_multi_track is True
        assert stub.audio_path == "a.wav"
        assert stub.cache_hash == "ha"


# ---------------------------------------------------------------------------
# backend/models/schema/dialogue_track_ops.py
# ---------------------------------------------------------------------------


class TestDialogueTrackOps:
    def test_add_update_overdub_remove_activate_toggle_tracks(self) -> None:
        line = DialogueLine(id="ln-ops", speaker="ALICE", text="Teste")
        # Substitui/atualiza faixa existente do mesmo locutor
        updated = add_voice_track_to_line(
            line,
            VoiceTrack(
                id="t-new",
                speaker="ALICE",
                voice_id="v1",
                voice_name="Alice Pro",
                audio_file_path="alice.wav",
                cache_hash="h-alice",
                label="Voz Principal (ALICE)",
                duration_ms=1200,
                gain_db=2.0,
                spatial_explicitly_set=True,
                fx_explicitly_set=True,
                words=[WordToken(id="wa", text="Teste", start_ms=0, end_ms=500)],
            ),
            as_active=True,
            as_layer=False,
        )
        assert len(line.voice_tracks) == 1
        assert updated.voice_name == "Alice Pro"
        assert updated.spatial_explicitly_set is True
        assert updated.fx_explicitly_set is True

        # Adiciona camada (as_layer=True) para novo locutor BOB
        bob_trk = add_voice_track_to_line(
            line,
            VoiceTrack(id="t-bob", speaker="BOB", label="Voz BOB", audio_file_path="bob.wav"),
            as_active=False,
            as_layer=True,
        )
        assert len(line.voice_tracks) == 2
        assert "BOB" in line.speakers
        assert line.is_multi_track is True
        assert bob_trk.enabled is True

        # Adiciona overdub de microfone (mesmo id da faixa existente dispara ramo overdub)
        overdub_trk = add_voice_track_to_line(
            line,
            VoiceTrack(
                id=bob_trk.id,
                speaker="BOB",
                label="Overdub Harmonia",
                source_type="mic",
                audio_file_path="overdub.wav",
            ),
            as_active=True,
            as_layer=True,
        )
        assert overdub_trk.speaker == "Overdub Harmonia"
        assert len(line.voice_tracks) == 3
        assert line.is_recorded is True

        # set_active_track_on_line (inexistente e existente)
        assert set_active_track_on_line(line, "nao-existe") is False
        assert set_active_track_on_line(line, "t-bob") is True
        assert line.active_track_id == "t-bob"
        assert line.last_generated_speaker == "BOB"

        # toggle_track_enabled_on_line
        assert toggle_track_enabled_on_line(line, "nao-existe") is False
        assert toggle_track_enabled_on_line(line, "t-bob", enabled=False) is True
        assert line.active_track_id != "t-bob"
        assert toggle_track_enabled_on_line(line, "t-bob") is True  # alterna para True

        # remove_voice_track_from_line
        assert remove_voice_track_from_line(line, "nao-existe") is False
        cur_active = line.active_track_id
        assert remove_voice_track_from_line(line, cur_active) is True
        assert line.active_track_id != cur_active
        # Remove até restar 1 faixa; não permite remover a última
        while len(line.voice_tracks) > 1:
            assert remove_voice_track_from_line(line, line.voice_tracks[-1].id) is True
        assert remove_voice_track_from_line(line, line.voice_tracks[0].id) is False


# ---------------------------------------------------------------------------
# backend/routes/vst_chain_resolver.py
# ---------------------------------------------------------------------------


class TestVstChainResolver:
    def test_resolve_target_fx_chain_all_targets(self) -> None:
        proj = _install_sample_project()
        inst = state.audio_engine.vst_host.create_plugin_instance("native.vocal_clarity_eq")
        proj.acts[0].scenes[0].lines[0].fx_chain.append(inst)

        # MASTER
        chain, desc = resolve_target_fx_chain("MASTER", None)
        assert chain is proj.master_fx_chain
        assert desc == "MASTER"

        # BUS / STEM existente e criação automática de stem ausente
        chain, desc = resolve_target_fx_chain("BUS", "SFX")
        assert chain is proj.stems[StemLayer.SFX].fx_chain
        assert "SFX" in desc

        chain, desc = resolve_target_fx_chain("STEM", "MUSIC")
        assert StemLayer.MUSIC in proj.stems
        assert chain is proj.stems[StemLayer.MUSIC].fx_chain

        chain, desc = resolve_target_fx_chain("BUS", "INEXISTENTE")
        assert chain is None
        assert "não encontrada" in desc

        # CHARACTER exato, case-insensitive e ausente
        chain, desc = resolve_target_fx_chain("CHARACTER", "ALICE")
        assert chain is proj.voice_cast["ALICE"].fx_chain
        chain, desc = resolve_target_fx_chain("CHARACTER", "bob")
        assert chain is proj.voice_cast["BOB"].fx_chain
        chain, desc = resolve_target_fx_chain("CHARACTER", "FANTASMA")
        assert chain is None

        # LINE encontrada e ausente
        chain, desc = resolve_target_fx_chain("LINE", "line-1")
        assert chain is proj.acts[0].scenes[0].lines[0].fx_chain
        chain, desc = resolve_target_fx_chain("LINE", "line-999")
        assert chain is None

        # TRACK herda cadeia da fala quando fx_explicitly_set=False
        chain, desc = resolve_target_fx_chain("TRACK", "line-1::trk-1")
        assert chain is proj.acts[0].scenes[0].lines[0].voice_tracks[0].fx_chain
        assert len(chain) == 1
        assert proj.acts[0].scenes[0].lines[0].voice_tracks[0].fx_explicitly_set is True
        assert resolve_target_fx_chain("TRACK", "sem-separador")[0] is None
        assert resolve_target_fx_chain("TRACK", "line-999::trk-1")[0] is None
        assert resolve_target_fx_chain("TRACK", "line-1::trk-999")[0] is None

        # EVENT encontrado e ausente
        chain, desc = resolve_target_fx_chain("EVENT", "ev-1")
        assert chain is proj.acts[0].scenes[0].scene_events[0].fx_chain
        assert resolve_target_fx_chain("EVENT", "ev-999")[0] is None

        # UNKNOWN_TARGET e fallback sem target_type
        chain, desc = resolve_target_fx_chain("INVALIDO", None)
        assert chain is None and desc == "UNKNOWN_TARGET"

        chain, desc = resolve_target_fx_chain(None, None, StemLayer.VOICES)
        assert chain is proj.stems[StemLayer.VOICES].fx_chain

        proj.stems.pop(StemLayer.AMBIENCE, None)
        chain, desc = resolve_target_fx_chain(None, None, StemLayer.AMBIENCE)
        assert chain is None

    def test_sync_line_and_voice_fx_chain_and_audio_to_b64_wav(self) -> None:
        proj = _install_sample_project()
        l1 = proj.acts[0].scenes[0].lines[0]
        l2 = proj.acts[0].scenes[0].lines[1]
        l2.spatial_preset = SpatialPreset.LEFT_FAR
        l1.fx_chain = [state.audio_engine.vst_host.create_plugin_instance("native.studio_compressor")]

        assert sync_line_fx_chain_to_selected_lines(None, ["line-2"]) == 0
        assert sync_line_fx_chain_to_selected_lines("nao-existe", ["line-2"]) == 0
        synced = sync_line_fx_chain_to_selected_lines("line-1", ["line-1", "line-2", "inexistente"], reset_explicit_tracks=True)
        assert synced == 1
        assert len(l2.fx_chain) == 1
        assert l2.spatial_preset == SpatialPreset.CENTER_CLOSE
        assert l2.voice_tracks[0].fx_explicitly_set is True

        # sync_voice_fx_chain_from_bus com linha selecionada e sem linha selecionada
        bus_chain = [state.audio_engine.vst_host.create_plugin_instance("native.vocal_clarity_eq")]
        spk = sync_voice_fx_chain_from_bus(bus_chain)
        assert spk == "ALICE"
        assert len(proj.voice_cast["ALICE"].fx_chain) == 1
        assert len(l1.fx_chain) == 1

        proj.selected_line_id = None
        spk2 = sync_voice_fx_chain_from_bus(bus_chain, speaker="bob")
        assert spk2 == "BOB"
        assert len(proj.voice_cast["BOB"].fx_chain) == 1

        # audio_to_b64_wav mono e estéreo
        mono = np.linspace(-1.5, 1.5, 256, dtype=np.float32)
        b64_mono = audio_to_b64_wav(mono, sr=16000)
        data, sr = sf.read(io.BytesIO(base64.b64decode(b64_mono)))
        assert sr == 16000
        assert data.shape == (256, 2)

        stereo = np.zeros((128, 2), dtype=np.float32)
        b64_stereo = audio_to_b64_wav(stereo, sr=44100)
        data2, sr2 = sf.read(io.BytesIO(base64.b64decode(b64_stereo)))
        assert sr2 == 44100
        assert data2.shape == (128, 2)


# ---------------------------------------------------------------------------
# backend/routes/vst_presets_service.py
# ---------------------------------------------------------------------------


class TestVstPresetsService:
    def test_load_save_apply_delete_presets_full_lifecycle(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        proj = _install_sample_project()
        # Testa migração de arquivo legado data/fx_chain_presets.json
        legacy_file = tmp_path / "fx_chain_presets.json"
        legacy_file.write_text(
            json.dumps([{"id": "user.legacy1", "name": "Legado", "plugins": []}]),
            encoding="utf-8",
        )
        monkeypatch.setattr("backend.routes.vst_presets_service.get_fx_presets_file", lambda: legacy_file)
        loaded = load_all_fx_presets()
        assert not legacy_file.exists()
        assert any(p["id"] == "user.legacy1" and p["factory"] is False for p in loaded)

        # Salvar com cadeia vazia e nome vazio
        res_empty = save_vst_chain_preset_impl(VstPresetSaveRequest(name="Vazio", target_type="LINE", target_id="line-1"))
        assert res_empty["ok"] is False

        l1 = proj.acts[0].scenes[0].lines[0]
        l1.fx_chain.append(state.audio_engine.vst_host.create_plugin_instance("native.studio_compressor"))
        res_noname = save_vst_chain_preset_impl(VstPresetSaveRequest(name="   ", target_type="LINE", target_id="line-1"))
        assert res_noname["ok"] is False

        # Salvar preset do usuário com sucesso
        res_save = save_vst_chain_preset_impl(VstPresetSaveRequest(name="Meu Preset", target_type="LINE", target_id="line-1"))
        assert res_save["ok"] is True
        saved_id = res_save["preset"]["id"]

        # Aplicar em camada inválida e preset inexistente
        res_bad_target = apply_vst_chain_preset_impl(
            VstPresetApplyRequest(preset_id=saved_id, target_type="LINE", target_id="line-inexistente")
        )
        assert res_bad_target["ok"] is False
        res_bad_preset = apply_vst_chain_preset_impl(
            VstPresetApplyRequest(preset_id="nao-existe", target_type="LINE", target_id="line-1")
        )
        assert res_bad_preset["ok"] is False

        # Aplicar preset em LINE com replace_existing=False e line_ids
        res_append = apply_vst_chain_preset_impl(
            VstPresetApplyRequest(
                preset_id="factory.voice_cinema_warm",
                target_type="LINE",
                target_id="line-1",
                line_ids=["line-1", "line-2"],
                replace_existing=False,
            )
        )
        assert res_append["ok"] is True
        assert len(l1.fx_chain) == 4
        assert l1.fx_explicitly_set is True

        # Aplicar preset de palco coro (spatial_chorus_stage_45) em LINE limpa pan e fx_chain das faixas
        res_chorus = apply_vst_chain_preset_impl(
            VstPresetApplyRequest(
                preset_id="factory.spatial_chorus_stage_45",
                target_type="LINE",
                target_id="line-3",
                line_ids=["line-3", "line-2"],
                replace_existing=True,
            )
        )
        assert res_chorus["ok"] is True
        l3 = proj.acts[0].scenes[0].lines[2]
        assert all(t.pan == 0.0 and t.fx_chain == [] for t in l3.voice_tracks)

        # Aplicar preset em TRACK
        res_trk = apply_vst_chain_preset_impl(
            VstPresetApplyRequest(
                preset_id="factory.voice_cinema_warm",
                target_type="TRACK",
                target_id="line-1::trk-1",
            )
        )
        assert res_trk["ok"] is True
        assert l1.voice_tracks[0].fx_explicitly_set is True

        # Aplicar preset no barramento VOICES sem target_type (sincroniza personagem)
        res_bus = apply_vst_chain_preset_impl(
            VstPresetApplyRequest(
                preset_id=saved_id,
                layer=StemLayer.VOICES,
                speaker="ALICE",
            )
        )
        assert res_bus["ok"] is True

        # Exclusão: inexistente, fábrica (proibida) e usuário (permitida)
        assert delete_vst_chain_preset_impl(VstPresetDeleteRequest(preset_id="inexistente"))["ok"] is False
        assert delete_vst_chain_preset_impl(VstPresetDeleteRequest(preset_id="factory.voice_cinema_warm"))["ok"] is False
        res_del = delete_vst_chain_preset_impl(VstPresetDeleteRequest(preset_id=saved_id))
        assert res_del["ok"] is True
        assert all(p["id"] != saved_id for p in res_del["presets"])

        # save_user_fx_presets remove arquivo legado se existir
        legacy_file.write_text("[]", encoding="utf-8")
        save_user_fx_presets([])
        assert not legacy_file.exists()

    def test_get_fx_presets_file_points_inside_data(self) -> None:
        path = get_fx_presets_file()
        assert path.name == "fx_chain_presets.json"
        assert path.parent.name == "data"


# ---------------------------------------------------------------------------
# backend/routes/vst_plugins_service.py
# ---------------------------------------------------------------------------


class TestVstPluginsService:
    def test_add_update_bypass_remove_plugins_and_errors(self) -> None:
        proj = _install_sample_project()

        # target_type inválido -> HTTP 400
        with pytest.raises(HTTPException) as exc400:
            add_plugin_to_layer_impl(AddPluginRequest(target_type="INVALIDO", plugin_id="native.studio_compressor"))
        assert exc400.value.status_code == 400

        # target_id inexistente -> HTTP 404 com rollback do undo
        undo_before = len(state.undo_stack)
        with pytest.raises(HTTPException) as exc404:
            add_plugin_to_layer_impl(
                AddPluginRequest(target_type="LINE", target_id="nao-existe", plugin_id="native.studio_compressor")
            )
        assert exc404.value.status_code == 404
        assert len(state.undo_stack) == undo_before

        # Adicionar Acoustic Painter em LINE propagando para line-2
        res_add = add_plugin_to_layer_impl(
            AddPluginRequest(
                target_type="LINE",
                target_id="line-1",
                plugin_id=ACOUSTIC_PAINTER_PLUGIN_ID,
                line_ids=["line-1", "line-2"],
            )
        )
        assert res_add["ok"] is True
        painter_inst_id = res_add["instance_id"]
        l1 = proj.acts[0].scenes[0].lines[0]
        l2 = proj.acts[0].scenes[0].lines[1]
        assert l1.fx_explicitly_set is True
        assert l1.spatial_explicitly_set is True
        assert any(p.plugin_id == ACOUSTIC_PAINTER_PLUGIN_ID for p in l2.fx_chain)

        # Atualizar parâmetro com clamp no limite superior e erro de alvo/parâmetro ausente
        first_param = l1.fx_chain[0].parameters[0]
        res_upd = update_plugin_param_impl(
            PluginParamUpdateRequest(
                target_type="LINE",
                target_id="line-1",
                instance_id=painter_inst_id,
                param_id=first_param.id,
                value=first_param.max_value + 999.0,
                line_ids=["line-1", "line-2"],
            )
        )
        assert res_upd["ok"] is True
        assert first_param.value == first_param.max_value

        assert update_plugin_param_impl(
            PluginParamUpdateRequest(target_type="LINE", target_id="missing", instance_id="x", param_id="y", value=1.0)
        )["ok"] is False
        assert update_plugin_param_impl(
            PluginParamUpdateRequest(target_type="LINE", target_id="line-1", instance_id=painter_inst_id, param_id="nope", value=1.0)
        )["ok"] is False

        # Bypass toggle e erro em cadeia vazia
        res_byp = bypass_plugin_impl(VstBypassRequest(target_type="LINE", target_id="line-1", instance_id=painter_inst_id))
        assert res_byp["ok"] is True
        assert res_byp["bypassed"] is True
        assert bypass_plugin_impl(VstBypassRequest(target_type="EVENT", target_id="ev-1"))["ok"] is False

        # Remover Acoustic Painter redefine spatial_preset para CENTER_CLOSE
        l1.spatial_preset = SpatialPreset.CAVE_ECHO
        res_rem = remove_plugin_from_layer_impl(
            VstRemovePluginRequest(
                target_type="LINE",
                target_id="line-1",
                instance_id=painter_inst_id,
                line_ids=["line-1", "line-2"],
            )
        )
        assert res_rem["ok"] is True
        assert l1.spatial_preset == SpatialPreset.CENTER_CLOSE
        assert remove_plugin_from_layer_impl(VstRemovePluginRequest(target_type="LINE", target_id="line-1", instance_id="x"))["ok"] is False

        # Adicionar plugin no barramento VOICES sem target_type (propaga para personagem/linha/cast novo)
        res_bus = add_plugin_to_layer_impl(
            AddPluginRequest(layer=StemLayer.VOICES, plugin_id="native.vocal_clarity_eq", speaker="NOVO_CHAR")
        )
        assert res_bus["ok"] is True
        assert "NOVO_CHAR" in proj.voice_cast
        assert len(proj.voice_cast["NOVO_CHAR"].fx_chain) == 1

        # Remover Acoustic Painter de CHARACTER e TRACK para cobrir _reset_spatial_when_painter_removed
        proj.voice_cast["BOB"].spatial_preset = SpatialPreset.OUTSIDE_ROOM
        add_bob = add_plugin_to_layer_impl(
            AddPluginRequest(target_type="CHARACTER", target_id="BOB", plugin_id=ACOUSTIC_PAINTER_PLUGIN_ID)
        )
        rem_bob = remove_plugin_from_layer_impl(
            VstRemovePluginRequest(target_type="CHARACTER", target_id="BOB", instance_id=add_bob["instance_id"])
        )
        assert rem_bob["ok"] is True
        assert proj.voice_cast["BOB"].spatial_preset == SpatialPreset.CENTER_CLOSE

        l1.voice_tracks[0].spatial_preset = SpatialPreset.CAVE_ECHO.value
        add_trk = add_plugin_to_layer_impl(
            AddPluginRequest(target_type="TRACK", target_id="line-1::trk-1", plugin_id=ACOUSTIC_PAINTER_PLUGIN_ID)
        )
        rem_trk = remove_plugin_from_layer_impl(
            VstRemovePluginRequest(target_type="TRACK", target_id="line-1::trk-1", instance_id=add_trk["instance_id"])
        )
        assert rem_trk["ok"] is True
        assert l1.voice_tracks[0].spatial_preset == SpatialPreset.CENTER_CLOSE.value


# ---------------------------------------------------------------------------
# backend/routes/volume_character_service.py
# ---------------------------------------------------------------------------


class TestVolumeCharacterService:
    def test_set_voice_track_gain_limits_and_multi_line(self) -> None:
        proj = _install_sample_project()

        # Fala e faixa ausentes
        assert set_voice_track_gain_impl(LineTrackGainRequest(line_id="inexistente", delta_db=1.0))["ok"] is False
        assert set_voice_track_gain_impl(LineTrackGainRequest(line_id="line-1", speaker="NAO_EXISTE", delta_db=1.0))["ok"] is False

        # Ajuste por delta com propagação em múltiplas falas
        res = set_voice_track_gain_impl(
            LineTrackGainRequest(line_id="line-1", track_id="trk-1", delta_db=3.0, line_ids=["line-1", "line-2"])
        )
        assert res["ok"] is True
        assert pytest.approx(res["gain_db"], abs=1e-3) == 3.0
        assert pytest.approx(proj.acts[0].scenes[0].lines[1].gain_db, abs=1e-3) == 1.0
        assert pytest.approx(proj.voice_cast["ALICE"].gain_db, abs=1e-3) == 3.0

        # Teto máximo (+24 dB)
        res_max = set_voice_track_gain_impl(
            LineTrackGainRequest(line_id="line-1", track_id="trk-1", delta_db=50.0)
        )
        assert res_max["ok"] is True
        assert res_max["gain_db"] == MAX_GAIN_DB
        assert res_max["hit_limit"] is True
        assert "máximo" in res_max["limit_spoken"]

        # Piso mínimo (-60 dB)
        res_min = set_voice_track_gain_impl(
            LineTrackGainRequest(line_id="line-1", track_id="trk-1", delta_db=-200.0)
        )
        assert res_min["ok"] is True
        assert res_min["gain_db"] == MIN_GAIN_DB
        assert res_min["hit_limit"] is True
        assert "mínimo" in res_min["limit_spoken"]

    def test_adjust_script_volume_scopes(self) -> None:
        proj = _install_sample_project()

        # Escopo CHARACTER (padrão sem seleção): aplica em falas solo e faixa de coro do personagem
        res_char = adjust_script_volume_impl(
            ScriptAdjustVolumeRequest(line_id="line-1", delta_db=2.0, auto_preview=False)
        )
        assert res_char["ok"] is True
        assert res_char["scope"] == "CHARACTER"
        assert res_char["speaker"] == "ALICE"
        assert res_char["modified_solo_lines"] == 2
        assert res_char["modified_chorus_tracks"] == 1
        assert pytest.approx(proj.acts[0].scenes[0].lines[0].gain_db, abs=1e-3) == 2.0
        assert pytest.approx(proj.acts[0].scenes[0].lines[1].gain_db, abs=1e-3) == 0.0
        assert pytest.approx(proj.acts[0].scenes[0].lines[2].voice_tracks[0].gain_db, abs=1e-3) == 3.0

        # Escopo SINGLE_LINE quando todas as palavras estão selecionadas
        res_single = adjust_script_volume_impl(
            ScriptAdjustVolumeRequest(
                line_id="line-1",
                selection_kind="words",
                start_word_id="l1-w1",
                end_word_id="l1-w3",
                delta_db=-1.0,
                auto_preview=False,
            )
        )
        assert res_single["ok"] is True
        assert res_single["scope"] == "SINGLE_LINE"
        assert pytest.approx(proj.acts[0].scenes[0].lines[0].gain_db, abs=1e-3) == 1.0

        # Escopo LINES (seleção múltipla)
        res_lines = adjust_script_volume_impl(
            ScriptAdjustVolumeRequest(
                line_id="line-1",
                selection_kind="lines",
                line_ids=["line-1", "line-2"],
                gain_db=-4.0,
                auto_preview=False,
            )
        )
        assert res_lines["ok"] is True
        assert res_lines["scope"] == "SELECTED_LINES"
        assert pytest.approx(proj.acts[0].scenes[0].lines[0].gain_db, abs=1e-3) == -4.0
        assert pytest.approx(proj.acts[0].scenes[0].lines[1].gain_db, abs=1e-3) == -4.0

        # Linha de coro sem speaker explícito cai em SINGLE_LINE
        res_chorus = adjust_script_volume_impl(
            ScriptAdjustVolumeRequest(line_id="line-3", delta_db=1.0, auto_preview=False)
        )
        assert res_chorus["ok"] is True
        assert res_chorus["scope"] == "SINGLE_LINE"

        # Projeto sem falas e sem speaker -> ok=False
        proj.acts[0].scenes[0].lines.clear()
        res_none = adjust_script_volume_impl(ScriptAdjustVolumeRequest(auto_preview=False))
        assert res_none["ok"] is False


# ---------------------------------------------------------------------------
# backend/routes/app_state.py
# ---------------------------------------------------------------------------


class TestAppStateModule:
    def test_undo_push_coalesce_depth_and_rollback(self) -> None:
        _install_sample_project()
        real_state = app_state_mod.get_app_state()
        orig_depth = real_state.max_undo_depth
        try:
            real_state.max_undo_depth = 3
            real_state.undo_stack.clear()
            real_state.redo_stack = [{"label": "redo-anterior", "snapshot": {}}]
            real_state._last_undo_coalesce = (None, 0.0)

            saved_redo = real_state.push_undo("Acao 1", coalesce_key="k-vol")
            assert len(saved_redo) == 1
            assert real_state.redo_stack == []
            assert len(real_state.undo_stack) == 1

            # Coalescência dentro da janela de 600ms atualiza o label sem empilhar novo snapshot
            real_state.push_undo("Acao 1 ajustada", coalesce_key="k-vol")
            assert len(real_state.undo_stack) == 1
            assert real_state.undo_stack[-1]["label"] == "Acao 1 ajustada"

            # Empilha além do max_undo_depth=3 e valida descarte FIFO
            real_state.push_undo("Acao 2")
            real_state.push_undo("Acao 3")
            real_state.push_undo("Acao 4")
            assert [e["label"] for e in real_state.undo_stack] == ["Acao 2", "Acao 3", "Acao 4"]

            # Rollback com expected_label divergente retorna False
            assert real_state.rollback_last_undo(expected_label="ERRADO") is False
            assert real_state.rollback_last_undo(saved_redo=saved_redo, expected_label="Acao 4") is True
            assert [e["label"] for e in real_state.undo_stack] == ["Acao 2", "Acao 3"]
            assert real_state.redo_stack == saved_redo

            real_state.undo_stack.clear()
            assert real_state.rollback_last_undo() is False
        finally:
            real_state.max_undo_depth = orig_depth
            real_state.undo_stack.clear()
            real_state.redo_stack.clear()

    def test_live_app_state_proxy_operations(self) -> None:
        real_state = app_state_mod.get_app_state()
        proxy = app_state_mod.state
        assert proxy == real_state
        assert proxy == app_state_mod.LiveAppStateProxy()
        assert "project" in dir(proxy)
        assert isinstance(repr(proxy), str)

        proxy._tmp_cov_attr = 123
        assert getattr(real_state, "_tmp_cov_attr") == 123
        del proxy._tmp_cov_attr
        assert not hasattr(real_state, "_tmp_cov_attr")
