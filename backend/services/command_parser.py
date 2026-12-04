# Role: service
from __future__ import annotations

import re
import unicodedata
from typing import Any, Callable, Dict, Optional, Tuple

from backend.engine.audio_engine import AudioEngine
from backend.models.project import DialogueLine, ProjectModel, Scene, WordToken
from backend.services.agent_telemetry import AgentTelemetryService
from backend.services.command_parser_policy import (
    _normalize_text,
    _parse_offset_and_entry_mode,
    collapse_normalized,
)
from backend.services.commands import COMMAND_HANDLERS
from backend.services.commands.elevenlabs_voice_commands import _active_line_speaker
from backend.services.commands.plugin_commands import _match_plugin_in_catalog
from backend.services.elevenlabs_service import ElevenLabsDialogueService
from backend.services.sfx_librarian import SfxLibrarianService


class NaturalCommandParser:
    """Interpretador determinístico para a Paleta de Comandos ('/') normalizado em NFKD."""

    def __init__(
        self,
        audio_engine: AudioEngine,
        sfx_librarian: SfxLibrarianService,
        telemetry: AgentTelemetryService,
        elevenlabs: Optional[ElevenLabsDialogueService] = None,
        app_state: Optional[Any] = None,
    ) -> None:
        self.audio_engine = audio_engine
        self.sfx_librarian = sfx_librarian
        self.telemetry = getattr(telemetry, "telemetry", telemetry)
        self.elevenlabs = elevenlabs
        self._app_state: Optional[Any] = app_state
        self._app_state_resolver: Optional[Callable[[], Any]] = None

    @property
    def app_state(self) -> Optional[Any]:
        if self._app_state_resolver is not None:
            return self._app_state_resolver()
        return self._app_state

    @app_state.setter
    def app_state(self, value: Optional[Any]) -> None:
        self._app_state_resolver = None
        self._app_state = value

    def bind_live_app_state_resolver(self, resolver: Callable[[], Any]) -> None:
        """Vincula o parser global ao estado vivo para acompanhar monkeypatches em backend.main.state."""
        self._app_state_resolver = resolver

    def _parse_offset_and_entry_mode(self, text: str) -> Tuple[str, int, str]:
        offset_ms, entry_mode, cleaned = _parse_offset_and_entry_mode(text)
        return cleaned, offset_ms, entry_mode

    def _resolve_context(
        self, project: ProjectModel
    ) -> Tuple[Optional[Scene], Optional[DialogueLine], Optional[WordToken]]:
        """Localiza cena, fala e palavra ativas na timeline do projeto."""
        if project.selected_word_id:
            sc, ln, w = self.audio_engine.find_word_by_id(project, project.selected_word_id)
            if sc and ln and (not project.selected_line_id or ln.id == project.selected_line_id):
                return sc, ln, w

        if project.selected_line_id:
            sc, ln = self.audio_engine.find_line_by_id(project, project.selected_line_id)
            if sc and ln:
                w = ln.words[0] if ln.words else None
                return sc, ln, w

        for act in project.acts:
            for sc in act.scenes:
                if sc.lines:
                    return sc, sc.lines[0], sc.lines[0].words[0] if sc.lines[0].words else None
                return sc, None, None

        return None, None, None

    def execute(self, raw_command: str, project: ProjectModel) -> Dict[str, Any]:
        cmd = unicodedata.normalize("NFC", raw_command.strip().lstrip("/").strip())
        low = collapse_normalized(re.sub(r"(\d),(\d)", r"\1.\2", cmd))

        if not low:
            return {"ok": False, "spoken": "Comando vazio. Digite 'ajuda' para ouvir exemplos."}

        for handler in COMMAND_HANDLERS:
            result = handler(self, cmd, low, project)
            if result is not None:
                return result

        return {
            "ok": False,
            "spoken": (
                f"Comando '{cmd}' não reconhecido. Exemplos: 'novo projeto', 'sfx trovão', "
                "'espalhar vozes', 'automacao musica -14db 1.5s', 'respiracao suave', "
                "'normalizar -16 lufs', 'exportar wav'."
            ),
        }


__all__ = [
    "NaturalCommandParser",
    "_active_line_speaker",
    "_match_plugin_in_catalog",
    "_normalize_text",
    "_parse_offset_and_entry_mode",
]
