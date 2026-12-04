from __future__ import annotations

import copy
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
import pytest

import backend.main as bm
from backend.models.project import StemLayer
from backend.services.voice_favorites_service import delete_voice_from_account
from ui_wx.panels.vst_rack.vst_chain_actions import clear_current_chain


@pytest.fixture()
def isolated_app_state():
    orig_project = copy.deepcopy(bm.state.project)
    orig_undo = copy.deepcopy(bm.state.undo_stack)
    orig_redo = copy.deepcopy(bm.state.redo_stack)
    orig_catalog = copy.deepcopy(bm.state.elevenlabs.VOICE_CATALOG)
    orig_api_key = bm.state.elevenlabs._api_key
    orig_favs = copy.deepcopy(bm.state.elevenlabs._local_voice_favorites)
    orig_unfav = copy.deepcopy(bm.state.elevenlabs._local_voice_unfavorited)
    orig_added = copy.deepcopy(bm.state.elevenlabs._local_added_voices)
    orig_live_cache = copy.deepcopy(bm.state.elevenlabs._live_voices_cache)
    try:
        yield bm.state
    finally:
        bm.state.project = orig_project
        bm.state.undo_stack[:] = orig_undo
        bm.state.redo_stack[:] = orig_redo
        bm.state.elevenlabs.VOICE_CATALOG[:] = orig_catalog
        bm.state.elevenlabs._api_key = orig_api_key
        bm.state.elevenlabs._local_voice_favorites = orig_favs
        bm.state.elevenlabs._local_voice_unfavorited = orig_unfav
        bm.state.elevenlabs._local_added_voices = orig_added
        bm.state.elevenlabs._live_voices_cache = orig_live_cache


def _mock_httpx_client_post(return_resp=None, side_effect=None):
    client_inst = MagicMock()
    if side_effect is not None:
        client_inst.post.side_effect = side_effect
    else:
        client_inst.post.return_value = return_resp
    cm = MagicMock()
    cm.__enter__.return_value = client_inst
    cm.__exit__.return_value = False
    return cm


def _mock_httpx_client_delete(return_resp=None, side_effect=None):
    client_inst = MagicMock()
    if side_effect is not None:
        client_inst.delete.side_effect = side_effect
    else:
        client_inst.delete.return_value = return_resp
    cm = MagicMock()
    cm.__enter__.return_value = client_inst
    cm.__exit__.return_value = False
    return cm


def test_bug_020_create_designed_voice_fails_on_http_and_network_errors(isolated_app_state) -> None:
    svc = isolated_app_state.elevenlabs
    svc._api_key = "sk_live_test"
    proj = isolated_app_state.project
    speaker = "NARRADOR"
    orig_cast = copy.deepcopy(proj.voice_cast.get(speaker))
    orig_ids = {v["voice_id"] for v in svc.VOICE_CATALOG}

    for status in (500, 422):
        resp = MagicMock(status_code=status, text="upstream error")
        with patch("backend.services.elevenlabs.voice_design_save_mixin._httpx_mod") as mod_fn:
            mod_fn.return_value.Client.return_value = _mock_httpx_client_post(return_resp=resp)
            res = svc.create_designed_voice(
                proj,
                generated_voice_id="gen_abc",
                voice_name="Voz Teste",
                voice_description="Deep voice",
                target_speaker=speaker,
            )
        assert res["ok"] is False
        assert not any(v["voice_id"].startswith("des_perm_") for v in svc.VOICE_CATALOG if v["voice_id"] not in orig_ids)
        assert proj.voice_cast.get(speaker) == orig_cast

    with patch("backend.services.elevenlabs.voice_design_save_mixin._httpx_mod") as mod_fn:
        mod_fn.return_value.Client.return_value = _mock_httpx_client_post(
            side_effect=httpx.ConnectError("offline")
        )
        res_net = svc.create_designed_voice(
            proj,
            generated_voice_id="gen_abc",
            voice_name="Voz Rede",
            voice_description="Deep voice",
            target_speaker=speaker,
        )
    assert res_net["ok"] is False
    assert not any(v["voice_id"].startswith("des_perm_") for v in svc.VOICE_CATALOG if v["voice_id"] not in orig_ids)
    assert proj.voice_cast.get(speaker) == orig_cast


def test_bug_021_api_update_scene_atomic_acoustic_fields_and_single_undo(isolated_app_state) -> None:
    sc = isolated_app_state.project.acts[0].scenes[0]
    orig_title = sc.title
    orig_xfade = sc.crossfade_ms
    orig_wet = sc.reverb_wet_pct
    orig_spill = sc.spillover_tail_ms
    orig_intro = sc.intro_preroll_ms
    orig_outro = sc.outro_postroll_ms
    orig_ir = sc.custom_ir_path
    orig_bridge = sc.music_bridge

    with patch.object(bm.state, "auto_save") as mock_save:
        res = bm.api_update_scene(
            bm.SceneUpdateRequest(
                scene_id=sc.id,
                title="Cena IR Atualizada",
                crossfade_ms=25000,
                reverb_wet_pct=42.5,
                spillover_tail_ms=1500,
                intro_preroll_ms=1200,
                outro_postroll_ms=900,
                custom_ir_path="assets/ir/hall.wav",
                music_bridge=True,
            )
        )
    assert res["ok"] is True
    assert mock_save.call_count == 1
    sc_dump = res["scene"]
    assert sc_dump["title"] == "Cena IR Atualizada"
    assert sc_dump["crossfade_ms"] == 25000
    assert sc_dump["reverb_wet_pct"] == pytest.approx(42.5)
    assert sc_dump["spillover_tail_ms"] == 1500
    assert sc_dump["intro_preroll_ms"] == 1200
    assert sc_dump["outro_postroll_ms"] == 900
    assert sc_dump["custom_ir_path"] == "assets/ir/hall.wav"
    assert sc_dump["music_bridge"] is True

    with patch.object(bm.state, "auto_save"):
        bm.api_project_undo()
    sc_after = bm.state.project.acts[0].scenes[0]
    assert sc_after.title == orig_title
    assert sc_after.crossfade_ms == orig_xfade
    assert sc_after.reverb_wet_pct == orig_wet
    assert sc_after.spillover_tail_ms == orig_spill
    assert sc_after.intro_preroll_ms == orig_intro
    assert sc_after.outro_postroll_ms == orig_outro
    assert sc_after.custom_ir_path == orig_ir
    assert sc_after.music_bridge == orig_bridge


def test_bug_024_delete_voice_preserves_local_state_on_remote_failure(isolated_app_state) -> None:
    svc = isolated_app_state.elevenlabs
    svc._api_key = "sk_live_test"
    custom_vid = "custom_voice_keep_024"
    svc.VOICE_CATALOG.append({"voice_id": custom_vid, "voice_name": "Voz Custom", "category": "generated"})
    svc._local_voice_favorites[custom_vid] = 123456

    resp_500 = MagicMock(status_code=500, text="server error")
    with patch("backend.services.voice_favorites_service.httpx.Client", return_value=_mock_httpx_client_delete(return_resp=resp_500)):
        res_http = delete_voice_from_account(svc, isolated_app_state.project, custom_vid, "Voz Custom")
    assert res_http["ok"] is False
    assert res_http["removed_from_account"] is False
    assert res_http["api_deleted"] is False
    assert any(v["voice_id"] == custom_vid for v in svc.VOICE_CATALOG)
    assert custom_vid in svc._local_voice_favorites

    with patch("backend.services.voice_favorites_service.httpx.Client", return_value=_mock_httpx_client_delete(side_effect=httpx.ConnectError("down"))):
        res_net = delete_voice_from_account(svc, isolated_app_state.project, custom_vid, "Voz Custom")
    assert res_net["ok"] is False
    assert res_net["removed_from_account"] is False
    assert res_net["api_deleted"] is False
    assert any(v["voice_id"] == custom_vid for v in svc.VOICE_CATALOG)
    assert custom_vid in svc._local_voice_favorites


def test_bug_025_add_community_voice_fails_cleanly_on_http_and_timeout(isolated_app_state) -> None:
    svc = isolated_app_state.elevenlabs
    svc._api_key = "sk_live_test"
    proj = isolated_app_state.project
    speaker = "NARRADOR"
    orig_cast = copy.deepcopy(proj.voice_cast.get(speaker))
    comm_vid = "comm_voice_fail_025"

    resp_500 = MagicMock(status_code=500, text="internal error")
    with patch("backend.services.elevenlabs.community_voice_add_mixin._httpx_mod") as mod_fn:
        mod_fn.return_value.Client.return_value = _mock_httpx_client_post(return_resp=resp_500)
        res_500 = svc.add_community_voice_to_account(
            proj,
            public_owner_id="owner_1",
            voice_id=comm_vid,
            new_name="Voz Comunidade",
            target_speaker=speaker,
        )
    assert res_500["ok"] is False
    assert comm_vid not in svc._local_added_voices
    assert not any(v["voice_id"] == comm_vid for v in svc.VOICE_CATALOG)
    assert proj.voice_cast.get(speaker) == orig_cast

    with patch("backend.services.elevenlabs.community_voice_add_mixin._httpx_mod") as mod_fn:
        mod_fn.return_value.Client.return_value = _mock_httpx_client_post(
            side_effect=httpx.TimeoutException("timeout")
        )
        res_to = svc.add_community_voice_to_account(
            proj,
            public_owner_id="owner_1",
            voice_id=comm_vid,
            new_name="Voz Comunidade",
            target_speaker=speaker,
        )
    assert res_to["ok"] is False
    assert comm_vid not in svc._local_added_voices
    assert not any(v["voice_id"] == comm_vid for v in svc.VOICE_CATALOG)
    assert proj.voice_cast.get(speaker) == orig_cast


def test_bug_026_metadata_command_accepts_accented_keys(isolated_app_state) -> None:
    proj = isolated_app_state.project
    with patch.object(bm.state, "auto_save"):
        res = bm.state.cmd_parser.execute(
            '/metadados título="A Taverna" série="Corvo" episódio=3',
            proj,
        )
    assert res["ok"] is True
    assert proj.title == "A Taverna"
    assert proj.settings.publication_series == "Corvo"
    assert proj.settings.publication_episode == 3


def test_bug_027_scene_rename_command_validates_and_supports_undo(isolated_app_state) -> None:
    proj = isolated_app_state.project
    orig_scene_count = len(proj.acts[0].scenes)
    with patch.object(bm.state.cmd_parser, "_resolve_context", return_value=(None, None, None)):
        res_invalid = bm.state.cmd_parser.execute("/cena renomear Sem Cena", proj)
    assert res_invalid["ok"] is False
    assert len(proj.acts[0].scenes) == orig_scene_count

    sc = proj.acts[0].scenes[0]
    proj.selected_scene_id = sc.id
    orig_title = sc.title
    with patch.object(bm.state, "auto_save"):
        res_ok = bm.state.cmd_parser.execute("/cena renomear A Emboscada", proj)
    assert res_ok["ok"] is True
    assert bm.state.project.acts[0].scenes[0].title == "A Emboscada"

    with patch.object(bm.state, "auto_save"):
        bm.api_project_undo()
    assert bm.state.project.acts[0].scenes[0].title == orig_title


def test_bug_031_clear_current_chain_is_atomic_single_undo_and_autosave(isolated_app_state) -> None:
    catalog = bm.state.audio_engine.vst_host.scan_available_plugins()
    plugin_ids = [p["plugin_id"] for p in catalog[:3]]
    assert len(plugin_ids) == 3

    with patch.object(bm.state, "auto_save"):
        for pid in plugin_ids:
            bm.add_plugin_to_layer(
                bm.AddPluginRequest(layer=StemLayer.VOICES, plugin_id=pid, target_type="BUS", target_id="VOICES")
            )

    bus_chain = bm.state.project.stems[StemLayer.VOICES].fx_chain
    added_ids = [p.instance_id for p in bus_chain]
    assert len(added_ids) >= 3
    undo_before = len(bm.state.undo_stack)

    panel = SimpleNamespace(
        current_chain=bus_chain,
        current_layer=StemLayer.VOICES,
        current_target=SimpleNamespace(target_type="BUS", target_id="VOICES", speaker=None, label="Vozes"),
        selected_plugin_idx=1,
        selected_param_idx=1,
        controller=MagicMock(),
        _selected_line_ids_for_target=lambda _tgt: None,
        sync_from_project=MagicMock(),
    )

    with patch.object(bm.state, "auto_save") as mock_save:
        clear_current_chain(panel)

    assert len(bm.state.project.stems[StemLayer.VOICES].fx_chain) == 0
    assert len(bm.state.undo_stack) == undo_before + 1
    assert mock_save.call_count == 1

    with patch.object(bm.state, "auto_save"):
        bm.api_project_undo()
    restored_ids = [p.instance_id for p in bm.state.project.stems[StemLayer.VOICES].fx_chain]
    assert restored_ids == added_ids
