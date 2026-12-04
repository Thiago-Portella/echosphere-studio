from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import soundfile as sf

from backend.models.project import (
    Act,
    DialogueLine,
    ProjectModel,
    Scene,
    VoiceCastMember,
    VoiceTrack,
    WordToken,
)
from backend.services.elevenlabs_service import ElevenLabsDialogueService


class _StubAudioEngine:
    def __init__(self) -> None:
        self._wav_ram_cache: Dict[str, np.ndarray] = {}
        self.played_buffers: List[np.ndarray] = []
        self.mix_invalidated: int = 0

    def _load_wav_cached(self, path: str) -> Optional[np.ndarray]:
        p = Path(path)
        if not p.exists():
            return None
        data, _ = sf.read(str(p), dtype="float32", always_2d=True)
        self._wav_ram_cache[path] = data
        return data

    def _play_buffer_nonblocking(self, buf: np.ndarray) -> None:
        self.played_buffers.append(buf)

    def invalidate_mix_cache(self) -> None:
        self.mix_invalidated += 1

    def play_story_from_cursor(self, *args: Any, **kwargs: Any) -> None:
        return None


class _StubTelemetry:
    def __init__(self) -> None:
        self.events: List[Dict[str, Any]] = []

    def record_event(self, payload: Dict[str, Any]) -> None:
        self.events.append(payload)


def _write_wav(path: Path, freq_hz: float = 440.0, duration_s: float = 0.25, sr: int = 44100) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    t = np.linspace(0.0, duration_s, int(sr * duration_s), endpoint=False, dtype=np.float32)
    sig = 0.25 * np.sin(2.0 * np.pi * freq_hz * t)
    sf.write(str(path), np.column_stack([sig, sig]), sr, subtype="PCM_16")


def _make_service(tmp_path: Path) -> Tuple[ElevenLabsDialogueService, _StubAudioEngine, _StubTelemetry]:
    audio_engine = _StubAudioEngine()
    telemetry = _StubTelemetry()
    svc = ElevenLabsDialogueService(
        base_dir=tmp_path,
        audio_engine=audio_engine,  # type: ignore[arg-type]
        telemetry=telemetry,  # type: ignore[arg-type]
    )
    svc._api_key = "sk_test_real_like_key_123456"
    return svc, audio_engine, telemetry


def _make_project(speaker: str = "HEROI", voice_id: str = "restricted_vid_male", text: str = "Avante agora.") -> ProjectModel:
    line = DialogueLine(
        id="line-1",
        speaker=speaker,
        speakers=[speaker],
        text=text,
        start_ms=0,
        end_ms=1000,
        words=[
            WordToken(id="w-1", text="Avante", start_ms=0, end_ms=500),
            WordToken(id="w-2", text="agora.", start_ms=500, end_ms=1000),
        ],
    )
    scene = Scene(id="scene-1", title="Cena 1", lines=[line])
    act = Act(id="act-1", title="Ato 1", scenes=[scene])
    cast = {
        speaker: VoiceCastMember(
            speaker=speaker,
            voice_id=voice_id,
            voice_name="Voz Restrita",
            stability=0.5,
            similarity_boost=0.75,
            style=0.4,
        )
    }
    return ProjectModel(
        id="proj-r2-test",
        title="Teste R2 ElevenLabs",
        acts=[act],
        voice_cast=cast,
        selected_line_id="line-1",
    )


# ---------------------------------------------------------------------------
# Bug 1A: Contaminação de cache SHA-256 após fallback de voz restrita (diálogo)
# ---------------------------------------------------------------------------

def test_bug1_dialogue_restricted_fallback_recomputes_hash_and_avoids_contamination(tmp_path: Path) -> None:
    svc, _, _ = _make_service(tmp_path)
    project = _make_project(speaker="HEROI", voice_id="restricted_vid_male", text="Avante agora.")
    line = project.acts[0].scenes[0].lines[0]

    model_id = str(svc.MODEL_MAP[project.settings.elevenlabs_quality_mode]["model_id"])
    orig_hash = svc.compute_line_cache_hash(
        voice_id="restricted_vid_male",
        model_id=model_id,
        text="Avante agora.",
        emotion_cue=line.emotion_cue,
        stability=0.5,
        similarity_boost=0.75,
        style=0.4,
        take_seed=0,
    )
    fallback_vid = "JBFqnCBsd6RMkjVDRZzb"
    fallback_hash = svc.compute_line_cache_hash(
        voice_id=fallback_vid,
        model_id=model_id,
        text="Avante agora.",
        emotion_cue=line.emotion_cue,
        stability=0.5,
        similarity_boost=0.75,
        style=0.4,
        take_seed=0,
    )
    assert orig_hash != fallback_hash

    api_calls: List[Tuple[str, Path]] = []

    def _fake_api(**kwargs: Any) -> Tuple[bool, int, List[Tuple[str, int, int]], str]:
        vid = str(kwargs["voice_id"])
        out_path = Path(kwargs["out_wav_path"])
        api_calls.append((vid, out_path))
        if vid == "restricted_vid_male":
            return False, 0, [], "paid_plan_required"
        _write_wav(out_path, freq_hz=330.0)
        return True, 900, [("Avante", 0, 450), ("agora.", 450, 900)], ""

    svc._call_elevenlabs_with_timestamps = _fake_api  # type: ignore[method-assign]

    res1 = svc.generate_dialogue_line(project, line_id=line.id, force_new_take=False, auto_play=False)
    assert res1["ok"] is True
    assert res1["voice_id"] == fallback_vid
    assert res1["cache_hash"] == fallback_hash
    assert line.cache_hash == fallback_hash
    assert line.voice_tracks[0].cache_hash == fallback_hash
    assert Path(line.audio_path).name == f"{fallback_hash}.wav"
    assert (svc.cache_dir / f"{fallback_hash}.wav").exists()
    assert not (svc.cache_dir / f"{orig_hash}.wav").exists()
    assert svc.kv_repo.get_elevenlabs_cache_meta(orig_hash) is None
    meta_fb = svc.kv_repo.get_elevenlabs_cache_meta(fallback_hash)
    assert meta_fb is not None
    assert meta_fb["voice_id"] == fallback_vid
    assert meta_fb["cache_hash"] == fallback_hash

    # Segunda geração com a voz substituta já salva no elenco deve dar cache hit sem chamar a API
    calls_before = len(api_calls)
    res2 = svc.generate_dialogue_line(project, line_id=line.id, force_new_take=False, auto_play=False)
    assert res2["ok"] is True
    assert res2["cache_hit"] is True
    assert res2["cache_hash"] == fallback_hash
    assert len(api_calls) == calls_before


# ---------------------------------------------------------------------------
# Bug 1B: Fallback de voz restrita em append_voice_layer
# ---------------------------------------------------------------------------

def test_bug1_voice_layer_restricted_fallback_updates_voice_and_cache_hash(tmp_path: Path) -> None:
    svc, _, telemetry = _make_service(tmp_path)
    project = _make_project(speaker="HEROI", voice_id="JBFqnCBsd6RMkjVDRZzb", text="Eco sombrio.")
    line = project.acts[0].scenes[0].lines[0]

    restricted_vid = "restricted_layer_female"
    fallback_vid = "XrExE9yKIg1WjnnlVkGX"
    model_id = str(svc.MODEL_MAP[project.settings.elevenlabs_quality_mode]["model_id"])
    orig_hash = svc.compute_line_cache_hash(
        voice_id=restricted_vid,
        model_id=model_id,
        text="Eco sombrio.",
        emotion_cue=line.emotion_cue,
        stability=0.50,
        similarity_boost=0.75,
        style=0.40,
        take_seed=0,
    )
    fallback_info = next(v for v in svc._get_merged_voice_catalog() if v["voice_id"] == fallback_vid)
    fallback_hash = svc.compute_line_cache_hash(
        voice_id=fallback_vid,
        model_id=model_id,
        text="Eco sombrio.",
        emotion_cue=line.emotion_cue,
        stability=float(fallback_info["stability"]),
        similarity_boost=float(fallback_info["similarity_boost"]),
        style=float(fallback_info["style"]),
        take_seed=0,
    )

    api_calls: List[Tuple[str, Path]] = []

    def _fake_api(**kwargs: Any) -> Tuple[bool, int, List[Tuple[str, int, int]], str]:
        vid = str(kwargs["voice_id"])
        out_path = Path(kwargs["out_wav_path"])
        api_calls.append((vid, out_path))
        if vid == restricted_vid:
            return False, 0, [], "famous_voice_not_permitted"
        _write_wav(out_path, freq_hz=520.0)
        return True, 850, [("Eco", 0, 400), ("sombrio.", 400, 850)], ""

    svc._call_elevenlabs_with_timestamps = _fake_api  # type: ignore[method-assign]

    res = svc.append_voice_layer(
        project=project,
        line_id=line.id,
        voice_id=restricted_vid,
        voice_name="Famosa Restrita",
        speaker="ESPIRITO",
    )
    assert res["ok"] is True
    track = line.voice_tracks[-1]
    assert track.voice_id == fallback_vid
    assert "Matilda" in track.voice_name
    assert track.cache_hash == fallback_hash
    assert Path(track.audio_file_path).name == f"{fallback_hash}.wav"
    assert (svc.cache_dir / f"{fallback_hash}.wav").exists()
    assert not (svc.cache_dir / f"{orig_hash}.wav").exists()
    assert svc.kv_repo.get_elevenlabs_cache_meta(orig_hash) is None

    meta_fb = svc.kv_repo.get_elevenlabs_cache_meta(fallback_hash)
    assert meta_fb is not None
    assert meta_fb["voice_id"] == fallback_vid
    assert "Matilda" in meta_fb["voice_name"]
    assert meta_fb["cache_hash"] == fallback_hash

    last_ev = telemetry.events[-1]
    assert last_ev["details"]["voice_id"] == fallback_vid
    assert "Matilda" in last_ev["details"]["voice_name"]
    assert last_ev["details"]["cache_hash"] == fallback_hash


# ---------------------------------------------------------------------------
# Bug 2: Pré-escuta a custo zero ignora cdn_wav real em disco de voz Voice Design
# ---------------------------------------------------------------------------

def test_bug2_voice_design_saved_preview_on_disk_used_even_without_preview_url(tmp_path: Path) -> None:
    svc, _, _ = _make_service(tmp_path)
    svc._api_key = ""  # Modo offline/local para create_designed_voice sem rede
    project = _make_project()

    gen_id = "gen_design_xyz"
    design_wav = svc.preview_cache_dir / f"design_{gen_id}.wav"
    _write_wav(design_wav, freq_hz=660.0)

    created = svc.create_designed_voice(
        project=project,
        generated_voice_id=gen_id,
        voice_name="Voz Desenhada Teste",
        voice_description="Deep cinematic narrator voice",
    )
    assert created["ok"] is True
    final_vid = created["voice_id"]
    cdn_wav = svc.preview_cache_dir / f"cdn_preview_{final_vid}.wav"
    assert cdn_wav.exists()

    offline_called = False

    def _fail_if_offline_synth(**kwargs: Any) -> Tuple[int, List[Tuple[str, int, int]]]:
        nonlocal offline_called
        offline_called = True
        raise AssertionError("Não deveria cair no fallback sintético offline quando cdn_wav existe em disco")

    svc._synthesize_expressive_local_take = _fail_if_offline_synth  # type: ignore[method-assign]

    preview_res = svc.preview_voice_sample_zero_cost(project, voice_id=final_vid)
    assert preview_res["ok"] is True
    assert preview_res["preview_source"] == "LOCAL_CDN_CACHE"
    assert offline_called is False
    assert not (svc.preview_cache_dir / f"offline_preview_{final_vid}.wav").exists()


# ---------------------------------------------------------------------------
# Bug 3: Hidratação de cache desatualiza tracks[0].words
# ---------------------------------------------------------------------------

def test_bug3_hydrate_project_from_cache_syncs_tracks_zero_words(tmp_path: Path) -> None:
    svc, _, _ = _make_service(tmp_path)
    project = _make_project(speaker="HEROI", voice_id="JBFqnCBsd6RMkjVDRZzb", text="Avante agora.")
    line = project.acts[0].scenes[0].lines[0]
    line.audio_path = None
    line.generation_source = "DRAFT"
    stale_words = [
        WordToken(id="stale-1", text="Antigo", start_ms=0, end_ms=100),
    ]
    line.voice_tracks = [
        VoiceTrack(
            id="trk-0",
            voice_id="JBFqnCBsd6RMkjVDRZzb",
            voice_name="George",
            speaker="HEROI",
            audio_file_path="",
            duration_ms=1000,
            words=stale_words,
        )
    ]

    cache_key = "neural_cached_hash_sync_words"
    wav_path = svc.cache_dir / f"{cache_key}.wav"
    _write_wav(wav_path, freq_hz=440.0, duration_s=0.4)
    svc._save_cache_meta_by_key(
        cache_key,
        {
            "cache_key": cache_key,
            "cache_hash": cache_key,
            "speaker": "HEROI",
            "voice_id": "JBFqnCBsd6RMkjVDRZzb",
            "voice_name": "George",
            "used_offline_fallback": False,
            "duration_ms": 1200,
            "words": [
                {"text": "Avante", "rel_start_ms": 0, "rel_end_ms": 550},
                {"text": "agora.", "rel_start_ms": 550, "rel_end_ms": 1200},
            ],
        },
    )

    hydrated = svc.hydrate_project_from_cache(project)
    assert hydrated == 1
    assert [w.text for w in line.words] == ["Avante", "agora."]
    assert [w.text for w in line.voice_tracks[0].words] == ["Avante", "agora."]
    assert [(w.start_ms, w.end_ms) for w in line.voice_tracks[0].words] == [(0, 550), (550, 1200)]
    # Deve ser cópia profunda (não mesma referência de objeto WordToken)
    assert line.voice_tracks[0].words[0] is not line.words[0]


def test_bug3_hydrate_project_from_cache_syncs_tracks_zero_words_multi_speaker(tmp_path: Path) -> None:
    svc, _, _ = _make_service(tmp_path)
    project = _make_project(speaker="HEROI", voice_id="JBFqnCBsd6RMkjVDRZzb", text="Avante agora.")
    line = project.acts[0].scenes[0].lines[0]
    line.speakers = ["HEROI", "ALIADO"]
    line.audio_path = None
    line.generation_source = "DRAFT"
    line.voice_tracks = [
        VoiceTrack(
            id="trk-0",
            voice_id="JBFqnCBsd6RMkjVDRZzb",
            voice_name="George",
            speaker="HEROI",
            audio_file_path="",
            duration_ms=1000,
            words=[WordToken(id="stale-1", text="Antigo", start_ms=0, end_ms=100)],
        )
    ]
    project.voice_cast["HEROI, ALIADO"] = VoiceCastMember(
        speaker="HEROI, ALIADO",
        voice_id="JBFqnCBsd6RMkjVDRZzb",
        voice_name="George",
    )

    cache_key = "neural_cached_hash_sync_multi"
    wav_path = svc.cache_dir / f"{cache_key}.wav"
    _write_wav(wav_path, freq_hz=440.0, duration_s=0.4)
    svc._save_cache_meta_by_key(
        cache_key,
        {
            "cache_key": cache_key,
            "cache_hash": cache_key,
            "speaker": "HEROI, ALIADO",
            "voice_id": "JBFqnCBsd6RMkjVDRZzb",
            "voice_name": "George",
            "used_offline_fallback": False,
            "duration_ms": 1200,
            "words": [
                {"text": "Avante", "rel_start_ms": 0, "rel_end_ms": 550},
                {"text": "agora.", "rel_start_ms": 550, "rel_end_ms": 1200},
            ],
        },
    )

    hydrated = svc.hydrate_project_from_cache(project)
    assert hydrated == 1
    assert [w.text for w in line.voice_tracks[0].words] == ["Avante", "agora."]
    assert [(w.start_ms, w.end_ms) for w in line.voice_tracks[0].words] == [(0, 550), (550, 1200)]
    assert line.voice_tracks[0].words[0] is not line.words[0]


# ---------------------------------------------------------------------------
# Bug 4: Mutação da lista de classe compartilhada VOICE_CATALOG
# ---------------------------------------------------------------------------

def test_bug4_voice_catalog_not_mutated_on_class_when_adding_designed_or_community_voice(tmp_path: Path) -> None:
    class_catalog_len_before = len(ElevenLabsDialogueService.VOICE_CATALOG)
    class_catalog_ids_before = [v["voice_id"] for v in ElevenLabsDialogueService.VOICE_CATALOG]

    svc1, _, _ = _make_service(tmp_path / "inst1")
    svc2, _, _ = _make_service(tmp_path / "inst2")
    svc1._api_key = ""
    svc2._api_key = ""

    project = _make_project()

    res_design = svc1.create_designed_voice(
        project=project,
        generated_voice_id="gen_isolated_1",
        voice_name="Voz Isolada Design",
        voice_description="Warm studio narrator",
    )
    assert res_design["ok"] is True
    designed_vid = res_design["voice_id"]

    res_comm = svc1.add_community_voice_to_account(
        project=project,
        public_owner_id="owner_isolated",
        voice_id="comm_isolated_1",
        new_name="Voz Isolada Comunidade",
    )
    assert res_comm["ok"] is True

    # A instância 1 deve enxergar ambas as vozes adicionadas
    svc1_ids = {v["voice_id"] for v in svc1.VOICE_CATALOG}
    assert designed_vid in svc1_ids
    assert "comm_isolated_1" in svc1_ids

    # Nem a classe nem outra instância devem ter sido mutadas
    assert len(ElevenLabsDialogueService.VOICE_CATALOG) == class_catalog_len_before
    assert [v["voice_id"] for v in ElevenLabsDialogueService.VOICE_CATALOG] == class_catalog_ids_before
    svc2_ids = {v["voice_id"] for v in svc2.VOICE_CATALOG}
    assert designed_vid not in svc2_ids
    assert "comm_isolated_1" not in svc2_ids
