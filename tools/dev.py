# Role: controller
"""Instrumento de Voo Único (`tools/dev.py`): executa `doctor`, `build --if-stale` e `check`."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3, subprocess, sys
from typing import List, Tuple

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import tools.governance_rules as gov  # noqa: E402 -- sys.path ajustado para raiz do repo antes do import

LEGACY_RATCHET_CEILING = gov.LEGACY_RATCHET_CEILING
NEW_MODULES_STRICT_250 = tuple(p.relative_to(ROOT_DIR).as_posix() for p in gov.iter_production_py_files(ROOT_DIR) if p.relative_to(ROOT_DIR).as_posix() not in gov.LEGACY_RATCHET_CEILING)

REQUIRED_SPECS = (
    "specs/0001-sqlite-persistence-proposal.md", "specs/0001-sqlite-persistence-behaviour.md", "specs/0001-sqlite-persistence-tech.md",
    "specs/0001-wave1-audio-dsp-scalability.md", "specs/0002-wave2-forced-alignment-and-media-consolidation.md", "specs/0003-wave3-dpapi-and-modular-slicing.md",
    "specs/0004-mcp-telemetry-proposal.md", "specs/0004-mcp-telemetry-behaviour.md", "specs/0004-mcp-telemetry-tech.md",
    "specs/0005-sqlite-persistence-and-mcp-unification-proposal.md", "specs/0005-sqlite-persistence-and-mcp-unification-behaviour.md", "specs/0005-sqlite-persistence-and-mcp-unification-tech.md",
    "specs/0007-direct-sfx-workflow-and-dual-sqlite-proposal.md", "specs/0007-direct-sfx-workflow-and-dual-sqlite-behaviour.md", "specs/0007-direct-sfx-workflow-and-dual-sqlite-tech.md",
    "specs/0010-stackable-acoustic-painting-vst-proposal.md", "specs/0010-stackable-acoustic-painting-vst-behaviour.md", "specs/0010-stackable-acoustic-painting-vst-tech.md",
    "specs/0011-studio-automation-hygiene-and-broadcast-export-proposal.md", "specs/0011-studio-automation-hygiene-and-broadcast-export-behaviour.md", "specs/0011-studio-automation-hygiene-and-broadcast-export-tech.md",
    "specs/0012-plugin-centric-acoustic-painting-proposal.md", "specs/0012-plugin-centric-acoustic-painting-behaviour.md", "specs/0012-plugin-centric-acoustic-painting-tech.md",
    "specs/0013-professional-studio-workstation-proposal.md", "specs/0013-professional-studio-workstation-behaviour.md", "specs/0013-professional-studio-workstation-tech.md",
    "specs/0014-studio-hardening-and-integrity-proposal.md", "specs/0014-studio-hardening-and-integrity-behaviour.md", "specs/0014-studio-hardening-and-integrity-tech.md",
    "specs/0015-daw-low-latency-streaming-proposal.md", "specs/0015-daw-low-latency-streaming-behaviour.md", "specs/0015-daw-low-latency-streaming-tech.md",
    "specs/0016-closed-loop-governance-hardening-proposal.md", "specs/0016-closed-loop-governance-hardening-behaviour.md", "specs/0016-closed-loop-governance-hardening-tech.md",
    "docs/ARCHITECTURE.md",
)


def check_doctor(fix: bool = False) -> List[str]:
    errors = [f"Diretório obrigatório ausente: {d}" for d in ("backend", "ui_wx", "specs", "docs") if not (ROOT_DIR / d).exists()]
    errors += [f"Documento de especificação/arquitetura ausente: {s}" for s in REQUIRED_SPECS if not (ROOT_DIR / s).exists()]
    for folder in ("data", "logs"):
        for sc in sorted((ROOT_DIR / folder).glob("*.db-*")):
            if sc.name.endswith("-wal") and sc.stat().st_size > 0:
                if fix:
                    db_base = sc.with_name(sc.name[:-4])
                    if db_base.exists():
                        with closing(sqlite3.connect(str(db_base), timeout=5.0)) as rw: rw.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                if sc.exists() and sc.stat().st_size > 0:
                    errors.append(f"WAL não checkpointado ({sc.stat().st_size}B): {sc.relative_to(ROOT_DIR).as_posix()}")
            elif sc.name.endswith(("-wal", "-shm")):
                tmp = sc.with_name(sc.name + ".lockchk")
                try:
                    sc.rename(tmp)
                    tmp.unlink() if fix else tmp.rename(sc)
                    if not fix: errors.append(f"Sidecar SQLite órfão: {sc.relative_to(ROOT_DIR).as_posix()}")
                except PermissionError:
                    print(f"[DOCTOR WARN] Sidecar WAL=0B retido por processo externo ativo: {sc.relative_to(ROOT_DIR).as_posix()}")
    if (ROOT_DIR / "data" / "sfx_catalog.db").exists():
        errors.append("Banco legado aposentado pela Spec 0007 ainda existe: data/sfx_catalog.db")
    for rel_db in ("data/echosphere.db", "logs/telemetry.db"):
        db_path = ROOT_DIR / rel_db
        if db_path.exists():
            # Modo immutable em fix=False impede mutar, criar ou remover sidecars durante a inspeção.
            conn_arg = str(db_path) if fix else f"{db_path.resolve().as_uri()}?mode=ro&immutable=1"
            with closing(sqlite3.connect(conn_arg, uri=not fix, timeout=5.0)) as conn:
                if conn.execute("PRAGMA integrity_check;").fetchall() != [("ok",)]: errors.append(f"Integridade SQLite falhou: {rel_db}")
                fks = conn.execute("PRAGMA foreign_key_check;").fetchall()
                if fks: errors.append(f"Violações de FK ({len(fks)}) em {rel_db}")
    audio_dir = ROOT_DIR / "assets" / "audio"
    if audio_dir.exists():
        for p in sorted(audio_dir.iterdir()):
            if p.name.startswith("test_stress_") or p.suffix.lower() == ".json":
                p.unlink() if fix else errors.append(f"Artefato residual em assets/audio: {p.name}")
    return errors


def check_roles() -> List[str]: return gov.check_roles(ROOT_DIR)
def check_line_limits() -> List[str]: return gov.check_line_limits(ROOT_DIR)
def check_forbidden_filenames() -> List[str]: return gov.check_forbidden_filenames(ROOT_DIR)


def check_comment_hygiene_and_architecture_table() -> List[str]:
    errors = gov.check_comment_hygiene(ROOT_DIR) + gov.check_architecture_doc(ROOT_DIR)
    behav_file = ROOT_DIR / "specs" / "0001-sqlite-persistence-behaviour.md"
    spec_test_file = ROOT_DIR / "backend" / "tests" / "test_sqlite_persistence_spec_0001.py"
    if behav_file.exists() and spec_test_file.exists():
        b_txt, t_txt = behav_file.read_text(encoding="utf-8"), spec_test_file.read_text(encoding="utf-8")
        for call_sig in ("proj_repo.list_projects(", "proj_repo.load_project(", "snap_repo.save_undo_redo_stacks("):
            if call_sig in b_txt and call_sig not in t_txt:
                errors.append(f"Assinatura do Exemplo Concreto ausente no teste da Spec: {call_sig}")
    return errors


WX_SERIAL_SUITES = frozenset({
    "backend/tests/test_wx_frontend.py", "backend/tests/test_wx_m2_frontend.py",
    "backend/tests/test_bug_hunt_ui_regressions.py", "backend/tests/test_direct_sfx_spec_0007.py",
    "backend/tests/test_spec0008_sfx_clipboard_and_loop.py", "backend/tests/test_spec0009_interactive_manual.py",
    "backend/tests/test_spec0010_stackable_acoustic_vst.py", "backend/tests/test_spec0011_studio_pro.py",
    "backend/tests/test_challenger_unified_m3_m4.py", "backend/tests/test_spec0013_professional_workstation.py",
    "backend/tests/test_spec0014_wave2_panels_nvda.py", "backend/tests/test_spec0014_wave2_dialogs_nvda.py", "backend/tests/test_spec0014_wave2_voice_and_manual.py", "backend/tests/test_spec0015_ui_nvda.py", "backend/tests/test_cov_dialogs_tail.py", "backend/tests/test_cov_dialog_scene_events_and_projects.py", "backend/tests/test_cov_panel_script_handlers.py", "backend/tests/test_cov_panel_settings_and_vst.py", "backend/tests/test_cov_ui_mainframe_and_pro_actions.py", "backend/tests/test_cov_r2_ui_panels_tail.py", "backend/tests/test_cov_r2_ui_dialogs_core_tail.py", "backend/tests/test_cov_r3_ui_dialogs_sprint.py", "backend/tests/test_cov_r3_ui_panels_sprint.py", "backend/tests/test_hardening_negative_ui_contracts.py",
})
CACHE_SERIAL_SUITES = frozenset({
    "backend/tests/test_backend_m1_features.py", "backend/tests/test_challenger_m1_2_dsp_sfx_stress.py",
    "backend/tests/test_challenger_m2_2_generation_adversarial.py", "backend/tests/test_challenger_m2_2_multitrack_splicing.py",
    "backend/tests/test_challenger_m2_adversarial.py", "backend/tests/test_challenger_m2_empirical_adversarial.py",
    "backend/tests/test_challenger_m2_generation_adversarial.py", "backend/tests/test_challenger_m3_2_ripple_anchors.py",
    "backend/tests/test_eleven_v4_audio_tags.py", "backend/tests/test_milestone_2_generation_retake.py",
    "backend/tests/test_milestone_2_multitrack_layers.py", "backend/tests/test_multi_track_voices.py",
    "backend/tests/test_round_nov_selection_insert_segment.py", "backend/tests/test_v110_e2e_full.py", "backend/tests/test_m2_adversarial_challenge.py",
})
STATE_SERIAL_SUITES = frozenset({
    "backend/tests/test_adversarial_undo_cycling.py", "backend/tests/test_autosave_backups.py",
    "backend/tests/test_challenger_m1_2_cast_serialization.py", "backend/tests/test_challenger_m1_adversarial.py",
    "backend/tests/test_challenger_m1_speakers_adversarial.py", "backend/tests/test_challenger_m5_1_adversarial.py",
    "backend/tests/test_echosphere_full.py", "backend/tests/test_spec0014_wave4_script_undo_scenes.py",
    "backend/tests/test_m1_adversarial_challenge.py", "backend/tests/test_milestone_1_audio_and_diagnostic.py",
    "backend/tests/test_prd_adversarial_audit.py", "backend/tests/test_spec0014_wave1_media_and_cache.py",
    "backend/tests/test_challenger_m3_2_e2e_stress.py", "backend/tests/test_challenger_m3_1_adversarial.py",
    "backend/tests/test_spec0014_wave4_elevenlabs_chorus.py", "backend/tests/test_spec0015_daw_low_latency.py", "backend/tests/test_ciclo1_bugs_part2.py", "backend/tests/test_ciclo2_bugs_part2.py", "backend/tests/test_ciclo3_bugs.py", "backend/tests/test_ciclo4_bugs.py", "backend/tests/test_ciclo5_bugs.py", "backend/tests/test_ciclo6_bugs.py", "backend/tests/test_ciclo7_bugs.py", "backend/tests/test_ciclo8_bugs.py", "backend/tests/test_ciclo9_bugs.py", "backend/tests/test_ciclo10_bugs.py", "backend/tests/test_ciclo12_bugs.py", "backend/tests/test_ciclo13_bugs.py",
})


def build_test_execution_plan(all_files: List[str]) -> Tuple[List[List[str]], List[List[str]]]:
    serial_all = WX_SERIAL_SUITES | CACHE_SERIAL_SUITES | STATE_SERIAL_SUITES
    parallel_shards: List[List[str]] = [[] for _ in range(4)]
    for idx, rel_f in enumerate(f for f in all_files if f not in serial_all):
        parallel_shards[idx % 4].append(rel_f)
    serial_groups = [
        g for g in ([f for f in all_files if f in grp] for grp in (CACHE_SERIAL_SUITES, STATE_SERIAL_SUITES, WX_SERIAL_SUITES)) if g
    ]
    return [s for s in parallel_shards if s], serial_groups


def _checkpoint_and_clean_sidecars(root_dir: Path) -> None:
    for rel_db in ("data/echosphere.db", "logs/telemetry.db"):
        db_p = root_dir / rel_db
        if db_p.exists():
            with closing(sqlite3.connect(str(db_p), timeout=5.0)) as con:
                con.execute("PRAGMA wal_checkpoint(TRUNCATE);")
    for folder in ("data", "logs"):
        f_dir = root_dir / folder
        if not f_dir.exists(): continue
        for sc in sorted(f_dir.glob("*.db-*")):
            if not sc.name.endswith(("-wal", "-shm")) or (sc.name.endswith("-wal") and sc.stat().st_size > 0): continue
            tmp = sc.with_name(sc.name + ".lockchk")
            try:
                sc.rename(tmp); tmp.unlink()
            except PermissionError as exc:
                print(f"[TEST RUNNER WARN] Sidecar retido por processo externo {sc.name}: {exc}", flush=True)


def cleanup_post_test_orphan_audio(root_dir: Path | None = None, purge_trash: bool = False) -> List[str]:
    import shutil
    from backend.services.media_consolidator import MediaConsolidator
    base = Path(root_dir or ROOT_DIR)
    audio_dir, db_main = base / "assets" / "audio", base / "data" / "echosphere.db"
    if not audio_dir.exists(): return []
    referenced: set[str] = set()
    if db_main.exists(): MediaConsolidator(base)._collect_sqlite_references(db_main, referenced)
    moved, trash_test = [], audio_dir / "_trash_orphans" / "dev_check_runner"
    for f in audio_dir.glob("*.wav"):
        low = f.name.lower()
        if (low.startswith(("take_", "import_")) or low == "dummy_sfx.wav") and low not in referenced:
            trash_test.mkdir(parents=True, exist_ok=True); f.replace(trash_test / f.name); moved.append(f.name)
    if purge_trash and trash_test.exists(): shutil.rmtree(trash_test, ignore_errors=True)
    return moved


def run_all_tests() -> int:
    import concurrent.futures, os, tempfile, time
    t0 = time.perf_counter()
    _checkpoint_and_clean_sidecars(ROOT_DIR)
    all_files = sorted(p.relative_to(ROOT_DIR).as_posix() for p in (ROOT_DIR / "backend" / "tests").glob("test_*.py"))
    parallel_shards, serial_groups = build_test_execution_plan(all_files)
    total_stages = len(parallel_shards) + len(serial_groups)

    def _run_shard(worker_idx: int, files: List[str]) -> Tuple[int, int, str]:
        env = {**os.environ, "ECHOSPHERE_TEST_WORKER": f"w{worker_idx}", "PYTHONUNBUFFERED": "1"}
        log_path = Path(tempfile.gettempdir()) / f"echosphere_shard_{os.getpid()}_{worker_idx}.log"
        with open(log_path, "w", encoding="utf-8", errors="replace") as out_fh:
            rc = subprocess.Popen([sys.executable, "-u", "-m", "pytest", *files, "-q", "--tb=short", "-W", "ignore::DeprecationWarning"], cwd=str(ROOT_DIR), env=env, stdout=out_fh, stderr=subprocess.STDOUT).wait()
        txt = log_path.read_text(encoding="utf-8", errors="replace").strip() if log_path.exists() else ""
        try: log_path.unlink(missing_ok=True)
        except OSError as exc: print(f"[TEST RUNNER WARN] Falha ao remover log temporário {log_path}: {exc}", flush=True)
        return worker_idx, rc, txt

    print(f"[TEST RUNNER] Executando {len(all_files)} arquivos ({len(parallel_shards)} shards paralelos + {len(serial_groups)} estágios seriais)...", flush=True)
    failed = 0

    def _run_batch(label: str, items: List[Tuple[int, List[str]]], workers: int) -> None:
        nonlocal failed
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(workers, len(items)))) as pool:
            for fut in concurrent.futures.as_completed([pool.submit(_run_shard, idx, fs) for idx, fs in items]):
                w_idx, rc, out = fut.result()
                tail = out.splitlines()[-1] if out.splitlines() else ""
                print(f"  [{label} {w_idx}/{total_stages}] {'OK' if rc == 0 else f'FAIL (rc={rc})'} — {tail}", flush=True)
                if rc != 0: failed = rc; print(out, flush=True)

    _run_batch("Shard", [(i + 1, s) for i, s in enumerate(parallel_shards)], 4)
    _run_batch("Serial", [(offset, s_files) for offset, s_files in enumerate(serial_groups, start=len(parallel_shards) + 1)], 1)
    cleanup_post_test_orphan_audio(ROOT_DIR, purge_trash=True)
    _checkpoint_and_clean_sidecars(ROOT_DIR)
    print(f"[TEST RUNNER] Concluído em {time.perf_counter() - t0:.1f}s (status={failed}).")
    return failed


def main(argv: List[str]) -> int:
    sub = argv[1] if len(argv) > 1 else "check"
    if sub == "doctor":
        errs = check_doctor(fix="--fix" in argv[2:])
        for e in errs: print(f"[DOCTOR ERROR] {e}")
        if not errs: print("[DOCTOR OK] Ambiente e especificações verificados.")
        return 1 if errs else 0
    if sub == "build":
        stale, newest_src = gov.check_build_staleness(ROOT_DIR)
        if "--check-only" in argv[2:]:
            print(f"[BUILD {'STALE' if stale else 'OK'}] EchosphereStudio.exe vs {newest_src or 'fontes'}.")
            return 1 if stale else 0
        if "--if-stale" in argv[2:] and not stale:
            print(f"[BUILD OK] EchosphereStudio.exe atualizado em relação a {newest_src or 'fontes'}.")
            return 0
        print(f"[BUILD] Recompilando EchosphereStudio.exe (fonte mais recente: {newest_src or 'n/a'})...", flush=True)
        return subprocess.call([sys.executable, str(ROOT_DIR / "build_exe.py")], cwd=str(ROOT_DIR))
    if sub == "check":
        line_issues = gov.check_line_limits(ROOT_DIR)
        new_file_line_errs = [e for e in line_issues if not any(e.startswith(f"{rel}:") for rel in gov.LEGACY_RATCHET_CEILING)]
        for w in (e for e in line_issues if any(e.startswith(f"{rel}:") for rel in gov.LEGACY_RATCHET_CEILING)): print(f"[LEGACY RATCHET WARN] {w}")
        stale, newest_src = gov.check_build_staleness(ROOT_DIR)
        if stale:
            print(f"[BUILD STALE WARN] EchosphereStudio.exe mais antigo que {newest_src} (use 'tools/dev.py build --if-stale' antes de release).")
        errs = (
            check_doctor() + check_roles() + check_forbidden_filenames() + check_comment_hygiene_and_architecture_table()
            + gov.check_role_purity(ROOT_DIR) + gov.check_test_hygiene(ROOT_DIR) + new_file_line_errs
        )
        if errs:
            for e in errs: print(f"[CHECK ERROR] {e}")
            return 1
        print("[GOVERNANCE OK] Role headers, limite de 250 linhas e docs/ARCHITECTURE.md íntegros.")
        return run_all_tests()
    if sub == "cov":
        from tools.coverage_runner import run_parallel_coverage
        min_pct = next((float(a.split("=", 1)[1]) for a in argv[2:] if a.startswith("--min=")), 0.0)
        return run_parallel_coverage(ROOT_DIR, build_test_execution_plan, min_pct=min_pct)
    print(f"Subcomando desconhecido: {sub}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
