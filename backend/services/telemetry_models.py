# Role: value
from __future__ import annotations

import re
import time
import uuid
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


_API_KEY_PREFIX_RE = re.compile(
    r"(?<![a-zA-Z0-9])(?:sk[-_]|xi[-_]|AIza)[a-zA-Z0-9_\-]{2,}",
    re.IGNORECASE,
)
_HEX_KEY_CTX_RE = re.compile(
    r"(?i)(/chave\s+|xi-api-key['\":=\s]+|api[_-]?key['\":=\s]+)([a-f0-9]{32})\b"
)
_EXACT_SECRET_KEYS = frozenset({
    "api_key", "apikey", "xi-api-key", "xi_api_key", "secret", "secret_key",
    "password", "passwd", "authorization", "access_token", "refresh_token",
    "auth_token", "bearer_token", "dpapi_encrypted_key", "token",
})


def mask_api_key_str(val: str) -> str:
    """Mascara chaves de API sensíveis (case-insensitive para sk_, sk-, xi-, AIza e hex-32 em contexto)."""
    def _sub(m: re.Match) -> str:
        text = m.group(0)
        if len(text) > 8:
            return text[:4] + "..." + text[-4:]
        return "sk_...****"

    def _sub_hex(m: re.Match) -> str:
        prefix, tok = m.group(1), m.group(2)
        return f"{prefix}{tok[:4]}...{tok[-4:]}"

    masked = _API_KEY_PREFIX_RE.sub(_sub, val)
    return _HEX_KEY_CTX_RE.sub(_sub_hex, masked)


def _is_secret_key_name(key_lower: str) -> bool:
    if key_lower in _EXACT_SECRET_KEYS:
        return True
    if any(p in key_lower for p in ("api_key", "apikey", "xi-api-key", "secret", "password", "authorization")):
        return True
    return key_lower.endswith(("_token", "-token")) and key_lower not in ("word_token", "speaker_token")


def sanitize_secrets_in_data(data: Any) -> Any:
    """Varre recursivamente dicionários, listas e strings mascarando credenciais."""
    if isinstance(data, dict):
        clean: Dict[str, Any] = {}
        for k, v in data.items():
            k_lower = str(k).lower()
            if _is_secret_key_name(k_lower):
                if isinstance(v, str):
                    masked_v = mask_api_key_str(v)
                    if masked_v != v:
                        clean[k] = masked_v
                    elif len(v) > 8:
                        clean[k] = v[:4] + "..." + v[-4:]
                    else:
                        clean[k] = "********"
                else:
                    clean[k] = sanitize_secrets_in_data(v)
            else:
                clean[k] = sanitize_secrets_in_data(v)
        return clean
    elif isinstance(data, list):
        return [sanitize_secrets_in_data(item) for item in data]
    elif isinstance(data, str):
        return mask_api_key_str(data)
    return data


class DiagnosticEvent(BaseModel):
    event_id: str = Field(default_factory=lambda: str(uuid.uuid4())[:8])
    timestamp_ms: int = Field(default_factory=lambda: int(time.time() * 1000))
    category: str
    source: str = "FRONTEND"
    active_panel: str = "SCRIPT"
    active_element_id: Optional[str] = None
    key_combo: Optional[str] = None
    nvda_spoken_text: Optional[str] = None
    aria_politeness: Optional[str] = None
    cursor_ms: int = 0
    is_playing: bool = False
    summary: str
    details: Dict[str, Any] = Field(default_factory=dict)
    trace_id: Optional[str] = None
    tts_seq_index: int = 0
    wall_clock_iso: Optional[str] = None


def extract_event_spoken_text(evt: "DiagnosticEvent") -> str:
    """Retorna nvda_spoken_text ou faz fallback para details['spoken_text']."""
    if (evt.nvda_spoken_text or "").strip():
        return evt.nvda_spoken_text or ""
    sp = evt.details.get("spoken_text") if isinstance(evt.details, dict) else None
    return str(sp) if sp else ""


def build_mcp_envelope(
    ok: bool,
    session_id: str,
    trace_id: str,
    summary: str,
    data: Any,
    diagnostics: Optional[List[Dict[str, Any]]] = None,
    suggested_actions: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Constrói o envelope padronizado de resposta MCP para observabilidade e controle."""
    return {
        "ok": ok,
        "session_id": session_id,
        "trace_id": trace_id,
        "summary": summary,
        "data": sanitize_secrets_in_data(data),
        "diagnostics": diagnostics or [],
        "suggested_actions": suggested_actions or [],
        "timestamp_ms": int(time.time() * 1000),
    }
