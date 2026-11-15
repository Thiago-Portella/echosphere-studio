"""
Migração para a geração Eleven v4 (eleven_v4 / eleven_v4_turbo) e Audio Tags inline.

Garante que:
- Os dois modos de qualidade usem exclusivamente modelos v4 (que interpretam `[sad]`, `[sighs]`...).
- As Audio Tags sejam enviadas intactas no campo `text` da ElevenLabs (junto com previous/next_text).
- As Audio Tags NUNCA virem WordTokens navegáveis/cortáveis na timeline (inclusive tags com
  espaços, vírgulas ou grudadas na palavra seguinte).
- A troca de modo registre o model_id v4 na Caixa-Preta (ELEVENLABS_CONFIG).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Tuple
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.main import app, state
from backend.services import elevenlabs_service as el_mod
from backend.services.elevenlabs_context_policy import (
    close_open_sentence_ending,
    has_leading_audio_tag,
    prepare_elevenlabs_v4_context,
    restore_original_initial_in_words,
)

client = TestClient(app)


def _fake_alignment(text: str) -> Dict[str, Any]:
    chars = list(text)
    starts = [i * 0.05 for i in range(len(chars))]
    ends = [(i + 1) * 0.05 for i in range(len(chars))]
    return {"characters": chars, "character_start_times_seconds": starts, "character_end_times_seconds": ends}


def _words(timings: List[Tuple[str, int, int]]) -> List[str]:
    return [w for w, _, _ in timings]


class TestElevenV4Models:
    def test_only_v4_models_are_mapped(self) -> None:
        ids = {info["model_id"] for info in el_mod.ElevenLabsDialogueService.MODEL_MAP.values()}
        assert ids == {"eleven_v4", "eleven_v4_turbo"}
        assert el_mod.ElevenLabsDialogueService.MODEL_MAP["DRAFT_FLASH"]["model_id"] == "eleven_v4_turbo"
        assert el_mod.ElevenLabsDialogueService.MODEL_MAP["DRAFT_FLASH"]["credit_multiplier"] == 0.5
        assert el_mod.ElevenLabsDialogueService.MODEL_MAP["STUDIO_V3"]["model_id"] == "eleven_v4"
        assert el_mod.ElevenLabsDialogueService.MODEL_MAP["STUDIO_V3"]["credit_multiplier"] == 1.0

    def test_mode_switch_reports_v4_and_records_telemetry(self) -> None:
        original = state.project.settings.elevenlabs_quality_mode
        events: List[Dict[str, Any]] = []
        real_record = state.elevenlabs.telemetry.record_event

        def _spy(evt: Dict[str, Any]) -> Any:
            events.append(evt)
            return real_record(evt)

        try:
            with patch.object(state.elevenlabs.telemetry, "record_event", side_effect=_spy):
                r1 = client.post("/api/elevenlabs/config", json={"quality_mode": "STUDIO_V3"})
                r2 = client.post("/api/elevenlabs/config", json={"quality_mode": "DRAFT_FLASH"})
            assert r1.status_code == 200 and r2.status_code == 200
            assert r1.json()["model_id"] == "eleven_v4"
            assert r2.json()["model_id"] == "eleven_v4_turbo"
            assert "v4" in r1.json()["spoken"] and "v4 Turbo" in r2.json()["spoken"]
            cfg_models = [e["details"]["model_id"] for e in events if e.get("category") == "ELEVENLABS_CONFIG"]
            assert cfg_models[-2:] == ["eleven_v4", "eleven_v4_turbo"]
        finally:
            state.project.settings.elevenlabs_quality_mode = original


class TestAudioTagsPayload:
    def test_tags_and_context_sent_intact_to_v4(self, tmp_path: Path) -> None:
        captured: Dict[str, Any] = {}

        class _FakeClient:
            def __init__(self, *a: Any, **k: Any) -> None:
                pass

            def __enter__(self) -> "_FakeClient":
                return self

            def __exit__(self, *a: Any) -> None:
                return None

            def post(self, url: str, headers: Any = None, json: Any = None, **k: Any) -> Any:
                captured["payload"] = json
                raise RuntimeError("stop after capture")

        with patch.object(el_mod.httpx, "Client", _FakeClient):
            state.elevenlabs._call_elevenlabs_with_timestamps(
                voice_id="v",
                model_id="eleven_v4",
                text="[sad] Tudo está mais caro...  [sighs]",
                previous_text="[thoughtful] Eu sei que está muito difícil.",
                next_text="[sad] A conta aumentou.",
                stability=0.55,
                similarity_boost=0.75,
                style=0.3,
                seed=None,
                out_wav_path=tmp_path / "x.wav",
            )

        payload = captured["payload"]
        assert payload["model_id"] == "eleven_v4"
        assert payload["text"].startswith("[sad] Tudo está mais caro...")
        assert payload["text"].rstrip().endswith("[sighs]")
        assert payload["previous_text"].startswith("[thoughtful]")
        assert payload["next_text"].startswith("[sad]")

    def test_untagged_lowercase_continuation_closes_previous_context_and_preserves_words(
        self, tmp_path: Path
    ) -> None:
        """Reproduz o bug real da sessão `session_20261110_071554` (`roteiro-cuidado`, Fala 7 -> Fala 8):
        Quando `text` não tem `[tag]` no início e começa em minúscula logo após `previous_text` aberto
        com tags (`[sighs softly, content] Bom... [short pause]`), o payload enviado à ElevenLabs deve:
        1) Limpar as tags `[...]` de `previous_text`/`next_text` e fechar `Bom...` em `Bom.`;
        2) Capitalizar apenas o 1º caractere do payload (`Seja por escolha sua...`) sem alterar o custo
           de caracteres (`len(payload['text']) == len(text)`);
        3) Restaurar a grafia minúscula original (`seja`) nos `WordToken`s alinhados do roteiro.
        """
        import base64
        import io
        import numpy as np
        import soundfile as sf

        captured: Dict[str, Any] = {}
        sr = 44100
        silent_wav_buf = io.BytesIO()
        sf.write(silent_wav_buf, np.zeros((sr, 2), dtype=np.float32), sr, format="WAV")
        b64_audio = base64.b64encode(silent_wav_buf.getvalue()).decode("ascii")

        class _FakeSuccessClient:
            def __init__(self, *a: Any, **k: Any) -> None:
                pass

            def __enter__(self) -> "_FakeSuccessClient":
                return self

            def __exit__(self, *a: Any) -> None:
                return None

            def post(self, url: str, headers: Any = None, json: Any = None, **k: Any) -> Any:
                captured["payload"] = json
                sent_text = json["text"]

                class _Resp:
                    status_code = 200
                    text = "OK"

                    @staticmethod
                    def json() -> Dict[str, Any]:
                        return {
                            "audio_base64": b64_audio,
                            "alignment": _fake_alignment(sent_text),
                        }

                return _Resp()

        raw_prev = "[sighs softly, content] Bom... [short pause]"
        raw_text = (
            "seja por escolha sua... ou por obrigação... [pause] "
            "[gentle, deeply affectionate, trusting] você cuida de mim."
        )
        raw_next = "[warm] Obrigada por estar aqui..."

        with patch.object(el_mod.httpx, "Client", _FakeSuccessClient):
            ok, dur_ms, word_timings, err = state.elevenlabs._call_elevenlabs_with_timestamps(
                voice_id="v",
                model_id="eleven_v4",
                text=raw_text,
                previous_text=raw_prev,
                next_text=raw_next,
                stability=0.50,
                similarity_boost=0.75,
                style=0.35,
                seed=None,
                out_wav_path=tmp_path / "line8.wav",
            )

        assert ok is True and err == ""
        assert dur_ms == 1000
        payload = captured["payload"]
        assert payload["previous_text"] == "Bom."
        assert payload["next_text"] == "Obrigada por estar aqui..."
        assert payload["text"].startswith("Seja por escolha sua...")
        assert len(payload["text"]) == len(raw_text)
        # O token alinhado salvo no roteiro preserva exatamente a caixa minúscula escrita pelo autor:
        assert word_timings[0][0] == "seja"
        assert "[pause]" not in _words(word_timings)

    def test_context_policy_handles_tag_only_previous_line_and_punctuation_variants(self) -> None:
        assert has_leading_audio_tag("  [accepting] seja por escolha") is True
        assert has_leading_audio_tag("seja por escolha [pause] você cuida") is False
        assert close_open_sentence_ending("Bom...") == "Bom."
        assert close_open_sentence_ending("Bom…") == "Bom."
        assert close_open_sentence_ending("Entendo,") == "Entendo."
        assert close_open_sentence_ending("Espera;") == "Espera."
        assert close_open_sentence_ending("Veja:") == "Veja."
        assert close_open_sentence_ending("Bom") == "Bom."
        assert close_open_sentence_ending("Tudo bem?") == "Tudo bem?"
        assert close_open_sentence_ending("Sim!") == "Sim!"
        assert close_open_sentence_ending('"Tudo bem?"') == '"Tudo bem?"'
        assert close_open_sentence_ending('"Bom..."') == '"Bom."'

        # Se a fala anterior tinha apenas tags de respiração/pausa, safe_prev vira None (não envia lixo vazio)
        p_txt, safe_prev, safe_next, restored = prepare_elevenlabs_v4_context(
            text="então vamos começar.",
            previous_text="[sighs] [long pause]",
            next_text=None,
        )
        assert p_txt == "Então vamos começar."
        assert safe_prev is None
        assert safe_next is None
        restored_words = restore_original_initial_in_words(
            [("Então", 0, 200), ("vamos", 220, 400)],
            "então vamos começar.",
            restored,
        )
        assert restored_words[0][0] == "então"

        # Continuações iniciadas com reticências, travessão ou aspas antes da 1ª letra minúscula:
        for raw_cont, expected_payload, fake_tokens, expected_first_tokens in [
            ("...seja por escolha", "...Seja por escolha", [("...Seja", 0, 200), ("por", 210, 300)], ["...seja", "por"]),
            ("— seja por escolha", "— Seja por escolha", [("—", 0, 80), ("Seja", 90, 250)], ["—", "seja"]),
            ('"seja por escolha"', '"Seja por escolha"', [('"Seja', 0, 200), ("por", 210, 300)], ['"seja', "por"]),
        ]:
            p_c, _, _, rest_c = prepare_elevenlabs_v4_context(raw_cont, "Bom...", None)
            assert p_c == expected_payload and len(p_c) == len(raw_cont)
            restored_c = restore_original_initial_in_words(fake_tokens, raw_cont, rest_c)
            assert [w for w, _, _ in restored_c] == expected_first_tokens

    def test_cache_hash_invalidates_untagged_lowercase_bleed_while_preserving_uppercase_hashes(self) -> None:
        import hashlib

        svc = state.elevenlabs
        # Falas iniciadas em maiúscula ou com [tag] mantêm hash SHA-256 canônico 100% idêntico (0 créditos extras):
        h_upper = svc.compute_line_cache_hash("v1", "eleven_v4", "Olá mundo.", "NEUTRO", 0.50, 0.75, 0.30, 0)
        expected_upper = hashlib.sha256(
            "v1|eleven_v4|Olá mundo.|NEUTRO|0.50|0.75|0.30|seed=0".encode("utf-8")
        ).hexdigest()[:20]
        assert h_upper == expected_upper

        h_tagged = svc.compute_line_cache_hash("v1", "eleven_v4", "[accepting] seja por escolha", "NEUTRO", 0.50, 0.75, 0.30, 0)
        expected_tagged = hashlib.sha256(
            "v1|eleven_v4|[accepting] seja por escolha|NEUTRO|0.50|0.75|0.30|seed=0".encode("utf-8")
        ).hexdigest()[:20]
        assert h_tagged == expected_tagged

        # Falas sem tag iniciadas em minúscula (inclusive após reticências) invalidam o hash legado vazado:
        legacy_bleed_hash = hashlib.sha256(
            "v1|eleven_v4|seja por escolha sua...|NEUTRO|0.50|0.75|0.35|seed=0".encode("utf-8")
        ).hexdigest()[:20]
        h_lower_untagged = svc.compute_line_cache_hash("v1", "eleven_v4", "seja por escolha sua...", "NEUTRO", 0.50, 0.75, 0.35, 0)
        h_upper_untagged = svc.compute_line_cache_hash("v1", "eleven_v4", "Seja por escolha sua...", "NEUTRO", 0.50, 0.75, 0.35, 0)
        assert h_lower_untagged != legacy_bleed_hash
        assert h_lower_untagged == h_upper_untagged

        legacy_ellipsis_hash = hashlib.sha256(
            "v1|eleven_v4|...seja por escolha|NEUTRO|0.50|0.75|0.35|seed=0".encode("utf-8")
        ).hexdigest()[:20]
        h_ellipsis_untagged = svc.compute_line_cache_hash("v1", "eleven_v4", "...seja por escolha", "NEUTRO", 0.50, 0.75, 0.35, 0)
        assert h_ellipsis_untagged != legacy_ellipsis_hash


class TestAudioTagsNeverBecomeWords:
    def test_alignment_skips_simple_multiword_and_glued_tags(self) -> None:
        svc = state.elevenlabs
        text = "[reassuring, trails off]Você merece [short pause] mais tempo… [sighs]"
        timings = svc._convert_char_alignment_to_words(text, _fake_alignment(text), 5000)
        assert _words(timings) == ["Você", "merece", "mais", "tempo…"]
        # O tempo da primeira palavra começa depois da tag (a tag ocupa áudio/silêncio próprio)
        tag_len = len("[reassuring, trails off]")
        assert timings[0][1] == int(tag_len * 0.05 * 1000)

    def test_alignment_with_only_tags_falls_back_without_tag_words(self) -> None:
        svc = state.elevenlabs
        text = "[long pause]"
        timings = svc._convert_char_alignment_to_words(text, _fake_alignment(text), 1200)
        assert all("[" not in w and "]" not in w for w in _words(timings))

    def test_proportional_estimate_strips_tags(self) -> None:
        svc = state.elevenlabs
        timings = svc._estimate_word_timings_proportional(
            "[sad] É como se você fosse facilmente substituível… [long pause] [reassuring] Mas eu sei", 6000
        )
        words = _words(timings)
        assert words[0] == "É"
        assert all("[" not in w and "]" not in w for w in words)
        assert "pause]" not in words and "[long" not in words
