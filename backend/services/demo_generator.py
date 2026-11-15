# Role: service
from __future__ import annotations

import math
from pathlib import Path
from typing import Tuple
import numpy as np
import soundfile as sf

from backend.models.project import (
    AccessibilitySettings,
    AcousticEventType,
    AcousticMarker,
    Act,
    AnchoredEvent,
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
    WordToken,
)


class DemoAssetGenerator:
    """
    Gera arquivos .WAV reais e um projeto completo de História em Áudio ("O Mistério da Taverna do Corvo")
    junto com um acervo rico de Efeitos Sonoros (SFX) para que o usuário possa testar todos os recursos
    de imediato com o NVDA em Modo de Foco.
    """

    def __init__(self, base_dir: Path, sample_rate: int = 44100) -> None:
        self.base_dir = base_dir
        self.sr = sample_rate
        self.demo_dir = base_dir / "assets" / "demo_story"
        self.sfx_dir = base_dir / "assets" / "sfx_library"
        self.demo_dir.mkdir(parents=True, exist_ok=True)
        self.sfx_dir.mkdir(parents=True, exist_ok=True)

    def ensure_demo_assets_and_project(self) -> ProjectModel:
        # 1. Gera o acervo de SFX se ainda não existir
        sfx_files = self._generate_sfx_catalog()
        # 2. Gera os arquivos de voz/diálogo simulados com cadência de sílabas reais
        voice_files = self._generate_dialogue_audio()

        # 3. Constrói o modelo completo do projeto demonstrativo
        stems = {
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

        line1_words = self._build_words(
            "line-1",
            "A chuva fustigava a estrada escura quando o viajante empurrou a pesada porta da taverna.",
            start_ms=0,
            end_ms=3100,
        )
        line2_words = self._build_words(
            "line-2",
            "Quem ousa entrar nesta noite de trovão e interromper o nosso silêncio?",
            start_ms=3400,
            end_ms=6100,
        )
        line3_words = self._build_words(
            "line-3",
            "Trago notícias urgentes do norte, mas primeiro preciso aquecer as mãos junto ao fogo.",
            start_ms=6500,
            end_ms=9500,
        )

        # Palavra "porta" na fala 1 (índice 11) e "trovão" na fala 2 (índice 6)
        door_word_id = line1_words[11].id
        thunder_word_id = line2_words[6].id
        fire_word_id = line3_words[-1].id

        scene1 = Scene(
            id="scene-1",
            title="Cena 1: A Chegada na Taverna",
            description="Noite tempestuosa; o viajante abre a porta de carvalho.",
            environment_preset="Taverna de Madeira",
            crossfade_ms=1200,
            lines=[
                DialogueLine(
                    id="line-1",
                    speaker="NARRADOR",
                    text="A chuva fustigava a estrada escura quando o viajante empurrou a pesada porta da taverna.",
                    audio_path=str(voice_files["line1"]),
                    start_ms=0,
                    end_ms=3100,
                    words=line1_words,
                    acoustic_markers=[],
                ),
                DialogueLine(
                    id="line-2",
                    speaker="TAVERNEIRO",
                    text="Quem ousa entrar nesta noite de trovão e interromper o nosso silêncio?",
                    audio_path=str(voice_files["line2"]),
                    start_ms=3400,
                    end_ms=6100,
                    pan=-0.25,
                    spatial_preset=SpatialPreset.LEFT_CLOSE,
                    words=line2_words,
                    acoustic_markers=[],
                ),
                DialogueLine(
                    id="line-3",
                    speaker="VIAJANTE",
                    text="Trago notícias urgentes do norte, mas primeiro preciso aquecer as mãos junto ao fogo.",
                    audio_path=str(voice_files["line3"]),
                    start_ms=6500,
                    end_ms=9500,
                    pan=0.20,
                    spatial_preset=SpatialPreset.RIGHT_CLOSE,
                    words=line3_words,
                    acoustic_markers=[],
                ),
            ],
            scene_events=[
                AnchoredEvent(
                    id="evt-rain-bg",
                    name="Ambiência: Chuva Forte na Janela",
                    layer=StemLayer.AMBIENCE,
                    asset_path=str(sfx_files["ambiente_chuva_forte"]),
                    scene_id="scene-1",
                    offset_ms=0,
                    sync_point_ms=0,
                    duration_ms=9500,
                    gain_db=-16.0,
                    loop_scene=True,
                ),
                AnchoredEvent(
                    id="evt-music-suspense",
                    name="Trilha: Cordas de Mistério Noturno",
                    layer=StemLayer.MUSIC,
                    asset_path=str(sfx_files["musica_suspense_cordas"]),
                    scene_id="scene-1",
                    offset_ms=0,
                    sync_point_ms=0,
                    duration_ms=9500,
                    gain_db=-14.0,
                    loop_scene=True,
                ),
                AnchoredEvent(
                    id="evt-sfx-door",
                    name="SFX: Porta Pesada de Carvalho Rangendo",
                    layer=StemLayer.SFX,
                    asset_path=str(sfx_files["porta_madeira_pesada"]),
                    anchor_word_id=door_word_id,
                    scene_id="scene-1",
                    offset_ms=0,
                    sync_point_ms=320,
                    duration_ms=1400,
                    gain_db=-2.0,
                    pan=-0.35,
                    spatial_preset=SpatialPreset.LEFT_CLOSE,
                ),
                AnchoredEvent(
                    id="evt-sfx-thunder",
                    name="SFX: Trovão Distante Ressoando",
                    layer=StemLayer.SFX,
                    asset_path=str(sfx_files["trovao_forte_impacto"]),
                    anchor_word_id=thunder_word_id,
                    scene_id="scene-1",
                    offset_ms=0,
                    sync_point_ms=180,
                    duration_ms=2200,
                    gain_db=-1.5,
                    pan=0.45,
                    spatial_preset=SpatialPreset.RIGHT_FAR,
                ),
                AnchoredEvent(
                    id="evt-sfx-fireplace",
                    name="SFX: Lareira Crepitando Suave",
                    layer=StemLayer.SFX,
                    asset_path=str(sfx_files["fogo_lareira_crepitando"]),
                    anchor_word_id=fire_word_id,
                    scene_id="scene-1",
                    offset_ms=0,
                    sync_point_ms=100,
                    duration_ms=2000,
                    gain_db=-6.0,
                    pan=0.0,
                    spatial_preset=SpatialPreset.CENTER_CLOSE,
                ),
            ],
        )

        line4_words = self._build_words(
            "line-4",
            "Lá fora na floresta, passos apressados corriam sobre as folhas secas.",
            start_ms=9800,
            end_ms=12900,
        )
        steps_word_id = line4_words[4].id

        scene2 = Scene(
            id="scene-2",
            title="Cena 2: Os Passos na Floresta",
            description="Corte externo mostrando quem perseguia o viajante.",
            environment_preset="Floresta Aberta",
            crossfade_ms=1500,
            lines=[
                DialogueLine(
                    id="line-4",
                    speaker="NARRADOR",
                    text="Lá fora na floresta, passos apressados corriam sobre as folhas secas.",
                    audio_path=str(voice_files["line4"]),
                    start_ms=9800,
                    end_ms=12900,
                    words=line4_words,
                    acoustic_markers=[],
                )
            ],
            scene_events=[
                AnchoredEvent(
                    id="evt-sfx-steps",
                    name="SFX: Passos Correndo na Lama e Folhas",
                    layer=StemLayer.SFX,
                    asset_path=str(sfx_files["passos_correndo_floresta"]),
                    anchor_word_id=steps_word_id,
                    scene_id="scene-2",
                    offset_ms=0,
                    sync_point_ms=150,
                    duration_ms=1800,
                    gain_db=-1.0,
                    spatial_preset=SpatialPreset.MOVE_LEFT_TO_RIGHT,
                )
            ],
        )

        act1 = Act(
            id="act-1",
            title="Ato I: O Encontro na Tempestade",
            scenes=[scene1, scene2],
        )

        voice_cast = {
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

        return ProjectModel(
            selected_act_id="act-1",
            selected_scene_id="scene-1",
            selected_line_id="line-1",
            selected_word_id=line1_words[0].id if line1_words else "line-1-w-1",
            acts=[act1],
            stems=stems,
            voice_cast=voice_cast,
            settings=AccessibilitySettings(
                sfx_library_folders=(
                    [r"G:\Meu Drive\coisas do thiago\midias", str(self.sfx_dir)]
                    if Path(r"G:\Meu Drive\coisas do thiago\midias").exists()
                    else [str(self.sfx_dir)]
                ),
            ),
        )

    def _build_words(self, line_prefix: str, text: str, start_ms: int, end_ms: int) -> list[WordToken]:
        raw_words = text.split()
        if not raw_words:
            return []
        total_span = max(300, end_ms - start_ms - 60)
        weights = [max(2, len(w)) for w in raw_words]
        total_w = float(sum(weights))
        tokens: list[WordToken] = []
        curr = start_ms
        for idx, (w, weight) in enumerate(zip(raw_words, weights), start=1):
            dur = max(100, int(round((weight / total_w) * total_span)))
            w_end = min(end_ms, curr + dur) if idx < len(raw_words) else max(curr + 100, end_ms - 40)
            tokens.append(
                WordToken(
                    id=f"{line_prefix}-w-{idx}",
                    text=w,
                    start_ms=curr,
                    end_ms=w_end,
                )
            )
            curr = w_end
        return tokens

    def _generate_sfx_catalog(self) -> dict[str, Path]:
        catalog_specs = {
            "porta_madeira_pesada": ("creak_impact", 1.5, 0.32),
            "trovao_forte_impacto": ("thunder", 2.4, 0.18),
            "passos_correndo_floresta": ("footsteps", 1.8, 0.15),
            "fogo_lareira_crepitando": ("fire", 2.5, 0.10),
            "espada_metal_desembainhar": ("sword", 1.1, 0.22),
            "vento_uivante_caverna": ("wind", 3.5, 0.50),
            "copo_vidro_brinde_taverna": ("glass", 0.9, 0.12),
            "sino_igreja_distante": ("bell", 2.8, 0.08),
            "ambiente_chuva_forte": ("rain_loop", 4.0, 0.05),
            "musica_suspense_cordas": ("music_pad", 5.0, 0.40),
        }
        paths: dict[str, Path] = {}
        rng = np.random.default_rng(42)

        for name, (kind, dur_s, peak_pos_s) in catalog_specs.items():
            path = self.sfx_dir / f"{name}.wav"
            paths[name] = path
            if path.exists():
                continue

            n = int(self.sr * dur_s)
            t = np.linspace(0, dur_s, n, endpoint=False)
            sig = np.zeros(n, dtype=np.float32)

            if kind == "creak_impact":
                # Rangido + batida de porta no instante peak_pos_s
                creak = 0.25 * np.sin(2 * np.pi * (140 + 45 * np.sin(2 * np.pi * 6 * t)) * t)
                impact_env = np.exp(-np.maximum(0, t - peak_pos_s) * 18.0) * (t >= peak_pos_s)
                thud = 0.85 * np.sin(2 * np.pi * 68 * t) * impact_env
                sig = (creak * np.exp(-t * 1.8) + thud).astype(np.float32)
            elif kind == "thunder":
                noise = rng.normal(0, 0.35, n).astype(np.float32)
                env = np.exp(-np.maximum(0, t - peak_pos_s) * 2.2) * (t >= peak_pos_s * 0.5)
                boom = 0.8 * np.sin(2 * np.pi * 52 * t) * np.exp(-np.maximum(0, t - peak_pos_s) * 5.0) * (t >= peak_pos_s)
                sig = (noise * env + boom).astype(np.float32)
            elif kind == "footsteps":
                for step_t in [0.15, 0.50, 0.85, 1.20, 1.50]:
                    mask = (t >= step_t) & (t < step_t + 0.18)
                    local_t = t[mask] - step_t
                    burst = (0.65 * np.sin(2 * np.pi * 95 * local_t) + 0.3 * rng.normal(0, 1, local_t.size)) * np.exp(-local_t * 25.0)
                    sig[mask] += burst.astype(np.float32)
            elif kind == "fire":
                base = rng.normal(0, 0.08, n).astype(np.float32)
                for crack_t in rng.uniform(0.05, dur_s - 0.05, 25):
                    idx = int(crack_t * self.sr)
                    span = min(400, n - idx)
                    base[idx : idx + span] += 0.45 * np.exp(-np.linspace(0, 8, span))
                sig = base
            elif kind == "sword":
                env = np.exp(-np.maximum(0, t - peak_pos_s) * 6.0) * (t >= peak_pos_s * 0.5)
                sig = (0.5 * np.sin(2 * np.pi * 1850 * t) + 0.35 * np.sin(2 * np.pi * 2920 * t)) * env
            elif kind == "wind":
                mod = 0.5 + 0.5 * np.sin(2 * np.pi * 0.4 * t)
                sig = (rng.normal(0, 0.2, n) * mod + 0.15 * np.sin(2 * np.pi * 220 * t) * mod).astype(np.float32)
            elif kind == "glass":
                env = np.exp(-np.maximum(0, t - peak_pos_s) * 9.0) * (t >= peak_pos_s)
                sig = (0.6 * np.sin(2 * np.pi * 2400 * t) + 0.3 * np.sin(2 * np.pi * 3650 * t)) * env
            elif kind == "bell":
                env = np.exp(-np.maximum(0, t - peak_pos_s) * 1.6) * (t >= peak_pos_s)
                sig = (0.6 * np.sin(2 * np.pi * 440 * t) + 0.3 * np.sin(2 * np.pi * 880 * t) + 0.15 * np.sin(2 * np.pi * 1320 * t)) * env
            elif kind == "rain_loop":
                sig = rng.normal(0, 0.15, n).astype(np.float32)
            elif kind == "music_pad":
                # Acorde menor cinematográfico (A2, C3, E3, G3)
                freqs = [110.0, 130.81, 164.81, 196.0]
                chord = sum(0.18 * np.sin(2 * np.pi * f * t) for f in freqs)
                env = np.minimum(1.0, t / 0.5) * np.minimum(1.0, (dur_s - t) / 0.5)
                sig = (chord * env).astype(np.float32)

            peak = float(np.max(np.abs(sig))) or 1.0
            sig = (sig / peak * 0.85).astype(np.float32)
            stereo = np.column_stack([sig, sig])
            sf.write(str(path), stereo, self.sr)

        return paths

    def _generate_dialogue_audio(self) -> dict[str, Path]:
        specs = {
            "line1": (135.0, 3.1, 10),
            "line2": (105.0, 2.7, 8),
            "line3": (150.0, 3.0, 11),
            "line4": (135.0, 3.1, 9),
        }
        paths: dict[str, Path] = {}
        for key, (f0, dur_s, syllables) in specs.items():
            path = self.demo_dir / f"{key}.wav"
            paths[key] = path
            if path.exists():
                continue

            n = int(self.sr * dur_s)
            t = np.linspace(0, dur_s, n, endpoint=False)
            # Formantes vocais sintéticas suaves para simular sílabas faladas reais
            carrier = (
                0.55 * np.sin(2 * np.pi * f0 * t)
                + 0.30 * np.sin(2 * np.pi * (f0 * 2.0) * t)
                + 0.15 * np.sin(2 * np.pi * (f0 * 3.0) * t)
            )
            syllable_mod = np.abs(np.sin(np.pi * syllables * t / dur_s)) ** 1.4
            sig = (carrier * syllable_mod * 0.6).astype(np.float32)
            # Insere uma pequena pausa silenciosa no meio para testar detector de pausa/respiração
            mid = n // 2
            sig[mid : min(n, mid + int(0.25 * self.sr))] *= 0.02
            stereo = np.column_stack([sig, sig])
            sf.write(str(path), stereo, self.sr)

        return paths
