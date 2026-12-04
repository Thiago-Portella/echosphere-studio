# Role: value
"""Definições imutáveis do catálogo nativo de plugins e conjuntos de isenção."""

from __future__ import annotations

from typing import Any, Dict, List

from backend.engine.spatial_stack_policy import ACOUSTIC_PAINTER_SPEC
from backend.models.project import PluginParameter

PROPRIETARY_HOST_ONLY_DLL_KEYS = frozenset({
    "reaeq", "reacomp", "realimit", "reaverb", "reaverbate",
    "readelay", "reapitch", "reavoice", "reavocode", "reasurround", "reasurround2",
})

NO_AUTO_GAIN_KEYS = frozenset({
    "ggate", "noisegate", "trimsilence", "noise-gate-debreath",
    "glow", "gband", "acoustic-painter",
    "reasurround", "reasurround2", "panlfo2a", "panramp",
})


def make_plugin_param(
    pid: str,
    name: str,
    category: str,
    value: float,
    min_value: float,
    max_value: float,
    step: float = 1.0,
    fine_step: float = 0.2,
    unit: str = "",
) -> PluginParameter:
    """Cria uma instância de PluginParameter com passos e limites explícitos."""
    return PluginParameter(
        id=pid,
        name=name,
        category=category,
        value=value,
        min_value=min_value,
        max_value=max_value,
        step=step,
        fine_step=fine_step,
        unit=unit,
    )


NATIVE_CATALOG: List[Dict[str, Any]] = [
    {
        "plugin_id": "native.vocal_clarity_eq",
        "name": "Equalizador de Clareza Vocal (3 Bandas + High-Pass)",
        "format": "NATIVE_DSP",
        "description": "Remove graves embolados e destaca a inteligibilidade da fala.",
        "default_params": [
            make_plugin_param("low_cut_hz", "Corte de Graves (High-Pass)", "Frequências", 85.0, 20.0, 300.0, 5.0, 1.0, "Hz"),
            make_plugin_param("mud_cut_db", "Corte de Embolamento (250 Hz)", "Frequências", -3.0, -12.0, 6.0, 0.5, 0.1, "dB"),
            make_plugin_param("presence_boost_db", "Brilho e Presença (3.5 kHz)", "Principais", 2.5, -6.0, 9.0, 0.5, 0.1, "dB"),
        ],
    },
    {
        "plugin_id": "native.studio_compressor",
        "name": "Compressor Dinâmico Transparente",
        "format": "NATIVE_DSP",
        "description": "Nivela o volume da voz ou efeitos sonoros sem esmagar a interpretação.",
        "default_params": [
            make_plugin_param("threshold_db", "Limiar (Threshold)", "Principais", -18.0, -45.0, 0.0, 1.0, 0.2, "dB"),
            make_plugin_param("ratio", "Taxa de Compressão (Ratio)", "Dinâmica", 3.0, 1.0, 20.0, 0.5, 0.1, ":1"),
            make_plugin_param("attack_ms", "Tempo de Ataque", "Dinâmica", 15.0, 1.0, 100.0, 2.0, 0.5, "ms"),
            make_plugin_param("release_ms", "Tempo de Liberação (Release)", "Dinâmica", 120.0, 20.0, 1000.0, 10.0, 2.0, "ms"),
        ],
    },
    {
        "plugin_id": "native.story_reverb",
        "name": "Reverb Acústico de Cenário (Salas e Cavernas)",
        "format": "NATIVE_DSP",
        "description": "Cria sensação realista de espaço físico para áudio-dramas.",
        "default_params": [
            make_plugin_param("room_size", "Tamanho do Ambiente", "Principais", 45.0, 5.0, 100.0, 5.0, 1.0, "%"),
            make_plugin_param("damping", "Absorção de Agudos (Damping)", "Frequências", 60.0, 0.0, 100.0, 5.0, 1.0, "%"),
            make_plugin_param("wet_mix", "Mistura de Efeito (Wet Mix)", "Espaço", 22.0, 0.0, 100.0, 2.0, 0.5, "%"),
        ],
    },
    {
        "plugin_id": "native.noise_gate_debreath",
        "name": "Redutor de Ruído de Fundo e Respirações (Gate Suave)",
        "format": "NATIVE_DSP",
        "description": "Atenua automaticamente o ruído de sala nos intervalos de fala.",
        "default_params": [
            make_plugin_param("threshold_db", "Limiar de Silêncio", "Principais", -38.0, -65.0, -15.0, 1.0, 0.5, "dB"),
            make_plugin_param("reduction_db", "Atenuação Máxima", "Dinâmica", -14.0, -40.0, 0.0, 1.0, 0.5, "dB"),
        ],
    },
    {
        "plugin_id": "native.master_limiter",
        "name": "Limitador de Segurança Broadcast (-1.0 dBTP)",
        "format": "NATIVE_DSP",
        "description": "Impede qualquer distorção digital e normaliza o volume para plataformas de podcast.",
        "default_params": [
            make_plugin_param("ceiling_db", "Teto Máximo (Ceiling)", "Principais", -1.0, -6.0, -0.1, 0.2, 0.1, "dBFS"),
            make_plugin_param("boost_db", "Ganho de Entrada (Drive)", "Dinâmica", 2.0, 0.0, 12.0, 0.5, 0.1, "dB"),
        ],
    },
    ACOUSTIC_PAINTER_SPEC,
]
