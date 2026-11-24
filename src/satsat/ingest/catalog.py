"""파일 목록 동기화: 신규·변경·삭제·이동·중복 판정 (ARCHITECTURE 5절 1단계).

- 경로·크기·수정 시각이 같으면 해시를 다시 계산하지 않는다.
- 내용(SHA-256)이 같으면 재처리하지 않는다 (수정 시각만 바뀐 경우, 이동·이름 변경 포함).
- 같은 내용의 파일이 여러 개면 하나만 처리하고 나머지는 중복으로 표시한다.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path

import sqlcipher3

from satsat.ingest.formats import detect_format
from satsat.ingest.scanner import FileEntry, ScanStats, scan, sha256_file

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    id          INTEGER PRIMARY KEY,
    source_root TEXT NOT NULL,
    rel_path    TEXT NOT NULL,
    size        INTEGER NOT NULL,
    mtime_ns    INTEGER NOT NULL,
    sha256      TEXT,
    format      TEXT,
    flags       TEXT NOT NULL DEFAULT '[]',
    status      TEXT NOT NULL,      -- pending | running | done | failed | duplicate | deleted
    duplicate_of INTEGER REFERENCES files(id),
    content_version INTEGER NOT NULL DEFAULT 1,
    attempts    INTEGER NOT NULL DEFAULT 0,
    error       TEXT,
    updated_at  REAL NOT NULL,
    UNIQUE (source_root, rel_path)
);
CREATE INDEX IF NOT EXISTS files_status ON files(status);
CREATE INDEX IF NOT EXISTS files_sha ON files(sha256);
"""

ACTIVE = ("pending", "running", "done", "failed")


@dataclass
class SyncReport:
    new: int = 0
    changed: int = 0
    unchanged: int = 0
    moved: int = 0
    deleted: int = 0
    duplicates: int = 0
    unrecognized: int = 0
    hashed: int = 0
    scan: ScanStats = field(default_factory=ScanStats)


def ensure_schema(conn: sqlcipher3.Connection) -> None:
    conn.executescript(SCHEMA)


def _canonical_for(conn: sqlcipher3.Connection, sha: str, exclude_id: int | None) -> int | None:
    row = conn.execute(
        "SELECT id FROM files WHERE sha256=? AND status IN (?,?,?,?) AND id IS NOT ? "
        "ORDER BY id LIMIT 1",
        (sha, *ACTIVE, exclude_id),
    ).fetchone()
    return row[0] if row else None


def sync(conn: sqlcipher3.Connection, roots: tuple[Path, ...]) -> SyncReport:
    """원본 폴더와 DB의 파일 목록을 맞춘다. 처리할 파일은 status='pending'."""
    ensure_schema(conn)
    report = SyncReport()
    now = time.time()
    root_keys = tuple(str(r.resolve()) for r in roots)
    seen: set[int] = set()
    fresh: list[tuple[FileEntry, str]] = []  # (항목, 해시) — 이동 판정 후 신규 등록

    existing = {
        (r[1], r[2]): r
        for r in conn.execute(
            "SELECT id, source_root, rel_path, size, mtime_ns, sha256, status FROM files"
        )
    }

    with conn:
        for entry in scan(roots, report.scan):
            key = (str(entry.root), entry.rel_path)
            row = existing.get(key)
            if row and row[6] != "deleted" and row[3] == entry.size and row[4] == entry.mtime_ns:
                seen.add(row[0])
                report.unchanged += 1
                continue
            sha = sha256_file(entry.path)
            report.hashed += 1
            if row and row[6] != "deleted" and row[5] == sha:
                conn.execute(
                    "UPDATE files SET size=?, mtime_ns=?, updated_at=? WHERE id=?",
                    (entry.size, entry.mtime_ns, now, row[0]),
                )
                seen.add(row[0])
                report.unchanged += 1
                continue
            if row:  # 내용이 바뀌었거나, 삭제됐던 경로에 파일이 다시 생김
                seen.add(row[0])
                report.changed += 1
                _register_content(conn, row[0], entry, sha, now, report, changed=True)
                continue
            fresh.append((entry, sha))

        # 사라진 파일 (현재 설정된 원본 폴더 안에서만 판정 — 설정 실수로 대량 삭제 방지)
        missing: dict[int, str] = {
            r[0]: r[1]
            for r in conn.execute(
                "SELECT id, sha256, source_root FROM files WHERE status != 'deleted'"
            )
            if r[0] not in seen and r[2] in root_keys
        }
        by_sha: dict[str, list[int]] = {}
        for fid, sha in missing.items():
            by_sha.setdefault(sha, []).append(fid)

        for entry, sha in fresh:
            # 같은 내용이 사라진 자리에서 새 위치로 옮겨졌으면 이동 (재처리 없음)
            moved_from = by_sha.get(sha)
            if moved_from:
                fid = moved_from.pop(0)
                conn.execute(
                    "UPDATE files SET source_root=?, rel_path=?, size=?, mtime_ns=?, updated_at=? "
                    "WHERE id=?",
                    (str(entry.root), entry.rel_path, entry.size, entry.mtime_ns, now, fid),
                )
                missing.pop(fid)
                seen.add(fid)
                report.moved += 1
                continue
            fid = conn.execute(
                "INSERT INTO files(source_root, rel_path, size, mtime_ns, status, updated_at) "
                "VALUES (?,?,?,?, 'pending', ?)",
                (str(entry.root), entry.rel_path, entry.size, entry.mtime_ns, now),
            ).lastrowid
            report.new += 1
            _register_content(conn, fid, entry, sha, now, report, changed=False)
            seen.add(fid)

        for fid in missing:
            conn.execute("UPDATE files SET status='deleted', updated_at=? WHERE id=?", (now, fid))
            report.deleted += 1
            _promote_duplicate(conn, fid, now)
    return report


def _register_content(
    conn: sqlcipher3.Connection,
    fid: int,
    entry: FileEntry,
    sha: str,
    now: float,
    report: SyncReport,
    *,
    changed: bool,
) -> None:
    detected = detect_format(entry.path)
    flags = list(detected.flags)
    canonical = _canonical_for(conn, sha, fid)
    if detected.format is None:
        status, error = "failed", f"형식 판별 실패: {detected.reason}"
        report.unrecognized += 1
    elif canonical is not None:
        status, error = "duplicate", None
        report.duplicates += 1
    else:
        status, error = "pending", None
    conn.execute(
        "UPDATE files SET size=?, mtime_ns=?, sha256=?, format=?, flags=?, status=?, "
        "duplicate_of=?, error=?, attempts=0, updated_at=?, "
        "content_version = content_version + ? WHERE id=?",
        (
            entry.size, entry.mtime_ns, sha, detected.format, json.dumps(flags), status,
            canonical if status == "duplicate" else None, error, now, 1 if changed else 0, fid,
        ),
    )  # fmt: skip
    if changed:
        _promote_duplicate(conn, fid, now)


def _promote_duplicate(conn: sqlcipher3.Connection, fid: int, now: float) -> None:
    """대표 파일이 사라지거나 바뀌면 그 중복 중 하나를 새 대표로 올린다."""
    dups = conn.execute(
        "SELECT id FROM files WHERE duplicate_of=? AND status='duplicate' ORDER BY id", (fid,)
    ).fetchall()
    if not dups:
        return
    head = dups[0][0]
    conn.execute(
        "UPDATE files SET status='pending', duplicate_of=NULL, updated_at=? WHERE id=?",
        (now, head),
    )
    conn.execute(
        "UPDATE files SET duplicate_of=? WHERE duplicate_of=? AND status='duplicate'", (head, fid)
    )
