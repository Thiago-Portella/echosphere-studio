# Role: controller
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter

from backend.routes.schemas_elevenlabs_vst import (
    VstPresetApplyRequest,
    VstPresetDeleteRequest,
    VstPresetSaveRequest,
)
from backend.routes.vst_presets_service import (
    apply_vst_chain_preset_impl,
    delete_vst_chain_preset_impl,
    load_all_fx_presets,
    save_vst_chain_preset_impl,
)

router = APIRouter()


@router.get("/api/vst/presets")
def list_vst_chain_presets() -> Dict[str, Any]:
    presets = load_all_fx_presets()
    return {"ok": True, "count": len(presets), "presets": presets}


@router.post("/api/vst/presets/save")
def save_vst_chain_preset(req: VstPresetSaveRequest) -> Dict[str, Any]:
    return save_vst_chain_preset_impl(req)


@router.post("/api/vst/presets/apply")
def apply_vst_chain_preset(req: VstPresetApplyRequest) -> Dict[str, Any]:
    return apply_vst_chain_preset_impl(req)


@router.post("/api/vst/presets/delete")
def delete_vst_chain_preset(req: VstPresetDeleteRequest) -> Dict[str, Any]:
    return delete_vst_chain_preset_impl(req)
