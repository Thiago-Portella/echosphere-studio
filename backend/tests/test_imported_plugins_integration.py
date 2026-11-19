from __future__ import annotations

from pathlib import Path
import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.main import app, state


client = TestClient(app)


EXPECTED_GVST_DLLS = [
    "GBand.dll", "GChorus.dll", "GClip.dll", "GComp.dll", "GComp2.dll",
    "GDelay.dll", "GDuckDly.dll", "GForm.dll", "GGate.dll", "GGrain.dll",
    "GHi.dll", "GLow.dll", "GMax.dll", "GMonoBass.dll", "GMulti.dll",
    "GPitchGate.dll", "GRect.dll", "GRevDly.dll", "GSatMax.dll", "GSnap.dll",
    "GSpace.dll", "GStereo.dll", "GTriChorus.dll",
]

EXPECTED_REAPLUGS_DLLS = [
    "reaeq.dll", "reacomp.dll", "realimit.dll", "reaverb.dll", "reaverbate.dll",
    "readelay.dll", "reapitch.dll", "reavoice.dll", "reavocode.dll",
    "reasurround.dll", "reasurround2.dll",
]

EXPECTED_NYQUIST_FILES = [
    "clipfix.ny", "noisegate.ny", "TrimSilence.ny", "Repair_channel.ny",
    "Pseudostereo.ny", "widener.ny", "BassToCenter.ny", "Channel-mixer.ny",
    "panlfo2a.ny", "Panramp.ny", "vocoder.ny", "vocalrediso.ny",
    "dualtapedecks.ny", "delaypit.ny", "delayreb.ny", "bouncingball.ny",
    "StudioFadeOut.ny", "Firex.ny", "surf-lfo.ny", "surf-oxy.ny", "Chimesdelay3.ny",
]


def test_all_55_selected_plugins_copied_to_workspace() -> None:
    """Verifica que todos os 55 plugins selecionados (23 GVST + 11 ReaPlugs + 21 Nyquist) estão em assets/plugins."""
    repo_root = Path(__file__).resolve().parent.parent.parent
    plugins_dir = repo_root / "assets" / "plugins"
    nyquist_dir = plugins_dir / "nyquist"

    assert plugins_dir.exists()
    assert nyquist_dir.exists()

    for dll in EXPECTED_GVST_DLLS + EXPECTED_REAPLUGS_DLLS:
        assert (plugins_dir / dll).exists(), f"Missing DLL in workspace: {dll}"

    for ny in EXPECTED_NYQUIST_FILES:
        assert (nyquist_dir / ny).exists(), f"Missing Nyquist plugin in workspace: {ny}"


def test_scan_and_instantiate_all_imported_plugins() -> None:
    """Verifica que todos os 55 plugins importados são escaneados, possuem descrição em PT-BR e parâmetros semânticos."""
    host = state.audio_engine.vst_host
    catalog = host.scan_available_plugins()
    state.available_plugins = catalog
    valid_categories = {"Principais", "Dinâmica", "Frequências", "Espaço", "Saída/Mix"}

    catalog_ids = {item["plugin_id"] for item in catalog}
    assert len(catalog) >= 60, f"Expected at least 60 plugins (5 native + 55 imported), got {len(catalog)}"

    # Verifica cada um dos 55 plugins importados
    for dll in EXPECTED_GVST_DLLS + EXPECTED_REAPLUGS_DLLS:
        pid = f"vst3.{Path(dll).stem.lower()}"
        assert pid in catalog_ids, f"Plugin {pid} not found in scanned catalog"
        inst = host.create_plugin_instance(pid)
        assert len(inst.parameters) >= 2
        for p in inst.parameters:
            assert p.category in valid_categories, f"Invalid category {p.category} on {pid}.{p.id}"

    for ny in EXPECTED_NYQUIST_FILES:
        pid = f"nyquist.{Path(ny).stem.lower()}"
        assert pid in catalog_ids, f"Nyquist plugin {pid} not found in scanned catalog"
        inst = host.create_plugin_instance(pid)
        assert len(inst.parameters) >= 2
        for p in inst.parameters:
            assert p.category in valid_categories, f"Invalid category {p.category} on {pid}.{p.id}"


def test_real_dsp_processing_for_all_60_plugins() -> None:
    """Executa processamento DSP real em sinal estéreo para todos os 60 plugins sem NaN/Inf e valida bypass."""
    host = state.audio_engine.vst_host
    catalog = host.scan_available_plugins()
    sr = 44100
    t = np.linspace(0.0, 0.25, int(sr * 0.25), dtype=np.float32)
    # Sinal rico com graves (90Hz), médios (440Hz), agudos (3200Hz) e envelope dinâmico
    sig_l = (0.35 * np.sin(2 * np.pi * 90 * t) + 0.45 * np.sin(2 * np.pi * 440 * t) + 0.2 * np.sin(2 * np.pi * 3200 * t)).astype(np.float32)
    sig_r = (0.35 * np.sin(2 * np.pi * 90 * t) + 0.35 * np.cos(2 * np.pi * 440 * t) + 0.2 * np.sin(2 * np.pi * 3200 * t)).astype(np.float32)
    # Adiciona trecho silencioso com ruído baixo no fim para testar Noise Gates e Ducking Delay
    sig_l[-2000:] = 0.002 * np.sin(2 * np.pi * 1000 * t[-2000:])
    sig_r[-2000:] = 0.002 * np.cos(2 * np.pi * 1000 * t[-2000:])
    stereo_in = np.column_stack([sig_l, sig_r]).astype(np.float32)

    for entry in catalog:
        pid = entry["plugin_id"]
        inst = host.create_plugin_instance(pid)
        inst.auto_gain_match = True

        out_active, comp_db = host.process_chain_with_auto_gain(stereo_in, [inst])
        assert out_active.shape == stereo_in.shape, f"Shape mismatch on {pid}"
        assert out_active.dtype == np.float32, f"Dtype mismatch on {pid}"
        assert np.all(np.isfinite(out_active)), f"NaN/Inf detected on {pid}"
        assert isinstance(comp_db, float)

        # Verifica que o processamento ativo realmente altera o sinal (não é no-op)
        inst.auto_gain_match = False
        out_raw, _ = host.process_chain_with_auto_gain(stereo_in, [inst])
        diff = float(np.max(np.abs(out_raw - stereo_in)))
        assert diff > 1e-5, f"Plugin {pid} produced no DSP signal modification (diff={diff})"

        # Verifica que o bypass retorna exatamente o sinal original
        inst.bypassed = True
        out_bypass, _ = host.process_chain_with_auto_gain(stereo_in, [inst])
        assert np.allclose(out_bypass, stereo_in), f"Bypass failed on {pid}"


def test_api_vst_endpoints_with_imported_plugins() -> None:
    """Verifica que a API REST lista todos os plugins importados e permite adicioná-los ao rack."""
    state.available_plugins = state.audio_engine.vst_host.scan_available_plugins()
    res = client.get("/api/project")
    assert res.status_code == 200
    plugins = res.json()["available_plugins"]
    assert len(plugins) >= 60

    for pid in ("vst3.gform", "vst3.gduckdly", "vst3.reaverb", "nyquist.clipfix", "nyquist.vocoder"):
        add_res = client.post("/api/vst/add", json={"layer": "VOICES", "plugin_id": pid})
        assert add_res.status_code == 200
        added = add_res.json()["instance"]
        assert added["plugin_id"] == pid
        assert len(added["parameters"]) >= 2


def test_all_factory_fx_chain_presets_apply_and_process_cleanly() -> None:
    """Valida que todos os presets de fábrica aplicam parâmetros reais e processam áudio sem NaN/Inf."""
    from backend.main import FACTORY_FX_CHAIN_PRESETS, VstPresetApplyRequest, apply_vst_chain_preset, list_vst_chain_presets
    from backend.models.project import StemLayer

    host = state.audio_engine.vst_host
    catalog_ids = {item["plugin_id"] for item in host.scan_available_plugins()}
    listed = list_vst_chain_presets()
    assert listed["ok"] is True
    assert len(FACTORY_FX_CHAIN_PRESETS) >= 24

    seen_ids = set()
    sr = 44100
    t = np.linspace(0.0, 0.25, int(sr * 0.25), dtype=np.float32)
    sig_l = (0.4 * np.sin(2 * np.pi * 220 * t) + 0.25 * np.sin(2 * np.pi * 1200 * t)).astype(np.float32)
    sig_r = (0.35 * np.cos(2 * np.pi * 220 * t) + 0.25 * np.sin(2 * np.pi * 1200 * t)).astype(np.float32)
    stereo_in = np.column_stack([sig_l, sig_r]).astype(np.float32)

    for preset in FACTORY_FX_CHAIN_PRESETS:
        pid_preset = preset["id"]
        assert pid_preset not in seen_ids, f"Duplicate preset id: {pid_preset}"
        seen_ids.add(pid_preset)
        assert preset.get("factory") is True
        assert len(preset.get("plugins", [])) >= 2

        for p_spec in preset["plugins"]:
            plugin_id = p_spec["plugin_id"]
            assert plugin_id in catalog_ids, f"Unknown plugin {plugin_id} in preset {pid_preset}"
            inst = host.create_plugin_instance(plugin_id)
            valid_param_ids = {p.id for p in inst.parameters}
            for param_key, param_val in p_spec.get("params", {}).items():
                assert param_key in valid_param_ids, f"Unknown param {param_key} on {plugin_id} in {pid_preset}"
                target_param = next(p for p in inst.parameters if p.id == param_key)
                assert target_param.min_value <= float(param_val) <= target_param.max_value, (
                    f"Out-of-range param {param_key}={param_val} on {plugin_id} in {pid_preset}"
                )

        res = apply_vst_chain_preset(
            VstPresetApplyRequest(layer=StemLayer.SFX, preset_id=pid_preset, replace_existing=True)
        )
        assert res["ok"] is True
        chain = state.project.stems[StemLayer.SFX].fx_chain
        assert len(chain) == len(preset["plugins"])
        out, _ = host.process_chain_with_auto_gain(stereo_in, chain)
        assert out.shape == stereo_in.shape
        assert out.dtype == np.float32
        assert np.all(np.isfinite(out)), f"NaN/Inf detected while processing preset {pid_preset}"
