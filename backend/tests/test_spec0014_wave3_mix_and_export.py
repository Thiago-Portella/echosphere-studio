# Role: policy
"""Testes de integridade da Onda 3 (Spec 0014): AudioEngine, SceneMixCache, LruWavCache e ExportService."""

from pathlib import Path
from typing import Tuple
import numpy as np
import pytest
import soundfile as sf

from backend.engine.audio_engine import AudioEngine
from backend.engine.export_service import (
    ExportDelivery,
    ExportFormat,
    ExportScope,
    ExportService,
    LufsPreset,
)
from backend.engine.lru_wav_cache import LruWavCache
from backend.engine.scene_mix_cache import SceneMixCache
from backend.models.project import (
    AccessibilitySettings,
    Act,
    AnchoredEvent,
    DialogueLine,
    ProjectModel,
    Scene,
    SpatialPreset,
    StemLayer,
    VoiceCastMember,
    VoiceTrack,
    WordToken,
)


def _write_tone_wav(
    path: Path,
    dur_s: float = 0.5,
    sr: int = 44100,
    freq: float = 220.0,
    amp: float = 0.35,
    stereo: bool = True,
) -> Path:
    n = max(64, int(sr * dur_s))
    t = np.linspace(0.0, n / float(sr), n, endpoint=False, dtype=np.float32)
    mono = (amp * np.sin(2.0 * np.pi * freq * t)).astype(np.float32)
    data = np.column_stack([mono, mono]) if stereo else mono
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), data, sr, subtype="FLOAT")
    return path


def _make_word(wid: str, text: str, s_ms: int, e_ms: int) -> WordToken:
    return WordToken(id=wid, text=text, start_ms=s_ms, end_ms=e_ms)


def _rms_db(buf: np.ndarray) -> float:
    rms = float(np.sqrt(np.mean(np.square(buf), dtype=np.float64))) if buf.size else 0.0
    return 20.0 * float(np.log10(max(rms, 1e-9)))


def test_master_bus_applied_to_line_only_continuous_and_refresh(tmp_path: Path) -> None:
    """Master gain, ceiling e mono check devem incidir em LINE_ONLY, CONTINUOUS e refresh."""
    wav = _write_tone_wav(tmp_path / "voice.wav", dur_s=0.4, freq=330.0, amp=0.5)
    # Faz um tom diferente em cada canal para detectar soma mono
    data, sr = sf.read(str(wav), dtype="float32")
    data[:, 1] *= -1.0  # L e R em oposição de fase; mono check deve cancelar para ~0
    sf.write(str(wav), data, sr, subtype="FLOAT")

    line = DialogueLine(
        id="ln1",
        speaker="NARRADOR",
        text="Teste",
        start_ms=0,
        end_ms=400,
        audio_path=str(wav),
        words=[_make_word("w1", "Teste", 0, 400)],
    )
    proj = ProjectModel(
        id="p-master",
        title="Master Playback",
        acts=[Act(id="a1", title="A1", scenes=[Scene(id="sc1", title="S1", lines=[line])])],
        settings=AccessibilitySettings(master_gain_db=0.0, master_ceiling_dbtp=-6.0, master_mono_check=False),
    )

    eng = AudioEngine(base_dir=tmp_path)
    eng._headless_test_stream_disabled = True
    try:
        eng.play_story_from_cursor(proj, cursor_ms=0, mode="LINE_ONLY", line_id="ln1", word_id="w1")
        buf_stereo = eng._pb_buffer.copy()
        assert float(np.max(np.abs(buf_stereo))) <= 10.0 ** (-6.0 / 20.0) + 0.02

        proj.settings.master_mono_check = True
        eng.play_story_from_cursor(proj, cursor_ms=0, mode="LINE_ONLY", line_id="ln1", word_id="w1")
        assert float(np.max(np.abs(eng._pb_buffer))) < 1e-4

        proj.settings.master_mono_check = False
        proj.settings.master_gain_db = -12.0
        proj.settings.master_ceiling_dbtp = -1.0
        eng.play_story_from_cursor(proj, cursor_ms=0, mode="CONTINUOUS", line_id="ln1", word_id="w1")
        buf_cont_att = eng._pb_buffer.copy()
        assert _rms_db(buf_cont_att) < _rms_db(buf_stereo) - 4.0

        proj.settings.master_gain_db = 0.0
        ref = eng.refresh_active_playback_or_preview(proj, line_id="ln1", word_id="w1")
        assert ref["ok"] is True
    finally:
        eng.close()


def test_individual_ir_wet_send_and_voice_cast_hierarchy(tmp_path: Path) -> None:
    """Fala próxima não recebe reverb da distante; voice_cast aplica só quando default sem dupla contagem."""
    w_near = _write_tone_wav(tmp_path / "near.wav", dur_s=0.35, freq=440.0, amp=0.3)
    w_far = _write_tone_wav(tmp_path / "far.wav", dur_s=0.35, freq=660.0, amp=0.3)

    ln_near = DialogueLine(
        id="ln_near",
        speaker="ANA",
        text="Perto",
        start_ms=0,
        end_ms=350,
        spatial_preset=SpatialPreset.CENTER_CLOSE,
        audio_path=str(w_near),
        words=[_make_word("wn", "Perto", 0, 350)],
    )
    ln_far = DialogueLine(
        id="ln_far",
        speaker="BRUNO",
        text="Longe",
        start_ms=1000,
        end_ms=1350,
        spatial_preset=SpatialPreset.LEFT_FAR,
        audio_path=str(w_far),
        words=[_make_word("wf", "Longe", 1000, 1350)],
    )
    scene_only_near = Scene(
        id="sc_ir",
        title="S",
        environment_preset="Catedral Grande",
        reverb_wet_pct=50.0,
        lines=[ln_near.model_copy(deep=True)],
    )
    scene_both = Scene(
        id="sc_ir",
        title="S",
        environment_preset="Catedral Grande",
        reverb_wet_pct=50.0,
        lines=[ln_near.model_copy(deep=True), ln_far.model_copy(deep=True)],
    )
    proj_near = ProjectModel(id="p-ir1", title="IR1", acts=[Act(id="a1", title="A1", scenes=[scene_only_near])])
    proj_both = ProjectModel(id="p-ir2", title="IR2", acts=[Act(id="a1", title="A1", scenes=[scene_both])])

    eng = AudioEngine(base_dir=tmp_path)
    try:
        vb_only, _, _ = eng.render_full_mix(proj_near)
        eng.invalidate_mix_cache()
        vb_both, _, _ = eng.render_full_mix(proj_both)
        # Segmento [0..350ms] pertence só à fala próxima; presença de ln_far não pode alterar seu reverb
        s_end = int(eng.sr * 0.35)
        diff = float(np.max(np.abs(vb_only[:s_end] - vb_both[:s_end])))
        assert diff < 1e-4

        # Hierarquia voice_cast[spk].gain_db e pan: aplica na fala default, não duplica quando line já editada
        ln_cast_default = DialogueLine(
            id="lc1", speaker="ANA", text="Oi", start_ms=0, end_ms=350,
            audio_path=str(w_near), words=[_make_word("wcd", "Oi", 0, 350)],
        )
        proj_cast = ProjectModel(
            id="p-cast",
            title="Cast",
            voice_cast={"ANA": VoiceCastMember(speaker="ANA", voice_id="v-ana", voice_name="Ana", gain_db=-6.0, pan=-1.0)},
            acts=[Act(id="a1", title="A1", scenes=[Scene(id="sc_c", title="SC", environment_preset="Estúdio Seco", reverb_wet_pct=0.0, lines=[ln_cast_default])])],
        )
        vb_cast, _, _ = eng.render_full_mix(proj_cast)
        l_rms = _rms_db(vb_cast[:s_end, 0])
        r_rms = _rms_db(vb_cast[:s_end, 1])
        assert l_rms > r_rms + 12.0

        # Quando explicitamente definida (gain_db=-6 já na fala com spatial_explicitly_set=True), não dobra (-12)
        ln_cast_default.gain_db = -6.0
        ln_cast_default.pan = -1.0
        ln_cast_default.spatial_explicitly_set = True
        eng.invalidate_mix_cache()
        vb_exp, _, _ = eng.render_full_mix(proj_cast)
        assert abs(_rms_db(vb_exp[:s_end, 0]) - l_rms) < 0.2
    finally:
        eng.close()


def test_scene_mix_cache_local_interval_lru_bytes_hygiene_and_sidechain(tmp_path: Path) -> None:
    """SceneMixCache usa intervalos locais, respeita max_bytes, inclui higiene na assinatura e soma sidechain no hit."""
    # Cada bus (200, 2) float32 ocupa 1600 bytes -> 4 buses = 6400 bytes por entrada; max_bytes=8000 retém 1 e despeja a 1a
    cache = SceneMixCache(max_scenes=8, max_bytes=8000)
    z = np.full((200, 2), 0.1, dtype=np.float32)
    cache.put("s1", "sig1", z, z, z, z, start_sample=100)
    cache.put("s2", "sig2", z, z, z, z, start_sample=500)
    assert cache.get("s1", "sig1") is None
    assert cache.get("s2", "sig2") is not None
    assert cache.current_bytes <= 8000

    w_v = _write_tone_wav(tmp_path / "v.wav", dur_s=0.4, freq=300.0, amp=0.2)
    w_s = _write_tone_wav(tmp_path / "s.wav", dur_s=0.4, freq=500.0, amp=0.4)
    w_m = _write_tone_wav(tmp_path / "m.wav", dur_s=1.0, freq=120.0, amp=0.5)

    sc1 = Scene(
        id="sc1",
        title="S1",
        lines=[DialogueLine(id="l1", speaker="A", text="Um", start_ms=0, end_ms=400, audio_path=str(w_v), words=[_make_word("w1", "Um", 0, 400)])],
        scene_events=[
            AnchoredEvent(id="esfx", name="SFX Sidechain", layer=StemLayer.SFX, asset_path=str(w_s), anchor_word_id="w1", duration_ms=400, sidechain_duck_db=-12.0),
            AnchoredEvent(id="emus", name="Musica", layer=StemLayer.MUSIC, asset_path=str(w_m), anchor_word_id="w1", duration_ms=1000, fade_in_ms=0, fade_out_ms=0),
        ],
    )
    sc2 = Scene(
        id="sc2",
        title="S2",
        lines=[DialogueLine(id="l2", speaker="B", text="Dois", start_ms=2000, end_ms=2400, audio_path=str(w_v), words=[_make_word("w2", "Dois", 2000, 2400)])],
    )
    proj = ProjectModel(
        id="p-sc",
        title="SC",
        voice_cast={"A": VoiceCastMember(speaker="A", voice_id="v-a", voice_name="A", voice_profile={"breath_hygiene_mode": "NATURAL"})},
        acts=[Act(id="a1", title="A1", scenes=[sc1, sc2])],
    )

    sig_off = cache.compute_scene_signature(proj, sc1)
    proj.settings.default_hygiene_mode = "CLEAN"
    sig_hp = cache.compute_scene_signature(proj, sc1)
    proj.voice_cast["A"].voice_profile = {"breath_hygiene_mode": "OFF"}
    sig_br = cache.compute_scene_signature(proj, sc1)
    assert len({sig_off, sig_hp, sig_br}) == 3

    eng = AudioEngine(base_dir=tmp_path)
    try:
        # 1a renderização (cache miss)
        _, bg1, _ = eng.render_full_mix(proj)
        # Crescimento da cena 2 altera comprimento total, mas NÃO deve invalidar cena 1
        sig1_before = eng._scene_mix_cache.compute_scene_signature(proj, sc1)
        sc2.lines[0].end_ms = 5000
        sc2.lines[0].words[0].end_ms = 5000
        sig1_after = eng._scene_mix_cache.compute_scene_signature(proj, sc1)
        assert sig1_before == sig1_after
        assert eng._scene_mix_cache.get_entry("sc1", sig1_before) is not None

        # 2a renderização (cache hit da cena 1): ducking de SFX sidechain deve produzir música idêntica
        eng._mix_dirty = True
        eng._cached_mix_master = None
        _, bg2, _ = eng.render_full_mix(proj)
        assert float(np.max(np.abs(bg1[: int(eng.sr * 0.4)] - bg2[: int(eng.sr * 0.4)]))) < 1e-4
    finally:
        eng.close()


def test_loops_music_bridge_preroll_and_sync_head_clip(tmp_path: Path) -> None:
    """loop_scene aplica fade após loop, respeita music_bridge, inclui events em total_ms e recorta WAV por sync_point."""
    # Onda constante para detectar qualquer queda de amplitude causada por fade_in/out antes do loop
    sr = 44100
    n_loop = int(sr * 0.25)
    t_l = np.linspace(0.0, n_loop / float(sr), n_loop, endpoint=False, dtype=np.float32)
    loop_sig = np.column_stack([0.4 * np.sin(2.0 * np.pi * 200.0 * t_l), 0.4 * np.sin(2.0 * np.pi * 200.0 * t_l)]).astype(np.float32)
    loop_wav = tmp_path / "amb_const.wav"
    sf.write(str(loop_wav), loop_sig, sr, subtype="FLOAT")

    # SFX distinto na primeira metade (440 Hz) e segunda metade (880 Hz) para validar sync_point head clip
    half = int(sr * 0.3)
    t_h = np.linspace(0.0, 0.3, half, endpoint=False, dtype=np.float32)
    sfx_head = 0.4 * np.sin(2.0 * np.pi * 440.0 * t_h)
    sfx_tail = 0.4 * np.sin(2.0 * np.pi * 880.0 * t_h)
    sfx_mono = np.concatenate([sfx_head, sfx_tail]).astype(np.float32)
    sfx_wav = tmp_path / "sfx_sync.wav"
    sf.write(str(sfx_wav), np.column_stack([sfx_mono, sfx_mono]), sr, subtype="FLOAT")

    ln = DialogueLine(
        id="ln_p", speaker="N", text="Oi", start_ms=1000, end_ms=2200,
        words=[_make_word("wp", "Oi", 1000, 2200)],
    )
    ev_amb = AnchoredEvent(
        id="e_amb", name="Amb Loop", layer=StemLayer.AMBIENCE, asset_path=str(loop_wav),
        loop_scene=True, fade_in_ms=80, fade_out_ms=80, fade_curve="LINEAR", duration_ms=250,
    )
    ev_sfx_sync = AnchoredEvent(
        id="e_sfx", name="SFX Sync", layer=StemLayer.SFX, asset_path=str(sfx_wav),
        anchor_word_id="wp", offset_ms=0, sync_point_ms=1300, duration_ms=600, fade_in_ms=0, fade_out_ms=0,
    )
    ev_mus_tail = AnchoredEvent(
        id="e_mus", name="Mus Bridge", layer=StemLayer.MUSIC, asset_path=str(loop_wav),
        offset_ms=0, duration_ms=1500, fade_in_ms=0, fade_out_ms=0,
    )
    sc1 = Scene(
        id="sc_l", title="Loop", intro_preroll_ms=500, outro_postroll_ms=800,
        crossfade_ms=400, music_bridge=True, lines=[ln], scene_events=[ev_amb, ev_sfx_sync, ev_mus_tail],
    )
    proj = ProjectModel(id="p-loop", title="Loop", acts=[Act(id="a1", title="A1", scenes=[sc1])])

    eng = AudioEngine(base_dir=tmp_path)
    eng._headless_test_stream_disabled = True
    try:
        # 1. Janela inclui intro_preroll_ms + outro_postroll_ms consistentes
        amb_s, amb_e = eng.resolve_event_timeline_window(proj, ev_amb)
        assert amb_s == 500
        assert amb_e >= 3000

        # 2. loop_scene=True não pode zerar/cair amplitude no meio do loop (250ms, 500ms...)
        _, bg, _ = eng.render_full_mix(proj)
        # No segundo ciclo do loop (entre 1000ms e 1080ms) após fade-in inicial (500..900ms)
        mid_cycle = bg[int(sr * 0.95) : int(sr * 1.15)]
        assert _rms_db(mid_cycle) > -20.0

        # 3. total_ms inclui evento mesmo quando estende além da última fala
        assert bg.shape[0] >= int(sr * 3.0)

        # 4. music_bridge impede fade_out na música dentro de _render_bg_slice_for_window
        eng._mix_dirty = True
        win_buf = np.zeros((int(sr * 1.6), 2), dtype=np.float32)
        bg_slice = eng._render_bg_slice_for_window(proj, 500, win_buf)
        assert _rms_db(bg_slice[-int(sr * 0.15) :]) > -20.0

        # 5. offset_ms==0 & sync_point_ms > word.start_ms corta o início do WAV (fica apenas 880 Hz após word.start_ms)
        ln_s = DialogueLine(
            id="ln_s", speaker="N", text="Sync", start_ms=100, end_ms=900,
            words=[_make_word("ws", "Sync", 100, 900)],
        )
        ev_sync2 = AnchoredEvent(
            id="e_sfx2", name="SFX Sync", layer=StemLayer.SFX, asset_path=str(sfx_wav),
            anchor_word_id="ws", offset_ms=0, sync_point_ms=300, duration_ms=600, fade_in_ms=0, fade_out_ms=0,
        )
        proj_sync = ProjectModel(
            id="p-sync", title="Sync",
            acts=[Act(id="a1", title="A1", scenes=[Scene(id="sc_s", title="S", lines=[ln_s], scene_events=[ev_sync2])])],
        )
        eng.invalidate_mix_cache()
        _, bg_sync, _ = eng.render_full_mix(proj_sync)
        s_seg = bg_sync[int(sr * 0.12) : int(sr * 0.35), 0]
        fft_freqs = np.fft.rfftfreq(s_seg.shape[0], d=1.0 / sr)
        dom_freq = float(fft_freqs[int(np.argmax(np.abs(np.fft.rfft(s_seg))))])
        assert abs(dom_freq - 880.0) < 40.0

        # 6. CONTINUOUS na primeira fala inclui intro_preroll_ms
        res_cont = eng.play_story_from_cursor(proj, cursor_ms=1000, mode="CONTINUOUS", line_id="ln_p", word_id="wp")
        assert res_cont["cursor_ms"] == 500
    finally:
        eng.close()


def test_export_service_ceiling_preroll_scene_isolation_stems_and_characters(tmp_path: Path) -> None:
    """ExportService respeita master_ceiling_dbtp, preserva Pre-Roll sem vazamento, evita ganho duplo em FOUR_STEMS e usa pipeline completo em personagens."""
    w_v1 = _write_tone_wav(tmp_path / "v1.wav", dur_s=0.5, freq=260.0, amp=0.8)
    w_v2 = _write_tone_wav(tmp_path / "v2.wav", dur_s=0.5, freq=520.0, amp=0.5)
    w_pre = _write_tone_wav(tmp_path / "pre.wav", dur_s=0.8, freq=180.0, amp=0.5)

    sc1 = Scene(
        id="sc1", title="Cena 1", intro_preroll_ms=400, environment_preset="Estúdio Seco", reverb_wet_pct=0.0,
        lines=[DialogueLine(id="l1", speaker="HEROI", text="Fala um", start_ms=1000, end_ms=1500, audio_path=str(w_v1), words=[_make_word("w1", "Fala um", 1000, 1500)])],
        scene_events=[AnchoredEvent(id="e_pre", name="PreRoll", layer=StemLayer.SFX, asset_path=str(w_pre), anchor_word_id="w1", offset_ms=-400, duration_ms=600)],
    )
    sc2 = Scene(
        id="sc2", title="Cena 2", environment_preset="Estúdio Seco", reverb_wet_pct=0.0,
        lines=[DialogueLine(id="l2", speaker="VILA", text="Fala dois", start_ms=1100, end_ms=1600, audio_path=str(w_v2), words=[_make_word("w2", "Fala dois", 1100, 1600)])],
    )
    proj = ProjectModel(
        id="p-exp", title="Export Spec14",
        voice_cast={"HEROI": VoiceCastMember(speaker="HEROI", voice_id="v-heroi", voice_name="Heroi", pan=-1.0)},
        acts=[Act(id="a1", title="A1", scenes=[sc1, sc2])],
        settings=AccessibilitySettings(master_ceiling_dbtp=-3.5, master_gain_db=-6.0),
    )

    eng = AudioEngine(base_dir=tmp_path)
    svc = ExportService(base_dir=tmp_path)
    try:
        # 1. master_ceiling_dbtp respeitado (-3.5 dBTP) + CURRENT_SCENE preserva Pre-Roll sem vazamento de sc2
        out_sc = svc.export_project(
            proj, eng, scope=ExportScope.CURRENT_SCENE, delivery=ExportDelivery.MASTER_STEREO,
            audio_format=ExportFormat.WAV_24, lufs_preset=LufsPreset.PODCAST_16,
            export_subtitles=False, output_dir=tmp_path / "out_sc1", scene_id="sc1",
        )
        m1 = out_sc["files"][0]
        assert m1["true_peak_db"] <= -3.4
        assert m1["duration_ms"] >= 900  # 1000ms (Pre-Roll -400 -> 600ms) até >= 1500ms + spillover

        # 2. ALL_SCENES_SEPARATE com BYPASS mantém ceiling -3.5 e preserva Pre-Roll na cena 1
        out_all = svc.export_project(
            proj, eng, scope=ExportScope.ALL_SCENES_SEPARATE, delivery=ExportDelivery.MASTER_STEREO,
            audio_format=ExportFormat.WAV_24, lufs_preset=LufsPreset.BYPASS,
            export_subtitles=True, output_dir=tmp_path / "out_all",
        )
        assert len(out_all["files"]) == 2
        assert out_all["files"][0]["true_peak_db"] <= -3.4
        assert out_all["files"][0]["duration_ms"] >= 900

        # 3. FOUR_STEMS com +6 dB vs BYPASS não aplica master_gain_db duas vezes
        proj.settings.master_ceiling_dbtp = -1.0
        proj.settings.master_gain_db = -6.0
        out_stems_m6 = svc.export_project(
            proj, eng, scope=ExportScope.ENTIRE_STORY, delivery=ExportDelivery.FOUR_STEMS,
            audio_format=ExportFormat.WAV_FLOAT, lufs_preset=LufsPreset.BYPASS,
            export_subtitles=False, output_dir=tmp_path / "stems_m6",
        )
        v_m6, _ = sf.read(out_stems_m6["files"][0]["path"], dtype="float32")
        proj.settings.master_gain_db = 0.0
        eng.invalidate_mix_cache()
        out_stems_0 = svc.export_project(
            proj, eng, scope=ExportScope.ENTIRE_STORY, delivery=ExportDelivery.FOUR_STEMS,
            audio_format=ExportFormat.WAV_FLOAT, lufs_preset=LufsPreset.BYPASS,
            export_subtitles=False, output_dir=tmp_path / "stems_0",
        )
        v_0, _ = sf.read(out_stems_0["files"][0]["path"], dtype="float32")
        diff_db = _rms_db(v_0) - _rms_db(v_m6)
        assert 5.4 <= diff_db <= 6.6

        # 4. ISOLATED_CHARACTERS aplica pan/cadeia do voice_cast ("HEROI" tem pan=-1.0)
        out_chars = svc.export_project(
            proj, eng, scope=ExportScope.ENTIRE_STORY, delivery=ExportDelivery.ISOLATED_CHARACTERS,
            audio_format=ExportFormat.WAV_FLOAT, lufs_preset=LufsPreset.BYPASS,
            export_subtitles=False, output_dir=tmp_path / "chars",
        )
        hero_file = next(f for f in out_chars["files"] if f["speaker"] == "HEROI")
        hero_wav, _ = sf.read(hero_file["path"], dtype="float32")
        assert _rms_db(hero_wav[:, 0]) > _rms_db(hero_wav[:, 1]) + 12.0
    finally:
        eng.close()


def test_wav_cache_split_monitor_microloop_cleanup_and_multitrack_cut(tmp_path: Path) -> None:
    """LruWavCache resample_poly, mono 2D (N,1), Split-Monitor zera [:delay,1], microloop loop=True, batch_cleanup e corte multi-fala/faixa."""
    # 1. Mono 1D e 2D (N,1) + resample_poly (22050 -> 44100) + cópia isolada
    sr_src = 22050
    t_22 = np.linspace(0.0, 0.2, int(sr_src * 0.2), endpoint=False, dtype=np.float32)
    sig_22 = (0.3 * np.sin(2.0 * np.pi * 440.0 * t_22)).astype(np.float32)
    p_22 = tmp_path / "mono22.wav"
    sf.write(str(p_22), sig_22, sr_src, subtype="FLOAT")

    cache = LruWavCache(target_sr=44100)
    loaded_a = cache.load(str(p_22))
    assert loaded_a is not None and loaded_a.ndim == 2 and loaded_a.shape[1] == 2
    assert abs(loaded_a.shape[0] - int(44100 * 0.2)) <= 2
    loaded_a[0, 0] = 999.0
    loaded_b = cache.load(str(p_22))
    assert loaded_b[0, 0] != 999.0

    eng = AudioEngine(base_dir=tmp_path)
    eng._headless_test_stream_disabled = True
    try:
        # 2. _load_wav_cached normaliza entrada (N,1) em _wav_ram_cache
        eng._wav_ram_cache["synthetic_mono2d"] = np.ones((100, 1), dtype=np.float32) * 0.25
        norm_2d = eng._load_wav_cached("synthetic_mono2d")
        assert norm_2d is not None and norm_2d.shape == (100, 2)

        # 3. _build_split_monitor_buf zera [:delay_samples, 1]
        in_sig = np.ones((4000, 2), dtype=np.float32) * 0.5
        mon = eng._build_split_monitor_buf(in_sig)
        delay_s = int(eng.sr * 0.003)
        assert np.allclose(mon[:delay_s, 1], 0.0)
        assert np.allclose(mon[delay_s:, 1], 0.5)

        # 4. preview_cut_boundary_microloop usa loop=True e crossfade_ms=5
        w_line = _write_tone_wav(tmp_path / "cutline.wav", dur_s=0.6, freq=300.0, amp=0.3)
        w1 = _make_word("wc1", "Ola", 0, 250)
        w2 = _make_word("wc2", "mundo", 260, 600)
        ln_cut = DialogueLine(id="lc", speaker="A", text="Ola mundo", start_ms=0, end_ms=600, audio_path=str(w_line), words=[w1, w2])
        proj_loop = ProjectModel(id="p-ml", title="ML", acts=[Act(id="a1", title="A1", scenes=[Scene(id="s1", title="S1", lines=[ln_cut])])])
        res_ml = eng.preview_cut_boundary_microloop(proj_loop, word_id="wc2")
        assert res_ml["ok"] is True and res_ml["loop"] is True and res_ml["crossfade_ms"] == 5
        assert eng._pb_loop is True

        # 5. batch_cleanup atualiza voice_tracks (shorten_pauses)
        # Cria áudio com pausa longa de 600ms no meio entre dois pulsos
        p_long = tmp_path / "pauses.wav"
        seg1 = 0.4 * np.sin(2.0 * np.pi * 300.0 * np.linspace(0, 0.2, int(44100 * 0.2), endpoint=False))
        sil = np.zeros(int(44100 * 0.6), dtype=np.float32)
        seg2 = 0.4 * np.sin(2.0 * np.pi * 300.0 * np.linspace(0, 0.2, int(44100 * 0.2), endpoint=False))
        full_p = np.concatenate([seg1, sil, seg2]).astype(np.float32)
        sf.write(str(p_long), np.column_stack([full_p, full_p]), 44100, subtype="FLOAT")

        trk_p = VoiceTrack(
            id="tp1", speaker="A", take_label="T1", audio_file_path=str(p_long), duration_ms=1000,
            words=[_make_word("wp1", "Um", 0, 200), _make_word("wp2", "Dois", 800, 1000)],
        )
        ln_p = DialogueLine(
            id="lnp", speaker="A", text="Um Dois", start_ms=0, end_ms=1000, audio_path=str(p_long),
            active_track_id="tp1", voice_tracks=[trk_p],
            words=[_make_word("wp1", "Um", 0, 200), _make_word("wp2", "Dois", 800, 1000)],
        )
        proj_clean = ProjectModel(id="p-cl", title="Clean", acts=[Act(id="a1", title="A1", scenes=[Scene(id="s1", title="S1", lines=[ln_p])])])
        res_bc = eng.batch_cleanup(proj_clean, action="shorten_pauses", max_pause_ms=150.0, line_id="lnp")
        assert res_bc["ok"] is True and res_bc["modified_count"] >= 1
        assert trk_p.audio_file_path != str(p_long)
        assert trk_p.duration_ms < 900

        # 6. delete_word_or_selection_with_ripple corta multi-fala + multi-faixa preservando faixa mais curta
        t_short = _write_tone_wav(tmp_path / "short.wav", dur_s=0.4, freq=220.0, amp=0.25)
        t_long = _write_tone_wav(tmp_path / "long.wav", dur_s=0.8, freq=330.0, amp=0.25)
        w_n1 = _write_tone_wav(tmp_path / "next.wav", dur_s=0.6, freq=440.0, amp=0.25)

        tk_a = VoiceTrack(
            id="tka", speaker="A", take_label="Curta", audio_file_path=str(t_short), duration_ms=400,
            words=[_make_word("m1", "Um", 0, 180), _make_word("m2", "Dois", 200, 380)],
        )
        tk_b = VoiceTrack(
            id="tkb", speaker="B", take_label="Longa", audio_file_path=str(t_long), duration_ms=800,
            words=[_make_word("m1", "Um", 0, 350), _make_word("m2", "Dois", 400, 780)],
        )
        ln_multi1 = DialogueLine(
            id="lm1", speaker="CORO", text="Um Dois", start_ms=0, end_ms=800, audio_path=str(t_long),
            active_track_id="tkb", voice_tracks=[tk_a, tk_b],
            words=[_make_word("m1", "Um", 0, 350), _make_word("m2", "Dois", 400, 780)],
        )
        ln_multi2 = DialogueLine(
            id="lm2", speaker="C", text="Tres Quatro", start_ms=1000, end_ms=1600, audio_path=str(w_n1),
            words=[_make_word("n1", "Tres", 1000, 1280), _make_word("n2", "Quatro", 1300, 1600)],
        )
        proj_cut = ProjectModel(
            id="p-cut", title="Cut",
            selection_start_ms=450, selection_end_ms=1250,
            acts=[Act(id="a1", title="A1", scenes=[Scene(id="s1", title="S1", lines=[ln_multi1, ln_multi2])])],
        )
        res_cut = eng.delete_word_or_selection_with_ripple(proj_cut)
        assert res_cut["ok"] is True
        # Corte [450..1250] só alcança o final de tk_b (longa) e início de lm2; tk_a (400ms) permanece intacta
        assert tk_a.duration_ms == 400
        assert tk_b.duration_ms < 800
        assert ln_multi2.start_ms < 1000
    finally:
        eng.close()
