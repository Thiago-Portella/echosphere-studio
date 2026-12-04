# Role: service
from __future__ import annotations

from typing import Any, Dict, Optional

from backend.models.project import ProjectModel
from backend.services.command_parser_policy import extract_after_prefix


def handle_project_backup_command(
    parser: Any, cmd: str, low: str, project: ProjectModel
) -> Optional[Dict[str, Any]]:
    if low.startswith("novo projeto") or low == "novo" or (low.startswith("novo ") and not low.startswith("novo take")):
        title = extract_after_prefix(cmd, ("novo projeto", "novo")) or "Novo Projeto"
        if parser.app_state is not None:
            new_proj, path, spoken = parser.app_state.create_new_project(title)
            return {
                "ok": True,
                "action": "PROJECT_CREATED",
                "spoken": spoken,
                "project": new_proj.model_dump(),
                "filename": path.name,
            }
        return {"ok": False, "spoken": "Gerenciador de projetos indisponível no servidor."}

    if low == "salvar" or low.startswith("salvar "):
        target_title = extract_after_prefix(cmd, ("salvar como", "salvar projeto", "salvar")) or None
        if parser.app_state is not None:
            path, spoken = parser.app_state.save_project(target_title)
            return {
                "ok": True,
                "action": "PROJECT_SAVED",
                "spoken": spoken,
                "project": parser.app_state.project.model_dump(),
                "filename": path.name,
            }
        return {"ok": False, "spoken": "Gerenciador de projetos indisponível no servidor."}

    if low in ("projetos", "projeto", "listar projetos", "meus projetos", "ver projetos"):
        if parser.app_state is not None:
            projects = parser.app_state.list_projects()
            titles = ", ".join(p["title"] for p in projects)
            spoken = f"{len(projects)} projetos disponíveis: {titles}."
            return {
                "ok": True,
                "action": "PROJECT_LISTED",
                "projects": projects,
                "spoken": spoken,
            }
        return {"ok": False, "spoken": "Gerenciador de projetos indisponível no servidor."}

    if low == "abrir" or low.startswith("abrir "):
        target = extract_after_prefix(cmd, ("abrir",)) or ""
        sub_target = extract_after_prefix(target, ("[projeto]", "projeto")) if target else None
        if sub_target:
            target = sub_target
        if not target:
            return {"ok": False, "spoken": "Especifique o nome do projeto para abrir. Exemplo: /abrir Taverna"}
        if parser.app_state is not None:
            try:
                opened_proj, path, spoken = parser.app_state.open_project(target)
                return {
                    "ok": True,
                    "action": "PROJECT_OPENED",
                    "spoken": spoken,
                    "project": opened_proj.model_dump(),
                    "filename": path.name if path else "demo",
                }
            except (FileNotFoundError, ValueError) as e:
                return {"ok": False, "spoken": str(e)}
            except Exception as e:
                return {"ok": False, "spoken": f"Erro ao abrir projeto '{target}': {e}"}
        return {"ok": False, "spoken": "Gerenciador de projetos indisponível no servidor."}

    if any(low == p or low.startswith(p + " ") for p in ("autosave", "auto save", "auto-save", "salvamento automatico")):
        if parser.app_state is None:
            return {"ok": False, "spoken": "Gerenciador de projetos indisponível no servidor."}
        ps = parser.app_state.project_service
        if low in ("autosave", "auto save", "auto-save", "salvamento automatico") or "status" in low:
            res = ps.get_autosave_status(project, active_panel="COMMAND_PALETTE")
            return {"ok": True, "action": "AUTOSAVE_STATUS", **res}
        if any(w in low for w in ("desligar", "desativar", "off", "manual")):
            res = ps.update_autosave_config(project, mode="OFF", active_panel="COMMAND_PALETTE")
            return {"ok": True, "action": "AUTOSAVE_CONFIG", **res}
        if any(w in low for w in ("120", "2min", "2 min")):
            res = ps.update_autosave_config(project, mode="INTERVAL_120S", active_panel="COMMAND_PALETTE")
            return {"ok": True, "action": "AUTOSAVE_CONFIG", **res}
        if any(w in low for w in ("60", "1min", "1 min")):
            res = ps.update_autosave_config(project, mode="INTERVAL_60S", active_panel="COMMAND_PALETTE")
            return {"ok": True, "action": "AUTOSAVE_CONFIG", **res}
        if "30" in low:
            res = ps.update_autosave_config(project, mode="INTERVAL_30S", active_panel="COMMAND_PALETTE")
            return {"ok": True, "action": "AUTOSAVE_CONFIG", **res}
        if "15" in low:
            res = ps.update_autosave_config(project, mode="INTERVAL_15S", active_panel="COMMAND_PALETTE")
            return {"ok": True, "action": "AUTOSAVE_CONFIG", **res}
        if any(w in low for w in ("ligar", "ativar", "on", "continuo", "imediato", "0")):
            res = ps.update_autosave_config(project, mode="IMMEDIATE", active_panel="COMMAND_PALETTE")
            return {"ok": True, "action": "AUTOSAVE_CONFIG", **res}
        res = ps.update_autosave_config(project, direction=1, active_panel="COMMAND_PALETTE")
        return {"ok": True, "action": "AUTOSAVE_CONFIG", **res}

    if low in ("backups", "backup", "listar backups", "pontos de restauracao", "versoes"):
        if parser.app_state is None:
            return {"ok": False, "spoken": "Gerenciador de projetos indisponível no servidor."}
        backups = parser.app_state.project_service.list_backups(project)
        if not backups:
            spoken = f"Nenhum ponto de restauração automático para '{project.title}'."
        else:
            first_b = backups[0]
            spoken = (
                f"{len(backups)} ponto(s) de restauração disponíveis para '{project.title}'. "
                f"Mais recente: {first_b['backup_id']} ({first_b['scene_count']} cenas, {first_b['line_count']} falas). "
                f"Use '/restaurar backup' para restaurar."
            )
        parser.telemetry.record_event(
            {
                "category": "PROJECT_BACKUPS_LISTED",
                "source": "BACKEND",
                "active_panel": "COMMAND_PALETTE",
                "cursor_ms": project.cursor_ms,
                "summary": spoken,
                "details": {"count": len(backups), "project_id": project.id},
            }
        )
        return {
            "ok": True,
            "action": "PROJECT_BACKUPS_LISTED",
            "backups": backups,
            "count": len(backups),
            "spoken": spoken,
        }

    if low.startswith("restaurar backup") or low.startswith("restaurar ponto") or low.startswith("restaurar versao"):
        if parser.app_state is None:
            return {"ok": False, "spoken": "Gerenciador de projetos indisponível no servidor."}
        rem = extract_after_prefix(
            cmd,
            ("restaurar ponto de restauracao", "restaurar backup", "restaurar ponto", "restaurar versao"),
        )
        target_bkp = rem or "latest"
        try:
            restored, path, spoken = parser.app_state.restore_backup(
                target_backup=target_bkp,
                active_panel="COMMAND_PALETTE",
                push_undo=False,
            )
            return {
                "ok": True,
                "action": "PROJECT_BACKUP_RESTORED",
                "project": restored.model_dump(),
                "filename": path.name,
                "spoken": spoken,
            }
        except (FileNotFoundError, ValueError) as e:
            return {"ok": False, "spoken": str(e)}

    return None
