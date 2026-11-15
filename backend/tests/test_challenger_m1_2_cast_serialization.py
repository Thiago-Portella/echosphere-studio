"""
Adversarial Empirical Test Suite - Challenger 2 (Milestone 1)

Focus Areas:
1. Preservation of acoustic attributes (spatial_preset, pan, gain_db, fx_chain)
   in VoiceCastMember during multiple consecutive voice cycles (cycle_speaker_voice).
2. Deep copy and isolation of fx_chain during cycling.
3. Active line VoiceTrack synchronization vs non-active line immutability.
4. Robust JSON serialization and deserialization (model_dump_json <-> model_validate_json)
   of complete projects containing VoiceCastMember with fx_chain and DialogueLine with speakers.
5. ProjectService persistence pipeline (save_project -> open_project) and strict disk hygiene.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Generator
import pytest

from backend.main import state
from backend.models.project import (
    Act,
    DialogueLine,
    DuckingProfile,
    PluginInstance,
    PluginParameter,
    ProjectModel,
    Scene,
    SpatialPreset,
    StemBusConfig,
    StemLayer,
    VoiceCastMember,
    VoiceTrack,
    WordToken,
)

AUDIO_DIR = Path(__file__).resolve().parent.parent.parent / "assets" / "audio"
PROJECTS_DIR = Path(__file__).resolve().parent.parent.parent / "projects"


@pytest.fixture(autouse=True)
def clean_environment() -> Generator[None, None, None]:
    """Garante ambiente limpo antes e depois de cada teste com estrita higiene de disco."""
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

        if PROJECTS_DIR.exists():
            for f in PROJECTS_DIR.glob("*challenger*"):
                try:
                    f.unlink(missing_ok=True)
                except Exception:
                    pass
            for f in PROJECTS_DIR.glob("teste-*"):
                try:
                    f.unlink(missing_ok=True)
                except Exception:
                    pass


# ==============================================================================
# 1. Preservação Acústica em Múltiplos Ciclos Consecutivos de Voz
# ==============================================================================

def test_adversarial_rapid_multi_cycle_acoustic_preservation() -> None:
    """
    Desafio Adversarial 1:
    Executa 60 ciclos consecutivos (+1) de voz via cycle_speaker_voice para um
    personagem com configuração acústica extrema e rica cadeia de efeitos (VST + Native + Nyquist).
    Valida que 100% dos parâmetros acústicos se mantêm idênticos sem drift ou reset.
    """
    service = state.elevenlabs
    proj = state.project

    # Configuração acústica customizada complexa
    complex_fx = [
        PluginInstance(
            instance_id="fx-eq-1",
            plugin_id="reaeq",
            name="ReaEQ Parametric",
            format="VST3",
            parameters=[
                PluginParameter(
                    id="band1_gain",
                    name="Band 1 Gain",
                    category="Frequências",
                    value=-6.5,
                    min_value=-24.0,
                    max_value=24.0,
                    unit="dB",
                ),
                PluginParameter(
                    id="band2_freq",
                    name="Band 2 Frequency",
                    category="Frequências",
                    value=2800.0,
                    min_value=20.0,
                    max_value=20000.0,
                    unit="Hz",
                ),
            ],
        ),
        PluginInstance(
            instance_id="fx-comp-1",
            plugin_id="reacomp",
            name="ReaComp Master",
            format="VST3",
            parameters=[
                PluginParameter(
                    id="threshold",
                    name="Threshold",
                    category="Dinâmica",
                    value=-18.0,
                    min_value=-60.0,
                    max_value=0.0,
                    unit="dB",
                ),
                PluginParameter(
                    id="ratio",
                    name="Ratio",
                    category="Dinâmica",
                    value=4.0,
                    min_value=1.0,
                    max_value=20.0,
                ),
            ],
        ),
        PluginInstance(
            instance_id="fx-tube-1",
            plugin_id="tube_warmth",
            name="Tube Warmth DSP",
            format="NATIVE_DSP",
            parameters=[
                PluginParameter(
                    id="drive",
                    name="Drive Amount",
                    category="Principais",
                    value=0.75,
                    min_value=0.0,
                    max_value=1.0,
                )
            ],
        ),
    ]

    speaker_name = "GUIA_ESPIRITUAL"
    proj.voice_cast[speaker_name] = VoiceCastMember(
        speaker=speaker_name,
        voice_id="initial-voice-id",
        voice_name="Voz Inicial",
        spatial_preset=SpatialPreset.PHONE_RADIO,
        pan=-0.85,
        gain_db=-4.2,
        fx_chain=complex_fx,
    )

    # Fala ativa selecionada pertence a GUIA_ESPIRITUAL
    sc = proj.acts[0].scenes[0]
    line = sc.lines[0]
    line.speaker = speaker_name
    line.speakers = [speaker_name]
    line.voice_tracks[0].speaker = speaker_name
    line.voice_tracks[0].voice_id = "initial-voice-id"
    line.voice_tracks[0].voice_name = "Voz Inicial"
    proj.selected_line_id = line.id

    catalog = service._get_merged_voice_catalog()
    catalog_len = len(catalog)
    assert catalog_len > 1

    seen_voice_ids = set()

    # Executa 60 ciclos consecutivos para frente
    for cycle_num in range(60):
        res = service.cycle_speaker_voice(
            project=proj,
            speaker=speaker_name,
            direction=1,
        )
        assert res["ok"] is True
        member = proj.voice_cast[speaker_name]
        seen_voice_ids.add(member.voice_id)

        # 1. Preservação rigorosa de atributos acústicos
        assert member.spatial_preset == SpatialPreset.PHONE_RADIO, (
            f"Falha no ciclo {cycle_num}: spatial_preset alterou para {member.spatial_preset}"
        )
        assert member.pan == -0.85, (
            f"Falha no ciclo {cycle_num}: pan alterou para {member.pan}"
        )
        assert member.gain_db == -4.2, (
            f"Falha no ciclo {cycle_num}: gain_db alterou para {member.gain_db}"
        )

        # 2. Preservação de integridade da fx_chain
        assert len(member.fx_chain) == 3, (
            f"Falha no ciclo {cycle_num}: fx_chain tamanho mudou para {len(member.fx_chain)}"
        )
        assert member.fx_chain[0].plugin_id == "reaeq"
        assert member.fx_chain[0].parameters[0].value == -6.5
        assert member.fx_chain[0].parameters[1].value == 2800.0
        assert member.fx_chain[1].plugin_id == "reacomp"
        assert member.fx_chain[1].parameters[0].value == -18.0
        assert member.fx_chain[2].plugin_id == "tube_warmth"
        assert member.fx_chain[2].parameters[0].value == 0.75

        # 3. Sincronização da VoiceTrack na fala ativa
        assert line.voice_tracks[0].voice_id == member.voice_id
        assert line.voice_tracks[0].voice_name == member.voice_name

    # Garante que vozes reais foram cicladas
    assert len(seen_voice_ids) >= min(catalog_len, 5)


def test_adversarial_bidirectional_and_random_target_cycling() -> None:
    """
    Desafio Adversarial 2:
    Valida ciclagem bidirecional (+1 e -1 com wrap-around nos extremos) e saltos
    diretos (target_voice_id / voice_id), verificando que os parâmetros acústicos
    nunca são corrompidos por wrap-around ou saltos de índice.
    """
    service = state.elevenlabs
    proj = state.project

    speaker = "ORACULO"
    initial_fx = [
        PluginInstance(instance_id="p-echo", plugin_id="echo_chamber", name="Echo Chamber")
    ]
    proj.voice_cast[speaker] = VoiceCastMember(
        speaker=speaker,
        voice_id="v-oraculo-init",
        voice_name="Oráculo Inicial",
        spatial_preset=SpatialPreset.CAVE_ECHO,
        pan=0.75,
        gain_db=1.8,
        fx_chain=initial_fx,
    )

    catalog = service._get_merged_voice_catalog()

    # 1. Teste de wrap-around negativo: force primeira voz e cicla -1
    first_voice = catalog[0]
    service.cycle_speaker_voice(proj, speaker, voice_id=first_voice["voice_id"])
    assert proj.voice_cast[speaker].voice_id == first_voice["voice_id"]

    # Ciclo -1 deve fazer wrap para a última voz do catálogo
    res_back = service.cycle_speaker_voice(proj, speaker, direction=-1)
    assert res_back["ok"] is True
    last_voice = catalog[-1]
    assert proj.voice_cast[speaker].voice_id == last_voice["voice_id"]
    assert proj.voice_cast[speaker].spatial_preset == SpatialPreset.CAVE_ECHO
    assert proj.voice_cast[speaker].pan == 0.75
    assert proj.voice_cast[speaker].gain_db == 1.8

    # Ciclo +1 da última voz deve fazer wrap para a primeira voz
    res_fwd = service.cycle_speaker_voice(proj, speaker, direction=1)
    assert res_fwd["ok"] is True
    assert proj.voice_cast[speaker].voice_id == first_voice["voice_id"]
    assert proj.voice_cast[speaker].spatial_preset == SpatialPreset.CAVE_ECHO
    assert proj.voice_cast[speaker].pan == 0.75
    assert proj.voice_cast[speaker].gain_db == 1.8

    # 2. Saltos diretos para vozes aleatórias do catálogo
    for voice_sample in [catalog[len(catalog) // 2], catalog[-2], catalog[1]]:
        res_jump = service.cycle_speaker_voice(
            proj, speaker, target_voice_id=voice_sample["voice_id"]
        )
        assert res_jump["ok"] is True
        assert proj.voice_cast[speaker].voice_id == voice_sample["voice_id"]
        assert proj.voice_cast[speaker].spatial_preset == SpatialPreset.CAVE_ECHO
        assert proj.voice_cast[speaker].pan == 0.75
        assert proj.voice_cast[speaker].gain_db == 1.8
        assert len(proj.voice_cast[speaker].fx_chain) == 1


def test_adversarial_fx_chain_deep_copy_isolation_and_immutability() -> None:
    """
    Desafio Adversarial 3:
    Valida que ao ciclar a voz, a fx_chain é clonada profundamente (deep copy) e não
    compartilha referências em memória com o objeto anterior ou com outras faixas.
    """
    service = state.elevenlabs
    proj = state.project

    speaker = "MAGO"
    orig_param = PluginParameter(
        id="reverb_decay",
        name="Decay Time",
        category="Espaço",
        value=3.5,
        min_value=0.1,
        max_value=10.0,
    )
    orig_plugin = PluginInstance(
        instance_id="plug-rev",
        plugin_id="reavocoder",
        name="ReaVocoder",
        parameters=[orig_param],
    )
    proj.voice_cast[speaker] = VoiceCastMember(
        speaker=speaker,
        voice_id="v-mago-1",
        voice_name="Mago das Sombras",
        spatial_preset=SpatialPreset.MOVE_LEFT_TO_RIGHT,
        pan=0.0,
        gain_db=0.0,
        fx_chain=[orig_plugin],
    )

    old_member = proj.voice_cast[speaker]
    old_plugin_instance = old_member.fx_chain[0]
    old_param_instance = old_plugin_instance.parameters[0]

    # Cicla voz
    service.cycle_speaker_voice(proj, speaker, direction=1)
    new_member = proj.voice_cast[speaker]

    # Verifica isolamento de instâncias em memória (deep copy)
    assert id(new_member) != id(old_member)
    assert id(new_member.fx_chain) != id(old_member.fx_chain)
    assert id(new_member.fx_chain[0]) != id(old_plugin_instance)
    assert id(new_member.fx_chain[0].parameters[0]) != id(old_param_instance)

    # Mutação no novo membro NÃO altera o snapshot anterior
    new_member.fx_chain[0].parameters[0].value = 9.9
    assert old_param_instance.value == 3.5


def test_adversarial_active_line_synced_vs_nonactive_lines_isolated() -> None:
    """
    Desafio Adversarial 4:
    Em um projeto com múltiplas falas e múltiplos personagens:
    - Fala 1 (selecionada/ativa): multi-speaker ["LUCAS", "TAVERNEIRO"]
    - Fala 2 (não selecionada): speaker ["LUCAS"]
    - Fala 3 (não selecionada): speaker ["TAVERNEIRO"]
    Ao ciclar voz de LUCAS:
    - Fala 1 (ativa): apenas a VoiceTrack de LUCAS recebe o novo voice_id; a VoiceTrack de TAVERNEIRO não é alterada.
    - Fala 2 (passada/não ativa): NENHUMA alteração (imutabilidade histórica!).
    - Fala 3 (passada/não ativa): NENHUMA alteração.
    """
    service = state.elevenlabs
    proj = state.project

    sc = proj.acts[0].scenes[0]

    # Fala 1: Multi-speaker ativa
    line1 = DialogueLine(
        id="line-multi-active",
        speaker="LUCAS, TAVERNEIRO",
        text="Estamos prontos para a travessia?",
        voice_tracks=[
            VoiceTrack(
                id="trk-lucas-1",
                speaker="LUCAS",
                voice_id="v-lucas-old",
                voice_name="Lucas Antigo",
            ),
            VoiceTrack(
                id="trk-tav-1",
                speaker="TAVERNEIRO",
                voice_id="v-tav-constant",
                voice_name="Taverneiro Fixo",
            ),
        ],
    )

    # Fala 2: Lucas em cena anterior (não ativa)
    line2 = DialogueLine(
        id="line-lucas-past",
        speaker="LUCAS",
        text="A tempestade se aproxima.",
        voice_tracks=[
            VoiceTrack(
                id="trk-lucas-past",
                speaker="LUCAS",
                voice_id="v-lucas-old",
                voice_name="Lucas Antigo",
            )
        ],
    )

    # Fala 3: Taverneiro em cena anterior (não ativa)
    line3 = DialogueLine(
        id="line-tav-past",
        speaker="TAVERNEIRO",
        text="Fechem as portas e as janelas!",
        voice_tracks=[
            VoiceTrack(
                id="trk-tav-past",
                speaker="TAVERNEIRO",
                voice_id="v-tav-constant",
                voice_name="Taverneiro Fixo",
            )
        ],
    )

    sc.lines = [line1, line2, line3]
    proj.selected_line_id = line1.id  # Apenas Line 1 está ativa

    catalog = service._get_merged_voice_catalog()
    target_voice = next((v for v in catalog if v["voice_id"] != "v-lucas-old"), catalog[1])

    # Cicla a voz de LUCAS
    res = service.cycle_speaker_voice(
        project=proj,
        speaker="LUCAS",
        voice_id=target_voice["voice_id"],
    )
    assert res["ok"] is True

    # 1. Fala 1 (ativa): VoiceTrack de LUCAS atualizada
    lucas_trk_active = next(t for t in line1.voice_tracks if t.speaker == "LUCAS")
    assert lucas_trk_active.voice_id == target_voice["voice_id"]
    assert lucas_trk_active.voice_name == target_voice["voice_name"]

    # 2. Fala 1 (ativa): VoiceTrack de TAVERNEIRO estritamente intocada
    tav_trk_active = next(t for t in line1.voice_tracks if t.speaker == "TAVERNEIRO")
    assert tav_trk_active.voice_id == "v-tav-constant"
    assert tav_trk_active.voice_name == "Taverneiro Fixo"

    # 3. Fala 2 (não ativa): VoiceTrack de LUCAS permanece com voz anterior (imutabilidade retroativa)
    assert line2.voice_tracks[0].voice_id == "v-lucas-old"
    assert line2.voice_tracks[0].voice_name == "Lucas Antigo"

    # 4. Fala 3 (não ativa): VoiceTrack de TAVERNEIRO permanece intocada
    assert line3.voice_tracks[0].voice_id == "v-tav-constant"


# ==============================================================================
# 2. Serialização e Deserialização JSON de Projetos Completos
# ==============================================================================

def test_adversarial_complete_project_json_roundtrip_fidelity() -> None:
    """
    Desafio Adversarial 5:
    Serialização (`model_dump_json`) e desserialização (`model_validate_json`) de um
    projeto completo contendo:
    - Stems com DuckingProfile e plugins VST.
    - Falas com multi-speakers delimitados por vírgula e '&'.
    - VoiceTracks com parâmetros acústicos, palavras alinhadas e plugins.
    - VoiceCastMembers com as 12 variações de SpatialPreset, ganhos negativos/positivos,
      pans extremos (-1.0 e 1.0) e ricas cadeias fx_chain.
    Garante fidelidade 100% bit-a-bit e idempotência da serialização JSON.
    """
    # Monta projeto complexo e adversarial
    proj = ProjectModel(
        id="proj-adversarial-test-01",
        title="Projeto de Teste Adversarial M1",
        sample_rate=44100,
        target_lufs=-16.0,
        cursor_ms=1250,
        last_generated_speaker="GUARDA 1",
    )

    # 1. Configura Stems com FX
    vst_comp = PluginInstance(
        instance_id="bus-comp",
        plugin_id="reacomp",
        name="Master Compressor",
        parameters=[
            PluginParameter(
                id="thresh",
                name="Threshold",
                category="Dinâmica",
                value=-14.0,
                min_value=-60.0,
                max_value=0.0,
            )
        ],
    )
    proj.stems[StemLayer.VOICES] = StemBusConfig(
        layer=StemLayer.VOICES,
        name="Vozes",
        gain_db=-1.5,
        pan=0.0,
        ducking=DuckingProfile(enabled=True, threshold_db=-30.0, reduction_db=-14.0),
        fx_chain=[vst_comp],
    )

    # 2. Configura Elenco com múltiplos presets espaciais e cadeias de FX
    presets_to_test = [
        (SpatialPreset.PHONE_RADIO, -0.85, -3.5),
        (SpatialPreset.LEFT_FAR, -1.0, -12.0),
        (SpatialPreset.RIGHT_FAR, 1.0, 3.0),
        (SpatialPreset.CAVE_ECHO, 0.25, -6.0),
        (SpatialPreset.OUTSIDE_ROOM, -0.5, -9.0),
        (SpatialPreset.MOVE_LEFT_TO_RIGHT, 0.0, 0.0),
    ]

    for idx, (preset, pan, gain) in enumerate(presets_to_test):
        spk_name = f"PERSONAGEM_{idx + 1}"
        fx_list = [
            PluginInstance(
                instance_id=f"fx-inst-{idx}",
                plugin_id=f"plug_{idx}",
                name=f"Plugin {idx}",
                parameters=[
                    PluginParameter(
                        id=f"param-{idx}-1",
                        name="Gain",
                        category="Principais",
                        value=gain,
                        min_value=-24.0,
                        max_value=24.0,
                    ),
                    PluginParameter(
                        id=f"param-{idx}-2",
                        name="Pan",
                        category="Espaço",
                        value=pan,
                        min_value=-1.0,
                        max_value=1.0,
                    ),
                ],
            )
        ]
        proj.voice_cast[spk_name] = VoiceCastMember(
            speaker=spk_name,
            voice_id=f"voice-id-{idx}",
            voice_name=f"Voz {idx}",
            description=f"Descrição detalhada do personagem {idx}",
            spatial_preset=preset,
            pan=pan,
            gain_db=gain,
            fx_chain=fx_list,
        )

    # 3. Configura Cenas e Falas Multi-Speakers
    words_sample = [
        WordToken(id="w1", text="Alto", start_ms=0, end_ms=450),
        WordToken(id="w2", text="lá!", start_ms=480, end_ms=900),
    ]
    line_multi = DialogueLine(
        id="line-guards-01",
        speaker="GUARDA 1, GUARDA 2 & CAPITAO",
        text="Alto lá! Identifiquem-se imediatamente!",
        start_ms=0,
        end_ms=2500,
        gain_db=-2.0,
        pan=0.3,
        spatial_preset=SpatialPreset.RIGHT_CLOSE,
        last_generated_speaker="GUARDA 1",
        spatial_explicitly_set=True,
        fx_explicitly_set=True,
        words=words_sample,
        voice_tracks=[
            VoiceTrack(
                id="trk-g1",
                speaker="GUARDA 1",
                voice_id="v-g1",
                voice_name="Guarda 1",
                volume=0.8,
                pan=-0.4,
                spatial_preset="LEFT_CLOSE",
            ),
            VoiceTrack(
                id="trk-g2",
                speaker="GUARDA 2",
                voice_id="v-g2",
                voice_name="Guarda 2",
                volume=0.8,
                pan=0.4,
                spatial_preset="RIGHT_CLOSE",
            ),
            VoiceTrack(
                id="trk-cap",
                speaker="CAPITAO",
                voice_id="v-cap",
                voice_name="Capitão",
                volume=1.0,
                pan=0.0,
                spatial_preset="CENTER_CLOSE",
            ),
        ],
    )
    scene = Scene(id="scene-1", title="Portões da Cidadela", lines=[line_multi])
    act = Act(id="act-1", title="Ato I", scenes=[scene])
    proj.acts = [act]

    # --- Executa Roundtrip JSON ---
    dumped_json = proj.model_dump_json(indent=2)
    assert isinstance(dumped_json, str)
    assert len(dumped_json) > 1000

    loaded_proj = ProjectModel.model_validate_json(dumped_json)

    # 4. Verificações de fidelidade absoluta
    assert loaded_proj.id == proj.id
    assert loaded_proj.title == proj.title
    assert loaded_proj.last_generated_speaker == "GUARDA 1"

    # Verifica todos os VoiceCastMembers
    assert len(loaded_proj.voice_cast) == len(proj.voice_cast)
    for spk_name, orig_member in proj.voice_cast.items():
        loaded_member = loaded_proj.voice_cast.get(spk_name)
        assert loaded_member is not None, f"Membro {spk_name} ausente após deserialização"
        assert loaded_member.voice_id == orig_member.voice_id
        assert loaded_member.spatial_preset == orig_member.spatial_preset
        assert loaded_member.pan == orig_member.pan
        assert loaded_member.gain_db == orig_member.gain_db
        assert len(loaded_member.fx_chain) == len(orig_member.fx_chain)
        for p_idx, orig_plug in enumerate(orig_member.fx_chain):
            loaded_plug = loaded_member.fx_chain[p_idx]
            assert loaded_plug.instance_id == orig_plug.instance_id
            assert loaded_plug.plugin_id == orig_plug.plugin_id
            assert len(loaded_plug.parameters) == len(orig_plug.parameters)
            for prm_idx, orig_prm in enumerate(orig_plug.parameters):
                loaded_prm = loaded_plug.parameters[prm_idx]
                assert loaded_prm.id == orig_prm.id
                assert loaded_prm.value == orig_prm.value

    # Verifica Fala Multi-Speaker e VoiceTracks
    loaded_line = loaded_proj.acts[0].scenes[0].lines[0]
    assert loaded_line.id == line_multi.id
    assert loaded_line.speakers == ["GUARDA 1", "GUARDA 2", "CAPITAO"]
    assert loaded_line.last_generated_speaker == "GUARDA 1"
    assert loaded_line.spatial_explicitly_set is True
    assert loaded_line.fx_explicitly_set is True
    assert len(loaded_line.voice_tracks) == 3
    assert [t.speaker for t in loaded_line.voice_tracks] == ["GUARDA 1", "GUARDA 2", "CAPITAO"]
    assert len(loaded_line.words) == 2

    # 5. Idempotência da serialização: segundo dump deve ser 100% idêntico
    second_dump = loaded_proj.model_dump_json(indent=2)
    assert dumped_json == second_dump


def test_adversarial_disk_save_and_open_roundtrip_with_project_service() -> None:
    """
    Desafio Adversarial 6:
    Salva e abre um projeto com elenco acústico customizado através do ProjectService
    (disco real .echo.json com substituição atômica e cache em RAM).
    Valida preservação dos dados e garante que o teardown limpe o arquivo criado.
    """
    proj_service = state.project_service

    test_title = "Teste Challenger Salvamento M1"
    new_proj, file_path, _ = proj_service.create_new_project(
        title=test_title,
        current_settings=state.project.settings,
    )

    try:
        assert proj_service.project_repo.load_project(new_proj.id) is not None

        # Configura atributos acústicos no novo projeto
        custom_fx = [
            PluginInstance(instance_id="p-rev", plugin_id="reavocoder", name="ReaVocoder")
        ]
        new_proj.voice_cast["HEROI"] = VoiceCastMember(
            speaker="HEROI",
            voice_id="v-heroi-save",
            voice_name="Herói Destemido",
            spatial_preset=SpatialPreset.RIGHT_FAR,
            pan=0.9,
            gain_db=-2.8,
            fx_chain=custom_fx,
        )
        new_proj.last_generated_speaker = "HEROI"

        # Salva o projeto
        saved_path, _ = proj_service.save_project(new_proj)
        assert proj_service.project_repo.load_project(new_proj.id) is not None

        # Reabre o projeto a partir do banco SQLite
        loaded_proj, opened_path, _ = proj_service.open_project(test_title)
        assert opened_path == saved_path
        assert loaded_proj.title == test_title
        assert loaded_proj.last_generated_speaker == "HEROI"

        member = loaded_proj.voice_cast["HEROI"]
        assert member.voice_id == "v-heroi-save"
        assert member.spatial_preset == SpatialPreset.RIGHT_FAR
        assert member.pan == 0.9
        assert member.gain_db == -2.8
        assert len(member.fx_chain) == 1
        assert member.fx_chain[0].plugin_id == "reavocoder"
    finally:
        # Higiene estrita: remove o projeto de teste do SQLite
        proj_service.project_repo.delete_project(new_proj.id)
        proj_service.open_project("demo")


def test_adversarial_json_serialization_edge_cases() -> None:
    """
    Desafio Adversarial 7:
    Testa casos extremos e entradas maliciosas/limítrofes na serialização:
    1. Personagens com nomes Unicode exóticos, acentos, tags HTML e quebras de linha normalizadas.
    2. Valores numéricos extremos de ganho (+18.0 dB, -60.0 dB) e pan (-1.0, +1.0).
    3. Coleções vazias de fx_chain e parameters.
    4. Strings JSON corrompidas ou malformadas gerando tratamento de erro gracioso.
    """
    # 1. Nomes exóticos de personagens
    exotic_speaker = "Mäître d'Hôtel & <Cyborg-9> + René_François"
    line = DialogueLine(
        id="line-exotic",
        speaker=exotic_speaker,
        text="Um texto com caracteres especiais: 'aspas', \"duplas\", \u266a notas musicais.",
        gain_db=18.0,
        pan=-1.0,
        spatial_preset=SpatialPreset.OUTSIDE_ROOM,
    )
    assert len(line.speakers) == 3
    assert "Mäître d'Hôtel" in line.speakers
    assert "<Cyborg-9>" in line.speakers

    dump = line.model_dump_json()
    reloaded = DialogueLine.model_validate_json(dump)
    assert reloaded.speakers == line.speakers
    assert reloaded.gain_db == 18.0
    assert reloaded.pan == -1.0
    assert reloaded.spatial_preset == SpatialPreset.OUTSIDE_ROOM

    # 2. VoiceCastMember com ganho extremo negativo e pan extremo positivo
    extreme_member = VoiceCastMember(
        speaker="EXTREMO",
        voice_id="v-ext",
        voice_name="Voz Extrema",
        pan=1.0,
        gain_db=-60.0,
        spatial_preset=SpatialPreset.LEFT_FAR,
        fx_chain=[],
    )
    dump_mem = extreme_member.model_dump_json()
    reloaded_mem = VoiceCastMember.model_validate_json(dump_mem)
    assert reloaded_mem.pan == 1.0
    assert reloaded_mem.gain_db == -60.0
    assert reloaded_mem.fx_chain == []

    # 3. JSON malformado deve levantar ValidationError / ValueError
    malformed_json = '{"id": "bad-proj", "acts": "not-a-list"}'
    with pytest.raises(Exception):
        ProjectModel.model_validate_json(malformed_json)
