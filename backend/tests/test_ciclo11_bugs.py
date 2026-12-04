from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from backend.services.whisper_service import WhisperAlignmentService
from tools.governance_rules import check_build_staleness
from ui_wx.dialogs.voice_catalog.community_paging_mixin import CommunityPagingMixin
from ui_wx.dialogs.voice_catalog.community_search_mixin import CommunitySearchMixin


class _FakeTimer:
    def __init__(self, running: bool = True) -> None:
        self.running = running
        self.stopped = False

    def IsRunning(self) -> bool:
        return self.running

    def Stop(self) -> None:
        self.running = False
        self.stopped = True


class _DummyCommDialog(CommunitySearchMixin, CommunityPagingMixin):
    def __init__(self) -> None:
        self.controller = MagicMock()
        self.comm_search_input = SimpleNamespace(GetValue=lambda: "teste")
        self.comm_gender_idx = 0
        self.comm_age_idx = 0
        self.comm_lang_idx = 0
        self.comm_cat_idx = 0
        self.comm_sort_idx = 0
        self.comm_page_size = 30
        self.comm_voices = [{"voice_id": "v-init", "name": "Inicial"}]
        self.comm_has_more = True
        self.comm_page = 0
        self.comm_total_count = 60
        self.comm_selected_idx = 0
        self._comm_debounce_timer = _FakeTimer(running=True)
        self._comm_search_seq = 0
        self._comm_load_token = 0
        self._comm_loading_more = False

    def IsShown(self) -> bool:
        return True

    def _populate_comm_list(self) -> None:
        return None

    def _update_comm_pagination_ui(self) -> None:
        return None

    def _focus_comm_list(self) -> None:
        return None


class _ImmediateThread:
    def __init__(self, target, daemon: bool = True) -> None:
        self._target = target

    def start(self) -> None:
        self._target()


def test_bug_095_trigger_comm_search_async_invalidates_paging_and_guards_callafter() -> None:
    dlg = _DummyCommDialog()
    old_page_callbacks: list = []
    search_callbacks: list = []
    new_page_callbacks: list = []

    with (
        patch("ui_wx.dialogs.voice_catalog.community_search_mixin.threading.Thread", _ImmediateThread),
        patch("ui_wx.dialogs.voice_catalog.community_paging_mixin.threading.Thread", _ImmediateThread),
        patch("ui_wx.dialogs.voice_catalog.community_search_mixin.is_window_alive", return_value=True),
        patch("ui_wx.dialogs.voice_catalog.community_paging_mixin.is_window_alive", return_value=True),
        patch("backend.main.get_community_voices") as mock_get_comm,
    ):
        # 1. Inicia paginação em voo retendo callback antigo (_comm_load_token == 1)
        mock_get_comm.return_value = {
            "items": [{"voice_id": "v-stale-page", "name": "Voz Atrasada"}],
            "has_more": False,
            "page": 1,
            "total_count": 2,
        }
        with patch(
            "ui_wx.dialogs.voice_catalog.community_paging_mixin.wx.CallAfter",
            side_effect=lambda fn: old_page_callbacks.append(fn),
        ):
            started_old = dlg.load_more_comm_voices(announce_res=False, sync=False)
        assert started_old is True
        assert dlg._comm_loading_more is True
        assert dlg._comm_load_token == 1
        assert len(old_page_callbacks) == 1

        # 2. Dispara _trigger_comm_search_async com has_more=True e executa seu callback
        mock_get_comm.return_value = {
            "items": [{"voice_id": "v-fresh-1", "name": "Nova Busca"}],
            "has_more": True,
            "page": 0,
            "total_count": 40,
        }
        with patch(
            "ui_wx.dialogs.voice_catalog.community_search_mixin.wx.CallAfter",
            side_effect=lambda fn: search_callbacks.append(fn),
        ):
            dlg._trigger_comm_search_async(announce_res=False)
        assert dlg._comm_debounce_timer.stopped is True
        assert dlg._comm_loading_more is False
        assert dlg._comm_load_token == 2
        assert len(search_callbacks) == 1
        search_callbacks[0]()
        assert [v["voice_id"] for v in dlg.comm_voices] == ["v-fresh-1"]
        assert dlg.comm_has_more is True
        assert dlg._comm_load_token == 3

        # 3. Nova chamada load_more_comm_voices deve ser aceita (_comm_load_token == 4)
        mock_get_comm.return_value = {
            "items": [{"voice_id": "v-fresh-page2", "name": "Página 2 Nova"}],
            "has_more": False,
            "page": 1,
            "total_count": 2,
        }
        with patch(
            "ui_wx.dialogs.voice_catalog.community_paging_mixin.wx.CallAfter",
            side_effect=lambda fn: new_page_callbacks.append(fn),
        ):
            started_new = dlg.load_more_comm_voices(announce_res=False, sync=False)
        assert started_new is True
        assert dlg._comm_load_token == 4
        assert dlg._comm_loading_more is True

        # 4. Callback atrasado antigo (token=1) não altera comm_voices nem zera _comm_loading_more
        old_page_callbacks[0]()
        assert [v["voice_id"] for v in dlg.comm_voices] == ["v-fresh-1"]
        assert dlg._comm_loading_more is True

        # 5. wx.CallAfter levantando RuntimeError/AssertionError no worker não vaza exceção
        for exc_cls in (RuntimeError, AssertionError):
            with (
                patch(
                    "ui_wx.dialogs.voice_catalog.community_search_mixin.wx.CallAfter",
                    side_effect=exc_cls("wx.App encerrado"),
                ),
                patch("ui_wx.dialogs.voice_catalog.community_search_mixin._LOGGER.debug") as mock_dbg,
            ):
                dlg._trigger_comm_search_async(announce_res=False)
                assert mock_dbg.called


def test_bug_096_check_build_staleness_tracks_mcp_manual_and_dlls(tmp_path: Path) -> None:
    base_t = 1_700_000_000.0
    exe_file = tmp_path / "EchosphereStudio.exe"
    exe_file.write_bytes(b"MZ")

    base_files = [
        tmp_path / "main_wx.py",
        tmp_path / "EchosphereStudio.spec",
        tmp_path / "VERSION",
        tmp_path / "backend" / "main.py",
        tmp_path / "ui_wx" / "main_frame.py",
        tmp_path / "mcp" / "telemetry_server" / "server.py",
        tmp_path / "docs" / "MANUAL.md",
        tmp_path / "assets" / "bin" / "nvdaControllerClient64.dll",
    ]
    for path in base_files:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x", encoding="utf-8")
        os.utime(path, (base_t - 10.0, base_t - 10.0))
    os.utime(exe_file, (base_t, base_t))

    stale0, _ = check_build_staleness(tmp_path)
    assert stale0 is False

    # 1. Atualizar mcp/telemetry_server/server.py
    mcp_server = tmp_path / "mcp" / "telemetry_server" / "server.py"
    os.utime(mcp_server, (base_t + 10.0, base_t + 10.0))
    stale1, newest1 = check_build_staleness(tmp_path)
    assert (stale1, newest1) == (True, "mcp/telemetry_server/server.py")

    # 2. Atualizar docs/MANUAL.md
    manual_md = tmp_path / "docs" / "MANUAL.md"
    os.utime(manual_md, (base_t + 20.0, base_t + 20.0))
    stale2, newest2 = check_build_staleness(tmp_path)
    assert (stale2, newest2) == (True, "docs/MANUAL.md")

    # 3. Atualizar assets/bin/nvdaControllerClient64.dll
    nvda_dll = tmp_path / "assets" / "bin" / "nvdaControllerClient64.dll"
    os.utime(nvda_dll, (base_t + 30.0, base_t + 30.0))
    stale3, newest3 = check_build_staleness(tmp_path)
    assert (stale3, newest3) == (True, "assets/bin/nvdaControllerClient64.dll")

    # Arquivos em mcp/tests ou __pycache__ não devem marcar build como defasado
    os.utime(exe_file, (base_t + 40.0, base_t + 40.0))
    ignored_test = tmp_path / "mcp" / "tests" / "test_ignored.py"
    ignored_test.parent.mkdir(parents=True, exist_ok=True)
    ignored_test.write_text("x", encoding="utf-8")
    os.utime(ignored_test, (base_t + 50.0, base_t + 50.0))
    stale_ign, _ = check_build_staleness(tmp_path)
    assert stale_ign is False


def test_bug_097_align_text_to_words_bounded_monotonic_and_legacy_compat() -> None:
    svc = WhisperAlignmentService()

    # 1. Fala curta/rápida com 10 palavras em 600ms não pode extrapolar start_ms + total_duration_ms
    words = svc.align_text_to_words(
        "ln-short",
        "um dois tres quatro cinco seis sete oito nove dez",
        start_ms=100,
        total_duration_ms=600,
    )
    assert len(words) == 10
    assert words[0].start_ms == 100
    assert words[-1].end_ms == 700
    for idx, tok in enumerate(words):
        assert 100 <= tok.start_ms <= tok.end_ms <= 700
        if idx + 1 < len(words):
            assert tok.end_ms == words[idx + 1].start_ms

    # Caso extremo: mais palavras que milissegundos disponíveis permanece monotônico e limitado
    ultra_short = svc.align_text_to_words("ln-tiny", "a b c d e f", start_ms=50, total_duration_ms=3)
    assert len(ultra_short) == 6
    assert ultra_short[0].start_ms == 50
    assert ultra_short[-1].end_ms == 53
    for idx, tok in enumerate(ultra_short):
        assert 50 <= tok.start_ms <= tok.end_ms <= 53
        if idx + 1 < len(ultra_short):
            assert tok.end_ms == ultra_short[idx + 1].start_ms

    # 2. Assinatura legada (audio_path no 3º argumento) preservada
    legacy_words = svc.align_text_to_words("ln-leg", "Alpha Beta", Path("fake.wav"), 500, 800)
    assert len(legacy_words) == 2
    assert legacy_words[0].start_ms == 500
    assert legacy_words[-1].end_ms == 1300
    assert legacy_words[0].end_ms == legacy_words[1].start_ms

    # 3. total_duration_ms=None preserva heurística estimada
    est_words = svc.align_text_to_words("ln-est", "Ola mundo bonito", start_ms=200, total_duration_ms=None)
    assert len(est_words) == 3
    assert est_words[0].start_ms == 200
    assert est_words[-1].end_ms > 200
    for tok in est_words:
        assert tok.end_ms - tok.start_ms >= 120
