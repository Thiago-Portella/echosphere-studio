# Role: controller
"""Construção da barra de menus nativa Win32 do Echosphere Studio."""

from __future__ import annotations

from typing import TYPE_CHECKING
import wx

from backend.version import APP_VERSION

if TYPE_CHECKING:
    from ui_wx.main_frame import EchosphereMainFrame


def build_main_menubar(frame: EchosphereMainFrame) -> None:
    menubar = wx.MenuBar()

    menu_file = wx.Menu()
    id_new = menu_file.Append(wx.ID_NEW, "&Novo Projeto em Branco...\tCtrl+N")
    id_open = menu_file.Append(wx.ID_OPEN, "&Abrir Projeto (SQLite)...\tCtrl+O")
    id_save = menu_file.Append(wx.ID_SAVE, "&Salvar Projeto\tCtrl+S")
    id_export_audio = menu_file.Append(wx.ID_ANY, "&Exportar e Masterizar Áudio Final...\tCtrl+E")
    id_pub_meta = menu_file.Append(wx.ID_ANY, "&Ficha Técnica e Metadados de Publicação... (Alt+M)")
    id_export_json = menu_file.Append(wx.ID_ANY, "Exportar &Backup de Projeto (.echo.json)...")
    id_import_json = menu_file.Append(wx.ID_ANY, "I&mportar Backup de Projeto (.echo.json)...")
    id_exp_pack = menu_file.Append(wx.ID_ANY, "Exportar Pacote Portá&til (.echopack)...")
    id_imp_pack = menu_file.Append(wx.ID_ANY, "Importar Pacote &Portátil (.echopack)...")
    id_bible = menu_file.Append(wx.ID_ANY, "Importar Bíblia de E&lenco de Episódio...")
    menu_file.AppendSeparator()
    id_paste = menu_file.Append(wx.ID_ANY, "&Colar Roteiro Bruto (Múltiplas Cenas)... (N)")
    id_import_wav = menu_file.Append(wx.ID_ANY, "&Importar Áudio Externo (.wav/.mp3)... (I)")
    menu_file.AppendSeparator()
    id_exit = menu_file.Append(wx.ID_EXIT, "Sai&r\tAlt+F4")

    menu_edit = wx.Menu()
    id_undo = menu_edit.Append(wx.ID_UNDO, "&Desfazer\tCtrl+Z")
    id_undo_hist = menu_edit.Append(wx.ID_ANY, "&Histórico de Desfazer...\tCtrl+Shift+Z")
    id_redo = menu_edit.Append(wx.ID_REDO, "&Refazer\tCtrl+Y")
    menu_edit.AppendSeparator()
    id_palette = menu_edit.Append(wx.ID_ANY, "&Paleta de Comandos em Linguagem Natural... (/)")

    menu_script = wx.Menu()
    id_edit_line = menu_script.Append(wx.ID_ANY, "Editar &Texto da Fala Atual... (F)")
    id_edit_spk = menu_script.Append(wx.ID_ANY, "Trocar &Personagem da Fala Atual... (Shift+F)")
    id_read_comment = menu_script.Append(wx.ID_ANY, "&Ouvir Apenas o Comentário da Fala (Shift+H)")
    id_ins_after = menu_script.Append(wx.ID_ANY, "&Inserir Falas Abaixo... (Insert)")
    id_ins_before = menu_script.Append(wx.ID_ANY, "Inserir Falas &Acima... (Shift+Insert)")
    menu_script.AppendSeparator()
    id_gen_tts = menu_script.Append(wx.ID_ANY, "&Gerar Voz ElevenLabs (Fila em 2º Plano) (G)")
    id_new_take = menu_script.Append(wx.ID_ANY, "Gerar &Novo Take Inédito (Shift+G)")
    id_queue = menu_script.Append(wx.ID_ANY, "Consultar &Fila de Geração (U)")
    menu_script.AppendSeparator()
    id_scene_mgr = menu_script.Append(wx.ID_ANY, "Gerenciador Estrutural de &Cenas...\tAlt+C")
    id_scene_events = menu_script.Append(wx.ID_ANY, "Gerenciador de &Efeitos Sonoros da Cena... (E / Alt+2)")

    menu_voices = wx.Menu()
    id_my_voices = menu_voices.Append(wx.ID_ANY, "Catálogo: &Minhas Vozes ElevenLabs... (V)")
    id_comm_voices = menu_voices.Append(wx.ID_ANY, "Catálogo: &Biblioteca da Comunidade... (B)")
    id_voice_profile = menu_voices.Append(wx.ID_ANY, "&Construtor Guiado de Perfil Vocal... (Ctrl+P)")
    id_voice_tracks = menu_voices.Append(wx.ID_ANY, "&Gerenciador de Faixas de Voz da Fala (Coro/Camadas)... (Shift+L)")

    menu_panels = wx.Menu()
    id_p1 = menu_panels.Append(wx.ID_ANY, "&1. Roteiro Vivo & Direção de Diálogo\tAlt+1")
    id_p2 = menu_panels.Append(wx.ID_ANY, "&2. Gerenciador Unificado de Efeitos Sonoros (SFX)...\tAlt+2")
    id_p3 = menu_panels.Append(wx.ID_ANY, "&3. Mixer Inteligente de 4 Camadas\tAlt+3")
    id_p4 = menu_panels.Append(wx.ID_ANY, "&4. Host Acessível de Plugins VST3 (60 Plugins)\tAlt+4")
    id_p5 = menu_panels.Append(wx.ID_ANY, "&5. Configurações & Diagnóstico\tAlt+5")
    menu_panels.AppendSeparator()
    id_cycle_panel = menu_panels.Append(wx.ID_ANY, "Selecionar Painel em &Lista Pesquisável...\tCtrl+F6")

    menu_help = wx.Menu()
    id_manual = menu_help.Append(wx.ID_ANY, "&Manual Interativo e Guia 'Como Fazer'...\tShift+F1")
    id_help_ctx = menu_help.Append(wx.ID_HELP, "Ouvir &Atalhos do Painel Atual\tF1")
    id_mix_health = menu_help.Append(wx.ID_ANY, "Ouvir Resumo de Saúde da Mi&xagem (H)")
    id_preflight = menu_help.Append(wx.ID_ANY, "Validador Pré-&Voo do Projeto...\tF9")
    id_flag_bug = menu_help.Append(wx.ID_ANY, "Marcar &Bug na Caixa-Preta (Flight Recorder)\tF12")
    menu_help.AppendSeparator()
    id_about_ver = menu_help.Append(wx.ID_ABOUT, f"&Sobre / Versão do Echosphere Studio (v{APP_VERSION})")

    menubar.Append(menu_file, "&Arquivo")
    menubar.Append(menu_edit, "&Editar")
    menubar.Append(menu_script, "&Roteiro")
    menubar.Append(menu_voices, "&Vozes e Elenco")
    menubar.Append(menu_panels, "&Painéis")
    menubar.Append(menu_help, "Aj&uda e Diagnóstico")

    frame.SetMenuBar(menubar)

    from ui_wx.studio_pro_actions import (
        export_echopack_dialog,
        import_echopack_dialog,
        open_import_cast_bible_dialog,
        open_preflight_dialog,
        open_undo_history_dialog,
    )

    frame.Bind(wx.EVT_MENU, lambda e: frame.open_new_project_dialog(), id_new)
    frame.Bind(wx.EVT_MENU, lambda e: frame.open_project_dialog(), id_open)
    frame.Bind(wx.EVT_MENU, lambda e: frame.controller.save_project(), id_save)
    frame.Bind(wx.EVT_MENU, lambda e: frame.open_export_dialog(), id_export_audio)
    frame.Bind(wx.EVT_MENU, lambda e: frame.script_panel.open_publication_metadata_dialog(), id_pub_meta)
    frame.Bind(wx.EVT_MENU, lambda e: frame.export_project_backup_dialog(), id_export_json)
    frame.Bind(wx.EVT_MENU, lambda e: frame.import_project_backup_dialog(), id_import_json)
    frame.Bind(wx.EVT_MENU, lambda e: export_echopack_dialog(frame), id_exp_pack)
    frame.Bind(wx.EVT_MENU, lambda e: import_echopack_dialog(frame), id_imp_pack)
    frame.Bind(wx.EVT_MENU, lambda e: open_import_cast_bible_dialog(frame), id_bible)
    frame.Bind(wx.EVT_MENU, lambda e: open_undo_history_dialog(frame), id_undo_hist)
    frame.Bind(wx.EVT_MENU, lambda e: open_preflight_dialog(frame), id_preflight)
    frame.Bind(wx.EVT_MENU, lambda e: frame.script_panel.open_paste_script_dialog(), id_paste)
    frame.Bind(wx.EVT_MENU, lambda e: frame.open_import_audio_dialog(), id_import_wav)
    frame.Bind(wx.EVT_MENU, lambda e: frame.Close(), id_exit)

    frame.Bind(wx.EVT_MENU, lambda e: frame.controller.undo(), id_undo)
    frame.Bind(wx.EVT_MENU, lambda e: frame.controller.redo(), id_redo)
    frame.Bind(wx.EVT_MENU, lambda e: frame.open_command_palette(), id_palette)

    frame.Bind(wx.EVT_MENU, lambda e: frame.script_panel.open_line_edit_dialog(), id_edit_line)
    frame.Bind(wx.EVT_MENU, lambda e: frame.script_panel.open_speaker_edit_dialog(), id_edit_spk)
    frame.Bind(wx.EVT_MENU, lambda e: frame.script_panel.announce_line_comment(), id_read_comment)
    frame.Bind(wx.EVT_MENU, lambda e: frame.script_panel.open_insert_lines_dialog("after"), id_ins_after)
    frame.Bind(wx.EVT_MENU, lambda e: frame.script_panel.open_insert_lines_dialog("before"), id_ins_before)
    frame.Bind(wx.EVT_MENU, lambda e: frame.script_panel.trigger_generation(force_new=False), id_gen_tts)
    frame.Bind(wx.EVT_MENU, lambda e: frame.script_panel.trigger_generation(force_new=True), id_new_take)
    frame.Bind(wx.EVT_MENU, lambda e: frame.controller.announce_queue_status(), id_queue)
    frame.Bind(wx.EVT_MENU, lambda e: frame.open_scene_manager_dialog(), id_scene_mgr)
    frame.Bind(wx.EVT_MENU, lambda e: frame.script_panel._open_markers_dropdown(), id_scene_events)

    frame.Bind(wx.EVT_MENU, lambda e: frame.script_panel.open_voice_catalog_dialog("MY_VOICES"), id_my_voices)
    frame.Bind(wx.EVT_MENU, lambda e: frame.script_panel.open_voice_catalog_dialog("COMMUNITY"), id_comm_voices)
    frame.Bind(wx.EVT_MENU, lambda e: frame.open_voice_profile_builder(), id_voice_profile)
    frame.Bind(wx.EVT_MENU, lambda e: frame.script_panel.open_voice_tracks_dialog(), id_voice_tracks)

    frame.Bind(wx.EVT_MENU, lambda e: frame.switch_to_panel("SCRIPT"), id_p1)
    frame.Bind(wx.EVT_MENU, lambda e: frame._open_unified_sfx_manager(), id_p2)
    frame.Bind(wx.EVT_MENU, lambda e: frame.switch_to_panel("MIXER"), id_p3)
    frame.Bind(wx.EVT_MENU, lambda e: frame.switch_to_panel("VST_RACK"), id_p4)
    frame.Bind(wx.EVT_MENU, lambda e: frame.switch_to_panel("SETTINGS"), id_p5)
    frame.Bind(wx.EVT_MENU, lambda e: frame.open_panel_dropdown(), id_cycle_panel)

    frame.Bind(wx.EVT_MENU, lambda e: frame.open_user_manual_dialog(), id_manual)
    frame.Bind(wx.EVT_MENU, lambda e: frame.announce_context_help(), id_help_ctx)
    frame.Bind(wx.EVT_MENU, lambda e: frame.controller.request_mix_summary(), id_mix_health)
    frame.Bind(wx.EVT_MENU, lambda e: frame.controller.flag_user_bug("Acionado pelo menu"), id_flag_bug)
    frame.Bind(wx.EVT_MENU, lambda e: frame.announce_version_info(), id_about_ver)
