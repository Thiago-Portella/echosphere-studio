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
import logging
import re
from pathlib import Path
from typing import Any, Callable, List, Optional

_LOGGER = logging.getLogger(__name__)


_SPEAKER_PREFIX_RE = re.compile(
    r"^(?:\[[^\]]+\]\s*)?"
    r"(?:"
    r"Coro\s*\([^)]+\)"
    r"|[A-ZÀ-Ú0-9_ -]{2,}(?:\s*\([^)]+\))?"
    r"|(?:[A-ZÀ-Ú][a-zà-ú]+\.\s+(?:de|da|do|dos|das|e|[A-ZÀ-Ú][A-Za-zÀ-ú0-9_.-]*)(?:\s+(?:de|da|do|dos|das|e|[A-ZÀ-Ú][A-Za-zÀ-ú0-9_.-]*)){0,3}(?:\s*\([^)]+\))?)"
    r"|(?:[A-ZÀ-Ú][A-Za-zÀ-ú0-9_.-]+(?:\s+(?:de|da|do|dos|das|e|[A-ZÀ-Ú][A-Za-zÀ-ú0-9_.-]*)){1,3}(?:\s*\([^)]+\))?)"
    r"):\s*\"?"
)
_ABBREV_TOKENS = {"dr", "dra", "sr", "sra", "prof", "profa"}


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

        self._nvda_dll: Optional[Any] = None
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
                except Exception as exc:
                    _LOGGER.debug("Falha ao carregar biblioteca NVDA %s: %s", path, exc)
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
        """Aplica Smart Ducking durante reprodução sem truncar decimais, coros nem itens numerados."""
        if not self.is_playing or not self.smart_ducking_enabled:
            return message
        if _SPEAKER_PREFIX_RE.match(message):
            return message
        for m in re.finditer(r"\.\s+", message):
            before = message[: m.start()]
            after = message[m.end() :]
            if not before.strip() or not after.strip():
                continue
            if before.strip().isdigit():
                continue
            m_tok = re.search(r"([A-Za-zÀ-ú0-9_]+)$", before)
            tok = m_tok.group(1) if m_tok else ""
            if tok.isdigit() and after[:1].isdigit():
                continue
            if tok.lower() in _ABBREV_TOKENS:
                continue
            return f"{before.strip()}."
        return message

    def silence(self) -> None:
        """Cala imediatamente a voz do NVDA (Regra 2: Escuta Crítica em P, Alt+Setas, etc.)."""
        self.last_announcement = ""
        if self._nvda_dll is not None:
            try:
                self._nvda_dll.nvdaController_cancelSpeech()
            except Exception as exc:
                _LOGGER.debug("Falha ao cancelar fala NVDA: %s", exc)
        if self.on_caption_change:
            try:
                self.on_caption_change("")
            except Exception as exc:
                _LOGGER.debug("Falha no callback de legenda vazia: %s", exc)

    def announce(
        self,
        message: str,
        priority: str = "assertive",
        active_panel: Optional[str] = None,
        cursor_ms: Optional[int] = None,
    ) -> str:
        """Envia texto diretamente ao NVDA e grava na Caixa-Preta SQLite."""
        if not message or not message.strip():
            return ""
        panel = active_panel or self.active_panel
        pos_ms = self.cursor_ms if cursor_ms is None else int(cursor_ms)

        final_message = self.apply_smart_ducking(message.strip())
        self.last_announcement = final_message
        self.history.append(final_message)
        if len(self.history) > 200:
            self.history.pop(0)

        if self._nvda_dll is not None:
            try:
                if priority == "assertive":
                    self._nvda_dll.nvdaController_cancelSpeech()
                self._nvda_dll.nvdaController_speakText(final_message)
                self._nvda_dll.nvdaController_brailleMessage(final_message)
            except Exception as exc:
                _LOGGER.debug("Falha ao enviar fala ao NVDA: %s", exc)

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
            except Exception as exc:
                _LOGGER.debug("Falha ao registrar saída de leitor de tela: %s", exc)

        if self.on_caption_change:
            try:
                self.on_caption_change(final_message)
            except Exception as exc:
                _LOGGER.debug("Falha no callback de legenda: %s", exc)

        return final_message
