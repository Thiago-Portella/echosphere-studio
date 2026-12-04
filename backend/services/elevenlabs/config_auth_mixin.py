# Role: service
"""Mixin de inicialização, credenciais, metadados de cache e modo de qualidade ElevenLabs."""
from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.engine.audio_engine import AudioEngine
from backend.models.project import ProjectModel
from backend.services import voice_favorites_service as vfav_svc
from backend.services.agent_telemetry import AgentTelemetryService
from backend.storage import SqliteAppKvRepository, SqliteConnectionManager

_LOGGER_FALLBACK = logging.getLogger("backend.services.elevenlabs_service")


def _logger() -> logging.Logger:
    mod = sys.modules.get("backend.services.elevenlabs_service")
    return getattr(mod, "_LOGGER", _LOGGER_FALLBACK) if mod is not None else _LOGGER_FALLBACK


class ConfigAuthMixin:
    """Gerencia ciclo de vida da instância, chave de API, metadados de cache e modo v4."""

    def __init__(
        self,
        base_dir: Path,
        audio_engine: AudioEngine,
        telemetry: AgentTelemetryService,
        sample_rate: int = 44100,
        kv_repo: Optional[SqliteAppKvRepository] = None,
    ) -> None:
        self.base_dir = base_dir
        self.audio_engine = audio_engine
        self.telemetry = telemetry
        self.sr = sample_rate
        self.cache_dir = base_dir / "assets" / "elevenlabs_cache"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.sfx_cache_dir = base_dir / "assets" / "elevenlabs_sfx_cache"
        self.sfx_cache_dir.mkdir(parents=True, exist_ok=True)
        self.preview_cache_dir = base_dir / "assets" / "elevenlabs_previews"
        self.preview_cache_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = base_dir / "data" / "elevenlabs_config.json"
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.kv_repo = kv_repo or SqliteAppKvRepository(
            SqliteConnectionManager(base_dir / "data" / "echosphere.db")
        )
        self._api_key: str = ""
        self._session_credits_used: float = 0.0
        self._session_cache_hits: int = 0
        self._session_api_calls: int = 0
        self._cached_subscription_info: Optional[Dict[str, Any]] = None
        self._live_voices_cache: List[Dict[str, Any]] = []
        self._local_voice_favorites: Dict[str, int] = {}
        self._local_voice_unfavorited: set[str] = set()
        self._local_added_voices: Dict[str, Dict[str, Any]] = {}
        # Isola a lista por instância para que inclusões de vozes não mutem o catálogo de classe.
        self.VOICE_CATALOG = [dict(v) for v in getattr(type(self), "VOICE_CATALOG", [])]
        self._load_config()
        self._load_voice_favorites_state()

    def _load_voice_favorites_state(self) -> None:
        vfav_svc.load_voice_favorites_state(self)

    def _save_voice_favorites_state(self) -> None:
        vfav_svc.save_voice_favorites_state(self)

    def clear_local_voice_favorites_for_test(self) -> None:
        vfav_svc.clear_local_voice_favorites_for_test(self)

    def _load_config(self) -> None:
        env_key = os.environ.get("ELEVENLABS_API_KEY", "").strip()
        if env_key:
            self._api_key = env_key
            return
        from backend.services.dpapi_vault import load_api_key_from_sqlite

        self._api_key = load_api_key_from_sqlite(self.kv_repo, fallback_config_path=self.config_path)

    def _load_cache_meta_by_key(
        self,
        cache_key: str,
        legacy_path: Optional[Path] = None,
    ) -> Optional[Dict[str, Any]]:
        if legacy_path is not None and legacy_path.exists():
            try:
                raw = json.loads(legacy_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self.kv_repo.save_elevenlabs_cache_meta(
                        cache_key, raw, updated_at=legacy_path.stat().st_mtime
                    )
                    legacy_path.unlink(missing_ok=True)
                    return raw
            except Exception as exc:
                _logger().debug("Falha ao migrar metadados legados de cache %s: %s", legacy_path, exc)
        return self.kv_repo.get_elevenlabs_cache_meta(cache_key)

    def _save_cache_meta_by_key(self, cache_key: str, meta: Dict[str, Any]) -> None:
        self.kv_repo.save_elevenlabs_cache_meta(cache_key, meta)

    def has_api_key(self) -> bool:
        return bool(self._api_key)

    def _is_test_runtime(self) -> bool:
        return bool(
            "pytest" in sys.modules
            or os.environ.get("PYTEST_CURRENT_TEST")
            or (self._api_key and self._api_key.startswith("mock_"))
        )

    def _format_api_error_message(self, speaker: str, raw_err: str) -> str:
        low = (raw_err or "").lower()
        if "quota_exceeded" in low or "exceeds your quota" in low:
            return (
                f"Saldo de créditos da ElevenLabs insuficiente para gerar a fala de {speaker}. "
                "Abra as Configurações (Alt+5) para atualizar sua chave ou verificar o saldo."
            )
        if "invalid_api_key" in low or "unauthorized" in low or "http_401" in low:
            return (
                f"Erro na API ElevenLabs ao gerar {speaker}: chave inválida ou saldo insuficiente. "
                "Verifique nas Configurações (Alt+5)."
            )
        return f"Erro na API ElevenLabs ao gerar {speaker}: {raw_err[:120]}."

    def _masked_key(self) -> str:
        if not self._api_key:
            return "NÃO_CONFIGURADA"
        if len(self._api_key) <= 8:
            return "****"
        return f"{self._api_key[:4]}...{self._api_key[-4:]}"

    def set_api_key(
        self,
        api_key: str,
        project: ProjectModel,
        active_panel: str = "SETTINGS",
    ) -> Dict[str, Any]:
        from backend.services.dpapi_vault import save_api_key_to_sqlite

        cleaned = api_key.strip()
        self._api_key = cleaned
        save_api_key_to_sqlite(self.kv_repo, cleaned)
        if self.config_path.exists():
            self.config_path.unlink(missing_ok=True)

        project.settings.elevenlabs_api_key_configured = bool(cleaned)
        spoken = (
            f"Chave da API ElevenLabs salva com sucesso ({self._masked_key()}). Motor pronto para síntese real."
            if cleaned
            else "Chave da API ElevenLabs removida. Operando em Modo de Simulação Acústica Offline (custo zero)."
        )
        self.telemetry.record_event(
            {
                "category": "ELEVENLABS_CONFIG",
                "source": "BACKEND",
                "active_panel": active_panel,
                "cursor_ms": project.cursor_ms,
                "summary": spoken,
                "details": {
                    "api_key_configured": bool(cleaned),
                    "masked_key": self._masked_key(),
                    "quality_mode": project.settings.elevenlabs_quality_mode,
                },
            }
        )
        return {
            "ok": True,
            "api_key_configured": bool(cleaned),
            "masked_key": self._masked_key(),
            "spoken": spoken,
        }

    def toggle_quality_mode(
        self,
        project: ProjectModel,
        target_mode: Optional[str] = None,
        direction: Optional[int] = None,
        quality_mode: Optional[str] = None,
        active_panel: str = "SCRIPT",
    ) -> Dict[str, Any]:
        chosen_mode = quality_mode or target_mode
        modes = ["DRAFT_FLASH", "STUDIO_V3"]
        current = project.settings.elevenlabs_quality_mode
        if chosen_mode in self.MODEL_MAP:
            next_mode = chosen_mode
        elif direction is not None:
            curr_idx = modes.index(current) if current in modes else 0
            step = 1 if direction >= 0 else -1
            next_mode = modes[(curr_idx + step) % len(modes)]
        else:
            next_mode = "STUDIO_V3" if current == "DRAFT_FLASH" else "DRAFT_FLASH"

        project.settings.elevenlabs_quality_mode = next_mode
        info = self.MODEL_MAP[next_mode]
        spoken = f"Motor ElevenLabs alterado para: {info['label']}."

        self.telemetry.record_event(
            {
                "category": "ELEVENLABS_CONFIG",
                "source": "BACKEND",
                "active_panel": active_panel,
                "cursor_ms": project.cursor_ms,
                "summary": spoken,
                "details": {
                    "previous_mode": current,
                    "new_mode": next_mode,
                    "model_id": info["model_id"],
                    "credit_multiplier": info["credit_multiplier"],
                },
            }
        )
        return {
            "ok": True,
            "quality_mode": next_mode,
            "model_id": info["model_id"],
            "credit_multiplier": info["credit_multiplier"],
            "spoken": spoken,
        }
