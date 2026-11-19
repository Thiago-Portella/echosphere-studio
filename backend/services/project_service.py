# Role: service
"""Serviço de Armazenamento e Gerenciamento de Projetos do Echosphere Studio sobre SQLite (`data/echosphere.db`)."""

from __future__ import annotations

import logging
import os
import shutil
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from backend.models.project import (
    AccessibilitySettings,
    Act,
    DialogueLine,
    DuckingProfile,
    ProjectModel,
    Scene,
    SpatialPreset,
    StemBusConfig,
    StemLayer,
    VoiceCastMember,
    WordToken,
)
from backend.storage import (
    JsonToSqliteMigrator,
    SqliteAppKvRepository,
    SqliteConnectionManager,
    SqliteProjectRepository,
    SqliteSnapshotRepository,
    compute_structural_hash,
    slugify_project_title,
)

if TYPE_CHECKING:
    from backend.services.agent_telemetry import AgentTelemetryService
    from backend.services.demo_generator import DemoAssetGenerator

logger = logging.getLogger(__name__)


def slugify(text: str) -> str:
    """Gera um slug ASCII limpo para identificadores de projeto."""
    return slugify_project_title(text)


class ProjectStorageService:
    """Orquestra persistência relacional de projetos, backups rotativos e exportação/importação sob demanda."""

    AUTOSAVE_MODES: List[Dict[str, Any]] = [
        {
            "id": "IMMEDIATE",
            "enabled": True,
            "interval_sec": 0,
            "label": "Ativo: Contínuo (a cada alteração)",
            "description": "Salva automaticamente a cada edição, ajuste de mixer/plugin e movimento de cursor (debounce de 1.2s)",
        },
        {
            "id": "INTERVAL_15S",
            "enabled": True,
            "interval_sec": 15,
            "label": "Ativo: A cada 15 segundos",
            "description": "Salva alterações e sincroniza a posição do cursor a cada 15 segundos",
        },
        {
            "id": "INTERVAL_30S",
            "enabled": True,
            "interval_sec": 30,
            "label": "Ativo: A cada 30 segundos",
            "description": "Salva alterações e sincroniza a posição do cursor a cada 30 segundos",
        },
        {
            "id": "INTERVAL_60S",
            "enabled": True,
            "interval_sec": 60,
            "label": "Ativo: A cada 1 minuto (60s)",
            "description": "Salva alterações e sincroniza a posição do cursor a cada 60 segundos",
        },
        {
            "id": "INTERVAL_120S",
            "enabled": True,
            "interval_sec": 120,
            "label": "Ativo: A cada 2 minutos (120s)",
            "description": "Salva alterações e sincroniza a posição do cursor a cada 120 segundos",
        },
        {
            "id": "OFF",
            "enabled": False,
            "interval_sec": 0,
            "label": "Desativado (somente manual Ctrl+S)",
            "description": "Desativa o salvamento automático; use Ctrl+S ou /salvar para gravar manualmente",
        },
    ]

    def __init__(
        self,
        base_dir: Path,
        telemetry: Optional[AgentTelemetryService] = None,
        demo_gen: Optional[DemoAssetGenerator] = None,
        conn_mgr: Optional[SqliteConnectionManager] = None,
    ) -> None:
        self.base_dir = base_dir
        if telemetry is None:
            from backend.services.agent_telemetry import AgentTelemetryService as _TelemetrySvc
            telemetry = _TelemetrySvc(base_dir)
        if demo_gen is None:
            from backend.services.demo_generator import DemoAssetGenerator as _DemoGen
            demo_gen = _DemoGen(base_dir)
        self.telemetry = telemetry
        self.demo_gen = demo_gen
        self.projects_dir = base_dir / "projects"
        self.data_dir = base_dir / "data"
        self.backups_dir = self.data_dir / "autosave_backups"
        self.last_project_file = self.data_dir / "last_project.json"
        self._lock = threading.RLock()

        self.projects_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)

        env_db = os.environ.get("ECHOSPHERE_WORKER_DB_PATH", "").strip()
        default_root_data = Path(__file__).resolve().parent.parent.parent / "data"
        db_target = Path(env_db) if (env_db and self.data_dir.resolve() == default_root_data.resolve()) else (self.data_dir / "echosphere.db")
        self.conn_mgr = conn_mgr or SqliteConnectionManager(db_target)
        self.project_repo = SqliteProjectRepository(self.conn_mgr)
        self.snapshot_repo = SqliteSnapshotRepository(self.conn_mgr)
        self.kv_repo = SqliteAppKvRepository(self.conn_mgr)
        self.migrator = JsonToSqliteMigrator(base_dir, self.conn_mgr)
        self.migrator.migrate_all(cleanup_legacy_files=True)

        self.current_project_path: Optional[Path] = None
        self.last_auto_save_at: Optional[float] = None
        self.auto_save_count: int = 0

    def _virtual_project_path(self, slug: str) -> Path:
        clean_slug = slug.replace(".echo.json", "").strip() or "projeto"
        return (self.projects_dir / f"{clean_slug}.echo.json").resolve()

    def _quarantine_conflict_file(
        self,
        src_path: Path,
        reason: str,
        project_id: Optional[str] = None,
        slug: Optional[str] = None,
    ) -> Path:
        quarantine_dir = self.projects_dir / "_quarantine_conflicts"
        quarantine_dir.mkdir(parents=True, exist_ok=True)
        dest = quarantine_dir / src_path.name
        if dest.exists():
            ts_ms = int(time.time() * 1000)
            if src_path.name.endswith(".echo.json"):
                stem, suffix = src_path.name[: -len(".echo.json")], ".echo.json"
            else:
                stem, suffix = src_path.stem, src_path.suffix
            dest = quarantine_dir / f"{stem}_{ts_ms}{suffix}"
            counter = 2
            while dest.exists():
                dest = quarantine_dir / f"{stem}_{ts_ms}_{counter}{suffix}"
                counter += 1
        shutil.move(str(src_path), str(dest))
        msg = f"Conflito na ingestão de '{src_path.name}' ({reason}); arquivo movido para '{dest.name}'."
        logger.warning(msg)
        self.telemetry.record_event({
            "category": "PROJECT_INGEST_CONFLICT",
            "source": "BACKEND",
            "active_panel": "SCRIPT",
            "cursor_ms": 0,
            "summary": msg,
            "details": {
                "source_file": src_path.name,
                "quarantine_path": str(dest),
                "reason": reason,
                "project_id": project_id,
                "slug": slug,
            },
        })
        return dest

    def _ingest_stray_json_projects(self) -> None:
        """Importa arquivos `.echo.json` inéditos em `projects/` preservando conflitos em quarentena."""
        if not self.projects_dir.exists():
            return
        for p in sorted(self.projects_dir.glob("*.echo.json")):
            if not p.is_file():
                continue
            try:
                slug_cand = p.name[: -len(".echo.json")]
                if self.project_repo.project_exists_exact(slug=slug_cand):
                    self._quarantine_conflict_file(p, "slug já existente no banco SQLite", slug=slug_cand)
                    continue
                raw = p.read_text(encoding="utf-8")
                proj = ProjectModel.model_validate_json(raw)
                self.clear_legacy_acoustic_markers(proj)
                if proj.id == "proj-echosphere-demo" or self.project_repo.project_exists_exact(project_id=proj.id):
                    self._quarantine_conflict_file(
                        p, "project_id já existente ou reservado", project_id=proj.id, slug=slug_cand
                    )
                    continue
                mtime = p.stat().st_mtime
                saved_slug = self.project_repo.save_project(proj, slug=slug_cand, modified_at=mtime)
                verified = self.project_repo.load_project_exact(proj.id)
                if verified is not None and verified[0].id == proj.id and saved_slug:
                    p.unlink(missing_ok=True)
                else:
                    msg = f"Persistência não confirmada para '{p.name}'; arquivo mantido em projects/."
                    logger.warning(msg)
                    self.telemetry.record_event({
                        "category": "PROJECT_INGEST_WARNING",
                        "source": "BACKEND",
                        "active_panel": "SCRIPT",
                        "cursor_ms": 0,
                        "summary": msg,
                        "details": {"source_file": p.name, "project_id": proj.id},
                    })
            except Exception as exc:
                msg = f"Falha ao ingerir arquivo solto '{p.name}': {exc}"
                logger.warning(msg)
                self.telemetry.record_event({
                    "category": "PROJECT_INGEST_WARNING",
                    "source": "BACKEND",
                    "active_panel": "SCRIPT",
                    "cursor_ms": 0,
                    "summary": msg,
                    "details": {"source_file": p.name, "error": str(exc)},
                })
                continue

    def save_last_project_pointer(self, project: ProjectModel, file_path: Optional[Path] = None) -> None:
        with self._lock:
            if file_path is None or project.id == "proj-echosphere-demo":
                existing = self.load_last_project_pointer()
                if (
                    existing
                    and isinstance(existing.get("project_id"), str)
                    and existing["project_id"] != "proj-echosphere-demo"
                ):
                    loaded = self.project_repo.load_project_exact(existing["project_id"])
                    if loaded is not None:
                        return
                recent = self.find_most_recent_saved_project()
                if recent is not None:
                    project, file_path = recent

            rel_path = None
            slug = None
            if file_path:
                slug = file_path.name.replace(".echo.json", "")
                try:
                    rel_path = str(file_path.relative_to(self.base_dir)).replace("\\", "/")
                except ValueError:
                    rel_path = f"projects/{slug}.echo.json"

            self.kv_repo.set_config(
                "last_project",
                {
                    "project_id": project.id,
                    "project_title": project.title,
                    "project_slug": slug,
                    "project_file": rel_path,
                    "updated_at": int(time.time()),
                },
            )

    def load_last_project_pointer(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            if self.last_project_file.exists():
                self.migrator._migrate_configs_and_drafts(cleanup=True)
            return self.kv_repo.get_config("last_project")

    @staticmethod
    def clear_legacy_acoustic_markers(project: ProjectModel) -> None:
        for act in getattr(project, "acts", []) or []:
            for sc in getattr(act, "scenes", []) or []:
                for ln in getattr(sc, "lines", []) or []:
                    if getattr(ln, "acoustic_markers", None):
                        ln.acoustic_markers = []

    def find_most_recent_saved_project(self) -> Optional[Tuple[ProjectModel, Path]]:
        with self._lock:
            self._ingest_stray_json_projects()
            res = self.project_repo.get_most_recent_project()
            if res is None:
                return None
            proj, slug, _ = res
            self.clear_legacy_acoustic_markers(proj)
            return proj, self._virtual_project_path(slug)

    def restore_last_project(self) -> Tuple[ProjectModel, Optional[Path]]:
        with self._lock:
            self._ingest_stray_json_projects()
            pointer = self.load_last_project_pointer()
            if pointer and isinstance(pointer, dict):
                target = (
                    pointer.get("project_slug")
                    or pointer.get("project_id")
                    or pointer.get("project_file")
                )
                if isinstance(target, str) and target.strip() and pointer.get("project_id") != "proj-echosphere-demo":
                    loaded = self.project_repo.load_project_exact(target.strip())
                    if loaded is not None and loaded[0].id != "proj-echosphere-demo":
                        proj, slug = loaded
                        self.clear_legacy_acoustic_markers(proj)
                        vpath = self._virtual_project_path(slug)
                        self.current_project_path = vpath
                        return proj, vpath

            recent = self.find_most_recent_saved_project()
            if recent is not None:
                proj, vpath = recent
                self.current_project_path = vpath
                self.save_last_project_pointer(proj, vpath)
                return proj, vpath

            demo = self.demo_gen.ensure_demo_assets_and_project()
            self.current_project_path = None
            self.save_last_project_pointer(demo, None)
            return demo, None

    def create_new_project(
        self,
        title: str,
        current_settings: Optional[AccessibilitySettings] = None,
    ) -> Tuple[ProjectModel, Path, str]:
        clean_title = title.strip() or "Novo Projeto"
        with self._lock:
            self._ingest_stray_json_projects()
            slug = self.project_repo.allocate_unique_slug(clean_title)
            vpath = self._virtual_project_path(slug)
            proj_id = f"proj-{slug}"

            w1 = WordToken(id="line-1-w-1", text="Início", start_ms=0, end_ms=450, confidence=1.0, deleted=False)
            w2 = WordToken(id="line-1-w-2", text="da", start_ms=450, end_ms=700, confidence=1.0, deleted=False)
            w3 = WordToken(id="line-1-w-3", text="história.", start_ms=700, end_ms=1300, confidence=1.0, deleted=False)

            line1 = DialogueLine(
                id="line-1", speaker="NARRADOR", text="Início da história.",
                start_ms=0, end_ms=1300, gain_db=0.0, pan=0.0,
                spatial_preset=SpatialPreset.CENTER_CLOSE, emotion_cue="NEUTRO",
                generation_source="NEW_PROJECT", words=[w1, w2, w3], acoustic_markers=[],
            )
            scene1 = Scene(
                id="scene-1", title="Cena 1", description="",
                environment_preset="Quarto Neutro", crossfade_ms=1200,
                lines=[line1], scene_events=[],
            )
            act1 = Act(id="act-1", title="Ato I", scenes=[scene1])
            stems = {
                StemLayer.VOICES: StemBusConfig(
                    layer=StemLayer.VOICES, name="Camada 1: Vozes e Diálogo",
                    gain_db=0.0, pan=0.0, ducking=DuckingProfile(enabled=False), fx_chain=[],
                ),
                StemLayer.SFX: StemBusConfig(
                    layer=StemLayer.SFX, name="Camada 2: Foley e Efeitos Sonoros (SFX)",
                    gain_db=-2.0, pan=0.0, ducking=DuckingProfile(enabled=False), fx_chain=[],
                ),
                StemLayer.AMBIENCE: StemBusConfig(
                    layer=StemLayer.AMBIENCE, name="Camada 3: Ambiência Contínua de Cena",
                    gain_db=-14.0, pan=0.0,
                    ducking=DuckingProfile(enabled=True, threshold_db=-30.0, reduction_db=-6.0, spectral_voice_priority=True),
                    fx_chain=[],
                ),
                StemLayer.MUSIC: StemBusConfig(
                    layer=StemLayer.MUSIC, name="Camada 4: Música e Trilha Emocional",
                    gain_db=-12.0, pan=0.0,
                    ducking=DuckingProfile(enabled=True, threshold_db=-28.0, reduction_db=-11.0, attack_ms=35, release_ms=400, spectral_voice_priority=True),
                    fx_chain=[],
                ),
            }
            voice_cast = {
                "NARRADOR": VoiceCastMember(
                    speaker="NARRADOR", voice_id="JBFqnCBsd6RMkjVDRZzb",
                    voice_name="George (Narrador Barítono Cinematográfico)",
                    description="Voz firme, quente e pausada para narração de histórias",
                    stability=0.55, similarity_boost=0.80, style=0.30,
                )
            }
            settings = current_settings.model_copy() if current_settings else AccessibilitySettings()
            project = ProjectModel(
                id=proj_id, title=clean_title, sample_rate=44100, target_lufs=-16.0,
                cursor_ms=0, is_playing=False, selected_act_id="act-1",
                selected_scene_id="scene-1", selected_line_id="line-1",
                selected_word_id="line-1-w-1", acts=[act1], stems=stems,
                voice_cast=voice_cast, settings=settings,
            )

            self.project_repo.save_project(project, slug=slug)
            self.current_project_path = vpath
            self.save_last_project_pointer(project, vpath)
            self._create_rotational_backup(project, vpath, reason="PROJECT_CREATED")

        spoken = f"Novo projeto '{clean_title}' criado. Cena 1, Fala 1 pronta para edição."
        self.telemetry.record_event({
            "category": "PROJECT_CREATED", "source": "BACKEND", "active_panel": "SCRIPT",
            "cursor_ms": 0, "summary": spoken,
            "details": {"project_id": proj_id, "title": clean_title, "filename": vpath.name, "file_path": str(vpath)},
        })
        return project, vpath, spoken

    def _resolve_autosave_mode_info(self, project: ProjectModel) -> Dict[str, Any]:
        if not project.settings.auto_save_enabled:
            return self.AUTOSAVE_MODES[-1]
        interval = int(project.settings.auto_save_interval_sec or 0)
        for m in self.AUTOSAVE_MODES:
            if m["enabled"] and m["interval_sec"] == interval:
                return m
        return self.AUTOSAVE_MODES[0]

    def _prune_orphan_backups(self) -> None:
        with self._lock:
            metas = self.project_repo.list_projects_metadata()
            valid_slugs = {str(r["slug"]) for r in metas}
            valid_project_ids = {str(r["id"]) for r in metas}
            self.snapshot_repo.prune_orphan_backups(valid_slugs, valid_project_ids=valid_project_ids)

    def _compute_structural_hash(self, project: ProjectModel) -> str:
        return compute_structural_hash(project)

    def _create_rotational_backup(
        self,
        project: ProjectModel,
        target_path: Path,
        reason: str = "AUTO_SAVE",
    ) -> Optional[Path]:
        with self._lock:
            self._prune_orphan_backups()
            slug = target_path.name.replace(".echo.json", "")
            snap_id = self.snapshot_repo.create_rotational_backup(
                project=project,
                slug=slug,
                reason=reason,
                max_keep=int(project.settings.auto_save_max_backups or 10),
            )
            if snap_id is None:
                return None
            return self.backups_dir / slug / f"{snap_id}.echo.json"

    def save_project(
        self,
        project: ProjectModel,
        target_title: Optional[str] = None,
        is_auto_save: bool = False,
        reason: str = "MANUAL_SAVE",
    ) -> Tuple[Path, str]:
        with self._lock:
            old_id = project.id
            if target_title and target_title.strip():
                project.title = target_title.strip()
                new_slug = self.project_repo.allocate_unique_slug(
                    project.title,
                    exclude_project_id=None if project.id == "proj-echosphere-demo" else project.id,
                )
                if project.id == "proj-echosphere-demo":
                    project.id = f"proj-{new_slug}"
                self.current_project_path = self._virtual_project_path(new_slug)
            elif self.current_project_path is None:
                new_slug = self.project_repo.allocate_unique_slug(
                    project.title,
                    exclude_project_id=None if project.id == "proj-echosphere-demo" else project.id,
                )
                if project.id == "proj-echosphere-demo":
                    project.id = f"proj-{new_slug}"
                self.current_project_path = self._virtual_project_path(new_slug)
            else:
                new_slug = self.current_project_path.name.replace(".echo.json", "")

            # Se o identificador mudou de proj-echosphere-demo para um novo proj-<slug>, migra as pilhas de Undo/Redo
            if old_id == "proj-echosphere-demo" and project.id != "proj-echosphere-demo":
                try:
                    u_stack, r_stack = self.snapshot_repo.load_undo_redo_stacks(old_id)
                    if u_stack or r_stack:
                        self.snapshot_repo.save_undo_redo_stacks(
                            project.id, u_stack, r_stack, slug=new_slug
                        )
                except Exception as exc:
                    logger.warning("Falha ao migrar pilhas Undo/Redo de '%s' para '%s': %s", old_id, project.id, exc)

            # Em CURSOR_SYNC, preserva o modified_at anterior do banco de dados para não simular edição de conteúdo
            custom_mtime = None
            if reason == "CURSOR_SYNC":
                with self.conn_mgr.connection() as conn:
                    row = conn.execute(
                        "SELECT modified_at FROM projects WHERE id = ? OR slug = ?",
                        (project.id, new_slug),
                    ).fetchone()
                    if row is not None and row["modified_at"] is not None:
                        custom_mtime = float(row["modified_at"])

            saved_slug = self.project_repo.save_project(project, slug=new_slug, modified_at=custom_mtime)
            target_path = self._virtual_project_path(saved_slug)
            self.current_project_path = target_path
            self.save_last_project_pointer(project, target_path)

            if is_auto_save:
                self.last_auto_save_at = time.time()
                self.auto_save_count += 1
            if reason != "CURSOR_SYNC":
                self._create_rotational_backup(
                    project, target_path, reason="AUTO_SAVE" if is_auto_save else reason
                )

        spoken = (
            f"Projeto '{project.title}' auto-salvo."
            if is_auto_save
            else f"Projeto '{project.title}' salvo com sucesso."
        )
        self.telemetry.record_event({
            "category": "PROJECT_SAVED", "source": "BACKEND", "active_panel": "SCRIPT",
            "cursor_ms": project.cursor_ms, "summary": spoken,
            "details": {
                "project_id": project.id, "title": project.title,
                "filename": target_path.name, "file_path": str(target_path),
                "auto_save": is_auto_save, "reason": reason,
            },
        })
        return target_path, spoken

    def auto_save(
        self,
        project: ProjectModel,
        force: bool = False,
        reason: str = "STATE_MUTATION",
    ) -> Optional[Path]:
        if not force and not getattr(project.settings, "auto_save_enabled", True):
            return None
        if self.current_project_path is None and project.id == "proj-echosphere-demo":
            return None
        path, _ = self.save_project(project, is_auto_save=True, reason=reason)
        return path

    def list_backups(self, project: ProjectModel) -> List[Dict[str, Any]]:
        with self._lock:
            if self.backups_dir.exists() and any(self.backups_dir.rglob("bkp-*.echo.json")):
                self.migrator._migrate_backups(cleanup=True)
            self._prune_orphan_backups()
            slug = (
                self.current_project_path.name.replace(".echo.json", "")
                if self.current_project_path is not None
                else slugify(project.title)
            )
            items = self.snapshot_repo.list_backups(project.id, slug)
            for item in items:
                item["project_title"] = project.title
            return items

    def restore_backup(
        self,
        project: ProjectModel,
        target_backup: str = "latest",
        current_settings: Optional[AccessibilitySettings] = None,
        active_panel: str = "SETTINGS",
    ) -> Tuple[ProjectModel, Path, str]:
        with self._lock:
            backups = self.list_backups(project)
            if not backups:
                raise FileNotFoundError(
                    f"Nenhum ponto de restauração automático disponível para '{project.title}'."
                )
            chosen = None
            target_clean = (target_backup or "latest").strip()
            if target_clean.lower() in ("latest", "ultimo", "último", "recente", "1"):
                chosen = backups[0]
            else:
                try:
                    idx = int(target_clean) - 1
                    if 0 <= idx < len(backups):
                        chosen = backups[idx]
                except ValueError as exc:
                    logger.debug("Identificador de backup tratado como texto (%s): %s", target_clean, exc)
                if chosen is None:
                    for b in backups:
                        if target_clean in (b["backup_id"], b["filename"]) or target_clean.lower() in b["backup_id"].lower():
                            chosen = b
                            break
            if chosen is None:
                raise FileNotFoundError(f"Ponto de restauração '{target_clean}' não encontrado.")

            restored = self.snapshot_repo.load_backup_model(chosen["backup_id"])
            if restored is None:
                raise FileNotFoundError("Ponto de restauração não encontrado no banco SQLite.")
            self.clear_legacy_acoustic_markers(restored)

            if current_settings:
                if current_settings.agent_diagnostic_enabled:
                    restored.settings.agent_diagnostic_enabled = True
                restored.settings.elevenlabs_api_key_configured = current_settings.elevenlabs_api_key_configured
                restored.settings.auto_save_enabled = current_settings.auto_save_enabled
                restored.settings.auto_save_interval_sec = current_settings.auto_save_interval_sec

            path, _ = self.save_project(restored, is_auto_save=False, reason="BACKUP_RESTORE")
            spoken = (
                f"Ponto de restauração '{chosen['backup_id']}' restaurado em '{restored.title}' "
                f"({chosen['scene_count']} cenas, {chosen['line_count']} falas). Pressione Ctrl+Z se quiser desfazer."
            )
            self.telemetry.record_event({
                "category": "PROJECT_BACKUP_RESTORED", "source": "BACKEND", "active_panel": active_panel,
                "cursor_ms": restored.cursor_ms, "summary": spoken,
                "details": {
                    "backup_id": chosen["backup_id"], "project_id": restored.id,
                    "title": restored.title, "scene_count": chosen["scene_count"], "line_count": chosen["line_count"],
                },
            })
            return restored, path, spoken

    def update_autosave_config(
        self,
        project: ProjectModel,
        enabled: Optional[bool] = None,
        interval_sec: Optional[int] = None,
        mode: Optional[str] = None,
        direction: Optional[int] = None,
        max_backups: Optional[int] = None,
        active_panel: str = "SETTINGS",
    ) -> Dict[str, Any]:
        with self._lock:
            if max_backups is not None:
                project.settings.auto_save_max_backups = max(1, min(50, int(max_backups)))
            curr_mode = self._resolve_autosave_mode_info(project)
            curr_idx = next((i for i, m in enumerate(self.AUTOSAVE_MODES) if m["id"] == curr_mode["id"]), 0)

            target_mode = None
            if mode:
                mode_up = mode.strip().upper()
                target_mode = next((m for m in self.AUTOSAVE_MODES if m["id"] == mode_up), None)
            elif direction is not None and enabled is None and interval_sec is None:
                step = -1 if int(direction) < 0 else 1
                next_idx = (curr_idx + step + len(self.AUTOSAVE_MODES)) % len(self.AUTOSAVE_MODES)
                target_mode = self.AUTOSAVE_MODES[next_idx]
            elif enabled is not None or interval_sec is not None:
                new_enabled = bool(enabled) if enabled is not None else project.settings.auto_save_enabled
                new_interval = int(interval_sec) if interval_sec is not None else project.settings.auto_save_interval_sec
                if not new_enabled:
                    target_mode = self.AUTOSAVE_MODES[-1]
                else:
                    valid_intervals = [0, 15, 30, 60, 120]
                    closest = min(valid_intervals, key=lambda v: abs(v - max(0, new_interval)))
                    target_mode = next(
                        (m for m in self.AUTOSAVE_MODES if m["enabled"] and m["interval_sec"] == closest),
                        self.AUTOSAVE_MODES[0],
                    )
            else:
                target_mode = self.AUTOSAVE_MODES[(curr_idx + 1) % len(self.AUTOSAVE_MODES)]

            project.settings.auto_save_enabled = bool(target_mode["enabled"])
            project.settings.auto_save_interval_sec = int(target_mode["interval_sec"])
            if project.settings.auto_save_enabled:
                self.auto_save(project, force=True, reason="CONFIG_CHANGE")

            mode_idx = next((i for i, m in enumerate(self.AUTOSAVE_MODES) if m["id"] == target_mode["id"]), 0)
            spoken = f"Salvamento Automático: {target_mode['label']} ({mode_idx + 1} de {len(self.AUTOSAVE_MODES)})."
            self.telemetry.record_event({
                "category": "AUTOSAVE_CONFIG_UPDATED", "source": "BACKEND", "active_panel": active_panel,
                "cursor_ms": project.cursor_ms, "summary": spoken,
                "details": {
                    "mode_id": target_mode["id"], "auto_save_enabled": project.settings.auto_save_enabled,
                    "auto_save_interval_sec": project.settings.auto_save_interval_sec,
                    "auto_save_max_backups": project.settings.auto_save_max_backups,
                },
            })
            return {
                "ok": True, "mode": target_mode["id"], "mode_id": target_mode["id"],
                "mode_label": target_mode["label"], "enabled": project.settings.auto_save_enabled,
                "auto_save_enabled": project.settings.auto_save_enabled,
                "interval_sec": project.settings.auto_save_interval_sec,
                "auto_save_interval_sec": project.settings.auto_save_interval_sec,
                "max_backups": project.settings.auto_save_max_backups,
                "auto_save_max_backups": project.settings.auto_save_max_backups,
                "modes": self.AUTOSAVE_MODES, "spoken": spoken,
            }

    def get_autosave_status(self, project: ProjectModel, active_panel: str = "SETTINGS") -> Dict[str, Any]:
        with self._lock:
            mode_info = self._resolve_autosave_mode_info(project)
            backups = self.list_backups(project)
            is_demo_unsaved = self.current_project_path is None and project.id == "proj-echosphere-demo"
            if self.last_auto_save_at is not None:
                elapsed = max(0, int(time.time() - self.last_auto_save_at))
                last_str = f"há {elapsed}s" if elapsed < 60 else f"há {elapsed // 60} min"
            else:
                last_str = "nenhum nesta sessão"

            note = (
                "História Demo em memória (pressione Ctrl+S ou crie um novo projeto para gravar em disco)."
                if is_demo_unsaved
                else f"Último salvamento automático: {last_str}. {len(backups)} ponto(s) de restauração disponíveis."
            )
            spoken = f"Salvamento Automático ({mode_info['label']}). {note}"
            self.telemetry.record_event({
                "category": "AUTOSAVE_STATUS_QUERIED", "source": "BACKEND", "active_panel": active_panel,
                "cursor_ms": project.cursor_ms, "summary": spoken,
                "details": {
                    "mode_id": mode_info["id"], "auto_save_enabled": project.settings.auto_save_enabled,
                    "auto_save_interval_sec": project.settings.auto_save_interval_sec,
                    "backup_count": len(backups), "auto_save_count": self.auto_save_count,
                },
            })
            return {
                "ok": True, "mode": mode_info["id"], "mode_id": mode_info["id"],
                "mode_label": mode_info["label"], "enabled": project.settings.auto_save_enabled,
                "auto_save_enabled": project.settings.auto_save_enabled,
                "interval_sec": project.settings.auto_save_interval_sec,
                "auto_save_interval_sec": project.settings.auto_save_interval_sec,
                "max_backups": project.settings.auto_save_max_backups,
                "auto_save_max_backups": project.settings.auto_save_max_backups,
                "last_auto_save_at": self.last_auto_save_at, "auto_save_count": self.auto_save_count,
                "backup_count": len(backups), "backups": backups,
                "is_demo_unsaved": is_demo_unsaved, "modes": self.AUTOSAVE_MODES, "spoken": spoken,
            }

    def list_projects(self, active_project_id: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            self._ingest_stray_json_projects()
            items: List[Dict[str, Any]] = []
            curr_slug = (
                self.current_project_path.name.replace(".echo.json", "")
                if self.current_project_path
                else None
            )
            for row in self.project_repo.list_projects_metadata():
                p_id = str(row["id"])
                p_slug = str(row["slug"])
                is_active = (curr_slug is not None and p_slug == curr_slug) or (p_id == active_project_id)
                items.append({
                    "id": p_id,
                    "title": str(row["title"]),
                    "filename": f"{p_slug}.echo.json",
                    "slug": p_slug,
                    "scene_count": int(row["scene_count"]),
                    "line_count": int(row["line_count"]),
                    "modified_at": float(row["modified_at"]),
                    "is_active": is_active,
                    "is_demo": p_id == "proj-echosphere-demo",
                })

            if not any(item["is_demo"] for item in items):
                items.append({
                    "id": "proj-echosphere-demo",
                    "title": "O Mistério da Taverna do Corvo (História Demo)",
                    "filename": "demo",
                    "slug": "demo",
                    "scene_count": 2,
                    "line_count": 4,
                    "modified_at": 0.0,
                    "is_active": (active_project_id == "proj-echosphere-demo") or (self.current_project_path is None),
                    "is_demo": True,
                })

            self.telemetry.record_event({
                "category": "PROJECT_LISTED", "source": "BACKEND", "active_panel": "COMMAND_PALETTE",
                "cursor_ms": 0, "summary": f"{len(items)} projetos listados",
                "details": {"count": len(items)},
            })
            return items

    def open_project(
        self,
        target: str,
        current_settings: Optional[AccessibilitySettings] = None,
    ) -> Tuple[ProjectModel, Optional[Path], str]:
        with self._lock:
            self._ingest_stray_json_projects()
            target_clean = (target or "").strip()
            low = target_clean.lower()
            is_explicit_file = target_clean.endswith(".echo.json") or "/" in target_clean or "\\" in target_clean

            # Se o usuário passou um caminho explícito de arquivo externo .echo.json existente no disco, importa-o
            if is_explicit_file:
                ext_path = Path(target_clean) if Path(target_clean).is_absolute() else (self.projects_dir / target_clean)
                if ext_path.exists() and ext_path.is_file():
                    return self.import_project_from_json_file(ext_path, current_settings=current_settings)

            if not is_explicit_file and (
                low in ("demo", "proj-echosphere-demo", "o-misterio-da-taverna-do-corvo")
                or slugify(target_clean) in ("demo", "proj-echosphere-demo", "o-misterio-da-taverna-do-corvo")
            ):
                return self._open_builtin_demo(current_settings)

            loaded = self.project_repo.load_project(target_clean)
            if loaded is None:
                if low == "demo" or any(k in low for k in ("taverna", "corvo", "misterio", "mistério")):
                    return self._open_builtin_demo(current_settings)
                raise FileNotFoundError(f"Projeto '{target_clean}' não encontrado.")

            loaded_project, slug = loaded
            self.clear_legacy_acoustic_markers(loaded_project)

            if current_settings:
                if current_settings.agent_diagnostic_enabled:
                    loaded_project.settings.agent_diagnostic_enabled = True
                loaded_project.settings.elevenlabs_api_key_configured = current_settings.elevenlabs_api_key_configured
                loaded_project.settings.auto_save_enabled = current_settings.auto_save_enabled
                loaded_project.settings.auto_save_interval_sec = current_settings.auto_save_interval_sec

            vpath = self._virtual_project_path(slug)
            self.current_project_path = vpath
            self.save_last_project_pointer(loaded_project, vpath)
            self._prune_orphan_backups()

            spoken = f"Projeto '{loaded_project.title}' aberto com sucesso."
            self.telemetry.record_event({
                "category": "PROJECT_OPENED", "source": "BACKEND", "active_panel": "SCRIPT",
                "cursor_ms": 0, "summary": spoken,
                "details": {
                    "project_id": loaded_project.id, "title": loaded_project.title,
                    "filename": vpath.name, "file_path": str(vpath),
                },
            })
            return loaded_project, vpath, spoken

    def _open_builtin_demo(
        self,
        current_settings: Optional[AccessibilitySettings] = None,
    ) -> Tuple[ProjectModel, None, str]:
        demo = self.demo_gen.ensure_demo_assets_and_project()
        if current_settings:
            demo.settings = current_settings.model_copy()
        self.current_project_path = None
        self.save_last_project_pointer(demo, None)
        spoken = f"Projeto '{demo.title}' aberto com sucesso."
        self.telemetry.record_event({
            "category": "PROJECT_OPENED", "source": "BACKEND", "active_panel": "SCRIPT",
            "cursor_ms": 0, "summary": spoken,
            "details": {"project_id": demo.id, "title": demo.title, "filename": "demo"},
        })
        return demo, None, spoken

    def export_project_to_json_file(self, project: ProjectModel, target_file: Path) -> Path:
        """Exporta sob demanda o projeto atual para um arquivo `.echo.json` externo."""
        with self._lock:
            target_file.parent.mkdir(parents=True, exist_ok=True)
            target_file.write_text(project.model_dump_json(indent=2), encoding="utf-8")
            return target_file.resolve()

    def import_project_from_json_file(
        self,
        source_file: Path,
        current_settings: Optional[AccessibilitySettings] = None,
        cleanup_if_inside_projects_dir: bool = True,
    ) -> Tuple[ProjectModel, Path, str]:
        """Importa um arquivo `.echo.json` para `data/echosphere.db`."""
        with self._lock:
            try:
                raw = source_file.read_text(encoding="utf-8")
                loaded_project = ProjectModel.model_validate_json(raw)
                self.clear_legacy_acoustic_markers(loaded_project)
            except Exception as e:
                raise ValueError(
                    f"Arquivo de projeto '{source_file.name}' está corrompido ou em formato inválido: {e}"
                )
            slug = source_file.name.replace(".echo.json", "").replace(".json", "")
            mtime = source_file.stat().st_mtime if source_file.exists() else time.time()
            saved_slug = self.project_repo.save_project(loaded_project, slug=slug, modified_at=mtime)
            if cleanup_if_inside_projects_dir and source_file.resolve().is_relative_to(self.projects_dir.resolve()):
                source_file.unlink(missing_ok=True)
            if current_settings:
                if current_settings.agent_diagnostic_enabled:
                    loaded_project.settings.agent_diagnostic_enabled = True
                loaded_project.settings.elevenlabs_api_key_configured = current_settings.elevenlabs_api_key_configured
                loaded_project.settings.auto_save_enabled = current_settings.auto_save_enabled
                loaded_project.settings.auto_save_interval_sec = current_settings.auto_save_interval_sec

            vpath = self._virtual_project_path(saved_slug)
            self.current_project_path = vpath
            self.save_last_project_pointer(loaded_project, vpath)
            spoken = f"Projeto '{loaded_project.title}' aberto com sucesso."
            return loaded_project, vpath, spoken
