# Role: controller
"""Ponto de Entrada Principal do Echosphere Studio (100% Python / wxPython Nativo e Executável Único)."""

from __future__ import annotations

import argparse
import io
import logging
import multiprocessing
import socket
import sys
import threading
from typing import Optional

_LOGGER = logging.getLogger(__name__)


class _NullStream(io.TextIOBase):
    """Stream seguro quando compilado com PyInstaller `--noconsole` (`sys.stdout`/`sys.stderr` None)."""

    def write(self, s: str) -> int:
        return len(s) if s else 0

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return False


def _init_standard_streams() -> None:
    if sys.platform == "win32":
        try:
            import ctypes
            import msvcrt
            kernel32 = ctypes.windll.kernel32
            if sys.stdout is None:
                h_out = kernel32.GetStdHandle(-11)
                ftype_out = kernel32.GetFileType(h_out) if h_out and h_out != -1 else 0
                if ftype_out in (1, 2, 3):
                    fd_out = msvcrt.open_osfhandle(h_out, 0)
                    sys.stdout = io.TextIOWrapper(io.FileIO(fd_out, mode="w", closefd=False), encoding="utf-8", errors="replace")
                elif kernel32.AttachConsole(-1):
                    sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace")
                    sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace")

            if sys.stderr is None:
                h_err = kernel32.GetStdHandle(-12)
                ftype_err = kernel32.GetFileType(h_err) if h_err and h_err != -1 else 0
                if ftype_err in (1, 2, 3):
                    fd_err = msvcrt.open_osfhandle(h_err, 0)
                    sys.stderr = io.TextIOWrapper(io.FileIO(fd_err, mode="w", closefd=False), encoding="utf-8", errors="replace")
        except Exception as exc:
            _LOGGER.debug("Falha ao inicializar streams padrão Win32: %s", exc)

    if sys.stdout is None:
        sys.stdout = _NullStream()
    if sys.stderr is None:
        sys.stderr = _NullStream()


_init_standard_streams()

from backend.version import APP_NAME, APP_VERSION, get_version_info


def build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} v{APP_VERSION} — Interface Nativa wxPython")
    parser.add_argument("--version", "-v", action="store_true", help="Exibe a versão do Echosphere Studio e encerra")
    parser.add_argument("--debug", action="store_true", help="Ativa a Caixa-Preta (Agent Flight Recorder) em modo debug")
    parser.add_argument("--no-api", action="store_true", help="Não inicia o servidor HTTP FastAPI em background")
    parser.add_argument("--port", type=int, default=8765, help="Porta local para a API embutida (padrão: 8765)")
    return parser


if __name__ == "__main__":
    multiprocessing.freeze_support()
    _early_args = build_cli_parser().parse_args()
    if _early_args.version:
        _vinfo = get_version_info()
        try:
            sys.stdout.write(f"{_vinfo['app_name']} {_vinfo['version']}\n")
            sys.stdout.flush()
        except Exception as exc:
            _LOGGER.debug("Falha ao imprimir versão em stdout: %s", exc)
        sys.exit(0)

import uvicorn
import wx

import backend.main as bm
from ui_wx.controller import StudioController
from ui_wx.main_frame import EchosphereMainFrame, MODIFIER_KEYCODES, keycode_to_name


def _is_port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.25)
        return s.connect_ex((host, port)) == 0


def start_embedded_api_server(host: str = "127.0.0.1", port: int = 8765) -> Optional[threading.Thread]:
    """Inicia o servidor FastAPI em background caso a porta 8765 esteja livre."""
    if _is_port_in_use(host, port):
        return None

    def _run() -> None:
        config = uvicorn.Config(
            bm.app,
            host=host,
            port=port,
            loop="asyncio",
            http="h11",
            lifespan="on",
            log_level="warning",
            access_log=False,
            log_config=None,
        )
        server = uvicorn.Server(config)
        server.run()

    t = threading.Thread(target=_run, name="EchosphereEmbeddedAPI", daemon=True)
    t.start()
    return t


class EchosphereWxApp(wx.App):
    """Aplicação wxPython do Echosphere Studio."""

    def __init__(self, debug_mode: bool = False) -> None:
        self.debug_mode = debug_mode
        self.controller: Optional[StudioController] = None
        self.main_frame: Optional[EchosphereMainFrame] = None
        super().__init__(redirect=False)

    def OnInit(self) -> bool:
        self.SetAppName("EchosphereStudio")
        self.controller = StudioController()
        self.main_frame = EchosphereMainFrame(
            parent=None,
            controller=self.controller,
            debug_mode=self.debug_mode,
        )
        self.SetTopWindow(self.main_frame)
        self.main_frame.Show(True)
        self.main_frame.Raise()
        return True

    def FilterEvent(self, event: wx.Event) -> int:
        if (
            self.controller is not None
            and event.GetEventType() == wx.wxEVT_CHAR_HOOK
            and isinstance(event, wx.KeyEvent)
        ):
            code = event.GetKeyCode()
            if code not in MODIFIER_KEYCODES and not event.IsAutoRepeat():
                win = wx.Window.FindFocus() or event.GetEventObject()
                in_dialog = False
                while isinstance(win, wx.Window):
                    if isinstance(win, wx.Dialog):
                        in_dialog = True
                        break
                    win = win.GetParent()
                if in_dialog:
                    key_name = keycode_to_name(code)
                    if key_name:
                        self.controller.record_key_press(
                            key_name=key_name,
                            code=key_name,
                            ctrl=event.ControlDown(),
                            alt=event.AltDown(),
                            shift=event.ShiftDown(),
                            is_repeat=False,
                        )
        return self.Event_Skip


def main(argv: Optional[list[str]] = None) -> int:
    args = build_cli_parser().parse_args(argv)

    if args.version:
        vinfo = get_version_info()
        msg = f"{vinfo['app_name']} {vinfo['version']}"
        try:
            sys.stdout.write(msg + "\n")
            sys.stdout.flush()
        except Exception as exc:
            _LOGGER.debug("Falha ao exibir versão no CLI: %s", exc)
        return 0

    if not args.no_api:
        start_embedded_api_server(host="127.0.0.1", port=args.port)

    app = EchosphereWxApp(debug_mode=args.debug)
    app.MainLoop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
