# Role: controller
"""Construtores das abas Minhas Vozes e Biblioteca da Comunidade do Catálogo de Vozes."""

from __future__ import annotations

import wx

from backend.services.voice_catalog_policy import (
    AGE_FILTERS,
    CATEGORY_FILTERS,
    COMMUNITY_CATEGORY_FILTERS,
    COMMUNITY_VOICE_SORT_OPTIONS,
    GENDER_FILTERS,
    LANGUAGE_FILTERS,
    MY_VOICE_SORT_OPTIONS,
)
from ui_wx.focus_guard import allow_tab_in_char


def build_my_voices_tab(dlg: wx.Dialog, notebook: wx.Notebook, initial_query: str) -> wx.Panel:
    tab1 = wx.Panel(notebook)
    s1 = wx.BoxSizer(wx.VERTICAL)
    filter_row1 = wx.BoxSizer(wx.HORIZONTAL)

    lbl_q1 = wx.StaticText(tab1, label="&Buscar voz (PT/EN):")
    dlg.my_search_input = wx.TextCtrl(tab1, value=initial_query, style=wx.TE_PROCESS_ENTER, name="Buscar em Minhas Vozes")
    dlg.my_gender_choice = wx.Choice(tab1, choices=[g["label"] for g in GENDER_FILTERS], name="Filtro de Gênero")
    dlg.my_gender_choice.SetSelection(0)
    dlg.my_age_choice = wx.Choice(tab1, choices=[a["label"] for a in AGE_FILTERS], name="Filtro de Idade")
    dlg.my_age_choice.SetSelection(0)
    dlg.my_cat_choice = wx.Choice(tab1, choices=[c["label"] for c in CATEGORY_FILTERS], name="Filtro de Origem")
    dlg.my_cat_choice.SetSelection(0)
    dlg.my_sort_choice = wx.Choice(tab1, choices=[s["label"] for s in MY_VOICE_SORT_OPTIONS], name="Ordenar Minhas Vozes (F8 / Alt+O)")
    dlg.my_sort_choice.SetSelection(dlg.my_sort_idx)
    btn_filter1 = wx.Button(tab1, label="Filtros (&F2)")
    btn_clear1 = wx.Button(tab1, label="Limpar (F&3)")
    btn_refresh1 = wx.Button(tab1, label="Atualizar (&F5)")

    filter_row1.Add(lbl_q1, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
    filter_row1.Add(dlg.my_search_input, 1, wx.RIGHT | wx.EXPAND, 6)
    for w in (dlg.my_gender_choice, dlg.my_age_choice, dlg.my_cat_choice, dlg.my_sort_choice, btn_filter1, btn_clear1):
        filter_row1.Add(w, 0, wx.RIGHT, 4)
    filter_row1.Add(btn_refresh1, 0)
    s1.Add(filter_row1, 0, wx.ALL | wx.EXPAND, 8)

    dlg.my_list_ctrl = wx.ListCtrl(tab1, style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN | wx.WANTS_CHARS, name="Lista de Minhas Vozes Salvas")
    for col_i, (col_t, col_w) in enumerate([("#", 42), ("Nome da Voz", 220), ("Gênero / Idade", 130), ("Categoria / Uso", 150), ("Descrição (Tecla H lê completa)", 290)]):
        dlg.my_list_ctrl.InsertColumn(col_i, col_t, width=col_w)
    s1.Add(dlg.my_list_ctrl, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

    act_row1 = wx.BoxSizer(wx.HORIZONTAL)
    btn_prev1 = wx.Button(tab1, label="&Ouvir Amostra (Espaço)")
    btn_details1 = wx.Button(tab1, label="&Descrição Completa (H)")
    btn_fav1 = wx.Button(tab1, label="Fa&voritar / Remover da Conta (F7 / Alt+F)")
    btn_assign1 = wx.Button(tab1, label="&Escalar Voz (Enter)")
    btn_synth1 = wx.Button(tab1, label="Escalar e &Sintetizar (Ctrl+Enter)")
    btn_layer1 = wx.Button(tab1, label="Adicionar como &Camada (Shift+Enter)")
    for b in (btn_prev1, btn_details1, btn_fav1, btn_assign1, btn_synth1):
        act_row1.Add(b, 0, wx.RIGHT, 6)
    act_row1.Add(btn_layer1, 0)
    s1.Add(act_row1, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)
    tab1.SetSizer(s1)

    dlg.my_search_input.Bind(wx.EVT_TEXT, dlg._on_my_search_text)
    dlg.my_search_input.Bind(wx.EVT_KEY_DOWN, dlg._on_my_key_down)
    dlg.my_list_ctrl.Bind(wx.EVT_KEY_DOWN, dlg._on_my_key_down)
    dlg.my_list_ctrl.Bind(wx.EVT_CHAR, allow_tab_in_char)
    dlg.my_list_ctrl.Bind(wx.EVT_CONTEXT_MENU, dlg._on_my_context_menu)
    dlg.my_gender_choice.Bind(wx.EVT_CHOICE, dlg._on_my_gender_choice)
    dlg.my_age_choice.Bind(wx.EVT_CHOICE, dlg._on_my_age_choice)
    dlg.my_cat_choice.Bind(wx.EVT_CHOICE, dlg._on_my_cat_choice)
    dlg.my_sort_choice.Bind(wx.EVT_CHOICE, dlg._on_my_sort_choice)
    btn_filter1.Bind(wx.EVT_BUTTON, lambda _e: dlg.open_quick_filter_dialog())
    btn_clear1.Bind(wx.EVT_BUTTON, lambda _e: dlg.reset_active_tab_filters())
    btn_refresh1.Bind(wx.EVT_BUTTON, lambda _e: dlg._search_my_voices(dlg.my_search_input.GetValue(), refresh=True, announce_res=True))
    btn_prev1.Bind(wx.EVT_BUTTON, lambda _e: dlg._preview_my_voice())
    btn_details1.Bind(wx.EVT_BUTTON, lambda _e: dlg._announce_my_voice_details(dlg.my_selected_idx))
    btn_fav1.Bind(wx.EVT_BUTTON, lambda _e: dlg.toggle_active_tab_favorite())
    btn_assign1.Bind(wx.EVT_BUTTON, lambda _e: dlg._assign_my_voice(synthesize_now=False))
    btn_synth1.Bind(wx.EVT_BUTTON, lambda _e: dlg._assign_my_voice(synthesize_now=True))
    btn_layer1.Bind(wx.EVT_BUTTON, lambda _e: dlg._append_my_voice_layer())
    return tab1


def build_community_tab(dlg: wx.Dialog, notebook: wx.Notebook, initial_query: str) -> wx.Panel:
    tab2 = wx.Panel(notebook)
    s2 = wx.BoxSizer(wx.VERTICAL)
    filter_row2 = wx.BoxSizer(wx.HORIZONTAL)

    lbl_q2 = wx.StaticText(tab2, label="&Buscar na Comunidade:")
    dlg.comm_search_input = wx.TextCtrl(tab2, value=initial_query, style=wx.TE_PROCESS_ENTER, name="Buscar na Biblioteca da Comunidade")
    dlg.comm_gender_choice = wx.Choice(tab2, choices=[g["label"] for g in GENDER_FILTERS], name="Gênero Comunidade")
    dlg.comm_gender_choice.SetSelection(0)
    dlg.comm_age_choice = wx.Choice(tab2, choices=[a["label"] for a in AGE_FILTERS], name="Idade Comunidade")
    dlg.comm_age_choice.SetSelection(0)
    dlg.comm_lang_choice = wx.Choice(tab2, choices=[l["label"] for l in LANGUAGE_FILTERS], name="Idioma Comunidade")
    dlg.comm_lang_choice.SetSelection(dlg.comm_lang_idx)
    dlg.comm_cat_choice = wx.Choice(tab2, choices=[c["label"] for c in COMMUNITY_CATEGORY_FILTERS], name="Estilo Comunidade")
    dlg.comm_cat_choice.SetSelection(0)
    dlg.comm_sort_choice = wx.Choice(tab2, choices=[s["label"] for s in COMMUNITY_VOICE_SORT_OPTIONS], name="Ordenar Comunidade (F8 / Alt+O)")
    dlg.comm_sort_choice.SetSelection(dlg.comm_sort_idx)
    btn_filter2 = wx.Button(tab2, label="Filtros (&F2)")
    btn_clear2 = wx.Button(tab2, label="Limpar (F&3)")
    btn_search2 = wx.Button(tab2, label="Pesquisar (&F5)")

    filter_row2.Add(lbl_q2, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
    filter_row2.Add(dlg.comm_search_input, 1, wx.RIGHT | wx.EXPAND, 6)
    for w in (dlg.comm_gender_choice, dlg.comm_age_choice, dlg.comm_lang_choice, dlg.comm_cat_choice, dlg.comm_sort_choice, btn_filter2, btn_clear2):
        filter_row2.Add(w, 0, wx.RIGHT, 4)
    filter_row2.Add(btn_search2, 0)
    s2.Add(filter_row2, 0, wx.ALL | wx.EXPAND, 8)

    dlg.comm_list_ctrl = wx.ListCtrl(tab2, style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN | wx.WANTS_CHARS, name="Vozes da Biblioteca da Comunidade")
    for col_i, (col_t, col_w) in enumerate([("#", 42), ("Nome da Voz", 220), ("Gênero / Idade", 130), ("Idioma / Sotaque", 150), ("Descrição (Tecla H lê completa)", 290)]):
        dlg.comm_list_ctrl.InsertColumn(col_i, col_t, width=col_w)
    s2.Add(dlg.comm_list_ctrl, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

    act_row2 = wx.BoxSizer(wx.HORIZONTAL)
    btn_prev2 = wx.Button(tab2, label="&Ouvir Amostra (Espaço)")
    btn_details2 = wx.Button(tab2, label="&Descrição Completa (H)")
    btn_fav2 = wx.Button(tab2, label="Fa&voritar na Conta (F7 / Alt+F)")
    btn_add2 = wx.Button(tab2, label="&Adicionar e Escalar (Enter)")
    btn_layer2 = wx.Button(tab2, label="Adicionar como &Camada (Shift+Enter)")
    dlg.btn_comm_load_more = wx.Button(tab2, label="Carregar &Mais (+30) (F6 / Alt+PgDn)")
    for b in (btn_prev2, btn_details2, btn_fav2, btn_add2, btn_layer2):
        act_row2.Add(b, 0, wx.RIGHT, 6)
    act_row2.Add(dlg.btn_comm_load_more, 0)
    s2.Add(act_row2, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)
    tab2.SetSizer(s2)

    dlg.comm_search_input.Bind(wx.EVT_TEXT, dlg._on_comm_search_text)
    dlg.comm_search_input.Bind(wx.EVT_KEY_DOWN, dlg._on_comm_key_down)
    dlg.comm_list_ctrl.Bind(wx.EVT_KEY_DOWN, dlg._on_comm_key_down)
    dlg.comm_list_ctrl.Bind(wx.EVT_CHAR, allow_tab_in_char)
    dlg.comm_list_ctrl.Bind(wx.EVT_CONTEXT_MENU, dlg._on_comm_context_menu)
    dlg.comm_gender_choice.Bind(wx.EVT_CHOICE, dlg._on_comm_gender_choice)
    dlg.comm_age_choice.Bind(wx.EVT_CHOICE, dlg._on_comm_age_choice)
    dlg.comm_lang_choice.Bind(wx.EVT_CHOICE, dlg._on_comm_lang_choice)
    dlg.comm_cat_choice.Bind(wx.EVT_CHOICE, dlg._on_comm_cat_choice)
    dlg.comm_sort_choice.Bind(wx.EVT_CHOICE, dlg._on_comm_sort_choice)
    btn_filter2.Bind(wx.EVT_BUTTON, lambda _e: dlg.open_quick_filter_dialog())
    btn_clear2.Bind(wx.EVT_BUTTON, lambda _e: dlg.reset_active_tab_filters())
    btn_search2.Bind(wx.EVT_BUTTON, lambda _e: dlg._search_comm_voices(announce_res=True))
    btn_prev2.Bind(wx.EVT_BUTTON, lambda _e: dlg._preview_comm_voice())
    btn_details2.Bind(wx.EVT_BUTTON, lambda _e: dlg._announce_comm_voice_details(dlg.comm_selected_idx))
    btn_fav2.Bind(wx.EVT_BUTTON, lambda _e: dlg.toggle_active_tab_favorite())
    btn_add2.Bind(wx.EVT_BUTTON, lambda _e: dlg._add_comm_voice(as_layer=False))
    btn_layer2.Bind(wx.EVT_BUTTON, lambda _e: dlg._add_comm_voice(as_layer=True))
    dlg.btn_comm_load_more.Bind(wx.EVT_BUTTON, lambda _e: dlg.next_comm_page_or_load_more())
    return tab2
