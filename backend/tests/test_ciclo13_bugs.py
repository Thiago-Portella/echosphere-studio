from __future__ import annotations

import copy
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
    WordToken,
)
from ui_wx.dialogs.voice_catalog.community_list_mixin import CommunityListMixin
from ui_wx.dialogs.voice_catalog.community_paging_mixin import CommunityPagingMixin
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
        st.telemetry.set_enabled(orig_tel_enabled, reason="Teardown test_ciclo13_bugs")
        if orig_last_ptr is not None:
            st.project_service.kv_repo.set_config("last_project", orig_last_ptr)
        else:
            st.project_service.kv_repo.delete_config("last_project")


def _build_project_with_line(line_id: str = "ln-c13-1") -> ProjectModel:
    word = WordToken(id="w-c13-1", text="Teste", start_ms=0, end_ms=400)
    line = DialogueLine(
        id=line_id,
        speaker="ANA",
        text="Teste",
        start_ms=0,
        end_ms=400,
        words=[word],
    )
    return ProjectModel(
        id="proj-c13",
        title="Projeto Ciclo 13",
        acts=[Act(id="a13", title="Ato 1", scenes=[Scene(id="sc13", title="Cena 1", lines=[line])])],
        voice_cast={"ANA": VoiceCastMember(speaker="ANA", voice_id="v-ana-orig", voice_name="Ana Original")},
        selected_scene_id="sc13",
        selected_line_id=line_id,
        selected_word_id=word.id,
    )


class _ImmediateThread:
    def __init__(self, target, daemon: bool = True) -> None:
        self._target = target

    def start(self) -> None:
        self._target()


class _DummyCommunityDialog(CommunityPagingMixin, CommunityListMixin):
    def __init__(self, project: ProjectModel, target_line_id: str | None) -> None:
        self.controller = MagicMock()
        self.controller.project = project
        self.controller.state = bm.state
        self.comm_voices = [
            {
                "voice_id": "comm-v-101",
                "name": "Voz Comunidade 101",
                "public_owner_id": "pub-101",
                "is_favorited": False,
            }
        ]
        self.comm_selected_idx = 0
        self.comm_page = 0
        self.comm_page_size = 30
        self.comm_has_more = True
        self.comm_total_count = 60
        self._comm_loading_more = False
        self._comm_searching_async = False
        self._comm_search_seq = 0
        self._comm_load_token = 0
        self.comm_list_ctrl = MagicMock()
        self.my_search_input = SimpleNamespace(GetValue=lambda: "filtro")
        self.target_speaker = "ANA"
        self.target_line_id = target_line_id
        self.closed = False
        self.populate_calls = 0
        self.search_my_calls: list[tuple[str, bool]] = []

    def IsShown(self) -> bool:
        return True

    def _comm_query_params(self) -> dict:
        return {
            "q": "",
            "page_size": self.comm_page_size,
            "gender": "",
            "age": "",
            "language": "pt",
            "category": "",
            "sort_by": "recent",
        }

    def _populate_comm_list(self) -> None:
        self.populate_calls += 1

    def _search_my_voices(self, query: str, announce_res: bool = False) -> None:
        self.search_my_calls.append((query, announce_res))

    def _update_comm_pagination_ui(self) -> None:
        return None

    def _focus_comm_list(self) -> None:
        return None

    def _close_dialog(self, silent: bool = False) -> None:
        self.closed = True


class _DummyMyVoicesDialog(MyVoicesMixin):
    def __init__(self, target_line_id: str | None = None) -> None:
        self.controller = MagicMock()
        self.my_voices = [{"voice_id": "v-my-103", "voice_name": "Voz Conta 103"}]
        self.my_selected_idx = 0
        self.target_line_id = target_line_id
        self.closed_calls: list[bool] = []

    def _close_dialog(self, silent: bool = False) -> None:
        self.closed_calls.append(silent)


def test_bug_101_backend_prevalidates_as_layer_before_http_and_local_mutation(isolated_app_state) -> None:
    st = isolated_app_state
    st.elevenlabs._api_key = "sk_real_test"
    st.project = _build_project_with_line("ln-c13-1")

    for selected_line_id, expected_spoken, vid in (
        (None, "Nenhuma fala selecionada para anexar camada de voz.", "comm_v_101_none"),
        ("ln-inexistente", "Fala não encontrada no roteiro.", "comm_v_101_missing"),
    ):
        st.project.selected_line_id = selected_line_id
        fake_client = MagicMock()
        fake_client.__enter__.return_value = fake_client
        fake_client.__exit__.return_value = False

        with (
            patch("backend.services.elevenlabs_service.httpx.Client", return_value=fake_client),
            patch.object(st.elevenlabs, "_save_voice_favorites_state") as spy_save_favs,
        ):
            res_svc = st.elevenlabs.add_community_voice_to_account(
                project=st.project,
                public_owner_id="pub-101",
                voice_id=vid,
                new_name="Voz Sem Cota",
                target_speaker="ANA",
                as_layer=True,
            )
            assert res_svc["ok"] is False
            assert res_svc["spoken"] == expected_spoken
            assert fake_client.post.call_count == 0
            assert spy_save_favs.call_count == 0
            assert vid not in st.elevenlabs._local_added_voices
            assert vid not in st.elevenlabs._local_voice_favorites
            assert all(v.get("voice_id") != vid for v in st.elevenlabs.VOICE_CATALOG)

            res_route = bm.add_community_voice(
                bm.ElevenLabsCommunityAddRequest(
                    public_owner_id="pub-101",
                    voice_id=vid,
                    new_name="Voz Sem Cota",
                    target_speaker="ANA",
                    as_layer=True,
                    active_panel="COMMUNITY_VOICES",
                )
            )
            assert res_route["ok"] is False
            assert res_route["spoken"] == expected_spoken
            assert fake_client.post.call_count == 0
            assert spy_save_favs.call_count == 0
            assert vid not in st.elevenlabs._local_added_voices
            assert vid not in st.elevenlabs._local_voice_favorites
            assert all(v.get("voice_id") != vid for v in st.elevenlabs.VOICE_CATALOG)


def test_bug_101_ui_prevalidates_missing_line_and_syncs_catalog_on_append_layer_error(
    isolated_app_state,
) -> None:
    st = isolated_app_state
    st.project = _build_project_with_line("ln-c13-valid")

    # 1. target_line_id inexistente no projeto não chama bm.add_community_voice, mantém aberto e anuncia erro
    dlg_missing = _DummyCommunityDialog(st.project, target_line_id="ln-inexistente")
    with patch.object(bm, "add_community_voice") as spy_add:
        dlg_missing._add_comm_voice(as_layer=True)
    assert spy_add.call_count == 0
    assert dlg_missing.closed is False
    dlg_missing.controller.announce.assert_called_once_with("Fala não encontrada no roteiro.")

    # 2. target_line_id válido: add_community_voice ok=True e api_append_voice_layer ok=False sincroniza UI
    dlg_sync = _DummyCommunityDialog(st.project, target_line_id="ln-c13-valid")
    with (
        patch.object(
            bm,
            "add_community_voice",
            return_value={"ok": True, "voice_id": "comm-v-101", "spoken": "Adicionada à conta."},
        ),
        patch.object(
            bm,
            "api_append_voice_layer",
            return_value={"ok": False, "spoken": "Erro ao anexar camada."},
        ),
    ):
        dlg_sync._add_comm_voice(as_layer=True)
    assert dlg_sync.comm_voices[0]["is_favorited"] is True
    assert dlg_sync.populate_calls == 1
    assert dlg_sync.search_my_calls == [("filtro", False)]
    assert dlg_sync.controller._notify_state_change.call_count == 1
    assert dlg_sync.closed is False
    dlg_sync.controller.announce.assert_called_once_with("Erro ao anexar camada.")


def test_bug_102_load_more_clears_loading_flag_on_callafter_error_respecting_token(isolated_app_state) -> None:
    proj = _build_project_with_line("ln-c13-102")

    # 1. RuntimeError e AssertionError em wx.CallAfter resetam _comm_loading_more e permitem paginação subsequente
    for exc_cls in (RuntimeError, AssertionError):
        dlg = _DummyCommunityDialog(proj, target_line_id="ln-c13-102")
        with (
            patch("ui_wx.dialogs.voice_catalog.community_paging_mixin.threading.Thread", _ImmediateThread),
            patch(
                "ui_wx.dialogs.voice_catalog.community_paging_mixin.wx.CallAfter",
                side_effect=exc_cls("wx indisponível"),
            ),
            patch(
                "backend.main.get_community_voices",
                return_value={
                    "items": [{"voice_id": "comm-v-p2", "name": "Voz P2"}],
                    "has_more": True,
                    "page": 1,
                    "total_count": 60,
                },
            ),
        ):
            assert dlg.load_more_comm_voices(announce_res=False, sync=False) is True
            assert dlg._comm_loading_more is False

        with (
            patch("ui_wx.dialogs.voice_catalog.community_paging_mixin.is_window_alive", return_value=True),
            patch(
                "backend.main.get_community_voices",
                return_value={
                    "items": [{"voice_id": "comm-v-p2", "name": "Voz P2"}],
                    "has_more": False,
                    "page": 1,
                    "total_count": 2,
                },
            ),
        ):
            assert dlg.load_more_comm_voices(announce_res=False, sync=True) is True
            assert [v["voice_id"] for v in dlg.comm_voices] == ["comm-v-101", "comm-v-p2"]

    # 2. Se _comm_load_token foi incrementado antes da falha do worker antigo, o except obsoleto não limpa a flag
    dlg_stale = _DummyCommunityDialog(proj, target_line_id="ln-c13-102")

    def _stale_call_after(_fn):
        dlg_stale._comm_load_token += 1
        raise RuntimeError("worker obsoleto")

    with (
        patch("ui_wx.dialogs.voice_catalog.community_paging_mixin.threading.Thread", _ImmediateThread),
        patch("ui_wx.dialogs.voice_catalog.community_paging_mixin.wx.CallAfter", side_effect=_stale_call_after),
        patch(
            "backend.main.get_community_voices",
            return_value={
                "items": [{"voice_id": "comm-v-stale", "name": "Voz Stale"}],
                "has_more": True,
                "page": 1,
                "total_count": 60,
            },
        ),
    ):
        assert dlg_stale.load_more_comm_voices(announce_res=False, sync=False) is True
        assert dlg_stale._comm_loading_more is True


def test_bug_103_append_my_voice_layer_announces_when_no_target_line() -> None:
    dlg = _DummyMyVoicesDialog(target_line_id=None)
    with patch.object(bm, "api_append_voice_layer") as spy_append:
        dlg._append_my_voice_layer()
    assert spy_append.call_count == 0
    dlg.controller.announce.assert_called_once_with("Nenhuma fala selecionada para anexar camada de voz.")
    assert dlg.closed_calls == []
    assert dlg.controller._notify_state_change.call_count == 0
