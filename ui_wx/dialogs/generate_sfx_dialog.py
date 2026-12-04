# Role: controller
"""Diálogo de Geração de Efeitos Sonoros por IA via ElevenLabs Sound Effects."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Tuple
import wx

from ui_wx.focus_guard import bind_dialog_safe_close, is_auto_repeat, is_window_alive, schedule_safe_focus

if TYPE_CHECKING:
    from ui_wx.controller import StudioController


DURATION_OPTIONS: List[Tuple[str, Optional[float]]] = [
    ("Automática (calculada pela ElevenLabs)", None),
    ("0.5 segundos (Micro Foley / Impacto)", 0.5),
    ("1.0 segundo (Curto)", 1.0),
    ("2.0 segundos", 2.0),
    ("3.0 segundos", 3.0),
    ("5.0 segundos (Médio)", 5.0),
    ("8.0 segundos", 8.0),
    ("10.0 segundos", 10.0),
    ("15.0 segundos (Ambiência)", 15.0),
    ("22.0 segundos (Máximo ElevenLabs)", 22.0),
]

LAYER_OPTIONS: List[Tuple[str, str]] = [
    ("Efeito Sonoro (SFX)", "SFX"),
    ("Ambiência Contínua (Loop)", "AMBIENCE"),
    ("Música de Fundo", "MUSIC"),
]


class GenerateSfxDialog(wx.Dialog):
    """Diálogo nativo wxPython para síntese de efeitos sonoros com IA (ElevenLabs)."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        initial_prompt: str = "",
        anchor_at_cursor: bool = False,
        origin_element_id: str = "sfx-librarian-search",
        origin_control: Optional[wx.Window] = None,
        on_success: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_generated: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        super().__init__(
            parent,
            title="Gerar Efeito Sonoro por IA (ElevenLabs)",
            size=(640, 480),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.controller = controller
        self.origin_element_id = origin_element_id
        self.origin_control = origin_control
        self.on_success = on_success or on_generated
        self.is_generating = False
        self.anchored_event: Optional[Dict[str, Any]] = None
        self.generated_event: Optional[Dict[str, Any]] = None
        self._build_ui(initial_prompt=initial_prompt, anchor_at_cursor=anchor_at_cursor)
        self.CentreOnParent()
        self._restore_origin_focus = bind_dialog_safe_close(
            self, origin_control=self.origin_control, origin_element_id=self.origin_element_id, controller=self.controller,
        )
        self.Bind(wx.EVT_CLOSE, self._on_window_close)
        self.controller.record_telemetry("FOCUS_CHANGE", "GenerateSfxDialog aberto", active_element_id="generate-sfx-prompt")
        self.controller.announce(
            "Geração de Efeito Sonoro por IA aberta. Descreva o som desejado (Enter quebra linha) e pressione Ctrl+Enter para gerar.",
            assertive=False,
        )
        schedule_safe_focus(self.txt_prompt)

    def _on_window_close(self, event: wx.CloseEvent) -> None:
        if self.is_generating:
            if event.CanVeto():
                event.Veto()
            self.controller.announce("Geração de efeito sonoro em andamento, aguarde.", assertive=True)
            return
        event.Skip()

    def _focus_prompt(self) -> None:
        schedule_safe_focus(self.txt_prompt, delay_ms=0)

    def _build_ui(self, initial_prompt: str, anchor_at_cursor: bool) -> None:
        root_sizer = wx.BoxSizer(wx.VERTICAL)
        lbl_prompt = wx.StaticText(self, label="&Descrição do Efeito Sonoro (em Português ou Inglês):")
        root_sizer.Add(lbl_prompt, 0, wx.ALL | wx.EXPAND, 8)
        self.txt_prompt = wx.TextCtrl(self, value=initial_prompt, style=wx.TE_MULTILINE, size=(-1, 100))
        self.txt_prompt.SetName("Prompt Descritivo do Efeito Sonoro")
        root_sizer.Add(self.txt_prompt, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        form_sizer = wx.FlexGridSizer(rows=3, cols=2, vgap=10, hgap=12)
        form_sizer.AddGrowableCol(1, 1)
        lbl_dur = wx.StaticText(self, label="&Duração Estimada:")
        self.choice_duration = wx.Choice(self, choices=[label for label, _ in DURATION_OPTIONS])
        self.choice_duration.SetName("Duração Estimada do Efeito"); self.choice_duration.SetSelection(0)
        form_sizer.Add(lbl_dur, 0, wx.ALIGN_CENTER_VERTICAL); form_sizer.Add(self.choice_duration, 1, wx.EXPAND)
        lbl_layer = wx.StaticText(self, label="&Camada Destino:")
        self.choice_layer = wx.Choice(self, choices=[label for label, _ in LAYER_OPTIONS])
        self.choice_layer.SetName("Camada Destino do Efeito"); self.choice_layer.SetSelection(0)
        form_sizer.Add(lbl_layer, 0, wx.ALIGN_CENTER_VERTICAL); form_sizer.Add(self.choice_layer, 1, wx.EXPAND)
        root_sizer.Add(form_sizer, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        opts_sizer = wx.BoxSizer(wx.VERTICAL)
        self.chk_loop = wx.CheckBox(self, label="Gerar como &Loop Contínuo (Seamless Loop para Ambiências)")
        self.chk_loop.SetName("Opção de Loop Contínuo")

        self.chk_anchor = wx.CheckBox(self, label="&Ancorar imediatamente na palavra selecionada do Roteiro Vivo")
        self.chk_anchor.SetName("Ancorar na Palavra Selecionada")
        self.chk_anchor.SetValue(anchor_at_cursor or bool(self.controller.project.selected_word_id))

        opts_sizer.Add(self.chk_loop, 0, wx.BOTTOM, 6)
        opts_sizer.Add(self.chk_anchor, 0)
        root_sizer.Add(opts_sizer, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 12)

        btn_sizer = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_cancel = wx.Button(self, wx.ID_CANCEL, label="&Cancelar (Escape)")
        self.btn_generate = wx.Button(self, wx.ID_OK, label="&Gerar Efeito Agora (Ctrl+Enter)")
        self.btn_generate.SetDefault()

        btn_sizer.AddStretchSpacer(1)
        btn_sizer.Add(self.btn_cancel, 0, wx.RIGHT, 8)
        btn_sizer.Add(self.btn_generate, 0)
        root_sizer.Add(btn_sizer, 0, wx.EXPAND | wx.ALL, 12)
        self.SetSizer(root_sizer)
        self.btn_generate.Bind(wx.EVT_BUTTON, self._on_generate_click)
        self.btn_cancel.Bind(wx.EVT_BUTTON, self._on_cancel_click)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)

    def get_generate_payload(self) -> Dict[str, Any]:
        prompt = self.txt_prompt.GetValue().strip()
        dur_idx = max(0, min(len(DURATION_OPTIONS) - 1, self.choice_duration.GetSelection()))
        layer_idx = max(0, min(len(LAYER_OPTIONS) - 1, self.choice_layer.GetSelection()))

        return {
            "prompt": prompt,
            "duration_seconds": DURATION_OPTIONS[dur_idx][1],
            "loop": self.chk_loop.IsChecked(),
            "layer": LAYER_OPTIONS[layer_idx][1],
            "anchor_at_cursor": self.chk_anchor.IsChecked(),
            "active_panel": self.controller.active_panel,
        }

    def get_request_payload(self) -> Dict[str, Any]:
        return self.get_generate_payload()

    def _on_generate_click(self, _event: wx.CommandEvent) -> None:
        if self.is_generating:
            return
        payload = self.get_generate_payload()
        if not payload["prompt"]:
            self.controller.announce("Por favor, digite uma descrição para o efeito sonoro.")
            schedule_safe_focus(self.txt_prompt, delay_ms=0)
            return

        self.is_generating = True
        self.btn_generate.Enable(False)
        self.btn_cancel.Enable(False)
        self.controller.announce(
            f"Gerando efeito sonoro com IA na ElevenLabs: '{payload['prompt']}'... Aguarde.",
            assertive=True,
        )

        is_sync = bool(getattr(self.controller, "run_generation_sync", False))

        def _say(msg: str) -> None:
            if is_sync:
                self.controller.announce(msg, assertive=True)
            else:
                def _say_safe() -> None:
                    if is_window_alive(self):
                        self.controller.announce(msg, assertive=True)
                wx.CallAfter(_say_safe)

        def _invoke_success(res: Dict[str, Any]) -> None:
            if is_window_alive(self) and self.on_success:
                self.on_success(res)

        def _do_generate() -> None:
            succeeded = False
            try:
                res = self.controller.generate_sfx(payload)
                if res.get("ok"):
                    succeeded = True
                    ev = res.get("anchored_event") or res.get("event")
                    self.anchored_event = ev
                    self.generated_event = ev
                    msg = res.get("spoken") or f"Efeito sonoro gerado com sucesso: '{payload['prompt']}'."
                    _say(msg)
                    if self.on_success:
                        _invoke_success(res) if is_sync else wx.CallAfter(_invoke_success, res)
                else:
                    _say(res.get("spoken") or "Falha ao gerar efeito sonoro na ElevenLabs.")
            except Exception as ex:
                _say(f"Erro na geração de SFX: {ex}")
            finally:
                done_cb = self._finish_and_close if succeeded else self._recover_after_failure
                done_cb() if is_sync else wx.CallAfter(done_cb)

        if is_sync:
            _do_generate()
        else:
            threading.Thread(target=_do_generate, daemon=True).start()

    def _recover_after_failure(self) -> None:
        self.is_generating = False
        if not is_window_alive(self):
            return
        self.btn_generate.Enable(True)
        self.btn_cancel.Enable(True)
        schedule_safe_focus(self.txt_prompt, delay_ms=0)

    def _finish_and_close(self) -> None:
        self.is_generating = False
        if not is_window_alive(self):
            return
        self.EndModal(wx.ID_OK) if self.IsModal() else self.Close()
        self._restore_origin_focus()

    def _on_cancel_click(self, _event: wx.CommandEvent) -> None:
        if self.is_generating:
            self.controller.announce("Geração de efeito sonoro em andamento, aguarde.", assertive=True)
            return
        self.controller.announce("Geração de efeito sonoro cancelada.")
        self.EndModal(wx.ID_CANCEL) if self.IsModal() else self.Close()
        self._restore_origin_focus()

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code, is_rep = event.GetKeyCode(), is_auto_repeat(event)
        if code == wx.WXK_ESCAPE:
            if not is_rep:
                self._on_cancel_click(event)
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            focused = wx.Window.FindFocus()
            if isinstance(focused, wx.Choice) or (isinstance(focused, wx.Button) and focused is not getattr(self, "btn_generate", None)):
                event.Skip()
                return
            if event.ControlDown() and not is_rep:
                self._on_generate_click(event)
                return
        event.Skip()
