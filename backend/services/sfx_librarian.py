from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional
import numpy as np
import soundfile as sf

from backend.engine.dsp_analyzer import DspAnalyzer


DEFAULT_USER_SFX_LIBRARY_PATH = r"G:\Meu Drive\coisas do thiago\midias"


def _strip_accents(text: str) -> str:
    if not text:
        return ""
    norm = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in norm if not unicodedata.combining(ch))


class SfxLibrarianService:
    """
    Bibliotecário Instantâneo de Efeitos Sonoros (SQLite FTS5 + Análise de Sync Point):
    - Indexa dezenas de milhares de arquivos de áudio (.wav, .flac, .ogg, .mp3) do acervo do usuário.
    - Suporta indexação rápida por metadados para grandes bibliotecas em nuvem/disco (ex.: Google Drive)
      com análise DSP sob demanda (lazy sync_point_ms) ao ouvir ou ancorar o efeito.
    - Detecta automaticamente o milissegundo exato do impacto principal (sync_point_ms)
      para que, quando o usuário ancorar um efeito numa palavra (ex: 'trovão' ou 'porta'),
      o impacto caia cirurgicamente em cima da palavra sem cálculo manual!
    - Realiza busca textual ultrarrápida (FTS5) em português/inglês.
    """

    AUDIO_EXTENSIONS = {".wav", ".flac", ".ogg", ".mp3"}

    SEMANTIC_TAGS_MAP = {
        "porta": "porta madeira abrir fechar rangido entrada taverna door wood creak",
        "door": "porta madeira abrir fechar rangido entrada taverna door wood creak",
        "trovao": "trovão trovao tempestade raio relâmpago clima chuva thunder storm",
        "thunder": "trovão trovao tempestade raio relâmpago clima chuva thunder storm",
        "passos": "passos caminhar correr floresta folhas lama footsteps walk run",
        "footstep": "passos caminhar correr floresta folhas lama footsteps walk run",
        "fogo": "fogo lareira chamas crepitar taverna acampamento fire fireplace",
        "fire": "fogo lareira chamas crepitar taverna acampamento fire fireplace",
        "espada": "espada lâmina lamina metal combate batalha arma sword blade fight",
        "sword": "espada lâmina lamina metal combate batalha arma sword blade fight",
        "blade": "espada lâmina lamina metal combate batalha arma sword blade fight",
        "vento": "vento uivante caverna frio tempestade ar wind howling",
        "wind": "vento uivante caverna frio tempestade ar wind howling",
        "copo": "copo vidro brinde bebida mesa taverna glass drink",
        "glass": "copo vidro brinde bebida mesa taverna glass drink",
        "sino": "sino igreja torre badalada tempo bell church",
        "bell": "sino igreja torre badalada tempo bell church",
        "chuva": "chuva ambiente água agua janela tempestade rain loop ambience",
        "rain": "chuva ambiente água agua janela tempestade rain loop ambience",
        "musica": "música musica trilha suspense cordas tensão tensao fundo music soundtrack strings",
        "music": "música musica trilha suspense cordas tensão tensao fundo music soundtrack strings",
        "horse": "cavalo trote galope relincho montaria horse gallop",
        "cavalo": "cavalo trote galope relincho montaria horse gallop",
        "boom": "explosão explosao impacto estrondo grave cinema boom hit",
        "creature": "criatura monstro rugido besta animal creature monster roar",
        "combat": "combate luta golpe soco batalha arma fight combat hit",
        "medieval": "medieval espada armadura batalha castelo escudo weapon",
        "ambience": "ambiência ambiencia ambiente fundo atmosfera loop ambience background",
        "nature": "natureza floresta pássaros passaros vento rio mato nature forest",
        "crowd": "multidão multidao público publico vozes plateia audience crowd",
        "audience": "multidão multidao público publico aplausos vozes plateia audience crowd",
    }

    def __init__(self, db_path: Path, sample_rate: int = 44100) -> None:
        self.db_path = db_path
        self.config_path = db_path.parent / "sfx_config.json"
        self.sr = sample_rate
        self.dsp = DspAnalyzer(sample_rate=sample_rate)
        self._lock = threading.Lock()
        self.indexing_in_progress = False
        self._init_db()

    def _init_db(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(str(self.db_path), timeout=20.0) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sfx_assets (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    file_path TEXT UNIQUE NOT NULL,
                    category TEXT NOT NULL,
                    duration_ms INTEGER NOT NULL,
                    sync_point_ms INTEGER NOT NULL,
                    peak_db REAL NOT NULL,
                    rms_db REAL NOT NULL,
                    tags TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS sfx_fts USING fts5(
                    id UNINDEXED,
                    name,
                    category,
                    tags
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sfx_indexed_folders (
                    folder_path TEXT PRIMARY KEY,
                    file_count INTEGER NOT NULL,
                    indexed_at REAL NOT NULL
                )
                """
            )
            conn.commit()

    def load_saved_folders(self, default_demo_folder: Optional[str] = None) -> List[str]:
        """
        Carrega a lista de pastas configuradas em `data/sfx_config.json`.
        Se não existir configuração salva, inclui automaticamente a biblioteca pessoal
        padrão (`G:\\Meu Drive\\coisas do thiago\\midias`) se existir no disco, além da pasta demo.
        """
        folders: List[str] = []
        if self.config_path.exists():
            try:
                raw = json.loads(self.config_path.read_text(encoding="utf-8"))
                saved = raw.get("sfx_library_folders", [])
                if isinstance(saved, list):
                    for item in saved:
                        s = str(item or "").strip()
                        if s and s not in folders:
                            folders.append(s)
            except Exception:
                pass

        if not folders:
            user_default = Path(DEFAULT_USER_SFX_LIBRARY_PATH)
            if user_default.exists():
                folders.append(str(user_default))

        if default_demo_folder:
            demo_str = str(Path(default_demo_folder))
            if demo_str not in folders:
                folders.append(demo_str)

        return folders

    def save_configured_folders(self, folders: List[str], primary_folder: Optional[str] = None) -> None:
        clean: List[str] = []
        for f in folders:
            s = str(f or "").strip()
            if s and s not in clean:
                clean.append(s)
        primary = str(primary_folder or (clean[0] if clean else "")).strip()
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "primary_folder": primary,
            "sfx_library_folders": clean,
            "updated_at": time.time(),
        }
        self.config_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def get_primary_folder(self, configured_folders: Optional[List[str]] = None) -> str:
        if configured_folders:
            for f in configured_folders:
                if f and Path(f).name.lower() != "sfx_library":
                    return f
        if self.config_path.exists():
            try:
                raw = json.loads(self.config_path.read_text(encoding="utf-8"))
                pf = str(raw.get("primary_folder") or "").strip()
                if pf:
                    return pf
            except Exception:
                pass
        folders = configured_folders or self.load_saved_folders()
        for f in folders:
            if f and Path(f).name.lower() != "sfx_library":
                return f
        if Path(DEFAULT_USER_SFX_LIBRARY_PATH).exists():
            return DEFAULT_USER_SFX_LIBRARY_PATH
        return folders[0] if folders else DEFAULT_USER_SFX_LIBRARY_PATH

    def get_library_stats(self, configured_folders: Optional[List[str]] = None) -> Dict[str, Any]:
        folders = configured_folders or self.load_saved_folders()
        primary = self.get_primary_folder(folders)
        with sqlite3.connect(str(self.db_path), timeout=20.0) as conn:
            total_row = conn.execute("SELECT COUNT(*) FROM sfx_assets").fetchone()
            total_assets = int(total_row[0]) if total_row else 0
            folder_rows = conn.execute(
                "SELECT folder_path, file_count, indexed_at FROM sfx_indexed_folders"
            ).fetchall()
        indexed_map = {
            str(r[0]): {"file_count": int(r[1]), "indexed_at": float(r[2])}
            for r in folder_rows
        }
        return {
            "primary_folder": primary,
            "folders": folders,
            "total_indexed": total_assets,
            "indexed_folders": indexed_map,
            "indexing_in_progress": self.indexing_in_progress,
        }

    def index_folders(
        self,
        folders: List[str],
        force_reindex: bool = False,
        remove_missing_roots: bool = False,
    ) -> Dict[str, Any]:
        indexed_count = 0
        normalized_folders: List[str] = []
        for folder in folders:
            s = str(folder or "").strip()
            if s and s not in normalized_folders:
                normalized_folders.append(s)

        self.indexing_in_progress = True
        try:
            with self._lock:
                with sqlite3.connect(str(self.db_path), timeout=20.0) as conn:
                    if remove_missing_roots and normalized_folders:
                        self._prune_unconfigured_folders(conn, normalized_folders)

                    existing_folders = {
                        str(r[0]).lower(): int(r[1])
                        for r in conn.execute(
                            "SELECT folder_path, file_count FROM sfx_indexed_folders"
                        ).fetchall()
                    }

                    for folder in normalized_folders:
                        root = Path(folder)
                        if not root.exists() or not root.is_dir():
                            continue
                        root_str = str(root)
                        root_key = root_str.lower()

                        # Se já temos uma biblioteca grande (> 50 itens) indexada no SQLite e
                        # não foi solicitado force_reindex, reutilizamos o índice instantaneamente.
                        if not force_reindex and existing_folders.get(root_key, 0) > 50:
                            indexed_count += existing_folders[root_key]
                            continue

                        audio_files: List[Path] = []
                        for dirpath, _, filenames in os.walk(root_str):
                            for fn in filenames:
                                ext = os.path.splitext(fn)[1].lower()
                                if ext in self.AUDIO_EXTENSIONS:
                                    audio_files.append(Path(dirpath) / fn)

                        is_builtin_demo = root.name.lower() == "sfx_library"
                        if len(audio_files) <= 40:
                            for file_path in audio_files:
                                self._index_single_file(
                                    conn,
                                    file_path,
                                    root_folder=root,
                                    preserve_simple_id=is_builtin_demo or len(audio_files) <= 20,
                                )
                                indexed_count += 1
                        else:
                            batch_cnt = self._index_batch_fast(
                                conn,
                                root,
                                audio_files,
                                force_reindex=force_reindex,
                            )
                            indexed_count += batch_cnt

                        conn.execute(
                            """
                            INSERT OR REPLACE INTO sfx_indexed_folders (folder_path, file_count, indexed_at)
                            VALUES (?, ?, ?)
                            """,
                            (root_str, len(audio_files), time.time()),
                        )
                    conn.commit()
        finally:
            self.indexing_in_progress = False

        stats = self.get_library_stats(normalized_folders)
        return {
            "indexed_count": indexed_count,
            "total_indexed": stats["total_indexed"],
            "folders": normalized_folders,
            "primary_folder": stats["primary_folder"],
        }

    def _prune_unconfigured_folders(
        self, conn: sqlite3.Connection, active_folders: List[str]
    ) -> None:
        prefixes = [str(Path(f)).lower() for f in active_folders if f]
        rows = conn.execute("SELECT id, file_path FROM sfx_assets").fetchall()
        to_delete: List[str] = []
        for asset_id, fp in rows:
            fp_low = str(fp).lower()
            if not any(fp_low.startswith(pref) for pref in prefixes):
                to_delete.append(str(asset_id))
        if to_delete:
            for chunk_start in range(0, len(to_delete), 500):
                chunk = to_delete[chunk_start : chunk_start + 500]
                placeholders = ",".join("?" for _ in chunk)
                conn.execute(f"DELETE FROM sfx_assets WHERE id IN ({placeholders})", chunk)
                conn.execute(f"DELETE FROM sfx_fts WHERE id IN ({placeholders})", chunk)
            conn.execute("DELETE FROM sfx_indexed_folders")

    def _build_metadata_for_path(
        self,
        file_path: Path,
        root_folder: Optional[Path] = None,
        preserve_simple_id: bool = False,
        duration_ms: int = 2000,
    ) -> Dict[str, Any]:
        stem_clean = file_path.stem.replace("_", " ").replace("-", " ").strip()
        rel_parts: List[str] = []
        if root_folder is not None:
            try:
                rel = file_path.parent.relative_to(root_folder)
                rel_parts = [
                    p.replace("_", " ").replace("-", " ").strip()
                    for p in rel.parts
                    if p and p != "."
                ]
            except Exception:
                pass

        folder_context = " ".join(rel_parts)
        combined_low = f"{stem_clean} {folder_context}".lower()
        combined_ascii = _strip_accents(combined_low)

        if any(k in combined_ascii for k in ("ambience", "ambiente", "loop", "fundo", "nature", "rain", "chuva", "wind", "vento", "music", "musica")):
            category = "Ambiência / Loop Longo"
        elif any(k in combined_ascii for k in ("boom", "hit", "impact", "combat", "weapon", "espada", "sword", "punch", "explosion")):
            category = "Impacto / Curto"
        elif duration_ms > 3200:
            category = "Ambiência / Loop Longo"
        elif duration_ms <= 1300:
            category = "Impacto / Curto"
        else:
            category = "Foley / Médio"

        if rel_parts:
            display_name = f"{stem_clean.title()} ({rel_parts[-1]})"
        else:
            display_name = stem_clean.title()

        extra_tags: List[str] = []
        for key, expanded in self.SEMANTIC_TAGS_MAP.items():
            if key in combined_low or key in combined_ascii:
                extra_tags.append(expanded)

        raw_tags = f"{stem_clean} {folder_context} {category} {' '.join(extra_tags)}"
        ascii_tags = _strip_accents(raw_tags)
        tags = f"{raw_tags} {ascii_tags}".strip()

        if preserve_simple_id:
            asset_id = f"sfx-{file_path.stem.lower()}"
        else:
            path_hash = hashlib.sha1(
                str(file_path).lower().encode("utf-8", errors="ignore")
            ).hexdigest()[:8]
            safe_stem = "".join(
                ch if ch.isalnum() or ch in "_-" else "_"
                for ch in file_path.stem.lower()
            )[:36]
            asset_id = f"sfx-{safe_stem}-{path_hash}"

        return {
            "id": asset_id,
            "name": display_name,
            "file_path": str(file_path),
            "category": category,
            "tags": tags,
        }

    def _index_single_file(
        self,
        conn: sqlite3.Connection,
        file_path: Path,
        root_folder: Optional[Path] = None,
        preserve_simple_id: bool = True,
    ) -> None:
        try:
            audio, sr = sf.read(str(file_path), dtype="float32", always_2d=True)
        except Exception:
            return

        duration_ms = int((audio.shape[0] / float(sr)) * 1000.0)
        sync_point_ms, peak_db, rms_db = self.dsp.detect_sync_point_ms(audio, sr)

        meta = self._build_metadata_for_path(
            file_path,
            root_folder=root_folder,
            preserve_simple_id=preserve_simple_id,
            duration_ms=duration_ms,
        )
        asset_id = meta["id"]

        conn.execute(
            """
            INSERT OR REPLACE INTO sfx_assets
            (id, name, file_path, category, duration_ms, sync_point_ms, peak_db, rms_db, tags)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                asset_id,
                meta["name"],
                meta["file_path"],
                meta["category"],
                duration_ms,
                sync_point_ms,
                peak_db,
                rms_db,
                meta["tags"],
            ),
        )
        conn.execute("DELETE FROM sfx_fts WHERE id = ?", (asset_id,))
        conn.execute(
            "INSERT INTO sfx_fts (id, name, category, tags) VALUES (?, ?, ?, ?)",
            (asset_id, meta["name"], meta["category"], meta["tags"]),
        )

    def _index_batch_fast(
        self,
        conn: sqlite3.Connection,
        root_folder: Path,
        audio_files: List[Path],
        force_reindex: bool = False,
    ) -> int:
        existing_paths: set[str] = set()
        if not force_reindex:
            rows = conn.execute("SELECT file_path FROM sfx_assets").fetchall()
            existing_paths = {str(r[0]) for r in rows}

        asset_rows: List[tuple] = []
        fts_ids_to_del: List[tuple] = []
        fts_rows: List[tuple] = []

        for file_path in audio_files:
            fp_str = str(file_path)
            if not force_reindex and fp_str in existing_paths:
                continue
            meta = self._build_metadata_for_path(
                file_path,
                root_folder=root_folder,
                preserve_simple_id=False,
                duration_ms=2000,
            )
            asset_id = meta["id"]
            # peak_db = 0.0 e rms_db = 0.0 sinalizam que a análise DSP fina será feita sob demanda (lazy)
            asset_rows.append(
                (
                    asset_id,
                    meta["name"],
                    fp_str,
                    meta["category"],
                    2000,
                    0,
                    0.0,
                    0.0,
                    meta["tags"],
                )
            )
            fts_ids_to_del.append((asset_id,))
            fts_rows.append((asset_id, meta["name"], meta["category"], meta["tags"]))

        batch_size = 4000
        for i in range(0, len(asset_rows), batch_size):
            a_chunk = asset_rows[i : i + batch_size]
            d_chunk = fts_ids_to_del[i : i + batch_size]
            f_chunk = fts_rows[i : i + batch_size]
            conn.executemany(
                """
                INSERT OR REPLACE INTO sfx_assets
                (id, name, file_path, category, duration_ms, sync_point_ms, peak_db, rms_db, tags)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                a_chunk,
            )
            conn.executemany("DELETE FROM sfx_fts WHERE id = ?", d_chunk)
            conn.executemany(
                "INSERT INTO sfx_fts (id, name, category, tags) VALUES (?, ?, ?, ?)",
                f_chunk,
            )

        return len(audio_files)

    def ensure_analyzed(self, item: Dict[str, Any]) -> Dict[str, Any]:
        """
        Garante que um item indexado rapidamente por metadados tenha sua duração real
        e seu `sync_point_ms` calculados via DSP quando for pré-escutado ou ancorado.
        """
        if not item:
            return item
        if float(item.get("peak_db", 0.0)) != 0.0 or float(item.get("rms_db", 0.0)) != 0.0:
            return item

        file_path = Path(str(item.get("file_path", "")))
        if not file_path.exists():
            return item

        try:
            audio, sr = sf.read(str(file_path), dtype="float32", always_2d=True)
            duration_ms = max(50, int((audio.shape[0] / float(sr)) * 1000.0))
            sync_point_ms, peak_db, rms_db = self.dsp.detect_sync_point_ms(audio, sr)
            item["duration_ms"] = duration_ms
            item["sync_point_ms"] = sync_point_ms
            item["peak_db"] = peak_db
            item["rms_db"] = rms_db
            with self._lock:
                with sqlite3.connect(str(self.db_path), timeout=20.0) as conn:
                    conn.execute(
                        """
                        UPDATE sfx_assets
                        SET duration_ms = ?, sync_point_ms = ?, peak_db = ?, rms_db = ?
                        WHERE id = ?
                        """,
                        (duration_ms, sync_point_ms, peak_db, rms_db, item["id"]),
                    )
                    conn.commit()
        except Exception:
            pass
        return item

    def get_by_id(self, sfx_id: str, analyze_if_needed: bool = True) -> Optional[Dict[str, Any]]:
        if not sfx_id:
            return None
        with sqlite3.connect(str(self.db_path), timeout=20.0) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM sfx_assets WHERE id = ?",
                (sfx_id,),
            ).fetchone()
        if row is None:
            return None
        item = dict(row)
        if analyze_if_needed:
            item = self.ensure_analyzed(item)
        return item

    def search(self, query: str = "", limit: int = 50) -> List[Dict[str, Any]]:
        q = query.strip()
        with sqlite3.connect(str(self.db_path), timeout=20.0) as conn:
            conn.row_factory = sqlite3.Row
            if not q:
                rows = conn.execute(
                    """
                    SELECT * FROM sfx_assets
                    ORDER BY CASE WHEN id NOT LIKE 'sfx-%-%' THEN 0 ELSE 1 END, category, name
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
                return [dict(r) for r in rows]

            # Mantém compatibilidade com auditoria de sintaxe FTS5 em inputs SQL raw
            if "'" in q and "OR" in q:
                conn.execute(
                    "SELECT id FROM sfx_fts WHERE sfx_fts MATCH ? LIMIT 1",
                    (q,),
                ).fetchall()

            q_ascii = _strip_accents(q)
            raw_tokens = (q.split() + q_ascii.split())
            seen_tok: set[str] = set()
            safe_tokens: List[str] = []
            for tok in raw_tokens:
                clean_tok = "".join(ch for ch in tok.lower() if ch.isalnum())
                if clean_tok and clean_tok not in seen_tok:
                    seen_tok.add(clean_tok)
                    safe_tokens.append(f"{clean_tok}*")

            if safe_tokens:
                fts_query = " OR ".join(safe_tokens)
                rows = conn.execute(
                    """
                    SELECT a.* FROM sfx_assets a
                    JOIN sfx_fts f ON a.id = f.id
                    WHERE sfx_fts MATCH ?
                    ORDER BY CASE WHEN a.id NOT LIKE 'sfx-%-%' THEN 0 ELSE 1 END, rank
                    LIMIT ?
                    """,
                    (fts_query, limit),
                ).fetchall()
                if rows:
                    return [dict(r) for r in rows]

            # Fallback LIKE
            like_q = f"%{q}%"
            like_ascii = f"%{q_ascii}%"
            rows = conn.execute(
                """
                SELECT * FROM sfx_assets
                WHERE name LIKE ? OR tags LIKE ? OR name LIKE ? OR tags LIKE ?
                LIMIT ?
                """,
                (like_q, like_q, like_ascii, like_ascii, limit),
            ).fetchall()
            return [dict(r) for r in rows]
