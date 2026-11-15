# Role: policy
"""Testes TDD da Onda 3 (Spec 0003):
1. Criptografia e descriptografia round-trip via Windows DPAPI (`dpapi_encrypt` / `dpapi_decrypt`).
2. Migração transparente de `data/elevenlabs_config.json` legado em texto plano para `dpapi_encrypted_key`
   sem deixar a chave em claro no arquivo JSON.
"""

from __future__ import annotations

import json
from pathlib import Path

from backend.services.dpapi_vault import (
    dpapi_decrypt,
    dpapi_encrypt,
    load_api_key_from_config,
    save_api_key_to_config,
)


def test_scenario_1_dpapi_roundtrip_encryption() -> None:
    secret = "sk_live_echosphere_test_key_987654321"
    token = dpapi_encrypt(secret)
    assert token.startswith("dpapi:v1:")
    assert secret not in token
    recovered = dpapi_decrypt(token)
    assert recovered == secret


def test_scenario_2_transparent_migration_from_plaintext_json(tmp_path: Path) -> None:
    cfg = tmp_path / "elevenlabs_config.json"
    plain_key = "sk_legacy_plaintext_key_123456"
    cfg.write_text(json.dumps({"api_key": plain_key, "updated_at": 1000}), encoding="utf-8")

    # Ao carregar pela primeira vez, retorna a chave e migra o JSON em disco para DPAPI
    loaded = load_api_key_from_config(cfg)
    assert loaded == plain_key

    raw_after = cfg.read_text(encoding="utf-8")
    assert plain_key not in raw_after
    parsed = json.loads(raw_after)
    assert "api_key" not in parsed
    assert parsed.get("dpapi_encrypted_key", "").startswith("dpapi:v1:")

    # Segunda leitura lê diretamente do blob DPAPI
    assert load_api_key_from_config(cfg) == plain_key

    # Limpar a chave grava token vazio
    save_api_key_to_config(cfg, "")
    assert load_api_key_from_config(cfg) == ""


def test_scenario_3_live_runtime_rejects_offline_mock_when_quota_exceeded(monkeypatch) -> None:
    import backend.main as bm

    svc = bm.state.elevenlabs
    monkeypatch.setattr(svc, "_is_test_runtime", lambda: False)
    monkeypatch.setattr(svc, "_api_key", "sk_live_real_user_key_test")
    monkeypatch.setattr(
        svc,
        "_call_elevenlabs_with_timestamps",
        lambda **kwargs: (False, 0, [], 'HTTP_401:{"detail":{"code":"quota_exceeded"}}'),
    )
    proj = bm.state.project
    line = proj.acts[0].scenes[0].lines[0]
    res = svc.generate_dialogue_line(
        project=proj,
        line_id=line.id,
        force_new_take=True,
        auto_play=False,
    )
    assert res["ok"] is False
    assert "Saldo de créditos da ElevenLabs insuficiente" in res["spoken"]


def test_voice_catalog_search_handles_all_languages_and_age_synonyms(monkeypatch) -> None:
    import backend.main as bm
    from backend.models.project import ProjectModel

    svc = bm.state.elevenlabs
    monkeypatch.setattr(
        svc,
        "_live_voices_cache",
        [
            {
                "voice_id": "v-user-1",
                "voice_name": "Jão Autoral (Minha Voz — Liberada na API)",
                "description": "Timbre masculino brasileiro",
                "category": "cloned",
                "gender": "Masculino",
                "age": "Meia-idade",
                "accent": "Brazilian",
                "language": "pt, en",
                "use_case": "Voz Autoral do Usuário",
                "preview_url": "",
                "stability": 0.5,
                "similarity_boost": 0.78,
                "style": 0.4,
                "pitch_hz": 110.0,
            }
        ],
    )
    proj = ProjectModel(id="p-vc", title="Teste Vozes")

    res_all = svc.search_voice_catalog(proj, language="all")
    assert res_all["count"] > 0
    assert any(v["voice_id"] == "v-user-1" for v in res_all["items"])

    res_adult = svc.search_voice_catalog(proj, age="Adulto", language="all")
    assert any(v["voice_id"] == "v-user-1" for v in res_adult["items"])

    res_cloned = svc.search_voice_catalog(proj, category="generated", language="all")
    assert any(v["voice_id"] == "v-user-1" for v in res_cloned["items"])

