"""Testes ponta a ponta e propriedades matemáticas da Spec 0013."""

from __future__ import annotations

import hashlib
import math
from pathlib import Path
import tempfile

from hypothesis import HealthCheck, given, settings as hyp_settings, strategies as st
import numpy as np
import soundfile as sf
import wx

from backend.engine.audio_engine import AudioEngine
from backend.engine.dialogue_leveler_policy import (
    apply_pronunciation_lexicon,
    comp_word_range_between_takes,
    compute_dramatic_auto_level_gain,
    splice_intra_line_word_pause,
)
from backend.engine.export_service import ExportService
from backend.engine.mix_anomaly_inspector_policy import apply_master_bus_stage, scan_mix_anomalies_and_preflight
from backend.engine.scene_convolution_policy import (
    apply_distance_air_absorption,
    apply_scene_ir_convolution,
    build_synthetic_scene_ir,
    compute_distance_acoustic_send,
)
from backend.engine.sfx_surgical_dsp_policy import apply_surgical_sfx_transform, build_sfx_sidechain_duck_envelope
from backend.engine.subtitle_formatter_policy import build_subtitles_srt, build_subtitles_vtt
from backend.main import state
from backend.models.project import (
    Act,
    AnchoredEvent,
    DialogueLine,
    PluginInstance,
    ProjectModel,
    Scene,
    SpatialPreset,
    StemLayer,
    VoiceCastMember,
    VoiceTrack,
    WordToken,
)
from backend.services.echopack_archive_service import (
    export_portable_echopack,
    import_cast_bible_from_project,
    import_portable_echopack,
)
from backend.services.workstation_pro_service import (
    adjust_contextual_word_or_line_timing,
    auto_level_project_dialogues,
    comp_selected_words_from_take,
    inspect_mix_anomalies,
    run_preflight_check,
    toggle_ab_comparison_slot,
    update_master_bus_config,
)


def _tone_stereo(sr: int = 44100, dur_s: float = 0.6, freq: float = 220.0, amp: float = 0.25) -> np.ndarray:
    t = np.linspace(0.0, dur_s, int(sr * dur_s), endpoint=False, dtype=np.float32)
    s = (amp * np.sin(2.0 * math.pi * freq * t)).astype(np.float32)
    return np.column_stack([s, s]).astype(np.float32)


def test_exemplo_concreto_de_uso_spec0013() -> None:
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        v_wav = base / "elena.wav"
        e_wav = base / "trovao.wav"
        sf.write(str(v_wav), _tone_stereo(dur_s=0.5, freq=210.0, amp=0.05), 44100)
        sf.write(str(e_wav), _tone_stereo(dur_s=1.0, freq=95.0, amp=0.45), 44100)

        project = ProjectModel(
            voice_cast={"ELENA": VoiceCastMember(speaker="ELENA", voice_id="v_elena", voice_name="Elena")},
            acts=[
                Act(
                    id="act-1",
                    title="Ato 1",
                    scenes=[
                        Scene(
                            id="sc-1",
                            title="Caverna",
                            environment_preset="Caverna / Subterrâneo",
                            reverb_wet_pct=25.0,
                            lines=[
                                DialogueLine(
                                    id="ln-1",
                                    speaker="ELENA",
                                    text="[whispers] Cuidado com o eco.",
                                    start_ms=0,
                                    end_ms=500,
                                    audio_path=str(v_wav),
                                    words=[WordToken(id="w-1", text="Cuidado", start_ms=0, end_ms=500)],
                                )
                            ],
                            scene_events=[
                                AnchoredEvent(
                                    id="ev-1",
                                    name="Trovão",
                                    asset_path=str(e_wav),
                                    layer=StemLayer.SFX,
                                    anchor_line_id="ln-1",
                                    anchor_word_id="w-1",
                                    trim_start_ms=100,
                                    trim_end_ms=900,
                                    pitch_semitones=-2.0,
                                    speed_ratio=1.1,
                                    reverse=False,
                                    fade_curve="EXP",
                                    sidechain_duck_db=-6.0,
                                )
                            ],
                        )
                    ],
                )
            ],
        )
        engine = state.audio_engine
        res_master = update_master_bus_config(project, engine, gain_db=-1.0, ceiling_dbtp=-1.0, mono_check=True)
        res_level = auto_level_project_dialogues(project, engine, scope="SCENE", target_lufs=-18.0)
        res_inspect = inspect_mix_anomalies(project, engine)
        res_preflight = run_preflight_check(project, engine, engine.base_dir)
        assert res_master["ok"] and res_level["ok"] and res_inspect["ok"] and res_preflight["ok"]
        assert isinstance(res_inspect["items"], list) and isinstance(res_preflight["items"], list)
        assert abs(project.acts[0].scenes[0].lines[0].gain_db) > 0.1


def test_cenario_1_acustica_real_por_cena_e_distancia() -> None:
    dry = _tone_stereo(dur_s=0.4, amp=0.35)
    ir = build_synthetic_scene_ir("Catedral / Igreja", 44100)
    assert ir.ndim == 2 and ir.shape[1] == 2 and np.all(np.isfinite(ir))
    g_near, wet_near, lp_near = compute_distance_acoustic_send(5.0, 20.0)
    g_far, wet_far, lp_far = compute_distance_acoustic_send(85.0, 20.0)
    assert g_far < g_near and wet_far > wet_near and lp_far < lp_near
    conv = apply_scene_ir_convolution(dry, ir, wet_far, sample_rate=44100, tail_samples=4410)
    air = apply_distance_air_absorption(dry, 85.0, 44100)
    assert conv.shape[0] == dry.shape[0] + 4410
    assert np.all(np.isfinite(conv)) and np.all(np.isfinite(air))

    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        v_wav, m_wav = base / "v.wav", base / "mus.wav"
        sf.write(str(v_wav), _tone_stereo(dur_s=0.5, freq=260.0, amp=0.25), 44100)
        sf.write(str(m_wav), _tone_stereo(dur_s=0.8, freq=140.0, amp=0.18), 44100)
        eng = AudioEngine(base_dir=base)
        try:
            proj = ProjectModel(
                acts=[
                    Act(
                        id="a1",
                        title="A1",
                        scenes=[
                            Scene(
                                id="s1",
                                title="Catedral",
                                environment_preset="Catedral / Igreja",
                                reverb_wet_pct=30.0,
                                intro_preroll_ms=400,
                                outro_postroll_ms=600,
                                spillover_tail_ms=800,
                                music_bridge=True,
                                lines=[
                                    DialogueLine(
                                        id="l1",
                                        speaker="PADRE",
                                        text="Eco profundo.",
                                        start_ms=500,
                                        end_ms=1000,
                                        spatial_preset=SpatialPreset.LEFT_FAR,
                                        audio_path=str(v_wav),
                                    )
                                ],
                                scene_events=[
                                    AnchoredEvent(
                                        id="ev_m",
                                        name="Órgão",
                                        asset_path=str(m_wav),
                                        layer=StemLayer.MUSIC,
                                        anchor_line_id="l1",
                                        loop_scene=True,
                                    )
                                ],
                            )
                        ],
                    )
                ]
            )
            eng.invalidate_mix_cache()
            v1, bg1, _ = eng.render_full_mix(proj)
            assert v1.shape[0] > int(44100 * 1.4)
            assert np.max(np.abs(v1[int(44100 * 1.02) :])) > 1e-4
            assert np.max(np.abs(bg1[: int(44100 * 0.4)])) > 1e-4
            sig_before = eng._scene_mix_cache.compute_scene_signature(proj, proj.acts[0].scenes[0])
            assert eng._scene_mix_cache.get("s1", sig_before) is not None
            v2, _, _ = eng.render_full_mix(proj)
            assert np.allclose(v1, v2)
            proj.acts[0].scenes[0].reverb_wet_pct = 5.0
            sig_after = eng._scene_mix_cache.compute_scene_signature(proj, proj.acts[0].scenes[0])
            assert sig_after != sig_before
            assert eng._scene_mix_cache.get("s1", sig_after) is None
        finally:
            eng.close()


def test_cenario_2_master_bus_mono_e_inspetor_de_anomalias() -> None:
    t = np.linspace(0.0, 0.5, 22050, endpoint=False, dtype=np.float32)
    l_ch = (0.95 * np.sin(2.0 * math.pi * 180.0 * t)).astype(np.float32)
    r_ch = (-0.95 * np.sin(2.0 * math.pi * 180.0 * t)).astype(np.float32)
    antiphase = np.column_stack([l_ch, r_ch]).astype(np.float32)
    mono_out = apply_master_bus_stage(antiphase, gain_db=0.0, ceiling_dbtp=-1.0, mono_check=True)
    assert float(np.max(np.abs(mono_out))) < 1e-4

    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        wav = base / "voice_stereo.wav"
        stereo_asym = np.column_stack([(0.4 * np.sin(2 * math.pi * 240 * t)), (0.15 * np.sin(2 * math.pi * 330 * t))]).astype(np.float32)
        sf.write(str(wav), stereo_asym, 44100)
        proj = ProjectModel(
            acts=[
                Act(
                    id="a1",
                    title="A1",
                    scenes=[
                        Scene(
                            id="s1",
                            title="S1",
                            lines=[
                                DialogueLine(
                                    id="l1",
                                    speaker="MARCO",
                                    text="Teste",
                                    start_ms=0,
                                    end_ms=500,
                                    audio_path=str(wav),
                                    words=[WordToken(id="w1", text="Teste", start_ms=0, end_ms=480)],
                                )
                            ],
                        )
                    ],
                )
            ]
        )
        rep = scan_mix_anomalies_and_preflight(proj, antiphase * 0.2, antiphase * 0.5, antiphase, 44100, set())
        kinds = {it["kind"] for it in rep["mix_anomalies"]}
        assert "CLIPPING_PEAK" in kinds
        assert "PHASE_CORRELATION_NEGATIVE" in kinds
        assert rep["mix_anomalies"][0]["line_id"] == "l1"

        proj.settings.master_mono_check = True
        proj.settings.master_ceiling_dbtp = -2.0
        eng = AudioEngine(base_dir=base)
        try:
            exp = ExportService(sample_rate=44100).export_project(
                proj, eng, output_dir=base / "out", export_subtitles=False, embed_chapters=False,
            )
            assert exp["ok"] and exp["files"]
            out_arr, _ = sf.read(exp["files"][0]["path"], dtype="float32")
            assert np.allclose(out_arr[:, 0], out_arr[:, 1], atol=1e-4)
        finally:
            eng.close()


def test_cenario_3_edicao_cirurgica_sfx_e_sidechain() -> None:
    sr = 44100
    sig = _tone_stereo(sr=sr, dur_s=1.0, freq=300.0, amp=0.4)
    sig[: sr // 5] = 0.01
    out = apply_surgical_sfx_transform(
        sig, sample_rate=sr, trim_start_ms=250, trim_end_ms=750,
        reverse=True, speed_ratio=1.25, pitch_semitones=3.0,
        fade_in_ms=30, fade_out_ms=40, fade_curve="EXP",
    )
    assert out.shape[0] > 0 and out.shape[0] < sig.shape[0] and np.all(np.isfinite(out))
    env = build_sfx_sidechain_duck_envelope(sig, sample_rate=sr, duck_db=-8.0)
    assert float(np.min(env)) < 0.7

    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        sfx_wav, amb_wav = base / "boom.wav", base / "chuva.wav"
        sf.write(str(sfx_wav), _tone_stereo(dur_s=0.6, freq=120.0, amp=0.6), sr)
        sf.write(str(amb_wav), _tone_stereo(dur_s=1.2, freq=400.0, amp=0.3), sr)
        sha_before = hashlib.sha256(sfx_wav.read_bytes()).hexdigest()

        ev_sfx = AnchoredEvent(
            id="ev_boom", name="Explosão", asset_path=str(sfx_wav), layer=StemLayer.SFX,
            anchor_line_id="l1", trim_start_ms=50, trim_end_ms=500, pitch_semitones=-2.0,
            sidechain_duck_db=-10.0,
        )
        ev_amb = AnchoredEvent(
            id="ev_rain", name="Chuva", asset_path=str(amb_wav), layer=StemLayer.AMBIENCE, anchor_line_id="l1", loop_scene=True,
        )
        proj = ProjectModel(
            acts=[Act(id="a1", title="A1", scenes=[Scene(id="s1", title="S1", lines=[DialogueLine(id="l1", speaker="N", text="Oi", start_ms=0, end_ms=1000)], scene_events=[ev_sfx, ev_amb])])]
        )
        eng = AudioEngine(base_dir=base)
        try:
            _, bg_ducked, _ = eng.render_full_mix(proj)
            v_win = np.zeros((44100, 2), dtype=np.float32)
            eng.invalidate_mix_cache()
            sl_ducked = eng._render_bg_slice_for_window(proj, 0, v_win)
            assert np.any(bg_ducked != 0.0) and sl_ducked.shape[0] > 0
            ev_sfx.sidechain_duck_db = 0.0
            eng.invalidate_mix_cache()
            sl_dry = eng._render_bg_slice_for_window(proj, 0, v_win)
            assert float(np.max(np.abs(sl_ducked))) < float(np.max(np.abs(sl_dry)))
            assert hashlib.sha256(sfx_wav.read_bytes()).hexdigest() == sha_before
        finally:
            eng.close()


def test_cenario_4_dicionario_pronuncia_fonetica() -> None:
    lex = {"Echosphere": "Écosfír", "Cthulhu": "Cutúlu"}
    original = "[whispers] Bem-vindo ao Echosphere e cuidado com Cthulhu!"
    synth = apply_pronunciation_lexicon(original, lex)
    assert "[whispers]" in synth
    assert "Écosfír" in synth and "Cutúlu" in synth
    assert "Echosphere" in original

    proj = ProjectModel(
        acts=[Act(id="a1", title="A1", scenes=[Scene(id="s1", title="S1", lines=[DialogueLine(id="l1", speaker="N", text=original, start_ms=0, end_ms=1200)])])]
    )
    cmd_res = state.cmd_parser.execute("/pronuncia Echosphere=Écosfír", proj)
    assert cmd_res["ok"] and proj.settings.pronunciation_lexicon["Echosphere"] == "Écosfír"
    srt = build_subtitles_srt(proj.acts[0].scenes[0].lines)
    vtt = build_subtitles_vtt(proj.acts[0].scenes[0].lines)
    assert "Echosphere" in srt and "Écosfír" not in srt
    assert "Echosphere" in vtt and "Écosfír" not in vtt


def test_cenario_5_micro_pausa_contextual_entre_palavras() -> None:
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        (base / "assets" / "audio").mkdir(parents=True, exist_ok=True)
        wav = base / "assets" / "audio" / "line.wav"
        sig = _tone_stereo(dur_s=1.0, amp=0.2)
        sig[17640:20000] = 0.0
        sf.write(str(wav), sig, 44100)
        words = [
            WordToken(id="w1", text="Olá", start_ms=0, end_ms=400),
            WordToken(id="w2", text="mundo", start_ms=460, end_ms=950),
        ]
        ln = DialogueLine(id="l1", speaker="ANA", text="Olá mundo", start_ms=0, end_ms=1000, audio_path=str(wav), words=words)
        ln2 = DialogueLine(id="l2", speaker="LEO", text="Depois", start_ms=1300, end_ms=1700)
        proj = ProjectModel(acts=[Act(id="a1", title="A1", scenes=[Scene(id="s1", title="S1", lines=[ln, ln2])])])
        eng = AudioEngine(base_dir=base)
        try:
            res = adjust_contextual_word_or_line_timing(proj, eng, "l1", "w2", 200, auto_preview=False)
            assert res["ok"] and res["mode"] == "INTRA_WORD_PAUSE"
            assert ln.words[1].start_ms > 450 and ln2.start_ms >= 1500
            start_after_add = ln.words[1].start_ms
            res_neg = adjust_contextual_word_or_line_timing(proj, eng, "l1", "w2", -100, auto_preview=False)
            assert res_neg["ok"] and ln.words[1].start_ms < start_after_add
            res_first = adjust_contextual_word_or_line_timing(proj, eng, "l1", "w1", 200, auto_preview=False)
            assert res_first["ok"] and res_first.get("mode") != "INTRA_WORD_PAUSE"
        finally:
            eng.close()


def test_cenario_6_comping_direto_de_takes_por_trecho() -> None:
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        wav1, wav2 = base / "t1.wav", base / "t2.wav"
        sf.write(str(wav1), _tone_stereo(dur_s=1.0, freq=220.0, amp=0.2), 44100)
        sf.write(str(wav2), _tone_stereo(dur_s=1.0, freq=520.0, amp=0.45), 44100)
        w1 = [WordToken(id="w1", text="Primeiro", start_ms=0, end_ms=450), WordToken(id="w2", text="Segundo", start_ms=460, end_ms=950)]
        w2 = [w.model_copy() for w in w1]
        trk1 = VoiceTrack(id="trk1", label="Take 1", audio_file_path=str(wav1), words=w1, enabled=True)
        trk2 = VoiceTrack(id="trk2", label="Take 2", audio_file_path=str(wav2), words=w2, enabled=False)
        ln = DialogueLine(
            id="l1", speaker="LEO", text="Primeiro Segundo", start_ms=0, end_ms=1000,
            audio_path=str(wav1), words=w1, voice_tracks=[trk1, trk2], active_track_id="trk1", speed_override=1.05,
        )
        proj = ProjectModel(acts=[Act(id="a1", title="A1", scenes=[Scene(id="s1", title="S1", lines=[ln])])])
        eng = AudioEngine(base_dir=base)
        try:
            res = comp_selected_words_from_take(proj, eng, "l1", "trk2", "w2", "w2", auto_preview=False)
            assert res["ok"] and ln.audio_path != str(wav1)
            comp_audio, _ = sf.read(ln.audio_path, dtype="float32")
            assert np.all(np.isfinite(comp_audio))
            rms_w1 = float(np.sqrt(np.mean(comp_audio[:15000, 0] ** 2)))
            rms_w2 = float(np.sqrt(np.mean(comp_audio[24000:38000, 0] ** 2)))
            assert rms_w2 > rms_w1 * 1.4

            # Simula atalho L na UI quando take alternativo está enabled=False
            from ui_wx.studio_pro_actions import trigger_script_word_comping
            ln.voice_tracks[1].enabled = False
            ln.voice_tracks[0].audio_file_path = str(wav1)
            spoken_ui: list[str] = []
            mock_sp = type("_MSP", (), {
                "controller": type("_MC", (), {
                    "project": proj, "audio_engine": eng,
                    "announce": lambda _s, msg, **_kw: spoken_ui.append(msg),
                })(),
                "sync_from_project": lambda _s: None,
            })()
            trigger_script_word_comping(mock_sp, ln, "w2", "w2")
            assert spoken_ui and "Comping aplicado" in spoken_ui[0]
        finally:
            eng.close()


def test_cenario_7_auto_level_dramatico_inteligente() -> None:
    g_norm = compute_dramatic_auto_level_gain(-24.0, -18.0, "Olá mundo.", distance_pct=0.0)
    g_whisper = compute_dramatic_auto_level_gain(-24.0, -18.0, "[whispers] Segredo.", distance_pct=0.0)
    g_shout = compute_dramatic_auto_level_gain(-24.0, -18.0, "[shouting] Corre!", distance_pct=0.0)
    g_far = compute_dramatic_auto_level_gain(-24.0, -18.0, "Ei!", distance_pct=80.0)
    assert g_whisper < g_norm < g_shout
    assert g_far < g_norm

    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        wav = base / "eq.wav"
        sf.write(str(wav), _tone_stereo(dur_s=0.4, amp=0.15), 44100)
        lw = DialogueLine(id="lw", speaker="A", text="[whispers] segredo", audio_path=str(wav))
        ln = DialogueLine(id="ln", speaker="A", text="fala normal", audio_path=str(wav))
        ls = DialogueLine(id="ls", speaker="A", text="[shouting] alerta!", audio_path=str(wav))
        proj = ProjectModel(acts=[Act(id="a1", title="A1", scenes=[Scene(id="s1", title="S1", lines=[lw, ln, ls])])])
        eng = AudioEngine(base_dir=base)
        try:
            res = auto_level_project_dialogues(proj, eng, scope="PROJECT", target_lufs=-18.0)
            assert res["ok"] and lw.gain_db < ln.gain_db < ls.gain_db
            from backend.main import api_project_undo
            prev_p = state.project
            prev_undo = list(state.undo_stack)
            prev_redo = list(state.redo_stack)
            try:
                lw.gain_db = ln.gain_db = ls.gain_db = 0.0
                for _fl in (lw, ln, ls):
                    for _trk in _fl.voice_tracks:
                        _trk.gain_db = 0.0
                state.project = proj
                auto_level_project_dialogues(proj, eng, scope="PROJECT", target_lufs=-18.0)
                assert abs(state.project.acts[0].scenes[0].lines[2].gain_db) > 0.2
                u_res = api_project_undo()
                assert u_res["ok"] and abs(state.project.acts[0].scenes[0].lines[2].gain_db - 0.0) < 1e-4
            finally:
                state.project = prev_p
                state.undo_stack = prev_undo
                state.redo_stack = prev_redo
        finally:
            eng.close()


def test_cenario_8_validador_pre_voo() -> None:
    proj = ProjectModel(
        acts=[
            Act(
                id="a1",
                title="A1",
                scenes=[
                    Scene(
                        id="s1",
                        title="Cena 1",
                        lines=[DialogueLine(id="l1", speaker="SEM_VOZ", text="Oi", generation_source="DEMO_SYNTH")],
                        scene_events=[AnchoredEvent(id="ev1", name="Falta", asset_path="inexistente.wav")],
                    )
                ],
            )
        ]
    )
    eng = state.audio_engine
    res = run_preflight_check(proj, eng, Path.cwd())
    kinds = {it["kind"] for it in res["items"]}
    assert {"UNASSIGNED_SPEAKER", "UNVOICED_DRAFT_LINE", "MISSING_AUDIO_ASSET"} <= kinds
    for it in res["items"]:
        assert all(k in it for k in ("scene_id", "line_id", "timestamp_ms", "spoken"))


def test_cenario_9_biblia_de_elenco_e_pacote_echopack() -> None:
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        wav, ir_wav, sfx_wav = base / "voz.wav", base / "sala.wav", base / "sfx.wav"
        sf.write(str(wav), _tone_stereo(dur_s=0.3), 44100)
        sf.write(str(ir_wav), _tone_stereo(dur_s=0.2, amp=0.1), 44100)
        sf.write(str(sfx_wav), _tone_stereo(dur_s=0.25, amp=0.2), 44100)
        src = ProjectModel(
            id="ep1",
            title="Episódio 1",
            voice_cast={
                "ANA": VoiceCastMember(
                    speaker="ANA", voice_id="v1", voice_name="Ana Neural",
                    voice_profile={"age": "adulto", "timbre": "aveludado"},
                    fx_chain=[PluginInstance(instance_id="p_gcomp", plugin_id="gvst_gcomp", name="Compressor")],
                )
            },
            acts=[
                Act(
                    id="a1",
                    title="A1",
                    scenes=[
                        Scene(
                            id="s1", title="S1", custom_ir_path=str(ir_wav),
                            lines=[DialogueLine(id="l1", speaker="ANA", text="Oi", audio_path=str(wav))],
                            scene_events=[AnchoredEvent(id="ev1", name="Porta", asset_path=str(sfx_wav), anchor_line_id="l1")],
                        )
                    ],
                )
            ],
        )
        src.settings.pronunciation_lexicon = {"Kael": "Quéu"}
        dst = ProjectModel(id="ep2", title="Episódio 2")
        res_bib = import_cast_bible_from_project(dst, src)
        assert res_bib["ok"] and "ANA" in dst.voice_cast and dst.settings.pronunciation_lexicon["Kael"] == "Quéu"
        assert dst.voice_cast["ANA"].voice_profile["timbre"] == "aveludado"
        assert dst.voice_cast["ANA"].fx_chain and dst.voice_cast["ANA"].fx_chain[0].plugin_id == "gvst_gcomp"

        pack_path = base / "ep1.echopack"
        res_exp = export_portable_echopack(src, base, pack_path)
        assert res_exp["ok"] and pack_path.exists()

        from backend.storage.project_serializer import slugify_project_title

        saved_models: list[ProjectModel] = []
        dest_base = base / "dest"

        class _StubRepo:
            def __init__(self) -> None:
                self._store: dict[str, tuple[ProjectModel, str]] = {}

            def list_projects_metadata(self) -> list[dict[str, str]]:
                return [{"id": pid, "slug": sl} for pid, (_p, sl) in self._store.items()]

            def allocate_unique_slug(self, desired_slug: str, exclude_project_id: str | None = None) -> str:
                base_slug = slugify_project_title(desired_slug)
                cand, idx = base_slug, 2
                used = {sl for pid, (_p, sl) in self._store.items() if pid != exclude_project_id}
                while cand in used:
                    cand, idx = f"{base_slug}-{idx}", idx + 1
                return cand

            def save_project(self, p: ProjectModel, slug: str | None = None, modified_at: float | None = None) -> str:
                _ = modified_at
                used_slug = slug or self.allocate_unique_slug(p.title or p.id, exclude_project_id=p.id)
                self._store[p.id] = (p, used_slug)
                saved_models.append(p)
                return used_slug

            def load_project_exact(self, query: str) -> tuple[ProjectModel, str] | None:
                return self._store.get(query)

        class _StubSvc:
            def __init__(self) -> None:
                self.project_repo = _StubRepo()
                self.current_project_path: Path | None = None
                self.last_pointer: tuple[str, Path | None] | None = None

            def save_project(
                self, p: ProjectModel, target_title: str | None = None,
                is_auto_save: bool = False, reason: str = "MANUAL_SAVE",
            ) -> tuple[Path, str]:
                _ = target_title, is_auto_save, reason
                used_slug = self.project_repo.save_project(p)
                vpath = (dest_base / "projects" / f"{used_slug}.echo.json").resolve()
                self.current_project_path = vpath
                return vpath, "Projeto salvo com sucesso."

            def save_last_project_pointer(self, p: ProjectModel, file_path: Path | None = None) -> None:
                self.last_pointer = (p.id, file_path)

        stub_svc = _StubSvc()
        res_imp = import_portable_echopack(pack_path, dest_base, stub_svc)
        assert res_imp["ok"] and saved_models
        restored = saved_models[0]
        persisted = stub_svc.project_repo.load_project_exact(restored.id)
        assert persisted is not None and persisted[0].id == restored.id
        assert stub_svc.current_project_path is not None
        assert stub_svc.last_pointer == (restored.id, stub_svc.current_project_path)
        assert (dest_base / restored.acts[0].scenes[0].lines[0].audio_path).exists()
        assert (dest_base / (restored.acts[0].scenes[0].custom_ir_path or "")).exists()
        assert (dest_base / restored.acts[0].scenes[0].scene_events[0].asset_path).exists()


def test_cenario_10_comparacao_ab_e_preroll_continuo() -> None:
    eng = state.audio_engine
    proj = ProjectModel()
    proj.settings.master_gain_db = 0.0
    r1 = toggle_ab_comparison_slot(proj, eng, "MIXER")
    assert r1["active_slot"] == "B"
    proj.settings.master_gain_db = -4.5
    r2 = toggle_ab_comparison_slot(proj, eng, "MIXER")
    assert r2["active_slot"] == "A" and abs(proj.settings.master_gain_db - 0.0) < 1e-4
    r3 = toggle_ab_comparison_slot(proj, eng, "MIXER")
    assert r3["active_slot"] == "B" and abs(proj.settings.master_gain_db - (-4.5)) < 1e-4

    chain = [PluginInstance(instance_id="p_gcomp", plugin_id="gvst_gcomp", name="GComp")]
    toggle_ab_comparison_slot(proj, eng, "VST:MASTER:master", target_chain=chain)
    chain.append(PluginInstance(instance_id="p_ghi", plugin_id="gvst_ghi", name="GHi"))
    toggle_ab_comparison_slot(proj, eng, "VST:MASTER:master", target_chain=chain)
    assert len(chain) == 1
    toggle_ab_comparison_slot(proj, eng, "VST:MASTER:master", target_chain=chain)
    assert len(chain) == 2

    cmd_pre = state.cmd_parser.execute("/preroll 2000ms", proj)
    assert cmd_pre["ok"] and proj.settings.continuous_preroll_ms == 2000

    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        wav = base / "fala.wav"
        sf.write(str(wav), _tone_stereo(dur_s=1.0, amp=0.2), 44100)
        ln = DialogueLine(id="l1", speaker="ANA", text="Teste pré-roll", start_ms=3000, end_ms=4000, audio_path=str(wav))
        p2 = ProjectModel(acts=[Act(id="a1", title="A1", scenes=[Scene(id="s1", title="S1", lines=[ln])])])
        p2.settings.continuous_preroll_ms = 2000
        e2 = AudioEngine(base_dir=base)
        try:
            pb = e2.play_story_from_cursor(p2, cursor_ms=3200, mode="CONTINUOUS", line_id="l1")
            assert pb["ok"] and e2._pb_abs_start_ms == 1200
        finally:
            e2.close()


def test_spec0013_wx_ui_and_telemetry_integration() -> None:
    app = wx.App.Get() or wx.App(False)
    _ = app
    from ui_wx.controller import StudioController
    from ui_wx.dialogs.scene_events_dialog import SceneEventsManagerDialog
    from ui_wx.dialogs.scene_manager_dialog import SceneEditPropsDialog, SceneManagerDialog
    from ui_wx.dialogs.sfx_surgical_dialog import SfxSurgicalEditorDialog
    from ui_wx.dialogs.studio_diagnostics_dialogs import LineVoiceExpressionDialog
    from ui_wx.panels.mixer_panel import SceneMixerPanel
    from ui_wx.panels.settings_panel import SettingsPanel
    from ui_wx.studio_pro_actions import handle_mixer_pro_key, jump_script_cursor_to_issue, open_undo_history_dialog

    prev_proj = state.project
    ctrl = StudioController(app_state=state)
    frame = wx.Frame(None, title="Spec0013 UI Test")
    try:
        ev = AnchoredEvent(id="ev_ui", name="Passo", asset_path="", offset_ms=0, anchor_line_id="l_ui")
        ln = DialogueLine(
            id="l_ui", speaker="MARCO", text="Alô", start_ms=100, end_ms=600,
            cache_hash="abc", words=[WordToken(id="w_ui", text="Alô", start_ms=100, end_ms=550)],
        )
        proj = ProjectModel(
            selected_scene_id="s_ui", selected_line_id="l_ui", selected_word_id="w_ui",
            acts=[Act(id="a_ui", title="A", scenes=[Scene(id="s_ui", title="S", lines=[ln], scene_events=[ev])])],
        )
        state.project = proj

        mixer = SceneMixerPanel(frame, ctrl)
        assert mixer.list_ctrl.GetItemCount() == 5
        assert handle_mixer_pro_key(mixer, ord("5"), False, False, False)
        assert mixer.selected_idx == 4 and not mixer.btn_solo.IsEnabled() and not mixer.chk_ducking.IsEnabled()
        assert handle_mixer_pro_key(mixer, ord("M"), False, False, False)
        assert proj.settings.master_mono_check is True
        mixer.Destroy()

        settings_p = SettingsPanel(frame, ctrl)
        proj.settings.continuous_preroll_ms = 0
        settings_p.select_row(14, announce=False)
        assert settings_p.handle_key_event(wx.WXK_RIGHT)
        assert proj.settings.continuous_preroll_ms == 1000
        settings_p.Destroy()

        ev_dlg = SceneEventsManagerDialog(frame, ctrl)
        ev_dlg.selected_event_id = "ev_ui"
        ev_dlg._nudge_offset_ms_selected(50)
        assert ev.offset_ms == 50
        ev_dlg._nudge_offset_ms_selected(-10)
        assert ev.offset_ms == 40
        ev_dlg.Destroy()

        surg_dlg = SfxSurgicalEditorDialog(frame, ctrl, ev)
        surg_dlg.txt_pitch.SetValue("-3.0")
        surg_dlg.txt_speed.SetValue("1.25")
        surg_dlg._save_and_close()
        assert abs(ev.pitch_semitones - (-3.0)) < 1e-4 and abs(ev.speed_ratio - 1.25) < 1e-4
        surg_dlg.Destroy()

        exp_dlg = LineVoiceExpressionDialog(frame, ctrl, ln)
        exp_dlg.txt_speed.SetValue("1.10")
        exp_dlg.txt_lexicon.SetValue("Alô=Alou")
        exp_dlg._apply()
        assert ln.speed_override == 1.10 and ln.cache_hash is None
        assert proj.settings.pronunciation_lexicon.get("Alô") == "Alou"
        exp_dlg.Destroy()

        class _MockFrame:
            def __init__(self, c):
                self.controller = c
                self.script_panel = type("_SP", (), {"sync_from_project": lambda _s: None, "focus_main_control": lambda _s: None})()
            def switch_to_panel(self, *_a, **_kw):
                pass

        mf = _MockFrame(ctrl)
        jump_script_cursor_to_issue(mf, {"scene_id": "s_ui", "line_id": "l_ui", "word_id": "w_ui", "timestamp_ms": 100, "spoken": "Teste"})
        assert proj.selected_line_id == "l_ui" and proj.selected_word_id == "w_ui"

        sm_dlg = SceneManagerDialog(frame, ctrl, current_scene_id="s_ui")
        ep_dlg = SceneEditPropsDialog(sm_dlg, ctrl, proj.acts[0].scenes[0])
        ep_dlg.txt_reverb_wet.SetValue("35")
        ep_dlg.txt_spillover.SetValue("1200")
        ep_dlg.txt_intro_pre.SetValue("300")
        ep_dlg.txt_outro_post.SetValue("400")
        ep_dlg.txt_custom_ir.SetValue("ir_teste.wav")
        ep_dlg.chk_music_bridge.SetValue(True)
        monkeypatch_ok = lambda _d: wx.ID_OK
        ep_dlg.ShowModal = lambda: monkeypatch_ok(ep_dlg)
        # Dispara salvamento completo do diálogo de propriedades sem erro de telemetria
        orig_cls = SceneEditPropsDialog
        import ui_wx.dialogs.scene_manager_dialog as sm_mod
        sm_mod.SceneEditPropsDialog = lambda *_a, **_kw: ep_dlg
        try:
            sm_dlg._edit_selected_scene()
        finally:
            sm_mod.SceneEditPropsDialog = orig_cls
        assert proj.acts[0].scenes[0].reverb_wet_pct == 35.0
        assert proj.acts[0].scenes[0].spillover_tail_ms == 1200
        assert proj.acts[0].scenes[0].custom_ir_path == "ir_teste.wav"
        assert proj.acts[0].scenes[0].music_bridge is True
        sm_dlg.Destroy()

        events_recent = list(getattr(state.telemetry, "events", []) or [])[-50:]
        summaries = " | ".join(str(getattr(e, "summary", "") or "") for e in events_recent)
        assert ("MASTER_BUS" in summaries or "Master Bus" in summaries) and "Ajustes cirúrgicos salvos" in summaries and "acústica IR atualizadas" in summaries
        assert callable(open_undo_history_dialog)
    finally:
        state.project = prev_proj
        frame.Destroy()


@given(
    dist=st.floats(min_value=0.0, max_value=100.0, allow_nan=False, allow_infinity=False),
    wet=st.floats(min_value=0.0, max_value=100.0, allow_nan=False, allow_infinity=False),
    semi=st.floats(min_value=-12.0, max_value=12.0, allow_nan=False, allow_infinity=False),
    spd=st.floats(min_value=0.5, max_value=2.0, allow_nan=False, allow_infinity=False),
)
@hyp_settings(max_examples=20, deadline=None, suppress_health_check=[HealthCheck.too_slow])
def test_propriedades_matematicas_finitas_spec0013(dist: float, wet: float, semi: float, spd: float) -> None:
    dg, ws, lp = compute_distance_acoustic_send(dist, wet)
    assert 0.2 <= dg <= 1.0 and 0.0 <= ws <= 1.0 and 1800.0 <= lp <= 19000.0
    sig = _tone_stereo(dur_s=0.15, amp=0.2)
    out = apply_surgical_sfx_transform(sig, 44100, speed_ratio=spd, pitch_semitones=semi)
    assert out.shape[0] > 0 and np.all(np.isfinite(out))
    mst = apply_master_bus_stage(out, gain_db=2.0, ceiling_dbtp=-1.0, mono_check=True)
    assert float(np.max(np.abs(mst))) <= 10.0 ** (-1.0 / 20.0) + 1e-3
