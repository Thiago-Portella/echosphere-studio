# Role: service
"""In-memory direct SFX inspection and built-in stem resolution without SQLite."""

from __future__ import annotations

import os
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import soundfile as sf

from backend.engine.audio_engine import DspAnalyzer

SEMANTIC_TAGS_MAP: Dict[str, List[str]] = {
    "door": ["porta", "rangido", "madeira", "terror", "suspense", "abertura"],
    "creak": ["rangido", "velho", "madeira", "tensao", "step"],
    "heavy": ["pesado", "grande", "forte", "grave", "impacto"],
    "footstep": ["passo", "passos", "andar", "caminhada", "piso", "pe"],
    "rain": ["chuva", "agua", "tempestade", "pingo", "clima", "ambiente"],
    "thunder": ["trovao", "raio", "relampago", "tempestade", "estrondo"],
    "drone": ["atmosfera", "clima", "tensao", "zumbido", "fundo", "suspense"],
    "ambience": ["ambiente", "fundo", "atmosfera", "cena", "som ambiente"],
    "music": ["musica", "trilha", "melodia", "piano", "tema", "harmonia"],
    "piano": ["piano", "tecla", "melodia", "triste", "drama", "musica"],
    "scream": ["grito", "berro", "susto", "panico", "horror", "terror"],
    "knife": ["faca", "lamina", "espada", "corte", "metal"],
    "gun": ["tiro", "arma", "disparo", "pistola", "acao"],
    "wind": ["vento", "ventania", "uivo", "brisa", "ar"],
    "fire": ["fogo", "fogueira", "chama", "incendio", "lareira"],
    "clock": ["relogio", "tique-taque", "tempo", "alarme"],
    "glass": ["vidro", "quebra", "estilhaco", "copo", "janela"],
    "car": ["carro", "motor", "veiculo", "buzina", "freio"],
    "heart": ["coracao", "batimento", "pulso", "medo"],
}

SUPPORTED_AUDIO_EXTS = {".wav", ".mp3", ".ogg", ".flac", ".aiff", ".aif", ".m4a"}


def _strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch)).lower()


def _infer_category_and_tags(stem: str, parent_hint: str = "") -> Tuple[str, str]:
    tokens = _strip_accents(stem.replace("_", " ").replace("-", " ")).split()
    if parent_hint:
        tokens.extend(_strip_accents(parent_hint).split())
    tags = set(tokens)
    for en_key, pt_syns in SEMANTIC_TAGS_MAP.items():
        if en_key in tokens or any(pt in tokens for pt in pt_syns):
            tags.add(en_key)
            tags.update(pt_syns)
    lower = _strip_accents(stem + " " + parent_hint)
    if any(w in lower for w in ("ambience", "ambiente", "rain", "wind", "drone", "city", "forest")):
        category = "Ambiente"
    elif any(w in lower for w in ("music", "musica", "piano", "score", "theme", "trilha")):
        category = "Música"
    else:
        category = "Efeitos"
    return category, " ".join(sorted(tags))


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
        for folder in self._builtin_dirs():
            if not folder.exists() or not folder.is_dir():
                continue
            for root, _dirs, files in os.walk(folder):
                for fname in files:
                    if os.path.splitext(fname)[1].lower() in SUPPORTED_AUDIO_EXTS:
                        self._register_metadata_only(Path(root) / fname, root_folder=folder)

    def _register_metadata_only(self, fpath: Path, root_folder: Optional[Path] = None) -> Dict[str, Any]:
        resolved = str(fpath.resolve())
        stem = fpath.stem
        sfx_id = f"sfx-{stem.lower()}"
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
            item = dict(cached[1])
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
        sfx_id = f"sfx-{fpath.stem.lower()}"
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
        items = list(self._mem_items.values())
        q_norm = _strip_accents((query or "").strip())
        if not q_norm:
            items.sort(key=lambda item: item["name"].lower())
            return [dict(it) for it in items[:limit]]
        tokens = [t.rstrip("*") for t in q_norm.replace('"', "").replace("'", "").split() if t.strip("*")]
        if not tokens:
            return []
        scored: List[Tuple[int, Dict[str, Any]]] = []
        for item in items:
            hay_name = _strip_accents(item["name"])
            hay_all = _strip_accents(f"{item['name']} {item['category']} {item['tags']}")
            if all(tok in hay_all for tok in tokens):
                score = 2 if all(tok in hay_name for tok in tokens) else 1
                scored.append((score, item))
        scored.sort(key=lambda pair: (-pair[0], pair[1]["name"].lower()))
        return [dict(pair[1]) for pair in scored[:limit]]

    def list_builtin_stems(self, limit: int = 100) -> List[Dict[str, Any]]:
        """Return all local built-in demo and AI SFX stems resolved in memory."""
        return self.search("", limit=limit)
