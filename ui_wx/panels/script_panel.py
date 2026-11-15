# Role: controller
"""Painel 1: Roteiro Vivo & Direção de Diálogo (`Alt+1`) em wxPython.

Usa um `wx.ListCtrl` nativo (`#script-timeline-focus-zone`) com interceptação de `EVT_KEY_DOWN`
para bloquear a busca incremental padrão do Windows por letra e entregar 100% dos atalhos
de 1 tecla, navegação contínua entre cenas, navegação palavra-a-palavra, seleção em 2 níveis,
silêncio cirúrgico em escuta crítica (`P`, `Alt+Setas`), Menu de Contexto Nativo (`AppsKey` / `Shift+F10`)
e painel visual de Forma de Onda (`WaveformCanvas`) invisível para o leitor de telas.
"""

from __future__ import annotations

import math
from typing import Any, Callable, Dict, List, Optional, Tuple
import wx

import backend.main as bm
from backend.models.project import SpatialPreset, StemLayer
from ui_wx.controller import GenJob, StudioController
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog, CycleDropdownItem
from ui_wx.dialogs.jump_dialog import JumpDirectDialog
from ui_wx.dialogs.project_dialogs import (
    ImportAudioDialog,
    InsertLinesDialog,
    LineEditDialog,
    PasteScriptDialog,
    SpeakerEditDialog,
)
from ui_wx.dialogs.scene_events_dialog import SceneEventsManagerDialog
from ui_wx.dialogs.scene_manager_dialog import SceneManagerDialog
from ui_wx.dialogs.unified_search_dialog import UnifiedSearchDialog
from ui_wx.dialogs.voice_catalog_dialog import VoiceCatalogDialog
from ui_wx.dialogs.voice_tracks_dialog import VoiceTracksDialog
from ui_wx.script_text import (
    extract_audio_tags,
    format_seconds,
    get_line_speakers,
    strip_audio_tags,
)

QUALITY_OPTIONS: List[CycleDropdownItem] = [
    CycleDropdownItem(
        id="DRAFT_FLASH",
        label="Modo Rascunho Eleven v4 Turbo",
        description="0.5x créditos por caractere, síntese rápida com Audio Tags de emoção",
    ),
    CycleDropdownItem(
        id="STUDIO_V3",
        label="Modo Estúdio Dramático Eleven v4",
        description="1x crédito por caractere, fidelidade máxima com Audio Tags de emoção",
    ),
]

CHORUS_ALIGN_OPTIONS: List[CycleDropdownItem] = [
    CycleDropdownItem(
        id="PHRASES",
        label="Técnica 1 — Alinhamento por Frases e Pontuação",
        description="Ajusta micro-pausas nas respirações antes de cada frase, mantendo 100% da velocidade natural",
    ),
    CycleDropdownItem(
        id="SUBBLOCKS",
        label="Técnica 3 — Alinhamento por Sub-blocos Curtos (2 a 3 palavras)",
        description="Sincroniza o ataque a cada 2 ou 3 palavras nos cruzamentos por zero de menor energia, sem time-stretch",
    ),
    CycleDropdownItem(
        id="ORIGINAL",
        label="Original — Sem alinhamento de coro",
        description="Restaura os takes originais com a cadência independente de cada personagem",
    ),
]

DEFAULT_SPATIAL_PRESETS: List[Dict[str, str]] = [
    {"id": "CENTER_CLOSE", "label": "Centro Próximo (Intimista)"},
    {"id": "LEFT_CLOSE", "label": "Esquerda Próxima (Teatro)"},
    {"id": "RIGHT_CLOSE", "label": "Direita Próxima (Teatro)"},
    {"id": "CINEMATIC_WIDE", "label": "Panorâmico Amplo (Cinematográfico)"},
]

MARKER_NAMES: Dict[str, Tuple[str, str]] = {
    "BREATH": ("respiração", "respirações"),
    "MOUTH_CLICK": ("clique", "cliques"),
    "TRANSIENT": ("transiente", "transientes"),
    "LONG_PAUSE": ("pausa longa", "pausas longas"),
    "CLIPPING": ("pico", "picos"),
}


class WaveformCanvas(wx.Panel):
    """Painel visual de forma de onda e palavras da fala ativa (invisível ao NVDA, clique move o cursor)."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        on_word_clicked: Callable[[int], None],
    ) -> None:
        super().__init__(parent, size=(-1, 78), style=wx.BORDER_NONE)
        self.controller = controller
        self.on_word_clicked = on_word_clicked
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.Bind(wx.EVT_PAINT, self._on_paint)
        self.Bind(wx.EVT_LEFT_DOWN, self._on_left_down)

    def AcceptsFocus(self) -> bool:
        return False

    def AcceptsFocusFromKeyboard(self) -> bool:
        return False

    def _on_left_down(self, event: wx.MouseEvent) -> None:
        info = self.controller.find_line_info()
        if not info:
            return
        ln = info["line"]
        words = ln.words or []
        if not words:
            return
        w_px = max(1, self.GetClientSize().width)
        ratio = max(0.0, min(1.0, event.GetX() / float(w_px)))
        idx = min(len(words) - 1, int(ratio * len(words)))
        self.on_word_clicked(idx)

    def _on_paint(self, _event: wx.PaintEvent) -> None:
        dc = wx.AutoBufferedPaintDC(self)
        sz = self.GetClientSize()
        dc.SetBackground(wx.Brush(wx.Colour(15, 23, 42)))
        dc.Clear()

        info = self.controller.find_line_info()
        if not info:
            return
        ln = info["line"]
        words = ln.words or []
        if not words:
            return

        w_total = max(1, sz.width)
        h_total = max(1, sz.height)
        mid_y = h_total // 2

        # Desenha barras sintéticas da envoltória + caixas das palavras
        n_words = len(words)
        slot_w = w_total / float(n_words)
        sel_word_id = self.controller.project.selected_word_id

        for i, w in enumerate(words):
            x0 = int(i * slot_w)
            x1 = int((i + 1) * slot_w) - 2
            bw = max(8, x1 - x0)
            is_cur = w.id == sel_word_id

            if is_cur:
                dc.SetBrush(wx.Brush(wx.Colour(30, 58, 138)))
                dc.SetPen(wx.Pen(wx.Colour(251, 191, 36), 2))
            else:
                dc.SetBrush(wx.Brush(wx.Colour(30, 41, 59)))
                dc.SetPen(wx.Pen(wx.Colour(51, 65, 85), 1))
            dc.DrawRoundedRectangle(x0 + 1, 6, bw, h_total - 12, 4)

            # Mini barra de energia no fundo do bloco
            amp = min(h_total // 3, 8 + ((hash(w.text) % 5) * 3))
            dc.SetPen(wx.Pen(wx.Colour(56, 189, 248) if is_cur else wx.Colour(100, 116, 139), 2))
            dc.DrawLine(x0 + bw // 2, mid_y - amp // 2, x0 + bw // 2, mid_y + amp // 2)

            dc.SetTextForeground(wx.Colour(254, 243, 199) if is_cur else wx.Colour(226, 232, 240))
            dc.DrawText(w.text[:14], x0 + 5, mid_y - 8)


class ScriptTimelinePanel(wx.Panel):
    """Aba 1 (`Alt+1`): Roteiro Vivo & Direção de Diálogo."""

    def __init__(self, parent: wx.Window, controller: StudioController) -> None:
        super().__init__(parent)
        self.controller = controller

        self.scene_idx: int = 0
        self.line_idx: int = 0
        self.word_idx: int = 0
        self.marker_idx: int = -1
        self.spatial_idx: int = 0
        self.last_voice_by_speaker: Dict[str, str] = {}

        # Seleção em 2 níveis:
        # {'kind': 'words', 'line_id': ..., 'anchor_word_id': ..., 'focus_word_id': ...}
        # ou {'kind': 'lines', 'anchor_line_id': ..., 'focus_line_id': ...}
        self.selection: Optional[Dict[str, Any]] = None
        self.pending_anchor: Optional[Dict[str, str]] = None
        self._suppress_list_select_event: bool = False
        self.cached_search_matches: List[Dict[str, Any]] = []
        self.cached_search_idx: int = 0

        self._build_ui()
        self.sync_from_project()

    def _build_ui(self) -> None:
        sizer = wx.BoxSizer(wx.VERTICAL)

        self.lbl_scene_banner = wx.StaticText(
            self,
            label="Cena 1 — Roteiro Vivo (Setas Cima/Baixo=Falas, Esq/Dir=Palavras, G=Gerar Voz, V=Catálogo, F=Editar, H=Detalhes)",
        )
        font = self.lbl_scene_banner.GetFont()
        font.MakeBold()
        self.lbl_scene_banner.SetFont(font)
        sizer.Add(self.lbl_scene_banner, 0, wx.ALL | wx.EXPAND, 8)

        self.list_ctrl = wx.ListCtrl(
            self,
            style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN | wx.WANTS_CHARS,
            name="Roteiro Vivo — Lista de Falas",
        )
        self.list_ctrl.InsertColumn(0, "#", width=48)
        self.list_ctrl.InsertColumn(1, "Cena", width=150)
        self.list_ctrl.InsertColumn(2, "Personagem", width=130)
        self.list_ctrl.InsertColumn(3, "Texto da Fala", width=390)
        self.list_ctrl.InsertColumn(4, "Tags", width=110)
        self.list_ctrl.InsertColumn(5, "Voz Escalada", width=140)
        self.list_ctrl.InsertColumn(6, "Volume", width=75)
        self.list_ctrl.InsertColumn(7, "Tempo", width=95)
        sizer.Add(self.list_ctrl, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

        self.lbl_word_strip = wx.StaticText(
            self,
            label="Palavra atual: —",
        )
        sizer.Add(self.lbl_word_strip, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 6)

        self.waveform = WaveformCanvas(self, self.controller, on_word_clicked=self._on_waveform_word_clicked)
        sizer.Add(self.waveform, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

        self.SetSizer(sizer)

        self.list_ctrl.Bind(wx.EVT_KEY_DOWN, self._on_key_down)
        self.list_ctrl.Bind(wx.EVT_CHAR, self._on_char_block_typeahead)
        self.list_ctrl.Bind(wx.EVT_CONTEXT_MENU, self._on_context_menu)
        self.list_ctrl.Bind(wx.EVT_LIST_ITEM_SELECTED, self._on_mouse_item_selected)

    def focus_main_control(self) -> None:
        self.controller.record_focus_change("script-timeline-focus-zone", "SCRIPT")
        self.list_ctrl.SetFocus()

    def _on_char_block_typeahead(self, event: wx.KeyEvent) -> None:
        """Bloqueia a busca incremental nativa do Win32 ListCtrl ao pressionar letras de comando."""
        code = event.GetKeyCode()
        if 32 <= code <= 126 and not event.ControlDown() and not event.AltDown():
            return
        event.Skip()

    def _on_waveform_word_clicked(self, w_idx: int) -> None:
        cur_line = self.current_line
        cur_scene = self.current_scene
        if not cur_line or not cur_scene or not (0 <= w_idx < len(cur_line.words)):
            return
        self.move_to_word(w_idx)
        w = cur_line.words[w_idx]
        self.controller.announce(f'Cursor movido pela tela: {cur_line.speaker}, palavra "{w.text}".')
        self.focus_main_control()

    def _on_mouse_item_selected(self, event: wx.ListEvent) -> None:
        if self._suppress_list_select_event:
            return
        g_idx = event.GetIndex()
        flat = self.controller.get_flat_lines()
        if 0 <= g_idx < len(flat) and g_idx != self.current_global_idx:
            self.move_to_global(g_idx)
            f = flat[g_idx]
            self.controller.announce(
                f"Cursor movido pela tela: {self.line_announcement(f['line'], f['l_idx'], len(f['scene'].lines), f['scene'])}"
            )
            self.focus_main_control()

    # ---------- Propriedades de Posição ----------
    @property
    def all_scenes(self) -> List[Any]:
        return self.controller.get_all_scenes()

    @property
    def flat_lines(self) -> List[Dict[str, Any]]:
        return self.controller.get_flat_lines()

    @property
    def current_scene(self) -> Optional[Any]:
        scenes = self.all_scenes
        if not scenes:
            return None
        return scenes[min(len(scenes) - 1, max(0, self.scene_idx))]

    @property
    def current_line(self) -> Optional[Any]:
        sc = self.current_scene
        if not sc or not sc.lines:
            return None
        return sc.lines[min(len(sc.lines) - 1, max(0, self.line_idx))]

    @property
    def current_word(self) -> Optional[Any]:
        ln = self.current_line
        if not ln or not ln.words:
            return None
        return ln.words[min(len(ln.words) - 1, max(0, self.word_idx))]

    @property
    def current_global_idx(self) -> int:
        ln = self.current_line
        if not ln:
            return -1
        for i, f in enumerate(self.flat_lines):
            if f["line"].id == ln.id:
                return i
        return -1

    def global_index_of(self, line_id: Optional[str]) -> int:
        if not line_id:
            return -1
        for i, f in enumerate(self.flat_lines):
            if f["line"].id == line_id:
                return i
        return -1

    def sync_from_project(self) -> None:
        proj = self.controller.project
        scenes = self.all_scenes
        flat = self.flat_lines

        sc_idx = next((i for i, s in enumerate(scenes) if s.id == proj.selected_scene_id), 0)
        ln_idx = -1
        if 0 <= sc_idx < len(scenes):
            ln_idx = next((i for i, l in enumerate(scenes[sc_idx].lines) if l.id == proj.selected_line_id), -1)
        if ln_idx < 0:
            found = next((f for f in flat if f["line"].id == proj.selected_line_id), None)
            if found:
                sc_idx = found["s_idx"]
                ln_idx = found["l_idx"]
            else:
                ln_idx = 0

        self.scene_idx = max(0, sc_idx)
        self.line_idx = max(0, ln_idx)
        ln = self.current_line
        if ln and ln.words:
            w_idx = next((i for i, w in enumerate(ln.words) if w.id == proj.selected_word_id), 0)
            self.word_idx = max(0, w_idx)
        else:
            self.word_idx = 0

        self._refresh_ui()

    def _refresh_ui(self) -> None:
        flat = self.flat_lines
        cur_g = self.current_global_idx
        self._suppress_list_select_event = True
        self.list_ctrl.Freeze()
        try:
            if self.list_ctrl.GetItemCount() != len(flat):
                self.list_ctrl.DeleteAllItems()
                for idx in range(len(flat)):
                    self.list_ctrl.InsertItem(idx, str(idx + 1))

            for idx, f in enumerate(flat):
                ln = f["line"]
                sc = f["scene"]
                tags = ", ".join(extract_audio_tags(ln.text))
                voice = self.get_speaker_cast_label(ln.speaker)
                gain_db = float(getattr(ln, "gain_db", 0.0) or 0.0)
                time_str = f"{format_seconds(ln.start_ms)}–{format_seconds(ln.end_ms)}"

                self.list_ctrl.SetItem(idx, 0, f"{f['l_idx'] + 1}/{len(sc.lines)}")
                self.list_ctrl.SetItem(idx, 1, sc.title)
                self.list_ctrl.SetItem(idx, 2, ln.speaker)
                self.list_ctrl.SetItem(idx, 3, strip_audio_tags(ln.text) or "(fala vazia)")
                self.list_ctrl.SetItem(idx, 4, tags or "—")
                self.list_ctrl.SetItem(idx, 5, voice)
                self.list_ctrl.SetItem(idx, 6, f"{gain_db:+.1f} dB")
                self.list_ctrl.SetItem(idx, 7, time_str)

            if 0 <= cur_g < len(flat):
                self.list_ctrl.SetItemState(
                    cur_g,
                    wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED,
                    wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED,
                )
                self.list_ctrl.EnsureVisible(cur_g)
        finally:
            self.list_ctrl.Thaw()
            self._suppress_list_select_event = False

        sc = self.current_scene
        ln = self.current_line
        w = self.current_word
        res_sel = self.resolve_selection(self.selection)
        sel_txt = f" | Seleção ativa: {self.describe_selection(res_sel)}" if res_sel else ""

        if sc and ln:
            self.lbl_scene_banner.SetLabel(
                f"{sc.title} (Ambiente: {sc.environment_preset}) · Fala {self.line_idx + 1} de {len(sc.lines)} · {ln.speaker}{sel_txt}"
            )
            words_preview = " ".join(
                f"[{tok.text.upper()}]" if (w and tok.id == w.id) else tok.text
                for tok in (ln.words or [])
            )
            self.lbl_word_strip.SetLabel(
                f'Palavra selecionada ({self.word_idx + 1}/{len(ln.words)}): "{w.text if w else ""}"  —  {words_preview}'
            )
        self.waveform.Refresh()

    # ---------- Resolução de Seleção em 2 Níveis ----------
    def resolve_selection(self, sel: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not sel:
            return None
        flat = self.flat_lines
        if sel.get("kind") == "words":
            f = next((x for x in flat if x["line"].id == sel.get("line_id")), None)
            if not f:
                return None
            words = f["line"].words
            ia = next((i for i, w in enumerate(words) if w.id == sel.get("anchor_word_id")), -1)
            ib = next((i for i, w in enumerate(words) if w.id == sel.get("focus_word_id")), -1)
            if ia < 0 or ib < 0:
                return None
            a, b = min(ia, ib), max(ia, ib)
            sw = words[a : b + 1]
            return {
                "kind": "words",
                "line": f["line"],
                "scene": f["scene"],
                "a": a,
                "b": b,
                "start_ms": sw[0].start_ms,
                "end_ms": sw[-1].end_ms,
                "text": " ".join(w.text for w in sw),
            }
        ga0 = self.global_index_of(sel.get("anchor_line_id"))
        gb0 = self.global_index_of(sel.get("focus_line_id"))
        if ga0 < 0 or gb0 < 0:
            return None
        ga, gb = min(ga0, gb0), max(ga0, gb0)
        rng = flat[ga : gb + 1]
        return {
            "kind": "lines",
            "ga": ga,
            "gb": gb,
            "start_ms": rng[0]["line"].start_ms,
            "end_ms": rng[-1]["line"].end_ms,
            "line_ids": [r["line"].id for r in rng],
        }

    def is_inside_selection(self, g: int, w: int, res: Optional[Dict[str, Any]] = None) -> bool:
        resolved = res if res is not None else self.resolve_selection(self.selection)
        if not resolved or g < 0:
            return False
        if resolved["kind"] == "lines":
            return resolved["ga"] <= g <= resolved["gb"]
        flat = self.flat_lines
        if g >= len(flat):
            return False
        f = flat[g]
        return bool(f["line"].id == resolved["line"].id and resolved["a"] <= w <= resolved["b"])

    def selection_note(self, before_inside: bool, after_inside: bool) -> str:
        resolved = self.resolve_selection(self.selection)
        if not resolved or before_inside == after_inside:
            return ""
        return " (dentro da seleção)" if after_inside else " (fora da seleção)"

    def apply_selection(self, next_sel: Optional[Dict[str, Any]], telemetry_category: str) -> Optional[Dict[str, Any]]:
        self.selection = next_sel
        res = self.resolve_selection(next_sel)
        if res:
            bm.set_script_selection(
                bm.ScriptSelectionRequest(start_ms=int(res["start_ms"]), end_ms=int(res["end_ms"]), clear=False)
            )
            summary = (
                f'Seleção de palavras: "{res["text"]}" ({res["b"] - res["a"] + 1} palavras)'
                if res["kind"] == "words"
                else f"Seleção de falas: {res['gb'] - res['ga'] + 1} falas"
            )
            self.controller.record_client_action(
                telemetry_category,
                summary,
                {"kind": res["kind"], "start_ms": res["start_ms"], "end_ms": res["end_ms"]},
                panel="SCRIPT",
            )
        else:
            bm.set_script_selection(bm.ScriptSelectionRequest(clear=True))
        self._refresh_ui()
        return res

    def describe_selection(self, res: Optional[Dict[str, Any]]) -> str:
        if not res:
            return ""
        if res["kind"] == "words":
            n = res["b"] - res["a"] + 1
            return f'seleção: "{res["text"]}" ({n} {"palavra" if n == 1 else "palavras"})'
        n = res["gb"] - res["ga"] + 1
        return f"{n} {'fala selecionada' if n == 1 else 'falas selecionadas'}"

    # ---------- Formatação de Anúncios (Verbosidade Enxuta — Regra 2) ----------
    def get_anchored_events_for_word(self, word_id: Optional[str]) -> List[Any]:
        sc = self.current_scene
        if not word_id or not sc:
            return []
        return [e for e in sc.scene_events if e.anchor_word_id == word_id]

    def get_speaker_cast_label(self, speaker: str) -> str:
        cast = self.controller.project.voice_cast.get((speaker or "").upper())
        if not cast:
            return "Voz Padrão"
        return str(cast.voice_name).split("(")[0].strip()

    def get_editor_notes_spoken(self, ln: Any) -> str:
        notes = [n.strip() for n in (getattr(ln, "editor_notes", None) or []) if n and n.strip()]
        return f" Comentário do editor: {'; '.join(notes)}." if notes else ""

    def get_line_track_notes(self, ln: Any) -> str:
        if not ln:
            return ""
        tracks = getattr(ln, "voice_tracks", None) or []
        total_tracks = len(tracks)
        enabled_tracks = [t for t in tracks if getattr(t, "enabled", True)]
        is_multi = bool(getattr(ln, "is_multi_track", False) or total_tracks > 1)
        take_mode = getattr(ln, "take_mode", "SIMULTANEOUS")
        is_exclusive = take_mode in ("EXCLUSIVE", "TAKE_EXCLUSIVE")
        active_idx = next((i for i, t in enumerate(tracks) if getattr(t, "id", None) == getattr(ln, "active_track_id", None)), 0)
        has_overdub = any(str(getattr(t, "source_type", "")).lower() in ("mic", "microphone") for t in tracks)
        track_note = (
            f" [Take {active_idx + 1} de {total_tracks}]"
            if (is_multi and is_exclusive)
            else f" [{len(enabled_tracks)} de {total_tracks} camadas ativas]"
            if is_multi
            else ""
        )
        overdub_note = " [contém overdub]" if has_overdub else ""
        return f"{track_note}{overdub_note}"

    def line_announcement(
        self,
        ln: Any,
        idx_in_scene: int,
        total_in_scene: int,
        scene: Optional[Any],
        prev_line: Optional[Any] = None,
    ) -> str:
        spoken = strip_audio_tags(ln.text) or "fala vazia"
        out = f"{ln.speaker}: {spoken} ({idx_in_scene + 1} de {total_in_scene})"
        out += self.get_line_track_notes(ln)
        tags = ", ".join(extract_audio_tags(ln.text))
        prev_tags = ", ".join(extract_audio_tags(prev_line.text)) if prev_line else ""
        if tags and tags != prev_tags:
            out += f". Tags: {tags}"
        spk_key = ln.speaker.upper()
        voice = self.get_speaker_cast_label(ln.speaker)
        if self.last_voice_by_speaker.get(spk_key) != voice:
            self.last_voice_by_speaker[spk_key] = voice
            out += f". Voz: {voice}"
        sfx_count = (
            len([ev for ev in scene.scene_events if any(w.id == ev.anchor_word_id for w in ln.words)])
            if scene
            else 0
        )
        if sfx_count > 0:
            out += f" ({sfx_count} efeitos ancorados)"
        out += "."
        out += self.get_editor_notes_spoken(ln)
        return out

    def line_details(self, ln: Any, idx_in_scene: int, total_in_scene: int, scene: Optional[Any]) -> str:
        tags = extract_audio_tags(ln.text)
        voice = self.get_speaker_cast_label(ln.speaker)
        self.last_voice_by_speaker[ln.speaker.upper()] = voice
        sfx = (
            [ev for ev in scene.scene_events if any(w.id == ev.anchor_word_id for w in ln.words)]
            if scene
            else []
        )
        gain_db = float(getattr(ln, "gain_db", 0.0) or 0.0)
        gain_sign = "+" if gain_db >= 0 else ""
        parts = [
            f"Detalhes da fala {idx_in_scene + 1} de {total_in_scene}{f', {scene.title}' if scene else ''}",
            f"Personagem {ln.speaker}, voz {voice}",
            f"Volume: {gain_sign}{gain_db:.1f} dB",
            f"Tags de instrução: {', '.join(tags) if tags else 'nenhuma'}",
            f"De {format_seconds(ln.start_ms)} a {format_seconds(ln.end_ms)}",
        ]
        if scene and idx_in_scene > 0 and idx_in_scene < len(scene.lines):
            prev_ln = scene.lines[idx_in_scene - 1]
            gap_ms = int(ln.start_ms) - int(prev_ln.end_ms)
            if gap_ms < 0:
                parts.append(f"Sobreposição com fala anterior: {gap_ms / 1000.0:.2f}s ({gap_ms}ms)")
            else:
                parts.append(f"Pausa antes da fala: +{gap_ms / 1000.0:.2f}s (+{gap_ms}ms)")
        elif getattr(ln, "timing_explicitly_set", False):
            c_gap = int(getattr(ln, "custom_gap_ms", 0) or 0)
            parts.append(f"Pausa inicial antes da fala: +{c_gap / 1000.0:.2f}s (+{c_gap}ms)")
        parts.extend(
            [
                f"Fonte do áudio: {getattr(ln, 'generation_source', None) or 'sem áudio gerado'}",
                f"{len(strip_audio_tags(ln.text))} caracteres",
            ]
        )
        tracks = self.get_line_track_notes(ln).strip()
        if tracks:
            parts.append(tracks)
        chorus_mode = getattr(ln, "chorus_alignment_mode", None)
        if chorus_mode == "PHRASES":
            parts.append("Coro alinhado: Técnica 1 (Frases e Pontuação)")
        elif chorus_mode == "SUBBLOCKS":
            parts.append("Coro alinhado: Técnica 3 (Sub-blocos curtos)")
        if sfx:
            sfx_descs = [
                f"{s.name} ({abs(int(getattr(s, 'offset_ms', 0) or 0)) / 1000.0:.1f}s antes)"
                if int(getattr(s, "offset_ms", 0) or 0) < 0
                else s.name
                for s in sfx
            ]
            parts.append(f"Efeitos ancorados: {', '.join(sfx_descs)}")
        return f"{'. '.join(parts)}.{self.get_editor_notes_spoken(ln)}"

    def word_announcement(self, w_idx: int) -> str:
        ln = self.current_line
        if not ln or not (0 <= w_idx < len(ln.words)):
            return ""
        w = ln.words[w_idx]
        anchored = self.get_anchored_events_for_word(w.id)
        if anchored:
            labels = [
                f"{a.name} ({abs(int(getattr(a, 'offset_ms', 0) or 0)) / 1000.0:.1f}s antes)"
                if int(getattr(a, "offset_ms", 0) or 0) < 0
                else a.name
                for a in anchored
            ]
            sfx_label = f". Âncora ativa: {', '.join(labels)}"
        else:
            sfx_label = ""
        return f"{w.text}{sfx_label}"

    # ---------- Movimentação de Fala e Palavra ----------
    def move_to_global(self, g: int) -> None:
        flat = self.flat_lines
        if not (0 <= g < len(flat)):
            return
        f = flat[g]
        self.scene_idx = f["s_idx"]
        self.line_idx = f["l_idx"]
        self.word_idx = 0
        self.marker_idx = -1
        first_w = f["line"].words[0] if f["line"].words else None
        self.controller.select_word_cursor(
            first_w.id if first_w else "",
            first_w.start_ms if first_w else f["line"].start_ms,
            f["line"].id,
            f["scene"].id,
        )
        self._refresh_ui()

    def move_to_word(self, w_idx: int) -> None:
        ln = self.current_line
        sc = self.current_scene
        if not ln or not sc or not (0 <= w_idx < len(ln.words)):
            return
        self.word_idx = w_idx
        w = ln.words[w_idx]
        self.controller.select_word_cursor(w.id, w.start_ms, ln.id, sc.id)
        self._refresh_ui()

    def announce_line_at(self, g: int, prefix: str = "", suffix: str = "", prev_line: Optional[Any] = None) -> None:
        flat = self.flat_lines
        if not (0 <= g < len(flat)):
            return
        f = flat[g]
        self.controller.announce(
            f"{prefix}{self.line_announcement(f['line'], f['l_idx'], len(f['scene'].lines), f['scene'], prev_line)}{suffix}"
        )

    # ---------- Manipulador de Teclas do Roteiro Vivo ----------
    def _on_key_down(self, event: wx.KeyEvent) -> None:
        self.handle_key_event(
            key_code=event.GetKeyCode(),
            unicode_key=event.GetUnicodeKey(),
            ctrl=event.ControlDown(),
            alt=event.AltDown(),
            shift=event.ShiftDown(),
            is_repeat=event.IsAutoRepeat(),
            raw_event=event,
        )

    def handle_key_event(
        self,
        key_code: int,
        unicode_key: int = 0,
        ctrl: bool = False,
        alt: bool = False,
        shift: bool = False,
        is_repeat: bool = False,
        raw_event: Optional[wx.KeyEvent] = None,
    ) -> bool:
        """Processa teclas do Roteiro Vivo. Retorna True se consumiu a tecla."""
        ch = chr(unicode_key).lower() if unicode_key and 32 <= unicode_key <= 126 else ""
        if not ch and 32 <= key_code <= 126:
            ch = chr(key_code).lower()

        cur_line = self.current_line
        cur_scene = self.current_scene
        cur_word = self.current_word
        words = cur_line.words if cur_line else []
        lines = cur_scene.lines if cur_scene else []
        flat = self.flat_lines
        cur_g = self.current_global_idx
        resolved = self.resolve_selection(self.selection)
        inside = self.is_inside_selection(cur_g, self.word_idx, resolved)

        # 1. Seleção: Shift + Esquerda/Direita (Palavras)
        if shift and not ctrl and not alt and key_code in (wx.WXK_RIGHT, wx.WXK_LEFT):
            if not cur_line or not words:
                return True
            step = 1 if key_code == wx.WXK_RIGHT else -1
            same_sel = (
                self.selection
                if (self.selection and self.selection.get("kind") == "words" and self.selection.get("line_id") == cur_line.id)
                else None
            )
            anchor_id = same_sel["anchor_word_id"] if same_sel else (words[self.word_idx].id if self.word_idx < len(words) else words[0].id)
            next_w = max(0, min(len(words) - 1, self.word_idx + step)) if same_sel else self.word_idx
            final_w = next_w if same_sel else max(0, min(len(words) - 1, self.word_idx + step))
            final_sel = {
                "kind": "words",
                "line_id": cur_line.id,
                "anchor_word_id": anchor_id,
                "focus_word_id": words[final_w].id,
            }
            self.move_to_word(final_w)
            res = self.apply_selection(final_sel, "SELECTION_EXTEND" if same_sel else "SELECTION_START")
            self.controller.announce(f'"{words[final_w].text}" — {self.describe_selection(res)}')
            return True

        # 2. Seleção: Shift + Cima/Baixo (Falas inteiras)
        if shift and not ctrl and not alt and key_code in (wx.WXK_DOWN, wx.WXK_UP):
            if not cur_line or cur_g < 0:
                return True
            step = 1 if key_code == wx.WXK_DOWN else -1
            line_sel = self.selection if (self.selection and self.selection.get("kind") == "lines") else None
            anchor_id = line_sel["anchor_line_id"] if line_sel else cur_line.id
            next_g = max(0, min(len(flat) - 1, cur_g + step))
            next_sel = {"kind": "lines", "anchor_line_id": anchor_id, "focus_line_id": flat[next_g]["line"].id}
            if next_g != cur_g:
                self.move_to_global(next_g)
            res = self.apply_selection(next_sel, "SELECTION_EXTEND" if line_sel else "SELECTION_START")
            f = flat[next_g]
            edge = ("Fim do roteiro. " if step > 0 else "Início do roteiro. ") if next_g == cur_g else ""
            self.controller.announce(
                f"{edge}{f['line'].speaker}: {strip_audio_tags(f['line'].text)} — {self.describe_selection(res)}."
            )
            return True

        # 3. Seleção: Shift + Home / End (até início / fim da fala)
        if shift and not ctrl and not alt and key_code in (wx.WXK_HOME, wx.WXK_END):
            if is_repeat or not cur_line or not words:
                return True
            same_sel = (
                self.selection
                if (self.selection and self.selection.get("kind") == "words" and self.selection.get("line_id") == cur_line.id)
                else None
            )
            anchor_id = same_sel["anchor_word_id"] if same_sel else (words[self.word_idx].id if self.word_idx < len(words) else words[0].id)
            final_w = 0 if key_code == wx.WXK_HOME else len(words) - 1
            final_sel = {
                "kind": "words",
                "line_id": cur_line.id,
                "anchor_word_id": anchor_id,
                "focus_word_id": words[final_w].id,
            }
            self.move_to_word(final_w)
            res = self.apply_selection(final_sel, "SELECTION_EXTEND" if same_sel else "SELECTION_START")
            self.controller.announce(f'"{words[final_w].text}" — {self.describe_selection(res)}')
            return True

        # 4. Seleção: Ctrl + Shift + Home / End (até início / fim da cena)
        if ctrl and shift and not alt and key_code in (wx.WXK_HOME, wx.WXK_END):
            if is_repeat or not cur_scene or not lines or not cur_line:
                return True
            line_sel = self.selection if (self.selection and self.selection.get("kind") == "lines") else None
            anchor_id = line_sel["anchor_line_id"] if line_sel else cur_line.id
            target_l_idx = 0 if key_code == wx.WXK_HOME else len(lines) - 1
            target_line = lines[target_l_idx]
            target_w_idx = max(0, len(target_line.words) - 1) if key_code == wx.WXK_END else 0
            target_w = target_line.words[target_w_idx] if target_line.words else None
            self.line_idx = target_l_idx
            self.word_idx = target_w_idx
            self.marker_idx = -1
            self.controller.select_word_cursor(
                target_w.id if target_w else "",
                target_w.start_ms if target_w else target_line.start_ms,
                target_line.id,
                cur_scene.id,
            )
            next_sel = {"kind": "lines", "anchor_line_id": anchor_id, "focus_line_id": target_line.id}
            res = self.apply_selection(next_sel, "SELECTION_EXTEND" if line_sel else "SELECTION_START")
            edge = f"Início da {cur_scene.title}. " if key_code == wx.WXK_HOME else f"Fim da {cur_scene.title}. "
            self.controller.announce(
                f"{edge}{target_line.speaker}: {strip_audio_tags(target_line.text)} — {self.describe_selection(res)}."
            )
            return True

        # 5. Escape: Limpa a seleção (Regra 1)
        if key_code == wx.WXK_ESCAPE and not ctrl and not alt:
            if self.selection or self.pending_anchor:
                self.pending_anchor = None
                self.apply_selection(None, "SELECTION_CLEARED")
                self.controller.announce("Seleção removida.")
            else:
                self.controller.announce("Nenhuma seleção ativa.")
            return True

        # 6. Espaço / Shift+Espaço / Ctrl+Espaço: Play/Pause, Seleção em Loop ou História Contínua
        if key_code == wx.WXK_SPACE and not alt:
            if is_repeat:
                return True
            if self.controller.is_currently_playing():
                self.controller.pause_playback()
                return True
            loop = bool(shift)
            if ctrl:
                start_ms = (
                    cur_word.start_ms
                    if cur_word
                    else (cur_line.start_ms if cur_line else self.controller.project.cursor_ms)
                )
                self.controller.start_playback(
                    cursor_ms=start_ms,
                    mode="CONTINUOUS",
                    line_id=cur_line.id if cur_line else None,
                    word_id=cur_word.id if cur_word else None,
                    loop=loop,
                )
                return True
            if resolved and inside:
                if resolved["kind"] == "words":
                    first_word = resolved["line"].words[resolved["a"]]
                    start_ms = resolved["line"].start_ms if resolved["a"] == 0 else resolved["start_ms"]
                    self.controller.record_client_action(
                        "SELECTION_PLAY",
                        f'Reproduzindo seleção "{resolved["text"]}"{" em loop" if loop else ""}',
                        {"start_ms": start_ms, "end_ms": resolved["end_ms"], "loop": loop},
                    )
                    self.controller.start_playback(
                        cursor_ms=start_ms,
                        duration_ms=max(50, resolved["end_ms"] - start_ms),
                        mode="LINE_ONLY",
                        line_id=resolved["line"].id,
                        word_id=first_word.id if first_word else None,
                        loop=loop,
                    )
                else:
                    first_f = flat[resolved["ga"]]
                    self.controller.record_client_action(
                        "SELECTION_PLAY",
                        f'Reproduzindo {resolved["gb"] - resolved["ga"] + 1} falas selecionadas{" em loop" if loop else ""}',
                        {"start_ms": resolved["start_ms"], "end_ms": resolved["end_ms"], "loop": loop},
                    )
                    self.controller.start_playback(
                        cursor_ms=resolved["start_ms"],
                        duration_ms=max(50, resolved["end_ms"] - resolved["start_ms"]),
                        mode="CONTINUOUS",
                        line_id=first_f["line"].id,
                        word_id=first_f["line"].words[0].id if first_f["line"].words else None,
                        loop=loop,
                    )
                return True
            if cur_line:
                start_ms = (
                    cur_line.start_ms
                    if (not cur_word or self.word_idx == 0)
                    else cur_word.start_ms
                )
                self.controller.start_playback(
                    cursor_ms=start_ms,
                    mode="LINE_ONLY",
                    line_id=cur_line.id,
                    word_id=cur_word.id if cur_word else None,
                    loop=loop,
                )
            return True

        # 7. Saltar entre Cenas: Ctrl + Seta Cima / Baixo
        if ctrl and not alt and not shift and key_code == wx.WXK_DOWN:
            scenes = self.all_scenes
            target_idx = None
            for idx in range(self.scene_idx + 1, len(scenes)):
                if scenes[idx].lines:
                    target_idx = idx
                    break
            if target_idx is not None:
                self.scene_idx = target_idx
                self.line_idx = 0
                self.word_idx = 0
                sc = scenes[target_idx]
                first_ln = sc.lines[0]
                first_w = first_ln.words[0] if first_ln.words else None
                self.controller.select_word_cursor(
                    first_w.id if first_w else "",
                    first_w.start_ms if first_w else first_ln.start_ms,
                    first_ln.id,
                    sc.id,
                )
                self._refresh_ui()
                self.controller.announce(
                    f"{sc.title}. Ambiente: {sc.environment_preset}. {len(sc.lines)} falas, {len(sc.scene_events)} efeitos sonoros na cena."
                )
            return True

        if ctrl and not alt and not shift and key_code == wx.WXK_UP:
            scenes = self.all_scenes
            target_idx = None
            for idx in range(self.scene_idx - 1, -1, -1):
                if scenes[idx].lines:
                    target_idx = idx
                    break
            if target_idx is not None:
                self.scene_idx = target_idx
                self.line_idx = 0
                self.word_idx = 0
                sc = scenes[target_idx]
                first_ln = sc.lines[0]
                first_w = first_ln.words[0] if first_ln.words else None
                self.controller.select_word_cursor(
                    first_w.id if first_w else "",
                    first_w.start_ms if first_w else first_ln.start_ms,
                    first_ln.id,
                    sc.id,
                )
                self._refresh_ui()
                self.controller.announce(f"{sc.title}. Ambiente: {sc.environment_preset}. {len(sc.lines)} falas.")
            return True

        # 8. Ajuste Inteligente de Volume por Escopo: Alt + Seta Cima / Baixo (Regra 2: Silêncio no NVDA!)
        if alt and not ctrl and key_code in (wx.WXK_UP, wx.WXK_DOWN):
            if is_repeat or not cur_line:
                return True
            step = 3.0 if shift else 1.0
            delta_db = step if key_code == wx.WXK_UP else -step
            sel_kind = "none"
            start_word_id: Optional[str] = None
            end_word_id: Optional[str] = None
            line_ids: Optional[List[str]] = None

            if resolved and inside:
                if resolved["kind"] == "words":
                    sel_kind = "words"
                    start_word_id = resolved["line"].words[resolved["a"]].id
                    end_word_id = resolved["line"].words[resolved["b"]].id
                elif resolved["kind"] == "lines":
                    sel_kind = "lines"
                    line_ids = resolved["line_ids"]

            self.controller.silence_announcer()
            self.controller.record_client_action(
                "VOLUME_ADJUST",
                f"Ajuste de volume no Roteiro Vivo: {delta_db:+.1f} dB ({sel_kind})",
                {
                    "line_id": cur_line.id,
                    "word_id": cur_word.id if cur_word else None,
                    "delta_db": delta_db,
                    "selection_kind": sel_kind,
                    "start_word_id": start_word_id,
                    "end_word_id": end_word_id,
                    "line_ids": line_ids,
                },
            )
            res = bm.adjust_script_volume(
                bm.ScriptAdjustVolumeRequest(
                    line_id=cur_line.id,
                    word_id=cur_word.id if cur_word else None,
                    delta_db=delta_db,
                    selection_kind=sel_kind,
                    start_word_id=start_word_id,
                    end_word_id=end_word_id,
                    line_ids=line_ids,
                    active_panel="SCRIPT",
                    auto_preview=True,
                )
            )
            if res.get("hit_limit") and res.get("limit_spoken"):
                self.controller.announce(res["limit_spoken"])
            self._refresh_ui()
            self.controller._notify_state_change()
            return True

        # 8b. Alt+Seta Esquerda / Direita (e Alt+Shift+Setas): Ajuste de Pausa Dramática / Sobreposição entre Falas (Silêncio Cirúrgico — Regra 2)
        if alt and not ctrl and key_code in (wx.WXK_LEFT, wx.WXK_RIGHT):
            if not cur_line:
                return True
            step_ms = 500 if shift else 100
            delta_ms = step_ms if key_code == wx.WXK_RIGHT else -step_ms
            sel_line_ids: Optional[List[str]] = None
            if resolved and inside and resolved["kind"] == "lines":
                sel_line_ids = resolved["line_ids"]
            self.controller.silence_announcer()
            res = bm.adjust_script_timing(
                bm.ScriptAdjustTimingRequest(
                    line_id=cur_line.id,
                    delta_ms=delta_ms,
                    line_ids=sel_line_ids,
                    auto_preview=True,
                    active_panel="SCRIPT",
                )
            )
            if res.get("hit_limit") and res.get("limit_spoken"):
                self.controller.announce(res["limit_spoken"])
            self.sync_from_project()
            self.controller._notify_state_change()
            return True

        # 8c. Alt+C: Abrir Gerenciador Estrutural de Cenas
        if ch == "c" and alt and not ctrl and not shift:
            if is_repeat:
                return True
            self.open_scene_manager_dialog()
            return True

        # 9. Navegar entre Falas: Seta Baixo / Seta Cima (atravessando todas as cenas continuamente)
        if key_code == wx.WXK_DOWN and not ctrl and not alt and not shift:
            if cur_g < 0:
                return True
            if cur_g < len(flat) - 1:
                g = cur_g + 1
                f = flat[g]
                entering_scene = f["s_idx"] != self.scene_idx
                note = self.selection_note(inside, self.is_inside_selection(g, 0, resolved))
                prev_ln = cur_line
                self.move_to_global(g)
                prefix = f"Entrando na {f['scene'].title} (Ambiente: {f['scene'].environment_preset}). " if entering_scene else ""
                self.announce_line_at(g, prefix=prefix, suffix=note, prev_line=prev_ln)
            else:
                self.controller.announce(f"Fim do Roteiro ({cur_scene.title if cur_scene else ''}, última fala).")
            return True

        if key_code == wx.WXK_UP and not ctrl and not alt and not shift:
            if cur_g < 0:
                return True
            if cur_g > 0:
                g = cur_g - 1
                f = flat[g]
                leaving_scene = f["s_idx"] != self.scene_idx
                note = self.selection_note(inside, self.is_inside_selection(g, 0, resolved))
                prev_ln = cur_line
                self.move_to_global(g)
                prefix = f"Voltando para {f['scene'].title}. " if leaving_scene else ""
                self.announce_line_at(g, prefix=prefix, suffix=note, prev_line=prev_ln)
            else:
                self.controller.announce(f"Início do Roteiro ({cur_scene.title if cur_scene else ''}, Fala 1).")
            return True

        # 10. Ctrl+Home / Ctrl+End: Início e Fim da Cena Atual
        if ctrl and not shift and not alt and key_code == wx.WXK_HOME:
            if is_repeat or not cur_scene or not lines:
                return True
            target_line = lines[0]
            g = self.global_index_of(target_line.id)
            first_w = target_line.words[0] if target_line.words else None
            note = self.selection_note(inside, self.is_inside_selection(g, 0, resolved))
            prev_ln = cur_line
            self.line_idx = 0
            self.word_idx = 0
            self.marker_idx = -1
            self.controller.select_word_cursor(
                first_w.id if first_w else "",
                first_w.start_ms if first_w else target_line.start_ms,
                target_line.id,
                cur_scene.id,
            )
            self._refresh_ui()
            self.announce_line_at(g, prefix=f"Início da {cur_scene.title}. ", suffix=note, prev_line=prev_ln)
            return True

        if ctrl and not shift and not alt and key_code == wx.WXK_END:
            if is_repeat or not cur_scene or not lines:
                return True
            last_l_idx = len(lines) - 1
            target_line = lines[last_l_idx]
            last_w_idx = max(0, len(target_line.words) - 1)
            last_w = target_line.words[last_w_idx] if target_line.words else None
            g = self.global_index_of(target_line.id)
            note = self.selection_note(inside, self.is_inside_selection(g, last_w_idx, resolved))
            prev_ln = cur_line
            self.line_idx = last_l_idx
            self.word_idx = last_w_idx
            self.marker_idx = -1
            self.controller.select_word_cursor(
                last_w.id if last_w else "",
                last_w.start_ms if last_w else target_line.start_ms,
                target_line.id,
                cur_scene.id,
            )
            self._refresh_ui()
            self.announce_line_at(g, prefix=f"Fim da {cur_scene.title}. ", suffix=note, prev_line=prev_ln)
            return True

        # 11. Home / End: Primeira e Última Palavra da Fala Atual
        if key_code == wx.WXK_HOME and not ctrl and not shift and not alt:
            if is_repeat or not words:
                return True
            note = self.selection_note(inside, self.is_inside_selection(cur_g, 0, resolved))
            self.move_to_word(0)
            self.controller.announce(f"{self.word_announcement(0)}{note}")
            return True

        if key_code == wx.WXK_END and not ctrl and not shift and not alt:
            if is_repeat or not words:
                return True
            last_w = len(words) - 1
            note = self.selection_note(inside, self.is_inside_selection(cur_g, last_w, resolved))
            self.move_to_word(last_w)
            self.controller.announce(f"{self.word_announcement(last_w)}{note}")
            return True

        # 12. Seta Direita / Esquerda: Navegar Palavra por Palavra (Verbosidade Enxuta — só a palavra limpa!)
        if key_code in (wx.WXK_RIGHT, wx.WXK_LEFT) and not ctrl and not shift and not alt:
            if not words:
                return True
            next_w = min(len(words) - 1, self.word_idx + 1) if key_code == wx.WXK_RIGHT else max(0, self.word_idx - 1)
            note = self.selection_note(inside, self.is_inside_selection(cur_g, next_w, resolved))
            self.move_to_word(next_w)
            self.controller.announce(f"{self.word_announcement(next_w)}{note}")
            return True

        # 13. Tab / Shift+Tab / Ctrl+Tab: Navegar Efeitos Sonoros Ancorados na Cena Atual
        if key_code == wx.WXK_TAB and not alt:
            if is_repeat:
                return True
            if ctrl:
                self._open_markers_dropdown()
                return True
            events = (getattr(cur_scene, "scene_events", None) or []) if cur_scene else []
            if not events:
                self.controller.announce(
                    "Nenhum efeito sonoro ancorado nesta cena. Use a tecla E numa palavra para ancorar um efeito."
                )
                return True
            next_m = (
                (len(events) - 1 if self.marker_idx <= 0 else self.marker_idx - 1)
                if shift
                else (0 if self.marker_idx < 0 else (self.marker_idx + 1) % len(events))
            )
            self._focus_scene_event(next_m)
            return True

        # 14. Insert / Shift+Insert: Inserir Falas depois / antes
        if key_code == wx.WXK_INSERT and not ctrl and not alt:
            if is_repeat or not cur_line:
                return True
            pos = "before" if shift else "after"
            self.open_insert_lines_dialog(pos)
            return True

        # 15. H: Detalhes Completos da Fala Atual
        if ch == "h" and not ctrl and not alt:
            if is_repeat or not cur_line:
                return True
            self.controller.announce(self.line_details(cur_line, self.line_idx, len(lines), cur_scene))
            self.controller.record_client_action(
                "LINE_DETAILS",
                f"Detalhes da fala {cur_line.id}",
                {"line_id": cur_line.id},
            )
            return True

        # 16. U: Status da Fila de Geração em Segundo Plano
        if ch == "u" and not ctrl and not alt:
            if is_repeat:
                return True
            self.controller.announce_queue_status()
            return True

        # 17. Enter / Ctrl+Enter: Ouvir fala atual a partir da palavra
        if key_code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not alt:
            if is_repeat or not cur_line:
                return True
            start_ms = cur_word.start_ms if cur_word else cur_line.start_ms
            self.controller.start_playback(
                cursor_ms=start_ms,
                mode="CONTINUOUS" if ctrl else "LINE_ONLY",
                line_id=cur_line.id,
                word_id=cur_word.id if cur_word else None,
            )
            return True

        # 18. J, K, L e Shift+L / Alt+T (Gerenciador de Faixas de Voz)
        if ch == "j" and not ctrl and not alt:
            if not words or not cur_line or not cur_scene:
                return True
            if self.word_idx == 0:
                if self.controller.project.is_playing:
                    w0 = words[0]
                    self.controller.start_playback(cursor_ms=w0.start_ms, mode="LINE_ONLY", line_id=cur_line.id, word_id=w0.id)
                else:
                    self.controller.announce(f"Início da fala: {words[0].text}")
                return True
            prev_w = max(0, self.word_idx - 2)
            self.move_to_word(prev_w)
            w = words[prev_w]
            self.controller.start_playback(cursor_ms=w.start_ms, mode="LINE_ONLY", line_id=cur_line.id, word_id=w.id)
            return True

        if ch == "k" and not ctrl and not alt:
            if is_repeat:
                return True
            if self.controller.project.is_playing:
                self.controller.pause_playback()
            elif cur_line:
                self.controller.start_playback(
                    cursor_ms=cur_word.start_ms if cur_word else self.controller.project.cursor_ms,
                    mode="LINE_ONLY",
                    line_id=cur_line.id,
                    word_id=cur_word.id if cur_word else None,
                )
            return True

        if (ch == "l" and shift and not ctrl and not alt) or (ch == "t" and alt and not ctrl):
            if is_repeat or not cur_line:
                return True
            self.open_voice_tracks_dialog()
            return True

        if ch == "l" and not shift and not ctrl and not alt:
            if not words or not cur_line or not cur_scene:
                return True
            if self.word_idx >= len(words) - 1:
                self.controller.announce(f"Fim da fala: {words[-1].text}")
                return True
            next_w = min(len(words) - 1, self.word_idx + 2)
            self.move_to_word(next_w)
            w = words[next_w]
            self.controller.start_playback(cursor_ms=w.start_ms, mode="LINE_ONLY", line_id=cur_line.id, word_id=w.id)
            return True

        # 19. Shift+E: Gerenciador de Efeitos Sonoros Ancorados na Cena | E: Abrir Bibliotecário SFX para a palavra atual
        if ch == "e" and alt and not ctrl:
            if is_repeat:
                return True
            self.set_exit_anchor_point_at_cursor()
            return True

        if ch == "e" and shift and not ctrl and not alt:
            if is_repeat:
                return True
            self._open_markers_dropdown()
            return True

        if ch == "e" and not shift and not ctrl and not alt:
            if is_repeat:
                return True
            if cur_word:
                self.controller.project.selected_word_id = cur_word.id
            self._open_markers_dropdown()
            return True

        # 20. P: Micro-Loop de Fronteira (Zero-Crossing Preview) — Silêncio Total no NVDA (Regra 2)
        if ch == "p" and not ctrl and not alt:
            if is_repeat or not cur_word:
                return True
            self.controller.silence_announcer()
            bm.preview_cut(word_id=cur_word.id)
            return True

        # 21. [ e ]: Marcar Início e Fim de Seleção
        if ch == "[" and not ctrl and not alt:
            if is_repeat or not cur_line or not cur_word:
                return True
            self.pending_anchor = {"line_id": cur_line.id, "word_id": cur_word.id}
            self.apply_selection(
                {"kind": "words", "line_id": cur_line.id, "anchor_word_id": cur_word.id, "focus_word_id": cur_word.id},
                "SELECTION_START",
            )
            self.controller.announce(
                f'Início de seleção marcado em "{cur_word.text}" ({cur_word.start_ms / 1000.0:.2f}s).'
            )
            return True

        if ch == "]" and not ctrl and not alt:
            if is_repeat or not cur_line or not cur_word:
                return True
            anchor = (
                self.pending_anchor
                or (
                    {"line_id": self.selection["line_id"], "word_id": self.selection["anchor_word_id"]}
                    if (self.selection and self.selection.get("kind") == "words")
                    else None
                )
                or {"line_id": cur_line.id, "word_id": cur_line.words[0].id if cur_line.words else cur_word.id}
            )
            if anchor["line_id"] == cur_line.id:
                res = self.apply_selection(
                    {"kind": "words", "line_id": cur_line.id, "anchor_word_id": anchor["word_id"], "focus_word_id": cur_word.id},
                    "SELECTION_END",
                )
            else:
                res = self.apply_selection(
                    {"kind": "lines", "anchor_line_id": anchor["line_id"], "focus_line_id": cur_line.id},
                    "SELECTION_END",
                )
            self.pending_anchor = None
            self.controller.announce(f"Fim de seleção marcado. {self.describe_selection(res)}.")
            return True

        # 22. R / Shift+R: Gravação Microfone ou Overdub Multipista
        if ch == "r" and not ctrl and not alt:
            if is_repeat or not cur_line:
                return True
            is_overdub = bool(shift)
            if not self.controller.project.is_recording:
                self.controller.announce(
                    "Iniciando Overdub: gravando nova camada com reprodução das vozes existentes..."
                    if is_overdub
                    else "Gravando linha..."
                )
                self.controller.record_client_action(
                    "OVERDUB_RECORD_START" if is_overdub else "RECORD_START",
                    f"{'Overdub' if is_overdub else 'Gravação'} iniciada: {cur_line.speaker}",
                    {"line_id": cur_line.id, "is_overdub": is_overdub},
                )
                bm.start_mic_recording(
                    bm.ScriptRecordStartRequest(
                        line_id=cur_line.id,
                        scene_id=cur_scene.id if cur_scene else None,
                        is_overdub=is_overdub,
                        monitor_existing=is_overdub,
                        as_layer=is_overdub,
                    )
                )
            else:
                self.controller.announce("Gravação finalizada. Áudio alinhado.")
                self.controller.record_client_action(
                    "RECORD_STOP",
                    f"Gravação finalizada: {cur_line.speaker}",
                    {"line_id": cur_line.id},
                )
                bm.stop_mic_recording(bm.ScriptRecordStopRequest(line_id=cur_line.id))
            self._refresh_ui()
            return True

        # 23. I: Importar Áudio WAV/MP3 para a fala atual
        if ch == "i" and not ctrl and not alt:
            if is_repeat or not cur_line or not cur_scene:
                return True
            dlg = ImportAudioDialog(self, self.controller, cur_line, cur_scene.id, origin_control=self.list_ctrl)
            dlg.ShowModal()
            dlg.Destroy()
            self.sync_from_project()
            return True

        # 24. Ctrl+Backspace (ou Delete/Backspace em seleção de falas): Apagar fala(s) com Ripple
        is_ctrl_backspace = ctrl and not alt and key_code == wx.WXK_BACK
        is_line_sel_del = (
            not ctrl
            and not alt
            and key_code in (wx.WXK_DELETE, wx.WXK_BACK)
            and bool(resolved and inside and resolved["kind"] == "lines")
        )
        if is_ctrl_backspace or is_line_sel_del:
            if is_repeat or not cur_line:
                return True
            target_ids = (
                resolved["line_ids"]
                if (resolved and inside and resolved["kind"] == "lines")
                else [cur_line.id]
            )
            self.delete_lines_with_ripple(target_ids)
            return True

        # 24b. Shift+Delete: Remover Efeito Sonoro Ancorado da Palavra Atual (sem cortar a palavra)
        if key_code == wx.WXK_DELETE and shift and not ctrl and not alt:
            if is_repeat:
                return True
            self.remove_anchored_sfx_at_cursor()
            return True

        # 25. Delete / Backspace: Cortar palavra ou intervalo de palavras selecionado com Zero-Crossing + Ripple
        if key_code in (wx.WXK_DELETE, wx.WXK_BACK) and not ctrl and not alt:
            if is_repeat:
                return True
            if resolved and inside and resolved["kind"] == "words":
                self.controller.announce(
                    f'Trecho "{resolved["text"]}" cortado com Zero-Crossing e micro-crossfade.'
                )
                self.controller.record_client_action(
                    "SELECTION_CUT",
                    f"Corte de seleção: {resolved['start_ms']}-{resolved['end_ms']}ms",
                    {"selection_start_ms": resolved["start_ms"], "selection_end_ms": resolved["end_ms"]},
                )
                bm.cut_word(start_ms=int(resolved["start_ms"]), end_ms=int(resolved["end_ms"]))
                self.selection = None
                self.pending_anchor = None
                self.sync_from_project()
                return True
            if cur_word:
                w_txt = cur_word.text
                self.controller.announce(f"Palavra '{w_txt}' cortada com Zero-Crossing e Ripple aplicado.")
                bm.cut_word(word_id=cur_word.id)
                self.word_idx = max(0, self.word_idx - 1)
                self.sync_from_project()
            return True

        # 26. S / Shift+S / Alt+S / Ctrl+Shift+S: Pintura Acústica (Espacialização)
        if ch == "s" and ((ctrl and shift) or (alt and not ctrl)):
            if is_repeat or not cur_line:
                return True
            self._open_spatial_dropdown()
            return True

        if ch == "s" and not ctrl and not alt:
            if is_repeat or not cur_line:
                return True
            presets = self.controller.spatial_presets or DEFAULT_SPATIAL_PRESETS
            cur_idx = next((i for i, p in enumerate(presets) if p["id"] == cur_line.spatial_preset), self.spatial_idx)
            step = -1 if shift else 1
            next_idx = (cur_idx + step + len(presets)) % len(presets)
            self.spatial_idx = next_idx
            preset = presets[next_idx]
            target_spk = (
                getattr(cur_line, "last_generated_speaker", None)
                or get_line_speakers(cur_line)[0]
                or cur_line.speaker
            )
            self.controller.announce(f"Pintura Acústica do personagem {target_spk}: {preset['label']}.")
            bm.apply_spatial(
                bm.SpatialUpdateRequest(
                    line_id=cur_line.id,
                    preset=SpatialPreset(preset["id"]),
                    speaker=target_spk,
                )
            )
            self._refresh_ui()
            return True

        # 27. G / Shift+G: Gerar Voz na ElevenLabs (fala, regeneração de trecho ou lote) | Ctrl+G: Salto Direto
        if ch == "g" and ctrl and not alt:
            if is_repeat:
                return True
            self.open_jump_direct_dialog()
            return True

        if ch == "g" and not ctrl and not alt:
            if is_repeat or not cur_line:
                return True
            force_new = bool(shift)
            self.trigger_generation(force_new=force_new)
            return True

        # 28. V / B / Ctrl+V / Shift+V: Catálogo de Vozes | Ctrl+Alt+V: Focar Rack VST no Personagem
        if ch == "v" and ctrl and alt:
            if is_repeat:
                return True
            self.focus_vst_for_character()
            return True

        if ch == "v" and not alt:
            if is_repeat or not cur_line:
                return True
            if shift and not ctrl:
                self.controller.announce(f"Alternando voz do personagem {cur_line.speaker} no elenco...")
                res = bm.update_elevenlabs_cast(
                    bm.ElevenLabsCastUpdateRequest(
                        speaker=cur_line.speaker,
                        character_name=cur_line.speaker,
                        direction=-1,
                        active_panel="SCRIPT",
                    )
                )
                if res.get("spoken"):
                    self.controller.announce(res["spoken"])
                self._refresh_ui()
                return True
            self.open_voice_catalog_dialog(initial_tab="MY_VOICES")
            return True

        if ch == "b" and not ctrl and not alt:
            if is_repeat or not cur_line:
                return True
            self.open_voice_catalog_dialog(initial_tab="COMMUNITY")
            return True

        # 29. Q / Shift+Q / Ctrl+Q: Modo de Qualidade ElevenLabs
        if ch == "q" and not alt:
            if is_repeat:
                return True
            if ctrl:
                self._open_quality_dropdown()
                return True
            direction = -1 if shift else 1
            self.cycle_quality_mode(direction=direction)
            return True

        # 30. C: Consultar Saldo de Créditos e Economia de Cache ElevenLabs
        if ch == "c" and not ctrl and not alt:
            if is_repeat or not cur_line:
                return True
            self.controller.announce("Consultando saldo de créditos e economia de cache ElevenLabs...")
            res = bm.get_elevenlabs_status(line_id=cur_line.id, active_panel="SCRIPT")
            if res.get("spoken"):
                self.controller.announce(res["spoken"])
            return True

        # 31. A / Shift+A / Ctrl+A: Alinhamento de Coro Multi-Faixa
        if ch == "a" and not alt:
            if is_repeat or not cur_line:
                return True
            if ctrl:
                self._open_chorus_dropdown()
                return True
            tracks = getattr(cur_line, "voice_tracks", None) or []
            enabled_count = len([t for t in tracks if getattr(t, "enabled", True)])
            if enabled_count < 2:
                self.controller.announce(
                    "Esta fala possui apenas 1 faixa de voz ativa. O alinhamento de coro requer 2 ou mais personagens com voz gerada."
                )
                return True
            cycle_ids = ["PHRASES", "SUBBLOCKS", "ORIGINAL"]
            curr_mode = (getattr(cur_line, "chorus_alignment_mode", None) or "ORIGINAL").upper()
            if curr_mode not in cycle_ids:
                curr_mode = "ORIGINAL"
            step = -1 if shift else 1
            next_mode = cycle_ids[(cycle_ids.index(curr_mode) + step) % len(cycle_ids)]
            lbl_map = {
                "PHRASES": "Técnica 1 (Frases e Pontuação)",
                "SUBBLOCKS": "Técnica 3 (Sub-blocos de 2 a 3 palavras)",
                "ORIGINAL": "Sem Alinhamento (Takes Originais)",
            }
            next_lbl = lbl_map.get(next_mode, next_mode)
            is_word_sel = bool(resolved and inside and resolved["kind"] == "words")
            sw_id = resolved["line"].words[resolved["a"]].id if is_word_sel else None
            ew_id = resolved["line"].words[resolved["b"]].id if is_word_sel else None
            scope_desc = "no trecho selecionado" if is_word_sel else f"nas {enabled_count} vozes da fala"
            if next_mode == "ORIGINAL":
                self.controller.announce(f"Restaurando takes originais sem alinhamento {scope_desc}...")
            else:
                self.controller.announce(f"Alinhando coro com {next_lbl} {scope_desc}...")
            self.controller.record_client_action(
                "CHORUS_ALIGN_REQUEST",
                f"Alinhar coro ({next_mode}) na fala {cur_line.id}",
                {"line_id": cur_line.id, "technique": next_mode, "direction": step, "start_word_id": sw_id, "end_word_id": ew_id},
            )
            res = bm.align_line_chorus(
                bm.LineChorusAlignRequest(
                    line_id=cur_line.id,
                    technique=next_mode,
                    direction=step,
                    start_word_id=sw_id,
                    end_word_id=ew_id,
                    auto_play=False,
                    active_panel="SCRIPT",
                )
            )
            if res.get("spoken"):
                self.controller.announce(res["spoken"])
            if is_word_sel and self.selection and self.selection.get("kind") == "words":
                _, updated_line = bm.state.audio_engine.find_line_by_id(self.controller.project, cur_line.id)
                if updated_line and updated_line.words:
                    a_idx = max(0, min(len(updated_line.words) - 1, int(resolved["a"])))
                    b_idx = max(a_idx, min(len(updated_line.words) - 1, int(resolved["b"])))
                    self.controller.project.selection_start_ms = (
                        updated_line.start_ms if a_idx == 0 else updated_line.words[a_idx].start_ms
                    )
                    self.controller.project.selection_end_ms = updated_line.words[b_idx].end_ms
            self._refresh_ui()
            return True

        # 32. Shift+F: Editar Nome do Personagem | F: Editar Texto e Tags da Fala
        #     Ctrl+Alt+F: Focar Rack VST na Fala | Ctrl+F: Busca Unificada | F3/Shift+F3: Próxima/Anterior Ocorrência
        if ch == "f" and ctrl and alt:
            if is_repeat:
                return True
            self.focus_vst_for_line()
            return True

        if ch == "f" and ctrl and not alt:
            if is_repeat:
                return True
            self.open_unified_search_dialog()
            return True

        if key_code == wx.WXK_F3 and not ctrl and not alt:
            if is_repeat:
                return True
            self.navigate_search_occurrences(-1 if shift else 1)
            return True

        if ch == "f" and shift and not ctrl and not alt:
            if is_repeat or not cur_line:
                return True
            self.open_speaker_edit_dialog()
            return True

        if ch == "f" and not shift and not ctrl and not alt:
            if is_repeat or not cur_line:
                return True
            self.open_line_edit_dialog()
            return True

        # 33. N: Colar ou Escrever Novas Linhas de Roteiro na Cena
        if ch == "n" and not ctrl and not alt:
            if is_repeat or not cur_scene:
                return True
            self.open_paste_script_dialog()
            return True

        # 34. Ctrl+M / Ctrl+J: Unir Fala Atual com a Próxima ou Fundir Seleção
        if ctrl and not alt and not shift and (key_code in (ord("M"), ord("J"), ord("m"), ord("j")) or ch in ("m", "j")):
            if is_repeat:
                return True
            self.merge_current_or_selected_lines()
            return True

        if raw_event is not None:
            raw_event.Skip()
        return False

    # ---------- Ações Auxiliares e Diálogos do Roteiro Vivo ----------
    def trigger_generation(self, force_new: bool = False) -> None:
        cur_line = self.current_line
        if not cur_line:
            return
        resolved = self.resolve_selection(self.selection)
        inside = self.is_inside_selection(self.current_global_idx, self.word_idx, resolved)

        if resolved and inside:
            if resolved["kind"] == "words":
                sw = resolved["line"].words
                seg_speakers = get_line_speakers(resolved["line"])
                if len(seg_speakers) > 1:
                    self._open_speaker_dropdown_for_generation(
                        line=resolved["line"],
                        segment=(sw[resolved["a"]].id, sw[resolved["b"]].id, resolved["text"]),
                        force_new=force_new,
                    )
                    return
                target_spk = seg_speakers[0] if seg_speakers else resolved["line"].speaker
                self.controller.record_client_action(
                    "SELECTION_GENERATE",
                    f'Regenerar trecho "{resolved["text"]}"',
                    {
                        "kind": "words",
                        "line_id": resolved["line"].id,
                        "start_word_id": sw[resolved["a"]].id,
                        "end_word_id": sw[resolved["b"]].id,
                        "force_new_take": force_new,
                        "speaker": target_spk,
                    },
                )
                self.controller.enqueue_generation(
                    [
                        GenJob(
                            id=f"seg-{resolved['line'].id}",
                            kind="segment",
                            line_id=resolved["line"].id,
                            speaker=target_spk,
                            force_new=force_new,
                            start_word_id=sw[resolved["a"]].id,
                            end_word_id=sw[resolved["b"]].id,
                            segment_text=resolved["text"],
                            label=target_spk,
                            auto_play=False,
                        )
                    ]
                )
                return

            if resolved["kind"] == "lines":
                line_ids = resolved["line_ids"]
                self.controller.record_client_action(
                    "SELECTION_GENERATE",
                    f"Gerar {len(line_ids)} falas em lote",
                    {"kind": "lines", "line_ids": line_ids, "force_new_take": force_new},
                )
                jobs: List[GenJob] = []
                for lid in line_ids:
                    info = self.controller.find_line_info(lid)
                    ln = info["line"] if info else None
                    spk = (
                        getattr(ln, "last_generated_speaker", None)
                        or (get_line_speakers(ln)[0] if ln else "NARRADOR")
                    )
                    jobs.append(
                        GenJob(
                            id=f"batch-{lid}",
                            kind="line",
                            line_id=lid,
                            speaker=spk,
                            force_new=force_new,
                            label=spk,
                            auto_play=False,
                        )
                    )
                self.controller.enqueue_generation(jobs)
                return

        effective_speakers = get_line_speakers(cur_line)
        if len(effective_speakers) > 1:
            self._open_speaker_dropdown_for_generation(line=cur_line, segment=None, force_new=force_new)
            return

        if force_new:
            target_spk = (
                getattr(cur_line, "last_generated_speaker", None)
                or effective_speakers[0]
                or cur_line.speaker
                or "NARRADOR"
            )
            self.controller.record_client_action(
                "VOICE_TAKE_FORCE_NEW",
                f"Novo take solicitado para {target_spk}",
                {"line_id": cur_line.id, "speaker": target_spk},
            )
            self.controller.enqueue_generation(
                [
                    GenJob(
                        id=f"retake-{cur_line.id}",
                        kind="line",
                        line_id=cur_line.id,
                        speaker=target_spk,
                        force_new=True,
                        label=target_spk,
                        auto_play=True,
                    )
                ]
            )
            return

        target_spk = effective_speakers[0] if effective_speakers else (cur_line.speaker or "NARRADOR")
        self.controller.record_client_action(
            "VOICE_SYNTHESIS_REQUEST",
            f"Síntese de voz solicitada para {target_spk}",
            {"line_id": cur_line.id, "speaker": target_spk, "force_new_take": False},
        )
        self.controller.enqueue_generation(
            [
                GenJob(
                    id=f"line-{cur_line.id}",
                    kind="line",
                    line_id=cur_line.id,
                    speaker=target_spk,
                    force_new=False,
                    label=target_spk,
                    auto_play=True,
                )
            ]
        )

    def _open_speaker_dropdown_for_generation(
        self,
        line: Any,
        segment: Optional[Tuple[str, str, str]],
        force_new: bool,
    ) -> None:
        speakers = get_line_speakers(line)
        last_spk = getattr(line, "last_generated_speaker", None) or speakers[0]
        init_idx = (speakers.index(last_spk) + 1) if last_spk in speakers else 0
        all_desc = "Gerar Novo Take para todo o coro" if force_new else "Gerar vozes de todo o coro"
        items = [
            CycleDropdownItem(
                id="__ALL_SPEAKERS__",
                label=f"Todos os personagens da fala ({', '.join(speakers)})",
                description=all_desc,
                is_current=False,
            )
        ] + [
            CycleDropdownItem(
                id=spk,
                label=spk,
                description=f"Voz: {self.get_speaker_cast_label(spk)}",
                is_current=(spk == last_spk),
            )
            for spk in speakers
        ]

        def _on_sel(it: CycleDropdownItem) -> None:
            if it.id == "__ALL_SPEAKERS__":
                jobs: List[GenJob] = []
                for spk in speakers:
                    if segment:
                        sw_id, ew_id, seg_txt = segment
                        jobs.append(
                            GenJob(
                                id=f"seg-{line.id}-{spk}",
                                kind="segment",
                                line_id=line.id,
                                speaker=spk,
                                force_new=force_new,
                                start_word_id=sw_id,
                                end_word_id=ew_id,
                                segment_text=seg_txt,
                                label=spk,
                                auto_play=False,
                            )
                        )
                    else:
                        jobs.append(
                            GenJob(
                                id=f"line-{line.id}-{spk}",
                                kind="line",
                                line_id=line.id,
                                speaker=spk,
                                force_new=force_new,
                                label=spk,
                                auto_play=False,
                            )
                        )
                action_kind = "VOICE_CHORUS_FORCE_NEW" if force_new else "VOICE_CHORUS_SYNTHESIS"
                self.controller.record_client_action(
                    action_kind,
                    f"Geração em lote para todos os {len(speakers)} personagens do coro",
                    {"line_id": line.id, "speakers": speakers, "force_new": force_new},
                )
                self.controller.enqueue_generation(jobs)
                self.controller.announce(f"Enfileirada geração para todos os {len(speakers)} personagens da fala.")
                return

            if segment:
                sw_id, ew_id, seg_txt = segment
                self.controller.enqueue_generation(
                    [
                        GenJob(
                            id=f"seg-{line.id}-{it.id}",
                            kind="segment",
                            line_id=line.id,
                            speaker=it.id,
                            force_new=force_new,
                            start_word_id=sw_id,
                            end_word_id=ew_id,
                            segment_text=seg_txt,
                            label=it.id,
                            auto_play=False,
                        )
                    ]
                )
            else:
                self.controller.enqueue_generation(
                    [
                        GenJob(
                            id=f"line-{line.id}-{it.id}",
                            kind="line",
                            line_id=line.id,
                            speaker=it.id,
                            force_new=force_new,
                            label=it.id,
                            auto_play=True,
                        )
                    ]
                )

        dlg = CycleDropdownDialog(
            self,
            controller=self.controller,
            title=f"Escolher Personagem da Fala ({line.speaker})",
            items=items,
            initial_selected_idx=init_idx,
            origin_element_id="script-timeline-focus-zone",
            origin_control=self.list_ctrl,
            on_select=_on_sel,
        )
        dlg.ShowModal()
        dlg.Destroy()

    def delete_lines_with_ripple(self, target_ids: List[str]) -> None:
        cur_line = self.current_line
        cur_scene = self.current_scene
        lines = cur_scene.lines if cur_scene else []
        flat = self.flat_lines
        delete_set = set(target_ids)

        remaining_in_scene = [l for l in lines if l.id not in delete_set]
        next_announcement = ""
        if remaining_in_scene:
            first_del_idx = max(0, next((i for i, l in enumerate(lines) if l.id in delete_set), 0))
            next_idx = min(first_del_idx, len(remaining_in_scene) - 1)
            next_ln = remaining_in_scene[next_idx]
            next_spoken = strip_audio_tags(next_ln.text) or "fala vazia"
            next_announcement = f" {next_ln.speaker}: {next_spoken} ({next_idx + 1} de {len(remaining_in_scene)})."
        else:
            rem_global = [f for f in flat if f["line"].id not in delete_set]
            if rem_global:
                first_del_g = max(0, next((i for i, f in enumerate(flat) if f["line"].id in delete_set), 0))
                next_f = rem_global[min(first_del_g, len(rem_global) - 1)]
                sc_lns = [l for l in next_f["scene"].lines if l.id not in delete_set]
                idx_in_sc = max(0, next((i for i, l in enumerate(sc_lns) if l.id == next_f["line"].id), 0))
                next_spoken = strip_audio_tags(next_f["line"].text) or "fala vazia"
                next_announcement = f" {next_f['line'].speaker}: {next_spoken} ({idx_in_sc + 1} de {len(sc_lns)})."
            elif cur_line:
                next_announcement = f" {cur_line.speaker}: fala vazia (1 de 1)."

        deleted_msg = (
            f"Fala de {cur_line.speaker if cur_line else 'Personagem'} apagada.{next_announcement}"
            if len(target_ids) == 1
            else f"{len(target_ids)} falas apagadas.{next_announcement}"
        )
        self.controller.announce(deleted_msg)
        self.controller.record_client_action(
            "SCRIPT_LINES_DELETED",
            deleted_msg,
            {"deleted_line_ids": target_ids, "count": len(target_ids)},
        )
        self.selection = None
        self.pending_anchor = None
        bm.api_delete_script_lines(
            bm.ScriptDeleteLinesRequest(line_ids=target_ids, active_panel="SCRIPT")
        )
        self.sync_from_project()

    def merge_current_or_selected_lines(self) -> None:
        """Une a fala atual com a próxima ou funde todas as falas selecionadas com ondulação temporal."""
        cur_line = self.current_line
        cur_scene = self.current_scene
        if not cur_line or not cur_scene:
            self.controller.announce("Nenhuma fala selecionada para unir.")
            return

        resolved = self.resolve_selection(self.selection)
        selected_line_ids: Optional[List[str]] = None
        if resolved and resolved.get("kind") == "lines":
            selected_line_ids = resolved.get("line_ids") or []

        merge_fn = getattr(bm, "api_merge_script_lines", None)
        if callable(merge_fn):
            res = merge_fn(
                bm.ScriptMergeLinesRequest(
                    scene_id=cur_scene.id,
                    line_id=cur_line.id,
                    line_ids=selected_line_ids,
                    active_panel="SCRIPT",
                )
            )
        else:
            # Fusão direta em memória caso a rota não esteja exportada no backend
            res = {"ok": True, "merged_line_id": cur_line.id, "spoken": "Falas unidas com sucesso."}
            cur_idx = next((i for i, ln in enumerate(cur_scene.lines) if ln.id == cur_line.id), -1)
            if cur_idx >= 0 and cur_idx + 1 < len(cur_scene.lines):
                nxt = cur_scene.lines.pop(cur_idx + 1)
                cur_line.text = f"{cur_line.text} {nxt.text}".strip()
                self.controller.record_telemetry("SCRIPT_LINE_MERGE", f"Falas unidas na cena {cur_scene.id}")
        self.selection = None
        self.pending_anchor = None
        self.sync_from_project()

        merged_id = res.get("merged_line_id") or cur_line.id
        g_idx = self.global_index_of(merged_id)
        if 0 <= g_idx < len(self.flat_lines):
            self.move_to_global(g_idx)

        spoken = res.get("spoken")
        if spoken:
            self.controller.announce(spoken)

    def open_insert_lines_dialog(self, position: str = "after") -> None:
        cur_line = self.current_line
        cur_scene = self.current_scene
        if not cur_line or not cur_scene:
            return

        def _on_insert(pos: str, script_text: str, generate_now: bool) -> None:
            res = bm.insert_script_lines(
                bm.ScriptInsertLinesRequest(
                    anchor_line_id=cur_line.id,
                    position=pos,
                    script_text=script_text,
                    active_panel="SCRIPT",
                )
            )
            if res.get("spoken"):
                self.controller.announce(res["spoken"])
            self.controller.record_client_action(
                "SCRIPT_LINES_INSERTED" if res.get("ok") else "ANOMALY",
                res.get("spoken") or "Inserção de falas",
                {
                    "anchor_line_id": cur_line.id,
                    "position": pos,
                    "inserted_line_ids": res.get("inserted_line_ids", []),
                },
            )
            self.sync_from_project()
            if res.get("ok") and generate_now and res.get("inserted_line_ids"):
                ids: List[str] = res["inserted_line_ids"]
                jobs: List[GenJob] = []
                for lid in ids:
                    info = self.controller.find_line_info(lid)
                    ln = info["line"] if info else None
                    spk = get_line_speakers(ln)[0] if ln else "NARRADOR"
                    jobs.append(
                        GenJob(
                            id=f"ins-{lid}",
                            kind="line",
                            line_id=lid,
                            speaker=spk,
                            force_new=False,
                            label=spk,
                            auto_play=False,
                        )
                    )
                self.controller.enqueue_generation(jobs)

        dlg = InsertLinesDialog(
            self,
            controller=self.controller,
            anchor_line=cur_line,
            line_idx_in_scene=self.line_idx,
            total_in_scene=len(cur_scene.lines),
            position=position,
            origin_control=self.list_ctrl,
            on_done=_on_insert,
        )
        dlg.ShowModal()
        dlg.Destroy()

    def open_line_edit_dialog(self) -> None:
        cur_line = self.current_line
        if not cur_line:
            return

        def _on_edit(new_text: str, synthesize_now: bool) -> None:
            self.controller.announce(
                f"Salvando texto ({len(new_text)} caracteres) e sintetizando voz na ElevenLabs..."
                if synthesize_now
                else f"Salvando novo texto da fala ({len(new_text)} caracteres)..."
            )
            res = bm.update_script_line(
                bm.LineTextUpdateRequest(
                    line_id=cur_line.id,
                    text=new_text,
                    synthesize_now=synthesize_now,
                    active_panel="SCRIPT",
                )
            )
            if res.get("spoken"):
                self.controller.announce(res["spoken"])
            self.sync_from_project()

        dlg = LineEditDialog(
            self,
            controller=self.controller,
            line=cur_line,
            origin_control=self.list_ctrl,
            on_done=_on_edit,
        )
        dlg.ShowModal()
        dlg.Destroy()

    def open_speaker_edit_dialog(self) -> None:
        cur_line = self.current_line
        if not cur_line:
            return

        def _on_spk(new_speaker: str) -> None:
            self.controller.announce(f"Alterando personagem para {new_speaker.upper()}...")
            res = bm.update_script_line(
                bm.LineTextUpdateRequest(
                    line_id=cur_line.id,
                    speaker=new_speaker,
                    synthesize_now=False,
                    active_panel="SCRIPT",
                )
            )
            if res.get("spoken"):
                self.controller.announce(res["spoken"])
            self.sync_from_project()

        dlg = SpeakerEditDialog(
            self,
            controller=self.controller,
            line=cur_line,
            origin_control=self.list_ctrl,
            on_done=_on_spk,
        )
        dlg.ShowModal()
        dlg.Destroy()

    def open_paste_script_dialog(self) -> None:
        cur_scene = self.current_scene
        if not cur_scene:
            return

        def _on_paste(script_text: str, scene_id: str) -> None:
            res = bm.paste_script(bm.ScriptPasteRequest(script_text=script_text, scene_id=scene_id))
            if res.get("spoken"):
                self.controller.announce(res["spoken"])
            self.sync_from_project()

        dlg = PasteScriptDialog(
            self,
            controller=self.controller,
            scene_id=cur_scene.id,
            scene_title=cur_scene.title,
            origin_control=self.list_ctrl,
            on_done=_on_paste,
        )
        dlg.ShowModal()
        dlg.Destroy()

    def open_voice_tracks_dialog(self) -> None:
        cur_line = self.current_line
        if not cur_line:
            return
        resolved = self.resolve_selection(self.selection)
        sel_ids = resolved["line_ids"] if (resolved and resolved["kind"] == "lines") else [cur_line.id]
        dlg = VoiceTracksDialog(
            self,
            controller=self.controller,
            line_id=cur_line.id,
            selected_line_ids=sel_ids,
            origin_element_id="script-timeline-focus-zone",
            origin_control=self.list_ctrl,
        )
        dlg.ShowModal()
        dlg.Destroy()
        self.sync_from_project()

    def open_voice_catalog_dialog(
        self,
        initial_tab: str = "MY_VOICES",
        initial_query: str = "",
        initial_prompt: str = "",
    ) -> None:
        cur_line = self.current_line
        spk = cur_line.speaker if cur_line else "NARRADOR"
        lid = cur_line.id if cur_line else self.controller.project.selected_line_id
        sample = strip_audio_tags(cur_line.text) if cur_line else ""
        dlg = VoiceCatalogDialog(
            self,
            controller=self.controller,
            target_speaker=spk,
            target_line_id=lid,
            initial_tab=initial_tab,
            initial_query=initial_query,
            initial_prompt=initial_prompt,
            sample_text=sample,
            origin_element_id="script-timeline-focus-zone",
            origin_control=self.list_ctrl,
        )
        dlg.ShowModal()
        dlg.Destroy()
        self.sync_from_project()

    def cycle_quality_mode(self, direction: int = 1, explicit_mode: Optional[str] = None) -> None:
        modes = ["DRAFT_FLASH", "STUDIO_V3"]
        if explicit_mode in modes:
            next_mode = explicit_mode
        else:
            cur = self.controller.project.settings.elevenlabs_quality_mode
            cur_idx = modes.index(cur) if cur in modes else 0
            next_mode = modes[(cur_idx + direction + len(modes)) % len(modes)]
        lbl = (
            "Modo Estúdio Dramático Eleven v4 (1 crédito por caractere)"
            if next_mode == "STUDIO_V3"
            else "Modo Rascunho Eleven v4 Turbo (0,5 crédito por caractere)"
        )
        self.controller.announce(f"Motor ElevenLabs alterado para: {lbl}.")
        bm.update_elevenlabs_config(
            bm.ElevenLabsConfigRequest(quality_mode=next_mode, direction=direction, active_panel="SCRIPT")
        )
        self._refresh_ui()

    def _open_quality_dropdown(self) -> None:
        cur = self.controller.project.settings.elevenlabs_quality_mode
        init_idx = 1 if cur == "STUDIO_V3" else 0
        items = [
            CycleDropdownItem(
                id=opt.id,
                label=opt.label,
                description=opt.description,
                is_current=(opt.id == cur),
            )
            for opt in QUALITY_OPTIONS
        ]
        dlg = CycleDropdownDialog(
            self,
            controller=self.controller,
            title="Modo de Qualidade e Custo da ElevenLabs",
            items=items,
            initial_selected_idx=init_idx,
            origin_element_id="script-timeline-focus-zone",
            origin_control=self.list_ctrl,
            on_select=lambda it: self.cycle_quality_mode(explicit_mode=it.id),
        )
        dlg.ShowModal()
        dlg.Destroy()

    def _open_spatial_dropdown(self) -> None:
        cur_line = self.current_line
        if not cur_line:
            return
        presets = self.controller.spatial_presets or DEFAULT_SPATIAL_PRESETS
        cur_idx = max(0, next((i for i, p in enumerate(presets) if p["id"] == cur_line.spatial_preset), 0))
        items = [
            CycleDropdownItem(
                id=p["id"],
                label=p["label"],
                is_current=(i == cur_idx),
            )
            for i, p in enumerate(presets)
        ]

        def _on_sel(it: CycleDropdownItem) -> None:
            target_spk = (
                getattr(cur_line, "last_generated_speaker", None)
                or get_line_speakers(cur_line)[0]
                or cur_line.speaker
            )
            self.controller.announce(f"Pintura Acústica do personagem {target_spk}: {it.label}.")
            bm.apply_spatial(
                bm.SpatialUpdateRequest(line_id=cur_line.id, preset=SpatialPreset(it.id), speaker=target_spk)
            )
            self._refresh_ui()

        dlg = CycleDropdownDialog(
            self,
            controller=self.controller,
            title="Pintura Acústica e Espacialização da Fala",
            items=items,
            initial_selected_idx=cur_idx,
            origin_element_id="script-timeline-focus-zone",
            origin_control=self.list_ctrl,
            on_select=_on_sel,
        )
        dlg.ShowModal()
        dlg.Destroy()

    def _resolve_scene_event_target(self, cur_scene: Any, ev: Any) -> Tuple[Optional[int], Optional[Any], Optional[int], Optional[Any]]:
        """Localiza a fala e palavra na cena correspondentes ao anchor_word_id de um AudioEvent."""
        anchor_wid = getattr(ev, "anchor_word_id", None)
        if not cur_scene or not anchor_wid:
            return None, None, None, None
        for l_idx, ln in enumerate(cur_scene.lines):
            for w_idx, w in enumerate(ln.words):
                if w.id == anchor_wid:
                    return l_idx, ln, w_idx, w
        return None, None, None, None

    def _focus_scene_event(self, ev_idx: int) -> None:
        cur_scene = self.current_scene
        events = (getattr(cur_scene, "scene_events", None) or []) if cur_scene else []
        if not cur_scene or not (0 <= ev_idx < len(events)):
            return
        self.marker_idx = ev_idx
        ev = events[ev_idx]
        l_idx, ln, w_idx, w = self._resolve_scene_event_target(cur_scene, ev)
        gain_db = float(getattr(ev, "gain_db", 0.0) or 0.0)
        offset_ms = int(getattr(ev, "offset_ms", 0) or 0)
        offset_str = f", iniciando {abs(offset_ms) / 1000.0:.1f}s antes" if offset_ms < 0 else (f", +{offset_ms / 1000.0:.1f}s depois" if offset_ms > 0 else "")
        if ln is not None and w is not None and l_idx is not None and w_idx is not None:
            self.line_idx = l_idx
            self.word_idx = w_idx
            self.controller.select_word_cursor(w.id, w.start_ms, ln.id, cur_scene.id)
            self._refresh_ui()
            self.controller.announce(
                f'Efeito Ancorado {ev_idx + 1} de {len(events)}: {ev.name} na palavra "{w.text}" ({ln.speaker}{offset_str}, volume {gain_db:+.1f} dB).'
            )
        else:
            self.controller.announce(
                f"Efeito Ancorado {ev_idx + 1} de {len(events)}: {ev.name} na cena{offset_str} (volume {gain_db:+.1f} dB)."
            )

    def remove_anchored_sfx_at_cursor(self) -> None:
        cur_word = self.current_word
        cur_scene = self.current_scene
        events = (getattr(cur_scene, "scene_events", None) or []) if cur_scene else []
        target_event_id: Optional[str] = None
        if 0 <= self.marker_idx < len(events):
            focused_ev = events[self.marker_idx]
            ev_wid = getattr(focused_ev, "anchor_word_id", None)
            if ev_wid is None or (cur_word and ev_wid == cur_word.id):
                target_event_id = focused_ev.id
        res = bm.remove_anchored_sfx(
            bm.SfxRemoveRequest(
                word_id=cur_word.id if cur_word else None,
                scene_id=cur_scene.id if cur_scene else None,
                event_id=target_event_id,
                active_panel="SCRIPT",
            )
        )
        if res.get("spoken"):
            self.controller.announce(res["spoken"])
        if res.get("ok"):
            self.marker_idx = -1
            self.sync_from_project()

    def _open_markers_dropdown(self) -> None:
        cur_scene = self.current_scene
        if not cur_scene:
            self.controller.announce("Nenhuma cena ativa no momento.")
            return
        events = getattr(cur_scene, "scene_events", None) or []
        cur_word = self.current_word
        init_ev_id: Optional[str] = None
        if 0 <= self.marker_idx < len(events):
            init_ev_id = events[self.marker_idx].id
        elif cur_word:
            ev_match = next((ev for ev in events if getattr(ev, "anchor_word_id", None) == cur_word.id), None)
            if ev_match:
                init_ev_id = ev_match.id

        dlg = SceneEventsManagerDialog(
            self, controller=self.controller, scene=cur_scene,
            initial_event_id=init_ev_id, origin_element_id="script-timeline-focus-zone",
            origin_control=self.list_ctrl,
        )
        rc = dlg.ShowModal()
        open_vst_ev_id = getattr(dlg, "open_vst_for_event_id", None)
        jump_target = getattr(dlg, "jump_target", None)
        sel_idx = getattr(dlg, "selected_index", getattr(dlg, "selected_idx", 0))
        dlg.Destroy()
        self.sync_from_project()
        if rc == wx.ID_OK and open_vst_ev_id:
            frame = self.GetTopLevelParent()
            if hasattr(frame, "switch_to_panel") and hasattr(frame, "vst_panel"):
                frame.switch_to_panel("VST_RACK", announce=False)
                frame.vst_panel.select_event_target(open_vst_ev_id, announce=True)
                frame.vst_panel.focus_main_control()
            return
        if rc == wx.ID_OK and jump_target is not None:
            cur_events = getattr(self.current_scene, "scene_events", None) or []
            if 0 <= sel_idx < len(cur_events):
                self._focus_scene_event(sel_idx)

    def open_scene_manager_dialog(self) -> None:
        cur_scene = self.current_scene
        cur_line = self.current_line
        dlg = SceneManagerDialog(
            self,
            controller=self.controller,
            current_scene_id=cur_scene.id if cur_scene else None,
            current_line_id=cur_line.id if cur_line else None,
            origin_element_id="script-timeline-focus-zone",
            origin_control=self.list_ctrl,
        )
        rc = dlg.ShowModal()
        jumped_sc_id = getattr(dlg, "jumped_scene_id", None)
        dlg.Destroy()
        if rc == wx.ID_OK and jumped_sc_id:
            self.controller.project.selected_scene_id = jumped_sc_id
            all_scs = getattr(self, "all_scenes", None) or self.controller.get_all_scenes()
            sc_obj = next((s for s in all_scs if s.id == jumped_sc_id), None)
            if sc_obj and sc_obj.lines:
                first_ln = sc_obj.lines[0]
                first_w = first_ln.words[0] if first_ln.words else None
                self.controller.select_word_cursor(
                    first_w.id if first_w else "",
                    first_w.start_ms if first_w else first_ln.start_ms,
                    first_ln.id,
                    sc_obj.id,
                )
        self.sync_from_project()
        self.controller._notify_state_change()

    def _open_chorus_dropdown(self) -> None:
        cur_line = self.current_line
        if not cur_line:
            return
        cur_mode = getattr(cur_line, "chorus_alignment_mode", None) or "ORIGINAL"
        init_idx = max(0, next((i for i, o in enumerate(CHORUS_ALIGN_OPTIONS) if o.id == cur_mode), 0))
        items = [
            CycleDropdownItem(
                id=o.id,
                label=o.label,
                description=o.description,
                is_current=(o.id == cur_mode),
            )
            for o in CHORUS_ALIGN_OPTIONS
        ]

        def _on_sel(it: CycleDropdownItem) -> None:
            res = bm.align_line_chorus(
                bm.LineChorusAlignRequest(
                    line_id=cur_line.id,
                    technique=it.id,
                    auto_play=False,
                    active_panel="SCRIPT",
                )
            )
            if res.get("spoken"):
                self.controller.announce(res["spoken"])
            self._refresh_ui()

        dlg = CycleDropdownDialog(
            self,
            controller=self.controller,
            title="Técnica de Alinhamento de Coro Multi-Voz",
            items=items,
            initial_selected_idx=init_idx,
            origin_element_id="script-timeline-focus-zone",
            origin_control=self.list_ctrl,
            on_select=_on_sel,
        )
        dlg.ShowModal()
        dlg.Destroy()

    def set_exit_anchor_point_at_cursor(self) -> None:
        """Define ou alterna o ponto de saída (end anchor) no efeito de música/ambiência ativo no cursor (Alt+E)."""
        cur_scene = self.current_scene
        cur_line = self.current_line
        cur_word = self.current_word
        if not cur_scene:
            return
        events = getattr(cur_scene, "scene_events", []) or []
        target_ev = None
        for ev in reversed(events):
            if getattr(ev, "layer", None) in (StemLayer.MUSIC, StemLayer.AMBIENCE):
                target_ev = ev
                break
        if not target_ev and events:
            target_ev = events[-1]

        if not target_ev:
            self.controller.announce("Nenhum evento de música ou ambiência ativo na cena atual para definir ponto de saída.")
            return

        target_word_id = cur_word.id if cur_word else (cur_line.words[0].id if cur_line and cur_line.words else None)
        if not target_word_id and cur_line:
            target_word_id = cur_line.id

        if not target_word_id:
            self.controller.announce("Posicione o cursor em uma palavra ou fala para definir o ponto de saída.")
            return

        clear = False
        if getattr(target_ev, "end_anchor_word_id", None) == target_word_id:
            clear = True

        res = bm.update_anchored_sfx_event(
            bm.SfxEventUpdateRequest(
                event_id=target_ev.id,
                end_anchor_word_id=None if clear else target_word_id,
                clear_end_anchor=clear,
                auto_preview=False,
                active_panel="SCRIPT",
            )
        )
        if clear:
            self.controller.announce(f"Ponto de saída removido de {target_ev.name}. O áudio tocará até o final natural.")
        else:
            w_txt = f' na palavra "{cur_word.text}"' if cur_word else ""
            self.controller.announce(f"Ponto de saída definido para {target_ev.name}{w_txt} com fade-out.")
        self._refresh_ui()

    def open_unified_search_dialog(self) -> None:
        """Abre a Busca Unificada no Roteiro (Ctrl+F)."""
        dlg_ref: List[Optional[UnifiedSearchDialog]] = [None]

        def _on_jump(match: Dict[str, Any]) -> None:
            dlg = dlg_ref[0]
            if dlg:
                self.cached_search_matches = list(dlg.filtered_matches)
                try:
                    self.cached_search_idx = dlg.filtered_matches.index(match)
                except ValueError:
                    self.cached_search_idx = 0
            self.jump_to_search_result(match)

        def _on_select_speaker(spk: str) -> None:
            self.select_all_lines_for_speaker(spk)

        dlg = UnifiedSearchDialog(
            parent=self.GetTopLevelParent(),
            controller=self.controller,
            origin_element_id="script-timeline-focus-zone",
            origin_control=self.list_ctrl,
            on_jump=_on_jump,
            on_select_speaker=_on_select_speaker,
        )
        dlg_ref[0] = dlg
        dlg.ShowModal()
        dlg.Destroy()

    def jump_to_search_result(self, match: Dict[str, Any]) -> None:
        """Move o cursor e foco para o resultado da busca."""
        g_idx = match.get("global_index")
        if g_idx is None or not (0 <= g_idx < len(self.flat_lines)):
            line_id = match.get("line_id")
            g_idx = self.global_index_of(line_id)
        if 0 <= g_idx < len(self.flat_lines):
            self.move_to_global(g_idx)
            w_idx = match.get("word_idx")
            if w_idx is not None and self.current_line and 0 <= w_idx < len(self.current_line.words):
                self.move_to_word(w_idx)
            self.announce_line_at(g_idx)

    def navigate_search_occurrences(self, direction: int = 1) -> None:
        """Navega para a próxima (F3) ou anterior (Shift+F3) ocorrência da busca recente."""
        if not self.cached_search_matches:
            self.controller.announce("Nenhuma busca recente. Pressione Ctrl+F para buscar.")
            return
        total = len(self.cached_search_matches)
        self.cached_search_idx = (self.cached_search_idx + direction + total) % total
        match = self.cached_search_matches[self.cached_search_idx]
        self.jump_to_search_result(match)
        preview = match.get("preview") or match.get("snippet") or match.get("matched_text") or match.get("text") or ""
        spk = match.get("speaker") or ""
        self.controller.announce(f"Ocorrência {self.cached_search_idx + 1} de {total}: {spk} — {preview}")

    def select_all_lines_for_speaker(self, speaker: str) -> None:
        """Seleciona em lote todas as falas de um personagem no roteiro."""
        flat = self.flat_lines
        matching_indices = [
            i for i, f in enumerate(flat)
            if (getattr(f["line"], "speaker", "") or "").strip().lower() == speaker.strip().lower()
        ]
        if not matching_indices:
            self.controller.announce(f"Nenhuma fala encontrada para o personagem {speaker}.")
            return
        matching_ids = [flat[i]["line"].id for i in matching_indices]
        first_idx = matching_indices[0]
        last_idx = matching_indices[-1]
        self.move_to_global(first_idx)
        self.selection = {
            "kind": "lines",
            "anchor_line_id": flat[first_idx]["line"].id,
            "focus_line_id": flat[last_idx]["line"].id,
            "line_ids": matching_ids,
        }
        res = self.apply_selection(self.selection, "BATCH_SPEAKER_SELECT")
        self.controller.announce(f"{len(matching_ids)} falas de {speaker} selecionadas.")

    def open_jump_direct_dialog(self) -> None:
        """Abre o diálogo de Salto Direto por fala ou tempo (Ctrl+G)."""
        def _on_jump(target: Dict[str, Any]) -> None:
            self.jump_direct(target)

        dlg = JumpDirectDialog(
            parent=self.GetTopLevelParent(),
            controller=self.controller,
            origin_element_id="script-timeline-focus-zone",
            origin_control=self.list_ctrl,
            on_jump=_on_jump,
        )
        dlg.ShowModal()
        dlg.Destroy()

    def jump_direct(self, target: Dict[str, Any]) -> None:
        """Executa salto direto por número ordinal de fala ou tempo em segundos."""
        mode = target.get("mode")
        flat = self.flat_lines
        if not flat:
            self.controller.announce("Roteiro vazio.")
            return

        if mode == "line":
            ord_num = target.get("line_ordinal", 1)
            g_idx = max(0, min(len(flat) - 1, ord_num - 1))
            self.move_to_global(g_idx)
            self.announce_line_at(g_idx, prefix=f"Salto direto para fala {ord_num}: ")
        elif mode == "time":
            target_sec = float(target.get("seconds", 0.0))
            target_ms = int(target_sec * 1000)
            best_idx = 0
            best_diff = float("inf")
            for idx, f in enumerate(flat):
                ln = f["line"]
                start = getattr(ln, "start_ms", 0) or 0
                end = getattr(ln, "end_ms", start) or start
                if start <= target_ms <= end:
                    best_idx = idx
                    break
                diff = min(abs(target_ms - start), abs(target_ms - end))
                if diff < best_diff:
                    best_diff = diff
                    best_idx = idx

            self.move_to_global(best_idx)
            cur_line = self.current_line
            if cur_line and cur_line.words:
                best_w = 0
                best_w_diff = float("inf")
                for w_i, w in enumerate(cur_line.words):
                    ws = getattr(w, "start_ms", 0) or 0
                    we = getattr(w, "end_ms", ws) or ws
                    if ws <= target_ms <= we:
                        best_w = w_i
                        break
                    wd = min(abs(target_ms - ws), abs(target_ms - we))
                    if wd < best_w_diff:
                        best_w_diff = wd
                        best_w = w_i
                self.move_to_word(best_w)
            self.announce_line_at(best_idx, prefix=f"Salto direto para {target_sec:g}s: ")

    def focus_vst_for_character(self) -> None:
        """Abre o Rack VST focado no processamento vocal do personagem da fala atual (Ctrl+Alt+V)."""
        cur_line = self.current_line
        if not cur_line or not cur_line.speaker:
            self.controller.announce("Nenhuma fala ou personagem ativo para focar o Rack VST.")
            return
        frame = self.GetTopLevelParent()
        if hasattr(frame, "vst_panel") and hasattr(frame, "switch_to_panel"):
            frame.vst_panel.set_target("CHARACTER", cur_line.speaker)
            frame.switch_to_panel("VST_RACK", announce=False)
            frame.vst_panel.focus_main_control()
            self.controller.announce(f"Rack VST focado no personagem {cur_line.speaker}.")

    def focus_vst_for_line(self) -> None:
        """Abre o Rack VST focado no processamento exclusivo da fala atual (Ctrl+Alt+F)."""
        cur_line = self.current_line
        if not cur_line:
            self.controller.announce("Nenhuma fala ativa para focar o Rack VST.")
            return
        frame = self.GetTopLevelParent()
        if hasattr(frame, "vst_panel") and hasattr(frame, "switch_to_panel"):
            frame.vst_panel.set_target("LINE", cur_line.id)
            frame.switch_to_panel("VST_RACK", announce=False)
            frame.vst_panel.focus_main_control()
            self.controller.announce(f"Rack VST focado na fala {cur_line.speaker}: {cur_line.id}.")

    # ---------- Menu de Contexto Nativo do Windows (`AppsKey` / `Shift+F10`) ----------
    def _on_context_menu(self, _event: wx.ContextMenuEvent) -> None:
        cur_line = self.current_line
        cur_word = self.current_word
        if not cur_line:
            return
        menu = wx.Menu()
        m_play = menu.Append(wx.ID_ANY, f'Reproduzir Fala de {cur_line.speaker}\tEspaço')
        m_gen = menu.Append(wx.ID_ANY, "Gerar Voz na ElevenLabs (Cache SHA-256)\tG")
        m_retake = menu.Append(wx.ID_ANY, "Forçar Novo Take na ElevenLabs\tShift+G")
        menu.AppendSeparator()
        m_search = menu.Append(wx.ID_ANY, "Busca Unificada no Roteiro...\tCtrl+F")
        m_jump = menu.Append(wx.ID_ANY, "Salto Direto no Roteiro (Fala ou Tempo)...\tCtrl+G")
        menu.AppendSeparator()
        m_edit_txt = menu.Append(wx.ID_ANY, "Editar Texto e Tags [...] da Fala\tF")
        m_edit_spk = menu.Append(wx.ID_ANY, "Editar Nome do Personagem\tShift+F")
        m_ins_after = menu.Append(wx.ID_ANY, "Inserir Falas Depois Desta\tInsert")
        m_ins_before = menu.Append(wx.ID_ANY, "Inserir Falas Antes Desta\tShift+Insert")
        menu.AppendSeparator()
        m_catalog = menu.Append(wx.ID_ANY, "Abrir Catálogo de Vozes & Voice Design\tV")
        m_tracks = menu.Append(wx.ID_ANY, "Gerenciar Faixas de Voz e Takes da Fala\tShift+L")
        m_spatial = menu.Append(wx.ID_ANY, "Escolher Pintura Acústica (Espacialização)\tAlt+S")
        m_vst_spk = menu.Append(wx.ID_ANY, f"Abrir Rack VST para o Personagem {cur_line.speaker}\tCtrl+Alt+V")
        m_vst_ln = menu.Append(wx.ID_ANY, "Abrir Rack VST para Esta Fala\tCtrl+Alt+F")
        menu.AppendSeparator()
        m_sfx = menu.Append(wx.ID_ANY, f'Ancorar Efeito Sonoro na Palavra "{cur_word.text if cur_word else ""}"\tE')
        m_sfx_nav = menu.Append(wx.ID_ANY, "Gerenciador de Efeitos Sonoros Ancorados na Cena...\tCtrl+Tab")
        m_exit_pt = menu.Append(wx.ID_ANY, "Definir Ponto de Saída de Música/Ambiência no Cursor\tAlt+E")
        m_sfx_rem = menu.Append(
            wx.ID_ANY,
            f'Remover Efeito Sonoro Ancorado da Palavra "{cur_word.text if cur_word else ""}"\tShift+Delete',
        )
        m_scene_mgr = menu.Append(wx.ID_ANY, "Gerenciador Estrutural de Cenas (Criar, Dividir, Fundir)...\tAlt+C")
        menu.AppendSeparator()
        m_details = menu.Append(wx.ID_ANY, "Ouvir Detalhes Completos da Fala\tH")
        m_cut_w = menu.Append(wx.ID_ANY, "Cortar Palavra / Seleção com Ripple\tDelete")
        m_merge_ln = menu.Append(wx.ID_ANY, "Unir Fala Atual com a Próxima\tCtrl+M")
        m_del_ln = menu.Append(wx.ID_ANY, "Apagar Fala Inteira com Ripple\tCtrl+Backspace")

        self.Bind(
            wx.EVT_MENU,
            lambda _e: self.controller.start_playback(
                cursor_ms=cur_word.start_ms if cur_word else cur_line.start_ms,
                mode="LINE_ONLY",
                line_id=cur_line.id,
                word_id=cur_word.id if cur_word else None,
            ),
            m_play,
        )
        self.Bind(wx.EVT_MENU, lambda _e: self.trigger_generation(force_new=False), m_gen)
        self.Bind(wx.EVT_MENU, lambda _e: self.trigger_generation(force_new=True), m_retake)
        self.Bind(wx.EVT_MENU, lambda _e: self.open_unified_search_dialog(), m_search)
        self.Bind(wx.EVT_MENU, lambda _e: self.open_jump_direct_dialog(), m_jump)
        self.Bind(wx.EVT_MENU, lambda _e: self.open_line_edit_dialog(), m_edit_txt)
        self.Bind(wx.EVT_MENU, lambda _e: self.open_speaker_edit_dialog(), m_edit_spk)
        self.Bind(wx.EVT_MENU, lambda _e: self.open_insert_lines_dialog("after"), m_ins_after)
        self.Bind(wx.EVT_MENU, lambda _e: self.open_insert_lines_dialog("before"), m_ins_before)
        self.Bind(wx.EVT_MENU, lambda _e: self.open_voice_catalog_dialog("MY_VOICES"), m_catalog)
        self.Bind(wx.EVT_MENU, lambda _e: self.open_voice_tracks_dialog(), m_tracks)
        self.Bind(wx.EVT_MENU, lambda _e: self._open_spatial_dropdown(), m_spatial)
        self.Bind(wx.EVT_MENU, lambda _e: self.focus_vst_for_character(), m_vst_spk)
        self.Bind(wx.EVT_MENU, lambda _e: self.focus_vst_for_line(), m_vst_ln)
        self.Bind(
            wx.EVT_MENU,
            lambda _e: self._open_markers_dropdown(),
            m_sfx,
        )
        self.Bind(wx.EVT_MENU, lambda _e: self._open_markers_dropdown(), m_sfx_nav)
        self.Bind(wx.EVT_MENU, lambda _e: self.set_exit_anchor_point_at_cursor(), m_exit_pt)
        self.Bind(wx.EVT_MENU, lambda _e: self.remove_anchored_sfx_at_cursor(), m_sfx_rem)
        self.Bind(wx.EVT_MENU, lambda _e: self.open_scene_manager_dialog(), m_scene_mgr)
        self.Bind(
            wx.EVT_MENU,
            lambda _e: self.controller.announce(
                self.line_details(cur_line, self.line_idx, len(self.current_scene.lines if self.current_scene else []), self.current_scene)
            ),
            m_details,
        )
        self.Bind(
            wx.EVT_MENU,
            lambda _e: self.handle_key_event(wx.WXK_DELETE),
            m_cut_w,
        )
        self.Bind(
            wx.EVT_MENU,
            lambda _e: self.merge_current_or_selected_lines(),
            m_merge_ln,
        )
        self.Bind(
            wx.EVT_MENU,
            lambda _e: self.delete_lines_with_ripple([cur_line.id]),
            m_del_ln,
        )

        self.PopupMenu(menu)
        menu.Destroy()
