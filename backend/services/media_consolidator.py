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

import hashlib
import json
import os
import re
import shutil
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from backend.models.project import ProjectModel


def _slugify_title(text: str) -> str:
    norm = unicodedata.normalize("NFKD", text or "projeto")
    clean = "".join(c for c in norm if not unicodedata.combining(c)).lower()
    slug = re.sub(r"[^a-z0-9_-]+", "_", clean).strip("_")
    return slug or "projeto"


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

    def consolidate_project_media(
        self,
        project: ProjectModel,
        target_media_dir: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """Copia todas as mídias referenciadas pelo projeto para `projects/<slug>_media/`."""
        slug = _slugify_title(project.title or project.id)
        media_dir = (target_media_dir or (self.projects_dir / f"{slug}_media")).resolve()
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
                copied_map[src_key] = str(src)
                return str(src)
            dest_name = f"{prefix}_{src.name}" if not src.name.startswith(prefix) else src.name
            dest = media_dir / dest_name
            if dest.exists() and dest.resolve() != src.resolve():
                stem_hash = hashlib.sha1(src_key.encode("utf-8")).hexdigest()[:8]
                dest = media_dir / f"{dest.stem}_{stem_hash}{dest.suffix}"
            shutil.copy2(str(src), str(dest))
            copied_map[src_key] = str(dest)
            copied_count += 1
            return str(dest)

        for act in project.acts:
            for scene in act.scenes:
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

        spoken = (
            f"Projeto consolidado com sucesso: {copied_count} arquivos de áudio copiados para "
            f"a pasta {media_dir.name}."
        )
        return {
            "ok": True,
            "media_dir": str(media_dir),
            "copied_count": copied_count,
            "spoken": spoken,
        }

    def _collect_paths_from_project_dict(self, data: Dict[str, Any], out_names: Set[str]) -> None:
        for act in data.get("acts") or []:
            for sc in act.get("scenes") or []:
                for ln in sc.get("lines") or []:
                    ap = ln.get("audio_path")
                    if ap:
                        out_names.add(Path(str(ap)).name.lower())
                    for trk in ln.get("voice_tracks") or []:
                        tp = trk.get("audio_file_path") or trk.get("audio_path")
                        if tp:
                            out_names.add(Path(str(tp)).name.lower())
                        up = trk.get("unaligned_audio_path")
                        if up:
                            out_names.add(Path(str(up)).name.lower())
                for ev in sc.get("scene_events") or []:
                    ep = ev.get("asset_path")
                    if ep:
                        out_names.add(Path(str(ep)).name.lower())

    def purge_orphan_takes(
        self,
        active_project: Optional[ProjectModel] = None,
        undo_stack: Optional[List[Dict[str, Any]]] = None,
        redo_stack: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """Remove de `assets/audio/` apenas os takes órfãos não referenciados por nenhum projeto ou Undo."""
        if not self.audio_dir.exists():
            return {
                "ok": True,
                "removed_count": 0,
                "freed_bytes": 0,
                "spoken": "Pasta de takes vazia. Nenhum arquivo órfão para limpar.",
            }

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
                except Exception:
                    continue

        local_db = self.base_dir / "data" / "echosphere.db"
        db_env = os.environ.get("ECHOSPHERE_WORKER_DB_PATH", "").strip()
        is_repo_root = self.base_dir.resolve() == Path(__file__).resolve().parent.parent.parent
        db_path = Path(db_env) if (db_env and is_repo_root) else local_db
        if db_path.exists():
            try:
                import contextlib
                import sqlite3
                with contextlib.closing(sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)) as conn:
                    for row in conn.execute("SELECT audio_path, voice_tracks_json FROM dialogue_lines"):
                        ap = row[0]
                        if ap:
                            referenced_filenames.add(Path(str(ap)).name.lower())
                        trks_raw = row[1]
                        if trks_raw:
                            try:
                                trk_list = json.loads(trks_raw)
                                if isinstance(trk_list, list):
                                    for t in trk_list:
                                        p = t.get("audio_file_path") or t.get("audio_path")
                                        if p:
                                            referenced_filenames.add(Path(str(p)).name.lower())
                                        up = t.get("unaligned_audio_path")
                                        if up:
                                            referenced_filenames.add(Path(str(up)).name.lower())
                            except Exception:
                                pass
                    for row in conn.execute("SELECT asset_path FROM scene_events WHERE asset_path IS NOT NULL"):
                        if row[0]:
                            referenced_filenames.add(Path(str(row[0])).name.lower())
                    for row in conn.execute("SELECT payload_json FROM project_snapshots WHERE payload_json IS NOT NULL"):
                        if row[0]:
                            try:
                                snap_dict = json.loads(row[0])
                                if isinstance(snap_dict, dict):
                                    payload_proj = snap_dict.get("project", snap_dict) if "acts" not in snap_dict else snap_dict
                                    if isinstance(payload_proj, dict):
                                        self._collect_paths_from_project_dict(payload_proj, referenced_filenames)
                            except Exception:
                                pass
            except Exception:
                pass

        removed_count = 0
        freed_bytes = 0
        for wav in sorted(self.audio_dir.glob("*.wav")):
            stem_low = wav.name.lower()
            if not (stem_low.startswith("take_") or stem_low.startswith("import_")):
                continue
            if stem_low in referenced_filenames:
                continue
            try:
                sz = wav.stat().st_size
                wav.unlink()
                removed_count += 1
                freed_bytes += sz
            except OSError:
                continue

        mb = freed_bytes / (1024.0 * 1024.0)
        spoken = (
            f"Limpeza concluída: {removed_count} takes órfãos removidos ({mb:.2f} MB liberados)."
            if removed_count > 0
            else "Nenhum take órfão encontrado em assets/audio."
        )
        return {
            "ok": True,
            "removed_count": removed_count,
            "freed_bytes": freed_bytes,
            "spoken": spoken,
        }
