# Role: policy
"""Políticas puras e construtores determinísticos para configuração de salvamento automático e projetos."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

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

AUTOSAVE_MODES: List[Dict[str, Any]] = [
    {"id": "IMMEDIATE", "enabled": True, "interval_sec": 0, "label": "Ativo: Contínuo (a cada alteração)", "description": "Salva automaticamente a cada edição, ajuste de mixer/plugin e movimento de cursor (debounce de 1.2s)"},
    {"id": "INTERVAL_15S", "enabled": True, "interval_sec": 15, "label": "Ativo: A cada 15 segundos", "description": "Salva alterações e sincroniza a posição do cursor a cada 15 segundos"},
    {"id": "INTERVAL_30S", "enabled": True, "interval_sec": 30, "label": "Ativo: A cada 30 segundos", "description": "Salva alterações e sincroniza a posição do cursor a cada 30 segundos"},
    {"id": "INTERVAL_60S", "enabled": True, "interval_sec": 60, "label": "Ativo: A cada 1 minuto (60s)", "description": "Salva alterações e sincroniza a posição do cursor a cada 60 segundos"},
    {"id": "INTERVAL_120S", "enabled": True, "interval_sec": 120, "label": "Ativo: A cada 2 minutos (120s)", "description": "Salva alterações e sincroniza a posição do cursor a cada 120 segundos"},
    {"id": "OFF", "enabled": False, "interval_sec": 0, "label": "Desativado (somente manual Ctrl+S)", "description": "Desativa o salvamento automático; use Ctrl+S ou /salvar para gravar manualmente"},
]


def resolve_autosave_mode_info(project: ProjectModel) -> Dict[str, Any]:
    """Determina o modo de salvamento automático correspondente às configurações atuais."""
    if not project.settings.auto_save_enabled:
        return AUTOSAVE_MODES[-1]
    interval = int(project.settings.auto_save_interval_sec or 0)
    for mode_item in AUTOSAVE_MODES:
        if mode_item["enabled"] and mode_item["interval_sec"] == interval:
            return mode_item
    return AUTOSAVE_MODES[0]


def select_target_autosave_mode(
    project: ProjectModel,
    enabled: Optional[bool] = None,
    interval_sec: Optional[int] = None,
    mode: Optional[str] = None,
    direction: Optional[int] = None,
) -> Dict[str, Any]:
    """Seleciona o próximo modo de salvamento automático a partir dos parâmetros informados."""
    curr_mode = resolve_autosave_mode_info(project)
    curr_idx = next((i for i, m in enumerate(AUTOSAVE_MODES) if m["id"] == curr_mode["id"]), 0)
    if mode:
        mode_up = mode.strip().upper()
        found = next((m for m in AUTOSAVE_MODES if m["id"] == mode_up), None)
        if found is not None:
            return found
    if direction is not None and enabled is None and interval_sec is None:
        step = -1 if int(direction) < 0 else 1
        return AUTOSAVE_MODES[(curr_idx + step + len(AUTOSAVE_MODES)) % len(AUTOSAVE_MODES)]
    if enabled is not None or interval_sec is not None:
        new_enabled = bool(enabled) if enabled is not None else project.settings.auto_save_enabled
        new_interval = int(interval_sec) if interval_sec is not None else project.settings.auto_save_interval_sec
        if not new_enabled:
            return AUTOSAVE_MODES[-1]
        closest = min([0, 15, 30, 60, 120], key=lambda v: abs(v - max(0, new_interval)))
        return next((m for m in AUTOSAVE_MODES if m["enabled"] and m["interval_sec"] == closest), AUTOSAVE_MODES[0])
    return AUTOSAVE_MODES[(curr_idx + 1) % len(AUTOSAVE_MODES)]


def format_elapsed_autosave_label(elapsed_sec: Optional[int]) -> str:
    """Formata o rótulo legível do intervalo desde o último salvamento automático."""
    if elapsed_sec is None:
        return "nenhum nesta sessão"
    clamped = max(0, int(elapsed_sec))
    return f"há {clamped}s" if clamped < 60 else f"há {clamped // 60} min"


def select_backup_entry(backups: List[Dict[str, Any]], target_backup: str = "latest") -> Optional[Dict[str, Any]]:
    """Seleciona o ponto de restauração correspondente ao índice, palavra-chave ou identificador."""
    if not backups:
        return None
    target_clean = (target_backup or "latest").strip()
    if target_clean.lower() in ("latest", "ultimo", "último", "recente", "1"):
        return backups[0]
    if target_clean.isdigit() or (target_clean.startswith(("+", "-")) and target_clean[1:].isdigit()):
        idx = int(target_clean) - 1
        if 0 <= idx < len(backups):
            return backups[idx]
    for backup in backups:
        if target_clean in (backup["backup_id"], backup["filename"]) or target_clean.lower() in backup["backup_id"].lower():
            return backup
    return None


def apply_inherited_settings(project: ProjectModel, current_settings: Optional[AccessibilitySettings]) -> None:
    """Propaga preferências globais de sessão ao abrir ou importar um projeto."""
    if not current_settings:
        return
    if current_settings.agent_diagnostic_enabled:
        project.settings.agent_diagnostic_enabled = True
    project.settings.elevenlabs_api_key_configured = current_settings.elevenlabs_api_key_configured
    project.settings.auto_save_enabled = current_settings.auto_save_enabled
    project.settings.auto_save_interval_sec = current_settings.auto_save_interval_sec


def clear_legacy_acoustic_markers(project: ProjectModel) -> None:
    """Remove marcadores acústicos legados de todas as falas do projeto."""
    for act in getattr(project, "acts", []) or []:
        for scene in getattr(act, "scenes", []) or []:
            for line in getattr(scene, "lines", []) or []:
                if getattr(line, "acoustic_markers", None):
                    line.acoustic_markers = []


def build_initial_project_model(
    proj_id: str,
    clean_title: str,
    current_settings: Optional[AccessibilitySettings] = None,
) -> ProjectModel:
    """Constrói a estrutura inicial padrão de um projeto recém-criado."""
    words = [
        WordToken(id="line-1-w-1", text="Início", start_ms=0, end_ms=450, confidence=1.0, deleted=False),
        WordToken(id="line-1-w-2", text="da", start_ms=450, end_ms=700, confidence=1.0, deleted=False),
        WordToken(id="line-1-w-3", text="história.", start_ms=700, end_ms=1300, confidence=1.0, deleted=False),
    ]
    line1 = DialogueLine(
        id="line-1", speaker="NARRADOR", text="Início da história.", start_ms=0, end_ms=1300,
        gain_db=0.0, pan=0.0, spatial_preset=SpatialPreset.CENTER_CLOSE, emotion_cue="NEUTRO",
        generation_source="NEW_PROJECT", words=words, acoustic_markers=[],
    )
    scene1 = Scene(
        id="scene-1", title="Cena 1", description="", environment_preset="Quarto Neutro",
        crossfade_ms=1200, lines=[line1], scene_events=[],
    )
    act1 = Act(id="act-1", title="Ato I", scenes=[scene1])
    stems = {
        StemLayer.VOICES: StemBusConfig(layer=StemLayer.VOICES, name="Camada 1: Vozes e Diálogo", gain_db=0.0, pan=0.0, ducking=DuckingProfile(enabled=False), fx_chain=[]),
        StemLayer.SFX: StemBusConfig(layer=StemLayer.SFX, name="Camada 2: Foley e Efeitos Sonoros (SFX)", gain_db=-2.0, pan=0.0, ducking=DuckingProfile(enabled=False), fx_chain=[]),
        StemLayer.AMBIENCE: StemBusConfig(layer=StemLayer.AMBIENCE, name="Camada 3: Ambiência Contínua de Cena", gain_db=-14.0, pan=0.0, ducking=DuckingProfile(enabled=True, threshold_db=-30.0, reduction_db=-6.0, spectral_voice_priority=True), fx_chain=[]),
        StemLayer.MUSIC: StemBusConfig(layer=StemLayer.MUSIC, name="Camada 4: Música e Trilha Emocional", gain_db=-12.0, pan=0.0, ducking=DuckingProfile(enabled=True, threshold_db=-28.0, reduction_db=-11.0, attack_ms=35, release_ms=400, spectral_voice_priority=True), fx_chain=[]),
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
    return ProjectModel(
        id=proj_id, title=clean_title, sample_rate=44100, target_lufs=-16.0, cursor_ms=0, is_playing=False,
        selected_act_id="act-1", selected_scene_id="scene-1", selected_line_id="line-1", selected_word_id="line-1-w-1",
        acts=[act1], stems=stems, voice_cast=voice_cast, settings=settings,
    )


def is_demo_project_target(target_clean: str, target_slug: str, is_explicit_file: bool) -> bool:
    """Identifica se o destino textual aponta diretamente para a história demo embutida."""
    if is_explicit_file:
        return False
    demo_tokens = ("demo", "proj-echosphere-demo", "o-misterio-da-taverna-do-corvo")
    return target_clean.lower() in demo_tokens or target_slug in demo_tokens


def build_project_list_items(
    metadata_rows: List[Dict[str, Any]],
    curr_slug: Optional[str],
    active_project_id: Optional[str],
    has_current_project_path: bool,
) -> List[Dict[str, Any]]:
    """Formata a lista de projetos disponíveis incluindo a entrada virtual da história demo."""
    items: List[Dict[str, Any]] = []
    for row in metadata_rows:
        p_id, p_slug = str(row["id"]), str(row["slug"])
        is_active = (curr_slug is not None and p_slug == curr_slug) or (p_id == active_project_id)
        items.append({
            "id": p_id, "title": str(row["title"]), "filename": f"{p_slug}.echo.json", "slug": p_slug,
            "scene_count": int(row["scene_count"]), "line_count": int(row["line_count"]),
            "modified_at": float(row["modified_at"]), "is_active": is_active,
            "is_demo": p_id == "proj-echosphere-demo",
        })
    if not any(item["is_demo"] for item in items):
        items.append({
            "id": "proj-echosphere-demo", "title": "O Mistério da Taverna do Corvo (História Demo)",
            "filename": "demo", "slug": "demo", "scene_count": 2, "line_count": 4, "modified_at": 0.0,
            "is_active": (active_project_id == "proj-echosphere-demo") or (not has_current_project_path),
            "is_demo": True,
        })
    return items
