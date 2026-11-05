from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
import unicodedata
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

if TYPE_CHECKING:
    from backend.services.agent_telemetry import AgentTelemetryService
    from backend.services.demo_generator import DemoAssetGenerator


def slugify(text: str) -> str:
    """Gera um slug limpo para nomes de arquivo .echo.json."""
    normalized = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    cleaned = re.sub(r"[^\w\s-]", "", normalized.lower()).strip()
    slug = re.sub(r"[-\s]+", "-", cleaned).strip("-_")
    return slug or "projeto"


class ProjectStorageService:
    """
    Serviço de Armazenamento e Gerenciamento de Projetos do Echosphere Studio.
    Responsável por:
    - Persistência de projetos em projects/<slug>.echo.json
    - Rastreamento do projeto ativo em data/last_project.json
    - Auto-save automático em mutações de estado
    - Restauração no startup (com hidratação de cache ElevenLabs)
    - Criação de novos projetos limpos (Ato I, Cena 1, Fala 1)
    - Listagem e chaveamento de projetos (incluindo História Demo)
    - Registro de telemetria diagnóstica (PROJECT_CREATED, PROJECT_SAVED, PROJECT_OPENED, PROJECT_LISTED)
    """

    def __init__(
        self,
        base_dir: Path,
        telemetry: AgentTelemetryService,
        demo_gen: DemoAssetGenerator,
    ) -> None:
        self.base_dir = base_dir
        self.telemetry = telemetry
        self.demo_gen = demo_gen
        self.projects_dir = base_dir / "projects"
        self.data_dir = base_dir / "data"
        self.backups_dir = self.data_dir / "autosave_backups"
        self.last_project_file = self.data_dir / "last_project.json"
        self._lock = threading.RLock()

        self.projects_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.backups_dir.mkdir(parents=True, exist_ok=True)

        self.current_project_path: Optional[Path] = None
        self.last_auto_save_at: Optional[float] = None
        self.auto_save_count: int = 0
        self._last_backup_hash_by_slug: Dict[str, str] = {}
        self._backup_seq: int = 0

    def save_last_project_pointer(self, project: ProjectModel, file_path: Optional[Path] = None) -> None:
        with self._lock:
            if file_path is None or project.id == "proj-echosphere-demo":
                # Jamais sobrescreve o ponteiro do último projeto real editado pelo projeto de teste (demo)
                # quando existem projetos reais salvos em projects/*.echo.json.
                existing = self.load_last_project_pointer()
                if (
                    existing
                    and isinstance(existing.get("project_file"), str)
                    and existing["project_file"].strip()
                    and existing.get("project_id") != "proj-echosphere-demo"
                ):
                    cand = (self.base_dir / existing["project_file"].strip()).resolve()
                    try:
                        cand.relative_to(self.projects_dir.resolve())
                        if cand.exists() and cand.is_file():
                            return
                    except ValueError:
                        pass
                recent = self.find_most_recent_saved_project()
                if recent is not None:
                    project, file_path = recent

            rel_path = None
            if file_path:
                try:
                    rel_path = str(file_path.relative_to(self.base_dir)).replace("\\", "/")
                except ValueError:
                    rel_path = str(file_path).replace("\\", "/")

            data = {
                "project_id": project.id,
                "project_title": project.title,
                "project_file": rel_path,
                "updated_at": int(time.time()),
            }
            tmp_file = self.last_project_file.with_name(
                f"{self.last_project_file.name}.{os.getpid()}.{threading.get_ident()}.tmp"
            )
            try:
                with open(tmp_file, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)
                    f.flush()
                os.replace(tmp_file, self.last_project_file)
            except OSError:
                pass
            finally:
                if tmp_file.exists():
                    try:
                        tmp_file.unlink()
                    except OSError:
                        pass

    def load_last_project_pointer(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            if not self.last_project_file.exists():
                return None
            try:
                with open(self.last_project_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if not isinstance(data, dict):
                    return None
                return data
            except (OSError, json.JSONDecodeError):
                return None

    @staticmethod
    def clear_legacy_acoustic_markers(project: ProjectModel) -> None:
        """Remove marcadores acústicos legados/automáticos de todas as falas do projeto."""
        for act in getattr(project, "acts", []) or []:
            for sc in getattr(act, "scenes", []) or []:
                for ln in getattr(sc, "lines", []) or []:
                    if getattr(ln, "acoustic_markers", None):
                        ln.acoustic_markers = []

    def find_most_recent_saved_project(self) -> Optional[Tuple[ProjectModel, Path]]:
        """
        Busca o projeto .echo.json válido mais recentemente modificado em projects/.
        Ignora arquivos corrompidos ou o ID reservado proj-echosphere-demo.
        """
        with self._lock:
            if not self.projects_dir.exists():
                return None
            candidates: List[Tuple[float, Path]] = []
            for p in self.projects_dir.glob("*.echo.json"):
                if p.is_file():
                    try:
                        candidates.append((p.stat().st_mtime, p))
                    except OSError:
                        continue
            candidates.sort(key=lambda item: item[0], reverse=True)
            for _, p in candidates:
                try:
                    raw = p.read_text(encoding="utf-8")
                    proj = ProjectModel.model_validate_json(raw)
                    if proj.id == "proj-echosphere-demo":
                        continue
                    self.clear_legacy_acoustic_markers(proj)
                    return proj, p.resolve()
                except Exception:
                    continue
            return None

    def restore_last_project(self) -> Tuple[ProjectModel, Optional[Path]]:
        """
        Restaura o último projeto ativo a partir de data/last_project.json.
        Se o ponteiro não existir, estiver ausente/inválido ou apontar para o projeto demo,
        restaura automaticamente o projeto .echo.json mais recentemente editado em projects/.
        Só restaura a História Demo se não houver nenhum projeto válido salvo em projects/.
        """
        pointer = self.load_last_project_pointer()
        if (
            pointer
            and isinstance(pointer, dict)
            and isinstance(pointer.get("project_file"), str)
            and pointer["project_file"].strip()
        ):
            raw_path = pointer["project_file"].strip()
            proj_file = (self.base_dir / raw_path).resolve()
            try:
                proj_file.relative_to(self.projects_dir.resolve())
                if proj_file.exists() and proj_file.is_file():
                    with open(proj_file, "r", encoding="utf-8") as f:
                        raw = f.read()
                    proj = ProjectModel.model_validate_json(raw)
                    if proj.id != "proj-echosphere-demo":
                        self.clear_legacy_acoustic_markers(proj)
                        self.current_project_path = proj_file
                        return proj, proj_file
            except Exception:
                pass

        # Fallback inteligente: abre o último projeto editado em projects/*.echo.json
        recent = self.find_most_recent_saved_project()
        if recent is not None:
            proj, proj_file = recent
            self.current_project_path = proj_file
            self.save_last_project_pointer(proj, proj_file)
            return proj, proj_file

        # Padrão apenas quando não há projetos salvos em projects/: História Demo
        demo = self.demo_gen.ensure_demo_assets_and_project()
        self.current_project_path = None
        self.save_last_project_pointer(demo, None)
        return demo, None

    def create_new_project(
        self,
        title: str,
        current_settings: Optional[AccessibilitySettings] = None,
    ) -> Tuple[ProjectModel, Path, str]:
        """
        Cria um novo projeto limpo contendo apenas Ato I, Cena 1 e Fala 1 ('NARRADOR')
        com a primeira palavra selecionada para edição imediata.
        """
        clean_title = title.strip() or "Novo Projeto"
        slug = slugify(clean_title)
        file_path = self.projects_dir / f"{slug}.echo.json"

        # Evita colisões de arquivo com nomes idênticos
        counter = 2
        while file_path.exists():
            file_path = self.projects_dir / f"{slug}-{counter}.echo.json"
            counter += 1

        proj_id = f"proj-{file_path.stem.replace('.echo', '')}"

        w1 = WordToken(id="line-1-w-1", text="Início", start_ms=0, end_ms=450, confidence=1.0, deleted=False)
        w2 = WordToken(id="line-1-w-2", text="da", start_ms=450, end_ms=700, confidence=1.0, deleted=False)
        w3 = WordToken(id="line-1-w-3", text="história.", start_ms=700, end_ms=1300, confidence=1.0, deleted=False)

        line1 = DialogueLine(
            id="line-1",
            speaker="NARRADOR",
            text="Início da história.",
            start_ms=0,
            end_ms=1300,
            gain_db=0.0,
            pan=0.0,
            spatial_preset=SpatialPreset.CENTER_CLOSE,
            emotion_cue="NEUTRO",
            generation_source="NEW_PROJECT",
            words=[w1, w2, w3],
            acoustic_markers=[],
        )

        scene1 = Scene(
            id="scene-1",
            title="Cena 1",
            description="",
            environment_preset="Quarto Neutro",
            crossfade_ms=1200,
            lines=[line1],
            scene_events=[],
        )

        act1 = Act(
            id="act-1",
            title="Ato I",
            scenes=[scene1],
        )

        stems = {
            StemLayer.VOICES: StemBusConfig(
                layer=StemLayer.VOICES,
                name="Camada 1: Vozes e Diálogo",
                gain_db=0.0,
                pan=0.0,
                ducking=DuckingProfile(enabled=False),
                fx_chain=[],
            ),
            StemLayer.SFX: StemBusConfig(
                layer=StemLayer.SFX,
                name="Camada 2: Foley e Efeitos Sonoros (SFX)",
                gain_db=-2.0,
                pan=0.0,
                ducking=DuckingProfile(enabled=False),
                fx_chain=[],
            ),
            StemLayer.AMBIENCE: StemBusConfig(
                layer=StemLayer.AMBIENCE,
                name="Camada 3: Ambiência Contínua de Cena",
                gain_db=-14.0,
                pan=0.0,
                ducking=DuckingProfile(enabled=True, threshold_db=-30.0, reduction_db=-6.0, spectral_voice_priority=True),
                fx_chain=[],
            ),
            StemLayer.MUSIC: StemBusConfig(
                layer=StemLayer.MUSIC,
                name="Camada 4: Música e Trilha Emocional",
                gain_db=-12.0,
                pan=0.0,
                ducking=DuckingProfile(enabled=True, threshold_db=-28.0, reduction_db=-11.0, attack_ms=35, release_ms=400, spectral_voice_priority=True),
                fx_chain=[],
            ),
        }

        voice_cast = {
            "NARRADOR": VoiceCastMember(
                speaker="NARRADOR",
                voice_id="JBFqnCBsd6RMkjVDRZzb",
                voice_name="George (Narrador Barítono Cinematográfico)",
                description="Voz firme, quente e pausada para narração de histórias",
                stability=0.55,
                similarity_boost=0.80,
                style=0.30,
            )
        }

        settings = current_settings.model_copy() if current_settings else AccessibilitySettings()

        project = ProjectModel(
            id=proj_id,
            title=clean_title,
            sample_rate=44100,
            target_lufs=-16.0,
            cursor_ms=0,
            is_playing=False,
            selected_act_id="act-1",
            selected_scene_id="scene-1",
            selected_line_id="line-1",
            selected_word_id="line-1-w-1",
            acts=[act1],
            stems=stems,
            voice_cast=voice_cast,
            settings=settings,
        )

        with self._lock:
            self.current_project_path = file_path
            tmp_path = file_path.with_name(
                f"{file_path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
            )
            try:
                with open(tmp_path, "w", encoding="utf-8") as f:
                    f.write(project.model_dump_json(indent=2))
                    f.flush()
                os.replace(tmp_path, file_path)
            finally:
                if tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass

            self.save_last_project_pointer(project, file_path)
            self._create_rotational_backup(project, file_path, reason="PROJECT_CREATED")

        spoken = f"Novo projeto '{clean_title}' criado. Cena 1, Fala 1 pronta para edição."

        self.telemetry.record_event(
            {
                "category": "PROJECT_CREATED",
                "source": "BACKEND",
                "active_panel": "SCRIPT",
                "cursor_ms": 0,
                "summary": spoken,
                "details": {
                    "project_id": proj_id,
                    "title": clean_title,
                    "filename": file_path.name,
                    "file_path": str(file_path),
                },
            }
        )

        self.current_project_path = file_path
        return project, file_path, spoken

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

    def _resolve_autosave_mode_info(self, project: ProjectModel) -> Dict[str, Any]:
        if not project.settings.auto_save_enabled:
            return self.AUTOSAVE_MODES[-1]
        interval = int(project.settings.auto_save_interval_sec or 0)
        for m in self.AUTOSAVE_MODES:
            if m["enabled"] and m["interval_sec"] == interval:
                return m
        return self.AUTOSAVE_MODES[0]

    def _prune_orphan_backups(self) -> None:
        """Remove pastas de backup cujos arquivos de projeto em projects/ já foram excluídos."""
        with self._lock:
            if not self.backups_dir.exists():
                return
            existing_slugs = {
                p.name.replace(".echo.json", "")
                for p in self.projects_dir.glob("*.echo.json")
            }
            for sub in list(self.backups_dir.iterdir()):
                if sub.is_dir() and sub.name not in existing_slugs:
                    shutil.rmtree(sub, ignore_errors=True)
                    self._last_backup_hash_by_slug.pop(sub.name, None)

    def _compute_structural_hash(self, project: ProjectModel) -> str:
        """Hash estrutural do projeto (ignora cursor_ms e selected_* para evitar backups duplicados só por mover o cursor)."""
        dump = project.model_dump(
            exclude={
                "cursor_ms",
                "is_playing",
                "selected_act_id",
                "selected_scene_id",
                "selected_line_id",
                "selected_word_id",
                "selection_start_ms",
                "selection_end_ms",
            }
        )
        raw = json.dumps(dump, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    def _create_rotational_backup(
        self,
        project: ProjectModel,
        target_path: Path,
        reason: str = "AUTO_SAVE",
    ) -> Optional[Path]:
        """Cria um ponto de restauração rotativo em data/autosave_backups/<slug>/ mantendo no máximo auto_save_max_backups."""
        with self._lock:
            self._prune_orphan_backups()
            slug = target_path.name.replace(".echo.json", "")
            struct_hash = self._compute_structural_hash(project)
            if self._last_backup_hash_by_slug.get(slug) == struct_hash and reason != "MANUAL_SAVE":
                return None

            proj_backup_dir = self.backups_dir / slug
            proj_backup_dir.mkdir(parents=True, exist_ok=True)

            self._backup_seq += 1
            now_ts = int(time.time() * 1000)
            backup_id = f"bkp-{now_ts}-{self._backup_seq:04d}"
            backup_file = proj_backup_dir / f"{backup_id}.echo.json"

            scene_count = sum(len(a.scenes) for a in project.acts)
            line_count = sum(len(sc.lines) for a in project.acts for sc in a.scenes)
            payload = {
                "backup_id": backup_id,
                "project_id": project.id,
                "project_title": project.title,
                "slug": slug,
                "created_at_ms": now_ts,
                "reason": reason,
                "structural_hash": struct_hash,
                "scene_count": scene_count,
                "line_count": line_count,
                "project": json.loads(project.model_dump_json()),
            }
            tmp_bkp = backup_file.with_name(f"{backup_file.name}.{os.getpid()}.tmp")
            try:
                with open(tmp_bkp, "w", encoding="utf-8") as f:
                    json.dump(payload, f, ensure_ascii=False, indent=2)
                    f.flush()
                os.replace(tmp_bkp, backup_file)
                self._last_backup_hash_by_slug[slug] = struct_hash
            except OSError:
                return None
            finally:
                if tmp_bkp.exists():
                    try:
                        tmp_bkp.unlink()
                    except OSError:
                        pass

            # Rotação: mantém apenas os N backups mais recentes
            max_keep = max(1, min(50, int(project.settings.auto_save_max_backups or 10)))
            all_backups = sorted(
                proj_backup_dir.glob("bkp-*.echo.json"),
                key=lambda p: p.name,
                reverse=True,
            )
            for old_bkp in all_backups[max_keep:]:
                try:
                    old_bkp.unlink()
                except OSError:
                    pass

            return backup_file

    def save_project(
        self,
        project: ProjectModel,
        target_title: Optional[str] = None,
        is_auto_save: bool = False,
        reason: str = "MANUAL_SAVE",
    ) -> Tuple[Path, str]:
        """
        Salva o projeto ativo no disco. Se um novo título for fornecido, atualiza o título e renomeia o arquivo.
        """
        with self._lock:
            old_file = self.current_project_path

            if target_title and target_title.strip():
                project.title = target_title.strip()
                slug = slugify(project.title)
                new_file = self.projects_dir / f"{slug}.echo.json"
                counter = 2
                while new_file.exists() and new_file != old_file:
                    new_file = self.projects_dir / f"{slug}-{counter}.echo.json"
                    counter += 1

                self.current_project_path = new_file
                if project.id == "proj-echosphere-demo":
                    project.id = f"proj-{new_file.name.replace('.echo.json', '')}"
                if old_file and old_file.exists() and old_file != new_file:
                    try:
                        old_file.unlink()
                    except OSError:
                        pass
            elif self.current_project_path is None:
                slug = slugify(project.title)
                new_file = self.projects_dir / f"{slug}.echo.json"
                counter = 2
                while new_file.exists():
                    new_file = self.projects_dir / f"{slug}-{counter}.echo.json"
                    counter += 1
                self.current_project_path = new_file
                if project.id == "proj-echosphere-demo":
                    project.id = f"proj-{new_file.name.replace('.echo.json', '')}"

            target_path = self.current_project_path
            tmp_path = target_path.with_name(
                f"{target_path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
            )
            try:
                with open(tmp_path, "w", encoding="utf-8") as f:
                    f.write(project.model_dump_json(indent=2))
                    f.flush()
                os.replace(tmp_path, target_path)
            finally:
                if tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass

            self.save_last_project_pointer(project, target_path)
            if is_auto_save:
                self.last_auto_save_at = time.time()
                self.auto_save_count += 1
            if reason != "CURSOR_SYNC":
                self._create_rotational_backup(
                    project,
                    target_path,
                    reason="AUTO_SAVE" if is_auto_save else reason,
                )

        spoken = (
            f"Projeto '{project.title}' auto-salvo."
            if is_auto_save
            else f"Projeto '{project.title}' salvo com sucesso."
        )

        self.telemetry.record_event(
            {
                "category": "PROJECT_SAVED",
                "source": "BACKEND",
                "active_panel": "SCRIPT",
                "cursor_ms": project.cursor_ms,
                "summary": spoken,
                "details": {
                    "project_id": project.id,
                    "title": project.title,
                    "filename": target_path.name,
                    "file_path": str(target_path),
                    "auto_save": is_auto_save,
                    "reason": reason,
                },
            }
        )

        return target_path, spoken

    def auto_save(
        self,
        project: ProjectModel,
        force: bool = False,
        reason: str = "STATE_MUTATION",
    ) -> Optional[Path]:
        """Executa auto-save silencioso em qualquer mutação de estado ou sincronia de cursor."""
        if not force and not getattr(project.settings, "auto_save_enabled", True):
            return None
        # Se for a História Demo e o usuário ainda não tiver salvo explicitamente em arquivo,
        # mantém em memória para preservar o template original imutável do acervo demo.
        if self.current_project_path is None and project.id == "proj-echosphere-demo":
            return None
        path, _ = self.save_project(project, is_auto_save=True, reason=reason)
        return path

    def list_backups(self, project: ProjectModel) -> List[Dict[str, Any]]:
        """Lista os pontos de restauração rotativos disponíveis para o projeto atual."""
        with self._lock:
            self._prune_orphan_backups()
            if self.current_project_path is not None:
                slug = self.current_project_path.name.replace(".echo.json", "")
            else:
                slug = slugify(project.title)
            proj_backup_dir = self.backups_dir / slug
            if not proj_backup_dir.exists():
                return []

            items: List[Dict[str, Any]] = []
            for p in sorted(proj_backup_dir.glob("bkp-*.echo.json"), key=lambda x: x.name, reverse=True):
                try:
                    with open(p, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    items.append(
                        {
                            "backup_id": data.get("backup_id", p.stem.replace(".echo", "")),
                            "filename": p.name,
                            "project_id": data.get("project_id", project.id),
                            "project_title": data.get("project_title", project.title),
                            "created_at_ms": data.get("created_at_ms", int(p.stat().st_mtime * 1000)),
                            "reason": data.get("reason", "AUTO_SAVE"),
                            "scene_count": data.get("scene_count", 1),
                            "line_count": data.get("line_count", 1),
                        }
                    )
                except Exception:
                    continue
            return items

    def restore_backup(
        self,
        project: ProjectModel,
        target_backup: str = "latest",
        current_settings: Optional[AccessibilitySettings] = None,
        active_panel: str = "SETTINGS",
    ) -> Tuple[ProjectModel, Path, str]:
        """Restaura um ponto de restauração automático para o projeto atual."""
        with self._lock:
            backups = self.list_backups(project)
            if not backups:
                raise FileNotFoundError(f"Nenhum ponto de restauração automático disponível para '{project.title}'.")

            chosen = None
            target_clean = (target_backup or "latest").strip()
            if target_clean.lower() in ("latest", "ultimo", "último", "recente", "1"):
                chosen = backups[0]
            else:
                # Por índice numérico 1..N
                try:
                    idx = int(target_clean) - 1
                    if 0 <= idx < len(backups):
                        chosen = backups[idx]
                except ValueError:
                    pass
                # Por backup_id ou filename
                if chosen is None:
                    for b in backups:
                        if target_clean in (b["backup_id"], b["filename"]) or target_clean.lower() in b["backup_id"].lower():
                            chosen = b
                            break

            if chosen is None:
                raise FileNotFoundError(f"Ponto de restauração '{target_clean}' não encontrado.")

            slug = (
                self.current_project_path.name.replace(".echo.json", "")
                if self.current_project_path is not None
                else slugify(project.title)
            )
            bkp_file = self.backups_dir / slug / chosen["filename"]
            if not bkp_file.exists():
                raise FileNotFoundError("Arquivo de backup não encontrado no disco.")

            with open(bkp_file, "r", encoding="utf-8") as f:
                raw_data = json.load(f)
            proj_dict = raw_data.get("project", raw_data)
            restored = ProjectModel.model_validate(proj_dict)
            self.clear_legacy_acoustic_markers(restored)

            if current_settings:
                if current_settings.agent_diagnostic_enabled:
                    restored.settings.agent_diagnostic_enabled = True
                restored.settings.elevenlabs_api_key_configured = (
                    current_settings.elevenlabs_api_key_configured
                )
                restored.settings.auto_save_enabled = current_settings.auto_save_enabled
                restored.settings.auto_save_interval_sec = current_settings.auto_save_interval_sec
                if current_settings.sfx_library_folders:
                    restored.settings.sfx_library_folders = list(current_settings.sfx_library_folders)

            path, _ = self.save_project(restored, is_auto_save=False, reason="BACKUP_RESTORE")
            spoken = (
                f"Ponto de restauração '{chosen['backup_id']}' restaurado em '{restored.title}' "
                f"({chosen['scene_count']} cenas, {chosen['line_count']} falas). Pressione Ctrl+Z se quiser desfazer."
            )
            self.telemetry.record_event(
                {
                    "category": "PROJECT_BACKUP_RESTORED",
                    "source": "BACKEND",
                    "active_panel": active_panel,
                    "cursor_ms": restored.cursor_ms,
                    "summary": spoken,
                    "details": {
                        "backup_id": chosen["backup_id"],
                        "project_id": restored.id,
                        "title": restored.title,
                        "scene_count": chosen["scene_count"],
                        "line_count": chosen["line_count"],
                    },
                }
            )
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
        """Atualiza ou cicla a configuração de Salvamento Automático."""
        with self._lock:
            if max_backups is not None:
                project.settings.auto_save_max_backups = max(1, min(50, int(max_backups)))
            curr_mode = self._resolve_autosave_mode_info(project)
            curr_idx = next(
                (i for i, m in enumerate(self.AUTOSAVE_MODES) if m["id"] == curr_mode["id"]),
                0,
            )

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
                    # Ajusta para o modo suportado mais próximo (0, 15, 30, 60, 120)
                    valid_intervals = [0, 15, 30, 60, 120]
                    closest = min(valid_intervals, key=lambda v: abs(v - max(0, new_interval)))
                    target_mode = next(
                        (m for m in self.AUTOSAVE_MODES if m["enabled"] and m["interval_sec"] == closest),
                        self.AUTOSAVE_MODES[0],
                    )
            else:
                # Toggle / avança +1 por padrão
                next_idx = (curr_idx + 1) % len(self.AUTOSAVE_MODES)
                target_mode = self.AUTOSAVE_MODES[next_idx]

            project.settings.auto_save_enabled = bool(target_mode["enabled"])
            project.settings.auto_save_interval_sec = int(target_mode["interval_sec"])

            if project.settings.auto_save_enabled:
                self.auto_save(project, force=True, reason="CONFIG_CHANGE")

            mode_idx = next(
                (i for i, m in enumerate(self.AUTOSAVE_MODES) if m["id"] == target_mode["id"]),
                0,
            )
            spoken = (
                f"Salvamento Automático: {target_mode['label']} "
                f"({mode_idx + 1} de {len(self.AUTOSAVE_MODES)})."
            )
            self.telemetry.record_event(
                {
                    "category": "AUTOSAVE_CONFIG_UPDATED",
                    "source": "BACKEND",
                    "active_panel": active_panel,
                    "cursor_ms": project.cursor_ms,
                    "summary": spoken,
                    "details": {
                        "mode_id": target_mode["id"],
                        "auto_save_enabled": project.settings.auto_save_enabled,
                        "auto_save_interval_sec": project.settings.auto_save_interval_sec,
                        "auto_save_max_backups": project.settings.auto_save_max_backups,
                    },
                }
            )
            return {
                "ok": True,
                "mode": target_mode["id"],
                "mode_id": target_mode["id"],
                "mode_label": target_mode["label"],
                "enabled": project.settings.auto_save_enabled,
                "auto_save_enabled": project.settings.auto_save_enabled,
                "interval_sec": project.settings.auto_save_interval_sec,
                "auto_save_interval_sec": project.settings.auto_save_interval_sec,
                "max_backups": project.settings.auto_save_max_backups,
                "auto_save_max_backups": project.settings.auto_save_max_backups,
                "modes": self.AUTOSAVE_MODES,
                "spoken": spoken,
            }

    def get_autosave_status(
        self,
        project: ProjectModel,
        active_panel: str = "SETTINGS",
    ) -> Dict[str, Any]:
        """Retorna o status detalhado do Salvamento Automático e dos backups rotativos."""
        with self._lock:
            mode_info = self._resolve_autosave_mode_info(project)
            backups = self.list_backups(project)
            is_demo_unsaved = self.current_project_path is None and project.id == "proj-echosphere-demo"
            if self.last_auto_save_at is not None:
                elapsed = max(0, int(time.time() - self.last_auto_save_at))
                last_str = f"há {elapsed}s" if elapsed < 60 else f"há {elapsed // 60} min"
            else:
                last_str = "nenhum nesta sessão"

            if is_demo_unsaved:
                note = "História Demo em memória (pressione Ctrl+S ou crie um novo projeto para gravar em disco)."
            else:
                note = f"Último salvamento automático: {last_str}. {len(backups)} ponto(s) de restauração disponíveis."

            spoken = f"Salvamento Automático ({mode_info['label']}). {note}"
            self.telemetry.record_event(
                {
                    "category": "AUTOSAVE_STATUS_QUERIED",
                    "source": "BACKEND",
                    "active_panel": active_panel,
                    "cursor_ms": project.cursor_ms,
                    "summary": spoken,
                    "details": {
                        "mode_id": mode_info["id"],
                        "auto_save_enabled": project.settings.auto_save_enabled,
                        "auto_save_interval_sec": project.settings.auto_save_interval_sec,
                        "backup_count": len(backups),
                        "auto_save_count": self.auto_save_count,
                    },
                }
            )
            return {
                "ok": True,
                "mode": mode_info["id"],
                "mode_id": mode_info["id"],
                "mode_label": mode_info["label"],
                "enabled": project.settings.auto_save_enabled,
                "auto_save_enabled": project.settings.auto_save_enabled,
                "interval_sec": project.settings.auto_save_interval_sec,
                "auto_save_interval_sec": project.settings.auto_save_interval_sec,
                "max_backups": project.settings.auto_save_max_backups,
                "auto_save_max_backups": project.settings.auto_save_max_backups,
                "last_auto_save_at": self.last_auto_save_at,
                "auto_save_count": self.auto_save_count,
                "backup_count": len(backups),
                "backups": backups,
                "is_demo_unsaved": is_demo_unsaved,
                "modes": self.AUTOSAVE_MODES,
                "spoken": spoken,
            }

    def list_projects(self, active_project_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """
        Lista todos os projetos salvos em projects/ mais a História Demo built-in.
        """
        with self._lock:
            items: List[Dict[str, Any]] = []

            # 1. Projetos salvos na pasta projects/
            curr_resolved = self.current_project_path.resolve() if self.current_project_path else None
            for p in self.projects_dir.glob("*.echo.json"):
                try:
                    with open(p, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    p_slug = p.name.replace(".echo.json", "")
                    p_id = data.get("id", f"proj-{p_slug}")
                    p_title = data.get("title", p_slug)
                    acts = data.get("acts", [])
                    scene_count = sum(len(a.get("scenes", [])) for a in acts)
                    line_count = sum(len(sc.get("lines", [])) for a in acts for sc in a.get("scenes", []))
                    mtime = p.stat().st_mtime
                    is_active = (curr_resolved is not None and p.resolve() == curr_resolved) or (p_id == active_project_id)
                    is_demo = p_id == "proj-echosphere-demo"
                    items.append(
                        {
                            "id": p_id,
                            "title": p_title,
                            "filename": p.name,
                            "scene_count": scene_count,
                            "line_count": line_count,
                            "modified_at": mtime,
                            "is_active": is_active,
                            "is_demo": is_demo,
                        }
                    )
                except Exception:
                    continue

            # Ordena projetos salvos por modified_at decrescente
            items.sort(key=lambda x: x["modified_at"], reverse=True)

            # 2. Garante que a História Demo está sempre disponível
            has_demo = any(item["is_demo"] for item in items)
            if not has_demo:
                demo_mtime = 0.0
                demo_active = (active_project_id == "proj-echosphere-demo") or (self.current_project_path is None)
                items.append(
                    {
                        "id": "proj-echosphere-demo",
                        "title": "O Mistério da Taverna do Corvo (História Demo)",
                        "filename": "demo",
                        "scene_count": 2,
                        "line_count": 4,
                        "modified_at": demo_mtime,
                        "is_active": demo_active,
                        "is_demo": True,
                    }
                )

            self.telemetry.record_event(
                {
                    "category": "PROJECT_LISTED",
                    "source": "BACKEND",
                    "active_panel": "COMMAND_PALETTE",
                    "cursor_ms": 0,
                    "summary": f"{len(items)} projetos listados",
                    "details": {"count": len(items)},
                }
            )

            return items

    def open_project(
        self,
        target: str,
        current_settings: Optional[AccessibilitySettings] = None,
    ) -> Tuple[ProjectModel, Optional[Path], str]:
        """
        Abre um projeto por filename, project_id ou título.
        Se target for 'proj-echosphere-demo' ou se não houver projeto no disco e referir-se à demo,
        abre a História Demo.
        """
        with self._lock:
            target_clean = target.strip()
            low = target_clean.lower()

            # Caso ID explícito ou identificador reservado da História Demo built-in
            # (garante que a História Demo jamais seja sequestrada por arquivos residuais em disco,
            # mas permite abrir arquivos explícitos como demo.echo.json criados pelo usuário)
            is_explicit_file = target_clean.endswith(".echo.json") or "/" in target_clean or "\\" in target_clean
            if not is_explicit_file and (
                low in ("demo", "proj-echosphere-demo", "o-misterio-da-taverna-do-corvo")
                or slugify(target_clean) in ("demo", "proj-echosphere-demo", "o-misterio-da-taverna-do-corvo")
            ):
                demo = self.demo_gen.ensure_demo_assets_and_project()
                if current_settings:
                    demo.settings = current_settings.model_copy()
                self.current_project_path = None
                self.save_last_project_pointer(demo, None)
                spoken = f"Projeto '{demo.title}' aberto com sucesso."
                self.telemetry.record_event(
                    {
                        "category": "PROJECT_OPENED",
                        "source": "BACKEND",
                        "active_panel": "SCRIPT",
                        "cursor_ms": 0,
                        "summary": spoken,
                        "details": {
                            "project_id": demo.id,
                            "title": demo.title,
                            "filename": "demo",
                        },
                    }
                )
                return demo, None, spoken

            # Busca projeto no disco
            candidate_path: Optional[Path] = None

            exact = (self.projects_dir / target_clean).resolve()
            exact_echo = (self.projects_dir / f"{target_clean}.echo.json").resolve()
            slug_echo = (self.projects_dir / f"{slugify(target_clean)}.echo.json").resolve()

            if exact.exists() and exact.is_file():
                candidate_path = exact
            elif exact_echo.exists() and exact_echo.is_file():
                candidate_path = exact_echo
            elif slug_echo.exists() and slug_echo.is_file():
                candidate_path = slug_echo
            else:
                all_echo_files = list(self.projects_dir.glob("*.echo.json"))
                # Passo 1: Busca exata por project_id ou título exato
                for p in all_echo_files:
                    try:
                        with open(p, "r", encoding="utf-8") as f:
                            data = json.load(f)
                        p_id = data.get("id", "")
                        p_title = data.get("title", "")
                        if p_id == target_clean or p_title.strip().lower() == low:
                            candidate_path = p
                            break
                    except Exception:
                        continue

                # Passo 2: Busca por correspondência parcial (título ou stem do arquivo)
                if candidate_path is None:
                    for p in all_echo_files:
                        stem_clean = p.name.replace(".echo.json", "")
                        if low in stem_clean.lower():
                            candidate_path = p
                            break
                        try:
                            with open(p, "r", encoding="utf-8") as f:
                                data = json.load(f)
                            if low in data.get("title", "").lower():
                                candidate_path = p
                                break
                        except Exception:
                            continue

            # Validação de segurança: o arquivo deve estar estritamente dentro da pasta projects/
            if candidate_path is not None:
                try:
                    candidate_path.resolve().relative_to(self.projects_dir.resolve())
                except ValueError:
                    candidate_path = None

            # Se não encontrou projeto em disco, verifica se o termo refere-se à História Demo built-in
            if candidate_path is None or not candidate_path.exists():
                if low == "demo" or any(k in low for k in ("taverna", "corvo", "misterio", "mistério")):
                    demo = self.demo_gen.ensure_demo_assets_and_project()
                    if current_settings:
                        demo.settings = current_settings.model_copy()
                    self.current_project_path = None
                    self.save_last_project_pointer(demo, None)
                    spoken = f"Projeto '{demo.title}' aberto com sucesso."
                    self.telemetry.record_event(
                        {
                            "category": "PROJECT_OPENED",
                            "source": "BACKEND",
                            "active_panel": "SCRIPT",
                            "cursor_ms": 0,
                            "summary": spoken,
                            "details": {
                                "project_id": demo.id,
                                "title": demo.title,
                                "filename": "demo",
                            },
                        }
                    )
                    return demo, None, spoken
                raise FileNotFoundError(f"Projeto '{target_clean}' não encontrado.")

            try:
                with open(candidate_path, "r", encoding="utf-8") as f:
                    raw = f.read()
                loaded_project = ProjectModel.model_validate_json(raw)
                self.clear_legacy_acoustic_markers(loaded_project)
            except Exception as e:
                raise ValueError(
                    f"Arquivo de projeto '{candidate_path.name}' está corrompido ou em formato inválido: {e}"
                )

            # Preserva configurações da sessão ativa do usuário (Modo Debug, chave ElevenLabs e Auto-Save)
            if current_settings:
                if current_settings.agent_diagnostic_enabled:
                    loaded_project.settings.agent_diagnostic_enabled = True
                loaded_project.settings.elevenlabs_api_key_configured = (
                    current_settings.elevenlabs_api_key_configured
                )
                loaded_project.settings.auto_save_enabled = current_settings.auto_save_enabled
                loaded_project.settings.auto_save_interval_sec = current_settings.auto_save_interval_sec
                if current_settings.sfx_library_folders:
                    loaded_project.settings.sfx_library_folders = list(current_settings.sfx_library_folders)

            self.current_project_path = candidate_path
            self.save_last_project_pointer(loaded_project, candidate_path)
            self._prune_orphan_backups()

            spoken = f"Projeto '{loaded_project.title}' aberto com sucesso."

            self.telemetry.record_event(
                {
                    "category": "PROJECT_OPENED",
                    "source": "BACKEND",
                    "active_panel": "SCRIPT",
                    "cursor_ms": 0,
                    "summary": spoken,
                    "details": {
                        "project_id": loaded_project.id,
                        "title": loaded_project.title,
                        "filename": candidate_path.name,
                        "file_path": str(candidate_path),
                    },
                }
            )

            return loaded_project, candidate_path, spoken
