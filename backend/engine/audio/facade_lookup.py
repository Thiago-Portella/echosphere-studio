# Role: adapter
"""Consulta dinâmica a símbolos globais da fachada para preservar monkeypatches de testes."""

import sys
from typing import Any

try:
    import sounddevice as _sd

    _HAS_SOUNDDEVICE = True
except Exception as _exc:
    _ = _exc
    _sd = None
    _HAS_SOUNDDEVICE = False

_FACADE_MODULE = "backend.engine.audio_engine"


def get_facade_attr(name: str, default: Any = None) -> Any:
    """Resolve atributo dinâmico na fachada `backend.engine.audio_engine`, se carregada."""
    mod = sys.modules.get(_FACADE_MODULE)
    if mod is not None and hasattr(mod, name):
        return getattr(mod, name)
    return default


def has_sounddevice() -> bool:
    """Retorna se PortAudio/sounddevice está ativo considerando overrides na fachada."""
    return bool(get_facade_attr("HAS_SOUNDDEVICE", _HAS_SOUNDDEVICE))


def get_sounddevice() -> Any:
    """Retorna o módulo `sounddevice` considerando overrides na fachada."""
    return get_facade_attr("sd", _sd)


def get_extract_event_raw_window(default_fn: Any) -> Any:
    """Retorna `extract_event_raw_window` com suporte a monkeypatch na fachada."""
    return get_facade_attr("extract_event_raw_window", default_fn)


def get_dsp_analyzer(default_cls: Any) -> Any:
    """Retorna `DspAnalyzer` com suporte a monkeypatch na fachada."""
    return get_facade_attr("DspAnalyzer", default_cls)
