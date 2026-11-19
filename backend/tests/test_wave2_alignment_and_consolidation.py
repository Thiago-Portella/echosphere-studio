# Role: policy
"""Testes TDD da Onda 2 (Spec 0002):
1. Alinhamento Acústico Forçado (`AcousticForcedAligner`) respeitando silêncio inicial, pausas internas e silêncio final.
2. Consolidação Autônoma de Mídias do Projeto (`MediaConsolidator.consolidate_project_media` e comando `/consolidar`).
3. Limpeza Segura de Takes Órfãos (`MediaConsolidator.purge_orphan_takes` e comando `/limpar takes`).
"""

from __future__ import annotations

from pathlib import Path
import numpy as np
import soundfile as sf

from backend.models.project import (
    Act,
    AnchoredEvent,
    DialogueLine,
    ProjectModel,
    Scene,
    StemLayer,
    VoiceTrack,
)
from backend.services.acoustic_forced_aligner import AcousticForcedAligner
from backend.services.media_consolidator import MediaConsolidator


def test_scenario_1_acoustic_forced_alignment_respects_silences_and_speech_islands(tmp_path: Path) -> None:
    """
    Cenário 1 (Spec 0002):
    Dado um arquivo WAV de 3000ms contendo:
      - 0..400ms: silêncio inicial
      - 400..1000ms: locução de 'Olá'
      - 1000..1600ms: pausa interna de 600ms
      - 1600..2500ms: locução de 'mundo'
      - 2500..3000ms: silêncio final
    Quando alinhado ao texto 'Olá mundo', as duas palavras caem nas respectivas ilhas vocais.
    """
    sr = 44100
    total_samples = sr * 3
    sig = np.zeros((total_samples, 2), dtype=np.float32)

    # Ilha 1: 400ms a 1000ms ("Olá")
    s1, e1 = int(sr * 0.40), int(sr * 1.00)
    t1 = np.linspace(0, 0.60, e1 - s1, endpoint=False, dtype=np.float32)
    burst1 = (0.45 * np.sin(2 * np.pi * 220 * t1)).astype(np.float32)
    sig[s1:e1, 0] = burst1
    sig[s1:e1, 1] = burst1

    # Ilha 2: 1600ms a 2500ms ("mundo")
    s2, e2 = int(sr * 1.60), int(sr * 2.50)
    t2 = np.linspace(0, 0.90, e2 - s2, endpoint=False, dtype=np.float32)
    burst2 = (0.45 * np.sin(2 * np.pi * 180 * t2)).astype(np.float32)
    sig[s2:e2, 0] = burst2
    sig[s2:e2, 1] = burst2

    wav_path = tmp_path / "speech_islands.wav"
    sf.write(str(wav_path), sig, sr)

    aligner = AcousticForcedAligner(sample_rate=sr)
    tokens = aligner.align_waveform_to_text(
        audio_data=sig,
        sample_rate=sr,
        text="Olá mundo",
        line_start_ms=0,
        line_id="line-islands",
    )
    assert len(tokens) == 2
    w_ola, w_mundo = tokens[0], tokens[1]
    assert w_ola.text == "Olá"
    assert w_mundo.text == "mundo"

    # 'Olá' deve começar perto de 400ms e terminar perto de 1000ms (nunca no buraco 1050..1550ms)
    assert 330 <= w_ola.start_ms <= 500
    assert 900 <= w_ola.end_ms <= 1080

    # 'mundo' deve começar perto de 1600ms e terminar perto de 2500ms
    assert 1520 <= w_mundo.start_ms <= 1700
    assert 2400 <= w_mundo.end_ms <= 2580


def test_scenario_2_consolidate_project_media(tmp_path: Path) -> None:
    """Cenário 2 (Spec 0002): Consolidação autônoma de mídias do projeto em projects/<slug>_media/."""
    base_dir = tmp_path / "studio"
    (base_dir / "projects").mkdir(parents=True)
    (base_dir / "assets" / "audio").mkdir(parents=True)
    ext_dir = tmp_path / "external_sfx"
    ext_dir.mkdir(parents=True)

    sr = 44100
    dummy = (0.2 * np.ones((4410, 2), dtype=np.float32))
    take_wav = base_dir / "assets" / "audio" / "take_l1_100.wav"
    sfx_wav = ext_dir / "trovao.wav"
    sf.write(str(take_wav), dummy, sr)
    sf.write(str(sfx_wav), dummy, sr)

    line = DialogueLine(
        id="l1",
        speaker="NARRADOR",
        text="Tempestade",
        audio_path=str(take_wav),
        voice_tracks=[VoiceTrack(id="t1", audio_file_path=str(take_wav), enabled=True)],
    )
    evt = AnchoredEvent(
        id="ev1",
        name="SFX: Trovão",
        layer=StemLayer.SFX,
        asset_path=str(sfx_wav),
    )
    sc = Scene(id="sc1", title="Cena 1", lines=[line], scene_events=[evt])
    proj = ProjectModel(id="proj-tempestade", title="A Tempestade", acts=[Act(id="a1", title="Ato 1", scenes=[sc])])

    consolidator = MediaConsolidator(base_dir)
    res = consolidator.consolidate_project_media(proj)
    assert res["ok"] is True
    assert res["copied_count"] == 2
    media_dir = Path(res["media_dir"])
    assert media_dir.exists()
    line_audio_rel = Path(proj.acts[0].scenes[0].lines[0].audio_path or "")
    evt_asset_rel = Path(proj.acts[0].scenes[0].scene_events[0].asset_path or "")
    assert not line_audio_rel.is_absolute() and (base_dir / line_audio_rel).resolve().parent == media_dir
    assert not evt_asset_rel.is_absolute() and (base_dir / evt_asset_rel).resolve().parent == media_dir


def test_scenario_3_purge_orphan_takes_respects_active_and_undo(tmp_path: Path) -> None:
    """Cenário 3 (Spec 0002): Expurga takes órfãos preservando ativos e referenciados no Undo."""
    base_dir = tmp_path / "studio_purge"
    audio_dir = base_dir / "assets" / "audio"
    projects_dir = base_dir / "projects"
    audio_dir.mkdir(parents=True)
    projects_dir.mkdir(parents=True)

    sr = 44100
    dummy = np.zeros((2205, 2), dtype=np.float32)
    take_active = audio_dir / "take_l1_active.wav"
    take_undo = audio_dir / "take_l1_undo.wav"
    take_orphan = audio_dir / "take_l1_orphan.wav"
    sf.write(str(take_active), dummy, sr)
    sf.write(str(take_undo), dummy, sr)
    sf.write(str(take_orphan), dummy, sr)

    line_active = DialogueLine(
        id="l1",
        speaker="NARRADOR",
        text="Ativo",
        audio_path=str(take_active),
        voice_tracks=[VoiceTrack(id="t1", audio_file_path=str(take_active), enabled=True)],
    )
    proj_active = ProjectModel(
        id="proj-1",
        title="Projeto 1",
        acts=[Act(id="a1", title="Ato 1", scenes=[Scene(id="s1", title="Cena 1", lines=[line_active])])],
    )

    line_undo = DialogueLine(
        id="l1",
        speaker="NARRADOR",
        text="Undo",
        audio_path=str(take_undo),
        voice_tracks=[VoiceTrack(id="t1", audio_file_path=str(take_undo), enabled=True)],
    )
    proj_undo = ProjectModel(
        id="proj-1",
        title="Projeto 1",
        acts=[Act(id="a1", title="Ato 1", scenes=[Scene(id="s1", title="Cena 1", lines=[line_undo])])],
    )
    undo_stack = [{"label": "Corte anterior", "snapshot": proj_undo.model_dump()}]

    consolidator = MediaConsolidator(base_dir)
    res = consolidator.purge_orphan_takes(
        active_project=proj_active,
        undo_stack=undo_stack,
        redo_stack=[],
    )
    assert res["ok"] is True
    assert res["removed_count"] == 1
    assert take_active.exists()
    assert take_undo.exists()
    assert not take_orphan.exists()


def test_scenario_4_consolidate_and_purge_unaligned_audio_paths(tmp_path: Path) -> None:
    """Cenário 4: Consolidação e purga protegendo unaligned_audio_path de voice tracks."""
    base_dir = tmp_path / "studio_unaligned"
    audio_dir = base_dir / "assets" / "audio"
    audio_dir.mkdir(parents=True)

    sr = 44100
    dummy = np.zeros((2205, 2), dtype=np.float32)
    take_aligned = audio_dir / "take_aligned.wav"
    take_unaligned = audio_dir / "take_unaligned.wav"
    take_orphan = audio_dir / "take_orphan_extra.wav"
    sf.write(str(take_aligned), dummy, sr)
    sf.write(str(take_unaligned), dummy, sr)
    sf.write(str(take_orphan), dummy, sr)

    trk = VoiceTrack(
        id="t-unaligned",
        audio_file_path=str(take_aligned),
        unaligned_audio_path=str(take_unaligned),
        enabled=True,
    )
    line = DialogueLine(id="l1", speaker="NARRADOR", text="Fala", audio_path=str(take_aligned), voice_tracks=[trk])
    proj = ProjectModel(id="proj-unaligned", title="Unaligned Story", acts=[Act(id="a1", title="Ato", scenes=[Scene(id="s1", title="Cena", lines=[line])])])

    consolidator = MediaConsolidator(base_dir)
    c_res = consolidator.consolidate_project_media(proj)
    assert c_res["ok"] is True
    assert c_res["copied_count"] == 2

    media_dir = Path(c_res["media_dir"])
    trk_out = proj.acts[0].scenes[0].lines[0].voice_tracks[0]
    aligned_rel = Path(trk_out.audio_file_path or "")
    unaligned_rel = Path(trk_out.unaligned_audio_path or "")
    assert not aligned_rel.is_absolute() and (base_dir / aligned_rel).resolve().parent == media_dir
    assert not unaligned_rel.is_absolute() and (base_dir / unaligned_rel).resolve().parent == media_dir

    # Testa purga criando projeto separado com caminhos ainda na pasta de áudios brutos
    proj_to_purge = ProjectModel(
        id="proj-purge-unaligned",
        title="Purge Story",
        acts=[
            Act(
                id="a1",
                title="Ato",
                scenes=[
                    Scene(
                        id="s1",
                        title="Cena",
                        lines=[
                            DialogueLine(
                                id="l1",
                                speaker="NARRADOR",
                                text="Fala",
                                audio_path=str(take_aligned),
                                voice_tracks=[
                                    VoiceTrack(
                                        id="t-unaligned",
                                        audio_file_path=str(take_aligned),
                                        unaligned_audio_path=str(take_unaligned),
                                        enabled=True,
                                    )
                                ],
                            )
                        ],
                    )
                ],
            )
        ],
    )
    p_res = consolidator.purge_orphan_takes(active_project=proj_to_purge)
    assert p_res["ok"] is True
    assert p_res["removed_count"] == 1
    assert take_aligned.exists()
    assert take_unaligned.exists()
    assert not take_orphan.exists()
