# Role: entity
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
import math
import re
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, model_serializer, model_validator


class StemLayer(str, Enum):
    VOICES = "VOICES"        # Camada 1: Vozes / Diálogo
    SFX = "SFX"              # Camada 2: Foley / Efeitos Sonoros Pontuais
    AMBIENCE = "AMBIENCE"    # Camada 3: Ambiência Contínua (BG de Cena)
    MUSIC = "MUSIC"          # Camada 4: Música / Trilha Sonora


class AcousticEventType(str, Enum):
    BREATH = "BREATH"                  # Respiração detectada
    LONG_PAUSE = "LONG_PAUSE"          # Pausa longa / silêncio (>0.8s)
    MOUTH_CLICK = "MOUTH_CLICK"        # Clique ou ruído de boca
    CLIPPING = "CLIPPING"              # Pico acima de -0.3 dBFS
    TRANSIENT = "TRANSIENT"            # Ataque musical / transiente


class SpatialPreset(str, Enum):
    CENTER_CLOSE = "CENTER_CLOSE"                  # Centro Perto (Voz principal)
    LEFT_CLOSE = "LEFT_CLOSE"                      # Esquerda Perto (45%)
    RIGHT_CLOSE = "RIGHT_CLOSE"                    # Direita Perto (45%)
    LEFT_FAR = "LEFT_FAR"                          # Esquerda Longe (abafamento de ar + reverb)
    RIGHT_FAR = "RIGHT_FAR"                        # Direita Longe (abafamento de ar + reverb)
    OUTSIDE_ROOM = "OUTSIDE_ROOM"                  # Fora do Quarto (Low-pass 700Hz + sala abafada)
    CAVE_ECHO = "CAVE_ECHO"                        # Caverna Profunda
    PHONE_RADIO = "PHONE_RADIO"                    # Telefone / Rádio (Band-pass 400Hz-3.2kHz)
    MOVE_LEFT_TO_RIGHT = "MOVE_LEFT_TO_RIGHT"      # Movimento automático: Esquerda -> Direita
    MOVE_RIGHT_TO_LEFT = "MOVE_RIGHT_TO_LEFT"      # Movimento automático: Direita -> Esquerda
    MOVE_FAR_TO_CLOSE = "MOVE_FAR_TO_CLOSE"        # Aproximando-se (Longe -> Perto)
    MOVE_CLOSE_TO_FAR = "MOVE_CLOSE_TO_FAR"        # Afastando-se (Perto -> Longe)


class PluginParameter(BaseModel):
    id: str
    name: str
    category: str = Field(
        default="Principais",
        description="Categoria semântica: Principais, Dinâmica, Frequências, Espaço, Saída",
    )
    value: float
    min_value: float
    max_value: float
    step: float = 0.5
    fine_step: float = 0.1
    unit: str = ""


class PluginInstance(BaseModel):
    instance_id: str
    plugin_id: str
    name: str
    format: str = "NATIVE_DSP"  # NATIVE_DSP ou VST3
    vst3_path: Optional[str] = None
    bypassed: bool = False
    auto_gain_match: bool = True
    compensation_gain_db: float = 0.0
    parameters: List[PluginParameter] = Field(default_factory=list)
    params: Optional[Dict[str, float]] = None


class WordToken(BaseModel):
    id: str
    text: str
    start_ms: int
    end_ms: int
    confidence: float = 1.0
    deleted: bool = False


class AcousticMarker(BaseModel):
    id: str
    event_type: AcousticEventType
    label: str
    start_ms: int
    end_ms: int
    peak_db: float = -12.0
    line_id: Optional[str] = None


class AnchoredEvent(BaseModel):
    id: str
    name: str
    layer: StemLayer = StemLayer.SFX
    asset_path: str
    anchor_word_id: Optional[str] = None
    end_anchor_word_id: Optional[str] = None
    end_line_id: Optional[str] = None
    scene_id: Optional[str] = None
    offset_ms: int = 0
    sync_point_ms: int = 0
    duration_ms: int = 1500
    gain_db: float = 0.0
    pan: float = 0.0  # -1.0 (Esquerda) a +1.0 (Direita)
    pan_end: Optional[float] = None  # Se definido, interpola o pan de `pan` até `pan_end`
    spatial_preset: SpatialPreset = SpatialPreset.CENTER_CLOSE
    loop_scene: bool = False
    fade_in_ms: int = 20
    fade_out_ms: int = 80
    muted: bool = False
    entry_mode: str = "RIPPLE"  # "RIPPLE" (abre espaço na timeline quando offset_ms < 0) ou "OVERLAP" (sobrepõe fala anterior)
    pushed_ripple_ms: int = 0   # Quantidade de ms empurrada na fala ancorada e seguintes ao inserir este evento
    fx_chain: List[PluginInstance] = Field(default_factory=list)


class VoiceTrack(BaseModel):
    id: str
    voice_id: Optional[str] = None
    voice_name: Optional[str] = None
    speaker: Optional[str] = None
    audio_file_path: Optional[str] = None
    cache_hash: Optional[str] = None
    source_type: str = "elevenlabs"  # "elevenlabs" | "mic" | "imported" | "demo_synth"
    label: str = "Voz Principal"
    enabled: bool = True
    volume: float = 1.0  # Ganho linear (1.0 = 0 dB, 0.0 = mudo, 2.0 = +6 dB)
    pan: float = 0.0  # -1.0 (Esquerda) a +1.0 (Direita)
    spatial_preset: str = "CENTER_CLOSE"
    time_offset_ms: int = 0  # Deslocamento relativo a line.start_ms (atraso/adiantamento)
    duration_ms: int = 0
    words: List[WordToken] = Field(default_factory=list)
    created_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    fx_chain: List[PluginInstance] = Field(default_factory=list)
    spatial_explicitly_set: bool = False
    fx_explicitly_set: bool = False
    unaligned_audio_path: Optional[str] = None
    unaligned_words: List[WordToken] = Field(default_factory=list)
    unaligned_duration_ms: int = 0

    @property
    def audio_path(self) -> Optional[str]:
        """Alias para interoperabilidade com código legado e frontend."""
        return self.audio_file_path

    @audio_path.setter
    def audio_path(self, val: Optional[str]) -> None:
        self.audio_file_path = val

    @property
    def name(self) -> str:
        """Alias para label."""
        return self.label

    @name.setter
    def name(self, val: str) -> None:
        self.label = val

    @property
    def offset_ms(self) -> int:
        """Alias para time_offset_ms."""
        return self.time_offset_ms

    @offset_ms.setter
    def offset_ms(self, val: int) -> None:
        self.time_offset_ms = val

    @property
    def is_primary(self) -> bool:
        return self.enabled

    @property
    def gain_db(self) -> float:
        """Converte volume linear em decibéis."""
        return round(20.0 * math.log10(max(self.volume, 1e-4)), 4)

    @gain_db.setter
    def gain_db(self, db_val: float) -> None:
        self.volume = max(0.0, 10.0 ** (float(db_val) / 20.0))

    @model_serializer(mode="wrap")
    def _serialize_with_gain_db(self, serializer: Any) -> Dict[str, Any]:
        d = serializer(self)
        if isinstance(d, dict):
            d["gain_db"] = round(self.gain_db, 2)
        return d

    @model_validator(mode="before")
    @classmethod
    def _normalize_paths_and_fields(cls, data: Any) -> Any:
        if isinstance(data, dict):
            # Normaliza audio_path <-> audio_file_path
            if "audio_path" in data and "audio_file_path" not in data:
                data["audio_file_path"] = data["audio_path"]
            elif "audio_file_path" in data and "audio_path" not in data:
                data["audio_path"] = data["audio_file_path"]
            # Normaliza label <-> name
            if "name" in data and "label" not in data:
                data["label"] = data["name"]
            elif "label" in data and "name" not in data:
                data["name"] = data["label"]
            # Normaliza offset_ms <-> time_offset_ms
            if "offset_ms" in data and "time_offset_ms" not in data:
                data["time_offset_ms"] = data["offset_ms"]
            elif "time_offset_ms" in data and "offset_ms" not in data:
                data["offset_ms"] = data["time_offset_ms"]
            # Converte gain_db se volume não estiver presente
            if "gain_db" in data and "volume" not in data:
                db_val = float(data["gain_db"])
                data["volume"] = max(0.0, 10.0 ** (db_val / 20.0))
            elif "volume" in data and "gain_db" not in data:
                vol = float(data["volume"])
                data["gain_db"] = 20.0 * math.log10(max(vol, 1e-4))
            # Normaliza created_at se for int (timestamp)
            if "created_at" in data and isinstance(data["created_at"], (int, float)):
                data["created_at"] = str(data["created_at"])
        return data


class DialogueLine(BaseModel):
    id: str
    speaker: str
    text: str
    audio_path: Optional[str] = None
    start_ms: int = 0
    end_ms: int = 2500
    gain_db: float = 0.0
    pan: float = 0.0
    spatial_preset: SpatialPreset = SpatialPreset.CENTER_CLOSE
    # DEPRECATED: a ciclagem de dramaturgia foi removida. Mantido apenas por compatibilidade
    # com projetos legados; o validador converte valores != "NEUTRO" em Audio Tags inline
    # no texto (ex.: "[whispers] ...") e o campo volta sempre para "NEUTRO".
    emotion_cue: str = "NEUTRO"
    stability_override: Optional[float] = None
    style_override: Optional[float] = None
    generation_source: str = "DEMO_SYNTH"
    last_char_cost: int = 0
    cache_hash: Optional[str] = None
    words: List[WordToken] = Field(default_factory=list)
    acoustic_markers: List[AcousticMarker] = Field(default_factory=list)
    is_recorded: bool = False
    take_id: Optional[str] = None

    # --- Multi-Speaker & Herança Acústica ---
    speakers: List[str] = Field(default_factory=list)
    last_generated_speaker: Optional[str] = None
    spatial_explicitly_set: bool = False
    fx_explicitly_set: bool = False
    fx_chain: List[PluginInstance] = Field(default_factory=list)

    # --- Extensão 1:N VoiceTracks ---
    voice_tracks: List[VoiceTrack] = Field(default_factory=list)
    active_track_id: Optional[str] = None
    is_multi_track: bool = False
    take_mode_explicit: Optional[str] = None
    muted: bool = False
    chorus_alignment_mode: Optional[str] = None
    custom_gap_ms: Optional[int] = None
    timing_explicitly_set: bool = False

    # --- Comentários do Editor (`// ...`) — nunca falados, nunca enviados à ElevenLabs ---
    editor_notes: List[str] = Field(default_factory=list)

    @staticmethod
    def _extract_editor_comments(data: Any) -> Any:
        """
        Rede de segurança universal: se `text` chegar com `// comentário` (roteiro colado,
        JSON legado, comandos naturais, scripts), o comentário é movido para `editor_notes`
        e removido do texto falado e das palavras navegáveis.
        """
        if isinstance(data, dict) and isinstance(data.get("text"), str):
            from backend.services.editor_comments import has_editor_comment, split_editor_comment

            if has_editor_comment(data["text"]):
                speech, comment = split_editor_comment(data["text"])
                notes = list(data.get("editor_notes") or [])
                if comment and comment not in notes:
                    notes.append(comment)
                data["editor_notes"] = notes
                data["text"] = speech
                words = data.get("words")
                if isinstance(words, list) and words:
                    kept = []
                    for w in words:
                        w_text = w.get("text", "") if isinstance(w, dict) else getattr(w, "text", "")
                        if str(w_text).startswith("//"):
                            break
                        kept.append(w)
                    data["words"] = kept
        return data

    @property
    def active_take_id(self) -> Optional[str]:
        return self.active_track_id

    @active_take_id.setter
    def active_take_id(self, val: Optional[str]) -> None:
        self.active_track_id = val

    @property
    def take_mode(self) -> str:
        if self.take_mode_explicit in ("EXCLUSIVE", "TAKE_EXCLUSIVE"):
            return "EXCLUSIVE"
        return "SIMULTANEOUS" if (self.take_mode_explicit in ("SIMULTANEOUS", "LAYERS") or self.is_multi_track) else "EXCLUSIVE"

    @take_mode.setter
    def take_mode(self, val: str) -> None:
        self.take_mode_explicit = "SIMULTANEOUS" if str(val).upper() in ("SIMULTANEOUS", "LAYERS") else "EXCLUSIVE"
        self.is_multi_track = (self.take_mode_explicit == "SIMULTANEOUS")

    @model_validator(mode="before")
    @classmethod
    def _migrate_legacy_voice_track(cls, data: Any) -> Any:
        """Cria automaticamente uma VoiceTrack padrão primária se voice_tracks estiver ausente ou vazio."""
        data = DialogueLine._extract_editor_comments(data)
        if isinstance(data, dict):
            from backend.services.legacy_migration import migrate_legacy_emotion_in_line_dict
            data = migrate_legacy_emotion_in_line_dict(data)
            if "active_take_id" in data and "active_track_id" not in data:
                data["active_track_id"] = data["active_take_id"]
            if "take_mode" in data:
                data["take_mode_explicit"] = "SIMULTANEOUS" if str(data["take_mode"]).upper() in ("SIMULTANEOUS", "LAYERS") else "EXCLUSIVE"
                data["is_multi_track"] = (data["take_mode_explicit"] == "SIMULTANEOUS")

            # Sincroniza speakers e speaker com normalização e parsing seguro
            raw_speakers = data.get("speakers")
            raw_speaker = data.get("speaker")
            if raw_speakers and isinstance(raw_speakers, list):
                clean_speakers = [str(s).strip() for s in raw_speakers if str(s).strip()]
                data["speakers"] = clean_speakers
                if not raw_speaker:
                    data["speaker"] = ", ".join(clean_speakers) if clean_speakers else "Locutor"
            else:
                if raw_speaker and isinstance(raw_speaker, str):
                    parsed = [s.strip() for s in re.split(r"[,+&]", raw_speaker) if s.strip()]
                    data["speakers"] = parsed if parsed else [raw_speaker.strip()]
                else:
                    data["speakers"] = ["Locutor"]
                    if not raw_speaker:
                        data["speaker"] = "Locutor"

            tracks = data.get("voice_tracks")
            if not tracks:
                line_id = data.get("id", "line")
                track_id = data.get("take_id") or f"track-{line_id}-1"
                raw_audio = data.get("audio_path") or data.get("audio_file_path")
                raw_hash = data.get("cache_hash")
                src_type = (
                    "mic"
                    if data.get("is_recorded") or data.get("generation_source") == "MIC_RECORDING"
                    else ("imported" if data.get("generation_source") == "AUDIO_IMPORT" else "elevenlabs")
                )
                spk_candidate = data.get("speakers", [data.get("speaker", "Locutor")])
                speaker = spk_candidate[0] if spk_candidate else data.get("speaker", "Locutor")
                label = f"Voz Principal ({speaker})" if speaker else "Voz Principal"
                preset = data.get("spatial_preset", "CENTER_CLOSE")
                if hasattr(preset, "value"):
                    preset = preset.value

                gain_db = float(data.get("gain_db", 0.0))
                vol = max(0.0, 10.0 ** (gain_db / 20.0))

                primary_track = {
                    "id": track_id,
                    "name": label,
                    "label": label,
                    "speaker": speaker,
                    "voice_id": data.get("voice_id"),
                    "audio_file_path": raw_audio,
                    "audio_path": raw_audio,
                    "cache_hash": raw_hash,
                    "source_type": src_type,
                    "enabled": True,
                    "volume": vol,
                    "gain_db": gain_db,
                    "pan": float(data.get("pan", 0.0)),
                    "spatial_preset": str(preset),
                    "time_offset_ms": 0,
                    "offset_ms": 0,
                    "words": data.get("words", []),
                    "created_at": "2026-11-01T00:00:00Z",
                    "fx_chain": data.get("fx_chain", []),
                    "spatial_explicitly_set": data.get("spatial_explicitly_set", False),
                    "fx_explicitly_set": data.get("fx_explicitly_set", False),
                }
                data["voice_tracks"] = [primary_track]
                if not data.get("active_track_id"):
                    data["active_track_id"] = track_id
                if "is_multi_track" not in data:
                    data["is_multi_track"] = False
            else:
                if "audio_path" not in data and "audio_file_path" not in data:
                    first_track = tracks[0] if isinstance(tracks, list) and tracks else None
                    if isinstance(first_track, dict):
                        data["audio_path"] = first_track.get("audio_file_path") or first_track.get("audio_path")
                if "cache_hash" not in data:
                    first_track = tracks[0] if isinstance(tracks, list) and tracks else None
                    if isinstance(first_track, dict) and "cache_hash" in first_track:
                        data["cache_hash"] = first_track.get("cache_hash")
                if isinstance(tracks, list) and data.get("speakers"):
                    spk_list = data["speakers"]
                    for idx, trk in enumerate(tracks):
                        if isinstance(trk, dict) and not trk.get("speaker"):
                            trk["speaker"] = spk_list[idx % len(spk_list)]
        return data

    def __setattr__(self, name: str, value: Any) -> None:
        super().__setattr__(name, value)
        if name == "speaker":
            if isinstance(value, str):
                parsed = [s.strip() for s in re.split(r"[,+&]", value) if s.strip()]
                super().__setattr__("speakers", parsed if parsed else ([value.strip()] if value.strip() else ["Locutor"]))
        elif name == "speakers":
            if isinstance(value, list) and value:
                clean = [str(s).strip() for s in value if str(s).strip()]
                super().__setattr__("speakers", clean)
                current_speaker = getattr(self, "speaker", None)
                if not current_speaker:
                    super().__setattr__("speaker", ", ".join(clean))
        if (
            hasattr(self, "voice_tracks")
            and len(self.voice_tracks) == 1
            and len(getattr(self, "speakers", [])) <= 1
        ):
            active = self.get_active_track()
            if active:
                if name == "audio_path":
                    active.audio_file_path = value
                    active.audio_path = value
                elif name == "cache_hash":
                    active.cache_hash = value
                elif name == "words":
                    active.words = list(value) if value else []

    @model_validator(mode="after")
    def _sync_active_track_state(self) -> DialogueLine:
        """
        Sincroniza os campos legados raiz (audio_path, cache_hash, words)
        com a faixa ativa para que zero testes ou código existente quebrem,
        sem jamais sobrescrever o audio_file_path individual de faixas em falas multi-track.
        """
        if self.voice_tracks:
            # Garante que active_track_id aponta para uma faixa válida
            if not self.active_track_id or not any(t.id == self.active_track_id for t in self.voice_tracks):
                enabled_t = next((t for t in self.voice_tracks if t.enabled), None)
                self.active_track_id = enabled_t.id if enabled_t else self.voice_tracks[0].id

            if len([t for t in self.voice_tracks if t.enabled]) > 1 and self.take_mode_explicit not in ("EXCLUSIVE", "TAKE_EXCLUSIVE"):
                super().__setattr__("is_multi_track", True)

            active = next((t for t in self.voice_tracks if t.id == self.active_track_id), self.voice_tracks[0])

            # Sincronização segura de audio_path: se a faixa ativa já tem seu próprio caminho, ela é a fonte da verdade
            if active.audio_file_path:
                super().__setattr__("audio_path", active.audio_file_path)
            elif active.audio_path:
                active.audio_file_path = active.audio_path
                super().__setattr__("audio_path", active.audio_path)
            elif self.audio_path and len(self.voice_tracks) == 1:
                active.audio_file_path = self.audio_path
                active.audio_path = self.audio_path

            # Sincronização segura de cache_hash
            if active.source_type in ("mic", "file", "imported"):
                super().__setattr__("cache_hash", None)
            elif active.cache_hash:
                super().__setattr__("cache_hash", active.cache_hash)
            elif self.cache_hash is None and len(self.voice_tracks) == 1:
                active.cache_hash = None
            elif self.cache_hash and len(self.voice_tracks) == 1:
                active.cache_hash = self.cache_hash

            # Sincronização bidirecional de words
            if not self.words and active.words:
                self.words = list(active.words)
            elif self.words and (not active.words or len(self.words) != len(active.words)):
                active.words = list(self.words)

            # Sincroniza is_recorded e take_id
            if active.source_type in ("mic", "MICROPHONE") or getattr(active, "is_recorded", False):
                self.is_recorded = True
                self.take_id = active.id
        return self

    def get_active_track(self) -> Optional[VoiceTrack]:
        """Retorna a faixa atualmente ativa/selecionada."""
        if not self.voice_tracks:
            return None
        for t in self.voice_tracks:
            if t.id == self.active_track_id:
                return t
        return self.voice_tracks[0]

    def get_enabled_tracks(self) -> List[VoiceTrack]:
        """Retorna todas as faixas com enabled=True."""
        return [t for t in self.voice_tracks if t.enabled]

    def add_voice_track(
        self, track: VoiceTrack, as_active: bool = True, as_layer: bool = False
    ) -> VoiceTrack:
        """
        Adiciona ou atualiza uma faixa de voz da fala respeitando o limite estrito de
        1 VoiceTrack por personagem (len(voice_tracks) <= len(speakers)) para sínteses padrão,
        ao mesmo tempo que suporta tomadas alternativas (takes) e camadas (layers/overdub).
        """
        # 1. Garante que self.speakers está inicializado
        if not hasattr(self, "speakers") or not self.speakers:
            if hasattr(self, "speaker") and self.speaker:
                self.speakers = [s.strip() for s in re.split(r"[,+&]", self.speaker) if s.strip()]
            else:
                self.speakers = ["Locutor"]

        target_spk = track.speaker.strip() if track.speaker and track.speaker.strip() else None

        # Identifica se é uma tomada/camada com rótulo próprio explícito
        clean_label = (track.label or "").strip()
        is_default_label = not clean_label or clean_label == "Voz Principal" or clean_label.startswith("Voz Principal (")
        has_custom_label = not is_default_label
        is_take_label = bool(clean_label and any(w in clean_label.lower() for w in ("take", "camada", "overdub", "harmonia", "coro", "tomada", "mic", "gravação", "gravacao")))
        is_distinct_take = is_take_label or (has_custom_label and not target_spk) or (track.source_type in ("mic", "file", "imported"))

        # Se a track não tiver speaker definido:
        if not target_spk:
            if as_layer and len(self.voice_tracks) >= len(self.speakers):
                target_spk = clean_label if has_custom_label else f"Voz {len(self.voice_tracks) + 1}"
                track.speaker = target_spk
            else:
                target_spk = self.speakers[0] if self.speakers else "Locutor"
                track.speaker = target_spk

        # 2. Procura faixa existente com o mesmo speaker (apenas se NÃO for tomada alternativa/distinta)
        existing_track = None
        if target_spk and not is_distinct_take:
            for t in self.voice_tracks:
                if t.speaker and t.speaker.strip().upper() == target_spk.upper():
                    existing_track = t
                    break
        elif any(t.id == track.id for t in self.voice_tracks):
            existing_track = next(t for t in self.voice_tracks if t.id == track.id)

        # Se for nova camada explícita de microfone (overdub) ou importação de arquivo, diferencia o speaker
        # para preservar o histórico da camada e respeitar len(voice_tracks) <= len(speakers)
        is_overdub_layer = "overdub" in (track.label or "").lower()
        if existing_track is not None and (as_layer or is_overdub_layer) and track.source_type in ("mic", "file", "imported"):
            layer_spk = track.label.strip() if track.label and track.label.strip() else f"{target_spk} (Overdub {len(self.voice_tracks) + 1})"
            track.speaker = layer_spk
            target_spk = layer_spk
            existing_track = None
            if is_overdub_layer:
                as_layer = True

        # 3. Se já existe faixa para este speaker/id, atualiza as propriedades em vez de duplicar
        if existing_track is not None:
            if track.voice_id:
                existing_track.voice_id = track.voice_id
            if track.voice_name:
                existing_track.voice_name = track.voice_name
            if track.audio_file_path:
                existing_track.audio_file_path = track.audio_file_path
            if track.source_type in ("mic", "file", "imported"):
                existing_track.cache_hash = None
            else:
                existing_track.cache_hash = track.cache_hash
            if track.source_type:
                existing_track.source_type = track.source_type
            if track.label:
                existing_track.label = track.label
            if track.duration_ms:
                existing_track.duration_ms = track.duration_ms
            existing_track.time_offset_ms = track.time_offset_ms
            existing_track.volume = track.volume
            existing_track.pan = track.pan
            existing_track.spatial_preset = track.spatial_preset
            if track.words:
                existing_track.words = list(track.words)
            if track.fx_chain:
                existing_track.fx_chain = list(track.fx_chain)
            if getattr(track, "spatial_explicitly_set", False):
                existing_track.spatial_explicitly_set = True
            if getattr(track, "fx_explicitly_set", False):
                existing_track.fx_explicitly_set = True

            if as_layer:
                existing_track.enabled = True
                self.is_multi_track = len(self.get_enabled_tracks()) > 1
                if as_active:
                    self.active_track_id = existing_track.id
            else:
                if as_active:
                    self.active_track_id = existing_track.id
                    existing_track.enabled = True
                    for t in self.voice_tracks:
                        if t.id != existing_track.id:
                            t.enabled = False
                    self.is_multi_track = False
                else:
                    existing_track.enabled = False

            if as_active:
                if existing_track.audio_file_path:
                    self.audio_path = existing_track.audio_file_path
                if existing_track.source_type in ("mic", "file", "imported"):
                    self.cache_hash = None
                else:
                    self.cache_hash = existing_track.cache_hash
                if existing_track.words:
                    self.words = list(existing_track.words)
                if existing_track.source_type in ("mic", "MICROPHONE"):
                    self.is_recorded = True
                    self.take_id = existing_track.id

            return existing_track

        # 4. Faixa não existe para este speaker ou é uma tomada/camada distinta.
        norm_speakers = [s.strip().upper() for s in self.speakers]
        if target_spk.upper() not in norm_speakers:
            if as_layer or (not is_distinct_take and len(self.voice_tracks) >= len(self.speakers)):
                self.speakers.append(target_spk)
                self.speaker = ", ".join(self.speakers)

        # Garante limite estrito len(voice_tracks) <= len(speakers) apenas quando não for tomada/camada distinta
        if not is_distinct_take and len(self.voice_tracks) >= len(self.speakers):
            target_idx = next((i for i, t in enumerate(self.voice_tracks) if t.id == self.active_track_id), -1)
            if target_idx == -1 and self.voice_tracks:
                target_idx = len(self.voice_tracks) - 1
            if target_idx != -1:
                self.voice_tracks[target_idx] = track
            else:
                self.voice_tracks.append(track)
        else:
            self.voice_tracks.append(track)

        if as_layer:
            track.enabled = True
            self.is_multi_track = len(self.get_enabled_tracks()) > 1
            if as_active:
                self.active_track_id = track.id
        else:
            if as_active:
                self.active_track_id = track.id
                track.enabled = True
                for t in self.voice_tracks:
                    if t.id != track.id:
                        t.enabled = False
                self.is_multi_track = False
            else:
                track.enabled = False

        if as_active:
            if track.audio_file_path:
                self.audio_path = track.audio_file_path
            if track.source_type in ("mic", "file", "imported"):
                self.cache_hash = None
            else:
                self.cache_hash = track.cache_hash
            if track.words:
                self.words = list(track.words)
            if track.source_type in ("mic", "MICROPHONE"):
                self.is_recorded = True
                self.take_id = track.id

        return track

    def remove_voice_track(self, track_id: str) -> bool:
        """
        Remove a faixa especificada.
        Impede a remoção se for a única faixa existente.
        """
        if len(self.voice_tracks) <= 1:
            return False
        idx = next((i for i, t in enumerate(self.voice_tracks) if t.id == track_id), -1)
        if idx == -1:
            return False
        self.voice_tracks.pop(idx)

        if self.active_track_id == track_id:
            enabled = self.get_enabled_tracks()
            self.active_track_id = enabled[0].id if enabled else self.voice_tracks[0].id

        self.is_multi_track = len(self.get_enabled_tracks()) > 1
        active = self.get_active_track()
        if active:
            if active.audio_file_path:
                self.audio_path = active.audio_file_path
            self.cache_hash = active.cache_hash
            if active.words:
                self.words = list(active.words)
        return True

    def set_active_track(self, track_id: str) -> bool:
        """
        Define a faixa ativa.
        Se not is_multi_track, desabilita as demais e habilita apenas ela.
        """
        target = next((t for t in self.voice_tracks if t.id == track_id), None)
        if target is None:
            return False
        self.active_track_id = track_id
        if not self.is_multi_track:
            target.enabled = True
            for t in self.voice_tracks:
                if t.id != track_id:
                    t.enabled = False
        else:
            target.enabled = True
        if target.audio_file_path:
            self.audio_path = target.audio_file_path
        if target.source_type in ("mic", "file", "imported"):
            self.cache_hash = None
        else:
            self.cache_hash = target.cache_hash
        if target.words:
            self.words = list(target.words)
        if target.source_type in ("mic", "MICROPHONE"):
            self.is_recorded = True
            self.take_id = target.id
        return True

    def toggle_track_enabled(self, track_id: str, enabled: Optional[bool] = None) -> bool:
        """
        Alterna ou define o estado enabled de uma faixa.
        Atualiza is_multi_track de acordo com a contagem de faixas ativas.
        """
        target = next((t for t in self.voice_tracks if t.id == track_id), None)
        if target is None:
            return False
        target.enabled = (not target.enabled) if enabled is None else bool(enabled)
        enabled_tracks = self.get_enabled_tracks()
        self.is_multi_track = len(enabled_tracks) > 1

        if target.enabled and not self.active_track_id:
            self.active_track_id = target.id
        elif not target.enabled and self.active_track_id == track_id:
            if enabled_tracks:
                self.active_track_id = enabled_tracks[0].id

        active = self.get_active_track()
        if active:
            if active.audio_file_path:
                self.audio_path = active.audio_file_path
            self.cache_hash = active.cache_hash
            if active.words:
                self.words = list(active.words)
        return True


class VoiceCastMember(BaseModel):
    speaker: str
    voice_id: str
    voice_name: str
    description: str = ""
    stability: float = 0.50
    similarity_boost: float = 0.75
    style: float = 0.35
    spatial_preset: SpatialPreset = SpatialPreset.CENTER_CLOSE
    pan: float = 0.0
    gain_db: float = 0.0
    fx_chain: List[PluginInstance] = Field(default_factory=list)
    voice_profile: Dict[str, Any] = Field(default_factory=dict)


class Scene(BaseModel):
    id: str
    title: str
    description: str = ""
    environment_preset: str = "Quarto Neutro"
    crossfade_ms: int = 1200
    lines: List[DialogueLine] = Field(default_factory=list)
    scene_events: List[AnchoredEvent] = Field(default_factory=list)


class Act(BaseModel):
    id: str
    title: str
    scenes: List[Scene] = Field(default_factory=list)


class DuckingProfile(BaseModel):
    enabled: bool = True
    threshold_db: float = -32.0
    reduction_db: float = -12.0
    attack_ms: int = 40
    release_ms: int = 350
    spectral_voice_priority: bool = True  # Atenua prioritariamente 300Hz-3.5kHz na música


class StemBusConfig(BaseModel):
    layer: StemLayer
    name: str
    gain_db: float = 0.0
    pan: float = 0.0
    muted: bool = False
    solo: bool = False
    ducking: DuckingProfile = Field(default_factory=DuckingProfile)
    fx_chain: List[PluginInstance] = Field(default_factory=list)


class AccessibilitySettings(BaseModel):
    agent_diagnostic_enabled: bool = True
    smart_ducking_announcements: bool = True
    earcons_enabled: bool = True
    web_speech_fallback: bool = False
    speech_rate: float = 1.2
    split_monitoring_enabled: bool = False
    main_output_device: str = "Padrão do Sistema"
    monitor_output_device: str = "Padrão do Sistema (Binaural Offset)"
    elevenlabs_quality_mode: str = "DRAFT_FLASH"  # DRAFT_FLASH (0.5x crédito) ou STUDIO_V3 (1x crédito)
    elevenlabs_api_key_configured: bool = False
    auto_save_enabled: bool = True
    auto_save_interval_sec: int = 0  # 0 = contínuo a cada alteração; 15, 30, 60, 120 = intervalo em segundos
    auto_save_max_backups: int = 10  # pontos de restauração rotativos mantidos por projeto
    auto_room_tone_enabled: bool = True
    sfx_library_folders: List[str] = Field(default_factory=list)
    vst3_folders: List[str] = Field(default_factory=lambda: [r"C:\Program Files\Common Files\VST3"])


class ProjectModel(BaseModel):
    id: str = "proj-echosphere-demo"
    title: str = "O Mistério da Taverna do Corvo (História Demo)"
    sample_rate: int = 44100
    target_lufs: float = -16.0
    cursor_ms: int = 0
    is_playing: bool = False
    selected_act_id: Optional[str] = "act-1"
    selected_scene_id: Optional[str] = "scene-1"
    selected_line_id: Optional[str] = "line-1"
    selected_word_id: Optional[str] = "line-1-w-1"
    selection_start_ms: Optional[int] = None
    selection_end_ms: Optional[int] = None
    is_recording: bool = False
    recording_line_id: Optional[str] = None
    acts: List[Act] = Field(default_factory=list)
    stems: Dict[StemLayer, StemBusConfig] = Field(default_factory=dict)
    voice_cast: Dict[str, VoiceCastMember] = Field(default_factory=dict)
    settings: AccessibilitySettings = Field(default_factory=AccessibilitySettings)
    last_generated_speaker: Optional[str] = None
    master_fx_chain: List[PluginInstance] = Field(default_factory=list)
