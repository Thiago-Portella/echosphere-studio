"""
Suíte de Testes Automatizados para o Milestone 1 (M1):
Modelos Pydantic, Personagens 1:1, Falas Multi-Speakers (1..N),
Limite Estrito de VoiceTracks (len(voice_tracks) <= len(speakers)) e Herança Acústica.

Requisitos Validados:
- R1: Vínculo 1:1 entre Personagem e Voz ElevenLabs com expressividade livre.
- R2: Falas Multi-Personagens (1..N) com delimitadores vírgula, '+' e '&'.
- R2: Limite estrito de voice_tracks (len(voice_tracks) <= len(speakers)) e atualização de faixas sem duplicação.
- Retrocompatibilidade estrita com JSON legado e higiene de disco.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Generator
import pytest

from backend.main import state
from backend.models.project import (
    DialogueLine,
    PluginInstance,
    ProjectModel,
    Scene,
    SpatialPreset,
    VoiceCastMember,
    VoiceTrack,
    WordToken,
)
from backend.services.elevenlabs_service import ElevenLabsDialogueService
from backend.services.whisper_service import WhisperAlignmentService

AUDIO_DIR = Path(__file__).resolve().parent.parent.parent / "assets" / "audio"
PROJECTS_DIR = Path(__file__).resolve().parent.parent.parent / "projects"


@pytest.fixture(autouse=True)
def clean_environment() -> Generator[None, None, None]:
    """Garante ambiente limpo antes e depois de cada teste (Higiene de Disco)."""
    state.telemetry.set_enabled(True)
    try:
        state.open_project("demo")
        state.undo_stack.clear()
        state.redo_stack.clear()
        yield
    finally:
        try:
            state.open_project("demo")
        except Exception:
            pass

        if AUDIO_DIR.exists():
            for f in AUDIO_DIR.glob("take_*"):
                try:
                    f.unlink(missing_ok=True)
                except Exception:
                    pass
            for f in AUDIO_DIR.glob("test_*"):
                try:
                    f.unlink(missing_ok=True)
                except Exception:
                    pass


# ==============================================================================
# 1. Testes de Modelos Pydantic: Campos Acústicos e Defaults
# ==============================================================================

def test_voice_cast_member_acoustic_fields_and_defaults() -> None:
    """Valida que VoiceCastMember armazena campos acústicos com defaults seguros."""
    member = VoiceCastMember(
        speaker="VIAJANTE",
        voice_id="v-traveler-01",
        voice_name="Viajante Misterioso",
    )
    assert member.spatial_preset == SpatialPreset.CENTER_CLOSE
    assert member.pan == 0.0
    assert member.gain_db == 0.0
    assert member.fx_chain == []

    # Customização acústica e roundtrip JSON
    plug = PluginInstance(
        instance_id="p-1",
        plugin_id="reavocoder",
        name="ReaVocoder",
    )
    member.spatial_preset = SpatialPreset.RIGHT_CLOSE
    member.pan = 0.45
    member.gain_db = -2.5
    member.fx_chain.append(plug)

    dumped = member.model_dump()
    assert dumped["spatial_preset"] == "RIGHT_CLOSE"
    assert dumped["pan"] == 0.45
    assert dumped["gain_db"] == -2.5
    assert len(dumped["fx_chain"]) == 1

    restored = VoiceCastMember.model_validate(dumped)
    assert restored.spatial_preset == SpatialPreset.RIGHT_CLOSE
    assert restored.pan == 0.45
    assert restored.gain_db == -2.5
    assert restored.fx_chain[0].name == "ReaVocoder"


def test_voice_track_acoustic_fields_and_flags() -> None:
    """Valida novos campos de cadeia FX e flags de override explícito em VoiceTrack."""
    track = VoiceTrack(
        id="trk-1",
        speaker="LUCAS",
        label="Voz Principal",
    )
    assert track.fx_chain == []
    assert track.spatial_explicitly_set is False
    assert track.fx_explicitly_set is False

    track.spatial_explicitly_set = True
    track.fx_explicitly_set = True
    track.fx_chain.append(
        PluginInstance(instance_id="p-eq", plugin_id="reaeq", name="ReaEQ")
    )

    dumped = track.model_dump()
    assert dumped["spatial_explicitly_set"] is True
    assert dumped["fx_explicitly_set"] is True
    assert len(dumped["fx_chain"]) == 1

    restored = VoiceTrack.model_validate(dumped)
    assert restored.spatial_explicitly_set is True
    assert restored.fx_explicitly_set is True
    assert restored.fx_chain[0].plugin_id == "reaeq"


def test_dialogue_line_multi_speakers_and_acoustic_fields() -> None:
    """Valida campos speakers, last_generated_speaker e estado acústico em DialogueLine."""
    line = DialogueLine(
        id="line-m1",
        speaker="NARRADOR",
        text="A tempestade se aproximava.",
    )
    assert line.speakers == ["NARRADOR"]
    assert line.last_generated_speaker is None
    assert line.spatial_explicitly_set is False
    assert line.fx_explicitly_set is False
    assert line.fx_chain == []


def test_project_model_last_generated_speaker() -> None:
    """Valida o rastreamento do último locutor gerado em ProjectModel."""
    proj = ProjectModel()
    assert proj.last_generated_speaker is None

    proj.last_generated_speaker = "TAVERNEIRO"
    dumped = proj.model_dump()
    assert dumped["last_generated_speaker"] == "TAVERNEIRO"

    restored = ProjectModel.model_validate(dumped)
    assert restored.last_generated_speaker == "TAVERNEIRO"


# ==============================================================================
# 2. Requisito R1: Identidade 1:1 entre Personagem e Voz ElevenLabs
# ==============================================================================

def test_r1_cycle_speaker_voice_preserves_acoustics_and_syncs_active_track() -> None:
    """
    R1: cycle_speaker_voice deve alterar a voz do personagem preservando
    suas configurações acústicas (spatial_preset, pan, gain_db, fx_chain)
    e sincronizar a VoiceTrack daquele personagem na fala ativa da história.
    """
    service = state.elevenlabs
    proj = state.project

    # Configura perfil acústico customizado para VIAJANTE
    custom_fx = [
        PluginInstance(instance_id="plug-warm", plugin_id="tube_warmth", name="Tube Warmth")
    ]
    proj.voice_cast["VIAJANTE"] = VoiceCastMember(
        speaker="VIAJANTE",
        voice_id="old-voice-id",
        voice_name="Voz Antiga",
        spatial_preset=SpatialPreset.LEFT_FAR,
        pan=-0.65,
        gain_db=-1.5,
        fx_chain=custom_fx,
    )

    # Fala ativa selecionada pertence a VIAJANTE
    sc = proj.acts[0].scenes[0]
    line = sc.lines[0]
    line.speaker = "VIAJANTE"
    line.speakers = ["VIAJANTE"]
    line.voice_tracks[0].speaker = "VIAJANTE"
    line.voice_tracks[0].voice_id = "old-voice-id"
    line.voice_tracks[0].voice_name = "Voz Antiga"
    proj.selected_line_id = line.id

    # Troca de voz do VIAJANTE para uma nova voz do catálogo
    all_voices = service._get_merged_voice_catalog()
    target_voice = next((v for v in all_voices if v["voice_id"] != "old-voice-id"), all_voices[1])

    res = service.cycle_speaker_voice(
        project=proj,
        speaker="VIAJANTE",
        voice_id=target_voice["voice_id"],
    )
    assert res["ok"] is True

    # 1. Verifica que a nova voz foi atribuída no elenco
    member = proj.voice_cast["VIAJANTE"]
    assert member.voice_id == target_voice["voice_id"]
    assert member.voice_name == target_voice["voice_name"]

    # 2. Verifica preservação rigorosa do estado acústico
    assert member.spatial_preset == SpatialPreset.LEFT_FAR
    assert member.pan == -0.65
    assert member.gain_db == -1.5
    assert len(member.fx_chain) == 1
    assert member.fx_chain[0].plugin_id == "tube_warmth"

    # 3. Verifica sincronização da VoiceTrack da fala ativa
    active_line = sc.lines[0]
    assert active_line.voice_tracks[0].voice_id == target_voice["voice_id"]
    assert active_line.voice_tracks[0].voice_name == target_voice["voice_name"]


def test_r1_emotion_cue_remains_independent_per_line() -> None:
    """R1: A emoção da fala é independente e não é sobrescrita pela troca de voz."""
    service = state.elevenlabs
    proj = state.project

    sc = proj.acts[0].scenes[0]
    line = sc.lines[0]
    line.speaker = "TAVERNEIRO"
    line.speakers = ["TAVERNEIRO"]
    line.emotion_cue = "SUSSURRANDO"
    proj.selected_line_id = line.id

    # Troca a voz do taverneiro
    all_voices = service._get_merged_voice_catalog()
    service.cycle_speaker_voice(proj, "TAVERNEIRO", voice_id=all_voices[0]["voice_id"])

    # Emoção continua SUSSURRANDO
    assert line.emotion_cue == "SUSSURRANDO"


# ==============================================================================
# 3. Requisito R2: Parsing de Múltiplos Personagens (Delimitadores ',', '+', '&')
# ==============================================================================

def test_r2_dialogue_line_parsing_delimiters() -> None:
    """R2: Normalização segura em DialogueLine com delimitadores vírgula, '+' e '&'."""
    # 1. Delimitador vírgula
    line_comma = DialogueLine(
        id="l-comma",
        speaker="GUARDA 1, GUARDA 2",
        text="Alto lá!",
    )
    assert line_comma.speakers == ["GUARDA 1", "GUARDA 2"]
    assert line_comma.speaker == "GUARDA 1, GUARDA 2"

    # 2. Delimitador '+'
    line_plus = DialogueLine(
        id="l-plus",
        speaker="LUCAS + TAVERNEIRO",
        text="Venham depressa!",
    )
    assert line_plus.speakers == ["LUCAS", "TAVERNEIRO"]

    # 3. Delimitador '&'
    line_amp = DialogueLine(
        id="l-amp",
        speaker="CORVO & NARRADOR",
        text="O silêncio reinou.",
    )
    assert line_amp.speakers == ["CORVO", "NARRADOR"]

    # 4. Delimitadores mistos e espaços irregulares
    line_mixed = DialogueLine(
        id="l-mix",
        speaker="  ALICE ,  BOB + CAROL & DAVE  ",
        text="Em uníssono.",
    )
    assert line_mixed.speakers == ["ALICE", "BOB", "CAROL", "DAVE"]

    # 5. Sincronização via atribuição de atributo
    line_mixed.speaker = "NOVO 1, NOVO 2"
    assert line_mixed.speakers == ["NOVO 1", "NOVO 2"]


def test_r2_whisper_service_parse_raw_script_multi_speakers() -> None:
    """R2: WhisperAlignmentService detecta múltiplos locutores e prefixos longos até 120 caracteres."""
    service = WhisperAlignmentService()

    raw_script = """
    NARRADOR: Era uma vez em uma terra distante.
    GUARDA 1, GUARDA 2: Quem ousa invadir os portões da cidadela?
    LUCAS + TAVERNEIRO: Viemos em paz, apenas buscando abrigo contra a tempestade!
    CORVO & SOMBRA: Tarde demais...
    """

    lines = service.parse_raw_script_into_lines(raw_script)
    assert len(lines) == 4

    # Linha 1: locutor único
    assert lines[0].speakers == ["NARRADOR"]
    assert lines[0].speaker == "NARRADOR"

    # Linha 2: vírgula
    assert lines[1].speakers == ["GUARDA 1", "GUARDA 2"]
    assert "GUARDA 1, GUARDA 2" in lines[1].speaker

    # Linha 3: '+'
    assert lines[2].speakers == ["LUCAS", "TAVERNEIRO"]

    # Linha 4: '&'
    assert lines[3].speakers == ["CORVO", "SOMBRA"]


def test_r2_elevenlabs_update_line_text_multi_speakers() -> None:
    """R2: update_line_text expande prefixos longos e normaliza múltiplos locutores."""
    service = state.elevenlabs
    proj = state.project
    sc = proj.acts[0].scenes[0]
    line = sc.lines[0]

    # Atualiza texto no formato "PERSONAGEM 1, PERSONAGEM 2: Texto"
    res = service.update_line_text(
        project=proj,
        line_id=line.id,
        new_text="GUARDA REAL 1, GUARDA REAL 2: Ninguém passa sem autorização do rei!",
    )
    assert res["ok"] is True
    assert line.speakers == ["GUARDA REAL 1", "GUARDA REAL 2"]
    assert line.speaker == "GUARDA REAL 1, GUARDA REAL 2"
    assert line.text == "Ninguém passa sem autorização do rei!"


# ==============================================================================
# 4. Requisito R2: Limite Estrito de VoiceTracks (len <= len(speakers)) e Deduplicação
# ==============================================================================

def test_r2_strict_voice_track_limit_single_speaker_deduplication() -> None:
    """
    R2: Em falas com 1 personagem, múltiplas adições/takes para aquele personagem
    atualizam a faixa existente sem criar faixas duplicadas (len(voice_tracks) <= len(speakers)).
    """
    line = DialogueLine(
        id="line-strict-1",
        speaker="LUCAS",
        text="Estou sozinho nesta torre.",
    )
    assert len(line.speakers) == 1
    assert len(line.voice_tracks) == 1
    initial_track_id = line.voice_tracks[0].id

    # 1. Simula novo take da ElevenLabs para LUCAS (as_layer=False)
    take2 = VoiceTrack(
        id="trk-lucas-take2",
        speaker="LUCAS",
        voice_id="v-lucas",
        audio_file_path="assets/audio/lucas_take2.wav",
        cache_hash="hash_take_2",
        duration_ms=3000,
    )
    res_track = line.add_voice_track(take2, as_active=True, as_layer=False)

    # Deve ter atualizado a faixa existente e mantido len == 1
    assert len(line.voice_tracks) == 1
    assert len(line.voice_tracks) <= len(line.speakers)
    assert line.voice_tracks[0].id == initial_track_id
    assert line.voice_tracks[0].audio_file_path == "assets/audio/lucas_take2.wav"
    assert line.voice_tracks[0].cache_hash == "hash_take_2"
    assert line.voice_tracks[0].duration_ms == 3000

    # 2. Simula terceiro take (as_layer=False)
    take3 = VoiceTrack(
        id="trk-lucas-take3",
        speaker="LUCAS",
        audio_file_path="assets/audio/lucas_take3.wav",
        cache_hash="hash_take_3",
        duration_ms=3500,
    )
    line.add_voice_track(take3, as_active=True, as_layer=False)

    assert len(line.voice_tracks) == 1
    assert len(line.voice_tracks) <= len(line.speakers)
    assert line.voice_tracks[0].audio_file_path == "assets/audio/lucas_take3.wav"


def test_r2_strict_voice_track_limit_multi_speakers() -> None:
    """
    R2: Em falas com 2 personagens (ex: 'GUARDA 1, GUARDA 2'), o limite de faixas
    é exatamente 2 (1 por personagem). Retakes para qualquer um dos dois atualizam
    a faixa respectiva sem ultrapassar len(speakers).
    """
    line = DialogueLine(
        id="line-guards",
        speaker="GUARDA 1, GUARDA 2",
        text="Rendam-se!",
    )
    assert len(line.speakers) == 2
    assert len(line.voice_tracks) == 1  # Faixa primária para GUARDA 1

    # 1. Adiciona a faixa de GUARDA 2
    track_g2 = VoiceTrack(
        id="trk-g2",
        speaker="GUARDA 2",
        voice_id="v-guard-2",
        audio_file_path="assets/audio/g2.wav",
        cache_hash="hash_g2",
        duration_ms=1800,
    )
    line.add_voice_track(track_g2, as_layer=True)

    assert len(line.voice_tracks) == 2
    assert len(line.voice_tracks) <= len(line.speakers)
    assert {t.speaker for t in line.voice_tracks} == {"GUARDA 1", "GUARDA 2"}

    # 2. Gera novo take para GUARDA 1 (não deve adicionar 3ª faixa)
    g1_new_take = VoiceTrack(
        id="trk-g1-take2",
        speaker="GUARDA 1",
        audio_file_path="assets/audio/g1_take2.wav",
        cache_hash="hash_g1_take2",
        duration_ms=2100,
    )
    line.add_voice_track(g1_new_take, as_active=False, as_layer=False)

    assert len(line.voice_tracks) == 2
    assert len(line.voice_tracks) <= len(line.speakers)
    g1_track = next(t for t in line.voice_tracks if t.speaker == "GUARDA 1")
    assert g1_track.audio_file_path == "assets/audio/g1_take2.wav"

    # 3. Gera novo take para GUARDA 2 (não deve adicionar faixa)
    g2_new_take = VoiceTrack(
        id="trk-g2-take2",
        speaker="GUARDA 2",
        audio_file_path="assets/audio/g2_take2.wav",
        cache_hash="hash_g2_take2",
        duration_ms=2200,
    )
    line.add_voice_track(g2_new_take, as_active=False, as_layer=False)

    assert len(line.voice_tracks) == 2
    assert len(line.voice_tracks) <= len(line.speakers)
    g2_track = next(t for t in line.voice_tracks if t.speaker == "GUARDA 2")
    assert g2_track.audio_file_path == "assets/audio/g2_take2.wav"


# ==============================================================================
# 5. Retrocompatibilidade e Higiene de Disco
# ==============================================================================

def test_backward_compatibility_legacy_project_json() -> None:
    """Garante que projetos .echo.json legados sem os novos campos carregam 100% perfeitamente."""
    legacy_json = {
        "id": "proj-legacy",
        "title": "Projeto Legado",
        "acts": [
            {
                "id": "act-1",
                "title": "Ato I",
                "scenes": [
                    {
                        "id": "scene-1",
                        "title": "Cena 1",
                        "lines": [
                            {
                                "id": "line-legacy-1",
                                "speaker": "VIAJANTE",
                                "text": "Uma linha legada sem speakers nem fx.",
                                "audio_path": "assets/audio/sample.wav",
                            }
                        ],
                    }
                ],
            }
        ],
        "voice_cast": {
            "VIAJANTE": {
                "speaker": "VIAJANTE",
                "voice_id": "v-1",
                "voice_name": "Viajante",
            }
        },
    }

    proj = ProjectModel.model_validate(legacy_json)
    assert proj.last_generated_speaker is None

    line = proj.acts[0].scenes[0].lines[0]
    assert line.speakers == ["VIAJANTE"]
    assert line.last_generated_speaker is None
    assert line.spatial_explicitly_set is False
    assert line.fx_explicitly_set is False
    assert line.fx_chain == []
    assert len(line.voice_tracks) == 1
    assert line.voice_tracks[0].speaker == "VIAJANTE"

    member = proj.voice_cast["VIAJANTE"]
    assert member.spatial_preset == SpatialPreset.CENTER_CLOSE
    assert member.pan == 0.0
    assert member.gain_db == 0.0
    assert member.fx_chain == []
