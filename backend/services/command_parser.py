from __future__ import annotations

import re
import unicodedata
import uuid
from typing import TYPE_CHECKING, Any, Dict, Optional, Tuple

from backend.engine.audio_engine import AudioEngine
from backend.models.project import (
    AnchoredEvent,
    DialogueLine,
    PluginInstance,
    ProjectModel,
    Scene,
    SpatialPreset,
    StemLayer,
    VoiceCastMember,
    WordToken,
)
from backend.services.agent_telemetry import AgentTelemetryService
from backend.services.sfx_librarian import SfxLibrarianService

if TYPE_CHECKING:
    from backend.services.elevenlabs_service import ElevenLabsDialogueService


def _normalize_text(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(c for c in nfkd if not unicodedata.combining(c)).lower().strip()


_LAYER_ALIASES = {
    "vozes": StemLayer.VOICES,
    "voz": StemLayer.VOICES,
    "fala": StemLayer.VOICES,
    "dialogo": StemLayer.VOICES,
    "dialogos": StemLayer.VOICES,
    "voices": StemLayer.VOICES,
    "voice": StemLayer.VOICES,
    "sfx": StemLayer.SFX,
    "efeitos": StemLayer.SFX,
    "efeito": StemLayer.SFX,
    "efeitos sonoros": StemLayer.SFX,
    "foley": StemLayer.SFX,
    "ambiente": StemLayer.AMBIENCE,
    "amb": StemLayer.AMBIENCE,
    "ambiencia": StemLayer.AMBIENCE,
    "bg": StemLayer.AMBIENCE,
    "clima": StemLayer.AMBIENCE,
    "ambience": StemLayer.AMBIENCE,
    "musica": StemLayer.MUSIC,
    "trilha": StemLayer.MUSIC,
    "trilha sonora": StemLayer.MUSIC,
    "music": StemLayer.MUSIC,
}


def _parse_offset_and_entry_mode(text: str) -> Tuple[int, str, str]:
    """Extracts pre-roll/offset in ms and entry_mode ('RIPPLE' or 'OVERLAP') from a command string."""
    cleaned = text
    entry_mode = "RIPPLE"
    if re.search(r"\b(sobrepor|overlap)\b", cleaned):
        entry_mode = "OVERLAP"
    cleaned = re.sub(r"\b(sobrepor|overlap|ripple|abrir espaco)\b", "", cleaned)

    offset_ms = 0
    patterns = [
        (r"(-?\d+(?:\.\d+)?)\s*(ms|s|seg|segundos?)\s*antes\b", -1),
        (r"\bantes\s*(?:de\s*)?(-?\d+(?:\.\d+)?)\s*(ms|s|seg|segundos?)\b", -1),
        (r"(\d+(?:\.\d+)?)\s*(ms|s|seg|segundos?)\s*depois\b", 1),
        (r"([+-]\d+(?:\.\d+)?)\s*(ms|s|seg|segundos?)\b", 0),
    ]
    for pat, forced_sign in patterns:
        m = re.search(pat, cleaned)
        if m:
            raw_val = float(m.group(1))
            unit = m.group(2)
            mult = 1.0 if unit == "ms" else 1000.0
            if forced_sign == -1:
                offset_ms = -int(round(abs(raw_val) * mult))
            elif forced_sign == 1:
                offset_ms = int(round(abs(raw_val) * mult))
            else:
                offset_ms = int(round(raw_val * mult))
            cleaned = cleaned[:m.start()] + " " + cleaned[m.end():]
            break

    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return offset_ms, entry_mode, cleaned


def _extract_stem_and_query(text: str) -> Tuple[StemLayer, str]:
    cleaned = text.strip()
    if not cleaned:
        return StemLayer.VOICES, ""
    tokens = cleaned.split()
    if not tokens:
        return StemLayer.VOICES, ""

    # Check two-word aliases first (e.g. "efeitos sonoros", "trilha sonora")
    if len(tokens) >= 2:
        tok0 = _normalize_text(tokens[0]).strip('"\'“”‘’')
        tok1 = _normalize_text(tokens[1]).strip('"\'“”‘’')
        first_two = f"{tok0} {tok1}".strip()
        if first_two in _LAYER_ALIASES:
            rem = " ".join(tokens[2:]).strip()
            rem = rem.strip('"\'“”‘’')
            return _LAYER_ALIASES[first_two], rem

    # Check single-word aliases (e.g. "vozes", "sfx", "musica")
    tok0 = _normalize_text(tokens[0]).strip('"\'“”‘’')
    if tok0 in _LAYER_ALIASES:
        rem = " ".join(tokens[1:]).strip() if len(tokens) > 1 else ""
        rem = rem.strip('"\'“”‘’')
        return _LAYER_ALIASES[tok0], rem

    return StemLayer.VOICES, cleaned.strip('"\'“”‘’')


def _match_plugin_in_catalog(vst_host, query: str) -> Optional[Dict[str, Any]]:
    if not query:
        return None
    query_clean = query.strip().strip('"\'“”‘’')
    if not query_clean:
        return None
    catalog = vst_host.scan_available_plugins()
    norm_q = _normalize_text(query_clean).lower()

    # Pass 1: exact match on plugin_id or identifier stem (e.g. "gcomp", "reaeq", "clipfix")
    for item in catalog:
        pid = item["plugin_id"].lower()
        stem_id = pid.split(".", 1)[-1] if "." in pid else pid
        if norm_q in (pid, stem_id):
            return item

    # Pass 2: exact match on normalized name (or name starting with query)
    for item in catalog:
        pname = _normalize_text(item["name"]).lower()
        if norm_q == pname or pname.startswith(norm_q + " ") or pname.startswith(norm_q + "("):
            return item

    # Pass 3: substring in identifier stem (e.g. "reacomp" in "vst3.reacomp")
    for item in catalog:
        pid = item["plugin_id"].lower()
        stem_id = pid.split(".", 1)[-1] if "." in pid else pid
        if norm_q in stem_id:
            return item

    # Pass 4: substring in name or description
    for item in catalog:
        pname = _normalize_text(item["name"]).lower()
        pdesc = _normalize_text(item.get("description", "")).lower()
        if norm_q in pname or norm_q in pdesc:
            return item

    return None


class NaturalCommandParser:
    """
    Interpretador determinístico para a Paleta de Comandos ('/') em Modo de Foco.
    Permite ao usuário operar funções complexas digitando comandos curtos em português:
    - 'sfx <termo>' -> Busca no acervo FTS5 e ancora na palavra atual com Sync Point
    - 'cortar' ou 'cortar palavra' -> Corta a palavra atual com Zero-Crossing + Ripple
    - 'cortar -2s' -> Corta intervalo elástico na cauda da fala com Zero-Crossing + Ripple
    - 'cortar silencio' / 'atenuar respiracoes' -> Limpeza em lote
    - 'ambiente <termo> -20db cena atual' -> Configura trilha contínua de ambiência
    - 'musica <termo> ducking -14db' -> Configura trilha musical com ducking espectral
    - 'mover esquerda -> direita 3s' / 'mover direita -> esquerda' / 'posicionar caverna'
    - 'eq voz cortar 250hz 4db' -> Parametriza Equalizador Vocal native.vocal_clarity_eq
    - 'ducking -14db' -> Ajusta Auto-Ducking da música
    - 'normalizar -16 lufs' -> Ajusta alvo LUFS do projeto
    - 'gerar fala' / 'novo take' / 'saldo elevenlabs' / 'modo flash' / 'modo estudio'
    - 'telemetria ligar' / 'telemetria desligar' / 'marcar bug <nota>'
    - 'exportar wav' / 'exportar mp3' -> Renderiza a história completa no formato solicitado
    - 'ajuda' -> Lista exemplos de sintaxe da paleta
    """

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
        self.telemetry = telemetry
        self.elevenlabs = elevenlabs
        self.app_state = app_state

    def _resolve_context(
        self, project: ProjectModel
    ) -> Tuple[Optional[Scene], Optional[DialogueLine], Optional[WordToken]]:
        """
        Localiza deterministicamente a cena, fala e palavra ativas na timeline do projeto.
        """
        if project.selected_word_id:
            sc, ln, w = self.audio_engine.find_word_by_id(project, project.selected_word_id)
            if sc and ln:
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
        cmd = raw_command.strip().lstrip("/").strip()
        low = _normalize_text(cmd)

        if not low:
            return {"ok": False, "spoken": "Comando vazio. Digite 'ajuda' para ouvir exemplos."}

        # Ciclagem de emoção removida: a atuação agora é escrita como tags de instrução no texto da fala
        if low.startswith("emocao") or low.startswith("atuacao"):
            return {
                "ok": False,
                "action": "ELEVENLABS_EMOTION_REMOVED",
                "spoken": (
                    "A ciclagem de emoção foi removida. Escreva tags de instrução no texto da fala, "
                    "por exemplo [whispers] ou [sad], usando a tecla F."
                ),
            }

        # 0. Ajuda e Descoberta de Comandos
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

        # 0.1 Versão e Modo de Execução (/versao, /sobre)
        if low in ("versao", "version", "sobre", "about", "build"):
            from backend.version import get_version_info

            vinfo = get_version_info()
            spoken = (
                f"{vinfo['app_name']} versão {vinfo['version']} "
                f"({vinfo['runtime_mode_label']})."
            )
            return {
                "ok": True,
                "action": "APP_VERSION",
                "data": vinfo,
                "spoken": spoken,
            }

        # 1. Modo Debug (Caixa-Preta e Telemetria)
        if any(low.startswith(p) for p in ("debug", "modo debug", "telemetria")):
            if "desligar" in low or "desativar" in low or "off" in low:
                project.settings.agent_diagnostic_enabled = False
                status = self.telemetry.set_enabled(False, reason="Desativado via Paleta de Comandos (/)")
                return {
                    "ok": True,
                    "action": "TELEMETRY_OFF",
                    "data": status,
                    "spoken": "Modo Debug desativado.",
                }
            if "ligar" in low or "ativar" in low or "on" in low or low in ("debug", "modo debug"):
                project.settings.agent_diagnostic_enabled = True
                status = self.telemetry.set_enabled(True, reason="Ativado via Paleta de Comandos (/)")
                return {
                    "ok": True,
                    "action": "TELEMETRY_ON",
                    "data": status,
                    "spoken": "Modo Debug ativado. Gravando caixa-preta da sessão.",
                }

        if low.startswith("marcar bug") or low.startswith("bug "):
            note = cmd.split(" ", 2)[-1] if " " in cmd else "Comportamento inesperado relatado pelo usuário"
            evt = self.telemetry.flag_user_bug(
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

        # 1.5 Configuração da Pasta da Biblioteca de Áudio / SFX (/biblioteca, /pasta sfx, /indexar sfx)
        if any(
            low.startswith(pref)
            for pref in (
                "biblioteca",
                "pasta sfx",
                "pasta audio",
                "pasta de audio",
                "caminho audio",
                "caminho sfx",
                "indexar sfx",
                "reindexar sfx",
            )
        ):
            from pathlib import Path as _Path
            from backend.services.sfx_librarian import DEFAULT_USER_SFX_LIBRARY_PATH

            demo_dir = str(self.audio_engine.base_dir / "assets" / "sfx_library")
            if low in ("biblioteca", "pasta sfx", "pasta audio", "caminho audio", "caminho sfx"):
                stats = self.sfx_librarian.get_library_stats(project.settings.sfx_library_folders)
                return {
                    "ok": True,
                    "action": "SFX_LIBRARY_STATUS",
                    "data": stats,
                    "spoken": (
                        f"Pasta da biblioteca de áudio: '{stats['primary_folder']}' "
                        f"({stats['total_indexed']} arquivos indexados)."
                    ),
                }

            if low.startswith("indexar sfx") or low.startswith("reindexar sfx"):
                folders = list(project.settings.sfx_library_folders) or [demo_dir]
                idx_res = self.sfx_librarian.index_folders(folders, force_reindex=True)
                return {
                    "ok": True,
                    "action": "SFX_LIBRARY_REINDEXED",
                    "data": idx_res,
                    "spoken": (
                        f"Biblioteca de áudio reindexada: {idx_res['total_indexed']} arquivos "
                        f"em '{idx_res['primary_folder']}'."
                    ),
                }

            # Extrai o caminho informado pelo usuário preservando maiúsculas/minúsculas e espaços
            raw_arg = ""
            for prefix_candidate in (
                "pasta de audio",
                "pasta de áudio",
                "pasta audio",
                "pasta áudio",
                "pasta sfx",
                "caminho audio",
                "caminho áudio",
                "caminho sfx",
                "biblioteca",
            ):
                if cmd.lower().startswith(prefix_candidate):
                    raw_arg = cmd[len(prefix_candidate) :].strip().strip('"').strip("'")
                    break
            if not raw_arg and " " in cmd:
                raw_arg = cmd.split(" ", 1)[1].strip().strip('"').strip("'")

            if raw_arg.lower() in ("padrao", "padrão", "default", "reset"):
                raw_arg = (
                    DEFAULT_USER_SFX_LIBRARY_PATH
                    if _Path(DEFAULT_USER_SFX_LIBRARY_PATH).exists()
                    else demo_dir
                )

            cand_path = _Path(raw_arg)
            if not raw_arg or not cand_path.exists() or not cand_path.is_dir():
                return {
                    "ok": False,
                    "action": "SFX_LIBRARY_INVALID_PATH",
                    "spoken": f"Pasta da biblioteca de áudio não encontrada: '{raw_arg}'.",
                }

            if self.app_state is not None and hasattr(self.app_state, "push_undo"):
                self.app_state.push_undo("Alteração da pasta da biblioteca de áudio")

            new_folders = [str(cand_path)]
            if demo_dir not in new_folders:
                new_folders.append(demo_dir)
            project.settings.sfx_library_folders = new_folders
            is_temp = any(t in str(cand_path).lower() for t in ("pytest", "\\temp\\", "/tmp/"))
            if not is_temp:
                self.sfx_librarian.save_configured_folders(new_folders, primary_folder=str(cand_path))
            idx_res = self.sfx_librarian.index_folders(new_folders, force_reindex=False)
            return {
                "ok": True,
                "action": "SFX_LIBRARY_UPDATED",
                "data": idx_res,
                "spoken": (
                    f"Biblioteca de áudio definida para '{cand_path}'. "
                    f"{idx_res['total_indexed']} arquivos indexados."
                ),
            }

        # 1.8 Adição e Gestão de Plugins VST/Nativos nas Camadas (/plugin, /efeito, /plugins, /bypass)
        is_explicit_plugin = (
            low.startswith("plugin ")
            or low == "plugin"
            or low.startswith("vst ")
            or low == "vst"
            or low.startswith("adicionar plugin ")
            or low.startswith("inserir plugin ")
        )
        is_efeito = low.startswith("efeito ")

        # Se for /efeito, checa se coincide com um plugin do catálogo antes de tratar como SFX
        plugin_match_from_efeito = None
        if is_efeito:
            rest_efeito = cmd.split(" ", 1)[1].strip() if " " in cmd else ""
            target_layer_ef, query_ef = _extract_stem_and_query(rest_efeito)
            first_tok = _normalize_text(rest_efeito.split()[0]) if rest_efeito.split() else ""
            if first_tok in _LAYER_ALIASES and query_ef:
                p_cand = _match_plugin_in_catalog(self.audio_engine.vst_host, query_ef)
                if p_cand is not None:
                    plugin_match_from_efeito = (p_cand, target_layer_ef)
            else:
                p_direct = _match_plugin_in_catalog(self.audio_engine.vst_host, rest_efeito)
                if p_direct is not None:
                    plugin_match_from_efeito = (p_direct, StemLayer.VOICES)

        if is_explicit_plugin or (is_efeito and plugin_match_from_efeito is not None):
            if is_efeito:
                matched_plugin, target_layer = plugin_match_from_efeito
                plugin_query = rest_efeito
            else:
                sub = cmd
                for pfx in ("adicionar plugin ", "inserir plugin ", "plugin ", "vst "):
                    if _normalize_text(sub).startswith(_normalize_text(pfx)):
                        sub = sub[len(pfx):].strip()
                        break
                target_layer, plugin_query = _extract_stem_and_query(sub)
                if not plugin_query:
                    return {
                        "ok": False,
                        "spoken": "Especifique o plugin e opcionalmente a camada. Exemplo: /plugin vozes gband ou /plugin reaeq",
                    }
                matched_plugin = _match_plugin_in_catalog(self.audio_engine.vst_host, plugin_query)

            if not matched_plugin:
                return {
                    "ok": False,
                    "spoken": f"Nenhum plugin encontrado para '{plugin_query if not is_efeito else rest_efeito}'. Use '/plugins' para listar opções disponíveis.",
                }

            stem = project.stems.get(target_layer)
            if not stem:
                return {"ok": False, "spoken": f"Camada {target_layer.value} não encontrada."}

            inst = self.audio_engine.vst_host.create_plugin_instance(matched_plugin["plugin_id"])
            stem.fx_chain.append(inst)
            target_spk = None
            if target_layer == StemLayer.VOICES:
                _, line, _ = self._resolve_context(project)
                if line:
                    target_spk = line.last_generated_speaker or (line.speakers[0] if line.speakers else line.speaker)
                    target_spk = target_spk.strip().upper()
                    line.fx_explicitly_set = True
                    inst_line = PluginInstance.model_validate(inst.model_dump())
                    line.fx_chain.append(inst_line)
                    target_track = None
                    for t in line.voice_tracks:
                        if (t.speaker and t.speaker.strip().upper() == target_spk) or t.id == line.active_track_id:
                            target_track = t
                            break
                    if target_track is None and line.voice_tracks:
                        target_track = line.voice_tracks[0]
                    if target_track:
                        target_track.fx_explicitly_set = True
                        target_track.fx_chain.append(PluginInstance.model_validate(inst.model_dump()))
                    cast = project.voice_cast.get(target_spk)
                    if not cast:
                        found_k = next((k for k in project.voice_cast if k.upper() == target_spk), None)
                        if found_k:
                            cast = project.voice_cast[found_k]
                        else:
                            cast = VoiceCastMember(speaker=target_spk, voice_id="eleven-voice-1", voice_name="Adam")
                            project.voice_cast[target_spk] = cast
                    if cast:
                        cast.fx_chain.append(PluginInstance.model_validate(inst.model_dump()))

            self.audio_engine.invalidate_mix_cache()
            if self.app_state is not None:
                self.app_state.auto_save()

            if target_spk:
                spoken = f"Plugin '{inst.name}' adicionado aos efeitos do personagem {target_spk} com Auto-Gain Match ativo."
            else:
                spoken = f"Plugin '{inst.name}' adicionado à camada {stem.name} com Auto-Gain Match ativo."
            return {
                "ok": True,
                "action": "PLUGIN_ADDED",
                "layer": target_layer.value,
                "plugin": inst.model_dump(),
                "spoken": spoken,
                "project": project.model_dump(),
            }

        # Listagem de Plugins ativos na camada ou no projeto
        if low in ("plugins", "listar plugins", "ver plugins") or low.startswith("plugins ") or low.startswith("listar plugins "):
            rest_list = cmd.split(" ", 1)[1].strip() if " " in cmd else ""
            if rest_list:
                target_layer, _ = _extract_stem_and_query(rest_list)
                stem = project.stems.get(target_layer)
                count = len(stem.fx_chain) if stem else 0
                names = ", ".join(p.name for p in stem.fx_chain) if stem and stem.fx_chain else "nenhum plugin"
                spoken = f"Camada {stem.name if stem else target_layer.value} possui {count} plugins: {names}."
            else:
                lines = []
                for lyr in (StemLayer.VOICES, StemLayer.SFX, StemLayer.AMBIENCE, StemLayer.MUSIC):
                    st = project.stems.get(lyr)
                    if st and st.fx_chain:
                        lines.append(f"{st.name}: {', '.join(p.name for p in st.fx_chain)}")
                spoken = f"Plugins ativos nas camadas: {'; '.join(lines)}." if lines else "Nenhum plugin inserido nas camadas de áudio."
            return {"ok": True, "action": "PLUGINS_LISTED", "spoken": spoken, "project": project.model_dump()}

        # Alternar Bypass de Plugin via comando (/bypass [camada] [nome] ou /plugin bypass [camada])
        if low.startswith("bypass ") or low == "bypass" or low.startswith("plugin bypass"):
            parts = cmd.split()
            sub = parts[1:] if not low.startswith("plugin bypass") else parts[2:]
            sub_text = " ".join(sub)
            target_layer, p_target = _extract_stem_and_query(sub_text)
            stem = project.stems.get(target_layer)
            if not stem or not stem.fx_chain:
                return {"ok": False, "spoken": f"Nenhum plugin na camada {stem.name if stem else target_layer.value} para alternar bypass."}
            target_inst = None
            if p_target:
                norm_pt = _normalize_text(p_target)
                for inst in stem.fx_chain:
                    if norm_pt in _normalize_text(inst.name) or norm_pt in inst.plugin_id.lower():
                        target_inst = inst
                        break
            if not target_inst:
                target_inst = stem.fx_chain[0]
            target_inst.bypassed = not target_inst.bypassed
            self.audio_engine.invalidate_mix_cache()
            if self.app_state is not None:
                self.app_state.auto_save()
            st_str = "BYPASS (desligado)" if target_inst.bypassed else "ATIVO (ligado)"
            spoken = f"Plugin '{target_inst.name}' em {stem.name}: {st_str} (Auto-Gain Match compensando {target_inst.compensation_gain_db} dB)."
            return {
                "ok": True,
                "action": "PLUGIN_BYPASSED",
                "layer": target_layer.value,
                "instance_id": target_inst.instance_id,
                "bypassed": target_inst.bypassed,
                "spoken": spoken,
                "project": project.model_dump(),
            }

        # Remover Plugin de uma camada (/remover plugin <camada> [nome])
        if low.startswith("remover plugin ") or low.startswith("deletar plugin "):
            rest_rem = cmd.split("plugin", 1)[1].strip()
            target_layer, p_target = _extract_stem_and_query(rest_rem)
            stem = project.stems.get(target_layer)
            if not stem or not stem.fx_chain:
                return {"ok": False, "spoken": f"Nenhum plugin na camada {stem.name if stem else target_layer.value} para remover."}
            target_idx = -1
            if p_target:
                norm_pt = _normalize_text(p_target)
                for idx, inst in enumerate(stem.fx_chain):
                    if norm_pt in _normalize_text(inst.name) or norm_pt in inst.plugin_id.lower():
                        target_idx = idx
                        break
            if target_idx == -1:
                target_idx = len(stem.fx_chain) - 1
            removed = stem.fx_chain.pop(target_idx)
            self.audio_engine.invalidate_mix_cache()
            if self.app_state is not None:
                self.app_state.auto_save()
            spoken = f"Plugin '{removed.name}' removido da camada {stem.name}."
            return {
                "ok": True,
                "action": "PLUGIN_REMOVED",
                "layer": target_layer.value,
                "instance_id": removed.instance_id,
                "spoken": spoken,
                "project": project.model_dump(),
            }

        # 2. Inserção rápida de Efeito Sonoro ancorado na palavra atual
        if low.startswith("sfx ") or low.startswith("efeito "):
            raw_query = cmd.split(" ", 1)[1].strip() if " " in cmd else ""
            offset_ms, entry_mode, query = _parse_offset_and_entry_mode(_normalize_text(raw_query))
            if not query:
                query = raw_query
            results = self.sfx_librarian.search(query, limit=1)
            if not results:
                return {"ok": False, "spoken": f"Nenhum efeito sonoro encontrado para '{query}'."}
            best = results[0]
            evt = self.audio_engine.anchor_sfx_to_word(
                project,
                best,
                project.selected_word_id,
                offset_ms=offset_ms,
                entry_mode=entry_mode,
            )
            _, _, word = self.audio_engine.find_word_by_id(project, evt.anchor_word_id or project.selected_word_id)
            w_txt = word.text if word else "ponto atual"
            if offset_ms < 0:
                sec = abs(offset_ms) / 1000.0
                mode_lbl = (
                    f"abrindo {sec:.1f}s de espaço com Ripple"
                    if evt.pushed_ripple_ms > 0
                    else "sobrepondo na fala anterior"
                )
                spoken = f"Efeito '{best['name']}' ancorado {sec:.1f}s antes da palavra '{w_txt}' ({mode_lbl})."
            elif offset_ms > 0:
                sec = offset_ms / 1000.0
                spoken = f"Efeito '{best['name']}' ancorado {sec:.1f}s após a palavra '{w_txt}'."
            else:
                spoken = (
                    f"Efeito '{best['name']}' ancorado na palavra '{w_txt}' "
                    f"com impacto sincronizado em {best['sync_point_ms']} milissegundos."
                )
            return {
                "ok": True,
                "action": "SFX_ANCHORED",
                "event": evt.model_dump(),
                "offset_ms": offset_ms,
                "entry_mode": entry_mode,
                "spoken": spoken,
            }

        # 2.5 Limpeza em Lote (Atenuar Respirações / Encurtar Pausas / Cortar Silêncio)
        if "atenuar respira" in low or "limpar respira" in low or "remover respira" in low:
            match = re.search(r"(-?\d+(?:\.\d+)?)\s*db", low)
            att = float(match.group(1)) if match else -12.0
            if att > 0:
                att = -att
            res = self.audio_engine.batch_cleanup(project, action="attenuate_breaths", attenuation_db=att)
            return {"ok": res["ok"], "action": "BATCH_CLEANUP", "spoken": res["spoken"], "project": project.model_dump()}

        if "cortar silenc" in low or "encurtar pausa" in low or "cortar pausa" in low:
            match = re.search(r"(\d+(?:\.\d+)?)\s*(?:s|seg|ms)", low)
            dur_ms = float(match.group(1)) * 1000.0 if match and "ms" not in match.group(0) else 400.0
            res = self.audio_engine.batch_cleanup(project, action="shorten_pauses", max_pause_ms=dur_ms)
            return {"ok": res["ok"], "action": "BATCH_CLEANUP", "spoken": res["spoken"], "project": project.model_dump()}

        # 3. Ambiência Contínua de Cena (Desacoplada da pintura espacial de voz)
        if any(low.startswith(p) for p in ("ambiente", "bg ", "clima ")):
            match_db = re.search(r"(-?\d+(?:\.\d+)?)\s*db", low)
            gain_db = float(match_db.group(1)) if match_db else -20.0
            if gain_db > 0:
                gain_db = -gain_db

            clean_q = low
            clean_q = re.sub(r"^(ambiente|bg|clima)\s*", "", clean_q)
            clean_q = re.sub(r"(-?\d+(?:\.\d+)?)\s*db", "", clean_q)
            clean_q = re.sub(r"cena\s*(atual|\d+)?", "", clean_q)
            offset_ms, entry_mode, clean_q = _parse_offset_and_entry_mode(clean_q)
            clean_q = clean_q.strip()
            if not clean_q:
                clean_q = "chuva"

            results = self.sfx_librarian.search(clean_q, limit=1)
            if not results:
                results = self.sfx_librarian.search("ambiente", limit=1)

            scene, line, word = self._resolve_context(project)
            if not scene:
                return {"ok": False, "spoken": "Nenhuma cena ativa para aplicar ambiência."}

            if not results:
                return {"ok": False, "spoken": f"Nenhuma ambiência encontrada para '{clean_q}'."}

            best = results[0]
            if offset_ms != 0:
                target_wid = word.id if word else (line.words[0].id if line and line.words else project.selected_word_id)
                evt = self.audio_engine.anchor_sfx_to_word(
                    project,
                    best,
                    target_wid,
                    layer=StemLayer.AMBIENCE,
                    gain_db=gain_db,
                    offset_ms=offset_ms,
                    entry_mode=entry_mode,
                    loop_scene=True,
                )
                if StemLayer.AMBIENCE in project.stems:
                    project.stems[StemLayer.AMBIENCE].gain_db = gain_db
                _, _, anchored_w = self.audio_engine.find_word_by_id(project, evt.anchor_word_id)
                w_txt = anchored_w.text if anchored_w else "início da fala"
                sec = abs(offset_ms) / 1000.0
                if offset_ms < 0:
                    mode_lbl = (
                        f"abrindo {sec:.1f}s de espaço com Ripple"
                        if evt.pushed_ripple_ms > 0
                        else "sobrepondo na fala anterior"
                    )
                    spoken = (
                        f"Ambiência '{best['name']}' ({gain_db:.1f} dB) ancorada {sec:.1f}s antes de '{w_txt}' "
                        f"({mode_lbl}) em loop na {scene.title}."
                    )
                else:
                    spoken = f"Ambiência '{best['name']}' ({gain_db:.1f} dB) ancorada {sec:.1f}s após '{w_txt}' em loop na {scene.title}."
                return {
                    "ok": True,
                    "action": "AMBIENCE_SET",
                    "event": evt.model_dump(),
                    "gain_db": gain_db,
                    "offset_ms": offset_ms,
                    "entry_mode": entry_mode,
                    "spoken": spoken,
                    "project": project.model_dump(),
                }

            evt = AnchoredEvent(
                id=f"evt-{uuid.uuid4().hex[:6]}",
                name=best["name"],
                layer=StemLayer.AMBIENCE,
                asset_path=best["file_path"],
                scene_id=scene.id,
                duration_ms=best.get("duration_ms", 5000),
                sync_point_ms=best.get("sync_point_ms", 0),
                gain_db=gain_db,
                loop_scene=True,
                fade_in_ms=400,
                fade_out_ms=800,
            )
            scene.scene_events.append(evt)
            if StemLayer.AMBIENCE in project.stems:
                project.stems[StemLayer.AMBIENCE].gain_db = gain_db

            self.audio_engine.invalidate_mix_cache()

            return {
                "ok": True,
                "action": "AMBIENCE_SET",
                "event": evt.model_dump(),
                "gain_db": gain_db,
                "spoken": f"Ambiência contínua '{best['name']}' ({gain_db:.1f} dB) configurada na {scene.title} com crossfade automático.",
                "project": project.model_dump(),
            }

        # 3.5 Música / Trilha com Auto-Ducking
        if low.startswith("musica") or low.startswith("trilha"):
            match_db = re.search(r"(-?\d+(?:\.\d+)?)\s*db", low)
            val = float(match_db.group(1)) if match_db else -14.0
            if val > 0:
                val = -val

            clean_q = low
            clean_q = re.sub(r"^(musica|trilha)\s*", "", clean_q)
            clean_q = re.sub(r"(auto-ducking|ducking)", "", clean_q)
            clean_q = re.sub(r"(-?\d+(?:\.\d+)?)\s*db", "", clean_q)
            offset_ms, entry_mode, clean_q = _parse_offset_and_entry_mode(clean_q)
            clean_q = clean_q.strip()
            if not clean_q:
                clean_q = "suspense"

            results = self.sfx_librarian.search(clean_q, limit=1)
            if not results:
                results = self.sfx_librarian.search("musica", limit=1)

            scene, line, word = self._resolve_context(project)
            scene_title = scene.title if scene else "cena atual"

            if offset_ms != 0 and results and scene:
                best = results[0]
                target_wid = word.id if word else (line.words[0].id if line and line.words else project.selected_word_id)
                evt = self.audio_engine.anchor_sfx_to_word(
                    project,
                    best,
                    target_wid,
                    layer=StemLayer.MUSIC,
                    gain_db=0.0,
                    offset_ms=offset_ms,
                    entry_mode=entry_mode,
                    loop_scene=True,
                )
                if StemLayer.MUSIC in project.stems:
                    project.stems[StemLayer.MUSIC].ducking.reduction_db = val
                    project.stems[StemLayer.MUSIC].ducking.enabled = True
                _, _, anchored_w = self.audio_engine.find_word_by_id(project, evt.anchor_word_id)
                w_txt = anchored_w.text if anchored_w else "início da fala"
                sec = abs(offset_ms) / 1000.0
                if offset_ms < 0:
                    mode_lbl = (
                        f"abrindo {sec:.1f}s de espaço com Ripple"
                        if evt.pushed_ripple_ms > 0
                        else "sobrepondo na fala anterior"
                    )
                    spoken = (
                        f"Música '{best['name']}' ancorada {sec:.1f}s antes de '{w_txt}' "
                        f"({mode_lbl}) com Auto-Ducking espectral em {val:.1f} dB."
                    )
                else:
                    spoken = (
                        f"Música '{best['name']}' ancorada {sec:.1f}s após '{w_txt}' "
                        f"com Auto-Ducking espectral em {val:.1f} dB."
                    )
                return {
                    "ok": True,
                    "action": "MUSIC_SET",
                    "event": evt.model_dump(),
                    "ducking_db": val,
                    "offset_ms": offset_ms,
                    "entry_mode": entry_mode,
                    "spoken": spoken,
                    "project": project.model_dump(),
                }

            evt_data = None
            if results and scene:
                best = results[0]
                evt = AnchoredEvent(
                    id=f"evt-{uuid.uuid4().hex[:6]}",
                    name=best["name"],
                    layer=StemLayer.MUSIC,
                    asset_path=best["file_path"],
                    scene_id=scene.id,
                    duration_ms=best.get("duration_ms", 10000),
                    sync_point_ms=best.get("sync_point_ms", 0),
                    gain_db=0.0,
                    loop_scene=True,
                    fade_in_ms=500,
                    fade_out_ms=800,
                )
                scene.scene_events.append(evt)
                evt_data = evt.model_dump()

            if StemLayer.MUSIC in project.stems:
                project.stems[StemLayer.MUSIC].ducking.reduction_db = val
                project.stems[StemLayer.MUSIC].ducking.enabled = True

            self.audio_engine.invalidate_mix_cache()

            music_name = results[0]["name"] if results else "Música"
            return {
                "ok": True,
                "action": "MUSIC_SET",
                "event": evt_data,
                "ducking_db": val,
                "spoken": f"Música '{music_name}' configurada na {scene_title} com Auto-Ducking espectral em {val:.1f} dB.",
                "project": project.model_dump(),
            }

        # 3.8 Corte com Ripple (Palavra, Seleção ou Tempo Relativo)
        if low.startswith("cortar") or low.startswith("deletar") or low == "apagar":
            match_dur = re.search(r"(-?\d+(?:\.\d+)?)\s*(s|seg|ms)", low)
            if match_dur:
                val = abs(float(match_dur.group(1)))
                unit = match_dur.group(2)
                dur_ms = val if unit == "ms" else val * 1000.0
                _, line, _ = self._resolve_context(project)
                if line:
                    project.selection_start_ms = max(line.start_ms, int(line.end_ms - dur_ms))
                    project.selection_end_ms = line.end_ms
            res = self.audio_engine.delete_word_or_selection_with_ripple(project)
            return {"ok": res["ok"], "action": "RIPPLE_CUT", "spoken": res["spoken"]}

        # 3.9 Equalização Paramétrica / Vocal Clarity EQ
        if low.startswith("eq ") or low.startswith("equalizador ") or "eq voz" in low or "equalizador voz" in low:
            target_layer = StemLayer.VOICES
            if "sfx" in low or "efeito" in low:
                target_layer = StemLayer.SFX
            elif "musica" in low or "trilha" in low:
                target_layer = StemLayer.MUSIC
            elif "ambiente" in low or "bg" in low:
                target_layer = StemLayer.AMBIENCE

            is_cut = any(k in low for k in ("cortar", "cut", "reduzir", "atenuar"))
            match_freq = re.search(r"(\d+(?:\.\d+)?)\s*(hz|khz)", low)
            freq_val = float(match_freq.group(1)) if match_freq else 250.0
            unit = match_freq.group(2) if match_freq else "hz"
            freq_hz = freq_val * 1000.0 if unit == "khz" else freq_val

            match_db = re.search(r"(-?\d+(?:\.\d+)?)\s*db", low)
            gain_val = abs(float(match_db.group(1))) if match_db else 4.0
            gain_db = -gain_val if is_cut else gain_val

            stem = project.stems.get(target_layer)
            if stem is None:
                return {"ok": False, "spoken": f"Camada {target_layer.value} indisponível."}

            plugin = next((p for p in stem.fx_chain if p.plugin_id == "native.vocal_clarity_eq"), None)
            if not plugin:
                plugin = self.audio_engine.vst_host.create_plugin_instance("native.vocal_clarity_eq")
                stem.fx_chain.append(plugin)

            target_param = None
            if freq_hz >= 2000:
                target_param = next((p for p in plugin.parameters if p.id == "presence_boost_db"), None)
            elif freq_hz <= 120 and not match_db:
                target_param = next((p for p in plugin.parameters if p.id == "low_cut_hz"), None)
            else:
                target_param = next((p for p in plugin.parameters if p.id == "mud_cut_db"), None)

            if target_param:
                if target_param.id == "low_cut_hz":
                    target_param.value = max(target_param.min_value, min(target_param.max_value, freq_hz))
                else:
                    target_param.value = max(target_param.min_value, min(target_param.max_value, gain_db))

            self.audio_engine.invalidate_mix_cache()
            layer_name = "Vozes" if target_layer == StemLayer.VOICES else target_layer.value
            op_label = "corte" if gain_db < 0 else "reforço"
            spoken = (
                f"EQ na camada {layer_name}: {op_label} de {abs(gain_db):.0f} dB em {int(freq_hz)} Hz "
                f"aplicado no Equalizador Vocal com Auto-Gain Match."
            )
            return {
                "ok": True,
                "action": "EQ_UPDATED",
                "layer": target_layer.value,
                "plugin_id": plugin.plugin_id,
                "freq_hz": freq_hz,
                "gain_db": gain_db,
                "spoken": spoken,
                "project": project.model_dump(),
            }

        # 4. Pintura Acústica / Espacialização
        if any(low.startswith(p) for p in ("mover", "posicionar", "espacializar")):
            preset = SpatialPreset.CENTER_CLOSE
            match_dur = re.search(r"(\d+(?:\.\d+)?)\s*(?:s|seg)", low)
            dur_sec = float(match_dur.group(1)) if match_dur else None

            if "esquerda" in low and "direita" in low:
                pos_esq = low.find("esquerda")
                pos_dir = low.find("direita")
                preset = SpatialPreset.MOVE_LEFT_TO_RIGHT if pos_esq < pos_dir else SpatialPreset.MOVE_RIGHT_TO_LEFT
            elif "fora" in low or "abafado" in low or "porta" in low:
                preset = SpatialPreset.OUTSIDE_ROOM
            elif "caverna" in low:
                preset = SpatialPreset.CAVE_ECHO
            elif "telefone" in low or "radio" in low:
                preset = SpatialPreset.PHONE_RADIO
            elif "esquerda" in low and "longe" in low:
                preset = SpatialPreset.LEFT_FAR
            elif "direita" in low and "longe" in low:
                preset = SpatialPreset.RIGHT_FAR
            elif "esquerda" in low:
                preset = SpatialPreset.LEFT_CLOSE
            elif "direita" in low:
                preset = SpatialPreset.RIGHT_CLOSE

            _, line, _ = self._resolve_context(project)
            if line:
                line.spatial_preset = preset
                line.spatial_explicitly_set = True
                target_spk = line.last_generated_speaker or (line.speakers[0] if line.speakers else line.speaker)
                target_spk = target_spk.strip().upper()
                target_track = None
                for t in line.voice_tracks:
                    if (t.speaker and t.speaker.strip().upper() == target_spk) or t.id == line.active_track_id:
                        target_track = t
                        break
                if target_track is None and line.voice_tracks:
                    target_track = line.voice_tracks[0]
                if target_track:
                    target_track.spatial_preset = preset.value if hasattr(preset, "value") else str(preset)
                    target_track.spatial_explicitly_set = True

                cast = project.voice_cast.get(target_spk)
                if not cast:
                    found_k = next((k for k in project.voice_cast if k.upper() == target_spk), None)
                    if found_k:
                        cast = project.voice_cast[found_k]
                    else:
                        cast = VoiceCastMember(speaker=target_spk, voice_id="eleven-voice-1", voice_name="Adam")
                        project.voice_cast[target_spk] = cast
                if cast:
                    cast.spatial_preset = preset

                desc = self.audio_engine.painter.PRESET_DESCRIPTIONS[preset]
                spoken_dur = f" ({dur_sec:.0f}s)" if dur_sec is not None else ""
                self.audio_engine.invalidate_mix_cache()
                if self.app_state is not None:
                    self.app_state.auto_save()
                return {
                    "ok": True,
                    "action": "SPATIAL_PRESET_APPLIED",
                    "preset": preset.value,
                    "duration_s": dur_sec,
                    "spoken": f"Pintura Acústica do personagem {target_spk}: {desc}{spoken_dur}.",
                }
            return {"ok": False, "spoken": "Nenhuma fala encontrada para aplicar pintura acústica."}

        # 5. Auto-Ducking
        if "ducking" in low:
            match = re.search(r"(-?\d+(?:\.\d+)?)\s*db", low)
            val = float(match.group(1)) if match else -12.0
            if val > 0:
                val = -val
            project.stems[StemLayer.MUSIC].ducking.reduction_db = val
            project.stems[StemLayer.MUSIC].ducking.enabled = True
            self.audio_engine.invalidate_mix_cache()
            return {
                "ok": True,
                "action": "DUCKING_UPDATED",
                "spoken": f"Auto-Ducking espectral da Música ajustado para {val} dB durante as falas.",
            }

        # 6. Normalização LUFS
        if "normalizar" in low or "lufs" in low:
            match = re.search(r"(-?\d+(?:\.\d+)?)", low)
            target = float(match.group(1)) if match else -16.0
            if target > 0:
                target = -target
            project.target_lufs = target
            self.audio_engine.invalidate_mix_cache()
            return {
                "ok": True,
                "action": "NORMALIZE_LUFS",
                "spoken": f"Alvo de sonoridade do projeto normalizado para {target} LUFS com proteção True Peak.",
            }

        # 7. Exportação
        if low.startswith("exportar") or low.startswith("renderizar"):
            ext = "mp3" if "mp3" in low else "wav"
            filename = f"historia_masterizada.{ext}"
            try:
                _, _, report = self.audio_engine.render_full_mix(project, export_filename=filename)
            except Exception:
                ext = "wav"
                filename = "historia_masterizada.wav"
                _, _, report = self.audio_engine.render_full_mix(project, export_filename=filename)
            return {
                "ok": True,
                "action": "EXPORTED",
                "format": ext,
                "report": report,
                "spoken": f"História exportada com sucesso em {report.get('exported_path')}. {report.get('status_spoken', '')}".strip(),
            }

        # 8. ElevenLabs (Síntese, Novo Take, Saldo, Modo Flash/Estúdio, Vozes e Emoção)
        if self.elevenlabs is not None:
            if any(k in low for k in ("saldo", "credito", "quota", "elevenlabs status")):
                res = self.elevenlabs.get_subscription_and_cost_status(project, active_panel="COMMAND_PALETTE")
                return {"ok": True, "action": "ELEVENLABS_QUOTA", **res}

            if low.startswith("personagem ") or low.startswith("locutor ") or low.startswith("renomear personagem "):
                new_spk = ""
                for pfx in ("renomear personagem ", "personagem ", "locutor "):
                    if low.startswith(pfx):
                        new_spk = cmd[len(pfx):].strip()
                        break
                _, line, _ = self._resolve_context(project)
                if not line:
                    return {"ok": False, "spoken": "Nenhuma fala selecionada no roteiro."}
                if not new_spk:
                    return {"ok": False, "spoken": "Especifique o novo nome do personagem. Exemplo: /personagem DETETIVE."}
                res = self.elevenlabs.update_line_text(
                    project,
                    line_id=line.id,
                    speaker=new_spk,
                    active_panel="COMMAND_PALETTE",
                )
                return {"ok": res.get("ok", True), "action": "SPEAKER_RENAMED", **res}

            if "modo flash" in low or "modo rascunho" in low:
                res = self.elevenlabs.toggle_quality_mode(project, target_mode="DRAFT_FLASH", active_panel="COMMAND_PALETTE")
                return {"ok": True, "action": "ELEVENLABS_MODE", **res}

            if "modo estudio" in low or "modo v3" in low:
                res = self.elevenlabs.toggle_quality_mode(project, target_mode="STUDIO_V3", active_panel="COMMAND_PALETTE")
                return {"ok": True, "action": "ELEVENLABS_MODE", **res}

            if low.startswith("nova camada") or low.startswith("adicionar camada"):
                q = ""
                if low.startswith("nova camada"):
                    q = cmd[len("nova camada"):].strip()
                elif low.startswith("adicionar camada"):
                    q = cmd[len("adicionar camada"):].strip()

                _, line, _ = self._resolve_context(project)
                if not line:
                    return {"ok": False, "spoken": "Nenhuma fala selecionada no roteiro."}

                if not q:
                    return {"ok": False, "spoken": "Especifique o nome da voz para a nova camada. Exemplo: /nova camada Rachel."}

                res = self.elevenlabs.search_voice_catalog(project, query=q, active_panel="COMMAND_PALETTE")
                items = res.get("items", [])
                if not items:
                    return {"ok": False, "spoken": f"Nenhuma voz encontrada para '{q}'."}

                best = items[0]
                voice_id = best.get("voice_id")
                voice_name = best.get("voice_name") or best.get("name") or q
                append_res = self.elevenlabs.append_voice_layer(
                    project,
                    line_id=line.id,
                    voice_id=voice_id,
                    voice_name=voice_name,
                    active_panel="COMMAND_PALETTE",
                )
                return {"ok": append_res.get("ok", True), "action": "VOICE_LAYER_ADDED", **append_res}

            if any(k in low for k in ("novo take", "gerar novo take", "forcar take", "outro take")) or any(low.startswith(k) for k in ("gerar fala", "sintetizar", "gravar fala")):
                force_new = any(k in low for k in ("novo take", "forcar", "outro take"))
                _, line, _ = self._resolve_context(project)
                target_line_id = line.id if line else project.selected_line_id
                res = self.elevenlabs.generate_dialogue_line(
                    project,
                    line_id=target_line_id,
                    force_new_take=force_new,
                    active_panel="COMMAND_PALETTE",
                )
                action = "VOICE_TAKE_GENERATED" if force_new else "ELEVENLABS_GENERATE"
                return {"ok": res.get("ok", True), "action": action, **res}

            if low.startswith("overdub") or low.startswith("gravar sobre") or low.startswith("gravacao sobre") or low == "overdub":
                if getattr(self.audio_engine, "is_recording", False):
                    res = self.audio_engine.stop_recording(
                        project,
                        getattr(self.app_state, "whisper", None),
                        as_layer=True,
                    )
                    return {"ok": res.get("ok", True), "action": "OVERDUB_RECORD_STOP", **res}
                else:
                    _, line, _ = self._resolve_context(project)
                    target_line_id = line.id if line else project.selected_line_id
                    res = self.audio_engine.start_recording(
                        project,
                        line_id=target_line_id,
                        is_overdub=True,
                        monitor_existing=True,
                        as_layer=True,
                    )
                    return {"ok": res.get("ok", True), "action": "OVERDUB_RECORD_START", **res}

            if low.startswith("camadas") or low.startswith("gerenciar camadas") or low == "takes":
                _, line, _ = self._resolve_context(project)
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
                spoken = f"Fala de {line.speaker}: {total} faixa(s), modo {mode_desc}. {summary}. Pressione Shift+L ou Alt+T para abrir o Gerenciador de Faixas."
                return {
                    "ok": True,
                    "action": "OPEN_VOICE_TRACKS",
                    "spoken": spoken,
                    "tracks": [t.model_dump() for t in trks],
                    "line_id": line.id,
                }

            if low.startswith("excluir camada") or low.startswith("remover camada"):
                target_str = ""
                if low.startswith("excluir camada"):
                    target_str = cmd[len("excluir camada"):].strip()
                elif low.startswith("remover camada"):
                    target_str = cmd[len("remover camada"):].strip()

                _, line, _ = self._resolve_context(project)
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
                self.audio_engine.invalidate_mix_cache()
                spoken = f"Faixa de voz {target_track.label} removida da fala de {line.speaker}."
                return {
                    "ok": True,
                    "action": "VOICE_TRACK_REMOVED",
                    "track_id": target_track.id,
                    "spoken": spoken,
                }

            # Voice Design via prompt natural (/criar voz <prompt>, /gerar voz <prompt>, /desenhar voz <prompt>)
            if low.startswith(("criar voz", "gerar voz", "desenhar voz", "nova voz via prompt", "voice design")):
                matched = next(p for p in ("criar voz", "gerar voz", "desenhar voz", "nova voz via prompt", "voice design") if low.startswith(p))
                prompt = cmd[len(matched):].strip()
                if not prompt:
                    return {
                        "ok": False,
                        "action": "VOICE_DESIGN_HELP",
                        "spoken": "Para criar uma voz por prompt, digite: /criar voz <descrição da voz>.",
                    }
                res = self.elevenlabs.generate_voice_design_previews(project, prompt=prompt, active_panel="COMMAND_PALETTE")
                return {
                    "ok": res.get("ok", True),
                    "action": "VOICE_DESIGN_GENERATED",
                    **res,
                }

            # Busca na Biblioteca Pública da Comunidade (/comunidade <termo>, /vozes comunidade <termo>, etc.)
            if low.startswith(("comunidade", "vozes comunidade", "buscar comunidade", "shared voices", "biblioteca vozes")):
                matched = next(p for p in ("vozes comunidade", "buscar comunidade", "biblioteca vozes", "shared voices", "comunidade") if low.startswith(p))
                term = cmd[len(matched):].strip()
                res = self.elevenlabs.search_community_voices(project, search=term, active_panel="COMMAND_PALETTE")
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

            # Adicionar voz comunitária à conta (/adicionar voz comunidade <termo>, /adicionar voz <termo>)
            if low.startswith(("adicionar voz comunidade", "adicionar voz da comunidade", "adicionar voz")):
                matched = next(p for p in ("adicionar voz da comunidade", "adicionar voz comunidade", "adicionar voz") if low.startswith(p))
                term = cmd[len(matched):].strip()
                if not term:
                    return {
                        "ok": False,
                        "spoken": "Especifique o nome ou termo da voz da comunidade para adicionar: /adicionar voz comunidade <nome>.",
                    }
                search_res = self.elevenlabs.search_community_voices(project, search=term, active_panel="COMMAND_PALETTE")
                items = search_res.get("items", [])
                if not items:
                    return {
                        "ok": False,
                        "spoken": f"Nenhuma voz encontrada na comunidade para '{term}'.",
                    }
                selected_voice = items[0]
                _, line, _ = self.audio_engine.find_word_by_id(project, project.selected_word_id)
                spk = line.speaker if line else "NARRADOR"
                add_res = self.elevenlabs.add_community_voice_to_account(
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

            # Busca no catálogo local da conta (/buscar vozes <termo>, /procurar vozes <termo>) sem trocar voz imediatamente
            if low.startswith(("buscar vozes", "buscar voz", "procurar voz", "procurar vozes")):
                matched = next(p for p in ("buscar vozes", "buscar voz", "procurar vozes", "procurar voz") if low.startswith(p))
                term = cmd[len(matched):].strip()
                res = self.elevenlabs.search_voice_catalog(project, query=term, active_panel="COMMAND_PALETTE")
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
                parts = cmd.split(" ", 1)
                q = parts[1].strip() if len(parts) > 1 and not low.startswith("trocar voz") else ""
                if q:
                    res = self.elevenlabs.search_voice_catalog(project, query=q, active_panel="COMMAND_PALETTE")
                    if res["items"]:
                        first = res["items"][0]
                        _, line, _ = self.audio_engine.find_word_by_id(project, project.selected_word_id)
                        spk = line.speaker if line else "NARRADOR"
                        cast_res = self.elevenlabs.cycle_speaker_voice(
                            project, spk, target_voice_id=first["voice_id"], active_panel="COMMAND_PALETTE"
                        )
                        return {"ok": True, "action": "ELEVENLABS_CAST", **cast_res}
                    return {"ok": False, "spoken": f"Nenhuma voz encontrada para '{q}'."}
                _, line, _ = self.audio_engine.find_word_by_id(project, project.selected_word_id)
                spk = line.speaker if line else "NARRADOR"
                res = self.elevenlabs.cycle_speaker_voice(project, spk, active_panel="COMMAND_PALETTE")
                return {"ok": True, "action": "ELEVENLABS_CAST", **res}

        # 9. Gerenciamento de Projetos (Novo Projeto, Salvar, Listar e Abrir)
        if low.startswith("novo projeto") or low == "novo" or (low.startswith("novo ") and not low.startswith("novo take")):
            title = ""
            if low.startswith("novo projeto"):
                parts = cmd.split(" ", 2)
                title = parts[2].strip() if len(parts) > 2 else ""
            elif low.startswith("novo "):
                parts = cmd.split(" ", 1)
                title = parts[1].strip() if len(parts) > 1 else ""
            title = title or "Novo Projeto"
            if self.app_state is not None:
                new_proj, path, spoken = self.app_state.create_new_project(title)
                return {
                    "ok": True,
                    "action": "PROJECT_CREATED",
                    "spoken": spoken,
                    "project": new_proj.model_dump(),
                    "filename": path.name,
                }
            return {"ok": False, "spoken": "Gerenciador de projetos indisponível no servidor."}

        if low == "salvar" or low.startswith("salvar "):
            target_title = None
            if low.startswith("salvar "):
                target_title = cmd.split(" ", 1)[1].strip() or None
                if target_title:
                    norm_target = _normalize_text(target_title)
                    if norm_target.startswith("como "):
                        target_title = target_title[5:].strip() or None
                    elif norm_target.startswith("projeto "):
                        target_title = target_title[8:].strip() or None
            if self.app_state is not None:
                path, spoken = self.app_state.save_project(target_title)
                return {
                    "ok": True,
                    "action": "PROJECT_SAVED",
                    "spoken": spoken,
                    "project": self.app_state.project.model_dump(),
                    "filename": path.name,
                }
            return {"ok": False, "spoken": "Gerenciador de projetos indisponível no servidor."}

        if low in ("projetos", "projeto", "listar projetos", "meus projetos", "ver projetos"):
            if self.app_state is not None:
                projects = self.app_state.list_projects()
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
            target = cmd.split(" ", 1)[1].strip() if " " in cmd else ""
            if target:
                norm_target = _normalize_text(target)
                if norm_target.startswith("projeto ") and len(norm_target) > 8:
                    target = target[8:].strip()
                elif norm_target.startswith("[projeto] ") and len(norm_target) > 10:
                    target = target[10:].strip()
            if not target:
                return {"ok": False, "spoken": "Especifique o nome do projeto para abrir. Exemplo: /abrir Taverna"}
            if self.app_state is not None:
                try:
                    opened_proj, path, spoken = self.app_state.open_project(target)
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

        # 9.5 Salvamento Automático (Auto-Save) e Pontos de Restauração Rotativos (Backups)
        if any(
            low == p or low.startswith(p + " ")
            for p in ("autosave", "auto save", "auto-save", "salvamento automatico")
        ):
            if self.app_state is None:
                return {"ok": False, "spoken": "Gerenciador de projetos indisponível no servidor."}
            ps = self.app_state.project_service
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
            if self.app_state is None:
                return {"ok": False, "spoken": "Gerenciador de projetos indisponível no servidor."}
            backups = self.app_state.project_service.list_backups(project)
            if not backups:
                spoken = f"Nenhum ponto de restauração automático para '{project.title}'."
            else:
                first_b = backups[0]
                spoken = (
                    f"{len(backups)} ponto(s) de restauração disponíveis para '{project.title}'. "
                    f"Mais recente: {first_b['backup_id']} ({first_b['scene_count']} cenas, {first_b['line_count']} falas). "
                    f"Use '/restaurar backup' para restaurar."
                )
            self.telemetry.record_event(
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
            if self.app_state is None:
                return {"ok": False, "spoken": "Gerenciador de projetos indisponível no servidor."}
            target_bkp = "latest"
            for pfx in ("restaurar ponto de restauracao", "restaurar backup", "restaurar ponto", "restaurar versao"):
                if low.startswith(pfx):
                    rem = cmd[len(pfx):].strip()
                    if rem:
                        target_bkp = rem
                    break
            try:
                restored, path, spoken = self.app_state.restore_backup(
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

        # 9.6 Alinhamento de Coro Multi-Faixa (/alinhar, /alinhar vozes, /alinhar frases, /alinhar subblocos, /alinhar original)
        if low == "alinhar" or low.startswith("alinhar ") or low.startswith("sincronizar vozes") or low == "sincronizar coro":
            _, line, _ = self._resolve_context(project)
            if not line:
                return {"ok": False, "spoken": "Nenhuma fala selecionada para alinhar o coro."}
            tech: Optional[str] = None
            if any(k in low for k in ("subbloco", "sub-bloco", "sub blocos", "curto", "tecnica 3", "3")):
                tech = "SUBBLOCKS"
            elif any(k in low for k in ("frase", "pontuacao", "oracao", "tecnica 1", "1")):
                tech = "PHRASES"
            elif any(k in low for k in ("original", "desfazer", "reverter", "sem alinhamento")):
                tech = "ORIGINAL"
            res = self.audio_engine.align_multi_track_chorus(
                project,
                line_id=line.id,
                technique=tech,
                direction=1,
                auto_play=True,
            )
            return {
                "ok": bool(res.get("ok")),
                "action": "CHORUS_ALIGNED" if res.get("ok") else "CHORUS_ALIGN_FAILED",
                **res,
            }

        # 9.7 Ajuste de Volume Contextual ou por Personagem (/volume +3db, /volume raimunda +6db, /volume fala -2db)
        if any(
            low == p or low.startswith(p + " ")
            for p in ("volume", "ganho", "aumentar volume", "diminuir volume", "abaixar volume", "subir volume")
        ):
            _, line, word = self._resolve_context(project)
            is_down = any(low.startswith(p) for p in ("diminuir volume", "abaixar volume"))
            is_up = any(low.startswith(p) for p in ("aumentar volume", "subir volume"))

            match_num = re.search(r"([+-]?\d+(?:\.\d+)?)\s*(?:db)?\b", low)
            has_explicit_sign = False
            val_num: Optional[float] = None
            if match_num:
                raw_num_str = match_num.group(1)
                has_explicit_sign = raw_num_str.startswith(("+", "-"))
                val_num = float(raw_num_str)
                if is_down and val_num > 0 and not raw_num_str.startswith("+"):
                    val_num = -val_num
                    has_explicit_sign = True
                elif is_up:
                    has_explicit_sign = True
            elif is_down:
                val_num = -2.0
                has_explicit_sign = True
            elif is_up:
                val_num = 2.0
                has_explicit_sign = True
            else:
                val_num = 2.0
                has_explicit_sign = True

            # Verifica se o usuário pediu apenas a fala atual ("/volume fala +3db") ou especificou um personagem ("/volume raimunda +6db")
            cleaned = low
            for pfx in ("aumentar volume", "diminuir volume", "abaixar volume", "subir volume", "volume", "ganho"):
                if cleaned.startswith(pfx):
                    cleaned = cleaned[len(pfx):].strip()
                    break
            if match_num:
                cleaned = (cleaned[: match_num.start()] + " " + cleaned[match_num.end() :]).strip() if cleaned else ""
            cleaned = re.sub(r"[+-]?\d+(?:\.\d+)?\s*(?:db)?", "", cleaned).strip()
            for stop_w in ("de ", "da ", "do ", "para ", "em ", "no ", "na "):
                if cleaned.startswith(stop_w):
                    cleaned = cleaned[len(stop_w):].strip()

            force_single_line = cleaned in ("fala", "fala atual", "linha", "linha atual")
            explicit_spk: Optional[str] = None
            if cleaned and not force_single_line:
                # Procura correspondência nos personagens conhecidos do projeto
                known_spks = set()
                for act in project.acts:
                    for sc in act.scenes:
                        for ln in sc.lines:
                            for s in (ln.speakers if getattr(ln, "speakers", None) else [ln.speaker]):
                                if s and s.strip():
                                    known_spks.add(s.strip().upper())
                for k in project.voice_cast.keys():
                    known_spks.add(k.strip().upper())
                cand_norm = _normalize_text(cleaned).upper()
                for ks in known_spks:
                    if _normalize_text(ks).upper() == cand_norm or cand_norm in _normalize_text(ks).upper():
                        explicit_spk = ks
                        break
                if not explicit_spk:
                    explicit_spk = cleaned.strip().upper()

            min_g = AudioEngine.MIN_GAIN_DB
            max_g = AudioEngine.MAX_GAIN_DB

            def _clamp_g(v: float) -> float:
                return round(max(min_g, min(max_g, float(v))), 2)

            if force_single_line and line is not None:
                old_g = float(line.gain_db)
                new_g = _clamp_g(old_g + val_num if has_explicit_sign else val_num)
                line.gain_db = new_g
                line.spatial_explicitly_set = True
                for t in line.voice_tracks:
                    t.gain_db = _clamp_g((float(t.gain_db) + val_num) if has_explicit_sign else val_num)
                    t.spatial_explicitly_set = True
                self.audio_engine.invalidate_mix_cache()
                self.audio_engine.refresh_active_playback_or_preview(
                    project, line_id=line.id, word_id=word.id if word else None
                )
                spoken = f"Volume da fala de {line.speaker}: {new_g:+.1f} dB."
                return {
                    "ok": True,
                    "action": "VOLUME_ADJUSTED",
                    "scope": "SINGLE_LINE",
                    "line_id": line.id,
                    "gain_db": new_g,
                    "spoken": spoken,
                }

            target_spk = (
                explicit_spk
                or (line.last_generated_speaker if line else None)
                or ((line.speakers[0] if getattr(line, "speakers", None) else line.speaker) if line else "NARRADOR")
            ).strip().upper()

            solo_count = 0
            chorus_count = 0
            observed_gains = []
            for act in project.acts:
                for sc in act.scenes:
                    for ln in sc.lines:
                        raw_spks = (
                            [s.strip().upper() for s in ln.speakers if s and s.strip()]
                            if getattr(ln, "speakers", None)
                            else [p.strip().upper() for p in (ln.speaker or "").split(",") if p.strip()]
                        )
                        if len(raw_spks) == 1 and raw_spks[0] == target_spk:
                            ng = _clamp_g((float(ln.gain_db) + val_num) if has_explicit_sign else val_num)
                            ln.gain_db = ng
                            for t in ln.voice_tracks:
                                t.gain_db = _clamp_g((float(t.gain_db) + val_num) if has_explicit_sign else val_num)
                            solo_count += 1
                            observed_gains.append(ng)
                        elif len(raw_spks) > 1:
                            matched_t = False
                            for t in ln.voice_tracks:
                                if (t.speaker or "").strip().upper() == target_spk:
                                    tg = _clamp_g((float(t.gain_db) + val_num) if has_explicit_sign else val_num)
                                    t.gain_db = tg
                                    matched_t = True
                                    observed_gains.append(tg)
                            if matched_t:
                                chorus_count += 1

            cast = project.voice_cast.get(target_spk)
            if not cast:
                found_k = next((k for k in project.voice_cast if k.upper() == target_spk), None)
                if found_k:
                    cast = project.voice_cast[found_k]
                else:
                    cast = VoiceCastMember(speaker=target_spk, voice_id="eleven-voice-1", voice_name="Adam")
                    project.voice_cast[target_spk] = cast
            ref_gain = (
                observed_gains[0]
                if observed_gains
                else _clamp_g((float(cast.gain_db) + val_num) if has_explicit_sign else val_num)
            )
            cast.gain_db = ref_gain

            self.audio_engine.invalidate_mix_cache()
            self.audio_engine.refresh_active_playback_or_preview(
                project,
                line_id=line.id if line else None,
                word_id=word.id if word else None,
            )
            spoken = (
                f"Volume do personagem {target_spk}: {ref_gain:+.1f} dB "
                f"(aplicado em {solo_count} fala(s) solo"
                + (f" e {chorus_count} faixa(s) de coro)." if chorus_count else ").")
            )
            return {
                "ok": True,
                "action": "VOLUME_ADJUSTED",
                "scope": "CHARACTER",
                "speaker": target_spk,
                "gain_db": ref_gain,
                "modified_solo_lines": solo_count,
                "modified_chorus_tracks": chorus_count,
                "spoken": spoken,
            }

        # 9.8 Ajuste de Pausa Dramática / Sobreposição entre Falas (/pausa +500ms, /pausa -200ms, /pausa 1.5s)
        if any(
            low == p or low.startswith(p + " ")
            for p in ("pausa", "gap", "timing", "interromper", "sobrepor fala")
        ):
            _, line, _ = self._resolve_context(project)
            if not line:
                return {"ok": False, "spoken": "Nenhuma fala selecionada para ajustar a pausa."}

            m_time = re.search(r"([+-]?\d+(?:\.\d+)?)\s*(ms|s|seg|segundos?)?\b", low)
            delta_ms: Optional[int] = None
            abs_gap_ms: Optional[int] = None
            if m_time:
                raw_str = m_time.group(1)
                unit = (m_time.group(2) or "ms").lower()
                mult = 1000.0 if unit.startswith("s") else 1.0
                val_ms = int(round(float(raw_str) * mult))
                if low.startswith("interromper") and val_ms > 0 and not raw_str.startswith("+"):
                    val_ms = -val_ms
                if raw_str.startswith(("+", "-")) or low.startswith("interromper"):
                    delta_ms = val_ms
                else:
                    abs_gap_ms = val_ms
            else:
                delta_ms = -200 if low.startswith("interromper") else 200

            res = self.audio_engine.adjust_line_dramatic_pause(
                project,
                line_id=line.id,
                delta_ms=delta_ms,
                abs_gap_ms=abs_gap_ms,
                auto_preview=True,
            )
            return {
                "ok": bool(res.get("ok")),
                "action": "TIMING_ADJUSTED",
                **res,
            }

        # 9.9 Solo e Mute por Camada (/solo vozes, /solo musica, /mute sfx, /mudo ambiente)
        if any(low.startswith(p + " ") for p in ("solo", "mute", "mudo", "silenciar", "desmutar")):
            is_solo_cmd = low.startswith("solo ")
            is_unmute = low.startswith("desmutar ")
            rest_layer = cmd.split(" ", 1)[1].strip() if " " in cmd else ""
            target_layer, _ = _extract_stem_and_query(rest_layer)
            bus = project.stems.get(target_layer)
            if not bus:
                return {"ok": False, "spoken": f"Camada {target_layer.value} não encontrada."}
            if is_solo_cmd:
                if "off" in low or "desligar" in low or "desativar" in low:
                    bus.solo = False
                elif "on" in low or "ligar" in low or "ativar" in low:
                    bus.solo = True
                else:
                    bus.solo = not bool(getattr(bus, "solo", False))
                spoken = f"{bus.name}: {'SOLO ATIVADO' if bus.solo else 'SOLO DESATIVADO'}."
            else:
                if is_unmute or "off" in low or "desligar" in low:
                    bus.muted = False
                elif "on" in low or "ligar" in low:
                    bus.muted = True
                else:
                    bus.muted = not bool(bus.muted)
                spoken = f"{bus.name}: {'MUDO (Silenciada)' if bus.muted else 'ATIVA (Som ligado)'}."
            self.audio_engine.invalidate_mix_cache()
            return {
                "ok": True,
                "action": "STEM_UPDATED",
                "layer": target_layer.value,
                "muted": bus.muted,
                "solo": bus.solo,
                "spoken": spoken,
            }

        # 9.10 Gerenciamento Estrutural de Cenas (/cena nova <titulo>, /cena dividir, /cena fundir, /cena renomear <titulo>)
        if low == "cena" or low.startswith("cena ") or low.startswith("nova cena") or low.startswith("dividir cena") or low.startswith("fundir cena"):
            sc, ln, _ = self._resolve_context(project)
            if low.startswith("dividir cena") or low.startswith("cena dividir"):
                from backend.main import SceneSplitRequest, api_split_scene
                res = api_split_scene(SceneSplitRequest(line_id=ln.id if ln else None, active_panel="COMMAND_PALETTE"))
                return {"ok": bool(res.get("ok")), "action": "SCENE_SPLIT", **res}
            if low.startswith("fundir cena") or low.startswith("cena fundir"):
                from backend.main import SceneMergeRequest, api_merge_scenes
                res = api_merge_scenes(SceneMergeRequest(scene_id=sc.id if sc else None, active_panel="COMMAND_PALETTE"))
                return {"ok": bool(res.get("ok")), "action": "SCENE_MERGED", **res}
            if low.startswith("cena renomear ") or low.startswith("renomear cena "):
                new_t = cmd.split(" ", 2)[-1].strip()
                if sc and new_t:
                    sc.title = new_t
                    return {
                        "ok": True,
                        "action": "SCENE_CREATED",
                        "scene_id": sc.id,
                        "spoken": f"Cena renomeada para '{sc.title}'.",
                    }
            # Criar nova cena
            title_arg = "Nova Cena"
            for pfx in ("cena nova", "nova cena", "cena criar", "cena"):
                if low.startswith(pfx):
                    rem = cmd[len(pfx):].strip()
                    if rem:
                        title_arg = rem
                    break
            from backend.main import SceneCreateRequest, api_create_scene
            res = api_create_scene(
                SceneCreateRequest(
                    title=title_arg,
                    anchor_scene_id=sc.id if sc else None,
                    position="after",
                    active_panel="COMMAND_PALETTE",
                )
            )
            return {"ok": bool(res.get("ok")), "action": "SCENE_CREATED", **res}

        return {
            "ok": False,
            "spoken": (
                f"Comando '{cmd}' não reconhecido. Exemplos: 'novo projeto Meu Conto', 'salvar', 'projetos', "
                f"'abrir Taverna', 'autosave', 'backups', 'restaurar backup', 'sfx trovão', 'cortar -2s', 'cortar silencio', 'atenuar respiracoes', "
                f"'ambiente chuva -20db', 'musica suspense ducking -14db', 'mover esquerda -> direita', "
                f"'eq voz cortar 250hz 4db', 'normalizar -16 lufs', 'exportar wav', 'exportar mp3', 'telemetria ligar'."
            ),
        }
