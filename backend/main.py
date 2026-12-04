# Role: controller
from __future__ import annotations

import base64, copy, io, json, os, sys, threading, uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
import soundfile as sf
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from backend.engine.audio_engine import AudioEngine
from backend.engine.export_service import ExportService
from backend.engine.fx_chain_presets_catalog import FACTORY_FX_CHAIN_PRESETS
from backend.engine.spatial_stack_policy import (
    ACOUSTIC_PAINTER_PLUGIN_ID, extract_stacked_spatial_presets,
    has_stacked_acoustic_painter, resolve_effective_spatial_preset,
    stack_spatial_preset_on_chain,
)
from backend.models.project import (
    AnchoredEvent, DialogueLine, PluginInstance, ProjectModel, Scene,
    SpatialPreset, StemBusConfig, StemLayer, VoiceCastMember, VoiceTrack,
)
from backend.routes import AppState, get_app_state, set_app_state
from backend.routes.schemas_elevenlabs_vst import (
    AddPluginRequest, ElevenLabsAppendLayerRequest, ElevenLabsCastUpdateRequest,
    ElevenLabsCommunityAddRequest, ElevenLabsCommunityPreviewRequest, ElevenLabsConfigRequest,
    ElevenLabsGenerateLineRequest, ElevenLabsRegenerateSegmentRequest, ElevenLabsVoiceDeleteRequest,
    ElevenLabsVoiceDesignGenerateRequest, ElevenLabsVoiceDesignPreviewRequest,
    ElevenLabsVoiceDesignSaveRequest, ElevenLabsVoiceFavoriteToggleRequest,
    ElevenLabsVoicePreviewRequest, ElevenLabsVoiceProfileUpdateRequest, PluginParamUpdateRequest,
    VstBypassRequest, VstClearChainRequest, VstPresetApplyRequest, VstPresetDeleteRequest,
    VstPresetSaveRequest, VstProbeCompressionRequest, VstProbeEqSoloRequest, VstRemovePluginRequest,
    VstReorderPluginRequest, VstResetParamRequest,
)
from backend.routes.schemas_project_audio import (
    AutoSaveConfigRequest, AutoSaveStateSyncRequest, BackupRestoreRequest, BugFlagRequest,
    EarconRequest, ExportProjectRequest, ProjectCreateRequest, ProjectOpenRequest,
    ProjectSaveRequest, PublicationMetadataRequest, SimulationApiRequest, SimulationStepItem,
    SplitMonitoringRequest, StemUpdateRequest, TelemetryToggleRequest, TransportPlayRequest,
)
from backend.routes.schemas_script_tracks import (
    AnalyzeMarkersRequest, BatchCleanupRequest, CommandRequest, LineChorusAlignRequest,
    LineHygieneRequest, LineTextUpdateRequest, LineTrackDeleteRequest, LineTrackGainRequest,
    LineTrackModeRequest, LineTrackPanRequest, LineTrackPreviewRequest, LineTrackPrimaryRequest,
    LineTrackToggleRequest, SceneCreateRequest, SceneDeleteRequest, SceneMergeRequest,
    SceneReorderRequest, SceneSplitRequest, SceneUpdateRequest, ScriptAdjustTimingRequest,
    ScriptAdjustVolumeRequest, ScriptDeleteLinesRequest, ScriptImportAudioRequest,
    ScriptImportRequest, ScriptInsertLinesRequest, ScriptPasteRequest, ScriptRecordStartRequest,
    ScriptRecordStopRequest, ScriptSelectionRequest,
)
from backend.routes.schemas_sfx import (
    AnchorSfxRequest, AutomationKeyframeRequest, SfxCopyRequest, SfxEventUpdateRequest,
    SfxGenerateRequest, SfxPasteRequest, SfxPreviewRequest, SfxRemoveRequest, SpatialUpdateRequest,
)
from backend.services.agent_telemetry import AgentTelemetryService, DiagnosticInspectionDaemon
from backend.services.command_parser import NaturalCommandParser
from backend.services.demo_generator import DemoAssetGenerator
from backend.services.elevenlabs_service import ElevenLabsDialogueService
from backend.services.project_service import ProjectStorageService
from backend.services.script_timeline_policy import (
    READONLY_CMD_ACTIONS as _READONLY_CMD_ACTIONS,
    classify_natural_command as _classify_natural_command,
    clear_dangling_event_refs as _clear_dangling_event_refs,
    compute_safe_ripple_reclaim_ms as _compute_safe_ripple_reclaim_ms,
    normalize_command_for_undo as _normalize_command_for_undo,
    relocate_or_prune_events_for_deleted_line as _relocate_or_prune_events_for_deleted_line,
    shift_line_timing as _shift_line_timing,
)
from backend.services.sfx_clipboard_service import (
    import_external_sfx_to_workspace, paste_from_clipboard_payload, serialize_sfx_clipboard,
)
from backend.services.sfx_librarian import SfxLibrarianService
from backend.services.speaker_detection import collect_known_speakers, normalize_speaker_key
from backend.services.undo_coalesce_policy import build_undo_coalesce_key
from backend.services.whisper_service import WhisperAlignmentService
from backend.version import APP_VERSION, get_version_info, resolve_base_dir

BASE_DIR = resolve_base_dir()
app = FastAPI(
    title="Echosphere Studio — Motor de Áudio e Porta de Observabilidade para Agentes IA",
    version=APP_VERSION,
)
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"],
)
state = set_app_state(AppState(BASE_DIR))

from backend.routes.scene_ops_service import (
    find_act_for_scene as _find_act_for_scene,
    recalculate_all_scene_timings as _recalculate_all_scene_timings,
)
from backend.routes.script_lines_service import (
    apply_cast_acoustic_inheritance as _apply_cast_acoustic_inheritance,
    compute_new_speakers as _compute_new_speakers,
    delete_lines_from_project,
    strip_audio_tags_str as _strip_audio_tags_str,
)
from backend.routes.sfx_operations_service import resolve_sfx_candidate as _resolve_sfx_candidate
from backend.routes.spatial_peaks_service import (
    _PEAKS_CACHE, _PEAKS_CACHE_LOCK, _PEAKS_CACHE_MAX,
    compute_line_peaks as _compute_line_peaks,
)
from backend.routes.track_pan_service import (
    apply_pan_to_line_track as _apply_pan_to_line_track,
    resolve_spread_width as _resolve_spread_width,
)
from backend.routes.volume_scope_service import (
    MAX_GAIN_DB, MIN_GAIN_DB,
    apply_gain_to_line_or_speaker as _apply_gain_to_line_or_speaker,
    clamp_gain_db as _clamp_gain_db,
    ensure_cast_member as _ensure_cast_member,
    line_speakers_upper as _line_speakers_upper,
)
from backend.routes.vst_chain_resolver import (
    audio_to_b64_wav as _audio_to_b64_wav,
    resolve_target_fx_chain as _resolve_target_fx_chain,
    sync_line_fx_chain_to_selected_lines as _sync_line_fx_chain_to_selected_lines,
    sync_voice_fx_chain_from_bus as _sync_voice_fx_chain_from_bus,
)
from backend.routes.vst_presets_service import (
    get_fx_presets_file as _get_fx_presets_file,
    load_all_fx_presets as _load_all_fx_presets,
    save_user_fx_presets as _save_user_fx_presets,
)
from backend.routes.project_audio_routes import (
    api_autosave_state_sync, api_create_new_project, api_get_autosave_status,
    api_get_version, api_play_earcon, api_save_project, api_update_autosave_config,
    configure_split_monitoring, get_audio_devices, router as project_audio_router,
)
from backend.routes.project_storage_routes import (
    api_consolidate_project_media, api_list_project_backups, api_list_projects,
    api_open_project, api_purge_orphan_takes, api_restore_project_backup,
    router as project_storage_router,
)
from backend.routes.project_undo_mixer_routes import (
    api_project_redo, api_project_undo, apply_spatial, get_line_peaks, get_project,
    inspect_moment, mix_health_summary, router as project_undo_mixer_router,
    update_stem_parameters,
)
from backend.routes.transport_sfx_routes import (
    anchor_sfx, audition_sfx_in_place, export_project_endpoint, preview_sfx_isolated,
    remove_anchored_sfx, router as transport_sfx_router, search_sfx,
    transport_play, transport_position, transport_stop,
)
from backend.routes.sfx_clipboard_gen_routes import (
    api_preview_automation_ramp, api_remove_automation_keyframe,
    api_upsert_automation_keyframe, copy_anchored_sfx_event, generate_sfx_endpoint,
    paste_sfx_at_cursor, router as sfx_clipboard_gen_router, update_anchored_sfx_event,
)
from backend.routes.script_timing_record_routes import (
    adjust_script_timing, cut_word, import_audio_to_script, preview_cut,
    router as script_timing_record_router, start_mic_recording, stop_mic_recording,
)
from backend.routes.script_editing_routes import (
    analyze_script_markers, api_batch_cleanup, api_delete_script_lines,
    insert_script_lines, paste_script, router as script_editing_router,
    set_script_selection, update_script_line,
)
from backend.routes.elevenlabs_voice_routes import (
    delete_elevenlabs_voice, generate_voice_design_previews, get_elevenlabs_status,
    preview_elevenlabs_voice, preview_voice_design, router as elevenlabs_voice_router,
    save_voice_design, search_elevenlabs_voices, toggle_elevenlabs_voice_favorite,
    update_elevenlabs_cast, update_elevenlabs_config, update_voice_profile,
)
from backend.routes.elevenlabs_community_synth_routes import (
    add_community_voice, api_append_voice_layer, generate_elevenlabs_line,
    get_community_voices, preview_community_voice, regenerate_elevenlabs_segment,
    router as elevenlabs_community_synth_router,
)
from backend.routes.tracks_routes import (
    adjust_script_volume, align_line_chorus, delete_voice_track, get_line_tracks,
    preview_voice_track, router as tracks_router, set_primary_voice_track,
    set_voice_track_gain, set_voice_track_mode, set_voice_track_pan, toggle_voice_track,
)
from backend.routes.vst_core_routes import (
    add_plugin_to_layer, bypass_plugin, clear_plugin_chain, probe_compression, probe_eq_solo,
    remove_plugin_from_layer, reorder_plugin_in_layer, reset_plugin_param,
    router as vst_core_router, update_plugin_param,
)
from backend.routes.vst_presets_routes import (
    apply_vst_chain_preset, delete_vst_chain_preset, list_vst_chain_presets,
    router as vst_presets_router, save_vst_chain_preset,
)
from backend.routes.scenes_routes import (
    api_create_scene, api_delete_scene, api_merge_scenes, api_reorder_scene,
    api_split_scene, api_update_scene, router as scenes_router,
)
from backend.routes.command_diagnostic_routes import (
    api_set_line_hygiene, api_update_publication_metadata, clear_agent_diagnostic_logs,
    flag_user_bug, get_agent_diagnostic_snapshot, get_agent_diagnostic_summary,
    get_agent_diagnostic_timeline, record_frontend_diagnostic_event,
    router as command_diagnostic_router, run_diagnostic_simulation,
    run_natural_command, toggle_agent_diagnostic, websocket_endpoint,
)

for _router in (
    project_audio_router, project_storage_router, project_undo_mixer_router,
    transport_sfx_router, sfx_clipboard_gen_router, script_timing_record_router,
    script_editing_router, elevenlabs_voice_router, elevenlabs_community_synth_router,
    tracks_router, vst_core_router, vst_presets_router, scenes_router,
    command_diagnostic_router,
):
    app.include_router(_router)
