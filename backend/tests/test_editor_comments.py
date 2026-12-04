"""
Comentários do Editor (`//`) no Roteiro Vivo.

Garante que trechos iniciados por `//` (como em linguagens de programação) sejam preservados
como notas do editor, mas NUNCA virem fala, palavra navegável, personagem, hash de cache,
custo de créditos ou texto enviado à ElevenLabs.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.main import app, state
from backend.models.project import DialogueLine
from backend.services import elevenlabs_service as el_mod
from backend.services.editor_comments import (
    format_line_comment_only_spoken,
    split_editor_comment,
    strip_editor_comments,
)

client = TestClient(app)


def _all_lines() -> List[DialogueLine]:
    return [ln for act in state.project.acts for sc in act.scenes for ln in sc.lines]


class TestEditorCommentSyntax:
    def test_split_whole_line_inline_and_urls(self) -> None:
        assert split_editor_comment("// chuva forte ao fundo") == ("", "chuva forte ao fundo")
        assert split_editor_comment("Eu vejo você. // respirar antes") == ("Eu vejo você.", "respirar antes")
        assert split_editor_comment("   //   ") == ("", None)
        assert split_editor_comment("Sem comentário aqui.") == ("Sem comentário aqui.", None)
        # `://` de URLs e barras coladas em palavras não são comentários
        assert split_editor_comment("Acesse https://exemplo.com agora") == ("Acesse https://exemplo.com agora", None)
        assert split_editor_comment("e/ou a/b") == ("e/ou a/b", None)
        # `///` também é comentário (barras extras descartadas)
        assert split_editor_comment("Olá /// nota") == ("Olá", "nota")

    def test_strip_editor_comments_multiline(self) -> None:
        txt = "// cabeçalho\nPrimeira frase. // nota\n// outra nota\nSegunda frase."
        assert strip_editor_comments(txt) == "Primeira frase. Segunda frase."
        assert strip_editor_comments(None) == ""


class TestScriptParsingIgnoresComments:
    def test_parse_raw_script_attaches_notes_and_never_speaks_them(self) -> None:
        script = (
            "// Cena 1: sala silenciosa, relógio ao fundo\n"
            "MULHER IDOSA: Sabe, é difícil viver sem depender de ninguém. // pausa longa depois\n"
            "// obs: a próxima fala deve soar firme\n"
            "MULHER ADULTA: Foi difícil para mim também.\n"
            "// nota final do diretor\n"
        )
        lines = state.whisper.parse_raw_script_into_lines(script)
        assert len(lines) == 2, "Linhas de comentário puro não podem virar falas"

        first, second = lines
        assert first.speaker == "MULHER IDOSA"
        assert first.text == "Sabe, é difícil viver sem depender de ninguém."
        assert first.editor_notes == ["Cena 1: sala silenciosa, relógio ao fundo", "pausa longa depois"]

        # "// obs: ..." não pode ser interpretado como personagem "OBS"
        assert second.speaker == "MULHER ADULTA"
        assert second.text == "Foi difícil para mim também."
        assert second.editor_notes == ["obs: a próxima fala deve soar firme", "nota final do diretor"]

        for ln in lines:
            assert "//" not in ln.text
            assert all("//" not in w.text for w in ln.words)
            assert all("pausa" not in w.text.lower() for w in ln.words)
            for trk in ln.voice_tracks:
                assert all("//" not in (w.text if hasattr(w, "text") else w["text"]) for w in trk.words)

    def test_model_validator_moves_comment_from_legacy_json(self) -> None:
        ln = DialogueLine.model_validate(
            {
                "id": "line-legacy",
                "speaker": "NARRADOR",
                "text": "Era uma vez. // falar devagar",
                "words": [
                    {"id": "w1", "text": "Era", "start_ms": 0, "end_ms": 100},
                    {"id": "w2", "text": "uma", "start_ms": 100, "end_ms": 200},
                    {"id": "w3", "text": "vez.", "start_ms": 200, "end_ms": 300},
                    {"id": "w4", "text": "//", "start_ms": 300, "end_ms": 400},
                    {"id": "w5", "text": "falar", "start_ms": 400, "end_ms": 500},
                ],
            }
        )
        assert ln.text == "Era uma vez."
        assert ln.editor_notes == ["falar devagar"]
        assert [w.text for w in ln.words] == ["Era", "uma", "vez."]
        assert [w.text for w in ln.voice_tracks[0].words] == ["Era", "uma", "vez."]

    def test_cache_hash_ignores_comments_zero_cost(self) -> None:
        svc = state.elevenlabs
        h_clean = svc.compute_line_cache_hash("v", "m", "Olá mundo.", "NEUTRO", 0.5, 0.75, 0.4)
        h_comment = svc.compute_line_cache_hash("v", "m", "Olá mundo. // respirar", "NEUTRO", 0.5, 0.75, 0.4)
        assert h_clean == h_comment

    def test_elevenlabs_payload_never_contains_comments(self, tmp_path: Path) -> None:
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
            try:
                state.elevenlabs._call_elevenlabs_with_timestamps(
                    voice_id="v",
                    model_id="m",
                    text="Eu quero cuidar de você. // sorrindo",
                    previous_text="Fala anterior. // nota anterior",
                    next_text="// só comentário",
                    stability=0.5,
                    similarity_boost=0.75,
                    style=0.4,
                    seed=None,
                    out_wav_path=tmp_path / "x.wav",
                )
            except Exception:
                pass

        payload = captured["payload"]
        assert payload["text"] == "Eu quero cuidar de você."
        assert payload["previous_text"] == "Fala anterior."
        assert "next_text" not in payload


class TestRestEditorComments:
    def test_paste_route_with_undo_and_telemetry(self) -> None:
        state.open_project("proj-echosphere-demo")
        before = len(_all_lines())
        prev_enabled = state.telemetry.enabled
        state.telemetry.enabled = True
        try:
            resp = client.post(
                "/api/script/paste",
                json={
                    "scene_id": state.project.acts[0].scenes[0].id,
                    "script_text": "// abrir com silêncio\nNARRADOR: A noite caiu. // voz baixa\n// apenas comentário final",
                },
            )
        finally:
            state.telemetry.enabled = prev_enabled
        data = resp.json()
        assert data["ok"] is True
        assert data["added_lines"] == 1
        assert "comentários do editor" in data["spoken"]

        new_line = state.project.acts[0].scenes[0].lines[-1]
        assert new_line.text == "A noite caiu."
        assert new_line.editor_notes == ["abrir com silêncio", "voz baixa", "apenas comentário final"]

        events = state.telemetry.get_timeline(last_n=50)
        assert any("comentários do editor (//)" in str(ev.get("summary", "")) for ev in events)

        undo = client.post("/api/project/undo").json()
        assert undo.get("ok", True) is not False
        assert len(_all_lines()) == before

    def test_update_line_notes_roundtrip(self) -> None:
        state.open_project("proj-echosphere-demo")
        line = _all_lines()[0]
        original_text = line.text

        # 1. Texto + comentário: texto falado limpo, nota salva
        r1 = client.post(
            "/api/script/update-line",
            json={"line_id": line.id, "text": f"{original_text} // enfatizar a última palavra"},
        ).json()
        assert r1["ok"] is True
        assert r1["editor_notes"] == ["enfatizar a última palavra"]
        ln = next(l for l in _all_lines() if l.id == line.id)
        assert ln.text == original_text
        assert all("//" not in w.text for w in ln.words)

        # 2. Troca de personagem sem alterar texto (`text=None`) preserva as notas existentes
        new_speaker = "MARIA" if line.speaker != "MARIA" else "JOAO"
        r2 = client.post("/api/script/update-line", json={"line_id": line.id, "speaker": new_speaker}).json()
        assert r2["ok"] is True
        assert r2["speaker"] == new_speaker
        assert r2["editor_notes"] == ["enfatizar a última palavra"]

        # 3. Apenas `//` vazio remove as notas mantendo o texto falado intacto
        r3 = client.post("/api/script/update-line", json={"line_id": line.id, "text": "//"}).json()
        assert r3["ok"] is True
        assert r3["editor_notes"] == []
        assert "removido" in r3["spoken"]
        ln = next(l for l in _all_lines() if l.id == line.id)
        assert ln.text == original_text

        # 4. Nota com dois-pontos não é confundida com personagem
        old_speaker = ln.speaker
        r4 = client.post("/api/script/update-line", json={"line_id": line.id, "text": "// obs: mais grave"}).json()
        assert r4["editor_notes"] == ["obs: mais grave"]
        ln = next(l for l in _all_lines() if l.id == line.id)
        assert ln.speaker == old_speaker
        assert ln.text == original_text

    def test_format_and_palette_comment_only_command(self) -> None:
        assert format_line_comment_only_spoken(None) == "Nenhum comentário nesta fala."
        assert format_line_comment_only_spoken(["  ", ""]) == "Nenhum comentário nesta fala."
        assert format_line_comment_only_spoken(["respirar antes"]) == "Comentário: respirar antes."
        assert (
            format_line_comment_only_spoken(["nota 1", "nota 2"])
            == "Comentário: nota 1; nota 2."
        )

        state.open_project("proj-echosphere-demo")
        ln = _all_lines()[0]
        state.project.selected_line_id = ln.id
        state.project.selected_word_id = ln.words[0].id if ln.words else None
        ln.editor_notes = []

        r_empty = state.cmd_parser.execute("/comentario", state.project)
        assert r_empty["ok"] is True
        assert r_empty["action"] == "LINE_COMMENT_READ"
        assert r_empty["spoken"] == "Nenhum comentário nesta fala."

        ln.editor_notes = ["entrar após o trovão"]
        r_filled = state.cmd_parser.execute("/ler comentario", state.project)
        assert r_filled["ok"] is True
        assert r_filled["action"] == "LINE_COMMENT_READ"
        assert r_filled["spoken"] == "Comentário: entrar após o trovão."
        assert ln.text not in r_filled["spoken"]
