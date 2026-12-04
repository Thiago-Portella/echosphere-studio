# Role: service
"""Mixin de geração de 3 amostras de Voice Design via API ElevenLabs ou fallback formântico."""
from __future__ import annotations

import base64
import hashlib
import sys
import time
import uuid
from typing import Any, Dict, List, Optional

import httpx as _httpx_default
import soundfile as sf

from backend.models.project import ProjectModel


def _httpx_mod() -> Any:
    mod = sys.modules.get("backend.services.elevenlabs_service")
    return getattr(mod, "httpx", _httpx_default) if mod is not None else _httpx_default


class VoiceDesignPreviewsMixin:
    """Gera 3 variações acústicas para Voice Design e registra telemetria de latência/status."""

    def generate_voice_design_previews(
        self,
        project: ProjectModel,
        prompt: str,
        preview_text: Optional[str] = None,
        gender: Optional[str] = None,
        age: Optional[str] = None,
        accent: Optional[str] = None,
        accent_strength: Optional[float] = None,
        active_panel: str = "VOICE_DESIGN",
    ) -> Dict[str, Any]:
        """Gera 3 variações de áudio para Voice Design via API ou fallback formântico local."""
        prompt_clean = (prompt or "").strip()
        if not prompt_clean:
            return {"ok": False, "previews": [], "spoken": "O prompt para criação de voz não pode estar vazio."}

        raw_sample = (preview_text or "").strip()
        if not raw_sample and project and project.selected_line_id:
            _, sel_line = self._find_line_and_scene(project, project.selected_line_id)
            if sel_line and sel_line.text.strip():
                raw_sample = sel_line.text.strip()
        text_sample = self._ensure_voice_design_sample_text(raw_sample)

        desc, safe_retry_prompt, prompt_sanitized = self._normalize_and_sanitize_voice_design_prompt(
            prompt_clean,
            gender=gender,
            age=age,
            accent=accent,
        )

        self.telemetry.record_event(
            {
                "category": "VOICE_DESIGN_PROMPT_SENT",
                "source": "BACKEND",
                "active_panel": active_panel,
                "cursor_ms": project.cursor_ms if project else 0,
                "summary": f"Prompt de criação de voz enviado: '{prompt_clean[:40]}...'",
                "details": {
                    "prompt": prompt_clean,
                    "normalized_description": desc,
                    "prompt_sanitized": prompt_sanitized,
                    "text_length": len(text_sample),
                    "gender": gender,
                    "age": age,
                    "accent": accent,
                    "accent_strength": accent_strength,
                },
            }
        )

        previews_result: List[Dict[str, Any]] = []
        is_live = False
        api_status_code: Optional[int] = None
        api_error_detail: Optional[str] = None
        start_t = time.time()

        if self._api_key:
            try:
                url = f"{self.ELEVENLABS_BASE_URL}/text-to-voice/create-previews"
                headers = {
                    "xi-api-key": self._api_key,
                    "Content-Type": "application/json",
                }
                payload = {
                    "voice_description": desc,
                    "text": text_sample,
                }
                with _httpx_mod().Client(timeout=25.0) as client:
                    resp = client.post(url, json=payload, headers=headers)
                    api_status_code = resp.status_code
                    if resp.status_code in (400, 403, 422):
                        api_error_detail = resp.text[:300]
                        retry_payload = {
                            "voice_description": safe_retry_prompt,
                            "text": self._ensure_voice_design_sample_text(self.DEFAULT_VOICE_DESIGN_SAMPLE_TEXT),
                        }
                        resp = client.post(url, json=retry_payload, headers=headers)
                        api_status_code = resp.status_code
                        prompt_sanitized = True

                    if resp.status_code == 200:
                        data = resp.json()
                        items = data.get("previews", [])
                        if items:
                            for p in items:
                                g_vid = p.get("generated_voice_id") or str(uuid.uuid4())[:16]
                                b64 = p.get("audio_base_64", "")
                                dur = float(p.get("duration_secs", 3.5))
                                media_type = p.get("media_type", "audio/mpeg")
                                if b64:
                                    raw_bytes = base64.b64decode(b64)
                                    stereo = self._decode_audio_bytes_to_stereo(raw_bytes)
                                    out_wav = self.preview_cache_dir / f"design_{g_vid}.wav"
                                    sf.write(str(out_wav), stereo, self.sr)
                                previews_result.append(
                                    {
                                        "generated_voice_id": g_vid,
                                        "duration_secs": dur,
                                        "media_type": media_type,
                                    }
                                )
                            is_live = True
                    else:
                        api_error_detail = resp.text[:300]
            except Exception as exc:
                is_live = False
                api_error_detail = str(exc)[:200]
                previews_result = []

        if not previews_result and not self._is_test_runtime():
            if not self._api_key:
                err_note = "MISSING_API_KEY"
                err_spoken = (
                    "Chave da API ElevenLabs não configurada para criar prévias de voz. "
                    "Abra as Configurações (Alt+5, opção 7) e informe sua chave."
                )
            else:
                err_note = (
                    f"HTTP_{api_status_code}:{api_error_detail or ''}"
                    if api_status_code is not None
                    else f"EXC:{api_error_detail or 'API_FAILURE'}"
                )
                err_spoken = self._format_api_error_message("criação de voz", err_note)
            self.telemetry.record_event(
                {
                    "category": "ANOMALY",
                    "source": "BACKEND",
                    "active_panel": active_panel,
                    "cursor_ms": project.cursor_ms if project else 0,
                    "summary": err_spoken,
                    "details": {
                        "prompt": prompt_clean,
                        "api_status_code": api_status_code,
                        "api_error_detail": api_error_detail,
                        "api_error_note": err_note,
                    },
                }
            )
            return {
                "ok": False,
                "previews": [],
                "text": text_sample,
                "normalized_description": desc,
                "prompt_sanitized": prompt_sanitized,
                "is_live": False,
                "api_error_note": err_note,
                "spoken": err_spoken,
            }

        if not previews_result:
            h_base = int(hashlib.md5(prompt_clean.encode("utf-8")).hexdigest()[:8], 16)
            variations = [
                {"pitch": 98.0, "emotion": "NEUTRO", "suffix": "1", "style": 0.4},
                {"pitch": 135.0, "emotion": "URGENTE", "suffix": "2", "style": 0.6},
                {"pitch": 175.0, "emotion": "MELANCOLICO", "suffix": "3", "style": 0.3},
            ]
            for i, variation in enumerate(variations):
                g_vid = f"des_preview_{h_base}_{i + 1}"
                out_wav = self.preview_cache_dir / f"design_{g_vid}.wav"
                self._synthesize_expressive_local_take(
                    text=text_sample,
                    voice_id=f"voice_des_{i + 1}",
                    emotion_cue=variation["emotion"],
                    take_seed=h_base + i * 17,
                    out_wav_path=out_wav,
                )
                dur = 3.5
                if out_wav.exists():
                    try:
                        info = sf.info(str(out_wav))
                        dur = round(float(info.duration), 2)
                    except Exception:
                        dur = 3.5
                previews_result.append(
                    {
                        "generated_voice_id": g_vid,
                        "duration_secs": dur,
                        "media_type": "audio/wav",
                    }
                )

        spoken = (
            f"3 variações de voz geradas para '{prompt_clean[:35]}'. "
            "Use as setas para navegar, Espaço para ouvir e Enter para salvar."
        )
        self.telemetry.record_event(
            {
                "category": "VOICE_DESIGN_PREVIEWS_GENERATED",
                "source": "BACKEND",
                "active_panel": active_panel,
                "cursor_ms": project.cursor_ms if project else 0,
                "summary": spoken,
                "details": {
                    "prompt": prompt_clean,
                    "normalized_description": desc,
                    "prompt_sanitized": prompt_sanitized,
                    "preview_count": len(previews_result),
                    "generated_voice_ids": [p["generated_voice_id"] for p in previews_result],
                    "is_live": is_live,
                    "api_status_code": api_status_code,
                    "api_error_detail": api_error_detail,
                    "generation_latency_ms": int((time.time() - start_t) * 1000),
                },
            }
        )
        return {
            "ok": True,
            "previews": previews_result,
            "text": text_sample,
            "normalized_description": desc,
            "prompt_sanitized": prompt_sanitized,
            "is_live": is_live,
            "spoken": spoken,
        }
