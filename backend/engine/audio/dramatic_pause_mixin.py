# Role: service
"""Mixin de serviço para pausa dramática entre falas e inspeção acústica do momento ativo."""

from typing import Any, Dict, List, Optional, Tuple
import numpy as np

from backend.engine.audio.waveform_splice_policy import apply_fade_edges_stereo
from backend.models.project import DialogueLine, ProjectModel, Scene


class DramaticPauseMixin:
    """Ajusta pausa/sobreposição explícita com micro-preview e resume camadas do cursor."""

    def _render_pause_transition_preview(
        self,
        project: ProjectModel,
        prev_ln: Optional[DialogueLine],
        primary_ln: DialogueLine,
    ) -> int:
        if prev_ln is not None:
            # Garante que sobreposições negativas maiores que 550ms não tenham seu início truncado.
            win_start_ms = max(0, min(primary_ln.start_ms, max(prev_ln.start_ms, prev_ln.end_ms - 550)))
            win_end_ms = max(win_start_ms + 400, min(primary_ln.end_ms, primary_ln.start_ms + 700))
        else:
            win_start_ms = 0
            win_end_ms = max(400, min(primary_ln.end_ms, primary_ln.start_ms + 700))

        total_win_ms = max(300, min(4500, win_end_ms - win_start_ms))
        n_samp = max(64, int(self.sr * (total_win_ms / 1000.0)))
        preview_v = np.zeros((n_samp, 2), dtype=np.float32)

        for cand_ln in ([prev_ln, primary_ln] if prev_ln is not None else [primary_ln]):
            if cand_ln is None:
                continue
            v_buf = self.precompose_line_monitoring_buffer(project, cand_ln)
            if v_buf.shape[0] == 0:
                c_dur = max(200, cand_ln.end_ms - cand_ln.start_ms)
                c_n = max(64, int(self.sr * (c_dur / 1000.0)))
                t = np.linspace(0, c_n / float(self.sr), c_n, endpoint=False, dtype=np.float32)
                freq = 190.0 if cand_ln == prev_ln else 240.0
                sig = (0.20 * np.sin(2 * np.pi * freq * t)).astype(np.float32)
                v_buf = np.column_stack([sig, sig])
            c_s_ms = cand_ln.start_ms
            c_e_ms = c_s_ms + int((v_buf.shape[0] / float(self.sr)) * 1000.0)
            ov_s_ms = max(win_start_ms, c_s_ms)
            ov_e_ms = min(win_end_ms, c_e_ms)
            if ov_e_ms > ov_s_ms:
                dst_s = max(0, min(n_samp, int(self.sr * ((ov_s_ms - win_start_ms) / 1000.0))))
                dst_e = max(dst_s, min(n_samp, int(self.sr * ((ov_e_ms - win_start_ms) / 1000.0))))
                src_s = max(0, min(v_buf.shape[0], int(self.sr * ((ov_s_ms - c_s_ms) / 1000.0))))
                n_copy = min(dst_e - dst_s, v_buf.shape[0] - src_s)
                if n_copy > 0:
                    seg = apply_fade_edges_stereo(v_buf[src_s : src_s + n_copy], fade_ms=6.0, sr=self.sr)
                    preview_v[dst_s : dst_s + n_copy] += seg

        bg_slice = self._render_bg_slice_for_window(project, win_start_ms, preview_v)
        preview_mix = np.clip(preview_v + bg_slice, -0.98, 0.98).astype(np.float32)
        self._play_buffer_nonblocking(preview_mix, abs_start_ms=None, loop=False)
        return int(preview_mix.shape[0])

    def adjust_line_dramatic_pause(
        self,
        project: ProjectModel,
        line_id: Optional[str] = None,
        delta_ms: Optional[int] = None,
        abs_gap_ms: Optional[int] = None,
        line_ids: Optional[List[str]] = None,
        auto_preview: bool = True,
    ) -> Dict[str, Any]:
        """Ajusta a pausa dramática ou sobreposição negativa antes da fala com ripple e preview."""
        self._sync_line_durations_and_prevent_overlap(project)
        flat_lines: List[Tuple[Scene, DialogueLine]] = [
            (sc, ln) for act in project.acts for sc in act.scenes for ln in sc.lines
        ]
        if not flat_lines:
            return {"ok": False, "spoken": "Nenhuma fala no roteiro."}

        target_ids: List[str] = []
        if line_ids:
            valid_set = {ln.id for _, ln in flat_lines}
            target_ids = [lid for lid in line_ids if lid in valid_set]
        if not target_ids:
            target_ids = [line_id or project.selected_line_id or flat_lines[0][1].id]

        hit_limit: Optional[str] = None
        limit_spoken = ""
        first_target_idx: Optional[int] = None
        applied_gap_ms = 0
        applied_shift_ms = 0

        for tid in target_ids:
            idx = next((i for i, (_, ln) in enumerate(flat_lines) if ln.id == tid), None)
            if idx is None:
                continue
            if first_target_idx is None:
                first_target_idx = idx
            _, ln = flat_lines[idx]
            prev_ln = flat_lines[idx - 1][1] if idx > 0 else None

            if prev_ln is None:
                cur_gap_ms, min_gap_ms, max_gap_ms = int(ln.start_ms), 0, 30000
            else:
                cur_gap_ms = int(ln.start_ms - prev_ln.end_ms)
                min_gap_ms = -max(100, prev_ln.end_ms - prev_ln.start_ms)
                max_gap_ms = 30000

            desired_gap_ms = int(abs_gap_ms) if abs_gap_ms is not None else cur_gap_ms + int(delta_ms or 0)
            if desired_gap_ms <= min_gap_ms:
                desired_gap_ms = min_gap_ms
                hit_limit = "MIN"
                limit_spoken = (
                    "Início da história atingido (0.0s)."
                    if prev_ln is None
                    else f"Limite máximo de sobreposição atingido ({desired_gap_ms / 1000.0:+.2f}s no início da fala anterior)."
                )
            elif desired_gap_ms >= max_gap_ms:
                desired_gap_ms = max_gap_ms
                hit_limit = "MAX"
                limit_spoken = f"Pausa máxima atingida ({desired_gap_ms / 1000.0:+.1f}s)."

            actual_shift_ms = desired_gap_ms - cur_gap_ms
            ln.timing_explicitly_set = True
            ln.custom_gap_ms = desired_gap_ms
            if actual_shift_ms != 0:
                self._shift_line_and_following_by_ms(project, ln.id, actual_shift_ms)
            applied_gap_ms = desired_gap_ms
            applied_shift_ms = actual_shift_ms

        resolved_first_idx = first_target_idx if first_target_idx is not None else 0
        _, primary_ln = flat_lines[resolved_first_idx]
        prev_ln = flat_lines[resolved_first_idx - 1][1] if resolved_first_idx > 0 else None
        if project.selected_line_id == primary_ln.id:
            project.cursor_ms = primary_ln.start_ms
        self.invalidate_mix_cache()

        preview_samples = self._render_pause_transition_preview(project, prev_ln, primary_ln) if auto_preview else 0
        gap_sec = applied_gap_ms / 1000.0
        desc = (
            f"Sobreposição (interrupção): {gap_sec:+.2f}s ({abs(applied_gap_ms)}ms sobre a fala anterior)"
            if applied_gap_ms < 0
            else f"Pausa antes da fala: {gap_sec:.2f}s ({applied_gap_ms}ms)"
        )
        return {
            "ok": True, "line_id": primary_ln.id, "line_ids": target_ids,
            "gap_ms": applied_gap_ms, "shift_ms": applied_shift_ms,
            "start_ms": primary_ln.start_ms, "end_ms": primary_ln.end_ms,
            "hit_limit": hit_limit, "limit_spoken": limit_spoken, "preview_samples": preview_samples,
            "spoken": limit_spoken if hit_limit else f"{desc} em {primary_ln.speaker}.",
        }

    def inspect_active_moment(self, project: ProjectModel, cursor_ms: Optional[int] = None) -> Dict[str, Any]:
        """Tecla 'I': resume todas as vozes e eventos sonoros ativos no instante do cursor."""
        t_ms = project.cursor_ms if cursor_ms is None else cursor_ms
        active_items: List[str] = []
        current_scene_title = "Início"
        active_word_text = ""

        for act in project.acts:
            for scene in act.scenes:
                for line in scene.lines:
                    if line.start_ms <= t_ms <= line.end_ms:
                        current_scene_title = scene.title
                        for w in line.words:
                            if w.start_ms <= t_ms <= w.end_ms:
                                active_word_text = w.text
                                break
                        preset_desc = self.painter.PRESET_DESCRIPTIONS.get(line.spatial_preset, "Centro")
                        active_tracks = [t for t in line.voice_tracks if t.enabled] if getattr(line, "voice_tracks", None) else []
                        if len(active_tracks) > 1:
                            track_labels = ", ".join(t.label or getattr(t, "name", "") or t.id for t in active_tracks)
                            active_items.append(
                                f"Voz de {line.speaker} [{len(active_tracks)} camadas ativas: {track_labels}] "
                                f"({preset_desc}, {line.gain_db:+.1f} dB) falando '{active_word_text or line.text[:25]}'"
                            )
                        else:
                            active_items.append(
                                f"Voz de {line.speaker} ({preset_desc}, {line.gain_db:+.1f} dB) "
                                f"falando '{active_word_text or line.text[:25]}'"
                            )
                for evt in scene.scene_events:
                    ev_start, ev_end = self.resolve_event_timeline_window(project, evt)
                    if ev_start <= t_ms <= ev_end and not evt.muted:
                        active_items.append(f"{evt.layer.value}: {evt.name} ({evt.gain_db:+.1f} dB, sincronizado em {ev_start}ms)")

        if not active_items:
            spoken = f"Inspeção em {t_ms / 1000.0:.1f} segundos: Silêncio neste instante."
        else:
            spoken = f"Inspeção em {t_ms / 1000.0:.1f}s ({current_scene_title}): " + "; ".join(active_items) + "."
        return {
            "cursor_ms": t_ms, "scene_title": current_scene_title, "active_word": active_word_text,
            "active_elements": active_items, "spoken": spoken,
        }
