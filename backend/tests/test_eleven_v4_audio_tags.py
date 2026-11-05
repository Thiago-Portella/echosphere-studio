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
