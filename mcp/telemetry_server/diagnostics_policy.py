# Role: policy
from __future__ import annotations

from typing import Any, Dict, List, Optional


def get_diagnostics_catalog() -> List[Dict[str, Any]]:
    """Catálogo determinístico de regras do Perfil 1 (STUDIO_DAW_ACOUSTIC)."""
    return [
        {"code": "DEAD_KEY", "severity": "HIGH", "description": "Tecla sem resposta, latência > 100ms ou foco órfão no documento"},
        {"code": "TTS_TRAMPLE", "severity": "HIGH", "description": "Fala indevida do NVDA em comandos acústicos críticos (P, Alt+Setas sem limite)"},
        {"code": "CURSOR_MS_DRIFT", "severity": "MEDIUM", "description": "Deriva temporal de cursor negativo ou dessincronia de alinhamento"},
        {"code": "ELEVENLABS_WHISPER_LATENCY", "severity": "MEDIUM", "description": "Latência de sincronização ou tick excessiva acima do limiar de tempo"},
        {"code": "DPAPI_VAULT_GUARD", "severity": "CRITICAL", "description": "Detecção de credencial em texto puro no arquivo de configuração sem cofre DPAPI"},
    ]


def evaluate_accessibility_tts(events: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Avalia regras de teclas mortas e fala indevida do leitor de tela."""
    anomalies: List[Dict[str, Any]] = []

    for ev in events:
        p = ev.get("payload") if isinstance(ev.get("payload"), dict) else ev
        cat = ev.get("category") or p.get("category")
        key = str(ev.get("key_combo") or p.get("key_combo") or "")
        spoken = str(ev.get("nvda_spoken_text") or p.get("nvda_spoken_text") or "")
        details = ev.get("details") or p.get("details") or {}
        el = str(ev.get("active_element_id") or p.get("active_element_id") or "").lower().strip()

        # 1. DEAD_KEY
        if cat == "KEY_PRESS":
            is_unhandled = bool(details.get("unhandled", False))
            lat = float(details.get("latency_ms") or 0.0)
            if is_unhandled or lat > 100 or el in ("", "body", "document.body", "null"):
                anomalies.append({
                    "rule": "DEAD_KEY",
                    "severity": "HIGH",
                    "event_id": ev.get("event_id") or p.get("event_id") or str(ev.get("seq") or ""),
                    "summary": f"Tecla morta ou sem resposta: '{key}' (foco: '{el}', latência: {lat}ms)",
                })
        elif cat == "ANOMALY" and "LATÊNCIA" in str(ev.get("summary") or p.get("summary") or ""):
            anomalies.append({
                "rule": "DEAD_KEY",
                "severity": "HIGH",
                "event_id": ev.get("event_id") or p.get("event_id") or str(ev.get("seq") or ""),
                "summary": str(ev.get("summary") or p.get("summary")),
            })

        # 2. TTS_TRAMPLE (P microloop ou Alt+Setas de volume sem atingir limite com fala audível)
        k_lower = key.lower().strip()
        if k_lower == "p" and spoken.strip():
            anomalies.append({
                "rule": "TTS_TRAMPLE",
                "severity": "HIGH",
                "event_id": ev.get("event_id") or p.get("event_id") or str(ev.get("seq") or ""),
                "summary": f"Violação de silêncio cirúrgico: tecla 'P' de microloop falou '{spoken}'",
            })
        elif k_lower in ("alt+arrowup", "alt+up", "alt+arrowdown", "alt+down") and spoken.strip():
            if not any(
                token in spoken
                for token in ("Volume máximo", "Volume mínimo", "Limite máximo", "Limite mínimo", "+24.0", "-60.0", "+12.0", "-48.0")
            ):
                anomalies.append({
                    "rule": "TTS_TRAMPLE",
                    "severity": "HIGH",
                    "event_id": ev.get("event_id") or p.get("event_id") or str(ev.get("seq") or ""),
                    "summary": f"Fala indevida em ajuste de volume sem limite atingido: '{spoken}'",
                })

    return {
        "status": "ANOMALY_DETECTED" if anomalies else "CLEAN",
        "clean": len(anomalies) == 0,
        "total_violations": len(anomalies),
        "violations": anomalies,
    }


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

    return {
        "status": "ANOMALY_DETECTED" if anomalies else "CLEAN",
        "clean": len(anomalies) == 0,
        "total_violations": len(anomalies),
        "violations": anomalies,
    }
