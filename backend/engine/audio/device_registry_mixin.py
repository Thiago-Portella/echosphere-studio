# Role: adapter
"""Mixin adaptador para descoberta e deduplicação de dispositivos de áudio PortAudio."""

from typing import Any, Dict, List

from backend.engine.audio.facade_lookup import get_sounddevice, has_sounddevice


class DeviceRegistryMixin:
    """Enumera dispositivos de áudio físicos e virtuais via PortAudio (`sounddevice`)."""

    def query_audio_devices(self) -> Dict[str, Any]:
        """Enumera os dispositivos de áudio físicos e virtuais do sistema via PortAudio."""
        devices: List[Dict[str, Any]] = []
        default_output = 0
        default_input = 0
        if has_sounddevice():
            sd_mod = get_sounddevice()
            try:
                devs = sd_mod.query_devices()
                default_dev = sd_mod.default.device
                if isinstance(default_dev, (list, tuple)) and len(default_dev) >= 2:
                    default_input = int(default_dev[0]) if default_dev[0] is not None and default_dev[0] >= 0 else 0
                    default_output = int(default_dev[1]) if default_dev[1] is not None and default_dev[1] >= 0 else 0

                if isinstance(devs, dict):
                    dev_list = [devs]
                elif isinstance(devs, list):
                    dev_list = devs
                else:
                    dev_list = list(devs)

                for idx, d in enumerate(dev_list):
                    try:
                        devices.append(
                            {
                                "id": idx,
                                "name": str(d.get("name", f"Dispositivo {idx}")),
                                "host_api": str(d.get("hostapi", "")),
                                "max_output_channels": int(d.get("max_output_channels", 0)),
                                "max_input_channels": int(d.get("max_input_channels", 0)),
                            }
                        )
                    except Exception as _exc:
                        _ = _exc
                        continue
            except Exception as _exc:
                _ = _exc

        if not devices:
            devices = [
                {
                    "id": 0,
                    "name": "Padrão do Sistema",
                    "host_api": "Default",
                    "max_output_channels": 2,
                    "max_input_channels": 2,
                },
                {
                    "id": 1,
                    "name": "Fones de Ouvido / Monitor Secundário",
                    "host_api": "Default",
                    "max_output_channels": 2,
                    "max_input_channels": 0,
                },
            ]

        raw_outputs = [
            d
            for d in devices
            if int(d.get("max_output_channels", 0)) > 0
            and not str(d.get("name", "")).strip().startswith("@System")
            and "mapeador de som" not in str(d.get("name", "")).lower()
            and "driver de som prim" not in str(d.get("name", "")).lower()
            and "sound mapper" not in str(d.get("name", "")).lower()
            and "primary sound driver" not in str(d.get("name", "")).lower()
        ]
        # Prefere nomes completos (WASAPI / DirectSound) sobre nomes truncados em 31 caracteres do MME
        sorted_candidates = sorted(
            raw_outputs,
            key=lambda x: (-len(str(x.get("name", "")).strip()), int(x.get("id", 0))),
        )
        output_devices: List[Dict[str, Any]] = []
        seen_names: List[str] = []
        for cand in sorted_candidates:
            nm = " ".join(str(cand.get("name", "")).split()).strip()
            if not nm:
                continue
            nm_low = nm.lower()
            if any(
                existing == nm_low or (len(nm_low) >= 28 and existing.startswith(nm_low))
                for existing in seen_names
            ):
                continue
            seen_names.append(nm_low)
            output_devices.append({**cand, "name": nm})

        output_devices.sort(key=lambda x: int(x.get("id", 0)))
        if not output_devices:
            output_devices = [d for d in devices if int(d.get("max_output_channels", 0)) > 0] or list(devices)

        return {
            "devices": devices,
            "output_devices": output_devices,
            "default_output": default_output,
            "default_input": default_input,
        }
