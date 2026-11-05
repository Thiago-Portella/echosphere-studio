from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Iterable, List, Optional, Set
import soundfile as sf

from backend.models.project import DialogueLine, WordToken
from backend.services.editor_comments import split_editor_comment
from backend.services.speaker_detection import detect_speaker_prefix, split_speaker_names

try:
    from faster_whisper import WhisperModel  # type: ignore

    HAS_FASTER_WHISPER = True
except ImportError:
    HAS_FASTER_WHISPER = False


class WhisperAlignmentService:
    """
    Serviço Híbrido de Alinhamento Roteiro <-> Voz:
    1. Fluxo A (Áudio -> Roteiro): Transcreve arquivos de voz (via faster-whisper se disponível,
       ou alinhador cadenciado determinístico) gerando tokens navegáveis palavra por palavra.
    2. Fluxo B (Roteiro -> Áudio): Recebe um roteiro colado em texto (ex: 'NARRADOR: Era uma vez...')
       e converte em cenas/falas/palavras navegáveis por setas imediatamente.
    """

    def __init__(self) -> None:
        self._model: Optional[ object ] = None

    def parse_raw_script_into_lines(
        self,
        script_text: str,
        start_offset_ms: int = 0,
        known_speakers: Optional[Iterable[str]] = None,
        default_speaker: Optional[str] = None,
        detected_speakers_out: Optional[List[str]] = None,
    ) -> List[DialogueLine]:
        """
        Converte um roteiro colado em falas navegáveis.
        - Prefixos "NOME: fala" só viram personagem pela regra de `detect_speaker_prefix`
          (evita falsos positivos como "meu desejo para você é: viva").
        - Personagens aceitos no próprio roteiro passam a ser conhecidos para as linhas seguintes.
        - Linhas sem personagem herdam o último personagem do roteiro, ou `default_speaker`
          nas linhas iniciais, ou "NARRADOR".
        - `detected_speakers_out` (opcional) recebe, em ordem, os nomes aceitos como prefixo.
        """
        lines: List[DialogueLine] = []
        curr_ms = start_offset_ms
        known: Set[str] = {str(k).strip().upper() for k in (known_speakers or []) if str(k).strip()}
        base_speaker = (default_speaker or "").strip().upper() or "NARRADOR"
        last_speakers = split_speaker_names(base_speaker) or ["NARRADOR"]
        last_speaker = ", ".join(last_speakers)
        # Comentários `//` em linhas próprias ficam pendentes e são anexados à próxima fala criada
        pending_notes: List[str] = []

        for idx, raw_line in enumerate(script_text.splitlines(), start=1):
            speech_part, comment = split_editor_comment(raw_line)
            if comment and not speech_part:
                pending_notes.append(comment)
                continue
            stripped = speech_part.strip()
            if not stripped:
                continue
            line_notes = pending_notes + ([comment] if comment else [])
            pending_notes = []

            speaker = last_speaker
            speakers = list(last_speakers)
            text = stripped
            detected, rest = detect_speaker_prefix(stripped, known)
            if detected:
                parsed_spks = split_speaker_names(detected)
                speakers = parsed_spks if parsed_spks else [detected]
                speaker = ", ".join(speakers)
                last_speaker = speaker
                last_speakers = list(speakers)
                text = rest
                for spk in speakers:
                    known.add(spk.upper())
                    if detected_speakers_out is not None and spk.upper() not in detected_speakers_out:
                        detected_speakers_out.append(spk.upper())

            line_id = f"line-custom-{uuid.uuid4().hex[:6]}"
            words = self.align_text_to_words(line_id, text, start_ms=curr_ms, total_duration_ms=None)
            end_ms = words[-1].end_ms if words else curr_ms + 2000

            lines.append(
                DialogueLine(
                    id=line_id,
                    speaker=speaker,
                    speakers=speakers,
                    text=text,
                    start_ms=curr_ms,
                    end_ms=end_ms,
                    words=words,
                    editor_notes=line_notes,
                )
            )
            curr_ms = end_ms + 300

        # Comentários finais sem fala seguinte ficam anexados à última fala criada
        if pending_notes and lines:
            lines[-1].editor_notes = list(lines[-1].editor_notes) + pending_notes

        return lines

    def transcribe_or_align_audio(
        self,
        audio_path: str,
        fallback_text: str = "",
        speaker: str = "LOCUTOR",
        start_ms: int = 0,
        line_id: Optional[str] = None,
        prefer_transcription: bool = False,
    ) -> DialogueLine:
        target_line_id = line_id or f"line-audio-{uuid.uuid4().hex[:6]}"
        dur_ms = 3000
        p = Path(audio_path)
        if p.exists():
            try:
                info = sf.info(str(p))
                dur_ms = int(info.duration * 1000.0)
            except Exception:
                pass

        if HAS_FASTER_WHISPER and p.exists() and (not fallback_text or prefer_transcription):
            try:
                if self._model is None:
                    self._model = WhisperModel("tiny", device="cpu", compute_type="int8")
                segments, _ = self._model.transcribe(str(p), word_timestamps=True, language="pt")  # type: ignore
                words: List[WordToken] = []
                full_text_parts: List[str] = []
                idx = 1
                for seg in segments:
                    full_text_parts.append(seg.text.strip())
                    for w in getattr(seg, "words", []) or []:
                        words.append(
                            WordToken(
                                id=f"{target_line_id}-w-{idx}",
                                text=w.word.strip(),
                                start_ms=start_ms + int(w.start * 1000),
                                end_ms=start_ms + int(w.end * 1000),
                                confidence=round(float(getattr(w, "probability", 0.95)), 2),
                            )
                        )
                        idx += 1
                text_joined = " ".join(full_text_parts).strip() or "Áudio importado"
                if words:
                    return DialogueLine(
                        id=target_line_id,
                        speaker=speaker,
                        text=text_joined,
                        audio_path=str(p),
                        start_ms=start_ms,
                        end_ms=start_ms + dur_ms,
                        words=words,
                    )
            except Exception:
                pass

        text = fallback_text.strip() or f"Gravação de {speaker} ({p.stem if p.exists() else 'nova'})"
        words = self.align_text_to_words(target_line_id, text, start_ms=start_ms, total_duration_ms=dur_ms)
        return DialogueLine(
            id=target_line_id,
            speaker=speaker,
            text=text,
            audio_path=str(p) if p.exists() else None,
            start_ms=start_ms,
            end_ms=start_ms + dur_ms,
            words=words,
        )

    def align_text_to_words(
        self,
        line_id: str,
        text: str,
        start_ms: int,
        total_duration_ms: Optional[int] = None,
    ) -> List[WordToken]:
        raw_tokens = [t for t in text.split() if t.strip()]
        if not raw_tokens:
            return []

        weights = [max(2, len(t)) for t in raw_tokens]
        total_weight = sum(weights)
        if total_duration_ms is None:
            total_duration_ms = sum(max(240, w * 55) for w in weights)

        words: List[WordToken] = []
        curr = start_ms
        for idx, (tok, w) in enumerate(zip(raw_tokens, weights), start=1):
            dur = max(120, int(total_duration_ms * (w / float(total_weight))))
            words.append(
                WordToken(
                    id=f"{line_id}-w-{idx}",
                    text=tok,
                    start_ms=curr,
                    end_ms=curr + dur,
                )
            )
            curr += dur
        return words
