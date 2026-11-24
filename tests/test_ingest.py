"""ingest 테스트: 형식 판별, 변경 감지, 재개 가능한 큐 (PRD 완료 기준 3·4, 원본 불변)."""

from __future__ import annotations

import os
import zipfile
from pathlib import Path

import pytest

from satsat.ingest import (
    PermanentError,
    claim_next,
    detect_format,
    mark_done,
    process_pending,
    recover,
    sync,
)
from satsat.ingest import catalog as catalog_mod
from satsat.ingest.queue import MAX_ATTEMPTS
from satsat.security.keys import InMemoryKeyProvider
from satsat.store.storage import Storage

OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 504


# ───────── 합성 파일 ─────────


def _zip(path: Path, names: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        for n, data in names.items():
            z.writestr(n, data)
    return path


def make_pdf(path: Path, body: str = "합성") -> Path:
    path.write_bytes(b"%PDF-1.7\n" + body.encode("utf-8"))
    return path


def make_hwpx(path: Path) -> Path:
    return _zip(path, {"mimetype": b"application/hwp+zip", "Contents/section0.xml": b"<x/>"})


def make_pptx(path: Path) -> Path:
    return _zip(path, {"ppt/presentation.xml": b"<p/>"})


def make_xlsx(path: Path) -> Path:
    return _zip(path, {"xl/workbook.xml": b"<w/>"})


def _bump_mtime(path: Path) -> None:
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))


# 재개 테스트에서 같은 데이터 폴더를 같은 키로 다시 열기 위해 모듈 단위 고정 키 사용
_KEY = InMemoryKeyProvider()


def _open(tmp_path: Path):
    return Storage(tmp_path / "data", _KEY, require_encrypted_workdir=False).connect()


@pytest.fixture
def conn(tmp_path: Path):
    c = _open(tmp_path)
    yield c
    c.close()


@pytest.fixture
def src(tmp_path: Path) -> Path:
    root = tmp_path / "원본"
    (root / "하위" / "더깊이").mkdir(parents=True)
    make_pdf(root / "a.pdf", "A")
    make_hwpx(root / "하위" / "b.hwpx")
    make_pptx(root / "하위" / "더깊이" / "c.pptx")
    (root / "d.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"D")
    (root / "e.xls").write_bytes(OLE + b"E")
    (root / "메모.txt").write_text("미지원 형식", encoding="utf-8")
    (root / "~$c.pptx").write_bytes(b"lock")
    return root


def statuses(conn) -> dict[str, str]:
    return dict(conn.execute("SELECT rel_path, status FROM files"))


def _snapshot(root: Path) -> dict[str, tuple[int, int]]:
    return {
        p.relative_to(root).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns)
        for p in root.rglob("*")
    }


# ───────── 형식 판별 ─────────


@pytest.mark.parametrize(
    ("name", "maker", "expected", "flags"),
    [
        ("x.pdf", lambda p: make_pdf(p), "pdf", ()),
        ("x.hwpx", make_hwpx, "hwpx", ()),
        ("x.pptx", make_pptx, "pptx", ()),
        ("x.xlsx", make_xlsx, "xlsx", ()),
        ("x.jpg", lambda p: p.write_bytes(b"\xff\xd8\xff\xe0JFIF"), "jpg", ()),
        ("x.png", lambda p: p.write_bytes(b"\x89PNG\r\n\x1a\nx"), "png", ()),
        ("x.hwp", lambda p: p.write_bytes(OLE), "hwp", ()),
        ("x.ppt", lambda p: p.write_bytes(OLE), "ppt", ()),
        # 실제 자료에 있는 경우: 이름만 .hwpx인 바이너리 HWP
        ("x.hwpx", lambda p: p.write_bytes(OLE), "hwp", ("extension_mismatch",)),
        # 암호 걸린 OOXML은 OLE로 감싸짐
        (
            "x.pptx",
            lambda p: p.write_bytes(OLE),
            "ppt",
            ("extension_mismatch", "encrypted_suspect"),
        ),
        # 확장자와 실제 형식이 다름
        ("x.pdf", lambda p: p.write_bytes(b"\x89PNG\r\n\x1a\nx"), "png", ("extension_mismatch",)),
        ("x.hwp", make_hwpx, "hwpx", ("extension_mismatch",)),
    ],
)
def test_detect_format(tmp_path: Path, name: str, maker, expected: str, flags) -> None:
    path = tmp_path / name
    maker(path)
    d = detect_format(path)
    assert d.format == expected
    assert d.flags == flags


@pytest.mark.parametrize("content", [b"", b"garbage bytes", b"PK\x03\x04not really a zip"])
def test_detect_unknown(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / "x.pdf"
    path.write_bytes(content)
    d = detect_format(path)
    assert d.format is None and d.reason


# ───────── 동기화 ─────────


def test_first_sync_registers_supported_files(conn, src: Path) -> None:
    r = sync(conn, (src,))
    assert r.new == 5
    assert r.scan.unsupported == 1 and r.scan.skipped_system == 1
    assert set(statuses(conn).values()) == {"pending"}
    assert "하위/더깊이/c.pptx" in statuses(conn)


def test_resync_without_changes_does_nothing(conn, src: Path) -> None:
    sync(conn, (src,))
    r = sync(conn, (src,))
    assert (r.new, r.changed, r.deleted, r.moved) == (0, 0, 0, 0)
    assert r.unchanged == 5
    assert r.hashed == 0  # 크기·수정 시각이 같으면 해시도 안 함


def test_only_changed_file_is_reprocessed(conn, src: Path) -> None:
    """PRD 완료 기준 3: 추가·수정·삭제한 파일만 처리된다."""
    sync(conn, (src,))
    conn.execute("UPDATE files SET status='done'")
    conn.commit()

    make_pdf(src / "a.pdf", "A 수정본")  # 수정
    _bump_mtime(src / "a.pdf")
    make_pdf(src / "new.pdf", "신규")  # 추가
    (src / "d.png").unlink()  # 삭제
    r = sync(conn, (src,))

    assert (r.new, r.changed, r.deleted) == (1, 1, 1)
    s = statuses(conn)
    assert s["a.pdf"] == "pending" and s["new.pdf"] == "pending" and s["d.png"] == "deleted"
    assert [k for k, v in s.items() if v == "pending"] == ["a.pdf", "new.pdf"]
    version = conn.execute("SELECT content_version FROM files WHERE rel_path='a.pdf'").fetchone()
    assert version[0] == 2


def test_touch_without_content_change_is_not_reprocessed(conn, src: Path) -> None:
    sync(conn, (src,))
    conn.execute("UPDATE files SET status='done'")
    conn.commit()
    _bump_mtime(src / "a.pdf")
    r = sync(conn, (src,))
    assert r.hashed == 1 and r.unchanged == 5 and r.changed == 0
    assert statuses(conn)["a.pdf"] == "done"


def test_move_and_rename_keep_identity(conn, src: Path) -> None:
    sync(conn, (src,))
    conn.execute("UPDATE files SET status='done'")
    conn.commit()
    old_id = conn.execute("SELECT id FROM files WHERE rel_path='a.pdf'").fetchone()[0]
    (src / "이동됨").mkdir()
    (src / "a.pdf").rename(src / "이동됨" / "이름변경.pdf")
    r = sync(conn, (src,))
    assert r.moved == 1 and r.new == 0 and r.deleted == 0
    row = conn.execute(
        "SELECT id, status FROM files WHERE rel_path='이동됨/이름변경.pdf'"
    ).fetchone()
    assert row == (old_id, "done")


def test_duplicates_processed_once(conn, src: Path) -> None:
    make_pdf(src / "사본.pdf", "A")  # a.pdf와 같은 내용
    r = sync(conn, (src,))
    assert r.duplicates == 1
    s = statuses(conn)
    assert s["사본.pdf"] == "duplicate" and s["a.pdf"] == "pending"

    # 대표 파일이 지워지면 사본이 대표로 승격되어 처리된다
    (src / "a.pdf").unlink()
    sync(conn, (src,))
    s = statuses(conn)
    assert s["a.pdf"] == "deleted" and s["사본.pdf"] == "pending"


def test_unrecognized_file_reported_as_failed(conn, src: Path) -> None:
    (src / "깨짐.pdf").write_bytes(b"not a pdf at all")
    r = sync(conn, (src,))
    assert r.unrecognized == 1
    row = conn.execute("SELECT status, error FROM files WHERE rel_path='깨짐.pdf'").fetchone()
    assert row[0] == "failed" and "형식 판별 실패" in row[1]


def test_reappeared_file_is_processed_again(conn, src: Path) -> None:
    sync(conn, (src,))
    data = (src / "d.png").read_bytes()
    (src / "d.png").unlink()
    sync(conn, (src,))
    (src / "d.png").write_bytes(data)
    sync(conn, (src,))
    assert statuses(conn)["d.png"] == "pending"


# ───────── 작업 큐 ─────────


def test_process_all_and_one_failure_does_not_stop(conn, src: Path) -> None:
    sync(conn, (src,))
    seen = []

    def handler(job):
        seen.append(job.path.name)
        if job.path.name == "b.hwpx":
            raise PermanentError("암호 문서")

    r = process_pending(conn, handler)
    assert r.done == 4 and r.failed == 1
    assert len(seen) == 5
    row = conn.execute("SELECT status, error FROM files WHERE rel_path='하위/b.hwpx'").fetchone()
    assert row == ("failed", "PermanentError: 암호 문서")


def test_transient_errors_retry_then_fail(conn, src: Path) -> None:
    sync(conn, (src,))
    calls = {"n": 0}

    def handler(job):
        if job.path.name == "a.pdf":
            calls["n"] += 1
            raise OSError("일시 오류")

    process_pending(conn, handler)
    assert calls["n"] == MAX_ATTEMPTS
    row = conn.execute("SELECT status, error FROM files WHERE rel_path='a.pdf'").fetchone()
    assert row == ("failed", "OSError")  # 예외 메시지(원문 포함 가능)는 저장하지 않음


def test_resume_after_crash(conn, src: Path, tmp_path: Path) -> None:
    """PRD 완료 기준 4: 처리 도중 종료돼도 다시 실행하면 이어서 처리한다."""
    sync(conn, (src,))
    first = claim_next(conn)
    mark_done(conn, first)
    crashed = claim_next(conn)  # 처리 중 프로세스가 죽었다고 가정 (mark 없음)
    assert crashed is not None
    conn.close()

    c2 = _open(tmp_path)  # 재시작
    try:
        processed = []
        process_pending(c2, lambda job: processed.append(job.id))
        assert crashed.id in processed  # 중단된 작업이 다시 처리됨
        assert first.id not in processed  # 끝난 작업은 다시 안 함
        assert set(dict(c2.execute("SELECT id, status FROM files")).values()) == {"done"}
    finally:
        c2.close()


def test_recover_gives_up_after_max_attempts(conn, src: Path) -> None:
    sync(conn, (src,))
    conn.execute(
        "UPDATE files SET status='running', attempts=? WHERE rel_path='a.pdf'", (MAX_ATTEMPTS,)
    )
    conn.commit()
    recover(conn)
    assert statuses(conn)["a.pdf"] == "failed"


# ───────── 원본 불변 ─────────


def test_source_folder_untouched(conn, src: Path) -> None:
    before = _snapshot(src)
    sync(conn, (src,))
    process_pending(conn, lambda job: job.path.read_bytes())
    sync(conn, (src,))
    assert _snapshot(src) == before


def test_sync_ignores_other_roots_for_deletion(conn, src: Path, tmp_path: Path) -> None:
    other = tmp_path / "다른원본"
    other.mkdir()
    make_pdf(other / "z.pdf", "Z")
    sync(conn, (src, other))
    r = sync(conn, (src,))  # 설정에서 폴더 하나를 뺀 경우 대량 삭제하지 않음
    assert r.deleted == 0
    assert statuses(conn)["z.pdf"] == "pending"


def test_hash_only_computed_when_needed(conn, src: Path, monkeypatch) -> None:
    calls = []
    real = catalog_mod.sha256_file
    monkeypatch.setattr(catalog_mod, "sha256_file", lambda p: calls.append(p) or real(p))
    sync(conn, (src,))
    assert len(calls) == 5
    calls.clear()
    sync(conn, (src,))
    assert calls == []
