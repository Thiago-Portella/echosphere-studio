"""
Rodada de novembro: remoção da ciclagem de emoção (tags inline), detecção de personagem,
inserção de falas entre falas, regeneração de trecho com emenda, transporte com loop/posição real,
corte com intervalo explícito, forma de onda (peaks) e novos atalhos no simulador.
"""
from __future__ import annotations

import copy
import hashlib
import time
from pathlib import Path
from typing import Generator, List, Set

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.main import app, state
from backend.models.project import DialogueLine, ProjectModel
from backend.services.legacy_migration import migrate_legacy_emotion_in_line_dict
from backend.services.speaker_detection import collect_known_speakers, detect_speaker_prefix

client = TestClient(app)

ROOT = Path(__file__).resolve().parent.parent.parent
AUDIO_DIR = ROOT / "assets" / "audio"
CACHE_DIR = ROOT / "assets" / "elevenlabs_cache"
PROJECTS_DIR = ROOT / "projects"

state.open_project("demo")
_DEMO_BASE_DUMP = copy.deepcopy(state.project.model_dump())


def _reset_demo_fast() -> None:
    state.project = ProjectModel.model_validate(copy.deepcopy(_DEMO_BASE_DUMP))
    state.current_project_path = None
    state.audio_engine.invalidate_mix_cache()
    state.undo_stack.clear()
    state.redo_stack.clear()


def _snapshot(dir_path: Path, pattern: str) -> Set[str]:
    return {p.name for p in dir_path.glob(pattern)} if dir_path.exists() else set()


@pytest.fixture(autouse=True)
def isolated_round() -> Generator[None, None, None]:
    """Modo offline hermético + remoção de TODOS os arquivos criados pelos testes desta rodada."""
    orig_key = state.elevenlabs._api_key
    orig_tel = state.telemetry.enabled
    state.elevenlabs._api_key = ""
    state.telemetry.enabled = True
    audio_before = _snapshot(AUDIO_DIR, "*.wav")
    cache_before = _snapshot(CACHE_DIR, "offline_*")
    projects_before = _snapshot(PROJECTS_DIR, "*.echo.json")
    _reset_demo_fast()
    try:
        yield
    finally:
        state.elevenlabs._api_key = orig_key
        state.telemetry.enabled = orig_tel
        with state.audio_engine._pb_lock:
            state.audio_engine._pb_buffer = None
            state.audio_engine._pb_pos = 0
            state.audio_engine._pb_abs_start_ms = None
            state.audio_engine._pb_loop = False
        for name in _snapshot(AUDIO_DIR, "*.wav") - audio_before:
            (AUDIO_DIR / name).unlink(missing_ok=True)
            state.audio_engine._wav_ram_cache.pop(str(AUDIO_DIR / name), None)
        for name in _snapshot(CACHE_DIR, "offline_*") - cache_before:
            (CACHE_DIR / name).unlink(missing_ok=True)
            state.audio_engine._wav_ram_cache.pop(str(CACHE_DIR / name), None)
        for name in _snapshot(PROJECTS_DIR, "*.echo.json") - projects_before:
            (PROJECTS_DIR / name).unlink(missing_ok=True)
        _reset_demo_fast()


def _all_lines() -> List[DialogueLine]:
    return [ln for a in state.project.acts for sc in a.scenes for ln in sc.lines]


def _recent_categories(n: int = 400) -> List[str]:
    return [e.category for e in list(state.telemetry.events)[-n:]] if hasattr(state.telemetry, "events") else []


# ---------------------------------------------------------------------------
# 1. Remoção da ciclagem de emoção
# ---------------------------------------------------------------------------

def test_legacy_emotion_migration_prepends_tag_and_clears_overrides() -> None:
    ln = DialogueLine.model_validate(
        {
            "id": "line-legacy-emo",
            "speaker": "LUCAS",
            "text": "Não faça barulho.",
            "emotion_cue": "SUSSURRANDO",
            "stability_override": 0.32,
            "style_override": 0.65,
        }
    )
    assert ln.text == "[whispers] Não faça barulho."
    assert ln.emotion_cue == "NEUTRO"
    assert ln.stability_override is None and ln.style_override is None
    # Tags nunca viram palavras: palavras (vazias aqui) não são afetadas pela migração
    assert all(not w.text.startswith("[") for w in ln.words)


def test_legacy_emotion_migration_keeps_existing_tag_and_unknown_ids() -> None:
    ln = DialogueLine.model_validate(
        {"id": "l2", "speaker": "ANA", "text": "  [sad] Já existe tag.", "emotion_cue": "EPICO", "style_override": 0.9}
    )
    assert ln.text.strip() == "[sad] Já existe tag."
    assert ln.emotion_cue == "NEUTRO" and ln.style_override is None

    d = migrate_legacy_emotion_in_line_dict({"text": "Oi", "emotion_cue": "TENSO"})
    assert d["text"] == "[tenso] Oi" and d["emotion_cue"] == "NEUTRO"
    neutral = migrate_legacy_emotion_in_line_dict({"text": "Oi", "emotion_cue": "NEUTRO", "style_override": 0.4})
    assert neutral["text"] == "Oi" and neutral["style_override"] == 0.4


def test_cache_hash_backward_compatible_for_neutro() -> None:
    svc = state.elevenlabs
    args = dict(voice_id="v1", model_id="eleven_v4", text="Olá mundo.", stability=0.5, similarity_boost=0.75, style=0.3, take_seed=0)
    old_payload = "v1|eleven_v4|Olá mundo.|NEUTRO|0.50|0.75|0.30|seed=0"
    old_hash = hashlib.sha256(old_payload.encode("utf-8")).hexdigest()[:20]
    assert svc.compute_line_cache_hash(**args) == old_hash
    assert svc.compute_line_cache_hash(emotion_cue="NEUTRO", **args) == old_hash
    assert svc.compute_line_cache_hash(emotion_cue="URGENTE", **args) == old_hash


def test_emotion_route_removed_and_command_explains_tags() -> None:
    res = client.post("/api/elevenlabs/emotion", json={"line_id": "line-1", "direction": 1})
    assert res.status_code in (404, 405)
    assert "elevenlabs_emotions" not in client.get("/api/project").json()
    assert "emotion_presets" not in client.get("/api/elevenlabs/status").json()

    cmd = client.post("/api/command", json={"command": "/emoção"}).json()
    assert cmd["ok"] is False
    assert cmd["action"] == "ELEVENLABS_EMOTION_REMOVED"
    assert "[whispers]" in cmd["spoken"] and "tecla F" in cmd["spoken"]


# ---------------------------------------------------------------------------
# 2. Detecção de personagem
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "text,known,expected_speaker",
    [
        ("meu desejo para você é: viva uma vida", set(), None),
        ("RAIMUNDA, SEVERINO, KLEBERSON, DENISE, GABI: Precisamos", set(), "RAIMUNDA, SEVERINO, KLEBERSON, DENISE, GABI"),
        ("Velho Pescador do Porto: oi", set(), None),
        ("Velho Pescador do Porto: oi", {"VELHO PESCADOR DO PORTO"}, "VELHO PESCADOR DO PORTO"),
        ("A reunião começa às 10:30 em ponto", set(), None),
        ("10:30 é o horário", set(), None),
        ("https://exemplo.com/pagina", set(), None),
        ("[sad]: texto", set(), None),
        ('"Citação": texto', set(), None),
        ("Ana: Oi!", set(), "ANA"),
        ("joão-pedro: Bom dia", set(), "JOÃO-PEDRO"),
        ("Dr. Silva: oi", set(), None),
        ("Dr. Silva: oi", {"DR. SILVA"}, "DR. SILVA"),
        ("Ana:", set(), None),
        ("Sem dois pontos aqui", set(), None),
    ],
)
def test_speaker_detection_table(text: str, known: Set[str], expected_speaker) -> None:
    spk, rest = detect_speaker_prefix(text, known)
    assert spk == expected_speaker
    if expected_speaker is None:
        assert rest == text.strip()
    else:
        assert rest == text.split(":", 1)[1].strip()


def test_speaker_detection_accent_insensitive_known() -> None:
    spk, rest = detect_speaker_prefix("Joao Do Pe Rachado Silva: oi", {"JOÃO DO PÉ RACHADO SILVA"})
    assert spk == "JOAO DO PE RACHADO SILVA" and rest == "oi"
    known = collect_known_speakers(state.project)
    assert {"NARRADOR", "TAVERNEIRO", "VIAJANTE"} <= known


def test_paste_reports_new_speakers_and_ignores_false_prefix() -> None:
    script = (
        "TAVERNEIRO: Mais uma rodada?\n"
        "meu desejo para você é: viva uma vida\n"
        "RAIMUNDA, SEVERINO: Precisamos ir.\n"
        "E logo depois partimos."
    )
    res = client.post("/api/script/paste", json={"script_text": script, "scene_id": "scene-1"}).json()
    assert res["ok"] is True
    assert res["new_speakers"] == ["RAIMUNDA", "SEVERINO"]
    assert "Novo personagem: RAIMUNDA, SEVERINO." in res["spoken"]
    sc = state.project.acts[0].scenes[0]
    added = sc.lines[-4:]
    assert added[0].speaker == "TAVERNEIRO"
    assert added[1].speaker == "TAVERNEIRO" and added[1].text == "meu desejo para você é: viva uma vida"
    assert added[2].speakers == ["RAIMUNDA", "SEVERINO"]
    assert added[3].speaker == "RAIMUNDA, SEVERINO"


def test_update_line_new_speakers_and_false_prefix() -> None:
    res = client.post(
        "/api/script/update-line", json={"line_id": "line-1", "text": "meu desejo para você é: viva uma vida"}
    ).json()
    assert res["ok"] is True and res["new_speakers"] == []
    ln = next(l for l in _all_lines() if l.id == "line-1")
    assert ln.speaker == "NARRADOR" and ln.text == "meu desejo para você é: viva uma vida"

    res2 = client.post("/api/script/update-line", json={"line_id": "line-1", "text": "Dona Cida: Bom dia!"}).json()
    assert res2["ok"] is True
    assert res2["new_speakers"] == ["DONA CIDA"]
    assert "Novo personagem: DONA CIDA." in res2["spoken"]

    res3 = client.post("/api/script/update-line", json={"line_id": "line-2", "text": "VIAJANTE: Eu de novo."}).json()
    assert res3["new_speakers"] == []


# ---------------------------------------------------------------------------
# 3. Inserção de falas entre falas
# ---------------------------------------------------------------------------

def _assert_scene_timeline_ok() -> None:
    for a in state.project.acts:
        for sc in a.scenes:
            for prev, nxt in zip(sc.lines, sc.lines[1:]):
                assert prev.start_ms < nxt.start_ms
                assert prev.end_ms <= nxt.start_ms, f"{prev.id} sobrepõe {nxt.id}"
    flat = _all_lines()
    for prev, nxt in zip(flat, flat[1:]):
        assert prev.end_ms <= nxt.start_ms


def test_insert_lines_after_anchor() -> None:
    before = {ln.id: (ln.start_ms, ln.end_ms) for ln in _all_lines()}
    n_before = len(_all_lines())
    anchor = next(l for l in _all_lines() if l.id == "line-2")
    anchor_end = anchor.end_ms
    res = client.post(
        "/api/script/insert-lines",
        json={"anchor_line_id": "line-2", "position": "after", "script_text": "Primeira fala nova.\nNOVATA: Segunda fala nova."},
    ).json()
    assert res["ok"] is True
    ids = res["inserted_line_ids"]
    assert len(ids) == 2
    assert res["new_speakers"] == ["NOVATA"]
    assert "2 fala(s) inserida(s) depois da fala de TAVERNEIRO." in res["spoken"]
    sc = state.project.acts[0].scenes[0]
    order = [ln.id for ln in sc.lines]
    assert order[:4] == ["line-1", "line-2", ids[0], ids[1]]
    first = next(l for l in sc.lines if l.id == ids[0])
    assert first.start_ms == anchor_end + 300
    assert first.speaker == "TAVERNEIRO"  # herda o personagem da âncora
    second = next(l for l in sc.lines if l.id == ids[1])
    assert second.start_ms == first.end_ms + 300
    # Ripple: falas posteriores deslocadas pelo mesmo delta; anteriores intocadas
    shift = (second.end_ms - first.start_ms) + 300
    for ln in _all_lines():
        if ln.id in ("line-1", "line-2"):
            assert (ln.start_ms, ln.end_ms) == before[ln.id]
        elif ln.id in before:
            assert ln.start_ms == before[ln.id][0] + shift
            assert ln.words[0].start_ms >= ln.start_ms
    _assert_scene_timeline_ok()
    assert state.project.selected_line_id == ids[0]
    assert state.project.selected_word_id == first.words[0].id
    assert state.project.cursor_ms == first.start_ms
    assert state.project.selected_scene_id == "scene-1"
    assert "SCRIPT_LINES_INSERTED" in _recent_categories()

    undo = client.post("/api/project/undo").json()
    assert undo["ok"] is True
    assert len(_all_lines()) == n_before


def test_insert_lines_before_anchor_with_default_speaker() -> None:
    before = {ln.id: (ln.start_ms, ln.end_ms) for ln in _all_lines()}
    anchor_start = before["line-3"][0]
    res = client.post(
        "/api/script/insert-lines",
        json={
            "anchor_line_id": "line-3",
            "position": "before",
            "script_text": "Uma fala sem personagem.",
            "default_speaker": "NARRADOR",
        },
    ).json()
    assert res["ok"] is True
    assert "antes da fala de VIAJANTE" in res["spoken"]
    new_id = res["inserted_line_ids"][0]
    sc = state.project.acts[0].scenes[0]
    order = [ln.id for ln in sc.lines]
    assert order.index(new_id) == order.index("line-3") - 1
    new_ln = next(l for l in sc.lines if l.id == new_id)
    assert new_ln.speaker == "NARRADOR"
    assert new_ln.start_ms == anchor_start
    line3 = next(l for l in sc.lines if l.id == "line-3")
    assert line3.start_ms == anchor_start + (new_ln.end_ms - new_ln.start_ms) + 300
    assert (next(l for l in sc.lines if l.id == "line-2").start_ms, ) == (before["line-2"][0],)
    _assert_scene_timeline_ok()


def test_insert_lines_empty_text_no_undo() -> None:
    res = client.post(
        "/api/script/insert-lines", json={"anchor_line_id": "line-1", "script_text": "   \n  // só comentário"}
    ).json()
    assert res["ok"] is False
    assert res["spoken"] == "Nenhuma fala para inserir."
    assert len(state.undo_stack) == 0


# ---------------------------------------------------------------------------
# 4. Regeneração de trecho com emenda
# ---------------------------------------------------------------------------

def test_regenerate_segment_offline_splices_new_take() -> None:
    ln = next(l for l in _all_lines() if l.id == "line-1")
    orig_path = Path(ln.audio_path)
    assert orig_path.exists()
    orig_bytes = orig_path.read_bytes()
    words_before = [w.model_dump() for w in ln.words[:3]]
    after_words = [(w.id, w.start_ms, w.end_ms) for w in ln.words[6:]]
    next_line_start = next(l for l in _all_lines() if l.id == "line-2").start_ms
    start_id, end_id = ln.words[3].id, ln.words[5].id
    orig_end = ln.end_ms

    res = client.post(
        "/api/elevenlabs/regenerate-segment",
        json={"line_id": "line-1", "start_word_id": end_id, "end_word_id": start_id},  # invertido de propósito
    ).json()
    assert res["ok"] is True, res
    assert res["word_count"] == 3
    assert res["char_cost"] == 0 and res["credits_charged"] == 0.0
    assert "regenerado e emendado na fala" in res["spoken"]
    delta = res["delta_ms"]

    ln = next(l for l in _all_lines() if l.id == "line-1")
    take = Path(ln.audio_path)
    assert take.parent == AUDIO_DIR and take.name.startswith("take_line-1_") and take.exists()
    assert ln.cache_hash is None
    trk = ln.get_active_track()
    assert trk.audio_file_path == str(take) and trk.cache_hash is None
    assert orig_path.read_bytes() == orig_bytes  # cache SHA-256 intocado
    assert [w.model_dump() for w in ln.words[:3]] == words_before
    for (wid, s, e), w in zip(after_words, ln.words[6:]):
        assert w.id == wid and w.start_ms == s + delta
    assert ln.end_ms == orig_end + delta
    assert next(l for l in _all_lines() if l.id == "line-2").start_ms == next_line_start + delta
    sig = state.audio_engine._load_wav_cached(str(take))
    assert sig is not None and np.all(np.isfinite(sig))
    assert "ELEVENLABS_SEGMENT_REGENERATED" in _recent_categories()

    undo = client.post("/api/project/undo").json()
    assert undo["ok"] is True
    ln = next(l for l in _all_lines() if l.id == "line-1")
    assert Path(ln.audio_path) == orig_path
    assert ln.cache_hash is not None

    # Mesmo trecho de novo -> cache hit (0 créditos)
    res2 = client.post(
        "/api/elevenlabs/regenerate-segment",
        json={"line_id": "line-1", "start_word_id": start_id, "end_word_id": end_id},
    ).json()
    assert res2["ok"] is True and res2["cache_hit"] is True and res2["credits_charged"] == 0.0


def test_regenerate_segment_invalid_words_pops_undo() -> None:
    res = client.post(
        "/api/elevenlabs/regenerate-segment",
        json={"line_id": "line-1", "start_word_id": "nao-existe", "end_word_id": "nao-existe"},
    ).json()
    assert res["ok"] is False
    assert len(state.undo_stack) == 0


def test_regenerate_segment_multi_speaker_targets_chosen_character_track() -> None:
    # Configura line-1 com dois personagens (NARRADOR e VIAJANTE) e gera voz para ambos
    client.post(
        "/api/script/update-line",
        json={"line_id": "line-1", "text": "Precisamos nos juntar porque somos muitos.", "speaker": "NARRADOR, VIAJANTE"},
    )
    gen1 = client.post("/api/elevenlabs/generate-line", json={"line_id": "line-1", "speaker": "NARRADOR"}).json()
    assert gen1["ok"] is True
    gen2 = client.post("/api/elevenlabs/generate-line", json={"line_id": "line-1", "speaker": "VIAJANTE"}).json()
    assert gen2["ok"] is True

    ln = next(l for l in _all_lines() if l.id == "line-1")
    trk_narr = next(t for t in ln.voice_tracks if (t.speaker or "").upper() == "NARRADOR")
    trk_viaj = next(t for t in ln.voice_tracks if (t.speaker or "").upper() == "VIAJANTE")
    narr_orig_path = trk_narr.audio_file_path
    viaj_orig_path = trk_viaj.audio_file_path
    start_id, end_id = ln.words[0].id, ln.words[1].id

    # Regenera apenas o trecho para NARRADOR (mesmo que o último gerado tenha sido VIAJANTE)
    res = client.post(
        "/api/elevenlabs/regenerate-segment",
        json={"line_id": "line-1", "start_word_id": start_id, "end_word_id": end_id, "speaker": "NARRADOR"},
    ).json()
    assert res["ok"] is True, res
    assert res["speaker"] == "NARRADOR"
    assert "de NARRADOR regenerado e emendado" in res["spoken"]

    ln = next(l for l in _all_lines() if l.id == "line-1")
    trk_narr_after = next(t for t in ln.voice_tracks if (t.speaker or "").upper() == "NARRADOR")
    trk_viaj_after = next(t for t in ln.voice_tracks if (t.speaker or "").upper() == "VIAJANTE")
    assert trk_narr_after.audio_file_path != narr_orig_path
    assert Path(trk_narr_after.audio_file_path).exists()
    # A faixa de VIAJANTE permanece intocada!
    assert trk_viaj_after.audio_file_path == viaj_orig_path
    assert ln.last_generated_speaker == "NARRADOR"


# ---------------------------------------------------------------------------
# 5. Transporte: loop + posição real + pausa no ponto exato
# ---------------------------------------------------------------------------

def test_transport_loop_position_and_stop_sets_cursor() -> None:
    eng = state.audio_engine
    res = client.post("/api/transport/play", json={"line_id": "line-2", "mode": "LINE_ONLY", "loop": True}).json()
    assert res["loop"] is True
    line2 = next(l for l in _all_lines() if l.id == "line-2")
    with eng._pb_lock:
        assert eng._pb_loop is True
        assert eng._pb_abs_start_ms == line2.start_ms
        buf_len = eng._pb_buffer.shape[0]
        eng._pb_pos = buf_len + int(eng.sr * 1.5)  # loop envolve
    pos = eng.get_playback_position_ms()
    assert pos is not None and abs(pos - (line2.start_ms + 1500)) <= 60
    q = client.get("/api/transport/position").json()
    assert q["is_playing"] is True and q["position_ms"] is not None

    with eng._pb_lock:
        eng._pb_pos = int(eng.sr * 2.0)
    stop = client.post("/api/transport/stop").json()
    assert stop["is_playing"] is False
    assert abs(stop["cursor_ms"] - (line2.start_ms + 2000)) <= 60
    assert stop["line_id"] == "line-2"
    w = next(w for w in line2.words if w.id == stop["word_id"])
    assert w.start_ms <= stop["cursor_ms"] + 60
    assert state.project.selected_word_id == stop["word_id"]
    assert eng.get_playback_position_ms() is None
    assert client.get("/api/transport/position").json() == {"is_playing": False, "position_ms": None}
    assert "TRANSPORT_POSITION_QUERY" in _recent_categories()


def test_non_timeline_audio_has_no_position() -> None:
    eng = state.audio_engine
    eng.play_earcon("marker")
    assert eng.get_playback_position_ms() is None
    res = client.post("/api/transport/play", json={"line_id": "line-1", "mode": "LINE_ONLY"}).json()
    assert res["loop"] is False


# ---------------------------------------------------------------------------
# 6. Corte com intervalo explícito
# ---------------------------------------------------------------------------

def test_cut_word_with_explicit_range_single_cut() -> None:
    ln = next(l for l in _all_lines() if l.id == "line-1")
    n_words = len(ln.words)
    s_ms, e_ms = ln.words[2].start_ms, ln.words[3].end_ms
    res = client.post(f"/api/script/cut-word?start_ms={s_ms}&end_ms={e_ms}").json()
    assert res["ok"] is True
    assert res["explicit_range"] == {"start_ms": s_ms, "end_ms": e_ms}
    assert len(state.undo_stack) == 1
    ln = next(l for l in _all_lines() if l.id == "line-1")
    assert len(ln.words) == n_words - 2
    assert state.project.selection_start_ms is None and state.project.selection_end_ms is None


# ---------------------------------------------------------------------------
# 7. Forma de onda (peaks)
# ---------------------------------------------------------------------------

def test_line_peaks_route() -> None:
    res = client.get("/api/script/lines/line-1/peaks?buckets=10").json()
    assert res["ok"] is True
    assert len(res["peaks"]) == 50  # clamp mínimo
    assert all(-1.0 <= lo <= hi <= 1.0 for lo, hi in res["peaks"])
    assert res["duration_ms"] > 0
    big = client.get("/api/script/lines/line-1/peaks?buckets=99999").json()
    assert len(big["peaks"]) == 2000
    missing = client.get("/api/script/lines/nao-existe/peaks").json()
    assert missing["ok"] is False and missing["peaks"] == []
    assert "WAVEFORM_PEAKS_SERVED" in _recent_categories()


# ---------------------------------------------------------------------------
# 8. Simulador
# ---------------------------------------------------------------------------

def test_simulator_t_is_anomaly_and_new_keys_are_handled() -> None:
    res = client.post(
        "/agent/diagnostic/simulate", json={"scenario_name": "T removida", "steps": [{"action": "KEY", "key": "t"}]}
    ).json()
    assert res["anomalies_detected"] == 1

    steps = [
        {"action": "KEY", "key": "escape"},
        {"action": "KEY", "key": "shift+arrowright"},
        {"action": "KEY", "key": "shift+arrowright"},
        {"action": "KEY", "key": "shift+arrowleft"},
        {"action": "KEY", "key": "escape"},
        {"action": "KEY", "key": "shift+arrowdown"},
        {"action": "KEY", "key": "shift+arrowup"},
        {"action": "KEY", "key": "u"},
        {"action": "KEY", "key": "h"},
        {"action": "KEY", "key": "insert"},
        {"action": "KEY", "key": "shift+insert"},
    ]
    res = client.post("/agent/diagnostic/simulate", json={"scenario_name": "Novos atalhos", "steps": steps}).json()
    assert res["anomalies_detected"] == 0, res["anomalies"]
    r = res["results"]
    assert r[0]["spoken"] == "Nenhuma seleção ativa."
    assert r[1]["spoken"].startswith('Selecionado: "') and "(2 palavras)" in r[1]["spoken"]
    assert "(3 palavras)" in r[2]["spoken"]
    assert r[4]["spoken"] == "Seleção removida."
    assert r[5]["spoken"] == "2 falas selecionadas"
    assert r[7]["spoken"] == "Fila de geração vazia."
    assert "Voz:" in r[8]["spoken"]
    assert r[9]["active_element_id"] == "insert-lines-textarea" and "depois" in r[9]["spoken"]
    assert "antes" in r[10]["spoken"]


# ---------------------------------------------------------------------------
# 9. Otimização LINE_ONLY pós-ajuste de volume de faixa e serialização gain_db
# ---------------------------------------------------------------------------

def test_voice_track_gain_serialization_and_fast_line_only_playback(monkeypatch: pytest.MonkeyPatch) -> None:
    ln = next(l for l in _all_lines() if l.id == "line-1")
    trk = ln.get_active_track()
    assert trk is not None
    dumped = trk.model_dump()
    assert "gain_db" in dumped
    assert abs(dumped["gain_db"] - 0.0) < 0.05

    # Ajusta o ganho da faixa em -6.0 dB
    res_gain = client.post(
        "/api/lines/tracks/gain",
        json={"line_id": "line-1", "track_id": trk.id, "delta_db": -6.0},
    ).json()
    assert res_gain["ok"] is True
    assert abs(res_gain["gain_db"] - (-6.0)) < 0.05
    proj_dump = res_gain["project"]
    dumped_line = proj_dump["acts"][0]["scenes"][0]["lines"][0]
    dumped_trk = dumped_line["voice_tracks"][0]
    assert abs(dumped_trk["gain_db"] - (-6.0)) < 0.05

    # Garante que play_story_from_cursor em modo LINE_ONLY NÃO invoque render_full_mix
    full_mix_called = False
    orig_render = state.audio_engine.render_full_mix

    def _spy_render(*args, **kwargs):
        nonlocal full_mix_called
        full_mix_called = True
        return orig_render(*args, **kwargs)

    monkeypatch.setattr(state.audio_engine, "render_full_mix", _spy_render)

    res_play = client.post(
        "/api/transport/play",
        json={"line_id": "line-1", "mode": "LINE_ONLY"},
    ).json()
    assert res_play["ok"] is True
    assert res_play["mode"] == "LINE_ONLY"
    assert full_mix_called is False, "LINE_ONLY não deve reconstruir a mixagem completa do projeto!"


def test_multi_track_ripple_shifts_track_words_and_prevents_segment_desync() -> None:
    # Insere uma fala coletiva com 2 personagens
    ins = client.post(
        "/api/script/insert-lines",
        json={
            "anchor_line_id": "line-1",
            "position": "after",
            "script_text": "RAIMUNDA, SEVERINO: Precisamos nos juntar porque somos muitos",
        },
    ).json()
    assert ins["ok"] is True
    multi_id = ins["inserted_line_ids"][0]
    try:
        # Gera a fala inteira para ambos os personagens
        r1 = client.post(
            "/api/elevenlabs/generate-line",
            json={"line_id": multi_id, "speaker": "RAIMUNDA", "auto_play": False},
        ).json()
        assert r1["ok"] is True
        r2 = client.post(
            "/api/elevenlabs/generate-line",
            json={"line_id": multi_id, "speaker": "SEVERINO", "auto_play": False},
        ).json()
        assert r2["ok"] is True

        ln_before = next(l for l in _all_lines() if l.id == multi_id)
        assert len(ln_before.voice_tracks) == 2

        # Desloca a fala anterior (line-1) via ripple (+5000ms) e verifica se track.words acompanhou line.start_ms
        state.elevenlabs._ripple_subsequent_lines(state.project, "line-1", 5000)
        ln_after = next(l for l in _all_lines() if l.id == multi_id)
        for trk in ln_after.voice_tracks:
            assert trk.words[0].start_ms >= ln_after.start_ms
            assert trk.words[0].start_ms - ln_after.start_ms < 600

        # Regenera o trecho inicial (palavras 0..2) para RAIMUNDA e garante que substitui o trecho sem duplicar a fala
        dur_before = next(t.duration_ms for t in ln_after.voice_tracks if t.speaker == "RAIMUNDA")
        w0_id = ln_after.words[0].id
        w2_id = ln_after.words[2].id
        seg_res = client.post(
            "/api/elevenlabs/regenerate-segment",
            json={
                "line_id": multi_id,
                "start_word_id": w0_id,
                "end_word_id": w2_id,
                "speaker": "RAIMUNDA",
                "force_new_take": False,
            },
        ).json()
        assert seg_res["ok"] is True
        ln_final = next(l for l in _all_lines() if l.id == multi_id)
        trk_rai = next(t for t in ln_final.voice_tracks if t.speaker == "RAIMUNDA")
        # Não pode ter duplicado ~1.5s no início por erro de offset
        assert abs(trk_rai.duration_ms - dur_before) < 700
        # E as palavras subsequentes (3..) continuam monotonamente crescentes sem esmagamento em 40ms
        for idx in range(len(trk_rai.words) - 1):
            assert trk_rai.words[idx + 1].start_ms >= trk_rai.words[idx].end_ms
    finally:
        for p in AUDIO_DIR.glob(f"take_{multi_id}*"):
            p.unlink(missing_ok=True)


def test_align_multi_track_chorus_phrases_subblocks_selection_and_restore() -> None:
    ins = client.post(
        "/api/script/insert-lines",
        json={
            "anchor_line_id": "line-1",
            "position": "after",
            "script_text": "RAIMUNDA, SEVERINO: Precisamos nos juntar, porque somos muitos. Nao temos direitos.",
        },
    ).json()
    assert ins["ok"] is True
    multi_id = ins["inserted_line_ids"][0]
    try:
        r1 = client.post(
            "/api/elevenlabs/generate-line",
            json={"line_id": multi_id, "speaker": "RAIMUNDA", "auto_play": False},
        ).json()
        assert r1["ok"] is True
        r2 = client.post(
            "/api/elevenlabs/generate-line",
            json={"line_id": multi_id, "speaker": "SEVERINO", "auto_play": False},
        ).json()
        assert r2["ok"] is True

        # Simula deriva natural de cadência na faixa de SEVERINO (+350ms na 2ª frase e +750ms na 3ª frase)
        ln = next(l for l in _all_lines() if l.id == multi_id)
        trk_sev = next(t for t in ln.voice_tracks if t.speaker == "SEVERINO")
        for idx, w in enumerate(trk_sev.words):
            shift = 0 if idx < 3 else (350 if idx < 6 else 750)
            w.start_ms += shift
            w.end_ms += shift
        trk_sev.duration_ms = (trk_sev.duration_ms or 2000) + 750

        # 1. Alterna com direção +1 -> aplica PHRASES (Técnica 1) na fala inteira
        res_p = client.post(
            "/api/lines/align-chorus",
            json={"line_id": multi_id, "direction": 1, "auto_play": False},
        ).json()
        assert res_p["ok"] is True
        assert res_p["technique"] == "PHRASES"
        assert res_p["scope"] == "FULL_LINE"
        assert res_p["group_count"] >= 3
        ln_p = next(l for l in _all_lines() if l.id == multi_id)
        assert ln_p.chorus_alignment_mode == "PHRASES"
        # Início da 2ª frase ("porque", idx 3) e 3ª frase ("Nao", idx 6) devem coincidir entre RAIMUNDA e SEVERINO
        t0, t1 = ln_p.voice_tracks[0], ln_p.voice_tracks[1]
        assert abs(t0.words[3].start_ms - t1.words[3].start_ms) <= 5
        assert abs(t0.words[6].start_ms - t1.words[6].start_ms) <= 5

        # 2. Alterna novamente com direção +1 -> aplica SUBBLOCKS (Técnica 3)
        res_s = client.post(
            "/api/lines/align-chorus",
            json={"line_id": multi_id, "direction": 1, "auto_play": False},
        ).json()
        assert res_s["ok"] is True
        assert res_s["technique"] == "SUBBLOCKS"
        ln_s = next(l for l in _all_lines() if l.id == multi_id)
        assert ln_s.chorus_alignment_mode == "SUBBLOCKS"

        # 3. Restaura ORIGINAL via menu Ctrl+A (technique="ORIGINAL")
        res_o = client.post(
            "/api/lines/align-chorus",
            json={"line_id": multi_id, "technique": "ORIGINAL", "auto_play": False},
        ).json()
        assert res_o["ok"] is True
        assert res_o["technique"] == "ORIGINAL"
        ln_o = next(l for l in _all_lines() if l.id == multi_id)
        assert ln_o.chorus_alignment_mode is None

        # 4. Alinhamento cirúrgico apenas de uma seleção de palavras (ex.: palavras 3..5 "porque somos muitos.")
        w3_id = ln_o.words[3].id
        w5_id = ln_o.words[5].id
        res_sel = client.post(
            "/api/lines/align-chorus",
            json={
                "line_id": multi_id,
                "technique": "SUBBLOCKS",
                "start_word_id": w3_id,
                "end_word_id": w5_id,
                "auto_play": False,
            },
        ).json()
        assert res_sel["ok"] is True
        assert res_sel["scope"] == "SELECTION"
        ln_sel = next(l for l in _all_lines() if l.id == multi_id)
        assert abs(ln_sel.voice_tracks[0].words[3].start_ms - ln_sel.voice_tracks[1].words[3].start_ms) <= 5

        # 5. Simulador de diagnóstico reconhece Shift+A e Ctrl+A sem anomalias no painel SCRIPT
        sim = client.post(
            "/agent/diagnostic/simulate",
            json={
                "scenario_name": "Simulação Coro Shift+A / Ctrl+A",
                "steps": [
                    {"action": "KEY", "key": "Shift+a", "active_panel": "SCRIPT"},
                    {"action": "KEY", "key": "Ctrl+a", "active_panel": "SCRIPT"},
                    {"action": "KEY", "key": "Escape", "active_panel": "SCRIPT"},
                ],
            },
        ).json()
        assert sim["anomalies_detected"] == 0
        assert sim["anomalies"] == []
    finally:
        for p in AUDIO_DIR.glob(f"take_{multi_id}*"):
            p.unlink(missing_ok=True)


def test_chorus_alignment_no_mid_phrase_cuts_or_dead_air_gaps(tmp_path: Path) -> None:
    """Garante que PHRASES não corte frases ligadas sem pausa, localize vales reais e SUBBLOCKS não abra buracos mudos."""
    import soundfile as sf
    from backend.engine.chorus_alignment_policy import find_phrase_valley_cut_sample
    from backend.models.project import VoiceTrack, WordToken

    sr = state.audio_engine.sr
    words_txt = [
        "Muito", "mais", "do", "que", "quem", "só", "lucra",
        "com", "o", "nosso", "trabalho", "pesado.", "Somos", "dignos!",
    ]
    # Faixa A (lenta: 250ms/palavra na 1ª frase) vs Faixa B (rápida: 180ms/palavra), com fonação contínua sem pausa na frase 1
    def _build_continuous_voice(step_ms: int, pause_ms: int, freq_hz: float, fname: str) -> tuple[Path, list[WordToken], int]:
        p1_dur_ms = 12 * step_ms
        p2_dur_ms = 2 * step_ms
        total_ms = 100 + p1_dur_ms + pause_ms + p2_dur_ms + 80
        n_samp = int(sr * total_ms / 1000.0)
        sig = np.zeros((n_samp, 2), dtype=np.float32)
        t = np.arange(n_samp, dtype=np.float32) / float(sr)
        p1_s, p1_e = int(sr * 0.100), int(sr * (100 + p1_dur_ms) / 1000.0)
        p2_s = int(sr * (100 + p1_dur_ms + pause_ms) / 1000.0)
        p2_e = int(sr * (100 + p1_dur_ms + pause_ms + p2_dur_ms) / 1000.0)
        sig[p1_s:p1_e, :] = (0.28 * np.sin(2.0 * np.pi * freq_hz * t[p1_s:p1_e]))[:, None]
        sig[p2_s:p2_e, :] = (0.28 * np.sin(2.0 * np.pi * (freq_hz * 1.15) * t[p2_s:p2_e]))[:, None]
        wav_p = tmp_path / fname
        sf.write(str(wav_p), sig, sr, subtype="FLOAT")
        toks: list[WordToken] = []
        for wi, wtxt in enumerate(words_txt):
            if wi < 12:
                ws = 100 + wi * step_ms
                # Simula end_ms esticado sobre a pausa da pontuação (como ocorre na ElevenLabs antes de tags [loudly])
                we = (100 + p1_dur_ms + pause_ms - 30) if wi == 11 else (ws + step_ms - 10)
            else:
                ws = 100 + p1_dur_ms + pause_ms + (wi - 12) * step_ms
                we = ws + step_ms - 10
            toks.append(WordToken(id=f"w-adv-{wi+1}", text=wtxt, start_ms=ws, end_ms=we, confidence=1.0))
        return wav_p, toks, total_ms

    wav_a, toks_a, dur_a = _build_continuous_voice(250, 260, 220.0, "coro_adv_a.wav")
    wav_b, toks_b, dur_b = _build_continuous_voice(180, 260, 330.0, "coro_adv_b.wav")

    # 1. Valida que find_phrase_valley_cut_sample recua do end_ms esticado para o vale silencioso real (RMS < 0.005)
    sig_b, _ = sf.read(str(wav_b), dtype="float32")
    cut_b = find_phrase_valley_cut_sample(
        sig_b, sr, toks_b[11].start_ms, toks_b[11].end_ms, toks_b[12].start_ms, toks_b[12].end_ms
    )
    win_chk = int(sr * 0.015)
    rms_at_cut = float(np.sqrt(np.mean(sig_b[max(0, cut_b - win_chk) : cut_b + win_chk] ** 2)))
    assert rms_at_cut < 0.005, f"Corte após pontuação caiu sobre áudio ativo (RMS={rms_at_cut:.4f})"

    line_id = "line-chorus-adv-continuous"
    ln = DialogueLine(
        id=line_id,
        speaker="RAIMUNDA, SEVERINO",
        speakers=["RAIMUNDA", "SEVERINO"],
        is_chorus=True,
        is_multi_track=True,
        text=" ".join(words_txt),
        start_ms=0,
        end_ms=max(dur_a, dur_b),
        audio_path=str(wav_a),
        words=[w.model_copy(deep=True) for w in toks_a],
        voice_tracks=[
            VoiceTrack(
                id="trk-adv-a", speaker="RAIMUNDA", label="RAIMUNDA",
                audio_file_path=str(wav_a), enabled=True, duration_ms=dur_a,
                words=[w.model_copy(deep=True) for w in toks_a],
            ),
            VoiceTrack(
                id="trk-adv-b", speaker="SEVERINO", label="SEVERINO",
                audio_file_path=str(wav_b), enabled=True, duration_ms=dur_b,
                words=[w.model_copy(deep=True) for w in toks_b],
            ),
        ],
    )
    state.project.acts[0].scenes[0].lines.append(ln)
    try:
        # 2. PHRASES não pode dividir as 12 palavras da 1ª frase sem pontuação (mantém 2 grupos: Frase 1 e Frase 2)
        res_p = state.audio_engine.align_multi_track_chorus(
            state.project, line_id, technique="PHRASES", auto_play=False
        )
        assert res_p["ok"] is True
        assert res_p["group_count"] == 2

        # 3. SUBBLOCKS deve usar WSOLA contínuo sem criar nenhum buraco mudo (> 40ms com RMS < 1e-4) dentro da Frase 1
        res_s = state.audio_engine.align_multi_track_chorus(
            state.project, line_id, technique="SUBBLOCKS", auto_play=False
        )
        assert res_s["ok"] is True
        assert res_s["group_count"] >= 4
        for trk in ln.voice_tracks:
            out_sig, _ = sf.read(trk.audio_file_path, dtype="float32")
            p1_a = int(sr * (trk.words[0].start_ms + 40) / 1000.0)
            p1_b = int(sr * max(trk.words[0].start_ms + 80, trk.words[11].start_ms + 100) / 1000.0)
            phrase_mono = 0.5 * (out_sig[p1_a:p1_b, 0] + out_sig[p1_a:p1_b, 1])
            step_10ms = int(sr * 0.010)
            win_20ms = int(sr * 0.020)
            max_silent_ms = 0
            cur_silent_ms = 0
            for pos in range(0, max(0, phrase_mono.shape[0] - win_20ms), step_10ms):
                if float(np.sqrt(np.mean(phrase_mono[pos : pos + win_20ms] ** 2))) < 1e-4:
                    cur_silent_ms += 10
                    max_silent_ms = max(max_silent_ms, cur_silent_ms)
                else:
                    cur_silent_ms = 0
            assert max_silent_ms <= 40, f"Buraco mudo detectado em {trk.speaker}: {max_silent_ms}ms"
            assert not np.isnan(out_sig).any() and not np.isinf(out_sig).any()
    finally:
        for p in AUDIO_DIR.glob(f"take_{line_id}*"):
            p.unlink(missing_ok=True)
        for p in (CACHE_DIR / "takes").glob(f"take_{line_id}*"):
            p.unlink(missing_ok=True)
        _reset_demo_fast()


# ---------------------------------------------------------------------------
# 10. Ajuste inteligente de volume por escopo contextual (/grill-me Q1..Q10)
# ---------------------------------------------------------------------------

def test_adjust_volume_character_scope_preserves_relative_diffs_and_updates_chorus_track() -> None:
    ins = client.post(
        "/api/script/insert-lines",
        json={
            "anchor_line_id": "line-1",
            "position": "after",
            "script_text": (
                "RAIMUNDA: Primeira fala solo da Raimunda.\n"
                "RAIMUNDA: Segunda fala solo da Raimunda.\n"
                "RAIMUNDA, SEVERINO: Precisamos nos juntar porque somos muitos."
            ),
        },
    ).json()
    assert ins["ok"] is True
    r_line1, r_line2, chorus_id = ins["inserted_line_ids"]
    try:
        # Gera áudios nas falas para criar as VoiceTracks reais
        client.post("/api/elevenlabs/generate-line", json={"line_id": r_line1, "auto_play": False})
        client.post("/api/elevenlabs/generate-line", json={"line_id": r_line2, "auto_play": False})
        client.post("/api/elevenlabs/generate-line", json={"line_id": chorus_id, "speaker": "RAIMUNDA", "auto_play": False})
        client.post("/api/elevenlabs/generate-line", json={"line_id": chorus_id, "speaker": "SEVERINO", "auto_play": False})

        # Define diferença relativa prévia na fala 2 da Raimunda (+2 dB via seleção de todas as palavras da fala 2)
        ln2_obj = next(l for l in _all_lines() if l.id == r_line2)
        res_single = client.post(
            "/api/script/adjust-volume",
            json={
                "line_id": r_line2,
                "delta_db": 2.0,
                "selection_kind": "words",
                "start_word_id": ln2_obj.words[0].id,
                "end_word_id": ln2_obj.words[-1].id,
                "auto_preview": False,
            },
        ).json()
        assert res_single["ok"] is True
        assert res_single["scope"] == "SINGLE_LINE"
        assert res_single["gain_db"] == 2.0

        # Agora, sem seleção, sobre a fala 1 da Raimunda, aplica +3.0 dB (escopo CHARACTER)
        res_char = client.post(
            "/api/script/adjust-volume",
            json={
                "line_id": r_line1,
                "delta_db": 3.0,
                "selection_kind": "none",
                "auto_preview": False,
            },
        ).json()
        assert res_char["ok"] is True
        assert res_char["scope"] == "CHARACTER"
        assert res_char["speaker"] == "RAIMUNDA"
        assert res_char["modified_solo_lines"] == 2
        assert res_char["modified_chorus_tracks"] == 1

        l1_after = next(l for l in _all_lines() if l.id == r_line1)
        l2_after = next(l for l in _all_lines() if l.id == r_line2)
        ch_after = next(l for l in _all_lines() if l.id == chorus_id)
        assert l1_after.gain_db == 3.0
        # Preserva a diferença relativa prévia (+2.0 + 3.0 = +5.0 dB)
        assert l2_after.gain_db == 5.0
        # Na fala de coro, apenas a faixa de RAIMUNDA subiu para +3.0 dB; SEVERINO permaneceu em 0.0 dB
        trk_rai = next(t for t in ch_after.voice_tracks if t.speaker == "RAIMUNDA")
        trk_sev = next(t for t in ch_after.voice_tracks if t.speaker == "SEVERINO")
        assert trk_rai.gain_db == 3.0
        assert trk_sev.gain_db == 0.0
        assert state.project.voice_cast["RAIMUNDA"].gain_db == 3.0
    finally:
        for lid in (r_line1, r_line2, chorus_id):
            for p in AUDIO_DIR.glob(f"take_{lid}*"):
                p.unlink(missing_ok=True)


def test_adjust_volume_selected_lines_and_word_clip_gain_and_ceiling_24db() -> None:
    ins = client.post(
        "/api/script/insert-lines",
        json={
            "anchor_line_id": "line-1",
            "position": "after",
            "script_text": (
                "RAIMUNDA: Esta fala tem quatro palavras.\n"
                "RAIMUNDA: Outra fala selecionada junto."
            ),
        },
    ).json()
    assert ins["ok"] is True
    l1_id, l2_id = ins["inserted_line_ids"]
    try:
        client.post("/api/elevenlabs/generate-line", json={"line_id": l1_id, "auto_play": False})
        client.post("/api/elevenlabs/generate-line", json={"line_id": l2_id, "auto_play": False})

        # 1. Seleção de múltiplas falas (SELECTED_LINES)
        res_lines = client.post(
            "/api/script/adjust-volume",
            json={
                "line_id": l1_id,
                "delta_db": 4.0,
                "selection_kind": "lines",
                "line_ids": [l1_id, l2_id],
                "auto_preview": False,
            },
        ).json()
        assert res_lines["ok"] is True
        assert res_lines["scope"] == "SELECTED_LINES"
        assert res_lines["modified_count"] == 2
        assert next(l for l in _all_lines() if l.id == l1_id).gain_db == 4.0
        assert next(l for l in _all_lines() if l.id == l2_id).gain_db == 4.0

        # 2. Seleção de subconjunto de palavras dentro de uma fala (WORD_CLIP)
        l1_obj = next(l for l in _all_lines() if l.id == l1_id)
        res_clip = client.post(
            "/api/script/adjust-volume",
            json={
                "line_id": l1_id,
                "delta_db": 6.0,
                "selection_kind": "words",
                "start_word_id": l1_obj.words[1].id,
                "end_word_id": l1_obj.words[2].id,
                "auto_preview": False,
            },
        ).json()
        assert res_clip["ok"] is True
        assert res_clip["scope"] == "WORD_CLIP"
        assert res_clip["word_count"] == 2
        assert "clipgain" in (res_clip.get("audio_path") or "")
        l1_after_clip = next(l for l in _all_lines() if l.id == l1_id)
        assert l1_after_clip.cache_hash is None

        # 3. Teto elevado para +24.0 dB e sem push_undo duplicado quando já está no limite
        res_max = client.post(
            "/api/script/adjust-volume",
            json={
                "line_id": l1_id,
                "delta_db": 25.0,
                "selection_kind": "lines",
                "line_ids": [l1_id],
                "auto_preview": False,
            },
        ).json()
        assert res_max["ok"] is True
        assert res_max["gain_db"] == 24.0
        assert res_max["hit_limit"] is True
        assert "+24.0 dB" in res_max["limit_spoken"]

        undo_depth_at_limit = len(state.undo_stack)
        res_again = client.post(
            "/api/script/adjust-volume",
            json={
                "line_id": l1_id,
                "delta_db": 3.0,
                "selection_kind": "lines",
                "line_ids": [l1_id],
                "auto_preview": False,
            },
        ).json()
        assert res_again["hit_limit"] is True
        assert res_again["gain_db"] == 24.0
        assert len(state.undo_stack) == undo_depth_at_limit
    finally:
        for lid in (l1_id, l2_id):
            for p in AUDIO_DIR.glob(f"take_{lid}*"):
                p.unlink(missing_ok=True)


def test_live_playback_hot_swap_and_micro_preview_and_command_parser_volume() -> None:
    # 1. Inicia reprodução de line-1 e verifica que ajustar o volume faz LIVE_HOT_SWAP preservando sample position
    play_res = client.post("/api/transport/play", json={"line_id": "line-1", "mode": "LINE_ONLY"}).json()
    assert play_res["ok"] is True
    with state.audio_engine._pb_lock:
        state.audio_engine._pb_pos = 1234
        buf_before = state.audio_engine._pb_buffer.copy() if state.audio_engine._pb_buffer is not None else None

    adj_live = client.post(
        "/api/script/adjust-volume",
        json={"line_id": "line-1", "delta_db": 6.0, "selection_kind": "none", "auto_preview": True},
    ).json()
    assert adj_live["ok"] is True
    assert adj_live["preview"]["mode"] == "LIVE_HOT_SWAP"
    assert adj_live["preview"]["preserved_pos_samples"] == 1234
    with state.audio_engine._pb_lock:
        assert state.audio_engine._pb_pos == 1234
        buf_after = state.audio_engine._pb_buffer.copy() if state.audio_engine._pb_buffer is not None else None
    if buf_before is not None and buf_after is not None and np.max(np.abs(buf_before)) > 1e-4:
        rms_before = float(np.sqrt(np.mean(buf_before.astype(np.float64) ** 2)))
        rms_after = float(np.sqrt(np.mean(buf_after.astype(np.float64) ** 2)))
        assert rms_after > rms_before

    # 2. Pausa a reprodução e verifica que ajustar o volume toca MICRO_PREVIEW sem ativar is_timeline_playing
    client.post("/api/transport/stop")
    assert state.audio_engine.is_timeline_playing() is False
    adj_stopped = client.post(
        "/api/script/adjust-volume",
        json={"line_id": "line-1", "delta_db": -2.0, "selection_kind": "none", "auto_preview": True},
    ).json()
    assert adj_stopped["ok"] is True
    assert adj_stopped["preview"]["mode"] == "MICRO_PREVIEW"
    assert state.audio_engine.is_timeline_playing() is False

    # 3. Comando da paleta '/volume' e simulador Alt+ArrowUp / Alt+ArrowDown
    cmd_res = client.post("/api/command", json={"command": "/volume narrador +3db"}).json()
    assert cmd_res["ok"] is True
    assert cmd_res["action"] == "VOLUME_ADJUSTED"
    assert cmd_res["speaker"] == "NARRADOR"

    sim = client.post(
        "/agent/diagnostic/simulate",
        json={
            "scenario_name": "Simulação Volume Alt+ArrowUp / Alt+ArrowDown e H",
            "steps": [
                {"action": "KEY", "key": "Alt+ArrowUp", "active_panel": "SCRIPT"},
                {"action": "KEY", "key": "Alt+Shift+ArrowUp", "active_panel": "SCRIPT"},
                {"action": "KEY", "key": "Alt+ArrowDown", "active_panel": "SCRIPT"},
                {"action": "KEY", "key": "h", "active_panel": "SCRIPT"},
            ],
        },
    ).json()
    assert sim["anomalies_detected"] == 0
    assert "Volume:" in sim["results"][-1]["spoken"]


def test_consecutive_character_volume_switch_and_chorus_ref_gain() -> None:
    ins = client.post(
        "/api/script/insert-lines",
        json={
            "anchor_line_id": "line-1",
            "position": "after",
            "script_text": (
                "RAIMUNDA: Primeira fala solo.\n"
                "KLEBERSON: Segunda fala solo.\n"
                "RAIMUNDA, KLEBERSON: Coro dos dois personagens."
            ),
        },
    ).json()
    assert ins["ok"] is True
    r_id, k_id, ch_id = ins["inserted_line_ids"]
    try:
        client.post("/api/elevenlabs/generate-line", json={"line_id": r_id, "auto_play": False})
        client.post("/api/elevenlabs/generate-line", json={"line_id": k_id, "auto_play": False})
        client.post("/api/elevenlabs/generate-line", json={"line_id": ch_id, "speaker": "RAIMUNDA", "auto_play": False})
        client.post("/api/elevenlabs/generate-line", json={"line_id": ch_id, "speaker": "KLEBERSON", "auto_play": False})

        # 1. Toca fala de RAIMUNDA e aumenta para +12 dB
        client.post("/api/transport/play", json={"line_id": r_id, "mode": "LINE_ONLY"})
        res_r = client.post(
            "/api/script/adjust-volume",
            json={"line_id": r_id, "delta_db": 12.0, "selection_kind": "none", "auto_preview": True},
        ).json()
        assert res_r["ok"] is True
        assert res_r["gain_db"] == 12.0

        # 2. Muda seleção para fala de KLEBERSON (sem pausar antes) e aumenta +3 dB
        state.project.selected_line_id = k_id
        res_k = client.post(
            "/api/script/adjust-volume",
            json={"line_id": k_id, "delta_db": 3.0, "selection_kind": "none", "auto_preview": True},
        ).json()
        assert res_k["ok"] is True
        assert res_k["speaker"] == "KLEBERSON"
        assert res_k["gain_db"] == 3.0
        assert res_k["preview"]["mode"] == "MICRO_PREVIEW"
        assert res_k["preview"]["line_id"] == k_id
        assert state.project.selected_line_id == k_id

        # 3. Na fala de coro, ln.gain_db permanece em 0.0 dB (não contamina outras faixas do coro) e cada faixa guarda seu próprio ganho
        ch_line = next(l for l in _all_lines() if l.id == ch_id)
        assert ch_line.gain_db == 0.0
        assert next(t for t in ch_line.voice_tracks if t.speaker == "RAIMUNDA").gain_db == 12.0
        assert next(t for t in ch_line.voice_tracks if t.speaker == "KLEBERSON").gain_db == 3.0

        # 4. Comando /volume na fala de coro com speaker explícito KLEBERSON retorna +5.0 dB sem contaminar RAIMUNDA nem ln.gain_db
        state.project.selected_line_id = ch_id
        state.project.selected_word_id = ch_line.words[0].id if ch_line.words else None
        cmd_k = client.post("/api/command", json={"command": "/volume KLEBERSON +2db"}).json()
        assert cmd_k["ok"] is True
        assert cmd_k["gain_db"] == 5.0
        ch_after = next(l for l in _all_lines() if l.id == ch_id)
        assert ch_after.gain_db == 0.0
        assert next(t for t in ch_after.voice_tracks if t.speaker == "RAIMUNDA").gain_db == 12.0
        assert next(t for t in ch_after.voice_tracks if t.speaker == "KLEBERSON").gain_db == 5.0
    finally:
        for lid in (r_id, k_id, ch_id):
            for p in AUDIO_DIR.glob(f"take_{lid}*"):
                p.unlink(missing_ok=True)
        client.post("/api/transport/stop")





