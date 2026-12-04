# Role: service
from __future__ import annotations

from typing import Any, Dict, Optional

from backend.models.project import ProjectModel
from backend.services.command_parser_policy import _normalize_text, extract_after_prefix


def handle_elevenlabs_take_command(
    parser: Any, cmd: str, low: str, project: ProjectModel
) -> Optional[Dict[str, Any]]:
    if parser.elevenlabs is None:
        return None

    if any(k in low for k in ("saldo", "credito", "quota", "elevenlabs status")):
        res = parser.elevenlabs.get_subscription_and_cost_status(project, active_panel="COMMAND_PALETTE")
        return {"ok": True, "action": "ELEVENLABS_QUOTA", **res}

    if low.startswith("personagem ") or low.startswith("locutor ") or low.startswith("renomear personagem "):
        new_spk = extract_after_prefix(cmd, ("renomear personagem", "personagem", "locutor")) or ""
        _, line, _ = parser._resolve_context(project)
        if not line:
            return {"ok": False, "spoken": "Nenhuma fala selecionada no roteiro."}
        if not new_spk:
            return {"ok": False, "spoken": "Especifique o novo nome do personagem. Exemplo: /personagem DETETIVE."}
        res = parser.elevenlabs.update_line_text(
            project,
            line_id=line.id,
            speaker=new_spk,
            active_panel="COMMAND_PALETTE",
        )
        return {"ok": res.get("ok", True), "action": "SPEAKER_RENAMED", **res}

    if "modo flash" in low or "modo rascunho" in low:
        res = parser.elevenlabs.toggle_quality_mode(project, target_mode="DRAFT_FLASH", active_panel="COMMAND_PALETTE")
        return {"ok": True, "action": "ELEVENLABS_MODE", **res}

    if "modo estudio" in low or "modo v3" in low:
        res = parser.elevenlabs.toggle_quality_mode(project, target_mode="STUDIO_V3", active_panel="COMMAND_PALETTE")
        return {"ok": True, "action": "ELEVENLABS_MODE", **res}

    if low.startswith("nova camada") or low.startswith("adicionar camada"):
        q = extract_after_prefix(cmd, ("nova camada", "adicionar camada")) or ""
        _, line, _ = parser._resolve_context(project)
        if not line:
            return {"ok": False, "spoken": "Nenhuma fala selecionada no roteiro."}
        if not q:
            return {"ok": False, "spoken": "Especifique o nome da voz para a nova camada. Exemplo: /nova camada Rachel."}
        res = parser.elevenlabs.search_voice_catalog(project, query=q, active_panel="COMMAND_PALETTE")
        items = res.get("items", [])
        if not items:
            return {"ok": False, "spoken": f"Nenhuma voz encontrada para '{q}'."}
        best = items[0]
        voice_id = best.get("voice_id")
        voice_name = best.get("voice_name") or best.get("name") or q
        append_res = parser.elevenlabs.append_voice_layer(
            project,
            line_id=line.id,
            voice_id=voice_id,
            voice_name=voice_name,
            active_panel="COMMAND_PALETTE",
        )
        return {"ok": append_res.get("ok", True), "action": "VOICE_LAYER_ADDED", **append_res}

    if any(k in low for k in ("novo take", "gerar novo take", "forcar take", "outro take")) or any(
        low.startswith(k) for k in ("gerar fala", "sintetizar", "gravar fala")
    ):
        force_new = any(k in low for k in ("novo take", "forcar", "outro take"))
        _, line, _ = parser._resolve_context(project)
        target_line_id = line.id if line else project.selected_line_id
        res = parser.elevenlabs.generate_dialogue_line(
            project,
            line_id=target_line_id,
            force_new_take=force_new,
            active_panel="COMMAND_PALETTE",
        )
        action = "VOICE_TAKE_GENERATED" if force_new else "ELEVENLABS_GENERATE"
        return {"ok": res.get("ok", True), "action": action, **res}

    if low.startswith("overdub") or low.startswith("gravar sobre") or low.startswith("gravacao sobre") or low == "overdub":
        if getattr(parser.audio_engine, "is_recording", False):
            res = parser.audio_engine.stop_recording(
                project,
                getattr(parser.app_state, "whisper", None),
                as_layer=True,
            )
            return {"ok": res.get("ok", True), "action": "OVERDUB_RECORD_STOP", **res}
        _, line, _ = parser._resolve_context(project)
        target_line_id = line.id if line else project.selected_line_id
        res = parser.audio_engine.start_recording(
            project,
            line_id=target_line_id,
            is_overdub=True,
            monitor_existing=True,
            as_layer=True,
        )
        return {"ok": res.get("ok", True), "action": "OVERDUB_RECORD_START", **res}

    if low.startswith("camadas") or low.startswith("gerenciar camadas") or low == "takes":
        _, line, _ = parser._resolve_context(project)
        if not line:
            return {"ok": False, "spoken": "Nenhuma fala selecionada no roteiro."}
        trks = line.voice_tracks or []
        total = len(trks)
        mode_desc = "Camadas Simultâneas" if line.take_mode in ("SIMULTANEOUS", "LAYERS") else "Take Exclusivo"
        trk_descs = []
        for i, t in enumerate(trks):
            is_p = " (Principal)" if (t.is_primary or t.id == line.active_track_id) else ""
            st = "ativa" if t.enabled else "muda"
            g = (t.gain_db if t.gain_db is not None else t.volume) or 0.0
            trk_descs.append(f"Faixa {i+1}: {t.label}{is_p}, {st}, {g:.1f}dB")
        summary = "; ".join(trk_descs) if trk_descs else "Nenhuma faixa cadastrada"
        spoken = f"Fala de {line.speaker}: {total} faixa(s), modo {mode_desc}. {summary}. Pressione Shift+L para abrir o Gerenciador de Faixas."
        return {
            "ok": True,
            "action": "OPEN_VOICE_TRACKS",
            "spoken": spoken,
            "tracks": [t.model_dump() for t in trks],
            "line_id": line.id,
        }

    if low.startswith("excluir camada") or low.startswith("remover camada"):
        target_str = extract_after_prefix(cmd, ("excluir camada", "remover camada")) or ""
        _, line, _ = parser._resolve_context(project)
        if not line:
            return {"ok": False, "spoken": "Nenhuma fala selecionada no roteiro."}
        if len(line.voice_tracks) <= 1:
            return {"ok": False, "spoken": "Não é possível excluir a única faixa de voz da fala."}

        target_track = None
        if not target_str:
            for t in reversed(line.voice_tracks):
                if not t.is_primary and t.id != line.active_track_id:
                    target_track = t
                    break
            if not target_track:
                target_track = line.voice_tracks[-1]
        else:
            try:
                idx = int(target_str) - 1
                if 0 <= idx < len(line.voice_tracks):
                    target_track = line.voice_tracks[idx]
            except ValueError:
                norm_target = _normalize_text(target_str)
                for t in line.voice_tracks:
                    label_norm = _normalize_text(t.label or "")
                    name_norm = _normalize_text(t.voice_name or "")
                    if norm_target in label_norm or norm_target in name_norm:
                        target_track = t
                        break

        if not target_track:
            return {"ok": False, "spoken": f"Faixa '{target_str}' não encontrada na fala de {line.speaker}."}

        line.remove_voice_track(target_track.id)
        parser.audio_engine.invalidate_mix_cache()
        spoken = f"Faixa de voz {target_track.label} removida da fala de {line.speaker}."
        return {
            "ok": True,
            "action": "VOICE_TRACK_REMOVED",
            "track_id": target_track.id,
            "spoken": spoken,
        }

    return None
