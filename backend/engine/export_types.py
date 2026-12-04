# Role: value
"""Tipos imutáveis, presets de volume e opções normalizadas do motor de exportação."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Dict, Union


class ExportScope(str, Enum):
    ENTIRE_STORY = "ENTIRE_STORY"
    CURRENT_SCENE = "CURRENT_SCENE"
    ALL_SCENES_SEPARATE = "ALL_SCENES_SEPARATE"
    ACTIVE_SELECTION = "ACTIVE_SELECTION"


class ExportDelivery(str, Enum):
    MASTER_STEREO = "MASTER_STEREO"
    FOUR_STEMS = "FOUR_STEMS"
    ISOLATED_CHARACTERS = "ISOLATED_CHARACTERS"


class ExportFormat(str, Enum):
    WAV_24 = "WAV_24"
    WAV_FLOAT = "WAV_FLOAT"
    FLAC = "FLAC"
    MP3 = "MP3"


class LufsPreset(str, Enum):
    PODCAST_16 = "-16_PODCAST"
    STREAMING_14 = "-14_STREAMING"
    BROADCAST_23 = "-23_BROADCAST"
    BYPASS = "BYPASS"


LUFS_TARGET_MAP: Dict[Union[LufsPreset, str], float] = {
    LufsPreset.PODCAST_16: -16.0,
    "-16_PODCAST": -16.0,
    "-16_LUFS": -16.0,
    "-16": -16.0,
    LufsPreset.STREAMING_14: -14.0,
    "-14_STREAMING": -14.0,
    "-14_LUFS": -14.0,
    "-14": -14.0,
    LufsPreset.BROADCAST_23: -23.0,
    "-23_BROADCAST": -23.0,
    "-23_LUFS": -23.0,
    "-23": -23.0,
    LufsPreset.BYPASS: 0.0,
    "BYPASS": 0.0,
}


@dataclass(frozen=True)
class ExportOptions:
    """Parâmetros normalizados e imutáveis de uma execução de exportação."""

    scope_str: str
    delivery_str: str
    fmt_str: str
    preset_key: str
    target_lufs: float
    out_sr: int
    master_ceil_db: float
    master_gain_db: float
    master_mono_check: bool
    do_srt: bool
    do_vtt: bool
    do_txt: bool
    do_embed: bool
    ext: str
