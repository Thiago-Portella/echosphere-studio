from __future__ import annotations

import copy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

import backend.main as bm
from backend.models.project import (
    Act,
    DialogueLine,
    ProjectModel,
    Scene,
    VoiceCastMember,
    VoiceTrack,
    WordToken,
)
from ui_wx.dialogs.voice_catalog.community_list_mixin import CommunityListMixin
from ui_wx.dialogs.voice_catalog.community_paging_mixin import CommunityPagingMixin
from ui_wx.dialogs.voice_catalog.community_search_mixin import CommunitySearchMixin
from ui_wx.dialogs.voice_catalog.my_voices_mixin import MyVoicesMixin


@pytest.fixture()
def isolated_app_state():
    st = bm.state
    if getattr(st, "_persistence_worker", None) is not None:
        st._persistence_worker.flush()
    orig_project = copy.deepcopy(st.project)
    orig_path = st.current_project_path
    orig_svc_path = st.project_service.current_project_path
    orig_last_ptr = st.project_service.load_last_project_pointer()
    orig_undo = copy.deepcopy(st.undo_stack)
    orig_redo = copy.deepcopy(st.redo_stack)
    orig_tel_enabled = st.telemetry.enabled
    orig_api_key = st.elevenlabs._api_key
    orig_catalog = copy.deepcopy(st.elevenlabs.VOICE_CATALOG)
    orig_local_added = copy.deepcopy(st.elevenlabs._local_added_voices)
    orig_local_favs = copy.deepcopy(st.elevenlabs._local_voice_favorites)
    orig_local_unfavs = set(st.elevenlabs._local_voice_unfavorited)
    try:
        st.elevenlabs._api_key = ""
        yield st
    finally:
        if getattr(st, "_persistence_worker", None) is not None:
            st._persistence_worker.flush()
        st.project = orig_project
        st.current_project_path = orig_path
        st.project_service.current_project_path = orig_svc_path
        st.undo_stack[:] = orig_undo
        st.redo_stack[:] = orig_redo
        st.elevenlabs._api_key = orig_api_key
        st.elevenlabs.VOICE_CATALOG[:] = orig_catalog
        st.elevenlabs._local_added_voices.clear()
        st.elevenlabs._local_added_voices.update(orig_local_added)
        st.elevenlabs._local_voice_favorites.clear()
        st.elevenlabs._local_voice_favorites.update(orig_local_favs)
        st.elevenlabs._local_voice_unfavorited.clear()
        st.elevenlabs._local_voice_unfavorited.update(orig_local_unfavs)
        st.telemetry.set_enabled(orig_tel_enabled, reason="Teardown test_ciclo12_bugs")
        if orig_last_ptr is not None:
            st.project_service.kv_repo.set_config("last_project", orig_last_ptr)
        else:
            st.project_service.kv_repo.delete_config("last_project")


class _ImmediateThread:
    def __init__(self, target, daemon: bool = True) -> None:
        self._target = target

    def start(self) -> None:
        self._target()


class _FakeTimer:
    def __init__(self) -> None:
        self.running = False

    def IsRunning(self) -> bool:
        return self.running

    def Stop(self) -> None:
        self.running = False


class _DummyCommunityDialog(CommunitySearchMixin, CommunityPagingMixin, CommunityListMixin):
    def __init__(self, target_speaker: str = "ANA", target_line_id: str | None = "ln-100") -> None:
        self.controller = MagicMock()
        self.comm_search_input = SimpleNamespace(GetValue=lambda: "teste")
        self.comm_gender_idx = 0
        self.comm_age_idx = 0
        self.comm_lang_idx = 0
        self.comm_cat_idx = 0
        self.comm_sort_idx = 0
        self.comm_page_size = 30
        self.comm_voices = [{"voice_id": "v-init", "name": "Inicial", "public_owner_id": "pub-0"}]
        self.comm_has_more = True
        self.comm_page = 0
        self.comm_total_count = 60
        self.comm_selected_idx = 0
        self._comm_debounce_timer = _FakeTimer()
        self._comm_search_seq = 0
        self._comm_load_token = 0
        self._comm_loading_more = False
        self._comm_searching_async = False
        self.target_speaker = target_speaker
        self.target_line_id = target_line_id
        self.closed = False
        self.prompted = False

    def IsShown(self) -> bool:
        return True

    def _populate_comm_list(self) -> None:
        return None

    def _update_comm_pagination_ui(self) -> None:
        return None

    def _focus_comm_list(self) -> None:
        return None

    def _maybe_prompt_post_voice_change(self, *_a, **_kw) -> bool:
        self.prompted = True
        return False

    def _close_dialog(self, silent: bool = False) -> None:
        self.closed = True


class _DummyMyVoicesDialog(MyVoicesMixin):
    def __init__(self, target_line_id: str | None = "ln-99") -> None:
        self.controller = MagicMock()
        self.my_voices = [{"voice_id": "v-my-1", "voice_name": "Narradora Clara"}]
        self.my_selected_idx = 0
        self.target_line_id = target_line_id
        self.closed_calls: list[bool] = []

    def _close_dialog(self, silent: bool = False) -> None:
        self.closed_calls.append(silent)


def test_bug_098_async_search_blocks_load_more_and_recovers_on_callafter_error() -> None:
    dlg = _DummyCommunityDialog()
    pending_cbs: list = []

    with (
        patch("ui_wx.dialogs.voice_catalog.community_search_mixin.threading.Thread", _ImmediateThread),
        patch("ui_wx.dialogs.voice_catalog.community_paging_mixin.threading.Thread", _ImmediateThread),
        patch(
            "ui_wx.dialogs.voice_catalog.community_search_mixin.wx.CallAfter",
            side_effect=lambda fn: pending_cbs.append(fn),
        ),
        patch("ui_wx.dialogs.voice_catalog.community_search_mixin.is_window_alive", return_value=True),
        patch("ui_wx.dialogs.voice_catalog.community_paging_mixin.is_window_alive", return_value=True),
        patch(
            "backend.main.get_community_voices",
            return_value={
                "items": [{"voice_id": "v-new", "name": "Nova"}],
                "has_more": True,
                "page": 0,
                "total_count": 60,
            },
        ),
    ):
        # 1. Busca assíncrona em voo impede paginação concorrente
        dlg._trigger_comm_search_async(announce_res=False)
        assert dlg._comm_searching_async is True
        assert len(pending_cbs) == 1
        assert dlg.load_more_comm_voices(announce_res=False, sync=False) is False
        assert len(pending_cbs) == 1

        # Ao concluir _apply_ui, _comm_searching_async volta para False
        pending_cbs.pop(0)()
        assert dlg._comm_searching_async is False
        assert [v["voice_id"] for v in dlg.comm_voices] == ["v-new"]

    # 2. Exceção em wx.CallAfter limpa _comm_searching_async sem travar futuras paginações
    dlg2 = _DummyCommunityDialog()
    with (
        patch("ui_wx.dialogs.voice_catalog.community_search_mixin.threading.Thread", _ImmediateThread),
        patch("ui_wx.dialogs.voice_catalog.community_search_mixin.wx.CallAfter", side_effect=RuntimeError("no app")),
        patch(
            "backend.main.get_community_voices",
            return_value={
                "items": [{"voice_id": "v-next", "name": "Proxima"}],
                "has_more": True,
                "page": 0,
                "total_count": 60,
            },
        ),
    ):
        dlg2._trigger_comm_search_async(announce_res=False)
        assert dlg2._comm_searching_async is False

    # Paginação futura volta a funcionar normalmente após a recuperação
    with (
        patch("ui_wx.dialogs.voice_catalog.community_paging_mixin.is_window_alive", return_value=True),
        patch(
            "backend.main.get_community_voices",
            return_value={
                "items": [{"voice_id": "v-p2", "name": "Pagina 2"}],
                "has_more": False,
                "page": 1,
                "total_count": 2,
            },
        ),
    ):
        assert dlg2.load_more_comm_voices(announce_res=False, sync=True) is True
        assert [v["voice_id"] for v in dlg2.comm_voices] == ["v-init", "v-p2"]


def test_bug_098_stale_load_token_aborts_apply_batch_for_same_search_seq() -> None:
    dlg = _DummyCommunityDialog()
    pending_page_cbs: list = []

    with (
        patch("ui_wx.dialogs.voice_catalog.community_paging_mixin.threading.Thread", _ImmediateThread),
        patch(
            "ui_wx.dialogs.voice_catalog.community_paging_mixin.wx.CallAfter",
            side_effect=lambda fn: pending_page_cbs.append(fn),
        ),
        patch("ui_wx.dialogs.voice_catalog.community_paging_mixin.is_window_alive", return_value=True),
        patch(
            "backend.main.get_community_voices",
            return_value={
                "items": [{"voice_id": "v-stale-batch", "name": "Lote Velho"}],
                "has_more": False,
                "page": 5,
                "total_count": 99,
            },
        ),
    ):
        assert dlg.load_more_comm_voices(announce_res=False, sync=False) is True
        assert len(pending_page_cbs) == 1
        same_seq = dlg._comm_search_seq

        # _apply_comm_results para o mesmo _comm_search_seq invalida o _comm_load_token anterior
        dlg._apply_comm_results(
            "teste",
            [{"voice_id": "v-applied", "name": "Aplicada"}],
            announce_res=False,
            has_more=True,
            page=0,
            total_count=40,
        )
        assert dlg._comm_search_seq == same_seq
        assert dlg._comm_loading_more is False

        # Callback atrasado com load_token anterior deve ser abortado sem corromper o estado
        pending_page_cbs.pop(0)()
        assert [v["voice_id"] for v in dlg.comm_voices] == ["v-applied"]
        assert dlg.comm_page == 0
        assert dlg.comm_has_more is True


def test_bug_099_append_my_voice_layer_respects_ok_flag() -> None:
    # 1. Falha (ok=False): anuncia erro, mantém diálogo aberto e não notifica mudança de estado
    dlg_fail = _DummyMyVoicesDialog()
    with patch.object(
        bm,
        "api_append_voice_layer",
        return_value={"ok": False, "spoken": "Fala não encontrada no roteiro."},
    ):
        dlg_fail._append_my_voice_layer()
    dlg_fail.controller.announce.assert_called_once_with("Fala não encontrada no roteiro.")
    assert dlg_fail.controller._notify_state_change.call_count == 0
    assert dlg_fail.closed_calls == []

    # 2. Falha sem spoken explícito usa mensagem padrão
    dlg_fail_empty = _DummyMyVoicesDialog()
    with patch.object(bm, "api_append_voice_layer", return_value={"ok": False}):
        dlg_fail_empty._append_my_voice_layer()
    dlg_fail_empty.controller.announce.assert_called_once_with("Falha ao anexar camada de voz na fala.")
    assert dlg_fail_empty.controller._notify_state_change.call_count == 0
    assert dlg_fail_empty.closed_calls == []

    # 3. Sucesso explícito (ok=True) e dict legado sem chave "ok" fecham e notificam estado
    for payload in (
        {"ok": True, "spoken": "Camada adicionada."},
        {"spoken": "Camada adicionada legado."},
    ):
        dlg_ok = _DummyMyVoicesDialog()
        with patch.object(bm, "api_append_voice_layer", return_value=payload):
            dlg_ok._append_my_voice_layer()
        assert dlg_ok.controller._notify_state_change.call_count == 1
        assert dlg_ok.closed_calls == [True]
        dlg_ok.controller.announce.assert_called_once_with(payload["spoken"])


def test_bug_100_community_layer_integrated_single_track_and_error_guards(isolated_app_state) -> None:
    st = isolated_app_state
    w1 = WordToken(id="w-c12-1", text="Eco", start_ms=0, end_ms=500)
    primary_trk = VoiceTrack(
        id="trk-c12-orig",
        voice_id="v-ana-orig",
        voice_name="Ana Original",
        speaker="ANA",
        label="Principal",
        enabled=True,
    )
    ln = DialogueLine(
        id="ln-c12-1",
        speaker="ANA",
        text="Eco",
        start_ms=0,
        end_ms=500,
        active_track_id=primary_trk.id,
        voice_tracks=[primary_trk],
        words=[w1],
    )
    st.project = ProjectModel(
        id="proj-c12-100",
        title="Teste Ciclo 12",
        acts=[Act(id="a12", title="Ato 1", scenes=[Scene(id="sc12", title="Cena 1", lines=[ln])])],
        voice_cast={"ANA": VoiceCastMember(speaker="ANA", voice_id="v-ana-orig", voice_name="Ana Original")},
        selected_scene_id="sc12",
        selected_line_id=ln.id,
        selected_word_id=w1.id,
    )
    created_cache_wavs: list[Path] = []
    try:
        # 1. Sem target_line_id na UI: anuncia erro explícito e não chama add_community_voice nem fecha
        dlg_no_line = _DummyCommunityDialog(target_speaker="ANA", target_line_id=None)
        dlg_no_line.comm_voices = [{"voice_id": "comm_v_100", "name": "Voz Camada 100", "public_owner_id": "pub-100"}]
        with patch.object(bm, "add_community_voice") as spy_add:
            dlg_no_line._add_comm_voice(as_layer=True)
        assert spy_add.call_count == 0
        assert dlg_no_line.closed is False
        dlg_no_line.controller.announce.assert_called_once()

        # 2. Fluxo integrado real sem mock duplo: cria exatamente 1 nova VoiceTrack (total 2) e preserva voice_cast["ANA"]
        initial_tracks = len(ln.voice_tracks)
        dlg = _DummyCommunityDialog(target_speaker="ANA", target_line_id=ln.id)
        dlg.comm_voices = [{"voice_id": "comm_v_100", "name": "Voz Camada 100", "public_owner_id": "pub-100"}]
        with patch.object(st, "auto_save"):
            dlg._add_comm_voice(as_layer=True)
        for trk in ln.voice_tracks:
            if trk.audio_file_path:
                created_cache_wavs.append(Path(trk.audio_file_path))
        assert len(ln.voice_tracks) == initial_tracks + 1
        added_tracks = [t for t in ln.voice_tracks if t.voice_id == "comm_v_100"]
        assert len(added_tracks) == 1
        assert st.project.voice_cast["ANA"].voice_id == "v-ana-orig"
        assert dlg.closed is True
        assert dlg.controller._notify_state_change.call_count == 1

        # 3. Serviço direto com as_layer=True e selected_line_id=None retorna ok=False sem chamar cycle_speaker_voice
        st.project.selected_line_id = None
        with patch.object(st.elevenlabs, "cycle_speaker_voice") as spy_cycle:
            res_no_sel = st.elevenlabs.add_community_voice_to_account(
                project=st.project,
                public_owner_id="pub-100",
                voice_id="comm_v_101",
                new_name="Voz Sem Fala",
                target_speaker="ANA",
                as_layer=True,
            )
        assert res_no_sel["ok"] is False
        assert spy_cycle.call_count == 0
        assert st.project.voice_cast["ANA"].voice_id == "v-ana-orig"

        # 4. Serviço direto propagando falha interna de append_voice_layer
        st.project.selected_line_id = ln.id
        with patch.object(
            st.elevenlabs,
            "append_voice_layer",
            return_value={"ok": False, "spoken": "Erro simulado ao sintetizar camada."},
        ):
            res_fail_layer = st.elevenlabs.add_community_voice_to_account(
                project=st.project,
                public_owner_id="pub-100",
                voice_id="comm_v_102",
                new_name="Voz Falha Camada",
                target_speaker="ANA",
                as_layer=True,
            )
        assert res_fail_layer["ok"] is False
        assert res_fail_layer["spoken"] == "Erro simulado ao sintetizar camada."
    finally:
        for wav_p in created_cache_wavs:
            st.audio_engine._wav_ram_cache.pop(str(wav_p), None)
            if wav_p.exists() and wav_p.parent == st.elevenlabs.cache_dir:
                wav_p.unlink(missing_ok=True)
