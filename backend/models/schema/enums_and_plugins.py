# Role: value
from __future__ import annotations

from enum import Enum
from typing import Dict, List, Optional
from pydantic import BaseModel, Field


class StemLayer(str, Enum):
    VOICES = "VOICES"        # Camada 1: Vozes / Diálogo
    SFX = "SFX"              # Camada 2: Foley / Efeitos Sonoros Pontuais
    AMBIENCE = "AMBIENCE"    # Camada 3: Ambiência Contínua (BG de Cena)
    MUSIC = "MUSIC"          # Camada 4: Música / Trilha Sonora


class AcousticEventType(str, Enum):
    BREATH = "BREATH"                  # Respiração detectada
    LONG_PAUSE = "LONG_PAUSE"          # Pausa longa / silêncio (>0.8s)
    MOUTH_CLICK = "MOUTH_CLICK"        # Clique ou ruído de boca
    CLIPPING = "CLIPPING"              # Pico acima de -0.3 dBFS
    TRANSIENT = "TRANSIENT"            # Ataque musical / transiente


class SpatialPreset(str, Enum):
    CENTER_CLOSE = "CENTER_CLOSE"                  # Centro Perto (Voz principal)
    LEFT_CLOSE = "LEFT_CLOSE"                      # Esquerda Perto (45%)
    RIGHT_CLOSE = "RIGHT_CLOSE"                    # Direita Perto (45%)
    LEFT_FAR = "LEFT_FAR"                          # Esquerda Longe (abafamento de ar + reverb)
    RIGHT_FAR = "RIGHT_FAR"                        # Direita Longe (abafamento de ar + reverb)
    OUTSIDE_ROOM = "OUTSIDE_ROOM"                  # Fora do Quarto (Low-pass 700Hz + sala abafada)
    CAVE_ECHO = "CAVE_ECHO"                        # Caverna Profunda
    PHONE_RADIO = "PHONE_RADIO"                    # Telefone / Rádio (Band-pass 400Hz-3.2kHz)
    MOVE_LEFT_TO_RIGHT = "MOVE_LEFT_TO_RIGHT"      # Movimento automático: Esquerda -> Direita
    MOVE_RIGHT_TO_LEFT = "MOVE_RIGHT_TO_LEFT"      # Movimento automático: Direita -> Esquerda
    MOVE_FAR_TO_CLOSE = "MOVE_FAR_TO_CLOSE"        # Aproximando-se (Longe -> Perto)
    MOVE_CLOSE_TO_FAR = "MOVE_CLOSE_TO_FAR"        # Afastando-se (Perto -> Longe)


class PluginParameter(BaseModel):
    id: str
    name: str
    category: str = Field(
        default="Principais",
        description="Categoria semântica: Principais, Dinâmica, Frequências, Espaço, Saída",
    )
    value: float
    min_value: float
    max_value: float
    step: float = 0.5
    fine_step: float = 0.1
    unit: str = ""


class PluginInstance(BaseModel):
    instance_id: str
    plugin_id: str
    name: str
    format: str = "NATIVE_DSP"  # NATIVE_DSP ou VST3
    vst3_path: Optional[str] = None
    bypassed: bool = False
    auto_gain_match: bool = True
    compensation_gain_db: float = 0.0
    parameters: List[PluginParameter] = Field(default_factory=list)
    params: Optional[Dict[str, float]] = None
