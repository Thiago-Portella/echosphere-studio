"""
Suíte de Testes Adversariais Empíricos do Challenger 1 (Milestone 1).
Foco Adversarial:
1. Parsing de múltiplos locutores com entradas caóticas (mistura de ',', '+', '&', pontuações,
   espaços irregulares, acentos, strings longas até 120 caracteres e além).
2. Tentativa de estourar o limite de tracks em DialogueLine.add_voice_track (forçar mais tracks que speakers).
3. Deduplicação de faixas para o mesmo locutor (case-insensitive, whitespace, overdub, takes sucessivos).
4. Sincronização, idempotência de serialização e higiene estrita de disco.
"""
from __future__ import annotations

from pathlib import Path
from typing import Generator
import pytest

from backend.main import state
from backend.models.project import (
    Act,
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
    """Garante ambiente limpo antes e depois de cada teste (Higiene Estrita de Disco)."""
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
# 1. Parsing de Múltiplos Locutores com Entradas Caóticas
# ==============================================================================

def test_chaotic_speaker_parsing_mixed_delimiters() -> None:
    """Desafia parsing com misturas complexas de ',', '+', '&' e delimitadores repetidos."""
    service = WhisperAlignmentService()

    raw_script = """
    ALICE , + & BOB +++ CAROL &&& DAVE ,,, EVE: Falamos todos juntos!
    ,,, +++ &&& NARRADOR , CORVO: Entrada com delimitadores iniciais.
    LUCAS + TAVERNEIRO ,,, +++ &&&: Entrada com delimitadores finais.
    """
    lines = service.parse_raw_script_into_lines(raw_script)
    assert len(lines) == 3

    # Linha 1: mistura completa
    assert lines[0].speakers == ["ALICE", "BOB", "CAROL", "DAVE", "EVE"]
    assert lines[0].text == "Falamos todos juntos!"
    assert all(len(s) > 0 for s in lines[0].speakers)

    # Linha 2: delimitadores iniciais sem locutor espúrio
    assert lines[1].speakers == ["NARRADOR", "CORVO"]
    assert lines[1].text == "Entrada com delimitadores iniciais."

    # Linha 3: delimitadores finais ignorados
    assert lines[2].speakers == ["LUCAS", "TAVERNEIRO"]
    assert lines[2].text == "Entrada com delimitadores finais."


def test_chaotic_speaker_parsing_punctuations_and_symbols() -> None:
    """Desafia preservação de pontuações legítimas em nomes (hífens, pontos, números, apóstrofos)."""
    service = WhisperAlignmentService()

    raw_script = """
    DR. SILVA (OFICIAL) + ROBÔ V-31 & SR. SMITH-JONES #42: Relatório de prontidão.
    CAPITÃO-TENENTE D'ÁVILA + AGENTE 007: Operação autorizada.
    """
    # Regra de detecção de personagem: nomes DESCONHECIDOS com pontuação (".", "(", "#") não viram
    # personagem (evita falsos positivos); hífen, apóstrofo e dígitos são aceitos.
    lines = service.parse_raw_script_into_lines(raw_script)
    assert len(lines) == 2
    assert lines[0].speakers == ["NARRADOR"]
    assert lines[0].text.startswith("DR. SILVA (OFICIAL)")
    assert lines[1].speakers == ["CAPITÃO-TENENTE D'ÁVILA", "AGENTE 007"]

    # Quando os nomes já são personagens conhecidos do projeto, a pontuação é preservada
    known = {"DR. SILVA (OFICIAL)", "SR. SMITH-JONES #42"}
    lines_known = service.parse_raw_script_into_lines(raw_script, known_speakers=known)
    assert lines_known[0].speakers == ["DR. SILVA (OFICIAL)", "ROBÔ V-31", "SR. SMITH-JONES #42"]
    assert lines_known[1].speakers == ["CAPITÃO-TENENTE D'ÁVILA", "AGENTE 007"]


def test_chaotic_speaker_parsing_unicode_accents_and_international() -> None:
    """Desafia integridade de acentos Unicode e caracteres especiais latino/nórdicos."""
    service = WhisperAlignmentService()

    raw_script = """
    JOÃO DA SILVA & DR. FRANCÊS + LÍVIA D'ÁVILA + SØREN & MÜLLER: Encontro internacional.
    """
    expected = ["JOÃO DA SILVA", "DR. FRANCÊS", "LÍVIA D'ÁVILA", "SØREN", "MÜLLER"]
    # "DR. FRANCÊS" (com ponto) só é aceito se já for conhecido
    lines = service.parse_raw_script_into_lines(raw_script, known_speakers={"DR. FRANCÊS"})
    assert len(lines) == 1
    assert lines[0].speakers == expected
    assert "JOÃO DA SILVA" in lines[0].speaker

    # Acentos e letras nórdicas são aceitos em nomes desconhecidos
    plain = service.parse_raw_script_into_lines("JOÃO DA SILVA & LÍVIA D'ÁVILA + SØREN & MÜLLER: Olá.")
    assert plain[0].speakers == ["JOÃO DA SILVA", "LÍVIA D'ÁVILA", "SØREN", "MÜLLER"]


def test_chaotic_speaker_parsing_irregular_spaces_tabs_newlines() -> None:
    """Desafia resistência a espaços irregulares, múltiplos tabs e quebras de linha."""
    service = WhisperAlignmentService()

    raw_script = (
        "  \t  LUCAS   \t  ,  \t   TAVERNEIRO   +   NARRADOR   \t  :  \t  Texto com tabs e espaços  \t  \n"
    )
    lines = service.parse_raw_script_into_lines(raw_script)
    assert len(lines) == 1
    assert lines[0].speakers == ["LUCAS", "TAVERNEIRO", "NARRADOR"]
    assert lines[0].text == "Texto com tabs e espaços"


def test_chaotic_speaker_parsing_boundary_120_chars_and_beyond() -> None:
    """
    Desafia fronteira exata de 120 caracteres:
    - <= 120 chars: tratado como locutor válido e parsed em speakers.
    - > 120 chars: NÃO é tratado como locutor; vira texto da fala com locutor anterior.
    """
    service = WhisperAlignmentService()

    # Exatamente 120 caracteres no prefixo
    spk_part_120 = ("GUARDA_A_" + "A" * 48) + " + " + ("GUARDA_B_" + "B" * 48)  # 57 + 3 + 57 = 117 -> ajusta para 120
    padding = 120 - len(spk_part_120)
    spk_part_120 += "_" * padding
    assert len(spk_part_120) == 120

    raw_120 = f"NARRADOR: Início.\n{spk_part_120}: Fala com prefixo de exatos 120 caracteres."
    # Nomes desconhecidos longos/com "_" não viram personagem pela nova regra...
    lines_unknown = service.parse_raw_script_into_lines(raw_120)
    assert lines_unknown[1].speakers == ["NARRADOR"]
    # ...mas personagens já conhecidos do projeto são aceitos
    known_parts = {p.strip() for p in spk_part_120.split("+")}
    lines_120 = service.parse_raw_script_into_lines(raw_120, known_speakers=known_parts)
    assert len(lines_120) == 2
    assert len(lines_120[1].speakers) == 2
    assert lines_120[1].text == "Fala com prefixo de exatos 120 caracteres."

    # 121 caracteres (deve falhar no split de locutor e manter NARRADOR como locutor)
    spk_part_121 = spk_part_120 + "X"
    assert len(spk_part_121) == 121

    raw_121 = f"NARRADOR: Início.\n{spk_part_121}: Fala com prefixo de 121 caracteres."
    lines_121 = service.parse_raw_script_into_lines(raw_121)
    assert len(lines_121) == 2
    # Segunda linha mantém locutor anterior NARRADOR
    assert lines_121[1].speakers == ["NARRADOR"]
    assert lines_121[1].speaker == "NARRADOR"
    assert spk_part_121 in lines_121[1].text


def test_chaotic_speaker_parsing_colons_in_dialogue_content() -> None:
    """Desafia falas que contêm múltiplos dois-pontos ':' no próprio conteúdo da fala."""
    service = WhisperAlignmentService()

    raw_script = """
    LUCAS + TAVERNEIRO: Atenção: são 12:30 e o relógio tocou: corram!
    """
    lines = service.parse_raw_script_into_lines(raw_script)
    assert len(lines) == 1
    assert lines[0].speakers == ["LUCAS", "TAVERNEIRO"]
    assert lines[0].text == "Atenção: são 12:30 e o relógio tocou: corram!"


def test_chaotic_speaker_parsing_update_line_text_adversarial() -> None:
    """Desafia update_line_text com inputs extremos (apenas delimitadores, prefixos gigantes, aspas)."""
    el_service = state.elevenlabs
    proj = state.project
    line = proj.acts[0].scenes[0].lines[0]

    # 1. Delimitadores mistos caóticos
    res = el_service.update_line_text(
        proj, line.id, new_text="  GUARD 1 , + & GUARD 2 +++ ARCHER : Segurem a linha!  "
    )
    assert res["ok"] is True
    assert line.speakers == ["GUARD 1", "GUARD 2", "ARCHER"]
    assert line.text == "Segurem a linha!"

    # 2. Prefixo com aspas ou colchetes (ex: rubrica '[PAUSA]: texto') não deve virar locutor
    prev_speakers = list(line.speakers)
    res_bracket = el_service.update_line_text(
        proj, line.id, new_text="[SILÊNCIO DE 3S]: Continuou o diálogo."
    )
    assert res_bracket["ok"] is True
    assert line.speakers == prev_speakers  # Mantém locutores anteriores
    assert line.text == "[SILÊNCIO DE 3S]: Continuou o diálogo."

    # 3. String de 130 caracteres antes do ':' não vira locutor
    giant_prefix = "Z" * 130
    res_giant = el_service.update_line_text(
        proj, line.id, new_text=f"{giant_prefix}: Texto comum com prefixo gigante."
    )
    assert res_giant["ok"] is True
    assert line.speakers == prev_speakers
    assert giant_prefix in line.text


# ==============================================================================
# 2. Tentativas de Estourar o Limite de Tracks em add_voice_track
# ==============================================================================

def test_cannot_exceed_speakers_limit_single_speaker_50_takes() -> None:
    """
    Desafio Adversarial: Forçar 50 adições de faixa sucessivas em fala de 1 locutor.
    Valida que o número de faixas NUNCA ultrapassa o número de speakers (len == 1).
    """
    line = DialogueLine(
        id="line-stress-single",
        speaker="LUCAS",
        text="Permaneço vigilante.",
    )
    assert len(line.speakers) == 1
    assert len(line.voice_tracks) == 1

    for i in range(50):
        take = VoiceTrack(
            id=f"trk-lucas-take-{i}",
            speaker="LUCAS",
            audio_file_path=f"assets/audio/take_{i}.wav",
            cache_hash=f"hash_{i}",
            duration_ms=2000 + i * 10,
        )
        as_layer = (i % 3 == 0)
        as_active = (i % 2 == 0)
        res = line.add_voice_track(take, as_active=as_active, as_layer=as_layer)
        assert res is not None

        # Invariante estrita: len(voice_tracks) <= len(speakers)
        assert len(line.voice_tracks) <= len(line.speakers), (
            f"Iteração {i}: len(voice_tracks)={len(line.voice_tracks)} excedeu len(speakers)={len(line.speakers)}"
        )
        assert len(line.voice_tracks) == 1

    # Confirma que a última faixa atualizada possui as propriedades corretas
    assert line.voice_tracks[0].audio_file_path == "assets/audio/take_49.wav"
    assert line.voice_tracks[0].cache_hash == "hash_49"


def test_cannot_exceed_speakers_limit_multi_speakers_100_takes() -> None:
    """
    Desafio Adversarial: 100 adições de faixa alternando entre 3 locutores.
    Valida que len(voice_tracks) NUNCA ultrapassa 3.
    """
    line = DialogueLine(
        id="line-stress-triple",
        speaker="ALICE, BOB, CAROL",
        text="Três vozes em coro.",
    )
    assert len(line.speakers) == 3
    assert len(line.voice_tracks) == 1  # Faixa inicial para ALICE

    speakers = ["ALICE", "BOB", "CAROL"]
    for i in range(100):
        target_spk = speakers[i % 3]
        take = VoiceTrack(
            id=f"trk-{target_spk.lower()}-{i}",
            speaker=target_spk,
            audio_file_path=f"assets/audio/{target_spk.lower()}_{i}.wav",
            cache_hash=f"hash_{target_spk}_{i}",
            duration_ms=1500 + i,
        )
        line.add_voice_track(take, as_layer=True)

        assert len(line.voice_tracks) <= len(line.speakers), (
            f"Iteração {i}: len(voice_tracks)={len(line.voice_tracks)} excedeu len(speakers)={len(line.speakers)}"
        )
        assert len(line.voice_tracks) <= 3

    # Ao final, temos exatamente 3 faixas, uma para cada personagem
    assert len(line.voice_tracks) == 3
    active_speakers = {t.speaker for t in line.voice_tracks}
    assert active_speakers == {"ALICE", "BOB", "CAROL"}


def test_track_limit_with_none_or_empty_speaker_takes() -> None:
    """
    Desafio Adversarial: Adicionar faixas com speaker=None ou speaker=''
    não deve quebrar o limite nem criar faixas órfãs descontroladas.
    """
    line = DialogueLine(
        id="line-anon-takes",
        speaker="TAVERNEIRO, VIAJANTE",
        text="Dois na mesa.",
    )
    assert len(line.speakers) == 2

    # 1. Take com speaker=None e as_layer=False (re-take de voz principal)
    t_none = VoiceTrack(id="t-none-1", speaker=None, audio_file_path="assets/audio/none1.wav")
    line.add_voice_track(t_none, as_layer=False)
    assert len(line.voice_tracks) <= len(line.speakers)
    assert len(line.voice_tracks) == 1

    # 2. Take com speaker='' e as_layer=False
    t_empty = VoiceTrack(id="t-empty-1", speaker="   ", audio_file_path="assets/audio/empty1.wav")
    line.add_voice_track(t_empty, as_layer=False)
    assert len(line.voice_tracks) <= len(line.speakers)
    assert len(line.voice_tracks) == 1


def test_track_limit_when_speakers_reduced_adversarially() -> None:
    """
    Desafio Adversarial: Se speakers for reduzido externamente (ex: de 2 para 1),
    adicionar faixas subsequentes deve respeitar len(voice_tracks) <= len(speakers).
    """
    line = DialogueLine(
        id="line-reduced",
        speaker="LUCAS, TAVERNEIRO",
        text="Diálogo duplo.",
    )
    line.add_voice_track(VoiceTrack(id="t-tav", speaker="TAVERNEIRO"), as_layer=True)
    assert len(line.voice_tracks) == 2
    assert len(line.speakers) == 2

    # Redução adversarial de speakers para 1
    line.speakers = ["LUCAS"]
    assert len(line.speakers) == 1

    # Nova adição para um novo locutor (CORVO) com as_layer=False
    line.add_voice_track(VoiceTrack(id="t-corvo", speaker="CORVO"), as_layer=False)

    # Invariante mantida: número de faixas não ultrapassa número de speakers
    assert len(line.voice_tracks) <= len(line.speakers)


# ==============================================================================
# 3. Deduplicação Rigorosa de Faixas para o Mesmo Locutor
# ==============================================================================

def test_deduplication_case_and_whitespace_insensitivity() -> None:
    """Desafia deduplicação com variações de caixa alta/baixa e espaços extras."""
    line = DialogueLine(
        id="line-case-dedup",
        speaker="LUCAS",
        text="Apenas eu.",
    )
    initial_track_id = line.voice_tracks[0].id

    # Variações: "lucas", "  Lucas  ", "LUCAS", "\tLuCaS\t"
    variations = ["lucas", "  Lucas  ", "LUCAS", "\tLuCaS\t"]
    for idx, var in enumerate(variations):
        take = VoiceTrack(
            id=f"t-var-{idx}",
            speaker=var,
            audio_file_path=f"assets/audio/var_{idx}.wav",
            duration_ms=1000 + idx * 50,
        )
        line.add_voice_track(take, as_layer=False)

        assert len(line.voice_tracks) == 1
        assert line.voice_tracks[0].id == initial_track_id
        assert line.voice_tracks[0].audio_file_path == f"assets/audio/var_{idx}.wav"
        assert line.voice_tracks[0].duration_ms == 1000 + idx * 50


def test_deduplication_with_as_layer_true_does_not_duplicate() -> None:
    """
    Desafia deduplicação quando as_layer=True é chamado para um locutor já existente.
    Deve atualizar a faixa daquele locutor e marcá-la enabled=True sem criar duplicata.
    """
    line = DialogueLine(
        id="line-layer-dedup",
        speaker="LUCAS, TAVERNEIRO",
        text="Confronto.",
    )
    # Adiciona taverneiro como camada
    line.add_voice_track(VoiceTrack(id="t-tav-1", speaker="TAVERNEIRO"), as_layer=True)
    assert len(line.voice_tracks) == 2

    # Chama novamente para TAVERNEIRO com as_layer=True
    res = line.add_voice_track(
        VoiceTrack(
            id="t-tav-2",
            speaker="TAVERNEIRO",
            audio_file_path="assets/audio/tav_take2.wav",
            cache_hash="hash_tav_2",
        ),
        as_layer=True,
    )

    # Permanece com 2 faixas (sem duplicar Taverneiro)
    assert len(line.voice_tracks) == 2
    assert res.audio_file_path == "assets/audio/tav_take2.wav"
    tav_track = next(t for t in line.voice_tracks if t.speaker == "TAVERNEIRO")
    assert tav_track.audio_file_path == "assets/audio/tav_take2.wav"
    assert tav_track.cache_hash == "hash_tav_2"
    assert tav_track.enabled is True


def test_deduplication_preserves_acoustic_properties_and_sync() -> None:
    """
    Verifica que re-take para o mesmo locutor atualiza campos acústicos se informados
    e preserva sincronização com audio_path e cache_hash da fala.
    """
    line = DialogueLine(
        id="line-sync-check",
        speaker="LUCAS",
        text="Sincronia ativa.",
    )

    plug = PluginInstance(instance_id="p-comp", plugin_id="reacomp", name="ReaComp")
    take = VoiceTrack(
        id="trk-lucas-sync",
        speaker="LUCAS",
        audio_file_path="assets/audio/lucas_sync.wav",
        cache_hash="hash_sync_123",
        fx_chain=[plug],
        spatial_explicitly_set=True,
        fx_explicitly_set=True,
    )
    line.add_voice_track(take, as_active=True, as_layer=False)

    assert line.audio_path == "assets/audio/lucas_sync.wav"
    assert line.cache_hash == "hash_sync_123"
    assert line.voice_tracks[0].spatial_explicitly_set is True
    assert line.voice_tracks[0].fx_explicitly_set is True
    assert len(line.voice_tracks[0].fx_chain) == 1
    assert line.voice_tracks[0].fx_chain[0].name == "ReaComp"


# ==============================================================================
# 4. Idempotência de Serialização com Locutores Caóticos
# ==============================================================================

def test_chaotic_speakers_serialization_idempotency() -> None:
    """
    Garante que um projeto contendo falas com locutores caóticos e múltiplas faixas
    passa por model_dump() -> model_validate() com preservação idêntica de estado.
    """
    sc = Scene(id="sc-chaotic-1", title="Cena Caótica")

    line1 = DialogueLine(
        id="l-c1",
        speaker="GUARDA 1 , + & GUARDA 2 +++ NARRADOR",
        text="Alerta máximo!",
    )
    line1.add_voice_track(
        VoiceTrack(id="trk-g2", speaker="GUARDA 2", audio_file_path="assets/audio/g2.wav"),
        as_layer=True,
    )
    line1.add_voice_track(
        VoiceTrack(id="trk-narr", speaker="NARRADOR", audio_file_path="assets/audio/narr.wav"),
        as_layer=True,
    )
    sc.lines.append(line1)

    proj = ProjectModel(
        id="proj-chaotic-test",
        title="História com Locutores Caóticos",
        acts=[Act(id="act-1", title="Ato I", scenes=[sc])],
    )

    # Roundtrip de serialização profunda
    dumped = proj.model_dump()
    restored = ProjectModel.model_validate(dumped)

    restored_line = restored.acts[0].scenes[0].lines[0]
    assert restored_line.speakers == ["GUARDA 1", "GUARDA 2", "NARRADOR"]
    assert len(restored_line.voice_tracks) == 3
    assert len(restored_line.voice_tracks) <= len(restored_line.speakers)
    assert restored_line.is_multi_track is True
    assert restored_line.get_active_track() is not None
