# Role: policy
from __future__ import annotations

from typing import Any, Dict, List, Optional, Set, Tuple

_TTS_CORRELATION_WINDOW_MS = 500
_LATENCY_SPIKE_THRESHOLD_MS = 100.0
_DEAD_KEY_NEXT_MS = 250.0
_CORRELATION_RESPONSE_CATS = frozenset({"SCREEN_READER_OUTPUT", "AUDIO_PLAYBACK", "AUDIO_STOP", "STATE_CHANGE", "UI_FOCUS", "COMMAND_PALETTE", "ERROR"})
_VOLUME_SILENCE_KEYS = frozenset({
    "alt+arrowup", "alt+up", "alt+arrowdown", "alt+down",
    "alt+shift+arrowup", "alt+shift+up", "alt+shift+arrowdown", "alt+shift+down",
})
_VOLUME_LIMIT_TOKENS = (
    "Volume máximo", "Volume mínimo", "Limite máximo", "Limite mínimo",
    "+24.0", "-60.0", "+12.0", "-48.0",
)
_TEXT_INPUT_HINTS = ("input", "textarea", "search", "txt_", "edit")


def get_diagnostics_catalog() -> List[Dict[str, Any]]:
    """Catálogo determinístico de regras do Perfil 1 (STUDIO_DAW_ACOUSTIC)."""
    return [
        {"code": "DEAD_KEY", "severity": "HIGH", "description": "Tecla sem resposta, latência > 100ms ou foco órfão no documento"},
        {"code": "TTS_TRAMPLE", "severity": "HIGH", "description": "Fala indevida do NVDA em comandos acústicos críticos (P, Alt+Setas sem limite)"},
        {"code": "CURSOR_MS_DRIFT", "severity": "MEDIUM", "description": "Deriva temporal de cursor negativo ou dessincronia de alinhamento"},
        {"code": "ELEVENLABS_WHISPER_LATENCY", "severity": "MEDIUM", "description": "Latência de sincronização ou tick excessiva acima do limiar de tempo"},
        {"code": "DPAPI_VAULT_GUARD", "severity": "CRITICAL", "description": "Detecção de credencial em texto puro no arquivo de configuração sem cofre DPAPI"},
    ]


def _normalize_events_chronological(events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for idx, ev in enumerate(events):
        p = ev.get("payload") if isinstance(ev.get("payload"), dict) else ev
        details = ev.get("details") if isinstance(ev.get("details"), dict) else (p.get("details") if isinstance(p.get("details"), dict) else {})
        spoken = str(ev.get("nvda_spoken_text") or p.get("nvda_spoken_text") or details.get("spoken_text") or "")
        seq_raw = ev.get("seq")
        items.append({
            "orig_idx": idx,
            "seq": int(seq_raw) if seq_raw is not None else None,
            "ts_ms": int(ev.get("timestamp_ms") if ev.get("timestamp_ms") is not None else (p.get("timestamp_ms") or 0)),
            "cat": str(ev.get("category") or p.get("category") or ""),
            "panel": str(ev.get("active_panel") or p.get("active_panel") or ev.get("context") or p.get("context") or "").upper().strip(),
            "key": str(ev.get("key_combo") or p.get("key_combo") or ""),
            "el": str(ev.get("active_element_id") or p.get("active_element_id") or "").lower().strip(),
            "details": details,
            "spoken": spoken,
            "event_id": str(ev.get("event_id") or p.get("event_id") or ev.get("seq") or ""),
            "summary": str(ev.get("summary") or p.get("summary") or ""),
        })
    if all(it["seq"] is not None for it in items):
        items.sort(key=lambda it: (it["ts_ms"] if it["ts_ms"] > 0 else 0, int(it["seq"])))
    else:
        nonzero_ts = [it["ts_ms"] for it in items if it["ts_ms"] > 0]
        if len(nonzero_ts) >= 2:
            desc = nonzero_ts[0] > nonzero_ts[-1]
            items.sort(key=lambda it: (it["ts_ms"], -it["orig_idx"] if desc else it["orig_idx"]))
    return items


def _check_tts_trample(key: str, panel: str, el: str, spoken: str, event_id: str) -> Optional[Dict[str, Any]]:
    if not spoken.strip() or panel not in ("SCRIPT", ""):
        return None
    k_lower = key.lower().strip()
    if k_lower == "p":
        if any(hint in el for hint in _TEXT_INPUT_HINTS):
            return None
        return {"rule": "TTS_TRAMPLE", "severity": "HIGH", "event_id": event_id, "summary": f"Violação de silêncio cirúrgico: tecla 'P' de microloop no painel SCRIPT falou '{spoken}'"}
    if k_lower in _VOLUME_SILENCE_KEYS and not any(tok in spoken for tok in _VOLUME_LIMIT_TOKENS):
        return {"rule": "TTS_TRAMPLE", "severity": "HIGH", "event_id": event_id, "summary": f"Fala indevida em ajuste de volume sem limite atingido: '{spoken}'"}
    return None


def _correlate_keypress_latencies(ordered: List[Dict[str, Any]], threshold_ms: float = _LATENCY_SPIKE_THRESHOLD_MS) -> List[Dict[str, Any]]:
    """Correlaciona cada KEY_PRESS com timestamp válido até sua próxima resposta ou próxima tecla."""
    findings: List[Dict[str, Any]] = []
    n = len(ordered)
    for i, kp in enumerate(ordered):
        if kp["cat"] != "KEY_PRESS" or kp["ts_ms"] <= 0:
            continue
        k_lower = kp["key"].lower().strip()
        for j in range(i + 1, n):
            nxt = ordered[j]
            if nxt["ts_ms"] <= 0:
                continue
            dt = nxt["ts_ms"] - kp["ts_ms"]
            if dt <= 0:
                continue
            if dt > 60000:
                break
            if nxt["cat"] == "KEY_PRESS":
                if dt >= _DEAD_KEY_NEXT_MS and k_lower not in ("ctrl", "control", "shift", "alt", "meta", "escape"):
                    findings.append({"rule": "DEAD_KEY", "severity": "MEDIUM", "event_id": kp["event_id"], "latency_ms": dt, "summary": f"Tecla '{kp['key']}' sem resposta registrada antes da próxima tecla ({dt}ms)"})
                break
            if nxt["cat"] in _CORRELATION_RESPONSE_CATS:
                if dt > threshold_ms:
                    findings.append({"rule": "UI_LATENCY_SPIKE", "severity": "HIGH", "event_id": kp["event_id"], "latency_ms": dt, "summary": f"Pico de latência real pós-tecla '{kp['key']}': {dt}ms até {nxt['cat']} (limite {threshold_ms:.0f}ms)"})
                break
    return findings


def evaluate_accessibility_tts(events: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Avalia regras de teclas mortas, picos de latência reais e fala indevida do leitor de tela."""
    anomalies: List[Dict[str, Any]] = []
    ordered = _normalize_events_chronological(events)
    pending_key: Optional[Dict[str, Any]] = None
    reported_keys: Set[int] = set()

    for it in ordered:
        cat, key, el, spoken, details, e_id = it["cat"], it["key"], it["el"], it["spoken"], it["details"], it["event_id"]
        if cat == "KEY_PRESS":
            is_unhandled = bool(details.get("unhandled", False))
            lat = float(details.get("latency_ms") or 0.0)
            if is_unhandled or lat > 100 or el in ("", "body", "document.body", "null"):
                anomalies.append({"rule": "DEAD_KEY", "severity": "HIGH", "event_id": e_id, "summary": f"Tecla morta ou sem resposta: '{key}' (foco: '{el}', latência: {lat}ms)"})
            pending_key = it
            viol = _check_tts_trample(key, it["panel"], el, spoken, e_id)
            if viol:
                anomalies.append(viol)
                reported_keys.add(it["orig_idx"])
        elif cat == "ANOMALY" and "LATÊNCIA" in it["summary"]:
            anomalies.append({"rule": "DEAD_KEY", "severity": "HIGH", "event_id": e_id, "summary": it["summary"]})
        elif cat == "SCREEN_READER_OUTPUT":
            if pending_key is not None and spoken.strip() and pending_key["orig_idx"] not in reported_keys:
                in_win = True if (pending_key["ts_ms"] <= 0 or it["ts_ms"] <= 0) else (0 <= (it["ts_ms"] - pending_key["ts_ms"]) <= _TTS_CORRELATION_WINDOW_MS)
                if in_win:
                    viol = _check_tts_trample(pending_key["key"], pending_key["panel"], pending_key["el"], spoken, pending_key["event_id"])
                    if viol:
                        anomalies.append(viol)
                        reported_keys.add(pending_key["orig_idx"])
        elif key and spoken.strip():
            viol = _check_tts_trample(key, it["panel"], el, spoken, e_id)
            if viol:
                anomalies.append(viol)

    for corr in _correlate_keypress_latencies(ordered):
        if corr["rule"] == "UI_LATENCY_SPIKE":
            anomalies.append(corr)

    return {"status": "ANOMALY_DETECTED" if anomalies else "CLEAN", "clean": len(anomalies) == 0, "total_violations": len(anomalies), "violations": anomalies}


def evaluate_acoustic_and_vault(
    events: List[Dict[str, Any]],
    vault_status: Dict[str, Any],
    project_state: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Avalia regras acústicas de deriva de tempo e segurança do cofre DPAPI."""
    anomalies: List[Dict[str, Any]] = []

    # 1. DPAPI_VAULT_GUARD
    if vault_status.get("has_plaintext_leak"):
        anomalies.append({
            "rule": "DPAPI_VAULT_GUARD",
            "severity": "CRITICAL",
            "summary": "Chave de API armazenada em texto puro sem criptografia DPAPI no arquivo de configuração",
        })

    # 2. CURSOR_MS_DRIFT
    for ev in events:
        p = ev.get("payload") if isinstance(ev.get("payload"), dict) else ev
        c_ms = int(ev.get("cursor_ms") if ev.get("cursor_ms") is not None else (p.get("cursor_ms") or 0))
        details = ev.get("details") or p.get("details") or {}
        e_id = ev.get("event_id") or p.get("event_id") or str(ev.get("seq") or "")
        if c_ms < 0:
            anomalies.append({
                "rule": "CURSOR_MS_DRIFT",
                "severity": "MEDIUM",
                "event_id": e_id,
                "summary": f"Cursor temporal inválido ou negativo: {c_ms}ms",
            })
        if details.get("ripple_drift_detected") or details.get("sync_drift"):
            anomalies.append({
                "rule": "CURSOR_MS_DRIFT",
                "severity": "MEDIUM",
                "event_id": e_id,
                "summary": f"Deriva de alinhamento ou ripple detectada no evento {e_id}",
            })

    if project_state:
        st_payload = project_state.get("state") if isinstance(project_state.get("state"), dict) else project_state
        cursor_val = st_payload.get("cursor_ms")
        if cursor_val is not None and int(cursor_val) < 0:
            anomalies.append({
                "rule": "CURSOR_MS_DRIFT",
                "severity": "MEDIUM",
                "summary": f"Estado atual do projeto possui cursor_ms negativo: {cursor_val}ms",
            })

    return {
        "status": "ANOMALY_DETECTED" if anomalies else "CLEAN",
        "clean": len(anomalies) == 0,
        "total_violations": len(anomalies),
        "violations": anomalies,
    }


def evaluate_perf_profile(
    events: List[Dict[str, Any]],
    perf_samples: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Avalia métricas de latência e amostras de desempenho de áudio e inteligência artificial."""
    anomalies: List[Dict[str, Any]] = []

    for sample in perf_samples:
        tick = float(sample.get("tick_ms") or 0.0)
        max_tick = float(sample.get("max_tick_ms") or 0.0)
        if tick > 50.0 or max_tick > 100.0:
            anomalies.append({
                "rule": "ELEVENLABS_WHISPER_LATENCY",
                "severity": "MEDIUM",
                "sample_id": sample.get("sample_id"),
                "summary": f"Amostra de tick excessiva: {tick:.2f}ms (pico: {max_tick:.2f}ms)",
            })

    for ev in events:
        p = ev.get("payload") if isinstance(ev.get("payload"), dict) else ev
        details = ev.get("details") or p.get("details") or {}
        cat = ev.get("category") or p.get("category") or ""
        lat = float(details.get("latency_ms") or 0.0)
        e_id = ev.get("event_id") or p.get("event_id") or str(ev.get("seq") or "")
        if cat.startswith("ELEVENLABS_") and lat >= 25.0:
            anomalies.append({
                "rule": "ELEVENLABS_WHISPER_LATENCY",
                "severity": "MEDIUM",
                "event_id": e_id,
                "summary": f"Latência de chamada de voz ElevenLabs elevada: {lat:.2f}ms",
            })
        if details.get("sync_latency_ms", 0) >= 25.0:
            anomalies.append({
                "rule": "ELEVENLABS_WHISPER_LATENCY",
                "severity": "MEDIUM",
                "event_id": e_id,
                "summary": f"Latência de sincronização de projeto elevada: {details.get('sync_latency_ms')}ms",
            })

    anomalies.extend(_correlate_keypress_latencies(_normalize_events_chronological(events)))

    return {
        "status": "ANOMALY_DETECTED" if anomalies else "CLEAN",
        "clean": len(anomalies) == 0,
        "total_violations": len(anomalies),
        "violations": anomalies,
    }
