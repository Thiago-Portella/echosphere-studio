# Role: controller
"""Resolução de alvos hierárquicos e menu de contexto do Rack VST (ui_wx/panels/vst_rack_targets.py)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import wx

import backend.main as bm
from backend.models.project import PluginInstance, StemLayer
from ui_wx.script_text import format_speaker_group_short, strip_audio_tags

STEM_LAYERS: List[StemLayer] = [
    StemLayer.VOICES,
    StemLayer.SFX,
    StemLayer.AMBIENCE,
    StemLayer.MUSIC,
]

STEM_LABELS: Dict[StemLayer, str] = {
    StemLayer.VOICES: "Vozes & Diálogos (VOICES)",
    StemLayer.SFX: "Efeitos Sonoros (SFX)",
    StemLayer.AMBIENCE: "Ambiência & Atmosfera (AMBIENCE)",
    StemLayer.MUSIC: "Música & Trilha (MUSIC)",
}


@dataclass
class VstTargetItem:
    target_type: str  # "BUS", "CHARACTER", "LINE", "EVENT", "MASTER"
    target_id: Optional[str]
    label: str
    description: str = ""
    layer: Optional[StemLayer] = None
    speaker: Optional[str] = None
    plugin_count: int = 0


def resolve_chain_for_target(
    controller: Any, target_type: str, target_id: Optional[str], layer: Optional[StemLayer]
) -> List[PluginInstance]:
    """Obtém a lista de plugins da cadeia real associada ao alvo informado."""
    if target_type in ("MASTER", "BUS", "STEM", "CHARACTER", "LINE", "TRACK", "EVENT"):
        chain, _ = bm._resolve_target_fx_chain(target_type, target_id, layer)
        if chain is not None:
            return list(chain)
    bus = controller.project.stems.get(layer or StemLayer.VOICES)
    return list(bus.fx_chain) if bus else []


def _format_count_badge(count: int) -> str:
    if count <= 0:
        return ""
    suffix = "plugin ativo" if count == 1 else "plugins ativos"
    return f" [{count} {suffix}]"


def _find_active_line_and_scene(controller: Any) -> Tuple[Any, Any]:
    cur_line = None
    if controller.project.selected_line_id:
        info = controller.find_line_info(controller.project.selected_line_id)
        if info:
            cur_line = info.get("line")
    if not cur_line and controller.project.acts:
        for act in controller.project.acts:
            for sc in act.scenes:
                if sc.lines:
                    cur_line = sc.lines[0]
                    break
            if cur_line:
                break

    cur_sc = None
    if controller.project.selected_scene_id:
        for act in controller.project.acts:
            for sc in act.scenes:
                if sc.id == controller.project.selected_scene_id:
                    cur_sc = sc
                    break
    if not cur_sc and controller.project.acts and controller.project.acts[0].scenes:
        cur_sc = controller.project.acts[0].scenes[0]
    return cur_line, cur_sc


def build_available_targets(controller: Any) -> List[VstTargetItem]:
    """Monta a lista completa de alvos do Rack VST com contagem real de plugins ativos."""
    targets: List[VstTargetItem] = []

    def _append_target(
        target_type: str, target_id: Optional[str], base_label: str, description: str,
        layer: Optional[StemLayer] = None, speaker: Optional[str] = None,
    ) -> None:
        count = len(resolve_chain_for_target(controller, target_type, target_id, layer))
        targets.append(VstTargetItem(
            target_type=target_type, target_id=target_id, label=f"{base_label}{_format_count_badge(count)}",
            description=description, layer=layer, speaker=speaker, plugin_count=count,
        ))

    for layer_item in STEM_LAYERS:
        _append_target("BUS", layer_item.value.lower(), f"[Bus] {STEM_LABELS[layer_item]}", f"Barramento global de {STEM_LABELS[layer_item]}", layer=layer_item)
    _append_target("MASTER", "master", "[Master] Master Global", "Cadeia de saída master e limiter")

    voice_cast = getattr(controller.project, "voice_cast", {}) or {}
    for spk, cast in voice_cast.items():
        _append_target("CHARACTER", spk, f"[Personagem] {spk} ({cast.voice_name})", f"Cadeia de processamento vocal de {spk}", layer=StemLayer.VOICES, speaker=spk)

    seen_spks = set(voice_cast.keys())
    for act in controller.project.acts:
        for sc in act.scenes:
            for ln in sc.lines:
                if ln.speaker and ln.speaker not in seen_spks:
                    seen_spks.add(ln.speaker)
                    _append_target("CHARACTER", ln.speaker, f"[Personagem] {ln.speaker}", f"Cadeia de voz de {ln.speaker}", layer=StemLayer.VOICES, speaker=ln.speaker)

    cur_line, cur_sc = _find_active_line_and_scene(controller)
    if cur_line:
        clean_text = strip_audio_tags(cur_line.text or "")
        snippet = clean_text[:45] if clean_text else ""
        ellipsis = "..." if len(clean_text) > 45 else ""
        sel_ids = [lid for lid in (getattr(controller, "selected_line_ids", None) or []) if lid]
        sel_info = getattr(controller, "active_selection_info", None) or {}
        spk_short = format_speaker_group_short(cur_line)
        if len(sel_ids) > 1 and cur_line.id in sel_ids:
            base_lbl = f'[Seleção: {len(sel_ids)} falas] {spk_short}: "{snippet}{ellipsis}"'
            desc_lbl = f"Processamento em lote das {len(sel_ids)} falas selecionadas"
        elif sel_info.get("kind") == "words" and sel_info.get("line_id") == cur_line.id:
            w_cnt = int(sel_info.get("word_count", 1) or 1)
            base_lbl = f'[Seleção: {w_cnt} palavras na Fala] {spk_short}: "{snippet}{ellipsis}"'
            desc_lbl = f"Processamento da fala contendo o trecho selecionado de {spk_short}"
        else:
            base_lbl = f'[Fala Atual] {spk_short}: "{snippet}{ellipsis}"'
            desc_lbl = f"Processamento exclusivo desta fala de {spk_short}"
        _append_target("LINE", cur_line.id, base_lbl, desc_lbl, layer=StemLayer.VOICES, speaker=cur_line.speaker)
        line_tracks = getattr(cur_line, "voice_tracks", None) or []
        if len(line_tracks) > 1:
            for t_idx, trk in enumerate(line_tracks):
                t_spk = trk.speaker or trk.label or f"Voz {t_idx + 1}"
                _append_target("TRACK", f"{cur_line.id}::{trk.id}", f"[Faixa {t_idx + 1} da Fala] {t_spk} ({trk.label})", f"Cadeia exclusiva da faixa {trk.label} na fala de {spk_short}", layer=StemLayer.VOICES, speaker=trk.speaker or cur_line.speaker)

    if cur_sc:
        for ev in getattr(cur_sc, "scene_events", []) or []:
            _append_target("EVENT", ev.id, f"[Efeito Ancorado] {ev.name} ({ev.layer.value})", f"Cadeia de processamento do efeito sonoro {ev.name}", layer=ev.layer)

    return targets


def find_inherited_active_target(
    targets: List[VstTargetItem], current_target: VstTargetItem, controller: Any, prefer_plugin_id: Optional[str] = None,
) -> Optional[Tuple[int, VstTargetItem]]:
    """Procura camada superior ativa (Faixa -> Fala -> Personagem -> Bus Vozes -> Master) quando a camada atual está vazia."""
    candidates: List[Tuple[str, Optional[str]]] = []
    cur_type = (current_target.target_type or "").upper()
    if cur_type == "TRACK":
        lid = str(current_target.target_id or "").split("::", 1)[0]
        if lid:
            candidates.append(("LINE", lid))
        if current_target.speaker:
            candidates.append(("CHARACTER", current_target.speaker))
        candidates.extend([("BUS", "voices"), ("MASTER", "master")])
    elif cur_type == "LINE":
        if current_target.speaker:
            candidates.append(("CHARACTER", current_target.speaker))
        candidates.extend([("BUS", "voices"), ("MASTER", "master")])
    elif cur_type == "CHARACTER":
        candidates.extend([("BUS", "voices"), ("MASTER", "master")])
    elif cur_type == "EVENT":
        layer_id = (current_target.layer or StemLayer.SFX).value.lower()
        candidates.extend([("BUS", layer_id), ("MASTER", "master")])

    for cand_type, cand_id in candidates:
        for idx, tgt in enumerate(targets):
            if tgt.target_type.upper() != cand_type:
                continue
            if cand_id is not None and str(tgt.target_id or "").lower() != str(cand_id).lower():
                continue
            chain = resolve_chain_for_target(controller, tgt.target_type, tgt.target_id, tgt.layer)
            if not chain:
                continue
            if not prefer_plugin_id or any(p.plugin_id == prefer_plugin_id for p in chain):
                return idx, tgt

    if prefer_plugin_id:
        return find_inherited_active_target(targets, current_target, controller, prefer_plugin_id=None)
    return None


def _toggle_vst_ab_comparison(panel: Any) -> None:
    """Alterna slot de comparação A/B instantânea para o alvo atual do Rack VST."""
    from backend.services.workstation_pro_service import toggle_ab_comparison_slot

    tgt = panel.current_target
    res = toggle_ab_comparison_slot(
        panel.controller.project,
        panel.controller.audio_engine,
        f"VST:{tgt.target_type}:{tgt.target_id}",
        target_chain=panel.current_chain,
    )
    panel.sync_from_project()
    panel.controller.announce(res["spoken"])


def show_vst_context_menu(panel: Any) -> None:
    """Exibe o menu de contexto acessível do Rack VST ligado diretamente às ações do painel."""
    menu = wx.Menu()
    entries = [
        ("Alternar Bypass com Auto-Gain Match\tB", panel.toggle_bypass),
        ("Alternar Comparação A/B Instantânea\tShift+B", lambda: _toggle_vst_ab_comparison(panel)),
        ("Ouvir Sonda de Redução de Ganho (GR)\tG", panel.announce_gain_reduction_probe),
        ("Alternar Solo de Banda de EQ\tS", panel.toggle_eq_band_solo),
        ("Ouvir Detalhes Completos do Parâmetro\tEnter / H", panel.announce_parameter_details),
        None,
        ("Restaurar Parâmetro Selecionado ao Padrão de Fábrica\tR", lambda: panel.reset_current_parameter(False)),
        ("Restaurar Todos os Parâmetros do Plugin\tShift+R", lambda: panel.reset_current_parameter(True)),
        ("Mover Plugin para Antes na Cadeia\tAlt+Seta Cima", lambda: panel.reorder_current_plugin(-1)),
        ("Mover Plugin para Depois na Cadeia\tAlt+Seta Baixo", lambda: panel.reorder_current_plugin(1)),
        ("Remover Plugin Selecionado da Cadeia\tDelete", panel.remove_current_plugin),
        ("Limpar Todos os Plugins Desta Camada\tCtrl+Delete", panel.clear_current_chain),
        None,
        ("Presets de Cadeia de Plugins (Aplicar / Salvar)...\tP", lambda: panel.open_fx_presets_dialog(False)),
        ("Salvar Cadeia Atual como Preset...\tShift+P", lambda: panel.open_fx_presets_dialog(True)),
        ("Inserir Plugin do Catálogo (60 plugins)...\tA / Ctrl+A / Insert", panel.open_add_plugin_dropdown),
        ("Selecionar Plugin na Cadeia...\tCtrl+Tab", panel.open_plugin_chain_dropdown),
        ("Selecionar Categoria Semântica (0-5)...\tCtrl+C", panel.open_category_dropdown),
        ("Selecionar Camada ou Alvo...\tL / Ctrl+L", panel.open_target_dropdown),
        ("Voltar ao Roteiro Vivo\tEscape", panel.return_to_script_panel),
    ]
    for item in entries:
        if item is None:
            menu.AppendSeparator()
            continue
        label, callback = item
        ref_id = wx.NewIdRef()
        menu.Append(ref_id, label)
        panel.Bind(wx.EVT_MENU, lambda _e, fn=callback: fn(), id=ref_id)

    panel.PopupMenu(menu)
    menu.Destroy()
