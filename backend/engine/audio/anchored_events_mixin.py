# Role: service
"""Mixin de serviço para ancoragem e atualização in-place de eventos sonoros."""

from __future__ import annotations

from typing import Any, Dict, Optional
import uuid

from backend.engine.audio.event_anchor_policy import (
    apply_event_gain_and_pan_updates,
    apply_event_metadata_updates,
    build_event_update_response,
    compute_preroll_push_ms,
    find_anchored_event_in_project,
    format_event_layer_name,
    normalize_entry_mode,
)
from backend.models.project import AnchoredEvent, DialogueLine, ProjectModel, SpatialPreset, StemLayer, WordToken


class AnchoredEventsMixin:
    """Ancora efeitos/fundos em palavras da timeline e aplica edições in-place com Ripple."""

    def anchor_sfx_to_word(
        self,
        project: ProjectModel,
        sfx_item: Dict[str, Any],
        word_id: Optional[str] = None,
        layer: StemLayer = StemLayer.SFX,
        spatial_preset: SpatialPreset = SpatialPreset.CENTER_CLOSE,
        gain_db: float = -2.0,
        offset_ms: int = 0,
        entry_mode: str = "RIPPLE",
        loop_scene: Optional[bool] = None,
    ) -> AnchoredEvent:
        target_word_id = word_id or project.selected_word_id
        scene, line, word = self.find_word_by_id(project, target_word_id)
        if line is None and project.selected_line_id:
            scene_ln, line_ln = self.find_line_by_id(project, project.selected_line_id)
            if line_ln is not None:
                scene, line = scene_ln, line_ln
                if word is None and line.words:
                    word = line.words[0]
        target_scene = scene or (project.acts[0].scenes[0] if project.acts and project.acts[0].scenes else None)
        if line is None and target_scene and target_scene.lines:
            line = target_scene.lines[0]
            if word is None and line.words:
                word = line.words[0]

        norm_mode = normalize_entry_mode(entry_mode)
        eff_offset_ms = int(offset_ms or 0)
        eff_loop_scene = bool(loop_scene) if loop_scene is not None else (layer in (StemLayer.AMBIENCE, StemLayer.MUSIC))

        push_ms = 0
        if eff_offset_ms < 0 and line is not None:
            ref_ms = word.start_ms if word is not None else line.start_ms
            push_ms = compute_preroll_push_ms(eff_offset_ms, norm_mode, ref_ms)
            if push_ms > 0:
                self._shift_line_and_following_by_ms(project, line.id, push_ms)
                self._adjust_explicit_custom_gap_on_ripple(project, line, push_ms)
                if project.selected_line_id == line.id:
                    project.cursor_ms = word.start_ms if word is not None else line.start_ms

        evt_name = format_event_layer_name(str(sfx_item.get("name", "Efeito Sonoro")), layer)
        is_bg_layer = layer in (StemLayer.AMBIENCE, StemLayer.MUSIC)
        new_evt = AnchoredEvent(
            id=f"evt-{uuid.uuid4().hex[:6]}",
            name=evt_name,
            layer=layer,
            asset_path=sfx_item.get("file_path", ""),
            anchor_word_id=word.id if word else None,
            scene_id=target_scene.id if target_scene else "scene-1",
            offset_ms=eff_offset_ms,
            sync_point_ms=0 if (is_bg_layer or eff_offset_ms != 0) else int(sfx_item.get("sync_point_ms", 0)),
            duration_ms=int(sfx_item.get("duration_ms", 1500)),
            gain_db=gain_db,
            spatial_preset=spatial_preset,
            loop_scene=eff_loop_scene,
            fade_in_ms=400 if is_bg_layer else 20,
            fade_out_ms=800 if is_bg_layer else 80,
            entry_mode=norm_mode,
            pushed_ripple_ms=push_ms,
        )
        if target_scene is not None:
            target_scene.scene_events.append(new_evt)
        if layer in (StemLayer.MUSIC, StemLayer.AMBIENCE) and layer in project.stems:
            project.stems[layer].ducking.enabled = True
        self.invalidate_mix_cache()
        return new_evt

    def update_anchored_event(
        self,
        project: ProjectModel,
        event_id: str,
        gain_db: Optional[float] = None,
        delta_gain_db: Optional[float] = None,
        pan: Optional[float] = None,
        delta_pan: Optional[float] = None,
        pan_end: Optional[float] = None,
        delta_pan_end: Optional[float] = None,
        offset_ms: Optional[int] = None,
        delta_offset_ms: Optional[int] = None,
        entry_mode: Optional[str] = None,
        layer: Optional[StemLayer] = None,
        spatial_preset: Optional[SpatialPreset] = None,
        loop_scene: Optional[bool] = None,
        fade_in_ms: Optional[int] = None,
        fade_out_ms: Optional[int] = None,
        muted: Optional[bool] = None,
        end_anchor_word_id: Optional[str] = None,
        clear_end_anchor: bool = False,
        auto_preview: bool = False,
    ) -> Dict[str, Any]:
        """Atualiza in-place um AnchoredEvent recalculando Ripple e disparando audition opcional."""
        target_scene, target_evt = find_anchored_event_in_project(project, event_id)
        if not target_evt or not target_scene:
            return {"ok": False, "spoken": "Efeito sonoro ancorado não encontrado."}

        anchor_line: Optional[DialogueLine] = None
        anchor_word: Optional[WordToken] = None
        if target_evt.anchor_word_id:
            _, anchor_line, anchor_word = self.find_word_by_id(project, target_evt.anchor_word_id)
        if anchor_line is None and target_scene.lines:
            anchor_line = target_scene.lines[0]
            anchor_word = anchor_line.words[0] if anchor_line.words else None

        is_volume_change = (gain_db is not None) or (delta_gain_db is not None)
        hit_limit, limit_spoken = apply_event_gain_and_pan_updates(
            target_evt, self.MIN_GAIN_DB, self.MAX_GAIN_DB,
            gain_db, delta_gain_db, pan, delta_pan, pan_end, delta_pan_end,
        )
        apply_event_metadata_updates(project, target_evt, spatial_preset, layer, loop_scene, fade_in_ms, fade_out_ms, muted)

        if clear_end_anchor:
            target_evt.end_anchor_word_id = None
            target_evt.end_line_id = None
        elif end_anchor_word_id is not None:
            target_evt.end_anchor_word_id = end_anchor_word_id
            _, eline, _ = self.find_word_by_id(project, end_anchor_word_id)
            if not eline:
                _, eline = self.find_line_by_id(project, end_anchor_word_id)
            if eline:
                target_evt.end_line_id = eline.id

        old_pushed = int(getattr(target_evt, "pushed_ripple_ms", 0) or 0)
        new_offset_ms = int(getattr(target_evt, "offset_ms", 0) or 0)
        if offset_ms is not None:
            new_offset_ms = int(offset_ms)
        elif delta_offset_ms is not None:
            new_offset_ms = new_offset_ms + int(delta_offset_ms)

        new_mode = str(getattr(target_evt, "entry_mode", "RIPPLE") or "RIPPLE").strip().upper()
        if entry_mode is not None:
            new_mode = normalize_entry_mode(entry_mode)

        if (offset_ms is not None or delta_offset_ms is not None or entry_mode is not None) and anchor_line is not None:
            if old_pushed > 0:
                self._shift_line_and_following_by_ms(project, anchor_line.id, -old_pushed)
            ref_ms = anchor_word.start_ms if anchor_word is not None else anchor_line.start_ms
            new_push = compute_preroll_push_ms(new_offset_ms, new_mode, ref_ms)
            if new_push > 0:
                self._shift_line_and_following_by_ms(project, anchor_line.id, new_push)
            net_push_delta = new_push - old_pushed
            if net_push_delta != 0:
                self._adjust_explicit_custom_gap_on_ripple(project, anchor_line, net_push_delta)
            if project.selected_line_id == anchor_line.id:
                project.cursor_ms = anchor_word.start_ms if anchor_word is not None else anchor_line.start_ms
            target_evt.pushed_ripple_ms = new_push

        target_evt.offset_ms = new_offset_ms
        target_evt.entry_mode = new_mode
        if new_offset_ms != 0 or target_evt.layer in (StemLayer.AMBIENCE, StemLayer.MUSIC):
            target_evt.sync_point_ms = 0

        self.invalidate_mix_cache()
        if auto_preview and not target_evt.muted and target_evt.asset_path:
            cand = {
                "name": target_evt.name,
                "file_path": target_evt.asset_path,
                "sync_point_ms": target_evt.sync_point_ms,
                "duration_ms": target_evt.duration_ms,
            }
            self.render_audition_in_place(
                project=project, candidate_sfx=cand,
                word_id=target_evt.anchor_word_id or (anchor_word.id if anchor_word else None),
                offset_ms=target_evt.offset_ms, layer=target_evt.layer,
                spatial_preset=target_evt.spatial_preset, gain_db=target_evt.gain_db,
                pan=target_evt.pan, pan_end=getattr(target_evt, "pan_end", None),
                loop_scene=target_evt.loop_scene, fx_chain=target_evt.fx_chain, event=target_evt,
            )

        return build_event_update_response(
            target_evt, target_scene, anchor_line, anchor_word, is_volume_change, hit_limit, limit_spoken
        )
