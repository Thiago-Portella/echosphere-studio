# Role: policy
from __future__ import annotations

from typing import Dict

from backend.models.project import (
    DuckingProfile,
    PluginInstance,
    PluginParameter,
    StemBusConfig,
    StemLayer,
    VoiceCastMember,
)


def build_demo_stems() -> Dict[StemLayer, StemBusConfig]:
    """Constrói os quatro barramentos padrão da mixagem demonstrativa."""
    return {
        StemLayer.VOICES: StemBusConfig(
            layer=StemLayer.VOICES,
            name="Camada 1: Vozes e Diálogo",
            gain_db=0.0,
            pan=0.0,
            ducking=DuckingProfile(enabled=False),
            fx_chain=[
                PluginInstance(
                    instance_id="fx-voice-eq",
                    plugin_id="native.vocal_clarity_eq",
                    name="Equalizador de Clareza Vocal",
                    format="NATIVE_DSP",
                    parameters=[
                        PluginParameter(
                            id="low_cut_hz",
                            name="Corte de Graves (High-Pass)",
                            category="Frequências",
                            value=85.0,
                            min_value=20.0,
                            max_value=300.0,
                            step=5.0,
                            fine_step=1.0,
                            unit="Hz",
                        ),
                        PluginParameter(
                            id="mud_cut_db",
                            name="Corte de Embolamento (250 Hz)",
                            category="Frequências",
                            value=-3.0,
                            min_value=-12.0,
                            max_value=6.0,
                            step=0.5,
                            fine_step=0.1,
                            unit="dB",
                        ),
                        PluginParameter(
                            id="presence_boost_db",
                            name="Brilho e Presença (3.5 kHz)",
                            category="Principais",
                            value=2.5,
                            min_value=-6.0,
                            max_value=9.0,
                            step=0.5,
                            fine_step=0.1,
                            unit="dB",
                        ),
                    ],
                ),
                PluginInstance(
                    instance_id="fx-voice-comp",
                    plugin_id="native.studio_compressor",
                    name="Compressor Dinâmico de Voz",
                    format="NATIVE_DSP",
                    parameters=[
                        PluginParameter(
                            id="threshold_db",
                            name="Limiar (Threshold)",
                            category="Principais",
                            value=-18.0,
                            min_value=-40.0,
                            max_value=0.0,
                            step=1.0,
                            fine_step=0.2,
                            unit="dB",
                        ),
                        PluginParameter(
                            id="ratio",
                            name="Taxa (Ratio)",
                            category="Dinâmica",
                            value=3.0,
                            min_value=1.0,
                            max_value=20.0,
                            step=0.5,
                            fine_step=0.1,
                            unit=":1",
                        ),
                        PluginParameter(
                            id="attack_ms",
                            name="Ataque",
                            category="Dinâmica",
                            value=15.0,
                            min_value=1.0,
                            max_value=100.0,
                            step=2.0,
                            fine_step=0.5,
                            unit="ms",
                        ),
                        PluginParameter(
                            id="release_ms",
                            name="Liberação (Release)",
                            category="Dinâmica",
                            value=120.0,
                            min_value=20.0,
                            max_value=1000.0,
                            step=10.0,
                            fine_step=2.0,
                            unit="ms",
                        ),
                    ],
                ),
            ],
        ),
        StemLayer.SFX: StemBusConfig(
            layer=StemLayer.SFX,
            name="Camada 2: Foley e Efeitos Sonoros (SFX)",
            gain_db=-2.0,
            pan=0.0,
            ducking=DuckingProfile(enabled=False),
        ),
        StemLayer.AMBIENCE: StemBusConfig(
            layer=StemLayer.AMBIENCE,
            name="Camada 3: Ambiência Contínua de Cena",
            gain_db=-14.0,
            pan=0.0,
            ducking=DuckingProfile(
                enabled=True,
                threshold_db=-30.0,
                reduction_db=-6.0,
                spectral_voice_priority=True,
            ),
        ),
        StemLayer.MUSIC: StemBusConfig(
            layer=StemLayer.MUSIC,
            name="Camada 4: Música e Trilha Emocional",
            gain_db=-12.0,
            pan=0.0,
            ducking=DuckingProfile(
                enabled=True,
                threshold_db=-28.0,
                reduction_db=-11.0,
                attack_ms=35,
                release_ms=400,
                spectral_voice_priority=True,
            ),
        ),
    }


def build_demo_voice_cast() -> Dict[str, VoiceCastMember]:
    """Retorna o elenco padrão de vozes da história demonstrativa."""
    return {
        "NARRADOR": VoiceCastMember(
            speaker="NARRADOR",
            voice_id="JBFqnCBsd6RMkjVDRZzb",
            voice_name="George (Narrador Barítono Cinematográfico)",
            description="Voz firme, quente e pausada para narração de mistério",
            stability=0.55,
            similarity_boost=0.80,
            style=0.30,
        ),
        "TAVERNEIRO": VoiceCastMember(
            speaker="TAVERNEIRO",
            voice_id="N2lVS1w4EtoT3dr4eOWO",
            voice_name="Callum (Taverneiro Grave e Rústico)",
            description="Voz rústica, desconfiada e profunda",
            stability=0.40,
            similarity_boost=0.75,
            style=0.55,
        ),
        "VIAJANTE": VoiceCastMember(
            speaker="VIAJANTE",
            voice_id="SOYHLrjzK2X1ezoPC6cr",
            voice_name="Harry (Viajante Jovem e Intenso)",
            description="Voz ágil com tensão emocional",
            stability=0.38,
            similarity_boost=0.75,
            style=0.60,
        ),
    }
