# Role: service
"""Serviço de Consolidação Autônoma de Mídias e Coleta de Lixo de Takes Órfãos (`MediaConsolidator`).

Responsabilidades:
1. `consolidate_project_media(project)`: copia todos os arquivos `.wav` ativos (falas, faixas vocais e
   eventos ancorados de SFX/Ambiência/Música) para uma pasta dedicada `projects/<slug>_media/` e atualiza
   os caminhos no `ProjectModel`, tornando o projeto 100% autônomo para backup ou migração.
2. `purge_orphan_takes(active_project, undo_stack, redo_stack)`: varre `assets/audio/` e remove apenas os
   arquivos temporários (`take_*.wav`, `import_*.wav`) que não estão referenciados pelo projeto ativo,
   pelas pilhas de Undo/Redo em memória, nem por nenhum arquivo `.echo.json` salvo em `projects/`.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import time
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from backend.models.project import ProjectModel

logger = logging.getLogger(__name__)


def _slugify_title(text: str) -> str:
    norm = unicodedata.normalize("NFKD", text or "projeto")
    clean = "".join(c for c in norm if not unicodedata.combining(c)).lower()
    slug = re.sub(r"[^a-z0-9_-]+", "_", clean).strip("_")
    return slug or "projeto"


def _sanitize_id_token(text: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", text or "proj").strip("_")
    return cleaned or "proj"


class MediaConsolidator:
    """Orquestrador de consolidação de pacotes de mídia e higiene de disco."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir).resolve()
        self.projects_dir = self.base_dir / "projects"
        self.audio_dir = self.base_dir / "assets" / "audio"

    def _resolve_existing(self, path_str: Optional[str]) -> Optional[Path]:
        if not path_str:
            return None
        p = Path(path_str)
        if not p.is_absolute():
            p = self.base_dir / p
        return p.resolve() if p.exists() else None

    def _to_stored_path(self, dest_path: Path) -> str:
        resolved = dest_path.resolve()
        try:
            return resolved.relative_to(self.base_dir).as_posix()
        except ValueError:
            return str(resolved)

    def consolidate_project_media(
        self,
        project: ProjectModel,
        target_media_dir: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """Copia todas as mídias referenciadas pelo projeto para `projects/<slug>_<id>_media/` com paths relativos."""
        slug = _slugify_title(project.title or project.id)
        pid_tok = _sanitize_id_token(project.id or "proj")
        media_dir = (target_media_dir or (self.projects_dir / f"{slug}_{pid_tok}_media")).resolve()
        media_dir.mkdir(parents=True, exist_ok=True)
        copied_map: Dict[str, str] = {}
        copied_count = 0

        def _copy_into_media(raw_path: Optional[str], prefix: str) -> Optional[str]:
            nonlocal copied_count
            src = self._resolve_existing(raw_path)
            if src is None:
                return raw_path
            src_key = str(src)
            if src_key in copied_map:
                return copied_map[src_key]
            if src.parent == media_dir:
                stored = self._to_stored_path(src)
                copied_map[src_key] = stored
                return stored
            dest_name = f"{prefix}_{src.name}" if not src.name.startswith(prefix) else src.name
            dest = media_dir / dest_name
            if dest.exists() and dest.resolve() != src.resolve():
                stem_hash = hashlib.sha1(src_key.encode("utf-8")).hexdigest()[:8]
                dest = media_dir / f"{dest.stem}_{stem_hash}{dest.suffix}"
            shutil.copy2(str(src), str(dest))
            stored = self._to_stored_path(dest)
            copied_map[src_key] = stored
            copied_count += 1
            return stored

        for act in project.acts:
            for scene in act.scenes:
                if getattr(scene, "custom_ir_path", None):
                    scene.custom_ir_path = _copy_into_media(scene.custom_ir_path, "ir")
                for line in scene.lines:
                    if line.audio_path:
                        line.audio_path = _copy_into_media(line.audio_path, "voice")
                    for trk in getattr(line, "voice_tracks", []) or []:
                        if trk.audio_file_path:
                            trk.audio_file_path = _copy_into_media(trk.audio_file_path, "voice")
                        if getattr(trk, "unaligned_audio_path", None):
                            trk.unaligned_audio_path = _copy_into_media(trk.unaligned_audio_path, "unaligned")
                for evt in scene.scene_events:
                    if evt.asset_path:
                        evt.asset_path = _copy_into_media(evt.asset_path, evt.layer.value.lower())

        spoken = f"Projeto consolidado com sucesso: {copied_count} arquivos de áudio copiados para {media_dir.name}."
        return {"ok": True, "media_dir": str(media_dir), "copied_count": copied_count, "spoken": spoken}

    def _collect_paths_from_project_dict(self, data: Dict[str, Any], out_names: Set[str]) -> None:
        for act in data.get("acts") or []:
            for sc in act.get("scenes") or []:
                if sc.get("custom_ir_path"):
                    out_names.add(Path(str(sc["custom_ir_path"])).name.lower())
                for ln in sc.get("lines") or []:
                    if ln.get("audio_path"):
                        out_names.add(Path(str(ln["audio_path"])).name.lower())
                    for trk in ln.get("voice_tracks") or []:
                        for k in ("audio_file_path", "audio_path", "unaligned_audio_path"):
                            if trk.get(k):
                                out_names.add(Path(str(trk[k])).name.lower())
                for ev in sc.get("scene_events") or []:
                    if ev.get("asset_path"):
                        out_names.add(Path(str(ev["asset_path"])).name.lower())

    @staticmethod
    def _build_readonly_uri(db_path: Path) -> str:
        resolved = db_path.resolve()
        has_sidecar = Path(f"{resolved}-wal").exists() or Path(f"{resolved}-shm").exists()
        # Evita criação de sidecars -wal/-shm órfãos quando nenhum escritor WAL está ativo.
        return f"{resolved.as_uri()}?mode=ro" if has_sidecar else f"{resolved.as_uri()}?mode=ro&immutable=1"

    def _collect_sqlite_references(self, db_path: Path, out_names: Set[str]) -> None:
        db_uri = self._build_readonly_uri(db_path)
        with contextlib.closing(sqlite3.connect(db_uri, uri=True, timeout=5.0)) as conn:
            for (stems_raw,) in conn.execute("SELECT stems_json FROM projects WHERE stems_json IS NOT NULL"):
                stems_obj = json.loads(stems_raw) if stems_raw else {}
                sc_ext = stems_obj.get("__scene_acoustics__") if isinstance(stems_obj, dict) else None
                if isinstance(sc_ext, dict):
                    for sc_meta in sc_ext.values():
                        if isinstance(sc_meta, dict) and sc_meta.get("custom_ir_path"):
                            out_names.add(Path(str(sc_meta["custom_ir_path"])).name.lower())
            for ap, trks_raw in conn.execute("SELECT audio_path, voice_tracks_json FROM dialogue_lines"):
                if ap:
                    out_names.add(Path(str(ap)).name.lower())
                if trks_raw:
                    for t in (json.loads(trks_raw) or []):
                        if isinstance(t, dict):
                            for k in ("audio_file_path", "audio_path", "unaligned_audio_path"):
                                if t.get(k):
                                    out_names.add(Path(str(t[k])).name.lower())
            for (ev_p,) in conn.execute("SELECT asset_path FROM scene_events WHERE asset_path IS NOT NULL"):
                if ev_p:
                    out_names.add(Path(str(ev_p)).name.lower())
            for (snap_raw,) in conn.execute("SELECT payload_json FROM project_snapshots WHERE payload_json IS NOT NULL"):
                if snap_raw:
                    snap_dict = json.loads(snap_raw)
                    if isinstance(snap_dict, dict):
                        proj_dict = snap_dict.get("project", snap_dict) if "acts" not in snap_dict else snap_dict
                        if isinstance(proj_dict, dict):
                            self._collect_paths_from_project_dict(proj_dict, out_names)

    def purge_orphan_takes(
        self,
        active_project: Optional[ProjectModel] = None,
        undo_stack: Optional[List[Dict[str, Any]]] = None,
        redo_stack: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """Move para `assets/audio/_trash_orphans/<ts>/` takes não referenciados por projeto, Undo ou SQLite."""
        if not self.audio_dir.exists():
            return {"ok": True, "removed_count": 0, "freed_bytes": 0, "spoken": "Pasta de takes vazia. Nenhum arquivo órfão para limpar."}

        referenced_filenames: Set[str] = set()
        if active_project is not None:
            self._collect_paths_from_project_dict(active_project.model_dump(), referenced_filenames)
        for entry in (undo_stack or []) + (redo_stack or []):
            snap = entry.get("snapshot") if isinstance(entry, dict) else None
            if isinstance(snap, dict):
                self._collect_paths_from_project_dict(snap, referenced_filenames)
        if self.projects_dir.exists():
            for echo_file in self.projects_dir.rglob("*.echo.json"):
                try:
                    raw = json.loads(echo_file.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        self._collect_paths_from_project_dict(raw, referenced_filenames)
                except Exception as exc:
                    logger.warning("Ignorando arquivo JSON inválido durante limpeza (%s): %s", echo_file, exc)

        local_db = self.base_dir / "data" / "echosphere.db"
        db_env = os.environ.get("ECHOSPHERE_WORKER_DB_PATH", "").strip()
        is_repo_root = self.base_dir.resolve() == Path(__file__).resolve().parent.parent.parent
        db_path = Path(db_env) if (db_env and is_repo_root) else local_db
        if db_path.exists():
            try:
                self._collect_sqlite_references(db_path, referenced_filenames)
            except Exception as exc:
                logger.warning("Limpeza abortada por erro ao ler SQLite (%s): %s", db_path, exc)
                return {
                    "ok": False,
                    "removed_count": 0,
                    "freed_bytes": 0,
                    "error": str(exc),
                    "spoken": f"Limpeza abortada por segurança: erro ao ler banco SQLite ({exc}).",
                }

        trash_dir: Optional[Path] = None
        ts_label = time.strftime("%Y%m%d_%H%M%S")
        removed_count, freed_bytes = 0, 0
        for wav in sorted(self.audio_dir.glob("*.wav")):
            stem_low = wav.name.lower()
            if not wav.is_file() or not (stem_low.startswith("take_") or stem_low.startswith("import_")) or stem_low in referenced_filenames:
                continue
            try:
                sz = wav.stat().st_size
                if trash_dir is None:
                    trash_dir = self.audio_dir / "_trash_orphans" / ts_label
                    trash_dir.mkdir(parents=True, exist_ok=True)
                dest = trash_dir / wav.name
                if dest.exists():
                    dest = trash_dir / f"{wav.stem}_{time.time_ns()}{wav.suffix}"
                shutil.move(str(wav), str(dest))
                removed_count += 1
                freed_bytes += sz
            except OSError as exc:
                logger.warning("Falha ao mover take órfão '%s' para lixeira: %s", wav, exc)

        mb = freed_bytes / (1024.0 * 1024.0)
        spoken = (
            f"Limpeza concluída: {removed_count} takes órfãos movidos para a lixeira ({mb:.2f} MB)."
            if removed_count > 0
            else "Nenhum take órfão encontrado em assets/audio."
        )
        out: Dict[str, Any] = {"ok": True, "removed_count": removed_count, "freed_bytes": freed_bytes, "spoken": spoken}
        if trash_dir is not None:
            out["trash_dir"] = str(trash_dir)
        return out
