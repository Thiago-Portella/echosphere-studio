# Role: policy
"""Testes TDD da Onda 1 (Spec 0014): Echopack, MediaConsolidator, Rotas/Undo e Hidratação de Cache."""

from __future__ import annotations

import inspect
from pathlib import Path
from typing import Any, Dict, Tuple

import numpy as np
import pytest
import soundfile as sf

import backend.main as bm
from backend.models.project import (
    Act,
    AnchoredEvent,
    DialogueLine,
    ProjectModel,
    Scene,
    StemLayer,
    VoiceCastMember,
    VoiceTrack,
    WordToken,
)
from backend.services.agent_telemetry import AgentTelemetryService
from backend.services.demo_generator import DemoAssetGenerator
from backend.services.echopack_archive_service import (
    export_portable_echopack,
    import_portable_echopack,
)
from backend.services.elevenlabs_service import ElevenLabsDialogueService
from backend.services.media_consolidator import MediaConsolidator
from backend.services.project_service import ProjectStorageService
from backend.storage import SqliteAppKvRepository, SqliteConnectionManager


def _write_wav(path: Path, val: float = 0.25, samples: int = 2205, sr: int = 44100) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), np.full((samples, 2), val, dtype=np.float32), sr)
    return path


def _make_storage(base: Path) -> Tuple[ProjectStorageService, AgentTelemetryService]:
    for sub in ("data", "projects", "logs", "assets/audio"):
        (base / sub).mkdir(parents=True, exist_ok=True)
    tel = AgentTelemetryService(base)
    demo = DemoAssetGenerator(base)
    svc = ProjectStorageService(base, tel, demo)
    return svc, tel


def test_echopack_preserves_unaligned_and_handles_id_slug_collision(tmp_path: Path) -> None:
    """Export/Import preserva VoiceTrack.unaligned_audio_path e cria novo id/slug em colisão sem AttributeError."""
    import backend.services.echopack_archive_service as eas

    assert "save_project_model" not in inspect.getsource(eas)

    src_base = tmp_path / "src_ws"
    dst_base = tmp_path / "dst_ws"
    svc, tel = _make_storage(dst_base)
    try:
        take_wav = _write_wav(src_base / "assets" / "audio" / "take_aligned.wav", 0.2)
        unaligned_wav = _write_wav(src_base / "assets" / "audio" / "take_raw_unaligned.wav", 0.4)
        ir_wav = _write_wav(src_base / "assets" / "ir" / "caverna.wav", 0.1)
        sfx_wav = _write_wav(src_base / "assets" / "sfx" / "trovao.wav", 0.3)

        # Projeto já existente no banco de destino com o mesmo ID e slug
        existing = ProjectModel(
            id="proj-ep1",
            title="Episodio Um",
            acts=[Act(id="a1", title="Ato 1", scenes=[Scene(id="s1", title="Cena 1", lines=[DialogueLine(id="l0", speaker="NARRADOR", text="Original preservado")])])],
        )
        svc.project_repo.save_project(existing, slug="episodio-um")

        # Pacote exportado com mesmo ID "proj-ep1" e com unaligned_audio_path
        src_proj = ProjectModel(
            id="proj-ep1",
            title="Episodio Um",
            acts=[
                Act(
                    id="a1",
                    title="Ato 1",
                    scenes=[
                        Scene(
                            id="s1",
                            title="Cena 1",
                            custom_ir_path=str(ir_wav),
                            lines=[
                                DialogueLine(
                                    id="l1",
                                    speaker="ANA",
                                    text="Importado",
                                    audio_path=str(take_wav),
                                    voice_tracks=[
                                        VoiceTrack(
                                            id="t1",
                                            speaker="ANA",
                                            audio_file_path=str(take_wav),
                                            unaligned_audio_path=str(unaligned_wav),
                                        )
                                    ],
                                )
                            ],
                            scene_events=[AnchoredEvent(id="ev1", name="Trovão", layer=StemLayer.SFX, asset_path=str(sfx_wav))],
                        )
                    ],
                )
            ],
        )
        pack_path = tmp_path / "ep1.echopack"
        res_exp = export_portable_echopack(src_proj, src_base, pack_path)
        assert res_exp["ok"] is True and res_exp["media_count"] == 4

        res_imp = import_portable_echopack(pack_path, dst_base, svc)
        assert res_imp["ok"] is True
        imported = res_imp["project"]
        assert imported.id != "proj-ep1"
        trk = imported.acts[0].scenes[0].lines[0].voice_tracks[0]
        assert trk.unaligned_audio_path and not Path(trk.unaligned_audio_path).is_absolute()
        assert (dst_base / trk.unaligned_audio_path).exists()
        assert imported.acts[0].scenes[0].custom_ir_path and not Path(imported.acts[0].scenes[0].custom_ir_path).is_absolute()
        assert (dst_base / (imported.acts[0].scenes[0].custom_ir_path or "")).exists()

        # Projeto original no banco foi preservado intacto
        orig_loaded = svc.project_repo.load_project("proj-ep1")
        assert orig_loaded is not None
        assert orig_loaded[0].acts[0].scenes[0].lines[0].text == "Original preservado"

        # Novo projeto salvo e ponteiros atualizados
        imp_loaded = svc.project_repo.load_project(imported.id)
        assert imp_loaded is not None and imp_loaded[1] != "episodio-um"
        assert svc.current_project_path is not None
        assert svc.current_project_path.stem.replace(".echo", "") == imp_loaded[1]
        ptr = svc.load_last_project_pointer()
        assert ptr is not None and ptr.get("project_id") == imported.id
    finally:
        tel.close()


def test_consolidate_relative_paths_custom_ir_and_project_id_disambiguation(tmp_path: Path) -> None:
    """Consolidação inclui Scene.custom_ir_path, grava paths relativos e desambigua pasta via project.id."""
    base = tmp_path / "ws"
    ir_wav = _write_wav(tmp_path / "ext" / "sala.wav", 0.15)
    take_a = _write_wav(base / "assets" / "audio" / "take_a.wav", 0.2)
    take_b = _write_wav(base / "assets" / "audio" / "take_b.wav", 0.3)

    proj_a = ProjectModel(
        id="proj-alpha",
        title="Mesmo Título",
        acts=[Act(id="a1", title="A1", scenes=[Scene(id="s1", title="C1", custom_ir_path=str(ir_wav), lines=[DialogueLine(id="l1", speaker="ANA", text="Oi", audio_path=str(take_a))])])],
    )
    proj_b = ProjectModel(
        id="proj-beta",
        title="Mesmo Título",
        acts=[Act(id="a1", title="A1", scenes=[Scene(id="s1", title="C1", lines=[DialogueLine(id="l1", speaker="ANA", text="Olá", audio_path=str(take_b))])])],
    )

    consolidator = MediaConsolidator(base)
    res_a = consolidator.consolidate_project_media(proj_a)
    res_b = consolidator.consolidate_project_media(proj_b)
    assert res_a["ok"] is True and res_b["ok"] is True
    assert res_a["media_dir"] != res_b["media_dir"]
    assert "proj-alpha" in Path(res_a["media_dir"]).name
    assert "proj-beta" in Path(res_b["media_dir"]).name

    sc_ir = proj_a.acts[0].scenes[0].custom_ir_path or ""
    ln_ap = proj_a.acts[0].scenes[0].lines[0].audio_path or ""
    assert not Path(sc_ir).is_absolute() and (base / sc_ir).exists()
    assert not Path(ln_ap).is_absolute() and (base / ln_ap).exists()


def test_purge_orphan_takes_moves_to_trash_protects_custom_ir_and_aborts_on_sqlite_error(tmp_path: Path) -> None:
    """Purge protege custom_ir_path, move órfãos para _trash_orphans e aborta em falha do SQLite."""
    base = tmp_path / "ws_purge"
    svc, tel = _make_storage(base)
    try:
        ir_take = _write_wav(base / "assets" / "audio" / "take_ir_cena.wav", 0.1)
        keep_take = _write_wav(base / "assets" / "audio" / "take_keep.wav", 0.2)
        orphan_take = _write_wav(base / "assets" / "audio" / "take_orfao.wav", 0.3)

        db_proj = ProjectModel(
            id="proj-db-ir",
            title="Com IR no Banco",
            acts=[
                Act(
                    id="a1",
                    title="A1",
                    scenes=[
                        Scene(
                            id="s1",
                            title="C1",
                            custom_ir_path=str(ir_take),
                            lines=[DialogueLine(id="l1", speaker="ANA", text="Fala", audio_path=str(keep_take))],
                        )
                    ],
                )
            ],
        )
        svc.project_repo.save_project(db_proj, slug="com-ir-no-banco")

        consolidator = MediaConsolidator(base)
        res = consolidator.purge_orphan_takes()
        assert res["ok"] is True
        assert res["removed_count"] == 1
        assert ir_take.exists()
        assert keep_take.exists()
        assert not orphan_take.exists()
        trash_dir = Path(res["trash_dir"])
        assert "_trash_orphans" in trash_dir.parts
        assert (trash_dir / "take_orfao.wav").exists()
    finally:
        tel.close()

    # Cenário de erro de leitura no SQLite: aborta imediatamente sem tocar nos arquivos
    bad_base = tmp_path / "ws_corrupt"
    (bad_base / "data").mkdir(parents=True)
    (bad_base / "data" / "echosphere.db").write_bytes(b"CORRUPTED_SQLITE_HEADER")
    orphan_protected = _write_wav(bad_base / "assets" / "audio" / "take_nao_apagar.wav", 0.2)

    res_bad = MediaConsolidator(bad_base).purge_orphan_takes()
    assert res_bad["ok"] is False
    assert res_bad["removed_count"] == 0
    assert orphan_protected.exists()
    assert not (bad_base / "assets" / "audio" / "_trash_orphans").exists()

    # Verifica URI read-only (as_uri + ?mode=ro) e timeout=5.0 na consulta SQLite
    import sqlite3

    captured_connect: Dict[str, Any] = {}
    orig_connect = sqlite3.connect

    def _spy_connect(database: Any, *args: Any, **kwargs: Any) -> Any:
        captured_connect["database"] = database
        captured_connect["uri"] = kwargs.get("uri")
        captured_connect["timeout"] = kwargs.get("timeout")
        return orig_connect(database, *args, **kwargs)

    monkeypatch_base = tmp_path / "ws_uri_spy"
    svc_spy, tel_spy = _make_storage(monkeypatch_base)
    try:
        svc_spy.project_repo.save_project(ProjectModel(id="p-spy", title="Spy"), slug="spy")
        _write_wav(monkeypatch_base / "assets" / "audio" / "take_spy_orfao.wav", 0.1)
        sqlite3.connect = _spy_connect  # type: ignore[assignment]
        try:
            res_spy = MediaConsolidator(monkeypatch_base).purge_orphan_takes()
        finally:
            sqlite3.connect = orig_connect  # type: ignore[assignment]
        assert res_spy["ok"] is True
        db_uri = str(captured_connect.get("database", ""))
        assert db_uri.endswith("?mode=ro&immutable=1")
        assert not Path(f"{monkeypatch_base / 'data' / 'echosphere.db'}-wal").exists()
        assert db_uri.startswith("file:")
        assert captured_connect.get("uri") is True
        assert captured_connect.get("timeout") == 5.0
    finally:
        tel_spy.close()


def test_main_consolidate_purge_routes_and_push_undo_snapshot_override(tmp_path: Path) -> None:
    """Rotas /consolidate e /purge-orphans não dão ImportError e push_undo aceita snapshot_override."""
    orig_base = bm.state.base_dir
    orig_proj = bm.state.project
    orig_path = bm.state.current_project_path
    orig_svc = bm.state.project_service
    orig_undo = list(bm.state.undo_stack)
    orig_redo = list(bm.state.redo_stack)
    svc, tel = _make_storage(tmp_path)
    try:
        take_ok = _write_wav(tmp_path / "assets" / "audio" / "take_ativo.wav", 0.2)
        take_orf = _write_wav(tmp_path / "assets" / "audio" / "take_sobra.wav", 0.2)
        proj = ProjectModel(
            id="proj-routes-14",
            title="Rotas Onda 1",
            acts=[Act(id="a1", title="A1", scenes=[Scene(id="s1", title="C1", lines=[DialogueLine(id="l1", speaker="ANA", text="Oi", audio_path=str(take_ok))])])],
        )
        bm.state.base_dir = tmp_path
        bm.state.project_service = svc
        bm.state.project = proj
        bm.state.current_project_path = None
        bm.state.undo_stack.clear()
        bm.state.redo_stack.clear()

        custom_snap: Dict[str, Any] = proj.model_dump()
        custom_snap["title"] = "Snapshot Override Custom"
        bm.state.push_undo("Teste override", snapshot_override=custom_snap)
        assert bm.state.undo_stack[-1]["snapshot"]["title"] == "Snapshot Override Custom"
        bm.state.push_undo("Teste padrão")
        assert bm.state.undo_stack[-1]["snapshot"]["title"] == "Rotas Onda 1"

        res_purge = bm.api_purge_orphan_takes()
        assert res_purge["ok"] is True and res_purge["removed_count"] == 1
        assert take_ok.exists() and not take_orf.exists()

        res_cons = bm.api_consolidate_project_media()
        assert res_cons["ok"] is True and res_cons["copied_count"] == 1
        rel_p = bm.state.project.acts[0].scenes[0].lines[0].audio_path or ""
        assert not Path(rel_p).is_absolute() and (tmp_path / rel_p).exists()

        # Falha na consolidação deve desfazer push_undo (rollback de undo_stack)
        undo_before = len(bm.state.undo_stack)
        orig_consolidate = MediaConsolidator.consolidate_project_media
        try:
            MediaConsolidator.consolidate_project_media = lambda self, proj: {"ok": False, "copied_count": 0, "error": "falha simulada"}  # type: ignore[method-assign]
            res_fail_cons = bm.api_consolidate_project_media()
            assert res_fail_cons["ok"] is False
            assert len(bm.state.undo_stack) == undo_before
        finally:
            MediaConsolidator.consolidate_project_media = orig_consolidate  # type: ignore[method-assign]

        # Rota /api/projects/purge-orphans com banco corrompido deve abortar (ok=False) sem apagar takes
        (tmp_path / "data" / "echosphere.db").write_bytes(b"CORRUPTED_HEADER_ROUTE")
        take_protect_route = _write_wav(tmp_path / "assets" / "audio" / "take_protegido_rota.wav", 0.2)
        res_fail_purge = bm.api_purge_orphan_takes()
        assert res_fail_purge["ok"] is False and take_protect_route.exists()
    finally:
        bm.state.base_dir = orig_base
        bm.state.project = orig_proj
        bm.state.current_project_path = orig_path
        bm.state.project_service = orig_svc
        bm.state.undo_stack[:] = orig_undo
        bm.state.redo_stack[:] = orig_redo
        tel.close()


def test_hydrate_project_from_cache_protects_takes_and_matches_bracket_tags(tmp_path: Path) -> None:
    """Hidratação protege takes existentes/gravados/spliced e casa falas sem áudio com [tags]."""
    conn_mgr = SqliteConnectionManager(tmp_path / "data" / "echosphere.db")
    kv_repo = SqliteAppKvRepository(conn_mgr)
    el_svc = ElevenLabsDialogueService(
        base_dir=tmp_path,
        audio_engine=bm.state.audio_engine,
        telemetry=bm.state.telemetry,
        kv_repo=kv_repo,
    )
    el_svc._api_key = ""

    # Registra take neural no cache para "Olá mundo" (sem tags) e "Texto gravado"
    cache_wav = _write_wav(el_svc.cache_dir / "hash_ola.wav", val=0.15, samples=4410)
    kv_repo.save_elevenlabs_cache_meta(
        "hash_ola",
        {
            "cache_hash": "hash_ola",
            "speaker": "ANA",
            "voice_id": "v-ana",
            "voice_name": "Ana",
            "model_id": "eleven_v3",
            "emotion_cue": "NEUTRO",
            "used_offline_fallback": False,
            "duration_ms": 1500,
            "words": [
                {"text": "Olá", "rel_start_ms": 0, "rel_end_ms": 700},
                {"text": "mundo", "rel_start_ms": 700, "rel_end_ms": 1500},
            ],
        },
    )

    edited_assets_wav = _write_wav(tmp_path / "assets" / "audio" / "take_edited_ola.wav", val=0.5, samples=2205)
    custom_disk_wav = _write_wav(tmp_path / "custom" / "disk_ola.wav", val=0.6, samples=2205)

    proj = ProjectModel(
        id="proj-hydrate",
        title="Hidratação Segura",
        voice_cast={"ANA": VoiceCastMember(speaker="ANA", voice_id="v-ana", voice_name="Ana")},
        acts=[
            Act(
                id="a1",
                title="A1",
                scenes=[
                    Scene(
                        id="s1",
                        title="C1",
                        lines=[
                            DialogueLine(id="l-assets", speaker="ANA", text="Olá mundo", audio_path=str(edited_assets_wav), generation_source="AUDIO_IMPORT"),
                            DialogueLine(id="l-disk", speaker="ANA", text="Olá mundo", audio_path=str(custom_disk_wav), generation_source="ELEVENLABS_CACHE"),
                            DialogueLine(id="l-rec", speaker="ANA", text="Olá mundo", audio_path=None, is_recorded=True, generation_source="MIC_RECORDING"),
                            DialogueLine(id="l-splice", speaker="ANA", text="Olá mundo", audio_path=None, generation_source="SEGMENT_SPLICE"),
                            DialogueLine(
                                id="l-multitrack",
                                speaker="ANA",
                                text="Olá mundo",
                                audio_path=None,
                                voice_tracks=[
                                    VoiceTrack(id="vt-1", speaker="ANA", audio_file_path=None),
                                    VoiceTrack(id="vt-2", speaker="ANA", audio_file_path=None, source_type="mic"),
                                ],
                            ),
                            DialogueLine(
                                id="l-imported-trk",
                                speaker="ANA",
                                text="Olá mundo",
                                audio_path=None,
                                voice_tracks=[VoiceTrack(id="vt-imp", speaker="ANA", audio_file_path=None, source_type="imported")],
                            ),
                            DialogueLine(
                                id="l-tagged",
                                speaker="ANA",
                                text="[sad] [whispers] Olá mundo // nota de direcao",
                                audio_path=None,
                                generation_source="PASTE",
                                words=[WordToken(id="w1", text="Olá", start_ms=0, end_ms=500), WordToken(id="w2", text="mundo", start_ms=500, end_ms=1000)],
                            ),
                            DialogueLine(
                                id="l-raw-comment",
                                speaker="ANA",
                                text="[sad] Olá mundo",
                                audio_path=None,
                                generation_source="PASTE",
                                words=[WordToken(id="w1", text="Olá", start_ms=0, end_ms=500), WordToken(id="w2", text="mundo", start_ms=500, end_ms=1000)],
                            ),
                        ],
                    )
                ],
            )
        ],
    )
    proj.acts[0].scenes[0].lines[-1].text = "[sad] Olá mundo // nota inline nao separada"

    hydrated = el_svc.hydrate_project_from_cache(proj)
    assert hydrated == 2

    lines = {ln.id: ln for ln in proj.acts[0].scenes[0].lines}
    assert lines["l-assets"].audio_path == str(edited_assets_wav)
    assert lines["l-disk"].audio_path == str(custom_disk_wav)
    assert lines["l-rec"].audio_path is None and lines["l-rec"].is_recorded is True
    assert lines["l-splice"].audio_path is None and lines["l-splice"].generation_source == "SEGMENT_SPLICE"
    assert lines["l-multitrack"].audio_path is None
    assert lines["l-imported-trk"].audio_path is None
    assert lines["l-tagged"].audio_path == str(cache_wav)
    assert lines["l-tagged"].generation_source == "ELEVENLABS_CACHE"
    assert lines["l-tagged"].text == "[sad] [whispers] Olá mundo"
    assert lines["l-tagged"].editor_notes == ["nota de direcao"]
    assert lines["l-raw-comment"].audio_path == str(cache_wav)
    assert lines["l-raw-comment"].text == "[sad] Olá mundo // nota inline nao separada"


def test_echopack_basename_collision_and_trash_name_collision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Extração .echopack não sobrescreve basenames colidentes e lixeira desambigua nomes iguais."""
    import zipfile

    base_zip = tmp_path / "zip_collision"
    svc, tel = _make_storage(base_zip)
    try:
        pack_p = tmp_path / "colisao_nomes.echopack"
        proj = ProjectModel(
            id="proj-col-zip",
            title="Colisão Zip",
            acts=[
                Act(
                    id="a1",
                    title="A1",
                    scenes=[
                        Scene(
                            id="s1",
                            title="C1",
                            lines=[
                                DialogueLine(id="l1", speaker="ANA", text="A", audio_path="media/sub1/som.wav"),
                                DialogueLine(id="l2", speaker="ANA", text="B", audio_path="media/sub2/som.wav"),
                            ],
                        )
                    ],
                )
            ],
        )
        with zipfile.ZipFile(str(pack_p), "w") as zf:
            zf.writestr("project.echo.json", proj.model_dump_json())
            zf.writestr("media/sub1/som.wav", b"AUDIO_CONTEUDO_1")
            zf.writestr("media/sub2/som.wav", b"AUDIO_CONTEUDO_2")

        res_imp = import_portable_echopack(pack_p, base_zip, svc)
        assert res_imp["ok"] is True
        imp_lines = res_imp["project"].acts[0].scenes[0].lines
        p1, p2 = imp_lines[0].audio_path or "", imp_lines[1].audio_path or ""
        assert p1 != p2
        assert (base_zip / p1).read_bytes() == b"AUDIO_CONTEUDO_1"
        assert (base_zip / p2).read_bytes() == b"AUDIO_CONTEUDO_2"

        # Congela time.strftime para impedir falha intermitente na virada de segundo
        import time

        ts_fixed = "20261126_120000"
        monkeypatch.setattr(time, "strftime", lambda *_args, **_kwargs: ts_fixed)
        existing_trash = base_zip / "assets" / "audio" / "_trash_orphans" / ts_fixed
        existing_trash.mkdir(parents=True, exist_ok=True)
        (existing_trash / "take_colide.wav").write_bytes(b"ANTIGO_NO_LIXO")
        (base_zip / "assets" / "audio" / "take_colide.wav").write_bytes(b"NOVO_ORFAO")
        res_p = MediaConsolidator(base_zip).purge_orphan_takes()
        assert res_p["ok"] is True and res_p["removed_count"] == 1
        trashed = sorted(existing_trash.glob("take_colide*.wav"))
        assert len(trashed) == 2
        assert {f.read_bytes() for f in trashed} == {b"ANTIGO_NO_LIXO", b"NOVO_ORFAO"}
    finally:
        tel.close()
