# Role: service
from __future__ import annotations

from typing import Any, Dict, Optional

from backend.models.project import ProjectModel
from backend.services.command_parser_policy import extract_after_prefix


def handle_discovery_telemetry_command(
    parser: Any, cmd: str, low: str, project: ProjectModel
) -> Optional[Dict[str, Any]]:
    if low.startswith("emocao") or low.startswith("atuacao"):
        return {
            "ok": False,
            "action": "ELEVENLABS_EMOTION_REMOVED",
            "spoken": (
                "A ciclagem de emoção foi removida. Escreva tags de instrução no texto da fala, "
                "por exemplo [whispers] ou [sad], usando a tecla F."
            ),
        }

    if low in ("manual", "guia", "como fazer") or low.startswith(("manual ", "guia ", "como fazer ")):
        from ui_wx.manual_catalog_policy import format_topic_full_explanation, search_manual_topics

        query = extract_after_prefix(low, ("como fazer", "manual", "guia")) or ""
        hits = search_manual_topics(query=query)
        lead = format_topic_full_explanation(hits[0]) if hits else "Abra o Manual Interativo com Shift+F1."
        spoken = f"Manual Interativo (atalho Shift+F1): {lead}"
        return {"ok": True, "action": "OPEN_USER_MANUAL", "query": query, "spoken": spoken}

    if low in ("ajuda", "help", "socorro", "comandos", "exemplos") or low.startswith("ajuda") or low.startswith("help"):
        return {
            "ok": True,
            "action": "HELP",
            "spoken": (
                "Paleta de Comandos: digite comandos como 'sfx trovão', 'cortar -2s', 'cortar silencio', "
                "'atenuar respiracoes', 'ambiente chuva -20db cena atual', 'musica suspense ducking -14db', "
                "'mover esquerda -> direita 3s', 'eq voz cortar 250hz 4db', 'normalizar -16 lufs', "
                "'exportar wav', 'exportar mp3', 'novo projeto Meu Conto', 'salvar', 'projetos', "
                "'abrir Taverna', 'telemetria ligar'."
            ),
        }

    if low in ("versao", "version", "sobre", "about", "build"):
        from backend.version import get_version_info

        vinfo = get_version_info()
        spoken = f"{vinfo['app_name']} versão {vinfo['version']} ({vinfo['runtime_mode_label']})."
        return {
            "ok": True,
            "action": "APP_VERSION",
            "data": vinfo,
            "spoken": spoken,
        }

    if low in ("comentario", "comentarios", "ler comentario", "ler comentarios", "nota", "notas", "comentario da fala"):
        from backend.services.editor_comments import format_line_comment_only_spoken

        _, line, _ = parser._resolve_context(project)
        if not line:
            return {"ok": False, "spoken": "Nenhuma fala selecionada para ler o comentário."}
        notes = list(getattr(line, "editor_notes", None) or [])
        return {
            "ok": True,
            "action": "LINE_COMMENT_READ",
            "line_id": line.id,
            "editor_notes": notes,
            "spoken": format_line_comment_only_spoken(notes),
        }

    if any(low.startswith(p) for p in ("debug", "modo debug", "telemetria")):
        app_st = getattr(parser, "app_state", None)
        diag_daemon = getattr(app_st, "diag_daemon", None)
        if "desligar" in low or "desativar" in low or "off" in low:
            project.settings.agent_diagnostic_enabled = False
            status = (
                parser.telemetry.set_enabled(False, reason="Desativado via Paleta de Comandos (/)")
                if hasattr(parser.telemetry, "set_enabled")
                else {"enabled": False}
            )
            if diag_daemon is not None:
                diag_daemon.stop()
            return {"ok": True, "action": "TELEMETRY_OFF", "data": status, "spoken": "Modo Debug desativado."}
        if "ligar" in low or "ativar" in low or "on" in low or low in ("debug", "modo debug", "telemetria"):
            project.settings.agent_diagnostic_enabled = True
            status = (
                parser.telemetry.set_enabled(True, reason="Ativado via Paleta de Comandos (/)")
                if hasattr(parser.telemetry, "set_enabled")
                else {"enabled": True}
            )
            if diag_daemon is not None:
                diag_daemon.start(
                    get_project_cb=lambda: app_st.project,
                    audio_engine=app_st.audio_engine,
                    command_parser=app_st.cmd_parser,
                )
            return {
                "ok": True,
                "action": "TELEMETRY_ON",
                "data": status,
                "spoken": "Modo Debug ativado. Gravando caixa-preta da sessão.",
            }

    if low == "marcar bug" or low.startswith("marcar bug ") or low.startswith("bug "):
        note = extract_after_prefix(cmd, ("marcar bug", "bug")) or "Comportamento inesperado relatado pelo usuário"
        evt = parser.telemetry.flag_user_bug(
            note=note,
            active_panel="COMMAND_PALETTE",
            cursor_ms=project.cursor_ms,
            project_snapshot=project.model_dump(),
        )
        return {
            "ok": True,
            "action": "BUG_FLAGGED",
            "event_id": evt.event_id,
            "spoken": f"Bug registrado na Caixa-Preta do Agente (ID {evt.event_id}): {note}",
        }

    return None
