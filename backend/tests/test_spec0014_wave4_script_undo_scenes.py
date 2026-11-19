from __future__ import annotations

import copy
import json
from pathlib import Path
import threading
import tempfile
from typing import Any, Dict, List

import numpy as np
import pytest
import soundfile as sf

import backend.main as bm
from backend.engine.audio_engine import AudioEngine
from backend.models.project import (
    AcousticEventType,
    AcousticMarker,
    Act,
    AnchoredEvent,
    AutomationKeyframe,
    DialogueLine,
    ProjectModel,
    Scene,
    StemLayer,
    VoiceTrack,
    WordToken,
)
from backend.services.workstation_pro_service import (
    _shift_subsequent_lines,
    adjust_contextual_word_or_line_timing,
)


def _mk_line(
    lid: str,
    speaker: str,
    words_spec: List[tuple[str, str, int, int]],
    start_ms: int,
    end_ms: int,
    custom_gap_ms: int | None = None,
    timing_explicitly_set: bool = False,
) -> DialogueLine:
    tokens = [WordToken(id=wid, text=txt, start_ms=ws, end_ms=we) for wid, txt, ws, we in words_spec]
    return DialogueLine(
        id=lid,
        speaker=speaker,
        text=" ".join(t.text for t in tokens),
        start_ms=start_ms,
        end_ms=end_ms,
        words=tokens,
        custom_gap_ms=custom_gap_ms,
        timing_explicitly_set=timing_explicitly_set,
    )


def _snapshot_state() -> tuple[ProjectModel, Any, List[Dict[str, Any]], List[Dict[str, Any]]]:
    return (
        copy.deepcopy(bm.state.project),
        bm.state.current_project_path,
        copy.deepcopy(bm.state.undo_stack),
        copy.deepcopy(bm.state.redo_stack),
    )


def _restore_state(saved: tuple[ProjectModel, Any, List[Dict[str, Any]], List[Dict[str, Any]]]) -> None:
    orig_proj, orig_path, orig_undo, orig_redo = saved
    with bm.state._lock:
        bm.state.project = orig_proj
        bm.state.current_project_path = orig_path
        bm.state.undo_stack = orig_undo
        bm.state.redo_stack = orig_redo
        bm.state.audio_engine.invalidate_mix_cache()
        bm.state._sync_undo_redo_to_sqlite()


# ============================================================================
# 1. remove_anchored_sfx — resolução por evento + recuo limitado sem invasão
# ============================================================================

def test_remove_anchored_sfx_by_event_id_resolves_event_line_not_cursor() -> None:
    saved = _snapshot_state()
    try:
        l1 = _mk_line("l1", "ANA", [("w1", "Um", 0, 1000)], 0, 1000)
        l2 = _mk_line("l2", "BETO", [("w2", "Dois", 1300, 2300)], 1300, 2300)
        l3 = _mk_line("l3", "ANA", [("w3", "Três", 4600, 5600)], 4600, 5600)
        ev3 = AnchoredEvent(
            id="ev-l3",
            name="SFX: Trovão",
            layer=StemLayer.SFX,
            asset_path="assets/sfx_library/thunder.wav",
            anchor_word_id="w3",
            offset_ms=-2000,
            entry_mode="RIPPLE",
            pushed_ripple_ms=2000,
        )
        sc1 = Scene(id="sc1", title="Cena 1", lines=[l1, l2, l3], scene_events=[ev3])
        l4 = _mk_line("l4", "BETO", [("w4", "Quatro", 7400, 8400)], 7400, 8400)
        ev_sc2 = AnchoredEvent(
            id="ev-sc2",
            name="Ambiência: Chuva",
            layer=StemLayer.AMBIENCE,
            asset_path="assets/sfx_library/rain.wav",
            anchor_word_id=None,
            scene_id="sc2",
            offset_ms=-1500,
            entry_mode="RIPPLE",
            pushed_ripple_ms=1500,
        )
        sc2 = Scene(id="sc2", title="Cena 2", lines=[l4], scene_events=[ev_sc2])
        bm.state.project = ProjectModel(
            id="proj-w4-t1",
            title="Teste W4 T1",
            acts=[Act(id="a1", title="Ato 1", scenes=[sc1, sc2])],
            selected_scene_id="sc1",
            selected_line_id="l1",
            selected_word_id="w1",
            cursor_ms=0,
        )

        res = bm.remove_anchored_sfx(bm.SfxRemoveRequest(event_id="ev-l3", active_panel="SCENE_EVENTS"))
        assert res["ok"] is True
        assert l1.start_ms == 0 and l2.start_ms == 1300
        assert l3.start_ms == 2600 and l3.words[0].start_ms == 2600
        assert l4.start_ms == 5400

        # Remover evento de cena sem anchor_word_id em sc2 com cursor em sc1 recua sc2.lines[0]
        res2 = bm.remove_anchored_sfx(bm.SfxRemoveRequest(event_id="ev-sc2", active_panel="SCENE_EVENTS"))
        assert res2["ok"] is True
        assert l1.start_ms == 0 and l3.start_ms == 2600
        assert l4.start_ms == 3900
        assert "da cena" in res2["spoken"]
    finally:
        _restore_state(saved)


def test_remove_anchored_sfx_clamps_reclaim_against_prev_line_and_zero() -> None:
    saved = _snapshot_state()
    try:
        l1 = _mk_line("l1", "ANA", [("w1", "Primeira", 800, 2500)], 800, 2500)
        l2 = _mk_line("l2", "BETO", [("w2", "Segunda", 3000, 4000)], 3000, 4000)
        ev1 = AnchoredEvent(
            id="ev-first",
            name="SFX: Porta",
            layer=StemLayer.SFX,
            asset_path="x.wav",
            anchor_word_id="w1",
            offset_ms=-2000,
            pushed_ripple_ms=2000,
        )
        ev2 = AnchoredEvent(
            id="ev-second",
            name="SFX: Vidro",
            layer=StemLayer.SFX,
            asset_path="y.wav",
            anchor_word_id="w2",
            offset_ms=-2000,
            pushed_ripple_ms=2000,
        )
        sc = Scene(id="sc1", title="C1", lines=[l1, l2], scene_events=[ev1, ev2])
        bm.state.project = ProjectModel(
            id="proj-w4-clamp",
            title="Clamp",
            acts=[Act(id="a1", title="A1", scenes=[sc])],
            selected_scene_id="sc1",
            selected_line_id="l2",
            selected_word_id="w2",
        )

        # Remover ev2 não pode invadir l1.end_ms (2500)
        res2 = bm.remove_anchored_sfx(bm.SfxRemoveRequest(event_id="ev-second"))
        assert res2["ok"] is True
        assert l2.start_ms == 2500
        assert l2.start_ms >= l1.end_ms

        # Remover ev1 na 1ª fala não pode deixar start_ms < 0
        res1 = bm.remove_anchored_sfx(bm.SfxRemoveRequest(event_id="ev-first"))
        assert res1["ok"] is True
        assert l1.start_ms == 0
        assert l2.start_ms >= l1.end_ms
    finally:
        _restore_state(saved)


# ============================================================================
# 2. delete_lines_from_project — realocação AMBIENCE/MUSIC + limpeza global
# ============================================================================

def test_delete_line_relocates_ambience_music_removes_sfx_and_reclaims_ripple() -> None:
    l1 = _mk_line("l1", "ANA", [("w1", "Um", 0, 1000)], 0, 1000)
    l2 = _mk_line("l2", "BETO", [("w2a", "Dois", 3300, 3800), ("w2b", "agora", 3800, 4300)], 3300, 4300)
    l3 = _mk_line("l3", "CARLA", [("w3", "Três", 4600, 5600)], 4600, 5600)
    ev_amb = AnchoredEvent(id="ev-amb", name="Ambiência: Floresta", layer=StemLayer.AMBIENCE, asset_path="a.wav", anchor_word_id="w2a")
    ev_mus = AnchoredEvent(id="ev-mus", name="Música: Tema", layer=StemLayer.MUSIC, asset_path="m.wav", anchor_word_id="w2b")
    ev_sfx = AnchoredEvent(
        id="ev-sfx",
        name="SFX: Soco",
        layer=StemLayer.SFX,
        asset_path="s.wav",
        anchor_word_id="w2a",
        offset_ms=-2000,
        pushed_ripple_ms=2000,
    )
    sc = Scene(id="sc1", title="C1", lines=[l1, l2, l3], scene_events=[ev_amb, ev_mus, ev_sfx])
    proj = ProjectModel(id="proj-del", title="Del", acts=[Act(id="a1", title="A1", scenes=[sc])])

    res = bm.delete_lines_from_project(proj, ["l2"])
    assert res["ok"] is True
    ids = {e.id for e in sc.scene_events}
    assert "ev-sfx" not in ids
    assert {"ev-amb", "ev-mus"} == ids
    assert ev_amb.anchor_word_id == "w3"
    assert ev_mus.anchor_word_id == "w3"
    # pushed_ripple_ms (2000) foi revertido antes do delta -> l3 pousa em 1300 (300ms após l1)
    assert l3.start_ms == 1300


def test_delete_last_line_relocates_ambience_music_backward_in_same_scene_and_clamps() -> None:
    l1 = _mk_line("l1", "ANA", [("w1", "Inicio", 0, 2500)], 0, 2500)
    l2 = _mk_line("l2", "BETO", [("w2", "FimCena", 3000, 4000)], 3000, 4000)
    l3 = _mk_line("l3", "CARLA", [("w3", "CenaDois", 4300, 5300)], 4300, 5300)
    ev_amb = AnchoredEvent(id="ev-amb", name="Ambiência: Vento", layer=StemLayer.AMBIENCE, asset_path="a.wav", anchor_word_id="w2")
    ev_sfx = AnchoredEvent(id="ev-sfx", name="SFX: Raio", layer=StemLayer.SFX, asset_path="s.wav", anchor_word_id="w2", pushed_ripple_ms=2000)
    sc1 = Scene(id="sc1", title="C1", lines=[l1, l2], scene_events=[ev_amb, ev_sfx])
    sc2 = Scene(id="sc2", title="C2", lines=[l3], scene_events=[])
    proj = ProjectModel(id="proj-del-last", title="DelLast", acts=[Act(id="a1", title="A1", scenes=[sc1, sc2])])

    res = bm.delete_lines_from_project(proj, ["l2"])
    assert res["ok"] is True
    assert [e.id for e in sc1.scene_events] == ["ev-amb"]
    # Deve ir para l1.w1 (mesma cena), nunca para sc2.l3
    assert ev_amb.anchor_word_id == "w1"
    # Recuo limitado para jamais invadir l1.end_ms (2500)
    assert l3.start_ms >= l1.end_ms


def test_delete_line_clears_cross_scene_end_anchors_and_keyframes() -> None:
    l1 = _mk_line("l1", "ANA", [("w1", "CenaUm", 0, 1000)], 0, 1000)
    l2 = _mk_line("l2", "BETO", [("w2", "CenaDois", 1300, 2300)], 1300, 2300)
    l3 = _mk_line("l3", "CARLA", [("w3", "Depois", 2600, 3600)], 2600, 3600)
    ev_bridge = AnchoredEvent(
        id="ev-bridge",
        name="Música: Ponte",
        layer=StemLayer.MUSIC,
        asset_path="m.wav",
        anchor_word_id="w1",
        end_anchor_word_id="w2",
        end_line_id="l2",
        automation_keyframes=[
            AutomationKeyframe(id="kf-ok", anchor_word_id="w1", anchor_line_id="l1", target_gain_db=-3.0),
            AutomationKeyframe(id="kf-dead", anchor_word_id="w2", anchor_line_id="l2", target_gain_db=-12.0),
        ],
    )
    ev_line_ref = AnchoredEvent(
        id="ev-lref",
        name="Ambiência: Sala",
        layer=StemLayer.AMBIENCE,
        asset_path="a.wav",
        anchor_word_id="w1",
        end_anchor_word_id="l2",
        end_line_id="l2",
    )
    sc1 = Scene(id="sc1", title="C1", lines=[l1], scene_events=[ev_bridge, ev_line_ref])
    sc2 = Scene(id="sc2", title="C2", lines=[l2, l3], scene_events=[])
    proj = ProjectModel(id="proj-xscene", title="Cross", acts=[Act(id="a1", title="A1", scenes=[sc1, sc2])])

    res = bm.delete_lines_from_project(proj, ["l2"])
    assert res["ok"] is True
    assert ev_bridge.end_anchor_word_id is None
    assert ev_bridge.end_line_id is None
    assert [kf.id for kf in ev_bridge.automation_keyframes] == ["kf-ok"]
    assert ev_line_ref.end_anchor_word_id is None
    assert ev_line_ref.end_line_id is None


# ============================================================================
# 3. backend/models/project.py — coro/Undo words, speakers "e", keyframes tags
# ============================================================================

def test_sync_active_track_state_preserves_distinct_track_words_on_model_validate() -> None:
    line_words = [
        WordToken(id="lw1", text="Olá", start_ms=0, end_ms=400),
        WordToken(id="lw2", text="mundo", start_ms=420, end_ms=900),
    ]
    recorded_words = [
        WordToken(id="tw1", text="Olá", start_ms=50, end_ms=300),
        WordToken(id="tw2", text="meu", start_ms=310, end_ms=550),
        WordToken(id="tw3", text="grande", start_ms=560, end_ms=780),
        WordToken(id="tw4", text="mundo", start_ms=800, end_ms=1100),
    ]
    t1 = VoiceTrack(id="trk-rec", speaker="ANA", label="Gravação Mic", source_type="mic", enabled=True, words=recorded_words)
    t2 = VoiceTrack(id="trk-chorus", speaker="BETO", label="Coro Beto", source_type="elevenlabs", enabled=True, words=[])
    ln = DialogueLine(
        id="l-coro",
        speaker="ANA e BETO",
        text="Olá mundo",
        words=line_words,
        voice_tracks=[t1, t2],
        active_track_id="trk-rec",
        is_multi_track=True,
    )
    proj = ProjectModel(id="p-coro", title="Coro", acts=[Act(id="a1", title="A1", scenes=[Scene(id="s1", title="S1", lines=[ln])])])

    reloaded = ProjectModel.model_validate(proj.model_dump())
    r_ln = reloaded.acts[0].scenes[0].lines[0]
    r_active = r_ln.get_active_track()
    assert r_active is not None
    assert len(r_active.words) == 4
    assert [w.start_ms for w in r_active.words] == [50, 310, 560, 800]

    # Quando active.words está vazio, deve ser preenchido a partir de line.words
    ln_empty_trk = DialogueLine(
        id="l-empty-trk",
        speaker="ANA",
        text="Olá mundo",
        words=line_words,
        voice_tracks=[VoiceTrack(id="trk-e", speaker="ANA", enabled=True, words=[])],
        active_track_id="trk-e",
    )
    assert len(ln_empty_trk.voice_tracks[0].words) == 2


def test_dialogue_line_speakers_unification_and_setter_coherence() -> None:
    ln = DialogueLine(id="l-spk", speaker="ANA e BETO", text="Juntos!")
    assert ln.speakers == ["ANA", "BETO"]

    ln2 = DialogueLine(id="l-spk2", speaker="JOÃO E MARIA + PEDRO & LUCA, SARA", text="Todos!")
    assert ln2.speakers == ["JOÃO", "MARIA", "PEDRO", "LUCA", "SARA"]

    ln.speaker = "CARLOS e DIANA"
    assert ln.speakers == ["CARLOS", "DIANA"]

    # Setter de speakers deve atualizar speaker coerentemente mesmo quando já preenchido
    ln.speakers = ["EVA", "FÁBIO"]
    assert ln.speakers == ["EVA", "FÁBIO"]
    assert ln.speaker == "EVA, FÁBIO"


def test_scene_strip_bracket_tags_remaps_automation_keyframes() -> None:
    ln = DialogueLine(
        id="l-tag",
        speaker="ANA",
        text="[whispers] Segredo",
        words=[
            WordToken(id="w-tag", text="[whispers]", start_ms=0, end_ms=200),
            WordToken(id="w-real", text="Segredo", start_ms=200, end_ms=800),
        ],
    )
    ln_only_tag = DialogueLine(
        id="l-only",
        speaker="BETO",
        text="[sighs]",
        words=[WordToken(id="w-only-tag", text="[sighs]", start_ms=1000, end_ms=1400)],
    )
    ev = AnchoredEvent(
        id="ev-kf",
        name="Música: Suspense",
        layer=StemLayer.MUSIC,
        asset_path="m.wav",
        anchor_word_id="w-tag",
        automation_keyframes=[
            AutomationKeyframe(id="kf-remap", anchor_word_id="w-tag", target_gain_db=-8.0),
            AutomationKeyframe(id="kf-clear", anchor_word_id="w-only-tag", target_gain_db=-16.0),
        ],
    )
    sc = Scene(id="s-tag", title="Tags", lines=[ln, ln_only_tag], scene_events=[ev])
    assert [w.id for w in sc.lines[0].words] == ["w-real"]
    assert sc.scene_events[0].anchor_word_id == "w-real"
    assert sc.scene_events[0].automation_keyframes[0].anchor_word_id == "w-real"
    assert sc.scene_events[0].automation_keyframes[1].anchor_word_id is None


# ============================================================================
# 4. Undo/Redo, concorrência, run_natural_command e workstation_pro_service
# ============================================================================

def test_failed_routes_and_hit_limit_preserve_redo_stack_and_sync_sqlite() -> None:
    saved = _snapshot_state()
    try:
        l1 = _mk_line("l1", "ANA", [("w1", "Teste", 0, 1000)], 0, 1000)
        ev_max = AnchoredEvent(
            id="ev-max",
            name="SFX: Alto",
            layer=StemLayer.SFX,
            asset_path="x.wav",
            anchor_word_id="w1",
            gain_db=24.0,
        )
        bm.state.project = ProjectModel(
            id="proj-w4-undo",
            title="Undo W4",
            acts=[Act(id="a1", title="A1", scenes=[Scene(id="s1", title="S1", lines=[l1], scene_events=[ev_max])])],
            selected_scene_id="s1",
            selected_line_id="l1",
            selected_word_id="w1",
        )
        bm.state.undo_stack = []
        bm.state.redo_stack = []

        # Cria um estado desfeito para popular redo_stack com 1 entrada
        bm.state.push_undo("Ação base")
        bm.state.project.title = "Undo W4 Editado"
        u_res = bm.api_project_undo()
        assert u_res["ok"] is True
        assert len(bm.state.redo_stack) == 1
        assert len(bm.state.undo_stack) == 0

        # 1. update_anchored_sfx_event com event_id inexistente não perde redo_stack
        r_missing = bm.update_anchored_sfx_event(bm.SfxEventUpdateRequest(event_id="nao-existe", delta_gain_db=1.0, auto_preview=False))
        assert r_missing["ok"] is False
        assert len(bm.state.undo_stack) == 0 and len(bm.state.redo_stack) == 1

        # 2. update_anchored_sfx_event já no teto (+24 dB) -> hit_limit no-op preserva redo_stack
        r_limit = bm.update_anchored_sfx_event(bm.SfxEventUpdateRequest(event_id="ev-max", delta_gain_db=1.0, auto_preview=False))
        assert r_limit["ok"] is True and r_limit["hit_limit"] == "MAX"
        assert len(bm.state.undo_stack) == 0 and len(bm.state.redo_stack) == 1

        # 3. adjust_script_timing na 1ª fala já em 0ms -> hit_limit no-op preserva redo_stack
        r_tlim = bm.adjust_script_timing(bm.ScriptAdjustTimingRequest(line_id="l1", delta_ms=-100, auto_preview=False))
        assert r_tlim["ok"] is True and r_tlim["hit_limit"] == "MIN"
        assert len(bm.state.undo_stack) == 0 and len(bm.state.redo_stack) == 1

        # 4. import_audio_to_script falho faz rollback + preserva redo + sincroniza SQLite
        r_imp = bm.import_audio_to_script(source_path="Z:/caminho/inexistente_w4.wav", line_id="l1")
        assert r_imp["ok"] is False
        assert len(bm.state.undo_stack) == 0 and len(bm.state.redo_stack) == 1

        # 5. Rotas pro de automação e higiene com IDs inválidos preservam redo_stack e undo_stack
        r_auto = bm.api_upsert_automation_keyframe(bm.AutomationKeyframeRequest(event_id="inexistente", target_gain_db=-6.0))
        assert r_auto["ok"] is False
        r_rm_auto = bm.api_remove_automation_keyframe(event_id="inexistente", keyframe_id="kf-x")
        assert r_rm_auto["ok"] is False
        r_hyg = bm.api_set_line_hygiene(bm.LineHygieneRequest(line_id="inexistente", mode="CLEAN"))
        assert r_hyg["ok"] is False
        assert len(bm.state.undo_stack) == 0 and len(bm.state.redo_stack) == 1

        # Confirma persistência no SQLite
        db_u, db_r = bm.state.project_service.snapshot_repo.load_undo_redo_stacks("proj-w4-undo")
        assert len(db_u) == 0 and len(db_r) == 1

        # Concorrência em undo/redo/push_undo não lança exceção
        bm.state.push_undo("Thread Base 1")
        bm.state.push_undo("Thread Base 2")
        errors: List[Exception] = []

        def _worker(fn: Any) -> None:
            try:
                for _ in range(5):
                    fn()
            except Exception as exc:
                errors.append(exc)

        threads = [
            threading.Thread(target=_worker, args=(bm.api_project_undo,)),
            threading.Thread(target=_worker, args=(bm.api_project_redo,)),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
        assert errors == []
    finally:
        _restore_state(saved)


def test_run_natural_command_nfkd_readonly_self_undo_consolidar_and_novo_take(monkeypatch: pytest.MonkeyPatch) -> None:
    saved = _snapshot_state()
    try:
        l1 = _mk_line("l1", "ANA", [("w1", "Fala", 0, 1000)], 0, 1000)
        l1.editor_notes = ["Nota do diretor"]
        bm.state.project = ProjectModel(
            id="proj-w4-cmd",
            title="Cmd W4",
            acts=[Act(id="a1", title="A1", scenes=[Scene(id="s1", title="S1", lines=[l1])])],
            selected_scene_id="s1",
            selected_line_id="l1",
            selected_word_id="w1",
        )
        bm.state.undo_stack = []
        bm.state.redo_stack = [{"label": "Redo preservado", "snapshot": bm.state.project.model_dump()}]

        # Stubs offline sem chamada HTTP real
        monkeypatch.setattr(
            bm.state.elevenlabs,
            "get_subscription_and_cost_status",
            lambda proj, **kw: {"ok": True, "spoken": "Saldo mock"},
        )
        monkeypatch.setattr(
            bm.state.elevenlabs,
            "search_community_voices",
            lambda proj, **kw: {"ok": True, "items": [], "spoken": "Comunidade mock"},
        )
        monkeypatch.setattr(
            bm.state.elevenlabs,
            "search_voice_catalog",
            lambda proj, **kw: {"ok": True, "items": [], "spoken": "Catálogo mock"},
        )
        monkeypatch.setattr(
            bm.state.elevenlabs,
            "generate_dialogue_line",
            lambda proj, **kw: {"ok": True, "spoken": "Novo take gerado"},
        )
        auto_save_calls: List[str] = []
        monkeypatch.setattr(bm.state, "auto_save", lambda *a, **kw: auto_save_calls.append("save"))

        readonly_cmds = [
            "/saldo",
            "/crédito",
            "/comunidade grave",
            "/buscar vozes grave",
            "/comentário",
            "/backups",
            "/plugins",
            "/pré-voo",
            "/versão",
        ]
        for cmd in readonly_cmds:
            res = bm.run_natural_command(bm.CommandRequest(command=cmd))
            assert res["ok"] is True, f"Falhou em {cmd}: {res}"
            assert len(bm.state.undo_stack) == 0, f"{cmd} não deve gerar Undo"
            assert len(bm.state.redo_stack) == 1, f"{cmd} não deve limpar redo_stack"
            assert auto_save_calls == [], f"{cmd} não deve acionar auto_save"

        # /novo take NÃO pode ser capturado pelo prefixo "novo" -> deve registrar Undo!
        res_take = bm.run_natural_command(bm.CommandRequest(command="/novo take"))
        assert res_take["ok"] is True
        assert len(bm.state.undo_stack) == 1

        # /consolidar deve registrar Undo (command_parser não faz self-undo)
        from backend.services.media_consolidator import MediaConsolidator
        monkeypatch.setattr(
            MediaConsolidator,
            "consolidate_project_media",
            lambda self, proj: {"ok": True, "copied": 0, "spoken": "Consolidado mock"},
        )
        res_cons = bm.run_natural_command(bm.CommandRequest(command="/consolidar"))
        assert res_cons["ok"] is True
        assert len(bm.state.undo_stack) == 2

        # /cena criar deve registrar APENAS 1 Undo (sem Undo duplo)
        res_scene = bm.run_natural_command(bm.CommandRequest(command="/cena criar Cena Extra"))
        assert res_scene["ok"] is True
        assert len(bm.state.undo_stack) == 3
    finally:
        _restore_state(saved)


def test_workstation_pro_service_undo_hit_limit_spoken_and_shift_tracks(monkeypatch: pytest.MonkeyPatch) -> None:
    saved = _snapshot_state()
    try:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            (base / "assets" / "audio").mkdir(parents=True, exist_ok=True)
            wav = base / "assets" / "audio" / "line_tight.wav"
            sr = 44100
            t = np.linspace(0.0, 0.5, int(sr * 0.5), endpoint=False, dtype=np.float32)
            tone = np.column_stack([0.2 * np.sin(2 * np.pi * 220 * t), 0.2 * np.sin(2 * np.pi * 220 * t)]).astype(np.float32)
            sf.write(str(wav), tone, sr)

            l1 = _mk_line("l1", "ANA", [("w1a", "Oi", 200, 350), ("w1b", "lá", 355, 650)], 200, 700)
            l1.audio_path = str(wav)
            trk_words = [WordToken(id="tw2", text="Depois", start_ms=1000, end_ms=1500)]
            unaligned_words = [WordToken(id="uw2", text="Depois", start_ms=1010, end_ms=1490)]
            l2 = _mk_line("l2", "BETO", [("w2", "Depois", 1000, 1500)], 1000, 1500)
            l2.voice_tracks = [
                VoiceTrack(
                    id="trk-l2",
                    speaker="BETO",
                    enabled=True,
                    words=trk_words,
                    unaligned_words=unaligned_words,
                )
            ]
            l2.acoustic_markers = [
                AcousticMarker(
                    id="mk1",
                    event_type=AcousticEventType.BREATH,
                    label="Respiração",
                    start_ms=1020,
                    end_ms=1120,
                    line_id="l2",
                )
            ]

            proj = ProjectModel(
                id="proj-w4-pro",
                title="Pro W4",
                acts=[Act(id="a1", title="A1", scenes=[Scene(id="s1", title="S1", lines=[l1, l2])])],
                selected_scene_id="s1",
                selected_line_id="l1",
                selected_word_id="w1a",
            )
            bm.state.project = proj
            bm.state.undo_stack = []
            bm.state.redo_stack = [{"label": "Redo keep", "snapshot": proj.model_dump()}]
            auto_saves: List[str] = []
            monkeypatch.setattr(bm.state, "auto_save", lambda *a, **kw: auto_saves.append("ok"))

            eng = AudioEngine(base_dir=base)
            try:
                # 1. _shift_subsequent_lines desloca words, voice_tracks.words, unaligned_words e acoustic_markers
                _shift_subsequent_lines(proj, "l1", 250)
                assert l2.start_ms == 1250
                assert l2.words[0].start_ms == 1250
                assert l2.voice_tracks[0].words[0].start_ms == 1250
                assert l2.voice_tracks[0].unaligned_words[0].start_ms == 1260
                assert l2.acoustic_markers[0].start_ms == 1270

                # 2. Ramo w_idx <= 0 registra Undo com snapshot pré-mutação e auto_save
                l1_before = l1.start_ms
                res_w0 = adjust_contextual_word_or_line_timing(proj, eng, "l1", "w1a", 200, auto_preview=False)
                assert res_w0["ok"] is True
                assert l1.start_ms == l1_before + 200
                assert len(bm.state.undo_stack) == 1
                assert len(auto_saves) >= 1
                u_res = bm.api_project_undo()
                assert u_res["ok"] is True
                assert bm.state.project.acts[0].scenes[0].lines[0].start_ms == l1_before

                # 3. Ramo w_idx <= 0 já no limite mínimo (0ms) não registra Undo nem limpa redo_stack
                bm.state.project.acts[0].scenes[0].lines[0].start_ms = 0
                bm.state.project.acts[0].scenes[0].lines[0].end_ms = 500
                bm.state.project.acts[0].scenes[0].lines[0].words[0].start_ms = 0
                bm.state.undo_stack = []
                bm.state.redo_stack = [{"label": "Keep", "snapshot": bm.state.project.model_dump()}]
                saves_before = len(auto_saves)
                res_lim0 = adjust_contextual_word_or_line_timing(bm.state.project, eng, "l1", "w1a", -200, auto_preview=False)
                assert res_lim0["ok"] is True and res_lim0["hit_limit"] == "MIN"
                assert len(bm.state.undo_stack) == 0
                assert len(bm.state.redo_stack) == 1
                assert len(auto_saves) == saves_before

                # 4. Ramo w_idx > 0 com applied_ms == 0 (hit_limit) inclui chave "spoken"
                res_tight = adjust_contextual_word_or_line_timing(bm.state.project, eng, "l1", "w1b", -500, auto_preview=False)
                assert res_tight["ok"] is True
                assert res_tight.get("hit_limit") is True
                assert res_tight.get("spoken") == res_tight.get("limit_spoken")
                assert bool(res_tight["spoken"])
            finally:
                eng.close()
    finally:
        _restore_state(saved)


# ============================================================================
# 5. Cenas, colagem e inserção com sobreposição negativa
# ============================================================================

def test_api_merge_scenes_does_not_double_offset_on_scene_level_event() -> None:
    saved = _snapshot_state()
    try:
        l1 = _mk_line("l1", "ANA", [("w1", "CenaUm", 0, 3000)], 0, 3000)
        l2 = _mk_line("l2", "BETO", [("w2", "CenaDois", 3300, 5000)], 3300, 5000)
        ev_b = AnchoredEvent(
            id="ev-b",
            name="Ambiência: Chuva",
            layer=StemLayer.AMBIENCE,
            asset_path="rain.wav",
            anchor_word_id=None,
            scene_id="sc2",
            offset_ms=400,
        )
        sc1 = Scene(id="sc1", title="C1", lines=[l1], scene_events=[])
        sc2 = Scene(id="sc2", title="C2", lines=[l2], scene_events=[ev_b])
        bm.state.project = ProjectModel(
            id="proj-merge",
            title="Merge",
            acts=[Act(id="a1", title="A1", scenes=[sc1, sc2])],
            selected_scene_id="sc1",
        )

        res = bm.api_merge_scenes(bm.SceneMergeRequest(scene_id="sc1", target_scene_id="sc2"))
        assert res["ok"] is True
        merged_ev = bm.state.project.acts[0].scenes[0].scene_events[0]
        assert merged_ev.anchor_word_id == "w2"
        # Offset permanece 400ms relativo a w2 (não dobrado para 3700ms!)
        assert merged_ev.offset_ms == 400

        # Caso sem palavras em sc_b: mantém anchor_word_id=None e ajusta offset_ms
        sc_a2 = Scene(id="sca", title="A", lines=[_mk_line("la", "ANA", [("wa", "Oi", 0, 2000)], 0, 2000)])
        ev_no_words = AnchoredEvent(id="ev-nw", name="SFX: Sino", layer=StemLayer.SFX, asset_path="s.wav", anchor_word_id=None, scene_id="scb", offset_ms=250)
        sc_b2 = Scene(id="scb", title="B", lines=[], scene_events=[ev_no_words])
        bm.state.project = ProjectModel(id="proj-merge2", title="M2", acts=[Act(id="a1", title="A1", scenes=[sc_a2, sc_b2])], selected_scene_id="sca")
        res2 = bm.api_merge_scenes(bm.SceneMergeRequest(scene_id="sca", target_scene_id="scb"))
        assert res2["ok"] is True
        ev_out = bm.state.project.acts[0].scenes[0].scene_events[0]
        assert ev_out.anchor_word_id is None
        assert ev_out.offset_ms == 2250
    finally:
        _restore_state(saved)


def test_paste_script_ripples_following_scenes() -> None:
    saved = _snapshot_state()
    try:
        l1 = _mk_line("l1", "ANA", [("w1", "Primeira", 0, 1000)], 0, 1000)
        l2 = _mk_line("l2", "BETO", [("w2", "SegundaCena", 1300, 2300)], 1300, 2300)
        sc1 = Scene(id="sc1", title="C1", lines=[l1])
        sc2 = Scene(id="sc2", title="C2", lines=[l2])
        bm.state.project = ProjectModel(
            id="proj-paste",
            title="Paste",
            acts=[Act(id="a1", title="A1", scenes=[sc1, sc2])],
            selected_scene_id="sc1",
        )

        res = bm.paste_script(bm.ScriptPasteRequest(scene_id="sc1", script_text="ANA: Nova fala longa colada na cena um."))
        assert res["ok"] is True
        assert len(sc1.lines) == 2
        pasted_end = sc1.lines[-1].end_ms
        assert l2.start_ms >= pasted_end + 300
        assert l2.words[0].start_ms >= pasted_end + 300
    finally:
        _restore_state(saved)


def test_insert_script_lines_with_negative_custom_gap_does_not_trample() -> None:
    saved = _snapshot_state()
    try:
        # Caso A: position="before" em âncora com sobreposição negativa (-600ms sobre l0)
        l0 = _mk_line("l0", "ANA", [("w0", "Antes", 0, 2000)], 0, 2000)
        l1 = _mk_line("l1", "BETO", [("w1", "Interrompo", 1400, 2400)], 1400, 2400, custom_gap_ms=-600, timing_explicitly_set=True)
        sc = Scene(id="sc1", title="C1", lines=[l0, l1])
        bm.state.project = ProjectModel(id="proj-ins-a", title="InsA", acts=[Act(id="a1", title="A1", scenes=[sc])])

        res_a = bm.insert_script_lines(
            bm.ScriptInsertLinesRequest(anchor_line_id="l1", position="before", script_text="CARLA: Fala no meio.")
        )
        assert res_a["ok"] is True
        ins_a = sc.lines[1]
        assert ins_a.start_ms >= l0.end_ms + 300
        assert l1.start_ms >= ins_a.end_ms + 300
        assert l1.custom_gap_ms is None
        bm.state.audio_engine._sync_line_durations_and_prevent_overlap(bm.state.project)
        assert ins_a.start_ms >= l0.end_ms and l1.start_ms >= ins_a.end_ms

        # Caso B: position="after" em l0 quando próxima fala (l1) tem sobreposição negativa (-800ms)
        l0b = _mk_line("l0b", "ANA", [("w0b", "Inicio", 0, 2000)], 0, 2000)
        l1b = _mk_line("l1b", "BETO", [("w1b", "Corta", 1200, 2200)], 1200, 2200, custom_gap_ms=-800, timing_explicitly_set=True)
        scb = Scene(id="scb", title="CB", lines=[l0b, l1b])
        bm.state.project = ProjectModel(id="proj-ins-b", title="InsB", acts=[Act(id="a1", title="A1", scenes=[scb])])

        res_b = bm.insert_script_lines(
            bm.ScriptInsertLinesRequest(anchor_line_id="l0b", position="after", script_text="CARLA: Entre as duas.")
        )
        assert res_b["ok"] is True
        ins_b = scb.lines[1]
        assert ins_b.start_ms >= l0b.end_ms + 300
        assert l1b.start_ms >= ins_b.end_ms + 300
        assert l1b.custom_gap_ms is None
        bm.state.audio_engine._sync_line_durations_and_prevent_overlap(bm.state.project)
        assert ins_b.start_ms >= l0b.end_ms and l1b.start_ms >= ins_b.end_ms
    finally:
        _restore_state(saved)


def test_api_delete_scene_clears_dangling_end_anchors_and_keyframes_in_other_scenes() -> None:
    saved = _snapshot_state()
    try:
        l1 = _mk_line("l1", "ANA", [("w1", "Um", 0, 1000)], 0, 1000)
        l2 = _mk_line("l2", "BETO", [("w2", "Dois", 1300, 2300)], 1300, 2300)
        ev1 = AnchoredEvent(
            id="ev-cross",
            name="Música: Ponte",
            layer=StemLayer.MUSIC,
            asset_path="m.wav",
            anchor_word_id="w1",
            end_anchor_word_id="w2",
            end_line_id="l2",
            automation_keyframes=[
                AutomationKeyframe(id="kf-stay", anchor_word_id="w1", anchor_line_id="l1", target_gain_db=-2.0),
                AutomationKeyframe(id="kf-gone", anchor_word_id="w2", anchor_line_id="l2", target_gain_db=-10.0),
            ],
        )
        sc1 = Scene(id="sc1", title="C1", lines=[l1], scene_events=[ev1])
        sc2 = Scene(id="sc2", title="C2", lines=[l2], scene_events=[])
        bm.state.project = ProjectModel(
            id="proj-del-sc",
            title="DelSc",
            acts=[Act(id="a1", title="A1", scenes=[sc1, sc2])],
            selected_scene_id="sc2",
        )

        res = bm.api_delete_scene(bm.SceneDeleteRequest(scene_id="sc2"))
        assert res["ok"] is True
        assert len(bm.state.project.acts[0].scenes) == 1
        assert ev1.end_anchor_word_id is None
        assert ev1.end_line_id is None
        assert [kf.id for kf in ev1.automation_keyframes] == ["kf-stay"]
    finally:
        _restore_state(saved)


def test_natural_spread_pan_single_undo_and_rename_scene_json_serializable() -> None:
    saved = _snapshot_state()
    try:
        l1 = _mk_line("l1", "ANA e BETO", [("w1", "Juntos", 0, 1000)], 0, 1000)
        l1.voice_tracks = [
            VoiceTrack(id="t1", speaker="ANA", enabled=True, pan=-0.1, words=[WordToken(id="w1a", text="Juntos", start_ms=0, end_ms=1000)]),
            VoiceTrack(id="t2", speaker="BETO", enabled=True, pan=0.1, words=[WordToken(id="w1b", text="Juntos", start_ms=0, end_ms=1000)]),
        ]
        sc1 = Scene(id="sc1", title="C1", lines=[l1])
        proj = ProjectModel(
            id="proj-spread-undo",
            title="SpreadUndo",
            acts=[Act(id="a1", title="A1", scenes=[sc1])],
            selected_scene_id="sc1",
            selected_line_id="l1",
            selected_word_id="w1",
        )

        for cmd_txt in ("/espalhar vozes", "/palco", "/separar vozes", "/pan coro"):
            bm.state.project = copy.deepcopy(proj)
            bm.state.undo_stack = []
            bm.state.redo_stack = []
            res = bm.run_natural_command(bm.CommandRequest(command=cmd_txt))
            assert res["ok"] is True
            assert len(bm.state.undo_stack) == 1
            assert bm.api_project_undo()["ok"] is True
            assert len(bm.state.undo_stack) == 0

        res_rename_err = bm.state.cmd_parser.execute("/cena renomear", bm.state.project)
        assert res_rename_err["ok"] is False
        assert isinstance(json.dumps(res_rename_err), str)
    finally:
        _restore_state(saved)
