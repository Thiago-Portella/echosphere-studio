"""Testes da Spec 0014 Onda 4: Parser '/', Clonagem Cirúrgica de SFX e Cache/IDs do SfxLibrarianService."""

from __future__ import annotations

import os
import unicodedata
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import MagicMock

import numpy as np
import pytest
import soundfile as sf

from backend.engine.audio_engine import AudioEngine
from backend.models.project import (
    Act,
    AnchoredEvent,
    AutomationKeyframe,
    DialogueLine,
    PluginInstance,
    PluginParameter,
    ProjectModel,
    Scene,
    SpatialPreset,
    StemBusConfig,
    StemLayer,
    VoiceCastMember,
    WordToken,
)
from backend.services.command_parser import NaturalCommandParser, _parse_offset_and_entry_mode
from backend.services.command_parser_policy import extract_after_prefix, parse_timing_command, resolve_known_speaker
from backend.services.sfx_clipboard_service import (
    clone_anchored_event_to_word,
    deserialize_sfx_clipboard,
    serialize_sfx_clipboard,
)
from backend.services.sfx_librarian import SfxLibrarianService


def _write_wav(path: Path, dur_s: float = 0.4, freq_hz: float = 260.0, sr: int = 22050) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    t = np.linspace(0.0, dur_s, int(sr * dur_s), endpoint=False, dtype=np.float32)
    sig = (0.45 * np.sin(2.0 * np.pi * freq_hz * t)).astype(np.float32)
    sf.write(str(path), sig, sr)
    return path


def _make_project() -> ProjectModel:
    ln1 = DialogueLine(
        id="line-1",
        speaker="NARRADOR",
        text="A porta abriu devagar.",
        start_ms=0,
        end_ms=2000,
        words=[
            WordToken(id="w-1-1", text="A", start_ms=0, end_ms=400),
            WordToken(id="w-1-2", text="porta", start_ms=400, end_ms=1000),
            WordToken(id="w-1-3", text="abriu", start_ms=1000, end_ms=1500),
            WordToken(id="w-1-4", text="devagar.", start_ms=1500, end_ms=2000),
        ],
    )
    ln2 = DialogueLine(
        id="line-2",
        speaker="DETETIVE",
        text="Quem está aí?",
        start_ms=2300,
        end_ms=3800,
        words=[
            WordToken(id="w-2-1", text="Quem", start_ms=2300, end_ms=2800),
            WordToken(id="w-2-2", text="está", start_ms=2800, end_ms=3300),
            WordToken(id="w-2-3", text="aí?", start_ms=3300, end_ms=3800),
        ],
    )
    ln3 = DialogueLine(
        id="line-3",
        speaker="ANA",
        text="Sou eu.",
        start_ms=4100,
        end_ms=5000,
        words=[
            WordToken(id="w-3-1", text="Sou", start_ms=4100, end_ms=4500),
            WordToken(id="w-3-2", text="eu.", start_ms=4500, end_ms=5000),
        ],
    )
    ln_sc2 = DialogueLine(
        id="line-sc2-1",
        speaker="ANASTACIA",
        text="Outra cena.",
        start_ms=6000,
        end_ms=7200,
        words=[
            WordToken(id="w-sc2-1", text="Outra", start_ms=6000, end_ms=6600),
            WordToken(id="w-sc2-2", text="cena.", start_ms=6600, end_ms=7200),
        ],
    )
    sc1 = Scene(id="scene-1", title="Cena 1", lines=[ln1, ln2, ln3])
    sc2 = Scene(id="scene-2", title="Cena 2", lines=[ln_sc2])
    return ProjectModel(
        id="proj-wave4-test",
        title="Wave 4 Test",
        selected_act_id="act-1",
        selected_scene_id="scene-1",
        selected_line_id="line-1",
        selected_word_id="w-1-2",
        acts=[Act(id="act-1", title="Ato 1", scenes=[sc1, sc2])],
        stems={
            StemLayer.VOICES: StemBusConfig(layer=StemLayer.VOICES, name="Vozes"),
            StemLayer.SFX: StemBusConfig(layer=StemLayer.SFX, name="SFX"),
            StemLayer.AMBIENCE: StemBusConfig(layer=StemLayer.AMBIENCE, name="Ambiência"),
            StemLayer.MUSIC: StemBusConfig(layer=StemLayer.MUSIC, name="Música"),
        },
        voice_cast={
            "NARRADOR": VoiceCastMember(speaker="NARRADOR", voice_id="v-narr", voice_name="Narrador"),
            "DETETIVE": VoiceCastMember(speaker="DETETIVE", voice_id="v-det", voice_name="Detetive"),
            "ANA": VoiceCastMember(speaker="ANA", voice_id="v-ana", voice_name="Ana"),
            "ANASTACIA": VoiceCastMember(speaker="ANASTACIA", voice_id="v-anast", voice_name="Anastacia"),
        },
    )


def _make_isolated_env(tmp_path: Path):
    _write_wav(tmp_path / "assets" / "sfx_library" / "ambiente_chuva.wav", dur_s=0.45, freq_hz=150.0)
    _write_wav(tmp_path / "assets" / "sfx_library" / "musica_suspense.wav", dur_s=0.5, freq_hz=220.0)
    engine = AudioEngine(base_dir=tmp_path)
    librarian = SfxLibrarianService(base_dir=tmp_path)
    telemetry = MagicMock()
    return engine, librarian, telemetry


def test_offset_parser_preserves_signed_tokens_inside_filenames_and_accents(tmp_path: Path) -> None:
    """Nomes como porta-2s.wav e som+1s.wav não viram offset; acentos/maiúsculas do caminho sobrevivem."""
    assert _parse_offset_and_entry_mode("porta-2s.wav") == (0, "RIPPLE", "porta-2s.wav")
    assert _parse_offset_and_entry_mode("som+1s.wav") == (0, "RIPPLE", "som+1s.wav")
    assert _parse_offset_and_entry_mode("efeito-500ms.wav") == (0, "RIPPLE", "efeito-500ms.wav")

    off, mode, cleaned = _parse_offset_and_entry_mode(r'"C:\Áudio\Trovão\porta-2s.wav" -1,5s sobrepor')
    assert off == -1500
    assert mode == "OVERLAP"
    assert cleaned == r'"C:\Áudio\Trovão\porta-2s.wav"'

    engine, librarian, telemetry = _make_isolated_env(tmp_path)
    parser = NaturalCommandParser(engine, librarian, telemetry)
    proj = _make_project()

    wav_neg = _write_wav(tmp_path / "Áudio_Épico" / "Porta-2s.wav", dur_s=0.35)
    wav_pos = _write_wav(tmp_path / "Áudio_Épico" / "Som+1s.wav", dur_s=0.35)

    r1 = parser.execute(f'/sfx "{wav_neg}"', proj)
    assert r1["ok"] is True
    assert r1["offset_ms"] == 0
    assert r1["event"]["asset_path"] == str(wav_neg.resolve())

    r2 = parser.execute(f'/sfx "{wav_pos}" -1.2s sobrepor', proj)
    assert r2["ok"] is True
    assert r2["offset_ms"] == -1200
    assert r2["entry_mode"] == "OVERLAP"
    assert r2["event"]["asset_path"] == str(wav_pos.resolve())


def test_nfc_nfd_and_multispace_prefix_extraction_across_commands(tmp_path: Path) -> None:
    """Comandos em NFD e com múltiplos espaços extraem argumentos sem truncar palavras."""
    nfd_backup = unicodedata.normalize("NFD", "restaurar   versão   bkp_2026_01")
    assert extract_after_prefix(nfd_backup, ("restaurar versao", "restaurar backup")) == "bkp_2026_01"

    nfd_layer = unicodedata.normalize("NFD", "nova   camada   João")
    assert extract_after_prefix(nfd_layer, ("nova camada", "adicionar camada")) == "João"

    nfd_excl = unicodedata.normalize("NFD", "excluir   camada   Última")
    assert extract_after_prefix(nfd_excl, ("excluir camada", "remover camada")) == "Última"

    engine, librarian, telemetry = _make_isolated_env(tmp_path)
    fake_el = MagicMock()
    fake_el.update_line_text.return_value = {"ok": True, "spoken": "ok"}
    fake_el.search_voice_catalog.return_value = {"items": [{"voice_id": "v-rachel", "voice_name": "Rachel"}]}
    fake_el.append_voice_layer.return_value = {"ok": True, "spoken": "ok"}
    fake_el.generate_voice_design_previews.return_value = {"ok": True, "spoken": "ok"}
    fake_el.search_community_voices.return_value = {
        "items": [{"voice_id": "cv-1", "public_owner_id": "own-1", "name": "Marcus", "description": "Grave"}],
        "spoken": "1 encontrada.",
    }
    fake_el.add_community_voice_to_account.return_value = {"ok": True, "spoken": "adicionada"}

    fake_state = MagicMock()
    proj = _make_project()
    fake_state.restore_backup.return_value = (proj, Path("wave4.echo.json"), "Restaurado.")

    parser = NaturalCommandParser(engine, librarian, telemetry, elevenlabs=fake_el, app_state=fake_state)

    r_bkp = parser.execute("/" + nfd_backup, proj)
    assert r_bkp["ok"] is True
    assert fake_state.restore_backup.call_args.kwargs["target_backup"] == "bkp_2026_01"

    r_spk = parser.execute(unicodedata.normalize("NFD", "/renomear   personagem   DETETIVE ÉPICO"), proj)
    assert r_spk["ok"] is True
    assert fake_el.update_line_text.call_args.kwargs["speaker"] == "DETETIVE ÉPICO"

    r_layer = parser.execute("/" + nfd_layer, proj)
    assert r_layer["ok"] is True
    assert fake_el.search_voice_catalog.call_args.kwargs["query"] == "João"

    r_design = parser.execute(unicodedata.normalize("NFD", "/criar   voz   Voz   grave   épica"), proj)
    assert r_design["ok"] is True
    assert fake_el.generate_voice_design_previews.call_args.kwargs["prompt"] == "Voz   grave   épica"

    r_comm = parser.execute(unicodedata.normalize("NFD", "/comunidade   narrador   página 2"), proj)
    assert r_comm["ok"] is True
    assert fake_el.search_community_voices.call_args.kwargs["search"] == "narrador"
    assert fake_el.search_community_voices.call_args.kwargs["page"] == 1

    r_add_comm = parser.execute(unicodedata.normalize("NFD", "/adicionar   voz   da   comunidade   São Paulo"), proj)
    assert r_add_comm["ok"] is True
    assert fake_el.search_community_voices.call_args.kwargs["search"] == "São Paulo"

    r_search = parser.execute(unicodedata.normalize("NFD", "/buscar   vozes   Ação"), proj)
    assert r_search["ok"] is True
    assert fake_el.search_voice_catalog.call_args.kwargs["query"] == "Ação"

    r_ren = parser.execute(unicodedata.normalize("NFD", "/renomear   cena   O Grande Castelo"), proj)
    assert r_ren["ok"] is True
    assert proj.acts[0].scenes[0].title == "O Grande Castelo"


def test_sobrepor_fala_produces_negative_overlap_delta(tmp_path: Path) -> None:
    """/sobrepor fala (com ou sem acento) converte valor positivo em delta negativo como /interromper."""
    assert parse_timing_command("sobrepor fala 200ms") == (-200, None)
    assert parse_timing_command("sobrepor fala 0.5s") == (-500, None)
    assert parse_timing_command("sobreposicao fala 300ms") == (-300, None)
    assert parse_timing_command("sobrepor fala") == (-200, None)
    assert parse_timing_command("interromper 250ms") == (-250, None)
    assert parse_timing_command("pausa 300ms") == (None, 300)

    engine, librarian, telemetry = _make_isolated_env(tmp_path)
    parser = NaturalCommandParser(engine, librarian, telemetry)
    proj = _make_project()
    proj.selected_line_id = "line-2"
    proj.selected_word_id = "w-2-1"

    ln2 = proj.acts[0].scenes[0].lines[1]
    start_before = ln2.start_ms
    res = parser.execute(unicodedata.normalize("NFD", "/sobrepôr   fala   400ms"), proj)
    assert res["ok"] is True
    assert res["action"] == "TIMING_ADJUSTED"
    assert ln2.start_ms < start_before
    assert ln2.custom_gap_ms == (start_before - proj.acts[0].scenes[0].lines[0].end_ms) - 400


def test_volume_character_is_deterministic_and_blocks_ghost_cast_member(tmp_path: Path) -> None:
    """/volume faz match exato antes de substring ordenada e rejeita personagem inexistente sem criar fantasma."""
    assert resolve_known_speaker("ana", ["ANASTACIA", "ANA", "MARIANA"]) == "ANA"
    assert resolve_known_speaker("anast", ["ANASTACIA", "ANA"]) == "ANASTACIA"
    assert resolve_known_speaker("guarda", ["GUARDA 2", "GUARDA 1"]) == "GUARDA 1"
    assert resolve_known_speaker("guarda 2", ["GUARDA 2", "GUARDA 1"]) == "GUARDA 2"
    assert resolve_known_speaker("fantasma_xyz", ["ANA", "NARRADOR"]) is None

    engine, librarian, telemetry = _make_isolated_env(tmp_path)
    parser = NaturalCommandParser(engine, librarian, telemetry)
    proj = _make_project()

    res_ana = parser.execute("/volume ana +3db", proj)
    assert res_ana["ok"] is True
    assert res_ana["speaker"] == "ANA"
    assert proj.voice_cast["ANA"].gain_db == pytest.approx(3.0)
    assert proj.voice_cast["ANASTACIA"].gain_db == pytest.approx(0.0)

    cast_keys_before = set(proj.voice_cast.keys())
    res_typo = parser.execute("/volume detetivx +4db", proj)
    assert res_typo["ok"] is False
    assert "não encontrado" in res_typo["spoken"].lower()
    assert set(proj.voice_cast.keys()) == cast_keys_before


def test_trocar_voz_query_and_resolve_context_without_selected_word(tmp_path: Path) -> None:
    """/trocar voz <nome> busca a voz pelo nome e usa _resolve_context quando selected_word_id é None."""
    engine, librarian, telemetry = _make_isolated_env(tmp_path)
    fake_el = MagicMock()
    fake_el.search_voice_catalog.return_value = {"items": [{"voice_id": "v-rachel-1", "voice_name": "Rachel"}]}
    fake_el.cycle_speaker_voice.return_value = {"ok": True, "voice_id": "v-rachel-1", "spoken": "Voz trocada."}
    fake_el.search_community_voices.return_value = {
        "items": [{"voice_id": "cv-9", "public_owner_id": "own-9", "name": "Marcus"}],
        "spoken": "ok",
    }
    fake_el.add_community_voice_to_account.return_value = {"ok": True, "spoken": "ok"}

    parser = NaturalCommandParser(engine, librarian, telemetry, elevenlabs=fake_el)
    proj = _make_project()
    proj.selected_line_id = "line-2"
    proj.selected_word_id = None

    res = parser.execute("/trocar voz Rachel", proj)
    assert res["ok"] is True
    assert fake_el.search_voice_catalog.call_args.kwargs["query"] == "Rachel"
    assert fake_el.cycle_speaker_voice.call_args.args[1] == "DETETIVE"
    assert fake_el.cycle_speaker_voice.call_args.kwargs["target_voice_id"] == "v-rachel-1"

    fake_el.cycle_speaker_voice.reset_mock()
    res_cycle = parser.execute("/trocar voz", proj)
    assert res_cycle["ok"] is True
    assert fake_el.cycle_speaker_voice.call_args.args[1] == "DETETIVE"

    res_comm = parser.execute("/adicionar voz comunidade Marcus", proj)
    assert res_comm["ok"] is True
    assert fake_el.add_community_voice_to_account.call_args.kwargs["target_speaker"] == "DETETIVE"


def test_ambience_and_music_zero_offset_preserve_entry_mode_ducking_and_prefix(tmp_path: Path) -> None:
    """/ambiente e /musica com offset_ms == 0 respeitam entry_mode, ativam ducking e preservam prefixo."""
    engine, librarian, telemetry = _make_isolated_env(tmp_path)
    parser = NaturalCommandParser(engine, librarian, telemetry)
    proj = _make_project()
    proj.stems[StemLayer.AMBIENCE].ducking.enabled = False
    proj.stems[StemLayer.MUSIC].ducking.enabled = False

    res_amb = parser.execute("/ambiente chuva -18db sobrepor", proj)
    assert res_amb["ok"] is True
    assert res_amb["offset_ms"] == 0
    assert res_amb["entry_mode"] == "OVERLAP"
    assert res_amb["event"]["entry_mode"] == "OVERLAP"
    assert res_amb["event"]["name"].startswith("Ambiência:")
    assert proj.stems[StemLayer.AMBIENCE].ducking.enabled is True

    res_mus = parser.execute("/musica suspense -12db sobrepor", proj)
    assert res_mus["ok"] is True
    assert res_mus["offset_ms"] == 0
    assert res_mus["entry_mode"] == "OVERLAP"
    assert res_mus["event"]["entry_mode"] == "OVERLAP"
    assert res_mus["event"]["name"].startswith("Música:")
    assert proj.stems[StemLayer.MUSIC].ducking.enabled is True

    # Caminho com acentos e '-2s' no nome também preservado em /ambiente com offset_ms == 0
    amb_wav = _write_wav(tmp_path / "Áudio_Cena" / "Chuva-2s.wav", dur_s=0.4)
    res_amb_path = parser.execute(f'/ambiente "{amb_wav}" -16db sobrepor', proj)
    assert res_amb_path["ok"] is True
    assert res_amb_path["offset_ms"] == 0
    assert res_amb_path["entry_mode"] == "OVERLAP"
    assert res_amb_path["event"]["asset_path"] == str(amb_wav.resolve())


def test_eq_allows_low_cut_below_120hz_even_with_explicit_db(tmp_path: Path) -> None:
    """/eq voz cortar 80hz 6db ajusta low_cut_hz=80.0 sem corromper mud_cut_db."""
    engine, librarian, telemetry = _make_isolated_env(tmp_path)
    parser = NaturalCommandParser(engine, librarian, telemetry)
    proj = _make_project()

    res = parser.execute("/eq voz cortar 80hz 6db", proj)
    assert res["ok"] is True
    assert res["action"] == "EQ_UPDATED"
    plugin = next(p for p in proj.stems[StemLayer.VOICES].fx_chain if p.plugin_id == "native.vocal_clarity_eq")
    low_cut = next(p for p in plugin.parameters if p.id == "low_cut_hz")
    mud_cut = next(p for p in plugin.parameters if p.id == "mud_cut_db")
    pres_boost = next(p for p in plugin.parameters if p.id == "presence_boost_db")
    assert low_cut.value == pytest.approx(80.0)
    assert mud_cut.value == pytest.approx(-3.0)

    res_120 = parser.execute("/eq voz cortar 120hz 12db", proj)
    assert res_120["ok"] is True
    assert low_cut.value == pytest.approx(120.0)

    res_250 = parser.execute("/eq voz cortar 250hz 4db", proj)
    assert res_250["ok"] is True
    assert mud_cut.value == pytest.approx(-4.0)

    res_hi = parser.execute("/eq voz realcar 3.5khz 3db", proj)
    assert res_hi["ok"] is True
    assert pres_boost.value == pytest.approx(3.0)


def test_clone_anchored_event_preserves_surgical_fields_and_deep_clones_keyframes(tmp_path: Path) -> None:
    """clone_anchored_event_to_word preserva os 7 campos cirúrgicos e clona/remapeia automation_keyframes."""
    engine, _, _ = _make_isolated_env(tmp_path)
    proj = _make_project()
    wav_path = _write_wav(tmp_path / "impacto_cirurgico.wav", dur_s=0.6)

    src_evt = AnchoredEvent(
        id="evt-src-1",
        name="SFX: Impacto Cirúrgico",
        layer=StemLayer.SFX,
        asset_path=str(wav_path),
        anchor_word_id="w-1-2",
        scene_id="scene-1",
        duration_ms=600,
        gain_db=-3.5,
        pan=-0.4,
        pan_end=0.5,
        spatial_preset=SpatialPreset.LEFT_FAR,
        fade_in_ms=45,
        fade_out_ms=110,
        trim_start_ms=120,
        trim_end_ms=250,
        pitch_semitones=-3.5,
        speed_ratio=1.25,
        reverse=True,
        fade_curve="LINEAR",
        sidechain_duck_db=-6.5,
        fx_chain=[
            PluginInstance(
                instance_id="vst-orig",
                plugin_id="native.vocal_clarity_eq",
                name="EQ",
                parameters=[PluginParameter(id="low_cut_hz", name="HPF", value=95.0, min_value=20.0, max_value=300.0)],
            )
        ],
        automation_keyframes=[
            AutomationKeyframe(
                id="kf-orig-1",
                anchor_word_id="w-1-2",
                anchor_line_id="line-1",
                offset_ms=50,
                ramp_ms=400,
                curve="LINEAR",
                target_gain_db=-9.0,
                target_pan=0.25,
                lowpass_hz=1800.0,
                highpass_hz=120.0,
            ),
            AutomationKeyframe(
                id="kf-orig-2",
                anchor_word_id="w-2-2",
                anchor_line_id="line-2",
                offset_ms=0,
                ramp_ms=600,
                target_gain_db=-2.0,
            ),
        ],
    )

    payload = serialize_sfx_clipboard(src_evt)
    parsed = deserialize_sfx_clipboard(payload)
    assert parsed is not None

    cloned, _ = clone_anchored_event_to_word(proj, engine, parsed, word_id="w-3-1", auto_preview=False)
    assert cloned is not None
    assert cloned.trim_start_ms == 120
    assert cloned.trim_end_ms == 250
    assert cloned.pitch_semitones == pytest.approx(-3.5)
    assert cloned.speed_ratio == pytest.approx(1.25)
    assert cloned.reverse is True
    assert cloned.fade_curve == "LINEAR"
    assert cloned.sidechain_duck_db == pytest.approx(-6.5)

    assert len(cloned.automation_keyframes) == 2
    kf0, kf1 = cloned.automation_keyframes
    assert kf0.id != "kf-orig-1" and kf1.id != "kf-orig-2"
    assert kf0.anchor_word_id == "w-3-1"
    assert kf0.anchor_line_id == "line-3"
    assert kf0.target_gain_db == pytest.approx(-9.0)
    assert kf0.lowpass_hz == pytest.approx(1800.0)
    assert kf0.highpass_hz == pytest.approx(120.0)
    assert kf1.anchor_word_id == "w-2-2"

    # Mutação no clone não afeta o evento original nem o payload
    kf0.target_gain_db = -30.0
    cloned.fx_chain[0].parameters[0].value = 250.0
    assert src_evt.automation_keyframes[0].target_gain_db == pytest.approx(-9.0)
    assert src_evt.fx_chain[0].parameters[0].value == pytest.approx(95.0)
    assert parsed["automation_keyframes"][0]["target_gain_db"] == pytest.approx(-9.0)

    # Colagem em outra cena remapeia todos os keyframes para a palavra destino da cena 2
    cloned_sc2, _ = clone_anchored_event_to_word(proj, engine, parsed, word_id="w-sc2-1", auto_preview=False)
    assert cloned_sc2 is not None
    assert all(kf.anchor_word_id == "w-sc2-1" and kf.anchor_line_id == "line-sc2-1" for kf in cloned_sc2.automation_keyframes)

    # Clipboard JSON inválido retorna None sem erro e enum desconhecido recua para padrões seguros
    assert deserialize_sfx_clipboard("ECHOSPHERE_SFX_EVENT_V1:{invalido") is None
    bad_enum_payload = dict(parsed)
    bad_enum_payload["layer"] = "DESCONHECIDA"
    bad_enum_payload["spatial_preset"] = "PRESET_INEXISTENTE"
    cloned_fallback, _ = clone_anchored_event_to_word(proj, engine, bad_enum_payload, word_id="w-3-1", auto_preview=False)
    assert cloned_fallback is not None
    assert cloned_fallback.layer == StemLayer.SFX
    assert cloned_fallback.spatial_preset == SpatialPreset.CENTER_CLOSE


def test_sfx_librarian_preserves_analyzed_cache_and_disambiguates_colliding_stems(tmp_path: Path) -> None:
    """search() não reseta is_analyzed=True com mesmo mtime_ns e evita colisão de IDs em pastas distintas."""
    unique_wav = _write_wav(tmp_path / "assets" / "sfx_library" / "chuva_unica.wav", dur_s=0.45, freq_hz=180.0)
    porta_a = _write_wav(tmp_path / "assets" / "sfx_library" / "interior" / "porta.wav", dur_s=0.30, freq_hz=200.0)
    porta_b = _write_wav(tmp_path / "assets" / "sfx_library" / "exterior" / "porta.wav", dur_s=0.70, freq_hz=320.0)

    lib = SfxLibrarianService(base_dir=tmp_path)

    # 1. Nome único mantém compatibilidade exata sfx-<stem>
    unique_item = lib.get_by_id("sfx-chuva_unica", analyze_if_needed=True)
    assert unique_item is not None
    assert unique_item["id"] == "sfx-chuva_unica"
    assert unique_item["is_analyzed"] is True
    assert unique_item["duration_ms"] >= 400

    # search() não sobrescreve a análise existente quando mtime_ns não mudou
    after_search = lib.search("chuva_unica")
    assert len(after_search) == 1
    assert after_search[0]["is_analyzed"] is True
    assert after_search[0]["duration_ms"] == unique_item["duration_ms"]

    # 2. Alterar arquivo no disco (novo mtime_ns) invalida a análise antiga e reanalisa
    _write_wav(unique_wav, dur_s=0.85, freq_hz=180.0)
    old_st = unique_wav.stat()
    os.utime(unique_wav, ns=(old_st.st_atime_ns, old_st.st_mtime_ns + 5_000_000_000))
    stale_check = lib.search("chuva_unica")
    assert stale_check[0]["is_analyzed"] is False
    reanalyzed = lib.get_by_id("sfx-chuva_unica", analyze_if_needed=True)
    assert reanalyzed is not None and reanalyzed["is_analyzed"] is True and reanalyzed["duration_ms"] >= 800

    # 3. Colisão de nomes em subpastas distintas produz IDs determinísticos únicos
    portas = lib.search("porta")
    assert len(portas) == 2
    assert portas[0]["id"] != portas[1]["id"]
    assert {p["file_path"] for p in portas} == {str(porta_a.resolve()), str(porta_b.resolve())}

    by_id_0 = lib.get_by_id(portas[0]["id"], analyze_if_needed=True)
    by_id_1 = lib.get_by_id(portas[1]["id"], analyze_if_needed=True)
    assert by_id_0 is not None and by_id_1 is not None
    assert by_id_0["id"] == portas[0]["id"] and by_id_1["id"] == portas[1]["id"]
    assert by_id_0["is_analyzed"] is True and by_id_1["is_analyzed"] is True
    durs_by_path = {by_id_0["file_path"]: by_id_0["duration_ms"], by_id_1["file_path"]: by_id_1["duration_ms"]}
    assert 250 <= durs_by_path[str(porta_a.resolve())] <= 350
    assert 650 <= durs_by_path[str(porta_b.resolve())] <= 750

    # Nova busca preserva análise de ambos os arquivos colidentes
    portas_again = lib.search("porta")
    assert len(portas_again) == 2
    assert all(p["is_analyzed"] is True and p["duration_ms"] > 0 for p in portas_again)

    # 4. Inspeção em tempo de execução de 2 arquivos externos com mesmo stem também não colide
    ext_a = _write_wav(tmp_path / "ext_a" / "impacto.wav", dur_s=0.25)
    ext_b = _write_wav(tmp_path / "ext_b" / "impacto.wav", dur_s=0.55)
    item_a = lib.inspect_audio_file(ext_a)
    item_b = lib.inspect_audio_file(ext_b)
    assert item_a["id"] != item_b["id"]
    assert lib.get_by_id(item_a["id"])["file_path"] == str(ext_a.resolve())
    assert lib.get_by_id(item_b["id"])["file_path"] == str(ext_b.resolve())
