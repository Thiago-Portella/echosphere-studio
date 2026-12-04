# Role: service
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from backend.models.project import ProjectModel
from backend.services.commands.ambience_music_commands import handle_ambience_music_command
from backend.services.commands.chorus_timing_stem_commands import (
    handle_chorus_align_command,
    handle_timing_and_stem_command,
)
from backend.services.commands.cut_eq_commands import handle_cut_eq_command
from backend.services.commands.discovery_telemetry_commands import handle_discovery_telemetry_command
from backend.services.commands.elevenlabs_take_commands import handle_elevenlabs_take_command
from backend.services.commands.elevenlabs_voice_commands import handle_elevenlabs_voice_command
from backend.services.commands.plugin_commands import handle_plugin_command
from backend.services.commands.project_backup_commands import handle_project_backup_command
from backend.services.commands.sfx_cleanup_commands import handle_sfx_cleanup_command
from backend.services.commands.spatial_mix_commands import handle_spatial_mix_command
from backend.services.commands.studio_pro_scene_commands import handle_studio_pro_scene_command
from backend.services.commands.volume_commands import handle_volume_command

CommandHandler = Callable[[Any, str, str, ProjectModel], Optional[Dict[str, Any]]]

# A ordem exata preserva a precedência semântica dos prefixos e argumentos
COMMAND_HANDLERS: List[CommandHandler] = [
    handle_discovery_telemetry_command,
    handle_plugin_command,
    handle_sfx_cleanup_command,
    handle_ambience_music_command,
    handle_cut_eq_command,
    handle_spatial_mix_command,
    handle_elevenlabs_take_command,
    handle_elevenlabs_voice_command,
    handle_project_backup_command,
    handle_chorus_align_command,
    handle_volume_command,
    handle_timing_and_stem_command,
    handle_studio_pro_scene_command,
]

__all__ = ["COMMAND_HANDLERS", "CommandHandler"]
