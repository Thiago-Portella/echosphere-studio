"""Cobertura unitária >= 95% para Controller Parts, Voice Profile Policies e Script Text."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional
import pytest

import backend.main as bm
from backend.models.project import StemLayer
from ui_wx.controller_parts import drafts_and_telemetry as dt_mod
from ui_wx.controller_parts import generation_queue as gq_mod
from ui_wx.controller_parts import generation_worker as gw_mod
from ui_wx.controller_parts import project_commands as pc_mod
from ui_wx.controller_parts.panel_catalog import GenJob
from ui_wx.script_text import (
    clean_spoken_parameter_name,
    clean_spoken_voice_name,
    clean_voice_track_label,
    extract_audio_tags,
    format_clock,
    format_seconds,
    format_speaker_group_short,
    get_line_speakers,
    speaker_hue,
    split_leading_tags,
    strip_audio_tags,
)
from ui_wx.voice_profile_parts.profile_state_policy import (
    build_default_voice_profile,
    build_voice_profile_summary,
    compute_voice_profile_progress,
    count_answered_in_section,
    generate_voice_profile_json,
    normalize_nfkd,
    normalize_voice_profile,
)
from ui_wx.voice_profile_parts.prompt_builder_policy import (
    _translate_term,
    build_natural_prompt_from_voice_profile,
    describe_authority,
    describe_clarity,
)


class _StubKvRepo:
    def __init__(self) -> None:
        self.data: Dict[str, str] = {}

    def set_draft(self, key: str, value: str) -> None:
        self.data[key] = value

    def delete_draft(self, key: str) -> None:
        self.data.pop(key, None)

    def load_all_drafts(self) -> Dict[str, str]:
        return dict(self.data)


class _StubTelemetry:
    def __init__(self) -> None:
        self.events: List[Dict[str, Any]] = []

    def record_event(self, payload: Dict[str, Any]) -> None:
        self.events.append(payload)


class _StubSpeaker:
    def __init__(self) -> None:
        self.messages: List[Dict[str, Any]] = []
        self.silenced_count = 0

    def announce(
        self,
        message: str,
        priority: str = "assertive",
        active_panel: str = "SCRIPT",
        cursor_ms: int = 0,
    ) -> str:
        self.messages.append(
            {"message": message, "priority": priority, "panel": active_panel, "cursor_ms": cursor_ms}
        )
        return message

    def silence(self) -> None:
        self.silenced_count += 1


class _StubController:
    def __init__(self, tmp_path: Path) -> None:
        self._gen_lock = threading.Lock()
        self.gen_active: Optional[GenJob] = None
        self.gen_queue: List[GenJob] = []
        self.gen_done_count = 0
        self.gen_batch_total = 0
        self.run_generation_sync = True
        self.active_panel = "SCRIPT"
        self.active_element_id = "script-list"
        self._last_recorded_key = ("", 0.0)
        self._last_recorded_focus = ("", "")
        self.last_autosave_time_str = ""
        self._drafts_path = tmp_path / "drafts_legacy.json"
        self._drafts: Dict[str, str] = {}
        self.kv_repo = _StubKvRepo()
        self.telemetry = _StubTelemetry()
        self.state = SimpleNamespace(
            project_service=SimpleNamespace(kv_repo=self.kv_repo),
            telemetry=self.telemetry,
        )
        self.speaker = _StubSpeaker()
        self.project = SimpleNamespace(
            id="proj-test-1",
            title="Projeto Alfa",
            selected_scene_id="sc-1",
            selected_line_id="ln-1",
            selected_word_id="w-1",
            cursor_ms=1500,
            is_playing=False,
            settings=SimpleNamespace(
                earcons_enabled=True,
                auto_save_enabled=True,
                smart_ducking_announcements=True,
                web_speech_fallback=False,
                agent_diagnostic_enabled=False,
            ),
        )
        self.announcements: List[Dict[str, Any]] = []
        self.client_actions: List[Dict[str, Any]] = []
        self.focus_changes: List[Dict[str, Any]] = []
        self.state_change_calls = 0
        self.speaker_sync_calls = 0
        self.playback_calls: List[Dict[str, Any]] = []
        self.worker_calls = 0
        self.line_info_map: Dict[str, Dict[str, Any]] = {}

    def _dispatch_ui(self, fn: Callable[[], None]) -> None:
        fn()

    def _notify_state_change(self) -> None:
        self.state_change_calls += 1

    def _sync_speaker_context(self) -> None:
        self.speaker_sync_calls += 1

    def _save_drafts_file(self) -> None:
        dt_mod.save_drafts_file(self)

    def _process_gen_queue_worker(self) -> None:
        self.worker_calls += 1

    def announce(self, message: str, priority: str = "assertive", assertive: Optional[bool] = None) -> str:
        self.announcements.append({"message": message, "priority": priority, "assertive": assertive})
        return message

    def record_client_action(
        self,
        category: str,
        summary: str,
        details: Optional[Dict[str, Any]] = None,
        panel: Optional[str] = None,
    ) -> None:
        self.client_actions.append(
            {"category": category, "summary": summary, "details": details or {}, "panel": panel}
        )

    def record_focus_change(self, element_id: str, panel: Optional[str] = None) -> None:
        self.focus_changes.append({"element_id": element_id, "panel": panel})

    def find_line_info(self, line_id: str) -> Optional[Dict[str, Any]]:
        return self.line_info_map.get(line_id)

    def find_selected_word_text(self) -> str:
        return "eco"

    def start_playback(self, **kwargs: Any) -> None:
        self.playback_calls.append(kwargs)


# ---------------------------------------------------------------------------
# 1. generation_worker.py
# ---------------------------------------------------------------------------


def test_generation_worker_returns_early_when_active_or_empty(tmp_path: Path) -> None:
    ctrl = _StubController(tmp_path)
    ctrl.gen_active = GenJob(id="j0", kind="line", line_id="ln-0")
    gw_mod.process_gen_queue_worker(ctrl)
    assert ctrl.state_change_calls == 0

    ctrl.gen_active = None
    ctrl.gen_done_count = 3
    ctrl.gen_batch_total = 5
    gw_mod.process_gen_queue_worker(ctrl)
    assert ctrl.gen_done_count == 0
    assert ctrl.gen_batch_total == 0
    assert ctrl.state_change_calls == 1


def test_generation_worker_line_and_segment_success_with_autoplay_and_earcon_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctrl = _StubController(tmp_path)
    line_obj = SimpleNamespace(
        id="ln-1",
        start_ms=1000,
        end_ms=2500,
        words=[SimpleNamespace(id="w-first")],
    )
    ctrl.line_info_map["ln-1"] = {"l_idx": 2, "line": line_obj}
    ctrl.line_info_map["ln-2"] = {"l_idx": 3, "line": line_obj}

    calls: List[str] = []

    def _fake_segment(req: Any) -> Dict[str, Any]:
        calls.append(f"segment:{req.line_id}:{req.start_word_id}:{req.end_word_id}")
        return {"ok": True}

    def _fake_line(req: Any) -> Dict[str, Any]:
        calls.append(f"line:{req.line_id}:{req.force_new_take}")
        return {"ok": True}

    earcon_kinds: List[str] = []

    def _fake_earcon(req: Any) -> Dict[str, Any]:
        earcon_kinds.append(req.kind)
        if len(earcon_kinds) == 1:
            raise RuntimeError("earcon device busy")
        return {"ok": True}

    monkeypatch.setattr(bm, "regenerate_elevenlabs_segment", _fake_segment)
    monkeypatch.setattr(bm, "generate_elevenlabs_line", _fake_line)
    monkeypatch.setattr(bm, "api_play_earcon", _fake_earcon)

    ctrl.gen_queue = [
        GenJob(
            id="j1",
            kind="segment",
            line_id="ln-2",
            start_word_id="w-a",
            end_word_id="w-b",
            label="MARCOS",
            auto_play=False,
        ),
        GenJob(
            id="j2",
            kind="line",
            line_id="ln-1",
            force_new=True,
            label="ANA",
            auto_play=True,
        ),
    ]

    gw_mod.process_gen_queue_worker(ctrl)

    assert calls == ["segment:ln-2:w-a:w-b", "line:ln-1:True"]
    assert earcon_kinds == ["marker", "marker"]
    assert ctrl.project.selected_line_id == "ln-1"
    assert ctrl.project.cursor_ms == 1500
    assert "Trecho de MARCOS pronto (fala 4). Faltam 1." == ctrl.announcements[0]["message"]
    assert "ANA pronta (fala 3)." == ctrl.announcements[1]["message"]
    assert len(ctrl.playback_calls) == 1
    assert ctrl.playback_calls[0]["line_id"] == "ln-1"
    assert ctrl.playback_calls[0]["word_id"] == "w-first"
    assert ctrl.playback_calls[0]["duration_ms"] == 1500
    assert ctrl.gen_done_count == 0
    assert ctrl.gen_batch_total == 0


def test_generation_worker_handles_backend_failure_and_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctrl = _StubController(tmp_path)
    ctrl.project.selected_scene_id = None
    ctrl.project.selected_line_id = None
    ctrl.project.selected_word_id = None
    ctrl.project.settings.earcons_enabled = False

    def _fake_line(req: Any) -> Dict[str, Any]:
        if req.line_id == "ln-fail":
            return {"ok": False, "spoken": "Sem créditos ElevenLabs."}
        raise ValueError("timeout")

    monkeypatch.setattr(bm, "generate_elevenlabs_line", _fake_line)

    ctrl.gen_queue = [
        GenJob(id="j1", kind="line", line_id="ln-fail", label="JOÃO"),
        GenJob(id="j2", kind="line", line_id="ln-exc", label="BIA"),
    ]
    gw_mod.process_gen_queue_worker(ctrl)

    assert ctrl.announcements[0]["message"] == "Sem créditos ElevenLabs."
    assert ctrl.announcements[1]["message"] == "Falha ao gerar BIA."
    assert [a["category"] for a in ctrl.client_actions] == [
        "GENERATION_QUEUE_ITEM_FAILED",
        "GENERATION_QUEUE_ITEM_FAILED",
    ]


# ---------------------------------------------------------------------------
# 2. generation_queue.py
# ---------------------------------------------------------------------------


def test_generation_queue_enqueue_all_branches_and_async_thread(tmp_path: Path) -> None:
    ctrl = _StubController(tmp_path)
    gq_mod.enqueue_generation(ctrl, [])
    assert ctrl.worker_calls == 0

    # Idle + segment
    gq_mod.enqueue_generation(
        ctrl, [GenJob(id="1", kind="segment", line_id="l1", segment_text="olá", label="ANA")]
    )
    assert 'Gerando o trecho "olá" de ANA.' in ctrl.announcements[-1]["message"]
    assert ctrl.worker_calls == 1

    # Not idle (queue has item) + single
    gq_mod.enqueue_generation(ctrl, [GenJob(id="2", kind="line", line_id="l2", label="LEO")])
    assert "LEO na fila de geração, posição 2." == ctrl.announcements[-1]["message"]

    # Reset idle + force_new
    ctrl.gen_queue.clear()
    gq_mod.enqueue_generation(
        ctrl, [GenJob(id="3", kind="line", line_id="l3", force_new=True, label="EVA")]
    )
    assert "Gerando novo take de EVA em segundo plano." in ctrl.announcements[-1]["message"]

    # Reset idle + cache check
    ctrl.gen_queue.clear()
    gq_mod.enqueue_generation(ctrl, [GenJob(id="4", kind="line", line_id="l4", label="RUI")])
    assert "verificando cache" in ctrl.announcements[-1]["message"]

    # Batch (> 1) + async thread path
    ctrl.gen_queue.clear()
    ctrl.run_generation_sync = False
    ran = threading.Event()

    def _async_worker() -> None:
        ctrl.worker_calls += 1
        ran.set()

    ctrl._process_gen_queue_worker = _async_worker  # type: ignore[method-assign]
    gq_mod.enqueue_generation(
        ctrl,
        [
            GenJob(id="5", kind="line", line_id="l5", label="A"),
            GenJob(id="6", kind="line", line_id="l6", label="B"),
        ],
    )
    assert ran.wait(timeout=2.0)
    assert "2 falas na fila de geração." in ctrl.announcements[-1]["message"]


def test_generation_queue_status_announcements_and_text(tmp_path: Path) -> None:
    ctrl = _StubController(tmp_path)
    assert gq_mod.announce_queue_status(ctrl) == "Fila de geração vazia."
    assert gq_mod.get_queue_status_text(ctrl) == "Fila de geração vazia"

    ctrl.gen_active = GenJob(id="1", kind="segment", line_id="l1", label="LARA")
    ctrl.gen_done_count = 1
    ctrl.gen_batch_total = 3
    ctrl.gen_queue = [GenJob(id="2", kind="line", line_id="l2", label="OTTO")]
    msg = gq_mod.announce_queue_status(ctrl)
    assert msg == "Gerando 2 de 3: LARA (trecho). Faltam 1 na fila."
    assert gq_mod.get_queue_status_text(ctrl) == "Gerando 2 de 3: LARA (+1 na fila)"

    ctrl.gen_queue.clear()
    msg_last = gq_mod.announce_queue_status(ctrl)
    assert msg_last == "Gerando 2 de 3: LARA (trecho). É o último da fila."
    assert gq_mod.get_queue_status_text(ctrl) == "Gerando 2 de 3: LARA"


# ---------------------------------------------------------------------------
# 3. project_commands.py
# ---------------------------------------------------------------------------


def test_project_commands_all_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ctrl = _StubController(tmp_path)

    monkeypatch.setattr(bm, "api_create_new_project", lambda req: {"ok": True, "filename": "p.echo"})
    res_new = pc_mod.create_new_project(ctrl, "Aventura")
    assert res_new["ok"] is True
    assert ctrl.announcements[-1]["message"] == "Novo projeto 'Aventura' criado."
    assert ctrl.client_actions[-1]["category"] == "PROJECT_CREATED"

    monkeypatch.setattr(bm, "api_save_project", lambda req: {"ok": True})
    res_save = pc_mod.save_project(ctrl, title="Aventura v2")
    assert res_save["ok"] is True
    assert ctrl.announcements[-1]["message"] == "Projeto 'Aventura v2' salvo."

    monkeypatch.setattr(bm, "api_open_project", lambda req: {"ok": True})
    res_open = pc_mod.open_project(ctrl, filename="a.echo", project_id="p1", title="Ep 1")
    assert res_open["ok"] is True
    assert ctrl.client_actions[-1]["category"] == "PROJECT_OPENED"

    monkeypatch.setattr(bm, "api_list_projects", lambda: {"projects": [{"id": "p1"}, {"id": "p2"}]})
    listed = pc_mod.list_projects(ctrl)
    assert len(listed) == 2

    monkeypatch.setattr(bm, "api_project_undo", lambda: {"spoken": "Desfeito corte.", "undone_action": "cut", "undo_count": 1})
    assert pc_mod.undo(ctrl)["undone_action"] == "cut"

    monkeypatch.setattr(bm, "api_project_redo", lambda: {"spoken": "Refeito corte.", "undone_action": "cut", "redo_count": 0})
    assert pc_mod.redo(ctrl)["redo_count"] == 0

    monkeypatch.setattr(bm, "run_natural_command", lambda req: {"ok": True, "spoken": f"OK {req.command}"})
    assert pc_mod.execute_natural_command(ctrl, "/pausa +200ms")["spoken"] == "OK /pausa +200ms"

    monkeypatch.setattr(bm, "inspect_moment", lambda cursor_ms: {})
    assert 'Palavra "eco"' in pc_mod.inspect_vertical_moment(ctrl)

    monkeypatch.setattr(bm, "mix_health_summary", lambda: {})
    assert "-16.0 LUFS" in pc_mod.request_mix_summary(ctrl)

    # Autosave desabilitado / tocando / habilitado
    ctrl.project.settings.auto_save_enabled = False
    assert pc_mod.sync_autosave_state(ctrl) == {"ok": False}
    ctrl.project.settings.auto_save_enabled = True
    ctrl.project.is_playing = True
    assert pc_mod.sync_autosave_state(ctrl) == {"ok": False}
    ctrl.project.is_playing = False
    monkeypatch.setattr(bm, "api_autosave_state_sync", lambda req: {"ok": True})
    assert pc_mod.sync_autosave_state(ctrl)["ok"] is True
    assert len(ctrl.last_autosave_time_str) == 8

    captured_anchor: List[Any] = []
    monkeypatch.setattr(bm, "anchor_sfx", lambda req: (captured_anchor.append(req), {"ok": True, "spoken": "Ancorado"})[1])
    pc_mod.anchor_sfx_file(ctrl, "chuva.wav", layer=StemLayer.AMBIENCE, offset_ms=-1000)
    assert captured_anchor[0].loop_scene is True
    assert captured_anchor[0].word_id == "w-1"

    captured_exp: List[Any] = []
    monkeypatch.setattr(bm, "export_project_endpoint", lambda req: (captured_exp.append(req), {"ok": True})[1])
    assert pc_mod.export_project(ctrl, {"scope": "SCENE", "sample_rate": 48000})["ok"] is True
    assert captured_exp[0].sample_rate == 48000
    assert captured_exp[0].scene_id == "sc-1"

    captured_sfx: List[Any] = []
    monkeypatch.setattr(bm, "generate_sfx_endpoint", lambda req: (captured_sfx.append(req), {"ok": True})[1])
    assert pc_mod.generate_sfx(ctrl, {"prompt": " trovão ", "layer": "ambience", "loop": True})["ok"] is True
    assert captured_sfx[0].layer == StemLayer.AMBIENCE
    assert captured_sfx[0].prompt == "trovão"


# ---------------------------------------------------------------------------
# 4. drafts_and_telemetry.py
# ---------------------------------------------------------------------------


def test_drafts_migration_crud_and_errors(tmp_path: Path) -> None:
    ctrl = _StubController(tmp_path)
    ctrl._drafts_path.write_text(json.dumps({"line_1": "rascunho", "empty": None}), encoding="utf-8")
    loaded = dt_mod.load_drafts_file(ctrl)
    assert loaded == {"line_1": "rascunho"}
    assert not ctrl._drafts_path.exists()

    # JSON inválido é tolerado com log de debug sem quebrar
    ctrl._drafts_path.write_text("{invalido", encoding="utf-8")
    loaded_after_err = dt_mod.load_drafts_file(ctrl)
    assert loaded_after_err == {"line_1": "rascunho"}

    dt_mod.write_draft(ctrl, "k1", "texto salvo")
    assert dt_mod.read_draft(ctrl, "k1") == "texto salvo"
    assert not ctrl._drafts_path.exists()

    dt_mod.write_draft(ctrl, "k1", "   ")
    assert dt_mod.read_draft(ctrl, "k1") is None

    dt_mod.write_draft(ctrl, "k2", "outro")
    dt_mod.clear_draft(ctrl, "k2")
    assert dt_mod.read_draft(ctrl, "k2") is None


def test_announce_silence_telemetry_and_key_press_filtering(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctrl = _StubController(tmp_path)

    assert dt_mod.announce(ctrl, "Olá", assertive=False) == "Olá"
    assert ctrl.speaker.messages[-1]["priority"] == "polite"
    assert dt_mod.announce(ctrl, "Urgente", assertive=True) == "Urgente"
    assert ctrl.speaker.messages[-1]["priority"] == "assertive"
    dt_mod.silence_announcer(ctrl)
    assert ctrl.speaker.silenced_count == 1

    dt_mod.record_telemetry(ctrl, "FOCUS_CHANGE", "foco", active_element_id="el-1", panel="MIXER")
    assert ctrl.focus_changes[-1] == {"element_id": "el-1", "panel": "MIXER"}
    dt_mod.record_telemetry(ctrl, "CUSTOM", "resumo", details={"a": 1})
    assert ctrl.client_actions[-1]["category"] == "CUSTOM"

    # Ignora auto-repeat e modificadoras isoladas
    dt_mod.record_key_press(ctrl, "A", is_repeat=True)
    dt_mod.record_key_press(ctrl, "Control")
    dt_mod.record_key_press(ctrl, "KeyCode_999")
    assert len(ctrl.telemetry.events) == 0

    # Registra combinação válida e deduplica em < 15ms
    dt_mod.record_key_press(ctrl, 65, code=65, ctrl=True, alt=True, shift=True)
    assert len(ctrl.telemetry.events) == 1
    assert ctrl.telemetry.events[0]["key_combo"] == "Ctrl+Alt+Shift+A"
    dt_mod.record_key_press(ctrl, "A", ctrl=True, alt=True, shift=True)
    assert len(ctrl.telemetry.events) == 1

    # Focus change com deduplicação
    dt_mod.record_focus_change(ctrl, "btn-1", panel="SETTINGS")
    dt_mod.record_focus_change(ctrl, "btn-1", panel="SETTINGS")
    assert len(ctrl.telemetry.events) == 2
    assert ctrl.telemetry.events[-1]["category"] == "FOCUS_CHANGE"

    dt_mod.record_client_action(ctrl, "TEST_EVT", "feito", {"x": 2}, panel="VST_RACK")
    assert ctrl.telemetry.events[-1]["active_panel"] == "VST_RACK"

    monkeypatch.setattr(bm, "flag_user_bug", lambda req: {"spoken": f"Bug: {req.note}"})
    assert dt_mod.flag_user_bug(ctrl, "travou") == "Bug: travou"

    monkeypatch.setattr(bm, "toggle_agent_diagnostic", lambda req: {})
    assert dt_mod.toggle_telemetry(ctrl) == "Modo Debug ativado."
    assert dt_mod.toggle_telemetry(ctrl, enabled=False) == "Modo Debug desativado."


# ---------------------------------------------------------------------------
# 5. profile_state_policy.py
# ---------------------------------------------------------------------------


def test_voice_profile_state_normalization_progress_json_and_summary() -> None:
    assert normalize_nfkd("") == ""
    assert normalize_nfkd("  Atenção Ágil  ") == "atencao agil"

    default_p = build_default_voice_profile()
    assert normalize_voice_profile(None) == default_p
    assert normalize_voice_profile("invalido") == default_p  # type: ignore[arg-type]

    raw = {
        "idade": "120",
        "tipo_voz_classif": " Masculina ",
        "idioma_nativo": "Português (Brasil)",
        "textura": "Rouca, Aveludada, ",
        "clareza": -15,
        "ritmo": "Lento",
        "entonacao": ["Dramática", "  "],
        "negativas": "Monótona",
        "emocoes": ["Calma"],
        "autoridade": "abc",
        "arquetipo": ["Mentor"],
        "contexto_uso": "Audiolivro",
        "ouvinte": "Adultos",
        "observacoes": "  ",
    }
    norm = normalize_voice_profile(raw)
    assert norm["idade"] == 100
    assert norm["clareza"] == 0
    assert norm["autoridade"] == 55
    assert norm["textura"] == ["Rouca", "Aveludada"]
    assert norm["entonacao"] == ["Dramática"]
    assert norm["negativas"] == ["Monótona"]

    sec = {
        "fields": [
            {"id": "idade", "type": "slider"},
            {"id": "textura", "type": "checkbox", "multi": True},
            {"id": "ritmo", "type": "radio"},
            {"id": "observacoes", "type": "textarea"},
        ]
    }
    assert count_answered_in_section(sec, norm) == 3
    norm["observacoes"] = "Microfone próximo"
    assert count_answered_in_section(sec, norm) == 4

    prog = compute_voice_profile_progress(norm)
    assert prog["total"] > 0
    assert prog["answered"] == prog["total"]
    assert prog["pct"] == 100

    as_json = generate_voice_profile_json({**norm, "observacoes": "   ", "textura": []})
    assert "observacoes" not in as_json
    assert "textura" not in as_json
    assert as_json["idade"] == 100

    summary = build_voice_profile_summary(norm)
    assert "=== RESUMO DO PERFIL DE VOZ ===" in summary
    assert "Rouca, Aveludada" in summary
    assert "Microfone próximo" in summary


# ---------------------------------------------------------------------------
# 6. prompt_builder_policy.py
# ---------------------------------------------------------------------------


def test_prompt_builder_policy_all_branches_and_truncation() -> None:
    assert "muffled" in describe_clarity(20)
    assert "relaxed" in describe_clarity(40)
    assert "clear and articulate" in describe_clarity(70)
    assert "crystal-clear" in describe_clarity(95)

    assert "hesitant" in describe_authority(10)
    assert "serene" in describe_authority(40)
    assert "balanced" in describe_authority(60)
    assert "firm" in describe_authority(80)
    assert "commanding" in describe_authority(95)

    assert _translate_term("Rouca (suave)", {"rouca": "raspy"}) == "raspy"
    assert _translate_term("Desconhecido", {}) == "desconhecido"

    # Menor de 18 / infantil (sanitização)
    minor = build_natural_prompt_from_voice_profile({"idade": 12, "tipo_voz_classif": "Feminina"})
    assert minor["inferredGender"] == "female"
    assert minor["inferredAge"] == "young"
    assert "Young adult female voice" in minor["prompt"]
    assert "native Brazilian Portuguese speaker" in minor["prompt"]

    # Transmasculina jovem (<30)
    young_tm = build_natural_prompt_from_voice_profile(
        {"idade": 24, "tipo_voz_classif": "Transmasculina", "ouvinte": "Jovens"}
    )
    assert young_tm["inferredGender"] == "male"
    assert young_tm["inferredAge"] == "young"
    assert "transmasculine male" in young_tm["prompt"]
    assert "aimed at Jovens" in young_tm["prompt"]

    # Transfeminina idosa (>=60)
    old_tf = build_natural_prompt_from_voice_profile(
        {"idade": 68, "tipo_voz_classif": "Transfeminina", "contexto_uso": "Podcast"}
    )
    assert old_tf["inferredGender"] == "female"
    assert old_tf["inferredAge"] == "old"
    assert "Mature transfeminine female voice around 68 years old" in old_tf["prompt"]
    assert "ideal for Podcast" in old_tf["prompt"]

    # Andrógina e neutra / adulta (30..59) com todos os campos e truncamento > 950 chars
    andro = build_natural_prompt_from_voice_profile({"idade": 40, "tipo_voz_classif": "Andrógina"})
    assert "Adult androgynous voice" in andro["prompt"]
    assert andro["inferredAge"] == "middle_aged"

    neutral_long = build_natural_prompt_from_voice_profile(
        {
            "idade": 42,
            "tipo_voz_classif": "Não Binária",
            "idioma_nativo": "Inglês (EUA)",
            "arquetipo": ["Narrador"],
            "textura": ["Rouca", "Aveludada"],
            "clareza": 85,
            "ritmo": "Pausado",
            "entonacao": ["Dramática"],
            "autoridade": 92,
            "emocoes": ["Mistério"],
            "contexto_uso": "Áudio-drama",
            "ouvinte": "Fãs de ficção",
            "observacoes": ("detalhe acustico " * 70).strip() + ".",
            "negativas": ["Robótica"],
        }
    )
    assert "gender-neutral" in neutral_long["prompt"]
    assert len(neutral_long["prompt"]) <= 950
    assert neutral_long["prompt"].endswith(".")


# ---------------------------------------------------------------------------
# 7. script_text.py
# ---------------------------------------------------------------------------


def test_script_text_complete_edge_cases() -> None:
    assert split_leading_tags("") == ([], "")
    assert split_leading_tags("Sem tags") == ([], "Sem tags")
    assert split_leading_tags(" [sad] [whispers] Olá") == (["sad", "whispers"], "Olá")

    assert extract_audio_tags("") == []
    assert extract_audio_tags("[a] texto [b]") == ["a", "b"]
    assert strip_audio_tags("") == ""
    assert strip_audio_tags("[a]  Olá   [b] mundo") == "Olá mundo"

    assert format_seconds(3450) == "3.5s"
    assert format_clock(-500) == "0:00.0"
    assert format_clock(65400) == "1:05.4"
    assert format_clock(72500) == "1:12.5"

    assert 0 <= speaker_hue("NARRADOR") < 360
    assert speaker_hue("ana") == speaker_hue("ANA")

    assert get_line_speakers(None) == ["NARRADOR"]
    assert get_line_speakers({"speakers": ["Ana & Bia", "Carlos"]}) == ["Ana", "Bia", "Carlos"]
    assert get_line_speakers({"speaker": "João e Maria"}) == ["João", "Maria"]
    assert get_line_speakers({"speaker": ""}) == ["NARRADOR"]

    assert clean_spoken_parameter_name("Ganho (em dB)") == "Ganho"
    assert clean_spoken_parameter_name("(somente dica)") == "(somente dica)"

    assert format_speaker_group_short("Ana, Bia, Carlos") == "Coro (Ana e mais 2)"
    assert format_speaker_group_short(SimpleNamespace(speaker="Ana & Bia", speakers=["Ana", "Bia"])) == "Ana & Bia"
    assert format_speaker_group_short(SimpleNamespace(speaker="", speakers=[])) == "NARRADOR"

    assert clean_voice_track_label("") == "Faixa de Voz"
    assert clean_voice_track_label("Voz (Adam - Deep Narrative)") == "Voz (Adam)"

    assert clean_spoken_voice_name("Adam - Deep Narrative (v2) [BR]") == "Adam"
    assert clean_spoken_voice_name("   ") == "Voz Padrão"
