"""Diálogo Nativo do Catálogo de Vozes, Biblioteca da Comunidade e Voice Design (`V` / `B` / `Ctrl+V`).

Usa `wx.Notebook` com 3 abas nativas:
1. `Minhas Vozes Salvas (Conta)` — busca a custo zero, filtros de gênero (`F2`) e categoria (`F3`),
   audição de amostra gratuita (`Espaço`), escalação (`Enter`), escalar e sintetizar (`Ctrl+Enter`)
   e adicionar como camada de coro (`Shift+Enter`).
2. `Biblioteca da Comunidade` — milhares de vozes públicas, busca, audição gratuita (`Espaço`)
   e adição direta ao elenco (`Enter`) ou como camada (`Shift+Enter`).
3. `Criar Voz por Prompt (Voice Design)` — descrição de voz + integração com o `VoiceProfileBuilderDialog`
   (`Ctrl+P`), geração de 3 takes de amostra e salvamento definitivo na conta ElevenLabs.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional
import wx

import backend.main as bm
from ui_wx.controller import GenJob, StudioController
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog, CycleDropdownItem
from ui_wx.dialogs.voice_profile_dialog import VoiceProfileBuilderDialog

GENDER_FILTERS = [
    {"id": "", "label": "Todos os Gêneros"},
    {"id": "Masculino", "label": "Vozes Masculinas"},
    {"id": "Feminino", "label": "Vozes Femininas"},
]

CATEGORY_FILTERS = [
    {"id": "", "label": "Todas as Categorias"},
    {"id": "api_free", "label": "Liberadas na API Gratuita (Minhas + Oficiais)"},
    {"id": "generated", "label": "Minhas Vozes Criadas"},
    {"id": "premade", "label": "Vozes Oficiais ElevenLabs"},
    {"id": "professional", "label": "Biblioteca Pro (Requer Plano Pago na API)"},
]

COMMUNITY_CATEGORY_FILTERS = [
    {"id": "", "label": "Todas as Categorias"},
    {"id": "narrative", "label": "Narração & Audiolivros"},
    {"id": "characters", "label": "Personagens & Fantasia"},
    {"id": "conversational", "label": "Conversacional & Podcast"},
    {"id": "news", "label": "Notícias & Informativo"},
]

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
    ) -> None:
        super().__init__(
            parent,
            title=f"Catálogo de Vozes & Voice Design — Escalando para {target_speaker}",
            size=(900, 620),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.controller = controller
        self.target_speaker = (target_speaker or "NARRADOR").strip().upper()
        self.target_line_id = target_line_id or self.controller.project.selected_line_id
        self.origin_element_id = origin_element_id
        self.origin_control = origin_control

        cast = self.controller.project.voice_cast.get(self.target_speaker)
        self.current_voice_id = getattr(cast, "voice_id", "") if cast else ""

        # Estado Aba 1 (Minhas Vozes)
        self.my_voices: List[Dict[str, Any]] = list(self.controller.voice_catalog_items)
        self.my_gender_idx: int = 0
        self.my_cat_idx: int = 0
        self.my_selected_idx: int = 0

        # Estado Aba 2 (Comunidade)
        self.comm_voices: List[Dict[str, Any]] = list(DEFAULT_COMMUNITY_VOICES)
        self.comm_gender_idx: int = 0
        self.comm_cat_idx: int = 0
        self.comm_selected_idx: int = 0

        # Estado Aba 3 (Voice Design)
        self.design_gender_idx: int = 0
        self.design_age_idx: int = 0
        self.design_takes: List[Dict[str, Any]] = []
        self.design_selected_take_idx: int = 0

        self._build_ui(initial_query, initial_prompt, sample_text)
        self._search_my_voices(initial_query, announce_res=False)
        self._populate_comm_list()

        # Seleciona a aba inicial solicitada
        tab_map = {"MY_VOICES": 0, "COMMUNITY": 1, "DESIGN": 2}
        tab_idx = tab_map.get(initial_tab, 0)
        self.notebook.ChangeSelection(tab_idx)
        self._announce_tab_entry(initial_tab)
        wx.CallLater(30, lambda: self._focus_active_tab(initial_tab))

    def _build_ui(self, initial_query: str, initial_prompt: str, sample_text: str) -> None:
        root_sizer = wx.BoxSizer(wx.VERTICAL)

        lbl_top = wx.StaticText(
            self,
            label=(
                f"Personagem Alvo: {self.target_speaker} | "
                "Alt+1=Minhas Vozes, Alt+2=Comunidade, Alt+3=Voice Design | "
                "Espaço=Ouvir Amostra Grátis | Enter=Escalar | Shift+Enter=Adicionar Camada | Escape=Fechar"
            ),
        )
        root_sizer.Add(lbl_top, 0, wx.ALL | wx.EXPAND, 8)

        self.notebook = wx.Notebook(self, name="Abas do Catálogo de Vozes")

        # --- ABA 1: MINHAS VOZES ---
        tab1 = wx.Panel(self.notebook)
        s1 = wx.BoxSizer(wx.VERTICAL)
        filter_row1 = wx.BoxSizer(wx.HORIZONTAL)

        lbl_q1 = wx.StaticText(tab1, label="&Buscar voz:")
        self.my_search_input = wx.TextCtrl(
            tab1, value=initial_query, style=wx.TE_PROCESS_ENTER, name="Buscar em Minhas Vozes"
        )
        self.my_gender_choice = wx.Choice(
            tab1, choices=[g["label"] for g in GENDER_FILTERS], name="Filtro de Gênero (F2)"
        )
        self.my_gender_choice.SetSelection(0)
        self.my_cat_choice = wx.Choice(
            tab1, choices=[c["label"] for c in CATEGORY_FILTERS], name="Filtro de Categoria (F3)"
        )
        self.my_cat_choice.SetSelection(0)
        btn_refresh1 = wx.Button(tab1, label="Atualizar (&F5)")

        filter_row1.Add(lbl_q1, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        filter_row1.Add(self.my_search_input, 1, wx.RIGHT | wx.EXPAND, 8)
        filter_row1.Add(self.my_gender_choice, 0, wx.RIGHT, 6)
        filter_row1.Add(self.my_cat_choice, 0, wx.RIGHT, 6)
        filter_row1.Add(btn_refresh1, 0)
        s1.Add(filter_row1, 0, wx.ALL | wx.EXPAND, 8)

        self.my_list_ctrl = wx.ListCtrl(
            tab1,
            style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN,
            name="Lista de Minhas Vozes Salvas",
        )
        self.my_list_ctrl.InsertColumn(0, "#", width=42)
        self.my_list_ctrl.InsertColumn(1, "Nome da Voz", width=220)
        self.my_list_ctrl.InsertColumn(2, "Gênero / Idade", width=130)
        self.my_list_ctrl.InsertColumn(3, "Categoria / Uso", width=150)
        self.my_list_ctrl.InsertColumn(4, "Descrição", width=290)
        s1.Add(self.my_list_ctrl, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

        act_row1 = wx.BoxSizer(wx.HORIZONTAL)
        btn_prev1 = wx.Button(tab1, label="&Ouvir Amostra (Espaço)")
        btn_assign1 = wx.Button(tab1, label="&Escalar Voz (Enter)")
        btn_synth1 = wx.Button(tab1, label="Escalar e &Sintetizar (Ctrl+Enter)")
        btn_layer1 = wx.Button(tab1, label="Adicionar como &Camada (Shift+Enter)")
        act_row1.Add(btn_prev1, 0, wx.RIGHT, 6)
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
            tab2, choices=[g["label"] for g in GENDER_FILTERS], name="Gênero Comunidade (F2)"
        )
        self.comm_gender_choice.SetSelection(0)
        self.comm_cat_choice = wx.Choice(
            tab2, choices=[c["label"] for c in COMMUNITY_CATEGORY_FILTERS], name="Categoria Comunidade (F3)"
        )
        self.comm_cat_choice.SetSelection(0)
        btn_search2 = wx.Button(tab2, label="Pesquisar (&F5)")

        filter_row2.Add(lbl_q2, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        filter_row2.Add(self.comm_search_input, 1, wx.RIGHT | wx.EXPAND, 8)
        filter_row2.Add(self.comm_gender_choice, 0, wx.RIGHT, 6)
        filter_row2.Add(self.comm_cat_choice, 0, wx.RIGHT, 6)
        filter_row2.Add(btn_search2, 0)
        s2.Add(filter_row2, 0, wx.ALL | wx.EXPAND, 8)

        self.comm_list_ctrl = wx.ListCtrl(
            tab2,
            style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN,
            name="Vozes da Biblioteca da Comunidade",
        )
        self.comm_list_ctrl.InsertColumn(0, "#", width=42)
        self.comm_list_ctrl.InsertColumn(1, "Nome da Voz", width=220)
        self.comm_list_ctrl.InsertColumn(2, "Gênero / Idade", width=130)
        self.comm_list_ctrl.InsertColumn(3, "Idioma / Sotaque", width=150)
        self.comm_list_ctrl.InsertColumn(4, "Descrição", width=290)
        s2.Add(self.comm_list_ctrl, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

        act_row2 = wx.BoxSizer(wx.HORIZONTAL)
        btn_prev2 = wx.Button(tab2, label="&Ouvir Amostra (Espaço)")
        btn_add2 = wx.Button(tab2, label="&Adicionar e Escalar (Enter)")
        btn_layer2 = wx.Button(tab2, label="Adicionar como &Camada (Shift+Enter)")
        act_row2.Add(btn_prev2, 0, wx.RIGHT, 6)
        act_row2.Add(btn_add2, 0, wx.RIGHT, 6)
        act_row2.Add(btn_layer2, 0)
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
            style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN,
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
        btn_close = wx.Button(self, wx.ID_CANCEL, label="&Fechar Catálogo (Escape)")
        footer_row.Add(btn_close, 0)
        root_sizer.Add(footer_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

        self.SetSizer(root_sizer)
        self.CentreOnParent()

        # Eventos Aba 1
        self.my_search_input.Bind(wx.EVT_TEXT, lambda _e: self._search_my_voices(self.my_search_input.GetValue(), announce_res=True))
        self.my_search_input.Bind(wx.EVT_KEY_DOWN, self._on_my_key_down)
        self.my_list_ctrl.Bind(wx.EVT_KEY_DOWN, self._on_my_key_down)
        self.my_gender_choice.Bind(wx.EVT_CHOICE, self._on_my_gender_choice)
        self.my_cat_choice.Bind(wx.EVT_CHOICE, self._on_my_cat_choice)
        btn_refresh1.Bind(wx.EVT_BUTTON, lambda _e: self._search_my_voices(self.my_search_input.GetValue(), refresh=True, announce_res=True))
        btn_prev1.Bind(wx.EVT_BUTTON, lambda _e: self._preview_my_voice())
        btn_assign1.Bind(wx.EVT_BUTTON, lambda _e: self._assign_my_voice(synthesize_now=False))
        btn_synth1.Bind(wx.EVT_BUTTON, lambda _e: self._assign_my_voice(synthesize_now=True))
        btn_layer1.Bind(wx.EVT_BUTTON, lambda _e: self._append_my_voice_layer())

        # Eventos Aba 2
        self.comm_search_input.Bind(wx.EVT_TEXT, lambda _e: self._search_comm_voices(announce_res=False))
        self.comm_search_input.Bind(wx.EVT_KEY_DOWN, self._on_comm_key_down)
        self.comm_list_ctrl.Bind(wx.EVT_KEY_DOWN, self._on_comm_key_down)
        self.comm_gender_choice.Bind(wx.EVT_CHOICE, self._on_comm_gender_choice)
        self.comm_cat_choice.Bind(wx.EVT_CHOICE, self._on_comm_cat_choice)
        btn_search2.Bind(wx.EVT_BUTTON, lambda _e: self._search_comm_voices(announce_res=True))
        btn_prev2.Bind(wx.EVT_BUTTON, lambda _e: self._preview_comm_voice())
        btn_add2.Bind(wx.EVT_BUTTON, lambda _e: self._add_comm_voice(as_layer=False))
        btn_layer2.Bind(wx.EVT_BUTTON, lambda _e: self._add_comm_voice(as_layer=True))

        # Eventos Aba 3
        self.design_prompt_input.Bind(wx.EVT_KEY_DOWN, self._on_design_key_down)
        self.design_takes_list.Bind(wx.EVT_KEY_DOWN, self._on_design_takes_key_down)
        self.design_name_input.Bind(wx.EVT_KEY_DOWN, self._on_design_name_key_down)
        btn_profile_builder.Bind(wx.EVT_BUTTON, lambda _e: self._open_profile_builder())
        btn_gen_takes.Bind(wx.EVT_BUTTON, lambda _e: self._generate_design_takes())
        btn_prev_take.Bind(wx.EVT_BUTTON, lambda _e: self._preview_design_take())
        btn_save_take.Bind(wx.EVT_BUTTON, lambda _e: self._save_design_take())

        self.notebook.Bind(wx.EVT_NOTEBOOK_PAGE_CHANGED, self._on_tab_changed)
        btn_close.Bind(wx.EVT_BUTTON, lambda _e: self._close_dialog())
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)

    def _active_tab_code(self) -> str:
        sel = self.notebook.GetSelection()
        return ["MY_VOICES", "COMMUNITY", "DESIGN"][sel if 0 <= sel <= 2 else 0]

    def _announce_tab_entry(self, tab_code: str) -> None:
        if tab_code == "MY_VOICES":
            self.controller.record_focus_change("voice-catalog-search-input", "SCRIPT")
            self.controller.announce(
                f"Catálogo de Vozes aberto para {self.target_speaker} ({len(self.my_voices)} vozes). "
                "Digite para filtrar, F2 filtra gênero, F3 filtra categoria, Setas Cima/Baixo escolhem, "
                "Espaço ouve amostra grátis, Enter escala a voz, Shift+Enter adiciona como camada."
            )
        elif tab_code == "COMMUNITY":
            self.controller.record_focus_change("community-voice-search-input", "SCRIPT")
            self.controller.announce(
                "Aba 2: Biblioteca da Comunidade ativada. Milhares de vozes públicas gratuitas. "
                "Digite para buscar, Setas Cima/Baixo para navegar, Espaço para ouvir, Enter para adicionar à conta e escalar."
            )
        elif tab_code == "DESIGN":
            self.controller.record_focus_change("voice-design-prompt-input", "SCRIPT")
            self.controller.announce(
                "Aba 3: Criar Voz por Prompt (Voice Design) ativada. "
                "Digite uma descrição para a voz desejada (ou pressione Ctrl+P para abrir o Construtor de Perfil de Voz) "
                "e pressione Enter para gerar 3 takes de amostra."
            )

    def _focus_active_tab(self, tab_code: str) -> None:
        if not self:
            return
        if tab_code == "MY_VOICES":
            self.my_search_input.SetFocus()
        elif tab_code == "COMMUNITY":
            self.comm_search_input.SetFocus()
        elif tab_code == "DESIGN":
            self.design_prompt_input.SetFocus()

    def _on_tab_changed(self, event: wx.BookCtrlEvent) -> None:
        code = self._active_tab_code()
        self._announce_tab_entry(code)
        wx.CallLater(30, lambda: self._focus_active_tab(code))
        event.Skip()

    # ---------- ABA 1: MINHAS VOZES ----------
    def _search_my_voices(self, query: str, refresh: bool = False, announce_res: bool = False) -> None:
        g_id = GENDER_FILTERS[self.my_gender_idx]["id"]
        c_id = CATEGORY_FILTERS[self.my_cat_idx]["id"]
        res = bm.search_elevenlabs_voices(
            q=query,
            gender=g_id,
            category=c_id,
            refresh=refresh,
            active_panel="VOICE_EXPLORER",
        )
        self.my_voices = res.get("items", [])
        self.controller.voice_catalog_items = self.my_voices
        self.my_selected_idx = 0
        self._populate_my_list()
        if announce_res and res.get("spoken"):
            self.controller.announce(res["spoken"])

    def _populate_my_list(self) -> None:
        self.my_list_ctrl.Freeze()
        try:
            self.my_list_ctrl.DeleteAllItems()
            for idx, v in enumerate(self.my_voices):
                is_cur = " [Atual]" if v.get("voice_id") == self.current_voice_id else ""
                row = self.my_list_ctrl.InsertItem(idx, str(idx + 1))
                self.my_list_ctrl.SetItem(row, 1, f"{v.get('voice_name', '')}{is_cur}")
                self.my_list_ctrl.SetItem(row, 2, f"{v.get('gender', 'Voz')} / {v.get('age', 'Adulto')}")
                self.my_list_ctrl.SetItem(row, 3, f"{v.get('category', '')} ({v.get('use_case', 'Diálogo')})")
                self.my_list_ctrl.SetItem(row, 4, str(v.get("description", ""))[:130])
            if self.my_voices:
                self.my_selected_idx = max(0, min(len(self.my_voices) - 1, self.my_selected_idx))
                self.my_list_ctrl.SetItemState(
                    self.my_selected_idx,
                    wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED,
                    wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED,
                )
                self.my_list_ctrl.EnsureVisible(self.my_selected_idx)
        finally:
            self.my_list_ctrl.Thaw()

    def _announce_my_voice(self, idx: int) -> None:
        if not (0 <= idx < len(self.my_voices)):
            self.controller.announce("Nenhuma voz encontrada para este filtro.")
            return
        v = self.my_voices[idx]
        is_cur = " [Voz atual]" if v.get("voice_id") == self.current_voice_id else ""
        desc = str(v.get("description") or "")[:130]
        self.controller.announce(
            f"{idx + 1} de {len(self.my_voices)}: {v.get('voice_name')}{is_cur}. "
            f"{v.get('gender', 'Voz')}, {v.get('age', 'Adulto')}, {v.get('use_case', 'Diálogo')}. {desc}"
        )

    def _on_my_gender_choice(self, _event: wx.CommandEvent) -> None:
        self.my_gender_idx = max(0, self.my_gender_choice.GetSelection())
        self._search_my_voices(self.my_search_input.GetValue(), announce_res=True)

    def _on_my_cat_choice(self, _event: wx.CommandEvent) -> None:
        self.my_cat_idx = max(0, self.my_cat_choice.GetSelection())
        self._search_my_voices(self.my_search_input.GetValue(), announce_res=True)

    def _preview_my_voice(self) -> None:
        if not self.my_voices:
            return
        v = self.my_voices[self.my_selected_idx]
        short_name = str(v.get("voice_name", "")).split("(")[0].split("[")[0].strip()
        self.controller.announce(f"Amostra: {short_name}")
        bm.preview_elevenlabs_voice(
            bm.ElevenLabsVoicePreviewRequest(voice_id=str(v.get("voice_id")), active_panel="VOICE_EXPLORER")
        )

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
        if res.get("spoken"):
            self.controller.announce(res["spoken"])
        if synthesize_now and self.target_line_id:
            self.controller.enqueue_generation(
                [
                    GenJob(
                        id=f"gen-{self.target_line_id}",
                        kind="line",
                        line_id=self.target_line_id,
                        speaker=self.target_speaker,
                        force_new=False,
                        label=self.target_speaker,
                        auto_play=True,
                    )
                ]
            )
        self.controller._notify_state_change()
        self._close_dialog(silent=True)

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
        if res.get("spoken"):
            self.controller.announce(res["spoken"])
        self.controller._notify_state_change()
        self._close_dialog(silent=True)

    def _on_my_key_down(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        ctrl = event.ControlDown()
        shift = event.ShiftDown()
        is_in_search = self.FindFocus() == self.my_search_input

        if code == wx.WXK_DOWN and self.my_voices:
            self.my_selected_idx = min(len(self.my_voices) - 1, self.my_selected_idx + 1)
            self._populate_my_list()
            self._announce_my_voice(self.my_selected_idx)
            return
        if code == wx.WXK_UP and self.my_voices:
            self.my_selected_idx = max(0, self.my_selected_idx - 1)
            self._populate_my_list()
            self._announce_my_voice(self.my_selected_idx)
            return
        if code == wx.WXK_SPACE:
            if is_in_search and not ctrl:
                event.Skip()
                return
            self._preview_my_voice()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            if shift:
                self._append_my_voice_layer()
            else:
                self._assign_my_voice(synthesize_now=ctrl)
            return
        event.Skip()

    # ---------- ABA 2: COMUNIDADE ----------
    def _search_comm_voices(self, announce_res: bool = False) -> None:
        q = self.comm_search_input.GetValue().strip()
        g_id = GENDER_FILTERS[self.comm_gender_idx]["id"]
        c_id = COMMUNITY_CATEGORY_FILTERS[self.comm_cat_idx]["id"]
        try:
            res = bm.get_community_voices(
                search=q,
                gender=g_id,
                category=c_id,
                language="pt",
                page_size=30,
            )
            items = res.get("items") or res.get("voices")
            if isinstance(items, list) and items:
                self.comm_voices = items
            else:
                self.comm_voices = [
                    v
                    for v in DEFAULT_COMMUNITY_VOICES
                    if (not q or q.lower() in v["name"].lower() or q.lower() in v["description"].lower())
                ]
        except Exception:
            self.comm_voices = list(DEFAULT_COMMUNITY_VOICES)
        self.comm_selected_idx = 0
        self._populate_comm_list()
        if announce_res:
            if self.comm_voices:
                first = self.comm_voices[0]
                self.controller.announce(
                    f"Biblioteca da Comunidade ({len(self.comm_voices)} vozes). 1 de {len(self.comm_voices)}: {first.get('name')}."
                )
            else:
                self.controller.announce("Nenhuma voz pública encontrada na Biblioteca da Comunidade.")

    def _populate_comm_list(self) -> None:
        self.comm_list_ctrl.Freeze()
        try:
            self.comm_list_ctrl.DeleteAllItems()
            for idx, v in enumerate(self.comm_voices):
                row = self.comm_list_ctrl.InsertItem(idx, str(idx + 1))
                self.comm_list_ctrl.SetItem(row, 1, str(v.get("name", "")))
                self.comm_list_ctrl.SetItem(row, 2, f"{v.get('gender', 'Voz')} / {v.get('age', 'Adulto')}")
                self.comm_list_ctrl.SetItem(row, 3, f"{v.get('language', 'pt')} ({v.get('accent', 'Padrão')})")
                self.comm_list_ctrl.SetItem(row, 4, str(v.get("description", ""))[:130])
            if self.comm_voices:
                self.comm_selected_idx = max(0, min(len(self.comm_voices) - 1, self.comm_selected_idx))
                self.comm_list_ctrl.SetItemState(
                    self.comm_selected_idx,
                    wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED,
                    wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED,
                )
                self.comm_list_ctrl.EnsureVisible(self.comm_selected_idx)
        finally:
            self.comm_list_ctrl.Thaw()

    def _announce_comm_voice(self, idx: int) -> None:
        if not (0 <= idx < len(self.comm_voices)):
            return
        v = self.comm_voices[idx]
        self.controller.announce(
            f"{idx + 1} de {len(self.comm_voices)}: {v.get('name')}. "
            f"{v.get('gender', 'Voz')}, {v.get('age', 'Adulto')}. {str(v.get('description', ''))[:130]}"
        )

    def _on_comm_gender_choice(self, _event: wx.CommandEvent) -> None:
        self.comm_gender_idx = max(0, self.comm_gender_choice.GetSelection())
        self._search_comm_voices(announce_res=True)

    def _on_comm_cat_choice(self, _event: wx.CommandEvent) -> None:
        self.comm_cat_idx = max(0, self.comm_cat_choice.GetSelection())
        self._search_comm_voices(announce_res=True)

    def _preview_comm_voice(self) -> None:
        if not self.comm_voices:
            return
        v = self.comm_voices[self.comm_selected_idx]
        self.controller.announce(f"Ouvindo amostra da comunidade: {v.get('name')}.")
        bm.preview_community_voice(
            bm.ElevenLabsCommunityPreviewRequest(
                voice_id=str(v.get("voice_id")),
                preview_url=str(v.get("preview_url", "")),
                voice_name=str(v.get("name", "")),
                active_panel="COMMUNITY_VOICES",
            )
        )

    def _add_comm_voice(self, as_layer: bool = False) -> None:
        if not self.comm_voices:
            return
        v = self.comm_voices[self.comm_selected_idx]
        res = bm.add_community_voice(
            bm.ElevenLabsCommunityAddRequest(
                public_owner_id=str(v.get("public_owner_id") or v.get("public_user_id") or "pub-owner"),
                voice_id=str(v.get("voice_id")),
                new_name=str(v.get("name")),
                target_speaker=self.target_speaker,
                as_layer=as_layer,
                active_panel="COMMUNITY_VOICES",
            )
        )
        if res.get("spoken"):
            self.controller.announce(res["spoken"])
        if as_layer and self.target_line_id:
            bm.api_append_voice_layer(
                bm.ElevenLabsAppendLayerRequest(
                    line_id=self.target_line_id,
                    voice_id=str(res.get("voice_id") or v.get("voice_id")),
                    voice_name=str(v.get("name")),
                    active_panel="COMMUNITY_VOICES",
                )
            )
        self.controller._notify_state_change()
        self._close_dialog(silent=True)

    def _on_comm_key_down(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        ctrl = event.ControlDown()
        shift = event.ShiftDown()
        is_in_search = self.FindFocus() == self.comm_search_input

        if code == wx.WXK_DOWN and self.comm_voices:
            self.comm_selected_idx = min(len(self.comm_voices) - 1, self.comm_selected_idx + 1)
            self._populate_comm_list()
            self._announce_comm_voice(self.comm_selected_idx)
            return
        if code == wx.WXK_UP and self.comm_voices:
            self.comm_selected_idx = max(0, self.comm_selected_idx - 1)
            self._populate_comm_list()
            self._announce_comm_voice(self.comm_selected_idx)
            return
        if code == wx.WXK_SPACE:
            if is_in_search and not ctrl:
                event.Skip()
                return
            self._preview_comm_voice()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._add_comm_voice(as_layer=shift)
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
        )
        dlg.ShowModal()
        dlg.Destroy()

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
        if res.get("spoken"):
            self.controller.announce(res["spoken"])
        if self.design_takes:
            self.design_takes_list.SetFocus()

    def _populate_design_takes(self) -> None:
        self.design_takes_list.Freeze()
        try:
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
        self.controller.announce(f"Ouvindo Take {self.design_selected_take_idx + 1} de {len(self.design_takes)}...")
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
        if res.get("spoken"):
            self.controller.announce(res["spoken"])
        self.controller.refresh_catalogs()
        self.controller._notify_state_change()
        self._close_dialog(silent=True)

    def _on_design_key_down(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._generate_design_takes()
            return
        event.Skip()

    def _on_design_takes_key_down(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        if code == wx.WXK_DOWN and self.design_takes:
            self.design_selected_take_idx = min(len(self.design_takes) - 1, self.design_selected_take_idx + 1)
            self._populate_design_takes()
            self.controller.announce(f"Take {self.design_selected_take_idx + 1} de {len(self.design_takes)} selecionado.")
            return
        if code == wx.WXK_UP and self.design_takes:
            self.design_selected_take_idx = max(0, self.design_selected_take_idx - 1)
            self._populate_design_takes()
            self.controller.announce(f"Take {self.design_selected_take_idx + 1} de {len(self.design_takes)} selecionado.")
            return
        if code == wx.WXK_SPACE:
            self._preview_design_take()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self.design_name_input.SetFocus()
            self.design_name_input.SelectAll()
            self.controller.announce(
                f"Digite o nome para salvar o Take {self.design_selected_take_idx + 1} e pressione Enter."
            )
            return
        event.Skip()

    def _on_design_name_key_down(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._save_design_take()
            return
        event.Skip()

    # ---------- ATALHOS GLOBAIS DO MODAL ----------
    def _on_char_hook(self, event: wx.KeyEvent) -> None:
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

        # F2 / Shift+F2 / Ctrl+F2: Ciclar filtro de gênero
        if code == wx.WXK_F2:
            tab = self._active_tab_code()
            step = -1 if shift else 1
            if tab == "MY_VOICES":
                if ctrl:
                    self._open_gender_dropdown_my()
                else:
                    self.my_gender_idx = (self.my_gender_idx + step + len(GENDER_FILTERS)) % len(GENDER_FILTERS)
                    self.my_gender_choice.SetSelection(self.my_gender_idx)
                    self._search_my_voices(self.my_search_input.GetValue(), announce_res=True)
            elif tab == "COMMUNITY":
                self.comm_gender_idx = (self.comm_gender_idx + step + len(GENDER_FILTERS)) % len(GENDER_FILTERS)
                self.comm_gender_choice.SetSelection(self.comm_gender_idx)
                self._search_comm_voices(announce_res=True)
            elif tab == "DESIGN":
                self.design_gender_idx = (self.design_gender_idx + step + len(DESIGN_GENDER_OPTIONS)) % len(DESIGN_GENDER_OPTIONS)
                self.design_gender_choice.SetSelection(self.design_gender_idx)
                self.controller.announce(f"Gênero: {DESIGN_GENDER_OPTIONS[self.design_gender_idx]['label']}.")
            return

        # F3 / Shift+F3 / Ctrl+F3: Ciclar filtro de categoria / idade
        if code == wx.WXK_F3:
            tab = self._active_tab_code()
            step = -1 if shift else 1
            if tab == "MY_VOICES":
                if ctrl:
                    self._open_cat_dropdown_my()
                else:
                    self.my_cat_idx = (self.my_cat_idx + step + len(CATEGORY_FILTERS)) % len(CATEGORY_FILTERS)
                    self.my_cat_choice.SetSelection(self.my_cat_idx)
                    self._search_my_voices(self.my_search_input.GetValue(), announce_res=True)
            elif tab == "COMMUNITY":
                self.comm_cat_idx = (self.comm_cat_idx + step + len(COMMUNITY_CATEGORY_FILTERS)) % len(COMMUNITY_CATEGORY_FILTERS)
                self.comm_cat_choice.SetSelection(self.comm_cat_idx)
                self._search_comm_voices(announce_res=True)
            elif tab == "DESIGN":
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

        event.Skip()

    def _open_gender_dropdown_my(self) -> None:
        items = [
            CycleDropdownItem(id=g["id"], label=g["label"], is_current=(i == self.my_gender_idx))
            for i, g in enumerate(GENDER_FILTERS)
        ]

        def _on_sel(it: CycleDropdownItem) -> None:
            for i, g in enumerate(GENDER_FILTERS):
                if g["id"] == it.id:
                    self.my_gender_idx = i
                    self.my_gender_choice.SetSelection(i)
                    self._search_my_voices(self.my_search_input.GetValue(), announce_res=True)
                    break

        dlg = CycleDropdownDialog(
            self,
            controller=self.controller,
            title="Filtro de Gênero de Vozes",
            items=items,
            initial_selected_idx=self.my_gender_idx,
            origin_element_id="voice-catalog-search-input",
            origin_control=self.my_search_input,
            on_select=_on_sel,
        )
        dlg.ShowModal()
        dlg.Destroy()

    def _open_cat_dropdown_my(self) -> None:
        items = [
            CycleDropdownItem(id=c["id"], label=c["label"], is_current=(i == self.my_cat_idx))
            for i, c in enumerate(CATEGORY_FILTERS)
        ]

        def _on_sel(it: CycleDropdownItem) -> None:
            for i, c in enumerate(CATEGORY_FILTERS):
                if c["id"] == it.id:
                    self.my_cat_idx = i
                    self.my_cat_choice.SetSelection(i)
                    self._search_my_voices(self.my_search_input.GetValue(), announce_res=True)
                    break

        dlg = CycleDropdownDialog(
            self,
            controller=self.controller,
            title="Filtro de Categoria de Vozes",
            items=items,
            initial_selected_idx=self.my_cat_idx,
            origin_element_id="voice-catalog-search-input",
            origin_control=self.my_search_input,
            on_select=_on_sel,
        )
        dlg.ShowModal()
        dlg.Destroy()

    def _close_dialog(self, silent: bool = False) -> None:
        if not silent:
            self.controller.announce("Catálogo de vozes fechado. De volta ao Roteiro Vivo.")
        self.controller.record_focus_change(self.origin_element_id, "SCRIPT")
        if self.origin_control:
            wx.CallLater(30, self.origin_control.SetFocus)
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Close()
