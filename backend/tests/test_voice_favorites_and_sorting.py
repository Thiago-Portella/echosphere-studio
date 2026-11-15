# Role: controller
"""Testes automatizados 1-para-1 da Spec 0006 (Favoritar/Remover Vozes da Conta e Ordenação por Data)."""
from __future__ import annotations

import os
import wx
import backend.main as bm
from backend.services.voice_catalog_policy import (
    MY_VOICE_SORT_OPTIONS,
    COMMUNITY_VOICE_SORT_OPTIONS,
    sort_my_voices,
    sort_community_voices,
)
from ui_wx.controller import StudioController
from ui_wx.dialogs.voice_catalog_dialog import VoiceCatalogDialog


def test_concrete_usage_example_spec_0006(monkeypatch) -> None:
    """Executa literalmente o snippet do Exemplo Concreto de Uso aprovado na Behaviour Spec 0006."""
    monkeypatch.setattr(bm.state.elevenlabs, "_api_key", "")
    bm.state.elevenlabs.clear_local_voice_favorites_for_test()

    # 1. Busca em Minhas Vozes com ordenação padrão pelas salvas mais recentemente ("recent")
    res_recent = bm.search_elevenlabs_voices(q="", sort_by="recent", active_panel="VOICE_EXPLORER")
    assert res_recent["ok"] is True
    assert res_recent["sort_by"] == "recent"

    # 2. Favoritar / Adicionar voz da comunidade apenas na conta (sem escalar personagem)
    fav_add = bm.toggle_elevenlabs_voice_favorite(
        bm.ElevenLabsVoiceFavoriteToggleRequest(
            voice_id="comm_v_01_nordic",
            voice_name="Ragnar (Guerreiro Nórdico)",
            public_owner_id="pub_owner_nfkd_001",
            tab="COMMUNITY",
            active_panel="COMMUNITY_VOICES",
        )
    )
    assert fav_add["ok"] is True
    assert fav_add["is_favorited"] is True

    # 3. Desfavoritar / Remover voz da conta pelo mesmo comando de alternância
    fav_rem = bm.toggle_elevenlabs_voice_favorite(
        bm.ElevenLabsVoiceFavoriteToggleRequest(
            voice_id=fav_add["voice_id"],
            voice_name="Ragnar (Guerreiro Nórdico)",
            public_owner_id="pub_owner_nfkd_001",
            tab="MY_VOICES",
            active_panel="VOICE_EXPLORER",
        )
    )
    assert fav_rem["ok"] is True
    assert fav_rem["is_favorited"] is False


def test_scenario_1_default_recent_sort_in_my_voices(monkeypatch) -> None:
    """Cenário 1: Ordenação padrão pelas vozes salvas mais recentemente primeiro em Minhas Vozes."""
    monkeypatch.setattr(bm.state.elevenlabs, "_api_key", "")
    bm.state.elevenlabs.clear_local_voice_favorites_for_test()

    sample_voices = [
        {
            "voice_id": "v_old",
            "voice_name": "Voz Antiga [Biblioteca Pro]",
            "category": "professional",
            "saved_at_unix": 1700000100,
            "is_favorited": True,
        },
        {
            "voice_id": "v_premade",
            "voice_name": "George (Oficial)",
            "category": "premade",
            "saved_at_unix": 0,
            "is_favorited": False,
        },
        {
            "voice_id": "v_newest",
            "voice_name": "Pai Wesley [Biblioteca Pro]",
            "category": "professional",
            "saved_at_unix": 1794306765,
            "is_favorited": True,
        },
        {
            "voice_id": "v_mid",
            "voice_name": "Carol [Biblioteca Pro]",
            "category": "professional",
            "saved_at_unix": 1793934817,
            "is_favorited": True,
        },
    ]
    ordered = sort_my_voices(sample_voices, sort_by="recent")
    assert [v["voice_id"] for v in ordered[:3]] == ["v_newest", "v_mid", "v_old"]


def test_scenario_2_toggle_favorite_in_community_without_closing_or_casting(monkeypatch) -> None:
    """Cenário 2: Alternar favorito na Comunidade (F7/Alt+F) adiciona/remove da conta sem escalar o personagem."""
    monkeypatch.setattr(bm.state.elevenlabs, "_api_key", "")
    bm.state.elevenlabs.clear_local_voice_favorites_for_test()

    cast_before = bm.state.project.voice_cast.get("NARRADOR")
    voice_id_before = cast_before.voice_id if cast_before else ""

    res1 = bm.toggle_elevenlabs_voice_favorite(
        bm.ElevenLabsVoiceFavoriteToggleRequest(
            voice_id="comm_v_02_witch",
            voice_name="Morgana (Feiticeira das Sombras)",
            public_owner_id="pub_owner_nfkd_002",
            tab="COMMUNITY",
            active_panel="COMMUNITY_VOICES",
        )
    )
    assert res1["ok"] is True
    assert res1["is_favorited"] is True
    assert res1["action"] in ("ADDED_TO_ACCOUNT", "FAVORITED")

    # Personagem NARRADOR não deve ter sido alterado
    cast_after = bm.state.project.voice_cast.get("NARRADOR")
    assert (cast_after.voice_id if cast_after else "") == voice_id_before

    # E a voz agora aparece no topo da busca "recent" em Minhas Vozes
    my_res = bm.search_elevenlabs_voices(q="", sort_by="recent")
    assert my_res["items"][0]["voice_id"] == "comm_v_02_witch"
    assert my_res["items"][0]["is_favorited"] is True

    # Acionando novamente na Comunidade, remove dos favoritos / conta
    res2 = bm.toggle_elevenlabs_voice_favorite(
        bm.ElevenLabsVoiceFavoriteToggleRequest(
            voice_id="comm_v_02_witch",
            voice_name="Morgana (Feiticeira das Sombras)",
            public_owner_id="pub_owner_nfkd_002",
            tab="COMMUNITY",
            active_panel="COMMUNITY_VOICES",
        )
    )
    assert res2["ok"] is True
    assert res2["is_favorited"] is False
    assert res2["action"] in ("REMOVED_FROM_ACCOUNT", "UNFAVORITED")


def test_scenario_3_remove_or_unfavorite_in_my_voices(monkeypatch) -> None:
    """Cenário 3: Remover da conta ou desfavoritar voz na aba Minhas Vozes (F7/Alt+F/Delete)."""
    monkeypatch.setattr(bm.state.elevenlabs, "_api_key", "")
    bm.state.elevenlabs.clear_local_voice_favorites_for_test()

    # Adiciona uma voz da comunidade primeiro
    bm.toggle_elevenlabs_voice_favorite(
        bm.ElevenLabsVoiceFavoriteToggleRequest(
            voice_id="comm_v_03_detective",
            voice_name="Vincent (Detetive Noir)",
            public_owner_id="pub_owner_nfkd_003",
            tab="COMMUNITY",
        )
    )
    # Remove via delete_elevenlabs_voice (equivalente à tecla Delete na aba Minhas Vozes)
    del_res = bm.delete_elevenlabs_voice(
        bm.ElevenLabsVoiceDeleteRequest(
            voice_id="comm_v_03_detective",
            voice_name="Vincent (Detetive Noir)",
            active_panel="VOICE_EXPLORER",
        )
    )
    assert del_res["ok"] is True
    assert del_res["removed_from_account"] is True

    my_ids = [v["voice_id"] for v in bm.search_elevenlabs_voices(q="", sort_by="recent")["items"]]
    assert "comm_v_03_detective" not in my_ids

    # Para voz oficial premade, F7/Alt+F alterna o favorito local sem apagar a voz oficial do catálogo
    premade_id = bm.state.elevenlabs.VOICE_CATALOG[0]["voice_id"]
    fav_premade = bm.toggle_elevenlabs_voice_favorite(
        bm.ElevenLabsVoiceFavoriteToggleRequest(
            voice_id=premade_id,
            voice_name="George",
            tab="MY_VOICES",
        )
    )
    assert fav_premade["ok"] is True
    assert fav_premade["is_favorited"] is True

    unfav_premade = bm.toggle_elevenlabs_voice_favorite(
        bm.ElevenLabsVoiceFavoriteToggleRequest(
            voice_id=premade_id,
            voice_name="George",
            tab="MY_VOICES",
        )
    )
    assert unfav_premade["ok"] is True
    assert unfav_premade["is_favorited"] is False
    bm.state.elevenlabs.clear_local_voice_favorites_for_test()


def test_scenario_4_sorting_options_and_wx_dialog_shortcuts(monkeypatch) -> None:
    """Cenário 4: Ciclagem de ordenação (Alt+O / F8) e tecla de favorito (F7 / Alt+F) no VoiceCatalogDialog."""
    monkeypatch.setattr(bm.state.elevenlabs, "_api_key", "")
    bm.state.elevenlabs.clear_local_voice_favorites_for_test()

    assert [o["id"] for o in MY_VOICE_SORT_OPTIONS] == ["recent", "favorites", "default", "name_asc"]
    assert [o["id"] for o in COMMUNITY_VOICE_SORT_OPTIONS] == ["recent", "popular", "trending", "name_asc"]

    comm_items = [
        {"voice_id": "c1", "name": "Zeta", "date_unix": 100, "cloned_by_count": 50},
        {"voice_id": "c2", "name": "Alfa", "date_unix": 300, "cloned_by_count": 10},
        {"voice_id": "c3", "name": "Beta", "date_unix": 200, "cloned_by_count": 900},
    ]
    assert [x["voice_id"] for x in sort_community_voices(comm_items, "recent")] == ["c2", "c3", "c1"]
    assert [x["voice_id"] for x in sort_community_voices(comm_items, "popular")] == ["c3", "c1", "c2"]
    assert [x["voice_id"] for x in sort_community_voices(comm_items, "name_asc")] == ["c2", "c3", "c1"]

    app = wx.App.Get() or wx.App(False)
    frame = wx.Frame(None)
    try:
        ctrl = StudioController()
        dlg = VoiceCatalogDialog(frame, controller=ctrl, target_speaker="NARRADOR", initial_tab="MY_VOICES")
        try:
            # Padrão inicial na Aba 1 deve ser "recent" (índice 0)
            assert dlg.my_sort_idx == 0
            assert MY_VOICE_SORT_OPTIONS[dlg.my_sort_idx]["id"] == "recent"

            # Ciclagem de ordenação com F8 / Alt+O
            dlg.cycle_active_tab_sort(step=1)
            assert MY_VOICE_SORT_OPTIONS[dlg.my_sort_idx]["id"] == "favorites"
            dlg.cycle_active_tab_sort(step=-1)
            assert MY_VOICE_SORT_OPTIONS[dlg.my_sort_idx]["id"] == "recent"

            # Favoritar a voz selecionada na Aba 1 com toggle_active_tab_favorite (F7 / Alt+F)
            first_vid = dlg.my_voices[0]["voice_id"]
            res_fav = dlg.toggle_active_tab_favorite()
            assert res_fav["ok"] is True
            assert res_fav["voice_id"] == first_vid
            assert res_fav["is_favorited"] is True

            # Desfavoritar na sequência com a mesma ação (F7 / Alt+F)
            res_unfav = dlg.toggle_active_tab_favorite()
            assert res_unfav["ok"] is True
            assert res_unfav["is_favorited"] is False
        finally:
            dlg.Destroy()
    finally:
        bm.state.elevenlabs.clear_local_voice_favorites_for_test()
        frame.Destroy()
        if app:
            app.Yield()
