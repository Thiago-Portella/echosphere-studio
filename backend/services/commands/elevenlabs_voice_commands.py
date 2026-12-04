# Role: service
from __future__ import annotations

import re
from typing import Any, Dict, Optional

from backend.models.project import DialogueLine, ProjectModel
from backend.services.command_parser_policy import _normalize_text, extract_after_prefix


def active_line_speaker(line: Optional[DialogueLine]) -> str:
    if not line:
        return "NARRADOR"
    last_spk = getattr(line, "last_generated_speaker", None)
    if isinstance(last_spk, str) and last_spk.strip():
        return last_spk.strip()
    spks = getattr(line, "speakers", None)
    if isinstance(spks, list) and spks and isinstance(spks[0], str) and spks[0].strip():
        return spks[0].strip()
    spk = getattr(line, "speaker", None)
    return spk.strip() if isinstance(spk, str) and spk.strip() else "NARRADOR"


_active_line_speaker = active_line_speaker


def handle_elevenlabs_voice_command(
    parser: Any, cmd: str, low: str, project: ProjectModel
) -> Optional[Dict[str, Any]]:
    if parser.elevenlabs is None:
        return None

    if low.startswith(("criar voz", "gerar voz", "desenhar voz", "nova voz via prompt", "voice design")):
        prompt = extract_after_prefix(
            cmd, ("criar voz", "gerar voz", "desenhar voz", "nova voz via prompt", "voice design")
        ) or ""
        if not prompt:
            return {
                "ok": False,
                "action": "VOICE_DESIGN_HELP",
                "spoken": "Para criar uma voz por prompt, digite: /criar voz <descrição da voz>.",
            }
        res = parser.elevenlabs.generate_voice_design_previews(project, prompt=prompt, active_panel="COMMAND_PALETTE")
        return {
            "ok": res.get("ok", True),
            "action": "VOICE_DESIGN_GENERATED",
            **res,
        }

    if low.startswith(("comunidade", "vozes comunidade", "buscar comunidade", "shared voices", "biblioteca vozes")):
        raw_tail = extract_after_prefix(
            cmd, ("vozes comunidade", "buscar comunidade", "biblioteca vozes", "shared voices", "comunidade")
        ) or ""
        norm_tail = _normalize_text(raw_tail)
        req_page = 0
        m_page = re.search(r"\b(?:pagina|pag|page|p)\s*(\d+)\b", norm_tail)
        if m_page:
            req_page = max(0, int(m_page.group(1)) - 1)
            raw_tail = re.sub(
                r"\b(?:p[áa]gina|p[áa]g|page|p)\s*\d+\b",
                "",
                raw_tail,
                flags=re.IGNORECASE,
            ).strip()
        res = parser.elevenlabs.search_community_voices(
            project,
            search=raw_tail,
            page=req_page,
            active_panel="COMMAND_PALETTE",
        )
        items = res.get("items", [])
        spoken = res.get("spoken", "")
        if items:
            first = items[0]
            first_desc = first.get("description", "")
            spoken += f" Primeira opção: {first.get('name', '')}. {first_desc}"
        return {
            "ok": True,
            "action": "COMMUNITY_VOICES_SEARCHED",
            **res,
            "spoken": spoken,
        }

    # Deve permanecer após 'adicionar camada' e antes de 'buscar voz'/'vozes'
    if low.startswith(("adicionar voz comunidade", "adicionar voz da comunidade", "adicionar voz")):
        term = extract_after_prefix(
            cmd, ("adicionar voz da comunidade", "adicionar voz comunidade", "adicionar voz")
        ) or ""
        if not term:
            return {
                "ok": False,
                "spoken": "Especifique o nome ou termo da voz da comunidade para adicionar: /adicionar voz comunidade <nome>.",
            }
        search_res = parser.elevenlabs.search_community_voices(project, search=term, active_panel="COMMAND_PALETTE")
        items = search_res.get("items", [])
        if not items:
            return {
                "ok": False,
                "spoken": f"Nenhuma voz encontrada na comunidade para '{term}'.",
            }
        selected_voice = items[0]
        _, line, _ = parser._resolve_context(project)
        spk = active_line_speaker(line)
        add_res = parser.elevenlabs.add_community_voice_to_account(
            project=project,
            public_owner_id=selected_voice.get("public_owner_id", ""),
            voice_id=selected_voice.get("voice_id", ""),
            new_name=selected_voice.get("name", term),
            target_speaker=spk,
            active_panel="COMMAND_PALETTE",
        )
        return {
            "ok": add_res.get("ok", True),
            "action": "COMMUNITY_VOICE_ADDED",
            **add_res,
        }

    if low.startswith(("buscar vozes", "buscar voz", "procurar voz", "procurar vozes")):
        term = extract_after_prefix(cmd, ("buscar vozes", "buscar voz", "procurar vozes", "procurar voz")) or ""
        res = parser.elevenlabs.search_voice_catalog(project, query=term, active_panel="COMMAND_PALETTE")
        items = res.get("items", [])
        spoken = f"{len(items)} vozes encontradas para '{term}'." if term else f"{len(items)} vozes na sua conta."
        if items:
            first = items[0]
            spoken += f" Primeira voz: {first.get('voice_name', '')}."
        return {
            "ok": True,
            "action": "VOICE_CATALOG_FILTER",
            **res,
            "spoken": spoken,
        }

    if low.startswith("elenco") or low.startswith("trocar voz") or low.startswith("vozes"):
        q = extract_after_prefix(cmd, ("trocar voz", "elenco", "vozes")) or ""
        _, line, _ = parser._resolve_context(project)
        spk = active_line_speaker(line)
        if q:
            res = parser.elevenlabs.search_voice_catalog(project, query=q, active_panel="COMMAND_PALETTE")
            if res["items"]:
                first = res["items"][0]
                cast_res = parser.elevenlabs.cycle_speaker_voice(
                    project, spk, target_voice_id=first["voice_id"], active_panel="COMMAND_PALETTE"
                )
                return {"ok": True, "action": "ELEVENLABS_CAST", **cast_res}
            return {"ok": False, "spoken": f"Nenhuma voz encontrada para '{q}'."}
        res = parser.elevenlabs.cycle_speaker_voice(project, spk, active_panel="COMMAND_PALETTE")
        return {"ok": True, "action": "ELEVENLABS_CAST", **res}

    return None
