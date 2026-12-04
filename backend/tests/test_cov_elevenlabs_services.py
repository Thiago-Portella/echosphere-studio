"""Testes de cobertura para serviços ElevenLabs (catálogo, comunidade, perfil vocal, preview, TTS e cota)."""
from __future__ import annotations

import base64
import io
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock

import httpx
import numpy as np
import pytest
import soundfile as sf

from backend.engine.audio_engine import AudioEngine
from backend.models.project import Act, DialogueLine, ProjectModel, Scene, WordToken
from backend.services.agent_telemetry import AgentTelemetryService
from backend.services.elevenlabs.community_filter_policy import (
    apply_community_favorite_flags,
    filter_curated_community_voices,
    parse_community_query,
)
from backend.services.elevenlabs.voice_design_sanitize_policy import (
    normalize_and_sanitize_voice_design_prompt,
)
from backend.services.elevenlabs.voice_profile_prompt_policy import (
    build_voice_profile_prompt,
    ensure_voice_design_sample_text,
    translate_profile_term,
)
from backend.services.elevenlabs.voice_profile_pt_policy import (
    build_voice_profile_prompt_pt,
    truncate_voice_profile_prompt,
)
from backend.services.elevenlabs_service import ElevenLabsDialogueService
from backend.storage import SqliteAppKvRepository, SqliteConnectionManager


class _FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        json_data: Optional[Dict[str, Any]] = None,
        content: bytes = b"",
        text: str = "",
    ) -> None:
        self.status_code = status_code
        self._json_data = json_data if json_data is not None else {}
        self.content = content
        self.text = text

    def json(self) -> Dict[str, Any]:
        return self._json_data


class _FakeHttpxClient:
    def __init__(
        self,
        get_handler: Optional[Any] = None,
        post_handler: Optional[Any] = None,
    ) -> None:
        self._get_handler = get_handler
        self._post_handler = post_handler

    def __enter__(self) -> "_FakeHttpxClient":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        return False

    def get(self, url: str, **kwargs: Any) -> _FakeResponse:
        if self._get_handler is None:
            raise AssertionError(f"GET inesperado: {url}")
        return self._get_handler(url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> _FakeResponse:
        if self._post_handler is None:
            raise AssertionError(f"POST inesperado: {url}")
        return self._post_handler(url, **kwargs)


def _make_wav_bytes(sr: int = 22050, mono: bool = True, duration_sec: float = 0.08) -> bytes:
    n = max(16, int(sr * duration_sec))
    t = np.linspace(0.0, duration_sec, n, dtype=np.float32)
    wave = 0.25 * np.sin(2.0 * np.pi * 440.0 * t).astype(np.float32)
    data = wave if mono else np.column_stack([wave, wave * 0.8]).astype(np.float32)
    buf = io.BytesIO()
    sf.write(buf, data, sr, format="WAV")
    return buf.getvalue()


def _build_service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, api_key: str = "sk_test_1234567890") -> tuple[ElevenLabsDialogueService, ProjectModel]:
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    kv_repo = SqliteAppKvRepository(SqliteConnectionManager(tmp_path / "data" / "echosphere.db"))
    telemetry = AgentTelemetryService(base_dir=tmp_path)
    audio_engine = AudioEngine(base_dir=tmp_path, sample_rate=44100)
    audio_engine._play_buffer_nonblocking = MagicMock()  # type: ignore[method-assign]
    svc = ElevenLabsDialogueService(
        base_dir=tmp_path,
        audio_engine=audio_engine,
        telemetry=telemetry,
        sample_rate=44100,
        kv_repo=kv_repo,
    )
    svc._api_key = api_key
    svc.VOICE_CATALOG = [dict(v) for v in svc.VOICE_CATALOG]
    line = DialogueLine(
        id="ln-1",
        speaker="MARA",
        speakers=["MARA"],
        text="Olá mundo acústico",
        start_ms=0,
        end_ms=1000,
        words=[
            WordToken(id="w-1", text="Olá", start_ms=0, end_ms=300),
            WordToken(id="w-2", text="mundo", start_ms=300, end_ms=650),
            WordToken(id="w-3", text="acústico", start_ms=650, end_ms=1000),
        ],
    )
    project = ProjectModel(
        id="proj-cov-el",
        name="Cobertura ElevenLabs",
        selected_line_id="ln-1",
        acts=[Act(id="act-1", title="Ato 1", scenes=[Scene(id="sc-1", title="Cena 1", lines=[line])])],
    )
    return svc, project


def test_catalog_merge_infer_gender_filters_and_dedup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    svc, project = _build_service(tmp_path, monkeypatch)
    assert svc._infer_gender_from_text("female", "", "") == "Feminino"
    assert svc._infer_gender_from_text("male", "", "") == "Masculino"
    assert svc._infer_gender_from_text("", "Actress Voice", "maternal warmth") == "Feminino"
    assert svc._infer_gender_from_text("", "Mario", "baritone narrator") == "Masculino"
    assert svc._infer_gender_from_text("", "Robo", "sintético espacial") == "Neutro"

    curated_id = svc.VOICE_CATALOG[0]["voice_id"]
    long_desc = "MinhaVoz - " + ("descrição longa " * 20)
    payload_voices = [
        {"voice_id": "", "name": "Sem ID"},
        {"voice_id": "v-famous", "name": "Estrela", "category": "famous"},
        {"voice_id": "v-tm", "name": "Marca™", "category": "premade"},
        {"voice_id": "v-reg", "name": "Marca®", "category": "premade"},
        {
            "voice_id": curated_id,
            "name": "Curada",
            "category": "premade",
            "preview_url": "https://cdn.example/curated.mp3",
            "created_at_unix": 1700000001,
            "favorited_at_unix": 1700000002,
            "is_bookmarked": True,
            "is_owner": True,
            "sharing": {"public_owner_id": "owner-cur"},
        },
        {
            "voice_id": "v-gen",
            "name": "MinhaVoz",
            "category": "generated",
            "labels": {"gender": "female", "age": "young", "accent": "pt_br", "use_case": "narration", "description": long_desc},
            "verified_languages": [{"language": "pt"}, {"language": "en"}],
            "preview_url": "https://cdn.example/gen.mp3",
            "is_owner": True,
        },
        {
            "voice_id": "v-pre",
            "name": "Oficial",
            "category": "premade",
            "labels": {"gender": "male", "age": "old", "accent": ""},
            "description": "",
        },
        {
            "voice_id": "v-pro",
            "name": "ProLib",
            "category": "professional",
            "labels": {"gender": "", "description": "neutro"},
        },
    ]

    fake_httpx = MagicMock()
    fake_httpx.Client.return_value = _FakeHttpxClient(
        get_handler=lambda url, **kw: _FakeResponse(200, {"voices": payload_voices})
    )
    import backend.services.elevenlabs_service as el_mod

    monkeypatch.setattr(el_mod, "httpx", fake_httpx)
    svc._local_added_voices["v-local-extra"] = {
        "voice_id": "v-local-extra",
        "voice_name": "Local Extra",
        "category": "community",
        "gender": "Neutro",
    }

    merged = svc._get_merged_voice_catalog(force_refresh=True)
    by_id = {v["voice_id"]: v for v in merged}
    assert "v-famous" not in by_id
    assert "v-tm" not in by_id
    assert "v-reg" not in by_id
    assert by_id["v-gen"]["voice_name"].endswith("(Minha Voz — Liberada na API)")
    assert by_id["v-gen"]["description"].endswith("...")
    assert len(by_id["v-gen"]["description"]) <= 150
    assert by_id["v-gen"]["pitch_hz"] == 185.0
    assert by_id["v-gen"]["language"] == "en, pt"
    assert by_id["v-pre"]["voice_name"].endswith("(Voz Oficial)")
    assert "Timbre masculino" in by_id["v-pre"]["description"]
    assert by_id["v-pro"]["voice_name"].endswith("[Biblioteca Pro]")
    assert by_id[curated_id]["preview_url"] == "https://cdn.example/curated.mp3"
    assert by_id[curated_id]["public_owner_id"] == "owner-cur"
    assert "v-local-extra" in by_id

    # Busca com filtros de gênero, idade, idioma e categoria
    res_api_free = svc.search_voice_catalog(project, category="api_free", language="pt", gender="feminino")
    assert res_api_free["ok"] is True
    assert res_api_free["credits_charged"] == 0.0
    assert any(v["voice_id"] == "v-gen" for v in res_api_free["items"])

    res_gen = svc.search_voice_catalog(project, category="generated")
    assert all(v["category"] in ("generated", "cloned") for v in res_gen["items"])

    res_old = svc.search_voice_catalog(project, age="idoso")
    assert any(v["voice_id"] == "v-pre" for v in res_old["items"])

    res_fav = svc.search_voice_catalog(project, category="favorites")
    assert all(v.get("is_favorited") for v in res_fav["items"])

    # Erro HTTP / timeout preserva catálogo curado sem quebrar
    fake_httpx.Client.return_value = _FakeHttpxClient(
        get_handler=lambda url, **kw: (_ for _ in ()).throw(httpx.TimeoutException("timeout"))
    )
    svc._live_voices_cache.clear()
    fallback_catalog = svc._get_merged_voice_catalog(force_refresh=True)
    assert any(v["voice_id"] == curated_id for v in fallback_catalog)


def test_community_voices_live_retries_errors_and_offline_filters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, project = _build_service(tmp_path, monkeypatch)
    import backend.services.elevenlabs_service as el_mod

    calls: List[Dict[str, Any]] = []

    def _get_retry(url: str, **kw: Any) -> _FakeResponse:
        if url.endswith("/voices"):
            return _FakeResponse(200, {"voices": []})
        params = dict(kw.get("params") or {})
        calls.append(params)
        if len(calls) < 3:
            return _FakeResponse(200, {"voices": [], "total_count": 0, "has_more": False})
        return _FakeResponse(
            200,
            {
                "voices": [
                    {
                        "public_owner_id": "pub-1",
                        "voice_id": "comm-live-1",
                        "name": "Jovem Clara",
                        "description": "Voz jovem brilhante",
                        "preview_url": "https://cdn.example/comm1.mp3",
                        "category": "community",
                        "gender": "female",
                        "age": "young",
                        "accent": "brazilian",
                        "language": "pt",
                        "use_case": "narrative_story",
                        "cloned_by_count": 12,
                        "date_unix": 1700001000,
                        "usage_character_count_7d": 500,
                        "is_added_by_user": False,
                        "is_bookmarked": True,
                    }
                ],
                "total_count": 1,
                "has_more": True,
            },
        )

    fake_httpx = MagicMock()
    fake_httpx.Client.return_value = _FakeHttpxClient(get_handler=_get_retry)
    monkeypatch.setattr(el_mod, "httpx", fake_httpx)

    res = svc.search_community_voices(
        project,
        search="menina alegre",
        accent="brazilian",
        category="narrative",
        sort_by="recent",
    )
    assert res["ok"] is True
    assert res["is_live"] is True
    assert len(calls) == 3
    assert "search" in calls[0]
    assert "search" not in calls[1]
    assert "language" not in calls[2]
    assert res["items"][0]["voice_id"] == "comm-live-1"
    assert res["items"][0]["is_favorited"] is True
    assert res["has_more"] is True

    # HTTP 401 / 429 / 500 e timeout caem para catálogo curado offline
    for status in (401, 429, 500):
        fake_httpx.Client.return_value = _FakeHttpxClient(
            get_handler=lambda url, _s=status, **kw: _FakeResponse(_s, {}, text=f"err {_s}")
        )
        res_err = svc.search_community_voices(project, search="", language="all", category="")
        assert res_err["ok"] is True
        assert res_err["is_live"] is False
        assert res_err["total_count"] == len(svc.COMMUNITY_VOICE_CATALOG)

    # Categoria customizada em fallback offline filtra corretamente sem falhar
    res_custom_cat = svc.search_community_voices(project, search="", language="all", category="custom_cat")
    assert res_custom_cat["ok"] is True
    assert res_custom_cat["is_live"] is False
    assert res_custom_cat["total_count"] == 0

    fake_httpx.Client.return_value = _FakeHttpxClient(
        get_handler=lambda url, **kw: (_ for _ in ()).throw(httpx.ReadTimeout("read timeout"))
    )
    res_to = svc.search_community_voices(project, search="narracao", gender="feminino", age="adulto")
    assert res_to["ok"] is True
    assert res_to["is_live"] is False

    # Política pura de comunidade: inferência e filtros
    crit = parse_community_query(search="idoso narrador", gender="", age="", sort_by="popular")
    assert crit.inferred_api_age == "old"
    assert crit.inferred_api_gender == "male"
    assert crit.is_pure_profile_query is False

    pure_crit = parse_community_query(search="voz de menina")
    assert pure_crit.is_pure_profile_query is True
    assert pure_crit.inferred_api_age == "young"
    assert pure_crit.inferred_api_gender == "female"

    sample_catalog = [
        {"voice_id": "a", "name": "Voz A", "description": "desc", "age": "young", "gender": "female", "accent": "br", "language": "pt", "category": "community", "use_case": "narrative_story"},
        {"voice_id": "b", "name": "Voz B", "description": "desc", "age": "old", "gender": "male", "accent": "us", "language": "en", "category": "community", "use_case": "conversational"},
        {"voice_id": "c", "name": "Voz C", "description": "desc", "age": "middle_aged", "gender": "male", "accent": "br", "language": "pt", "category": "community", "use_case": "characters_animation"},
    ]
    items_f, total_f, more_f = filter_curated_community_voices(
        sample_catalog,
        parse_community_query(search="jovem", gender="mulher", age="crianca", accent="br", language="pt", category="narrative"),
        page=0,
        page_size=10,
    )
    assert total_f == 1
    assert more_f is False
    assert items_f[0]["voice_id"] == "a"

    apply_community_favorite_flags(
        items_f,
        account_favorited_ids={"a"},
        local_favorites=set(),
        local_unfavorited={"a"},
    )
    assert items_f[0]["is_favorited"] is False


def test_voice_profile_pt_en_minor_sanitization_and_950_limit() -> None:
    # Truncamento em 950 chars sem cortar palavras
    long_text = ("palavra " * 160).strip()
    truncated = truncate_voice_profile_prompt(long_text)
    assert len(truncated) <= 950
    assert truncated.endswith(".")

    # Prompt PT: menor de idade, adulto jovem, adulto, maduro e sem idade
    pt_minor = build_voice_profile_prompt_pt(
        {
            "idioma_nativo": "Português — Mineiro",
            "textura": ["Suave", "Aveludada"],
            "ritmo": "Moderado",
            "entonacao": ["Acolhedora (calorosa)", "Expressiva"],
            "emocoes": ["Alegria", "Ternura"],
            "contexto_uso": "Audiolivros infantis",
        },
        num_age=10,
        is_minor=True,
        g_pt="feminina",
    )
    assert "adulta jovem" in pt_minor
    assert "com sotaque" in pt_minor
    assert "textura suave e aveludada" in pt_minor
    assert "ritmo moderado" in pt_minor
    assert "entonação acolhedora, expressiva" in pt_minor
    assert "transmitindo alegria, ternura" in pt_minor
    assert "audiolivros infantis" in pt_minor
    assert len(pt_minor) <= 950

    pt_mature = build_voice_profile_prompt_pt({}, num_age=68, is_minor=False, g_pt="masculina")
    assert "madura" in pt_mature and "68 anos" in pt_mature

    pt_none = build_voice_profile_prompt_pt({}, num_age=None, is_minor=False, g_pt="feminina")
    assert "adulta jovem" in pt_none

    # Prompt EN completo com todos os 14 campos e faixas de clareza/autoridade
    en_prompt, gen, age_cat = build_voice_profile_prompt(
        {
            "idade": 12,
            "tipo_voz_classif": "Transmasculina",
            "idioma_nativo": "Português (Brasil)",
            "arquetipo": ["Mentor", "Narrador"],
            "textura": "Raspada",
            "clareza": "20",
            "ritmo": "Calmo",
            "entonacao": ["Séria"],
            "autoridade": 95,
            "emocoes": ["Confiança"],
            "contexto_uso": "Podcast",
            "ouvinte": "Adultos",
            "observacoes": "Som de estúdio seco.",
            "negativas": ["Robótica"],
        },
        lang="en",
    )
    assert gen == "male"
    assert age_cat == "young"
    assert "Young adult male voice" in en_prompt
    assert "20% clarity" in en_prompt
    assert "95% authority" in en_prompt
    assert "strictly avoiding sounding" in en_prompt
    assert len(en_prompt) <= 950

    # Faixas intermediárias de clareza, autoridade e classificações neutras
    en_mid, g_and, a_old = build_voice_profile_prompt(
        {"idade": 70, "tipo_voz_classif": "Andrógina", "clareza": 45, "autoridade": 40, "ouvinte": "Jovens"},
        lang="en",
    )
    assert g_and == ""
    assert a_old == "old"
    assert "45% clarity" in en_mid and "40% authority" in en_mid and "aimed at" in en_mid

    en_hi, _, _ = build_voice_profile_prompt(
        {"idade": 35, "tipo_voz_classif": "Não binária", "clareza": 88, "autoridade": 60, "contexto_uso": "Rádio"},
        lang="en",
    )
    assert "88% clarity" in en_hi and "60% authority" in en_hi and "ideal for" in en_hi

    # Texto de amostra garantido entre 105 e 950 chars
    short_sample = ensure_voice_design_sample_text("Oi.")
    assert 105 <= len(short_sample) <= 950
    huge_sample = ensure_voice_design_sample_text("teste " * 300)
    assert len(huge_sample) <= 950
    assert translate_profile_term("Expressiva (suave)", {"expressiva": "expressive"}) == "expressive"

    # Sanitização de JSON quebrado e termos de menoridade
    broken_json = '{"idade": 9, "tipo_voz_classif": "Infantil", "textura": ["Leve", "Clara"'
    sanitized, retry_prompt, was_san = normalize_and_sanitize_voice_design_prompt(broken_json)
    assert was_san is True
    assert "9 anos" not in sanitized
    assert len(sanitized) <= 950
    assert "Young adult" in retry_prompt

    raw_minor = "Voz de uma menina pequena de 8 anos de idade, child voice, muito jovem"
    san2, retry2, was_san2 = normalize_and_sanitize_voice_design_prompt(
        raw_minor, gender="female", age="child", accent="paulista"
    )
    assert was_san2 is True
    assert "child" not in san2.lower()
    assert "8 anos" not in san2.lower()
    assert "Age: young" in san2
    assert "female" in retry2


def test_voice_preview_cache_zero_cost_and_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, project = _build_service(tmp_path, monkeypatch)
    import backend.services.elevenlabs_service as el_mod

    wav_bytes = _make_wav_bytes(sr=22050, mono=True)
    get_count = {"n": 0}

    def _get_cdn(url: str, **kw: Any) -> _FakeResponse:
        if url.endswith("/voices"):
            return _FakeResponse(200, {"voices": []})
        get_count["n"] += 1
        return _FakeResponse(200, content=wav_bytes)

    fake_httpx = MagicMock()
    fake_httpx.Client.return_value = _FakeHttpxClient(get_handler=_get_cdn)
    monkeypatch.setattr(el_mod, "httpx", fake_httpx)

    vid = svc.VOICE_CATALOG[0]["voice_id"]
    svc.VOICE_CATALOG[0]["preview_url"] = "https://cdn.example/sample.wav"

    # 1ª chamada baixa da CDN e grava cache; 2ª chamada reutiliza LOCAL_CDN_CACHE sem novo GET
    r1 = svc.preview_voice_sample_zero_cost(project, vid)
    assert r1["ok"] is True
    assert r1["credits_charged"] == 0.0
    assert r1["preview_source"] == "ELEVENLABS_CDN_FREE_PREVIEW"
    assert get_count["n"] == 1

    r2 = svc.preview_voice_sample_zero_cost(project, vid)
    assert r2["preview_source"] == "LOCAL_CDN_CACHE"
    assert get_count["n"] == 1
    assert svc.audio_engine._play_buffer_nonblocking.call_count >= 2  # type: ignore[attr-defined]

    # Falha na CDN cai para síntese local offline sem gastar créditos
    fake_httpx.Client.return_value = _FakeHttpxClient(
        get_handler=lambda url, **kw: (_ for _ in ()).throw(httpx.ConnectError("offline"))
    )
    r_comm = svc.preview_community_voice(project, "comm-offline", "https://cdn.example/fail.mp3", "Voz Offline")
    assert r_comm["ok"] is True
    assert r_comm["credits_charged"] == 0.0
    assert (svc.preview_cache_dir / "offline_preview_comm-offline.wav").exists()

    # Preview de Voice Design gera amostra local se não existir
    r_design = svc.preview_voice_design_sample(project, "gen-vid-99")
    assert r_design["ok"] is True
    assert r_design["credits_charged"] == 0.0
    assert (svc.preview_cache_dir / "design_gen-vid-99.wav").exists()


def test_tts_client_http_errors_alignment_and_community_add_and_quota(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, project = _build_service(tmp_path, monkeypatch)
    import backend.services.elevenlabs_service as el_mod

    wav_b64 = base64.b64encode(_make_wav_bytes(sr=22050, mono=True)).decode("ascii")
    out_wav = tmp_path / "out_tts.wav"

    # Sucesso com tags [sad] ignoradas no alinhamento de caracteres
    chars = list("[sad] Olá mundo")
    starts = [i * 0.05 for i in range(len(chars))]
    ends = [(i + 1) * 0.05 for i in range(len(chars))]
    fake_httpx = MagicMock()
    fake_httpx.Client.return_value = _FakeHttpxClient(
        post_handler=lambda url, **kw: _FakeResponse(
            200,
            {
                "audio_base64": wav_b64,
                "alignment": {
                    "characters": chars,
                    "character_start_times_seconds": starts,
                    "character_end_times_seconds": ends,
                },
            },
        )
    )
    monkeypatch.setattr(el_mod, "httpx", fake_httpx)

    ok, dur_ms, word_timings, err = svc._call_elevenlabs_with_timestamps(
        voice_id="v1",
        model_id="eleven_v3",
        text="[sad] Olá mundo // nota interna",
        previous_text="Antes",
        next_text="Depois",
        stability=0.5,
        similarity_boost=0.8,
        style=0.3,
        seed=7,
        out_wav_path=out_wav,
    )
    assert ok is True
    assert err == ""
    assert dur_ms > 0
    assert out_wav.exists()
    assert [w[0] for w in word_timings] == ["Olá", "mundo"]

    # HTTP 401, 429, 500, áudio vazio e timeout
    for code in (401, 429, 500):
        fake_httpx.Client.return_value = _FakeHttpxClient(
            post_handler=lambda url, _c=code, **kw: _FakeResponse(_c, {}, text=f"error {_c}")
        )
        ok_e, _, _, err_e = svc._call_elevenlabs_with_timestamps(
            "v1", "eleven_v3", "Oi", None, None, 0.5, 0.7, 0.2, None, out_wav
        )
        assert ok_e is False
        assert f"HTTP_{code}" in err_e

    fake_httpx.Client.return_value = _FakeHttpxClient(
        post_handler=lambda url, **kw: _FakeResponse(200, {"audio_base64": ""})
    )
    ok_empty, _, _, err_empty = svc._call_elevenlabs_with_timestamps(
        "v1", "eleven_v3", "Oi", None, None, 0.5, 0.7, 0.2, None, out_wav
    )
    assert ok_empty is False and err_empty == "EMPTY_AUDIO_BASE64"

    fake_httpx.Client.return_value = _FakeHttpxClient(
        post_handler=lambda url, **kw: (_ for _ in ()).throw(httpx.TimeoutException("timed out"))
    )
    ok_to, _, _, err_to = svc._call_elevenlabs_with_timestamps(
        "v1", "eleven_v3", "Oi", None, None, 0.5, 0.7, 0.2, None, out_wav
    )
    assert ok_to is False and "TimeoutException" in err_to

    # Payload não-áudio rejeitado sem envenenar cache WAV e estimativa proporcional sem palavras
    pcm_raw = np.array([0, 1000, -1000, 2000], dtype=np.int16).tobytes()
    with pytest.raises(ValueError) as exc_info:
        svc._decode_audio_bytes_to_stereo(pcm_raw)
    assert "Payload de áudio inválido" in str(exc_info.value)
    assert "(8B)" in str(exc_info.value)
    prop_empty = svc._estimate_word_timings_proportional("[whispers]", 1000)
    assert prop_empty[0][0] == "..."

    # Formatação de erro de API e máscara de chave
    assert "Saldo de créditos" in svc._format_api_error_message("MARA", "quota_exceeded")
    assert "chave inválida" in svc._format_api_error_message("MARA", "HTTP_401 unauthorized")
    assert "timeout" in svc._format_api_error_message("MARA", "timeout genérico")
    svc._api_key = "short"
    assert svc._masked_key() == "****"
    svc._api_key = "sk_1234567890abcdef"
    assert svc._masked_key() == "sk_1...cdef"

    # Adição de voz da comunidade: limite atingido (400) e sucesso (200)
    fake_httpx.Client.return_value = _FakeHttpxClient(
        post_handler=lambda url, **kw: _FakeResponse(400, {}, text="voice_limit_reached")
    )
    res_lim = svc.add_community_voice_to_account(project, "owner1", "vid-lim", "Nova Voz")
    assert res_lim["ok"] is False and res_lim["error"] == "voice_limit_reached"

    fake_httpx.Client.return_value = _FakeHttpxClient(
        post_handler=lambda url, **kw: _FakeResponse(200, {"voice_id": "vid-added-live"})
    )
    res_add = svc.add_community_voice_to_account(
        project, "owner1", "vid-comm", "Voz Comunidade", target_speaker="MARA", as_layer=False
    )
    assert res_add["ok"] is True
    assert res_add["voice_id"] == "vid-added-live"
    assert project.voice_cast["MARA"].voice_id == "vid-added-live"

    # Cota / assinatura ao vivo (200) e fallback em erro
    fake_httpx.Client.return_value = _FakeHttpxClient(
        get_handler=lambda url, **kw: _FakeResponse(
            200, {"tier": "creator", "character_count": 2500, "character_limit": 100000}
        )
    )
    quota_ok = svc.get_subscription_and_cost_status(project, fetch_live=True)
    assert quota_ok["ok"] is True
    assert quota_ok["subscription"]["live_from_api"] is True
    assert quota_ok["subscription"]["remaining_credits"] == 97500

    # Modo qualidade
    qm = svc.toggle_quality_mode(project, direction=1)
    assert qm["ok"] is True
    assert qm["quality_mode"] in ("DRAFT_FLASH", "STUDIO_V3")


def test_catalog_search_cycle_speaker_and_config_auth_and_quota_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, project = _build_service(tmp_path, monkeypatch, api_key="")
    import backend.services.elevenlabs_service as el_mod

    # Ciclagem bidirecional e alvo explícito de voz do elenco (com trilha na fala ativa)
    from backend.models.project import VoiceTrack

    line = project.acts[0].scenes[0].lines[0]
    line.voice_tracks = [
        VoiceTrack(id="trk-1", voice_id="old", voice_name="Antiga", speaker="MARA", label="Voz (Antiga)"),
        VoiceTrack(id="trk-2", voice_id="old2", voice_name="Camada", speaker="", label="Camada: Extra"),
    ]
    c1 = svc.cycle_speaker_voice(project, "mara", direction=1)
    assert c1["ok"] is True
    assert line.voice_tracks[0].voice_id == c1["voice_id"]
    assert line.voice_tracks[0].label.startswith("Voz (")
    assert line.voice_tracks[1].label == "Camada: Extra"

    c2 = svc.cycle_speaker_voice(project, "MARA", direction=-1)
    assert c2["ok"] is True
    c3 = svc.cycle_speaker_voice(project, "MARA", target_voice_id=svc.VOICE_CATALOG[0]["voice_id"])
    assert c3["voice_id"] == svc.VOICE_CATALOG[0]["voice_id"]

    # Busca com filtros de idade adulto, idioma e categoria customizada
    res_adult = svc.search_voice_catalog(project, age="adulto", language="pt", category="premade")
    assert res_adult["ok"] is True
    res_none = svc.search_voice_catalog(project, query="nao_existe_xyz_999")
    assert res_none["count"] == 0

    # Configuração de chave API, máscara vazia e migração de metadados legados
    assert svc._masked_key() == "NÃO_CONFIGURADA"
    svc.config_path.write_text('{"api_key": "legacy"}', encoding="utf-8")
    set_res = svc.set_api_key("sk_live_9876543210", project)
    assert set_res["ok"] is True
    assert set_res["api_key_configured"] is True
    assert not svc.config_path.exists()

    legacy_meta = tmp_path / "legacy_meta.json"
    legacy_meta.write_text('{"duration_ms": 420, "words": []}', encoding="utf-8")
    loaded = svc._load_cache_meta_by_key("k-legacy", legacy_path=legacy_meta)
    assert loaded is not None and loaded["duration_ms"] == 420
    assert not legacy_meta.exists()

    rem_res = svc.set_api_key("", project)
    assert rem_res["api_key_configured"] is False
    assert "Simulação Acústica Offline" in rem_res["spoken"]

    # Toggle de qualidade por alvo explícito, sem direção e com direção negativa
    q_target = svc.toggle_quality_mode(project, target_mode="STUDIO_V3")
    assert q_target["quality_mode"] == "STUDIO_V3"
    q_flip = svc.toggle_quality_mode(project)
    assert q_flip["quality_mode"] == "DRAFT_FLASH"
    q_back = svc.toggle_quality_mode(project, direction=-1)
    assert q_back["quality_mode"] == "STUDIO_V3"

    # Cota sem chave e com chave porém erro HTTP na API
    q_no_key = svc.get_subscription_and_cost_status(project, fetch_live=False)
    assert q_no_key["subscription"]["live_from_api"] is False
    assert "Simulação Local" in q_no_key["subscription"]["tier"]

    svc._api_key = "sk_test_999999999"
    fake_httpx = MagicMock()
    fake_httpx.Client.return_value = _FakeHttpxClient(
        get_handler=lambda url, **kw: (_ for _ in ()).throw(httpx.ConnectError("offline"))
    )
    monkeypatch.setattr(el_mod, "httpx", fake_httpx)
    q_err = svc.get_subscription_and_cost_status(project, fetch_live=True)
    assert q_err["subscription"]["live_from_api"] is False

    # Favoritos locais e delegação de remoção
    fav_res = svc.toggle_voice_favorite(project, svc.VOICE_CATALOG[0]["voice_id"], "Voz 1")
    assert fav_res["ok"] is True
    svc.clear_local_voice_favorites_for_test()
    assert svc._local_voice_favorites == {}


def test_sfx_generation_policy_api_cache_and_procedural_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, _ = _build_service(tmp_path, monkeypatch)
    import backend.services.elevenlabs_service as el_mod
    from backend.services.elevenlabs.sfx_synthesis_policy import (
        adapt_sfx_prompt_to_english,
        generate_procedural_sfx,
        strip_accents,
    )

    assert strip_accents("") == ""
    assert strip_accents("Trovão e chuva") == "Trovao e chuva"
    assert adapt_sfx_prompt_to_english("   ") == "cinematic sound effect"
    en_rain = adapt_sfx_prompt_to_english("chuva forte com trovão")
    assert len(en_rain) > 0

    # Todos os 6 ramos de síntese procedural (chuva, trovão, passos, porta, vento, genérico)
    for prompt_en in (
        "heavy rain water",
        "loud thunder explosion",
        "footstep running",
        "wooden door creak slam",
        "cold wind ambience",
        "metallic mysterious chime",
    ):
        arr = generate_procedural_sfx(prompt_en, duration_sec=1.2, loop=True, sr=22050)
        assert arr.ndim == 2 and arr.shape[1] == 2
        assert np.all(np.isfinite(arr))
        assert float(np.max(np.abs(arr))) <= 0.96

    # Geração via API simulada com resample (22050 -> 44100), inspeção e cache hit na 2ª chamada
    wav_22k = _make_wav_bytes(sr=22050, mono=True, duration_sec=0.1)
    post_calls = {"n": 0}

    def _post_sfx(url: str, **kw: Any) -> _FakeResponse:
        post_calls["n"] += 1
        return _FakeResponse(200, content=wav_22k)

    fake_httpx = MagicMock()
    fake_httpx.Client.return_value = _FakeHttpxClient(post_handler=_post_sfx)
    monkeypatch.setattr(el_mod, "httpx", fake_httpx)

    librarian_ok = MagicMock()
    librarian_ok.inspect_audio_file.return_value = {"duration_ms": 100}
    r1 = svc.generate_sound_effect(
        "Chuva suave",
        duration_seconds=1.0,
        loop=True,
        output_library_folder=tmp_path / "custom_lib",
        sfx_librarian=librarian_ok,
    )
    assert r1["ok"] is True
    assert r1["cached"] is False
    assert r1["asset_meta"] == {"duration_ms": 100}
    assert Path(r1["file_path"]).exists()
    assert post_calls["n"] == 1

    # 2ª chamada usa cache SHA-256 sem novo POST; erro no librarian grava ANOMALY sem falhar
    librarian_err = MagicMock()
    librarian_err.inspect_audio_file.side_effect = RuntimeError("erro dsp")
    r2 = svc.generate_sound_effect(
        "Chuva suave",
        duration_seconds=1.0,
        loop=True,
        output_library_folder=tmp_path / "custom_lib",
        sfx_librarian=librarian_err,
    )
    assert r2["ok"] is True
    assert r2["cached"] is True
    assert post_calls["n"] == 1

    # Erro HTTP em runtime não-teste retorna ok=False; em runtime de teste cai para procedural
    fake_httpx.Client.return_value = _FakeHttpxClient(
        post_handler=lambda url, **kw: _FakeResponse(500, text="server error")
    )
    monkeypatch.setattr(svc, "_is_test_runtime", lambda: False)
    r_prod_err = svc.generate_sound_effect("Explosão rara", duration_seconds=0.8)
    assert r_prod_err["ok"] is False

    monkeypatch.setattr(svc, "_is_test_runtime", lambda: True)
    r_fallback = svc.generate_sound_effect("Explosão rara", duration_seconds=0.8)
    assert r_fallback["ok"] is True
    assert Path(r_fallback["file_path"]).exists()


def test_voice_design_previews_save_profile_and_voice_layer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc, project = _build_service(tmp_path, monkeypatch)
    import backend.services.elevenlabs_service as el_mod

    # Perfil vocal (update_speaker_voice_profile)
    prof_res = svc.update_speaker_voice_profile(
        project,
        speaker="elena",
        profile={
            "idade": 28,
            "tipo_voz_classif": "Feminina",
            "textura": ["Aveludada"],
            "ritmo": "Calmo",
            "observacoes": "   ",
            "negativas": [],
            "campo_ignorado": "nao entra",
        },
    )
    assert prof_res["ok"] is True
    assert prof_res["speaker"] == "ELENA"
    assert "campo_ignorado" not in prof_res["voice_profile"]
    assert "observacoes" not in prof_res["voice_profile"]
    assert project.voice_cast["ELENA"].voice_profile == prof_res["voice_profile"]

    # Voice Design Previews: prompt vazio, retry após 422 -> 200 live, e fallback offline
    empty_res = svc.generate_voice_design_previews(project, prompt="   ")
    assert empty_res["ok"] is False

    wav_b64 = base64.b64encode(_make_wav_bytes(sr=22050, mono=True)).decode("ascii")
    vd_calls = {"n": 0}

    def _post_vd(url: str, **kw: Any) -> _FakeResponse:
        vd_calls["n"] += 1
        if vd_calls["n"] == 1:
            return _FakeResponse(422, text="policy rejected")
        return _FakeResponse(
            200,
            {
                "previews": [
                    {"generated_voice_id": "gvid-1", "audio_base_64": wav_b64, "duration_secs": 2.4},
                    {"generated_voice_id": "gvid-2", "audio_base_64": wav_b64, "duration_secs": 2.6},
                ]
            },
        )

    fake_httpx = MagicMock()
    fake_httpx.Client.return_value = _FakeHttpxClient(post_handler=_post_vd)
    monkeypatch.setattr(el_mod, "httpx", fake_httpx)

    res_vd_live = svc.generate_voice_design_previews(project, prompt="Voz jovem calorosa", gender="female")
    assert res_vd_live["ok"] is True
    assert res_vd_live["is_live"] is True
    assert res_vd_live["prompt_sanitized"] is True
    assert vd_calls["n"] == 2
    assert (svc.preview_cache_dir / "design_gvid-1.wav").exists()

    # Fallback local formântico em caso de erro de rede
    fake_httpx.Client.return_value = _FakeHttpxClient(
        post_handler=lambda url, **kw: (_ for _ in ()).throw(httpx.ConnectError("down"))
    )
    res_vd_off = svc.generate_voice_design_previews(project, prompt="Narrador grave")
    assert res_vd_off["ok"] is True
    assert res_vd_off["is_live"] is False
    assert len(res_vd_off["previews"]) == 3

    # Salvamento de Voice Design: nome vazio, limite atingido (400) e sucesso (200) escalando personagem
    assert svc.create_designed_voice(project, "gvid-1", "   ")["ok"] is False
    fake_httpx.Client.return_value = _FakeHttpxClient(
        post_handler=lambda url, **kw: _FakeResponse(400, text="voice_limit_reached")
    )
    assert svc.create_designed_voice(project, "gvid-1", "Elena Nova")["error"] == "voice_limit_reached"

    fake_httpx.Client.return_value = _FakeHttpxClient(
        post_handler=lambda url, **kw: _FakeResponse(200, {"voice_id": "perm-elena-1"})
    )
    saved = svc.create_designed_voice(
        project, "gvid-1", "Elena Nova", "Timbre suave", target_speaker="ELENA"
    )
    assert saved["ok"] is True
    assert saved["voice_id"] == "perm-elena-1"
    assert project.voice_cast["ELENA"].voice_id == "perm-elena-1"
    assert (svc.preview_cache_dir / "cdn_preview_perm-elena-1.wav").exists()

    # Anexação de camada vocal (append_voice_layer): fala inexistente, sucesso com fallback de voz restrita e cache hit
    assert svc.append_voice_layer(project, "ln-inexistente", "v1", "V1")["ok"] is False

    layer_calls = {"n": 0}

    def _post_layer_tts(url: str, **kw: Any) -> _FakeResponse:
        layer_calls["n"] += 1
        if layer_calls["n"] == 1:
            return _FakeResponse(403, text="paid_plan_required")
        return _FakeResponse(
            200,
            {
                "audio_base64": wav_b64,
                "alignment": {
                    "characters": list("Olá"),
                    "character_start_times_seconds": [0.0, 0.1, 0.2],
                    "character_end_times_seconds": [0.1, 0.2, 0.3],
                },
            },
        )

    fake_httpx.Client.return_value = _FakeHttpxClient(post_handler=_post_layer_tts)
    lay1 = svc.append_voice_layer(project, "ln-1", "vid-restrita", "Voz Coro (Pro)")
    assert lay1["ok"] is True
    assert layer_calls["n"] == 2
    assert len(project.acts[0].scenes[0].lines[0].voice_tracks) >= 1

    # 2ª chamada com a voz substituta efetivamente salva reutiliza cache SHA-256 sem novo POST
    effective_vid = lay1["track"]["voice_id"]
    lay2 = svc.append_voice_layer(project, "ln-1", effective_vid, lay1["track"]["voice_name"])
    assert lay2["ok"] is True
    assert layer_calls["n"] == 2

    # Erro de API em modo produção retorna ok=False sem fallback offline
    fake_httpx.Client.return_value = _FakeHttpxClient(
        post_handler=lambda url, **kw: _FakeResponse(500, text="internal error")
    )
    monkeypatch.setattr(svc, "_is_test_runtime", lambda: False)
    lay_err = svc.append_voice_layer(project, "ln-1", "vid-outra-err", "Outra Voz")
    assert lay_err["ok"] is False
    assert "api_error_note" in lay_err

    # Sem chave em modo produção retorna ok=False
    svc._api_key = ""
    lay_nokey = svc.append_voice_layer(project, "ln-1", "vid-sem-chave", "Sem Chave")
    assert lay_nokey["ok"] is False
    assert "não configurada" in lay_nokey["spoken"]
