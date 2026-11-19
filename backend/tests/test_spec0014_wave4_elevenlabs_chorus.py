"""Testes da Onda 4 (Spec 0014) — ElevenLabs, Coros, Âncoras e Políticas de Alinhamento."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Generator, List, Set, Tuple
from unittest.mock import patch

import numpy as np
import pytest
import soundfile as sf

from backend.engine import chorus_alignment_policy as align_pol
from backend.engine.chorus_grouping_policy import (
    build_chorus_word_groups,
    detect_segment_acoustic_onset_samp,
    has_clear_acoustic_valley_across_tracks,
)
from backend.main import state
from backend.models.project import (
    AnchoredEvent,
    AutomationKeyframe,
    DialogueLine,
    ProjectModel,
    StemLayer,
    VoiceTrack,
    WordToken,
)
from backend.services.elevenlabs_anchor_policy import apply_word_timings_preserving_anchors
from backend.services.elevenlabs_context_policy import (
    prepare_elevenlabs_v4_context,
    restore_original_initial_in_words,
)
from backend.services.elevenlabs_segment_policy import (
    heal_track_words_alignment,
    reconstruct_spliced_segment_words,
)

ROOT = Path(__file__).resolve().parent.parent.parent
AUDIO_DIR = ROOT / "assets" / "audio"
CACHE_DIR = ROOT / "assets" / "elevenlabs_cache"


def _snap(dir_path: Path, pattern: str) -> Set[str]:
    return {p.name for p in dir_path.glob(pattern)} if dir_path.exists() else set()


@pytest.fixture(autouse=True)
def isolated_wave4_env() -> Generator[None, None, None]:
    orig_dump = copy.deepcopy(state.project.model_dump())
    orig_path = state.current_project_path
    orig_key = state.elevenlabs._api_key
    audio_before = _snap(AUDIO_DIR, "*.wav")
    cache_before = _snap(CACHE_DIR, "offline_*")
    state.elevenlabs._api_key = ""
    state.open_project("demo")
    state.current_project_path = None
    try:
        yield
    finally:
        state.elevenlabs._api_key = orig_key
        for name in _snap(AUDIO_DIR, "*.wav") - audio_before:
            (AUDIO_DIR / name).unlink(missing_ok=True)
            state.audio_engine._wav_ram_cache.pop(str(AUDIO_DIR / name), None)
        for name in _snap(CACHE_DIR, "offline_*") - cache_before:
            (CACHE_DIR / name).unlink(missing_ok=True)
            state.audio_engine._wav_ram_cache.pop(str(CACHE_DIR / name), None)
        state.project = ProjectModel.model_validate(orig_dump)
        state.current_project_path = orig_path
        state.audio_engine.invalidate_mix_cache()


def _write_tone_wav(path: Path, dur_s: float, freq: float = 260.0, amp: float = 0.25, sr: int = 44100) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = int(round(sr * dur_s))
    t = np.arange(n, dtype=np.float32) / float(sr)
    sig = (amp * np.sin(2.0 * np.pi * freq * t)).astype(np.float32)
    sf.write(str(path), np.column_stack([sig, sig]), sr, subtype="FLOAT")
    return path


# ---------------------------------------------------------------------------
# 1. Coro Multi-Personagem e update_line_text
# ---------------------------------------------------------------------------


def test_update_line_text_splits_a_e_b_and_syncs_chorus_tracks_preserving_timings(tmp_path: Path) -> None:
    svc = state.elevenlabs
    proj = state.project
    scene = proj.acts[0].scenes[0]
    w_ana = _write_tone_wav(tmp_path / "ana.wav", 1.8, 220.0)
    w_joao = _write_tone_wav(tmp_path / "joao.wav", 2.2, 330.0)

    ana_words = [
        WordToken(id="w1", text="Vamos", start_ms=100, end_ms=520),
        WordToken(id="w2", text="agora", start_ms=580, end_ms=1100),
        WordToken(id="w3", text="juntos.", start_ms=1150, end_ms=1750),
    ]
    joao_words = [
        WordToken(id="w1", text="Vamos", start_ms=160, end_ms=640),
        WordToken(id="w2", text="agora", start_ms=700, end_ms=1320),
        WordToken(id="w3", text="juntos.", start_ms=1400, end_ms=2100),
    ]
    line = DialogueLine(
        id="line-coro-upd",
        speaker="ANA, JOAO",
        speakers=["ANA", "JOAO"],
        is_multi_track=True,
        text="Vamos agora juntos.",
        start_ms=0,
        end_ms=2200,
        audio_path=str(w_ana),
        words=[w.model_copy(deep=True) for w in ana_words],
        active_track_id="trk-ana",
        voice_tracks=[
            VoiceTrack(id="trk-ana", speaker="ANA", audio_file_path=str(w_ana), duration_ms=1800, enabled=True, words=ana_words),
            VoiceTrack(id="trk-joao", speaker="JOAO", audio_file_path=str(w_joao), duration_ms=2200, enabled=True, words=joao_words),
        ],
    )
    scene.lines.append(line)

    # 1) Suporte a "ANA E JOAO" + adição apenas de tag [whispers]: preserva timings acústicos das duas faixas
    res_tag = svc.update_line_text(proj, line.id, new_text="[whispers] Vamos agora juntos.", speaker="ANA E JOAO")
    assert res_tag["ok"] is True
    assert line.speakers == ["ANA", "JOAO"]
    assert [(w.start_ms, w.end_ms) for w in line.voice_tracks[0].words] == [(100, 520), (580, 1100), (1150, 1750)]
    assert [(w.start_ms, w.end_ms) for w in line.voice_tracks[1].words] == [(160, 640), (700, 1320), (1400, 2100)]

    # 2) Edição adicionando nova palavra sincroniza todas as faixas sem destruir timings das palavras mantidas
    res_add = svc.update_line_text(proj, line.id, new_text="[whispers] Vamos agora todos juntos.")
    assert res_add["ok"] is True
    for trk in line.voice_tracks:
        assert [w.text for w in trk.words] == ["Vamos", "agora", "todos", "juntos."]
        assert [w.id for w in trk.words] == [w.id for w in line.words]
    assert (line.voice_tracks[0].words[0].start_ms, line.voice_tracks[0].words[0].end_ms) == (100, 520)
    assert (line.voice_tracks[1].words[0].start_ms, line.voice_tracks[1].words[0].end_ms) == (160, 640)

    # 3) Adicionar 3º personagem no coro não sobrescreve speaker das faixas existentes
    res_spk = svc.update_line_text(proj, line.id, new_text=None, speaker="ANA, JOAO E PEDRO")
    assert res_spk["ok"] is True
    assert line.speakers == ["ANA", "JOAO", "PEDRO"]
    assert [t.speaker for t in line.voice_tracks] == ["ANA", "JOAO"]


def test_generate_dialogue_line_chorus_preserves_primary_or_longer_root_and_avoids_clobber(tmp_path: Path) -> None:
    svc = state.elevenlabs
    proj = state.project
    scene = proj.acts[0].scenes[0]
    from backend.models.project import VoiceCastMember
    proj.voice_cast["ANA"] = VoiceCastMember(speaker="ANA", voice_id="vid-ana-w4", voice_name="Ana")
    proj.voice_cast["JOAO"] = VoiceCastMember(speaker="JOAO", voice_id="vid-joao-w4", voice_name="Joao")
    proj.voice_cast["JOÃO"] = VoiceCastMember(speaker="JOÃO", voice_id="vid-joao-w4", voice_name="Joao")

    line = DialogueLine(
        id="line-coro-gen",
        speaker="ANA E JOAO",
        speakers=["ANA", "JOAO"],
        text="Coragem para seguir adiante.",
        start_ms=1000,
        end_ms=3000,
        voice_tracks=[],
    )
    scene.lines.append(line)

    # Mock de síntese offline com durações controladas (ANA=3200ms, JOAO=1800ms)
    durations_by_call = [
        (3200, [("Coragem", 80, 900), ("para", 950, 1400), ("seguir", 1450, 2100), ("adiante.", 2150, 3100)]),
        (1800, [("Coragem", 50, 450), ("para", 480, 750), ("seguir", 780, 1200), ("adiante.", 1230, 1720)]),
        (4500, [("Coragem", 90, 1200), ("para", 1250, 1900), ("seguir", 1950, 3000), ("adiante.", 3050, 4400)]),
    ]
    call_idx = {"n": 0}

    def _fake_local(text: str, voice_id: str, emotion_cue: str, take_seed: int, out_wav_path: Path):
        dur_ms, timings = durations_by_call[min(call_idx["n"], len(durations_by_call) - 1)]
        call_idx["n"] += 1
        _write_tone_wav(out_wav_path, dur_ms / 1000.0)
        return dur_ms, list(timings)

    with patch.object(svc, "_synthesize_expressive_local_take", side_effect=_fake_local):
        # Sem passar speaker em "ANA E JOAO", split_speaker_names resolve para "ANA"
        r_ana = svc.generate_dialogue_line(proj, line_id=line.id, auto_play=False)
        assert r_ana["ok"] is True
        assert r_ana["speaker"] == "ANA"
        ana_audio = line.audio_path
        ana_word_ends = [w.end_ms for w in line.words]
        ana_track_id = line.active_track_id

        # Gera JOAO (1800ms < 3200ms e ANA é primária): line.words e line.audio_path permanecem em ANA!
        r_joao = svc.generate_dialogue_line(proj, line_id=line.id, speaker="JOAO", auto_play=False)
        assert r_joao["ok"] is True
        assert line.audio_path == ana_audio
        assert [w.end_ms for w in line.words] == ana_word_ends
        assert line.active_track_id == ana_track_id
        assert line.last_generated_speaker == "JOAO"
        assert line.end_ms == line.start_ms + 3200
        assert len(line.voice_tracks) == 2

        # Mesmo que JOAO fique mais longo (4500ms), ANA continua primária e line.audio_path/words ficam em ANA,
        # enquanto line.end_ms expande para 4500ms!
        r_joao_long = svc.generate_dialogue_line(proj, line_id=line.id, speaker="JOAO", force_new_take=True, auto_play=False)
        assert r_joao_long["ok"] is True
        assert line.audio_path == ana_audio
        assert [w.end_ms for w in line.words] == ana_word_ends
        assert line.end_ms == line.start_ms + 4500

        # Quando outra faixa habilitada tem duração maior e active_track está na faixa mais curta,
        # regenerar a faixa curta não sobrescreve line.words/audio_path (ancora raiz na faixa mais longa)
        line.active_track_id = next(t.id for t in line.voice_tracks if t.speaker == "JOAO")
        trk_ana = next(t for t in line.voice_tracks if t.speaker == "ANA")
        trk_ana.duration_ms = 5200
        call_idx["n"] = 1  # próxima síntese retorna 1800ms
        r_joao_short = svc.generate_dialogue_line(proj, line_id=line.id, speaker="JOAO", force_new_take=True, auto_play=False)
        assert r_joao_short["ok"] is True
        assert line.audio_path == ana_audio
        assert line.active_track_id == trk_ana.id
        assert [w.end_ms for w in line.words] == ana_word_ends

        # Cenário extra: len(voice_tracks) >= len(speakers) com faixa de outro speaker (CORVO) não sobrescreve active_track (ANA)
        corvo_wav = _write_tone_wav(tmp_path / "corvo.wav", 2.0)
        line.voice_tracks = [
            line.voice_tracks[0],  # ANA (active)
            VoiceTrack(id="trk-corvo", speaker="CORVO", audio_file_path=str(corvo_wav), duration_ms=2000, enabled=True),
        ]
        assert len(line.voice_tracks) == len(line.speakers) == 2
        r_joao_new = svc.generate_dialogue_line(proj, line_id=line.id, speaker="JOÃO", force_new_take=True, auto_play=False)
        assert r_joao_new["ok"] is True
        assert len(line.voice_tracks) == 3
        assert any(t.speaker == "ANA" and t.audio_file_path == ana_audio for t in line.voice_tracks)
        assert any(t.speaker == "CORVO" and t.audio_file_path == str(corvo_wav) for t in line.voice_tracks)
        assert any(t.speaker == "JOÃO" for t in line.voice_tracks)


# ---------------------------------------------------------------------------
# 2. Preservação de anchor_word_id e Regeneração de Trecho
# ---------------------------------------------------------------------------


def test_apply_word_timings_prioritizes_anchored_occurrence_for_repeated_words() -> None:
    scene = state.project.acts[0].scenes[0]
    line = DialogueLine(
        id="line-rep-anchor",
        speaker="NARRADOR",
        text="não fale não",
        start_ms=1000,
        end_ms=2500,
        words=[
            WordToken(id="w-nao-1", text="não", start_ms=1050, end_ms=1300),
            WordToken(id="w-fale", text="fale", start_ms=1350, end_ms=1700),
            WordToken(id="w-nao-2", text="não", start_ms=1750, end_ms=2100),
        ],
    )
    ev = AnchoredEvent(
        id="ev-rep",
        name="Impacto",
        scene_id=scene.id,
        layer=StemLayer.SFX,
        asset_path="dummy.wav",
        anchor_word_id="w-nao-2",
        automation_keyframes=[AutomationKeyframe(id="kf-rep-1", anchor_word_id="w-nao-2", pan=-0.5)],
    )
    scene.scene_events = [ev]

    # 1) Mesma contagem de repetições: mantém a âncora na 2ª ocorrência ("w-nao-2")
    apply_word_timings_preserving_anchors(scene, line, [("não", 40, 280), ("fale", 300, 620), ("não", 650, 980)])
    assert [w.id for w in line.words] == ["w-nao-1", "w-fale", "w-nao-2"]
    assert ev.anchor_word_id == "w-nao-2"

    # 2) Redução de repetições (apenas 1 "não"): prioriza explicitamente w-nao-2 (ancorado) sobre w-nao-1!
    apply_word_timings_preserving_anchors(scene, line, [("não", 50, 320), ("fale", 350, 700)])
    assert line.words[0].id == "w-nao-2"
    assert ev.anchor_word_id == "w-nao-2"
    assert ev.automation_keyframes[0].anchor_word_id == "w-nao-2"


def test_regenerate_segment_applies_lexicon_and_speed_override(tmp_path: Path) -> None:
    svc = state.elevenlabs
    proj = state.project
    scene = proj.acts[0].scenes[0]
    proj.settings.pronunciation_lexicon = {"Echosphere": "Eco-esfera", "Studio": "Estúdio"}

    base_wav = _write_tone_wav(tmp_path / "base_lex.wav", 2.5)
    line = DialogueLine(
        id="line-seg-lex",
        speaker="NARRADOR",
        text="Bem-vindo ao Echosphere Studio hoje.",
        start_ms=0,
        end_ms=2500,
        audio_path=str(base_wav),
        speed_override=None,
        words=[
            WordToken(id="lw0", text="Bem-vindo", start_ms=50, end_ms=500),
            WordToken(id="lw1", text="ao", start_ms=550, end_ms=800),
            WordToken(id="lw2", text="Echosphere", start_ms=850, end_ms=1450),
            WordToken(id="lw3", text="Studio", start_ms=1500, end_ms=2000),
            WordToken(id="lw4", text="hoje.", start_ms=2050, end_ms=2450),
        ],
    )
    scene.lines.append(line)

    captured_texts: List[str] = []
    orig_synth = svc._synthesize_expressive_local_take

    def _spy_synth(text: str, voice_id: str, emotion_cue: str, take_seed: int, out_wav_path: Path):
        captured_texts.append(text)
        return orig_synth(text, voice_id, emotion_cue, take_seed, out_wav_path)

    with patch.object(svc, "_synthesize_expressive_local_take", side_effect=_spy_synth):
        res_normal = svc.regenerate_line_segment(proj, line.id, "lw2", "lw3")
        assert res_normal["ok"] is True
        assert captured_texts[-1] == "Eco-esfera Estúdio"
        normal_sig, _ = sf.read(res_normal["segment_cache_path"], dtype="float32")

        # Restaura WAV base e aplica speed_override=1.25 -> trecho fica fisicamente mais rápido e hash muda
        line.audio_path = str(base_wav)
        line.voice_tracks[0].audio_file_path = str(base_wav)
        line.speed_override = 1.25
        res_fast = svc.regenerate_line_segment(proj, line.id, "lw2", "lw3")
        assert res_fast["ok"] is True
        assert res_fast["cache_hash"] != res_normal["cache_hash"]
        fast_sig, _ = sf.read(res_fast["segment_cache_path"], dtype="float32")
        assert fast_sig.shape[0] < int(normal_sig.shape[0] * 0.90)


def test_heal_alignment_preserves_long_leading_pause_and_fixes_real_desync() -> None:
    # Pausa inicial longa válida (1800ms dentro de áudio de 4500ms): NÃO deve deslocar!
    valid_words = [
        WordToken(id="w0", text="Olá", start_ms=3800, end_ms=4300),
        WordToken(id="w1", text="mundo.", start_ms=4400, end_ms=5100),
    ]
    heal_track_words_alignment(valid_words, valid_words, line_start_ms=2000, base_abs_ms=2000, src_dur_ms=4500)
    assert valid_words[0].start_ms == 3800
    assert valid_words[1].end_ms == 5100

    # Defasagem real (palavras antes de base_abs_ms após ripple): deve realinhar!
    stale_words = [
        WordToken(id="w0", text="Olá", start_ms=80, end_ms=500),
        WordToken(id="w1", text="mundo.", start_ms=550, end_ms=1100),
    ]
    heal_track_words_alignment(stale_words, [], line_start_ms=5000, base_abs_ms=5000, src_dur_ms=2000)
    assert stale_words[0].start_ms == 5080
    assert stale_words[1].start_ms > stale_words[0].end_ms


def test_regenerate_segment_no_id_mixing_proportional_anchors_and_negative_delta_monotonicity(tmp_path: Path) -> None:
    svc = state.elevenlabs
    proj = state.project
    scene = proj.acts[0].scenes[0]

    # 1) Faixa secundária em coro NÃO mistura IDs de line.words com track.words nem muta âncoras da cena
    wav_a = _write_tone_wav(tmp_path / "prim.wav", 2.0)
    wav_b = _write_tone_wav(tmp_path / "sec.wav", 2.0)
    line_words = [
        WordToken(id="lw-0", text="um", start_ms=1000, end_ms=1300),
        WordToken(id="lw-1", text="dois", start_ms=1350, end_ms=1700),
        WordToken(id="lw-2", text="três", start_ms=1750, end_ms=2100),
        WordToken(id="lw-3", text="quatro", start_ms=2150, end_ms=2500),
    ]
    sec_words = [
        WordToken(id="tw-0", text="um", start_ms=1000, end_ms=1300),
        WordToken(id="tw-1", text="dois", start_ms=1350, end_ms=1700),
        WordToken(id="tw-2", text="três", start_ms=1750, end_ms=2100),
        WordToken(id="tw-3", text="quatro", start_ms=2150, end_ms=2500),
    ]
    line = DialogueLine(
        id="line-sec-mix",
        speaker="ANA, JOAO",
        speakers=["ANA", "JOAO"],
        is_multi_track=True,
        text="um dois três quatro",
        start_ms=1000,
        end_ms=3000,
        audio_path=str(wav_a),
        words=[w.model_copy(deep=True) for w in line_words],
        active_track_id="trk-ana",
        voice_tracks=[
            VoiceTrack(id="trk-ana", speaker="ANA", audio_file_path=str(wav_a), duration_ms=2000, enabled=True, words=[w.model_copy(deep=True) for w in line_words]),
            VoiceTrack(id="trk-joao", speaker="JOAO", audio_file_path=str(wav_b), duration_ms=2000, enabled=True, words=sec_words),
        ],
    )
    scene.lines.append(line)
    ev_anchor = AnchoredEvent(id="ev-sec", name="Sino", scene_id=scene.id, layer=StemLayer.SFX, asset_path="x.wav", anchor_word_id="lw-2")
    scene.scene_events = [ev_anchor]

    res_sec = svc.regenerate_line_segment(proj, line.id, "lw-1", "lw-2", speaker="JOAO")
    assert res_sec["ok"] is True
    trk_joao = next(t for t in line.voice_tracks if t.speaker == "JOAO")
    assert trk_joao.words[0].id == "tw-0"
    assert trk_joao.words[-1].id == "tw-3"
    assert not any(w.id.startswith("lw-") for w in trk_joao.words)
    assert [w.id for w in line.words] == ["lw-0", "lw-1", "lw-2", "lw-3"]
    assert ev_anchor.anchor_word_id == "lw-2"

    # 2) Realocação proporcional de âncoras perdidas no trecho regenerado (não joga tudo em fallback_start)
    six_words = [
        WordToken(id=f"pw-{idx}", text=txt, start_ms=1000 + idx * 300, end_ms=1250 + idx * 300)
        for idx, txt in enumerate(["um", "dois", "três", "quatro", "cinco", "seis"])
    ]
    wav_prop = _write_tone_wav(tmp_path / "prop.wav", 2.0)
    line_prop = DialogueLine(
        id="line-prop-anch",
        speaker="ANA",
        speakers=["ANA"],
        text="um dois três quatro cinco seis",
        start_ms=1000,
        end_ms=3000,
        audio_path=str(wav_prop),
        words=[w.model_copy(deep=True) for w in six_words],
    )
    scene.lines.append(line_prop)
    ev_end = AnchoredEvent(
        id="ev-prop",
        name="Trovao",
        scene_id=scene.id,
        layer=StemLayer.SFX,
        asset_path="x.wav",
        anchor_word_id="pw-5",
        automation_keyframes=[AutomationKeyframe(id="kf-prop-1", anchor_word_id="pw-3", pan=0.8)],
    )
    scene.scene_events = [ev_end]

    def _fake_short_renamed(text: str, voice_id: str, emotion_cue: str, take_seed: int, out_wav_path: Path):
        _write_tone_wav(out_wav_path, 0.45)
        return 450, [("alfa", 20, 140), ("beta", 160, 280), ("gama", 300, 420)]

    with patch.object(svc, "_synthesize_expressive_local_take", side_effect=_fake_short_renamed):
        res_prop = svc.regenerate_line_segment(proj, line_prop.id, "pw-0", "pw-5", speaker="ANA", force_new_take=True)
    assert res_prop["ok"] is True
    assert len(line_prop.words) == 3
    # pw-5 (índice 5/5) mapeia proporcionalmente para o último token ("gama", índice 2/2), não para "alfa"!
    assert ev_end.anchor_word_id == line_prop.words[2].id
    # pw-3 (índice 3/5 -> round(3*2/5)=1) mapeia proporcionalmente para o meio ("beta", índice 1/2)
    assert ev_end.automation_keyframes[0].anchor_word_id == line_prop.words[1].id

    # 3) Monotonicidade estrita e clamp >= base_abs_ms com delta_ms muito negativo
    all_w, _, _ = reconstruct_spliced_segment_words(
        base_words=line_words,
        i=1,
        j=1,
        seg_timings=[("dois", 20, 100)],
        base_abs_ms=1000,
        mid_start_ms=300.0,
        trim_s_ms=0,
        delta_ms=-2500,
        anchored_ids=set(),
        id_prefix="seg-",
    )
    for idx, tok in enumerate(all_w):
        assert tok.start_ms >= 1000
        assert tok.end_ms >= tok.start_ms + 40
        if idx > 0:
            assert tok.start_ms >= all_w[idx - 1].end_ms


# ---------------------------------------------------------------------------
# 3. Políticas de Coro (grouping e alignment)
# ---------------------------------------------------------------------------


def test_chorus_onset_and_valley_support_whispers_and_evaluate_remaining_tracks() -> None:
    sr = 44100
    # Sussurro suave (amp=0.011 -> peak_rms ~0.0078, muito abaixo do piso antigo 0.028) começando em 100ms
    n = int(sr * 0.45)
    t = np.arange(n, dtype=np.float32) / float(sr)
    onset_true = int(sr * 0.100)
    whisper = np.zeros((n, 2), dtype=np.float32)
    whisper[onset_true:, :] = (0.011 * np.sin(2.0 * np.pi * 320.0 * t[onset_true:]))[:, None]
    detected = detect_segment_acoustic_onset_samp(whisper, sr, expected_samp=int(sr * 0.010))
    assert abs(detected - onset_true) <= int(sr * 0.025)

    # Vale silencioso em sussurro suave: detecta vale real e rejeita fonação contínua
    w_toks = [
        WordToken(id="w0", text="psiu", start_ms=0, end_ms=180),
        WordToken(id="w1", text="calma", start_ms=260, end_ms=440),
    ]
    whisper_gap = np.zeros((int(sr * 0.50), 2), dtype=np.float32)
    t2 = np.arange(whisper_gap.shape[0], dtype=np.float32) / float(sr)
    whisper_gap[: int(sr * 0.17), :] = (0.011 * np.sin(2.0 * np.pi * 280.0 * t2[: int(sr * 0.17)]))[:, None]
    whisper_gap[int(sr * 0.27) :, :] = (0.011 * np.sin(2.0 * np.pi * 280.0 * t2[int(sr * 0.27) :]))[:, None]
    assert has_clear_acoustic_valley_across_tracks(sr, [whisper_gap], [w_toks], s0=0, w_idx=0) is True

    whisper_cont = (0.011 * np.sin(2.0 * np.pi * 280.0 * t2))[:, None]
    whisper_cont = np.hstack([whisper_cont, whisper_cont])
    assert has_clear_acoustic_valley_across_tracks(sr, [whisper_cont], [w_toks], s0=0, w_idx=0) is False

    # Faixa 0 tem menos palavras, Faixa 1 tem fonação contínua -> NÃO retorna True precoce!
    short_toks = [WordToken(id="s0", text="psiu", start_ms=0, end_ms=180)]
    assert has_clear_acoustic_valley_across_tracks(sr, [whisper_gap, whisper_cont], [short_toks, w_toks], s0=0, w_idx=0) is False


def test_build_chorus_word_groups_caps_max_4_words_even_with_proclitics() -> None:
    words = [
        WordToken(id=f"p{k}", text=txt, start_ms=k * 150, end_ms=k * 150 + 140)
        for k, txt in enumerate(["e", "de", "a", "do", "com", "que", "para", "mundo."])
    ]
    groups = build_chorus_word_groups(words, 0, len(words) - 1, technique="SUBBLOCKS")
    assert len(groups) >= 2
    assert all((b - a + 1) <= 4 for a, b in groups)


def test_find_phrase_valley_cut_sample_overlap_and_warp_strictly_increasing_in_pts() -> None:
    sr = 44100
    n = int(sr * 2.5)
    t = np.arange(n, dtype=np.float32) / float(sr)
    sig = np.zeros((n, 2), dtype=np.float32)
    # Frase 1 ativa 1000..1260ms, silêncio real 1260..1380ms, Frase 2 ativa 1380..1800ms
    sig[int(sr * 1.0) : int(sr * 1.26), :] = (0.25 * np.sin(2.0 * np.pi * 220.0 * t[int(sr * 1.0) : int(sr * 1.26)]))[:, None]
    sig[int(sr * 1.38) : int(sr * 1.80), :] = (0.25 * np.sin(2.0 * np.pi * 330.0 * t[int(sr * 1.38) : int(sr * 1.80)]))[:, None]

    # Sobreposição severa: prev_end_ms (2000) > next_start_ms (1400) + 125
    cut = align_pol.find_phrase_valley_cut_sample(sig, sr, 1000.0, 2000.0, 1400.0, 1800.0)
    cut_ms = cut * 1000.0 / sr
    assert 1000.0 <= cut_ms <= 1800.0
    win = int(sr * 0.010)
    rms_cut = float(np.sqrt(np.mean(sig[max(0, cut - win) : cut + win] ** 2)))
    assert rms_cut < 0.005

    # warp_phrase_by_internal_subblocks garante in_pts estritamente crescente antes de n_in
    phrase = (0.2 * np.sin(2.0 * np.pi * 220.0 * np.arange(sr, dtype=np.float32) / sr))[:, None]
    phrase = np.hstack([phrase, phrase])
    captured_in: List[List[int]] = []
    orig_wsola = align_pol._wsola_piecewise_stereo

    def _spy_wsola(seg, sample_rate, in_anchors, out_anchors):
        captured_in.append(list(in_anchors))
        return orig_wsola(seg, sample_rate, in_anchors, out_anchors)

    with patch.object(align_pol, "_wsola_piecewise_stereo", side_effect=_spy_wsola):
        warped, out_pts = align_pol.warp_phrase_by_internal_subblocks(
            phrase, sr, [0, 22050, sr, sr], [0, 24000, 42000, 46000]
        )
    assert len(captured_in) == 1
    in_pts = captured_in[0]
    assert in_pts[0] == 0 and in_pts[-1] == sr
    assert all(a < b for a, b in zip(in_pts, in_pts[1:]))
    assert np.all(np.isfinite(warped))
    assert len(out_pts) == 4


# ---------------------------------------------------------------------------
# 4. Restauração Inicial e Voice Design em Inglês
# ---------------------------------------------------------------------------


def test_restore_original_initial_handles_spaced_punctuation_omitted_by_api() -> None:
    # Caso 1: travessão separado por espaço omitido pelo alinhamento da API
    raw = "— e agora vamos embora."
    payload, _, _, restored = prepare_elevenlabs_v4_context(raw, "Bom...", None)
    assert payload == "— E agora vamos embora."
    out = restore_original_initial_in_words([("E", 0, 120), ("agora", 140, 320), ("vamos", 340, 560)], raw, restored)
    assert out[0][0] == "e"

    # Caso 2: múltiplas pontuações separadas antes da 1ª palavra
    raw2 = "— ... — seja gentil."
    _, _, _, restored2 = prepare_elevenlabs_v4_context(raw2, "Bom...", None)
    out2 = restore_original_initial_in_words([("Seja", 0, 200), ("gentil.", 220, 500)], raw2, restored2)
    assert out2[0][0] == "seja"

    # Caso 3: aspas iniciais removidas pela API no alinhamento
    raw3 = '"seja por escolha"'
    _, _, _, restored3 = prepare_elevenlabs_v4_context(raw3, "Bom...", None)
    out3 = restore_original_initial_in_words([("Seja", 0, 200), ("por", 220, 340)], raw3, restored3)
    assert out3[0][0] == "seja"


def test_voice_design_uses_english_and_safe_retry_detects_english_male_prompts() -> None:
    svc = state.elevenlabs
    json_minor = json.dumps(
        {
            "idade": 10,
            "tipo_voz_classif": "Infantil",
            "idioma_nativo": "Português (Brasil) — Carioca",
            "textura": ["Cristalina"],
            "emocoes": ["Alegria"],
        },
        ensure_ascii=False,
    )
    desc, safe_retry, sanitized = svc._normalize_and_sanitize_voice_design_prompt(json_minor)
    assert sanitized is True
    assert "young adult" in desc.lower()
    assert "crystalline" in desc.lower()
    assert "infantil" not in desc.lower()
    assert "child" not in desc.lower()
    assert 25 <= len(safe_retry) <= 950

    # Prompts em inglês sem gender explícito: reconhece male/man/boy com fronteira de palavra
    for male_prompt in (
        "Adult male voice with deep baritone resonance for dark mystery.",
        "Warm old man telling bedside stories slowly.",
        "Energetic young boy voice exploring the forest.",
    ):
        _, retry_m, _ = svc._normalize_and_sanitize_voice_design_prompt(male_prompt)
        assert re.search(r"\bmale\b", retry_m.lower()), retry_m
        assert not re.search(r"\bfemale\b", retry_m.lower()), retry_m

    # Sem falso positivo em female / woman / human
    for female_prompt in (
        "Adult female voice with calm crystalline timbre for narration.",
        "Gentle old woman speaking with human warmth and romantic softness.",
    ):
        _, retry_f, _ = svc._normalize_and_sanitize_voice_design_prompt(female_prompt)
        assert re.search(r"\bfemale\b", retry_f.lower()), retry_f
        assert not re.search(r"\bmale\b", retry_f.lower()), retry_f
