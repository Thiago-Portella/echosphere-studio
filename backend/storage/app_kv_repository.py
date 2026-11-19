# Role: adapter
"""Repositório SQLite para `app_config`, `fx_chain_presets`, `ui_drafts` e `elevenlabs_cache_meta`."""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Dict, List, Optional, Tuple

from backend.storage.sqlite_connection import SqliteConnectionManager

logger = logging.getLogger(__name__)


class SqliteAppKvRepository:
    """Persiste configurações globais, presets VST, rascunhos de UI e metadados de cache ElevenLabs."""

    def __init__(self, conn_mgr: SqliteConnectionManager) -> None:
        self.conn_mgr = conn_mgr

    # --- Configurações Globais (`app_config`) ---
    def get_config(self, key: str, default: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        with self.conn_mgr.connection() as conn:
            row = conn.execute(
                "SELECT config_value_json FROM app_config WHERE config_key = ?",
                (key,),
            ).fetchone()
        if row is None:
            return default
        try:
            data = json.loads(row["config_value_json"])
            return data if isinstance(data, dict) else {"value": data}
        except Exception as exc:
            logger.warning("JSON inválido em app_config '%s': %s", key, exc)
            return default

    def set_config(self, key: str, value: Dict[str, Any]) -> None:
        now = time.time()
        payload = json.dumps(value, ensure_ascii=False)
        with self.conn_mgr.connection() as conn:
            conn.execute(
                """
                INSERT INTO app_config (config_key, config_value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(config_key) DO UPDATE SET
                    config_value_json=excluded.config_value_json,
                    updated_at=excluded.updated_at
                """,
                (key, payload, now),
            )

    def delete_config(self, key: str) -> None:
        with self.conn_mgr.connection() as conn:
            conn.execute("DELETE FROM app_config WHERE config_key = ?", (key,))

    # --- Presets de Cadeia de Efeitos (`fx_chain_presets`) ---
    def list_user_fx_presets(self) -> List[Dict[str, Any]]:
        with self.conn_mgr.connection() as conn:
            rows = conn.execute(
                """
                SELECT id, name, description, plugins_json
                FROM fx_chain_presets
                ORDER BY updated_at ASC, id ASC
                """
            ).fetchall()
        result: List[Dict[str, Any]] = []
        for r in rows:
            try:
                plugins = json.loads(r["plugins_json"] or "[]")
            except Exception as exc:
                logger.warning("JSON inválido em fx_chain_presets '%s': %s", r["id"], exc)
                plugins = []
            result.append(
                {
                    "id": str(r["id"]),
                    "name": str(r["name"]),
                    "description": str(r["description"] or ""),
                    "factory": False,
                    "plugins": plugins,
                }
            )
        return result

    def replace_user_fx_presets(self, presets: List[Dict[str, Any]]) -> None:
        now = time.time()
        dedup: Dict[str, Tuple[str, str, str, str, float]] = {}
        for idx, p in enumerate(presets):
            if not isinstance(p, dict) or not p.get("id") or not p.get("name"):
                continue
            pid = str(p["id"]).strip()
            if not pid:
                continue
            dedup[pid] = (
                pid,
                str(p["name"]),
                str(p.get("description") or ""),
                json.dumps(p.get("plugins") or [], ensure_ascii=False),
                now + idx * 0.001,
            )
        rows = list(dedup.values())
        with self.conn_mgr.connection() as conn:
            conn.execute("DELETE FROM fx_chain_presets")
            if rows:
                conn.executemany(
                    """
                    INSERT INTO fx_chain_presets (id, name, description, plugins_json, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    rows,
                )

    # --- Rascunhos da UI (`ui_drafts`) ---
    def load_all_drafts(self) -> Dict[str, str]:
        with self.conn_mgr.connection() as conn:
            rows = conn.execute("SELECT draft_key, draft_value FROM ui_drafts").fetchall()
        return {str(r["draft_key"]): str(r["draft_value"]) for r in rows}

    def set_draft(self, key: str, value: str) -> None:
        now = time.time()
        with self.conn_mgr.connection() as conn:
            if value and value.strip():
                conn.execute(
                    """
                    INSERT INTO ui_drafts (draft_key, draft_value, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(draft_key) DO UPDATE SET
                        draft_value=excluded.draft_value,
                        updated_at=excluded.updated_at
                    """,
                    (key, value, now),
                )
            else:
                conn.execute("DELETE FROM ui_drafts WHERE draft_key = ?", (key,))

    def delete_draft(self, key: str) -> None:
        with self.conn_mgr.connection() as conn:
            conn.execute("DELETE FROM ui_drafts WHERE draft_key = ?", (key,))

    # --- Cache de Timestamps da ElevenLabs (`elevenlabs_cache_meta`) ---
    def get_elevenlabs_cache_meta(self, cache_key: str) -> Optional[Dict[str, Any]]:
        clean_key = cache_key.replace(".json", "").strip()
        with self.conn_mgr.connection() as conn:
            row = conn.execute(
                "SELECT * FROM elevenlabs_cache_meta WHERE cache_key = ?",
                (clean_key,),
            ).fetchone()
        if row is None:
            return None
        return self._row_to_meta_dict(dict(row))

    def save_elevenlabs_cache_meta(
        self,
        cache_key: str,
        meta: Dict[str, Any],
        updated_at: Optional[float] = None,
    ) -> None:
        clean_key = cache_key.replace(".json", "").strip()
        is_offline = 1 if (clean_key.startswith("offline_") or meta.get("used_offline_fallback")) else 0
        words = meta.get("words") or []
        norm_text = " ".join(str(w.get("text", "")) for w in words).strip().lower()
        ts = float(updated_at if updated_at is not None else time.time())
        with self.conn_mgr.connection() as conn:
            conn.execute(
                """
                INSERT INTO elevenlabs_cache_meta (
                    cache_key, cache_hash, is_offline, kind, speaker, voice_id,
                    voice_name, model_id, emotion_cue, norm_text, duration_ms,
                    words_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    cache_hash=excluded.cache_hash,
                    is_offline=excluded.is_offline,
                    kind=excluded.kind,
                    speaker=excluded.speaker,
                    voice_id=excluded.voice_id,
                    voice_name=excluded.voice_name,
                    model_id=excluded.model_id,
                    emotion_cue=excluded.emotion_cue,
                    norm_text=excluded.norm_text,
                    duration_ms=excluded.duration_ms,
                    words_json=excluded.words_json,
                    updated_at=excluded.updated_at
                """,
                (
                    clean_key,
                    str(meta.get("cache_hash") or clean_key.replace("offline_", "")),
                    is_offline,
                    str(meta.get("kind") or "LINE"),
                    str(meta.get("speaker") or ""),
                    str(meta.get("voice_id") or ""),
                    str(meta.get("voice_name") or ""),
                    str(meta.get("model_id") or ""),
                    str(meta.get("emotion_cue") or "NEUTRO"),
                    norm_text,
                    int(meta.get("duration_ms") or 0),
                    json.dumps(words, ensure_ascii=False),
                    ts,
                ),
            )

    def list_neural_elevenlabs_cache_entries(self) -> List[Dict[str, Any]]:
        with self.conn_mgr.connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM elevenlabs_cache_meta
                WHERE is_offline = 0 AND kind != 'SEGMENT'
                ORDER BY updated_at DESC
                """
            ).fetchall()
        return [self._row_to_meta_dict(dict(r)) for r in rows]

    @staticmethod
    def _row_to_meta_dict(row: Dict[str, Any]) -> Dict[str, Any]:
        words = json.loads(row.get("words_json") or "[]")
        return {
            "cache_key": str(row["cache_key"]),
            "cache_hash": str(row["cache_hash"]),
            "kind": str(row.get("kind") or "LINE"),
            "speaker": str(row.get("speaker") or ""),
            "voice_id": str(row.get("voice_id") or ""),
            "voice_name": str(row.get("voice_name") or ""),
            "model_id": str(row.get("model_id") or ""),
            "emotion_cue": str(row.get("emotion_cue") or "NEUTRO"),
            "used_offline_fallback": bool(row.get("is_offline")),
            "duration_ms": int(row.get("duration_ms") or 0),
            "words": words,
            "norm_text": str(row.get("norm_text") or ""),
            "updated_at": float(row.get("updated_at") or 0.0),
        }
