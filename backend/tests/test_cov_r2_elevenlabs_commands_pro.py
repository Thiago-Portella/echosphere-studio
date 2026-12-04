"""Testes unitários de cobertura R2 para ElevenLabs, políticas, MediaConsolidator, Studio Pro e comandos."""
from __future__ import annotations

import json
import sqlite3
import wave
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import numpy as np
import pytest
import soundfile as sf

from backend.models.project import (
    AcousticEventType,
    AcousticMarker,
    Act,
    AnchoredEvent,
    AutomationKeyframe,
    DialogueLine,
    PluginInstance,
    ProjectModel,
    Scene,
    StemBusConfig,
    StemLayer,
    VoiceCastMember,
    VoiceTrack,
    WordToken,
)
from backend.services.commands.plugin_commands import (
    handle_plugin_command,
    match_plugin_in_catalog,
)
from backend.services.commands.project_backup_commands import handle_project_backup_command
from backend.services.commands.studio_pro_scene_commands import handle_studio_pro_scene_command
from backend.services.elevenlabs.dialogue_gen_prep_service import DialogueGenPrep
from backend.services.elevenlabs.dialogue_gen_synth_service import (
    _apply_speed_override_to_wav,
    _resolve_restricted_fallback_voice,
    execute_dialogue_synthesis,
)
from backend.services.elevenlabs.local_synth_and_line_ops_mixin import LocalSynthAndLineOpsMixin
from backend.services.elevenlabs.voice_design_sanitize_policy import (
    _extract_json_profile,
    normalize_and_sanitize_voice_design_prompt,
)
from backend.services.elevenlabs_anchor_policy import (
    apply_word_timings_preserving_anchors,
    build_aligned_word_tokens,
    collect_scene_anchored_word_ids,
    match_word_ids_prioritizing_anchors,
    relocate_lost_word_anchors,
)
from backend.services.elevenlabs_chorus_policy import (
    choose_chorus_root_track,
    resolve_effective_line_speakers,
    select_chorus_track_for_speaker,
    sync_voice_tracks_words_on_text_update,
    update_tracks_on_speaker_change,
)
from backend.services.media_consolidator import (
    MediaConsolidator,
    _sanitize_id_token,
    _slugify_title,
)
from backend.services.studio_pro_service import (
    collect_anchor_lookups,
    cycle_or_set_line_hygiene,
    embed_broadcast_and_chapter_metadata,
    find_event_in_project,
    find_scene_events_at_cursor,
    preview_automation_ramp,
    remove_event_automation_keyframe,
    update_publication_metadata,
    upsert_event_automation_keyframe,
)
from backend.services.voice_favorites_service import (
    clear_local_voice_favorites_for_test,
    delete_voice_from_account,
    load_voice_favorites_state,
    save_voice_favorites_state,
    toggle_voice_favorite,
)


def _write_dummy_wav(path: Path, sr: int = 24000, duration_s: float = 0.25) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = max(128, int(sr * duration_s))
    t = np.linspace(0, duration_s, n, endpoint=False, dtype=np.float32)
    sig = 0.2 * np.sin(2 * np.pi * 220.0 * t).astype(np.float32)
    stereo = np.column_stack([sig, sig])
    sf.write(str(path), stereo, sr)
    return path


def _make_sample_project() -> ProjectModel:
    w1 = WordToken(id="l1-w-1", text="Ola", start_ms=100, end_ms=300)
    w2 = WordToken(id="l1-w-2", text="mundo", start_ms=350, end_ms=650)
    w3 = WordToken(id="l2-w-1", text="Adeus", start_ms=1000, end_ms=1400)
    ev_music = AnchoredEvent(
        id="ev-music",
        name="Trilha Epica",
        layer=StemLayer.MUSIC,
        anchor_word_id="l1-w-1",
        anchor_line_id="l1",
        asset_path="assets/sfx/music.wav",
    )
    ev_sfx = AnchoredEvent(
        id="ev-sfx",
        name="Trovao",
        layer=StemLayer.SFX,
        anchor_word_id="l1-w-2",
        anchor_line_id="l1",
        asset_path="assets/sfx/thunder.wav",
    )
    l1 = DialogueLine(
        id="l1",
        speaker="MARIA",
        speakers=["MARIA"],
        text="Ola mundo",
        start_ms=100,
        end_ms=700,
        words=[w1, w2],
        voice_tracks=[
            VoiceTrack(id="trk-1", speaker="MARIA", words=[w1.model_copy(), w2.model_copy()], duration_ms=600)
        ],
        active_track_id="trk-1",
    )
    l2 = DialogueLine(
        id="l2",
        speaker="JOAO",
        speakers=["JOAO"],
        text="Adeus",
        start_ms=1000,
        end_ms=1500,
        words=[w3],
    )
    sc1 = Scene(id="sc-1", title="Cena 1", lines=[l1, l2], scene_events=[ev_sfx, ev_music])
    act1 = Act(id="act-1", title="Ato 1", scenes=[sc1])
    proj = ProjectModel(
        id="proj-r2",
        title="Projeto Teste R2",
        acts=[act1],
        selected_scene_id="sc-1",
        selected_line_id="l1",
        selected_word_id="l1-w-1",
        voice_cast={
            "MARIA": VoiceCastMember(speaker="MARIA", voice_id="v-maria", voice_name="Maria"),
            "JOAO": VoiceCastMember(speaker="JOAO", voice_id="v-joao", voice_name="Joao"),
        },
        stems={
            StemLayer.VOICES: StemBusConfig(layer=StemLayer.VOICES, name="Vozes"),
            StemLayer.SFX: StemBusConfig(layer=StemLayer.SFX, name="SFX"),
            StemLayer.AMBIENCE: StemBusConfig(layer=StemLayer.AMBIENCE, name="Ambiencia"),
            StemLayer.MUSIC: StemBusConfig(layer=StemLayer.MUSIC, name="Musica"),
        },
    )
    return proj


# ---------------------------------------------------------------------------
# 1. dialogue_gen_synth_service.py
# ---------------------------------------------------------------------------


class _FakeTelemetry:
    def __init__(self) -> None:
        self.events: List[Dict[str, Any]] = []

    def record_event(self, ev: Dict[str, Any]) -> None:
        self.events.append(ev)


class _FakeSynthSvc:
    def __init__(self, cache_dir: Path, api_key: str = "", test_runtime: bool = True) -> None:
        self.cache_dir = cache_dir
        self._api_key = api_key
        self._test_runtime = test_runtime
        self._session_api_calls = 0
        self._session_credits_used = 0.0
        self.telemetry = _FakeTelemetry()
        self.saved_meta: List[tuple[str, Dict[str, Any]]] = []
        self.api_responses: List[tuple[bool, int, List[tuple[str, int, int]], str]] = []
        self.api_calls: List[Dict[str, Any]] = []
        self.catalog: List[Dict[str, Any]] = [
            {"voice_id": "v-fem", "gender": "Feminino"},
            {"voice_id": "v-masc", "gender": "Masculino"},
        ]

    def _get_merged_voice_catalog(self) -> List[Dict[str, Any]]:
        return self.catalog

    def _is_test_runtime(self) -> bool:
        return self._test_runtime

    def _format_api_error_message(self, speaker: str, api_err: str) -> str:
        return f"Erro API para {speaker}: {api_err}"

    def _call_elevenlabs_with_timestamps(self, **kwargs: Any):
        self.api_calls.append(kwargs)
        resp = self.api_responses.pop(0)
        if resp[0]:
            _write_dummy_wav(kwargs["out_wav_path"])
        return resp

    def _synthesize_expressive_local_take(self, **kwargs: Any):
        _write_dummy_wav(kwargs["out_wav_path"])
        return 600, [("Ola", 50, 250), ("mundo", 300, 550)]

    def _save_cache_meta_by_key(self, key: str, meta: Dict[str, Any]) -> None:
        self.saved_meta.append((key, meta))


def _make_prep(tmp_path: Path, cache_hit: bool = False, spd_ov: Any = None, speaker: str = "MARIA") -> DialogueGenPrep:
    proj = _make_sample_project()
    sc = proj.acts[0].scenes[0]
    ln = sc.lines[0]
    cast = VoiceCastMember(speaker=speaker, voice_id="v-fem", voice_name="Maria")
    return DialogueGenPrep(
        scene=sc,
        line=ln,
        target_spk=speaker,
        norm_speaker=speaker,
        cast=cast,
        model_id="eleven_flash_v2_5",
        credit_mult=0.5,
        stability=0.5,
        style=0.2,
        similarity=0.75,
        synth_text="Ola mundo",
        previous_text=None,
        next_text="Adeus",
        take_seed=42,
        spd_ov=spd_ov,
        cache_hash="abc123",
        cache_key="abc123",
        wav_cache_path=tmp_path / "abc123.wav",
        cache_hit=cache_hit,
        word_timings_rel_ms=[("Ola", 0, 200), ("mundo", 220, 450)],
        audio_duration_ms=500,
    )


def test_resolve_restricted_fallback_voice_gender_variants(tmp_path: Path) -> None:
    svc = _FakeSynthSvc(tmp_path)
    assert _resolve_restricted_fallback_voice(svc, "v-fem", "JOAO")[1] == "Matilda"
    assert _resolve_restricted_fallback_voice(svc, "v-masc", "MARIA")[1] == "George"
    assert _resolve_restricted_fallback_voice(svc, "unknown-id", "A MULHER")[1] == "Matilda"
    assert _resolve_restricted_fallback_voice(svc, "unknown-id", "VOZ MISTERIOSA")[1] == "George"
    svc.catalog.append({"voice_id": "v-nogender"})
    assert _resolve_restricted_fallback_voice(svc, "v-nogender", "VOZ SUAVE")[1] == "Matilda"


def test_apply_speed_override_noop_and_transform(tmp_path: Path) -> None:
    wav = _write_dummy_wav(tmp_path / "spd.wav", duration_s=0.4)
    timings = [("Ola", 0, 200), ("mundo", 200, 400)]
    dur, out_t = _apply_speed_override_to_wav(wav, None, 400, timings)
    assert dur == 400 and out_t == timings
    dur2, out_t2 = _apply_speed_override_to_wav(wav, 1.01, 400, timings)
    assert dur2 == 400 and out_t2 == timings
    dur3, out_t3 = _apply_speed_override_to_wav(wav, 1.5, 400, timings)
    assert dur3 >= 200
    assert len(out_t3) == 2
    assert out_t3[1][2] < 400


def test_execute_dialogue_synthesis_cache_hit_and_offline_and_errors(tmp_path: Path) -> None:
    svc = _FakeSynthSvc(tmp_path, api_key="", test_runtime=True)
    prep_hit = _make_prep(tmp_path, cache_hit=True)
    res, err = execute_dialogue_synthesis(svc, prep_hit, False, "SCRIPT")
    assert err is None and res is not None and res.cache_hit is True and res.char_cost == 0

    # Sem API key fora do runtime de teste -> erro
    svc_prod = _FakeSynthSvc(tmp_path, api_key="", test_runtime=False)
    res2, err2 = execute_dialogue_synthesis(svc_prod, _make_prep(tmp_path), False, "SCRIPT")
    assert res2 is None and err2 is not None and err2["ok"] is False

    # Sem API key em runtime de teste -> offline fallback
    res3, err3 = execute_dialogue_synthesis(svc, _make_prep(tmp_path), False, "SCRIPT")
    assert err3 is None and res3 is not None and res3.used_offline_fallback is True
    assert res3.cache_key.startswith("offline_")
    assert len(svc.saved_meta) == 1


def test_execute_dialogue_synthesis_api_success_restricted_fallback_and_failure(tmp_path: Path) -> None:
    # Sucesso direto na API
    svc_ok = _FakeSynthSvc(tmp_path, api_key="sk_fake", test_runtime=False)
    svc_ok.api_responses = [(True, 550, [("Ola", 0, 250)], "")]
    res, err = execute_dialogue_synthesis(svc_ok, _make_prep(tmp_path), True, "SCRIPT")
    assert err is None and res is not None
    assert svc_ok._session_api_calls == 1
    assert res.credits_charged > 0

    # Voz restrita -> fallback Matilda com sucesso
    svc_res = _FakeSynthSvc(tmp_path, api_key="sk_fake", test_runtime=False)
    svc_res.api_responses = [
        (False, 0, [], "paid_plan_required"),
        (True, 600, [("Ola", 0, 250)], ""),
    ]
    prep = _make_prep(tmp_path)
    res_fb, err_fb = execute_dialogue_synthesis(svc_res, prep, False, "SCRIPT")
    assert err_fb is None and res_fb is not None
    assert res_fb.tier_fallback_voice_name == "Matilda"
    assert "Matilda" in prep.cast.voice_name

    # Voz restrita -> fallback tambem falha em prod -> registra anomalia
    svc_fail = _FakeSynthSvc(tmp_path, api_key="sk_fake", test_runtime=False)
    svc_fail.api_responses = [
        (False, 0, [], "voice_access_denied"),
        (False, 0, [], "quota_exceeded"),
    ]
    res_f, err_f = execute_dialogue_synthesis(svc_fail, _make_prep(tmp_path), False, "SCRIPT")
    assert res_f is None and err_f is not None and err_f["ok"] is False
    assert len(svc_fail.telemetry.events) == 1

    # Erro genérico em runtime de teste -> cai no offline fallback
    svc_tf = _FakeSynthSvc(tmp_path, api_key="sk_fake", test_runtime=True)
    svc_tf.api_responses = [(False, 0, [], "timeout")]
    res_tf, err_tf = execute_dialogue_synthesis(svc_tf, _make_prep(tmp_path), False, "SCRIPT")
    assert err_tf is None and res_tf is not None and res_tf.used_offline_fallback is True
    assert res_tf.api_error_note == "timeout"


# ---------------------------------------------------------------------------
# 2. local_synth_and_line_ops_mixin.py
# ---------------------------------------------------------------------------


class _DummyLocalMixin(LocalSynthAndLineOpsMixin):
    sr = 24000
    VOICE_CATALOG = [{"voice_id": "v1", "pitch_hz": 120.0}]

    def _estimate_word_timings_proportional(self, text: str, dur_ms: int) -> List[tuple[str, int, int]]:
        words = [w for w in text.split() if w]
        step = max(100, dur_ms // max(1, len(words)))
        return [(w, i * step, (i + 1) * step) for i, w in enumerate(words)]


def test_local_synth_mixin_emotions_and_line_ops(tmp_path: Path) -> None:
    mixin = _DummyLocalMixin()
    for emo in ("NEUTRO", "URGENTE", "SUSSURRANDO", "ASSUSTADO", "IRONICO", "EPICO", "MELANCOLICO", "SOLENE"):
        out_wav = tmp_path / f"take_{emo}.wav"
        dur, timings = mixin._synthesize_expressive_local_take("[tag] Ola mundo", "v1", emo, 7, out_wav)
        assert dur > 200 and len(timings) == 2 and out_wav.exists()

    # Apenas tag -> fallback para texto/fala
    dur_tag, tim_tag = mixin._synthesize_expressive_local_take("[som]", "unknown", "NEUTRO", 1, tmp_path / "tag.wav")
    assert dur_tag > 200 and len(tim_tag) == 1

    proj = _make_sample_project()
    sc, ln = mixin._find_line_and_scene(proj, "l1")
    assert sc is not None and ln is not None and ln.id == "l1"
    assert mixin._find_line_and_scene(proj, None) == (None, None)
    assert mixin._find_line_and_scene(proj, "inexistente") == (None, None)

    mixin._rebuild_words_preserving_anchors(sc, ln, "Ola mundo", 100, 900)
    assert [w.id for w in ln.words] == ["l1-w-1", "l1-w-2"]

    # Ripple incluindo voice_tracks, unaligned_words e acoustic_markers
    l2 = sc.lines[1]
    shared_w = WordToken(id="l2-w-shared", text="Adeus", start_ms=1000, end_ms=1400)
    unaligned_w = WordToken(id="l2-w-un", text="X", start_ms=1100, end_ms=1200)
    l2.words = [shared_w]
    l2.voice_tracks = [VoiceTrack(id="t2", speaker="JOAO", words=[shared_w], unaligned_words=[unaligned_w])]
    l2.acoustic_markers = [
        AcousticMarker(id="mk-1", event_type=AcousticEventType.BREATH, label="Respiracao", start_ms=1050, end_ms=1150)
    ]
    mixin._ripple_subsequent_lines(proj, "l1", 0)
    assert l2.start_ms == 1000
    mixin._ripple_subsequent_lines(proj, "l1", 500)
    assert l2.start_ms == 1500
    assert shared_w.start_ms == 1500
    assert unaligned_w.start_ms == 1600
    assert l2.acoustic_markers[0].start_ms == 1550


# ---------------------------------------------------------------------------
# 3. voice_design_sanitize_policy.py
# ---------------------------------------------------------------------------


def test_voice_design_sanitize_policy_json_repaired_and_minor_terms() -> None:
    assert _extract_json_profile("texto comum sem chaves") is None
    valid_json = '{"idade": 12, "genero": "feminino", "textura": ["suave"]}'
    parsed = _extract_json_profile(valid_json)
    assert parsed is not None and parsed["idade"] == 12

    # JSON truncado com trailing comma e colchete aberto
    truncated = 'prefixo {"idade": 10, "textura": ["cristalina", '
    parsed_trunc = _extract_json_profile(truncated)
    assert parsed_trunc is not None and parsed_trunc["idade"] == 10

    # JSON muito quebrado -> fallback por regex
    broken = '{"idade": 14, "genero": "masculino", "textura": ["leve", "suave"], invalido!!!'
    parsed_broken = _extract_json_profile(broken)
    assert parsed_broken is not None and parsed_broken["idade"] == 14 and parsed_broken["textura"] == ["leve", "suave"]

    desc, retry, sanitized = normalize_and_sanitize_voice_design_prompt(
        "Voz de menina de 9 anos infantil muito jovem", gender="female", age="child", accent="carioca"
    )
    assert sanitized is True
    assert "menina" not in desc.lower()
    assert "Age: young" in desc
    assert "female" in retry

    # Prompt curto é expandido e prompt muito longo é truncado <= 950
    short_desc, retry_m, _ = normalize_and_sanitize_voice_design_prompt("voz masculina", gender="male")
    assert len(short_desc) >= 25
    assert "male" in retry_m

    long_desc, _, _ = normalize_and_sanitize_voice_design_prompt(" ".join(["narrador"] * 200))
    assert len(long_desc) <= 950

    # Prompt JSON completo aciona build_voice_profile_prompt
    j_desc, _, j_san = normalize_and_sanitize_voice_design_prompt(valid_json)
    assert j_san is True and len(j_desc) >= 25


# ---------------------------------------------------------------------------
# 4. elevenlabs_anchor_policy.py
# ---------------------------------------------------------------------------


def test_anchor_policy_prioritization_and_relocation() -> None:
    proj = _make_sample_project()
    sc = proj.acts[0].scenes[0]
    ev_music = sc.scene_events[1]
    ev_music.end_anchor_word_id = "l1-w-2"
    ev_music.automation_keyframes = [
        AutomationKeyframe(id="kf-1", anchor_word_id="l1-w-1", ramp_ms=500, target_gain_db=-6.0)
    ]

    anchored = collect_scene_anchored_word_ids(sc)
    assert anchored == {"l1-w-1", "l1-w-2"}

    # Menos ocorrências novas da palavra repetida -> prioriza a ancorada
    old_words = [
        WordToken(id="w-a", text="fogo", start_ms=0, end_ms=100),
        WordToken(id="w-b", text="fogo", start_ms=200, end_ms=300),
        WordToken(id="w-c", text="fogo", start_ms=400, end_ms=500),
    ]
    ids_fewer = match_word_ids_prioritizing_anchors(old_words, ["fogo"], {"w-b"}, "p-")
    assert ids_fewer == ["w-b"]

    # Mais ocorrências novas -> mantém todas antigas e gera IDs únicos para excedentes
    ids_more = match_word_ids_prioritizing_anchors(old_words[:1], ["fogo", "fogo", "agua"], {"w-a"}, "p-")
    assert "w-a" in ids_more and len(set(ids_more)) == 3

    # Caso sem match textual mas âncora posicional
    old_pos = [WordToken(id="w-pos", text="antiga", start_ms=0, end_ms=100)]
    ids_pos = match_word_ids_prioritizing_anchors(old_pos, ["diferente"], {"w-pos"}, "p-")
    assert ids_pos == ["w-pos"]

    # Realocação proporcional quando palavras antigas desaparecem
    new_tokens = build_aligned_word_tokens("l1", 100, [], [("Nova", 0, 200), ("Frase", 200, 400)], set())
    relocate_lost_word_anchors(sc, sc.lines[0].words, new_tokens, anchored_ids=anchored)
    assert ev_music.anchor_word_id in {t.id for t in new_tokens}
    assert ev_music.end_anchor_word_id in {t.id for t in new_tokens}
    assert ev_music.automation_keyframes[0].anchor_word_id in {t.id for t in new_tokens}

    # Realocação sem novos tokens usa fallback
    relocate_lost_word_anchors(sc, new_tokens, [], fallback_start="fb-s", fallback_end=None)
    assert ev_music.anchor_word_id == "fb-s"
    assert ev_music.end_anchor_word_id is None and ev_music.end_line_id is None

    # apply_word_timings_preserving_anchors atualiza line.words
    ln = sc.lines[0]
    applied = apply_word_timings_preserving_anchors(sc, ln, [("Um", 0, 100), ("Dois", 100, 250)])
    assert len(applied) == 2 and ln.words == applied


# ---------------------------------------------------------------------------
# 5. elevenlabs_chorus_policy.py
# ---------------------------------------------------------------------------


def test_chorus_policy_speakers_tracks_sync_and_root_choice() -> None:
    ln = DialogueLine(
        id="c1",
        speaker="Ana e Bruno + Ana",
        speakers=[],
        text="Vamos juntos agora",
        start_ms=100,
        end_ms=900,
        words=[
            WordToken(id="w1", text="Vamos", start_ms=100, end_ms=300),
            WordToken(id="w2", text="juntos", start_ms=350, end_ms=600),
            WordToken(id="w3", text="agora", start_ms=650, end_ms=900),
        ],
    )
    spks = resolve_effective_line_speakers(ln)
    assert spks == ["ANA", "BRUNO"]

    ln_empty = DialogueLine(id="c0", speaker="", speakers=[], text="Oi", start_ms=0, end_ms=200)
    assert resolve_effective_line_speakers(ln_empty) == ["LOCUTOR"]

    # update_tracks_on_speaker_change (1 faixa, multi-faixa, colapso para 1 speaker)
    t_ana = VoiceTrack(id="ta", speaker="ANA", duration_ms=800, audio_file_path="a.wav")
    t_bruno = VoiceTrack(id="tb", speaker="BRUNO", duration_ms=500)
    ln.voice_tracks = [t_ana]
    update_tracks_on_speaker_change(ln, ["CARLOS"])
    assert t_ana.speaker == "CARLOS"

    t_ana.speaker = "ANA"
    ln.voice_tracks = [t_ana, t_bruno]
    ln.active_track_id = "ta"
    update_tracks_on_speaker_change(ln, ["ANA", "DIEGO"])
    assert t_ana.speaker == "ANA" and t_bruno.speaker == "DIEGO"

    update_tracks_on_speaker_change(ln, ["ELENA"])
    assert t_ana.speaker == "ELENA"

    # sync_voice_tracks_words_on_text_update com equal, replace, insert e sem old_tw
    old_map = {
        "ta": [
            WordToken(id="old1", text="Vamos", start_ms=100, end_ms=300),
            WordToken(id="old2", text="agora", start_ms=500, end_ms=800),
        ]
    }
    sync_voice_tracks_words_on_text_update(ln, old_map)
    assert len(t_ana.words) == 3
    assert t_ana.words[0].start_ms == 100
    assert t_ana.words[1].start_ms >= t_ana.words[0].end_ms
    assert len(t_bruno.words) == 3

    # select_chorus_track_for_speaker
    t_ana.speaker = "ANA"
    t_bruno.speaker = "ORFAO"
    t_bruno.audio_file_path = None
    assert select_chorus_track_for_speaker(ln, "ANA", ["ANA", "BRUNO"], {"ta"}) is t_ana
    assert select_chorus_track_for_speaker(ln, "BRUNO", ["ANA", "BRUNO"], {"ta"}) is t_bruno
    t_bruno.audio_file_path = "b.wav"
    assert select_chorus_track_for_speaker(ln, "BRUNO", ["ANA", "BRUNO"], {"ta", "tb"}) is None

    # choose_chorus_root_track
    assert choose_chorus_root_track(ln, "ta", 500, None, ["ANA"], {"ta"}) == (True, None)
    assert choose_chorus_root_track(ln, "tb", 500, "ta", ["ANA", "BRUNO"], {"ta", "tb"}) == (False, t_ana)
    assert choose_chorus_root_track(ln, "tb", 400, None, ["ANA", "BRUNO"], {"ta", "tb"}) == (False, t_ana)
    assert choose_chorus_root_track(ln, "tb", 1200, None, ["ANA", "BRUNO"], {"ta", "tb"}) == (True, None)


# ---------------------------------------------------------------------------
# 6. voice_favorites_service.py
# ---------------------------------------------------------------------------


class _FakeKvRepo:
    def __init__(self, initial: Optional[Dict[str, Any]] = None, fail_save: bool = False) -> None:
        self.data: Dict[str, Any] = dict(initial or {})
        self.fail_save = fail_save

    def get_config(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def set_config(self, key: str, value: Any) -> None:
        if self.fail_save:
            raise RuntimeError("disk full")
        self.data[key] = value


class _FakeVoiceFavSvc:
    ELEVENLABS_BASE_URL = "https://api.elevenlabs.io/v1"

    def __init__(self, kv_repo: _FakeKvRepo, api_key: str = "") -> None:
        self.kv_repo = kv_repo
        self._api_key = api_key
        self._local_voice_favorites: Dict[str, int] = {}
        self._local_voice_unfavorited: set[str] = set()
        self._local_added_voices: Dict[str, Dict[str, Any]] = {}
        self._live_voices_cache: List[Dict[str, Any]] = []
        self.VOICE_CATALOG: List[Dict[str, Any]] = [
            {"voice_id": "v-pre", "voice_name": "Adam", "category": "premade", "is_favorited": False},
            {"voice_id": "v-gen", "voice_name": "Custom (Clone)", "category": "generated", "is_favorited": True},
        ]
        self.COMMUNITY_VOICE_CATALOG: List[Dict[str, Any]] = [
            {"voice_id": "v-comm", "voice_name": "Comunidade", "public_owner_id": "owner-1"}
        ]
        self.telemetry = _FakeTelemetry()
        self.add_comm_result: Dict[str, Any] = {"ok": True, "voice_id": "v-comm-added"}

    def _get_merged_voice_catalog(self) -> List[Dict[str, Any]]:
        return list(self.VOICE_CATALOG)

    def add_community_voice_to_account(self, **kwargs: Any) -> Dict[str, Any]:
        return dict(self.add_comm_result)


def test_voice_favorites_load_save_clear_toggle_and_delete(monkeypatch: pytest.MonkeyPatch) -> None:
    kv = _FakeKvRepo(
        {
            "voice_favorites_v1": {
                "favorites": {"v-pre": 12345},
                "unfavorited": ["v-old"],
                "added_entries": {"v-gen": {"voice_id": "v-gen"}},
            }
        }
    )
    svc = _FakeVoiceFavSvc(kv, api_key="sk_real_key")
    load_voice_favorites_state(svc)
    assert svc._local_voice_favorites == {"v-pre": 12345}
    assert "v-old" in svc._local_voice_unfavorited
    assert "v-gen" in svc._local_added_voices

    proj = _make_sample_project()
    # ID vazio
    assert delete_voice_from_account(svc, proj, "")["ok"] is False
    assert toggle_voice_favorite(svc, proj, "")["ok"] is False

    # Mock httpx.Client para deleção remota
    class _FakeResp:
        status_code = 200

    class _FakeClient:
        def __init__(self, *a: Any, **k: Any) -> None:
            pass

        def __enter__(self) -> "_FakeClient":
            return self

        def __exit__(self, *a: Any) -> None:
            return None

        def delete(self, url: str, headers: Dict[str, str]) -> _FakeResp:
            return _FakeResp()

    monkeypatch.setattr("backend.services.voice_favorites_service.httpx.Client", _FakeClient)

    # Toggle de voz premade não favoritada -> favorita localmente
    r_fav = toggle_voice_favorite(svc, proj, "v-pre", voice_name="Adam (Oficial)")
    assert r_fav["ok"] is True and r_fav["is_favorited"] is True and r_fav["action"] == "FAVORITED"

    # Toggle de voz da comunidade -> chama add_community_voice_to_account
    r_comm = toggle_voice_favorite(svc, proj, "v-comm", tab="COMMUNITY")
    assert r_comm["ok"] is True and r_comm["action"] == "ADDED_TO_ACCOUNT" and r_comm["voice_id"] == "v-comm-added"

    # Erro ao adicionar voz da comunidade
    svc.add_comm_result = {"ok": False, "spoken": "Falha"}
    r_comm_err = toggle_voice_favorite(svc, proj, "v-comm", tab="COMMUNITY")
    assert r_comm_err["ok"] is False and r_comm_err["action"] == "ERROR"

    # Toggle de voz gerada já favoritada -> remove da conta
    r_del = toggle_voice_favorite(svc, proj, "v-gen")
    assert r_del["ok"] is True and r_del["removed_from_account"] is True and r_del["action"] == "REMOVED_FROM_ACCOUNT"

    # Remoção de voz premade -> apenas desfavorita
    r_pre_del = delete_voice_from_account(svc, proj, "v-pre")
    assert r_pre_del["ok"] is True and r_pre_del["removed_from_account"] is False

    # Falha ao salvar não levanta exceção
    kv.fail_save = True
    save_voice_favorites_state(svc)

    # clear_local_voice_favorites_for_test limpa tudo exceto premade
    clear_local_voice_favorites_for_test(svc)
    assert svc._local_voice_favorites == {}
    assert all(v["category"] == "premade" for v in svc.VOICE_CATALOG)


# ---------------------------------------------------------------------------
# 7. media_consolidator.py
# ---------------------------------------------------------------------------


def test_media_consolidator_consolidate_and_purge(tmp_path: Path) -> None:
    assert _slugify_title("Ação Épica!") == "acao_epica"
    assert _slugify_title("!!!") == "projeto"
    assert _sanitize_id_token("id@123") == "id_123"
    assert _sanitize_id_token("!!!") == "proj"

    base = tmp_path / "ws"
    audio_dir = base / "assets" / "audio"
    sfx_dir = base / "assets" / "sfx"
    ir_dir = base / "assets" / "ir"
    wav_line = _write_dummy_wav(audio_dir / "take_l1.wav")
    wav_unaligned = _write_dummy_wav(audio_dir / "take_unaligned.wav")
    wav_sfx = _write_dummy_wav(sfx_dir / "thunder.wav")
    wav_ir = _write_dummy_wav(ir_dir / "hall.wav")
    wav_orphan = _write_dummy_wav(audio_dir / "take_orphan_99.wav")
    wav_import_orphan = _write_dummy_wav(audio_dir / "import_old.wav")
    wav_undo_ref = _write_dummy_wav(audio_dir / "take_undo_keep.wav")
    wav_sqlite_ref = _write_dummy_wav(audio_dir / "take_sql_keep.wav")
    wav_other = _write_dummy_wav(audio_dir / "keep_non_take.wav")

    proj = _make_sample_project()
    sc = proj.acts[0].scenes[0]
    sc.custom_ir_path = str(wav_ir)
    sc.lines[0].audio_path = str(wav_line)
    sc.lines[0].voice_tracks[0].audio_file_path = str(wav_line)
    sc.lines[0].voice_tracks[0].unaligned_audio_path = str(wav_unaligned)
    sc.scene_events[0].asset_path = str(wav_sfx)
    sc.scene_events[1].asset_path = "nao_existe.wav"

    mc = MediaConsolidator(base)
    res = mc.consolidate_project_media(proj)
    assert res["ok"] is True and res["copied_count"] == 4
    assert Path(base / sc.lines[0].audio_path).exists()
    assert sc.scene_events[1].asset_path == "nao_existe.wav"

    # Re-consolidar não duplica arquivos já dentro da pasta de mídia
    res_again = mc.consolidate_project_media(proj)
    assert res_again["copied_count"] == 0

    # Cria um banco SQLite mínimo em base/data/echosphere.db referenciando wav_sqlite_ref
    db_path = base / "data" / "echosphere.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(str(db_path)) as conn:
        conn.execute("CREATE TABLE projects (stems_json TEXT)")
        conn.execute("CREATE TABLE dialogue_lines (audio_path TEXT, voice_tracks_json TEXT)")
        conn.execute("CREATE TABLE scene_events (asset_path TEXT)")
        conn.execute("CREATE TABLE project_snapshots (payload_json TEXT)")
        conn.execute(
            "INSERT INTO dialogue_lines VALUES (?, ?)",
            (str(wav_sqlite_ref), json.dumps([{"audio_file_path": str(wav_sqlite_ref)}])),
        )
        conn.commit()

    undo_stack = [{"snapshot": {"acts": [{"scenes": [{"lines": [{"audio_path": str(wav_undo_ref)}]}]}]}}]
    purge_res = mc.purge_orphan_takes(active_project=proj, undo_stack=undo_stack)
    # Após consolidação, os takes originais (take_l1 e take_unaligned) também se tornam órfãos junto dos 2 órfãos explícitos
    assert purge_res["ok"] is True
    assert purge_res["removed_count"] == 4
    assert not wav_orphan.exists() and not wav_import_orphan.exists()
    assert not wav_line.exists() and not wav_unaligned.exists()
    assert wav_undo_ref.exists() and wav_sqlite_ref.exists() and wav_other.exists()

    # Banco SQLite corrompido -> aborta limpeza com ok=False
    db_path.write_text("not a sqlite file", encoding="utf-8")
    abort_res = mc.purge_orphan_takes(active_project=proj)
    assert abort_res["ok"] is False

    # Pasta assets/audio inexistente
    mc_empty = MediaConsolidator(tmp_path / "empty_ws")
    empty_res = mc_empty.purge_orphan_takes()
    assert empty_res["ok"] is True and empty_res["removed_count"] == 0


# ---------------------------------------------------------------------------
# 8. studio_pro_service.py
# ---------------------------------------------------------------------------


class _FakeAudioEnginePro:
    sr = 24000

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir
        self.invalidated = 0
        self.played_buffers: List[np.ndarray] = []

    def invalidate_mix_cache(self) -> None:
        self.invalidated += 1

    def resolve_event_timeline_window(self, project: ProjectModel, ev: AnchoredEvent) -> tuple[int, int]:
        return 100, 1500

    def render_full_mix(self, project: ProjectModel):
        n = int(self.sr * 2.0)
        z = np.zeros((n, 2), dtype=np.float32)
        return z, z, {}

    def _play_buffer_nonblocking(self, buf: np.ndarray, abs_start_ms: Any = None, loop: bool = False) -> None:
        self.played_buffers.append(buf)

    def find_line_by_id(self, project: ProjectModel, line_id: Optional[str]):
        for act in project.acts:
            for sc in act.scenes:
                for ln in sc.lines:
                    if ln.id == line_id:
                        return sc, ln
        return None, None


def test_studio_pro_service_automation_hygiene_metadata_and_chapters(tmp_path: Path) -> None:
    proj = _make_sample_project()
    eng = _FakeAudioEnginePro(tmp_path)

    w_map, l_map = collect_anchor_lookups(proj)
    assert w_map["l1-w-1"] == 100 and l_map["l2"] == 1000

    sc, ev = find_event_in_project(proj, "ev-music")
    assert sc is not None and ev is not None
    assert find_event_in_project(proj, "missing") == (None, None)

    ordered = find_scene_events_at_cursor(proj)
    assert [e.id for e in ordered] == ["ev-music", "ev-sfx"]

    # Upsert keyframe novo + auto_preview + atualização in-place + remoção
    assert upsert_event_automation_keyframe(proj, eng, "nope")["ok"] is False
    r_up = upsert_event_automation_keyframe(
        proj,
        eng,
        "ev-music",
        ramp_ms=800,
        curve="LINEAR",
        target_gain_db=-6.0,
        target_pan=0.5,
        lowpass_hz=4000.0,
        highpass_hz=120.0,
        auto_preview=True,
    )
    assert r_up["ok"] is True
    kf_id = r_up["keyframe"]["id"]
    assert len(eng.played_buffers) == 1

    r_up2 = upsert_event_automation_keyframe(proj, eng, "ev-music", keyframe_id=kf_id, target_gain_db=-3.0)
    assert r_up2["ok"] is True and r_up2["keyframe"]["id"] == kf_id

    assert preview_automation_ramp(proj, eng, "nope")["ok"] is False
    assert remove_event_automation_keyframe(proj, eng, "nope", kf_id)["ok"] is False
    assert remove_event_automation_keyframe(proj, eng, "ev-music", "bad-kf")["ok"] is False
    r_rm = remove_event_automation_keyframe(proj, eng, "ev-music", kf_id)
    assert r_rm["ok"] is True and r_rm["remaining"] == 0

    # Higiene vocal: ciclo, modo explícito, apply_to_cast e fala ausente
    assert cycle_or_set_line_hygiene(proj, eng, line_id="inexistente")["ok"] is False
    r_hyg1 = cycle_or_set_line_hygiene(proj, eng, mode="CLEAN", apply_to_cast=True)
    assert r_hyg1["ok"] is True and r_hyg1["hygiene_mode"] == "CLEAN"
    assert proj.voice_cast["MARIA"].voice_profile["breath_hygiene_mode"] == "CLEAN"
    r_hyg2 = cycle_or_set_line_hygiene(proj, eng, direction=1)
    assert r_hyg2["ok"] is True

    # Metadados de publicação
    r_meta = update_publication_metadata(
        proj,
        {
            "title": "Novo Titulo",
            "author": "Autora",
            "director": "Diretor",
            "series": "Serie X",
            "episode": 3,
            "year": 2026,
            "embed_chapters": True,
            "default_hygiene_mode": "INHERIT",
        },
    )
    assert r_meta["ok"] is True
    assert proj.title == "Novo Titulo"
    assert proj.settings.default_hygiene_mode == "SMOOTH"

    # embed_broadcast_and_chapter_metadata (inexistente + WAV)
    assert embed_broadcast_and_chapter_metadata(tmp_path / "nope.wav", "WAV", proj, [sc], 24000) == 0
    wav_out = tmp_path / "export.wav"
    with wave.open(str(wav_out), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(b"\x00\x00\x00\x00" * 2400)
    chap_count = embed_broadcast_and_chapter_metadata(wav_out, "WAV_24", proj, [sc], 24000, total_duration_ms=1500)
    assert chap_count >= 1
    assert b"bext" in wav_out.read_bytes()


# ---------------------------------------------------------------------------
# 9. commands/plugin_commands.py
# ---------------------------------------------------------------------------


class _FakeVstHost:
    def scan_available_plugins(self) -> List[Dict[str, Any]]:
        return [
            {"plugin_id": "gvst.gband", "name": "GBand EQ", "description": "Equalizador de banda"},
            {"plugin_id": "reaplugs.reaeq", "name": "ReaEQ", "description": "Equalizador parametrico"},
        ]

    def create_plugin_instance(self, plugin_id: str) -> PluginInstance:
        return PluginInstance(instance_id=f"inst-{plugin_id}", plugin_id=plugin_id, name=plugin_id.upper())


class _FakeParserBase:
    def __init__(self, base_dir: Path, app_state: Any = None) -> None:
        self.audio_engine = _FakeAudioEnginePro(base_dir)
        self.audio_engine.vst_host = _FakeVstHost()
        self.app_state = app_state
        self.telemetry = _FakeTelemetry()

    def _resolve_context(self, project: ProjectModel):
        sc = project.acts[0].scenes[0]
        ln = sc.lines[0]
        return sc, ln, ln.words[0]


def test_plugin_commands_match_add_list_bypass_and_remove(tmp_path: Path) -> None:
    host = _FakeVstHost()
    assert match_plugin_in_catalog(host, "") is None
    assert match_plugin_in_catalog(host, "gband")["plugin_id"] == "gvst.gband"
    assert match_plugin_in_catalog(host, "ReaEQ")["plugin_id"] == "reaplugs.reaeq"
    assert match_plugin_in_catalog(host, "parametrico")["plugin_id"] == "reaplugs.reaeq"
    assert match_plugin_in_catalog(host, "inexistente_xyz") is None

    saved = []
    app_state = SimpleNamespace(auto_save=lambda: saved.append(True))
    parser = _FakeParserBase(tmp_path, app_state=app_state)
    proj = _make_sample_project()

    # Sem query
    r_noq = handle_plugin_command(parser, "plugin", "plugin", proj)
    assert r_noq is not None and r_noq["ok"] is False

    # Plugin não encontrado
    r_nf = handle_plugin_command(parser, "plugin zzzzz", "plugin zzzzz", proj)
    assert r_nf is not None and r_nf["ok"] is False

    # /efeito não-plugin retorna None para cair no fluxo de SFX
    assert handle_plugin_command(parser, "efeito trovao_inexistente", "efeito trovao_inexistente", proj) is None

    # /efeito com plugin válido em vozes
    r_ef = handle_plugin_command(parser, "efeito vozes gband", "efeito vozes gband", proj)
    assert r_ef is not None and r_ef["ok"] is True and r_ef["action"] == "PLUGIN_ADDED"
    assert len(proj.stems[StemLayer.VOICES].fx_chain) == 1
    assert len(proj.acts[0].scenes[0].lines[0].fx_chain) == 1

    # /plugin em camada SFX
    r_sfx = handle_plugin_command(parser, "plugin sfx reaeq", "plugin sfx reaeq", proj)
    assert r_sfx is not None and r_sfx["ok"] is True and r_sfx["layer"] == "SFX"

    # Listar plugins (geral e por camada)
    r_list = handle_plugin_command(parser, "plugins", "plugins", proj)
    assert r_list is not None and r_list["ok"] is True and "GVST.GBAND" in r_list["spoken"]
    r_list_sfx = handle_plugin_command(parser, "plugins sfx", "plugins sfx", proj)
    assert r_list_sfx is not None and r_list_sfx["ok"] is True

    # Bypass
    r_byp = handle_plugin_command(parser, "bypass sfx reaeq", "bypass sfx reaeq", proj)
    assert r_byp is not None and r_byp["ok"] is True and r_byp["bypassed"] is True

    # Remover plugin
    r_rem = handle_plugin_command(parser, "remover plugin sfx reaeq", "remover plugin sfx reaeq", proj)
    assert r_rem is not None and r_rem["ok"] is True and r_rem["action"] == "PLUGIN_REMOVED"
    assert len(proj.stems[StemLayer.SFX].fx_chain) == 0

    # Remover de camada vazia
    r_rem_empty = handle_plugin_command(parser, "remover plugin sfx", "remover plugin sfx", proj)
    assert r_rem_empty is not None and r_rem_empty["ok"] is False

    # Comando não relacionado
    assert handle_plugin_command(parser, "tocar", "tocar", proj) is None


# ---------------------------------------------------------------------------
# 10. commands/studio_pro_scene_commands.py
# ---------------------------------------------------------------------------


def test_studio_pro_scene_commands_all_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    saved = []
    app_state = SimpleNamespace(auto_save=lambda: saved.append(True), undo_stack=[], redo_stack=[])
    parser = _FakeParserBase(tmp_path, app_state=app_state)
    proj = _make_sample_project()

    # Consolidar e limpar takes
    r_cons = handle_studio_pro_scene_command(parser, "consolidar", "consolidar", proj)
    assert r_cons is not None and r_cons["ok"] is True and r_cons["action"] == "PROJECT_CONSOLIDATED"
    r_purge = handle_studio_pro_scene_command(parser, "limpar takes", "limpar takes", proj)
    assert r_purge is not None and r_purge["ok"] is True and r_purge["action"] == "ORPHAN_TAKES_PURGED"

    # Cenas: renomear sem título, renomear com título, dividir, fundir, criar
    r_ren_err = handle_studio_pro_scene_command(parser, "cena renomear", "cena renomear", proj)
    assert r_ren_err is not None and r_ren_err["ok"] is False
    r_ren_ok = handle_studio_pro_scene_command(parser, "cena renomear A Emboscada", "cena renomear a emboscada", proj)
    assert r_ren_ok is not None and r_ren_ok["ok"] is True and proj.acts[0].scenes[0].title == "A Emboscada"

    import backend.main as bm

    monkeypatch.setattr(bm, "api_split_scene", lambda req: {"ok": True, "spoken": "dividida"})
    monkeypatch.setattr(bm, "api_merge_scenes", lambda req: {"ok": True, "spoken": "fundida"})
    monkeypatch.setattr(bm, "api_create_scene", lambda req: {"ok": True, "spoken": f"criada {req.title}"})
    assert handle_studio_pro_scene_command(parser, "dividir cena", "dividir cena", proj)["action"] == "SCENE_SPLIT"
    assert handle_studio_pro_scene_command(parser, "fundir cena", "fundir cena", proj)["action"] == "SCENE_MERGED"
    assert handle_studio_pro_scene_command(parser, "nova cena Taverna", "nova cena taverna", proj)["action"] == "SCENE_CREATED"

    # Restaura seleção para a cena original com evento musical antes de testar automação
    orig_sc = proj.acts[0].scenes[0]
    proj.selected_scene_id = orig_sc.id
    proj.selected_line_id = orig_sc.lines[0].id
    proj.selected_word_id = orig_sc.lines[0].words[0].id

    # Automação: criar e limpar
    r_auto = handle_studio_pro_scene_command(
        parser, "automacao musica -6db 800hz pan -0.5 2s linear", "automacao musica -6db 800hz pan -0.5 2s linear", proj
    )
    assert r_auto is not None and r_auto["ok"] is True and r_auto["action"] == "AUTOMATION_UPDATED"
    r_auto_rm = handle_studio_pro_scene_command(parser, "automacao musica limpar", "automacao musica limpar", proj)
    assert r_auto_rm is not None and r_auto_rm["ok"] is True and r_auto_rm["action"] == "AUTOMATION_REMOVED"
    r_auto_rm2 = handle_studio_pro_scene_command(parser, "automacao musica limpar", "automacao musica limpar", proj)
    assert r_auto_rm2 is not None and r_auto_rm2["ok"] is False

    # Respiração / roomtone
    r_rt = handle_studio_pro_scene_command(parser, "roomtone desligar", "roomtone desligar", proj)
    assert r_rt is not None and r_rt["ok"] is True and proj.settings.auto_room_tone_enabled is False
    r_hyg = handle_studio_pro_scene_command(parser, "higiene limpo personagem", "higiene limpo personagem", proj)
    assert r_hyg is not None and r_hyg["ok"] is True and r_hyg["action"] == "HYGIENE_UPDATED"

    # Nivelar, pre-voo, mono
    monkeypatch.setattr(
        "backend.services.workstation_pro_service.auto_level_project_dialogues",
        lambda p, e, scope="SCENE": {"spoken": f"nivelado {scope}"},
    )
    monkeypatch.setattr(
        "backend.services.workstation_pro_service.run_preflight_check",
        lambda p, e, b: {"spoken": "ok preflight"},
    )
    monkeypatch.setattr(
        "backend.services.workstation_pro_service.update_master_bus_config",
        lambda p, e, mono_check=False: {"spoken": f"mono={mono_check}"},
    )
    assert handle_studio_pro_scene_command(parser, "nivelar projeto", "nivelar projeto", proj)["action"] == "AUTO_LEVEL_DONE"
    assert handle_studio_pro_scene_command(parser, "preflight", "preflight", proj)["action"] == "PREFLIGHT_DONE"
    assert handle_studio_pro_scene_command(parser, "mono", "mono", proj)["action"] == "MASTER_UPDATED"

    # Pronúncia / preroll
    monkeypatch.setattr(
        "backend.services.echopack_archive_service.handle_lexicon_or_preroll_command",
        lambda p, e, c, l, s: {"ok": True, "action": "LEXICON_UPDATED", "spoken": "ok"},
    )
    assert handle_studio_pro_scene_command(parser, "pronuncia x=y", "pronuncia x=y", proj)["action"] == "LEXICON_UPDATED"

    # Ficha / metadados
    r_meta = handle_studio_pro_scene_command(
        parser, 'ficha autor="Ana Silva" episodio=4 ano=2026', 'ficha autor="ana silva" episodio=4 ano=2026', proj
    )
    assert r_meta is not None and r_meta["ok"] is True and proj.settings.publication_episode == 4

    assert handle_studio_pro_scene_command(parser, "comando desconhecido", "comando desconhecido", proj) is None


# ---------------------------------------------------------------------------
# 11. commands/project_backup_commands.py
# ---------------------------------------------------------------------------


def test_project_backup_commands_all_paths(tmp_path: Path) -> None:
    proj = _make_sample_project()
    parser_no_state = _FakeParserBase(tmp_path, app_state=None)
    for cmd in ("novo projeto X", "salvar", "projetos", "abrir Foo", "autosave", "backups", "restaurar backup"):
        res = handle_project_backup_command(parser_no_state, cmd, cmd.lower(), proj)
        assert res is not None and res["ok"] is False

    class _FakeProjectService:
        def get_autosave_status(self, p: ProjectModel, active_panel: str = "") -> Dict[str, Any]:
            return {"mode": "IMMEDIATE", "spoken": "status ok"}

        def update_autosave_config(
            self, p: ProjectModel, mode: Optional[str] = None, direction: Optional[int] = None, active_panel: str = ""
        ) -> Dict[str, Any]:
            return {"mode": mode or f"dir:{direction}", "spoken": f"cfg {mode or direction}"}

        def list_backups(self, p: ProjectModel) -> List[Dict[str, Any]]:
            return [{"backup_id": "bkp-1", "scene_count": 1, "line_count": 2}]

    fake_path = tmp_path / "proj.echo.json"

    class _FakeAppState:
        def __init__(self) -> None:
            self.project = proj
            self.project_service = _FakeProjectService()

        def create_new_project(self, title: str):
            return proj, fake_path, f"criado {title}"

        def save_project(self, title: Optional[str]):
            return fake_path, f"salvo {title}"

        def list_projects(self):
            return [{"title": "Projeto Teste R2"}]

        def open_project(self, target: str):
            if target == "missing":
                raise FileNotFoundError("Nao encontrado")
            if target == "boom":
                raise RuntimeError("quebrou")
            return proj, fake_path, f"aberto {target}"

        def restore_backup(self, target_backup: str, active_panel: str, push_undo: bool):
            if target_backup == "invalido":
                raise ValueError("backup invalido")
            return proj, fake_path, f"restaurado {target_backup}"

    parser = _FakeParserBase(tmp_path, app_state=_FakeAppState())

    assert handle_project_backup_command(parser, "novo projeto Drama", "novo projeto drama", proj)["action"] == "PROJECT_CREATED"
    assert handle_project_backup_command(parser, "novo take", "novo take", proj) is None
    assert handle_project_backup_command(parser, "salvar como Drama", "salvar como drama", proj)["action"] == "PROJECT_SAVED"
    assert handle_project_backup_command(parser, "projetos", "projetos", proj)["action"] == "PROJECT_LISTED"
    assert handle_project_backup_command(parser, "abrir", "abrir", proj)["ok"] is False
    assert handle_project_backup_command(parser, "abrir projeto Taverna", "abrir projeto taverna", proj)["action"] == "PROJECT_OPENED"
    assert handle_project_backup_command(parser, "abrir missing", "abrir missing", proj)["ok"] is False
    assert handle_project_backup_command(parser, "abrir boom", "abrir boom", proj)["ok"] is False

    # Autosave modos
    assert handle_project_backup_command(parser, "autosave", "autosave", proj)["action"] == "AUTOSAVE_STATUS"
    assert handle_project_backup_command(parser, "autosave off", "autosave off", proj)["mode"] == "OFF"
    assert handle_project_backup_command(parser, "autosave 120", "autosave 120", proj)["mode"] == "INTERVAL_120S"
    assert handle_project_backup_command(parser, "autosave 60", "autosave 60", proj)["mode"] == "INTERVAL_60S"
    assert handle_project_backup_command(parser, "autosave 30", "autosave 30", proj)["mode"] == "INTERVAL_30S"
    assert handle_project_backup_command(parser, "autosave 15", "autosave 15", proj)["mode"] == "INTERVAL_15S"
    assert handle_project_backup_command(parser, "autosave ligar", "autosave ligar", proj)["mode"] == "IMMEDIATE"
    assert handle_project_backup_command(parser, "autosave proximo", "autosave proximo", proj)["mode"] == "dir:1"

    # Backups e restauração
    r_bkps = handle_project_backup_command(parser, "backups", "backups", proj)
    assert r_bkps is not None and r_bkps["ok"] is True and r_bkps["count"] == 1
    assert handle_project_backup_command(parser, "restaurar backup", "restaurar backup", proj)["action"] == "PROJECT_BACKUP_RESTORED"
    assert handle_project_backup_command(parser, "restaurar backup invalido", "restaurar backup invalido", proj)["ok"] is False
    assert handle_project_backup_command(parser, "outro comando", "outro comando", proj) is None
