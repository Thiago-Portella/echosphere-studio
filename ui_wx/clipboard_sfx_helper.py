# Role: adapter
"""Adaptador de Área de Transferência Inteligente e Ponto de Saída Multi-Fundo em wxPython."""

from __future__ import annotations

import logging
from typing import Any, List, Optional
import wx

_LOGGER = logging.getLogger(__name__)

import backend.main as bm
from backend.models.project import StemLayer
from backend.services.sfx_clipboard_service import CLIPBOARD_SFX_PREFIX, extract_audio_paths_from_text
from ui_wx.dialogs.add_sfx_file_dialog import AddSfxFileDialog
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog, CycleDropdownItem
from ui_wx.script_text import strip_audio_tags

_INTERNAL_CLIPBOARD_FALLBACK: Optional[str] = None
_FORCE_FALLBACK_IN_TEST: bool = False


def set_clipboard_fallback_for_test(text: Optional[str]) -> None:
    """Define ou limpa o buffer de contingência usado quando a área de transferência do SO falha."""
    global _INTERNAL_CLIPBOARD_FALLBACK, _FORCE_FALLBACK_IN_TEST
    _INTERNAL_CLIPBOARD_FALLBACK = text
    _FORCE_FALLBACK_IN_TEST = text is not None


def write_clipboard_text(text: str) -> bool:
    """Grava texto UTF-8 na área de transferência do Windows com fallback em memória."""
    global _INTERNAL_CLIPBOARD_FALLBACK
    _INTERNAL_CLIPBOARD_FALLBACK = text
    if _FORCE_FALLBACK_IN_TEST:
        return True
    try:
        if wx.TheClipboard.Open():
            try:
                wx.TheClipboard.SetData(wx.TextDataObject(text))
                wx.TheClipboard.Flush()
                return True
            finally:
                wx.TheClipboard.Close()
    except Exception as exc:
        _LOGGER.debug("Falha ao gravar texto na área de transferência do SO: %s", exc)
    return False


def read_clipboard_payload() -> tuple[List[str], str]:
    """Lê arquivos (CF_HDROP) e texto da área de transferência do sistema."""
    if _FORCE_FALLBACK_IN_TEST:
        return [], _INTERNAL_CLIPBOARD_FALLBACK or ""
    files: List[str] = []
    raw_text = ""
    try:
        if wx.TheClipboard.Open():
            try:
                if wx.TheClipboard.IsSupported(wx.DataFormat(wx.DF_FILENAME)):
                    fdo = wx.FileDataObject()
                    if wx.TheClipboard.GetData(fdo):
                        files = [str(p) for p in (fdo.GetFilenames() or []) if str(p).strip()]
                if wx.TheClipboard.IsSupported(wx.DataFormat(wx.DF_TEXT)) or wx.TheClipboard.IsSupported(wx.DataFormat(wx.DF_UNICODETEXT)):
                    tdo = wx.TextDataObject()
                    if wx.TheClipboard.GetData(tdo):
                        raw_text = tdo.GetText() or ""
            finally:
                wx.TheClipboard.Close()
    except Exception as exc:
        _LOGGER.debug("Falha ao ler payload da área de transferência do SO: %s", exc)
    if not raw_text and not files and _INTERNAL_CLIPBOARD_FALLBACK:
        raw_text = _INTERNAL_CLIPBOARD_FALLBACK
    return files, raw_text


def _paste_resolved_sfx(word_id: Optional[str], scene_id: str, files: List[str], raw_text: str) -> dict[str, Any]:
    is_clone = raw_text.strip().startswith(CLIPBOARD_SFX_PREFIX)
    audio_paths = files if files else extract_audio_paths_from_text(raw_text)
    if not is_clone and not audio_paths:
        return {"ok": False, "empty": True}
    req = bm.SfxPasteRequest(
        word_id=word_id, scene_id=scene_id, file_paths=audio_paths,
        clipboard_text=raw_text if is_clone else None, auto_preview=True, active_panel="SCRIPT",
    )
    return bm.paste_sfx_at_cursor(req)


def handle_script_copy_sfx(panel: Any) -> bool:
    """Ctrl+C no Roteiro Vivo: copia o efeito ancorado na palavra atual."""
    cur_line, cur_scene = panel.current_line, panel.current_scene
    if not cur_line or not cur_scene:
        return True
    cur_word = panel.current_word
    res = bm.copy_anchored_sfx_event(bm.SfxCopyRequest(word_id=cur_word.id if cur_word else None, scene_id=cur_scene.id, active_panel="SCRIPT"))
    if res.get("ok") and res.get("clipboard_payload"):
        write_clipboard_text(str(res["clipboard_payload"]))
    if res.get("spoken"):
        panel.controller.announce(res["spoken"])
    return True


def handle_script_copy_text(panel: Any) -> bool:
    """Ctrl+Shift+C no Roteiro Vivo: copia texto limpo da fala ou seleção atual para o Windows."""
    resolved = panel.resolve_selection(panel.selection)
    text_out = ""
    if resolved and resolved.get("kind") == "words":
        words = resolved.get("words")
        if words is not None:
            text_out = " ".join(str(getattr(w, "text", "")) for w in words).strip()
        elif resolved.get("text"):
            text_out = str(resolved["text"]).strip()
        elif resolved.get("line") is not None and "a" in resolved and "b" in resolved:
            sw = resolved["line"].words[int(resolved["a"]) : int(resolved["b"]) + 1]
            text_out = " ".join(str(getattr(w, "text", "")) for w in sw).strip()
    elif resolved and resolved.get("kind") == "lines":
        if resolved.get("lines") is not None:
            lines = list(resolved["lines"])
        else:
            wanted = set(resolved.get("line_ids") or [])
            flat = getattr(panel, "flat_lines", None) or []
            lines = [r["line"] for r in flat if r["line"].id in wanted] if wanted else []
            if wanted and not lines and callable(getattr(panel.controller, "get_all_scenes", None)):
                lines = [ln for sc in panel.controller.get_all_scenes() for ln in sc.lines if ln.id in wanted]
        text_out = "\n".join(c for c in (f"{ln.speaker}: {strip_audio_tags(ln.text or '')}".strip() for ln in lines) if c)
    elif panel.current_line:
        ln = panel.current_line
        text_out = f"{ln.speaker}: {strip_audio_tags(ln.text or '')}".strip()
    if not text_out:
        panel.controller.record_client_action("ANOMALY", "Nenhum texto de fala disponível nesta linha.", {})
        panel.controller.announce("Nenhum texto de fala disponível nesta linha.")
        return True
    write_clipboard_text(text_out)
    panel.controller.record_client_action("SCRIPT_TEXT_COPIED", f"Texto copiado ({len(text_out)} chars)", {"chars": len(text_out)})
    panel.controller.announce(f"Texto da fala copiado ({len(text_out)} caracteres).")
    return True


def handle_script_paste(
    panel: Any, open_dialog: bool = False,
    files_override: Optional[List[str]] = None, text_override: Optional[str] = None,
) -> bool:
    """Ctrl+V (ou Ctrl+Shift+V) contextual no Roteiro Vivo."""
    cur_line, cur_scene = panel.current_line, panel.current_scene
    if not cur_line or not cur_scene:
        return True
    cur_word = panel.current_word
    files, raw_text = read_clipboard_payload()
    if files_override is not None:
        files = list(files_override)
    if text_override is not None:
        raw_text = text_override
    audio_paths = files if files else extract_audio_paths_from_text(raw_text)
    is_clone = raw_text.strip().startswith(CLIPBOARD_SFX_PREFIX)

    if open_dialog or (audio_paths and not is_clone):
        dlg = AddSfxFileDialog(
            parent=panel.GetTopLevelParent(), controller=panel.controller,
            word_id=cur_word.id if cur_word else None, origin_control=panel.list_ctrl,
            initial_file_path=audio_paths[0] if audio_paths else None, origin_element_id="script-timeline-focus-zone",
        )
        try:
            if dlg.ShowModal() == wx.ID_OK and dlg.anchored_event:
                panel.sync_from_project()
        finally:
            dlg.Destroy()
        return True

    res = _paste_resolved_sfx(cur_word.id if cur_word else None, cur_scene.id, files, raw_text)
    if not res.get("empty"):
        if res.get("spoken"):
            panel.controller.announce(res["spoken"])
        panel.sync_from_project()
        return True
    if raw_text.strip():
        panel.open_insert_lines_dialog("after", initial_text=raw_text.strip())
        return True
    panel.controller.record_client_action("ANOMALY", "Área de transferência vazia ao colar no Roteiro.", {})
    panel.controller.announce("Área de transferência vazia. Copie um efeito com Ctrl+C, um arquivo WAV/MP3 no Explorer ou falas.")
    return True


def handle_scene_events_copy(dialog: Any) -> bool:
    """Ctrl+C dentro do Gerenciador de Efeitos da Cena."""
    ev = dialog.current_event
    if not ev:
        dialog.ctrl.announce("Nenhum efeito selecionado para copiar.", assertive=True)
        return True
    res = bm.copy_anchored_sfx_event(bm.SfxCopyRequest(event_id=ev.id, active_panel="SCRIPT"))
    if res.get("ok") and res.get("clipboard_payload"):
        write_clipboard_text(str(res["clipboard_payload"]))
    if res.get("spoken"):
        dialog.ctrl.announce(res["spoken"], assertive=True)
    return True


def handle_scene_events_paste(
    dialog: Any,
    files_override: Optional[List[str]] = None,
    text_override: Optional[str] = None,
) -> bool:
    """Ctrl+V dentro do Gerenciador de Efeitos da Cena."""
    files, raw_text = read_clipboard_payload()
    if files_override is not None:
        files = list(files_override)
    if text_override is not None:
        raw_text = text_override
    ev_cur = dialog.current_event
    wid = (ev_cur.anchor_word_id if ev_cur else None) or bm.state.project.selected_word_id
    res = _paste_resolved_sfx(wid, dialog.scene_id, files, raw_text)
    if res.get("empty"):
        dialog.ctrl.record_telemetry("ANOMALY", "Nenhum efeito ou áudio válido ao colar no Gerenciador.", active_element_id="scene-events-manager-list")
        dialog.ctrl.announce("Nenhum efeito copiado ou arquivo de áudio válido para colar nesta cena.", assertive=True)
        return True
    if res.get("ok") and res.get("event"):
        dialog.refresh_events(preserve_event_id=res["event"]["id"])
    if res.get("spoken"):
        dialog.ctrl.announce(res["spoken"], assertive=True)
    return True


def handle_alt_e_exit_point(panel: Any) -> None:
    """Alt+E: marca/limpa término de fundo na palavra atual (abre seletor se houver 2+ fundos)."""
    cur_scene, cur_word = panel.current_scene, panel.current_word
    if not cur_scene or not cur_word:
        return
    bg = [e for e in (cur_scene.scene_events or []) if e.layer in (StemLayer.AMBIENCE, StemLayer.MUSIC) and not e.muted]
    candidates = bg or list(cur_scene.scene_events or [])
    if not candidates:
        panel.controller.record_client_action("ANOMALY", "Alt+E sem fundo ou efeito ativo na cena.", {})
        panel.controller.announce("Nenhum fundo musical, ambiência ou efeito na cena para encerrar nesta palavra.")
        return

    def _apply(ev: Any) -> None:
        clr = getattr(ev, "end_anchor_word_id", None) == cur_word.id
        res = bm.update_anchored_sfx_event(bm.SfxEventUpdateRequest(event_id=ev.id, end_anchor_word_id=None if clr else cur_word.id, clear_end_anchor=clr, auto_preview=False, active_panel="SCRIPT"))
        panel._refresh_ui()
        if clr:
            panel.controller.announce(f"Ponto de saída removido de '{ev.name}'. O áudio volta ao tamanho padrão.")
        elif res.get("ok"):
            panel.controller.announce(f"Ponto de saída de '{ev.name}' ancorado na palavra '{cur_word.text}'.")

    if len(candidates) == 1:
        _apply(candidates[0])
        return
    items = [CycleDropdownItem(id=str(i), label=f"{ev.name} ({ev.layer.value})", description="Estado: " + ("já encerra aqui" if ev.end_anchor_word_id == cur_word.id else ("possui término" if ev.end_anchor_word_id else "contínuo na cena"))) for i, ev in enumerate(candidates)]
    dlg = CycleDropdownDialog(panel, controller=panel.controller, title=f"Escolher Fundo/Efeito para Terminar em '{cur_word.text}'", items=items, initial_selected_idx=0, origin_element_id="script-timeline-focus-zone", origin_control=panel.list_ctrl)
    try:
        if dlg.ShowModal() == wx.ID_OK and dlg.selected_item:
            _apply(candidates[int(dlg.selected_item.id)])
    finally:
        dlg.Destroy()
