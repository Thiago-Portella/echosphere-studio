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

PANEL_ORDER: List[str] = ["SCRIPT", "MIXER", "VST_RACK", "SETTINGS"]

PANEL_LABELS: Dict[str, str] = {
    "SCRIPT": "1. Roteiro Vivo & Direção de Diálogo",
    "MIXER": "2. Mixer de 4 Camadas",
    "VST_RACK": "3. Host Acessível de Plugins VST3",
    "SETTINGS": "4. Configurações & Modo Debug",
}

PANEL_HELP: Dict[str, str] = {
    "SCRIPT": (
        "Ajuda do Roteiro Vivo: Setas Cima e Baixo navegam entre Falas, atravessando as cenas. "
        "Setas Esquerda e Direita navegam Palavra por Palavra. Home e End vão ao início e fim da fala. "
        "Ctrl+Home e Ctrl+End vão ao início e fim da cena. Ctrl+Cima/Baixo salta entre Cenas. "
        "Alt+Cima e Alt+Baixo ajustam o volume em 1 dB (com Shift em 3 dB): sem seleção ajusta todas as falas do personagem atual; "
        "com seleção ativa ajusta apenas as falas ou palavras selecionadas. "
        "Alt+Esquerda e Alt+Direita ajustam a pausa dramática ou sobreposição antes da fala em 100ms (com Shift em 500ms) com prévia da transição. "
        "Alt+C abre o Gerenciador Estrutural de Cenas (Criar, Dividir cena na fala atual, Fundir, Renomear e Reordenar). "
        "Shift com Setas Esquerda, Direita, Home ou End seleciona palavras; Shift com Setas Cima, Baixo ou Ctrl+Home/End seleciona falas inteiras; "
        "colchetes também marcam início e fim. Escape remove a seleção; as setas sem Shift mantêm a seleção guardada. "
        "Espaço reproduz a fala atual a partir da palavra, ou só a seleção quando o cursor está dentro dela; Shift+Espaço toca a seleção em loop; "
        "Espaço de novo pausa no ponto exato. Ctrl+Espaço reproduz da palavra em diante. "
        "Tecla G gera a voz da fala; dentro de uma seleção de palavras regenera só o trecho e emenda no áudio; "
        "dentro de uma seleção de falas gera todas em lote, em segundo plano, com um bipe ao terminar cada uma. Shift+G grava um Novo Take. "
        "Tecla U informa a fila de geração. Insert insere falas depois da fala atual e Shift+Insert antes. "
        "Ctrl+Backspace apaga a fala atual ou as falas selecionadas com Ripple. "
        "Tecla F edita o texto e as tags de instrução entre colchetes, como sad ou whispers. Shift+F edita o nome do personagem. "
        "Tecla H lê os detalhes da fala: voz, volume, tags, tempo e fonte. "
        "Tecla V abre o Catálogo de Vozes a custo zero. Tecla Q alterna Rascunho e Estúdio. Tecla C consulta créditos. "
        "Tecla E, Shift+E, Ctrl+Tab ou Alt+2 abre o Gerenciador Unificado de Efeitos Sonoros da Cena (adicionar arquivo, gerar SFX IA, plugins VST do efeito, volume, pan, pre-roll, ripple/sobrepor e mute); "
        "Tab e Shift+Tab navegam pelos efeitos ancorados na cena e Shift+Delete remove o efeito ancorado da palavra atual. "
        "Tecla P ouve o Micro-Loop de Fronteira. Delete corta a palavra ou o trecho selecionado com Ripple. "
        "Tecla S muda a Pintura Acústica. Tecla Aplicações ou Shift+F10 abre o Menu de Contexto Nativo."
    ),
    "MIXER": (
        "Ajuda do Mixer de 4 Camadas: Setas Cima e Baixo escolhem entre Vozes, SFX, Ambiência e Música. "
        "Setas Esquerda e Direita ajustam o volume em dB. Tecla M alterna Mute e Tecla S alterna Solo da camada. "
        "Tecla D ativa ou desativa o Auto-Ducking Espectral e Shift+D abre a configuração fina de Ducking (atenuação, limiar, ataque e release). "
        "Tecla I alterna o Modo de Inspeção Vertical (Cima/Baixo = Volume, Esquerda/Direita = Pan). "
        "Tecla H lê o Resumo de Saúde da Mixagem (LUFS, Pico e Mascaramento Vocal)."
    ),
    "VST_RACK": (
        "Ajuda do Host de Plugins VST3: Tecla L alterna entre as Camadas (Vozes, SFX, Ambiência, Música). "
        "Tab alterna entre os plugins da cadeia. Alt+Cima e Alt+Baixo (ou colchetes) reordenam o plugin na cadeia e Delete remove o plugin. "
        "Tecla R restaura o parâmetro ao padrão de fábrica (Shift+R restaura todos do plugin). Tecla P abre os Presets de Cadeia de Plugins. "
        "Teclas 1 a 5 filtram os parâmetros por categoria semântica (0 para Todas, C para ciclar). "
        "Setas Cima e Baixo escolhem o parâmetro. Setas Esquerda e Direita alteram o valor com Auto-Gain Match automático. "
        "Tecla B alterna o Bypass do plugin. Tecla G dispara a Sonda de Compressão. Tecla S faz Solo da Banda de EQ para varredura de ressonâncias. "
        "Tecla A adiciona um novo plugin (Ctrl+A abre o catálogo pesquisável de 60 plugins)."
    ),
    "SETTINGS": (
        "Ajuda das Configurações, ElevenLabs e Modo Debug: Setas Cima e Baixo escolhem a opção e Enter ou Espaço alterna "
        "(Shift+Enter retrocede, Ctrl+Enter abre lista pesquisável). "
        "Você pode ligar o Modo Debug a qualquer momento com Ctrl+Shift+D, iniciar com a flag --debug ou marcar um bug instantâneo com F12."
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
            except Exception:
                pass
        try:
            import wx

            if wx.GetApp() is not None:
                wx.CallAfter(fn)
                return
        except Exception:
            pass
        fn()

    def _notify_state_change(self) -> None:
        self._sync_speaker_context()
        if self.on_state_change is not None:
            try:
                self.on_state_change()
            except Exception:
                pass

    def _on_caption_change(self, _text: str) -> None:
        if self.on_state_change is not None:
            try:
                self.on_state_change()
            except Exception:
                pass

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
        except Exception:
            pass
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
    def announce(
        self,
        message: str,
        priority: str = "assertive",
        assertive: Optional[bool] = None,
    ) -> str:
        if assertive is not None:
            priority = "assertive" if assertive else "polite"
        self._sync_speaker_context()
        return self.speaker.announce(
            message,
            priority=priority,
            active_panel=self.active_panel,
            cursor_ms=self.project.cursor_ms,
        )

    def silence_announcer(self) -> None:
        self.speaker.silence()

    def record_telemetry(
        self,
        category: str,
        summary: str,
        active_element_id: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
        panel: Optional[str] = None,
    ) -> None:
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
        if resolved_name in ("Control", "Shift", "Alt", "Meta", "WXR_CONTROL", "WXR_SHIFT", "WXR_ALT"):
            return
        mods: List[str] = []
        if ctrl:
            mods.append("Ctrl")
        if alt:
            mods.append("Alt")
        if shift:
            mods.append("Shift")
        combo = f"{'+'.join(mods)}+{resolved_name}" if mods else resolved_name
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
            self.announce(f"Painel alterado para: {PANEL_LABELS[panel_id]}.")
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
            except Exception:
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
                    except Exception:
                        pass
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
        self.announce(f"Criando novo projeto '{title}'...")
        res = bm.api_create_new_project(bm.ProjectCreateRequest(title=title))
        if res.get("spoken"):
            self.announce(res["spoken"])
        if res.get("ok"):
            self.record_client_action(
                "PROJECT_CREATED",
                res.get("spoken") or f"Novo projeto '{title}' criado.",
                {"title": title, "filename": res.get("filename"), "project_id": self.project.id},
            )
        self._notify_state_change()
        return res

    def save_project(self, title: Optional[str] = None) -> Dict[str, Any]:
        current_title = title or self.project.title
        self.announce(f"Projeto '{current_title}' salvo.")
        res = bm.api_save_project(
            bm.ProjectSaveRequest(
                title=title,
                selected_scene_id=self.project.selected_scene_id,
                selected_line_id=self.project.selected_line_id,
                selected_word_id=self.project.selected_word_id,
                cursor_ms=self.project.cursor_ms,
            )
        )
        if res.get("ok"):
            self.record_client_action(
                "PROJECT_SAVED",
                res.get("spoken") or f"Projeto '{current_title}' salvo.",
                {"title": current_title, "filename": res.get("filename")},
            )
        self._notify_state_change()
        return res

    def open_project(self, filename: Optional[str] = None, project_id: Optional[str] = None, title: Optional[str] = None) -> Dict[str, Any]:
        label = title or filename or project_id or "projeto"
        self.announce(f"Abrindo projeto '{label}'...")
        res = bm.api_open_project(
            bm.ProjectOpenRequest(filename=filename, project_id=project_id, title=title)
        )
        if res.get("spoken"):
            self.announce(res["spoken"])
        if res.get("ok"):
            self.record_client_action(
                "PROJECT_OPENED",
                res.get("spoken") or f"Projeto '{label}' aberto com sucesso.",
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
        self.announce(f"Executando: {cmd}...")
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
