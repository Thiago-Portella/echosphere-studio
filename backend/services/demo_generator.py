# Role: service
from __future__ import annotations

from pathlib import Path
from typing import Dict

from backend.models.project import AccessibilitySettings, ProjectModel, WordToken
from backend.services.demo_audio_synth import (
    generate_demo_dialogue_audio,
    generate_demo_sfx_catalog,
)
from backend.services.demo_stems_catalog import build_demo_stems, build_demo_voice_cast
from backend.services.demo_story_catalog import build_demo_acts, build_demo_words


class DemoAssetGenerator:
    """
    Gera arquivos .WAV reais e um projeto completo de História em Áudio ("O Mistério da Taverna do Corvo")
    junto com um acervo rico de Efeitos Sonoros (SFX) para que o usuário possa testar todos os recursos
    de imediato com o NVDA em Modo de Foco.
    """

    def __init__(self, base_dir: Path, sample_rate: int = 44100) -> None:
        self.base_dir = base_dir
        self.sr = sample_rate
        self.demo_dir = base_dir / "assets" / "demo_story"
        self.sfx_dir = base_dir / "assets" / "sfx_library"
        self.demo_dir.mkdir(parents=True, exist_ok=True)
        self.sfx_dir.mkdir(parents=True, exist_ok=True)

    def ensure_demo_assets_and_project(self) -> ProjectModel:
        sfx_files = self._generate_sfx_catalog()
        voice_files = self._generate_dialogue_audio()

        stems = build_demo_stems()
        acts, first_word_id = build_demo_acts(
            voice_paths={k: str(v) for k, v in voice_files.items()},
            sfx_paths={k: str(v) for k, v in sfx_files.items()},
            word_builder=self._build_words,
        )
        voice_cast = build_demo_voice_cast()

        return ProjectModel(
            selected_act_id="act-1",
            selected_scene_id="scene-1",
            selected_line_id="line-1",
            selected_word_id=first_word_id,
            acts=acts,
            stems=stems,
            voice_cast=voice_cast,
            settings=AccessibilitySettings(
                sfx_library_folders=(
                    [r"G:\Meu Drive\coisas do thiago\midias", str(self.sfx_dir)]
                    if Path(r"G:\Meu Drive\coisas do thiago\midias").exists()
                    else [str(self.sfx_dir)]
                ),
            ),
        )

    def _build_words(
        self, line_prefix: str, text: str, start_ms: int, end_ms: int
    ) -> list[WordToken]:
        return build_demo_words(line_prefix, text, start_ms, end_ms)

    def _generate_sfx_catalog(self) -> Dict[str, Path]:
        return generate_demo_sfx_catalog(self.sfx_dir, self.sr)

    def _generate_dialogue_audio(self) -> Dict[str, Path]:
        return generate_demo_dialogue_audio(self.demo_dir, self.sr)
