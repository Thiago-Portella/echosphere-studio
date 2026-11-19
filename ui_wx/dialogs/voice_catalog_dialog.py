# Role: controller
"""Diálogo Nativo do Catálogo de Vozes, Biblioteca da Comunidade e Voice Design."""
from __future__ import annotations

import logging
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple
import wx

import backend.main as bm
from backend.services.voice_catalog_policy import (
    AGE_FILTERS,
    CATEGORY_FILTERS,
    COMMUNITY_CATEGORY_FILTERS,
    COMMUNITY_VOICE_SORT_OPTIONS,
    GENDER_FILTERS,
    LANGUAGE_FILTERS,
    MY_VOICE_SORT_OPTIONS,
)
from ui_wx.controller import GenJob, StudioController
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog, CycleDropdownItem
from ui_wx.dialogs.voice_filter_dialog import VoiceFilterDialog
from ui_wx.dialogs.voice_profile_dialog import VoiceProfileBuilderDialog
from ui_wx.dialogs.voice_regen_dialog import VoiceChangeRegenDialog
from ui_wx.focus_guard import allow_tab_in_char, is_auto_repeat, is_window_alive, safe_focus, schedule_safe_focus

_LOGGER = logging.getLogger(__name__)

DESIGN_GENDER_OPTIONS = [
    {"id": "", "label": "Qualquer Gênero"},
    {"id": "male", "label": "Masculino"},
    {"id": "female", "label": "Feminino"},
]

DESIGN_AGE_OPTIONS = [
    {"id": "", "label": "Qualquer Idade"},
    {"id": "young", "label": "Jovem"},
    {"id": "middle_aged", "label": "Adulto"},
    {"id": "old", "label": "Ancião / Idoso"},
]

DEFAULT_COMMUNITY_VOICES: List[Dict[str, Any]] = [
    {
        "voice_id": "comm-1-eldrin",
        "name": "Eldrin, o Guardião Arcano",
        "public_owner_id": "pub-owner-101",
        "category": "characters",
        "gender": "Masculino",
        "age": "Ancião",
        "accent": "Português Neutro",
        "language": "pt",
        "use_case": "Fantasia Épica",
        "description": "Voz mística, grave e solene, com ressonância profunda de mago ancestral.",
        "preview_url": "https://cdn.elevenlabs.io/previews/eldrin.mp3",
    },
    {
        "voice_id": "comm-2-valeria",
        "name": "Valeria, Feiticeira da Floresta",
        "public_owner_id": "pub-owner-102",
        "category": "characters",
        "gender": "Feminino",
        "age": "Adulto",
        "accent": "Português Claro",
        "language": "pt",
        "use_case": "Mistério & Magia",
        "description": "Voz sussurrada e envolvente, tom penetrante e timbre aveludado.",
        "preview_url": "https://cdn.elevenlabs.io/previews/valeria.mp3",
    },
    {
        "voice_id": "comm-3-kaelen",
        "name": "Kaelen, Guerreiro Viking",
        "public_owner_id": "pub-owner-103",
        "category": "characters",
        "gender": "Masculino",
        "age": "Adulto",
        "accent": "Nórdico Rouco",
        "language": "pt",
        "use_case": "Aventura & Batalha",
        "description": "Voz rústica, áspera e autoritária de líder guerreiro veterano.",
        "preview_url": "https://cdn.elevenlabs.io/previews/kaelen.mp3",
    },
    {
        "voice_id": "comm-4-sylvia",
        "name": "Sylvia, Narradora Dramática",
        "public_owner_id": "pub-owner-104",
        "category": "narrative",
        "gender": "Feminino",
        "age": "Adulto",
        "accent": "Português Nobre",
        "language": "pt",
        "use_case": "Audiolivro & Suspense",
        "description": "Voz elegante, cadenciada e expressiva, ideal para narração de audio-dramas.",
        "preview_url": "https://cdn.elevenlabs.io/previews/sylvia.mp3",
    },
    {
        "voice_id": "comm-5-marcus",
        "name": "Marcus, Voz do Infinito",
        "public_owner_id": "pub-owner-105",
        "category": "conversational",
        "gender": "Masculino",
        "age": "Jovem",
        "accent": "Urbano Moderno",
        "language": "pt",
        "use_case": "Ficção Científica",
        "description": "Voz limpa, direta e tecnológica com excelente articulação de termos.",
        "preview_url": "https://cdn.elevenlabs.io/previews/marcus.mp3",
    },
]

DEFAULT_DESIGN_SAMPLE_TEXT = (
    "Alô? Posto Central, na escuta? Aqui é a Torre Sete, câmbio. "
    "As luzes do horizonte começaram a piscar sobre a floresta silenciosa, "
    "e precisamos confirmar se a equipe chegou em segurança."
)


def ensure_min_design_sample_length(raw: str) -> str:
    base = (raw or "").strip() or DEFAULT_DESIGN_SAMPLE_TEXT
    if len(base) >= 110:
        return base[:950]
    padding = (
        " As palavras ecoaram suavemente pelo ambiente enquanto todos ouviam com atenção "
        "cada detalhe daquela conversa tão importante para a nossa história."
    )
    return f"{base}{padding}"[:950]


def _format_gender_pt(raw_gender: str) -> str:
    g = (raw_gender or "").strip().lower()
    if g in ("female", "feminino", "feminina", "mulher"):
        return "Feminino"
    if g in ("male", "masculino", "masculina", "homem"):
        return "Masculino"
    if g in ("neutral", "neutro", "neutra"):
        return "Neutro"
    return raw_gender.strip() or "Voz"


def _format_age_pt(raw_age: str) -> str:
    a = (raw_age or "").strip().lower()
    if a in ("young", "jovem"):
        return "Jovem"
    if a in ("middle_aged", "middle aged", "middle-aged"):
        return "Meia-idade"
    if a in ("old", "idoso", "idosa", "senior", "elderly"):
        return "Idoso"
    if a in ("mature", "maduro", "madura"):
        return "Maduro"
    return raw_age.strip() or "Adulto"


def _format_origin_short_pt(category_raw: str) -> str:
    c = (category_raw or "").strip().lower()
    if c in ("generated", "cloned"):
        return "Minha Voz"
    if c == "premade":
        return "Oficial"
    if c == "professional":
        return "Biblioteca Pro"
    if c == "community":
        return "Comunidade"
    return category_raw.strip() or "Catálogo"


class VoiceCatalogDialog(wx.Dialog):
    """Explorador Completo de Vozes (Minhas Vozes, Comunidade e Voice Design) a Custo Zero."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        target_speaker: str = "NARRADOR",
        target_line_id: Optional[str] = None,
        initial_tab: str = "MY_VOICES",  # 'MY_VOICES' | 'COMMUNITY' | 'DESIGN'
        initial_query: str = "",
        initial_prompt: str = "",
        sample_text: str = "",
        origin_element_id: str = "script-timeline-focus-zone",
        origin_control: Optional[wx.Window] = None,
        origin_panel: Optional[str] = None,
    ) -> None:
        super().__init__(
            parent,
            title=f"Catálogo de Vozes & Voice Design — Escalando para {target_speaker}",
            size=(940, 640),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.controller = controller
        self.target_speaker = (target_speaker or "NARRADOR").strip().upper()
        self.target_line_id = target_line_id or self.controller.project.selected_line_id
        self.origin_element_id = origin_element_id
        self.origin_control = origin_control
        self.origin_panel: str = origin_panel or getattr(controller, "active_panel", "SCRIPT") or "SCRIPT"
        self._closed_handled: bool = False
        self._suppress_search_text_event: bool = False
        self._comm_live_fetched_once: bool = False

        cast = self.controller.project.voice_cast.get(self.target_speaker)
        self.current_voice_id = getattr(cast, "voice_id", "") if cast else ""

        # Estado Aba 1 (Minhas Vozes)
        self.my_voices: List[Dict[str, Any]] = list(self.controller.voice_catalog_items)
        self.my_gender_idx: int = 0
        self.my_age_idx: int = 0
        self.my_lang_idx: int = 1  # Padrão Aba 1: "Todos os Idiomas" para exibir todas as vozes da conta
        self.my_cat_idx: int = 0
        self.my_sort_idx: int = 0  # Padrão Aba 1: "Salvas Mais Recentemente Primeiro" ("recent")
        self.my_selected_idx: int = 0

        # Estado Aba 2 (Comunidade)
        self.comm_voices: List[Dict[str, Any]] = list(DEFAULT_COMMUNITY_VOICES)
        self.comm_gender_idx: int = 0
        self.comm_age_idx: int = 0
        self.comm_lang_idx: int = 0  # Padrão Aba 2: "Português (Brasil)" para evitar poluição de outros idiomas
        self.comm_cat_idx: int = 0
        self.comm_sort_idx: int = 0  # Padrão Aba 2: "Mais Recentes Primeiro" ("recent")
        self.comm_selected_idx: int = 0
        self.comm_page: int = 0
        self.comm_page_size: int = 30
        self.comm_has_more: bool = False
        self.comm_total_count: int = len(self.comm_voices)
        self._comm_loading_more: bool = False

        # Estado Aba 3 (Voice Design)
        self.design_gender_idx: int = 0
        self.design_age_idx: int = 0
        self.design_takes: List[Dict[str, Any]] = []
        self.design_selected_take_idx: int = 0

        self._comm_debounce_timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, self._on_comm_debounce_timer, self._comm_debounce_timer)

        self._build_ui(initial_query, initial_prompt, sample_text)
        self._search_my_voices(initial_query, announce_res=False, preserve_current_voice=not bool(initial_query))
        self._populate_comm_list()
        self._update_comm_pagination_ui()

        # Seleciona a aba inicial solicitada
        tab_map = {"MY_VOICES": 0, "COMMUNITY": 1, "DESIGN": 2}
        tab_idx = tab_map.get(initial_tab, 0)
        self.notebook.ChangeSelection(tab_idx)
        if initial_tab == "COMMUNITY":
            self._comm_live_fetched_once = True
            self._search_comm_voices(announce_res=False)
        self._announce_tab_entry(initial_tab)
        self._schedule_tab_focus(initial_tab)

    def _build_ui(self, initial_query: str, initial_prompt: str, sample_text: str) -> None:
        root_sizer = wx.BoxSizer(wx.VERTICAL)

        lbl_top = wx.StaticText(
            self,
            label=(
                f"Personagem Alvo: {self.target_speaker} | "
                "Alt+1=Minhas Vozes, Alt+2=Comunidade, Alt+3=Voice Design | "
                "F2=Filtros/Ordenação | F3=Limpar | F7/Alt+F=Favoritar/Remover | F8/Alt+O=Ordenar | Espaço=Ouvir | H=Descrição | Enter=Escalar"
            ),
        )
        root_sizer.Add(lbl_top, 0, wx.ALL | wx.EXPAND, 8)

        self.notebook = wx.Notebook(self, name="Abas do Catálogo de Vozes")

        # --- ABA 1: MINHAS VOZES ---
        tab1 = wx.Panel(self.notebook)
        s1 = wx.BoxSizer(wx.VERTICAL)
        filter_row1 = wx.BoxSizer(wx.HORIZONTAL)

        lbl_q1 = wx.StaticText(tab1, label="&Buscar voz (PT/EN):")
        self.my_search_input = wx.TextCtrl(
            tab1, value=initial_query, style=wx.TE_PROCESS_ENTER, name="Buscar em Minhas Vozes"
        )
        self.my_gender_choice = wx.Choice(
            tab1, choices=[g["label"] for g in GENDER_FILTERS], name="Filtro de Gênero"
        )
        self.my_gender_choice.SetSelection(0)
        self.my_age_choice = wx.Choice(
            tab1, choices=[a["label"] for a in AGE_FILTERS], name="Filtro de Idade"
        )
        self.my_age_choice.SetSelection(0)
        self.my_cat_choice = wx.Choice(
            tab1, choices=[c["label"] for c in CATEGORY_FILTERS], name="Filtro de Origem"
        )
        self.my_cat_choice.SetSelection(0)
        self.my_sort_choice = wx.Choice(
            tab1, choices=[s["label"] for s in MY_VOICE_SORT_OPTIONS], name="Ordenar Minhas Vozes (F8 / Alt+O)"
        )
        self.my_sort_choice.SetSelection(self.my_sort_idx)
        btn_filter1 = wx.Button(tab1, label="Filtros (&F2)")
        btn_clear1 = wx.Button(tab1, label="Limpar (F&3)")
        btn_refresh1 = wx.Button(tab1, label="Atualizar (&F5)")

        filter_row1.Add(lbl_q1, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        filter_row1.Add(self.my_search_input, 1, wx.RIGHT | wx.EXPAND, 6)
        filter_row1.Add(self.my_gender_choice, 0, wx.RIGHT, 4)
        filter_row1.Add(self.my_age_choice, 0, wx.RIGHT, 4)
        filter_row1.Add(self.my_cat_choice, 0, wx.RIGHT, 4)
        filter_row1.Add(self.my_sort_choice, 0, wx.RIGHT, 4)
        filter_row1.Add(btn_filter1, 0, wx.RIGHT, 4)
        filter_row1.Add(btn_clear1, 0, wx.RIGHT, 4)
        filter_row1.Add(btn_refresh1, 0)
        s1.Add(filter_row1, 0, wx.ALL | wx.EXPAND, 8)

        self.my_list_ctrl = wx.ListCtrl(
            tab1,
            style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN | wx.WANTS_CHARS,
            name="Lista de Minhas Vozes Salvas",
        )
        self.my_list_ctrl.InsertColumn(0, "#", width=42)
        self.my_list_ctrl.InsertColumn(1, "Nome da Voz", width=220)
        self.my_list_ctrl.InsertColumn(2, "Gênero / Idade", width=130)
        self.my_list_ctrl.InsertColumn(3, "Categoria / Uso", width=150)
        self.my_list_ctrl.InsertColumn(4, "Descrição (Tecla H lê completa)", width=290)
        s1.Add(self.my_list_ctrl, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

        act_row1 = wx.BoxSizer(wx.HORIZONTAL)
        btn_prev1 = wx.Button(tab1, label="&Ouvir Amostra (Espaço)")
        btn_details1 = wx.Button(tab1, label="&Descrição Completa (H)")
        btn_fav1 = wx.Button(tab1, label="Fa&voritar / Remover da Conta (F7 / Alt+F)")
        btn_assign1 = wx.Button(tab1, label="&Escalar Voz (Enter)")
        btn_synth1 = wx.Button(tab1, label="Escalar e &Sintetizar (Ctrl+Enter)")
        btn_layer1 = wx.Button(tab1, label="Adicionar como &Camada (Shift+Enter)")
        act_row1.Add(btn_prev1, 0, wx.RIGHT, 6)
        act_row1.Add(btn_details1, 0, wx.RIGHT, 6)
        act_row1.Add(btn_fav1, 0, wx.RIGHT, 6)
        act_row1.Add(btn_assign1, 0, wx.RIGHT, 6)
        act_row1.Add(btn_synth1, 0, wx.RIGHT, 6)
        act_row1.Add(btn_layer1, 0)
        s1.Add(act_row1, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)
        tab1.SetSizer(s1)

        # --- ABA 2: COMUNIDADE ---
        tab2 = wx.Panel(self.notebook)
        s2 = wx.BoxSizer(wx.VERTICAL)
        filter_row2 = wx.BoxSizer(wx.HORIZONTAL)

        lbl_q2 = wx.StaticText(tab2, label="&Buscar na Comunidade:")
        self.comm_search_input = wx.TextCtrl(
            tab2, value=initial_query, style=wx.TE_PROCESS_ENTER, name="Buscar na Biblioteca da Comunidade"
        )
        self.comm_gender_choice = wx.Choice(
            tab2, choices=[g["label"] for g in GENDER_FILTERS], name="Gênero Comunidade"
        )
        self.comm_gender_choice.SetSelection(0)
        self.comm_age_choice = wx.Choice(
            tab2, choices=[a["label"] for a in AGE_FILTERS], name="Idade Comunidade"
        )
        self.comm_age_choice.SetSelection(0)
        self.comm_lang_choice = wx.Choice(
            tab2, choices=[l["label"] for l in LANGUAGE_FILTERS], name="Idioma Comunidade"
        )
        self.comm_lang_choice.SetSelection(self.comm_lang_idx)
        self.comm_cat_choice = wx.Choice(
            tab2, choices=[c["label"] for c in COMMUNITY_CATEGORY_FILTERS], name="Estilo Comunidade"
        )
        self.comm_cat_choice.SetSelection(0)
        self.comm_sort_choice = wx.Choice(
            tab2, choices=[s["label"] for s in COMMUNITY_VOICE_SORT_OPTIONS], name="Ordenar Comunidade (F8 / Alt+O)"
        )
        self.comm_sort_choice.SetSelection(self.comm_sort_idx)
        btn_filter2 = wx.Button(tab2, label="Filtros (&F2)")
        btn_clear2 = wx.Button(tab2, label="Limpar (F&3)")
        btn_search2 = wx.Button(tab2, label="Pesquisar (&F5)")

        filter_row2.Add(lbl_q2, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        filter_row2.Add(self.comm_search_input, 1, wx.RIGHT | wx.EXPAND, 6)
        filter_row2.Add(self.comm_gender_choice, 0, wx.RIGHT, 4)
        filter_row2.Add(self.comm_age_choice, 0, wx.RIGHT, 4)
        filter_row2.Add(self.comm_lang_choice, 0, wx.RIGHT, 4)
        filter_row2.Add(self.comm_cat_choice, 0, wx.RIGHT, 4)
        filter_row2.Add(self.comm_sort_choice, 0, wx.RIGHT, 4)
        filter_row2.Add(btn_filter2, 0, wx.RIGHT, 4)
        filter_row2.Add(btn_clear2, 0, wx.RIGHT, 4)
        filter_row2.Add(btn_search2, 0)
        s2.Add(filter_row2, 0, wx.ALL | wx.EXPAND, 8)

        self.comm_list_ctrl = wx.ListCtrl(
            tab2,
            style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN | wx.WANTS_CHARS,
            name="Vozes da Biblioteca da Comunidade",
        )
        self.comm_list_ctrl.InsertColumn(0, "#", width=42)
        self.comm_list_ctrl.InsertColumn(1, "Nome da Voz", width=220)
        self.comm_list_ctrl.InsertColumn(2, "Gênero / Idade", width=130)
        self.comm_list_ctrl.InsertColumn(3, "Idioma / Sotaque", width=150)
        self.comm_list_ctrl.InsertColumn(4, "Descrição (Tecla H lê completa)", width=290)
        s2.Add(self.comm_list_ctrl, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

        act_row2 = wx.BoxSizer(wx.HORIZONTAL)
        btn_prev2 = wx.Button(tab2, label="&Ouvir Amostra (Espaço)")
        btn_details2 = wx.Button(tab2, label="&Descrição Completa (H)")
        btn_fav2 = wx.Button(tab2, label="Fa&voritar na Conta (F7 / Alt+F)")
        btn_add2 = wx.Button(tab2, label="&Adicionar e Escalar (Enter)")
        btn_layer2 = wx.Button(tab2, label="Adicionar como &Camada (Shift+Enter)")
        self.btn_comm_load_more = wx.Button(tab2, label="Carregar &Mais (+30) (F6 / Alt+PgDn)")
        act_row2.Add(btn_prev2, 0, wx.RIGHT, 6)
        act_row2.Add(btn_details2, 0, wx.RIGHT, 6)
        act_row2.Add(btn_fav2, 0, wx.RIGHT, 6)
        act_row2.Add(btn_add2, 0, wx.RIGHT, 6)
        act_row2.Add(btn_layer2, 0, wx.RIGHT, 6)
        act_row2.Add(self.btn_comm_load_more, 0)
        s2.Add(act_row2, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)
        tab2.SetSizer(s2)

        # --- ABA 3: VOICE DESIGN ---
        tab3 = wx.Panel(self.notebook)
        s3 = wx.BoxSizer(wx.VERTICAL)

        lbl_p3 = wx.StaticText(
            tab3,
            label="&Descrição da Voz (Prompt para Voice Design — pressione Ctrl+P para o Construtor Estruturado de Perfil):",
        )
        s3.Add(lbl_p3, 0, wx.TOP | wx.LEFT | wx.RIGHT, 8)
        self.design_prompt_input = wx.TextCtrl(
            tab3,
            value=initial_prompt,
            style=wx.TE_PROCESS_ENTER,
            name="Prompt de Descrição da Voz",
        )
        s3.Add(self.design_prompt_input, 0, wx.ALL | wx.EXPAND, 8)

        lbl_s3 = wx.StaticText(tab3, label="&Texto de Amostra (mínimo 110 caracteres):")
        s3.Add(lbl_s3, 0, wx.LEFT | wx.RIGHT, 8)
        self.design_sample_input = wx.TextCtrl(
            tab3,
            value=sample_text or DEFAULT_DESIGN_SAMPLE_TEXT,
            style=wx.TE_PROCESS_ENTER,
            name="Texto de Amostra do Voice Design",
        )
        s3.Add(self.design_sample_input, 0, wx.ALL | wx.EXPAND, 8)

        opt_row3 = wx.BoxSizer(wx.HORIZONTAL)
        self.design_gender_choice = wx.Choice(
            tab3, choices=[g["label"] for g in DESIGN_GENDER_OPTIONS], name="Gênero Voice Design (F2)"
        )
        self.design_gender_choice.SetSelection(0)
        self.design_age_choice = wx.Choice(
            tab3, choices=[a["label"] for a in DESIGN_AGE_OPTIONS], name="Idade Voice Design (F3)"
        )
        self.design_age_choice.SetSelection(0)
        btn_profile_builder = wx.Button(tab3, label="Construtor de &Perfil de Voz (Ctrl+P)")
        btn_gen_takes = wx.Button(tab3, label="&Gerar 3 Takes de Amostra (G)")

        opt_row3.Add(wx.StaticText(tab3, label="Gênero:"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
        opt_row3.Add(self.design_gender_choice, 0, wx.RIGHT, 8)
        opt_row3.Add(wx.StaticText(tab3, label="Idade:"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
        opt_row3.Add(self.design_age_choice, 0, wx.RIGHT, 8)
        opt_row3.Add(btn_profile_builder, 0, wx.RIGHT, 8)
        opt_row3.Add(btn_gen_takes, 0)
        s3.Add(opt_row3, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

        self.design_takes_list = wx.ListCtrl(
            tab3,
            style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN | wx.WANTS_CHARS,
            name="Takes Gerados pelo Voice Design",
        )
        self.design_takes_list.InsertColumn(0, "#", width=45)
        self.design_takes_list.InsertColumn(1, "Take de Amostra", width=260)
        self.design_takes_list.InsertColumn(2, "Duração", width=110)
        self.design_takes_list.InsertColumn(3, "ID Gerado", width=240)
        s3.Add(self.design_takes_list, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

        save_row3 = wx.BoxSizer(wx.HORIZONTAL)
        save_row3.Add(wx.StaticText(tab3, label="&Nome para Salvar a Voz:"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        self.design_name_input = wx.TextCtrl(
            tab3,
            value=f"{self.target_speaker} (Voz Original)",
            style=wx.TE_PROCESS_ENTER,
            name="Nome da Nova Voz",
        )
        btn_prev_take = wx.Button(tab3, label="&Ouvir Take (Espaço)")
        btn_save_take = wx.Button(tab3, label="&Salvar na Conta e Escalar (Enter)")
        save_row3.Add(self.design_name_input, 1, wx.RIGHT | wx.EXPAND, 8)
        save_row3.Add(btn_prev_take, 0, wx.RIGHT, 6)
        save_row3.Add(btn_save_take, 0)
        s3.Add(save_row3, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)
        tab3.SetSizer(s3)

        self.notebook.AddPage(tab1, "1. Minhas Vozes Salvas (Alt+1)")
        self.notebook.AddPage(tab2, "2. Biblioteca da Comunidade (Alt+2)")
        self.notebook.AddPage(tab3, "3. Criar Voz — Voice Design (Alt+3)")
        root_sizer.Add(self.notebook, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

        footer_row = wx.BoxSizer(wx.HORIZONTAL)
        footer_row.AddStretchSpacer(1)
        btn_close = wx.Button(self, wx.ID_ANY, label="&Fechar Catálogo (Escape)")
        footer_row.Add(btn_close, 0)
        root_sizer.Add(footer_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

        self.SetSizer(root_sizer)
        self.CentreOnParent()

        # Eventos Aba 1
        self.my_search_input.Bind(wx.EVT_TEXT, self._on_my_search_text)
        self.my_search_input.Bind(wx.EVT_KEY_DOWN, self._on_my_key_down)
        self.my_list_ctrl.Bind(wx.EVT_KEY_DOWN, self._on_my_key_down)
        self.my_list_ctrl.Bind(wx.EVT_CHAR, allow_tab_in_char)
        self.my_list_ctrl.Bind(wx.EVT_CONTEXT_MENU, self._on_my_context_menu)
        self.my_gender_choice.Bind(wx.EVT_CHOICE, self._on_my_gender_choice)
        self.my_age_choice.Bind(wx.EVT_CHOICE, self._on_my_age_choice)
        self.my_cat_choice.Bind(wx.EVT_CHOICE, self._on_my_cat_choice)
        self.my_sort_choice.Bind(wx.EVT_CHOICE, self._on_my_sort_choice)
        btn_filter1.Bind(wx.EVT_BUTTON, lambda _e: self.open_quick_filter_dialog())
        btn_clear1.Bind(wx.EVT_BUTTON, lambda _e: self.reset_active_tab_filters())
        btn_refresh1.Bind(wx.EVT_BUTTON, lambda _e: self._search_my_voices(self.my_search_input.GetValue(), refresh=True, announce_res=True))
        btn_prev1.Bind(wx.EVT_BUTTON, lambda _e: self._preview_my_voice())
        btn_details1.Bind(wx.EVT_BUTTON, lambda _e: self._announce_my_voice_details(self.my_selected_idx))
        btn_fav1.Bind(wx.EVT_BUTTON, lambda _e: self.toggle_active_tab_favorite())
        btn_assign1.Bind(wx.EVT_BUTTON, lambda _e: self._assign_my_voice(synthesize_now=False))
        btn_synth1.Bind(wx.EVT_BUTTON, lambda _e: self._assign_my_voice(synthesize_now=True))
        btn_layer1.Bind(wx.EVT_BUTTON, lambda _e: self._append_my_voice_layer())

        # Eventos Aba 2
        self.comm_search_input.Bind(wx.EVT_TEXT, self._on_comm_search_text)
        self.comm_search_input.Bind(wx.EVT_KEY_DOWN, self._on_comm_key_down)
        self.comm_list_ctrl.Bind(wx.EVT_KEY_DOWN, self._on_comm_key_down)
        self.comm_list_ctrl.Bind(wx.EVT_CHAR, allow_tab_in_char)
        self.comm_list_ctrl.Bind(wx.EVT_CONTEXT_MENU, self._on_comm_context_menu)
        self.comm_gender_choice.Bind(wx.EVT_CHOICE, self._on_comm_gender_choice)
        self.comm_age_choice.Bind(wx.EVT_CHOICE, self._on_comm_age_choice)
        self.comm_lang_choice.Bind(wx.EVT_CHOICE, self._on_comm_lang_choice)
        self.comm_cat_choice.Bind(wx.EVT_CHOICE, self._on_comm_cat_choice)
        self.comm_sort_choice.Bind(wx.EVT_CHOICE, self._on_comm_sort_choice)
        btn_filter2.Bind(wx.EVT_BUTTON, lambda _e: self.open_quick_filter_dialog())
        btn_clear2.Bind(wx.EVT_BUTTON, lambda _e: self.reset_active_tab_filters())
        btn_search2.Bind(wx.EVT_BUTTON, lambda _e: self._search_comm_voices(announce_res=True))
        btn_prev2.Bind(wx.EVT_BUTTON, lambda _e: self._preview_comm_voice())
        btn_details2.Bind(wx.EVT_BUTTON, lambda _e: self._announce_comm_voice_details(self.comm_selected_idx))
        btn_fav2.Bind(wx.EVT_BUTTON, lambda _e: self.toggle_active_tab_favorite())
        btn_add2.Bind(wx.EVT_BUTTON, lambda _e: self._add_comm_voice(as_layer=False))
        btn_layer2.Bind(wx.EVT_BUTTON, lambda _e: self._add_comm_voice(as_layer=True))
        self.btn_comm_load_more.Bind(wx.EVT_BUTTON, lambda _e: self.next_comm_page_or_load_more())

        # Eventos Aba 3
        self.design_prompt_input.Bind(wx.EVT_KEY_DOWN, self._on_design_key_down)
        self.design_prompt_input.Bind(wx.EVT_TEXT_ENTER, lambda _e: self._generate_design_takes())
        self.design_sample_input.Bind(wx.EVT_KEY_DOWN, self._on_design_key_down)
        self.design_sample_input.Bind(wx.EVT_TEXT_ENTER, lambda _e: self._generate_design_takes())
        self.design_takes_list.Bind(wx.EVT_KEY_DOWN, self._on_design_takes_key_down)
        self.design_takes_list.Bind(wx.EVT_CHAR, allow_tab_in_char)
        self.design_gender_choice.Bind(wx.EVT_CHOICE, self._on_design_gender_choice)
        self.design_age_choice.Bind(wx.EVT_CHOICE, self._on_design_age_choice)
        self.design_name_input.Bind(wx.EVT_KEY_DOWN, self._on_design_name_key_down)
        self.design_name_input.Bind(wx.EVT_TEXT_ENTER, lambda _e: self._save_design_take())
        btn_profile_builder.Bind(wx.EVT_BUTTON, lambda _e: self._open_profile_builder())
        btn_gen_takes.Bind(wx.EVT_BUTTON, lambda _e: self._generate_design_takes())
        btn_prev_take.Bind(wx.EVT_BUTTON, lambda _e: self._preview_design_take())
        btn_save_take.Bind(wx.EVT_BUTTON, lambda _e: self._save_design_take())

        self.notebook.Bind(wx.EVT_NOTEBOOK_PAGE_CHANGED, self._on_tab_changed)
        btn_close.Bind(wx.EVT_BUTTON, lambda _e: self._close_dialog())
        self.Bind(wx.EVT_CLOSE, self._on_window_close)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)

    def _active_tab_code(self) -> str:
        sel = self.notebook.GetSelection()
        return ["MY_VOICES", "COMMUNITY", "DESIGN"][sel if 0 <= sel <= 2 else 0]

    def _announce_tab_entry(self, tab_code: str) -> None:
        if tab_code == "MY_VOICES":
            self.controller.record_focus_change("voice-catalog-search-input", "SCRIPT")
            self.controller.announce(
                f"Catálogo de Vozes aberto para {self.target_speaker} ({len(self.my_voices)} vozes). "
                "Digite em português ou inglês para buscar, F2 abre o Menu de Filtros Rápidos, F3 limpa filtros, "
                "Setas Cima/Baixo navegam na lista, Espaço ouve amostra, H lê a descrição completa e Enter escala a voz."
            )
        elif tab_code == "COMMUNITY":
            self.controller.record_focus_change("community-voice-search-input", "SCRIPT")
            lang_lbl = LANGUAGE_FILTERS[self.comm_lang_idx]["label"]
            count_note = (
                f"{len(self.comm_voices)} vozes carregadas, há mais páginas (desça além da última voz ou pressione F6 / Alt+PageDown para carregar mais 30)"
                if self.comm_has_more
                else f"{len(self.comm_voices)} vozes carregadas"
            )
            self.controller.announce(
                f"Aba 2: Biblioteca da Comunidade ativada (Idioma: {lang_lbl}, {count_note}). "
                "Digite para buscar, F2 abre o Menu de Filtros Rápidos, F3 limpa filtros, "
                "Setas Cima/Baixo navegam na lista, F6 ou Alt+PageDown carrega mais 30 vozes, "
                "Espaço ouve amostra, H lê descrição completa e Enter escala."
            )
        elif tab_code == "DESIGN":
            self.controller.record_focus_change("voice-design-prompt-input", "VOICE_DESIGN")
            self.controller.announce(
                "Aba 3: Criar Voz por Prompt (Voice Design) ativada. "
                "Digite uma descrição para a voz desejada (ou pressione Ctrl+P para abrir o Construtor de Perfil de Voz) "
                "e pressione Enter para gerar 3 takes de amostra."
            )

    def _tab_primary_control(self, tab_code: str) -> Optional[wx.Window]:
        return {
            "MY_VOICES": getattr(self, "my_search_input", None),
            "COMMUNITY": getattr(self, "comm_search_input", None),
            "DESIGN": getattr(self, "design_prompt_input", None),
        }.get(tab_code)

    def _schedule_tab_focus(self, tab_code: str) -> None:
        if not is_window_alive(self):
            return
        schedule_safe_focus(self._tab_primary_control(tab_code), delay_ms=30)

    def _focus_active_tab(self, tab_code: str) -> None:
        if not is_window_alive(self):
            return
        safe_focus(self._tab_primary_control(tab_code))

    def _on_tab_changed(self, event: wx.BookCtrlEvent) -> None:
        code = self._active_tab_code()
        if code == "COMMUNITY" and not self._comm_live_fetched_once:
            self._comm_live_fetched_once = True
            if self.IsShown():
                self._trigger_comm_search_async(announce_res=True)
            else:
                self._search_comm_voices(announce_res=False)
        self._announce_tab_entry(code)
        self._schedule_tab_focus(code)
        event.Skip()

    # ---------- FILTROS UNIFICADOS (F2 = Menu Rápido | F3 = Limpar Filtros | F8/Alt+O = Ordenar) ----------
    def open_quick_filter_dialog(self) -> None:
        tab = self._active_tab_code()
        if tab == "MY_VOICES":
            def _on_my_filters(g_idx: int, a_idx: int, l_idx: int, c_idx: int, s_idx: int = 0) -> None:
                self.my_gender_idx = g_idx
                self.my_age_idx = a_idx
                self.my_lang_idx = l_idx
                self.my_cat_idx = c_idx
                self.my_sort_idx = max(0, min(len(MY_VOICE_SORT_OPTIONS) - 1, s_idx))
                self.my_gender_choice.SetSelection(g_idx)
                self.my_age_choice.SetSelection(a_idx)
                self.my_cat_choice.SetSelection(c_idx)
                self.my_sort_choice.SetSelection(self.my_sort_idx)
                self._focus_my_list()
                self._search_my_voices(self.my_search_input.GetValue(), announce_res=True)
                self.controller.record_client_action(
                    "VOICE_FILTERS_APPLIED",
                    f"Filtros rápidos aplicados em Minhas Vozes ({len(self.my_voices)} vozes)",
                    {
                        "tab": "MY_VOICES",
                        "gender": GENDER_FILTERS[g_idx]["id"],
                        "age": AGE_FILTERS[a_idx]["id"],
                        "language": LANGUAGE_FILTERS[l_idx]["id"],
                        "category": CATEGORY_FILTERS[c_idx]["id"],
                        "sort_by": MY_VOICE_SORT_OPTIONS[self.my_sort_idx]["id"],
                        "results_count": len(self.my_voices),
                    },
                )

            dlg = VoiceFilterDialog(
                self,
                controller=self.controller,
                tab_code="MY_VOICES",
                gender_idx=self.my_gender_idx,
                age_idx=self.my_age_idx,
                lang_idx=self.my_lang_idx,
                cat_idx=self.my_cat_idx,
                sort_idx=self.my_sort_idx,
                default_lang_idx=1,
                origin_control=self.my_list_ctrl,
                on_apply=_on_my_filters,
            )
            dlg.ShowModal()
            dlg.Destroy()
        elif tab == "COMMUNITY":
            def _on_comm_filters(g_idx: int, a_idx: int, l_idx: int, c_idx: int, s_idx: int = 0) -> None:
                if self._comm_debounce_timer.IsRunning():
                    self._comm_debounce_timer.Stop()
                self.comm_gender_idx = g_idx
                self.comm_age_idx = a_idx
                self.comm_lang_idx = l_idx
                self.comm_cat_idx = c_idx
                self.comm_sort_idx = max(0, min(len(COMMUNITY_VOICE_SORT_OPTIONS) - 1, s_idx))
                self.comm_gender_choice.SetSelection(g_idx)
                self.comm_age_choice.SetSelection(a_idx)
                self.comm_lang_choice.SetSelection(l_idx)
                self.comm_cat_choice.SetSelection(c_idx)
                self.comm_sort_choice.SetSelection(self.comm_sort_idx)
                self._focus_comm_list()
                self._search_comm_voices(announce_res=True)
                self.controller.record_client_action(
                    "VOICE_FILTERS_APPLIED",
                    f"Filtros rápidos aplicados na Comunidade ({len(self.comm_voices)} vozes)",
                    {
                        "tab": "COMMUNITY",
                        "gender": GENDER_FILTERS[g_idx]["id"],
                        "age": AGE_FILTERS[a_idx]["id"],
                        "language": LANGUAGE_FILTERS[l_idx]["id"],
                        "category": COMMUNITY_CATEGORY_FILTERS[c_idx]["id"],
                        "sort_by": COMMUNITY_VOICE_SORT_OPTIONS[self.comm_sort_idx]["id"],
                        "results_count": len(self.comm_voices),
                    },
                )

            dlg = VoiceFilterDialog(
                self,
                controller=self.controller,
                tab_code="COMMUNITY",
                gender_idx=self.comm_gender_idx,
                age_idx=self.comm_age_idx,
                lang_idx=self.comm_lang_idx,
                cat_idx=self.comm_cat_idx,
                sort_idx=self.comm_sort_idx,
                default_lang_idx=0,
                origin_control=self.comm_list_ctrl,
                on_apply=_on_comm_filters,
            )
            dlg.ShowModal()
            dlg.Destroy()

    def reset_active_tab_filters(self) -> None:
        tab = self._active_tab_code()
        if tab == "MY_VOICES":
            self.my_gender_idx = 0
            self.my_age_idx = 0
            self.my_lang_idx = 1  # Todos os Idiomas
            self.my_cat_idx = 0
            self.my_sort_idx = 0  # Salvas Mais Recentemente Primeiro
            self.my_gender_choice.SetSelection(0)
            self.my_age_choice.SetSelection(0)
            self.my_cat_choice.SetSelection(0)
            self.my_sort_choice.SetSelection(0)
            self._suppress_search_text_event = True
            try:
                self.my_search_input.ChangeValue("")
            finally:
                self._suppress_search_text_event = False
            self._search_my_voices("", announce_res=False, preserve_current_voice=True)
            first_msg = ""
            if self.my_voices:
                first_msg = f" {self._format_my_voice_lean(self.my_selected_idx)}"
            self.controller.record_client_action(
                "VOICE_FILTERS_RESET",
                f"Filtros limpos em Minhas Vozes ({len(self.my_voices)} vozes)",
                {"tab": "MY_VOICES", "count": len(self.my_voices)},
            )
            self.controller.announce(f"Filtros limpos. {len(self.my_voices)} vozes disponíveis.{first_msg}")
        elif tab == "COMMUNITY":
            self.comm_gender_idx = 0
            self.comm_age_idx = 0
            self.comm_lang_idx = 0  # Português (Brasil)
            self.comm_cat_idx = 0
            self.comm_sort_idx = 0  # Mais Recentes Primeiro
            self.comm_gender_choice.SetSelection(0)
            self.comm_age_choice.SetSelection(0)
            self.comm_lang_choice.SetSelection(0)
            self.comm_cat_choice.SetSelection(0)
            self.comm_sort_choice.SetSelection(0)
            self._suppress_search_text_event = True
            try:
                self.comm_search_input.ChangeValue("")
            finally:
                self._suppress_search_text_event = False
            self._search_comm_voices(announce_res=False)
            first_msg = ""
            if self.comm_voices:
                first_msg = f" {self._format_comm_voice_lean(self.comm_selected_idx)}"
            self.controller.record_client_action(
                "VOICE_FILTERS_RESET",
                f"Filtros limpos na Comunidade ({len(self.comm_voices)} vozes)",
                {"tab": "COMMUNITY", "count": len(self.comm_voices)},
            )
            self.controller.announce(
                f"Filtros limpos (Português Brasil). {len(self.comm_voices)} vozes disponíveis.{first_msg}"
            )

    def cycle_active_tab_sort(self, step: int = 1) -> None:
        tab = self._active_tab_code()
        if tab == "MY_VOICES":
            self.my_sort_idx = (self.my_sort_idx + step + len(MY_VOICE_SORT_OPTIONS)) % len(MY_VOICE_SORT_OPTIONS)
            self.my_sort_choice.SetSelection(self.my_sort_idx)
            opt = MY_VOICE_SORT_OPTIONS[self.my_sort_idx]
            self._search_my_voices(self.my_search_input.GetValue(), announce_res=False)
            first_msg = f" {self._format_my_voice_lean(self.my_selected_idx)}" if self.my_voices else ""
            self.controller.record_client_action(
                "VOICE_SORT_CHANGED",
                f"Ordenação em Minhas Vozes: {opt['label']}",
                {"tab": "MY_VOICES", "sort_by": opt["id"], "count": len(self.my_voices)},
            )
            self.controller.announce(f"Ordenação: {opt['label']}.{first_msg}")
        elif tab == "COMMUNITY":
            self.comm_sort_idx = (self.comm_sort_idx + step + len(COMMUNITY_VOICE_SORT_OPTIONS)) % len(COMMUNITY_VOICE_SORT_OPTIONS)
            self.comm_sort_choice.SetSelection(self.comm_sort_idx)
            opt = COMMUNITY_VOICE_SORT_OPTIONS[self.comm_sort_idx]
            self._search_comm_voices(announce_res=False)
            first_msg = f" {self._format_comm_voice_lean(self.comm_selected_idx)}" if self.comm_voices else ""
            self.controller.record_client_action(
                "VOICE_SORT_CHANGED",
                f"Ordenação na Comunidade: {opt['label']}",
                {"tab": "COMMUNITY", "sort_by": opt["id"], "count": len(self.comm_voices)},
            )
            self.controller.announce(f"Ordenação na Comunidade: {opt['label']}.{first_msg}")

    def open_sort_dropdown(self) -> None:
        tab = self._active_tab_code()
        if tab == "MY_VOICES":
            items = [
                CycleDropdownItem(id=s["id"], label=s["label"], is_current=(i == self.my_sort_idx))
                for i, s in enumerate(MY_VOICE_SORT_OPTIONS)
            ]

            def _on_sel_my(it: CycleDropdownItem) -> None:
                for i, s in enumerate(MY_VOICE_SORT_OPTIONS):
                    if s["id"] == it.id:
                        self.my_sort_idx = i
                        self.my_sort_choice.SetSelection(i)
                        self._search_my_voices(self.my_search_input.GetValue(), announce_res=True)
                        break

            dlg = CycleDropdownDialog(
                self,
                controller=self.controller,
                title="Ordenar Minhas Vozes Salvas",
                items=items,
                initial_selected_idx=self.my_sort_idx,
                origin_element_id="voice-catalog-list",
                origin_control=self.my_list_ctrl,
                on_select=_on_sel_my,
            )
            dlg.ShowModal()
            dlg.Destroy()
        elif tab == "COMMUNITY":
            items = [
                CycleDropdownItem(id=s["id"], label=s["label"], is_current=(i == self.comm_sort_idx))
                for i, s in enumerate(COMMUNITY_VOICE_SORT_OPTIONS)
            ]

            def _on_sel_comm(it: CycleDropdownItem) -> None:
                for i, s in enumerate(COMMUNITY_VOICE_SORT_OPTIONS):
                    if s["id"] == it.id:
                        self.comm_sort_idx = i
                        self.comm_sort_choice.SetSelection(i)
                        self._search_comm_voices(announce_res=True)
                        break

            dlg = CycleDropdownDialog(
                self,
                controller=self.controller,
                title="Ordenar Biblioteca da Comunidade",
                items=items,
                initial_selected_idx=self.comm_sort_idx,
                origin_element_id="community-voice-list",
                origin_control=self.comm_list_ctrl,
                on_select=_on_sel_comm,
            )
            dlg.ShowModal()
            dlg.Destroy()

    def toggle_active_tab_favorite(self) -> Dict[str, Any]:
        tab = self._active_tab_code()
        if tab == "MY_VOICES":
            if not self.my_voices:
                self.controller.announce("Nenhuma voz selecionada para favoritar ou remover da conta.")
                return {"ok": False}
            idx = max(0, min(len(self.my_voices) - 1, self.my_selected_idx))
            v = self.my_voices[idx]
            vid = str(v.get("voice_id", ""))
            vname = str(v.get("voice_name", ""))
            pub_owner = str(v.get("public_owner_id", ""))
            res = bm.toggle_elevenlabs_voice_favorite(
                bm.ElevenLabsVoiceFavoriteToggleRequest(
                    voice_id=vid,
                    voice_name=vname,
                    public_owner_id=pub_owner,
                    tab="MY_VOICES",
                    active_panel="VOICE_EXPLORER",
                )
            )
            self._search_my_voices(self.my_search_input.GetValue(), announce_res=False)
            if self.my_voices:
                new_idx = next(
                    (i for i, item in enumerate(self.my_voices) if item.get("voice_id") == vid),
                    min(idx, len(self.my_voices) - 1),
                )
                self._select_my_row(new_idx)
            spoken = str(res.get("spoken") or "").strip()
            if spoken:
                self.controller.announce(spoken)
            return res
        if tab == "COMMUNITY":
            if not self.comm_voices:
                self.controller.announce("Nenhuma voz selecionada na Comunidade para favoritar.")
                return {"ok": False}
            idx = max(0, min(len(self.comm_voices) - 1, self.comm_selected_idx))
            v = self.comm_voices[idx]
            vid = str(v.get("voice_id", ""))
            vname = str(v.get("name", ""))
            pub_owner = str(v.get("public_owner_id") or v.get("public_user_id") or "pub-owner")
            res = bm.toggle_elevenlabs_voice_favorite(
                bm.ElevenLabsVoiceFavoriteToggleRequest(
                    voice_id=vid,
                    voice_name=vname,
                    public_owner_id=pub_owner,
                    tab="COMMUNITY",
                    active_panel="COMMUNITY_VOICES",
                )
            )
            v["is_favorited"] = bool(res.get("is_favorited", False))
            self._populate_comm_list()
            self._search_my_voices(self.my_search_input.GetValue(), announce_res=False)
            spoken = str(res.get("spoken") or "").strip()
            if spoken:
                self.controller.announce(spoken)
            return res
        return {"ok": False}

    def delete_selected_my_voice(self) -> Dict[str, Any]:
        if not self.my_voices:
            self.controller.announce("Nenhuma voz selecionada para remover da conta.")
            return {"ok": False}
        idx = max(0, min(len(self.my_voices) - 1, self.my_selected_idx))
        v = self.my_voices[idx]
        vid = str(v.get("voice_id", ""))
        vname = str(v.get("voice_name", ""))
        res = bm.delete_elevenlabs_voice(
            bm.ElevenLabsVoiceDeleteRequest(
                voice_id=vid,
                voice_name=vname,
                active_panel="VOICE_EXPLORER",
            )
        )
        self._search_my_voices(self.my_search_input.GetValue(), announce_res=False)
        if self.my_voices:
            self._select_my_row(min(idx, len(self.my_voices) - 1))
        spoken = str(res.get("spoken") or "").strip()
        if spoken:
            self.controller.announce(spoken)
        return res

    def _focus_my_list(self) -> None:
        if not is_window_alive(self) or not is_window_alive(self.my_list_ctrl):
            return
        if self.FindFocus() != self.my_list_ctrl:
            safe_focus(self.my_list_ctrl)
            self.controller.record_focus_change("voice-catalog-list", "VOICE_EXPLORER")

    def _focus_comm_list(self) -> None:
        if not is_window_alive(self) or not is_window_alive(self.comm_list_ctrl):
            return
        if self.FindFocus() != self.comm_list_ctrl:
            safe_focus(self.comm_list_ctrl)
            self.controller.record_focus_change("community-voice-list", "COMMUNITY_VOICES")

    def _focus_search_input_for_active_tab(self, initial_text: Optional[str] = None, announce: bool = True) -> None:
        tab = self._active_tab_code()
        ctrl_input = self.my_search_input if tab == "MY_VOICES" else self.comm_search_input
        focus_id = "voice-catalog-search-input" if tab == "MY_VOICES" else "community-voice-search-input"
        safe_focus(ctrl_input)
        self.controller.record_focus_change(focus_id, "VOICE_EXPLORER")
        if initial_text is not None:
            ctrl_input.SetValue(initial_text)
            ctrl_input.SetInsertionPointEnd()
        else:
            ctrl_input.SelectAll()
            if announce:
                self.controller.announce("Campo de busca de vozes focado. Digite o termo em português ou inglês.")

    # ---------- ABA 1: MINHAS VOZES ----------
    def _on_my_search_text(self, _event: wx.CommandEvent) -> None:
        if self._suppress_search_text_event:
            return
        self._search_my_voices(self.my_search_input.GetValue(), announce_res=True)

    def _search_my_voices(
        self,
        query: str,
        refresh: bool = False,
        announce_res: bool = False,
        preserve_current_voice: bool = False,
    ) -> None:
        g_id = GENDER_FILTERS[self.my_gender_idx]["id"]
        a_id = AGE_FILTERS[self.my_age_idx]["id"]
        l_id = LANGUAGE_FILTERS[self.my_lang_idx]["id"]
        c_id = CATEGORY_FILTERS[self.my_cat_idx]["id"]
        s_id = MY_VOICE_SORT_OPTIONS[max(0, min(len(MY_VOICE_SORT_OPTIONS) - 1, self.my_sort_idx))]["id"]
        try:
            res = bm.search_elevenlabs_voices(
                q=query,
                gender=g_id,
                category=c_id,
                age=a_id,
                language=l_id,
                sort_by=s_id,
                refresh=refresh,
                active_panel="VOICE_EXPLORER",
            )
        except TypeError:
            try:
                res = bm.state.elevenlabs.search_voice_catalog(
                    bm.state.project,
                    query=query,
                    gender=g_id,
                    category=c_id,
                    language=l_id,
                    sort_by=s_id,
                    force_refresh=refresh,
                    active_panel="VOICE_EXPLORER",
                )
            except Exception as exc:
                _LOGGER.debug("Fallback de busca local de vozes falhou: %s", exc)
                res = {"items": []}
        self.my_voices = res.get("items", [])
        self.controller.voice_catalog_items = self.my_voices
        if preserve_current_voice and self.current_voice_id and self.my_voices and s_id != "recent":
            cur_idx = next(
                (i for i, v in enumerate(self.my_voices) if v.get("voice_id") == self.current_voice_id),
                0,
            )
            self.my_selected_idx = cur_idx
        else:
            self.my_selected_idx = 0
        self._populate_my_list()
        if announce_res:
            if self.my_voices:
                self.controller.announce(
                    f"{len(self.my_voices)} vozes encontradas. {self._format_my_voice_lean(self.my_selected_idx)}"
                )
            else:
                self.controller.announce(
                    "Nenhuma voz encontrada para este filtro. Pressione F3 para limpar os filtros ou digite outro termo."
                )

    def _populate_my_list(self) -> None:
        self.my_list_ctrl.Freeze()
        try:
            same_count = self.my_list_ctrl.GetItemCount() == len(self.my_voices)
            if not same_count:
                self.my_list_ctrl.DeleteAllItems()
            for idx, v in enumerate(self.my_voices):
                is_cur = " [Atual]" if v.get("voice_id") == self.current_voice_id else ""
                is_fav = " ★" if v.get("is_favorited") else ""
                row = idx if same_count else self.my_list_ctrl.InsertItem(idx, str(idx + 1))
                if same_count:
                    self.my_list_ctrl.SetItem(row, 0, str(idx + 1))
                self.my_list_ctrl.SetItem(row, 1, f"{v.get('voice_name', '')}{is_fav}{is_cur}")
                self.my_list_ctrl.SetItem(row, 2, f"{_format_gender_pt(v.get('gender', ''))} / {_format_age_pt(v.get('age', ''))}")
                self.my_list_ctrl.SetItem(row, 3, f"{_format_origin_short_pt(v.get('category', ''))} ({v.get('use_case', 'Diálogo')})")
                self.my_list_ctrl.SetItem(row, 4, str(v.get("description", ""))[:130])
            if self.my_voices:
                self._select_my_row(self.my_selected_idx)
        finally:
            self.my_list_ctrl.Thaw()

    def _select_my_row(self, idx: int) -> None:
        if not self.my_voices:
            return
        target = max(0, min(len(self.my_voices) - 1, idx))
        prev = self.my_selected_idx
        self.my_selected_idx = target
        count = self.my_list_ctrl.GetItemCount()
        if 0 <= prev < count and prev != target:
            self.my_list_ctrl.SetItemState(prev, 0, wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED)
        if 0 <= target < count:
            self.my_list_ctrl.SetItemState(
                target,
                wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED,
                wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED,
            )
            self.my_list_ctrl.EnsureVisible(target)

    def _format_my_voice_lean(self, idx: int) -> str:
        if not (0 <= idx < len(self.my_voices)):
            return "Nenhuma voz encontrada para este filtro."
        v = self.my_voices[idx]
        raw_name = str(v.get("voice_name", ""))
        short_name = raw_name.split("(")[0].split("[")[0].strip() or raw_name
        is_cur = " [Voz atual]" if v.get("voice_id") == self.current_voice_id else ""
        is_fav = " [Favorita]" if v.get("is_favorited") else ""
        gender_pt = _format_gender_pt(str(v.get("gender", "")))
        age_pt = _format_age_pt(str(v.get("age", "")))
        origin_pt = _format_origin_short_pt(str(v.get("category", "")))
        return f"{short_name}{is_fav}{is_cur} ({gender_pt}, {age_pt}, {origin_pt}) — {idx + 1} de {len(self.my_voices)}"

    def _announce_my_voice(self, idx: int) -> None:
        if not (0 <= idx < len(self.my_voices)):
            self.controller.announce(
                "Nenhuma voz encontrada para este filtro. Pressione F3 para limpar os filtros ou digite outro termo."
            )
            return
        self.controller.announce(self._format_my_voice_lean(idx))

    def _announce_my_voice_details(self, idx: int) -> None:
        if not (0 <= idx < len(self.my_voices)):
            self.controller.announce("Nenhuma voz selecionada para ler detalhes.")
            return
        v = self.my_voices[idx]
        desc = str(v.get("description") or "Sem descrição cadastrada.").strip()
        gender_pt = _format_gender_pt(str(v.get("gender", "")))
        age_pt = _format_age_pt(str(v.get("age", "")))
        origin_pt = _format_origin_short_pt(str(v.get("category", "")))
        accent = str(v.get("accent") or "Padrão")
        use_case = str(v.get("use_case") or "Diálogo")
        msg = (
            f"Detalhes da voz {v.get('voice_name')}: "
            f"Gênero: {gender_pt}. Idade: {age_pt}. Origem: {origin_pt}. "
            f"Sotaque: {accent}. Uso: {use_case}. Descrição completa: {desc}"
        )
        self.controller.record_client_action(
            "VOICE_DETAILS_READ",
            f"Descrição completa lida: {v.get('voice_name')}",
            {"voice_id": v.get("voice_id"), "voice_name": v.get("voice_name"), "tab": "MY_VOICES"},
        )
        self.controller.announce(msg)

    def _on_my_gender_choice(self, _event: wx.CommandEvent) -> None:
        self.my_gender_idx = max(0, self.my_gender_choice.GetSelection())
        self._search_my_voices(self.my_search_input.GetValue(), announce_res=True)

    def _on_my_age_choice(self, _event: wx.CommandEvent) -> None:
        self.my_age_idx = max(0, self.my_age_choice.GetSelection())
        self._search_my_voices(self.my_search_input.GetValue(), announce_res=True)

    def _on_my_cat_choice(self, _event: wx.CommandEvent) -> None:
        self.my_cat_idx = max(0, self.my_cat_choice.GetSelection())
        self._search_my_voices(self.my_search_input.GetValue(), announce_res=True)

    def _on_my_sort_choice(self, _event: wx.CommandEvent) -> None:
        self.my_sort_idx = max(0, self.my_sort_choice.GetSelection())
        self._search_my_voices(self.my_search_input.GetValue(), announce_res=True)

    def _preview_my_voice(self) -> None:
        if not self.my_voices:
            self.controller.announce("Nenhuma voz na lista para ouvir amostra.")
            return
        v = self.my_voices[self.my_selected_idx]
        self.controller.silence_announcer()
        bm.preview_elevenlabs_voice(
            bm.ElevenLabsVoicePreviewRequest(voice_id=str(v.get("voice_id")), active_panel="VOICE_EXPLORER")
        )

    def _get_speaker_lines_and_generated_count(self) -> Tuple[List[Any], int]:
        """Retorna (todas_as_falas_do_personagem, quantidade_com_audio_ja_gerado)."""
        all_spk_lines: List[Any] = []
        gen_count = 0
        for act in getattr(self.controller.project, "acts", []):
            for sc in getattr(act, "scenes", []):
                for ln in getattr(sc, "lines", []):
                    ln_spk = str(getattr(ln, "speaker", "") or "").strip().upper()
                    tracks = getattr(ln, "voice_tracks", None) or []
                    in_tracks = any(str(getattr(t, "speaker", "")).strip().upper() == self.target_speaker for t in tracks)
                    if ln_spk == self.target_speaker or in_tracks:
                        all_spk_lines.append(ln)
                        has_audio = bool(getattr(ln, "audio_path", None)) or any(
                            bool(getattr(t, "audio_path", None))
                            for t in tracks
                            if str(getattr(t, "speaker", "")).strip().upper() == self.target_speaker
                        )
                        if has_audio:
                            gen_count += 1
        return all_spk_lines, gen_count

    def _execute_post_voice_change_action(self, action: str, voice_name: str) -> None:
        all_spk_lines, _ = self._get_speaker_lines_and_generated_count()
        short_vname = voice_name.split("(")[0].split("[")[0].strip() or voice_name
        if action == "CURRENT_LINE":
            target_lid = self.target_line_id or (all_spk_lines[0].id if all_spk_lines else None)
            if target_lid:
                self.controller.record_client_action(
                    "VOICE_CHANGE_REGEN_CURRENT",
                    f"Regenerando fala atual ({target_lid}) de {self.target_speaker} com {short_vname}",
                    {"speaker": self.target_speaker, "line_id": target_lid, "voice_name": short_vname},
                )
                self.controller.enqueue_generation(
                    [
                        GenJob(
                            id=f"gen-{target_lid}",
                            kind="line",
                            line_id=target_lid,
                            speaker=self.target_speaker,
                            force_new=False,
                            label=self.target_speaker,
                            auto_play=True,
                        )
                    ]
                )
        elif action == "ALL_SPEAKER_LINES" and all_spk_lines:
            self.controller.record_client_action(
                "VOICE_CHANGE_REGEN_ALL",
                f"Regenerando todas as {len(all_spk_lines)} falas de {self.target_speaker} com {short_vname}",
                {
                    "speaker": self.target_speaker,
                    "line_ids": [ln.id for ln in all_spk_lines],
                    "voice_name": short_vname,
                },
            )
            jobs = [
                GenJob(
                    id=f"spk-regen-{ln.id}",
                    kind="line",
                    line_id=ln.id,
                    speaker=self.target_speaker,
                    force_new=False,
                    label=self.target_speaker,
                    auto_play=False,
                )
                for ln in all_spk_lines
            ]
            self.controller.enqueue_generation(jobs)
        else:
            self.controller.record_client_action(
                "VOICE_CHANGE_KEEP_AUDIO",
                f"Nova voz {short_vname} atribuída a {self.target_speaker} mantendo áudios atuais",
                {"speaker": self.target_speaker, "voice_name": short_vname},
            )
            self.controller.announce(
                f"Voz {short_vname} escalada para {self.target_speaker}. Áudios atuais mantidos (pressione G numa fala quando quiser regenerar)."
            )

    def _maybe_prompt_post_voice_change(self, voice_name: str, synthesize_now: bool = False) -> bool:
        if synthesize_now:
            self._execute_post_voice_change_action("CURRENT_LINE", voice_name)
            return True
        all_spk_lines, gen_count = self._get_speaker_lines_and_generated_count()
        if gen_count > 0 and self.IsModal():
            short_vname = voice_name.split("(")[0].split("[")[0].strip() or voice_name
            dlg = VoiceChangeRegenDialog(
                self,
                controller=self.controller,
                speaker=self.target_speaker,
                voice_name=short_vname,
                speaker_lines_count=len(all_spk_lines),
                has_current_line=bool(self.target_line_id),
                origin_control=self.FindFocus() or self.my_list_ctrl,
            )
            dlg.ShowModal()
            chosen = dlg.chosen_action
            dlg.Destroy()
            self._execute_post_voice_change_action(chosen, voice_name)
            return True
        return False

    def _assign_my_voice(self, synthesize_now: bool = False) -> None:
        if not self.my_voices:
            return
        v = self.my_voices[self.my_selected_idx]
        vid = str(v.get("voice_id", ""))
        vname = str(v.get("voice_name", ""))
        res = bm.update_elevenlabs_cast(
            bm.ElevenLabsCastUpdateRequest(
                speaker=self.target_speaker,
                voice_id=vid,
                active_panel="VOICE_EXPLORER",
            )
        )
        spoken_res = res.get("spoken")
        prompted = self._maybe_prompt_post_voice_change(vname, synthesize_now=synthesize_now)
        self.controller._notify_state_change()
        self._close_dialog(silent=True)
        if spoken_res and not prompted:
            self.controller.announce(spoken_res)

    def _append_my_voice_layer(self) -> None:
        if not self.my_voices or not self.target_line_id:
            return
        v = self.my_voices[self.my_selected_idx]
        res = bm.api_append_voice_layer(
            bm.ElevenLabsAppendLayerRequest(
                line_id=self.target_line_id,
                voice_id=str(v.get("voice_id")),
                voice_name=str(v.get("voice_name")),
                active_panel="VOICE_EXPLORER",
            )
        )
        spoken_res = res.get("spoken")
        self.controller._notify_state_change()
        self._close_dialog(silent=True)
        if spoken_res:
            self.controller.announce(spoken_res)

    def _on_my_context_menu(self, _event: wx.ContextMenuEvent) -> None:
        menu = wx.Menu()
        id_prev = menu.Append(wx.ID_ANY, "&Ouvir Amostra Gratuita\tEspaço")
        id_det = menu.Append(wx.ID_ANY, "Ouvir &Descrição Completa da Voz\tH")
        id_fav = menu.Append(wx.ID_ANY, "Fa&voritar / Remover da Conta\tF7 / Alt+F")
        id_del = menu.Append(wx.ID_ANY, "&Remover Voz da Conta\tDelete")
        menu.AppendSeparator()
        id_assign = menu.Append(wx.ID_ANY, f"&Escalar Voz para {self.target_speaker}\tEnter")
        id_synth = menu.Append(wx.ID_ANY, "Escalar e &Sintetizar Fala Atual\tCtrl+Enter")
        id_layer = menu.Append(wx.ID_ANY, "Adicionar como &Camada de Coro\tShift+Enter")
        menu.AppendSeparator()
        id_filt = menu.Append(wx.ID_ANY, "Abrir Menu de &Filtros e Ordenação...\tF2")
        id_sort = menu.Append(wx.ID_ANY, "Alternar &Ordenação\tF8 / Alt+O")
        id_clear = menu.Append(wx.ID_ANY, "&Limpar Todos os Filtros\tF3")
        id_search = menu.Append(wx.ID_ANY, "Focar Campo de &Busca\tF4")

        self.Bind(wx.EVT_MENU, lambda _e: self._preview_my_voice(), id_prev)
        self.Bind(wx.EVT_MENU, lambda _e: self._announce_my_voice_details(self.my_selected_idx), id_det)
        self.Bind(wx.EVT_MENU, lambda _e: self.toggle_active_tab_favorite(), id_fav)
        self.Bind(wx.EVT_MENU, lambda _e: self.delete_selected_my_voice(), id_del)
        self.Bind(wx.EVT_MENU, lambda _e: self._assign_my_voice(synthesize_now=False), id_assign)
        self.Bind(wx.EVT_MENU, lambda _e: self._assign_my_voice(synthesize_now=True), id_synth)
        self.Bind(wx.EVT_MENU, lambda _e: self._append_my_voice_layer(), id_layer)
        self.Bind(wx.EVT_MENU, lambda _e: self.open_quick_filter_dialog(), id_filt)
        self.Bind(wx.EVT_MENU, lambda _e: self.cycle_active_tab_sort(step=1), id_sort)
        self.Bind(wx.EVT_MENU, lambda _e: self.reset_active_tab_filters(), id_clear)
        self.Bind(wx.EVT_MENU, lambda _e: self._focus_search_input_for_active_tab(), id_search)

        self.PopupMenu(menu)
        menu.Destroy()

    def _on_my_key_down(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        uni = event.GetUnicodeKey()
        ctrl = event.ControlDown()
        alt = event.AltDown()
        shift = event.ShiftDown()
        rep = is_auto_repeat(event)
        is_in_search = self.FindFocus() == self.my_search_input

        # Tecla Delete na lista de Minhas Vozes remove a voz selecionada da conta
        if not is_in_search and not ctrl and not alt and code == wx.WXK_DELETE:
            if not rep:
                self.delete_selected_my_voice()
            return

        # Navegação com Setas Cima/Baixo/PageUp/PageDown (ou Home/End na lista):
        # Move o foco para a lista de vozes para que Espaço SEMPRE toque a amostra!
        if code in (wx.WXK_DOWN, wx.WXK_UP, wx.WXK_PAGEDOWN, wx.WXK_PAGEUP):
            if not self.my_voices:
                self._announce_my_voice(-1)
                return
            if is_in_search:
                self._focus_my_list()
            step = 1 if code == wx.WXK_DOWN else (-1 if code == wx.WXK_UP else (5 if code == wx.WXK_PAGEDOWN else -5))
            new_idx = max(0, min(len(self.my_voices) - 1, self.my_selected_idx + step))
            self._select_my_row(new_idx)
            self._announce_my_voice(self.my_selected_idx)
            return

        if not is_in_search and code in (wx.WXK_HOME, wx.WXK_END):
            if not self.my_voices:
                self._announce_my_voice(-1)
                return
            new_idx = 0 if code == wx.WXK_HOME else len(self.my_voices) - 1
            self._select_my_row(new_idx)
            self._announce_my_voice(self.my_selected_idx)
            return

        if not is_in_search and code in (wx.WXK_LEFT, wx.WXK_RIGHT):
            if not self.my_voices:
                self._announce_my_voice(-1)
            else:
                self._announce_my_voice(self.my_selected_idx)
            return

        # Barra de Espaço: na lista (ou se a caixa de busca estiver vazia / com Ctrl), toca a amostra imediatamente!
        if code == wx.WXK_SPACE:
            if is_in_search and not ctrl and bool(self.my_search_input.GetValue().strip()):
                event.Skip()
                return
            if not rep:
                self._preview_my_voice()
            return

        # Tecla H na lista (ou Alt+H): lê a descrição completa da voz selecionada
        if not ctrl and ((not is_in_search and not alt and code in (ord("H"), ord("h"))) or (alt and code in (ord("H"), ord("h")))):
            if not rep:
                self._announce_my_voice_details(self.my_selected_idx)
            return

        # Enter / Ctrl+Enter / Shift+Enter
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            if not rep:
                if shift:
                    self._append_my_voice_layer()
                else:
                    self._assign_my_voice(synthesize_now=ctrl)
            return

        # Estando na Lista de Vozes: Backspace ou digitar letras/números retorna o foco automaticamente para a caixa de busca
        if not is_in_search and not ctrl and not alt:
            if code == wx.WXK_BACK:
                cur_val = self.my_search_input.GetValue()
                new_val = cur_val[:-1] if cur_val else ""
                self._focus_search_input_for_active_tab(initial_text=new_val, announce=False)
                return
            ch = chr(uni) if uni and uni >= 32 else (chr(code) if 32 < code <= 126 else "")
            if ch and (ch.isalnum() or ch in ("-", "_")) and ch.lower() != "h":
                cur_val = self.my_search_input.GetValue()
                char_to_add = ch if shift else ch.lower()
                self._focus_search_input_for_active_tab(initial_text=cur_val + char_to_add, announce=False)
                return

        event.Skip()

    # ---------- ABA 2: COMUNIDADE ----------
    def _update_comm_pagination_ui(self) -> None:
        if not hasattr(self, "btn_comm_load_more") or not self.btn_comm_load_more:
            return
        if self.comm_has_more:
            self.btn_comm_load_more.SetLabel(
                f"Carregar &Mais (+{self.comm_page_size}) [Pág. {self.comm_page + 1}, {len(self.comm_voices)}+ vozes] (F6)"
            )
            self.btn_comm_load_more.Enable(True)
        else:
            self.btn_comm_load_more.SetLabel(
                f"Fim da Lista ({len(self.comm_voices)} vozes)"
            )
            self.btn_comm_load_more.Enable(True)

    def _on_comm_search_text(self, _event: wx.CommandEvent) -> None:
        if self._suppress_search_text_event:
            return
        if self.IsShown():
            self._comm_debounce_timer.StartOnce(300)
        else:
            self._search_comm_voices(announce_res=False)

    def _on_comm_debounce_timer(self, _event: wx.TimerEvent) -> None:
        self._trigger_comm_search_async(announce_res=True)

    def _trigger_comm_search_async(self, announce_res: bool = False) -> None:
        q = self.comm_search_input.GetValue().strip()
        g_id = GENDER_FILTERS[self.comm_gender_idx]["id"]
        a_id = AGE_FILTERS[self.comm_age_idx]["id"]
        l_id = LANGUAGE_FILTERS[self.comm_lang_idx]["id"]
        c_id = COMMUNITY_CATEGORY_FILTERS[self.comm_cat_idx]["id"]
        s_id = COMMUNITY_VOICE_SORT_OPTIONS[max(0, min(len(COMMUNITY_VOICE_SORT_OPTIONS) - 1, self.comm_sort_idx))]["id"]
        page_sz = max(1, self.comm_page_size)

        def _worker() -> None:
            has_more_flag = False
            fetched_page = 0
            total_cnt = 0
            try:
                res = bm.get_community_voices(
                    search=q,
                    page=0,
                    page_size=page_sz,
                    gender=g_id,
                    age=a_id,
                    language=l_id,
                    category=c_id,
                    sort_by=s_id,
                )
                items = res.get("items") or res.get("voices") or []
                has_more_flag = bool(res.get("has_more", False))
                fetched_page = int(res.get("page", 0))
                total_cnt = int(res.get("total_count", len(items)))
            except Exception as exc:
                _LOGGER.debug("Erro ao buscar vozes da comunidade em background: %s", exc)
                items = list(DEFAULT_COMMUNITY_VOICES)
                total_cnt = len(items)

            def _apply_ui() -> None:
                if not self:
                    return
                self._apply_comm_results(
                    q,
                    items,
                    announce_res=announce_res,
                    has_more=has_more_flag,
                    page=fetched_page,
                    total_count=total_cnt,
                )

            wx.CallAfter(_apply_ui)

        t = threading.Thread(target=_worker, daemon=True)
        t.start()

    def _apply_comm_results(
        self,
        q: str,
        items: List[Dict[str, Any]],
        announce_res: bool = False,
        has_more: bool = False,
        page: int = 0,
        total_count: int = 0,
    ) -> None:
        if isinstance(items, list) and items:
            self.comm_voices = list(items)
            self.comm_has_more = bool(has_more)
            self.comm_page = max(0, int(page))
            self.comm_total_count = max(len(self.comm_voices), int(total_count))
        else:
            self.comm_voices = []
            self.comm_has_more = False
            self.comm_page = 0
            self.comm_total_count = 0
        self.comm_selected_idx = 0
        self._populate_comm_list()
        self._update_comm_pagination_ui()
        if announce_res:
            filter_parts = []
            if self.comm_gender_idx > 0:
                filter_parts.append(GENDER_FILTERS[self.comm_gender_idx]["label"])
            if self.comm_age_idx > 0:
                filter_parts.append(AGE_FILTERS[self.comm_age_idx]["label"])
            if self.comm_cat_idx > 0:
                filter_parts.append(COMMUNITY_CATEGORY_FILTERS[self.comm_cat_idx]["label"])
            filter_summary = f", Filtro: {', '.join(filter_parts)}" if filter_parts else ""
            if self.comm_voices:
                more_note = (
                    f"{len(self.comm_voices)} vozes carregadas{filter_summary}, há mais páginas (F6 ou Seta Baixo no fim carrega mais {self.comm_page_size})"
                    if self.comm_has_more
                    else f"{len(self.comm_voices)} vozes{filter_summary}"
                )
                self.controller.announce(
                    f"Biblioteca da Comunidade ({more_note}). {self._format_comm_voice_lean(0)}"
                )
            else:
                self.controller.announce(
                    f"Nenhuma voz encontrada na Comunidade para este filtro{filter_summary}. Pressione F3 para limpar filtros ou F2 para alterar."
                )

    def _search_comm_voices(self, announce_res: bool = False) -> None:
        q = self.comm_search_input.GetValue().strip()
        g_id = GENDER_FILTERS[self.comm_gender_idx]["id"]
        a_id = AGE_FILTERS[self.comm_age_idx]["id"]
        l_id = LANGUAGE_FILTERS[self.comm_lang_idx]["id"]
        c_id = COMMUNITY_CATEGORY_FILTERS[self.comm_cat_idx]["id"]
        s_id = COMMUNITY_VOICE_SORT_OPTIONS[max(0, min(len(COMMUNITY_VOICE_SORT_OPTIONS) - 1, self.comm_sort_idx))]["id"]
        has_more_flag = False
        fetched_page = 0
        total_cnt = 0
        try:
            res = bm.get_community_voices(
                search=q,
                page=0,
                page_size=max(1, self.comm_page_size),
                gender=g_id,
                age=a_id,
                language=l_id,
                category=c_id,
                sort_by=s_id,
            )
            items = res.get("items") or res.get("voices") or []
            has_more_flag = bool(res.get("has_more", False))
            fetched_page = int(res.get("page", 0))
            total_cnt = int(res.get("total_count", len(items)))
        except Exception as exc:
            _LOGGER.debug("Erro ao buscar vozes da comunidade: %s", exc)
            items = list(DEFAULT_COMMUNITY_VOICES)
            total_cnt = len(items)
        self._apply_comm_results(
            q,
            items,
            announce_res=announce_res,
            has_more=has_more_flag,
            page=fetched_page,
            total_count=total_cnt,
        )

    def load_more_comm_voices(self, announce_res: bool = True, sync: Optional[bool] = None) -> bool:
        """
        Carrega a próxima página (+30 vozes) da Biblioteca da Comunidade e anexa à lista atual,
        posicionando o cursor na primeira voz do novo lote.
        """
        if self._comm_loading_more:
            return False
        if not self.comm_has_more:
            if announce_res:
                self.controller.announce(
                    f"Fim da lista da Comunidade ({len(self.comm_voices)} vozes carregadas, não há mais páginas). "
                    f"{self._format_comm_voice_lean(self.comm_selected_idx)}"
                )
            self.controller.record_client_action(
                "COMMUNITY_VOICES_PAGE_END",
                f"Fim da paginação na Comunidade ({len(self.comm_voices)} vozes)",
                {"total_loaded": len(self.comm_voices), "page": self.comm_page},
            )
            return False

        q = self.comm_search_input.GetValue().strip()
        g_id = GENDER_FILTERS[self.comm_gender_idx]["id"]
        a_id = AGE_FILTERS[self.comm_age_idx]["id"]
        l_id = LANGUAGE_FILTERS[self.comm_lang_idx]["id"]
        c_id = COMMUNITY_CATEGORY_FILTERS[self.comm_cat_idx]["id"]
        s_id = COMMUNITY_VOICE_SORT_OPTIONS[max(0, min(len(COMMUNITY_VOICE_SORT_OPTIONS) - 1, self.comm_sort_idx))]["id"]
        page_sz = max(1, self.comm_page_size)
        existing_ids = {str(v.get("voice_id", "")) for v in self.comm_voices if v.get("voice_id")}
        start_next_page = self.comm_page + 1

        def _fetch_next_batch() -> Tuple[List[Dict[str, Any]], int, bool, int]:
            cur_p = start_next_page
            collected: List[Dict[str, Any]] = []
            has_more_flag = False
            total_cnt = self.comm_total_count
            seen = set(existing_ids)
            attempts = 0
            while attempts < 3:
                res = bm.get_community_voices(
                    search=q,
                    page=cur_p,
                    page_size=page_sz,
                    gender=g_id,
                    age=a_id,
                    language=l_id,
                    category=c_id,
                    sort_by=s_id,
                )
                batch = res.get("items") or res.get("voices") or []
                has_more_flag = bool(res.get("has_more", False))
                cur_p = int(res.get("page", cur_p))
                total_cnt = max(total_cnt, int(res.get("total_count", 0)))
                for it in batch:
                    vid = str(it.get("voice_id", ""))
                    if vid and vid in seen:
                        continue
                    if vid:
                        seen.add(vid)
                    collected.append(it)
                if collected or not has_more_flag or not batch:
                    break
                cur_p += 1
                attempts += 1
            return collected, cur_p, has_more_flag, total_cnt

        def _apply_batch(
            new_items: List[Dict[str, Any]],
            final_page: int,
            has_more_flag: bool,
            total_cnt: int,
        ) -> bool:
            self._comm_loading_more = False
            if not self:
                return False
            if not new_items:
                self.comm_has_more = False
                self._update_comm_pagination_ui()
                if announce_res:
                    self.controller.announce(
                        f"Fim da lista da Comunidade ({len(self.comm_voices)} vozes carregadas, não há mais páginas). "
                        f"{self._format_comm_voice_lean(self.comm_selected_idx)}"
                    )
                self.controller.record_client_action(
                    "COMMUNITY_VOICES_PAGE_END",
                    f"Fim da paginação na Comunidade ({len(self.comm_voices)} vozes)",
                    {"total_loaded": len(self.comm_voices), "page": self.comm_page},
                )
                return False

            first_new_idx = len(self.comm_voices)
            self.comm_voices.extend(new_items)
            self.comm_page = final_page
            self.comm_has_more = has_more_flag
            self.comm_total_count = max(len(self.comm_voices), total_cnt)
            self.comm_selected_idx = first_new_idx
            self._populate_comm_list()
            self._update_comm_pagination_ui()
            self._focus_comm_list()
            self.controller.record_client_action(
                "COMMUNITY_VOICES_LOAD_MORE",
                f"Carregadas mais {len(new_items)} vozes da Comunidade (página {self.comm_page + 1}, total {len(self.comm_voices)})",
                {
                    "page": self.comm_page + 1,
                    "added_count": len(new_items),
                    "total_loaded": len(self.comm_voices),
                    "has_more": self.comm_has_more,
                    "selected_idx": self.comm_selected_idx,
                },
            )
            if announce_res:
                self.controller.announce(
                    f"Carregadas mais {len(new_items)} vozes (página {self.comm_page + 1}, total {len(self.comm_voices)}). "
                    f"{self._format_comm_voice_lean(self.comm_selected_idx)}"
                )
            return True

        use_sync = (not self.IsShown()) if sync is None else bool(sync)
        self._comm_loading_more = True
        if use_sync:
            try:
                new_items, final_page, has_more_flag, total_cnt = _fetch_next_batch()
            except Exception as exc:
                _LOGGER.debug("Erro síncrono ao paginar comunidade: %s", exc)
                new_items, final_page, has_more_flag, total_cnt = [], self.comm_page, False, len(self.comm_voices)
            return _apply_batch(new_items, final_page, has_more_flag, total_cnt)

        if announce_res:
            self.controller.announce(f"Carregando página {start_next_page + 1} de vozes da comunidade...")

        def _worker() -> None:
            try:
                new_items, final_page, has_more_flag, total_cnt = _fetch_next_batch()
            except Exception as exc:
                _LOGGER.debug("Erro em background ao paginar comunidade: %s", exc)
                new_items, final_page, has_more_flag, total_cnt = [], self.comm_page, False, len(self.comm_voices)
            wx.CallAfter(lambda: _apply_batch(new_items, final_page, has_more_flag, total_cnt))

        t = threading.Thread(target=_worker, daemon=True)
        t.start()
        return True

    def next_comm_page_or_load_more(self, sync: Optional[bool] = None) -> bool:
        """
        Avança para o próximo lote de 30 vozes já carregado na lista ou busca a próxima página na API.
        """
        self._focus_comm_list()
        ps = max(1, self.comm_page_size)
        cur_block = self.comm_selected_idx // ps
        next_block_start = (cur_block + 1) * ps
        if next_block_start < len(self.comm_voices):
            self._select_comm_row(next_block_start)
            page_num = (next_block_start // ps) + 1
            self.controller.record_client_action(
                "COMMUNITY_VOICES_NEXT_BLOCK",
                f"Avançou para página {page_num} da Comunidade",
                {"page": page_num, "selected_idx": next_block_start, "total_loaded": len(self.comm_voices)},
            )
            self.controller.announce(
                f"Página {page_num} ({len(self.comm_voices)} vozes carregadas). "
                f"{self._format_comm_voice_lean(self.comm_selected_idx)}"
            )
            return True
        return self.load_more_comm_voices(announce_res=True, sync=sync)

    def prev_comm_page_block(self) -> bool:
        """
        Retrocede para o início do lote anterior de 30 vozes na lista da Comunidade.
        """
        self._focus_comm_list()
        if not self.comm_voices:
            self._announce_comm_voice(-1)
            return False
        ps = max(1, self.comm_page_size)
        cur_block = self.comm_selected_idx // ps
        if cur_block > 0:
            target_idx = (cur_block - 1) * ps
            page_num = cur_block
            self._select_comm_row(target_idx)
            self.controller.record_client_action(
                "COMMUNITY_VOICES_PREV_BLOCK",
                f"Voltou para página {page_num} da Comunidade",
                {"page": page_num, "selected_idx": target_idx, "total_loaded": len(self.comm_voices)},
            )
            self.controller.announce(
                f"Página {page_num} ({len(self.comm_voices)} vozes carregadas). "
                f"{self._format_comm_voice_lean(self.comm_selected_idx)}"
            )
            return True
        self._select_comm_row(0)
        self.controller.announce(
            f"Primeira página (início da lista). {self._format_comm_voice_lean(0)}"
        )
        return False

    def _populate_comm_list(self) -> None:
        self.comm_list_ctrl.Freeze()
        try:
            same_count = self.comm_list_ctrl.GetItemCount() == len(self.comm_voices)
            if not same_count:
                self.comm_list_ctrl.DeleteAllItems()
            for idx, v in enumerate(self.comm_voices):
                is_fav = " ★" if v.get("is_favorited") else ""
                row = idx if same_count else self.comm_list_ctrl.InsertItem(idx, str(idx + 1))
                if same_count:
                    self.comm_list_ctrl.SetItem(row, 0, str(idx + 1))
                self.comm_list_ctrl.SetItem(row, 1, f"{v.get('name', '')}{is_fav}")
                gender_pt = _format_gender_pt(str(v.get("gender", "")))
                age_pt = _format_age_pt(str(v.get("age", "")))
                self.comm_list_ctrl.SetItem(row, 2, f"{gender_pt} / {age_pt}")
                self.comm_list_ctrl.SetItem(row, 3, f"{v.get('language', 'pt')} ({v.get('accent', 'Padrão')})")
                self.comm_list_ctrl.SetItem(row, 4, str(v.get("description", ""))[:130])
            if self.comm_voices:
                self._select_comm_row(self.comm_selected_idx)
        finally:
            self.comm_list_ctrl.Thaw()

    def _select_comm_row(self, idx: int) -> None:
        if not self.comm_voices:
            return
        target = max(0, min(len(self.comm_voices) - 1, idx))
        prev = self.comm_selected_idx
        self.comm_selected_idx = target
        count = self.comm_list_ctrl.GetItemCount()
        if 0 <= prev < count and prev != target:
            self.comm_list_ctrl.SetItemState(prev, 0, wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED)
        if 0 <= target < count:
            self.comm_list_ctrl.SetItemState(
                target,
                wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED,
                wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED,
            )
            self.comm_list_ctrl.EnsureVisible(target)

    def _format_comm_voice_lean(self, idx: int) -> str:
        if not (0 <= idx < len(self.comm_voices)):
            return "Nenhuma voz encontrada na Comunidade."
        v = self.comm_voices[idx]
        is_fav = " [Favorita]" if v.get("is_favorited") else ""
        gender_pt = _format_gender_pt(str(v.get("gender", "")))
        age_pt = _format_age_pt(str(v.get("age", "")))
        accent = str(v.get("accent") or v.get("language") or "pt").strip()
        total_str = f"{len(self.comm_voices)}+" if self.comm_has_more else str(len(self.comm_voices))
        tail_hint = ""
        if self.comm_has_more and idx == len(self.comm_voices) - 1:
            tail_hint = " (Seta Baixo ou F6 carrega mais vozes)"
        return f"{v.get('name')}{is_fav} ({gender_pt}, {age_pt}, {accent}) — {idx + 1} de {total_str}{tail_hint}"

    def _announce_comm_voice(self, idx: int) -> None:
        if not (0 <= idx < len(self.comm_voices)):
            self.controller.announce(
                "Nenhuma voz encontrada na Comunidade para este filtro. Pressione F3 para limpar os filtros."
            )
            return
        self.controller.announce(self._format_comm_voice_lean(idx))

    def _announce_comm_voice_details(self, idx: int) -> None:
        if not (0 <= idx < len(self.comm_voices)):
            self.controller.announce("Nenhuma voz selecionada na Comunidade para ler detalhes.")
            return
        v = self.comm_voices[idx]
        gender_pt = _format_gender_pt(str(v.get("gender", "")))
        age_pt = _format_age_pt(str(v.get("age", "")))
        lang = str(v.get("language") or "pt")
        accent = str(v.get("accent") or "Padrão")
        desc = str(v.get("description") or "Sem descrição cadastrada.").strip()
        msg = (
            f"Detalhes da voz da Comunidade {v.get('name')}: "
            f"Gênero: {gender_pt}. Idade: {age_pt}. Idioma: {lang} ({accent}). "
            f"Descrição completa: {desc}"
        )
        self.controller.record_client_action(
            "VOICE_DETAILS_READ",
            f"Descrição completa da comunidade lida: {v.get('name')}",
            {"voice_id": v.get("voice_id"), "voice_name": v.get("name"), "tab": "COMMUNITY"},
        )
        self.controller.announce(msg)

    def _on_comm_gender_choice(self, _event: wx.CommandEvent) -> None:
        self.comm_gender_idx = max(0, self.comm_gender_choice.GetSelection())
        self._search_comm_voices(announce_res=True)

    def _on_comm_age_choice(self, _event: wx.CommandEvent) -> None:
        self.comm_age_idx = max(0, self.comm_age_choice.GetSelection())
        self._search_comm_voices(announce_res=True)

    def _on_comm_lang_choice(self, _event: wx.CommandEvent) -> None:
        self.comm_lang_idx = max(0, self.comm_lang_choice.GetSelection())
        self._search_comm_voices(announce_res=True)

    def _on_comm_cat_choice(self, _event: wx.CommandEvent) -> None:
        self.comm_cat_idx = max(0, self.comm_cat_choice.GetSelection())
        self._search_comm_voices(announce_res=True)

    def _on_comm_sort_choice(self, _event: wx.CommandEvent) -> None:
        self.comm_sort_idx = max(0, self.comm_sort_choice.GetSelection())
        self._search_comm_voices(announce_res=True)

    def _preview_comm_voice(self) -> None:
        if not self.comm_voices:
            self.controller.announce("Nenhuma voz na lista da Comunidade para ouvir amostra.")
            return
        v = self.comm_voices[self.comm_selected_idx]
        self.controller.silence_announcer()
        bm.preview_community_voice(
            bm.ElevenLabsCommunityPreviewRequest(
                voice_id=str(v.get("voice_id")),
                preview_url=str(v.get("preview_url", "")),
                voice_name=str(v.get("name", "")),
                active_panel="COMMUNITY_VOICES",
            )
        )

    def _add_comm_voice(self, as_layer: bool = False, synthesize_now: bool = False) -> None:
        if not self.comm_voices:
            return
        v = self.comm_voices[self.comm_selected_idx]
        vname = str(v.get("name", ""))
        res = bm.add_community_voice(
            bm.ElevenLabsCommunityAddRequest(
                public_owner_id=str(v.get("public_owner_id") or v.get("public_user_id") or "pub-owner"),
                voice_id=str(v.get("voice_id")),
                new_name=vname,
                target_speaker=self.target_speaker,
                as_layer=as_layer,
                active_panel="COMMUNITY_VOICES",
            )
        )
        spoken_res = res.get("spoken")
        prompted = False
        if as_layer and self.target_line_id:
            bm.api_append_voice_layer(
                bm.ElevenLabsAppendLayerRequest(
                    line_id=self.target_line_id,
                    voice_id=str(res.get("voice_id") or v.get("voice_id")),
                    voice_name=vname,
                    active_panel="COMMUNITY_VOICES",
                )
            )
        elif not as_layer:
            prompted = self._maybe_prompt_post_voice_change(vname, synthesize_now=synthesize_now)
        self.controller._notify_state_change()
        self._close_dialog(silent=True)
        if spoken_res and not prompted:
            self.controller.announce(spoken_res)

    def _on_comm_context_menu(self, _event: wx.ContextMenuEvent) -> None:
        menu = wx.Menu()
        id_prev = menu.Append(wx.ID_ANY, "&Ouvir Amostra da Comunidade\tEspaço")
        id_det = menu.Append(wx.ID_ANY, "Ouvir &Descrição Completa da Voz\tH")
        id_fav = menu.Append(wx.ID_ANY, "Fa&voritar / Remover da Minha Conta (Sem Escalar)\tF7 / Alt+F")
        menu.AppendSeparator()
        id_add = menu.Append(wx.ID_ANY, f"&Adicionar à Conta e Escalar para {self.target_speaker}\tEnter")
        id_synth = menu.Append(wx.ID_ANY, "Adicionar, Escalar e &Sintetizar Fala Atual\tCtrl+Enter")
        id_layer = menu.Append(wx.ID_ANY, "Adicionar como &Camada de Coro\tShift+Enter")
        menu.AppendSeparator()
        id_more = menu.Append(wx.ID_ANY, "Carregar &Mais 30 Vozes / Próxima Página\tF6 / Alt+PageDown")
        id_prev_blk = menu.Append(wx.ID_ANY, "Voltar &Página Anterior (-30 vozes)\tShift+F6 / Alt+PageUp")
        menu.AppendSeparator()
        id_filt = menu.Append(wx.ID_ANY, "Abrir Menu de &Filtros e Ordenação...\tF2")
        id_sort = menu.Append(wx.ID_ANY, "Alternar &Ordenação\tF8 / Alt+O")
        id_clear = menu.Append(wx.ID_ANY, "&Limpar Todos os Filtros\tF3")
        id_search = menu.Append(wx.ID_ANY, "Focar Campo de &Busca\tF4")

        self.Bind(wx.EVT_MENU, lambda _e: self._preview_comm_voice(), id_prev)
        self.Bind(wx.EVT_MENU, lambda _e: self._announce_comm_voice_details(self.comm_selected_idx), id_det)
        self.Bind(wx.EVT_MENU, lambda _e: self.toggle_active_tab_favorite(), id_fav)
        self.Bind(wx.EVT_MENU, lambda _e: self._add_comm_voice(as_layer=False, synthesize_now=False), id_add)
        self.Bind(wx.EVT_MENU, lambda _e: self._add_comm_voice(as_layer=False, synthesize_now=True), id_synth)
        self.Bind(wx.EVT_MENU, lambda _e: self._add_comm_voice(as_layer=True), id_layer)
        self.Bind(wx.EVT_MENU, lambda _e: self.next_comm_page_or_load_more(), id_more)
        self.Bind(wx.EVT_MENU, lambda _e: self.prev_comm_page_block(), id_prev_blk)
        self.Bind(wx.EVT_MENU, lambda _e: self.open_quick_filter_dialog(), id_filt)
        self.Bind(wx.EVT_MENU, lambda _e: self.cycle_active_tab_sort(step=1), id_sort)
        self.Bind(wx.EVT_MENU, lambda _e: self.reset_active_tab_filters(), id_clear)
        self.Bind(wx.EVT_MENU, lambda _e: self._focus_search_input_for_active_tab(), id_search)

        self.PopupMenu(menu)
        menu.Destroy()

    def _on_comm_key_down(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        uni = event.GetUnicodeKey()
        ctrl = event.ControlDown()
        alt = event.AltDown()
        shift = event.ShiftDown()
        rep = is_auto_repeat(event)
        is_in_search = self.FindFocus() == self.comm_search_input

        # Atalhos diretos de paginação de lotes de 30 vozes (funcionam na busca ou na lista)
        if code == wx.WXK_F6 and not ctrl and not alt:
            if not rep:
                self.prev_comm_page_block() if shift else self.next_comm_page_or_load_more()
            return
        if (alt or ctrl) and code == wx.WXK_PAGEDOWN:
            if not rep:
                self.next_comm_page_or_load_more()
            return
        if (alt or ctrl) and code == wx.WXK_PAGEUP:
            if not rep:
                self.prev_comm_page_block()
            return
        if alt and not ctrl and code == wx.WXK_RIGHT:
            if not rep:
                self.next_comm_page_or_load_more()
            return
        if alt and not ctrl and code == wx.WXK_LEFT:
            if not rep:
                self.prev_comm_page_block()
            return
        if alt and not ctrl and code in (ord("M"), ord("m")):
            if not rep:
                self.next_comm_page_or_load_more()
            return

        if code in (wx.WXK_DOWN, wx.WXK_UP, wx.WXK_PAGEDOWN, wx.WXK_PAGEUP):
            if not self.comm_voices:
                self._announce_comm_voice(-1)
                return
            if is_in_search:
                self._focus_comm_list()
            # Quando já está na última voz carregada e pressiona Seta Baixo ou PageDown,
            # carrega automaticamente mais 30 vozes da comunidade (se houver mais páginas)
            if code in (wx.WXK_DOWN, wx.WXK_PAGEDOWN) and self.comm_selected_idx >= len(self.comm_voices) - 1:
                if rep:
                    return
                if self.comm_has_more:
                    self.load_more_comm_voices(announce_res=True)
                else:
                    self.controller.record_client_action(
                        "COMMUNITY_VOICES_PAGE_END",
                        f"Fim da paginação na Comunidade ({len(self.comm_voices)} vozes)",
                        {"total_loaded": len(self.comm_voices), "page": self.comm_page},
                    )
                    self.controller.announce(
                        f"Fim da lista da Comunidade ({len(self.comm_voices)} vozes, não há mais páginas). "
                        f"{self._format_comm_voice_lean(self.comm_selected_idx)}"
                    )
                return
            step = 1 if code == wx.WXK_DOWN else (-1 if code == wx.WXK_UP else (5 if code == wx.WXK_PAGEDOWN else -5))
            new_idx = max(0, min(len(self.comm_voices) - 1, self.comm_selected_idx + step))
            self._select_comm_row(new_idx)
            self._announce_comm_voice(self.comm_selected_idx)
            return

        if not is_in_search and code in (wx.WXK_HOME, wx.WXK_END):
            if not self.comm_voices:
                self._announce_comm_voice(-1)
                return
            new_idx = 0 if code == wx.WXK_HOME else len(self.comm_voices) - 1
            self._select_comm_row(new_idx)
            self._announce_comm_voice(self.comm_selected_idx)
            return

        if not is_in_search and code in (wx.WXK_LEFT, wx.WXK_RIGHT):
            if not self.comm_voices:
                self._announce_comm_voice(-1)
            else:
                self._announce_comm_voice(self.comm_selected_idx)
            return

        if code == wx.WXK_SPACE:
            if is_in_search and not ctrl and bool(self.comm_search_input.GetValue().strip()):
                event.Skip()
                return
            if not rep:
                self._preview_comm_voice()
            return

        if not ctrl and ((not is_in_search and not alt and code in (ord("H"), ord("h"))) or (alt and code in (ord("H"), ord("h")))):
            if not rep:
                self._announce_comm_voice_details(self.comm_selected_idx)
            return

        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            if rep:
                return
            if is_in_search and not ctrl and not shift and self._comm_debounce_timer.IsRunning():
                self._comm_debounce_timer.Stop()
                self._search_comm_voices(announce_res=True)
                self._focus_comm_list()
                return
            self._add_comm_voice(as_layer=shift, synthesize_now=ctrl)
            return

        if not is_in_search and not ctrl and not alt:
            if code == wx.WXK_BACK:
                cur_val = self.comm_search_input.GetValue()
                new_val = cur_val[:-1] if cur_val else ""
                self._focus_search_input_for_active_tab(initial_text=new_val, announce=False)
                return
            ch = chr(uni) if uni and uni >= 32 else (chr(code) if 32 < code <= 126 else "")
            if ch and (ch.isalnum() or ch in ("-", "_")) and ch.lower() != "h":
                cur_val = self.comm_search_input.GetValue()
                char_to_add = ch if shift else ch.lower()
                self._focus_search_input_for_active_tab(initial_text=cur_val + char_to_add, announce=False)
                return

        event.Skip()

    # ---------- ABA 3: VOICE DESIGN ----------
    def _open_profile_builder(self) -> None:
        def _on_profile_applied(
            _profile: Dict[str, Any],
            generated_prompt: str,
            inferred_gender: str,
            inferred_age: str,
        ) -> None:
            self.design_prompt_input.SetValue(generated_prompt)
            for idx, g in enumerate(DESIGN_GENDER_OPTIONS):
                if g["id"] == inferred_gender:
                    self.design_gender_idx = idx
                    self.design_gender_choice.SetSelection(idx)
                    break
            for idx, a in enumerate(DESIGN_AGE_OPTIONS):
                if a["id"] == inferred_age:
                    self.design_age_idx = idx
                    self.design_age_choice.SetSelection(idx)
                    break

        dlg = VoiceProfileBuilderDialog(
            self,
            controller=self.controller,
            target_speaker=self.target_speaker,
            origin_control=self.design_prompt_input,
            on_apply=_on_profile_applied,
            origin_element_id="voice-design-prompt-input",
            origin_panel="VOICE_DESIGN",
        )
        dlg.ShowModal()
        dlg.Destroy()

    def _on_design_gender_choice(self, _event: wx.CommandEvent) -> None:
        self.design_gender_idx = max(0, self.design_gender_choice.GetSelection())

    def _on_design_age_choice(self, _event: wx.CommandEvent) -> None:
        self.design_age_idx = max(0, self.design_age_choice.GetSelection())

    def _focus_design_takes_list(self) -> None:
        if not is_window_alive(self) or not is_window_alive(self.design_takes_list):
            return
        safe_focus(self.design_takes_list)
        self.controller.record_focus_change("voice-design-takes-list", "VOICE_DESIGN")

    def _format_design_take_announcement(self, idx: int) -> str:
        if not (0 <= idx < len(self.design_takes)):
            return "Nenhum exemplo de voz gerado."
        tk = self.design_takes[idx]
        dur_s = float(tk.get("duration_secs") or (tk.get("duration_ms", 3000) / 1000.0))
        return (
            f"Take {idx + 1} de {len(self.design_takes)} ({dur_s:.1f}s) selecionado. "
            "Pressione Espaço para ouvir ou Enter para salvar."
        )

    def _generate_design_takes(self) -> None:
        prompt = self.design_prompt_input.GetValue().strip()
        if len(prompt) < 10:
            self.controller.announce(
                "Descreva a voz desejada com pelo menos 10 caracteres (ou use Ctrl+P para abrir o Construtor de Perfil)."
            )
            return
        sample = ensure_min_design_sample_length(self.design_sample_input.GetValue())
        self.design_sample_input.SetValue(sample)
        g_id = DESIGN_GENDER_OPTIONS[max(0, self.design_gender_choice.GetSelection())]["id"]
        a_id = DESIGN_AGE_OPTIONS[max(0, self.design_age_choice.GetSelection())]["id"]

        self.controller.announce("Gerando 3 takes de amostra no Voice Design...")
        res = bm.generate_voice_design_previews(
            bm.ElevenLabsVoiceDesignGenerateRequest(
                prompt=prompt,
                preview_text=sample,
                gender=g_id or None,
                age=a_id or None,
                active_panel="VOICE_DESIGN",
            )
        )
        self.design_takes = res.get("previews") or res.get("takes") or []
        self.design_selected_take_idx = 0
        self._populate_design_takes()
        if self.design_takes:
            self._focus_design_takes_list()
            schedule_safe_focus(self.design_takes_list, delay_ms=30)
            base_spoken = str(res.get("spoken") or "").strip()
            take_msg = (
                "Take 1 de 3 selecionado. Pressione Espaço para ouvir, Setas Cima e Baixo "
                "para alternar entre os 3 exemplos, ou Enter para dar nome e salvar."
            )
            self.controller.announce(f"{base_spoken} {take_msg}".strip())
        elif res.get("spoken"):
            self.controller.announce(res["spoken"])

    def _populate_design_takes(self) -> None:
        self.design_takes_list.Freeze()
        try:
            if self.design_takes_list.GetItemCount() == len(self.design_takes):
                for idx, tk in enumerate(self.design_takes):
                    self.design_takes_list.SetItem(idx, 0, str(idx + 1))
                    self.design_takes_list.SetItem(idx, 1, str(tk.get("label") or f"Take {idx + 1}"))
                    dur_s = float(tk.get("duration_secs") or (tk.get("duration_ms", 3000) / 1000.0))
                    self.design_takes_list.SetItem(idx, 2, f"{dur_s:.1f}s")
                    self.design_takes_list.SetItem(idx, 3, str(tk.get("generated_voice_id", "")))
            else:
                self.design_takes_list.DeleteAllItems()
                for idx, tk in enumerate(self.design_takes):
                    row = self.design_takes_list.InsertItem(idx, str(idx + 1))
                    self.design_takes_list.SetItem(row, 1, str(tk.get("label") or f"Take {idx + 1}"))
                    dur_s = float(tk.get("duration_secs") or (tk.get("duration_ms", 3000) / 1000.0))
                    self.design_takes_list.SetItem(row, 2, f"{dur_s:.1f}s")
                    self.design_takes_list.SetItem(row, 3, str(tk.get("generated_voice_id", "")))
            if self.design_takes:
                self.design_selected_take_idx = max(0, min(len(self.design_takes) - 1, self.design_selected_take_idx))
                self.design_takes_list.SetItemState(
                    self.design_selected_take_idx,
                    wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED,
                    wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED,
                )
        finally:
            self.design_takes_list.Thaw()

    def _preview_design_take(self) -> None:
        if not self.design_takes:
            return
        tk = self.design_takes[self.design_selected_take_idx]
        gid = str(tk.get("generated_voice_id", ""))
        self.controller.silence_announcer()
        bm.preview_voice_design(
            bm.ElevenLabsVoiceDesignPreviewRequest(generated_voice_id=gid, active_panel="VOICE_DESIGN")
        )

    def _save_design_take(self) -> None:
        if not self.design_takes:
            self._generate_design_takes()
            return
        tk = self.design_takes[self.design_selected_take_idx]
        gid = str(tk.get("generated_voice_id", ""))
        vname = self.design_name_input.GetValue().strip() or f"{self.target_speaker} (Voice Design)"
        desc = self.design_prompt_input.GetValue().strip()
        res = bm.save_voice_design(
            bm.ElevenLabsVoiceDesignSaveRequest(
                generated_voice_id=gid,
                voice_name=vname,
                voice_description=desc,
                target_speaker=self.target_speaker,
                active_panel="VOICE_DESIGN",
            )
        )
        spoken_res = res.get("spoken")
        self.controller.refresh_catalogs()
        prompted = self._maybe_prompt_post_voice_change(vname, synthesize_now=False)
        self.controller._notify_state_change()
        self._close_dialog(silent=True)
        if spoken_res and not prompted:
            self.controller.announce(spoken_res)

    def _on_design_key_down(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            if not is_auto_repeat(event):
                self._generate_design_takes()
            return
        event.Skip()

    def _on_design_takes_key_down(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        ctrl = event.ControlDown()
        alt = event.AltDown()
        rep = is_auto_repeat(event)
        if code in (wx.WXK_DOWN, wx.WXK_PAGEDOWN) and self.design_takes:
            self.design_selected_take_idx = min(len(self.design_takes) - 1, self.design_selected_take_idx + 1)
            self._populate_design_takes()
            self.controller.announce(self._format_design_take_announcement(self.design_selected_take_idx))
            return
        if code in (wx.WXK_UP, wx.WXK_PAGEUP) and self.design_takes:
            self.design_selected_take_idx = max(0, self.design_selected_take_idx - 1)
            self._populate_design_takes()
            self.controller.announce(self._format_design_take_announcement(self.design_selected_take_idx))
            return
        if code == wx.WXK_HOME and self.design_takes:
            self.design_selected_take_idx = 0
            self._populate_design_takes()
            self.controller.announce(self._format_design_take_announcement(self.design_selected_take_idx))
            return
        if code == wx.WXK_END and self.design_takes:
            self.design_selected_take_idx = len(self.design_takes) - 1
            self._populate_design_takes()
            self.controller.announce(self._format_design_take_announcement(self.design_selected_take_idx))
            return
        if not ctrl and not alt and code in (ord("G"), ord("g")):
            if not rep:
                self._generate_design_takes()
            return
        if code == wx.WXK_SPACE:
            if not rep:
                self._preview_design_take()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            if not rep:
                safe_focus(self.design_name_input, select_all=True)
                self.controller.record_focus_change("voice-design-name-input", "VOICE_DESIGN")
                self.controller.announce(
                    f"Digite o nome para salvar o Take {self.design_selected_take_idx + 1} e pressione Enter."
                )
            return
        event.Skip()

    def _on_design_name_key_down(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            if not is_auto_repeat(event):
                self._save_design_take()
            return
        event.Skip()

    # ---------- ATALHOS GLOBAIS DO MODAL ----------
    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        if is_auto_repeat(event):
            event.Skip()
            return
        code = event.GetKeyCode()
        ctrl = event.ControlDown()
        alt = event.AltDown()
        shift = event.ShiftDown()

        if code == wx.WXK_ESCAPE:
            self._close_dialog()
            return

        # Alt+1, Alt+2, Alt+3 alterna entre as 3 abas do Catálogo
        if alt and not ctrl and code in (ord("1"), ord("2"), ord("3")):
            idx = code - ord("1")
            self.notebook.SetSelection(idx)
            return

        # Ctrl+P abre o Construtor de Perfil de Voz
        if ctrl and not alt and code in (ord("P"), ord("p")):
            self._open_profile_builder()
            return

        # F4 ou Ctrl+F: foca o campo de busca da aba ativa
        if code == wx.WXK_F4 or (ctrl and not alt and code in (ord("F"), ord("f"))):
            tab = self._active_tab_code()
            if tab in ("MY_VOICES", "COMMUNITY"):
                self._focus_search_input_for_active_tab(announce=True)
                return

        # F2: Em Minhas Vozes e Comunidade abre Filtros Rápidos (Ctrl+F2 abre Dropdown de Gênero)
        if code == wx.WXK_F2:
            tab = self._active_tab_code()
            if tab == "MY_VOICES":
                self._open_gender_dropdown_my() if ctrl else self.open_quick_filter_dialog()
            elif tab == "COMMUNITY":
                self._open_gender_dropdown_comm() if ctrl else self.open_quick_filter_dialog()
            elif tab == "DESIGN":
                if ctrl:
                    self._open_gender_dropdown_design()
                else:
                    step = -1 if shift else 1
                    self.design_gender_idx = (self.design_gender_idx + step + len(DESIGN_GENDER_OPTIONS)) % len(DESIGN_GENDER_OPTIONS)
                    self.design_gender_choice.SetSelection(self.design_gender_idx)
                    self.controller.announce(f"Gênero: {DESIGN_GENDER_OPTIONS[self.design_gender_idx]['label']}.")
            return

        # F3: Em Minhas Vozes e Comunidade limpa filtros (Ctrl+F3 abre Dropdown de Categoria/Estilo)
        if code == wx.WXK_F3:
            tab = self._active_tab_code()
            if tab == "MY_VOICES":
                self._open_cat_dropdown_my() if ctrl else self.reset_active_tab_filters()
            elif tab == "COMMUNITY":
                self._open_cat_dropdown_comm() if ctrl else self.reset_active_tab_filters()
            elif tab == "DESIGN":
                if ctrl:
                    self._open_age_dropdown_design()
                else:
                    step = -1 if shift else 1
                    self.design_age_idx = (self.design_age_idx + step + len(DESIGN_AGE_OPTIONS)) % len(DESIGN_AGE_OPTIONS)
                    self.design_age_choice.SetSelection(self.design_age_idx)
                    self.controller.announce(f"Idade: {DESIGN_AGE_OPTIONS[self.design_age_idx]['label']}.")
            return

        # F5: Atualizar lista da API
        if code == wx.WXK_F5:
            tab = self._active_tab_code()
            if tab == "MY_VOICES":
                self._search_my_voices(self.my_search_input.GetValue(), refresh=True, announce_res=True)
            elif tab == "COMMUNITY":
                self._search_comm_voices(announce_res=True)
            return

        # F7 ou Alt+F: Favoritar / Adicionar à Conta ou Desfavoritar / Remover da Conta (sem fechar o diálogo)
        if code == wx.WXK_F7 or (alt and not ctrl and code in (ord("F"), ord("f"))):
            if self._active_tab_code() in ("MY_VOICES", "COMMUNITY"):
                self.toggle_active_tab_favorite()
                return

        # F8 / Shift+F8 ou Alt+O / Shift+Alt+O: Alternar ordenação (Ctrl+F8 / Ctrl+Alt+O abre lista pesquisável)
        if code == wx.WXK_F8 or (alt and code in (ord("O"), ord("o"))):
            if self._active_tab_code() in ("MY_VOICES", "COMMUNITY"):
                if ctrl:
                    self.open_sort_dropdown()
                else:
                    self.cycle_active_tab_sort(step=-1 if shift else 1)
                return

        # F6 / Shift+F6 / Alt+PageDown / Alt+PageUp / Ctrl+PageDown / Ctrl+PageUp / Alt+M na aba Comunidade:
        # paginação em blocos de 30 vozes (ou Construtor de Perfil no Voice Design)
        if self._active_tab_code() == "COMMUNITY":
            if code == wx.WXK_F6 and not ctrl and not alt:
                self.prev_comm_page_block() if shift else self.next_comm_page_or_load_more()
                return
            if (alt or ctrl) and code == wx.WXK_PAGEDOWN:
                self.next_comm_page_or_load_more()
                return
            if (alt or ctrl) and code == wx.WXK_PAGEUP:
                self.prev_comm_page_block()
                return
            if alt and not ctrl and code in (ord("M"), ord("m")):
                self.next_comm_page_or_load_more()
                return
        elif code == wx.WXK_F6 and not ctrl and not alt and not shift and self._active_tab_code() == "DESIGN":
            self._open_profile_builder()
            return

        if self._active_tab_code() == "DESIGN":
            focused = wx.Window.FindFocus()
            if not isinstance(focused, (wx.TextCtrl, wx.Choice)):
                if not ctrl and not alt and code in (ord("G"), ord("g")):
                    self._generate_design_takes()
                    return
                if not ctrl and not alt and code in (wx.WXK_DOWN, wx.WXK_UP) and self.design_takes:
                    if focused != self.design_takes_list:
                        self._focus_design_takes_list()
                        self._populate_design_takes()
                        self.controller.announce(self._format_design_take_announcement(self.design_selected_take_idx))
                        return

        event.Skip()

    def _open_cycle_filter_dropdown(
        self, title: str, options: List[Dict[str, str]], current_idx: int,
        origin_element_id: str, origin_control: Optional[wx.Window], on_pick_idx: Callable[[int], None],
    ) -> None:
        items = [CycleDropdownItem(id=opt["id"], label=opt["label"], is_current=(i == current_idx)) for i, opt in enumerate(options)]

        def _on_sel(it: CycleDropdownItem) -> None:
            idx = next((i for i, opt in enumerate(options) if opt["id"] == it.id), None)
            if idx is not None:
                on_pick_idx(idx)

        dlg = CycleDropdownDialog(
            self, controller=self.controller, title=title, items=items, initial_selected_idx=current_idx,
            origin_element_id=origin_element_id, origin_control=origin_control, on_select=_on_sel,
        )
        dlg.ShowModal()
        dlg.Destroy()

    def _open_gender_dropdown_my(self) -> None:
        def _apply(i: int) -> None:
            self.my_gender_idx = i; self.my_gender_choice.SetSelection(i)
            self._search_my_voices(self.my_search_input.GetValue(), announce_res=True)
        self._open_cycle_filter_dropdown("Filtro de Gênero de Vozes", GENDER_FILTERS, self.my_gender_idx, "voice-catalog-search-input", self.my_search_input, _apply)

    def _open_cat_dropdown_my(self) -> None:
        def _apply(i: int) -> None:
            self.my_cat_idx = i; self.my_cat_choice.SetSelection(i)
            self._search_my_voices(self.my_search_input.GetValue(), announce_res=True)
        self._open_cycle_filter_dropdown("Filtro de Categoria de Vozes", CATEGORY_FILTERS, self.my_cat_idx, "voice-catalog-search-input", self.my_search_input, _apply)

    def _open_gender_dropdown_comm(self) -> None:
        def _apply(i: int) -> None:
            self.comm_gender_idx = i; self.comm_gender_choice.SetSelection(i)
            self._search_comm_voices(announce_res=True)
        self._open_cycle_filter_dropdown("Filtro de Gênero — Comunidade", GENDER_FILTERS, self.comm_gender_idx, "community-voice-search-input", self.comm_search_input, _apply)

    def _open_cat_dropdown_comm(self) -> None:
        def _apply(i: int) -> None:
            self.comm_cat_idx = i; self.comm_cat_choice.SetSelection(i)
            self._search_comm_voices(announce_res=True)
        self._open_cycle_filter_dropdown("Filtro de Estilo — Comunidade", COMMUNITY_CATEGORY_FILTERS, self.comm_cat_idx, "community-voice-search-input", self.comm_search_input, _apply)

    def _open_gender_dropdown_design(self) -> None:
        def _apply(i: int) -> None:
            self.design_gender_idx = i; self.design_gender_choice.SetSelection(i)
            self.controller.announce(f"Gênero: {DESIGN_GENDER_OPTIONS[i]['label']}.")
        self._open_cycle_filter_dropdown("Gênero no Voice Design", DESIGN_GENDER_OPTIONS, self.design_gender_idx, "voice-design-prompt-input", wx.Window.FindFocus() or self.design_gender_choice, _apply)

    def _open_age_dropdown_design(self) -> None:
        def _apply(i: int) -> None:
            self.design_age_idx = i; self.design_age_choice.SetSelection(i)
            self.controller.announce(f"Idade: {DESIGN_AGE_OPTIONS[i]['label']}.")
        self._open_cycle_filter_dropdown("Idade no Voice Design", DESIGN_AGE_OPTIONS, self.design_age_idx, "voice-design-prompt-input", wx.Window.FindFocus() or self.design_age_choice, _apply)

    def _finalize_close(self, silent: bool = False) -> None:
        if self._closed_handled:
            return
        self._closed_handled = True
        if self._comm_debounce_timer.IsRunning():
            self._comm_debounce_timer.Stop()
        self.controller.record_focus_change(self.origin_element_id, self.origin_panel)
        schedule_safe_focus(self.origin_control)
        if not silent:
            self.controller.announce("Catálogo de vozes fechado. De volta ao Roteiro Vivo.")

    def _on_window_close(self, event: wx.CloseEvent) -> None:
        self._finalize_close(silent=False)
        event.Skip()

    def _close_dialog(self, silent: bool = False) -> None:
        self._finalize_close(silent=silent)
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Close()
