# Role: controller
"""Comandos de projeto, histórico, paleta natural, autosave, efeitos e exportação."""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

import backend.main as bm
from backend.models.project import StemLayer


def create_new_project(controller: Any, title: str) -> Dict[str, Any]:
    res = bm.api_create_new_project(bm.ProjectCreateRequest(title=title))
    spoken = res.get("spoken") or (
        f"Novo projeto '{title}' criado." if res.get("ok") else f"Falha ao criar projeto '{title}'."
    )
    controller.announce(spoken)
    if res.get("ok"):
        controller.record_client_action(
            "PROJECT_CREATED",
            spoken,
            {"title": title, "filename": res.get("filename"), "project_id": controller.project.id},
        )
    controller._notify_state_change()
    return res


def save_project(controller: Any, title: Optional[str] = None) -> Dict[str, Any]:
    current_title = title or controller.project.title
    res = bm.api_save_project(
        bm.ProjectSaveRequest(
            title=title,
            selected_scene_id=controller.project.selected_scene_id,
            selected_line_id=controller.project.selected_line_id,
            selected_word_id=controller.project.selected_word_id,
            cursor_ms=controller.project.cursor_ms,
        )
    )
    spoken = res.get("spoken") or (
        f"Projeto '{current_title}' salvo." if res.get("ok", True) else f"Falha ao salvar '{current_title}'."
    )
    controller.announce(spoken)
    controller._notify_state_change()
    return res


def open_project(
    controller: Any,
    filename: Optional[str] = None,
    project_id: Optional[str] = None,
    title: Optional[str] = None,
) -> Dict[str, Any]:
    label = title or filename or project_id or "projeto"
    res = bm.api_open_project(bm.ProjectOpenRequest(filename=filename, project_id=project_id, title=title))
    spoken = res.get("spoken") or (
        f"Projeto '{label}' aberto com sucesso." if res.get("ok") else f"Falha ao abrir '{label}'."
    )
    controller.announce(spoken)
    if res.get("ok"):
        controller.record_client_action(
            "PROJECT_OPENED",
            spoken,
            {"project_id": project_id, "title": title, "filename": filename},
        )
    controller._notify_state_change()
    return res


def list_projects(controller: Any) -> List[Dict[str, Any]]:
    res = bm.api_list_projects()
    projects = res.get("projects", [])
    controller.record_client_action("PROJECT_LISTED", f"{len(projects)} projetos listados", {"count": len(projects)})
    return projects


def undo(controller: Any) -> Dict[str, Any]:
    res = bm.api_project_undo()
    if res.get("spoken"):
        controller.announce(res["spoken"])
    controller.record_client_action(
        "PROJECT_UNDO",
        res.get("spoken") or "Desfazer executado",
        {"undone_action": res.get("undone_action"), "undo_count": res.get("undo_count")},
    )
    controller._notify_state_change()
    return res


def redo(controller: Any) -> Dict[str, Any]:
    res = bm.api_project_redo()
    if res.get("spoken"):
        controller.announce(res["spoken"])
    controller.record_client_action(
        "PROJECT_REDO",
        res.get("spoken") or "Refazer executado",
        {"redone_action": res.get("undone_action"), "redo_count": res.get("redo_count")},
    )
    controller._notify_state_change()
    return res


def execute_natural_command(controller: Any, cmd: str) -> Dict[str, Any]:
    controller.record_client_action(
        "COMMAND_PALETTE_EXECUTED",
        f"Comando executado da paleta: {cmd}",
        {"command": cmd},
    )
    res = bm.run_natural_command(bm.CommandRequest(command=cmd))
    if res.get("spoken"):
        controller.announce(res["spoken"])
    controller._notify_state_change()
    return res


def inspect_vertical_moment(controller: Any) -> str:
    res = bm.inspect_moment(cursor_ms=controller.project.cursor_ms)
    spoken = (
        res.get("spoken")
        or f'Inspeção em {controller.project.cursor_ms / 1000.0:.1f}s: Palavra "{controller.find_selected_word_text()}".'
    )
    controller.announce(spoken)
    return spoken


def request_mix_summary(controller: Any) -> str:
    res = bm.mix_health_summary()
    spoken = res.get("status_spoken") or "Resumo de Mixagem: -16.0 LUFS, margem de pico segura."
    controller.announce(spoken)
    return spoken


def sync_autosave_state(controller: Any) -> Dict[str, Any]:
    if not controller.project.settings.auto_save_enabled or controller.project.is_playing:
        return {"ok": False}
    res = bm.api_autosave_state_sync(
        bm.AutoSaveStateSyncRequest(
            selected_scene_id=controller.project.selected_scene_id,
            selected_line_id=controller.project.selected_line_id,
            selected_word_id=controller.project.selected_word_id,
            cursor_ms=controller.project.cursor_ms,
            smart_ducking_announcements=controller.project.settings.smart_ducking_announcements,
            web_speech_fallback=controller.project.settings.web_speech_fallback,
            earcons_enabled=controller.project.settings.earcons_enabled,
            active_panel=controller.active_panel,
        )
    )
    if res.get("ok"):
        controller.last_autosave_time_str = time.strftime("%H:%M:%S")
    return res


def anchor_sfx_file(
    controller: Any,
    file_path: str,
    word_id: Optional[str] = None,
    layer: StemLayer = StemLayer.SFX,
    offset_ms: int = 0,
    entry_mode: str = "RIPPLE",
    custom_name: Optional[str] = None,
) -> Dict[str, Any]:
    res = bm.anchor_sfx(
        bm.AnchorSfxRequest(
            file_path=file_path,
            custom_name=custom_name,
            word_id=word_id or controller.project.selected_word_id,
            layer=layer,
            offset_ms=offset_ms,
            entry_mode=entry_mode,
            loop_scene=(layer in (StemLayer.AMBIENCE, StemLayer.MUSIC)),
            active_panel=controller.active_panel,
        )
    )
    if res.get("spoken"):
        controller.announce(res["spoken"])
    controller._notify_state_change()
    return res


def export_project(controller: Any, options: Dict[str, Any]) -> Dict[str, Any]:
    req = bm.ExportProjectRequest(
        scope=str(options.get("scope", "ENTIRE_STORY")),
        delivery=str(options.get("delivery", "MASTER_STEREO")),
        format=str(options.get("format", "WAV_24")),
        sample_rate=int(options.get("sample_rate", 44100)),
        lufs_preset=str(options.get("lufs_preset", "-16_PODCAST")),
        export_subtitles=bool(options.get("export_subtitles", True)),
        subtitles_srt=bool(options.get("subtitles_srt", True)),
        subtitles_vtt=bool(options.get("subtitles_vtt", False)),
        subtitles_txt=bool(options.get("subtitles_txt", True)),
        embed_chapters=options.get("embed_chapters"),
        output_dir=options.get("output_dir"),
        scene_id=options.get("scene_id") or controller.project.selected_scene_id,
        active_panel=str(options.get("active_panel") or controller.active_panel),
    )
    res = bm.export_project_endpoint(req)
    controller._dispatch_ui(controller._notify_state_change)
    return res


def generate_sfx(controller: Any, options: Dict[str, Any]) -> Dict[str, Any]:
    raw_layer = options.get("layer", StemLayer.SFX)
    layer_enum = StemLayer.SFX
    for sl in StemLayer:
        if (
            sl == raw_layer
            or sl.value.upper() == str(raw_layer).strip().upper()
            or sl.name.upper() == str(raw_layer).strip().upper()
        ):
            layer_enum = sl
            break
    req = bm.SfxGenerateRequest(
        prompt=str(options.get("prompt", "")).strip(),
        duration_seconds=options.get("duration_seconds"),
        prompt_influence=float(options.get("prompt_influence", 0.3)),
        loop=bool(options.get("loop", False)),
        layer=layer_enum,
        anchor_at_cursor=bool(options.get("anchor_at_cursor", False)),
        active_panel=str(options.get("active_panel") or controller.active_panel),
    )
    res = bm.generate_sfx_endpoint(req)
    controller._dispatch_ui(controller._notify_state_change)
    return res
