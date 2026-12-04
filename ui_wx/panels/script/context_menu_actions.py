# Role: controller
"""Menu de contexto nativo (AppsKey / Shift+F10) do Roteiro Vivo."""

from __future__ import annotations

from typing import Any
import wx

from ui_wx.clipboard_sfx_helper import (
    handle_script_copy_sfx,
    handle_script_copy_text,
    handle_script_paste,
)


def show_script_context_menu(panel: Any, _event: wx.ContextMenuEvent) -> None:
    cur_line = panel.current_line
    cur_word = panel.current_word
    if not cur_line:
        return
    menu = wx.Menu()
    m_play = menu.Append(wx.ID_ANY, f"Reproduzir Fala de {cur_line.speaker}\tEspaço")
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
    m_vst_ln = menu.Append(wx.ID_ANY, "Abrir Rack de Plugins VST desta Fala (inclui Pintura Acústica)\tS")
    m_vst_spk = menu.Append(wx.ID_ANY, f"Abrir Rack de Plugins VST do Personagem {cur_line.speaker}\tShift+S")
    menu.AppendSeparator()
    m_sfx = menu.Append(wx.ID_ANY, f'Ancorar Efeito Sonoro na Palavra "{cur_word.text if cur_word else ""}"\tE')
    m_copy_sfx = menu.Append(wx.ID_ANY, "Copiar Efeito Ancorado na Palavra\tCtrl+C")
    m_paste_sfx = menu.Append(wx.ID_ANY, "Colar Efeito / Áudio / Fala Aqui\tCtrl+V")
    m_copy_txt = menu.Append(wx.ID_ANY, "Copiar Texto Limpo da Fala\tCtrl+Shift+C")
    m_exit_pt = menu.Append(wx.ID_ANY, "Definir Ponto de Saída de Música/Ambiência no Cursor\tAlt+E")
    m_sfx_rem = menu.Append(wx.ID_ANY, f'Remover Efeito Sonoro Ancorado da Palavra "{cur_word.text if cur_word else ""}"\tShift+Delete')
    m_auto = menu.Append(wx.ID_ANY, "Automação Elástica Ancorada na Palavra...\tW")
    m_hyg = menu.Append(wx.ID_ANY, "Higiene Vocal da Fala (Ciclar / Lista)...\tCtrl+D")
    m_meta = menu.Append(wx.ID_ANY, "Ficha Técnica e Capítulos da Obra...\tAlt+M")
    m_scene_mgr = menu.Append(wx.ID_ANY, "Gerenciador Estrutural de Cenas (Criar, Dividir, Fundir)...\tAlt+C")
    menu.AppendSeparator()
    m_details = menu.Append(wx.ID_ANY, "Ouvir Detalhes Completos da Fala\tH")
    m_comment = menu.Append(wx.ID_ANY, "Ouvir Apenas o Comentário da Fala\tShift+H")
    m_cut_w = menu.Append(wx.ID_ANY, "Cortar Palavra / Seleção com Ripple\tDelete")
    m_merge_ln = menu.Append(wx.ID_ANY, "Unir Fala Atual com a Próxima\tCtrl+M")
    m_del_ln = menu.Append(wx.ID_ANY, "Apagar Fala Inteira com Ripple\tCtrl+Backspace")

    panel.Bind(wx.EVT_MENU, lambda _e: panel.controller.start_playback(cursor_ms=cur_word.start_ms if cur_word else cur_line.start_ms, mode="LINE_ONLY", line_id=cur_line.id, word_id=cur_word.id if cur_word else None), m_play)
    panel.Bind(wx.EVT_MENU, lambda _e: panel.trigger_generation(force_new=False), m_gen)
    panel.Bind(wx.EVT_MENU, lambda _e: panel.trigger_generation(force_new=True), m_retake)
    panel.Bind(wx.EVT_MENU, lambda _e: panel.open_unified_search_dialog(), m_search)
    panel.Bind(wx.EVT_MENU, lambda _e: panel.open_jump_direct_dialog(), m_jump)
    panel.Bind(wx.EVT_MENU, lambda _e: panel.open_line_edit_dialog(), m_edit_txt)
    panel.Bind(wx.EVT_MENU, lambda _e: panel.open_speaker_edit_dialog(), m_edit_spk)
    panel.Bind(wx.EVT_MENU, lambda _e: panel.open_insert_lines_dialog("after"), m_ins_after)
    panel.Bind(wx.EVT_MENU, lambda _e: panel.open_insert_lines_dialog("before"), m_ins_before)
    panel.Bind(wx.EVT_MENU, lambda _e: panel.open_voice_catalog_dialog("MY_VOICES"), m_catalog)
    panel.Bind(wx.EVT_MENU, lambda _e: panel.open_voice_tracks_dialog(), m_tracks)
    panel.Bind(wx.EVT_MENU, lambda _e: panel.focus_vst_for_line(select_painter=True), m_vst_ln)
    panel.Bind(wx.EVT_MENU, lambda _e: panel.focus_vst_for_character(select_painter=True), m_vst_spk)
    panel.Bind(wx.EVT_MENU, lambda _e: panel._open_markers_dropdown(), m_sfx)
    panel.Bind(wx.EVT_MENU, lambda _e: handle_script_copy_sfx(panel), m_copy_sfx)
    panel.Bind(wx.EVT_MENU, lambda _e: handle_script_paste(panel, open_dialog=False), m_paste_sfx)
    panel.Bind(wx.EVT_MENU, lambda _e: handle_script_copy_text(panel), m_copy_txt)
    panel.Bind(wx.EVT_MENU, lambda _e: panel.set_exit_anchor_point_at_cursor(), m_exit_pt)
    panel.Bind(wx.EVT_MENU, lambda _e: panel.remove_anchored_sfx_at_cursor(), m_sfx_rem)
    panel.Bind(wx.EVT_MENU, lambda _e: panel.open_automation_keyframe_dialog(), m_auto)
    panel.Bind(wx.EVT_MENU, lambda _e: panel._open_hygiene_dropdown(), m_hyg)
    panel.Bind(wx.EVT_MENU, lambda _e: panel.open_publication_metadata_dialog(), m_meta)
    panel.Bind(wx.EVT_MENU, lambda _e: panel.open_scene_manager_dialog(), m_scene_mgr)
    panel.Bind(wx.EVT_MENU, lambda _e: panel.controller.announce(panel.line_details(cur_line, panel.line_idx, len(panel.current_scene.lines if panel.current_scene else []), panel.current_scene)), m_details)
    panel.Bind(wx.EVT_MENU, lambda _e: panel.announce_line_comment(), m_comment)
    panel.Bind(wx.EVT_MENU, lambda _e: panel.handle_key_event(wx.WXK_DELETE), m_cut_w)
    panel.Bind(wx.EVT_MENU, lambda _e: panel.merge_current_or_selected_lines(), m_merge_ln)
    panel.Bind(wx.EVT_MENU, lambda _e: panel.delete_lines_with_ripple([cur_line.id]), m_del_ln)

    panel.PopupMenu(menu)
    menu.Destroy()
