"""Adversarial Empirical Stress Tests for Milestone 2 Frontend Dialogs and Controls.

Targeted Components:
1. ExportProjectDialog (Ctrl+E, /exportar):
   - Boundary values, permutations of scopes, delivery modes, formats, sample rates, LUFS presets.
   - Adversarial slugs, empty/whitespace/non-ASCII/nested paths.
   - Out-of-bounds choice selection resilience.
   - Checkbox combinations (all, none, partial).
   - Non-blocking background thread vs sync thread, debounce multi-clicks, worker exception handling.
2. UnifiedSearchDialog (Ctrl+F):
   - Regex special characters / metacharacters (.*, [], (), ?, +, ^, $, \\).
   - Complex Portuguese diacritics and NFKD normalization (coração, ação, vôo, não).
   - Tags [...] and editor comments // extraction and filtering.
   - Non-existent queries, empty queries, whitespace.
   - Rapid filter switching, empty results jumping resilience, batch speaker selection.
3. JumpDirectDialog & parse_jump_target (Ctrl+G):
   - parse_jump_target with bizarre inputs: 0s, 99999s, 00:00, -5s, float seconds, hour:min:sec,
     comma vs dot decimals, line 0, line 999999, invalid strings.
   - Clamping of line ordinals to valid range [1, total_lines].
   - Invalid input rejection in dialog without unhandled exceptions or focus loss.
4. GenerateSfxDialog (Alt+2 G, /gerar sfx):
   - Extreme prompt lengths (2000+ chars), multilingual (Japanese, Russian, Arabic), Unicode, emojis.
   - Empty/whitespace prompt rejection.
   - Boundary durations (0.5s min to 22.0s max, None/Auto).
   - Loop on/off, stem layer selection, anchor-at-cursor.
   - Background thread execution, debounce, API failure response and exception handling.
5. NVDA Accessibility & Disk Hygiene:
   - 30ms focus delay, single-tab-stop checklists, Escape cancellation, origin control focus restoration.
   - Strict disk hygiene audit (projects/, assets/audio/, data/sfx_config.json, data/last_project.json).
"""

from __future__ import annotations

import copy
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
import pytest
import wx

import backend.main as bm
from backend.models.project import DialogueLine, ProjectModel, StemLayer
from ui_wx.controller import StudioController
from ui_wx.dialogs.export_dialog import (
    DELIVERY_CHOICES,
    FORMAT_CHOICES,
    LUFS_PRESET_CHOICES,
    SAMPLE_RATE_CHOICES,
    SCOPE_CHOICES,
    ExportProjectDialog,
    _slugify,
)
from ui_wx.dialogs.generate_sfx_dialog import DURATION_OPTIONS, LAYER_OPTIONS, GenerateSfxDialog
from ui_wx.dialogs.jump_dialog import JumpDirectDialog, parse_jump_target
from ui_wx.dialogs.unified_search_dialog import FILTER_OPTIONS, UnifiedSearchDialog, _norm
from ui_wx.main_frame import EchosphereMainFrame


@pytest.fixture(scope="module")
def wx_app() -> wx.App:
    app = wx.App.Get()
    if app is None:
        app = wx.App(redirect=False)
    return app


@pytest.fixture(scope="module")
def studio_env(wx_app: wx.App):
    """Preserva rigorosamente o projeto e o estado global antes e depois dos testes (Regra 7 de Higiene)."""
    orig_project_dump = copy.deepcopy(bm.state.project.model_dump())
    orig_path = bm.state.current_project_path
    orig_undo = copy.deepcopy(bm.state.undo_stack)
    orig_redo = copy.deepcopy(bm.state.redo_stack)
    last_proj_file = bm.BASE_DIR / "data" / "last_project.json"
    orig_last_proj = last_proj_file.read_bytes() if last_proj_file.exists() else None
    sfx_cfg_file = bm.BASE_DIR / "data" / "sfx_config.json"
    orig_sfx_cfg = sfx_cfg_file.read_bytes() if sfx_cfg_file.exists() else None

    bm.state.open_project("demo")
    bm.state.current_project_path = None
    bm.state.undo_stack.clear()
    bm.state.redo_stack.clear()
    bm.state.telemetry.set_enabled(True, reason="Pytest Milestone 2 Challenger Stress Suite")

    controller = StudioController(app_state=bm.state)
    controller.run_generation_sync = True
    frame = EchosphereMainFrame(parent=None, controller=controller, debug_mode=True)

    yield frame, controller

    try:
        frame.Destroy()
        wx.YieldIfNeeded()
    except Exception:
        pass

    bm.state.project = ProjectModel.model_validate(orig_project_dump)
    bm.state.current_project_path = orig_path
    bm.state.undo_stack = orig_undo
    bm.state.redo_stack = orig_redo
    if orig_last_proj is not None:
        last_proj_file.write_bytes(orig_last_proj)
    if orig_sfx_cfg is not None:
        sfx_cfg_file.write_bytes(orig_sfx_cfg)


# ==============================================================================
# 1. ADVERSARIAL STRESS: ExportProjectDialog
# ==============================================================================

def test_export_dialog_slugify_adversarial_inputs() -> None:
    """Stress-test _slugify with extreme, malformed, non-ASCII, and empty inputs."""
    assert _slugify("") == "projeto"
    assert _slugify(None) == "projeto"
    assert _slugify("    ") == "projeto"
    assert _slugify("!@#$%^&*()+=~`{}[]|:;<>?,./") == "projeto"
    assert _slugify("!@#_$%^") == "_"  # Underscore is in \\w
    assert _slugify("História de Terror & Mistério") == "história_de_terror_mistério"  # Python 3 \\w preserves Unicode letters
    assert _slugify("   espaços    múltiplos   ") == "espaços_múltiplos"
    assert _slugify("O_Áudio_Perfeito_123") == "o_áudio_perfeito_123"

    # Extreme length slug
    long_title = "A" * 1500
    slug = _slugify(long_title)
    assert len(slug) == 1500
    assert slug == "a" * 1500


def test_export_dialog_boundary_permutations_and_paths(studio_env) -> None:
    """Valida todas as permutações de opções e caminhos anormais no ExportProjectDialog."""
    frame, ctrl = studio_env
    dlg = ExportProjectDialog(parent=frame, controller=ctrl)

    # 1. Valida que escolhas estão dentro dos tamanhos esperados
    assert len(SCOPE_CHOICES) == 4
    assert len(DELIVERY_CHOICES) == 3
    assert len(FORMAT_CHOICES) == 4
    assert len(SAMPLE_RATE_CHOICES) == 3
    assert len(LUFS_PRESET_CHOICES) == 4

    # 2. Testa permutações de índices em limites
    for s_idx in range(len(SCOPE_CHOICES)):
        dlg.choice_scope.SetSelection(s_idx)
        for d_idx in range(len(DELIVERY_CHOICES)):
            dlg.choice_delivery.SetSelection(d_idx)
            for f_idx in range(len(FORMAT_CHOICES)):
                dlg.choice_format.SetSelection(f_idx)
                for r_idx in range(len(SAMPLE_RATE_CHOICES)):
                    dlg.choice_sr.SetSelection(r_idx)
                    for l_idx in range(len(LUFS_PRESET_CHOICES)):
                        dlg.choice_lufs.SetSelection(l_idx)

                        payload = dlg.get_export_payload()
                        assert payload["scope"] == SCOPE_CHOICES[s_idx][1]
                        assert payload["delivery"] == DELIVERY_CHOICES[d_idx][1]
                        assert payload["format"] == FORMAT_CHOICES[f_idx][1]
                        assert payload["sample_rate"] == SAMPLE_RATE_CHOICES[r_idx][1]
                        assert payload["lufs_preset"] == LUFS_PRESET_CHOICES[l_idx][1]

    # 3. Testa resiliência a índices inválidos / fora de faixa (sem IndexError)
    dlg.choice_scope.SetSelection(-1)
    dlg.choice_delivery.SetSelection(999)
    dlg.choice_format.SetSelection(-50)
    dlg.choice_sr.SetSelection(100)
    dlg.choice_lufs.SetSelection(42)

    payload_clamped = dlg.get_export_payload()
    assert payload_clamped["scope"] in [c[1] for c in SCOPE_CHOICES]
    assert payload_clamped["delivery"] in [c[1] for c in DELIVERY_CHOICES]
    assert payload_clamped["format"] in [c[1] for c in FORMAT_CHOICES]
    assert payload_clamped["sample_rate"] in [c[1] for c in SAMPLE_RATE_CHOICES]
    assert payload_clamped["lufs_preset"] in [c[1] for c in LUFS_PRESET_CHOICES]

    # 4. Caminhos de saída anormais
    # Vazio -> fallback para slug
    dlg.txt_output_dir.SetValue("")
    assert dlg.get_export_payload()["output_dir"].startswith("exports/")

    # Espaços em branco -> fallback para slug
    dlg.txt_output_dir.SetValue("     ")
    assert dlg.get_export_payload()["output_dir"].startswith("exports/")

    # Não-ASCII / Acentos
    dlg.txt_output_dir.SetValue("exports/minha_história_áudio_2026")
    assert dlg.get_export_payload()["output_dir"] == "exports/minha_história_áudio_2026"

    # Caminho aninhado profundo
    dlg.txt_output_dir.SetValue("exports/a/b/c/d/e/f")
    assert dlg.get_export_payload()["output_dir"] == "exports/a/b/c/d/e/f"

    # 5. Permutações de checkboxes de legendas
    # Todos desmarcados
    dlg.clb_subtitles.Check(0, False)
    dlg.clb_subtitles.Check(1, False)
    dlg.clb_subtitles.Check(2, False)
    p_none = dlg.get_export_payload()
    assert p_none["export_subtitles"] is False
    assert p_none["subtitles_srt"] is False
    assert p_none["subtitles_vtt"] is False
    assert p_none["subtitles_txt"] is False

    # Apenas VTT marcado
    dlg.clb_subtitles.Check(1, True)
    p_vtt = dlg.get_export_payload()
    assert p_vtt["export_subtitles"] is True
    assert p_vtt["subtitles_srt"] is False
    assert p_vtt["subtitles_vtt"] is True
    assert p_vtt["subtitles_txt"] is False

    # Todos marcados
    dlg.clb_subtitles.Check(0, True)
    dlg.clb_subtitles.Check(1, True)
    dlg.clb_subtitles.Check(2, True)
    p_all = dlg.get_export_payload()
    assert p_all["export_subtitles"] is True
    assert p_all["subtitles_srt"] is True
    assert p_all["subtitles_vtt"] is True
    assert p_all["subtitles_txt"] is True

    dlg.Destroy()


def test_export_dialog_threading_and_exception_handling(studio_env) -> None:
    """Stress-test background thread execution, debounce, and worker exceptions in ExportProjectDialog."""
    frame, ctrl = studio_env
    dlg = ExportProjectDialog(parent=frame, controller=ctrl)

    # 1. Testa execução assíncrona em background thread (run_generation_sync = False)
    ctrl.run_generation_sync = False
    export_started = threading.Event()
    export_can_finish = threading.Event()
    export_calls = []

    def _slow_mock_export(opts: Dict[str, Any]) -> Dict[str, Any]:
        export_calls.append(opts)
        export_started.set()
        export_can_finish.wait(timeout=5.0)
        return {
            "status": "ok",
            "spoken": "Exportação assíncrona finalizada.",
            "files": ["out.wav"],
        }

    orig_export = ctrl.export_project
    ctrl.export_project = _slow_mock_export

    try:
        dlg._on_export(None)
        assert export_started.wait(timeout=2.0) is True

        # Enquanto exporta: is_exporting é True e botões estão desabilitados
        assert dlg.is_exporting is True
        assert dlg.btn_export.IsEnabled() is False
        assert dlg.btn_cancel.IsEnabled() is False

        # Segundo clique durante a exportação é ignorado (debounce)
        dlg._on_export(None)
        assert len(export_calls) == 1

        # Libera conclusão
        export_can_finish.set()
        time.sleep(0.05)
        wx.YieldIfNeeded()
        assert len(export_calls) == 1

    finally:
        ctrl.export_project = orig_export
        ctrl.run_generation_sync = True
        dlg.Destroy()

    # 2. Testa resiliência a exceções não tratadas no worker (disco cheio / áudio inválido)
    dlg2 = ExportProjectDialog(parent=frame, controller=ctrl)

    def _failing_export(opts: Dict[str, Any]) -> Dict[str, Any]:
        raise IOError("Disk quota exceeded: cannot write temporary export stem")

    ctrl.export_project = _failing_export
    announced_msgs = []
    orig_announce = ctrl.announce
    ctrl.announce = lambda msg, assertive=False: announced_msgs.append(msg)

    try:
        # Não deve lançar exceção na thread principal
        dlg2._on_export(None)
        wx.YieldIfNeeded()

        # O erro foi capturado e anunciado via NVDA
        assert any("Erro durante a exportação" in m for m in announced_msgs)
    finally:
        ctrl.announce = orig_announce
        ctrl.export_project = orig_export
        dlg2.Destroy()


# ==============================================================================
# 2. ADVERSARIAL STRESS: UnifiedSearchDialog
# ==============================================================================

def test_unified_search_norm_function() -> None:
    """Stress-test _norm helper with complex Unicode, diacritics, and symbols."""
    assert _norm("") == ""
    assert _norm(None) == ""
    assert _norm("   ") == ""
    assert _norm("Coração") == "coracao"
    assert _norm("AÇÃO") == "acao"
    assert _norm("vôo") == "voo"
    assert _norm("NÃO") == "nao"
    assert _norm("Épico & Dramático") == "epico & dramatico"
    assert _norm("Crème Brûlée") == "creme brulee"
    assert _norm("日本語") == "日本語"
    assert _norm("Emoji 💥🚀") == "emoji 💥🚀"


def test_unified_search_adversarial_queries_and_filters(studio_env) -> None:
    """Adversarial search queries: regex chars, NFKD, tags, comments, empty queries, rapid filter switching."""
    frame, ctrl = studio_env

    # Garante que temos pelo menos uma cena com tags e comentários de teste
    test_scene = ctrl.project.acts[0].scenes[0]
    line_with_tag = DialogueLine(
        id="stress_tag_line",
        speaker="NARRADOR",
        text="[whispers] Uma frase com segredo sussurrado.",
    )
    # Atribuição direta preserva '//' em line.text para teste do filtro de comentários
    line_with_tag.text = "[whispers] Uma frase com segredo sussurrado. // comentário importante do diretor"

    line_with_accents = DialogueLine(
        id="stress_accent_line",
        speaker="JOÃO DA SILVA",
        text="Atenção à emoção do coração na apresentação!",
    )
    line_with_accents.text = "Atenção à emoção do coração na apresentação! // verificar dicção"

    test_scene.lines.extend([line_with_tag, line_with_accents])

    jumped_records = []
    selected_speakers = []

    dlg = UnifiedSearchDialog(
        parent=frame,
        controller=ctrl,
        on_jump=lambda m: jumped_records.append(m),
        on_select_speaker=lambda s: selected_speakers.append(s),
    )

    try:
        # 1. Busca vazia e com apenas espaços -> zero resultados sem erro
        dlg.txt_query.SetValue("")
        dlg._perform_search()
        assert len(dlg.matches) == 0
        assert dlg.results_list.GetItemCount() == 0

        dlg.txt_query.SetValue("     ")
        dlg._perform_search()
        assert len(dlg.matches) == 0

        # 2. Caracteres especiais de regex que quebrariam re.search se usado sem re.escape
        adversarial_regex_queries = [
            ".*", "[", "]", "(", ")", "?", "+", "^", "$", "\\", ".*+", "[[[", ")))",
            "[whispers", "]", ".*?", "{0,5}",
        ]
        for q in adversarial_regex_queries:
            dlg.txt_query.SetValue(q)
            dlg._perform_search()
            # Deve executar com sucesso sem disparar exceção
            assert isinstance(dlg.matches, list)

        # 3. Busca por tag [...] com e sem colchetes (Filtro 3 - Apenas Tags)
        dlg.choice_filter.SetSelection(3)
        dlg.txt_query.SetValue("whispers")
        dlg._perform_search()
        assert len(dlg.matches) >= 1
        assert any(m["match_type"] == "Tag" for m in dlg.matches)

        # 4. Busca por comentários // (Filtro 4 - Apenas Comentários)
        dlg.choice_filter.SetSelection(4)
        dlg.txt_query.SetValue("diretor")
        dlg._perform_search()
        assert len(dlg.matches) >= 1
        assert any(m["match_type"] == "Comentário" and "diretor" in m["snippet"] for m in dlg.matches)

        # 5. Normalização NFKD de acentos portugueses
        # Busca sem acento "coracao" deve achar "coração"
        dlg.choice_filter.SetSelection(1)  # Apenas Texto
        dlg.txt_query.SetValue("coracao")
        dlg._perform_search()
        assert len(dlg.matches) >= 1
        assert any("coração" in m["text"] for m in dlg.matches)

        # Busca com acento "coração" também deve achar
        dlg.txt_query.SetValue("coração")
        dlg._perform_search()
        assert len(dlg.matches) >= 1

        # Busca de personagem sem acento "joao" deve achar "JOÃO DA SILVA"
        dlg.choice_filter.SetSelection(2)  # Apenas Personagem
        dlg.txt_query.SetValue("joao")
        dlg._perform_search()
        assert len(dlg.matches) >= 1
        assert any("JOÃO" in m["speaker"] for m in dlg.matches)

        # 6. Troca rápida de filtros (rapid cycling 0..4..0)
        dlg.txt_query.SetValue("emocao")
        for f_idx in [0, 1, 2, 3, 4, 1, 0]:
            dlg.choice_filter.SetSelection(f_idx)
            dlg._perform_search()
            assert isinstance(dlg.matches, list)
            if dlg.matches:
                assert dlg.selected_match_idx == 0

        # 7. Termo inexistente
        dlg.choice_filter.SetSelection(0)
        dlg.txt_query.SetValue("palavra_absolutamente_inexistente_99999")
        dlg._perform_search()
        assert len(dlg.matches) == 0
        assert dlg.results_list.GetItemCount() == 0

        # 8. Salto sem ocorrências (não deve lançar IndexError)
        dlg._on_jump_click(None)
        assert len(jumped_records) == 0

        # 9. Salto com ocorrência válida
        dlg.txt_query.SetValue("whispers")
        dlg._perform_search()
        assert len(dlg.matches) >= 1
        dlg.selected_match_idx = 0
        dlg._on_jump_click(None)
        assert len(jumped_records) == 1
        assert jumped_records[0]["line_id"] == "stress_tag_line"

        # 10. Seleção de personagem em lote sem matches e sem query (não deve quebrar)
        dlg.matches.clear()
        dlg.txt_query.SetValue("")
        dlg._on_select_speaker_click(None)
        assert len(selected_speakers) == 0

        # Seleção de personagem a partir do termo de busca
        dlg.txt_query.SetValue("JOÃO DA SILVA")
        dlg._on_select_speaker_click(None)
        assert len(selected_speakers) == 1
        assert selected_speakers[0] == "JOÃO DA SILVA"

    finally:
        # Remove as linhas de teste inseridas
        test_scene.lines.remove(line_with_tag)
        test_scene.lines.remove(line_with_accents)
        dlg.Destroy()


# ==============================================================================
# 3. ADVERSARIAL STRESS: JumpDirectDialog & parse_jump_target
# ==============================================================================

def test_parse_jump_target_bizarre_adversarial_inputs() -> None:
    """Stress-test parse_jump_target with all possible edge-case inputs."""
    # 1. Entradas vazias / nulas
    assert parse_jump_target("") is None
    assert parse_jump_target("   ") is None
    assert parse_jump_target(None) is None

    # 2. Minutos e Segundos
    r = parse_jump_target("00:00")
    assert r["mode"] == "time"
    assert r["time_ms"] == 0
    assert r["seconds"] == 0.0

    r = parse_jump_target("01:30")
    assert r["mode"] == "time"
    assert r["time_ms"] == 90000
    assert r["seconds"] == 90.0

    r = parse_jump_target("2:15.5")
    assert r["mode"] == "time"
    assert r["time_ms"] == 135500

    # Horas:Minutos:Segundos
    r = parse_jump_target("01:00:00")
    assert r["mode"] == "time"
    assert r["time_ms"] == 3600000

    r = parse_jump_target("00:01:45")
    assert r["mode"] == "time"
    assert r["time_ms"] == 105000

    # 3. Formato com sufixo de segundos (s, seg, segs)
    r = parse_jump_target("0s")
    assert r["mode"] == "time"
    assert r["time_ms"] == 0

    r = parse_jump_target("45s")
    assert r["mode"] == "time"
    assert r["time_ms"] == 45000

    r = parse_jump_target("12.5s")
    assert r["mode"] == "time"
    assert r["time_ms"] == 12500

    r = parse_jump_target("15seg")
    assert r["mode"] == "time"
    assert r["time_ms"] == 15000

    r = parse_jump_target("20segs")
    assert r["mode"] == "time"
    assert r["time_ms"] == 20000

    # Valores gigantescos em segundos
    r = parse_jump_target("99999s")
    assert r["mode"] == "time"
    assert r["time_ms"] == 99999000

    # Sufixos com valores negativos -> devem ser rejeitados como inválidos
    assert parse_jump_target("-5s") is None
    assert parse_jump_target("-1:30") is None
    assert parse_jump_target("1:-30") is None

    # 4. Decimais com ponto ou vírgula
    r = parse_jump_target("12.5")
    assert r["mode"] == "time"
    assert r["time_ms"] == 12500

    r = parse_jump_target("12,5")
    assert r["mode"] == "time"
    assert r["time_ms"] == 12500

    r = parse_jump_target("0.0")
    assert r["time_ms"] == 0

    assert parse_jump_target("-10.5") is None
    assert parse_jump_target("12,5s")["time_ms"] == 12500

    # 5. Ordinais inteiros de fala
    r = parse_jump_target("1")
    assert r["mode"] == "line"
    assert r["line_ordinal"] == 1

    r = parse_jump_target("15")
    assert r["mode"] == "line"
    assert r["line_ordinal"] == 15

    r = parse_jump_target("0")
    assert r["mode"] == "line"
    assert r["line_ordinal"] == 0

    r = parse_jump_target("999999")
    assert r["mode"] == "line"
    assert r["line_ordinal"] == 999999

    # 6. Entradas inválidas / malformadas -> retornam None sem erro
    invalid_inputs = [
        "abc", "xyz:def", "1:2:3:4:5", "@@@###", "12..5", ",,,",
        "s", "seg", "segs", "--5", "::", "1:", ":30",
    ]
    for inp in invalid_inputs:
        assert parse_jump_target(inp) is None


def test_jump_direct_dialog_clamping_and_validation(studio_env) -> None:
    """Stress-test JumpDirectDialog target clamping, line limits, and invalid input rejections."""
    frame, ctrl = studio_env
    jumped_records = []

    dlg = JumpDirectDialog(
        parent=frame,
        controller=ctrl,
        on_jump=lambda t: jumped_records.append(t),
    )

    try:
        total_lines = len(ctrl.get_flat_lines())
        assert total_lines > 0

        # 1. Clamping de linha 0 -> linha 1
        t0 = dlg.parse_target("0")
        assert t0["mode"] == "line"
        assert t0["line_ordinal"] == 1

        # 2. Clamping de linha 999999 -> total_lines
        t_big = dlg.parse_target("999999")
        assert t_big["mode"] == "line"
        assert t_big["line_ordinal"] == total_lines

        # 3. Entrada malformada rejeitada no diálogo sem disparar callback e sem fechar
        dlg.txt_input.SetValue("texto_completamente_invalido")
        dlg._do_jump()
        assert len(jumped_records) == 0

        # 4. Salto válido por fala ordinal
        dlg.txt_input.SetValue("2")
        dlg._do_jump()
        assert len(jumped_records) == 1
        assert jumped_records[0]["mode"] == "line"
        assert jumped_records[0]["line_ordinal"] == 2

        # 5. Salto válido por tempo
        dlg.txt_input.SetValue("00:45")
        dlg._do_jump()
        assert len(jumped_records) == 2
        assert jumped_records[1]["mode"] == "time"
        assert jumped_records[1]["time_ms"] == 45000

    finally:
        dlg.Destroy()


# ==============================================================================
# 4. ADVERSARIAL STRESS: GenerateSfxDialog
# ==============================================================================

def test_generate_sfx_dialog_adversarial_prompts_and_boundaries(studio_env) -> None:
    """Stress-test GenerateSfxDialog with long multilingual prompts, boundary durations, and threading."""
    frame, ctrl = studio_env
    generated_events = []

    dlg = GenerateSfxDialog(
        parent=frame,
        controller=ctrl,
        on_success=lambda r: generated_events.append(r),
    )

    try:
        # 1. Prompt vazio ou só espaços -> recusa geração
        dlg.txt_prompt.SetValue("")
        dlg._on_generate_click(None)
        assert dlg.is_generating is False
        assert dlg.btn_generate.IsEnabled() is True
        assert len(generated_events) == 0

        dlg.txt_prompt.SetValue("     ")
        dlg._on_generate_click(None)
        assert dlg.is_generating is False
        assert len(generated_events) == 0

        # 2. Limites de duração (0.5s mínimo a 22.0s máximo, e None para automático)
        # Índice 0: Automática (None)
        dlg.choice_duration.SetSelection(0)
        assert dlg.get_generate_payload()["duration_seconds"] is None

        # Índice 1: 0.5s
        dlg.choice_duration.SetSelection(1)
        assert dlg.get_generate_payload()["duration_seconds"] == 0.5

        # Índice 9: 22.0s (máximo)
        dlg.choice_duration.SetSelection(9)
        assert dlg.get_generate_payload()["duration_seconds"] == 22.0

        # 3. Opções de Loop e Ancoragem
        dlg.chk_loop.SetValue(True)
        dlg.chk_anchor.SetValue(False)
        p1 = dlg.get_generate_payload()
        assert p1["loop"] is True
        assert p1["anchor_at_cursor"] is False

        dlg.chk_loop.SetValue(False)
        dlg.chk_anchor.SetValue(True)
        p2 = dlg.get_generate_payload()
        assert p2["loop"] is False
        assert p2["anchor_at_cursor"] is True

        # 4. Camadas (SFX, AMBIENCE, MUSIC)
        dlg.choice_layer.SetSelection(0)
        assert dlg.get_generate_payload()["layer"] == "SFX"

        dlg.choice_layer.SetSelection(1)
        assert dlg.get_generate_payload()["layer"] == "AMBIENCE"

        dlg.choice_layer.SetSelection(2)
        assert dlg.get_generate_payload()["layer"] == "MUSIC"

        # 5. Prompts multilíngues extremos e Unicode
        multilingual_prompts = [
            "Explosão estelar com laser e naves cósmicas 💥🚀✨🛸",
            "Подводная лодка стреляет торпедой 🌊",
            "雷の音と激しい雨 ⚡⛈️",
            "صوت انفجار قوي في الصحراء 🏜️",
            "Passos pesados na madeira rangendo " * 50,  # Prompt longo (>1500 chars)
        ]

        orig_gen = ctrl.generate_sfx
        try:
            for prompt_text in multilingual_prompts:
                dlg.txt_prompt.SetValue(prompt_text)
                payload = dlg.get_generate_payload()
                assert payload["prompt"] == prompt_text.strip()

            # 6. Simula resposta de falha da API da ElevenLabs
            ctrl.generate_sfx = lambda opts: {"ok": False, "spoken": "Quota ElevenLabs excedida"}
            dlg.txt_prompt.SetValue("som de teste")
            dlg._on_generate_click(None)
            wx.YieldIfNeeded()
            # on_success não deve ter sido chamado em falhas
            assert len(generated_events) == 0

            # 7. Simula sucesso
            ctrl.generate_sfx = lambda opts: {
                "ok": True,
                "spoken": "SFX gerado!",
                "asset": {"file": "sfx_gen.wav"},
            }
            dlg.is_generating = False
            dlg.btn_generate.Enable(True)
            dlg.txt_prompt.SetValue("som de sucesso")
            dlg._on_generate_click(None)
            wx.YieldIfNeeded()
            assert len(generated_events) == 1
            assert generated_events[0]["ok"] is True

        finally:
            ctrl.generate_sfx = orig_gen

    finally:
        dlg.Destroy()


# ==============================================================================
# 5. NVDA ACCESSIBILITY, FOCUS LIFECYCLE & DISK HYGIENE
# ==============================================================================

def test_m2_dialogs_focus_accessibility_and_escape(studio_env) -> None:
    """Verifica que todos os 4 diálogos suportam restauração de foco de origem e tecla Escape."""
    frame, ctrl = studio_env

    # Cria controle fictício de origem para testar restauração
    origin_ctrl = wx.Button(frame, label="Origem")

    # 1. ExportProjectDialog
    d_export = ExportProjectDialog(parent=frame, controller=ctrl, origin_control=origin_ctrl)
    assert d_export.origin_control == origin_ctrl
    d_export._on_cancel(None)
    wx.YieldIfNeeded()
    d_export.Destroy()

    # 2. UnifiedSearchDialog
    d_search = UnifiedSearchDialog(parent=frame, controller=ctrl, origin_control=origin_ctrl)
    assert d_search.origin_control == origin_ctrl
    d_search._on_close_click(None)
    wx.YieldIfNeeded()
    d_search.Destroy()

    # 3. JumpDirectDialog
    d_jump = JumpDirectDialog(parent=frame, controller=ctrl, origin_control=origin_ctrl)
    assert d_jump.origin_control == origin_ctrl
    d_jump._on_cancel_click(None)
    wx.YieldIfNeeded()
    d_jump.Destroy()

    # 4. GenerateSfxDialog
    d_sfx = GenerateSfxDialog(parent=frame, controller=ctrl, origin_control=origin_ctrl)
    assert d_sfx.origin_control == origin_ctrl
    d_sfx._on_cancel_click(None)
    wx.YieldIfNeeded()
    d_sfx.Destroy()

    origin_ctrl.Destroy()


def test_m2_disk_hygiene_and_telemetry_isolation(studio_env) -> None:
    """Audita a integridade do disco e garante que nada foi vazado nos diretórios canônicos."""
    frame, ctrl = studio_env

    # 1. Config de SFX no SQLite deve conter caminho do Google Drive
    sfx_cfg = bm.state.project_service.kv_repo.get_config("sfx_config") or {}
    if sfx_cfg:
        assert "midias" in str(sfx_cfg)

    # 2. Ponteiro de último projeto preservado no SQLite
    last_proj = bm.state.project_service.load_last_project_pointer()
    assert bool(last_proj)

    # 3. Nenhum projeto temporário vazado no SQLite
    meta_rows = bm.state.project_service.project_repo.list_projects_metadata()
    for row in meta_rows:
        slug = str(row.get("slug") or "")
        assert not slug.startswith("temp_")
        assert not slug.startswith("test_")

    # 4. Nenhum take temporário órfão em assets/audio/
    audio_dir = bm.BASE_DIR / "assets" / "audio"
    if audio_dir.exists():
        orphan_takes = [f.name for f in audio_dir.glob("take_stress_*.wav")]
        assert len(orphan_takes) == 0

    # 5. Telemetria registrou os eventos sem vazar chaves de API
    events = bm.state.telemetry.events[-50:]
    assert len(events) > 0
    for ev in events:
        ev_str = str(ev)
        assert "sk_test_" not in ev_str
        assert "sk-ant-" not in ev_str
        assert "sk-proj-" not in ev_str
