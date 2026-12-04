# Role: value
"""Constantes, limites e formatação pura do Mixer de 4 Camadas."""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

from backend.models.project import StemLayer

STEM_ORDER: List[StemLayer] = [
    StemLayer.VOICES,
    StemLayer.SFX,
    StemLayer.AMBIENCE,
    StemLayer.MUSIC,
]

STEM_ROLES: Dict[StemLayer, str] = {
    StemLayer.VOICES: "Canal Mestre de Prioridade (Âncora do Auto-Ducking)",
    StemLayer.SFX: "Sincronizado por Palavra-Âncora no Roteiro",
    StemLayer.AMBIENCE: "Auto-Ducking Espectral durante Fala (300Hz-3.5kHz)",
    StemLayer.MUSIC: "Auto-Ducking Espectral durante Fala (-12.0 dB)",
}

MIXER_COLUMNS: Tuple[Tuple[str, int], ...] = (
    ("Camada (Stem Bus)", 250),
    ("Estado (M/S)", 110),
    ("Ganho (dB)", 100),
    ("Pan Estéreo", 110),
    ("Auto-Ducking", 150),
    ("Papel Acústico", 290),
    ("Plugins na Cadeia", 220),
)

MASTER_ROW_TITLE: str = "Canal 5: Master Bus (Saída Final)"
MIN_STEM_GAIN_DB: float = -48.0
MAX_STEM_GAIN_DB: float = 12.0
MIN_STEM_PAN: float = -1.0
MAX_STEM_PAN: float = 1.0


def format_pan(pan: float) -> str:
    pct = int(round(pan * 100))
    if pct == 0:
        return "Centro (C)"
    return f"{abs(pct)}% Esquerda" if pct < 0 else f"{pct}% Direita"


def format_stem_cells(layer: StemLayer, bus: Any) -> Tuple[str, Tuple[str, ...]]:
    name = bus.name if bus else layer.value
    gain = float(bus.gain_db) if bus else 0.0
    pan = float(bus.pan) if bus else 0.0
    is_m = bool(bus and getattr(bus, "muted", False))
    is_s = bool(bus and getattr(bus, "solo", False))
    state_str = "SOLO + MUDO" if (is_s and is_m) else ("SOLO" if is_s else ("MUDO" if is_m else "Ativo"))
    duck_str = f"ATIVO ({float(bus.ducking.reduction_db):.1f} dB)" if (bus and bus.ducking.enabled) else "DESATIVADO"
    active_plugins = [p.name for p in (bus.fx_chain if bus else []) if not p.bypassed]
    plugin_str = ", ".join(active_plugins) if active_plugins else "Nenhum plugin ativo"
    return name, (state_str, f"{gain:+.1f} dB", format_pan(pan), duck_str, STEM_ROLES[layer], plugin_str)


def format_master_cells(proj: Any) -> Tuple[str, Tuple[str, ...]]:
    st = proj.settings
    m_state = "MONO ATIVO" if getattr(st, "master_mono_check", False) else "Estéreo"
    m_gain = float(getattr(st, "master_gain_db", 0.0) or 0.0)
    m_ceil = float(getattr(st, "master_ceiling_dbtp", -1.0) or -1.0)
    m_plugs = ", ".join([p.name for p in (proj.master_fx_chain or []) if not p.bypassed]) or "Nenhum plugin ativo"
    return MASTER_ROW_TITLE, (
        m_state,
        f"{m_gain:+.1f} dB",
        "Centro (C)",
        f"Teto {m_ceil:.1f} dBTP",
        f"Alvo {proj.target_lufs:.1f} LUFS (M: Mono)",
        m_plugs,
    )


def format_layer_announcement(proj: Any, selected_idx: int, selected_layer: StemLayer, prefix: str = "") -> str:
    head = f"{prefix} " if prefix else ""
    if selected_idx == len(STEM_ORDER):
        st = proj.settings
        m_mode = "MONO" if getattr(st, "master_mono_check", False) else "Estéreo"
        m_gain = float(getattr(st, "master_gain_db", 0.0) or 0.0)
        m_ceil = float(getattr(st, "master_ceiling_dbtp", -1.0) or -1.0)
        return f"{head}Master Bus (5 de 5): {m_gain:+.1f} dB, teto {m_ceil:.1f} dBTP, modo {m_mode}."
    bus = proj.stems.get(selected_layer)
    if not bus:
        return ""
    clean_name = bus.name.split(": ", 1)[-1] if bus.name.startswith("Camada ") and ": " in bus.name else bus.name
    flags = [f for cond, f in ((getattr(bus, "solo", False), "EM SOLO"), (getattr(bus, "muted", False), "EM MUTE")) if cond]
    flag_str = f" [{', '.join(flags)}]" if flags else ""
    extras = []
    if int(round(bus.pan * 100)) != 0:
        extras.append(f"Pan {format_pan(bus.pan)}")
    if bus.ducking.enabled:
        extras.append(f"Ducking ATIVO ({float(bus.ducking.reduction_db):.1f} dB)")
    extra_str = f", {', '.join(extras)}" if extras else ""
    return f"{head}{clean_name}{flag_str} ({selected_idx + 1} de {len(STEM_ORDER) + 1}): {bus.gain_db:+.1f} dB{extra_str}."
