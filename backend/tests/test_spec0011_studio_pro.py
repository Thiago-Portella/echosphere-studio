# Role: controller
"""Testes automatizados da Spec 0011: Automação Elástica, Higiene Híbrida e Exportação Broadcast."""

from __future__ import annotations

import copy
import gc
from pathlib import Path
from typing import Generator
import numpy as np
import pytest
import soundfile as sf
import wx

import backend.main as bm
from backend.engine.broadcast_chapter_policy import extract_scene_chapters
from backend.engine.dialogue_hygiene_policy import apply_realtime_dialogue_hygiene, resolve_effective_hygiene_mode
from backend.engine.elastic_automation_policy import apply_elastic_automation_to_signal, resolve_event_keyframes_ms
from backend.engine.export_service import ExportDelivery, ExportFormat, ExportScope, ExportService
from backend.models.project import AnchoredEvent, ProjectModel, Scene, StemLayer, WordToken
from backend.services.studio_pro_service import cycle_or_set_line_hygiene, preview_automation_ramp, upsert_event_automation_keyframe
from ui_wx.controller import StudioController
from ui_wx.dialogs.automation_keyframe_dialog import AutomationKeyframeDialog
from ui_wx.dialogs.export_dialog import ExportProjectDialog
from ui_wx.dialogs.publication_metadata_dialog import PublicationMetadataDialog
from ui_wx.main_frame import EchosphereMainFrame


@pytest.fixture
def isolated_pro_env(tmp_path: Path) -> Generator[Path, None, None]:
    orig_dump = copy.deepcopy(bm.state.project.model_dump())
    orig_path = bm.state.current_project_path
    orig_undo = copy.deepcopy(bm.state.undo_stack)
    orig_redo = copy.deepcopy(bm.state.redo_stack)
    try:
        bm.state.open_project("demo")
        bm.state.current_project_path = None
        bm.state.undo_stack.clear()
        bm.state.redo_stack.clear()
        yield tmp_path
    finally:
        bm.state.project = ProjectModel.model_validate(orig_dump)
        bm.state.current_project_path = orig_path
        bm.state.undo_stack = orig_undo
        bm.state.redo_stack = orig_redo


def _write_stereo_tone(path: Path, sr: int = 44100, sec: float = 4.0) -> None:
    n = int(sr * sec)
    t = np.arange(n, dtype=np.float32) / float(sr)
    sig = (0.28 * np.sin(2.0 * np.pi * 400.0 * t) + 0.22 * np.sin(2.0 * np.pi * 6000.0 * t)).astype(np.float32)
    sf.write(str(path), np.column_stack([sig, sig]).astype(np.float32), sr)


def test_scenario_1_elastic_automation_follows_ripple_and_filters_signal(isolated_pro_env: Path) -> None:
    sr = bm.state.audio_engine.sr
    music_wav = isolated_pro_env / "bg_music.wav"
    _write_stereo_tone(music_wav, sr=sr, sec=5.0)
    sc = bm.state.project.acts[0].scenes[0]
    ln = sc.lines[0]
    assert len(ln.words) >= 2
    target_w = ln.words[1]
    old_start = target_w.start_ms
    evt = AnchoredEvent(
        id="evt-music-auto", name="Música: Suspense", layer=StemLayer.MUSIC,
        asset_path=str(music_wav), anchor_word_id=ln.words[0].id, scene_id=sc.id,
        duration_ms=5000, gain_db=0.0, loop_scene=False,
    )
    sc.scene_events.append(evt)
    res = upsert_event_automation_keyframe(
        bm.state.project, bm.state.audio_engine, event_id=evt.id,
        word_id=target_w.id, line_id=ln.id, ramp_ms=400, curve="S_CURVE",
        target_gain_db=-14.0, lowpass_hz=800.0,
    )
    assert res["ok"] is True
    assert len(evt.automation_keyframes) == 1

    raw, _ = sf.read(str(music_wav), dtype="float32")
    w_map = {w.id: w.start_ms for w in ln.words}
    l_map = {ln.id: ln.start_ms}
    kfs_before = resolve_event_keyframes_ms(evt, w_map, l_map, ln.words[0].start_ms, ln.words[0].start_ms + 5000)
    proc = apply_elastic_automation_to_signal(raw, sr, evt.gain_db, evt.pan, None, kfs_before)
    assert proc.shape == raw.shape and np.all(np.isfinite(proc))
    rms_early = float(np.sqrt(np.mean(proc[: sr // 5] ** 2)))
    rms_late = float(np.sqrt(np.mean(proc[-sr // 2 :] ** 2)))
    assert rms_late < rms_early * 0.35

    # Ripple na primeira palavra move o tempo absoluto do keyframe junto com target_w
    bm.state.audio_engine.delete_word_or_selection_with_ripple(bm.state.project, word_id=ln.words[0].id)
    assert target_w.start_ms < old_start
    w_map_after = {w.id: w.start_ms for w in ln.words}
    kfs_after = resolve_event_keyframes_ms(evt, w_map_after, l_map, ln.start_ms, ln.start_ms + 5000)
    assert kfs_after[0]["abs_ms"] == target_w.start_ms

    prev_res = preview_automation_ramp(bm.state.project, bm.state.audio_engine, evt.id)
    assert prev_res["ok"] is True and prev_res["samples"] > 0


def test_scenario_2_hybrid_dialogue_hygiene_inheritance_and_room_tone(isolated_pro_env: Path) -> None:
    sr = 44100
    n = int(sr * 1.4)
    t = np.arange(n, dtype=np.float32) / float(sr)
    sig = np.zeros((n, 2), dtype=np.float32)
    # Palavra 1: 0.05s..0.35s | Respiração inter-palavras: 0.42s..0.60s | Buraco digital: 0.65s..0.85s | Palavra 2: 0.90s..1.25s
    sig[int(sr * 0.05) : int(sr * 0.35)] = 0.25 * np.sin(2 * np.pi * 320 * t[int(sr * 0.05) : int(sr * 0.35)])[:, None]
    sig[int(sr * 0.42) : int(sr * 0.60)] = 0.08 * np.sin(2 * np.pi * 900 * t[int(sr * 0.42) : int(sr * 0.60)])[:, None]
    sig[int(sr * 0.90) : int(sr * 1.25)] = 0.25 * np.sin(2 * np.pi * 320 * t[int(sr * 0.90) : int(sr * 1.25)])[:, None]
    # Ruído ambiente leve na cauda para extração de footprint de room tone
    sig[int(sr * 1.28) : int(sr * 1.39)] = 0.002 * np.sin(2 * np.pi * 110 * t[int(sr * 1.28) : int(sr * 1.39)])[:, None]

    words = [
        WordToken(id="w1", text="oi", start_ms=50, end_ms=350),
        WordToken(id="w2", text="mundo", start_ms=900, end_ms=1250),
    ]
    assert resolve_effective_hygiene_mode("INHERIT", {"breath_hygiene_mode": "NATURAL"}, "SMOOTH") == "NATURAL"
    assert resolve_effective_hygiene_mode("OFF", {"breath_hygiene_mode": "CLEAN"}, "SMOOTH") == "OFF"

    raw_off = apply_realtime_dialogue_hygiene(sig, sr, words, 0, "OFF", auto_room_tone=True)
    clean_24 = apply_realtime_dialogue_hygiene(sig, sr, words, 0, "CLEAN", auto_room_tone=True)
    assert raw_off.shape == clean_24.shape == sig.shape
    breath_rms_off = float(np.sqrt(np.mean(raw_off[int(sr * 0.45) : int(sr * 0.56)] ** 2)))
    breath_rms_clean = float(np.sqrt(np.mean(clean_24[int(sr * 0.45) : int(sr * 0.56)] ** 2)))
    assert breath_rms_clean < breath_rms_off * 0.25
    # Lacuna digital entre 0.68s e 0.82s deve conter room tone contínuo (> 0)
    hole_peak = float(np.max(np.abs(clean_24[int(sr * 0.68) : int(sr * 0.82)])))
    assert hole_peak > 1e-5

    sc = bm.state.project.acts[0].scenes[0]
    ln = sc.lines[0]
    r1 = cycle_or_set_line_hygiene(bm.state.project, bm.state.audio_engine, line_id=ln.id, mode="CLEAN")
    assert r1["ok"] is True and ln.hygiene_mode == "CLEAN"


def test_scenario_3_publication_metadata_bwf_wav_mp3_and_flac_chapters(isolated_pro_env: Path) -> None:
    sc1 = bm.state.project.acts[0].scenes[0]
    sc2 = Scene(id="scene-ch-2", title="O Desfecho", lines=[copy.deepcopy(sc1.lines[0])])
    sc2.lines[0].id = "line-ch-2"
    sc2.lines[0].start_ms = sc1.lines[-1].end_ms + 800
    sc2.lines[0].end_ms = sc2.lines[0].start_ms + 1500
    bm.state.project.acts[0].scenes = [sc1, sc2]
    bm.api_update_publication_metadata(
        bm.PublicationMetadataRequest(
            title="Crônicas de Estúdio", author="Marlon", director="Ana",
            series="Série Teste", episode=3, year=2026, copyright="CC-BY",
            synopsis="Episódio piloto", embed_chapters=True, default_hygiene_mode="SMOOTH",
        )
    )
    assert len(extract_scene_chapters([sc1, sc2])) == 2

    svc = ExportService(sample_rate=bm.state.audio_engine.sr)
    out_dir = isolated_pro_env / "broadcast_out"
    for fmt in (ExportFormat.WAV_24, ExportFormat.MP3, ExportFormat.FLAC):
        res = svc.export_project(
            bm.state.project, bm.state.audio_engine, scope=ExportScope.ENTIRE_STORY,
            delivery=ExportDelivery.MASTER_STEREO, audio_format=fmt,
            export_subtitles=False, embed_chapters=True, output_dir=str(out_dir / fmt.value),
        )
        assert res["ok"] is True and res["chapters_count"] == 2
        f_path = Path(res["files"][0]["path"])
        raw = f_path.read_bytes()
        if fmt == ExportFormat.WAV_24:
            assert b"bext" in raw and b"cue " in raw and b"labl" in raw
            sig, _ = sf.read(str(f_path), dtype="float32")
            assert sig.shape[0] > 0
        elif fmt == ExportFormat.MP3:
            assert raw[:3] == b"ID3" and b"CTOC" in raw and b"CHAP" in raw
        elif fmt == ExportFormat.FLAC:
            assert raw[:4] == b"fLaC" and b"CHAPTER001=" in raw and b"CHAPTER002NAME=" in raw


def test_scenario_4_palette_commands_sqlite_persistence_and_wx_dialogs(isolated_pro_env: Path, monkeypatch) -> None:
    app = wx.App.Get() or wx.App(redirect=False)
    _ = app
    ctrl = StudioController(app_state=bm.state)
    ctrl.run_generation_sync = True
    frame = EchosphereMainFrame(parent=None, controller=ctrl, debug_mode=True)
    try:
        sc = ctrl.project.acts[0].scenes[0]
        tone_wav = isolated_pro_env / "cmd_music.wav"
        _write_stereo_tone(tone_wav, sr=ctrl.state.audio_engine.sr, sec=2.0)
        sc.scene_events = [
            AnchoredEvent(id="evt-cmd-m", name="Música: Tema", layer=StemLayer.MUSIC, asset_path=str(tone_wav), anchor_word_id=sc.lines[0].words[0].id, scene_id=sc.id, duration_ms=2000)
        ]
        res_auto = bm.run_natural_command(bm.CommandRequest(command="/automacao musica -14db 1.5s"))
        assert res_auto["ok"] is True
        res_hyg = bm.run_natural_command(bm.CommandRequest(command="/respiracao limpa"))
        assert res_hyg["ok"] is True and sc.lines[0].hygiene_mode == "CLEAN"
        res_meta = bm.run_natural_command(bm.CommandRequest(command='/ficha autor="Marlon" serie="Echosphere" episodio=4'))
        assert res_meta["ok"] is True and ctrl.project.settings.publication_author == "Marlon"

        # Verifica roundtrip SQLite completo de automation_keyframes, hygiene_mode e settings de publicação
        slug = bm.state.project_service.project_repo.save_project(ctrl.project, slug="spec0011-roundtrip")
        loaded, _ = bm.state.project_service.project_repo.load_project(slug)
        assert loaded.acts[0].scenes[0].lines[0].hygiene_mode == "CLEAN"
        assert loaded.settings.publication_author == "Marlon"
        loaded_ev = next(e for e in loaded.acts[0].scenes[0].scene_events if e.id == "evt-cmd-m")
        assert len(loaded_ev.automation_keyframes) == 1
        bm.state.project_service.project_repo.delete_project(slug)

        # Valida abertura, silêncio cirúrgico em P no AutomationKeyframeDialog, PublicationMetadataDialog e ExportProjectDialog
        sp = frame.script_panel
        dlg_auto = AutomationKeyframeDialog(frame, ctrl, origin_control=sp.list_ctrl)
        silenced = {"called": False}
        monkeypatch.setattr(ctrl, "silence_announcer", lambda: silenced.__setitem__("called", True))
        dlg_auto._on_preview()
        assert silenced["called"] is True
        dlg_auto._on_close()
        dlg_auto.Destroy()

        dlg_meta = PublicationMetadataDialog(frame, ctrl, origin_control=sp.list_ctrl)
        dlg_meta._on_save()
        dlg_meta.Destroy()

        dlg_exp = ExportProjectDialog(frame, ctrl, origin_control=sp.list_ctrl)
        assert dlg_exp.get_export_payload()["embed_chapters"] is True
        dlg_exp.Destroy()
    finally:
        if getattr(frame, "timer", None) and frame.timer.IsRunning():
            frame.timer.Stop()
        frame.Destroy()
        wx.YieldIfNeeded()
        gc.collect()
