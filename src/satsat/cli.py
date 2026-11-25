"""운영 명령.

  python -m satsat.cli index          # 탐색 → 대기 파일 변환·추출·토큰 (재실행하면 이어서)
  python -m satsat.cli status         # 상태별·실패 사유별·품질 표시별 건수
  python -m satsat.cli status --paths # 파일 경로까지 (화면에만, 로그에 남기지 말 것)
  python -m satsat.cli embed --model bge-m3   # 텍스트 벡터 (Ollama, 재실행하면 이어서)

설정은 환경 변수(SATSAT_DATA_DIR, SATSAT_SOURCE_DIRS)에서 읽고, 명령 인자로 덮어쓸 수 있다.
진행 출력에는 숫자만 쓴다 (SECURITY.md 5절: 파일명·원문 금지).
"""

from __future__ import annotations

import argparse
import os
import signal
import sys
import time
from collections import Counter
from pathlib import Path

import sqlcipher3

from satsat.config import Settings, load_settings
from satsat.convert import pipeline as convert_pl
from satsat.index import KoreanTokenizer
from satsat.ingest import catalog
from satsat.ingest.queue import FileJob, process_pending
from satsat.pipeline import make_handler
from satsat.security.keys import WindowsCredentialKeyProvider
from satsat.store.storage import Storage


def _settings(args: argparse.Namespace) -> Settings:
    env = dict(os.environ)
    if args.data_dir:
        env["SATSAT_DATA_DIR"] = str(args.data_dir)
    if args.source:
        env["SATSAT_SOURCE_DIRS"] = os.pathsep.join(str(p) for p in args.source)
    return load_settings(env)


def open_storage(settings: Settings) -> Storage:
    """운영 저장소: 키는 Windows 자격 증명 관리자 (keycli init으로 만든 것)."""
    return Storage(settings.data_dir, WindowsCredentialKeyProvider())


def _fmt_secs(s: float) -> str:
    s = int(s)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def cmd_index(st: Storage, settings: Settings) -> None:
    if not settings.source_dirs:
        sys.exit("원본 폴더(SATSAT_SOURCE_DIRS 또는 --source)를 지정하세요.")
    conn = st.connect()
    t0 = time.perf_counter()
    rep = catalog.sync(conn, settings.source_dirs)
    print(
        f"탐색: 신규 {rep.new} · 변경 {rep.changed} · 그대로 {rep.unchanged} · 이동 {rep.moved} · "
        f"삭제 {rep.deleted} · 중복 {rep.duplicates} · 미지원 {rep.unrecognized} "
        f"({time.perf_counter() - t0:.0f}초)",
        flush=True,
    )
    total = conn.execute(
        "SELECT COUNT(*) FROM files WHERE status IN ('pending','running')"
    ).fetchone()[0]
    print(f"처리 대상 {total}건", flush=True)

    stop = {"flag": False}

    def _on_signal(_sig: int, _frame: object) -> None:
        stop["flag"] = True
        print("중지 요청 — 지금 파일을 끝내고 멈춥니다.", flush=True)

    signal.signal(signal.SIGINT, _on_signal)
    signal.signal(signal.SIGTERM, _on_signal)

    counts: Counter[str] = Counter()
    start = time.perf_counter()
    last_print = 0.0

    def _progress(job: FileJob, outcome: str) -> None:
        nonlocal last_print
        counts[outcome] += 1
        finished = counts["done"] + counts["failed"]
        now = time.perf_counter()
        if now - last_print < 30 and finished < total:
            return
        last_print = now
        elapsed = now - start
        rate = elapsed / finished if finished else 0.0
        eta = rate * max(total - finished, 0)
        print(
            f"[{finished}/{total}] 완료 {counts['done']} · 실패 {counts['failed']} · "
            f"재시도 {counts['retry']} · 경과 {_fmt_secs(elapsed)} · 남은 예상 {_fmt_secs(eta)} "
            f"(마지막 문서 ID {job.id})",
            flush=True,
        )

    handler = make_handler(st, conn, convert_pl.Converters(st), KoreanTokenizer())
    report = process_pending(conn, handler, should_stop=lambda: stop["flag"], on_progress=_progress)
    print(
        f"끝: 완료 {report.done} · 실패 {report.failed} · 재시도 대기 {report.retried} · "
        f"경과 {_fmt_secs(time.perf_counter() - start)}",
        flush=True,
    )
    conn.close()


def cmd_embed(st: Storage, key: str) -> None:
    from satsat.index.vectors import update_vectors
    from satsat.models import make_embedder

    embedder = make_embedder(key)
    print(f"임베딩 {embedder.model_id} (버전 {embedder.version}, {embedder.dim}차원)", flush=True)
    conn = st.connect()
    stop = {"flag": False}

    def _on_signal(_sig: int, _frame: object) -> None:
        stop["flag"] = True
        print("중지 요청 — 지금 문서를 끝내고 멈춥니다.", flush=True)

    signal.signal(signal.SIGINT, _on_signal)
    start = time.perf_counter()
    last = 0.0

    def _progress(done: int, total: int) -> None:
        nonlocal last
        now = time.perf_counter()
        if now - last < 30 and done < total:
            return
        last = now
        eta = (now - start) / done * (total - done)
        print(
            f"[{done}/{total}] 경과 {_fmt_secs(now - start)} · 남은 예상 {_fmt_secs(eta)}",
            flush=True,
        )

    n = update_vectors(st, conn, embedder, key, should_stop=lambda: stop["flag"], on_doc=_progress)
    print(f"끝: 문서 {n}건 임베딩 · 경과 {_fmt_secs(time.perf_counter() - start)}", flush=True)
    conn.close()


def cmd_status(st: Storage, show_paths: bool) -> None:
    conn = st.connect()
    catalog.ensure_schema(conn)
    by_status = dict(conn.execute("SELECT status, COUNT(*) FROM files GROUP BY status").fetchall())
    print("상태별: " + " · ".join(f"{k} {v}" for k, v in sorted(by_status.items())))
    pages = _count(conn, "pages")
    chunks = _count(conn, "chunks")
    print(f"페이지 {pages} · 청크 {chunks}")

    failures = convert_pl.list_failures(conn)
    reasons = Counter((f.error or "").split(":")[0] for f in failures)
    if reasons:
        print("실패 사유별: " + " · ".join(f"{k} {v}" for k, v in reasons.most_common()))
    quality = convert_pl.list_quality_issues(conn)
    flags = Counter(flag for q in quality for flag in q.flags)
    if flags:
        print("품질 표시별: " + " · ".join(f"{k} {v}" for k, v in flags.most_common()))
    if show_paths:
        for f in failures:
            print(f"  실패 [{f.file_id}] {f.rel_path} — {f.error}")
        for q in quality:
            print(f"  품질 [{q.file_id}] {q.rel_path} — {', '.join(q.flags)}")
    conn.close()


def _count(conn: sqlcipher3.Connection, table: str) -> int:
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] if exists else 0


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="샅샅 운영 명령")
    ap.add_argument("--data-dir", type=Path)
    ap.add_argument("--source", type=Path, action="append", help="원본 폴더 (여러 번 지정 가능)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("index")
    s = sub.add_parser("status")
    s.add_argument("--paths", action="store_true", help="실패·품질 의심 파일 경로 표시")
    e = sub.add_parser("embed")
    e.add_argument("--model", required=True, help="임베딩 키 (satsat.models.EMBEDDERS)")
    args = ap.parse_args(argv)

    settings = _settings(args)
    st = open_storage(settings)
    if args.cmd == "index":
        cmd_index(st, settings)
    elif args.cmd == "embed":
        cmd_embed(st, args.model)
    else:
        cmd_status(st, args.paths)


if __name__ == "__main__":
    main()
