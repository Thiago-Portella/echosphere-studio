# Role: controller
"""Executor de roteamento e despacho de comandos da Paleta Natural (`/`)."""

from __future__ import annotations

from typing import Any
import wx

from ui_wx.focus_guard import is_window_alive
from ui_wx.voice_profile import normalize_nfkd


def _call_after_if_alive(parent: Any, action: Any) -> None:
    """Agenda ação via wx.CallAfter somente se a janela pai ainda estiver viva."""
    def _guarded() -> None:
        if is_window_alive(parent):
            action()
    wx.CallAfter(_guarded)


def execute_palette_command(dialog: Any, raw_val: str) -> None:
    """Executa comando digitado/selecionado na Paleta fechando antes do despacho."""
    dialog.executed_command = raw_val
    norm_cmd = normalize_nfkd(raw_val.lstrip("/"))

    if norm_cmd.startswith("criar voz") or norm_cmd.startswith("voice design"):
        prompt_part = raw_val.lstrip("/")
        for prefix in ("criar voz", "voice design"):
            if prompt_part.lower().startswith(prefix):
                prompt_part = prompt_part[len(prefix):].strip()
                break
        dialog._finish_close(wx.ID_OK)
        if dialog.on_open_voice_hub:
            dialog.on_open_voice_hub("DESIGN", prompt_part)
        return

    if (
        norm_cmd.startswith("comunidade")
        or norm_cmd.startswith("biblioteca publica")
        or norm_cmd.startswith("vozes comunidade")
    ):
        q_part = raw_val.lstrip("/")
        for prefix in ("comunidade", "biblioteca publica", "biblioteca pública", "vozes comunidade"):
            if q_part.lower().startswith(prefix):
                q_part = q_part[len(prefix):].strip()
                break
        dialog._finish_close(wx.ID_OK)
        if dialog.on_open_voice_hub:
            dialog.on_open_voice_hub("COMMUNITY", q_part)
        return

    if norm_cmd.startswith("buscar vozes") or norm_cmd.startswith("vozes"):
        q_part = raw_val.lstrip("/")
        for prefix in ("buscar vozes", "vozes"):
            if q_part.lower().startswith(prefix):
                q_part = q_part[len(prefix):].strip()
                break
        tab = "COMMUNITY" if "comunidade" in q_part.lower() else "MY_VOICES"
        clean_q = q_part.replace("comunidade", "").replace("Comunidade", "").strip()
        dialog._finish_close(wx.ID_OK)
        if dialog.on_open_voice_hub:
            dialog.on_open_voice_hub(tab, clean_q)
        return

    norm_cmd = " ".join(normalize_nfkd(raw_val.lstrip("/")).split())
    if norm_cmd.startswith(("manual", "guia", "como fazer")):
        q_part = norm_cmd
        for prefix in ("como fazer", "manual", "guia"):
            if q_part == prefix or q_part.startswith(prefix + " "):
                q_part = q_part[len(prefix):].strip()
                break
        dialog._finish_close(wx.ID_OK)
        parent = dialog.GetParent() if hasattr(dialog.GetParent(), "open_user_manual_dialog") else dialog.GetTopLevelParent()
        if hasattr(parent, "open_user_manual_dialog"):
            _call_after_if_alive(parent, lambda p=parent, q=q_part: p.open_user_manual_dialog(q))
        return

    if norm_cmd.startswith("exportar"):
        dialog._finish_close(wx.ID_OK)
        parent = dialog.GetParent() if hasattr(dialog.GetParent(), "open_export_dialog") else dialog.GetTopLevelParent()
        if hasattr(parent, "open_export_dialog"):
            _call_after_if_alive(parent, lambda p=parent: p.open_export_dialog())
        return

    if norm_cmd.startswith(("parar musica", "parar ambiente", "ponto de saida")):
        dialog._finish_close(wx.ID_OK)
        parent = dialog.GetParent() if hasattr(dialog.GetParent(), "script_panel") else dialog.GetTopLevelParent()
        if hasattr(parent, "script_panel"):
            _call_after_if_alive(parent, lambda p=parent: p.script_panel.set_exit_anchor_point_at_cursor())
        return

    if norm_cmd.startswith("gerar sfx") or norm_cmd.startswith("gerar efeito"):
        prompt_part = raw_val.lstrip("/")
        for prefix in ("gerar sfx", "gerar efeito"):
            if prompt_part.lower().startswith(prefix):
                prompt_part = prompt_part[len(prefix):].strip()
                break
        parent = dialog.GetParent()
        controller = dialog.controller
        origin_element_id = dialog.origin_element_id
        origin_control = dialog.origin_control
        dialog._finish_close(wx.ID_OK)

        def _open_gen_dialog() -> None:
            if parent is not None and not is_window_alive(parent):
                return
            from ui_wx.dialogs.generate_sfx_dialog import GenerateSfxDialog
            dlg = GenerateSfxDialog(
                parent=parent,
                controller=controller,
                initial_prompt=prompt_part,
                origin_element_id=origin_element_id,
                origin_control=origin_control,
            )
            dlg.ShowModal()
            dlg.Destroy()

        wx.CallAfter(_open_gen_dialog)
        return

    dialog._finish_close(wx.ID_OK)
    dialog.controller.execute_natural_command(raw_val)
