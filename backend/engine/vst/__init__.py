# Role: service
"""Submódulos do hospedeiro de plugins VST, VST2 bridge, Nyquist e DSP nativo."""

from __future__ import annotations

from backend.engine.vst.catalog_native_specs import (
    NATIVE_CATALOG,
    NO_AUTO_GAIN_KEYS,
    PROPRIETARY_HOST_ONLY_DLL_KEYS,
    make_plugin_param,
)
from backend.engine.vst.nyquist_plugin_specs import IMPORTED_PLUGIN_SPECS
from backend.engine.vst.vst2_param_mapper import lin_norm, log_norm, map_params_to_vst2_norm
from backend.engine.vst.vst_chain_processor import (
    delay_line,
    process_chain_with_auto_gain,
    process_single_plugin,
    try_native_dll,
)
from backend.engine.vst.vst_scanner_factory import (
    classify_parameter_category,
    create_plugin_instance,
    get_imported_key,
    inspect_vst3_parameters,
    is_auto_gain_exempt,
    is_limiter_plugin,
    resolve_local_dll_path,
    scan_available_plugins,
)

__all__ = [
    "IMPORTED_PLUGIN_SPECS",
    "NATIVE_CATALOG",
    "NO_AUTO_GAIN_KEYS",
    "PROPRIETARY_HOST_ONLY_DLL_KEYS",
    "classify_parameter_category",
    "create_plugin_instance",
    "delay_line",
    "get_imported_key",
    "inspect_vst3_parameters",
    "is_auto_gain_exempt",
    "is_limiter_plugin",
    "lin_norm",
    "log_norm",
    "make_plugin_param",
    "map_params_to_vst2_norm",
    "process_chain_with_auto_gain",
    "process_single_plugin",
    "resolve_local_dll_path",
    "scan_available_plugins",
    "try_native_dll",
]
