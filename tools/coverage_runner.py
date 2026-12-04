# Role: service
"""Executor paralelo de cobertura de produção para o instrumento de voo único."""

from __future__ import annotations

import concurrent.futures
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
from typing import Callable, List, Sequence, Tuple


def _cleanup_partial_cov_files(root_dir: Path) -> None:
    for p in root_dir.glob(".coverage*"):
        if p.name == ".coveragerc":
            continue
        try:
            p.unlink(missing_ok=True)
        except OSError as exc:
            print(f"[COV WARN] Falha ao remover {p.name}: {exc}", flush=True)


def _summarize_production_coverage(root_dir: Path) -> Tuple[float, int, int, List[Tuple[int, int, float, str]]]:
    import coverage

    cov = coverage.Coverage(config_file=str(root_dir / ".coveragerc"), data_file=str(root_dir / ".coverage"))
    cov.load()
    data = cov.get_data()
    by_root = {"backend/": [0, 0], "ui_wx/": [0, 0]}
    missing_files: List[Tuple[int, int, float, str]] = []
    tot_s = tot_m = 0
    for fpath in sorted(data.measured_files()):
        norm = fpath.replace("\\", "/")
        low = norm.lower()
        if "/tests/" in low:
            continue
        for prefix in ("backend/", "ui_wx/"):
            idx = low.find(prefix)
            if idx != -1:
                rel = norm[idx:]
                _, exe, _, missed, _ = cov.analysis2(fpath)
                s, m = len(exe), len(missed)
                tot_s += s
                tot_m += m
                by_root[prefix][0] += s
                by_root[prefix][1] += m
                if m > 0:
                    pct = 100.0 * (s - m) / s if s else 100.0
                    missing_files.append((m, s, pct, rel))
                break
    tot_pct = 100.0 * (tot_s - tot_m) / tot_s if tot_s else 100.0
    for prefix, (s, m) in by_root.items():
        pct = 100.0 * (s - m) / s if s else 100.0
        print(f"  [{prefix}] {s - m}/{s} ({pct:.2f}%) | faltando {m}", flush=True)
    missing_files.sort(reverse=True)
    return tot_pct, tot_s, tot_m, missing_files


def run_parallel_coverage(
    root_dir: Path,
    build_plan: Callable[[List[str]], Tuple[List[List[str]], List[List[str]]]],
    min_pct: float = 0.0,
) -> int:
    t0 = time.perf_counter()
    for db_p in (root_dir / "data" / "echosphere.db", root_dir / "logs" / "telemetry.db"):
        if db_p.exists():
            con = sqlite3.connect(str(db_p), timeout=5.0)
            con.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            con.close()
    _cleanup_partial_cov_files(root_dir)
    all_files = sorted(p.relative_to(root_dir).as_posix() for p in (root_dir / "backend" / "tests").glob("test_*.py"))
    parallel_shards, serial_groups = build_plan(all_files)
    total_stages = len(parallel_shards) + len(serial_groups)

    def _run_shard(worker_idx: int, files: Sequence[str]) -> Tuple[int, int, str]:
        env = os.environ.copy()
        env["ECHOSPHERE_TEST_WORKER"] = f"w{worker_idx}"
        env["PYTHONUNBUFFERED"] = "1"
        env["COVERAGE_FILE"] = str(root_dir / f".coverage.w{worker_idx}")
        log_path = Path(tempfile.gettempdir()) / f"echosphere_cov_{os.getpid()}_{worker_idx}.log"
        cmd = [
            sys.executable, "-u", "-m", "coverage", "run",
            f"--rcfile={root_dir / '.coveragerc'}",
            "-m", "pytest", *files, "-q", "--tb=short", "-W", "ignore::DeprecationWarning",
        ]
        with open(log_path, "w", encoding="utf-8", errors="replace") as out_fh:
            rc = subprocess.Popen(cmd, cwd=str(root_dir), env=env, stdout=out_fh, stderr=subprocess.STDOUT).wait()
        txt = log_path.read_text(encoding="utf-8", errors="replace").strip() if log_path.exists() else ""
        try:
            log_path.unlink(missing_ok=True)
        except OSError as exc:
            print(f"[COV WARN] Falha ao remover log {log_path}: {exc}", flush=True)
        return worker_idx, rc, txt

    print(f"[COV RUNNER] Executando {len(all_files)} arquivos ({len(parallel_shards)} shards + {len(serial_groups)} seriais)...", flush=True)
    failed = 0

    def _run_batch(label: str, items: List[Tuple[int, List[str]]], workers: int) -> None:
        nonlocal failed
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(workers, len(items)))) as pool:
            for fut in concurrent.futures.as_completed([pool.submit(_run_shard, idx, fs) for idx, fs in items]):
                w_idx, rc, out = fut.result()
                tail = out.splitlines()[-1] if out.splitlines() else ""
                print(f"  [{label} {w_idx}/{total_stages}] {'OK' if rc == 0 else f'FAIL (rc={rc})'} — {tail}", flush=True)
                if rc != 0:
                    failed = rc
                    print(out, flush=True)

    _run_batch("Shard", [(i + 1, s) for i, s in enumerate(parallel_shards)], 4)
    _run_batch("Serial", [(off, s) for off, s in enumerate(serial_groups, start=len(parallel_shards) + 1)], 1)

    comb_rc = subprocess.call(
        [sys.executable, "-m", "coverage", "combine", f"--rcfile={root_dir / '.coveragerc'}"],
        cwd=str(root_dir),
    )
    if comb_rc != 0:
        print(f"[COV ERROR] coverage combine falhou com rc={comb_rc}", flush=True)
        return comb_rc

    tot_pct, tot_s, tot_m, missing_files = _summarize_production_coverage(root_dir)
    print(f"[COV TOTAL PRODUÇÃO] {tot_s - tot_m}/{tot_s} ({tot_pct:.2f}%) | faltando {tot_m} | {time.perf_counter() - t0:.1f}s", flush=True)
    print("[COV TOP 15 LACUNAS]", flush=True)
    for m, s, pct, rel in missing_files[:15]:
        print(f"  miss={m:4d} ({pct:5.1f}% de {s:4d})  {rel}", flush=True)

    if failed != 0:
        return failed
    if min_pct > 0.0 and tot_pct < min_pct:
        print(f"[COV FAIL] Cobertura {tot_pct:.2f}% abaixo do mínimo exigido ({min_pct:.2f}%).", flush=True)
        return 1
    return 0
