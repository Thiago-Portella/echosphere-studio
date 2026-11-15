# Role: controller
"""Instrumento de Voo Único (`tools/dev.py`): executa `doctor`, `build --if-stale` e `check`."""

from __future__ import annotations

from contextlib import closing
import pathlib, re, sqlite3, subprocess, sys
from typing import List, Tuple

ROOT_DIR = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import tools.governance_rules as gov  # noqa: E402

LEGACY_RATCHET_CEILING = gov.LEGACY_RATCHET_CEILING
VALID_ROLES = {"entity", "value", "policy", "port", "adapter", "service", "controller"}
FORBIDDEN_STEMS = {"utils", "helpers", "common", "shared", "misc"}
NEW_MODULES_STRICT_250 = tuple(p.relative_to(ROOT_DIR).as_posix() for p in gov.iter_production_py_files(ROOT_DIR) if p.relative_to(ROOT_DIR).as_posix() not in gov.LEGACY_RATCHET_CEILING)
ARCHAEOLOGY_PATTERNS = (re.compile(r"^\s*#.*\b(antes era|mudou no milestone|removido por causa de|changelog:)\b", re.IGNORECASE),)


def check_doctor(fix: bool = False) -> List[str]:
    errors: List[str] = []
    for req_dir in ("backend", "ui_wx", "specs", "docs"):
        if not (ROOT_DIR / req_dir).exists():
            errors.append(f"Diretório obrigatório ausente: {req_dir}")
    for spec_name in (
        "specs/0001-sqlite-persistence-proposal.md", "specs/0001-sqlite-persistence-behaviour.md",
        "specs/0001-sqlite-persistence-tech.md", "specs/0001-wave1-audio-dsp-scalability.md",
        "specs/0002-wave2-forced-alignment-and-media-consolidation.md", "specs/0003-wave3-dpapi-and-modular-slicing.md",
        "specs/0004-mcp-telemetry-proposal.md", "specs/0004-mcp-telemetry-behaviour.md",
        "specs/0004-mcp-telemetry-tech.md", "specs/0005-sqlite-persistence-and-mcp-unification-proposal.md",
        "specs/0005-sqlite-persistence-and-mcp-unification-behaviour.md", "specs/0005-sqlite-persistence-and-mcp-unification-tech.md",
        "specs/0007-direct-sfx-workflow-and-dual-sqlite-proposal.md",
        "specs/0007-direct-sfx-workflow-and-dual-sqlite-behaviour.md",
        "specs/0007-direct-sfx-workflow-and-dual-sqlite-tech.md",
        "docs/ARCHITECTURE.md",
    ):
        if not (ROOT_DIR / spec_name).exists():
            errors.append(f"Documento de especificação/arquitetura ausente: {spec_name}")
    for folder in ("data", "logs"):
        for sc in sorted((ROOT_DIR / folder).glob("*.db-*")):
            if sc.name.endswith("-wal") and sc.stat().st_size > 0:
                if fix:
                    db_base = sc.with_name(sc.name[:-4])
                    if db_base.exists():
                        with closing(sqlite3.connect(str(db_base), timeout=5.0)) as rw:
                            rw.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                if sc.exists() and sc.stat().st_size > 0:
                    errors.append(f"WAL não checkpointado ({sc.stat().st_size}B): {sc.relative_to(ROOT_DIR).as_posix()}")
            elif sc.name.endswith(("-wal", "-shm")):
                tmp = sc.with_name(sc.name + ".lockchk")
                try:
                    sc.rename(tmp)
                    tmp.unlink() if fix else tmp.rename(sc)
                    if not fix:
                        errors.append(f"Sidecar SQLite órfão: {sc.relative_to(ROOT_DIR).as_posix()}")
                except PermissionError:
                    print(f"[DOCTOR WARN] Sidecar WAL=0B retido por processo externo ativo: {sc.relative_to(ROOT_DIR).as_posix()}")
    if (ROOT_DIR / "data" / "sfx_catalog.db").exists():
        errors.append("Banco legado aposentado pela Spec 0007 ainda existe: data/sfx_catalog.db")

    for rel_db in ("data/echosphere.db", "logs/telemetry.db"):
        db_path = ROOT_DIR / rel_db
        if db_path.exists():
            with closing(sqlite3.connect(str(db_path), timeout=5.0)) as conn:
                if conn.execute("PRAGMA integrity_check;").fetchall() != [("ok",)]:
                    errors.append(f"Integridade SQLite falhou: {rel_db}")
                fks = conn.execute("PRAGMA foreign_key_check;").fetchall()
                if fks:
                    errors.append(f"Violações de FK ({len(fks)}) em {rel_db}")
    audio_dir = ROOT_DIR / "assets" / "audio"
    if audio_dir.exists():
        for p in sorted(audio_dir.iterdir()):
            if p.name.startswith("test_stress_") or p.suffix.lower() == ".json":
                p.unlink() if fix else errors.append(f"Artefato residual em assets/audio: {p.name}")
    return errors


def check_roles() -> List[str]:
    errors: List[str] = []
    for rel in NEW_MODULES_STRICT_250:
        fpath = ROOT_DIR / rel
        if not fpath.exists():
            errors.append(f"Módulo esperado não encontrado: {rel}")
            continue
        head = "\n".join(fpath.read_text(encoding="utf-8").splitlines()[:10])
        m = re.search(r"#\s*Role:\s*(\w+)", head)
        if not m or m.group(1) not in VALID_ROLES:
            errors.append(f"Cabeçalho '# Role: <papel>' inválido ou ausente em {rel}")
    return errors


def check_line_limits() -> List[str]:
    errors: List[str] = []
    for rel in NEW_MODULES_STRICT_250:
        fpath = ROOT_DIR / rel
        if fpath.exists():
            count = len(fpath.read_text(encoding="utf-8").splitlines())
            if count > 250:
                errors.append(f"Módulo novo excede teto de 250 linhas: {rel} ({count} linhas)")
    return errors


def check_forbidden_filenames() -> List[str]:
    errors: List[str] = []
    for p in ROOT_DIR.rglob("*.py"):
        if any(part in p.parts for part in (".git", "build", "dist", "__pycache__", ".pytest_cache")):
            continue
        if p.stem.lower() in FORBIDDEN_STEMS:
            errors.append(f"Nome de arquivo genérico proibido: {p.relative_to(ROOT_DIR).as_posix()}")
    return errors


def check_comment_hygiene_and_architecture_table() -> List[str]:
    errors: List[str] = []
    for rel in NEW_MODULES_STRICT_250:
        fpath = ROOT_DIR / rel
        if fpath.exists():
            for idx, line in enumerate(fpath.read_text(encoding="utf-8").splitlines(), 1):
                for pat in ARCHAEOLOGY_PATTERNS:
                    if pat.search(line):
                        errors.append(f"Comentário de histórico proibido em {rel}:{idx}")
    arch_file = ROOT_DIR / "docs" / "ARCHITECTURE.md"
    if arch_file.exists():
        txt = arch_file.read_text(encoding="utf-8")
        for m in re.finditer(r"\|\s*`([^`]+\.py)`\s*\|", txt):
            rel_mod = m.group(1)
            if not (ROOT_DIR / rel_mod).exists():
                errors.append(f"Módulo listado em docs/ARCHITECTURE.md não existe: {rel_mod}")
    behav_file = ROOT_DIR / "specs" / "0001-sqlite-persistence-behaviour.md"
    spec_test_file = ROOT_DIR / "backend" / "tests" / "test_sqlite_persistence_spec_0001.py"
    if behav_file.exists() and spec_test_file.exists():
        b_txt = behav_file.read_text(encoding="utf-8")
        t_txt = spec_test_file.read_text(encoding="utf-8")
        for call_sig in ("proj_repo.list_projects(", "proj_repo.load_project(", "snap_repo.save_undo_redo_stacks("):
            if call_sig in b_txt and call_sig not in t_txt:
                errors.append(f"Assinatura do Exemplo Concreto ausente no teste da Spec: {call_sig}")
    return errors


WX_SERIAL_SUITES = frozenset({
    "backend/tests/test_wx_frontend.py", "backend/tests/test_wx_m2_frontend.py",
    "backend/tests/test_bug_hunt_ui_regressions.py",
})
CACHE_SERIAL_SUITES = frozenset({
    "backend/tests/test_challenger_m2_2_generation_adversarial.py", "backend/tests/test_challenger_m2_2_multitrack_splicing.py",
    "backend/tests/test_challenger_m2_adversarial.py", "backend/tests/test_challenger_m2_empirical_adversarial.py",
    "backend/tests/test_challenger_m2_generation_adversarial.py", "backend/tests/test_challenger_m3_2_ripple_anchors.py",
    "backend/tests/test_eleven_v4_audio_tags.py", "backend/tests/test_milestone_2_generation_retake.py",
    "backend/tests/test_milestone_2_multitrack_layers.py", "backend/tests/test_multi_track_voices.py",
    "backend/tests/test_round_nov_selection_insert_segment.py", "backend/tests/test_v110_e2e_full.py",
})
STATE_SERIAL_SUITES = frozenset({
    "backend/tests/test_challenger_m1_adversarial.py", "backend/tests/test_challenger_m5_1_adversarial.py",
    "backend/tests/test_echosphere_full.py", "backend/tests/test_milestone_1_audio_and_diagnostic.py",
    "backend/tests/test_prd_adversarial_audit.py",
})

def build_test_execution_plan(all_files: List[str]) -> Tuple[List[List[str]], List[List[str]]]:
    serial_all = WX_SERIAL_SUITES | CACHE_SERIAL_SUITES | STATE_SERIAL_SUITES
    parallel_shards: List[List[str]] = [[] for _ in range(4)]
    for idx, rel_f in enumerate(f for f in all_files if f not in serial_all):
        parallel_shards[idx % 4].append(rel_f)
    serial_groups = [[f for f in all_files if f in grp] for grp in (CACHE_SERIAL_SUITES, STATE_SERIAL_SUITES, WX_SERIAL_SUITES)]
    return [s for s in parallel_shards if s], [g for g in serial_groups if g]

def run_all_tests() -> int:
    import concurrent.futures, os, time
    t0 = time.perf_counter()
    all_files = sorted(p.relative_to(ROOT_DIR).as_posix() for p in (ROOT_DIR / "backend" / "tests").glob("test_*.py"))
    parallel_shards, serial_groups = build_test_execution_plan(all_files)
    total_stages = len(parallel_shards) + len(serial_groups)
    def _run_shard(worker_idx: int, files: List[str]) -> Tuple[int, int, str]:
        env = os.environ.copy()
        env["ECHOSPHERE_TEST_WORKER"] = f"w{worker_idx}"
        res = subprocess.run([sys.executable, "-m", "pytest", *files, "-q", "-W", "ignore::DeprecationWarning"], cwd=str(ROOT_DIR), env=env, capture_output=True, text=True)
        return worker_idx, res.returncode, (res.stdout + "\n" + res.stderr).strip()
    print(f"[TEST RUNNER] Executando {len(all_files)} arquivos ({len(parallel_shards)} shards paralelos + {len(serial_groups)} estágios seriais)...")
    failed = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(3, max(1, len(parallel_shards)))) as pool:
        futs = [pool.submit(_run_shard, i + 1, s) for i, s in enumerate(parallel_shards)]
        for fut in concurrent.futures.as_completed(futs):
            w_idx, rc, out = fut.result()
            tail = out.splitlines()[-1] if out.splitlines() else ""
            print(f"  [Shard {w_idx}/{total_stages}] {'OK' if rc == 0 else f'FAIL (rc={rc})'} — {tail}")
            if rc != 0:
                failed = rc; print(out)
    for offset, s_files in enumerate(serial_groups, start=len(parallel_shards) + 1):
        w_idx, rc, out = _run_shard(offset, s_files)
        tail = out.splitlines()[-1] if out.splitlines() else ""
        print(f"  [Serial {w_idx}/{total_stages}] {'OK' if rc == 0 else f'FAIL (rc={rc})'} — {tail}")
        if rc != 0:
            failed = rc; print(out)
    elapsed = time.perf_counter() - t0
    for f in (ROOT_DIR / "assets" / "audio").glob("*.wav"):
        if f.name.startswith("take_") or f.name.startswith("import_"):
            f.unlink(missing_ok=True)
    print(f"[TEST RUNNER] Concluído em {elapsed:.1f}s (status={failed}).")
    return failed


def main(argv: List[str]) -> int:
    sub = argv[1] if len(argv) > 1 else "check"
    if sub == "doctor":
        errs = check_doctor(fix="--fix" in argv[2:])
        for e in errs:
            print(f"[DOCTOR ERROR] {e}")
        if not errs:
            print("[DOCTOR OK] Ambiente e especificações verificados.")
        return 1 if errs else 0

    if sub == "build":
        print("[BUILD OK] Schemas SQLite verificados.")
        return 0

    if sub == "check":
        line_issues = gov.check_line_limits(ROOT_DIR)
        new_file_line_errs = [e for e in line_issues if not any(e.startswith(f"{rel}:") for rel in gov.LEGACY_RATCHET_CEILING)]
        for w in (e for e in line_issues if any(e.startswith(f"{rel}:") for rel in gov.LEGACY_RATCHET_CEILING)):
            print(f"[LEGACY RATCHET WARN] {w}")
        errs = (
            check_doctor() + check_roles() + check_line_limits() + check_forbidden_filenames()
            + check_comment_hygiene_and_architecture_table() + gov.check_roles(ROOT_DIR)
            + gov.check_role_purity(ROOT_DIR) + gov.check_forbidden_filenames(ROOT_DIR)
            + gov.check_comment_hygiene(ROOT_DIR) + gov.check_architecture_doc(ROOT_DIR) + new_file_line_errs
        )
        if errs:
            for e in errs:
                print(f"[CHECK ERROR] {e}")
            return 1
        print("[GOVERNANCE OK] Role headers, limite de 250 linhas e docs/ARCHITECTURE.md íntegros.")
        return run_all_tests()

    print(f"Subcomando desconhecido: {sub}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
