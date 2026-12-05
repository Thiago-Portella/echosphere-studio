# Role: controller
"""Busca no roteiro e controle de transporte de áudio (Play, Pause e Cursor)."""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional

import backend.main as bm

_LOGGER = logging.getLogger(__name__)


def get_all_scenes(controller: Any) -> List[Any]:
    scenes: List[Any] = []
    for act in controller.project.acts:
        scenes.extend(act.scenes)
    return scenes


def get_flat_lines(controller: Any) -> List[Dict[str, Any]]:
    flat: List[Dict[str, Any]] = []
    for s_idx, sc in enumerate(controller.get_all_scenes()):
        for l_idx, ln in enumerate(sc.lines):
            flat.append({"s_idx": s_idx, "l_idx": l_idx, "scene": sc, "line": ln})
    return flat


def find_line_info(controller: Any, line_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    target_id = line_id if line_id is not None else controller.project.selected_line_id
    flat = controller.get_flat_lines()
    for item in flat:
        if item["line"].id == target_id:
            return item
    if line_id is not None:
        return None
    return flat[0] if flat else None


def find_selected_word_text(controller: Any) -> str:
    for act in controller.project.acts:
        for sc in act.scenes:
            for ln in sc.lines:
                for w in ln.words:
                    if w.id == controller.project.selected_word_id:
                        return w.text
    return "palavra atual"


def locate_word_at(controller: Any, abs_ms: float) -> Optional[Dict[str, Any]]:
    for act in controller.project.acts:
        for sc in act.scenes:
            for ln in sc.lines:
                if ln.start_ms <= abs_ms <= ln.end_ms and ln.words:
                    active_words = [w for w in ln.words if not getattr(w, "deleted", False)]
                    if not active_words:
                        continue
                    best = active_words[0]
                    for w in active_words:
                        if w.start_ms <= abs_ms:
                            best = w
                    return {"scene": sc, "line": ln, "word": best}
    return None


def is_currently_playing(controller: Any) -> bool:
    """Verifica se a reprodução ainda está realmente ativa no motor de áudio/timer."""
    if not controller.project.is_playing:
        return False
    ps = controller._play_start_info
    if ps and not ps.get("loop"):
        elapsed = max(0.0, (time.perf_counter() - ps["started_at"]) * 1000.0)
        span = max(50.0, float(ps["end_ms"] - ps["start_ms"]))
        if elapsed >= span:
            controller.project.is_playing = False
            controller._play_start_info = None
            controller.playhead_ms = None
            return False
    return True


def estimate_playhead_ms(controller: Any) -> Optional[int]:
    ps = controller._play_start_info
    if not ps:
        return None
    elapsed = max(0.0, (time.perf_counter() - ps["started_at"]) * 1000.0)
    span = max(1.0, float(ps["end_ms"] - ps["start_ms"]))
    if ps.get("loop"):
        return int(round(ps["start_ms"] + (elapsed % span)))
    return int(round(min(float(ps["end_ms"]), ps["start_ms"] + elapsed)))


def start_playback(
    controller: Any,
    cursor_ms: Optional[int] = None,
    duration_ms: Optional[int] = None,
    mode: str = "LINE_ONLY",
    line_id: Optional[str] = None,
    word_id: Optional[str] = None,
    loop: bool = False,
) -> Dict[str, Any]:
    controller.silence_announcer()
    start_ms = controller.project.cursor_ms if cursor_ms is None else int(cursor_ms)
    target_line_id = line_id or controller.project.selected_line_id
    target_word_id = word_id or controller.project.selected_word_id

    t0 = time.perf_counter()
    res = bm.transport_play(
        bm.TransportPlayRequest(
            cursor_ms=start_ms,
            duration_ms=duration_ms,
            mode=mode,
            line_id=target_line_id,
            word_id=target_word_id,
            loop=loop,
        )
    )
    dt_ms = (time.perf_counter() - t0) * 1000.0
    if hasattr(controller.state.telemetry, "record_perf_sample"):
        op_name = "PLAY_CONTINUOUS" if str(mode).upper() == "CONTINUOUS" else "PLAY_LINE"
        controller.state.telemetry.record_perf_sample(op_name, dt_ms, max_tick_ms=dt_ms)
    if res.get("no_audio_generated") or not res.get("is_playing", True):
        bm.transport_stop()
        controller._play_start_info = None
        controller.playhead_ms = None
        controller.project.is_playing = False
        controller.announce(
            res.get("unvoiced_spoken")
            or res.get("spoken")
            or "Fala ainda sem áudio gerado. Pressione G para sintetizar a voz."
        )
        controller._notify_state_change()
        return res
    played_dur = int(res.get("played_duration_ms") or duration_ms or 3000)
    real_start = int(res.get("cursor_ms", start_ms))
    controller._play_start_info = {
        "start_ms": real_start,
        "end_ms": real_start + max(50, played_dur),
        "started_at": time.perf_counter(),
        "loop": bool(loop),
    }
    controller.playhead_ms = real_start
    controller._notify_state_change()
    return res


def pause_playback(controller: Any) -> Dict[str, Any]:
    est = controller.estimate_playhead_ms()
    controller._play_start_info = None
    controller.playhead_ms = None
    res = bm.transport_stop()
    pos = int(
        res.get("cursor_ms")
        if isinstance(res.get("cursor_ms"), (int, float))
        else (est or controller.project.cursor_ms)
    )
    loc = controller.locate_word_at(pos)
    if loc and loc.get("word"):
        controller.project.cursor_ms = pos
        controller.project.selected_scene_id = loc["scene"].id
        controller.project.selected_line_id = loc["line"].id
        controller.project.selected_word_id = loc["word"].id
    word_part = f', palavra "{loc["word"].text}"' if loc and loc.get("word") else ""
    controller.announce(f"Pausado em {pos / 1000.0:.1f}s{word_part}.")
    controller._notify_state_change()
    return res


def select_word_cursor(controller: Any, word_id: str, cursor_ms: int, line_id: str, scene_id: str) -> None:
    if not line_id or not scene_id:
        return
    get_scenes = getattr(controller, "get_all_scenes", None)
    scenes = None
    if callable(get_scenes):
        scenes = get_scenes()
    else:
        proj = getattr(controller, "project", None)
        acts = getattr(proj, "acts", None) if proj is not None else None
        if acts is not None:
            scenes = [sc for act in acts for sc in getattr(act, "scenes", ())]
    if scenes is not None:
        target_scene = next((sc for sc in scenes if sc.id == scene_id), None)
        if target_scene is None or not any(ln.id == line_id for ln in target_scene.lines):
            return
    same_line = controller.project.selected_line_id == line_id and controller.project.selected_scene_id == scene_id
    was_playing = bool(controller.project.is_playing or controller._play_start_info)
    if was_playing:
        bm.transport_stop()
    controller._play_start_info = None
    controller.playhead_ms = None
    controller.project.is_playing = False
    controller.project.selected_word_id = word_id
    controller.project.cursor_ms = int(cursor_ms)
    controller.project.selected_line_id = line_id
    controller.project.selected_scene_id = scene_id
    controller._sync_speaker_context()
    if same_line and not was_playing and controller.on_cursor_only_change is not None:
        try:
            controller.on_cursor_only_change()
            return
        except Exception as exc:
            _LOGGER.debug("Erro ao atualizar apenas cursor na UI: %s", exc)
    controller._notify_state_change()
