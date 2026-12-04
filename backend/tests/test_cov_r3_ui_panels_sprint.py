"""Testes unitários do sprint final (R3) para painéis de roteiro, configurações e NVDA."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Dict, List
import pytest

from ui_wx.panels.script import line_edit_actions as lea
from ui_wx.panels.script.script_actions_mixin import ScriptActionsMixin
from ui_wx.panels.settings import settings_catalog_policy as scp
from ui_wx.panels.settings import settings_theme_audio as sta


def test_settings_catalog_policy_all_branches() -> None:
    assert scp.format_autosave_label(False, 30) == "Desativado (Apenas Manual com Ctrl+S)"
    assert scp.format_autosave_label(True, 0) == "Contínuo a cada alteração (0s)"
    assert scp.format_autosave_label(True, 60) == "A cada 60 segundos"

    assert scp.find_autosave_mode_index(False, 15) == len(scp.AUTOSAVE_MODES) - 1
    assert scp.find_autosave_mode_index(True, 30) == 2
    assert scp.find_autosave_mode_index(True, 999) == 0

    items, b_idx = scp.build_settings_items_model(
        agent_diagnostic_enabled=True,
        smart_ducking_announcements=False,
        earcons_enabled=True,
        split_monitoring_enabled=True,
        elevenlabs_api_key_configured=True,
        elevenlabs_quality_mode="STUDIO_V3",
        continuous_preroll_ms=1000,
        auto_save_enabled=True,
        auto_save_interval_sec=15,
        audio_devices=[{"id": 1, "name": "Interface USB"}],
        main_device_idx=1,
        monitor_device_idx=0,
        eleven_status={"api_key_configured": True, "masked_key": "NÃO_CONFIGURADA"},
        theme_id="dark",
        backups=[{"backup_id": "bk_1"}, {"filename": "bk_2.db"}],
        selected_backup_idx=5,
    )
    assert b_idx == 1
    assert any(it["value"] == "Configurada" for it in items)
    assert any("bk_2.db (2 de 2)" in it["value"] for it in items)


def test_line_edit_actions_empty_scene_and_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    import backend.main as bm

    announced: List[str] = []
    actions: List[tuple] = []
    ctrl = SimpleNamespace(
        announce=announced.append,
        selected_line_ids=[],
        record_client_action=lambda *a: actions.append(a),
        record_telemetry=lambda *a, **kw: None,
    )

    l1 = SimpleNamespace(id="l1", speaker="ANA", text="Olá", editor_notes=[])
    l2 = SimpleNamespace(id="l2", speaker="BIA", text="Tudo bem", editor_notes=["nota"])
    sc1 = SimpleNamespace(id="s1", lines=[l1])
    sc2 = SimpleNamespace(id="s2", lines=[l2])
    panel = SimpleNamespace(
        controller=ctrl,
        current_line=l1,
        current_scene=sc1,
        flat_lines=[{"scene": sc1, "line": l1}, {"scene": sc2, "line": l2}],
        selection=None,
        pending_anchor=None,
        current_global_idx=0,
        word_idx=0,
        sync_from_project=lambda: None,
        resolve_selection=lambda sel: sel,
        is_inside_selection=lambda *_a: False,
        global_index_of=lambda _lid: 0,
        move_to_global=lambda _idx, **_kw: None,
        focus_line_index=lambda _idx, **_kw: None,
    )

    monkeypatch.setattr(bm, "api_delete_script_lines", lambda req: {"ok": True})
    # Apaga única fala da cena 1 -> cai no fallback global para cena 2
    lea.delete_lines_with_ripple(panel, ["l1"])
    assert any("BIA: Tudo bem" in a for a in announced)

    # Apaga todas as falas do projeto -> fallback fala vazia (1 de 1)
    lea.delete_lines_with_ripple(panel, ["l1", "l2"])
    assert any("fala vazia (1 de 1)" in a for a in announced)

    # Sem fala selecionada -> announce_line_comment e merge retornam aviso
    panel.current_line = None
    lea.announce_line_comment(panel)
    lea.merge_current_or_selected_lines(panel)
    assert any("Nenhuma fala selecionada." in a for a in announced)
    assert any("Nenhuma fala selecionada para unir." in a for a in announced)

    # Merge com seleção de linhas
    panel.current_line = l1
    panel.selection = {"kind": "lines", "line_ids": ["l1", "l2"]}
    lea.merge_current_or_selected_lines(panel)
    assert any("unidas" in a.lower() for a in announced)


def test_script_actions_mixin_delegations(monkeypatch: pytest.MonkeyPatch) -> None:
    from ui_wx.panels.script import script_actions_mixin as sam

    called: List[str] = []
    for mod_attr, fn_name in (
        ("gen_act", "trigger_generation"),
        ("gen_act", "open_speaker_dropdown_for_generation"),
        ("dlg_act", "open_insert_lines_dialog"),
        ("dlg_act", "open_line_edit_dialog"),
        ("dlg_act", "open_speaker_edit_dialog"),
        ("dlg_act", "open_paste_script_dialog"),
        ("vq_act", "open_voice_tracks_dialog"),
        ("vq_act", "open_voice_catalog_dialog"),
        ("vq_act", "open_quality_dropdown"),
        ("vq_act", "open_spatial_dropdown"),
        ("vq_act", "open_chorus_dropdown"),
        ("scn_act", "open_markers_dropdown"),
        ("scn_act", "open_scene_manager_dialog"),
        ("srch_act", "open_unified_search_dialog"),
        ("srch_act", "open_jump_direct_dialog"),
        ("vst_act", "open_automation_keyframe_dialog"),
        ("vst_act", "open_publication_metadata_dialog"),
        ("vst_act", "open_hygiene_dropdown"),
        ("ctx_act", "show_script_context_menu"),
    ):
        mod = getattr(sam, mod_attr)
        monkeypatch.setattr(mod, fn_name, lambda *_a, _k=f"{mod_attr}.{fn_name}", **_kw: called.append(_k) or True)

    class _DummyPanel(ScriptActionsMixin):
        pass

    p = _DummyPanel()
    p.trigger_generation(force_new=True)
    p._open_speaker_dropdown_for_generation(None, None, False)
    p.open_insert_lines_dialog()
    p.open_line_edit_dialog()
    p.open_speaker_edit_dialog()
    p.open_paste_script_dialog()
    p.open_voice_tracks_dialog()
    p.open_voice_catalog_dialog()
    p._open_quality_dropdown()
    p._open_spatial_dropdown()
    p._open_chorus_dropdown()
    p._open_markers_dropdown()
    assert p.open_scene_manager_dialog() is True
    p.open_unified_search_dialog()
    p.open_jump_direct_dialog()
    p.open_automation_keyframe_dialog()
    p.open_publication_metadata_dialog()
    p._open_hygiene_dropdown()
    p._on_context_menu(None)
    assert len(called) == 19


_WX_APP_R3: Any = None


def test_settings_theme_audio_themes_and_recursing(monkeypatch: pytest.MonkeyPatch) -> None:
    global _WX_APP_R3
    import wx
    if wx.GetApp() is None:
        _WX_APP_R3 = wx.App(False)
    colors_set: List[str] = []

    class _FakeWin:
        def __init__(self, children: List[Any] | None = None, fail: bool = False) -> None:
            self._children = children or []
            self._fail = fail
        def SetBackgroundColour(self, _c: Any) -> None:
            if self._fail:
                raise RuntimeError("boom")
            colors_set.append("bg")
        def SetForegroundColour(self, _c: Any) -> None:
            colors_set.append("fg")
        def GetChildren(self) -> List[Any]:
            return self._children
        def Refresh(self) -> None:
            colors_set.append("refresh")

    root = _FakeWin(children=[_FakeWin(), _FakeWin(fail=True)])
    panel = SimpleNamespace(GetTopLevelParent=lambda: root)
    sta.apply_visual_theme(panel, "light")
    sta.apply_visual_theme(panel, "system")
    sta.apply_visual_theme(panel, "dark")
    assert "refresh" in colors_set
