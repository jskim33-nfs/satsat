"""운영 명령.

  python -m satsat.cli index          # 탐색 → 대기 파일 변환·추출·토큰 (재실행하면 이어서)
  python -m satsat.cli status         # 상태별·실패 사유별·품질 표시별 건수
  python -m satsat.cli status --paths # 파일 경로까지 (화면에만, 로그에 남기지 말 것)
  python -m satsat.cli embed --model qwen3-embedding-4b  # 텍스트 벡터 (Ollama, 재실행하면 이어서)
      검색에 쓰는 모델(SATSAT_EMBEDDER)만 갱신한다. bge-m3 등 비교용 색인은 비교할 때만 (D-22 보완).
  python -m satsat.cli ocr            # 글자 레이어 없는 쪽 판독 (gemma4 + Windows OCR 교차 확인)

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
from satsat.extract.ocr import DEFAULT_OCR_MODEL
from satsat.index import KoreanTokenizer
from satsat.ingest import catalog
from satsat.ingest.queue import FileJob, process_pending
from satsat.pipeline import make_handler, reextract_stale
from satsat.security.keys import WindowsCredentialKeyProvider
from satsat.store.storage import Storage


def _settings(args: argparse.Namespace) -> Settings:
    env = dict(os.environ)
    if args.data_dir:
        env["SATSAT_DATA_DIR"] = str(args.data_dir)
    if args.source:
        env["SATSAT_SOURCE_DIRS"] = os.pathsep.join(str(p) for p in args.source)
    if getattr(args, "embedder", None):
        env["SATSAT_EMBEDDER"] = args.embedder
    if getattr(args, "pack", None):
        env["SATSAT_DOMAIN_PACK"] = args.pack
    return load_settings(env)


def open_storage(settings: Settings) -> Storage:
    """운영 저장소: 키는 Windows 자격 증명 관리자 (keycli init으로 만든 것)."""
    return Storage(settings.data_dir, WindowsCredentialKeyProvider())


def _embed_hint(settings: Settings) -> str:
    """임베딩 갱신 안내: 검색에 쓰는 모델 하나만 (비교용 bge-m3 등은 비교할 때만 갱신)."""
    return f"'embed --model {settings.embedder or '<SATSAT_EMBEDDER>'}'"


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

    tokenizer = KoreanTokenizer()
    handler = make_handler(st, conn, convert_pl.Converters(st), tokenizer)
    report = process_pending(conn, handler, should_stop=lambda: stop["flag"], on_progress=_progress)
    redone, refailed = reextract_stale(st, conn, tokenizer, should_stop=lambda: stop["flag"])
    if redone or refailed:
        hint = _embed_hint(settings)
        print(f"추출 규칙 변경으로 다시 추출: {redone}건 · 실패 {refailed}건 ({hint} 필요)")
    if not stop["flag"]:
        refresh_groups(conn, settings)
    print(
        f"끝: 완료 {report.done} · 실패 {report.failed} · 재시도 대기 {report.retried} · "
        f"경과 {_fmt_secs(time.perf_counter() - start)}",
        flush=True,
    )
    conn.close()


def refresh_groups(conn: sqlcipher3.Connection, settings: Settings) -> None:
    """유사 중복 묶음 갱신 (토큰이 바뀐 문서만 서명을 다시 계산하고 묶음은 전체 재구성)."""
    from satsat.domain import load_pack
    from satsat.index.neardup import rebuild_groups, update_signatures

    pack = load_pack(settings.domains_dir, settings.domain_pack)
    n = update_signatures(conn)
    rep = rebuild_groups(conn, pack.doc_code)
    print(f"유사 중복: 서명 {n}건 갱신 · 묶음 {rep.groups}개 (문서 {rep.grouped_docs}건)")


def cmd_variants(st: Storage, settings: Settings, args: argparse.Namespace) -> None:
    """표기 변형 사전 후보: 자료 안에서 표기 규칙으로 짝이 되는 낱말 (사전에 이미 있는 짝 제외).

    낱말과 횟수만 화면에 (문장·문서 내용은 출력하지 않음). 맞는 짝만 사람이 용어 사전에 넣는다."""
    from satsat.domain import load_pack
    from satsat.domain.models import normalize_surface
    from satsat.search.variants import corpus_words, variant_pairs

    pack = load_pack(settings.domains_dir, settings.domain_pack)
    same: dict[str, str] = {}
    for t in pack.glossary.terms:
        for s in t.surfaces():
            same[normalize_surface(s)] = t.canonical
    conn = st.connect()
    pairs = variant_pairs(corpus_words(conn), min_count=args.min_count)
    conn.close()
    shown = 0
    for a, n, b, m in pairs:
        ka, kb = normalize_surface(a), normalize_surface(b)
        if ka in same and same.get(ka) == same.get(kb):
            continue  # 이미 사전에서 같은 용어
        print(f"{a} ({n})  ↔  {b} ({m})")
        shown += 1
        if shown >= args.limit:
            break
    print(f"\n후보 {shown}쌍 (전체 {len(pairs)}쌍 중, 사전에 이미 있는 짝 제외)")


def cmd_dups(st: Storage, settings: Settings, args: argparse.Namespace) -> None:
    """유사 중복 묶음 보기·풀기. 파일 이름은 화면에만 (로그에 남기지 않음)."""
    from pathlib import PureWindowsPath

    from satsat.index.neardup import load_groups, split_pair

    conn = st.connect()
    if args.split:
        a, b = args.split
        known = {r[0] for r in conn.execute("SELECT sha256 FROM files WHERE status='done'")}
        if a not in known or b not in known:
            sys.exit("색인된 문서 ID(sha256 전체)를 두 개 주세요.")
        split_pair(conn, a, b)
        print("두 문서를 '같은 문서 아님'으로 기록했습니다.")
    refresh_groups(conn, settings)
    names = dict(
        conn.execute("SELECT sha256, MIN(rel_path) FROM files WHERE status='done' GROUP BY sha256")
    )
    groups: dict[str, list[str]] = {}
    for sha, gid in load_groups(conn).items():
        groups.setdefault(gid, []).append(sha)
    for gid, members in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        print(f"\n[{len(members)}개] 묶음 {gid[:8]}")
        for sha in sorted(members):
            print(f"  {sha}  {PureWindowsPath(names.get(sha, '')).name}")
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

    stats: dict[str, int] = {}
    n = update_vectors(
        st, conn, embedder, key, should_stop=lambda: stop["flag"], on_doc=_progress,
        stats_out=stats,
    )  # fmt: skip
    print(
        f"끝: 문서 {n}건 갱신 (청크 새로 계산 {stats.get('embedded', 0)} · "
        f"다시 씀 {stats.get('reused', 0)}) · 경과 {_fmt_secs(time.perf_counter() - start)}",
        flush=True,
    )
    conn.close()


def cmd_ocr(st: Storage, settings: Settings, args: argparse.Namespace) -> None:
    from satsat.extract.ocr import OcrError, VlmOcr, WindowsOcr
    from satsat.extract.ocrjob import ocr_pages, pending_pages, refresh_checks
    from satsat.index.lexical import update_tokens
    from satsat.models import OllamaClient
    from satsat.models.base import ModelError

    client = OllamaClient(timeout=900)
    try:
        version = client.model_digest(args.model)  # 모델이 없거나 서버가 꺼져 있으면 여기서 멈춘다
    except ModelError as e:
        sys.exit(str(e))
    primary = VlmOcr(args.model, client=client)
    check = None if args.no_check else WindowsOcr(st)
    conn = st.connect()
    fixed = refresh_checks(st, conn, check)
    if fixed:
        print(f"기존 판독 {fixed}쪽의 교차 확인·표시를 다시 매겼습니다.", flush=True)
    total = len(pending_pages(conn))
    if args.limit is not None:
        total = min(total, args.limit)
    print(
        f"OCR 대상 {total}쪽 · 주 엔진 {primary.name} (버전 {version}) · "
        f"교차 확인 {check.name if check else '없음'}",
        flush=True,
    )
    stop = {"flag": False}

    def _on_signal(_sig: int, _frame: object) -> None:
        stop["flag"] = True
        print("중지 요청 — 지금 쪽을 끝내고 멈춥니다.", flush=True)

    signal.signal(signal.SIGINT, _on_signal)
    tok = KoreanTokenizer()
    start = time.perf_counter()
    last = 0.0

    def _progress(n: int, of: int) -> None:
        nonlocal last
        now = time.perf_counter()
        if now - last < 30 and n < of:
            return
        last = now
        eta = (now - start) / n * (of - n)
        print(f"[{n}/{of}] 경과 {_fmt_secs(now - start)} · 남은 예상 {_fmt_secs(eta)}", flush=True)

    try:
        rep = ocr_pages(
            st, conn, primary, version, check,
            limit=args.limit,
            after_doc=lambda sha: update_tokens(conn, tok, sha=sha),
            should_stop=lambda: stop["flag"],
            on_page=_progress,
        )  # fmt: skip
    except OcrError as e:
        conn.close()
        sys.exit(f"{e} 판독한 쪽은 저장됐으니 다시 실행하면 이어서 합니다.")
    print(
        f"끝: {rep.done}쪽 판독 · 실패 {rep.failed} · 일치도 낮음 {rep.low_agreement} · "
        f"문서 {len(rep.docs)}건 · 경과 {_fmt_secs(time.perf_counter() - start)}",
        flush=True,
    )
    if rep.docs:
        refresh_groups(conn, settings)
        print("벡터 검색에 반영하려면 embed 명령을 다시 실행하고 웹 서버를 다시 시작하세요.")
    conn.close()


def cmd_figures(st: Storage, settings: Settings, args: argparse.Namespace) -> None:
    """그림·도표 설명 (쪽당 수 초). 재실행하면 이어서. Ctrl+C면 지금 쪽까지 저장하고 멈춤."""
    from satsat.extract.figures import describe_pages, fig_summary
    from satsat.index.lexical import update_tokens
    from satsat.index.neardup import load_groups
    from satsat.models import make_chat
    from satsat.models.base import ModelError

    conn = st.connect()
    chat = make_chat(settings, f"ollama:{args.model}")
    tok = KoreanTokenizer()
    stop = {"flag": False}

    def _on_signal(_sig: int, _frame: object) -> None:
        stop["flag"] = True
        print("중지 요청 — 지금 쪽까지 저장하고 멈춥니다.", flush=True)

    signal.signal(signal.SIGINT, _on_signal)
    start = time.perf_counter()
    last = 0.0

    def _progress(n: int, of: int) -> None:
        nonlocal last
        now = time.perf_counter()
        if now - last < 30 and n < of:
            return
        last = now
        eta = (now - start) / n * (of - n)
        print(f"[{n}/{of}] 경과 {_fmt_secs(now - start)} · 남은 예상 {_fmt_secs(eta)}", flush=True)

    print("대상 쪽을 고르는 중… (그림 면적 계산, 1~2분)", flush=True)
    try:
        rep = describe_pages(
            st, conn, chat,
            group_of=load_groups(conn),
            limit=args.limit,
            after_doc=lambda sha: update_tokens(conn, tok, sha=sha),
            should_stop=lambda: stop["flag"],
            on_page=_progress,
        )  # fmt: skip
    except ModelError as e:
        conn.close()
        sys.exit(
            f"모델 오류가 이어져 멈췄습니다 ({type(e).__name__}). 다시 실행하면 이어서 합니다."
        )
    s = fig_summary(conn)
    print(
        f"끝: 이번 {rep.done}쪽 (설명 {rep.described} · 실패 {rep.failed}) · "
        f"문서 {len(rep.docs)}건 · 누적 {s['done']}쪽 중 설명 {s['described']} · "
        f"경과 {_fmt_secs(time.perf_counter() - start)}",
        flush=True,
    )
    if rep.docs:
        refresh_groups(conn, settings)
        print(f"검색에 반영하려면 {_embed_hint(settings)} 실행하고 웹 서버를 다시 시작하세요.")
    conn.close()


def cmd_status(st: Storage, show_paths: bool) -> None:
    conn = st.connect()
    catalog.ensure_schema(conn)
    by_status = dict(conn.execute("SELECT status, COUNT(*) FROM files GROUP BY status").fetchall())
    print("상태별: " + " · ".join(f"{k} {v}" for k, v in sorted(by_status.items())))
    pages = _count(conn, "pages")
    chunks = _count(conn, "chunks")
    print(f"페이지 {pages} · 청크 {chunks}")
    if _count(conn, "page_texts"):
        from satsat.extract.ocrjob import ocr_summary

        o = ocr_summary(conn)
        print(f"OCR: 판독 {o['done']} / 대상 {o['target']}쪽 · 일치도 낮음 {o['low_agreement']}")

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


def _ask_password() -> str:
    import getpass

    from satsat.security.auth import MIN_PASSWORD

    first = getpass.getpass(f"비밀번호({MIN_PASSWORD}자 이상): ")
    if first != getpass.getpass("한 번 더 입력: "):
        sys.exit("비밀번호가 서로 다릅니다.")
    return first


def cmd_user(st: Storage, args: argparse.Namespace) -> None:
    from satsat.security import auth

    conn = st.connect()
    auth.ensure_schema(conn)
    try:
        if args.user_cmd == "add":
            auth.add_user(conn, args.name, _ask_password(), admin=args.admin)
            print(f"계정을 만들었습니다{' (관리자)' if args.admin else ''}.")
        elif args.user_cmd == "passwd":
            auth.set_password(conn, args.name, _ask_password())
            print("비밀번호를 바꿨습니다. 기존 로그인은 끊겼습니다.")
        elif args.user_cmd in ("disable", "enable"):
            auth.set_disabled(conn, args.name, args.user_cmd == "disable")
            print("바꿨습니다.")
        else:
            for name, admin, disabled in conn.execute(
                "SELECT username, is_admin, disabled FROM users ORDER BY username"
            ):
                print(f"{name}{' 관리자' if admin else ''}{' (사용 중지)' if disabled else ''}")
    except ValueError as e:
        sys.exit(str(e))
    finally:
        conn.close()


def cmd_token(st: Storage, args: argparse.Namespace) -> None:
    """서비스 토큰 (D-45): 다른 프로그램(PREP 등)이 API를 부를 때. 원문은 발급 때 한 번만 보인다."""
    from satsat.security import auth

    conn = st.connect()
    auth.ensure_schema(conn)
    try:
        if args.token_cmd == "issue":
            token = auth.issue_service_token(conn, args.name)
            print("서비스 토큰 (다시 볼 수 없습니다. 그 프로그램의 .env에만 넣으세요):")
            print(token)
        elif args.token_cmd == "revoke":
            auth.revoke_service_token(conn, args.name)
            print("폐기했습니다.")
        else:
            for name, _created, revoked, used in auth.list_service_tokens(conn):
                when = time.strftime("%Y-%m-%d %H:%M", time.localtime(used)) if used else "없음"
                print(f"{name}{' (폐기됨)' if revoked else ''} · 마지막 사용 {when}")
    except ValueError as e:
        sys.exit(str(e))
    finally:
        conn.close()


def cmd_sources(st: Storage, settings: Settings, full: bool = False) -> None:
    """팩의 외부 자료(리콜 등)를 받아 암호화 DB에 넣는다 (D-06). 질의어는 보내지 않는다.
    출력은 건수·사유뿐. 하나라도 실패하면 예외(갱신 기록에 '실패'로 남음)."""
    from satsat.domain import load_pack
    from satsat.sources import SourceError, load_sources
    from satsat.sources import store as ext_store

    pack = load_pack(settings.domains_dir, settings.domain_pack)
    if not pack.sources:
        print("이 팩에는 연결된 외부 자료가 없습니다.", flush=True)
        return
    conn = st.connect()
    failed = []
    try:
        for info in load_sources(pack.root, pack.sources):
            if info.source is None:
                failed.append(info.name)
                print(f"{info.name}: 커넥터를 불러오지 못했습니다 ({info.error})", flush=True)
                continue
            try:
                n = ext_store.sync_source(conn, info.source, full=full)
            except SourceError as e:
                failed.append(info.name)
                print(f"{info.label or info.name}: 동기화 실패 — {e}", flush=True)
                continue
            total = ext_store.status(conn, info.name)["records"]
            print(f"{info.label or info.name}: 받은 {n}건 · 저장 {total}건", flush=True)
    finally:
        conn.close()
    if failed:
        raise RuntimeError(f"외부 자료 동기화 실패 {len(failed)}건")


def cmd_update(st: Storage, settings: Settings, args: argparse.Namespace) -> None:
    """자료 갱신 한 번 (D-29): 변환·추출 → OCR → 그림 설명 → 임베딩. 바뀐 것만 처리한다.

    매일 밤 작업 스케줄러와 관리 화면 '지금 갱신' 버튼이 이 명령을 부른다. 다른 갱신이 실행 중이면
    시작하지 않는다. 진행은 암호화 DB(update_runs)에 단계·숫자만 기록하고, 웹 서버가 끝난 갱신을
    보고 색인을 다시 읽는다."""
    import dataclasses

    from satsat import updates

    conn = st.connect()
    run_id = updates.start(conn, args.trigger)
    if run_id is None:
        conn.close()
        print("다른 갱신이 실행 중입니다. 끝난 뒤 다시 시도하세요.", flush=True)
        return
    if not settings.source_dirs:  # 웹 서버에서 부른 경우 등: 이미 색인한 원본 폴더 그대로
        roots = [Path(r[0]) for r in conn.execute("SELECT DISTINCT source_root FROM files")]
        settings = dataclasses.replace(settings, source_dirs=tuple(roots))
    key = settings.embedder
    steps: list[updates.Step] = [("index", lambda: cmd_index(st, settings))]
    steps.append(("ocr", lambda: cmd_ocr(st, settings, argparse.Namespace(
        model=args.ocr_model, no_check=False, limit=None))))  # fmt: skip
    if not args.no_figures:
        steps.append(("figures", lambda: cmd_figures(st, settings, argparse.Namespace(
            model=args.figure_model, limit=None))))  # fmt: skip
    if key:
        steps.append(("embed", lambda: cmd_embed(st, key)))
    else:
        print("임베딩 키(SATSAT_EMBEDDER 또는 --embedder)가 없어 의미 검색 색인은 건너뜁니다.")
    from satsat.domain import load_pack

    if load_pack(settings.domains_dir, settings.domain_pack).sources:
        steps.append(("sources", lambda: cmd_sources(st, settings)))  # 리콜 등 (D-06)
    start = time.perf_counter()
    ok = updates.run_steps(conn, run_id, steps)
    print(
        f"갱신 {'완료' if ok else '일부 실패'} · 경과 {_fmt_secs(time.perf_counter() - start)}",
        flush=True,
    )
    conn.close()


def cmd_reconvert(st: Storage, settings: Settings, args: argparse.Namespace) -> None:
    """문서를 변환부터 다시 하게 표시 (--mismatch: 원본과 쪽 수가 다른 문서, --sha: 지정 문서).
    실제 처리는 이어서 'update'(또는 index·ocr·figures·embed)가 한다."""
    conn = st.connect()
    shas = list(args.sha or [])
    if args.mismatch:
        shas += convert_pl.page_mismatch_docs(conn)
    known = {r[0] for r in conn.execute("SELECT sha256 FROM files")}
    unknown = [s for s in shas if s not in known]
    if unknown:
        conn.close()
        sys.exit(f"색인에 없는 문서 ID {len(unknown)}개")
    n = convert_pl.invalidate(conn, sorted(set(shas)))
    conn.close()
    print(
        f"다시 처리할 문서 {len(set(shas))}건 (파일 {n}개) 표시 — 'update'를 실행하세요.",
        flush=True,
    )


def cmd_security_scan(st: Storage, settings: Settings, args: argparse.Namespace) -> None:
    """실제 환경 평문 점검: 실제 문서 조각을 데이터 폴더·임시 폴더에서 찾는다 (조각은 출력 안 함).
    평문이 보인 파일이 있으면 종료 코드 1."""
    import tempfile

    from satsat.security.scan import patterns, sample_phrases, scan

    conn = st.connect()
    phrases = sample_phrases(conn, args.samples)
    roots_in_db = [Path(r[0]) for r in conn.execute("SELECT DISTINCT source_root FROM files")]
    conn.close()
    if not phrases:
        sys.exit("색인된 원문이 없어 점검할 조각을 뽑지 못했습니다.")
    roots = [settings.data_dir, Path(tempfile.gettempdir()), *args.extra]
    skip = [*settings.source_dirs, *roots_in_db]  # 원본 폴더는 원래 평문
    print(
        f"점검: 실제 문서 조각 {len(phrases)}개 × 인코딩 3가지 · 대상 폴더 {len(roots)}곳",
        flush=True,
    )
    start = time.perf_counter()
    last = 0.0

    def _progress(files: int, size: int) -> None:
        nonlocal last
        now = time.perf_counter()
        if now - last >= 30:
            last = now
            print(f"  파일 {files}개 · {size / 1e9:.1f} GB · 경과 {_fmt_secs(now - start)}",
                  flush=True)  # fmt: skip

    rep = scan(roots, patterns(phrases), skip=skip, on_file=_progress)
    print(
        f"끝: 파일 {rep.files}개 · {rep.bytes / 1e9:.1f} GB · 못 읽음 {rep.unreadable} · "
        f"평문 발견 {len(rep.hits)}곳 · 경과 {_fmt_secs(time.perf_counter() - start)}",
        flush=True,
    )
    for h in rep.hits:  # 경로만 (화면 전용, 내용은 출력하지 않음)
        if h in rep.efs:
            print(f"  평문(EFS 보호 — 디스크에는 암호문, 작업이 끝났으면 지울 파일): {h}")
        else:
            print(f"  평문(보호 없음): {h}")
    if rep.hits:
        sys.exit(1)


def cmd_serve(st: Storage, settings: Settings, args: argparse.Namespace) -> None:
    import ipaddress

    import uvicorn

    from satsat.web.app import build_context, create_app

    try:
        loopback = ipaddress.ip_address(args.host).is_loopback
    except ValueError:
        loopback = args.host == "localhost"
    if not loopback and not (args.ssl_certfile and args.ssl_keyfile):
        sys.exit("이 PC 밖으로 열려면 HTTPS 인증서(--ssl-certfile, --ssl-keyfile)가 필요합니다.")
    from satsat.web.app import start_index_watcher

    print("색인을 불러오는 중…", flush=True)
    ctx = build_context(settings, st)
    app = create_app(ctx)
    start_index_watcher(ctx)  # 갱신(매일 밤·관리 화면 버튼)이 끝나면 색인을 다시 읽음
    uvicorn.run(
        app,
        host=args.host,
        port=args.port,
        ssl_certfile=args.ssl_certfile,
        ssl_keyfile=args.ssl_keyfile,
        access_log=False,  # 접속 기록은 감사 로그(암호화 DB)에. 콘솔에 질의어·경로를 찍지 않는다
        server_header=False,
    )


def main(argv: list[str] | None = None) -> None:
    # 창 없이(pythonw, 작업 스케줄러) 실행되면 출력 대상이 없다 → 버림 (진행 기록은 DB에)
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
    ap = argparse.ArgumentParser(description="샅샅 운영 명령")
    ap.add_argument("--data-dir", type=Path)
    ap.add_argument("--source", type=Path, action="append", help="원본 폴더 (여러 번 지정 가능)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("index")
    s = sub.add_parser("status")
    s.add_argument("--paths", action="store_true", help="실패·품질 의심 파일 경로 표시")
    e = sub.add_parser("embed")
    e.add_argument("--model", required=True, help="임베딩 키 (satsat.models.EMBEDDERS)")
    o = sub.add_parser("ocr", help="글자 레이어 없는 쪽 판독 (재실행하면 이어서)")
    o.add_argument("--model", default=DEFAULT_OCR_MODEL, help="Ollama 비전 모델")
    o.add_argument("--no-check", action="store_true", help="Windows OCR 교차 확인 생략")
    o.add_argument("--limit", type=int, help="이번에 처리할 최대 쪽 수")
    u = sub.add_parser("user", help="계정 관리 (사전 발급)")
    usub = u.add_subparsers(dest="user_cmd", required=True)
    ua = usub.add_parser("add")
    ua.add_argument("name")
    ua.add_argument("--admin", action="store_true")
    for name in ("passwd", "disable", "enable"):
        usub.add_parser(name).add_argument("name")
    usub.add_parser("list")
    tk = sub.add_parser("token", help="서비스 토큰 (다른 프로그램의 API 호출용)")
    tsub = tk.add_subparsers(dest="token_cmd", required=True)
    for name in ("issue", "revoke"):
        tsub.add_parser(name).add_argument("name")
    tsub.add_parser("list")
    fg = sub.add_parser("figures", help="그림·도표 설명 (재실행하면 이어서)")
    fg.add_argument("--model", default="gemma4:31b", help="Ollama 비전 모델")
    fg.add_argument("--limit", type=int, help="이번에 처리할 최대 쪽 수")
    dp = sub.add_parser("dups", help="유사 중복 묶음 보기 (다시 계산)")
    dp.add_argument("--split", nargs=2, metavar="SHA", help="두 문서를 '같은 문서 아님'으로")
    vp = sub.add_parser("variants", help="표기 변형 사전 후보 (리프레쉬/리프레시 등)")
    vp.add_argument("--min-count", type=int, default=2, help="두 표기 모두 이 횟수 이상 나온 짝만")
    vp.add_argument("--limit", type=int, default=100)
    up = sub.add_parser(
        "update", help="자료 갱신 한 번: 변환·추출 → OCR → 그림 설명 → 임베딩 → 외부 자료"
    )
    up.add_argument("--trigger", default="manual", choices=("manual", "schedule", "button"))
    up.add_argument("--embedder", help="의미 검색 임베딩 키 (기본: SATSAT_EMBEDDER)")
    up.add_argument("--pack", help="도메인 팩 (기본: SATSAT_DOMAIN_PACK)")
    up.add_argument("--ocr-model", default=DEFAULT_OCR_MODEL)
    up.add_argument("--figure-model", default="gemma4:31b")
    up.add_argument("--no-figures", action="store_true", help="그림 설명 단계 건너뜀")
    xs = sub.add_parser("sources", help="외부 자료(리콜 등) 동기화 — 팩 pack.yaml sources")
    xs.add_argument("--pack", help="도메인 팩 (기본: SATSAT_DOMAIN_PACK)")
    xs.add_argument("--full", action="store_true", help="처음부터 다시 받기")
    rc = sub.add_parser("reconvert", help="문서를 변환부터 다시 하게 표시 (쪽 수 불일치 등)")
    rc.add_argument("--mismatch", action="store_true", help="원본과 쪽 수가 다른 문서 전부")
    rc.add_argument("--sha", action="append", help="문서 ID (sha256)")
    sc = sub.add_parser("security-scan", help="실제 환경 평문 점검 (데이터·임시 폴더)")
    sc.add_argument("--samples", type=int, default=20, help="뽑을 실제 문서 조각 수")
    sc.add_argument("--extra", type=Path, action="append", default=[], help="함께 훑을 폴더")
    sv = sub.add_parser("serve", help="웹 서비스")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8000)
    sv.add_argument("--embedder", help="벡터 검색 임베딩 키 (기본: SATSAT_EMBEDDER)")
    sv.add_argument("--pack", help="도메인 팩 (기본: SATSAT_DOMAIN_PACK)")
    sv.add_argument("--ssl-certfile")
    sv.add_argument("--ssl-keyfile")
    args = ap.parse_args(argv)

    settings = _settings(args)
    st = open_storage(settings)
    if args.cmd == "index":
        cmd_index(st, settings)
    elif args.cmd == "embed":
        cmd_embed(st, args.model)
    elif args.cmd == "ocr":
        cmd_ocr(st, settings, args)
    elif args.cmd == "user":
        cmd_user(st, args)
    elif args.cmd == "token":
        cmd_token(st, args)
    elif args.cmd == "figures":
        cmd_figures(st, settings, args)
    elif args.cmd == "dups":
        cmd_dups(st, settings, args)
    elif args.cmd == "variants":
        cmd_variants(st, settings, args)
    elif args.cmd == "update":
        cmd_update(st, settings, args)
    elif args.cmd == "sources":
        try:
            cmd_sources(st, settings, args.full)
        except RuntimeError as e:
            sys.exit(str(e))
    elif args.cmd == "reconvert":
        cmd_reconvert(st, settings, args)
    elif args.cmd == "security-scan":
        cmd_security_scan(st, settings, args)
    elif args.cmd == "serve":
        cmd_serve(st, settings, args)
    else:
        cmd_status(st, args.paths)


if __name__ == "__main__":
    main()
