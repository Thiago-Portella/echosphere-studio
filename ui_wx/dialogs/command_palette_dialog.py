# Role: controller
"""Diálogo da Paleta de Comandos Natural (`/`) em wxPython.

Permite digitar comandos naturais (ex.: `/volume +3db`, `/ambiente taverna`, `/cortar silencio`,
`/plugin vozes gform`, `/criar voz`, `/comunidade`, `/vozes`) com sugestões filtradas
em tempo real por `NFKD` e restauração exata do foco de origem ao fechar.
"""

from __future__ import annotations

from typing import Callable, Dict, List, Optional
import wx

from ui_wx.controller import StudioController
from ui_wx.focus_guard import schedule_safe_focus
from ui_wx.voice_profile import normalize_nfkd

COMMAND_SUGGESTIONS: List[Dict[str, str]] = [
    {"cmd": "/volume +3db", "desc": "Aumenta em 3 dB o volume do personagem ou seleção atual"},
    {"cmd": "/volume fala -2db", "desc": "Reduz em 2 dB apenas a fala atual"},
    {"cmd": "/cortar silencio", "desc": "Atenua respirações e encurta pausas longas acima de 400ms"},
    {"cmd": "/ambiente taverna de madeira", "desc": "Aplica ambiência contínua de Taverna de Madeira na cena"},
    {"cmd": "/ambiente chuva -3s", "desc": "Ancora ambiência de chuva iniciando 3s antes da fala (abre espaço com Ripple)"},
    {"cmd": "/musica suspense -5s sobrepor", "desc": "Ancora música iniciando 5s antes da fala (sobrepondo na fala anterior com Auto-Ducking)"},
    {"cmd": "/sfx trovao -1.5s", "desc": "Ancora efeito sonoro iniciando 1.5s antes da palavra atual"},
    {"cmd": "/ambiente floresta aberta", "desc": "Aplica ambiência de Floresta Aberta na cena"},
    {"cmd": "/espaco esquerda", "desc": "Move o personagem atual para Esquerda Próxima (Teatro)"},
    {"cmd": "/espaco direita", "desc": "Move o personagem atual para Direita Próxima (Teatro)"},
    {"cmd": "/espaco centro", "desc": "Move o personagem atual para Centro Próximo (Intimista)"},
    {"cmd": "/plugin vozes compressor", "desc": "Adiciona Compressor Óptico na camada de Vozes"},
    {"cmd": "/plugin vozes deesser", "desc": "Adiciona De-Esser Dinâmico na camada de Vozes"},
    {"cmd": "/plugin vozes eq", "desc": "Adiciona Equalizador Paramétrico na camada de Vozes"},
    {"cmd": "/ducking ativar", "desc": "Ativa o Auto-Ducking Espectral na camada de Música/Ambiência"},
    {"cmd": "/criar voz", "desc": "Abre o Voice Design para criar uma nova voz por descrição"},
    {"cmd": "/comunidade", "desc": "Abre a Biblioteca Pública da Comunidade ElevenLabs"},
    {"cmd": "/buscar vozes", "desc": "Abre o Catálogo de Vozes da sua conta ElevenLabs"},
    {"cmd": "/creditos", "desc": "Consulta o saldo de créditos da ElevenLabs e economia de cache"},
    {"cmd": "/resumo mix", "desc": "Lê o Resumo de Saúde da Mixagem (LUFS, Pico e Mascaramento Vocal)"},
    {"cmd": "/exportar", "desc": "Abre o diálogo de Exportação e Masterização de Áudio (Ctrl+E)"},
    {"cmd": "/parar musica", "desc": "Define ponto de saída (fade-out) para a música ativa no cursor da cena"},
    {"cmd": "/parar ambiente", "desc": "Define ponto de saída (fade-out) para a ambiência ativa no cursor da cena"},
    {"cmd": "/gerar sfx explosao laser", "desc": "Gera efeito sonoro procedural ou com IA (ElevenLabs SFX)"},
    {"cmd": "/manual", "desc": "Abre o Manual Interativo e Guia prático 'Como Fazer...' (Shift+F1)"},
]


class CommandPaletteDialog(wx.Dialog):
    """Paleta de Comandos Natural (`/`) com lista de sugestões sincronizada."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        origin_element_id: str = "script-timeline-focus-zone",
        origin_control: Optional[wx.Window] = None,
        on_open_voice_hub: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        super().__init__(
            parent,
            title="Paleta de Comandos Natural (/)",
            size=(700, 440),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.controller = controller
        self.origin_element_id = origin_element_id
        self.origin_control = origin_control
        self.on_open_voice_hub = on_open_voice_hub
        self.filtered = list(COMMAND_SUGGESTIONS)
        self.selected_idx = 0
        self.executed_command: Optional[str] = None
        self._origin_restored = False

        self._build_ui()
        self._populate_suggestions()

        self.controller.record_focus_change("cmd-palette-input")
        self.controller.announce(
            "Paleta de Comandos Natural aberta. Digite um comando como volume +3db, cortar silencio, "
            "ambiente taverna, criar voz ou use Setas Cima e Baixo nas sugestões, Enter executa e Escape fecha."
        )
        schedule_safe_focus(self.cmd_input)

    def _build_ui(self) -> None:
        sizer = wx.BoxSizer(wx.VERTICAL)

        lbl = wx.StaticText(
            self,
            label="Digite um comando natural (Setas Cima/Baixo navegam sugestões, Tab autocompleta, Enter executa):",
        )
        sizer.Add(lbl, 0, wx.ALL | wx.EXPAND, 10)

        self.cmd_input = wx.TextCtrl(
            self,
            style=wx.TE_PROCESS_ENTER | wx.TE_PROCESS_TAB,
            name="Comando Natural",
        )
        sizer.Add(self.cmd_input, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        self.suggestions_list = wx.ListBox(
            self,
            style=wx.LB_SINGLE | wx.LB_NEEDED_SB,
            name="Sugestões da Paleta de Comandos",
        )
        sizer.Add(self.suggestions_list, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        btn_sizer = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_exec = wx.Button(self, wx.ID_OK, label="&Executar (Enter)")
        self.btn_close = wx.Button(self, wx.ID_CANCEL, label="&Fechar (Escape)")
        btn_sizer.AddStretchSpacer(1)
        btn_sizer.Add(self.btn_exec, 0, wx.RIGHT, 8)
        btn_sizer.Add(self.btn_close, 0)
        sizer.Add(btn_sizer, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        self.SetSizer(sizer)
        self.CentreOnParent()

        self.cmd_input.Bind(wx.EVT_TEXT, self._on_text_change)
        self.cmd_input.Bind(wx.EVT_KEY_DOWN, self._on_key_down)
        self.suggestions_list.Bind(wx.EVT_KEY_DOWN, self._on_list_key_down)
        self.suggestions_list.Bind(wx.EVT_LISTBOX, self._on_list_select)
        self.suggestions_list.Bind(wx.EVT_LISTBOX_DCLICK, lambda _e: self._execute())
        self.btn_exec.Bind(wx.EVT_BUTTON, lambda _e: self._execute())
        self.btn_close.Bind(wx.EVT_BUTTON, lambda _e: self._cancel())
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self.Bind(wx.EVT_CLOSE, self._on_window_close)

    def _populate_suggestions(self) -> None:
        self.suggestions_list.Freeze()
        try:
            self.suggestions_list.Clear()
            for idx, item in enumerate(self.filtered):
                self.suggestions_list.Append(f"{idx + 1}. {item['cmd']} — {item['desc']}")
            if self.filtered:
                self.selected_idx = max(0, min(len(self.filtered) - 1, self.selected_idx))
                self.suggestions_list.SetSelection(self.selected_idx)
        finally:
            self.suggestions_list.Thaw()

    def _on_text_change(self, _event: wx.CommandEvent) -> None:
        raw = self.cmd_input.GetValue()
        q = normalize_nfkd(raw.lstrip("/"))
        if not q:
            self.filtered = list(COMMAND_SUGGESTIONS)
        else:
            self.filtered = [
                it
                for it in COMMAND_SUGGESTIONS
                if q in normalize_nfkd(it["cmd"]) or q in normalize_nfkd(it["desc"])
            ]
        self.selected_idx = 0
        self._populate_suggestions()

    def _on_list_select(self, _event: wx.CommandEvent) -> None:
        sel = self.suggestions_list.GetSelection()
        if sel != wx.NOT_FOUND and 0 <= sel < len(self.filtered):
            self.selected_idx = sel
            it = self.filtered[sel]
            self.controller.announce(f"{sel + 1} de {len(self.filtered)}: {it['cmd']} — {it['desc']}.")

    def move_selection(self, delta: int) -> None:
        if not self.filtered:
            return
        n = len(self.filtered)
        self.selected_idx = (self.selected_idx + delta + n) % n
        self.suggestions_list.SetSelection(self.selected_idx)
        it = self.filtered[self.selected_idx]
        self.controller.announce(f"{self.selected_idx + 1} de {n}: {it['cmd']} — {it['desc']}.")

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code, is_rep = event.GetKeyCode(), event.IsAutoRepeat()
        if code == wx.WXK_ESCAPE:
            if not is_rep:
                self._cancel()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not event.ControlDown() and not event.AltDown():
            focused = wx.Window.FindFocus()
            if isinstance(focused, wx.Choice) or (isinstance(focused, wx.Button) and focused is not getattr(self, "btn_exec", None)):
                event.Skip()
                return
            if not is_rep:
                self._execute()
            return
        event.Skip()

    def _on_list_key_down(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        if code == wx.WXK_DOWN:
            self.move_selection(1); return
        if code == wx.WXK_UP:
            self.move_selection(-1); return
        event.Skip()

    def _on_key_down(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        if code == wx.WXK_DOWN:
            self.move_selection(1); return
        if code == wx.WXK_UP:
            self.move_selection(-1); return
        if code == wx.WXK_TAB and not event.ShiftDown():
            focused = wx.Window.FindFocus()
            if event.GetEventObject() is not self.suggestions_list and focused is not self.suggestions_list:
                if self.filtered and 0 <= self.selected_idx < len(self.filtered):
                    chosen_cmd = self.filtered[self.selected_idx]["cmd"]
                    self.cmd_input.ChangeValue(chosen_cmd)
                    self.cmd_input.SetInsertionPointEnd()
                    self.controller.announce(f"Preenchido: {chosen_cmd}")
                    return
        event.Skip()

    def _on_window_close(self, event: wx.CloseEvent) -> None:
        self._restore_origin_focus()
        event.Skip()

    def _restore_origin_focus(self) -> None:
        if getattr(self, "_origin_restored", False):
            return
        self._origin_restored = True
        schedule_safe_focus(self.origin_control)
        self.controller.record_focus_change(self.origin_element_id)

    def _finish_close(self, code: int) -> None:
        self.EndModal(code) if self.IsModal() else self.Close()
        self._restore_origin_focus()

    def _execute(self) -> None:
        raw_val = self.cmd_input.GetValue().strip()
        if not raw_val and self.filtered and 0 <= self.selected_idx < len(self.filtered):
            raw_val = self.filtered[self.selected_idx]["cmd"]
        if not raw_val:
            self._cancel()
            return

        self.executed_command = raw_val
        norm_cmd = normalize_nfkd(raw_val.lstrip("/"))

        # Roteamento especial de comandos que abrem abas do Catálogo de Vozes
        if norm_cmd.startswith("criar voz") or norm_cmd.startswith("voice design"):
            prompt_part = raw_val.lstrip("/")
            for prefix in ("criar voz", "voice design"):
                if prompt_part.lower().startswith(prefix):
                    prompt_part = prompt_part[len(prefix) :].strip()
                    break
            self._finish_close(wx.ID_OK)
            if self.on_open_voice_hub:
                self.on_open_voice_hub("DESIGN", prompt_part)
            return

        if (
            norm_cmd.startswith("comunidade")
            or norm_cmd.startswith("biblioteca publica")
            or norm_cmd.startswith("vozes comunidade")
        ):
            q_part = raw_val.lstrip("/")
            for prefix in ("comunidade", "biblioteca publica", "biblioteca pública", "vozes comunidade"):
                if q_part.lower().startswith(prefix):
                    q_part = q_part[len(prefix) :].strip()
                    break
            self._finish_close(wx.ID_OK)
            if self.on_open_voice_hub:
                self.on_open_voice_hub("COMMUNITY", q_part)
            return

        if norm_cmd.startswith("buscar vozes") or norm_cmd.startswith("vozes"):
            q_part = raw_val.lstrip("/")
            for prefix in ("buscar vozes", "vozes"):
                if q_part.lower().startswith(prefix):
                    q_part = q_part[len(prefix) :].strip()
                    break
            tab = "COMMUNITY" if "comunidade" in q_part.lower() else "MY_VOICES"
            clean_q = q_part.replace("comunidade", "").replace("Comunidade", "").strip()
            self._finish_close(wx.ID_OK)
            if self.on_open_voice_hub:
                self.on_open_voice_hub(tab, clean_q)
            return

        norm_cmd = " ".join(normalize_nfkd(raw_val.lstrip("/")).split())
        if norm_cmd.startswith(("manual", "guia", "como fazer")):
            q_part = norm_cmd
            for prefix in ("como fazer", "manual", "guia"):
                if q_part == prefix or q_part.startswith(prefix + " "):
                    q_part = q_part[len(prefix):].strip()
                    break
            self._finish_close(wx.ID_OK)
            parent = self.GetParent() if hasattr(self.GetParent(), "open_user_manual_dialog") else self.GetTopLevelParent()
            if hasattr(parent, "open_user_manual_dialog"):
                wx.CallAfter(parent.open_user_manual_dialog, q_part)
            return

        if norm_cmd.startswith("exportar"):
            self._finish_close(wx.ID_OK)
            parent = self.GetParent() if hasattr(self.GetParent(), "open_export_dialog") else self.GetTopLevelParent()
            if hasattr(parent, "open_export_dialog"):
                wx.CallAfter(parent.open_export_dialog)
            return

        if norm_cmd.startswith(("parar musica", "parar ambiente", "ponto de saida")):
            self._finish_close(wx.ID_OK)
            parent = self.GetParent() if hasattr(self.GetParent(), "script_panel") else self.GetTopLevelParent()
            if hasattr(parent, "script_panel"):
                wx.CallAfter(parent.script_panel.set_exit_anchor_point_at_cursor)
            return

        if norm_cmd.startswith("gerar sfx") or norm_cmd.startswith("gerar efeito"):
            prompt_part = raw_val.lstrip("/")
            for prefix in ("gerar sfx", "gerar efeito"):
                if prompt_part.lower().startswith(prefix):
                    prompt_part = prompt_part[len(prefix) :].strip()
                    break
            self._finish_close(wx.ID_OK)
            parent = self.GetParent()
            def _open_gen_dialog() -> None:
                from ui_wx.dialogs.generate_sfx_dialog import GenerateSfxDialog
                dlg = GenerateSfxDialog(
                    parent=parent,
                    controller=self.controller,
                    initial_prompt=prompt_part,
                    origin_element_id=self.origin_element_id,
                    origin_control=self.origin_control,
                )
                dlg.ShowModal()
                dlg.Destroy()
            wx.CallAfter(_open_gen_dialog)
            return

        self._finish_close(wx.ID_OK)
        self.controller.execute_natural_command(raw_val)

    def _cancel(self) -> None:
        self._finish_close(wx.ID_CANCEL)
        self.controller.announce("Paleta de comandos fechada.")
