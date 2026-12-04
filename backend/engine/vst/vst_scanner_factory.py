# Role: service
"""Serviço de descoberta de plugins no workspace, classificação e instanciação."""

from __future__ import annotations

import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.engine.spatial_stack_policy import ACOUSTIC_PAINTER_PLUGIN_ID
from backend.engine.vst.catalog_native_specs import (
    NATIVE_CATALOG,
    NO_AUTO_GAIN_KEYS,
    make_plugin_param,
)
from backend.engine.vst.nyquist_plugin_specs import IMPORTED_PLUGIN_SPECS
from backend.models.project import PluginInstance, PluginParameter


def get_imported_key(plugin_id: str) -> str:
    """Extrai a chave normalizada sem prefixo de formato."""
    if "." in plugin_id:
        return plugin_id.split(".", 1)[1].lower()
    return plugin_id.lower()


def is_limiter_plugin(plugin_id: str) -> bool:
    """Identifica plugins limitadores/ceifadores que exigem isenção de Auto-Gain."""
    if not plugin_id:
        return False
    low = str(plugin_id).strip().lower()
    key = get_imported_key(plugin_id).replace("_", "-")
    return (
        low in ("native.master_limiter", ACOUSTIC_PAINTER_PLUGIN_ID)
        or "limiter" in low
        or "limit" in low
        or key in ("glimit", "gclip", "gmax", "gsatmax", "realimit", "mga-js-limiter")
    )


def is_auto_gain_exempt(plugin_id: str) -> bool:
    """Retorna True para limitadores, gates, oclusão/distância e espaciais."""
    if is_limiter_plugin(plugin_id):
        return True
    key = get_imported_key(plugin_id).replace("_", "-")
    return key in NO_AUTO_GAIN_KEYS or key == "clipfix"


def classify_parameter_category(param_name: str) -> str:
    """Classifica parâmetro de plugin em uma das 5 abas semânticas para o NVDA."""
    low = param_name.lower()
    if any(k in low for k in ("freq", "hz", "cut", "shelf", "band", "q", "filter", "tone", "damp", "bass", "treble")):
        return "Frequências"
    if any(k in low for k in ("thresh", "ratio", "attack", "release", "knee", "comp", "gate", "limit", "drive")):
        return "Dinâmica"
    if any(k in low for k in ("room", "decay", "size", "delay", "feedback", "wet", "dry", "mix", "width", "pan")):
        return "Espaço"
    if any(k in low for k in ("out", "ceiling", "master", "makeup", "volume")):
        return "Saída/Mix"
    return "Principais"


def scan_available_plugins(host: Any, vst3_folders: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """Escaneia plugins nativos e cópias locais do workspace (.vst3, .dll, .ny)."""
    catalog = [
        {
            "plugin_id": item["plugin_id"],
            "name": item["name"],
            "format": item["format"],
            "description": item["description"],
            "vst3_path": None,
        }
        for item in host.NATIVE_CATALOG
    ]

    from backend.version import resolve_base_dir, resolve_bundle_dir

    workspace_plugins = resolve_base_dir() / "assets" / "plugins"
    bundle_plugins = resolve_bundle_dir() / "assets" / "plugins"
    default_folders = [r"C:\Program Files\Common Files\VST3"]
    if workspace_plugins.exists():
        default_folders.append(str(workspace_plugins))
    if bundle_plugins.exists() and str(bundle_plugins) not in default_folders:
        default_folders.append(str(bundle_plugins))

    folders = list(vst3_folders) if vst3_folders else default_folders
    for extra_p in (workspace_plugins, bundle_plugins):
        if extra_p.exists() and str(extra_p) not in [str(f) for f in folders]:
            folders.append(str(extra_p))

    host.discovered_vst3.clear()
    seen_ids = set(item["plugin_id"] for item in catalog)

    for folder in folders:
        p = Path(folder)
        if not p.exists():
            continue
        found_files: List[Path] = []
        for pat in ("*.vst3", "*.dll", "*.ny"):
            found_files.extend(sorted(p.rglob(pat)))

        for vst_file in found_files[:200]:
            suffix = vst_file.suffix.lower()
            stem_key = vst_file.stem.lower()
            norm_key = stem_key.replace(" ", "_")
            if suffix == ".vst3":
                fmt, pid = "VST3", f"vst3.{norm_key}"
            elif suffix == ".ny":
                fmt, pid = "NYQUIST_DSP", f"nyquist.{norm_key}"
            else:
                fmt, pid = "VST", f"vst3.{norm_key}"

            if pid in seen_ids:
                continue
            seen_ids.add(pid)

            spec = host.IMPORTED_PLUGIN_SPECS.get(stem_key) or host.IMPORTED_PLUGIN_SPECS.get(norm_key)
            if spec:
                entry_name, entry_desc = spec["name"], spec["description"]
            else:
                entry_name = f"{vst_file.stem} ({fmt})"
                entry_desc = f"Plugin externo carregado do workspace ({vst_file.name})"

            entry = {
                "plugin_id": pid,
                "name": entry_name,
                "format": fmt,
                "description": entry_desc,
                "vst3_path": str(vst_file),
            }
            host.discovered_vst3.append(entry)
            catalog.append(entry)

    return catalog


def inspect_vst3_parameters(
    host: Any, vst3_path: Optional[str], plugin_id: Optional[str] = None
) -> List[PluginParameter]:
    """Resolve lista de parâmetros semânticos a partir do catálogo importado ou padrão."""
    for raw_key in filter(None, [
        host._get_imported_key(plugin_id) if plugin_id else None,
        Path(vst3_path).stem.lower() if vst3_path else None,
    ]):
        spec = (
            host.IMPORTED_PLUGIN_SPECS.get(raw_key)
            or host.IMPORTED_PLUGIN_SPECS.get(raw_key.replace("_", "-"))
            or host.IMPORTED_PLUGIN_SPECS.get(raw_key.replace(" ", "_"))
        )
        if spec:
            return [p.model_copy(deep=True) for p in spec["params"]]
    return [
        make_plugin_param("mix", "Mix (Dry / Wet)", "Espaço", 50.0, 0.0, 100.0, 2.0, 0.5, "%"),
        make_plugin_param("output_gain_db", "Ganho de Saída", "Principais", 0.0, -24.0, 12.0, 1.0, 0.2, "dB"),
    ]


def create_plugin_instance(host: Any, plugin_id: str) -> PluginInstance:
    """Instancia PluginInstance nativo, VST3, VST ou Nyquist preservando padrão de Auto-Gain."""
    auto_gain = False if host._is_auto_gain_exempt(plugin_id) else True

    for item in host.NATIVE_CATALOG:
        if item["plugin_id"] == plugin_id:
            return PluginInstance(
                instance_id=f"inst-{uuid.uuid4().hex[:6]}",
                plugin_id=plugin_id,
                name=item["name"],
                format="NATIVE_DSP",
                auto_gain_match=auto_gain,
                parameters=[p.model_copy(deep=True) for p in item["default_params"]],
            )

    if not host.discovered_vst3:
        host.scan_available_plugins()

    for vst in host.discovered_vst3:
        if vst["plugin_id"] == plugin_id:
            params = host._inspect_vst3_parameters(vst["vst3_path"], plugin_id=plugin_id)
            return PluginInstance(
                instance_id=f"inst-{uuid.uuid4().hex[:6]}",
                plugin_id=plugin_id,
                name=vst["name"],
                format=vst.get("format", "VST3"),
                vst3_path=vst["vst3_path"],
                auto_gain_match=auto_gain,
                parameters=params,
            )

    key = host._get_imported_key(plugin_id)
    spec = host.IMPORTED_PLUGIN_SPECS.get(key) or host.IMPORTED_PLUGIN_SPECS.get(key.replace("_", "-"))
    if spec:
        return PluginInstance(
            instance_id=f"inst-{uuid.uuid4().hex[:6]}",
            plugin_id=plugin_id,
            name=spec["name"],
            format="NYQUIST_DSP" if plugin_id.startswith("nyquist.") else "VST",
            auto_gain_match=auto_gain,
            parameters=[p.model_copy(deep=True) for p in spec["params"]],
        )

    return PluginInstance(
        instance_id=f"inst-{uuid.uuid4().hex[:6]}",
        plugin_id=plugin_id,
        name=f"Plugin {plugin_id}",
        format="NATIVE_DSP",
        auto_gain_match=auto_gain,
        parameters=[
            make_plugin_param("mix", "Intensidade do Efeito (Mix)", "Principais", 50.0, 0.0, 100.0, 2.0, 0.5, "%")
        ],
    )


def resolve_local_dll_path(host: Any, inst: PluginInstance, key: str) -> Optional[Path]:
    """Localiza DLL VST 2.4 apenas dentro das pastas locais do workspace."""
    if sys.platform != "win32":
        return None
    if inst.vst3_path and inst.vst3_path.lower().endswith(".dll"):
        p = Path(inst.vst3_path)
        if p.exists():
            return p
    pid = str(inst.plugin_id or "")
    if not pid.startswith("vst3.") and str(inst.format or "").upper() != "VST":
        return None
    for entry in host.discovered_vst3:
        if entry["plugin_id"] == pid and entry.get("vst3_path"):
            ep = Path(str(entry["vst3_path"]))
            if ep.suffix.lower() == ".dll" and ep.exists():
                return ep
    from backend.version import resolve_base_dir, resolve_bundle_dir

    for folder in (resolve_base_dir() / "assets" / "plugins", resolve_bundle_dir() / "assets" / "plugins"):
        if not folder.exists():
            continue
        for dll_file in folder.glob("*.dll"):
            if dll_file.stem.lower() == key or dll_file.stem.lower().replace("_", "-") == key:
                return dll_file
    return None
