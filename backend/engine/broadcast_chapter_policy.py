# Role: policy
"""Política pura de Capítulos por Cena, Metadados Editoriais e BWF (`broadcast_chapter_policy.py`)."""

from __future__ import annotations

import struct
from typing import Any, Dict, List, Tuple


def extract_scene_chapters(
    scenes: List[Any],
    time_offset_ms: int = 0,
    total_duration_ms: int = 0,
) -> List[Dict[str, Any]]:
    """Extrai início, fim e título de cada cena para geração de capítulos MP3/FLAC/WAV."""
    chapters: List[Dict[str, Any]] = []
    for idx, sc in enumerate(scenes, start=1):
        lines = getattr(sc, "lines", None) or []
        if lines:
            raw_start = min(int(getattr(ln, "start_ms", 0) or 0) for ln in lines)
            raw_end = max(int(getattr(ln, "end_ms", raw_start + 1000) or (raw_start + 1000)) for ln in lines)
        else:
            raw_start = 0 if idx == 1 else (chapters[-1]["end_ms"] + int(time_offset_ms))
            raw_end = raw_start + 1000
        start_ms = max(0, raw_start - int(time_offset_ms))
        end_ms = max(start_ms + 100, raw_end - int(time_offset_ms))
        if total_duration_ms > 0:
            end_ms = min(total_duration_ms, end_ms)
        title = str(getattr(sc, "title", "") or f"Cena {idx}")
        chapters.append({
            "index": idx,
            "id": str(getattr(sc, "id", f"ch-{idx}")),
            "title": title,
            "start_ms": start_ms,
            "end_ms": max(start_ms + 1, end_ms),
        })
    return chapters


def _pad_chunk(tag: bytes, payload: bytes) -> bytes:
    padded = payload + (b"\x00" if len(payload) % 2 == 1 else b"")
    return tag + struct.pack("<I", len(payload)) + padded


def _ascii_fixed(text: str, length: int) -> bytes:
    raw = (text or "").encode("ascii", "ignore")[:length]
    return raw.ljust(length, b"\x00")


def build_bwf_bext_and_cue_chunks(
    metadata: Dict[str, Any],
    chapters: List[Dict[str, Any]],
    sample_rate: int,
    origin_date: str,
    origin_time: str,
) -> bytes:
    """Constrói subchunks RIFF padrão EBU Tech 3285 (`bext`, `cue ` e `LIST adtl/labl`)."""
    desc = f"{metadata.get('title', 'Echosphere Studio')} - {metadata.get('series', '')}".strip(" -")
    originator = str(metadata.get("director") or metadata.get("author") or "Echosphere Studio")
    orig_ref = f"ECHO-EP{int(metadata.get('episode') or 1):03d}"
    bext_body = (
        _ascii_fixed(desc, 256)
        + _ascii_fixed(originator, 32)
        + _ascii_fixed(orig_ref, 32)
        + _ascii_fixed(origin_date[:10], 10)
        + _ascii_fixed(origin_time[:8], 8)
        + struct.pack("<Q", 0)
        + struct.pack("<H", 1)
        + (b"\x00" * 64)
        + struct.pack("<HHHHH", 0, 0, 0, 0, 0)
        + (b"\x00" * 180)
    )
    coding_hist = f"A=PCM,F={int(sample_rate)},W=24,M=stereo,T=Echosphere Studio\r\n".encode("ascii", "ignore")
    chunks = bytearray(_pad_chunk(b"bext", bext_body + coding_hist))

    if chapters:
        cue_buf = bytearray(struct.pack("<I", len(chapters)))
        adtl_buf = bytearray(b"adtl")
        for ch in chapters:
            cid = int(ch["index"])
            sample_pos = max(0, int(round((ch["start_ms"] / 1000.0) * float(sample_rate))))
            cue_buf += struct.pack("<II4sIII", cid, sample_pos, b"data", 0, 0, sample_pos)
            lbl_bytes = str(ch["title"]).encode("utf-8", "ignore") + b"\x00"
            adtl_buf += _pad_chunk(b"labl", struct.pack("<I", cid) + lbl_bytes)
        chunks += _pad_chunk(b"cue ", bytes(cue_buf))
        chunks += _pad_chunk(b"LIST", bytes(adtl_buf))
    return bytes(chunks)


def inject_wav_bwf_chunks(wav_bytes: bytes, extra_chunks: bytes) -> bytes:
    """Anexa chunks BWF/Cue ao final de um buffer RIFF WAV atualizando o tamanho total RIFF."""
    if len(wav_bytes) < 12 or wav_bytes[:4] != b"RIFF" or wav_bytes[8:12] != b"WAVE":
        return wav_bytes
    base = bytearray(wav_bytes)
    if len(base) % 2 == 1:
        base.append(0)
    base.extend(extra_chunks)
    new_riff_size = len(base) - 8
    base[4:8] = struct.pack("<I", new_riff_size)
    return bytes(base)


def _encode_id3_frame(frame_id: str, payload: bytes) -> bytes:
    return frame_id.encode("ascii")[:4] + struct.pack(">I", len(payload)) + b"\x00\x00" + payload


def _encode_text_frame(frame_id: str, text: str) -> bytes:
    encoded = (text or "").encode("utf-16")
    return _encode_id3_frame(frame_id, b"\x01" + encoded)


def _synchsafe(val: int) -> bytes:
    return bytes([(val >> 21) & 0x7F, (val >> 14) & 0x7F, (val >> 7) & 0x7F, val & 0x7F])


def build_id3v2_with_chapters(
    metadata: Dict[str, Any],
    chapters: List[Dict[str, Any]],
) -> bytes:
    """Constrói tag ID3v2.3 completa com metadados editoriais, CTOC e frames CHAP por Cena."""
    frames = bytearray()
    frames += _encode_text_frame("TIT2", str(metadata.get("title") or "Echosphere Studio"))
    artist = str(metadata.get("author") or metadata.get("cast_summary") or "Echosphere Studio")
    frames += _encode_text_frame("TPE1", artist)
    if metadata.get("series"):
        frames += _encode_text_frame("TALB", str(metadata["series"]))
    if metadata.get("episode"):
        frames += _encode_text_frame("TRCK", str(metadata["episode"]))
    if metadata.get("year"):
        frames += _encode_text_frame("TYER", str(metadata["year"]))
    if metadata.get("copyright"):
        frames += _encode_text_frame("TCOP", str(metadata["copyright"]))
    synopsis = str(metadata.get("synopsis") or "").strip()
    if synopsis:
        comm_payload = b"\x01por" + b"\xff\xfe\x00\x00" + synopsis.encode("utf-16")
        frames += _encode_id3_frame("COMM", comm_payload)

    if chapters:
        child_ids = [f"chp{ch['index']}".encode("ascii") + b"\x00" for ch in chapters]
        ctoc_payload = bytearray(b"toc\x00\x03")
        ctoc_payload.append(len(child_ids) & 0xFF)
        for cid in child_ids:
            ctoc_payload.extend(cid)
        ctoc_payload.extend(_encode_text_frame("TIT2", "Cenas"))
        frames += _encode_id3_frame("CTOC", bytes(ctoc_payload))

        for ch, cid in zip(chapters, child_ids):
            chap_body = bytearray(cid)
            chap_body.extend(struct.pack(">IIII", int(ch["start_ms"]), int(ch["end_ms"]), 0xFFFFFFFF, 0xFFFFFFFF))
            chap_body.extend(_encode_text_frame("TIT2", str(ch["title"])))
            frames += _encode_id3_frame("CHAP", bytes(chap_body))

    header = b"ID3\x03\x00\x00" + _synchsafe(len(frames))
    return header + bytes(frames)


def inject_mp3_id3_chapters(mp3_bytes: bytes, id3_tag: bytes) -> bytes:
    """Remove tag ID3v2 existente no início do MP3 e prefixa a nova tag com capítulos."""
    pos = 0
    if len(mp3_bytes) >= 10 and mp3_bytes[:3] == b"ID3":
        sz = (
            ((mp3_bytes[6] & 0x7F) << 21)
            | ((mp3_bytes[7] & 0x7F) << 14)
            | ((mp3_bytes[8] & 0x7F) << 7)
            | (mp3_bytes[9] & 0x7F)
        )
        pos = min(len(mp3_bytes), 10 + sz)
    return id3_tag + mp3_bytes[pos:]


def _format_vorbis_ts(ms: int) -> str:
    total_ms = max(0, int(ms))
    hrs = total_ms // 3600000
    mins = (total_ms % 3600000) // 60000
    secs = (total_ms % 60000) // 1000
    rem = total_ms % 1000
    return f"{hrs:02d}:{mins:02d}:{secs:02d}.{rem:03d}"


def build_flac_vorbis_comment_payload(metadata: Dict[str, Any], chapters: List[Dict[str, Any]]) -> bytes:
    """Constrói payload Vorbis Comment com tags editoriais e `CHAPTERnnn` para FLAC."""
    comments: List[str] = [f"TITLE={metadata.get('title') or 'Echosphere Studio'}"]
    if metadata.get("author"):
        comments.append(f"ARTIST={metadata['author']}")
    if metadata.get("director"):
        comments.append(f"CONDUCTOR={metadata['director']}")
    if metadata.get("series"):
        comments.append(f"ALBUM={metadata['series']}")
    if metadata.get("episode"):
        comments.append(f"TRACKNUMBER={metadata['episode']}")
    if metadata.get("year"):
        comments.append(f"DATE={metadata['year']}")
    if metadata.get("copyright"):
        comments.append(f"COPYRIGHT={metadata['copyright']}")
    if metadata.get("synopsis"):
        comments.append(f"DESCRIPTION={metadata['synopsis']}")
    for ch in chapters:
        idx = int(ch["index"])
        comments.append(f"CHAPTER{idx:03d}={_format_vorbis_ts(ch['start_ms'])}")
        comments.append(f"CHAPTER{idx:03d}NAME={ch['title']}")

    vendor = b"Echosphere Studio BWF/Chapter Packager"
    buf = bytearray(struct.pack("<I", len(vendor)) + vendor + struct.pack("<I", len(comments)))
    for c in comments:
        enc = c.encode("utf-8", "ignore")
        buf.extend(struct.pack("<I", len(enc)) + enc)
    return bytes(buf)


def inject_flac_vorbis_chapters(flac_bytes: bytes, vorbis_payload: bytes) -> bytes:
    """Insere/substitui o bloco VORBIS_COMMENT (tipo 4) no cabeçalho FLAC preservando frames."""
    if len(flac_bytes) < 8 or flac_bytes[:4] != b"fLaC":
        return flac_bytes
    blocks: List[Tuple[int, bytes]] = []
    pos = 4
    while pos + 4 <= len(flac_bytes):
        hdr = flac_bytes[pos]
        is_last = bool(hdr & 0x80)
        b_type = hdr & 0x7F
        b_len = int.from_bytes(flac_bytes[pos + 1 : pos + 4], "big")
        pos += 4
        if pos + b_len > len(flac_bytes):
            return flac_bytes
        if b_type != 4:
            blocks.append((b_type, flac_bytes[pos : pos + b_len]))
        pos += b_len
        if is_last:
            break
    audio_frames = flac_bytes[pos:]
    blocks.append((4, vorbis_payload))
    out = bytearray(b"fLaC")
    for idx, (b_type, body) in enumerate(blocks):
        last_flag = 0x80 if idx == len(blocks) - 1 else 0x00
        out.append(last_flag | (b_type & 0x7F))
        out.extend(len(body).to_bytes(3, "big"))
        out.extend(body)
    out.extend(audio_frames)
    return bytes(out)
