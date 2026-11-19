# Role: policy
"""Política pura do estágio Master, compatibilidade Mono e inspetor de anomalias/pré-voo."""

from __future__ import annotations

import math
from typing import Any, Dict, List, Set
import numpy as np

from backend.engine.true_peak_limiter_policy import apply_true_peak_limiter_blockwise, coerce_stereo_f32
from backend.models.project import ProjectModel


def apply_master_bus_stage(
    stereo: np.ndarray,
    gain_db: float = 0.0,
    ceiling_dbtp: float = -1.0,
    mono_check: bool = False,
    sample_rate: int = 44100,
) -> np.ndarray:
    """Aplica ganho mestre, checagem mono opcional e limitador de pico verdadeiro."""
    if stereo is None or np.asarray(stereo).size == 0:
        return np.zeros((0, 2), dtype=np.float32)
    clean, _, _ = coerce_stereo_f32(stereo)
    if clean.shape[0] == 0:
        return np.zeros((0, 2), dtype=np.float32)

    g_db = max(-24.0, min(12.0, float(gain_db if math.isfinite(gain_db) else 0.0)))
    ceil_db = max(-6.0, min(-0.1, float(ceiling_dbtp if math.isfinite(ceiling_dbtp) else -1.0)))
    out = clean * (10.0 ** (g_db / 20.0))

    if bool(mono_check):
        mono = (0.5 * (out[:, 0] + out[:, 1])).astype(np.float32)
        out = np.column_stack([mono, mono]).astype(np.float32)

    ceil_lin = 10.0 ** (ceil_db / 20.0)
    peak = float(np.max(np.abs(out))) if out.size else 0.0
    if peak > ceil_lin * 0.62:
        out = apply_true_peak_limiter_blockwise(out, ceiling_dbtp=ceil_db, fs=sample_rate)
    return np.clip(np.nan_to_num(out, nan=0.0, posinf=ceil_lin, neginf=-ceil_lin), -ceil_lin, ceil_lin).astype(np.float32)


def _locate_anchor_at_ms(project: ProjectModel, ms: int) -> Dict[str, Any]:
    for act in project.acts:
        for sc in act.scenes:
            for ln in sc.lines:
                if ln.start_ms <= ms <= ln.end_ms:
                    w = next((tk for tk in ln.words if tk.start_ms <= ms <= tk.end_ms), ln.words[0] if ln.words else None)
                    return {
                        "scene_id": sc.id,
                        "scene_title": sc.title,
                        "line_id": ln.id,
                        "speaker": ln.speaker,
                        "word_id": w.id if w else None,
                        "word_text": w.text if w else "",
                    }
    first_sc = project.acts[0].scenes[0] if project.acts and project.acts[0].scenes else None
    first_ln = first_sc.lines[0] if first_sc and first_sc.lines else None
    first_w = first_ln.words[0] if first_ln and first_ln.words else None
    return {
        "scene_id": first_sc.id if first_sc else None,
        "scene_title": first_sc.title if first_sc else "Cena",
        "line_id": first_ln.id if first_ln else None,
        "speaker": first_ln.speaker if first_ln else "CENA",
        "word_id": first_w.id if first_w else None,
        "word_text": first_w.text if first_w else "",
    }


def scan_mix_anomalies_and_preflight(
    project: ProjectModel,
    voice_bus: np.ndarray,
    bg_bus: np.ndarray,
    master_bus: np.ndarray,
    sample_rate: int,
    existing_paths: Set[str],
) -> Dict[str, Any]:
    """Varre a mixagem em janelas de 250ms e o modelo do projeto em busca de defeitos."""
    sr = max(8000, int(sample_rate))
    master, _, _ = coerce_stereo_f32(master_bus)
    voice, _, _ = coerce_stereo_f32(voice_bus)
    bg, _, _ = coerce_stereo_f32(bg_bus)

    anomalies: List[Dict[str, Any]] = []
    win = max(64, int(sr * 0.25))
    n_total = master.shape[0]
    ceil_db = float(getattr(project.settings, "master_ceiling_dbtp", -1.0) or -1.0)
    ceil_lin = 10.0 ** (max(-6.0, min(-0.1, ceil_db)) / 20.0)
    clip_thresh = min(0.998, ceil_lin * 1.005)

    for start in range(0, n_total, win):
        end = min(n_total, start + win)
        seg = master[start:end]
        if seg.shape[0] < 16:
            continue
        ts_ms = int(round((start / float(sr)) * 1000.0))
        peak = float(np.max(np.abs(seg)))
        if peak > clip_thresh:
            loc = _locate_anchor_at_ms(project, ts_ms)
            peak_db = round(20.0 * math.log10(max(peak, 1e-6)), 1)
            anomalies.append({
                "kind": "CLIPPING_PEAK",
                "severity": "CRÍTICO",
                "timestamp_ms": ts_ms,
                "value_db": peak_db,
                **loc,
                "spoken": f"Pico de {peak_db:+.1f} dBFS em {ts_ms / 1000.0:.1f}s ({loc['speaker']}: {loc['word_text']}).",
            })
        rms_l = float(np.sqrt(np.mean(seg[:, 0] ** 2)))
        rms_r = float(np.sqrt(np.mean(seg[:, 1] ** 2)))
        if rms_l > 0.02 and rms_r > 0.02:
            corr = float(np.mean(seg[:, 0] * seg[:, 1]) / (rms_l * rms_r + 1e-9))
            if corr < -0.25:
                loc = _locate_anchor_at_ms(project, ts_ms)
                anomalies.append({
                    "kind": "PHASE_CORRELATION_NEGATIVE",
                    "severity": "ALERTA",
                    "timestamp_ms": ts_ms,
                    "value_db": round(corr, 2),
                    **loc,
                    "spoken": f"Antifase ({corr:+.2f}) em {ts_ms / 1000.0:.1f}s ({loc['speaker']}).",
                })
        if end <= voice.shape[0] and end <= bg.shape[0]:
            v_rms = float(np.sqrt(np.mean(voice[start:end] ** 2)))
            b_rms = float(np.sqrt(np.mean(bg[start:end] ** 2)))
            if v_rms > 0.02 and b_rms > v_rms * 1.15:
                loc = _locate_anchor_at_ms(project, ts_ms)
                anomalies.append({
                    "kind": "VOICE_MASKING_COLLISION",
                    "severity": "AVISO",
                    "timestamp_ms": ts_ms,
                    "value_db": round(20.0 * math.log10((b_rms + 1e-6) / (v_rms + 1e-6)), 1),
                    **loc,
                    "spoken": f"Fundo mais alto que voz em {ts_ms / 1000.0:.1f}s ({loc['speaker']}).",
                })

    preflight: List[Dict[str, Any]] = []
    cast_keys = {k.strip().upper() for k in (project.voice_cast or {}).keys()}
    for act in project.acts:
        for sc in act.scenes:
            for ln in sc.lines:
                if getattr(ln, "muted", False):
                    continue
                spk_up = (ln.speaker or "").strip().upper()
                if spk_up and spk_up not in cast_keys and "," not in spk_up:
                    preflight.append({
                        "kind": "UNASSIGNED_SPEAKER",
                        "severity": "AVISO",
                        "scene_id": sc.id,
                        "line_id": ln.id,
                        "word_id": ln.words[0].id if ln.words else None,
                        "timestamp_ms": int(ln.start_ms),
                        "spoken": f"Personagem {ln.speaker} sem voz escalada ({sc.title}).",
                    })
                has_real = bool(ln.audio_path and str(ln.audio_path) in existing_paths)
                if ln.generation_source == "DEMO_SYNTH" or not has_real:
                    preflight.append({
                        "kind": "UNVOICED_DRAFT_LINE",
                        "severity": "PENDENTE",
                        "scene_id": sc.id,
                        "line_id": ln.id,
                        "word_id": ln.words[0].id if ln.words else None,
                        "timestamp_ms": int(ln.start_ms),
                        "spoken": f"Fala em rascunho/sem áudio definitivo: {ln.speaker} ({sc.title}).",
                    })
            for ev in sc.scene_events:
                if not ev.muted and ev.asset_path and str(ev.asset_path) not in existing_paths:
                    anch_ln = next((x for x in sc.lines if ev.anchor_word_id and any(w.id == ev.anchor_word_id for w in x.words)), sc.lines[0] if sc.lines else None)
                    preflight.append({
                        "kind": "MISSING_AUDIO_ASSET",
                        "severity": "CRÍTICO",
                        "scene_id": sc.id,
                        "line_id": anch_ln.id if anch_ln else None,
                        "word_id": ev.anchor_word_id,
                        "timestamp_ms": int(anch_ln.start_ms) if anch_ln else 0,
                        "spoken": f"Arquivo de SFX ausente no disco: {ev.name} ({sc.title}).",
                    })

    return {
        "mix_anomalies": anomalies[:120],
        "preflight_issues": preflight[:200],
        "anomaly_count": len(anomalies),
        "preflight_count": len(preflight),
    }
