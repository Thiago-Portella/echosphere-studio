# Role: controller
"""Controlador In-Process do Echosphere Studio para wxPython.

Conecta a interface wxPython diretamente em memória ao `backend.main.state` e às rotas de negócio,
eliminando o tráfego HTTP local entre tecla, fala do NVDA e áudio, além de gerenciar:
- Fila assíncrona de síntese TTS em segundo plano (`G`, `Shift+G`, `U`)
- Posição estimada da cabeça de reprodução (karaokê e pausa cirúrgica na palavra exata)
- Persistência de rascunhos de texto e tema visual (`data/ui_drafts.json`)
- Registro completo na Caixa-Preta (`KEY_PRESS`, `FOCUS_CHANGE`, `USER_BUG_MARKER`, etc.)
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

import backend.main as bm
from backend.models.project import SpatialPreset, StemLayer
from ui_wx.focus_guard import wx_keycode_to_name
from ui_wx.nvda_speaker import NvdaSpeaker
from ui_wx.script_text import extract_audio_tags, format_seconds, get_line_speakers, strip_audio_tags

_LOGGER = logging.getLogger(__name__)

PANEL_ORDER: List[str] = ["SCRIPT", "MIXER", "VST_RACK", "SETTINGS"]

PANEL_LABELS: Dict[str, str] = {
    "SCRIPT": "1. Roteiro Vivo & Direção de Diálogo",
    "MIXER": "2. Mixer de 4 Camadas",
    "VST_RACK": "3. Host Acessível de Plugins VST3",
    "SETTINGS": "4. Configurações & Modo Debug",
}

PANEL_HELP: Dict[str, str] = {
    "SCRIPT": (
        "Ajuda do Roteiro Vivo: Setas Cima e Baixo navegam entre Falas, atravessando cenas. "
        "Esquerda e Direita navegam Palavra por Palavra; J volta 2 palavras e L avança 2 palavras (ou faz Comping sobre palavras selecionadas com 2+ takes). "
        "Home/End vão ao início/fim da fala; Ctrl+Home/End e Ctrl+Cima/Baixo navegam pela cena e entre cenas; Ctrl+G faz Salto Direto; Ctrl+F e F3/Shift+F3 buscam no roteiro. "
        "Alt+Cima/Baixo ajustam volume em 1 dB (Shift: 3 dB) por escopo; Alt+Esquerda/Direita ajustam pausa/sobreposição ou micro-pausa interna em 100ms (Shift: 500ms). "
        "Alt+L aplica Auto-Level dramático; Alt+V edita Expressão e Léxico Fonético; W abre Automação Elástica; D/Shift+D/Ctrl+D controlam Higiene Vocal. "
        "Shift+Esq/Dir/Home/End selecionam palavras; Shift+Cima/Baixo e Ctrl+Shift+Home/End selecionam falas; Escape limpa a seleção. "
        "Espaço toca/pausa a fala ou seleção; Shift+Espaço toca em loop; Ctrl+Espaço reproduz contínuo (com Pre-Roll). "
        "G gera voz em 2º plano (ou trecho/lote); Shift+G força Novo Take; U consulta a fila; Q/Shift+Q/Ctrl+Q alterna Qualidade; C consulta créditos. "
        "R grava no microfone e Shift+R grava Overdub; I importa WAV/MP3; N cola roteiro bruto; Insert/Shift+Insert insere falas depois/antes; "
        "F edita texto/tags; Shift+F edita personagem; H lê detalhes e Shift+H lê apenas o comentário; Ctrl+M une falas. "
        "V abre Minhas Vozes, B abre Comunidade, Shift+V alterna voz no elenco, Ctrl+P abre Perfil Vocal, Shift+L abre Faixas/Coro e A/Shift+A/Ctrl+A alinha o coro. "
        "Ctrl+C/Ctrl+Shift+C copiam efeito/texto; Ctrl+V/Ctrl+Shift+V colam efeito, áudio ou falas. "
        "E ou Alt+2 abre Efeitos da Cena; Tab/Shift+Tab navegam efeitos na cena; Alt+E marca ponto de saída; Shift+Delete remove efeito da palavra. "
        "P ouve Micro-Loop; Delete corta palavra/trecho; Ctrl+Backspace apaga fala(s); Alt+C abre Cenas; Alt+M abre Ficha Técnica; S/Shift+S abrem Rack VST da fala/personagem. "
        "Globais: / Paleta, Ctrl+Z/Y Desfazer/Refazer, Ctrl+Shift+Z Histórico, F9 Pré-Voo, F12 Caixa-Preta, Ctrl+Shift+D Debug, Shift+F10/Apps Menu."
    ),
    "MIXER": (
        "Ajuda do Mixer de 4 Camadas e Master Bus: Setas Cima e Baixo (ou L/Shift+L/Ctrl+L) escolhem entre Vozes, SFX, Ambiência, Música e Canal 5 Master Bus (5 ou End vão direto ao Master). "
        "Setas Esquerda e Direita ajustam o ganho em 1.5 dB (Shift: 0.5 dB). "
        "Nos stems: M alterna Mute, S alterna Solo, D ativa/desativa Auto-Ducking Espectral e Shift+D configura parâmetros de Ducking. "
        "No Canal 5 Master Bus: M alterna Checagem Mono, Shift+D/D ciclam teto dBTP e Enter/Ctrl+D escolhem alvo LUFS/dBTP. "
        "Tecla B alterna comparação A/B instantânea; I alterna Inspeção Vertical (Cima/Baixo=Volume, Esq/Dir=Pan). "
        "Tecla H (ou Menu Ajuda H) lê o Resumo de Saúde da Mixagem; Shift+H abre o Inspetor de Anomalias. "
        "Tab/Shift+Tab navegam controles; Espaço/Ctrl+Espaço reproduzem áudio; Escape volta ao Roteiro Vivo."
    ),
    "VST_RACK": (
        "Ajuda do Host de Plugins VST3: L/Shift+L/Ctrl+L alternam Camadas e Alvos (Bus, Master, Personagem, Fala, Faixa, Efeito). "
        "A, Ctrl+A ou Insert abrem o catálogo pesquisável para inserir plugin (incluindo Pintor Acústico & Movimento 3D). "
        "Tab/Shift+Tab navegam controles internos (incluindo seletor de Plugin na Cadeia); Ctrl+Tab abre lista pesquisável de plugins na cadeia. "
        "Alt+Cima/Baixo reordenam o plugin; Delete remove o plugin (Ctrl+Delete limpa a cadeia). "
        "R restaura o parâmetro ao padrão (Shift+R restaura todos); P/Shift+P abrem Presets de Cadeia e Pintura Acústica. "
        "0 a 5 e C/Shift+C/Ctrl+C filtram parâmetros por categoria; Cima/Baixo/Home/End escolhem parâmetro; Esq/Dir e PgUp/PgDn ajustam valor. "
        "Enter ou H lê detalhes; B alterna Bypass com Auto-Gain Match; Shift+B alterna comparação A/B; G sonda GR; S sola banda de EQ. "
        "Espaço/Ctrl+Espaço reproduzem áudio; Escape volta ao Roteiro Vivo."
    ),
    "SETTINGS": (
        "Ajuda das Configurações, ElevenLabs e Modo Debug: Setas Cima/Baixo/Home/End/PgUp/PgDn navegam pelas 15 opções e Tab/Shift+Tab percorrem controles. "
        "Enter, Espaço ou Setas Esq/Dir alternam a opção (Shift+Enter retrocede, Ctrl+Enter abre lista pesquisável), H lê o item e Escape volta ao Roteiro Vivo. "
        "Globais: F9 Pré-Voo, Ctrl+Shift+Z Histórico de Desfazer, Ctrl+Shift+D Modo Debug e F12 marca bug na Caixa-Preta."
    ),
}


@dataclass
class GenJob:
    id: str
    kind: str  # 'line' | 'segment'
    line_id: str
    speaker: Optional[str] = None
    force_new: bool = False
    start_word_id: Optional[str] = None
    end_word_id: Optional[str] = None
    segment_text: Optional[str] = None
    label: str = "personagem"
    auto_play: bool = False


class StudioController:
    """Controlador central da aplicação wxPython conectado diretamente ao AppState."""

    def __init__(
        self,
        app_state: Optional[bm.AppState] = None,
        on_state_change: Optional[Callable[[], None]] = None,
        ui_dispatch: Optional[Callable[[Callable[[], None]], None]] = None,
    ) -> None:
        self.state: bm.AppState = app_state or bm.state
        self.on_state_change = on_state_change
        self.ui_dispatch = ui_dispatch
        self.active_panel: str = "SCRIPT"
        self.active_element_id: str = "script-timeline-focus-zone"
        self._last_recorded_focus: Tuple[str, str] = ("", "")
        self._last_recorded_key: Tuple[str, float] = ("", 0.0)
        self.selected_line_ids: List[str] = []
        self.active_selection_info: Optional[Dict[str, Any]] = None

        self.speaker = NvdaSpeaker(
            base_dir=self.state.base_dir,
            telemetry=self.state.telemetry,
            on_caption_change=self._on_caption_change,
        )

        # Catálogos carregados em memória
        self.available_plugins: List[Dict[str, Any]] = []
        self.spatial_presets: List[Dict[str, str]] = []
        self.voice_catalog_items: List[Dict[str, Any]] = []
        self.sfx_items: List[Dict[str, Any]] = []
        self.refresh_catalogs()

        # Reprodução e playhead
        self._play_start_info: Optional[Dict[str, Any]] = None
        self.playhead_ms: Optional[int] = None

        # Fila de geração em segundo plano
        self._gen_lock = threading.Lock()
        self.gen_queue: List[GenJob] = []
        self.gen_active: Optional[GenJob] = None
        self.gen_done_count: int = 0
        self.gen_batch_total: int = 0
        self.run_generation_sync: bool = False  # Usado por testes síncronos quando desejado

        # Persistência local de rascunhos e preferências de UI
        self._drafts_path = self.state.base_dir / "data" / "ui_drafts.json"
        self._drafts: Dict[str, str] = self._load_drafts_file()
        self.last_autosave_time_str: str = ""

        self._sync_speaker_context()

    def _dispatch_ui(self, fn: Callable[[], None]) -> None:
        if self.ui_dispatch is not None:
            try:
                self.ui_dispatch(fn)
                return
            except Exception as exc:
                _LOGGER.debug("Fallback de ui_dispatch: %s", exc)
        try:
            import wx

            if wx.GetApp() is not None:
                wx.CallAfter(fn)
                return
        except Exception as exc:
            _LOGGER.debug("Fallback wx.CallAfter indisponível: %s", exc)
        fn()

    def _notify_state_change(self) -> None:
        self._sync_speaker_context()
        if self.on_state_change is not None:
            try:
                self.on_state_change()
            except Exception as exc:
                _LOGGER.debug("Erro ao notificar mudança de estado na UI: %s", exc)

    def _on_caption_change(self, _text: str) -> None:
        if self.on_state_change is not None:
            try:
                self.on_state_change()
            except Exception as exc:
                _LOGGER.debug("Erro ao atualizar legenda na UI: %s", exc)

    def _sync_speaker_context(self) -> None:
        proj = self.state.project
        self.speaker.set_context(
            active_panel=self.active_panel,
            cursor_ms=proj.cursor_ms,
            is_playing=proj.is_playing,
            smart_ducking=proj.settings.smart_ducking_announcements,
            sapi_fallback=proj.settings.web_speech_fallback,
            speech_rate=proj.settings.speech_rate,
        )

    @property
    def project(self) -> bm.ProjectModel:
        return self.state.project

    @property
    def audio_engine(self) -> Any:
        return self.state.audio_engine

    def refresh_catalogs(self) -> None:
        data = bm.get_project()
        self.available_plugins = data.get("available_plugins", [])
        self.spatial_presets = data.get("spatial_presets", [])
        self.voice_catalog_items = data.get("elevenlabs_voices", [])
        sfx_data = bm.search_sfx("")
        self.sfx_items = sfx_data.get("items", [])

    # ---------- Rascunhos e Preferências Locais ----------
    def _load_drafts_file(self) -> Dict[str, str]:
        try:
            if self._drafts_path.exists():
                raw = json.loads(self._drafts_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for k, v in raw.items():
                        if k and v is not None:
                            self.state.project_service.kv_repo.set_draft(str(k), str(v))
                self._drafts_path.unlink(missing_ok=True)
        except Exception as exc:
            _LOGGER.debug("Erro ao migrar rascunhos legados: %s", exc)
        return self.state.project_service.kv_repo.load_all_drafts()

    def _save_drafts_file(self) -> None:
        if self._drafts_path.exists():
            self._drafts_path.unlink(missing_ok=True)

    def read_draft(self, key: str) -> Optional[str]:
        val = self._drafts.get(key)
        return val if val else None

    def write_draft(self, key: str, value: str) -> None:
        if value and value.strip():
            self._drafts[key] = value
            self.state.project_service.kv_repo.set_draft(key, value)
        else:
            self._drafts.pop(key, None)
            self.state.project_service.kv_repo.delete_draft(key)
        self._save_drafts_file()

    def clear_draft(self, key: str) -> None:
        if key in self._drafts:
            self._drafts.pop(key, None)
        self.state.project_service.kv_repo.delete_draft(key)
        self._save_drafts_file()

    # ---------- Fala e Silêncio Cirúrgico ----------
    def announce(self, message: str, priority: str = "assertive", assertive: Optional[bool] = None) -> str:
        if assertive is not None:
            priority = "assertive" if assertive else "polite"
        self._sync_speaker_context()
        return self.speaker.announce(message, priority=priority, active_panel=self.active_panel, cursor_ms=self.project.cursor_ms)

    def silence_announcer(self) -> None:
        self.speaker.silence()

    def record_telemetry(self, category: str, summary: str, active_element_id: Optional[str] = None, details: Optional[Dict[str, Any]] = None, panel: Optional[str] = None) -> None:
        if category == "FOCUS_CHANGE" and active_element_id:
            self.record_focus_change(active_element_id, panel=panel)
            return
        self.record_client_action(category, summary, details=details, panel=panel)

    # ---------- Telemetria (Caixa-Preta JSONL) ----------
    def record_key_press(
        self,
        key_name: Union[str, int],
        code: Union[str, int] = "",
        ctrl: bool = False,
        alt: bool = False,
        shift: bool = False,
        is_repeat: bool = False,
    ) -> None:
        """Registra tecla pressionada ignorando modificadoras isoladas e auto-repeat (Regra 4)."""
        if is_repeat:
            return
        resolved_name = wx_keycode_to_name(key_name) if isinstance(key_name, int) else str(key_name)
        resolved_code = wx_keycode_to_name(code) if isinstance(code, int) else (str(code) or resolved_name)
        if (
            not resolved_name
            or resolved_name.startswith(("KeyCode_", "Key_"))
            or resolved_name in ("Control", "Shift", "Alt", "Meta", "WXR_CONTROL", "WXR_SHIFT", "WXR_ALT")
        ):
            return
        mods: List[str] = []
        if ctrl:
            mods.append("Ctrl")
        if alt:
            mods.append("Alt")
        if shift:
            mods.append("Shift")
        combo = f"{'+'.join(mods)}+{resolved_name}" if mods else resolved_name
        now_mono = time.monotonic()
        if combo == self._last_recorded_key[0] and (now_mono - self._last_recorded_key[1]) < 0.015:
            return
        self._last_recorded_key = (combo, now_mono)
        self.state.telemetry.record_event(
            {
                "category": "KEY_PRESS",
                "source": "FRONTEND",
                "active_panel": self.active_panel,
                "active_element_id": self.active_element_id,
                "key_combo": combo,
                "cursor_ms": self.project.cursor_ms,
                "is_playing": self.project.is_playing,
                "summary": f"Tecla pressionada: [{combo}] no painel {self.active_panel}",
                "details": {
                    "key": resolved_name,
                    "code": resolved_code,
                    "combo": combo,
                    "is_playing": self.project.is_playing,
                    "active_element_id": self.active_element_id,
                },
            }
        )

    def record_focus_change(self, element_id: str, panel: Optional[str] = None) -> None:
        if panel is not None:
            self.active_panel = panel
        self.active_element_id = element_id
        self._sync_speaker_context()
        focus_pair = (self.active_panel, element_id)
        if focus_pair == self._last_recorded_focus:
            return
        self._last_recorded_focus = focus_pair
        self.state.telemetry.record_event(
            {
                "category": "FOCUS_CHANGE",
                "source": "FRONTEND",
                "active_panel": self.active_panel,
                "active_element_id": element_id,
                "cursor_ms": self.project.cursor_ms,
                "is_playing": self.project.is_playing,
                "summary": f"Foco movido para #{element_id} ({self.active_panel})",
                "details": {"element_id": element_id},
            }
        )

    def record_client_action(
        self,
        category: str,
        summary: str,
        details: Optional[Dict[str, Any]] = None,
        panel: Optional[str] = None,
    ) -> None:
        self.state.telemetry.record_event(
            {
                "category": category,
                "source": "FRONTEND",
                "active_panel": panel or self.active_panel,
                "cursor_ms": self.project.cursor_ms,
                "summary": summary,
                "details": details or {},
            }
        )

    def flag_user_bug(self, note: str) -> str:
        res = bm.flag_user_bug(
            bm.BugFlagRequest(note=note, active_panel=self.active_panel)
        )
        spoken = res.get("spoken") or "Marcador de bug gravado na Caixa-Preta."
        self.announce(spoken)
        return spoken

    def toggle_telemetry(self, enabled: Optional[bool] = None) -> str:
        target = (not self.project.settings.agent_diagnostic_enabled) if enabled is None else bool(enabled)
        res = bm.toggle_agent_diagnostic(
            bm.TelemetryToggleRequest(enabled=target, reason="Alternado pelo usuário")
        )
        spoken = res.get("spoken") or ("Modo Debug ativado." if target else "Modo Debug desativado.")
        self.announce(spoken)
        self._notify_state_change()
        return spoken

    # ---------- Navegação de Painéis ----------
    def set_active_panel(self, panel_id: str, announce_switch: bool = True) -> None:
        if panel_id not in PANEL_LABELS:
            return
        self.active_panel = panel_id
        zone_map = {
            "SCRIPT": "script-timeline-focus-zone",
            "MIXER": "mixer-focus-zone",
            "VST_RACK": "vst-rack-focus-zone",
            "SETTINGS": "settings-focus-zone",
        }
        self.record_focus_change(zone_map.get(panel_id, "script-timeline-focus-zone"), panel_id)
        if announce_switch:
            clean_label = PANEL_LABELS[panel_id].split(". ", 1)[-1].strip()
            self.announce(f"{clean_label}.")
        self._notify_state_change()

    def cycle_panel(self, direction: int = 1) -> None:
        idx = PANEL_ORDER.index(self.active_panel) if self.active_panel in PANEL_ORDER else 0
        next_idx = (idx + direction + len(PANEL_ORDER)) % len(PANEL_ORDER)
        self.set_active_panel(PANEL_ORDER[next_idx], announce_switch=True)

    # ---------- Helpers de Busca no Projeto ----------
    def get_all_scenes(self) -> List[Any]:
        scenes: List[Any] = []
        for act in self.project.acts:
            scenes.extend(act.scenes)
        return scenes

    def get_flat_lines(self) -> List[Dict[str, Any]]:
        flat: List[Dict[str, Any]] = []
        for s_idx, sc in enumerate(self.get_all_scenes()):
            for l_idx, ln in enumerate(sc.lines):
                flat.append({"s_idx": s_idx, "l_idx": l_idx, "scene": sc, "line": ln})
        return flat

    def find_line_info(self, line_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        target_id = line_id or self.project.selected_line_id
        for item in self.get_flat_lines():
            if item["line"].id == target_id:
                return item
        flat = self.get_flat_lines()
        return flat[0] if flat else None

    def find_selected_word_text(self) -> str:
        for act in self.project.acts:
            for sc in act.scenes:
                for ln in sc.lines:
                    for w in ln.words:
                        if w.id == self.project.selected_word_id:
                            return w.text
        return "palavra atual"

    def locate_word_at(self, abs_ms: float) -> Optional[Dict[str, Any]]:
        for act in self.project.acts:
            for sc in act.scenes:
                for ln in sc.lines:
                    if ln.start_ms <= abs_ms <= ln.end_ms and ln.words:
                        best = ln.words[0]
                        for w in ln.words:
                            if w.start_ms <= abs_ms:
                                best = w
                        return {"scene": sc, "line": ln, "word": best}
        return None

    # ---------- Transporte (Play / Pause Exato / Range / Loop) ----------
    def is_currently_playing(self) -> bool:
        """Verifica se a reprodução ainda está realmente ativa no motor de áudio/timer."""
        if not self.project.is_playing:
            return False
        ps = self._play_start_info
        if ps and not ps.get("loop"):
            elapsed = max(0.0, (time.perf_counter() - ps["started_at"]) * 1000.0)
            span = max(50.0, float(ps["end_ms"] - ps["start_ms"]))
            if elapsed >= span:
                self.project.is_playing = False
                self._play_start_info = None
                self.playhead_ms = None
                return False
        return True

    def estimate_playhead_ms(self) -> Optional[int]:
        ps = self._play_start_info
        if not ps:
            return None
        elapsed = max(0.0, (time.perf_counter() - ps["started_at"]) * 1000.0)
        span = max(1.0, float(ps["end_ms"] - ps["start_ms"]))
        if ps.get("loop"):
            return int(round(ps["start_ms"] + (elapsed % span)))
        return int(round(min(float(ps["end_ms"]), ps["start_ms"] + elapsed)))

    def start_playback(
        self,
        cursor_ms: Optional[int] = None,
        duration_ms: Optional[int] = None,
        mode: str = "LINE_ONLY",
        line_id: Optional[str] = None,
        word_id: Optional[str] = None,
        loop: bool = False,
    ) -> Dict[str, Any]:
        # Regra 2: Silêncio no NVDA ao iniciar reprodução
        self.silence_announcer()
        start_ms = self.project.cursor_ms if cursor_ms is None else int(cursor_ms)
        target_line_id = line_id or self.project.selected_line_id
        target_word_id = word_id or self.project.selected_word_id

        res = bm.transport_play(
            bm.TransportPlayRequest(
                cursor_ms=start_ms,
                duration_ms=duration_ms,
                mode=mode,
                line_id=target_line_id,
                word_id=target_word_id,
                loop=loop,
            )
        )
        if res.get("no_audio_generated") or not res.get("is_playing", True):
            bm.transport_stop()
            self._play_start_info = None
            self.playhead_ms = None
            self.project.is_playing = False
            self.announce(res.get("unvoiced_spoken") or res.get("spoken") or "Fala ainda sem áudio gerado. Pressione G para sintetizar a voz.")
            self._notify_state_change()
            return res
        played_dur = int(res.get("played_duration_ms") or duration_ms or 3000)
        real_start = int(res.get("cursor_ms", start_ms))
        self._play_start_info = {
            "start_ms": real_start,
            "end_ms": real_start + max(50, played_dur),
            "started_at": time.perf_counter(),
            "loop": bool(loop),
        }
        self.playhead_ms = real_start
        self._notify_state_change()
        return res

    def pause_playback(self) -> Dict[str, Any]:
        est = self.estimate_playhead_ms()
        self._play_start_info = None
        self.playhead_ms = None
        res = bm.transport_stop()
        pos = int(res.get("cursor_ms") if isinstance(res.get("cursor_ms"), (int, float)) else (est or self.project.cursor_ms))
        loc = self.locate_word_at(pos)
        if loc and loc.get("word"):
            self.project.cursor_ms = pos
            self.project.selected_scene_id = loc["scene"].id
            self.project.selected_line_id = loc["line"].id
            self.project.selected_word_id = loc["word"].id
        word_part = f', palavra "{loc["word"].text}"' if loc and loc.get("word") else ""
        self.announce(f"Pausado em {pos / 1000.0:.1f}s{word_part}.")
        self._notify_state_change()
        return res

    def select_word_cursor(self, word_id: str, cursor_ms: int, line_id: str, scene_id: str) -> None:
        self._play_start_info = None
        self.playhead_ms = None
        self.project.is_playing = False
        self.project.selected_word_id = word_id
        self.project.cursor_ms = int(cursor_ms)
        self.project.selected_line_id = line_id
        self.project.selected_scene_id = scene_id
        self._sync_speaker_context()
        self._notify_state_change()

    # ---------- Fila de Geração ElevenLabs em Segundo Plano ----------
    def enqueue_generation(self, jobs: List[GenJob]) -> None:
        if not jobs:
            return
        with self._gen_lock:
            was_idle = self.gen_active is None and len(self.gen_queue) == 0
            if was_idle:
                self.gen_done_count = 0
                self.gen_batch_total = 0
            self.gen_queue.extend(jobs)
            self.gen_batch_total += len(jobs)
            position = self.gen_batch_total - self.gen_done_count

        if len(jobs) == 1:
            j = jobs[0]
            if was_idle:
                if j.kind == "segment":
                    self.announce(
                        f'Gerando o trecho "{j.segment_text}" de {j.label}. Pode continuar navegando.'
                    )
                elif j.force_new:
                    self.announce(
                        f"Gerando novo take de {j.label} em segundo plano. Pode continuar navegando."
                    )
                else:
                    self.announce(
                        f"Gerando voz de {j.label} em segundo plano (verificando cache). Pode continuar navegando."
                    )
            else:
                self.announce(f"{j.label} na fila de geração, posição {position}.")
        else:
            self.announce(
                f"{len(jobs)} falas na fila de geração. Pode continuar navegando; um bipe avisa cada fala pronta. Tecla U informa o andamento."
            )

        self.record_client_action(
            "GENERATION_QUEUE_ENQUEUED",
            f"{len(jobs)} item(ns) adicionados à fila de geração",
            {
                "line_ids": [j.line_id for j in jobs],
                "kinds": [j.kind for j in jobs],
                "queue_size": len(self.gen_queue),
            },
        )
        self._notify_state_change()

        if self.run_generation_sync:
            self._process_gen_queue_worker()
        else:
            threading.Thread(target=self._process_gen_queue_worker, daemon=True).start()

    def _process_gen_queue_worker(self) -> None:
        while True:
            with self._gen_lock:
                if self.gen_active is not None:
                    return
                if not self.gen_queue:
                    self.gen_done_count = 0
                    self.gen_batch_total = 0
                    self._dispatch_ui(self._notify_state_change)
                    return
                job = self.gen_queue.pop(0)
                self.gen_active = job

            self._dispatch_ui(self._notify_state_change)

            # Preserva a posição de navegação atual do usuário antes da síntese
            saved_scene_id = self.project.selected_scene_id
            saved_line_id = self.project.selected_line_id
            saved_word_id = self.project.selected_word_id
            saved_cursor_ms = self.project.cursor_ms
            saved_is_playing = self.project.is_playing

            ok = False
            spoken = ""
            try:
                if job.kind == "segment":
                    res = bm.regenerate_elevenlabs_segment(
                        bm.ElevenLabsRegenerateSegmentRequest(
                            line_id=job.line_id,
                            start_word_id=job.start_word_id or "",
                            end_word_id=job.end_word_id or "",
                            force_new_take=job.force_new,
                            speaker=job.speaker,
                            active_panel="SCRIPT",
                        )
                    )
                else:
                    res = bm.generate_elevenlabs_line(
                        bm.ElevenLabsGenerateLineRequest(
                            line_id=job.line_id,
                            force_new_take=job.force_new,
                            auto_play=False,
                            active_panel="SCRIPT",
                            speaker=job.speaker,
                        )
                    )
                ok = bool(res.get("ok"))
                if not ok:
                    spoken = res.get("spoken") or f"Falha ao gerar {job.label}."
            except Exception as exc:
                _LOGGER.warning("Exceção na fila de geração (%s): %s", job.line_id, exc)
                ok = False
                spoken = f"Falha ao gerar {job.label}."

            # Restaura a posição de navegação do usuário (Regra 5)
            if saved_scene_id:
                self.project.selected_scene_id = saved_scene_id
            if saved_line_id:
                self.project.selected_line_id = saved_line_id
            if saved_word_id:
                self.project.selected_word_id = saved_word_id
            self.project.cursor_ms = saved_cursor_ms
            self.project.is_playing = saved_is_playing

            with self._gen_lock:
                self.gen_done_count += 1
                self.gen_active = None
                remaining = len(self.gen_queue)

            info = self.find_line_info(job.line_id)
            if ok:
                pos = f" (fala {info['l_idx'] + 1})" if info else ""
                spoken = (
                    f"Trecho de {job.label} pronto{pos}."
                    if job.kind == "segment"
                    else f"{job.label} pronta{pos}."
                )
                if remaining > 0:
                    spoken += f" Faltam {remaining}."

            def _finish_job_ui(
                ok_val: bool = ok,
                spoken_val: str = spoken,
                job_val: GenJob = job,
                rem_val: int = remaining,
                info_val: Optional[Dict[str, Any]] = info,
            ) -> None:
                if self.project.settings.earcons_enabled:
                    try:
                        bm.api_play_earcon(bm.EarconRequest(kind="marker" if ok_val else "clip"))
                    except Exception as exc:
                        _LOGGER.debug("Erro ao reproduzir earcon da fila: %s", exc)
                self.announce(spoken_val, priority="polite")
                self.record_client_action(
                    "GENERATION_QUEUE_ITEM_DONE" if ok_val else "GENERATION_QUEUE_ITEM_FAILED",
                    spoken_val,
                    {
                        "line_id": job_val.line_id,
                        "kind": job_val.kind,
                        "force_new_take": job_val.force_new,
                        "remaining": rem_val,
                    },
                )
                if (
                    ok_val
                    and job_val.auto_play
                    and rem_val == 0
                    and self.project.selected_line_id == job_val.line_id
                    and not self.project.is_playing
                    and info_val
                ):
                    ln = info_val["line"]
                    dur = max(200, ln.end_ms - ln.start_ms)
                    self.start_playback(
                        cursor_ms=ln.start_ms,
                        duration_ms=dur,
                        mode="LINE_ONLY",
                        line_id=ln.id,
                        word_id=ln.words[0].id if ln.words else None,
                    )
                self._notify_state_change()

            self._dispatch_ui(_finish_job_ui)

    def announce_queue_status(self) -> str:
        with self._gen_lock:
            active = self.gen_active
            pending = len(self.gen_queue)
            total = self.gen_batch_total
            current = self.gen_done_count + 1
        if active is None and pending == 0:
            msg = "Fila de geração vazia."
        else:
            lbl = active.label if active else "aguardando"
            seg = " (trecho)" if active and active.kind == "segment" else ""
            tail = f"Faltam {pending} na fila." if pending > 0 else "É o último da fila."
            msg = f"Gerando {current} de {total}: {lbl}{seg}. {tail}"
        self.announce(msg)
        self.record_client_action(
            "GENERATION_QUEUE_STATUS",
            msg,
            {"pending": pending, "active_line_id": active.line_id if active else None},
        )
        return msg

    def get_queue_status_text(self) -> str:
        with self._gen_lock:
            active = self.gen_active
            pending = len(self.gen_queue)
            done = self.gen_done_count
            total = max(self.gen_batch_total, done + 1)
        if active is not None:
            tail = f" (+{pending} na fila)" if pending else ""
            return f"Gerando {done + 1} de {total}: {active.label}{tail}"
        return "Fila de geração vazia"

    # ---------- Operações de Projeto, Undo/Redo e Paleta ----------
    def create_new_project(self, title: str) -> Dict[str, Any]:
        res = bm.api_create_new_project(bm.ProjectCreateRequest(title=title))
        spoken = res.get("spoken") or (f"Novo projeto '{title}' criado." if res.get("ok") else f"Falha ao criar projeto '{title}'.")
        self.announce(spoken)
        if res.get("ok"):
            self.record_client_action(
                "PROJECT_CREATED",
                spoken,
                {"title": title, "filename": res.get("filename"), "project_id": self.project.id},
            )
        self._notify_state_change()
        return res

    def save_project(self, title: Optional[str] = None) -> Dict[str, Any]:
        current_title = title or self.project.title
        res = bm.api_save_project(
            bm.ProjectSaveRequest(
                title=title,
                selected_scene_id=self.project.selected_scene_id,
                selected_line_id=self.project.selected_line_id,
                selected_word_id=self.project.selected_word_id,
                cursor_ms=self.project.cursor_ms,
            )
        )
        spoken = res.get("spoken") or (f"Projeto '{current_title}' salvo." if res.get("ok", True) else f"Falha ao salvar '{current_title}'.")
        self.announce(spoken)
        self._notify_state_change()
        return res

    def open_project(self, filename: Optional[str] = None, project_id: Optional[str] = None, title: Optional[str] = None) -> Dict[str, Any]:
        label = title or filename or project_id or "projeto"
        res = bm.api_open_project(
            bm.ProjectOpenRequest(filename=filename, project_id=project_id, title=title)
        )
        spoken = res.get("spoken") or (f"Projeto '{label}' aberto com sucesso." if res.get("ok") else f"Falha ao abrir '{label}'.")
        self.announce(spoken)
        if res.get("ok"):
            self.record_client_action(
                "PROJECT_OPENED",
                spoken,
                {"project_id": project_id, "title": title, "filename": filename},
            )
        self._notify_state_change()
        return res

    def list_projects(self) -> List[Dict[str, Any]]:
        res = bm.api_list_projects()
        projects = res.get("projects", [])
        self.record_client_action(
            "PROJECT_LISTED",
            f"{len(projects)} projetos listados",
            {"count": len(projects)},
        )
        return projects

    def undo(self) -> Dict[str, Any]:
        res = bm.api_project_undo()
        if res.get("spoken"):
            self.announce(res["spoken"])
        self.record_client_action(
            "PROJECT_UNDO",
            res.get("spoken") or "Desfazer executado",
            {"undone_action": res.get("undone_action"), "undo_count": res.get("undo_count")},
        )
        self._notify_state_change()
        return res

    def redo(self) -> Dict[str, Any]:
        res = bm.api_project_redo()
        if res.get("spoken"):
            self.announce(res["spoken"])
        self.record_client_action(
            "PROJECT_REDO",
            res.get("spoken") or "Refazer executado",
            {"redone_action": res.get("undone_action"), "redo_count": res.get("redo_count")},
        )
        self._notify_state_change()
        return res

    def execute_natural_command(self, cmd: str) -> Dict[str, Any]:
        self.record_client_action(
            "COMMAND_PALETTE_EXECUTED",
            f"Comando executado da paleta: {cmd}",
            {"command": cmd},
        )
        res = bm.run_natural_command(bm.CommandRequest(command=cmd))
        if res.get("spoken"):
            self.announce(res["spoken"])
        self._notify_state_change()
        return res

    def inspect_vertical_moment(self) -> str:
        res = bm.inspect_moment(cursor_ms=self.project.cursor_ms)
        spoken = res.get("spoken") or f'Inspeção em {self.project.cursor_ms / 1000.0:.1f}s: Palavra "{self.find_selected_word_text()}".'
        self.announce(spoken)
        return spoken

    def request_mix_summary(self) -> str:
        res = bm.mix_health_summary()
        spoken = res.get("status_spoken") or "Resumo de Mixagem: -16.0 LUFS, margem de pico segura."
        self.announce(spoken)
        return spoken

    def sync_autosave_state(self) -> Dict[str, Any]:
        if not self.project.settings.auto_save_enabled or self.project.is_playing:
            return {"ok": False}
        res = bm.api_autosave_state_sync(
            bm.AutoSaveStateSyncRequest(
                selected_scene_id=self.project.selected_scene_id,
                selected_line_id=self.project.selected_line_id,
                selected_word_id=self.project.selected_word_id,
                cursor_ms=self.project.cursor_ms,
                smart_ducking_announcements=self.project.settings.smart_ducking_announcements,
                web_speech_fallback=self.project.settings.web_speech_fallback,
                earcons_enabled=self.project.settings.earcons_enabled,
                active_panel=self.active_panel,
            )
        )
        if res.get("ok"):
            self.last_autosave_time_str = time.strftime("%H:%M:%S")
        return res

    def anchor_sfx_file(
        self,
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
                word_id=word_id or self.project.selected_word_id,
                layer=layer,
                offset_ms=offset_ms,
                entry_mode=entry_mode,
                loop_scene=(layer in (StemLayer.AMBIENCE, StemLayer.MUSIC)),
                active_panel=self.active_panel,
            )
        )
        if res.get("spoken"):
            self.announce(res["spoken"])
        self._notify_state_change()
        return res

    def export_project(self, options: Dict[str, Any]) -> Dict[str, Any]:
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
            scene_id=options.get("scene_id") or self.project.selected_scene_id,
            active_panel=str(options.get("active_panel") or self.active_panel),
        )
        res = bm.export_project_endpoint(req)
        self._notify_state_change()
        return res

    def generate_sfx(self, options: Dict[str, Any]) -> Dict[str, Any]:
        raw_layer = options.get("layer", StemLayer.SFX)
        layer_enum = StemLayer.SFX
        for sl in StemLayer:
            if sl == raw_layer or sl.value.upper() == str(raw_layer).strip().upper() or sl.name.upper() == str(raw_layer).strip().upper():
                layer_enum = sl
                break
        req = bm.SfxGenerateRequest(
            prompt=str(options.get("prompt", "")).strip(),
            duration_seconds=options.get("duration_seconds"),
            prompt_influence=float(options.get("prompt_influence", 0.3)),
            loop=bool(options.get("loop", False)),
            layer=layer_enum,
            anchor_at_cursor=bool(options.get("anchor_at_cursor", False)),
            active_panel=str(options.get("active_panel") or self.active_panel),
        )
        res = bm.generate_sfx_endpoint(req)
        self._notify_state_change()
        return res
