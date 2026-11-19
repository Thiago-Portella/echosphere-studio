# Role: service
"""In-memory direct SFX inspection and built-in stem resolution without SQLite."""

from __future__ import annotations

import os
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import soundfile as sf

from backend.engine.audio_engine import DspAnalyzer
from backend.services.sfx_metadata_policy import (
    SEMANTIC_TAGS_MAP,
    SUPPORTED_AUDIO_EXTS,
    _infer_category_and_tags,
    _strip_accents,
    compute_sfx_id,
    rank_sfx_items,
)

__all__ = [
    "SEMANTIC_TAGS_MAP",
    "SUPPORTED_AUDIO_EXTS",
    "SfxLibrarianService",
    "_infer_category_and_tags",
    "_strip_accents",
]


class SfxLibrarianService:
    """Direct file inspection and lightweight built-in stem resolution without SQLite."""

    def __init__(self, base_dir: Optional[Path] = None, sample_rate: int = 44100, kv_repo: Any = None, dsp_analyzer: Optional[DspAnalyzer] = None, db_path: Optional[Path] = None) -> None:
        self.base_dir = self._resolve_base_dir(base_dir or db_path)
        self.sr, self.kv_repo = int(sample_rate or 44100), kv_repo
        self.dsp = dsp_analyzer or DspAnalyzer(sample_rate=self.sr)
        self._mem_items: Dict[str, Dict[str, Any]] = {}
        self._path_cache: Dict[str, Tuple[int, Dict[str, Any]]] = {}
        self._by_id: Dict[str, Dict[str, Any]] = {}
        self._scan_builtin_dirs()

    @staticmethod
    def _resolve_base_dir(base_dir: Optional[Path]) -> Path:
        if base_dir is None:
            return Path(__file__).resolve().parents[2]
        cand = Path(base_dir)
        return cand.parent.parent if cand.suffix.lower() == ".db" else cand

    def _builtin_dirs(self) -> List[Path]:
        return [self.base_dir / "assets" / "sfx_library", self.base_dir / "assets" / "elevenlabs_sfx_cache"]

    def _scan_builtin_dirs(self) -> None:
        discovered: List[Tuple[Path, Path]] = []
        for folder in self._builtin_dirs():
            if not folder.exists() or not folder.is_dir():
                continue
            for root, dirs, files in os.walk(folder):
                dirs.sort()
                for fname in sorted(files):
                    if os.path.splitext(fname)[1].lower() in SUPPORTED_AUDIO_EXTS:
                        discovered.append((Path(root) / fname, folder))
        stem_counts = Counter(fp.stem.lower() for fp, _ in discovered)
        for fpath, folder in discovered:
            self._register_metadata_only(
                fpath,
                root_folder=folder,
                force_disambiguate=(stem_counts[fpath.stem.lower()] > 1),
            )

    def _register_metadata_only(
        self,
        fpath: Path,
        root_folder: Optional[Path] = None,
        *,
        force_disambiguate: bool = False,
    ) -> Dict[str, Any]:
        resolved = str(fpath.resolve())
        try:
            stat = fpath.stat()
            mtime_ns: Optional[int] = int(getattr(stat, "st_mtime_ns", int(stat.st_mtime * 1e9)))
        except OSError:
            mtime_ns = None
        existing = self._mem_items.get(resolved)
        cached = self._path_cache.get(resolved)
        if existing is not None and existing.get("is_analyzed"):
            cached_mtime = cached[0] if cached else None
            if mtime_ns is not None and cached_mtime == mtime_ns:
                self._by_id[existing["id"]] = existing
                return existing
            if mtime_ns is not None and cached is not None and cached_mtime != mtime_ns:
                self._path_cache.pop(resolved, None)

        stem = fpath.stem
        sfx_id = compute_sfx_id(
            stem,
            resolved,
            self._mem_items,
            self._by_id,
            force_disambiguate=force_disambiguate,
        )
        category, tags = _infer_category_and_tags(stem, fpath.parent.name)
        item = {
            "id": sfx_id,
            "name": stem,
            "file_path": resolved,
            "category": category,
            "tags": tags,
            "description": f"{stem.replace('_', ' ').title()} — {category}",
            "duration_ms": 0,
            "sync_point_ms": 0,
            "peak_db": -6.0,
            "rms_db": -18.0,
            "is_analyzed": False,
            "root_folder": str(root_folder or fpath.parent),
        }
        self._mem_items[resolved] = item
        self._by_id[sfx_id] = item
        return item

    def inspect_audio_file(
        self,
        file_path: str | Path,
        category: Optional[str] = None,
        custom_name: Optional[str] = None,
        root_folder: Optional[Path] = None,
    ) -> Dict[str, Any]:
        """Validate an audio file on disk and inspect DSP metrics with RAM caching."""
        fpath = Path(file_path)
        fpath = (self.base_dir / fpath).resolve() if not fpath.is_absolute() else fpath.resolve()
        if not fpath.exists() or not fpath.is_file():
            raise FileNotFoundError(f"Arquivo de áudio não encontrado: {fpath}")
        ext = fpath.suffix.lower()
        if ext and ext not in SUPPORTED_AUDIO_EXTS:
            raise ValueError(f"Formato de áudio não suportado ({ext}): {fpath.name}")
        resolved = str(fpath)
        stat = fpath.stat()
        mtime_ns = int(getattr(stat, "st_mtime_ns", int(stat.st_mtime * 1e9)))
        cached = self._path_cache.get(resolved)
        if cached and cached[0] == mtime_ns:
            base_item = dict(cached[1])
            if not self._mem_items.get(resolved, {}).get("is_analyzed"):
                self._mem_items[resolved] = dict(base_item)
                self._by_id[base_item["id"]] = dict(base_item)
            item = dict(base_item)
            if custom_name:
                item["name"] = custom_name.strip()
            if category:
                item["category"] = category.strip()
            return item
        audio, file_sr = sf.read(resolved, dtype="float32", always_2d=True)
        sync_ms, peak_db, rms_db = self.dsp.detect_sync_point_ms(audio.mean(axis=1), int(file_sr))
        dur_ms = int(round((len(audio) / float(file_sr or self.sr)) * 1000.0))
        stem = (custom_name or fpath.stem).strip() or fpath.stem
        inferred_cat, tags = _infer_category_and_tags(fpath.stem, fpath.parent.name)
        sfx_id = compute_sfx_id(fpath.stem, resolved, self._mem_items, self._by_id)
        item = {
            "id": sfx_id,
            "name": stem,
            "file_path": resolved,
            "category": (category or inferred_cat).strip() or inferred_cat,
            "tags": tags,
            "description": f"{stem.replace('_', ' ').title()} ({dur_ms}ms)",
            "duration_ms": dur_ms,
            "sync_point_ms": int(sync_ms),
            "peak_db": float(round(peak_db, 2)),
            "rms_db": float(round(rms_db, 2)),
            "is_analyzed": True,
            "root_folder": str(root_folder or fpath.parent),
        }
        self._path_cache[resolved] = (mtime_ns, dict(item))
        self._mem_items[resolved] = dict(item)
        self._by_id[sfx_id] = dict(item)
        return item

    def index_single_file(self, file_path: Path, root_folder: Optional[Path] = None) -> Dict[str, Any]:
        """Inspect and register a generated or imported SFX file in memory."""
        return self.inspect_audio_file(file_path, root_folder=root_folder)

    def ensure_analyzed(self, item: Dict[str, Any]) -> Dict[str, Any]:
        """Inspect DSP metrics on demand when an in-memory item lacks full analysis."""
        if item and item.get("file_path") and not item.get("is_analyzed"):
            return self.inspect_audio_file(item["file_path"], category=item.get("category"), custom_name=item.get("name"))
        return dict(item or {})

    def get_by_id(self, sfx_id: str, analyze_if_needed: bool = True) -> Optional[Dict[str, Any]]:
        """Resolve an item by ID or direct file path, running DSP analysis if requested."""
        if not sfx_id:
            return None
        candidate = self._by_id.get(sfx_id)
        if candidate is None:
            as_path = Path(sfx_id)
            if as_path.exists() and as_path.is_file():
                return self.inspect_audio_file(as_path)
            stem_guess = sfx_id[4:] if sfx_id.startswith("sfx-") else sfx_id
            for folder in self._builtin_dirs():
                for ext in (".wav", ".flac", ".ogg", ".mp3"):
                    probe = folder / f"{stem_guess}{ext}"
                    if probe.exists():
                        candidate = self._register_metadata_only(probe, root_folder=folder)
                        break
                if candidate is not None:
                    break
        if candidate is None:
            return None
        if analyze_if_needed and not candidate.get("is_analyzed"):
            try:
                return self.inspect_audio_file(candidate["file_path"])
            except Exception:
                return dict(candidate)
        return dict(candidate)

    def resolve_sfx_reference(self, query_or_path: str) -> Optional[Dict[str, Any]]:
        """Resolve either a direct audio path on disk or a built-in/cached SFX query."""
        raw = (query_or_path or "").strip().strip('"').strip("'")
        if not raw:
            return None
        path_probe = Path(raw)
        if not path_probe.is_absolute():
            rel_probe = self.base_dir / raw
            if rel_probe.exists() and rel_probe.is_file():
                return self.inspect_audio_file(rel_probe)
        if path_probe.exists() and path_probe.is_file():
            return self.inspect_audio_file(path_probe)
        matches = self.search(raw, limit=1)
        if matches:
            return self.get_by_id(matches[0]["id"], analyze_if_needed=True) or matches[0]
        return None

    def search(self, query: str = "", limit: int = 50) -> List[Dict[str, Any]]:
        """Search built-in stems and runtime-inspected files in memory cleanly."""
        self._scan_builtin_dirs()
        return rank_sfx_items(list(self._mem_items.values()), query=query, limit=limit)

    def list_builtin_stems(self, limit: int = 100) -> List[Dict[str, Any]]:
        """Return all local built-in demo and AI SFX stems resolved in memory."""
        return self.search("", limit=limit)
