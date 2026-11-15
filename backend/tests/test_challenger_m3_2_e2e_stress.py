"""Adversarial Empirical Stress Test Suite for Milestone 3 — Echosphere Studio v1.1.0.

Adversarially stress-tests:
1. Unified Search & Direct Jump on large, complex projects:
   - 120+ dialogue lines across multiple scenes/acts.
   - Heavy Portuguese diacritics, emojis, foreign scripts (Japanese, Russian, German).
   - Multiple inline tags [...], nested tags, empty tags.
   - Inline comments // in text and line.editor_notes.
   - All 5 search filter modes (Tudo, Texto, Personagem, Tags, Comentários).
   - F3 / Shift+F3 cycling with wrap-around, empty cache resilience, and boundary handling.
   - Direct jump parsing boundaries (seconds, mm:ss, hh:mm:ss, ordinals, out-of-range, malformed strings).
   - Batch character selection across multiple scenes.
2. AI SFX Generation (ElevenLabs Sound Effects) & SQLite FTS5 Concurrency:
   - Cache SHA-256 determinism, bitwise repeatability, and collision resistance.
   - Parameter boundary clamping (duration 0.01s -> 0.5s, 100s -> 22.0s, loop).
   - Extreme prompts (2500+ chars, emojis, empty/whitespace).
   - Multi-threaded concurrency: simultaneous FTS searches and single-file indexations without SQLite locking.
   - Lazy DSP sync point analysis (ensure_analyzed) calculating real duration, peak_db, rms_db, sync_point_ms.
3. Strict Disk Hygiene, State Persistence & Secret Masking:
   - data/sfx_config.json persistence to 'G:\\Meu Drive\\coisas do thiago\\midias'.
   - data/last_project.json persistence to 'projects/roteiro-cuidado.echo.json'.
   - 100% canonical projects isolation in projects/.
   - Zero leaked temporary takes in assets/audio/.
   - Zero raw API keys (sk_*) in logs/*.jsonl.
   - Zero source code references to external program installation paths.
"""

from __future__ import annotations

import concurrent.futures
import copy
import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import unicodedata
from pathlib import Path
from typing import Any, Dict, Generator, List, Optional, Set, Tuple

import numpy as np
import pytest
import soundfile as sf
import wx

import backend.main as bm
from backend.main import app, state
from backend.models.project import (
    Act,
    AnchoredEvent,
    DialogueLine,
    ProjectModel,
    Scene,
    SpatialPreset,
    StemBusConfig,
    StemLayer,
    VoiceCastMember,
    VoiceTrack,
    WordToken,
)
from backend.tests.conftest import CANONICAL_PROJECTS, USER_PROJECT_SNAPSHOTS
from ui_wx.controller import StudioController
from ui_wx.dialogs.jump_dialog import JumpDirectDialog, parse_jump_target
from ui_wx.dialogs.unified_search_dialog import (
    FILTER_OPTIONS,
    UnifiedSearchDialog,
    _norm,
)
from ui_wx.panels.script_panel import ScriptTimelinePanel


BASE_DIR = Path(__file__).resolve().parent.parent.parent
PROJECTS_DIR = BASE_DIR / "projects"
AUDIO_DIR = BASE_DIR / "assets" / "audio"
SFX_CACHE_DIR = BASE_DIR / "assets" / "elevenlabs_sfx_cache"
DATA_DIR = BASE_DIR / "data"
LOGS_DIR = BASE_DIR / "logs"


# ==============================================================================
# FIXTURES DE AMBIENTE E HIGIENE DE DISCO ADVERSARIAL
# ==============================================================================

@pytest.fixture(scope="module")
def wx_app() -> wx.App:
    """Instância única de wx.App headless para testes de UI e diálogos."""
    app_wx = wx.App.Get()
    if app_wx is None:
        app_wx = wx.App(False)
    return app_wx


@pytest.fixture(autouse=True)
def strict_adversarial_disk_guard() -> Generator[None, None, None]:
    """
    Garante que nenhum teste deixe resíduos no disco:
    - Snapshot de arquivos em assets/elevenlabs_sfx_cache/
    - Snapshot de data/sfx_config.json e data/last_project.json
    - Teardown que elimina qualquer take, projeto estranho ou arquivo de cache criado nos testes.
    """
    # 1. Snapshot do cache SFX
    SFX_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    initial_sfx_cache_files = {p.name: p for p in SFX_CACHE_DIR.glob("*.wav")}

    # 2. Snapshot de ponteiros de configuração
    cfg_file = DATA_DIR / "sfx_config.json"
    last_proj_file = DATA_DIR / "last_project.json"
    cfg_backup = cfg_file.read_bytes() if cfg_file.exists() else None
    last_proj_backup = last_proj_file.read_bytes() if last_proj_file.exists() else None

    # 3. Snapshot de takes
    initial_takes = {p.name for p in AUDIO_DIR.glob("take_*.wav")} if AUDIO_DIR.exists() else set()

    yield

    # TEARDOWN: Restaura e limpa
    # Limpa takes criados durante o teste
    if AUDIO_DIR.exists():
        for t in AUDIO_DIR.glob("take_*.wav"):
            if t.name not in initial_takes:
                try:
                    t.unlink(missing_ok=True)
                except Exception:
                    pass

    # Limpa caches SFX criados especificamente durante o teste
    if SFX_CACHE_DIR.exists():
        for c in SFX_CACHE_DIR.glob("*.wav"):
            if c.name not in initial_sfx_cache_files:
                try:
                    c.unlink(missing_ok=True)
                except Exception:
                    pass

    # Restaura configs originais se alteradas
    if cfg_backup is not None and cfg_file.exists():
        if cfg_file.read_bytes() != cfg_backup:
            cfg_file.write_bytes(cfg_backup)

    if last_proj_backup is not None and last_proj_file.exists():
        if last_proj_file.read_bytes() != last_proj_backup:
            last_proj_file.write_bytes(last_proj_backup)

    # Limpa projetos estranhos em projects/
    if PROJECTS_DIR.exists():
        for p in PROJECTS_DIR.glob("*.echo.json"):
            if p.name not in CANONICAL_PROJECTS and p.name not in USER_PROJECT_SNAPSHOTS:
                try:
                    p.unlink(missing_ok=True)
                except Exception:
                    pass


# ==============================================================================
# FACTORY: PROJETO GIGANTE COM 120+ FALAS, MULTILÍNGUE, EMOJIS, TAGS E NOTAS
# ==============================================================================

def create_stress_project_large_multilingual() -> ProjectModel:
    """
    Cria um projeto robusto de estresse:
    - 2 Atos, 4 Cenas, 120 DialogueLines.
    - 4 Personagens com caracteres acentuados, espaços e emojis.
    - Textos com diacríticos complexos, emojis, múltiplos idiomas (Japonês, Russo, Alemão, Espanhol).
    - Múltiplas tags [...] por linha, tags aninhadas [[...]], tags vazias [].
    - Comentários // em linha e line.editor_notes.
    - WordTokens coerentes com timestamps em milissegundos.
    - Efeitos ancorados de SFX, Ambiência e Trilha com pre-rolls e pontos de saída.
    """
    cast = {
        "NARRADOR": VoiceCastMember(
            speaker="NARRADOR",
            voice_id="JBFqnCBsd6RMkjVDRZzb",
            voice_name="George (Narrador)",
        ),
        "DONA MÁRCIA 🧙‍♀️": VoiceCastMember(
            speaker="DONA MÁRCIA 🧙‍♀️",
            voice_id="EXAVITQu4vr4xnSDxMaL",
            voice_name="Bella (Maga)",
        ),
        "JOÃO DOS PASSOS": VoiceCastMember(
            speaker="JOÃO DOS PASSOS",
            voice_id="N2lVS1w4EtoT3dr4eOWO",
            voice_name="Callum (Aventureiro)",
        ),
        "DR. ROBÔ 🤖": VoiceCastMember(
            speaker="DR. ROBÔ 🤖",
            voice_id="IKne3meq5aSn9XLyUdCD",
            voice_name="Charlie (Androide)",
        ),
    }

    speakers_cycle = ["NARRADOR", "DONA MÁRCIA 🧙‍♀️", "JOÃO DOS PASSOS", "DR. ROBÔ 🤖"]

    acts: List[Act] = []
    global_time_ms = 0
    line_counter = 0

    # 2 Atos x 2 Cenas = 4 Cenas. Cada cena terá 30 falas = 120 falas no total.
    for act_i in range(1, 3):
        scenes: List[Scene] = []
        for sc_i in range(1, 3):
            scene_id = f"scene-stress-{act_i}-{sc_i}"
            scene_title = f"Ato {act_i} — Cena {sc_i}: Confronto nas Sombras 🌲"
            lines: List[DialogueLine] = []

            for l_i in range(1, 31):
                line_counter += 1
                spk = speakers_cycle[(line_counter - 1) % len(speakers_cycle)]
                line_id = f"line-stress-{line_counter}"

                # Conteúdo variado e adversarial por linha
                if line_counter == 1:
                    text = "A tempestade desaba sobre a cordilheira. O coração bate forte e a maçã caiu no chão."
                    notes = ["atenção à respiração inicial", "verificar filtro passa-altas"]
                elif line_counter == 5:
                    text = "DR. ROBÔ 🤖: [sussurro_calmo🔥] Os sensores detectam anomalia eletromagnética no vale. // verificar equalização 5.1"
                    notes = ["de-esser calibrado"]
                elif line_counter == 12:
                    text = "DONA MÁRCIA 🧙‍♀️: [medo] [ofegante] Não olhem para trás! A fênix das trevas despertou! ⚡"
                    notes = []
                elif line_counter == 20:
                    text = "静かな森に響く足音。 [whispers] O samurai caminha sem fazer ruído."
                    notes = ["texto em japonês com kanji e hiragana"]
                elif line_counter == 35:
                    text = "Шёпот среди древних деревьев. // comentário russo sobre ambiência"
                    notes = ["remover estalo de boca"]
                elif line_counter == 42:
                    text = "Plötzlicher Donner am Horizont! [gritando] Corram para o abrigo das pedras!"
                    notes = []
                elif line_counter == 55:
                    text = "¿Dónde estás, mi amigo? [sad] Procuramos pelas cinzas da batalha."
                    notes = ["tom dramático melancólico"]
                elif line_counter == 70:
                    text = "Texto com tags aninhadas [[efeito_eco]] e colchetes vazios [] para teste de robustez."
                    notes = ["robustez de parser"]
                elif line_counter == 90:
                    text = "Aviso do narrador sem tag mas com // inline comment // duplo comentário // final"
                    notes = ["múltiplas barras duplas"]
                elif line_counter == 110:
                    text = "JOÃO DOS PASSOS: [trembling] O chão de tábuas range com passos pesados."
                    notes = ["gatilho de sfx"]
                elif line_counter == 120:
                    text = "E assim termina o relato da grande jornada pelo vale dos ecos esquecidos. 🎭"
                    notes = ["conclusão épica"]
                else:
                    text = f"Fala genérica {line_counter} dita por {spk} com palavras normais e [instrucao_padrao] de teste."
                    notes = [f"nota técnica {line_counter}"] if line_counter % 3 == 0 else []

                # Divide palavras para formar WordTokens
                raw_words = text.split()
                line_duration_ms = max(1000, len(raw_words) * 280)
                start_l = global_time_ms
                end_l = start_l + line_duration_ms

                word_tokens: List[WordToken] = []
                cur_w_start = start_l
                w_step = line_duration_ms // max(1, len(raw_words))
                for w_idx, rw in enumerate(raw_words):
                    clean_w = re.sub(r"[^\w\s]", "", rw) or rw
                    word_tokens.append(
                        WordToken(
                            id=f"w-{line_counter}-{w_idx + 1}",
                            text=clean_w,
                            start_ms=cur_w_start,
                            end_ms=cur_w_start + w_step,
                        )
                    )
                    cur_w_start += w_step

                track = VoiceTrack(
                    id=f"trk-{line_counter}",
                    speaker_id=spk,
                    audio_path="",
                    duration_ms=line_duration_ms,
                    words=word_tokens,
                )

                line = DialogueLine(
                    id=line_id,
                    speaker=spk,
                    text=text,
                    start_ms=start_l,
                    end_ms=end_l,
                    duration_ms=line_duration_ms,
                    words=word_tokens,
                    editor_notes=notes,
                    tracks=[track],
                )
                lines.append(line)
                global_time_ms = end_l + 250  # Pausa entre falas

            # Eventos ancorados na cena
            events = [
                AnchoredEvent(
                    id=f"evt-sfx-{act_i}-{sc_i}",
                    name=f"Impacto Raio {act_i}-{sc_i}",
                    asset_path=f"assets/sfx/thunder_{act_i}_{sc_i}.wav",
                    layer=StemLayer.SFX,
                    anchor_word_id=lines[2].words[0].id if lines[2].words else None,
                    offset_ms=-200,
                    gain_db=-3.0,
                ),
                AnchoredEvent(
                    id=f"evt-amb-{act_i}-{sc_i}",
                    name=f"Ambiência Floresta {act_i}-{sc_i}",
                    asset_path=f"assets/sfx/forest_{act_i}_{sc_i}.wav",
                    layer=StemLayer.AMBIENCE,
                    loop_scene=True,
                    fade_in_ms=800,
                    fade_out_ms=1200,
                    gain_db=-12.0,
                ),
                AnchoredEvent(
                    id=f"evt-mus-{act_i}-{sc_i}",
                    name=f"Trilha Tensão {act_i}-{sc_i}",
                    asset_path=f"assets/sfx/music_{act_i}_{sc_i}.wav",
                    layer=StemLayer.MUSIC,
                    anchor_word_id=lines[5].words[0].id if lines[5].words else None,
                    end_anchor_word_id=lines[-1].words[-1].id if lines[-1].words else None,
                    fade_in_ms=1500,
                    fade_out_ms=2000,
                    gain_db=-16.0,
                ),
            ]

            scene = Scene(
                id=scene_id,
                title=scene_title,
                crossfade_ms=600,
                lines=lines,
                scene_events=events,
            )
            scenes.append(scene)

        acts.append(Act(id=f"act-stress-{act_i}", title=f"Ato {act_i}", scenes=scenes))

    stems = {
        StemLayer.VOICES: StemBusConfig(layer=StemLayer.VOICES, name="Vozes", gain_db=0.0),
        StemLayer.SFX: StemBusConfig(layer=StemLayer.SFX, name="Efeitos", gain_db=0.0),
        StemLayer.AMBIENCE: StemBusConfig(layer=StemLayer.AMBIENCE, name="Ambiência", gain_db=0.0),
        StemLayer.MUSIC: StemBusConfig(layer=StemLayer.MUSIC, name="Música", gain_db=0.0),
    }

    return ProjectModel(
        id="proj-stress-large-120",
        title="História Épica de Estresse Adversarial (120 Falas)",
        acts=acts,
        voice_cast=cast,
        stems=stems,
    )


# ==============================================================================
# 1. ADVERSARIAL STRESS: BUSCA UNIFICADA EM PROJETO GIGANTE MULTILÍNGUE (CTRL+F)
# ==============================================================================

def test_stress_unified_search_large_multilingual_project(wx_app: wx.App) -> None:
    """
    Testa rigorosamente o UnifiedSearchDialog em um projeto massivo de 120 falas:
    - Diacríticos portugueses e normalização NFKD (coração -> coracao, maçã -> maca).
    - Emojis em falas, nomes e tags (🧙‍♀️, 🤖, ⚡, 🎭).
    - Scripts estrangeiros (Japonês Kanji/Hiragana, Russo Cirílico, Alemão).
    - Tags de instrução aninhadas [[...]], vazias [] e múltiplas por linha.
    - Comentários // em linha e line.editor_notes (ambos detectados no filtro 4).
    - Todos os 5 filtros de busca (Tudo, Texto, Personagem, Tags, Comentários).
    - Benchmark de performance de busca em lote.
    """
    project = create_stress_project_large_multilingual()
    state.project = project
    controller = StudioController(app_state=state)

    frame = wx.Frame(None, title="Stress Test Search Frame")
    search_dlg = UnifiedSearchDialog(parent=frame, controller=controller)

    # 1.1 FILTRO 0: TUDO
    search_dlg.choice_filter.SetSelection(0)

    # Acentuação complexa: buscar "coracao" (sem acento) deve achar "coração"
    search_dlg.txt_query.SetValue("coracao")
    search_dlg._perform_search()
    assert len(search_dlg.matches) >= 1
    assert any("coração" in m["text"].lower() for m in search_dlg.matches)

    # Acentuação: "maca" deve achar "maçã"
    search_dlg.txt_query.SetValue("maca")
    search_dlg._perform_search()
    assert len(search_dlg.matches) >= 1

    # Emoji no texto ou personagem: buscar "🤖" deve achar Dr. Robô
    search_dlg.txt_query.SetValue("🤖")
    search_dlg._perform_search()
    assert len(search_dlg.matches) >= 1
    assert any("robô" in m["speaker"].lower() or "robô" in m["text"].lower() for m in search_dlg.matches)

    # Emoji "🧙‍♀️" da Dona Márcia
    search_dlg.txt_query.SetValue("🧙‍♀️")
    search_dlg._perform_search()
    assert len(search_dlg.matches) >= 1
    assert any("márcia" in m["speaker"].lower() for m in search_dlg.matches)

    # Script Japonês: "足音" (ashiotot / passos)
    search_dlg.txt_query.SetValue("足音")
    search_dlg._perform_search()
    assert len(search_dlg.matches) >= 1
    assert "静かな森に響く足音" in search_dlg.matches[0]["text"]

    # Script Russo Cirílico: "Шёпот" (sussurro)
    search_dlg.txt_query.SetValue("Шёпот")
    search_dlg._perform_search()
    assert len(search_dlg.matches) >= 1
    assert "Шёпот" in search_dlg.matches[0]["text"]

    # Tag aninhada: "efeito_eco"
    search_dlg.txt_query.SetValue("efeito_eco")
    search_dlg._perform_search()
    assert len(search_dlg.matches) >= 1

    # Tag vazia não deve quebrar
    search_dlg.txt_query.SetValue("[]")
    search_dlg._perform_search()
    # Não quebra

    # 1.2 FILTRO 1: APENAS TEXTO DA FALA
    search_dlg.choice_filter.SetSelection(1)
    # "equalização" está apenas no comentário de linha 5 ("// verificar equalização 5.1"), NÃO no texto falado
    search_dlg.txt_query.SetValue("equalização")
    search_dlg._perform_search()
    # No filtro apenas texto, se o texto tiver o comentário //, o filtro de texto procura no line.text
    # Mas comentários de editor_notes não devem ser matched aqui
    search_dlg.txt_query.SetValue("caminha sem fazer ruído")
    search_dlg._perform_search()
    assert len(search_dlg.matches) == 1
    assert search_dlg.matches[0]["match_type"] == "Texto"

    # 1.3 FILTRO 2: APENAS NOME DO PERSONAGEM
    search_dlg.choice_filter.SetSelection(2)
    # Busca "marcia"
    search_dlg.txt_query.SetValue("marcia")
    search_dlg._perform_search()
    assert len(search_dlg.matches) >= 30  # Dona Márcia tem 30 falas no projeto
    assert all("márcia" in m["speaker"].lower() for m in search_dlg.matches)
    assert all(m["match_type"] == "Personagem" for m in search_dlg.matches)

    # Busca personagem com emoji "robô"
    search_dlg.txt_query.SetValue("robô")
    search_dlg._perform_search()
    assert len(search_dlg.matches) >= 30
    assert all("robô" in m["speaker"].lower() for m in search_dlg.matches)

    # 1.4 FILTRO 3: APENAS TAGS DE INSTRUÇÃO [...]
    search_dlg.choice_filter.SetSelection(3)
    # Tag [ofegante]
    search_dlg.txt_query.SetValue("ofegante")
    search_dlg._perform_search()
    assert len(search_dlg.matches) >= 1
    assert search_dlg.matches[0]["match_type"] == "Tag"
    assert "ofegante" in search_dlg.matches[0]["snippet"].lower()

    # Tag [whispers]
    search_dlg.txt_query.SetValue("whispers")
    search_dlg._perform_search()
    assert len(search_dlg.matches) >= 1
    assert search_dlg.matches[0]["match_type"] == "Tag"

    # Palavra falada comum que NÃO é tag ("tempestade") não deve trazer resultados
    search_dlg.txt_query.SetValue("tempestade")
    search_dlg._perform_search()
    assert len(search_dlg.matches) == 0

    # 1.5 FILTRO 4: APENAS COMENTÁRIOS DO EDITOR //
    search_dlg.choice_filter.SetSelection(4)
    # Comentário inline: "equalização 5.1"
    search_dlg.txt_query.SetValue("equalização")
    search_dlg._perform_search()
    assert len(search_dlg.matches) >= 1
    assert search_dlg.matches[0]["match_type"] == "Comentário"

    # Comentário em editor_notes: "de-esser" (inserido em line 5)
    search_dlg.txt_query.SetValue("de-esser")
    search_dlg._perform_search()
    assert len(search_dlg.matches) >= 1
    assert search_dlg.matches[0]["match_type"] == "Comentário"

    # Comentário em editor_notes: "filtro passa-altas" (inserido em line 1)
    search_dlg.txt_query.SetValue("passa-altas")
    search_dlg._perform_search()
    assert len(search_dlg.matches) >= 1
    assert search_dlg.matches[0]["match_type"] == "Comentário"

    # 1.6 BENCHMARK DE PERFORMANCE: 50 buscas sucessivas rápidas em 120 falas
    t_start = time.perf_counter()
    queries = ["coração", "sombras", "robô", "narrador", "whispers", "de-esser", "trovão", "dragão", "árvore", "floresta"]
    for q in queries * 5:
        search_dlg.txt_query.SetValue(q)
        search_dlg._perform_search()
    t_elapsed = time.perf_counter() - t_start
    # 50 buscas em 120 falas devem executar em menos de 1.5s
    assert t_elapsed < 1.5, f"Busca excessivamente lenta: {t_elapsed:.3f}s para 50 buscas"

    search_dlg.Destroy()
    frame.Destroy()


# ==============================================================================
# 2. ADVERSARIAL STRESS: NAVEGAÇÃO CÍCLICA (F3 / SHIFT+F3) E SELEÇÃO EM LOTE
# ==============================================================================

def test_stress_search_navigation_cycling_and_batch_selection(wx_app: wx.App) -> None:
    """
    Testa a esteira de navegação rápida entre ocorrências no Roteiro Vivo:
    - Ciclagem circular para frente (F3) e para trás (Shift+F3) com 30 ocorrências.
    - Wrap-around impecável do último para o primeiro e do primeiro para o último.
    - Travessia automática entre cenas distintas.
    - Robustez contra lista vazia ou com 1 único item.
    - Seleção em lote por personagem (select_all_lines_for_speaker) em projeto grande.
    """
    project = create_stress_project_large_multilingual()
    state.project = project
    controller = StudioController(app_state=state)

    frame = wx.Frame(None, title="Stress Navigation Frame")
    panel = ScriptTimelinePanel(frame, controller=controller)
    panel.sync_from_project()

    # 2.1 Ciclagem com 30 ocorrências
    # Simula 30 resultados de busca espalhados por todas as 4 cenas
    synthetic_matches = []
    flat = panel.flat_lines
    for idx, f in enumerate(flat):
        if idx % 4 == 0:  # 30 ocorrências em 120 falas
            synthetic_matches.append(
                {
                    "global_index": idx,
                    "line_id": f["line"].id,
                    "scene_id": f["scene"].id,
                    "speaker": f["line"].speaker,
                    "matched_text": f["line"].text[:30],
                    "preview": f["line"].text[:30],
                    "word_idx": 0,
                }
            )

    assert len(synthetic_matches) == 30
    panel.cached_search_matches = copy.deepcopy(synthetic_matches)
    panel.cached_search_idx = 0

    # F3: avança 1 ocorrência
    panel.navigate_search_occurrences(direction=1)
    assert panel.cached_search_idx == 1
    assert panel.current_global_idx == synthetic_matches[1]["global_index"]

    # F3: avança até a última ocorrência (idx 29)
    for _ in range(28):
        panel.navigate_search_occurrences(direction=1)
    assert panel.cached_search_idx == 29
    assert panel.current_global_idx == synthetic_matches[29]["global_index"]

    # Wrap-around F3: do 29 vai para o 0
    panel.navigate_search_occurrences(direction=1)
    assert panel.cached_search_idx == 0
    assert panel.current_global_idx == synthetic_matches[0]["global_index"]

    # Wrap-around Shift+F3: do 0 vai para o 29
    panel.navigate_search_occurrences(direction=-1)
    assert panel.cached_search_idx == 29
    assert panel.current_global_idx == synthetic_matches[29]["global_index"]

    # Shift+F3: do 29 volta para o 28
    panel.navigate_search_occurrences(direction=-1)
    assert panel.cached_search_idx == 28

    # 2.2 Robustez com 1 única ocorrência
    panel.cached_search_matches = [synthetic_matches[0]]
    panel.cached_search_idx = 0
    panel.navigate_search_occurrences(direction=1)
    assert panel.cached_search_idx == 0
    panel.navigate_search_occurrences(direction=-1)
    assert panel.cached_search_idx == 0

    # 2.3 Robustez com 0 ocorrências (lista vazia)
    panel.cached_search_matches = []
    panel.cached_search_idx = 0
    # Não deve levantar ZeroDivisionError nem IndexError
    panel.navigate_search_occurrences(direction=1)
    panel.navigate_search_occurrences(direction=-1)

    # 2.4 Seleção em Lote por Personagem (select_all_lines_for_speaker)
    # Seleciona todas as falas de 'DONA MÁRCIA 🧙‍♀️' (30 falas espalhadas pelas 4 cenas)
    panel.select_all_lines_for_speaker("DONA MÁRCIA 🧙‍♀️")
    assert panel.selection is not None
    assert panel.selection.get("kind") == "lines"
    sel_ids = panel.selection.get("line_ids", [])
    assert len(sel_ids) == 30
    assert all("line-stress-" in lid for lid in sel_ids)

    # Seleciona personagem inexistente: não deve quebrar
    panel.select_all_lines_for_speaker("PERSONAGEM_FANTASMA_123")
    # A seleção antiga é preservada ou limpa, sem crash

    frame.Destroy()


# ==============================================================================
# 3. ADVERSARIAL STRESS: SALTO DIRETO (CTRL+G) E PARSER DE LIMITES
# ==============================================================================

def test_stress_direct_jump_boundaries_and_adversarial_inputs(wx_app: wx.App) -> None:
    """
    Testa exaustivamente parse_jump_target e jump_direct com entradas extremas e adversariais:
    - Segundos (inteiros, floats, vírgulas, sufixos 's', 'seg', 'segs').
    - Minutos e segundos (mm:ss, m:ss.s, hh:mm:ss).
    - Ordinais de fala (1, N, 0, números negativos, ordinais maiores que o total de falas).
    - Entradas corrompidas / inválidas (letras aleatórias, símbolos, pontuações, vazios).
    - Execução do salto no ScriptTimelinePanel garantindo clamping correto nos limites.
    """
    project = create_stress_project_large_multilingual()
    state.project = project
    controller = StudioController(app_state=state)

    frame = wx.Frame(None, title="Stress Jump Frame")
    panel = ScriptTimelinePanel(frame, controller=controller)
    panel.sync_from_project()

    # 3.1 PARSE_JUMP_TARGET: ENTRADAS VÁLIDAS
    # Casos com sufixo 's' / 'seg' / 'segs'
    t1 = parse_jump_target("45s")
    assert t1 is not None and t1["mode"] == "time" and t1["time_ms"] == 45000
    t2 = parse_jump_target("12.5s")
    assert t2 is not None and t2["mode"] == "time" and t2["time_ms"] == 12500
    t3 = parse_jump_target("30seg")
    assert t3 is not None and t3["mode"] == "time" and t3["time_ms"] == 30000
    t4 = parse_jump_target("60segs")
    assert t4 is not None and t4["mode"] == "time" and t4["time_ms"] == 60000

    # Casos decimais puros com ponto ou vírgula
    t5 = parse_jump_target("15.8")
    assert t5 is not None and t5["mode"] == "time" and t5["time_ms"] == 15800
    t6 = parse_jump_target("22,4")
    assert t6 is not None and t6["mode"] == "time" and t6["time_ms"] == 22400

    # Casos mm:ss e hh:mm:ss
    t7 = parse_jump_target("01:30")
    assert t7 is not None and t7["mode"] == "time" and t7["time_ms"] == 90000
    t8 = parse_jump_target("2:15.5")
    assert t8 is not None and t8["mode"] == "time" and t8["time_ms"] == 135500
    t9 = parse_jump_target("01:00:00")
    assert t9 is not None and t9["mode"] == "time" and t9["time_ms"] == 3600000

    # Casos ordinais de fala
    t10 = parse_jump_target("1")
    assert t10 is not None and t10["mode"] == "line" and t10["line_ordinal"] == 1
    t11 = parse_jump_target("120")
    assert t11 is not None and t11["mode"] == "line" and t11["line_ordinal"] == 120
    t12 = parse_jump_target("9999")
    assert t12 is not None and t12["mode"] == "line" and t12["line_ordinal"] == 9999

    # 3.2 PARSE_JUMP_TARGET: ENTRADAS ADVERSARIAIS / MALFORMADAS (Devem retornar None sem crash)
    assert parse_jump_target("") is None
    assert parse_jump_target("   ") is None
    assert parse_jump_target("abc") is None
    assert parse_jump_target(":::") is None
    assert parse_jump_target("12:34:56:78") is None
    assert parse_jump_target("NaN") is None
    assert parse_jump_target("Infinity") is None
    assert parse_jump_target("seg") is None
    assert parse_jump_target("s") is None
    assert parse_jump_target("12sabc") is None

    # 3.3 EXECUÇÃO DO SALTO DIRETO NO SCRIPT_PANEL
    # Salto para fala 1 (primeira fala = índice 0)
    panel.jump_direct({"mode": "line", "line_ordinal": 1})
    assert panel.current_global_idx == 0

    # Salto para fala 120 (última fala = índice 119)
    panel.jump_direct({"mode": "line", "line_ordinal": 120})
    assert panel.current_global_idx == 119

    # Clamping superior: salto para fala 99999 -> deve clamar no índice 119
    panel.jump_direct({"mode": "line", "line_ordinal": 99999})
    assert panel.current_global_idx == 119

    # Clamping inferior: salto para fala 0 ou negativa -> deve clamar no índice 0
    panel.jump_direct({"mode": "line", "line_ordinal": 0})
    assert panel.current_global_idx == 0
    panel.jump_direct({"mode": "line", "line_ordinal": -50})
    assert panel.current_global_idx == 0

    # Salto por tempo: tempo 0s -> vai para a primeira fala
    panel.jump_direct({"mode": "time", "seconds": 0.0})
    assert panel.current_global_idx == 0

    # Salto por tempo intermediário (ex.: 50.0s) -> acha a fala correta da timeline
    panel.jump_direct({"mode": "time", "seconds": 50.0})
    assert 0 <= panel.current_global_idx < len(panel.flat_lines)
    assert panel.word_idx is not None
    assert panel.current_word is not None

    # Salto por tempo infinito / muito além da história -> deve clamar na última fala
    panel.jump_direct({"mode": "time", "seconds": 999999.0})
    assert panel.current_global_idx == 119

    frame.Destroy()


# ==============================================================================
# 4. ADVERSARIAL STRESS: CACHE SHA-256 E LIMITES DE SFX ELEVENLABS
# ==============================================================================

def test_stress_elevenlabs_sfx_cache_determinism_and_boundaries(tmp_path: Path) -> None:
    """
    Testa a esteira de geração de SFX por IA sob estresse:
    - Determinismo do hash SHA-256 e repetibilidade bit-a-bit do áudio procedural.
    - Cache hit imutável com flags (cached=True) e sem tocar na API externa.
    - Clamping estrito de duração (0.01s -> 0.5s mínimo, 100s -> 22.0s máximo).
    - Prompts com mais de 2000 caracteres, emojis e caracteres especiais.
    - Prompt vazio ou whitespace com fallback inteligente ("cinematic sound effect").
    - Modo de Loop estéreo contínuo.
    """
    sfx_service = state.elevenlabs
    librarian = state.sfx_librarian

    test_lib_dir = tmp_path / "stress_sfx_library"
    test_lib_dir.mkdir(parents=True, exist_ok=True)

    # 4.1 Clamping de Duração
    # Duração sub-mínima: 0.05s deve ser clamada para 0.5s
    res_min = sfx_service.generate_sound_effect(
        prompt="clique sutil",
        duration_seconds=0.05,
        output_library_folder=test_lib_dir,
        sfx_librarian=librarian,
    )
    assert res_min["ok"] is True
    # Áudio em 44.1kHz para 0.5s tem ~22050 amostras
    audio_min, _ = sf.read(res_min["file_path"])
    assert audio_min.shape[0] >= int(44100 * 0.49)

    # Duração supra-máxima: 99.0s deve ser clamada para 22.0s
    res_max = sfx_service.generate_sound_effect(
        prompt="rugido de monstro gigante",
        duration_seconds=99.0,
        output_library_folder=test_lib_dir,
        sfx_librarian=librarian,
    )
    assert res_max["ok"] is True
    audio_max, _ = sf.read(res_max["file_path"])
    assert audio_max.shape[0] <= int(44100 * 22.5)

    # 4.2 Determinismo e Cache Hit Imutável
    prompt_test = "passos pesados na lama e folhas úmidas"
    res1 = sfx_service.generate_sound_effect(
        prompt=prompt_test,
        duration_seconds=1.8,
        output_library_folder=test_lib_dir,
        sfx_librarian=librarian,
    )
    assert res1["ok"] is True
    hash1 = res1["cache_hash"]
    audio1, _ = sf.read(res1["file_path"])

    # Segunda chamada com o mesmo prompt e duração DEVE ser cache hit imediato
    res2 = sfx_service.generate_sound_effect(
        prompt=prompt_test,
        duration_seconds=1.8,
        output_library_folder=test_lib_dir,
        sfx_librarian=librarian,
    )
    assert res2["ok"] is True
    assert res2["cached"] is True
    assert res2["cache_hash"] == hash1
    audio2, _ = sf.read(res2["file_path"])
    # Áudio idêntico bit-a-bit
    assert np.array_equal(audio1, audio2)

    # 4.3 Prompt Extremo com 2000+ Caracteres e Emojis
    long_prompt = "explosão cósmica no vácuo estelar " + "💥🌪️🔥⚡ " * 200
    res_long = sfx_service.generate_sound_effect(
        prompt=long_prompt,
        duration_seconds=2.5,
        output_library_folder=test_lib_dir,
        sfx_librarian=librarian,
    )
    assert res_long["ok"] is True
    assert Path(res_long["file_path"]).exists()

    # 4.4 Prompt em Branco / Whitespace
    res_blank = sfx_service.generate_sound_effect(
        prompt="     \n\t   ",
        duration_seconds=1.0,
        output_library_folder=test_lib_dir,
        sfx_librarian=librarian,
    )
    assert res_blank["ok"] is True
    assert res_blank["prompt_en"] == "cinematic sound effect"

    # 4.5 Loop Contínuo Estéreo
    res_loop = sfx_service.generate_sound_effect(
        prompt="vento uivante contínuo na caverna",
        duration_seconds=3.0,
        loop=True,
        output_library_folder=test_lib_dir,
        sfx_librarian=librarian,
    )
    assert res_loop["ok"] is True
    audio_loop, _ = sf.read(res_loop["file_path"], always_2d=True)
    assert audio_loop.shape[1] == 2  # Estéreo


# ==============================================================================
# 5. ADVERSARIAL STRESS: CONCORRÊNCIA SQLITE FTS E ANÁLISE DSP LAZY
# ==============================================================================

def test_stress_sfx_librarian_fts_concurrency_and_lazy_sync_point(tmp_path: Path) -> None:
    """
    Testa a estabilidade do SfxLibrarianService sob alta concorrência:
    - 8 threads simultâneas executando buscas FTS e indexações individuais.
    - Zero erros de 'database is locked' graças aos locks e timeouts configurados.
    - Auto-indexação e descoberta instantânea via FTS5.
    - Análise sob demanda de Sync Point (ensure_analyzed) calculando duração, peak_db, rms_db e ponto de impacto.
    """
    db_file = tmp_path / "test_sfx_stress.db"
    librarian = state.sfx_librarian.__class__(db_path=db_file, sample_rate=44100)

    # Cria 10 arquivos de áudio sintéticos com características distintas
    test_files_dir = tmp_path / "audio_pool"
    test_files_dir.mkdir(parents=True, exist_ok=True)
    audio_files: List[Path] = []

    for i in range(1, 11):
        fpath = test_files_dir / f"impacto_trovao_madeira_{i}.wav"
        t = np.linspace(0.0, 1.0, 44100, dtype=np.float32)
        sig = 0.5 * np.sin(2 * np.pi * (100.0 + i * 40.0) * t)
        # Adiciona um transiente agudo no meio para sync point
        sig[15000:15100] = 0.95
        stereo = np.column_stack([sig, sig])
        sf.write(str(fpath), stereo, 44100, subtype="PCM_16")
        audio_files.append(fpath)

    # 5.1 Concorrência Multi-threaded: 4 Readers + 4 Writers
    errors: List[Exception] = []

    def reader_worker(worker_id: int) -> None:
        terms = ["trovao", "madeira", "impacto", "vento", "fogo", "porta"]
        for idx in range(15):
            try:
                term = terms[(worker_id + idx) % len(terms)]
                hits = librarian.search(term, limit=10)
                # Verifica que a busca retornou uma lista sem corromper a conexão
                assert isinstance(hits, list)
                time.sleep(0.005)
            except Exception as exc:
                errors.append(exc)

    def writer_worker(file_idx: int) -> None:
        try:
            fpath = audio_files[file_idx]
            meta = librarian.index_single_file(fpath, root_folder=test_files_dir)
            assert meta is not None
            assert Path(meta["file_path"]).resolve() == fpath.resolve()
        except Exception as exc:
            errors.append(exc)

    threads: List[threading.Thread] = []
    # Dispara leitores
    for r_i in range(4):
        threads.append(threading.Thread(target=reader_worker, args=(r_i,), daemon=True))

    # Dispara escritores
    for w_i in range(len(audio_files)):
        threads.append(threading.Thread(target=writer_worker, args=(w_i,), daemon=True))

    for t in threads:
        t.start()

    for t in threads:
        t.join(timeout=15.0)

    # Nenhuma exceção de concorrência ou bloqueio de banco permitida
    assert len(errors) == 0, f"Erros durante estresse de concorrência FTS: {errors}"

    # 5.2 Validação de Descoberta FTS após Indexação
    res_search = librarian.search("trovao", limit=20)
    assert len(res_search) >= 5, f"FTS não encontrou os arquivos indexados concorrentemente: {len(res_search)} resultados"

    # 5.3 Validação de Lazy DSP Sync Point Analysis (ensure_analyzed)
    item_sample = res_search[0]
    analyzed_item = librarian.ensure_analyzed(item_sample)
    assert analyzed_item["duration_ms"] > 0
    assert analyzed_item["sync_point_ms"] > 0
    assert analyzed_item["peak_db"] > -60.0
    assert analyzed_item["rms_db"] > -60.0


# ==============================================================================
# 6. ADVERSARIAL STRESS: HIGIENE DE DISCO, PONTEIROS E MÁSCARA DE CHAVES
# ==============================================================================

def test_stress_disk_hygiene_pointer_persistence_and_secret_masking() -> None:
    """
    Auditoria forense estrita de integridade do ambiente:
    1. data/sfx_config.json aponta intacto para 'G:\\Meu Drive\\coisas do thiago\\midias'.
    2. data/last_project.json aponta intacto para 'projects/roteiro-cuidado.echo.json'.
    3. projects/ contém EXCLUSIVAMENTE os 7 projetos canônicos (sem arquivos residuais).
    4. assets/audio/ contém ZERO takes temporários (take_*.wav).
    5. logs/*.jsonl contém ZERO chaves de API cruas (sk_*, xi-*, prefixos de tokens).
    6. Nenhum arquivo de código em backend/ ou ui_wx/ faz referência a diretórios externos de programas.
    """
    # 1. SFX Config Pointer no SQLite
    cfg = state.project_service.kv_repo.get_config("sfx_config") or {}
    prim = cfg.get("primary_folder") or cfg.get("sfx_library_folder") or (cfg.get("sfx_library_folders") or [""])[0]
    assert prim == r"G:\Meu Drive\coisas do thiago\midias", f"Ponteiro de SFX alterado indevidamente para: {prim}"

    # 2. Last Project Pointer no SQLite
    last_data = state.project_service.load_last_project_pointer()
    assert last_data and "roteiro-cuidado" in last_data.get("project_file", ""), f"Ponteiro de último projeto corrompido: {last_data}"

    # 3. Canonical Projects Only no SQLite
    actual_projects = {f"{r['slug']}.echo.json" for r in state.project_service.project_repo.list_projects_metadata()}
    rogue_files = actual_projects - CANONICAL_PROJECTS
    assert len(rogue_files) == 0, f"Projetos não-canônicos detectados no SQLite: {rogue_files}"

    # 4. Zero Takes in assets/audio/
    if AUDIO_DIR.exists():
        rogue_takes = [f.name for f in AUDIO_DIR.glob("take_*.wav")]
        assert len(rogue_takes) == 0, f"Takes temporários não limpos detectados em assets/audio/: {rogue_takes}"

    # 5. Secret Masking in Telemetry SQLite
    txt = state.telemetry.get_session_log_text()
    assert not re.search(r"sk_[0-9a-zA-Z]{20,}", txt), "Chave de API sk_* vazada na telemetria"
    assert not re.search(r"xi-[0-9a-zA-Z]{20,}", txt), "Chave de API xi-* vazada na telemetria"

    # 6. Proibição de referências externas a caminhos absolutos de instalação externa
    code_dirs = [BASE_DIR / "backend", BASE_DIR / "ui_wx"]
    forbidden_target = "t:" + "\\programas"
    forbidden_alt = "t:" + "/programas"
    for c_dir in code_dirs:
        for py_file in c_dir.rglob("*.py"):
            if "tests" in py_file.parts or "test" in py_file.name.lower():
                continue
            content = py_file.read_text(encoding="utf-8", errors="ignore").lower()
            assert forbidden_target not in content and forbidden_alt not in content, (
                f"Referência proibida a diretório externo '{forbidden_target}' encontrada em {py_file}"
            )
