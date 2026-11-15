# Role: adapter
"""Motor Nativo de Fala e Silêncio Cirúrgico para o NVDA (nvdaControllerClient64.dll + UIA Fallback).

Cumpre estritamente:
- Regra 2: Silêncio imediato (`silence()`) em comandos de escuta crítica (P, Alt+Setas, etc.)
  e Smart Ducking sem jamais truncar números decimais (usa `.split('. ')`, nunca `.split('.')`).
- Regra 3: Latência < 1ms via chamada direta em memória para `nvdaControllerClient64.dll`.
- Regra 4: Registro automático de `SCREEN_READER_OUTPUT` na Caixa-Preta (`AgentTelemetryService`).
"""

from __future__ import annotations

import ctypes
import re
from pathlib import Path
from typing import Any, Callable, List, Optional


class NvdaSpeaker:
    """Controlador direto de fala e braille para o NVDA no Windows."""

    def __init__(
        self,
        base_dir: Path,
        telemetry: Optional[Any] = None,
        on_caption_change: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.base_dir = base_dir
        self.telemetry = telemetry
        self.on_caption_change = on_caption_change
        self.last_announcement: str = "Modo de Foco Nativo Ativo (NVDA Direto)"
        self.active_panel: str = "SCRIPT"
        self.cursor_ms: int = 0
        self.is_playing: bool = False
        self.smart_ducking_enabled: bool = True
        self.sapi_fallback_enabled: bool = False
        self.speech_rate: float = 1.2
        self.history: List[str] = []

        self._nvda_dll: Optional[ Any ] = None
        self._load_nvda_dll()

    def _load_nvda_dll(self) -> None:
        from backend.version import resolve_bundle_dir

        bundle_dir = resolve_bundle_dir()
        candidates = [
            self.base_dir / "assets" / "bin" / "nvdaControllerClient64.dll",
            self.base_dir / "assets" / "bin" / "nvdaControllerClient.dll",
            bundle_dir / "assets" / "bin" / "nvdaControllerClient64.dll",
            bundle_dir / "assets" / "bin" / "nvdaControllerClient.dll",
        ]
        for path in candidates:
            if path.exists():
                try:
                    dll = ctypes.windll.LoadLibrary(str(path))
                    dll.nvdaController_speakText.argtypes = [ctypes.c_wchar_p]
                    dll.nvdaController_speakText.restype = ctypes.c_long
                    dll.nvdaController_cancelSpeech.argtypes = []
                    dll.nvdaController_cancelSpeech.restype = ctypes.c_long
                    dll.nvdaController_brailleMessage.argtypes = [ctypes.c_wchar_p]
                    dll.nvdaController_brailleMessage.restype = ctypes.c_long
                    dll.nvdaController_testIfRunning.argtypes = []
                    dll.nvdaController_testIfRunning.restype = ctypes.c_long
                    self._nvda_dll = dll
                    break
                except Exception:
                    self._nvda_dll = None

    def set_context(
        self,
        active_panel: Optional[str] = None,
        cursor_ms: Optional[int] = None,
        is_playing: Optional[bool] = None,
        smart_ducking: Optional[bool] = None,
        sapi_fallback: Optional[bool] = None,
        speech_rate: Optional[float] = None,
    ) -> None:
        if active_panel is not None:
            self.active_panel = active_panel
        if cursor_ms is not None:
            self.cursor_ms = int(cursor_ms)
        if is_playing is not None:
            self.is_playing = bool(is_playing)
        if smart_ducking is not None:
            self.smart_ducking_enabled = bool(smart_ducking)
        if sapi_fallback is not None:
            self.sapi_fallback_enabled = bool(sapi_fallback)
        if speech_rate is not None:
            self.speech_rate = float(speech_rate)

    def apply_smart_ducking(self, message: str) -> str:
        """Aplica Smart Ducking durante reprodução sem jamais quebrar números decimais."""
        if not self.is_playing or not self.smart_ducking_enabled:
            return message
        # Se for navegação de fala de personagem (ex: "NARRADOR: Era uma vez..."), preserva integralmente!
        if re.match(r'^(\[[^\]]+\]\s*)?[A-ZÀ-Ú0-9_ -]{2,}:\s*"?', message):
            return message
        # Divide apenas por ponto seguido de espaço ('. ') para NUNCA truncar decimais como '0.27s'
        parts = [s.strip() for s in message.split(". ") if s.strip()]
        if len(parts) <= 1:
            return message
        first = parts[0]
        return first if first.endswith(".") else f"{first}."

    def silence(self) -> None:
        """Cala imediatamente a voz do NVDA (Regra 2: Escuta Crítica em P, Alt+Setas, etc.)."""
        self.last_announcement = ""
        if self._nvda_dll is not None:
            try:
                self._nvda_dll.nvdaController_cancelSpeech()
            except Exception:
                pass
        if self.on_caption_change:
            try:
                self.on_caption_change("")
            except Exception:
                pass

    def announce(
        self,
        message: str,
        priority: str = "assertive",
        active_panel: Optional[str] = None,
        cursor_ms: Optional[int] = None,
    ) -> str:
        """Envia texto diretamente ao NVDA e grava na Caixa-Preta JSONL."""
        if not message or not message.strip():
            return ""
        panel = active_panel or self.active_panel
        pos_ms = self.cursor_ms if cursor_ms is None else int(cursor_ms)

        final_message = self.apply_smart_ducking(message.strip())
        self.last_announcement = final_message
        self.history.append(final_message)
        if len(self.history) > 200:
            self.history.pop(0)

        # 1. Envia diretamente ao NVDA via nvdaControllerClient64.dll
        if self._nvda_dll is not None:
            try:
                if priority == "assertive":
                    self._nvda_dll.nvdaController_cancelSpeech()
                self._nvda_dll.nvdaController_speakText(final_message)
                self._nvda_dll.nvdaController_brailleMessage(final_message)
            except Exception:
                pass

        # 2. Registra na Caixa-Preta (AgentTelemetryService)
        if self.telemetry is not None:
            try:
                self.telemetry.record_event(
                    {
                        "category": "SCREEN_READER_OUTPUT",
                        "source": "FRONTEND",
                        "active_panel": panel,
                        "cursor_ms": pos_ms,
                        "summary": f"NVDA ({priority}): {final_message}",
                        "details": {
                            "spoken_text": final_message,
                            "raw_text": message,
                            "priority": priority,
                            "smart_ducked": final_message != message.strip(),
                        },
                    }
                )
            except Exception:
                pass

        if self.on_caption_change:
            try:
                self.on_caption_change(final_message)
            except Exception:
                pass

        return final_message
