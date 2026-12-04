# Role: controller
"""Diálogos pesquisáveis (dropdowns) e entrada segura de chave ElevenLabs das Configurações."""

from __future__ import annotations

import sys
from typing import Any, List

import wx

import backend.main as bm
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog, CycleDropdownItem
from ui_wx.panels.settings.settings_catalog_policy import (
    AUTOSAVE_MODES,
    THEME_CYCLE,
    THEME_LABELS,
    build_audio_device_names,
)


def _facade_symbol(name: str, default: Any) -> Any:
    facade = sys.modules.get("ui_wx.panels.settings_panel")
    return getattr(facade, name, default) if facade is not None else default


def prompt_elevenlabs_api_key(panel: Any) -> None:
    """Abre o diálogo seguro para configurar a chave da API ElevenLabs."""
    wx_mod = _facade_symbol("wx", wx)
    bm_mod = _facade_symbol("bm", bm)
    dlg = wx_mod.PasswordEntryDialog(
        panel.GetTopLevelParent(),
        "Cole sua chave da ElevenLabs (xi-api-key). Deixe em branco para limpar:",
        "Configurar Chave ElevenLabs (ELEVENLABS_API_KEY)",
        "",
    )
    panel.controller.record_focus_change("elevenlabs-api-key-dialog", "SETTINGS")
    if dlg.ShowModal() == wx_mod.ID_OK:
        key_val = dlg.GetValue().strip()
        resp = bm_mod.update_elevenlabs_config(bm_mod.ElevenLabsConfigRequest(api_key=key_val, active_panel="SETTINGS"))
        panel.sync_from_project()
        panel.controller.announce(resp.get("spoken") or "Chave ElevenLabs atualizada.")
    dlg.Destroy()
    panel.focus_main_control(announce=False, deferred=True)


def show_settings_cycle_dropdown(
    panel: Any, title: str, dd_items: List[CycleDropdownItem], cur_idx: int, on_select: Any
) -> None:
    """Exibe diálogo pesquisável genérico para seleção de opção nas Configurações."""
    dd_cls = _facade_symbol("CycleDropdownDialog", CycleDropdownDialog)
    dlg = dd_cls(
        parent=panel.GetTopLevelParent(),
        controller=panel.controller,
        title=title,
        items=dd_items,
        initial_selected_idx=cur_idx,
        origin_element_id="settings-focus-zone",
        origin_control=panel.list_ctrl,
        on_select=on_select,
    )
    dlg.ShowModal()
    dlg.Destroy()


def open_dropdown_for_selected_setting(panel: Any) -> None:
    """Abre a lista pesquisável correspondente à linha selecionada nas Configurações."""
    items = panel._build_items_model()
    if not (0 <= panel.selected_idx < len(items)):
        return
    item_id = items[panel.selected_idx]["id"]
    bm_mod = _facade_symbol("bm", bm)

    if item_id in ("OUTPUT_DEVICE", "MONITOR_DEVICE"):
        is_mon = item_id == "MONITOR_DEVICE"
        dev_names = build_audio_device_names(panel.audio_devices)
        cur_idx = (panel.monitor_device_idx if is_mon else panel.main_device_idx) % len(dev_names)
        dd_items = [CycleDropdownItem(id=str(i), label=lbl, is_current=(i == cur_idx)) for i, lbl in enumerate(dev_names)]
        panel._show_cycle_dropdown(
            "Selecionar Dispositivo de Áudio",
            dd_items,
            cur_idx,
            lambda it: panel._apply_audio_device_selection(is_monitor=is_mon, idx=int(it.id)),
        )
        return

    if item_id == "ELEVEN_QUALITY":
        cur = panel.controller.project.settings.elevenlabs_quality_mode
        modes = [
            ("DRAFT_FLASH", "Modo Rascunho Eleven v4 Turbo (0.5x crédito)"),
            ("STUDIO_V3", "Modo Estúdio Dramático Eleven v4 (1x crédito)"),
        ]
        cur_idx = 1 if cur == "STUDIO_V3" else 0
        dd_items = [CycleDropdownItem(id=m_id, label=m_lbl, is_current=(m_id == cur)) for m_id, m_lbl in modes]

        def _on_q(it: CycleDropdownItem) -> None:
            resp = bm_mod.update_elevenlabs_config(bm_mod.ElevenLabsConfigRequest(quality_mode=it.id, active_panel="SETTINGS"))
            panel._populate_rows()
            panel.controller.announce(resp.get("spoken") or f"Modo: {it.label}")

        panel._show_cycle_dropdown("Motor de Qualidade ElevenLabs", dd_items, cur_idx, _on_q)
        return

    if item_id == "VISUAL_THEME":
        cur = panel.controller.read_draft("color-scheme") or "system"
        cur_idx = THEME_CYCLE.index(cur) if cur in THEME_CYCLE else 0
        dd_items = [CycleDropdownItem(id=k, label=THEME_LABELS[k], is_current=(k == cur)) for k in THEME_CYCLE]

        def _on_theme(it: CycleDropdownItem) -> None:
            panel.controller.write_draft("color-scheme", it.id)
            panel.apply_visual_theme(it.id)
            panel._populate_rows()
            panel.controller.announce(f"Tema visual: {it.label}.")

        panel._show_cycle_dropdown("Selecionar Tema Visual", dd_items, cur_idx, _on_theme)
        return

    if item_id == "AUTOSAVE_MODE":
        cur_as_idx = panel._get_current_autosave_mode_idx()
        dd_items = [
            CycleDropdownItem(id=m["id"], label=m["label"], payload=m, is_current=(idx == cur_as_idx))
            for idx, m in enumerate(AUTOSAVE_MODES)
        ]

        def _on_as(it: CycleDropdownItem) -> None:
            m = it.payload
            resp = bm_mod.api_update_autosave_config(
                bm_mod.AutoSaveConfigRequest(enabled=m["enabled"], interval_sec=m["interval"], active_panel="SETTINGS")
            )
            panel._populate_rows()
            panel.controller.announce(resp.get("spoken") or f"Salvamento automático: {it.label}")

        panel._show_cycle_dropdown("Modo de Salvamento Automático", dd_items, cur_as_idx, _on_as)
        return

    if item_id == "BACKUP_CYCLE" and panel.backups:
        dd_items = [
            CycleDropdownItem(
                id=str(i),
                label=str(b.get("backup_id") or b.get("filename") or f"Backup {i + 1}"),
                is_current=(i == panel.selected_backup_idx),
            )
            for i, b in enumerate(panel.backups)
        ]

        def _on_bk(it: CycleDropdownItem) -> None:
            panel.selected_backup_idx = int(it.id)
            panel._populate_rows()
            panel.controller.announce(f"Backup selecionado: {it.label}")

        panel._show_cycle_dropdown("Selecionar Ponto de Restauração (Backup)", dd_items, panel.selected_backup_idx, _on_bk)
        return

    if item_id == "CONTINUOUS_PREROLL":
        opts = (0, 1000, 2000, 3000, 5000)
        cur = int(getattr(panel.controller.project.settings, "continuous_preroll_ms", 0) or 0)
        cur_i = min(range(len(opts)), key=lambda i: abs(opts[i] - cur))
        dd_items = [CycleDropdownItem(id=str(v), label=f"{v} ms ({v / 1000.0:.1f}s)", is_current=(i == cur_i)) for i, v in enumerate(opts)]

        def _on_pre(it: CycleDropdownItem) -> None:
            v = int(it.id)
            panel.controller.project.settings.continuous_preroll_ms = v
            panel.controller.state.auto_save(reason="CONTINUOUS_PREROLL")
            panel._populate_rows()
            panel.controller.announce(f"Pré-roll na reprodução contínua: {v} ms.")

        panel._show_cycle_dropdown("Selecionar Pré-Roll na Reprodução Contínua", dd_items, cur_i, _on_pre)
        return

    panel.activate_selected(direction=1)
