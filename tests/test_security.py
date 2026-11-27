"""보안 자동 점검 (SECURITY.md 7절, PRD 완료 기준 12).

1. 저장 폴더 평문 없음: 표식 문장이 든 합성 자료로 색인·OCR·그림 설명·임베딩·묶음·웹 검색·
   답변·갱신 기록까지 전부 돌린 뒤, 데이터 폴더의 모든 파일을 바이트로 훑어 표식이
   (UTF-8·UTF-16·CP949 어느 인코딩으로도) 보이지 않는지.
   표식이 실제로 파이프라인을 거쳤는지는 복호화한 DB에서 먼저 확인한다(양성 대조).
2. 출력(콘솔·로그)에 원문 없음: 운영 명령과 웹 요청을 돌리며 표준 출력·오류를 모아
   표식·검색어가 없는지.
3. 비밀 파일 git 차단: .env·키·평가셋 원문·색인 데이터가 git에 추적되지 않고, .gitignore가 막는지.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from tests.fakes import ConceptEmbedder
from tests.pdfmaker import FONT_PATH, make_text_pdf

from satsat import updates
from satsat.config import REPO_ROOT, Settings
from satsat.domain.models import Glossary
from satsat.extract.figures import describe_pages
from satsat.extract.ocr import OcrPage
from satsat.extract.ocrjob import ocr_pages
from satsat.index import KoreanTokenizer, load_lexical
from satsat.index.lexical import update_tokens
from satsat.index.neardup import rebuild_groups, update_signatures
from satsat.index.vectors import load_vectors, update_vectors
from satsat.ingest import process_pending, sync
from satsat.models.base import ModelResult
from satsat.pipeline import make_handler
from satsat.search import LocalSearchProvider
from satsat.security import auth
from satsat.security.keys import InMemoryKeyProvider
from satsat.store.storage import Storage
from satsat.web.app import AppContext, create_app

# g~z 글자만 쓴 영문 조각 (무작위 16진수 ID와 우연히 겹치지 않게 — CLAUDE.md)
MARKER = "합성보안표식 qzxwvk 원문유출점검 7731"
WORDS = ("합성보안표식", "qzxwvk", "원문유출점검")
PW = "합성-점검-비밀번호-0000"
H = {"X-Satsat": "1"}
SECRET_EXT = (".key", ".pem", ".pfx", ".p12", ".db", ".sqlite", ".bin", ".npz")


def _patterns() -> list[bytes]:
    out = []
    for text in (MARKER, *WORDS):
        for enc in ("utf-8", "utf-16-le", "utf-16-be", "cp949"):
            with contextlib.suppress(UnicodeEncodeError):
                out.append(text.encode(enc))
    return out


def _hits(root: Path, *, since: float | None = None, skip: Path | None = None) -> list[str]:
    """root 아래 파일 중 표식이 보이는 것 (since가 있으면 그 뒤에 바뀐 파일만)."""
    pats = _patterns()
    found = []
    for dirpath, _dirs, files in os.walk(root):
        d = Path(dirpath)
        if skip is not None and (d == skip or skip in d.parents):
            continue
        for name in files:
            p = d / name
            try:
                st = p.stat()
                if since is not None and st.st_mtime < since:
                    continue
                if st.st_size > 200_000_000:
                    continue
                data = p.read_bytes()
            except OSError:
                continue  # 다른 프로세스가 잡고 있거나 사라진 파일
            if any(pat in data for pat in pats):
                found.append(str(p))
    return found


class FakeOcr:
    name = "fake-vlm"

    def recognize(self, images):  # noqa: ANN001
        return [OcrPage(MARKER, 0.9) for _ in images]


@dataclass
class FakeChat:
    """그림 설명·답변 둘 다: 표식 문장을 그대로 돌려준다 (가장 나쁜 경우 — 원문 그대로 인용)."""

    model_id: str = "fake:chat"
    is_external: bool = False
    calls: list = field(default_factory=list)

    def generate(self, messages, *, images=None, schema=None) -> ModelResult:  # noqa: ANN001
        self.calls.append(1)
        if schema is not None:
            body = {"answerable": True,
                    "sentences": [{"text": MARKER, "evidence": [1], "kind": "quote"}]}  # fmt: skip
            return ModelResult(json.dumps(body, ensure_ascii=False), self.model_id)
        return ModelResult(f"그림 설명: {MARKER}", self.model_id)


def _scan_like(path: Path) -> None:
    im = Image.new("RGB", (600, 800), "white")
    ImageDraw.Draw(im).rectangle((50, 50, 550, 400), outline="black", width=8, fill="gray")
    im.save(path, "PNG")


@pytest.fixture
def corpus(tmp_path: Path):
    if FONT_PATH is None:
        pytest.skip("한글 글꼴 없음")
    src = tmp_path / "원본"
    src.mkdir()
    # 파일 이름에는 표식을 넣지 않는다 (파일 이름은 관리 화면에 보일 수 있는 정보)
    make_text_pdf(src / "합성 점검 문서.pdf", [[(11, MARKER), (11, "점검 절차를 정리한다.")],
                                             [(11, f"둘째 쪽에도 {MARKER}")]])  # fmt: skip
    _scan_like(src / "합성 스캔.png")  # OCR 대상 + 그림 설명 대상
    return tmp_path, src


def test_no_plaintext_anywhere_in_data_dir(corpus) -> None:
    tmp_path, src = corpus
    started = time.time()
    data = tmp_path / "data"
    storage = Storage(data, InMemoryKeyProvider(), require_encrypted_workdir=False)
    conn = storage.connect()
    tok = KoreanTokenizer()
    sync(conn, (src,))
    assert process_pending(conn, make_handler(storage, conn, tokenizer=tok)).failed == 0
    ocr_pages(storage, conn, FakeOcr(), "v1", None,
              after_doc=lambda s: update_tokens(conn, tok, sha=s))  # fmt: skip
    chat = FakeChat()
    describe_pages(storage, conn, chat, after_doc=lambda s: update_tokens(conn, tok, sha=s))
    emb = ConceptEmbedder()
    update_vectors(storage, conn, emb, "fake")
    update_signatures(conn)
    rebuild_groups(conn, None)
    run_id = updates.start(conn, "manual")
    updates.run_steps(conn, run_id, [("index", lambda: None)])
    auth.add_user(conn, "reviewer", PW)
    vectors = load_vectors(storage, conn, "fake", emb)
    provider = LocalSearchProvider(
        conn, load_lexical(conn, tok), Glossary([]), vectors=vectors, embedder=emb
    )
    ctx = AppContext(Settings(data_dir=data), storage, conn, provider, chat=chat)
    client = TestClient(create_app(ctx), base_url="https://testserver", follow_redirects=False)
    client.post("/api/login", json={"username": "reviewer", "password": PW}, headers=H)
    hits = client.get("/api/search", params={"q": MARKER}).json()["hits"]
    assert hits
    client.get(f"/api/page/{hits[0]['doc_id']}/{hits[0]['page_no']}", params={"q": MARKER})
    assert client.post("/api/answer", json={"q": MARKER}, headers=H).json()["found"]

    # 양성 대조: 표식이 정말로 저장 단계마다 들어갔는지 (복호화한 DB로 확인)
    like = f"%{WORDS[1]}%"
    for table, col in (("chunks", "text"), ("page_texts", "text"), ("page_ocr", "text"),
                       ("page_figs", "text"), ("chunk_tokens", "tokens"),
                       ("audit_log", "target")):  # fmt: skip
        n = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {col} LIKE ?", (like,)).fetchone()[0]
        assert n > 0, f"표식이 {table}까지 가지 않음 — 점검이 의미 없음"
    conn.close()

    leaked = _hits(data)
    assert not leaked, f"데이터 폴더에 평문 표식: {leaked}"
    # OS 임시 폴더에도 이 시험 동안 새로 생긴 평문이 없어야 한다 (원본 폴더가 든 시험 폴더는 제외)
    leaked_tmp = _hits(Path(tempfile.gettempdir()), since=started, skip=tmp_path)
    assert not leaked_tmp, f"임시 폴더에 평문 표식: {leaked_tmp}"


def test_console_output_has_no_source_text(corpus, capsys, monkeypatch) -> None:
    """운영 명령(index·update·dups·status·variants)과 웹 요청이 원문·검색어를 출력하지 않는다."""
    import satsat.cli as cli
    from satsat.models import OllamaClient
    from satsat.models.base import ModelError

    tmp_path, src = corpus
    key = os.urandom(32)
    data = tmp_path / "data"
    monkeypatch.setattr(cli, "open_storage", lambda s: Storage(
        s.data_dir, InMemoryKeyProvider(key), require_encrypted_workdir=False))  # fmt: skip

    def no_model(self, name):  # noqa: ANN001 — 모델 서버 없이: OCR 단계는 '실패'로 기록되고 넘어감
        raise ModelError("모델 서버에 연결할 수 없습니다")

    monkeypatch.setattr(OllamaClient, "model_digest", no_model)
    base = ["--data-dir", str(data), "--source", str(src)]
    cli.main([*base, "index"])
    cli.main([*base, "update", "--no-figures"])
    cli.main([*base, "dups"])
    cli.main([*base, "status"])
    cli.main([*base, "variants"])

    storage = Storage(data, InMemoryKeyProvider(key), require_encrypted_workdir=False)
    conn = storage.connect()
    auth.add_user(conn, "reviewer", PW)
    tok = KoreanTokenizer()
    ctx = AppContext(Settings(data_dir=data), storage, conn,
                     LocalSearchProvider(conn, load_lexical(conn, tok), Glossary([])),
                     chat=FakeChat())  # fmt: skip
    client = TestClient(create_app(ctx), base_url="https://testserver", follow_redirects=False)
    client.post("/api/login", json={"username": "reviewer", "password": PW}, headers=H)
    hits = client.get("/api/search", params={"q": MARKER}).json()["hits"]
    assert hits  # 표식으로 실제로 검색됨
    client.get(f"/api/page/{hits[0]['doc_id']}/1", params={"q": MARKER})
    client.post("/api/answer", json={"q": MARKER}, headers=H)
    conn.close()

    out = capsys.readouterr()
    text = out.out + out.err
    assert "갱신" in text  # 출력을 실제로 모았는지
    for w in (MARKER, *WORDS):
        assert w not in text, f"출력에 원문/검색어: {w}"


def test_security_scan_samples_and_finds_planted_plaintext(corpus, monkeypatch) -> None:
    """cli security-scan의 부품: 원문 조각 뽑기, 심어 둔 평문 찾기, 원본 폴더 제외."""
    import random

    import satsat.security.scan as scan_mod
    from satsat.security.scan import patterns, sample_phrases, scan

    tmp_path, src = corpus
    data = tmp_path / "data"
    storage = Storage(data, InMemoryKeyProvider(), require_encrypted_workdir=False)
    conn = storage.connect()
    sync(conn, (src,))
    process_pending(conn, make_handler(storage, conn, tokenizer=KoreanTokenizer()))
    line = "합성점검용으로만쓰는한글문장이여기에길게이어져있습니다"  # 한글이 충분한 줄
    conn.execute("UPDATE chunks SET text = ? || char(10) || text", (line,))
    conn.commit()
    phrases = sample_phrases(conn, 5, random.Random(1))
    conn.close()
    assert phrases and all(len(p) == 16 for p in phrases)
    pats = patterns(phrases)
    assert not scan([data], pats).hits  # 암호화된 데이터 폴더에는 없음
    planted = tmp_path / "새어나간곳"
    planted.mkdir()
    (planted / "temp.txt").write_bytes(b"..." + phrases[0].encode("utf-16-le") + b"...")
    monkeypatch.setattr(scan_mod, "READ_BLOCK", 7)  # 블록 경계에 걸친 조각도 찾는지
    rep = scan([data, planted, src], pats, skip=[src])
    assert [Path(h).name for h in rep.hits] == ["temp.txt"] and rep.files > 1


def _git(*args: str) -> subprocess.CompletedProcess:
    # core.quotePath=false: 한글 경로를 \355… 같은 이스케이프 없이 그대로
    cmd = ["git", "-c", "core.quotePath=false", *args]
    return subprocess.run(
        cmd, cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", check=False
    )


def test_secrets_and_data_not_tracked_by_git() -> None:
    try:
        r = _git("ls-files")
    except FileNotFoundError:
        pytest.skip("git 없음")
    if r.returncode != 0:
        pytest.skip("git 저장소가 아님")
    tracked = r.stdout.splitlines()
    bad = []
    for path in tracked:
        name = path.rsplit("/", 1)[-1].lower()
        secret = name == ".env" or (name.startswith(".env.") and name != ".env.example")
        if secret or name.endswith(SECRET_EXT):
            bad.append(path)
        elif name.endswith((".xlsx", ".xls", ".hwp", ".hwpx", ".ppt", ".pptx")):
            bad.append(path)  # 평가셋 원문·자료 파일 (합성 자료 생성 스크립트만 둔다)
        elif "/eval/" in f"/{path}" and name.endswith(".jsonl"):
            bad.append(path)  # 평가셋 질문 원문
        elif path.startswith(("eval/results/", ".playwright-mcp/")):
            bad.append(path)
    assert not bad, f"git에 추적되면 안 되는 파일: {bad}"
    # .gitignore가 실제로 막는지 (아직 없는 파일 이름으로 확인)
    must_ignore = [".env", "secret.key", "domains/fire-investigation/eval/questions.jsonl",
                   "domains/fire-investigation/eval/평가셋.xlsx", "eval/results/x.json",
                   ".mcp.json", "satsat.db"]  # fmt: skip
    r = _git("check-ignore", "--no-index", *must_ignore)
    ignored = set(r.stdout.splitlines())
    assert ignored == set(must_ignore), f".gitignore가 막지 않음: {set(must_ignore) - ignored}"
