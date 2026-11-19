# Role: service
"""Serviço de migração automática, idempotente e verificada de arquivos JSON legados para `data/echosphere.db`."""

from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path
from typing import Any, Dict, List

from backend.models.project import ProjectModel
from backend.storage.app_kv_repository import SqliteAppKvRepository
from backend.storage.project_repository import SqliteProjectRepository
from backend.storage.snapshot_repository import SqliteSnapshotRepository
from backend.storage.sqlite_connection import SqliteConnectionManager

logger = logging.getLogger(__name__)


class JsonToSqliteMigrator:
    """Importa `.echo.json`, `data/*.json`, backups e `assets/elevenlabs_cache/*.json` para SQLite."""

    def __init__(self, base_dir: Path, conn_mgr: SqliteConnectionManager) -> None:
        self.base_dir = base_dir
        self.conn_mgr = conn_mgr
        self.project_repo = SqliteProjectRepository(conn_mgr)
        self.snapshot_repo = SqliteSnapshotRepository(conn_mgr)
        self.kv_repo = SqliteAppKvRepository(conn_mgr)

    def migrate_all(self, cleanup_legacy_files: bool = True) -> Dict[str, Any]:
        projects_migrated = self._migrate_projects(cleanup_legacy_files)
        backups_migrated = self._migrate_backups(cleanup_legacy_files)
        configs_migrated = self._migrate_configs_and_drafts(cleanup_legacy_files)
        cache_migrated = self._migrate_elevenlabs_cache(cleanup_legacy_files)
        self._cleanup_orphan_tmp_files()
        return {
            "ok": True,
            "projects_migrated": projects_migrated,
            "backups_migrated": backups_migrated,
            "configs_migrated": configs_migrated,
            "elevenlabs_cache_migrated": cache_migrated,
        }

    def _migrate_projects(self, cleanup: bool) -> int:
        projects_dir = self.base_dir / "projects"
        if not projects_dir.exists():
            return 0
        count = 0
        for p in sorted(projects_dir.glob("*.echo.json")):
            if not p.is_file():
                continue
            try:
                raw = p.read_text(encoding="utf-8")
                proj = ProjectModel.model_validate_json(raw)
                for act in proj.acts:
                    for sc in act.scenes:
                        for ln in sc.lines:
                            ln.acoustic_markers = []
                slug = p.name[: -len(".echo.json")]
                mtime = p.stat().st_mtime
                with self.conn_mgr.connection() as conn:
                    existing_rows = conn.execute(
                        "SELECT id, slug, modified_at FROM projects WHERE id = ? OR slug = ?",
                        (proj.id, slug),
                    ).fetchall()
                if any(str(r["id"]) != proj.id or float(r["modified_at"] or 0.0) >= mtime for r in existing_rows):
                    logger.warning("Migração ignorada para '%s' (id=%s): projeto no SQLite preservado.", p.name, proj.id)
                    continue
                saved_slug = self.project_repo.save_project(proj, slug=slug, modified_at=mtime)
                verify = self.project_repo.load_project_exact(proj.id)
                if verify is not None and verify[0].id == proj.id and saved_slug:
                    count += 1
                    if cleanup:
                        p.unlink(missing_ok=True)
            except Exception as exc:
                logger.warning("Falha ao migrar projeto legado '%s': %s", p.name, exc)
                continue
        return count

    def _migrate_backups(self, cleanup: bool) -> int:
        backups_dir = self.base_dir / "data" / "autosave_backups"
        if not backups_dir.exists():
            return 0
        count = 0
        for sub in sorted(backups_dir.iterdir()):
            if not sub.is_dir():
                continue
            slug = sub.name
            all_clean_ok = True
            for bkp_file in sorted(sub.glob("bkp-*.echo.json")):
                try:
                    raw_data = json.loads(bkp_file.read_text(encoding="utf-8"))
                    proj_dict = raw_data.get("project", raw_data)
                    proj = ProjectModel.model_validate(proj_dict)
                    bkp_id = str(raw_data.get("backup_id") or bkp_file.stem.replace(".echo", ""))
                    created_ms = int(raw_data.get("created_at_ms") or int(bkp_file.stat().st_mtime * 1000))
                    reason = str(raw_data.get("reason") or "AUTO_SAVE")
                    self.snapshot_repo.create_rotational_backup(
                        project=proj,
                        slug=slug,
                        reason=reason,
                        max_keep=50,
                        created_at_ms=created_ms,
                        backup_id=bkp_id,
                    )
                    count += 1
                    if cleanup:
                        bkp_file.unlink(missing_ok=True)
                except Exception as exc:
                    logger.warning("Falha ao migrar backup '%s': %s", bkp_file.name, exc)
                    all_clean_ok = False
            if cleanup and all_clean_ok:
                shutil.rmtree(sub, ignore_errors=True)
        if cleanup and backups_dir.exists() and not any(backups_dir.iterdir()):
            shutil.rmtree(backups_dir, ignore_errors=True)
        return count

    def _migrate_configs_and_drafts(self, cleanup: bool) -> int:
        data_dir = self.base_dir / "data"
        if not data_dir.exists():
            return 0
        count = 0

        for cfg_key, filename in (
            ("last_project", "last_project.json"),
            ("sfx_config", "sfx_config.json"),
            ("elevenlabs_config", "elevenlabs_config.json"),
        ):
            fpath = data_dir / filename
            if fpath.exists() and fpath.is_file():
                try:
                    payload = json.loads(fpath.read_text(encoding="utf-8"))
                    if isinstance(payload, dict):
                        if cfg_key == "elevenlabs_config":
                            plain_k = str(payload.get("api_key") or "").strip()
                            enc_k = str(payload.get("dpapi_encrypted_key") or "").strip()
                            if plain_k and not enc_k:
                                from backend.services.dpapi_vault import dpapi_encrypt
                                enc_res = dpapi_encrypt(plain_k)
                                payload = {
                                    "dpapi_encrypted_key": enc_res,
                                    "encryption": "WIN32_DPAPI" if enc_res.startswith("dpapi:v1:") else "BASE64",
                                    "updated_at": payload.get("updated_at") or 0,
                                }
                        if self.kv_repo.get_config(cfg_key) is None:
                            self.kv_repo.set_config(cfg_key, payload)
                        count += 1
                        if cleanup and self.kv_repo.get_config(cfg_key) is not None:
                            fpath.unlink(missing_ok=True)
                except Exception as exc:
                    logger.warning("Falha ao migrar configuração '%s': %s", filename, exc)

        presets_file = data_dir / "fx_chain_presets.json"
        if presets_file.exists() and presets_file.is_file():
            try:
                raw_list = json.loads(presets_file.read_text(encoding="utf-8"))
                if isinstance(raw_list, list):
                    existing = self.kv_repo.list_user_fx_presets()
                    if not existing and raw_list:
                        self.kv_repo.replace_user_fx_presets(raw_list)
                    count += 1
                    if cleanup:
                        presets_file.unlink(missing_ok=True)
            except Exception as exc:
                logger.warning("Falha ao migrar presets FX '%s': %s", presets_file.name, exc)

        drafts_file = data_dir / "ui_drafts.json"
        if drafts_file.exists() and drafts_file.is_file():
            try:
                raw_drafts = json.loads(drafts_file.read_text(encoding="utf-8"))
                if isinstance(raw_drafts, dict):
                    for k, v in raw_drafts.items():
                        if k and v is not None:
                            self.kv_repo.set_draft(str(k), str(v))
                    count += 1
                    if cleanup:
                        drafts_file.unlink(missing_ok=True)
            except Exception as exc:
                logger.warning("Falha ao migrar rascunhos UI '%s': %s", drafts_file.name, exc)

        return count

    def _migrate_elevenlabs_cache(self, cleanup: bool) -> int:
        cache_dir = self.base_dir / "assets" / "elevenlabs_cache"
        if not cache_dir.exists():
            return 0
        json_files: List[Path] = [p for p in cache_dir.glob("*.json") if p.is_file()]
        if not json_files:
            return 0

        rows_to_insert = []
        valid_paths: List[Path] = []
        for meta_path in json_files:
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                if not isinstance(meta, dict):
                    continue
                cache_key = meta_path.stem
                is_offline = 1 if (cache_key.startswith("offline_") or meta.get("used_offline_fallback")) else 0
                words = meta.get("words") or []
                norm_text = " ".join(str(w.get("text", "")) for w in words).strip().lower()
                mtime = meta_path.stat().st_mtime
                rows_to_insert.append(
                    (
                        cache_key,
                        str(meta.get("cache_hash") or cache_key.replace("offline_", "")),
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
                        float(mtime),
                    )
                )
                valid_paths.append(meta_path)
            except Exception as exc:
                logger.warning("Falha ao migrar cache ElevenLabs '%s': %s", meta_path.name, exc)
                continue

        if rows_to_insert:
            with self.conn_mgr.connection() as conn:
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO elevenlabs_cache_meta (
                        cache_key, cache_hash, is_offline, kind, speaker, voice_id,
                        voice_name, model_id, emotion_cue, norm_text, duration_ms,
                        words_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    rows_to_insert,
                )
            if cleanup:
                for p in valid_paths:
                    p.unlink(missing_ok=True)
        return len(valid_paths)

    def _cleanup_orphan_tmp_files(self) -> None:
        for sub in ("data", "projects"):
            d = self.base_dir / sub
            if d.exists():
                for tmp in d.glob("*.tmp"):
                    tmp.unlink(missing_ok=True)
