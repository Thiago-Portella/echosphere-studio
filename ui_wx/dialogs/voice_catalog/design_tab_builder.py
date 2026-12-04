# Role: controller
"""Construtor da aba Voice Design do Catálogo de Vozes."""

from __future__ import annotations

import wx

from ui_wx.dialogs.voice_catalog.catalog_defaults import (
    DEFAULT_DESIGN_SAMPLE_TEXT,
    DESIGN_AGE_OPTIONS,
    DESIGN_GENDER_OPTIONS,
)
from ui_wx.focus_guard import allow_tab_in_char


def build_design_tab(
    dlg: wx.Dialog,
    notebook: wx.Notebook,
    initial_prompt: str,
    sample_text: str,
) -> wx.Panel:
    tab3 = wx.Panel(notebook)
    s3 = wx.BoxSizer(wx.VERTICAL)

    lbl_p3 = wx.StaticText(
        tab3,
        label="&Descrição da Voz (Prompt para Voice Design — pressione Ctrl+P para o Construtor Estruturado de Perfil):",
    )
    s3.Add(lbl_p3, 0, wx.TOP | wx.LEFT | wx.RIGHT, 8)
    dlg.design_prompt_input = wx.TextCtrl(
        tab3,
        value=initial_prompt,
        style=wx.TE_PROCESS_ENTER,
        name="Prompt de Descrição da Voz",
    )
    s3.Add(dlg.design_prompt_input, 0, wx.ALL | wx.EXPAND, 8)

    lbl_s3 = wx.StaticText(tab3, label="&Texto de Amostra (mínimo 110 caracteres):")
    s3.Add(lbl_s3, 0, wx.LEFT | wx.RIGHT, 8)
    dlg.design_sample_input = wx.TextCtrl(
        tab3,
        value=sample_text or DEFAULT_DESIGN_SAMPLE_TEXT,
        style=wx.TE_PROCESS_ENTER,
        name="Texto de Amostra do Voice Design",
    )
    s3.Add(dlg.design_sample_input, 0, wx.ALL | wx.EXPAND, 8)

    opt_row3 = wx.BoxSizer(wx.HORIZONTAL)
    dlg.design_gender_choice = wx.Choice(
        tab3,
        choices=[g["label"] for g in DESIGN_GENDER_OPTIONS],
        name="Gênero Voice Design (F2)",
    )
    dlg.design_gender_choice.SetSelection(0)
    dlg.design_age_choice = wx.Choice(
        tab3,
        choices=[a["label"] for a in DESIGN_AGE_OPTIONS],
        name="Idade Voice Design (F3)",
    )
    dlg.design_age_choice.SetSelection(0)
    btn_profile_builder = wx.Button(tab3, label="Construtor de &Perfil de Voz (Ctrl+P)")
    btn_gen_takes = wx.Button(tab3, label="&Gerar 3 Takes de Amostra (G)")

    opt_row3.Add(wx.StaticText(tab3, label="Gênero:"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
    opt_row3.Add(dlg.design_gender_choice, 0, wx.RIGHT, 8)
    opt_row3.Add(wx.StaticText(tab3, label="Idade:"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 4)
    opt_row3.Add(dlg.design_age_choice, 0, wx.RIGHT, 8)
    opt_row3.Add(btn_profile_builder, 0, wx.RIGHT, 8)
    opt_row3.Add(btn_gen_takes, 0)
    s3.Add(opt_row3, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

    dlg.design_takes_list = wx.ListCtrl(
        tab3,
        style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN | wx.WANTS_CHARS,
        name="Takes Gerados pelo Voice Design",
    )
    for col_i, (col_t, col_w) in enumerate([("#", 45), ("Take de Amostra", 260), ("Duração", 110), ("ID Gerado", 240)]):
        dlg.design_takes_list.InsertColumn(col_i, col_t, width=col_w)
    s3.Add(dlg.design_takes_list, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

    save_row3 = wx.BoxSizer(wx.HORIZONTAL)
    save_row3.Add(wx.StaticText(tab3, label="&Nome para Salvar a Voz:"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
    dlg.design_name_input = wx.TextCtrl(
        tab3,
        value=f"{dlg.target_speaker} (Voz Original)",
        style=wx.TE_PROCESS_ENTER,
        name="Nome da Nova Voz",
    )
    btn_prev_take = wx.Button(tab3, label="&Ouvir Take (Espaço)")
    btn_save_take = wx.Button(tab3, label="&Salvar na Conta e Escalar (Enter)")
    save_row3.Add(dlg.design_name_input, 1, wx.RIGHT | wx.EXPAND, 8)
    save_row3.Add(btn_prev_take, 0, wx.RIGHT, 6)
    save_row3.Add(btn_save_take, 0)
    s3.Add(save_row3, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)
    tab3.SetSizer(s3)

    dlg.design_prompt_input.Bind(wx.EVT_KEY_DOWN, dlg._on_design_key_down)
    dlg.design_prompt_input.Bind(wx.EVT_TEXT_ENTER, lambda _e: dlg._generate_design_takes())
    dlg.design_sample_input.Bind(wx.EVT_KEY_DOWN, dlg._on_design_key_down)
    dlg.design_sample_input.Bind(wx.EVT_TEXT_ENTER, lambda _e: dlg._generate_design_takes())
    dlg.design_takes_list.Bind(wx.EVT_KEY_DOWN, dlg._on_design_takes_key_down)
    dlg.design_takes_list.Bind(wx.EVT_CHAR, allow_tab_in_char)
    dlg.design_gender_choice.Bind(wx.EVT_CHOICE, dlg._on_design_gender_choice)
    dlg.design_age_choice.Bind(wx.EVT_CHOICE, dlg._on_design_age_choice)
    dlg.design_name_input.Bind(wx.EVT_KEY_DOWN, dlg._on_design_name_key_down)
    dlg.design_name_input.Bind(wx.EVT_TEXT_ENTER, lambda _e: dlg._save_design_take())
    btn_profile_builder.Bind(wx.EVT_BUTTON, lambda _e: dlg._open_profile_builder())
    btn_gen_takes.Bind(wx.EVT_BUTTON, lambda _e: dlg._generate_design_takes())
    btn_prev_take.Bind(wx.EVT_BUTTON, lambda _e: dlg._preview_design_take())
    btn_save_take.Bind(wx.EVT_BUTTON, lambda _e: dlg._save_design_take())
    return tab3
