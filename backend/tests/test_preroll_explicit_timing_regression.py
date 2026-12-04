from __future__ import annotations

import copy
import tempfile
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
import soundfile as sf

import backend.main as bm
from backend.engine.audio_engine import AudioEngine
from backend.models.project import (
    Act,
    AnchoredEvent,
    DialogueLine,
    ProjectModel,
    Scene,
    StemLayer,
    WordToken,
)


def _mk_line(
    lid: str,
    speaker: str,
    words_spec: List[tuple[str, str, int, int]],
    start_ms: int,
    end_ms: int,
    audio_path: str = "",
    custom_gap_ms: int | None = None,
    timing_explicitly_set: bool = False,
) -> DialogueLine:
    tokens = [WordToken(id=wid, text=txt, start_ms=ws, end_ms=we) for wid, txt, ws, we in words_spec]
    return DialogueLine(
        id=lid,
        speaker=speaker,
        text=" ".join(t.text for t in tokens),
        audio_path=audio_path,
        start_ms=start_ms,
        end_ms=end_ms,
        words=tokens,
        custom_gap_ms=custom_gap_ms,
        timing_explicitly_set=timing_explicitly_set,
    )


def _write_tone_wav(path: Path, dur_sec: float = 2.0, sr: int = 24000, freq_hz: float = 440.0) -> str:
    n = int(sr * dur_sec)
    t = np.linspace(0.0, dur_sec, n, endpoint=False, dtype=np.float32)
    sig = 0.25 * np.sin(2.0 * np.pi * freq_hz * t)
    stereo = np.stack([sig, sig], axis=1)
    sf.write(str(path), stereo, sr)
    return str(path)


def _snapshot_state() -> tuple[ProjectModel, Any, List[Dict[str, Any]], List[Dict[str, Any]]]:
    return (
        copy.deepcopy(bm.state.project),
        bm.state.current_project_path,
        copy.deepcopy(bm.state.undo_stack),
        copy.deepcopy(bm.state.redo_stack),
    )


def _restore_state(saved: tuple[ProjectModel, Any, List[Dict[str, Any]], List[Dict[str, Any]]]) -> None:
    orig_proj, orig_path, orig_undo, orig_redo = saved
    with bm.state._lock:
        bm.state.project = orig_proj
        bm.state.current_project_path = orig_path
        bm.state.undo_stack = orig_undo
        bm.state.redo_stack = orig_redo
        bm.state.audio_engine.invalidate_mix_cache()
        bm.state._sync_undo_redo_to_sqlite()


def test_first_line_explicit_gap_zero_preserves_negative_music_preroll_on_playback() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        voice_wav = _write_tone_wav(tmp_dir / "voice1.wav", dur_sec=2.0, freq_hz=320.0)
        music_wav = _write_tone_wav(tmp_dir / "music1.wav", dur_sec=4.0, freq_hz=180.0)
        eng = AudioEngine(tmp_dir)
        eng._headless_test_stream_disabled = True

        l1 = _mk_line(
            "ln-1",
            "RAIMUNDA",
            [("w-1", "Eu", 80, 240), ("w-2", "sei", 320, 600)],
            0,
            2000,
            audio_path=voice_wav,
            custom_gap_ms=0,
            timing_explicitly_set=True,
        )
        ev = AnchoredEvent(
            id="evt-mus",
            name="Música: Piano",
            layer=StemLayer.MUSIC,
            asset_path=music_wav,
            anchor_word_id="w-1",
            scene_id="sc-1",
            offset_ms=0,
            entry_mode="OVERLAP",
            pushed_ripple_ms=0,
            loop_scene=True,
        )
        sc = Scene(id="sc-1", title="Cena 1", lines=[l1], scene_events=[ev])
        proj = ProjectModel(
            id="proj-pre-1",
            title="Teste PreRoll 1",
            acts=[Act(id="a1", title="Ato 1", scenes=[sc])],
            selected_scene_id="sc-1",
            selected_line_id="ln-1",
            selected_word_id="w-1",
            cursor_ms=0,
        )

        res_upd = eng.update_anchored_event(proj, ev.id, offset_ms=-1260, auto_preview=False)
        assert res_upd["ok"] is True
        assert ev.offset_ms == -1260
        assert ev.pushed_ripple_ms == 1180
        assert l1.start_ms == 1180
        assert l1.words[0].start_ms == 1260
        assert l1.custom_gap_ms == 1180

        res_line = eng.play_story_from_cursor(proj, mode="LINE_ONLY", line_id=l1.id, word_id="w-1")
        assert res_line["ok"] is True
        assert l1.start_ms == 1180
        assert l1.words[0].start_ms == 1260

        res_cont = eng.play_story_from_cursor(proj, mode="CONTINUOUS", line_id=l1.id, word_id="w-1")
        assert res_cont["ok"] is True
        assert res_cont["cursor_ms"] == 0
        assert l1.start_ms == 1180
        assert l1.words[0].start_ms == 1260


def test_corrupted_saved_first_line_with_explicit_zero_gap_auto_repairs_on_sync() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        voice_wav = _write_tone_wav(tmp_dir / "voice_saved.wav", dur_sec=2.0, freq_hz=300.0)
        music_wav = _write_tone_wav(tmp_dir / "music_saved.wav", dur_sec=4.0, freq_hz=200.0)
        eng = AudioEngine(tmp_dir)
        eng._headless_test_stream_disabled = True

        l1 = _mk_line(
            "ln-saved",
            "RAIMUNDA",
            [("w-saved-1", "Eu", 80, 240), ("w-saved-2", "vejo", 320, 640)],
            0,
            2000,
            audio_path=voice_wav,
            custom_gap_ms=0,
            timing_explicitly_set=True,
        )
        ev = AnchoredEvent(
            id="evt-saved",
            name="Música: Piano",
            layer=StemLayer.MUSIC,
            asset_path=music_wav,
            anchor_word_id="w-saved-1",
            scene_id="sc-saved",
            offset_ms=-1260,
            entry_mode="OVERLAP",
            pushed_ripple_ms=1180,
            loop_scene=True,
        )
        sc = Scene(id="sc-saved", title="Cena 1", lines=[l1], scene_events=[ev])
        proj = ProjectModel(
            id="proj-saved-fix",
            title="Projeto Salvo",
            acts=[Act(id="a1", title="Ato 1", scenes=[sc])],
            selected_scene_id="sc-saved",
            selected_line_id="ln-saved",
            selected_word_id="w-saved-1",
        )

        eng._sync_line_durations_and_prevent_overlap(proj)
        assert l1.start_ms == 1180
        assert l1.words[0].start_ms == 1260
        _, ev_raw_start = eng._resolve_event_raw_start_ms(proj, ev)
        assert ev_raw_start == 0
        assert l1.words[0].start_ms - ev_raw_start == 1260


def test_revert_offset_to_zero_and_remove_anchored_sfx_updates_explicit_custom_gap() -> None:
    saved = _snapshot_state()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            voice_wav = _write_tone_wav(tmp_dir / "voice_rev.wav", dur_sec=1.5, freq_hz=350.0)
            music_wav = _write_tone_wav(tmp_dir / "music_rev.wav", dur_sec=3.0, freq_hz=210.0)
            eng = bm.state.audio_engine
            eng._headless_test_stream_disabled = True

            l1 = _mk_line(
                "ln-rev",
                "RAIMUNDA",
                [("w-rev-1", "Eu", 80, 260), ("w-rev-2", "sei", 320, 620)],
                0,
                1500,
                audio_path=voice_wav,
                custom_gap_ms=0,
                timing_explicitly_set=True,
            )
            sc = Scene(id="sc-rev", title="Cena 1", lines=[l1], scene_events=[])
            proj = ProjectModel(
                id="proj-rev",
                title="Reversao",
                acts=[Act(id="a1", title="Ato 1", scenes=[sc])],
                selected_scene_id="sc-rev",
                selected_line_id="ln-rev",
                selected_word_id="w-rev-1",
            )
            bm.state.project = proj

            ev = eng.anchor_sfx_to_word(
                proj,
                {"name": "Piano", "file_path": music_wav, "duration_ms": 3000},
                word_id="w-rev-1",
                layer=StemLayer.MUSIC,
                offset_ms=-1260,
                entry_mode="OVERLAP",
            )
            assert l1.start_ms == 1180
            assert l1.words[0].start_ms == 1260
            assert l1.custom_gap_ms == 1180

            res_zero = eng.update_anchored_event(proj, ev.id, offset_ms=0, auto_preview=False)
            assert res_zero["ok"] is True
            eng._sync_line_durations_and_prevent_overlap(proj)
            assert l1.start_ms == 0
            assert l1.words[0].start_ms == 80
            assert l1.custom_gap_ms == 0

            res_back = eng.update_anchored_event(proj, ev.id, offset_ms=-1260, auto_preview=False)
            assert res_back["ok"] is True
            assert l1.start_ms == 1180
            assert l1.custom_gap_ms == 1180

            res_rm = bm.remove_anchored_sfx(bm.SfxRemoveRequest(event_id=ev.id, scene_id="sc-rev"))
            assert res_rm["ok"] is True
            assert l1.start_ms == 0
            assert l1.words[0].start_ms == 80
            assert l1.custom_gap_ms == 0
    finally:
        _restore_state(saved)


def test_second_line_explicit_gap_respects_ripple_floor_and_allows_overlap() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        v1 = _write_tone_wav(tmp_dir / "v1.wav", dur_sec=1.0, freq_hz=280.0)
        v2 = _write_tone_wav(tmp_dir / "v2.wav", dur_sec=1.0, freq_hz=360.0)
        sfx_wav = _write_tone_wav(tmp_dir / "sfx.wav", dur_sec=2.5, freq_hz=500.0)
        eng = AudioEngine(tmp_dir)
        eng._headless_test_stream_disabled = True

        l1 = _mk_line("l1", "ANA", [("w1", "Um", 0, 1000)], 0, 1000, audio_path=v1)
        l2 = _mk_line(
            "l2",
            "BETO",
            [("w2", "Dois", 1400, 2400)],
            1400,
            2400,
            audio_path=v2,
            custom_gap_ms=400,
            timing_explicitly_set=True,
        )
        ev_rip = AnchoredEvent(
            id="ev-rip",
            name="SFX: Trovão",
            layer=StemLayer.SFX,
            asset_path=sfx_wav,
            anchor_word_id="w2",
            scene_id="sc-2l",
            offset_ms=-1500,
            entry_mode="RIPPLE",
            pushed_ripple_ms=1500,
        )
        sc = Scene(id="sc-2l", title="Cena 1", lines=[l1, l2], scene_events=[ev_rip])
        proj = ProjectModel(
            id="proj-2l",
            title="Segunda Fala",
            acts=[Act(id="a1", title="Ato 1", scenes=[sc])],
            selected_scene_id="sc-2l",
            selected_line_id="l2",
            selected_word_id="w2",
        )

        eng._sync_line_durations_and_prevent_overlap(proj)
        assert l2.start_ms >= l1.end_ms + 1500

        # Em OVERLAP com pausa negativa explícita, a 2ª fala continua sobrepondo a 1ª fala
        l2_ov = _mk_line(
            "l2-ov",
            "BETO",
            [("w2-ov", "Corta", 700, 1700)],
            700,
            1700,
            audio_path=v2,
            custom_gap_ms=-300,
            timing_explicitly_set=True,
        )
        ev_ov = AnchoredEvent(
            id="ev-ov",
            name="Música: Fundo",
            layer=StemLayer.MUSIC,
            asset_path=sfx_wav,
            anchor_word_id="w2-ov",
            scene_id="sc-ov",
            offset_ms=-500,
            entry_mode="OVERLAP",
            pushed_ripple_ms=0,
        )
        sc_ov = Scene(id="sc-ov", title="Cena Ov", lines=[l1, l2_ov], scene_events=[ev_ov])
        proj_ov = ProjectModel(
            id="proj-ov",
            title="Sobreposicao",
            acts=[Act(id="a1", title="Ato 1", scenes=[sc_ov])],
            selected_scene_id="sc-ov",
            selected_line_id="l2-ov",
            selected_word_id="w2-ov",
        )
        eng._sync_line_durations_and_prevent_overlap(proj_ov)
        assert l2_ov.start_ms == 700
        assert l2_ov.custom_gap_ms == -300
