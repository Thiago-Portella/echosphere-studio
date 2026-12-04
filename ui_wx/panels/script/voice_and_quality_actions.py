# Role: controller
"""Ações de faixas de voz, catálogo de vozes, qualidade, pintura espacial e coro."""

from __future__ import annotations

from typing import Any, Optional
import wx

import backend.main as bm
from backend.engine.spatial_stack_policy import extract_stacked_spatial_presets
from backend.models.project import SpatialPreset
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog, CycleDropdownItem
from ui_wx.dialogs.voice_catalog_dialog import VoiceCatalogDialog
from ui_wx.dialogs.voice_tracks_dialog import VoiceTracksDialog
from ui_wx.panels.script.script_constants import (
    CHORUS_ALIGN_OPTION_SPECS,
    DEFAULT_SPATIAL_PRESETS,
    QUALITY_OPTION_SPECS,
)
from ui_wx.script_text import get_line_speakers, strip_audio_tags


def open_voice_tracks_dialog(panel: Any) -> None:
    cur_line = panel.current_line
    if not cur_line:
        return
    resolved = panel.resolve_selection(panel.selection)
    sel_ids = resolved["line_ids"] if (resolved and resolved["kind"] == "lines") else [cur_line.id]
    dlg = VoiceTracksDialog(
        panel,
        controller=panel.controller,
        line_id=cur_line.id,
        selected_line_ids=sel_ids,
        origin_element_id="script-timeline-focus-zone",
        origin_control=panel.list_ctrl,
    )
    rc = dlg.ShowModal()
    open_vst_track_id = getattr(dlg, "open_vst_for_track_target_id", None)
    dlg.Destroy()
    panel.sync_from_project()
    if rc == wx.ID_OK and open_vst_track_id:
        panel._open_vst_target(
            "TRACK",
            open_vst_track_id,
            "Rack VST focado na faixa de voz selecionada (cadeia vazia).",
            select_painter=True,
        )


def open_voice_catalog_dialog(
    panel: Any,
    initial_tab: str = "MY_VOICES",
    initial_query: str = "",
    initial_prompt: str = "",
) -> None:
    cur_line = panel.current_line
    spk = cur_line.speaker if cur_line else "NARRADOR"
    lid = cur_line.id if cur_line else panel.controller.project.selected_line_id
    sample = strip_audio_tags(cur_line.text) if cur_line else ""
    dlg = VoiceCatalogDialog(
        panel,
        controller=panel.controller,
        target_speaker=spk,
        target_line_id=lid,
        initial_tab=initial_tab,
        initial_query=initial_query,
        initial_prompt=initial_prompt,
        sample_text=sample,
        origin_element_id="script-timeline-focus-zone",
        origin_control=panel.list_ctrl,
    )
    dlg.ShowModal()
    dlg.Destroy()
    panel.sync_from_project()


def cycle_quality_mode(panel: Any, direction: int = 1, explicit_mode: Optional[str] = None) -> None:
    modes = ["DRAFT_FLASH", "STUDIO_V3"]
    if explicit_mode in modes:
        next_mode = explicit_mode
    else:
        cur = panel.controller.project.settings.elevenlabs_quality_mode
        cur_idx = modes.index(cur) if cur in modes else 0
        next_mode = modes[(cur_idx + direction + len(modes)) % len(modes)]
    lbl = (
        "Modo Estúdio Dramático Eleven v4 (1 crédito por caractere)"
        if next_mode == "STUDIO_V3"
        else "Modo Rascunho Eleven v4 Turbo (0,5 crédito por caractere)"
    )
    res = bm.update_elevenlabs_config(
        bm.ElevenLabsConfigRequest(quality_mode=next_mode, direction=direction, active_panel="SCRIPT")
    )
    panel._refresh_ui()
    if res.get("ok", True):
        panel.controller.announce(res.get("spoken") or f"Motor ElevenLabs alterado para: {lbl}.")
    elif res.get("spoken"):
        panel.controller.announce(res["spoken"])


def open_quality_dropdown(panel: Any) -> None:
    cur = panel.controller.project.settings.elevenlabs_quality_mode
    init_idx = 1 if cur == "STUDIO_V3" else 0
    items = [
        CycleDropdownItem(id=oid, label=lbl, description=desc, is_current=(oid == cur))
        for oid, lbl, desc in QUALITY_OPTION_SPECS
    ]
    dlg = CycleDropdownDialog(
        panel,
        controller=panel.controller,
        title="Modo de Qualidade e Custo da ElevenLabs",
        items=items,
        initial_selected_idx=init_idx,
        origin_element_id="script-timeline-focus-zone",
        origin_control=panel.list_ctrl,
        on_select=lambda it: panel.cycle_quality_mode(explicit_mode=it.id),
    )
    dlg.ShowModal()
    dlg.Destroy()


def open_spatial_dropdown(panel: Any) -> None:
    cur_line = panel.current_line
    if not cur_line:
        return
    presets = panel.controller.spatial_presets or DEFAULT_SPATIAL_PRESETS
    stacked_list = extract_stacked_spatial_presets(cur_line.spatial_preset, getattr(cur_line, "fx_chain", None))
    for trk in (getattr(cur_line, "voice_tracks", None) or []):
        if getattr(trk, "enabled", True):
            for tag in extract_stacked_spatial_presets(getattr(trk, "spatial_preset", None), getattr(trk, "fx_chain", None)):
                if tag != SpatialPreset.CENTER_CLOSE.value and tag not in stacked_list:
                    stacked_list.append(tag)
    if len(stacked_list) > 1 and SpatialPreset.CENTER_CLOSE.value in stacked_list:
        stacked_list = [tag for tag in stacked_list if tag != SpatialPreset.CENTER_CLOSE.value]
    stacked = set(stacked_list)
    active_id = stacked_list[-1] if stacked_list else cur_line.spatial_preset
    cur_idx = max(0, next((i for i, p in enumerate(presets) if p["id"] == active_id), 0))
    items = [
        CycleDropdownItem(
            id=p["id"],
            label=(f"{p['label']} [EMPILHADO]" if p["id"] in stacked and p["id"] != SpatialPreset.CENTER_CLOSE.value else p["label"]),
            description=("Limpa todos os efeitos espaciais desta fala preservando compressor e EQ." if p["id"] == SpatialPreset.CENTER_CLOSE.value else "Adiciona/empilha este efeito espacial na cadeia VST da fala (use Centro para limpar)."),
            is_current=(i == cur_idx),
        )
        for i, p in enumerate(presets)
    ] + [CycleDropdownItem(id="__OPEN_VST_RACK__", label="Abrir Pintura Acústica no Rack de Plugins VST (Tecla S / Alt+4)", description="Ajuste fino de telefone, oclusão, caverna, distância e movimento em conjunto.")]

    def _on_sel(it: CycleDropdownItem) -> None:
        if it.id == "__OPEN_VST_RACK__":
            panel.focus_vst_for_line(select_painter=True)
            return
        target_spk = getattr(cur_line, "last_generated_speaker", None) or get_line_speakers(cur_line)[0] or cur_line.speaker
        should_clear = it.id == SpatialPreset.CENTER_CLOSE.value
        res = bm.apply_spatial(
            bm.SpatialUpdateRequest(line_id=cur_line.id, preset=SpatialPreset(it.id), speaker=target_spk, stack=(not should_clear), clear=should_clear)
        )
        panel.controller.announce(res.get("spoken") or f"Pintura Acústica do personagem {target_spk}: {it.label}.")
        panel._refresh_ui()

    dlg = CycleDropdownDialog(
        panel,
        controller=panel.controller,
        title="Pintura Acústica Empilhável (Alt+S) — Selecione para Empilhar ou Abrir no Rack VST",
        items=items,
        initial_selected_idx=cur_idx,
        origin_element_id="script-timeline-focus-zone",
        origin_control=panel.list_ctrl,
        on_select=_on_sel,
    )
    dlg.ShowModal()
    dlg.Destroy()


def open_chorus_dropdown(panel: Any) -> None:
    cur_line = panel.current_line
    if not cur_line:
        return
    cur_mode = getattr(cur_line, "chorus_alignment_mode", None) or "ORIGINAL"
    init_idx = max(0, next((i for i, o in enumerate(CHORUS_ALIGN_OPTION_SPECS) if o[0] == cur_mode), 0))
    items = [
        CycleDropdownItem(id=oid, label=lbl, description=desc, is_current=(oid == cur_mode))
        for oid, lbl, desc in CHORUS_ALIGN_OPTION_SPECS
    ]

    def _on_sel(it: CycleDropdownItem) -> None:
        res = bm.align_line_chorus(
            bm.LineChorusAlignRequest(line_id=cur_line.id, technique=it.id, auto_play=False, active_panel="SCRIPT")
        )
        if res.get("spoken"):
            panel.controller.announce(res["spoken"])
        panel._refresh_ui()

    dlg = CycleDropdownDialog(
        panel,
        controller=panel.controller,
        title="Técnica de Alinhamento de Coro Multi-Voz",
        items=items,
        initial_selected_idx=init_idx,
        origin_element_id="script-timeline-focus-zone",
        origin_control=panel.list_ctrl,
        on_select=_on_sel,
    )
    dlg.ShowModal()
    dlg.Destroy()
