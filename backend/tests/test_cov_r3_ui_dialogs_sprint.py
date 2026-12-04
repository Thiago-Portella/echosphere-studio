"""Sprint de cobertura (R3) para 12 diálogos wxPython em `ui_wx/dialogs/`."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock
import wx

import backend.main as bm
from backend.models.project import StemLayer
from ui_wx.controller import StudioController
from ui_wx.dialogs import (
    add_sfx_file_dialog as add_sfx_mod,
    automation_keyframe_dialog as auto_kf_mod,
    ducking_config_dialog as duck_mod,
    export_dialog as exp_mod,
    fx_presets_dialog as fx_mod,
    generate_sfx_dialog as gen_sfx_mod,
    jump_dialog as jump_mod,
    scene_manager_actions as sc_act_mod,
    scene_manager_dialog as sc_dlg_mod,
    user_manual_dialog as manual_mod,
    voice_catalog_dialog as vc_dlg_mod,
    voice_filter_dialog as vf_mod,
    voice_tracks_actions as vt_act_mod,
    voice_tracks_dialog as vt_dlg_mod,
)
from ui_wx.dialogs.voice_catalog import design_tab_mixin as dtm_mod

_WX_APP: Optional[wx.App] = None


def _ensure_wx_app() -> wx.App:
    global _WX_APP
    app = wx.GetApp()
    if app is None:
        _WX_APP = wx.App(False)
        app = _WX_APP
    else:
        _WX_APP = app
    return app


class _FakeKeyEvent:
    def __init__(
        self,
        code: int,
        *,
        ctrl: bool = False,
        shift: bool = False,
        alt: bool = False,
        repeat: bool = False,
        unicode_key: int = 0,
    ) -> None:
        self._code = code
        self._ctrl = ctrl
        self._shift = shift
        self._alt = alt
        self._repeat = repeat
        self._unicode = unicode_key
        self.skipped = False

    def GetKeyCode(self) -> int:
        return self._code

    def GetUnicodeKey(self) -> int:
        return self._unicode

    def ControlDown(self) -> bool:
        return self._ctrl

    def ShiftDown(self) -> bool:
        return self._shift

    def AltDown(self) -> bool:
        return self._alt

    def IsAutoRepeat(self) -> bool:
        return self._repeat

    def Skip(self, skip: bool = True) -> None:
        self.skipped = bool(skip)


class _DummySpeaker:
    def __init__(self) -> None:
        self.spoken: List[str] = []
        self.silenced = 0

    def announce(self, text: str, **kwargs: Any) -> str:
        self.spoken.append(text)
        return text

    def speak(self, text: str, interrupt: bool = True, **kwargs: Any) -> None:
        self.spoken.append(text)

    def cancel(self) -> None:
        self.silenced += 1

    def silence(self) -> None:
        self.silenced += 1

    def set_context(self, **kwargs: Any) -> None:
        return None


def _make_controller() -> StudioController:
    ctrl = StudioController()
    ctrl.speaker = _DummySpeaker()
    ctrl.run_generation_sync = True
    return ctrl


# ---------------------------------------------------------------------------
# 1. ui_wx/dialogs/voice_tracks_actions.py
# ---------------------------------------------------------------------------
def test_voice_tracks_actions_missing_branches(monkeypatch) -> None:
    _ensure_wx_app()
    ctrl = _make_controller()
    frame = wx.Frame(None)
    dlg: Optional[vt_dlg_mod.VoiceTracksDialog] = None
    try:
        # Cobre _facade_is_auto_repeat (linhas 22-24)
        evt_rep = _FakeKeyEvent(wx.WXK_SPACE, repeat=True)
        assert vt_act_mod._facade_is_auto_repeat(evt_rep) is True

        flat = ctrl.get_flat_lines()
        line_id = flat[0]["line"].id if flat else (ctrl.project.selected_line_id or "L1")
        dlg = vt_dlg_mod.VoiceTracksDialog(frame, ctrl, line_id=line_id)

        # Cobre _require_line_tracks retornando None e todos os early returns
        # (linhas 34, 44, 59, 75, 91, 113, 132, 152, 163, 182)
        monkeypatch.setattr(dlg, "_get_current_line", lambda: None)
        assert dlg._require_line_tracks() is None
        dlg.action_toggle_track()
        dlg.action_set_primary()
        dlg.action_toggle_mode()
        dlg.action_adjust_gain(1.0)
        dlg.action_adjust_pan(0.1)
        dlg.action_spread_stereo(False)
        dlg.action_open_track_vst()
        dlg.action_delete_track()
        dlg.action_preview_solo()

        # Restaura linha válida com 2 faixas para falhas de backend (99-101, 141-142) e context menu (191-210)
        fake_line = SimpleNamespace(id="L-VT", take_mode="SIMULTANEOUS")
        fake_tracks = [
            {"id": "t1", "label": "Voz 1", "enabled": True, "gain_db": 0.0, "pan": 0.0},
            {"id": "t2", "label": "Voz 2", "enabled": True, "gain_db": 0.0, "pan": 0.0},
        ]
        monkeypatch.setattr(dlg, "_get_current_line", lambda: fake_line)
        monkeypatch.setattr(dlg, "_get_tracks", lambda _ln: fake_tracks)
        dlg.selected_idx = 0
        dlg._optimistic_gains["t1"] = 2.0

        monkeypatch.setattr(bm, "set_voice_track_gain", lambda _req: {"ok": False, "spoken": "Falha ganho"})
        dlg.action_adjust_gain(1.0)
        assert "t1" not in dlg._optimistic_gains
        assert any("Falha ganho" in m for m in ctrl.speaker.spoken)

        monkeypatch.setattr(bm, "set_voice_track_pan", lambda _req: {"ok": False, "spoken": "Falha spread"})
        dlg.action_spread_stereo(True)
        assert any("Falha spread" in m for m in ctrl.speaker.spoken)

        popup_called: List[bool] = []
        monkeypatch.setattr(dlg, "PopupMenu", lambda _m: (popup_called.append(True), True)[1])
        dlg._on_context_menu(wx.ContextMenuEvent())
        assert popup_called == [True]
    finally:
        if dlg is not None:
            dlg.Destroy()
        frame.Destroy()


# ---------------------------------------------------------------------------
# 2. ui_wx/dialogs/voice_catalog/design_tab_mixin.py
# ---------------------------------------------------------------------------
def test_design_tab_mixin_missing_branches(monkeypatch) -> None:
    _ensure_wx_app()
    ctrl = _make_controller()
    frame = wx.Frame(None)
    dlg: Optional[vc_dlg_mod.VoiceCatalogDialog] = None
    try:
        dlg = vc_dlg_mod.VoiceCatalogDialog(frame, ctrl, target_speaker="NARRADOR", initial_tab="VOICE_DESIGN")

        # 1. _open_profile_builder + callback _on_profile_applied (linhas 21-49)
        class _FakeProfileDlg:
            def __init__(self, _parent, **kwargs) -> None:
                self._on_apply = kwargs["on_apply"]
                self.destroyed = False

            def ShowModal(self) -> int:
                g_id = dtm_mod.DESIGN_GENDER_OPTIONS[-1]["id"]
                a_id = dtm_mod.DESIGN_AGE_OPTIONS[-1]["id"]
                self._on_apply({"k": "v"}, "Warm resonant baritone voice", g_id, a_id)
                return wx.ID_OK

            def Destroy(self) -> None:
                self.destroyed = True

        monkeypatch.setattr(dtm_mod, "VoiceProfileBuilderDialog", _FakeProfileDlg)
        dlg._open_profile_builder()
        assert dlg.design_prompt_input.GetValue() == "Warm resonant baritone voice"
        assert dlg.design_gender_idx == len(dtm_mod.DESIGN_GENDER_OPTIONS) - 1
        assert dlg.design_age_idx == len(dtm_mod.DESIGN_AGE_OPTIONS) - 1

        # 2. _focus_design_takes_list quando janela não está viva (linha 59)
        monkeypatch.setattr(dtm_mod, "is_window_alive", lambda _w: False)
        dlg._focus_design_takes_list()
        monkeypatch.setattr(dtm_mod, "is_window_alive", lambda _w: True)

        # 3. _generate_design_takes retornando lista vazia mas com spoken (linhas 107-108)
        dlg.design_prompt_input.SetValue("Voz masculina grave e misteriosa para narração")
        monkeypatch.setattr(bm, "generate_voice_design_previews", lambda _req: {"previews": [], "spoken": "Sem amostras disponíveis."})
        dlg._generate_design_takes()
        assert any("Sem amostras disponíveis." in m for m in ctrl.speaker.spoken)

        # 4. _preview_design_take sem takes (linha 136) e _save_design_take sem takes (linhas 148-149)
        dlg.design_takes = []
        dlg._preview_design_take()
        gen_calls: List[bool] = []
        monkeypatch.setattr(dlg, "_generate_design_takes", lambda: gen_calls.append(True))
        dlg._save_design_take()
        assert len(gen_calls) == 1

        # 5. _on_design_key_down tecla não-Enter (linha 174)
        ev_other = _FakeKeyEvent(ord("A"))
        dlg._on_design_key_down(ev_other)
        assert ev_other.skipped is True

        # 6. _on_design_takes_key_down tecla G (193-195) e tecla não mapeada (208)
        ev_g = _FakeKeyEvent(ord("G"))
        dlg._on_design_takes_key_down(ev_g)
        assert len(gen_calls) == 2

        ev_unknown = _FakeKeyEvent(ord("Z"))
        dlg._on_design_takes_key_down(ev_unknown)
        assert ev_unknown.skipped is True

        # 7. _on_design_name_key_down tecla não-Enter (linha 215)
        ev_name = _FakeKeyEvent(ord("X"))
        dlg._on_design_name_key_down(ev_name)
        assert ev_name.skipped is True
    finally:
        if dlg is not None:
            dlg.Destroy()
        frame.Destroy()


# ---------------------------------------------------------------------------
# 3. ui_wx/dialogs/user_manual_dialog.py
# ---------------------------------------------------------------------------
def test_user_manual_dialog_missing_branches(monkeypatch) -> None:
    _ensure_wx_app()
    ctrl = _make_controller()
    frame = wx.Frame(None)
    dlg: Optional[manual_mod.UserManualDialog] = None
    try:
        dlg = manual_mod.UserManualDialog(frame, ctrl)
        assert len(dlg.filtered_topics) >= 2

        # _on_item_selected (linhas 169-175)
        class _FakeListEvt:
            def __init__(self, idx: int) -> None:
                self._idx = idx
                self.skipped = False

            def GetIndex(self) -> int:
                return self._idx

            def Skip(self) -> None:
                self.skipped = True

        dlg._updating_list_selection = False
        dlg.selected_idx = 0
        levt = _FakeListEvt(1)
        dlg._on_item_selected(levt)
        assert dlg.selected_idx == 1
        assert levt.skipped is True

        # _on_list_key_down tecla não tratada (linha 189)
        ev_skip = _FakeKeyEvent(ord("Q"))
        dlg._on_list_key_down(ev_skip)
        assert ev_skip.skipped is True

        # copy_selected_command com MainLoopRunning=True (sucesso, erro no Flush e exceção no Open) (linhas 205-214)
        fake_app = SimpleNamespace(IsMainLoopRunning=lambda: True)
        monkeypatch.setattr(wx, "GetApp", lambda: fake_app)

        class _ClipFlushWarn:
            def Open(self) -> bool:
                return True

            def SetData(self, _d: Any) -> bool:
                return True

            def Flush(self) -> None:
                raise RuntimeError("flush boom")

            def Close(self) -> None:
                return None

        monkeypatch.setattr(wx, "TheClipboard", _ClipFlushWarn())
        assert dlg.copy_selected_command() is True

        class _ClipBoom:
            def Open(self) -> bool:
                raise RuntimeError("clip boom")

        monkeypatch.setattr(wx, "TheClipboard", _ClipBoom())
        assert dlg.copy_selected_command() is False

        # _on_char_hook: Ctrl+F (224-225), Ctrl+C com seleção em TextCtrl e sem seleção (227-230), tecla comum (236)
        ev_f = _FakeKeyEvent(ord("F"), ctrl=True)
        dlg._on_char_hook(ev_f)
        assert any("Pesquisa do manual." in m for m in ctrl.speaker.spoken)

        dlg.txt_search.SetValue("teste")
        dlg.txt_search.SetSelection(0, 5)
        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: dlg.txt_search))
        ev_c_sel = _FakeKeyEvent(ord("C"), ctrl=True)
        dlg._on_char_hook(ev_c_sel)
        assert ev_c_sel.skipped is True

        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: dlg.topics_list))
        copied_calls: List[bool] = []
        monkeypatch.setattr(dlg, "copy_selected_command", lambda: (copied_calls.append(True), True)[1])
        ev_c_copy = _FakeKeyEvent(ord("C"), ctrl=True)
        dlg._on_char_hook(ev_c_copy)
        assert copied_calls == [True]

        ev_other = _FakeKeyEvent(ord("K"))
        dlg._on_char_hook(ev_other)
        assert ev_other.skipped is True

        # set_selection_index com lista vazia (linha 153)
        dlg.filtered_topics = []
        dlg.set_selection_index(0)
        assert any("Nenhum tópico encontrado" in m for m in ctrl.speaker.spoken)
    finally:
        if dlg is not None:
            dlg.Destroy()
        frame.Destroy()


# ---------------------------------------------------------------------------
# 4. ui_wx/dialogs/scene_manager_actions.py
# ---------------------------------------------------------------------------
def test_scene_manager_actions_missing_branches(monkeypatch) -> None:
    _ensure_wx_app()
    ctrl = _make_controller()
    frame = wx.Frame(None)
    dlg: Optional[sc_dlg_mod.SceneManagerDialog] = None
    try:
        dlg = sc_dlg_mod.SceneManagerDialog(frame, ctrl)

        # handle_scene_char_hook tecla comum -> event.Skip() (linha 43)
        ev_other = _FakeKeyEvent(ord("X"))
        sc_act_mod.handle_scene_char_hook(dlg, ev_other)
        assert ev_other.skipped is True

        # Early returns quando _current_scene() é None (linhas 98, 109, 120, 161, 172)
        orig_cur = dlg._current_scene
        monkeypatch.setattr(dlg, "_current_scene", lambda: None)
        sc_act_mod.merge_selected_scene(dlg)
        sc_act_mod.reorder_selected_scene(dlg, 1)
        sc_act_mod.edit_selected_scene(dlg)
        sc_act_mod.delete_selected_scene(dlg)
        sc_act_mod.show_scene_context_menu(dlg)

        # edit_selected_scene cancelado (linhas 154-155)
        monkeypatch.setattr(dlg, "_current_scene", orig_cur)

        class _CancelEditDlg:
            def __init__(self, *_a, **_kw) -> None:
                self.destroyed = False

            def ShowModal(self) -> int:
                return wx.ID_CANCEL

            def Destroy(self) -> None:
                self.destroyed = True

        monkeypatch.setattr(sc_dlg_mod, "SceneEditPropsDialog", _CancelEditDlg)
        sc_act_mod.edit_selected_scene(dlg)

        # show_scene_context_menu com cena válida (linhas 170-195)
        popups: List[bool] = []
        monkeypatch.setattr(dlg, "PopupMenu", lambda _m: (popups.append(True), True)[1])
        sc_act_mod.show_scene_context_menu(dlg)
        assert popups == [True]
    finally:
        if dlg is not None:
            dlg.Destroy()
        frame.Destroy()


# ---------------------------------------------------------------------------
# 5. ui_wx/dialogs/add_sfx_file_dialog.py
# ---------------------------------------------------------------------------
def test_add_sfx_file_dialog_missing_branches(monkeypatch, tmp_path: Path) -> None:
    _ensure_wx_app()
    ctrl = _make_controller()
    frame = wx.Frame(None)
    dlg: Optional[add_sfx_mod.AddSfxFileDialog] = None
    try:
        dlg = add_sfx_mod.AddSfxFileDialog(frame, ctrl)

        # _close_with em modo modal (linha 133)
        end_codes: List[int] = []
        monkeypatch.setattr(dlg, "IsModal", lambda: True)
        monkeypatch.setattr(dlg, "EndModal", lambda c: end_codes.append(c))
        dlg._close_with(wx.ID_CANCEL)
        assert end_codes == [wx.ID_CANCEL]
        monkeypatch.setattr(dlg, "IsModal", lambda: False)

        # _on_char_hook tecla não tratada (linha 157)
        monkeypatch.setattr(dlg, "FindFocus", lambda: dlg.btn_anchor)
        ev_skip = _FakeKeyEvent(ord("Z"))
        dlg._on_char_hook(ev_skip)
        assert ev_skip.skipped is True

        # _apply_suggested_layer com exceção no inspect_audio_file (linhas 163-164)
        monkeypatch.setattr(
            bm.state.sfx_librarian,
            "inspect_audio_file",
            lambda _p: (_ for _ in ()).throw(RuntimeError("inspect fail")),
        )
        dlg._apply_suggested_layer("chuva_ambience.wav")
        assert dlg.choice_layer.GetSelection() == 1

        # _on_browse com wx.FileDialog simulado retornando ID_OK (linhas 173-182)
        picked_file = tmp_path / "trovao.wav"
        picked_file.write_bytes(b"RIFF")

        class _FakeFileDialog:
            def __init__(self, *_a, **_kw) -> None:
                pass

            def __enter__(self) -> "_FakeFileDialog":
                return self

            def __exit__(self, *_a) -> None:
                return None

            def ShowModal(self) -> int:
                return wx.ID_OK

            def GetPath(self) -> str:
                return str(picked_file)

        monkeypatch.setattr(wx, "FileDialog", _FakeFileDialog)
        dlg.txt_name.SetValue("")
        dlg._on_browse(wx.CommandEvent())
        assert dlg.txt_path.GetValue() == str(picked_file)
        assert dlg.txt_name.GetValue() == "trovao"

        # _on_anchor sem arquivo nem stem (linhas 221-222)
        dlg.txt_path.SetValue("")
        dlg.choice_builtin.SetSelection(0)
        dlg._on_anchor()
        assert any("Informe ou selecione um arquivo" in m for m in ctrl.speaker.spoken)

        # _on_anchor com falha no backend (linhas 234-235)
        dlg.txt_path.SetValue(str(picked_file))
        monkeypatch.setattr(add_sfx_mod, "anchor_sfx", lambda _req: {"ok": False, "spoken": "Falha ao ancorar teste."})
        dlg._on_anchor()
        assert any("Falha ao ancorar teste." in m for m in ctrl.speaker.spoken)
    finally:
        if dlg is not None:
            dlg.Destroy()
        frame.Destroy()


# ---------------------------------------------------------------------------
# 6. ui_wx/dialogs/export_dialog.py
# ---------------------------------------------------------------------------
def test_export_dialog_missing_branches(monkeypatch) -> None:
    _ensure_wx_app()
    ctrl = _make_controller()
    frame = wx.Frame(None)
    dlg: Optional[exp_mod.ExportProjectDialog] = None
    try:
        dlg = exp_mod.ExportProjectDialog(frame, ctrl)

        # _focus_initial (linha 68)
        dlg._focus_initial()

        # _on_subtitles_key_down tecla comum (linha 146)
        ev_k = _FakeKeyEvent(ord("Z"))
        dlg._on_subtitles_key_down(ev_k)
        assert ev_k.skipped is True

        # _on_subtitles_char não alfanumérico (linhas 156-157) e fallback 2a letra sem match (169-170)
        ev_punct = _FakeKeyEvent(ord("!"), unicode_key=ord("!"))
        dlg._on_subtitles_char(ev_punct)
        assert ev_punct.skipped is True

        dlg._sub_type_buf = "s"
        dlg._sub_type_ts = 1e18  # garante dentro da janela de 0.7s
        ev_fallback = _FakeKeyEvent(ord("z"), unicode_key=ord("z"))
        dlg._on_subtitles_char(ev_fallback)
        assert dlg._sub_type_buf == "z"

        # _on_open_metadata (linhas 194-199)
        import ui_wx.dialogs.publication_metadata_dialog as pub_mod

        class _FakeMetaDlg:
            def __init__(self, *_a, **_kw) -> None:
                self.destroyed = False

            def ShowModal(self) -> int:
                return wx.ID_OK

            def Destroy(self) -> None:
                self.destroyed = True

        monkeypatch.setattr(pub_mod, "PublicationMetadataDialog", _FakeMetaDlg)
        dlg._on_open_metadata(None)

        # _on_cancel durante exportação ativa (linha 234)
        dlg.is_exporting = True
        dlg._on_cancel(wx.CommandEvent())
        assert any("Exportação em andamento" in m for m in ctrl.speaker.spoken)
        dlg.is_exporting = False

        # _on_char_hook: Escape (241-242) e Enter (247-248)
        cancelled: List[bool] = []
        exported: List[bool] = []
        monkeypatch.setattr(dlg, "_on_cancel", lambda _e: cancelled.append(True))
        monkeypatch.setattr(dlg, "_on_export", lambda _e: exported.append(True))
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_ESCAPE))
        assert cancelled == [True]

        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: dlg.txt_output_dir))
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_RETURN))
        assert exported == [True]
    finally:
        if dlg is not None:
            dlg.Destroy()
        frame.Destroy()


# ---------------------------------------------------------------------------
# 7. ui_wx/dialogs/ducking_config_dialog.py
# ---------------------------------------------------------------------------
def test_ducking_config_dialog_missing_branches(monkeypatch) -> None:
    _ensure_wx_app()
    ctrl = _make_controller()
    frame = wx.Frame(None)
    dlg: Optional[duck_mod.DuckingConfigDialog] = None
    try:
        dlg = duck_mod.DuckingConfigDialog(frame, ctrl, layer=StemLayer.AMBIENCE)

        # _format_val com chave desconhecida (linha 112)
        assert dlg._format_val({"key": "unknown_key"}) == ""

        # _on_char_hook com Enter em botão Reset (skip 143-146) e Enter na lista (fecha 147-149)
        closed: List[bool] = []
        monkeypatch.setattr(dlg, "_close_dialog", lambda: closed.append(True))
        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: dlg.btn_reset))
        ev_enter_btn = _FakeKeyEvent(wx.WXK_RETURN)
        dlg._on_char_hook(ev_enter_btn)
        assert ev_enter_btn.skipped is True
        assert closed == []

        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: dlg.list_ctrl))
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_RETURN))
        assert closed == [True]

        # _on_key_down: auto-repeat em Espaço (170), Enter na lista (178-181) e tecla não tratada (182)
        dlg._on_key_down(_FakeKeyEvent(wx.WXK_SPACE, repeat=True))
        dlg._on_key_down(_FakeKeyEvent(wx.WXK_RETURN))
        assert len(closed) == 2
        ev_other = _FakeKeyEvent(ord("Z"))
        dlg._on_key_down(ev_other)
        assert ev_other.skipped is True

        # _adjust_current quando _bus() retorna None (linha 187)
        monkeypatch.setattr(dlg, "_bus", lambda: None)
        dlg._adjust_current(1)
    finally:
        if dlg is not None:
            dlg.Destroy()
        frame.Destroy()


# ---------------------------------------------------------------------------
# 8. ui_wx/dialogs/voice_filter_dialog.py
# ---------------------------------------------------------------------------
def test_voice_filter_dialog_missing_branches(monkeypatch) -> None:
    _ensure_wx_app()
    ctrl = _make_controller()
    frame = wx.Frame(None)
    dlg: Optional[vf_mod.VoiceFilterDialog] = None
    try:
        applied_4: List[tuple] = []

        def _legacy_4_args(g: int, a: int, l: int, c: int) -> None:
            applied_4.append((g, a, l, c))

        dlg = vf_mod.VoiceFilterDialog(
            frame,
            ctrl,
            tab_code="MY_VOICES",
            gender_idx=0,
            age_idx=0,
            lang_idx=0,
            cat_idx=0,
            default_lang_idx=0,
            on_apply=_legacy_4_args,
        )

        # _on_list_key_down: tecla comum -> Skip (linha 180) e Space -> _apply_and_close (linhas 176-179)
        ev_skip = _FakeKeyEvent(ord("Z"))
        dlg._on_list_key_down(ev_skip, dlg.gender_listbox, "Gênero", vf_mod.GENDER_FILTERS)
        assert ev_skip.skipped is True

        apply_calls: List[bool] = []
        orig_apply = dlg._apply_and_close
        monkeypatch.setattr(dlg, "_apply_and_close", lambda: apply_calls.append(True))
        dlg._on_list_key_down(_FakeKeyEvent(wx.WXK_SPACE), dlg.gender_listbox, "Gênero", vf_mod.GENDER_FILTERS)
        assert apply_calls == [True]

        # _on_char_hook: Enter focado em btn_cancel (skip 193-196) e Enter focado na lista (aplica 197-199)
        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: dlg.btn_cancel))
        ev_btn = _FakeKeyEvent(wx.WXK_RETURN)
        dlg._on_char_hook(ev_btn)
        assert ev_btn.skipped is True

        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: dlg.gender_listbox))
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_RETURN))
        assert len(apply_calls) == 2

        # _apply_and_close com callback legado de 4 argumentos (linhas 230-231)
        monkeypatch.setattr(dlg, "_apply_and_close", orig_apply)
        monkeypatch.setattr(dlg, "Close", lambda: True)
        dlg._apply_and_close()
        assert len(applied_4) == 1
    finally:
        if dlg is not None:
            dlg.Destroy()
        frame.Destroy()


# ---------------------------------------------------------------------------
# 9. ui_wx/dialogs/jump_dialog.py
# ---------------------------------------------------------------------------
def test_jump_dialog_missing_branches(monkeypatch) -> None:
    _ensure_wx_app()
    ctrl = _make_controller()
    frame = wx.Frame(None)
    dlg: Optional[jump_mod.JumpDirectDialog] = None
    try:
        jumped: List[Dict[str, Any]] = []
        dlg = jump_mod.JumpDirectDialog(frame, ctrl, on_jump=lambda t: jumped.append(t))

        # _focus_input (linha 119)
        dlg._focus_input()

        # _on_enter + _do_jump em modo modal (linhas 161, 180)
        end_codes: List[int] = []
        monkeypatch.setattr(dlg, "IsModal", lambda: True)
        monkeypatch.setattr(dlg, "EndModal", lambda c: end_codes.append(c))
        dlg.txt_input.SetValue("2")
        dlg._on_enter(wx.CommandEvent())
        assert jumped[-1]["mode"] == "line"
        assert end_codes == [wx.ID_OK]

        # _on_cancel_click em modo modal (linha 188) e _on_char_hook Escape (206-208)
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_ESCAPE))
        assert end_codes[-1] == wx.ID_CANCEL

        # _on_char_hook Enter em btn_cancel -> Skip (210-213) e Enter em txt_input -> _do_jump (214-216)
        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: dlg.btn_cancel))
        ev_cancel_btn = _FakeKeyEvent(wx.WXK_RETURN)
        dlg._on_char_hook(ev_cancel_btn)
        assert ev_cancel_btn.skipped is True

        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: dlg.txt_input))
        dlg.txt_input.SetValue("12.5s")
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_RETURN))
        assert jumped[-1]["mode"] == "time"
    finally:
        if dlg is not None:
            dlg.Destroy()
        frame.Destroy()


# ---------------------------------------------------------------------------
# 10. ui_wx/dialogs/generate_sfx_dialog.py
# ---------------------------------------------------------------------------
def test_generate_sfx_dialog_missing_branches(monkeypatch) -> None:
    _ensure_wx_app()
    ctrl = _make_controller()
    frame = wx.Frame(None)
    dlg: Optional[gen_sfx_mod.GenerateSfxDialog] = None
    try:
        dlg = gen_sfx_mod.GenerateSfxDialog(frame, ctrl, initial_prompt="Chuva leve")

        # _focus_prompt (linha 77)
        dlg._focus_prompt()

        # _on_generate_click quando já está gerando (linha 165) e _on_cancel_click gerando (219-220)
        dlg.is_generating = True
        dlg._on_generate_click(wx.CommandEvent())
        dlg._on_cancel_click(wx.CommandEvent())
        assert any("em andamento" in m for m in ctrl.speaker.spoken)
        dlg.is_generating = False

        # _finish_and_close quando janela não está viva (linha 213)
        monkeypatch.setattr(gen_sfx_mod, "is_window_alive", lambda _w: False)
        dlg._finish_and_close()
        monkeypatch.setattr(gen_sfx_mod, "is_window_alive", lambda _w: True)

        # _on_generate_click com exceção e caminho assíncrono (linhas 186, 200-201, 208)
        ctrl.run_generation_sync = False
        called_after: List[Any] = []
        monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: (called_after.append((fn, a, kw)), fn(*a, **kw)))
        monkeypatch.setattr(ctrl, "generate_sfx", lambda _p: (_ for _ in ()).throw(RuntimeError("api down")))
        monkeypatch.setattr(dlg, "_finish_and_close", lambda: None)

        class _InlineThread:
            def __init__(self, target, daemon=True) -> None:
                self._target = target

            def start(self) -> None:
                self._target()

        monkeypatch.setattr(gen_sfx_mod.threading, "Thread", _InlineThread)
        dlg._on_generate_click(wx.CommandEvent())
        assert any("Erro na geração de SFX: api down" in m for m in ctrl.speaker.spoken)
        dlg.is_generating = False

        # _on_char_hook: Escape (228-230) e Enter em btn_cancel -> Skip (234-235)
        cancels: List[bool] = []
        monkeypatch.setattr(dlg, "_on_cancel_click", lambda _e: cancels.append(True))
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_ESCAPE))
        assert cancels == [True]

        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: dlg.btn_cancel))
        ev_ret = _FakeKeyEvent(wx.WXK_RETURN)
        dlg._on_char_hook(ev_ret)
        assert ev_ret.skipped is True
    finally:
        if dlg is not None:
            dlg.Destroy()
        frame.Destroy()


# ---------------------------------------------------------------------------
# 11. ui_wx/dialogs/automation_keyframe_dialog.py
# ---------------------------------------------------------------------------
def test_automation_keyframe_dialog_missing_branches(monkeypatch) -> None:
    _ensure_wx_app()
    ctrl = _make_controller()
    frame = wx.Frame(None)
    dlg: Optional[auto_kf_mod.AutomationKeyframeDialog] = None
    try:
        # Constrói com lista de eventos vazia para cobrir linhas 123, 131, 154-155, 176
        monkeypatch.setattr(auto_kf_mod, "find_scene_events_at_cursor", lambda _p: [])
        dlg = auto_kf_mod.AutomationKeyframeDialog(frame, ctrl)
        assert dlg._current_event() is None
        assert dlg._apply_current_fields() is None
        assert any("Nenhum evento ancorado" in m for m in ctrl.speaker.spoken)
        dlg._on_preview()

        # _on_char_hook: P (229-231), Delete em list_kfs (233-235), Enter em btn_cancel (240) e tecla comum (244)
        previews: List[bool] = []
        removes: List[bool] = []
        monkeypatch.setattr(dlg, "_on_preview", lambda _e=None: previews.append(True))
        monkeypatch.setattr(dlg, "_on_remove", lambda _e=None: removes.append(True))

        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: dlg.list_kfs))
        dlg._on_char_hook(_FakeKeyEvent(ord("P")))
        assert previews == [True]

        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_DELETE))
        assert removes == [True]

        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: dlg.btn_cancel))
        ev_btn = _FakeKeyEvent(wx.WXK_RETURN)
        dlg._on_char_hook(ev_btn)
        assert ev_btn.skipped is True

        ev_other = _FakeKeyEvent(ord("Z"))
        dlg._on_char_hook(ev_other)
        assert ev_other.skipped is True
    finally:
        if dlg is not None:
            dlg.Destroy()
        frame.Destroy()


# ---------------------------------------------------------------------------
# 12. ui_wx/dialogs/fx_presets_dialog.py
# ---------------------------------------------------------------------------
def test_fx_presets_dialog_missing_branches(monkeypatch) -> None:
    _ensure_wx_app()
    ctrl = _make_controller()
    frame = wx.Frame(None)
    dlg: Optional[fx_mod.FxChainPresetsDialog] = None
    try:
        dlg = fx_mod.FxChainPresetsDialog(frame, ctrl, layer=StemLayer.VOICES)

        # _on_char_hook: Enter em btn_delete -> Skip (146-148), Enter em list_ctrl -> aplica (149-151), tecla comum -> Skip (152)
        applied: List[bool] = []
        orig_apply = dlg._apply_selected_and_close
        monkeypatch.setattr(dlg, "_apply_selected_and_close", lambda: applied.append(True))

        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: dlg.btn_delete))
        ev_btn = _FakeKeyEvent(wx.WXK_RETURN)
        dlg._on_char_hook(ev_btn)
        assert ev_btn.skipped is True

        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: dlg.list_ctrl))
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_RETURN))
        assert applied == [True]

        ev_other = _FakeKeyEvent(ord("Z"))
        dlg._on_char_hook(ev_other)
        assert ev_other.skipped is True

        # _on_list_key_down com auto-repeat em Delete (linha 157)
        del_calls: List[bool] = []
        orig_del = dlg._delete_selected
        monkeypatch.setattr(dlg, "_delete_selected", lambda: del_calls.append(True))
        dlg._on_list_key_down(_FakeKeyEvent(wx.WXK_DELETE, repeat=True))
        assert del_calls == []

        # _delete_selected e _apply_selected_and_close sem presets (linhas 193, 201-202)
        monkeypatch.setattr(dlg, "_delete_selected", orig_del)
        monkeypatch.setattr(dlg, "_apply_selected_and_close", orig_apply)
        dlg.presets = []
        dlg._delete_selected()

        closed: List[bool] = []
        monkeypatch.setattr(dlg, "_close_cancel", lambda: closed.append(True))
        dlg._apply_selected_and_close()
        assert closed == [True]
    finally:
        if dlg is not None:
            dlg.Destroy()
        frame.Destroy()
