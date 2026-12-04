# Role: policy
from __future__ import annotations

import re
from typing import Callable, Dict, List, Tuple

from backend.models.project import (
    Act,
    AnchoredEvent,
    DialogueLine,
    Scene,
    SpatialPreset,
    StemLayer,
    WordToken,
)


def build_demo_words(
    line_prefix: str, text: str, start_ms: int, end_ms: int
) -> List[WordToken]:
    """Tokeniza a fala em palavras com timestamps proporcionais ao comprimento."""
    raw_words = re.sub(r"\[[^\]]*\]", " ", text).split()
    if not raw_words:
        return []
    total_span = max(300, end_ms - start_ms - 60)
    weights = [max(2, len(w)) for w in raw_words]
    total_w = float(sum(weights))
    tokens: List[WordToken] = []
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


def build_demo_acts(
    voice_paths: Dict[str, str],
    sfx_paths: Dict[str, str],
    word_builder: Callable[[str, str, int, int], List[WordToken]] = build_demo_words,
) -> Tuple[List[Act], str]:
    """Constrói os atos, cenas, falas e eventos ancorados da história demonstrativa."""
    line1_words = word_builder(
        "line-1",
        "A chuva fustigava a estrada escura quando o viajante empurrou a pesada porta da taverna.",
        0,
        3100,
    )
    line2_words = word_builder(
        "line-2",
        "Quem ousa entrar nesta noite de trovão e interromper o nosso silêncio?",
        3400,
        6100,
    )
    line3_words = word_builder(
        "line-3",
        "Trago notícias urgentes do norte, mas primeiro preciso aquecer as mãos junto ao fogo.",
        6500,
        9500,
    )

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
                audio_path=voice_paths["line1"],
                start_ms=0,
                end_ms=3100,
                words=line1_words,
                acoustic_markers=[],
            ),
            DialogueLine(
                id="line-2",
                speaker="TAVERNEIRO",
                text="Quem ousa entrar nesta noite de trovão e interromper o nosso silêncio?",
                audio_path=voice_paths["line2"],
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
                audio_path=voice_paths["line3"],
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
                asset_path=sfx_paths["ambiente_chuva_forte"],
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
                asset_path=sfx_paths["musica_suspense_cordas"],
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
                asset_path=sfx_paths["porta_madeira_pesada"],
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
                asset_path=sfx_paths["trovao_forte_impacto"],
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
                asset_path=sfx_paths["fogo_lareira_crepitando"],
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

    line4_words = word_builder(
        "line-4",
        "Lá fora na floresta, passos apressados corriam sobre as folhas secas.",
        9800,
        12900,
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
                audio_path=voice_paths["line4"],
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
                asset_path=sfx_paths["passos_correndo_floresta"],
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
    first_word_id = line1_words[0].id if line1_words else "line-1-w-1"
    return [act1], first_word_id
